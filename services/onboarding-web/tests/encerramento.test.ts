/**
 * O pedido de encerramento do titular pelo painel (KAM-332, critério 1).
 *
 * As provas e o lote são duplos que guardam o que lhes pedem: o ensaio lê o
 * pedido, e não só o estado da resposta. As provas sobre a base e o pedido aberto
 * pelo lote medem-se contra o PostgreSQL em
 * `packages/core-ts/tests_bd/offboarding.bd.test.ts`.
 */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { ContadoresEmMemoria, Telefone } from "@kamba/core-ts/inscricao";
import { AVISO_DA_APP_BUSINESS, PortaSemAdaptadorError } from "@kamba/core-ts/offboarding";

import { ClienteDoLote, LoteIndisponivelError } from "../src/guia_pelo_lote.ts";
import { CAMINHO_DO_ENCERRAMENTO, CABECALHO_DO_LOTE, criarAppInterna } from "../src/lote/interno.ts";
import { CanalEmMemoria } from "../src/painel/canal.ts";
import { ComercioEmMemoria } from "../src/painel/comercio.ts";
import { MetricasDoPainel } from "../src/painel/metricas.ts";
import {
  EstadoDoEncerramentoError,
  rotasDoPainel,
  type EncerramentoDoPainel,
  type OpcoesDaReentrada,
  type ProvasDoPainel,
} from "../src/painel/rotas.ts";
import { NOME_DO_COOKIE_DO_PAINEL, RevogacoesEmMemoria, cunharSessao, novaSessao } from "../src/painel/sessao.ts";
import {
  CONFERIDA_NO_PAINEL,
  ConfirmacaoIncompletaError,
  EstadoDoTenantError,
  SQL_PROVA_CONSUMIDA,
  abrirPedido,
  provasConferidasNaBase,
} from "@kamba/core-ts/offboarding";

const TENANT_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const TENANT_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const CASO_A = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const CHAVE = new Uint8Array(32).fill(7);
const PEPPER = new Uint8Array(32).fill(5);
const AGORA = new Date("2026-12-10T10:00:00.000Z");
const COOKIE_A = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(novaSessao(TENANT_A, CASO_A, AGORA), CHAVE)}`;

/** As provas em memória: o código certo é `123456`, a ligação certa é `tok-certo`. */
function provasFalsas() {
  const pedidos: string[] = [];
  const estado = { otpUsado: false, ligacaoUsada: false };
  const provas: ProvasDoPainel = {
    async emitirLigacao(t) {
      pedidos.push(`ligacao:${t}`);
      return { token: "tok-certo", expiraEm: new Date(AGORA.getTime() + 1_800_000) };
    },
    async emitirOtp(t) {
      pedidos.push(`otp:${t}`);
      return { enviado: true, expiraEm: new Date(AGORA.getTime() + 300_000) };
    },
    async otpConfere(t, codigo) {
      pedidos.push(`confere_otp:${t}`);
      if (estado.otpUsado || codigo !== "123456") return false;
      estado.otpUsado = true;
      return true;
    },
    async ligacaoDoEmailConfere(t, token) {
      pedidos.push(`consome_ligacao:${t}`);
      if (estado.ligacaoUsada || token !== "tok-certo") return false;
      estado.ligacaoUsada = true;
      return true;
    },
    async ligacaoDoEmailValida(t, token) {
      pedidos.push(`le_ligacao:${t}`);
      return !estado.ligacaoUsada && token === "tok-certo";
    },
  };
  return { provas, pedidos, estado };
}

function montar(o: { entrega?: EncerramentoDoPainel["entregarLigacao"]; abrir?: EncerramentoDoPainel["abrir"] } = {}) {
  const f = provasFalsas();
  const entregues: string[] = [];
  const abertos: string[] = [];
  const encerramento: EncerramentoDoPainel = {
    comProvas: (uso) => uso(f.provas),
    entregarLigacao:
      o.entrega ??
      (async (t, ligacao) => {
        entregues.push(`${t}:${ligacao.token}`);
      }),
    abrir:
      o.abrir ??
      (async (t) => {
        abertos.push(t);
        return { aberto: true, d0: AGORA, aviso: AVISO_DA_APP_BUSINESS };
      }),
  };
  const reentrada = {
    telefoneDoCaso: async (id: string) => (id === CASO_A ? new Telefone("+244 999 000 331", [PEPPER, null]) : null),
    contadores: new ContadoresEmMemoria(),
  } as unknown as OpcoesDaReentrada;
  const metricas = new MetricasDoPainel();
  const app = rotasDoPainel({
    comercio: new ComercioEmMemoria(),
    canal: new CanalEmMemoria(),
    revogacoes: new RevogacoesEmMemoria(),
    metricas,
    casos: { porId: async (id) => (id === CASO_A ? { tenantId: TENANT_A, fase: "activo" } : null) },
    anelDaAssinatura: [CHAVE, null],
    relogio: () => AGORA,
    reentrada,
    encerramento,
  });
  return { app, metricas, entregues, abertos, ...f };
}

function post(caminho: string, corpo: unknown, cookie = COOKIE_A): Request {
  return new Request(`http://127.0.0.1${caminho}`, {
    method: "POST",
    headers: { "content-type": "application/json", cookie },
    body: JSON.stringify(corpo),
  });
}

describe("as provas do encerramento (POST /painel/encerramento/provas)", () => {
  it("manda a ligação ao e-mail primeiro e o código depois, ao tenant e ao caso da sessão", async () => {
    const m = montar();
    const r = await m.app.fetch(post("/painel/encerramento/provas", { tenant_id: TENANT_B }));
    assert.equal(r.status, 200);
    assert.deepEqual(m.pedidos, [`ligacao:${TENANT_A}`, `otp:${TENANT_A}`]);
    assert.deepEqual(m.entregues, [`${TENANT_A}:tok-certo`]);
    assert.ok(!JSON.stringify(await r.json()).includes("tok-certo"), "o token não volta ao navegador");
  });

  it("cinco pedidos por hora e por loja: cada um manda um email e um SMS (KAM-098)", async () => {
    const m = montar();
    for (let i = 0; i < 5; i++) assert.equal((await m.app.fetch(post("/painel/encerramento/provas", {}))).status, 200);
    assert.equal((await m.app.fetch(post("/painel/encerramento/provas", {}))).status, 429);
    assert.equal(m.entregues.length, 5);
  });

  it("sem fornecedor de e-mail responde 503 e o código não sai", async () => {
    const m = montar({
      entrega: async () => {
        throw new PortaSemAdaptadorError("email");
      },
    });
    const r = await m.app.fetch(post("/painel/encerramento/provas", {}));
    assert.equal(r.status, 503);
    assert.deepEqual(m.pedidos, [`ligacao:${TENANT_A}`], "o OTP não se emite sem a ligação entregue");
  });

  it("sem sessão é 401 e nada se emite", async () => {
    const m = montar();
    const r = await m.app.fetch(post("/painel/encerramento/provas", {}, ""));
    assert.equal(r.status, 401);
    assert.deepEqual(m.pedidos, []);
  });

  it("de outro sítio, ou sem corpo JSON, não reemite as provas (403)", async () => {
    const m = montar();
    const alheio = post("/painel/encerramento/provas", {});
    alheio.headers.set("sec-fetch-site", "cross-site");
    assert.equal((await m.app.fetch(alheio)).status, 403);
    const formulario = new Request("http://127.0.0.1/painel/encerramento/provas", {
      method: "POST",
      headers: { "content-type": "application/x-www-form-urlencoded", cookie: COOKIE_A },
      body: "x=1",
    });
    assert.equal((await m.app.fetch(formulario)).status, 403);
    assert.deepEqual(m.pedidos, []);
  });
});

describe("o pedido de encerramento (POST /painel/encerramento)", () => {
  it("com as duas provas certas, o lote abre o pedido do tenant da sessão", async () => {
    const m = montar();
    const r = await m.app.fetch(post("/painel/encerramento", { otp: "123456", token: "tok-certo", tenant_id: TENANT_B }));
    assert.equal(r.status, 200);
    const corpo = (await r.json()) as Record<string, unknown>;
    assert.equal(corpo["aberto"], true);
    assert.equal(corpo["aviso"], AVISO_DA_APP_BUSINESS);
    assert.deepEqual(m.abertos, [TENANT_A]);
  });

  it("um OTP errado não gasta a ligação, e o erro diz só o que falta", async () => {
    const m = montar();
    const r = await m.app.fetch(post("/painel/encerramento", { otp: "000000", token: "tok-certo" }));
    assert.equal(r.status, 401);
    assert.deepEqual(((await r.json()) as Record<string, unknown>)["falta"], ["otp"]);
    assert.equal(m.estado.ligacaoUsada, false, "a ligação continua por usar");
    assert.ok(m.pedidos.includes(`le_ligacao:${TENANT_A}`) && !m.pedidos.includes(`consome_ligacao:${TENANT_A}`));
    assert.deepEqual(m.abertos, []);
    // E com o código certo, a mesma ligação serve.
    const certo = await m.app.fetch(post("/painel/encerramento", { otp: "123456", token: "tok-certo" }));
    assert.equal(certo.status, 200);
  });

  it("as duas erradas dizem as duas, e nada abre", async () => {
    const m = montar();
    const r = await m.app.fetch(post("/painel/encerramento", { otp: "000000", token: "outro" }));
    assert.equal(r.status, 401);
    assert.deepEqual(((await r.json()) as Record<string, unknown>)["falta"], ["otp", "email"]);
    assert.deepEqual(m.abertos, []);
  });

  it("o tenant num estado de onde não se encerra é 409; o lote em baixo é 503", async () => {
    const estado = montar({
      abrir: async () => {
        throw new EstadoDoEncerramentoError("restrito");
      },
    });
    assert.equal((await estado.app.fetch(post("/painel/encerramento", { otp: "123456", token: "tok-certo" }))).status, 409);
    const baixo = montar({
      abrir: async () => {
        throw new LoteIndisponivelError("encerramento", "http_500");
      },
    });
    assert.equal((await baixo.app.fetch(post("/painel/encerramento", { otp: "123456", token: "tok-certo" }))).status, 503);
  });

  it("um corpo sem os dois campos é 400, e nada se confere", async () => {
    const m = montar();
    assert.equal((await m.app.fetch(post("/painel/encerramento", { otp: "123456" }))).status, 400);
    assert.deepEqual(m.pedidos, []);
  });

  it("as métricas contam as duas rotas, sem tenant em etiqueta", async () => {
    const m = montar();
    await m.app.fetch(post("/painel/encerramento", { otp: "000000", token: "tok-certo" }));
    const exposicao = m.metricas.exposicao();
    assert.match(exposicao, /painel_pedidos_total\{rota="encerramento"\} 1/);
    assert.match(exposicao, /painel_erros_total\{rota="encerramento",motivo="confirmacao"\} 1/);
    assert.ok(!exposicao.includes(TENANT_A));
  });
});

describe("a operação interna do lote e o cliente dela", () => {
  const CREDENCIAL = "credencial-de-ensaio-do-lote";
  function interna(abrir: (t: string) => Promise<{ aberto: boolean; d0: Date; aviso: string }>) {
    const nada = {} as never;
    return criarAppInterna({ lista: nada, gates: nada, revisao: nada, credencial: CREDENCIAL, encerramento: { abrir } });
  }
  function cliente(app: ReturnType<typeof interna>): ClienteDoLote {
    return new ClienteDoLote({
      base: "http://lote.invalid",
      credencial: async () => CREDENCIAL,
      buscar: (async (url: string, init: RequestInit) => app.fetch(new Request(url, init))) as typeof fetch,
    });
  }

  it("sem a credencial é 401, antes de ler o corpo", async () => {
    const abertos: string[] = [];
    const app = interna(async (t) => {
      abertos.push(t);
      return { aberto: true, d0: AGORA, aviso: AVISO_DA_APP_BUSINESS };
    });
    const r = await app.fetch(
      new Request(`http://lote.invalid${CAMINHO_DO_ENCERRAMENTO}`, {
        method: "POST",
        headers: { "content-type": "application/json", [CABECALHO_DO_LOTE]: "errada" },
        body: JSON.stringify({ tenant_id: TENANT_A }),
      }),
    );
    assert.equal(r.status, 401);
    assert.deepEqual(abertos, []);
  });

  it("o cliente leva o tenant e volta com a resposta do pedido", async () => {
    const abertos: string[] = [];
    const app = interna(async (t) => {
      abertos.push(t);
      return { aberto: true, d0: AGORA, aviso: AVISO_DA_APP_BUSINESS };
    });
    const r = await cliente(app).abrirEncerramento(TENANT_A);
    assert.deepEqual(abertos, [TENANT_A]);
    assert.equal(r.aberto, true);
    assert.equal(r.d0.getTime(), AGORA.getTime());
  });

  it("sem as provas consumidas o lote responde 401, e o cliente não o lê como aberto", async () => {
    const app = interna(async () => {
      throw new ConfirmacaoIncompletaError(["otp", "email"]);
    });
    await assert.rejects(cliente(app).abrirEncerramento(TENANT_A), LoteIndisponivelError);
  });

  it("um tenant que não se encerra dá 409, e o cliente levanta EstadoDoEncerramentoError", async () => {
    const app = interna(async () => {
      throw new EstadoDoTenantError("restrito", "titular");
    });
    await assert.rejects(cliente(app).abrirEncerramento(TENANT_A), EstadoDoEncerramentoError);
  });

  it("um tenant sem forma de UUID é 400", async () => {
    const app = interna(async () => ({ aberto: true, d0: AGORA, aviso: "" }));
    await assert.rejects(cliente(app).abrirEncerramento("nao-e-uuid"), /http_400/);
  });

  // KAM-339: as duas provas consumidas (o `usado_at` escrito, à mão ou pelo
  // esgotamento) e sem a marca de acerto não abrem. A base falsa lê do SQL a
  // coluna que a consulta compara com a janela, e responde por essa coluna: se a
  // consulta voltar ao `usado_at`, este ensaio abre o pedido e fica vermelho.
  it("as provas consumidas sem a marca de acerto dão 401, e nada abre (KAM-339)", async () => {
    const recente = new Date(AGORA.getTime() - 60_000);
    const linhas: Record<string, Record<string, Date | null>> = {
      otp: { usado_at: recente, acertado_at: null },
      email: { usado_at: recente, acertado_at: null },
    };
    const consultas: string[] = [];
    const bd = {
      async query(sql: string, v: readonly unknown[] = []) {
        if (sql !== SQL_PROVA_CONSUMIDA) return { rows: [] };
        const coluna = /AND (\w+) >= \$3/.exec(sql)?.[1] ?? "";
        consultas.push(coluna);
        const valor = linhas[String(v[1])]?.[coluna] ?? null;
        const dentro = valor !== null && valor >= (v[2] as Date) && valor <= (v[3] as Date);
        return { rows: dentro ? [{ consumida: 1 }] : [] };
      },
    };
    const lote = { query: async () => { throw new Error("o lote não devia escrever"); } };
    const marca = CONFERIDA_NO_PAINEL;
    const app = interna((t) =>
      abrirPedido(
        lote as never,
        { origem: "titular", tenantId: t, otp: marca, tokenDoEmail: marca, agora: AGORA },
        provasConferidasNaBase(bd as never, () => AGORA),
      ),
    );
    const pedir = () =>
      app.fetch(
        new Request(`http://lote.invalid${CAMINHO_DO_ENCERRAMENTO}`, {
          method: "POST",
          headers: { "content-type": "application/json", [CABECALHO_DO_LOTE]: CREDENCIAL },
          body: JSON.stringify({ tenant_id: TENANT_A }),
        }),
      );
    const r = await pedir();
    assert.equal(r.status, 401);
    assert.deepEqual(await r.json(), { erro: "confirmacao" });
    assert.deepEqual(consultas, ["acertado_at", "acertado_at"], "o lote pergunta pela marca, e pelas duas provas");
    // O controlo: com a marca na janela, as provas conferem e o pedido segue para a base.
    linhas["otp"]!["acertado_at"] = recente;
    linhas["email"]!["acertado_at"] = recente;
    assert.equal((await pedir()).status, 500, "com a marca, o lote passa às provas e tenta escrever");
  });
});
