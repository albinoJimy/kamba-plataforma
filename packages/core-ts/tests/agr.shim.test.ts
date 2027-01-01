/**
 * A tradução de estados HTTP do AGR em «repete» ou «não repete» (KAM-025).
 *
 * É a única coisa do *shim* que pode errar em silêncio, e os dois erros custam
 * caro em direcções opostas: um 400 retentado gasta as seis tentativas da
 * escada — cerca de treze minutos com `concurrency` baixa — num corpo que nunca
 * melhora; um 503 **não** retentado perde uma conversa.
 *
 * Sem fila e sem AGR: o `fetch` é injectado. Quem exercita o `Worker` de
 * verdade é a *suite* do *gate* 8, e a casca está fora da medição por isso
 * (`ci/thresholds.yaml`).
 */

import assert from "node:assert/strict";
import dns from "node:dns/promises";
import { once } from "node:events";
import { createServer } from "node:http";
import net, { type AddressInfo } from "node:net";
import { describe, it } from "node:test";

import { DelayedError, UnrecoverableError } from "bullmq";

import {
  AJUSTES_DO_SHIM,
  AgrIndisponivelError,
  CABECALHO_INTERNO,
  CAMINHO_DO_TURNO,
  DESFECHOS_DO_AGR,
  ESPERA_MAXIMA_MS,
  METRICA_FALHAS,
  METRICA_JOBS,
  MetricaDesconhecidaError,
  MetricasDoShim,
  SufixoInvalidoError,
  TRANCA_DO_JOB_MS,
  abreLigacao,
  chamarOTurno,
  desfechoDe,
  resolverNoDns,
} from "../src/agr/index.ts";
import {
  ESPERA_PELA_VAGA_MS,
  type JobDoTurno,
  PRAZO_DA_VAGA_MS,
  TENTATIVAS_DO_AGR,
  avisoDaFalha,
  falhaFinal,
  linhaDaFalha,
  tratarOTurno,
} from "../src/agr/index.ts";
import { Logger, idOpaco } from "../src/logger/index.ts";

const CREDENCIAL = "credencial de teste do agr";

function respostaDe(estado: number, corpo: unknown): Response {
  return new Response(corpo === null ? null : JSON.stringify(corpo), {
    status: estado,
    headers: { "content-type": "application/json" },
  });
}

function opcoes(resposta: Response | (() => never), pedidos: unknown[] = []) {
  return {
    url: "redis://x:6379",
    agr: "http://agr:8000",
    credencial: () => CREDENCIAL,
    buscar: (async (url: string | URL | Request, init?: RequestInit) => {
      pedidos.push({ url: String(url), init });
      if (typeof resposta === "function") resposta();
      return resposta;
    }) as unknown as typeof fetch,
  };
}

describe("chamarOTurno — o pedido", () => {
  it("chama /internal/turn com a credencial no cabeçalho", async () => {
    const pedidos: Array<{ url: string; init?: RequestInit }> = [];
    await chamarOTurno(
      opcoes(respostaDe(200, { outcome: "executado" }), pedidos) as never,
      { tenant_id: "x" },
    );
    assert.equal(pedidos.length, 1);
    assert.equal(pedidos[0]?.url, `http://agr:8000${CAMINHO_DO_TURNO}`);
    assert.equal(pedidos[0]?.init?.method, "POST");
    const cabecalhos = pedidos[0]?.init?.headers as Record<string, string>;
    assert.equal(cabecalhos[CABECALHO_INTERNO], CREDENCIAL);
    assert.equal(pedidos[0]?.init?.body, JSON.stringify({ tenant_id: "x" }));
  });

  it("passa o corpo do job como veio, sem o olhar", async () => {
    // Um *shim* que validasse era uma segunda implementação do contrato do AGR,
    // a divergir. Um corpo que o AGR vai recusar passa igual.
    const pedidos: Array<{ init?: RequestInit }> = [];
    await chamarOTurno(
      opcoes(respostaDe(200, { outcome: "executado" }), pedidos) as never,
      { isto: "nao e um agent_invocation" },
    );
    assert.equal(
      pedidos[0]?.init?.body,
      JSON.stringify({ isto: "nao e um agent_invocation" }),
    );
  });

  it("lê a credencial a cada chamada, porque o segredo roda", async () => {
    let lidas = 0;
    const base = opcoes(respostaDe(200, { outcome: "executado" }));
    const comContador = { ...base, credencial: () => { lidas += 1; return CREDENCIAL; } };
    await chamarOTurno(comContador as never, {});
    await chamarOTurno(comContador as never, {});
    assert.equal(lidas, 2);
  });

  it("corta o pedido antes do lockDuration", () => {
    // Se a espera do `fetch` passasse o `lockDuration`, o BullMQ declarava o
    // *job* `stalled` com este *worker* vivo, e o turno corria duas vezes em
    // dois processos.
    assert.ok(ESPERA_MAXIMA_MS < TRANCA_DO_JOB_MS);
  });
});

describe("chamarOTurno — a tabela de estados", () => {
  it("2xx devolve o desfecho e o job completa", async () => {
    for (const outcome of DESFECHOS_DO_AGR) {
      if (outcome === "nao_autorizado" || outcome === "invocacao_invalida") continue;
      const saida = await chamarOTurno(
        opcoes(respostaDe(200, { outcome })) as never,
        {},
      );
      assert.deepEqual(saida, { desfecho: outcome, estado: 200 });
    }
  });

  it("um 200 com corpo que não é JSON não rebenta", async () => {
    const resposta = new Response("nao e json", { status: 200 });
    const saida = await chamarOTurno(opcoes(resposta) as never, {});
    assert.deepEqual(saida, { desfecho: "desconhecido", estado: 200 });
  });

  it("400 é UnrecoverableError: nenhuma retentativa conserta um corpo", async () => {
    await assert.rejects(
      () =>
        chamarOTurno(
          opcoes(respostaDe(400, { outcome: "invocacao_invalida" })) as never,
          {},
        ),
      UnrecoverableError,
    );
  });

  it("401 é UnrecoverableError, e nomeia o segredo dos dois lados", async () => {
    await assert.rejects(
      () => chamarOTurno(opcoes(respostaDe(401, { outcome: "nao_autorizado" })) as never, {}),
      (erro: Error) => {
        assert.ok(erro instanceof UnrecoverableError);
        assert.match(erro.message, /agr_internal_token/);
        return true;
      },
    );
  });

  it("401 não chega a ler o corpo", async () => {
    // Um 401 decide-se pelo estado: ler o corpo de quem nos recusou é trabalho
    // a mais sobre dados em que não confiamos.
    let lido = false;
    const resposta = new Response("{}", { status: 401 });
    Object.defineProperty(resposta, "json", {
      value: async () => {
        lido = true;
        return {};
      },
    });
    await assert.rejects(() => chamarOTurno(opcoes(resposta) as never, {}));
    assert.equal(lido, false);
  });

  it("503 devolve o job à fila", async () => {
    for (const estado of [503, 500, 502, 429]) {
      await assert.rejects(
        () => chamarOTurno(opcoes(respostaDe(estado, { outcome: "tecto_do_tenant" })) as never, {}),
        (erro: Error) => {
          assert.ok(erro instanceof AgrIndisponivelError);
          assert.ok(!(erro instanceof UnrecoverableError));
          assert.equal((erro as AgrIndisponivelError).estado, estado);
          assert.equal((erro as AgrIndisponivelError).desfecho, "tecto_do_tenant");
          return true;
        },
      );
    }
  });

  it("uma falha de rede devolve o job à fila", async () => {
    await assert.rejects(
      () =>
        chamarOTurno(
          opcoes(() => {
            throw new TypeError("fetch failed");
          }) as never,
          {},
        ),
      (erro: Error) => {
        assert.ok(erro instanceof AgrIndisponivelError);
        assert.equal((erro as AgrIndisponivelError).estado, null);
        // A mensagem diz porque é que a repetição é segura.
        assert.match(erro.message, /idempotente por turn_id/);
        return true;
      },
    );
  });

  it("os 4xx e 3xx que sobram não se retentam", async () => {
    for (const estado of [403, 404, 409, 418, 301]) {
      await assert.rejects(
        () => chamarOTurno(opcoes(respostaDe(estado, {})) as never, {}),
        UnrecoverableError,
      );
    }
  });
});

describe("a réplica de cada contacto (KAM-624)", () => {
  const ENDERECOS = ["10.42.0.57", "10.42.0.141"];
  const contacto = (n: number) => ({ thread_id: `t:${n}` });

  async function destino(n: number, enderecos: readonly string[], mudas: readonly string[] = []): Promise<string> {
    const pedidos: Array<{ url: string }> = [];
    await chamarOTurno(
      {
        ...opcoes(respostaDe(200, { outcome: "executado" }), pedidos),
        resolver: async () => enderecos,
        abre: async (e, porta) => porta === 8000 && !mudas.includes(e),
      },
      contacto(n),
    );
    assert.equal(pedidos.length, 1, "um turno, um pedido");
    return new URL(pedidos[0]!.url).host;
  }

  it("um contacto fica na mesma réplica, seja qual for a ordem do DNS, e os contactos dividem-se", async () => {
    const contas = new Map<string, number>();
    for (let n = 0; n < 200; n += 1) {
      const a = await destino(n, ENDERECOS);
      assert.equal(await destino(n, [...ENDERECOS].reverse()), a);
      contas.set(a, (contas.get(a) ?? 0) + 1);
    }
    for (const e of ENDERECOS) assert.ok((contas.get(`${e}:8000`) ?? 0) > 60, JSON.stringify([...contas]));
  });

  it("uma réplica nova só muda os contactos que passam a ser dela", async () => {
    for (let n = 0; n < 50; n += 1) {
      const antes = await destino(n, ENDERECOS);
      const depois = await destino(n, [...ENDERECOS, "10.42.0.9"]);
      assert.ok(depois === antes || depois === "10.42.0.9:8000");
    }
  });

  it("uma réplica que não abre passa o turno à outra, e sem nenhuma fica a URL como veio", async () => {
    for (let n = 0; n < 10; n += 1) {
      const minha = await destino(n, ENDERECOS);
      const outra = ENDERECOS.find((e) => `${e}:8000` !== minha);
      assert.equal(await destino(n, ENDERECOS, [minha.replace(":8000", "")]), `${outra}:8000`);
    }
    assert.equal(await destino(1, ENDERECOS, ENDERECOS), "agr:8000");
  });

  it("um endereço IPv6 vai entre parênteses rectos", async () => {
    assert.match(await destino(1, ["fd00::1", "fd00::2"]), /^\[fd00::[12]\]:8000$/);
  });

  it("com um endereço, sem nome ou sem contacto, usa a URL como veio", async () => {
    assert.equal(await destino(1, ["10.42.0.57"]), "agr:8000");
    for (const [dados, resolver] of [
      [contacto(1), async () => { throw new Error("ENOTFOUND"); }],
      [{}, async () => ENDERECOS],
    ] as const) {
      const pedidos: Array<{ url: string }> = [];
      await chamarOTurno({ ...opcoes(respostaDe(200, { outcome: "executado" }), pedidos), resolver }, dados);
      assert.equal(pedidos[0]?.url, `http://agr:8000${CAMINHO_DO_TURNO}`);
    }
  });

  it("o resolvedor de verdade pede todos os endereços, e não só o primeiro", async (t) => {
    const pedida = t.mock.method(dns, "lookup", async () => ENDERECOS.map((address) => ({ address, family: 4 })));
    assert.deepEqual(await resolverNoDns("agr"), ENDERECOS);
    assert.deepEqual(pedida.mock.calls[0]?.arguments, ["agr", { all: true }]);
  });

  it("com ligações verdadeiras, a que não escuta não perde o turno, e a muda não o prende", async (t) => {
    const servidor = createServer((_p, r) => {
      r.setHeader("content-type", "application/json");
      r.end(JSON.stringify({ outcome: "executado" }));
    }).listen(0, "127.0.0.1");
    await once(servidor, "listening");
    const { port } = servidor.address() as AddressInfo;
    try {
      for (let n = 0; n < 8; n += 1) {
        const r = await chamarOTurno(
          {
            url: "redis://x:6379",
            agr: `http://agr:${port}`,
            credencial: () => CREDENCIAL,
            resolver: async () => ["127.0.0.1", "127.0.0.2"],
          },
          contacto(n),
        );
        assert.equal(r.estado, 200);
      }
      assert.equal(await abreLigacao("127.0.0.1", port), true);
    } finally {
      servidor.closeAllConnections();
      servidor.close();
    }
    // Uma ligação que nunca abre nem falha: o que se vê de um Pod mudo.
    t.mock.method(net, "connect", () => new net.Socket());
    const inicio = Date.now();
    assert.equal(await abreLigacao("10.42.0.57", 8000), false);
    assert.ok(Date.now() - inicio < 3_000);
  });
});

describe("a linha de um turno falhado (KAM-624)", () => {
  const WAMID = "wamid.HBgMMjQ0OTIzNDU2Nzg5FQIAEhgg";

  /** A linha que sai do *logger* em modo estrito: um campo com a forma errada rebenta aqui. */
  function linha(erro: unknown, dados: unknown): Record<string, unknown> {
    let escrito = "";
    const log = new Logger("worker-canal", { destino: { write: (t: string) => { escrito += t; } }, estrito: true });
    const { codigo, campos } = linhaDaFalha(erro, dados);
    log.excepcao(erro, codigo, campos);
    return JSON.parse(escrito) as Record<string, unknown>;
  }

  it("diz o estado HTTP, a razão e o turno, sem o wamid em claro", () => {
    const l = linha(new AgrIndisponivelError(503, "http_503", "tecto_do_tenant"), { wamid: WAMID });
    assert.equal(l["error_code"], "agr_shim_http_503:AgrIndisponivelError");
    assert.equal(l["outcome"], "tecto_do_tenant");
    assert.equal(l["turn_id"], idOpaco(WAMID));
    assert.ok(!JSON.stringify(l).includes(WAMID));
  });

  it("uma recusa que não se repete também diz o estado e a razão", async () => {
    for (const [estado, outcome] of [[400, "invocacao_invalida"], [401, "nao_autorizado"], [404, "desconhecido"]] as const) {
      const erro: unknown = await chamarOTurno(opcoes(respostaDe(estado, { outcome })), {}).catch((e: unknown) => e);
      const l = linha(erro, { wamid: WAMID });
      assert.equal(l["error_code"], `agr_shim_http_${estado}:TurnoRecusadoError`);
      assert.equal(l["outcome"], outcome);
      assert.ok(falhaFinal(erro, 1, 6));
    }
  });

  it("uma falha sem resposta, um erro de outra classe e um job sem wamid também deixam linha", () => {
    assert.equal(linha(new AgrIndisponivelError(null, "TimeoutError"), null)["error_code"], "agr_shim_tempo:AgrIndisponivelError");
    assert.equal(linha(new AgrIndisponivelError(null, "TypeError"), null)["error_code"], "agr_shim_rede:AgrIndisponivelError");
    const outro = linha(new UnrecoverableError("x"), null);
    assert.equal(outro["error_code"], "agr_shim:UnrecoverableError");
    assert.ok(!("turn_id" in outro) && !("outcome" in outro));
  });
});

describe("um turno sem vaga na loja espera, e não falha (KAM-625)", () => {
  const AGORA = 1_000_000_000;
  const semVaga = { outcome: "tecto_do_tenant" };

  async function tratar(estado: number, corpo: unknown, mudar: Partial<JobDoTurno> = {}) {
    const adiado: unknown[][] = [];
    const tratados: unknown[][] = [];
    const job: JobDoTurno = {
      data: {}, timestamp: AGORA, attemptsMade: 0, attemptsStarted: 1,
      moveToDelayed: async (...a) => { adiado.push(a); }, ...mudar,
    };
    const o = { ...opcoes(respostaDe(estado, corpo)), aoTratar: (...a: unknown[]) => { tratados.push(a); } };
    const erro: unknown = await tratarOTurno(o, job, "ficha", () => AGORA).then(() => null, (e: unknown) => e);
    return { erro, adiado, tratados };
  }

  it("volta daí a um segundo sem gastar tentativa, e conta-se uma vez por turno", async () => {
    const r = await tratar(503, semVaga);
    assert.ok(r.erro instanceof DelayedError);
    assert.deepEqual(r.adiado, [[AGORA + ESPERA_PELA_VAGA_MS, "ficha"]]);
    assert.deepEqual(r.tratados, [["tecto_do_tenant", 503]]);
    const segunda = await tratar(503, semVaga, { attemptsStarted: 2 });
    assert.ok(segunda.erro instanceof DelayedError);
    assert.deepEqual(segunda.tratados, []);
  });

  it("fora do prazo segue a escada das falhas, que acaba no aviso ao cliente", async () => {
    const limite = AGORA - PRAZO_DA_VAGA_MS + ESPERA_PELA_VAGA_MS;
    assert.ok((await tratar(503, semVaga, { timestamp: limite + 1 })).erro instanceof DelayedError);
    const r = await tratar(503, semVaga, { timestamp: limite });
    assert.ok(r.erro instanceof AgrIndisponivelError);
    assert.deepEqual(r.adiado, []);
  });

  it("os outros 503 continuam a ser falhas, e o que corre completa", async () => {
    for (const outcome of ["saida_por_ligar", "grafo_nao_registado"]) {
      const r = await tratar(503, { outcome });
      assert.ok(r.erro instanceof AgrIndisponivelError);
      assert.deepEqual(r.adiado, []);
    }
    const bom = await tratar(200, { outcome: "executado" });
    assert.equal(bom.erro, null);
    assert.deepEqual(bom.tratados, [["executado", 200]]);
  });
});

describe("os ajustes do worker", () => {
  it("registam a estratégia de recuo, sem a qual um job que falha rebenta", () => {
    // «Unknown backoff strategy custom»: medido na *suite* `tests_entrada`.
    assert.equal(typeof AJUSTES_DO_SHIM.backoffStrategy, "function");
    assert.ok(AJUSTES_DO_SHIM.backoffStrategy(1) > 0);
    // A escada sobe. É a do consumidor (`docs/tecnica/06` §6.4).
    assert.ok(AJUSTES_DO_SHIM.backoffStrategy(3) > AJUSTES_DO_SHIM.backoffStrategy(1));
  });

  it("uma tentativa zero não dá atraso negativo", () => {
    assert.ok(AJUSTES_DO_SHIM.backoffStrategy(0) > 0);
  });
});

describe("desfechoDe", () => {
  it("reconhece os desfechos do AGR", () => {
    for (const outcome of DESFECHOS_DO_AGR) {
      assert.equal(desfechoDe({ outcome }), outcome);
    }
    assert.equal(desfechoDe({ outcome: "ignorado" }), "ignorado", "KAM-481");
  });

  it("o que não é um deles é `desconhecido`", () => {
    for (const corpo of [null, undefined, 1, "x", {}, { outcome: "inventado" }, []]) {
      assert.equal(desfechoDe(corpo), "desconhecido");
    }
  });
});

describe("as métricas do shim", () => {
  it("contam por desfecho e expõem no formato do Prometheus", () => {
    const metricas = new MetricasDoShim();
    metricas.contar(METRICA_JOBS, "executado", 2);
    metricas.contar(METRICA_FALHAS);
    const texto = metricas.exposicao();
    assert.match(texto, /# TYPE agr_shim_total counter/);
    assert.match(texto, /agr_shim_total\{outcome="executado"\} 2/);
    assert.match(texto, /agr_shim_failed_total 1/);
  });

  it("uma métrica sem série sai a zero, e não em falta", () => {
    // Um painel que não vê a série não distingue «não houve falhas» de «ninguém
    // mede».
    assert.match(new MetricasDoShim().exposicao(), /agr_shim_failed_total 0/);
  });

  it("recusa um identificador em etiqueta", () => {
    const metricas = new MetricasDoShim();
    for (const valor of [
      "11111111-1111-1111-1111-111111111111",
      "wamid.HBgMMjQ0OTAwMDAwMDAw",
      "11111111-1111-1111-1111-111111111111:22222222-2222-2222-2222-222222222222",
    ]) {
      assert.throws(() => metricas.contar(METRICA_JOBS, valor), SufixoInvalidoError);
    }
  });

  it("recusa uma métrica que não é do shim", () => {
    const metricas = new MetricasDoShim();
    assert.throws(
      () => metricas.contar("agr_turns_total", "executado"),
      MetricaDesconhecidaError,
    );
  });

  it("não aceita etiqueta no contador de falhas", () => {
    assert.throws(
      () => new MetricasDoShim().contar(METRICA_FALHAS, "executado"),
      SufixoInvalidoError,
    );
  });

  it("nenhuma linha exposta traz um identificador", () => {
    const metricas = new MetricasDoShim();
    for (const outcome of DESFECHOS_DO_AGR) metricas.contar(METRICA_JOBS, outcome);
    metricas.contar(METRICA_FALHAS);
    for (const linha of metricas.exposicao().split("\n")) {
      if (linha.startsWith("#") || linha === "") continue;
      assert.doesNotMatch(linha, /[0-9a-f]{8}-[0-9a-f]{4}/);
      assert.doesNotMatch(linha, /wamid/);
    }
  });

  it("repõe", () => {
    const metricas = new MetricasDoShim();
    metricas.contar(METRICA_FALHAS);
    metricas.repor();
    assert.deepEqual(metricas.ler(), {});
  });
});

describe("o turno perdido de vez avisa o cliente (KAM-343, decisao 6A)", () => {
  it("**so a ultima falha e final: as tentativas esgotadas, ou o UnrecoverableError**", () => {
    const erro = new Error("503");
    for (let feitas = 1; feitas < TENTATIVAS_DO_AGR; feitas += 1) {
      assert.equal(falhaFinal(erro, feitas, TENTATIVAS_DO_AGR), false, String(feitas));
    }
    assert.equal(falhaFinal(erro, TENTATIVAS_DO_AGR, TENTATIVAS_DO_AGR), true);
    assert.equal(falhaFinal(new UnrecoverableError("400"), 1, TENTATIVAS_DO_AGR), true);
  });

  it("**o job do aviso vai pelo `wamid`, com o tenant e a conversa, e nada mais**", () => {
    const invocacao = {
      tenant_id: "t-1",
      conversation_id: "c-1",
      wamid: "wamid.X",
      contact_id: "k-1",
      modo: "bot",
    };
    assert.deepEqual(avisoDaFalha(invocacao), {
      jobId: "assistente_falhou:wamid.X",
      carga: { tenant_id: "t-1", conversation_id: "c-1", wamid: "wamid.X" },
    });
    for (const mau of [null, "x", {}, { ...invocacao, wamid: "" }, { ...invocacao, tenant_id: 1 }]) {
      assert.equal(avisoDaFalha(mau), null, JSON.stringify(mau));
    }
  });
});
