/**
 * O comprovativo do cliente e a conta bancária da loja no painel (KAM-402), pela superfície HTTP. As
 * consultas e a mudança da conta contra a base medem-se em `db/tests_pagamentos/test_transferencia.py`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";
import vm from "node:vm";

import { ContadoresEmMemoria, hmacDoCodigo, Otp, OtpPorSmsLocal, Telefone } from "@kamba/core-ts/inscricao";
import { FakeSmsProvider } from "@kamba/core-ts/sms";

import { ClienteDoLote, LoteIndisponivelError } from "../src/guia_pelo_lote.ts";
import { comprovativoDoLote, type LerComprovativo } from "../src/lote/comprovativo.ts";
import { CABECALHO_DO_LOTE, CAMINHO_DO_COMPROVATIVO, criarAppInterna } from "../src/lote/interno.ts";
import { parteDosComprovativos, type ComprovativoNaLista } from "../src/painel/comprovativos.ts";
import { GUIAO_DA_CONTA, lerDados, type ContaBancariaDoPainel, type EstadoDaConta, type PorOndeRecebe } from "../src/painel/conta_bancaria.ts";
import { contaBancariaPeloPool, SQL_CONTA_CANCELAR_ESTE, SQL_CONTA_CONFIRMAR_POR_SMS, SQL_CONTA_PEDIDA, SQL_CONTA_PEDIR, SQL_CONTA_SMS_GUARDAR, SQL_NO_NUMERO_DA_LOJA } from "../src/painel/conta_bancaria.ts";
import { MetricasDoPainel } from "../src/painel/metricas.ts";
import { rotasDoPainel, type OpcoesDoPainel } from "../src/painel/rotas.ts";
import { cunharSessao, NOME_DO_COOKIE_DO_PAINEL, novaSessao, RevogacoesEmMemoria } from "../src/painel/sessao.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const CASO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const ORDEM = "0c0c0c0c-0c0c-4c0c-8c0c-0c0c0c0c0c0c";
const ASSET = "0d0d0d0d-0d0d-4d0d-8d0d-0d0d0d0d0d0d";
const CHAVE = new Uint8Array(32).fill(7);
const AGORA = new Date("2026-12-25T09:00:00.000Z");
const PRAZO = new Date("2026-12-25T10:00:00.000Z");
const SESSAO = novaSessao(TENANT, CASO, AGORA);
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(SESSAO, CHAVE)}`;
const IBAN = "AO36004000006729503010102";
const OUTRO_IBAN = "AO06000000000000000000777";
const PEDIDO = "0f0f0f0f-0f0f-4f0f-8f0f-0f0f0f0f0f0f";
const CONTA = { banco: "BFA", titular: "Loja da Ana, Lda.", iban: IBAN };
const NA_LISTA: ComprovativoNaLista = { assetId: ASSET, estado: "armazenado", pdf: false, recebidoAt: "2026-12-25T08:30:00.000Z" };
const PDF = Buffer.from("%PDF-1.4 x", "latin1");

/** Uma loja nova: a conta manual existe, vazia. */
const NADA: PorOndeRecebe = { manual: true, transferencia: false, facilitador: false, suspensa: false };

interface Troca {
  lista?: () => Promise<readonly ComprovativoNaLista[]>;
  abrir?: LerComprovativo;
  estado?: EstadoDaConta;
  conta?: Partial<ContaBancariaDoPainel>;
  ligada?: boolean;
  tem?: PorOndeRecebe;
  definicoes?: Record<string, boolean>;
  fase?: string;
  semPontos?: boolean;
}

function montar({ lista, abrir, estado, conta, ligada = true, tem = { ...NADA, transferencia: true }, definicoes, fase = "activo", semPontos = false }: Troca = {}) {
  const feito: unknown[][] = [];
  const revogacoes = new RevogacoesEmMemoria();
  const metricas = new MetricasDoPainel();
  const contaBancaria: ContaBancariaDoPainel = {
    ler: async () => estado ?? { actual: CONTA, pedido: null, porSms: false, foraDoNumeroDaLoja: true, esperaAte: null },
    pedir: async (...a) => (feito.push(["pedir", ...a]), { codigo: "7KQ4-M2XD" }),
    confirmar: async (...a) => (feito.push(["confirmar", ...a]), "aplicado"),
    cancelar: async (...a) => (feito.push(["cancelar", ...a]), true),
    porOndeRecebe: async () => tem,
    ...conta,
  };
  const app = rotasDoPainel({
    comercio: { obterEncomenda: async () => ({ tipo: "ok", valor: { orderId: ORDEM, numeroPublico: "N0001", estado: "pendente_confirmacao" } }), listarEncomendas: async () => ({ tipo: "ok", valor: { itens: [], proximo: null } }) },
    dia: { lerODia: async () => ({ tipo: "ok", valor: { dia: "2026-12-25", contagens: { encomendas: 0, pagas: 0, porPagar: 0, emPreparacao: null }, fila: [], haMais: false } }) },
    pagamento: { confirmar: async () => ({ tipo: "indisponivel" }) },
    ...(ligada
      ? {
          contaBancaria,
          comprovativos: {
            daEncomenda: lista ?? (async () => [NA_LISTA]),
            abrir: async (...a: Parameters<LerComprovativo>) => {
              feito.push(["abrir", ...a]);
              return abrir === undefined ? { bytes: PDF, contentType: "application/pdf" } : abrir(...a);
            },
          },
        }
      : {}),
    ...(definicoes === undefined
      ? {}
      : { definicoes: { listarDefinicoes: async () => ({ tipo: "ok", valor: Object.entries(definicoes).map(([chave, valor]) => ({ chave, valor })) }) } }),
    ...(semPontos ? { pontos: { listarPontos: async () => ({ tipo: "ok", valor: [] }) } } : {}),
    canal: { ler: async () => ({ estado: "ligado", restrito: false, avisos: [], aviso: null, qualidade: null, escalao: null, nivel: null, visita: null, tectoPedidoMinor: null, porEntregar: null, ownerChannelWa: null }) },
    casos: { porId: async () => ({ tenantId: TENANT, fase }) },
    anelDaAssinatura: [CHAVE, null], revogacoes, metricas, relogio: () => AGORA,
  } as unknown as OpcoesDoPainel);
  const get = (caminho: string, cookie = COOKIE) => app.request(caminho, { headers: { cookie } });
  const gravar = (caminho = "", corpo: unknown = {}, tipo = "application/json") =>
    app.request(`/painel/conta-bancaria${caminho}`, {
      method: "POST", headers: { cookie: COOKIE, "content-type": tipo }, body: JSON.stringify(corpo) });
  return { feito, metricas, revogacoes, get, gravar };
}

const PAGINA = `/painel/encomendas/${ORDEM}/pagamento`;
const FICHEIRO = `/painel/encomendas/${ORDEM}/comprovativos/${ASSET}`;

test("KAM-402: a página do pagamento mostra os comprovativos, diz que não provam e continua a pedir o valor", async () => {
  const pagina = await (await montar().get(PAGINA)).text();
  assert.match(pagina, new RegExp(`href="${FICHEIRO}" target="_blank" rel="noopener">Ver a imagem`));
  assert.match(pagina, /Não prova que o dinheiro entrou/);
  assert.match(pagina, /09:30/, "a hora é a de Luanda");
  assert.match(pagina, /name="valor"[^>]*required/);
  assert.doesNotMatch(pagina, /name="valor"[^>]*value=/);
});

test("KAM-402: cada ficheiro diz como está, e sem nenhum não se mostra nada", async () => {
  for (const [muda, texto] of [
    [{ pdf: true }, /Descarregar o PDF/],
    [{ estado: "pendente" }, /ainda está a chegar/],
    [{ estado: "falhou" }, /peça-o ao cliente/],
    [{ estado: "apagado" }, /já foi apagado/],
  ] as const) {
    const parte = parteDosComprovativos(ORDEM, [{ ...NA_LISTA, ...muda }]);
    assert.match(parte, texto);
    assert.equal(parte.includes("<a "), !("estado" in muda), "só se abre o que está guardado");
  }
  assert.equal(parteDosComprovativos(ORDEM, []), "");
  assert.doesNotMatch(await (await montar({ ligada: false }).get(PAGINA)).text(), /comprovativos/);
  // A base em baixo não tira a página ao dono.
  const semLer = await montar({ lista: () => Promise.reject(new Error("em baixo")) }).get(PAGINA);
  assert.equal(semLer.status, 200);
  assert.match(await semLer.text(), /Não foi possível ver se o cliente mandou/);
});

test("KAM-402: o ficheiro sai com o tenant da sessão, sem poder correr nada nem ficar em cache", async () => {
  const p = montar();
  const r = await p.get(FICHEIRO);
  assert.equal(r.status, 200);
  assert.deepEqual(p.feito, [["abrir", TENANT, ORDEM, ASSET]]);
  assert.deepEqual(Buffer.from(await r.arrayBuffer()), PDF);
  assert.equal(r.headers.get("content-security-policy"), "default-src 'none'; sandbox");
  assert.equal(r.headers.get("x-content-type-options"), "nosniff");
  assert.equal(r.headers.get("cache-control"), "no-store");
  assert.match(r.headers.get("content-disposition") ?? "", /^attachment/);
  const imagem = await montar({ abrir: async () => ({ bytes: PDF, contentType: "image/png" }) }).get(FICHEIRO);
  assert.equal(imagem.headers.get("content-disposition"), 'inline; filename="comprovativo.png"');
});

test("KAM-402: sem sessão, sem ficheiro, com o lote em baixo ou com a flag desligada", async () => {
  assert.equal((await montar().get(FICHEIRO, "")).status, 401);
  assert.equal((await montar({ abrir: async () => null }).get(FICHEIRO)).status, 404);
  assert.equal((await montar({ abrir: () => Promise.reject(new Error("x")) }).get(FICHEIRO)).status, 503);
  assert.equal((await montar({ ligada: false }).get(FICHEIRO)).status, 404);
  const p = montar();
  assert.equal((await p.get(`/painel/encomendas/${ORDEM}/comprovativos/nada`)).status, 404);
  assert.deepEqual(p.feito, [], "um identificador sem forma não chega ao lote");
});

test("KAM-402: a rota do lote pede a credencial e os três identificadores, e o cliente do painel lê-a", async () => {
  const pedidos: string[][] = [];
  const nada = {} as never;
  const app = criarAppInterna({
    lista: nada, gates: nada, revisao: nada, credencial: "credencial-de-ensaio",
    comprovativo: async (...a) => (pedidos.push(a), a[2] === ASSET ? { bytes: PDF, contentType: "application/pdf" } : null),
  });
  const cliente = (credencial: string) =>
    new ClienteDoLote({ base: "http://lote", credencial: async () => credencial, buscar: (async (u: string, i: RequestInit) => app.request(new URL(u).pathname, i)) as typeof fetch });
  const lido = await cliente("credencial-de-ensaio").lerComprovativo(TENANT, ORDEM, ASSET);
  assert.deepEqual([Buffer.from(lido?.bytes ?? []), lido?.contentType], [PDF, "application/pdf"]);
  assert.equal(await cliente("credencial-de-ensaio").lerComprovativo(TENANT, ORDEM, CASO), null);
  await assert.rejects(cliente("errada").lerComprovativo(TENANT, ORDEM, ASSET), LoteIndisponivelError);
  assert.equal(pedidos.length, 2);
  const semForma = await app.request(CAMINHO_DO_COMPROVATIVO, {
    method: "POST", headers: { "content-type": "application/json", [CABECALHO_DO_LOTE]: "credencial-de-ensaio" },
    body: JSON.stringify({ tenant_id: TENANT, order_id: ORDEM }) });
  assert.equal(semForma.status, 400);
  const semFlag = criarAppInterna({ lista: nada, gates: nada, revisao: nada, credencial: "c" });
  const r = await semFlag.request(CAMINHO_DO_COMPROVATIVO, {
    method: "POST", headers: { "content-type": "application/json", [CABECALHO_DO_LOTE]: "c" },
    body: JSON.stringify({ tenant_id: TENANT, order_id: ORDEM, asset_id: ASSET }) });
  assert.equal(r.status, 503);
});

test("KAM-402: o lote larga a ligação antes de ler o ficheiro, e só dá os três tipos", async () => {
  for (const [tipo, sai] of [["application/pdf", true], ["text/html", false]] as const) {
    let larga = 0;
    const ligacao = {
      query: async (sql: string) => ({ rows: sql.includes("manual_confirmations") ? [{ storage_ref: "k", sha256: "s", content_type: tipo, size: 10 }] : [] }),
      release: () => void (larga += 1),
    };
    const ler = comprovativoDoLote({
      app: { connect: async () => ligacao },
      armazenamento: { get: async () => (assert.equal(larga, 1), (async function* () { yield PDF.subarray(0, 4); yield PDF.subarray(4); })()) },
    });
    const lido = await ler(TENANT, ORDEM, ASSET);
    assert.equal(lido === null, !sai);
    if (lido !== null) assert.deepEqual(Buffer.from(lido.bytes), PDF);
    assert.equal(larga, 1);
  }
});

test("KAM-402: o IBAN confere-se, com ou sem espaços, e os nomes não levam nada que não seja um nome", () => {
  assert.deepEqual(lerDados({ banco: " BFA ", titular: "Loja  da Ana, Lda.", iban: "ao36 0040 0000 6729 5030 1010 2" }), CONTA);
  for (const iban of ["AO36004000006729503010103", "PT50000201231234567890154", IBAN.slice(0, -1), "", 7]) {
    assert.equal(lerDados({ ...CONTA, iban }), "iban", String(iban));
  }
  for (const banco of ["", "B", "x".repeat(61), "BFA\u202egpj", "https://exemplo", "123", null]) {
    assert.equal(lerDados({ ...CONTA, banco }), "banco", String(banco));
  }
  assert.equal(lerDados({ ...CONTA, titular: "<b>Ana</b>" }), "titular");
  assert.equal((lerDados({ ...CONTA, titular: "Ana\nIBAN" }) as { titular: string }).titular, "Ana IBAN");
});

test("KAM-402: os dados válidos dão um código e não mudam a conta; os errados dizem porquê", async () => {
  const p = montar();
  assert.deepEqual(await (await p.gravar("", { ...CONTA, tenant_id: "outro" })).json(), { codigo: "7KQ4-M2XD" });
  assert.equal((await p.gravar("/cancelar")).status, 200);
  assert.deepEqual(p.feito, [["pedir", TENANT, CASO, CONTA], ["cancelar", TENANT]]);
  const errado = await p.gravar("", { ...CONTA, iban: "AO00" });
  assert.equal(errado.status, 400);
  assert.match(((await errado.json()) as { texto: string }).texto, /IBAN não está certo/);
  assert.equal(p.feito.length, 2);
  for (const [porta, caminho, texto] of [
    [{ pedir: async () => "paradas" as const }, "", /KAMBÁ parou/],
    [{ pedir: async () => "sem_conta" as const }, "", /não pode receber por transferência/],
    [{ cancelar: async () => false }, "/cancelar", /Não há nenhuma mudança/],
  ] as const) {
    const r = await montar({ conta: porta }).gravar(caminho, CONTA);
    assert.equal(r.status, 409);
    assert.match(((await r.json()) as { texto: string }).texto, texto);
  }
});

test("KAM-402: a página mostra a conta que vale e, da que espera, só o fim", async () => {
  const pagina = async (estado: EstadoDaConta) => (await montar({ estado }).get("/painel/conta-bancaria")).text();
  assert.match(await pagina({ actual: CONTA, pedido: null, porSms: false, foraDoNumeroDaLoja: true, esperaAte: null }), /AO36 0040 0000 6729 5030 1010 2/);
  const espera = await pagina({ actual: null, pedido: { id: PEDIDO, iban: IBAN, prazo: PRAZO, smsAte: null }, porSms: false, foraDoNumeroDaLoja: true, esperaAte: null });
  assert.match(espera, /Ainda não escreveu a conta/);
  assert.match(espera, /acaba em 0102.*11:00/);
  assert.doesNotMatch(espera, /AO36/);
  assert.match(await pagina({ actual: "sem_conta", pedido: null, porSms: false, foraDoNumeroDaLoja: true, esperaAte: null }), /não pode receber por transferência/);
  assert.doesNotMatch(await pagina({ actual: { ...CONTA, titular: "<b>x" }, pedido: null, porSms: false, foraDoNumeroDaLoja: true, esperaAte: null }), /<b>x/);
});

test("KAM-595: a quem entra com o número da loja, a página diz primeiro que mude o número do dono", async () => {
  const pagina = async (foraDoNumeroDaLoja: boolean) =>
    (await montar({ estado: { actual: null, pedido: null, porSms: false, foraDoNumeroDaLoja, esperaAte: null } }).get("/painel/conta-bancaria")).text();
  const daLoja = await pagina(false);
  assert.match(daLoja, /data-numero="da_loja".*mude primeiro o <a href="\/painel\/telefone">Número do dono<\/a>/);
  assert.ok(daLoja.indexOf("data-numero") < daLoja.indexOf('name="iban"'), "antes de escrever a conta");
  assert.doesNotMatch(await pagina(true), /data-numero/);
});

test("KAM-595: no primeiro dia depois de mudar de número, a página não dá um código que não ia servir", async () => {
  const p = montar({ estado: { actual: null, pedido: null, porSms: false, foraDoNumeroDaLoja: true, esperaAte: PRAZO } });
  const pagina = await (await p.get("/painel/conta-bancaria")).text();
  assert.match(pagina, /data-espera="numero_novo".*a partir de .*11:00/);
  assert.doesNotMatch(pagina, /name="iban"/);
});

test("KAM-616: com o número da loja, a página pede o código do SMS e não manda mudar de número", async () => {
  const pagina = async (smsAte: Date | null) =>
    (await montar({ estado: { actual: null, pedido: smsAte === null ? null : { id: PEDIDO, iban: IBAN, prazo: PRAZO, smsAte }, porSms: true, foraDoNumeroDaLoja: false, esperaAte: null } }).get("/painel/conta-bancaria")).text();
  const antes = await pagina(null);
  assert.match(antes, /data-codigo="sms"/);
  assert.match(antes, /name="iban"/);
  assert.doesNotMatch(antes, /data-numero|name="codigo"/);
  const espera = await pagina(new Date(AGORA.getTime() + 300_000));
  assert.match(espera, /acaba em 0102.*serve até .*10:05/);
  assert.match(espera, /data-caminho="\/painel\/conta-bancaria\/confirmar".*[^]*name="codigo"/);
  assert.match(espera, new RegExp(`name="pedido" value="${PEDIDO}"`));
  assert.match(espera, /O SMS diz que a conta acaba em 0102/);
  assert.match(espera, /conta-bancaria\/cancelar/);
  assert.doesNotMatch(espera, /name="iban"/);
  const passou = await pagina(AGORA);
  assert.doesNotMatch(passou, /name="codigo"|à espera/);
  assert.match(passou, /name="iban"/, "o código caducou, e a conta escreve-se outra vez");
});

test("KAM-616: o código vai com a loja e o caso da sessão, e cada recusa diz o que fazer", async () => {
  const p = montar();
  assert.deepEqual(await (await p.gravar("/confirmar", { pedido: PEDIDO, codigo: "123 456", tenant_id: "outro", telefone: "923" })).json(), {});
  assert.deepEqual(p.feito, [["confirmar", TENANT, CASO, PEDIDO, "123456"]]);
  for (const codigo of ["12345", "1234567", "abcdef", 123456, undefined]) {
    assert.equal((await p.gravar("/confirmar", { pedido: PEDIDO, codigo })).status, 409);
  }
  for (const pedido of [undefined, "", "1", 7]) {
    assert.equal(((await (await p.gravar("/confirmar", { pedido, codigo: "123456" })).json()) as { erro: string }).erro, "invalido");
  }
  assert.equal(p.feito.length, 1, "um código que não o é não gasta uma tentativa");
  assert.equal((await p.gravar("/confirmar", { codigo: "123456" }, "text/plain")).status, 400);
  assert.equal((await montar({ ligada: false }).gravar("/confirmar", { codigo: "123456" })).status, 404);
  for (const [desfecho, texto] of [
    ["errado", /não está certo/], ["invalido", /não serve para esta conta/], ["paradas", /KAMBÁ parou/],
    ["dono_recente", /menos de um dia/], ["sem_conta", /não pode receber/],
  ] as const) {
    const r = await montar({ conta: { confirmar: async () => desfecho } }).gravar("/confirmar", { pedido: PEDIDO, codigo: "123456" });
    assert.equal(r.status, 409);
    assert.match(((await r.json()) as { texto: string }).texto, texto);
  }
  for (const [desfecho, estado] of [["limite", 429], ["sms_falhou", 503]] as const) {
    assert.equal((await montar({ conta: { pedir: async () => desfecho } }).gravar("", CONTA)).status, estado);
  }
});

/** A base de ensaio: um pedido vivo de cada vez, com as regras da `0143` e da `0216`. As funções a sério medem-se no `test_transferencia.py`. */
function comSms({ noNumero = true, guarda = true, desfecho = "pedido", orcamentoDiario = 500, telefone = "+244923000111" as string | null } = {}) {
  type Pedido = { id: string; iban: string; hmac?: string };
  const base = { vivo: null as Pedido | null, conta: null as string | null, pedidos: 0, falha: false };
  const responder = (sql: string, p: readonly unknown[]): unknown => {
    switch (sql) {
      case SQL_NO_NUMERO_DA_LOJA: return { sim: noNumero };
      case SQL_CONTA_PEDIR:
        if (desfecho === "pedido") base.vivo = { id: `${(base.pedidos += 1)}`, iban: String(p[2]) };
        return { desfecho };
      case SQL_CONTA_PEDIDA: return base.vivo;
      case SQL_CONTA_SMS_GUARDAR:
        if (guarda && base.vivo?.id === p[0]) base.vivo = { ...(base.vivo as Pedido), hmac: String(p[1]) };
        return { feito: guarda };
      case SQL_CONTA_CANCELAR_ESTE:
        if (base.vivo?.id === p[1]) base.vivo = null;
        return undefined;
      case SQL_CONTA_CONFIRMAR_POR_SMS: {
        const { vivo } = base;
        if (vivo === null || vivo.id !== p[0]) return { desfecho: "invalido" };
        if (vivo.hmac !== p[1]) return { desfecho: "errado" };
        [base.conta, base.vivo] = [vivo.iban, null];
        return { desfecho: "aplicado" };
      }
      default: return undefined;
    }
  };
  const ligacao = () => {
    let antes: Pedido | null = null;
    return { release() {}, query: async (sql: string, p: readonly unknown[] = []) => {
      if (/^BEGIN/.test(sql)) antes = base.vivo;
      if (/^ROLLBACK/.test(sql)) base.vivo = antes;
      const linha = responder(sql, p);
      return { rows: linha === undefined || linha === null ? [] : [linha as Record<string, unknown>] };
    } };
  };
  const sms = new FakeSmsProvider({});
  const mandar = sms.send.bind(sms);
  sms.send = async (...a) => (base.falha ? Promise.reject(new Error("em baixo")) : mandar(...a));
  const contadores = new ContadoresEmMemoria();
  let agora = AGORA.getTime();
  const conta = contaBancariaPeloPool({ connect: async () => ligacao() }, {
    otp: (repositorio, contaQueAcabaEm) =>
      new Otp({ repositorio, contadores, provedor: new OtpPorSmsLocal({ sms, pepperDoDestino: CHAVE, contaQueAcabaEm }), chave: CHAVE, relogio: () => new Date(agora), orcamentoDiario }),
    telefoneDoCaso: async (id) => (id === CASO && telefone !== null ? new Telefone(telefone, CHAVE) : null),
    chave: CHAVE,
  });
  const codigos = () => sms.enviados.map(({ corpo }) => /KAMBA: (\d{6}) /.exec(corpo)?.[1] ?? "");
  return { conta, sms, base, codigos, passaUmMinuto: () => void (agora += 61_000) };
}

test("KAM-616: o código sai num SMS que diz o que faz e para que conta, e nunca na resposta", async () => {
  const { conta, sms, base, codigos } = comSms();
  assert.deepEqual(await conta.pedir(TENANT, CASO, CONTA), {});
  assert.match(sms.enviados[0]?.corpo ?? "", /muda a conta da sua loja para a que acaba em 0102/);
  assert.equal(sms.enviados.length, 1);
  const [codigo = ""] = codigos();
  const prefixo = `conta:${CASO}:${new Telefone("+244923000111", CHAVE).hmac.slice(0, 16)}`;
  assert.equal(base.vivo?.hmac, hmacDoCodigo(CHAVE, prefixo, codigo));
  // Outra vez dentro do mesmo minuto: não sai outro SMS, e o pedido que espera não se perde.
  assert.equal(await conta.pedir(TENANT, CASO, { ...CONTA, iban: OUTRO_IBAN }), "limite");
  assert.equal(await conta.confirmar(TENANT, CASO, "1", codigo), "aplicado");
  assert.equal(base.conta, IBAN);
});

test("KAM-616: o código de uma conta não confirma outra, mesmo que seja o último a chegar", async () => {
  const { conta, sms, base, codigos, passaUmMinuto } = comSms();
  await conta.pedir(TENANT, CASO, CONTA); // o dono, com a página aberta no pedido «1»
  passaUmMinuto();
  await conta.pedir(TENANT, CASO, { ...CONTA, iban: OUTRO_IBAN }); // outra sessão, com o cookie dele
  for (const codigo of codigos()) assert.equal(await conta.confirmar(TENANT, CASO, "1", codigo), "invalido");
  assert.equal(base.conta, null);
  assert.match(sms.enviados[1]?.corpo ?? "", new RegExp(`acaba em ${OUTRO_IBAN.slice(-4)}`), "e o SMS diz-lhe que a conta não é a dele");
});

test("KAM-616: com dois pedidos ao mesmo tempo sai um SMS, e o código dele serve", async () => {
  const { conta, base, codigos } = comSms();
  const ditos = await Promise.all([conta.pedir(TENANT, CASO, CONTA), conta.pedir(TENANT, CASO, CONTA)]);
  assert.deepEqual([ditos.filter((d) => d === "limite").length, codigos().length], [1, 1]);
  assert.equal(await conta.confirmar(TENANT, CASO, base.vivo?.id ?? "", codigos()[0] ?? ""), "aplicado");
});

test("KAM-616: com outro número o código é o do WhatsApp, e nenhum SMS sai", async () => {
  const { conta, sms, base } = comSms({ noNumero: false });
  assert.match(((await conta.pedir(TENANT, CASO, CONTA)) as { codigo: string }).codigo, /^\w{4}-\w{4}$/);
  assert.deepEqual([sms.enviados.length, base.vivo?.hmac], [0, undefined]);
});

test("KAM-616: sem o número, sem a base o aceitar ou sem o SMS sair, diz-se que falhou e nada fica por confirmar", async () => {
  const semNumero = comSms({ telefone: null });
  assert.equal(await semNumero.conta.pedir(TENANT, CASO, CONTA), "sms_falhou");
  assert.equal(await semNumero.conta.confirmar(TENANT, CASO, PEDIDO, "123456"), "invalido");
  const mudou = comSms({ guarda: false });
  assert.equal(await mudou.conta.pedir(TENANT, CASO, CONTA), "sms_falhou");
  const parada = comSms({ desfecho: "paradas" });
  assert.equal(await parada.conta.pedir(TENANT, CASO, CONTA), "paradas");
  const emBaixo = comSms();
  emBaixo.base.falha = true;
  assert.equal(await emBaixo.conta.pedir(TENANT, CASO, CONTA), "sms_falhou");
  for (const { base, sms } of [semNumero, mudou, parada, emBaixo]) assert.deepEqual([base.vivo, sms.enviados.length], [null, 0]);
});

test("KAM-616: com o orçamento do dia gasto, a culpa não é do dono e o pedido que espera fica", async () => {
  const { conta, base, passaUmMinuto } = comSms({ orcamentoDiario: 1 });
  await conta.pedir(TENANT, CASO, CONTA);
  passaUmMinuto();
  assert.equal(await conta.pedir(TENANT, CASO, { ...CONTA, iban: OUTRO_IBAN }), "sms_falhou");
  assert.equal(base.vivo?.iban, IBAN);
});

test("KAM-402: só JSON, e uma sessão revogada ou a flag desligada não gravam", async () => {
  const p = montar();
  assert.equal((await p.gravar("", CONTA, "text/plain")).status, 400);
  await p.revogacoes.revogar(SESSAO);
  assert.equal((await p.gravar("", CONTA)).status, 401);
  assert.deepEqual(p.feito, []);
  const desligada = montar({ ligada: false });
  assert.equal((await desligada.gravar("", CONTA)).status, 404);
  assert.equal((await desligada.get("/painel/conta-bancaria")).status, 404);
});

test("KAM-402: o guião mostra o código, e a recusa em texto", async () => {
  for (const [resposta, ok] of [[{ codigo: "7KQ4-M2XD" }, true], [{ texto: "Recusado." }, false]] as const) {
    const elementos: Record<string, { textContent: string; hidden: boolean }> = {
      codigo: { textContent: "", hidden: false }, novo: { textContent: "", hidden: true } };
    const saida = { textContent: "" };
    let enviar: ((ev: object) => Promise<void>) | undefined;
    const enviados: string[] = [];
    vm.runInNewContext(GUIAO_DA_CONTA, {
      document: {
        querySelectorAll: () => [{
          dataset: { caminho: "/painel/conta-bancaria" }, hidden: false,
          elements: { banco: { value: "BFA" }, titular: { value: "Ana" }, iban: { value: IBAN } },
          querySelector: (s: string) => (s === ".saida" ? saida : { disabled: false }),
          addEventListener: (_: string, f: (ev: object) => Promise<void>) => { enviar = f; },
        }],
        getElementById: (id: string) => elementos[id],
      },
      fetch: async (_: string, i: { body: string }) => (enviados.push(i.body), { ok, status: ok ? 200 : 409, json: async () => resposta }),
      window: { location: { reload: () => assert.fail("com o código à vista, a página não recarrega") } },
      JSON,
    });
    await enviar?.({ preventDefault() {} });
    assert.deepEqual(JSON.parse(enviados[0] ?? ""), { banco: "BFA", titular: "Ana", iban: IBAN });
    assert.equal(elementos["codigo"]?.textContent, ok ? "CONTA 7KQ4-M2XD" : "");
    assert.equal(elementos["novo"]?.hidden, !ok);
    assert.equal(saida.textContent, ok ? "A gravar..." : "Recusado.");
  }
});

const FAIXA = /data-receber="sem_meio"/;
const DEFINICOES = {
  "pagamento.transferencia": true, "pagamento.multicaixa_express": true,
  "pagamento.numerario_loja": false, "pagamento.numerario_entrega": false,
};

test("KAM-595: a loja que não tem por onde receber lê-o no painel, e o que fazer antes e depois de abrir", async () => {
  const canal = async (t: Troca) => (await montar({ definicoes: DEFINICOES, tem: NADA, ...t }).get("/painel/canal")).text();
  const aberta = await canal({});
  assert.match(aberta, FAIXA);
  assert.match(aberta, /Escreva a <a href="\/painel\/conta-bancaria">conta bancária/);
  assert.match(aberta, /pagamento em dinheiro nas <a href="\/painel\/definicoes">/);
  const porAbrir = await canal({ fase: "aguarda_teste" });
  assert.match(porAbrir, /A conta bancária escreve-se logo que a loja abrir/);
  assert.doesNotMatch(porAbrir, /Escreva a <a/);
  // Um meio que a plataforma não oferece não se propõe.
  assert.doesNotMatch(await canal({ definicoes: { "pagamento.transferencia": true } }), /em dinheiro/);
});

test("KAM-595: com um meio a funcionar, ou sem se conseguir ler, a página não diz que falta", async () => {
  const canal = async (t: Troca) => (await montar({ definicoes: DEFINICOES, tem: NADA, ...t }).get("/painel/canal")).text();
  for (const t of [
    { tem: { ...NADA, transferencia: true } },
    { tem: { ...NADA, transferencia: true }, definicoes: {} },
    { tem: { ...NADA, facilitador: true } },
    { definicoes: { ...DEFINICOES, "pagamento.numerario_loja": true } },
    { definicoes: { ...DEFINICOES, "pagamento.numerario_entrega": true } },
    { conta: { porOndeRecebe: () => Promise.reject(new Error("em baixo")) } },
    { ligada: false },
  ] satisfies Troca[]) {
    assert.doesNotMatch(await canal(t), FAIXA, JSON.stringify(t));
  }
  // Uma conta com o meio desligado pela loja não recebe.
  const tudo = { ...NADA, transferencia: true, facilitador: true };
  assert.match(await canal({ tem: tudo, definicoes: { "pagamento.transferencia": false, "pagamento.multicaixa_express": false } }), FAIXA);
  // E uma que a plataforma não oferece também não: só há o dinheiro, e está desligado.
  assert.match(await canal({ tem: tudo, definicoes: { "pagamento.numerario_loja": false } }), FAIXA);
});

test("KAM-595: quando o dono não o pode resolver sozinho, a página manda-o falar com a KAMBÁ", async () => {
  const dinheiro = { ...DEFINICOES, "pagamento.numerario_loja": true };
  const canal = async (t: Troca) => (await montar({ definicoes: dinheiro, ...t }).get("/painel/canal")).text();
  for (const tem of [
    { ...NADA, manual: false },
    { ...NADA, transferencia: true, suspensa: true },
  ]) {
    const pagina = await canal({ tem });
    assert.match(pagina, /não tem como receber pagamentos\. Fale com a KAMBÁ/, JSON.stringify(tem));
    assert.doesNotMatch(pagina, /Escreva a <a|Pode ligar já/);
  }
  // Por abrir, a conta ainda pode estar a caminho: não se manda ninguém falar connosco.
  const aCaminho = await canal({ tem: { ...NADA, manual: false }, fase: "aguarda_teste" });
  assert.match(aCaminho, FAIXA);
  assert.doesNotMatch(aCaminho, /Fale com a KAMBÁ/);
});

test("KAM-595: a faixa está nas três páginas por onde o dono entra", async () => {
  for (const caminho of ["/painel/dia", "/painel/encomendas", "/painel/canal"]) {
    const r = await montar({ definicoes: DEFINICOES, tem: NADA }).get(caminho);
    assert.equal(r.status, 200, caminho);
    assert.match(await r.text(), FAIXA, caminho);
  }
});

test("KAM-615: a página «Hoje» diz que falta o ponto de levantamento", async () => {
  assert.match(await (await montar({ semPontos: true }).get("/painel/dia")).text(), /data-vender="sem_ponto"/);
  assert.doesNotMatch(await (await montar().get("/painel/dia")).text(), /data-vender/);
});

test("KAM-595: antes de a loja abrir não se pede a conta, porque o código morria sem resposta", async () => {
  const p = montar({ fase: "aguarda_teste", estado: { actual: null, pedido: null, porSms: false, foraDoNumeroDaLoja: true, esperaAte: null } });
  const pagina = await (await p.get("/painel/conta-bancaria")).text();
  assert.match(pagina, /depois de a loja abrir/);
  assert.doesNotMatch(pagina, /name="iban"/);
  const r = await p.gravar("", { banco: "BAI", titular: "Ana", iban: CONTA.iban });
  assert.deepEqual([r.status, ((await r.json()) as { erro: string }).erro], [409, "por_abrir"]);
  assert.deepEqual(p.feito, []);
});
