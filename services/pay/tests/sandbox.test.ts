/**
 * O comando do pagamento simulado na sandbox (KAM-297): as duas recusas antes
 * de abrir ligacao, o `pagar` e o `cancelamento`, contra o servidor ProxyPay
 * falso e a base falsa. A base do comando e sempre a da sandbox; o transporte
 * dos ensaios troca-a pela do servidor falso, que e o unico sitio onde isso
 * acontece.
 */

import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";

import { Logger } from "@kamba/core-ts/logger";
import * as pagamentos from "@kamba/core-ts/pagamentos";

import { emitirReferencia } from "../src/emissao.ts";
import {
  BASE_DA_SANDBOX,
  type DependenciasDaSandbox,
  outcomeDoPedido,
  principal,
  rotaSemNumeros,
} from "../src/sandbox.ts";
import { PRAZO_DA_SANDBOX_MS, dependenciasReais } from "../src/sandbox_real.ts";
import { AGORA, CHAVE, ENCOMENDA, REF_DA_CHAVE, TENANT, type Montagem, montar } from "./montagem.ts";

const STAGING = { KAMBA_ENV: "staging", KAMBA_PAY_PROXYPAY_BASE: BASE_DA_SANDBOX };
const OUTRA_COBRANCA = "44444444-4444-4444-8444-444444444444";

let m: Montagem | undefined;
afterEach(async () => {
  await m?.fechar();
  m = undefined;
});

/** As dependencias do comando sobre a montagem, com o transporte a ir ao servidor falso. */
function dependencias(montagem: Montagem, chave = CHAVE): DependenciasDaSandbox {
  const fetch = pagamentos.proxypay.transporteFetch(5_000);
  return {
    transaccao: montagem.base.transaccao,
    chaves: async (ref) => {
      if (ref !== REF_DA_CHAVE) throw new Error("referencia de chave desconhecida");
      return chave;
    },
    transporte: (pedido) => fetch({ ...pedido, url: pedido.url.replace(BASE_DA_SANDBOX, montagem.servidor.base) }),
    agora: () => AGORA,
    gerarId: (() => {
      let n = 0;
      return () => `55555555-5555-4555-8555-55555555555${(n += 1)}`;
    })(),
  };
}

type Corrida = { saida: number; outcomes: string[]; linhas: Record<string, unknown>[]; texto: string };

/**
 * O comando com o *logger* do servico em modo estrito: um `outcome` que a
 * politica recusasse levantava aqui. E o que se le das linhas e o que o guiao le.
 */
async function correr(
  argv: string[],
  env: Record<string, string | undefined>,
  criar: () => DependenciasDaSandbox,
): Promise<Corrida> {
  let texto = "";
  const log = new Logger("pay", { estrito: true, destino: { write: (t: string) => (texto += t) } });
  const saida = await principal(argv, env, criar, {
    info: (outcome) => log.info({ outcome }),
    warn: (outcome) => log.warn({ outcome }),
    excepcao: (erro, outcome) => log.excepcao(erro, outcome, { outcome }),
  });
  const linhas = texto
    .split("\n")
    .filter((l) => l !== "")
    .map((l) => JSON.parse(l) as Record<string, unknown>);
  return { saida, outcomes: linhas.map((l) => String(l.outcome)), linhas, texto };
}

/** O ultimo `outcome`: o desfecho. */
const fim = (r: Corrida): string | undefined => r.outcomes[r.outcomes.length - 1];

/** Uma loja com a referencia da encomenda emitida e pagavel. */
async function comReferencia(): Promise<{ m: Montagem; referencia: string; chargeId: string }> {
  const montagem = await montar();
  const r = await emitirReferencia(montagem.base.ligacao(TENANT), TENANT, ENCOMENDA, montagem.emissao);
  if (r.tipo !== "emitida") throw new Error("a emissao nao emitiu");
  montagem.servidor.registo.length = 0;
  return { m: montagem, referencia: r.referencia, chargeId: r.chargeId };
}

const nuncaCriar = (): DependenciasDaSandbox => {
  throw new Error("as dependencias nao se criam antes das recusas");
};

describe("sandbox: recusa fora de staging, antes de abrir ligacao", () => {
  for (const ambiente of [undefined, "", "dev", "prod", "STAGING", "staging-2"]) {
    it(`KAMBA_ENV=${String(ambiente)}`, async () => {
      const r = await correr(["pagar", "--loja", TENANT], { ...STAGING, KAMBA_ENV: ambiente }, nuncaCriar);
      assert.equal(r.saida, 2);
      assert.deepEqual(r.outcomes, ["sandbox_recusado_fora_de_staging"]);
    });
  }
});

describe("sandbox: recusa fora da sandbox, antes de abrir ligacao", () => {
  for (const base of [
    undefined,
    "",
    "nao e url",
    "https://api.proxypay.co.ao",
    "http://api.sandbox.proxypay.co.ao",
    "https://api.sandbox.proxypay.co.ao:8443",
    "https://api.sandbox.proxypay.co.ao/outra",
    "https://api.sandbox.proxypay.co.ao?x=1",
    "https://api.sandbox.proxypay.co.ao.exemplo.test",
    "https://u:p@api.sandbox.proxypay.co.ao",
    "http://127.0.0.1:9",
  ]) {
    it(`KAMBA_PAY_PROXYPAY_BASE=${String(base)}`, async () => {
      for (const modo of ["pagar", "cancelamento"]) {
        const r = await correr([modo, "--loja", TENANT], { ...STAGING, KAMBA_PAY_PROXYPAY_BASE: base }, nuncaCriar);
        assert.equal(r.saida, 2);
        assert.deepEqual(r.outcomes, ["sandbox_recusado_fora_da_sandbox"]);
      }
    });
  }

  it("a sandbox com a barra final e a mesma", async () => {
    const c = await comReferencia();
    m = c.m;
    const r = await correr(
      ["pagar", "--loja", TENANT],
      { ...STAGING, KAMBA_PAY_PROXYPAY_BASE: `${BASE_DA_SANDBOX}/` },
      () => dependencias(c.m),
    );
    assert.equal(r.saida, 0);
  });
});

describe("sandbox: os argumentos", () => {
  for (const argv of [
    [],
    ["pagar"],
    ["pagar", "--loja"],
    ["pagar", "--loja", "nao-uuid"],
    ["pagar", "--cobranca", TENANT],
    ["pagar", "--loja", TENANT, "--loja", TENANT],
    ["cancelamento", "--loja", TENANT, "--cobranca", TENANT],
    ["reembolsar", "--loja", TENANT],
  ]) {
    it(`recusa ${JSON.stringify(argv)}`, async () => {
      const r = await correr(argv, STAGING, nuncaCriar);
      assert.equal(r.saida, 2);
      assert.deepEqual(r.outcomes, ["sandbox_recusado_argumentos"]);
    });
  }
});

describe("sandbox: pagar", () => {
  it("paga a unica referencia pagavel da loja, e o pagamento chega a fila", async () => {
    const c = await comReferencia();
    m = c.m;
    const r = await correr(["pagar", "--loja", TENANT], STAGING, () => dependencias(c.m));
    assert.equal(r.saida, 0);
    assert.deepEqual(r.outcomes, [
      "sandbox_cobranca_emitida",
      "sandbox_get_payments_200",
      "sandbox_post_payments_200",
      "sandbox_pagar_aceite",
    ]);
    const fila = m.servidor.fila(CHAVE);
    assert.equal(fila.length, 1);
    const pagamento = m.servidor.conta(CHAVE).pagamentos.get(fila[0] ?? "");
    assert.equal(pagamento?.reference_id, c.referencia);
    assert.equal(pagamento?.amount, "1500.00", "o montante da cobranca, em decimal2");
    assert.deepEqual(pagamento?.custom_fields, { charge: c.chargeId });
    // As linhas nao levam a chave, a referencia nem a cobranca.
    assert.ok(!r.texto.includes(CHAVE));
    assert.ok(!r.texto.includes(c.referencia));
    assert.ok(!r.texto.includes(c.chargeId));
    assert.deepEqual(r.linhas.map((l) => l.level), ["info", "info", "info", "info"]);
  });

  it("o pagamento ja na fila nao se repete (a resposta do primeiro perdeu-se)", async () => {
    const c = await comReferencia();
    m = c.m;
    assert.equal((await correr(["pagar", "--loja", TENANT], STAGING, () => dependencias(c.m))).saida, 0);
    const r = await correr(["pagar", "--loja", TENANT], STAGING, () => dependencias(c.m));
    assert.equal(r.saida, 1);
    assert.deepEqual(r.outcomes, ["sandbox_cobranca_emitida", "sandbox_get_payments_200", "sandbox_pagar_ja_na_fila"]);
    assert.equal(m.servidor.fila(CHAVE).length, 1, "um pagamento so");
  });

  it("sem referencia pagavel, ou com uma vencida: recusa, sem pedido", async () => {
    m = await montar();
    let r = await correr(["pagar", "--loja", TENANT], STAGING, () => dependencias(m as Montagem));
    assert.equal(r.saida, 2);
    assert.deepEqual(r.outcomes, ["sandbox_recusado_nenhuma_pagavel"]);
    await m.fechar();
    const c = await comReferencia();
    m = c.m;
    const depois = { ...dependencias(c.m), agora: () => AGORA + 2 * 24 * 60 * 60_000 };
    r = await correr(["pagar", "--loja", TENANT], STAGING, () => depois);
    assert.equal(r.saida, 2);
    assert.deepEqual(r.outcomes, ["sandbox_recusado_nenhuma_pagavel"]);
    assert.deepEqual(m.servidor.registo, []);
  });

  it("com duas pagaveis, pede a --cobranca", async () => {
    const c = await comReferencia();
    m = c.m;
    const primeira = m.base.estado.cobrancas.get(c.chargeId);
    assert.ok(primeira !== undefined);
    m.base.estado.cobrancas.set(OUTRA_COBRANCA, { ...primeira, id: OUTRA_COBRANCA, referencia: "100000099" });
    const r = await correr(["pagar", "--loja", TENANT], STAGING, () => dependencias(c.m));
    assert.equal(r.saida, 2);
    assert.deepEqual(r.outcomes, ["sandbox_recusado_varias_pagaveis"]);
    const nomeada = await correr(["pagar", "--loja", TENANT, "--cobranca", c.chargeId], STAGING, () => dependencias(c.m));
    assert.equal(nomeada.saida, 0);
  });

  it("a --cobranca de outra loja nao se ve", async () => {
    const c = await comReferencia();
    m = c.m;
    const r = await correr(["pagar", "--loja", TENANT, "--cobranca", OUTRA_COBRANCA], STAGING, () => dependencias(c.m));
    assert.equal(r.saida, 2);
    assert.deepEqual(r.outcomes, ["sandbox_recusado_cobranca_nao_se_ve"]);
    assert.deepEqual(m.servidor.registo, []);
  });

  it("a cobranca sem referencia nao se paga", async () => {
    const c = await comReferencia();
    m = c.m;
    const cobranca = m.base.estado.cobrancas.get(c.chargeId);
    assert.ok(cobranca !== undefined);
    (cobranca as { referencia: string | null }).referencia = null;
    const r = await correr(["pagar", "--loja", TENANT, "--cobranca", c.chargeId], STAGING, () => dependencias(c.m));
    assert.equal(r.saida, 2);
    assert.deepEqual(r.outcomes, ["sandbox_recusado_sem_referencia"]);
  });

  it("a cobranca nomeada ja cancelada no facilitador: a sandbox recusa, e a saida e 1", async () => {
    const c = await comReferencia();
    m = c.m;
    m.servidor.conta(CHAVE).referencias.delete(c.referencia);
    const r = await correr(["pagar", "--loja", TENANT, "--cobranca", c.chargeId], STAGING, () => dependencias(c.m));
    assert.equal(r.saida, 1);
    assert.deepEqual(r.outcomes, [
      "sandbox_cobranca_emitida",
      "sandbox_get_payments_200",
      "sandbox_post_payments_404",
      "sandbox_pagar_recusado",
    ]);
    assert.equal(r.linhas.at(-1)?.level, "warn");
    assert.deepEqual(m.servidor.fila(CHAVE), []);
  });

  it("a chave vazia no cofre do no: recusa, sem pedido ao facilitador", async () => {
    const c = await comReferencia();
    m = c.m;
    const r = await correr(["pagar", "--loja", TENANT], STAGING, () => dependencias(c.m, ""));
    assert.equal(r.saida, 2);
    assert.deepEqual(r.outcomes, ["sandbox_recusado_chave_vazia"]);
    assert.deepEqual(m.servidor.registo, []);
  });

  it("a loja sem conta que possa cobrar: recusa", async () => {
    m = await montar({ estadoDaConta: "credenciais_recebidas" });
    const r = await correr(["pagar", "--loja", TENANT], STAGING, () => dependencias(m as Montagem));
    assert.equal(r.saida, 2);
    assert.deepEqual(r.outcomes, ["sandbox_recusado_sem_conta"]);
  });

  it("o facilitador em baixo: a fila nao se le, e nao se paga (saida 1)", async () => {
    const c = await comReferencia();
    m = c.m;
    await m.servidor.fechar();
    const r = await correr(["pagar", "--loja", TENANT], STAGING, () => dependencias(c.m));
    assert.equal(r.saida, 1);
    assert.deepEqual(r.outcomes, ["sandbox_falhou"]);
  });

  it("o POST sem resposta: saida 1, sem estado no pedido", async () => {
    const c = await comReferencia();
    m = c.m;
    const base = dependencias(c.m);
    const semResposta: DependenciasDaSandbox = {
      ...base,
      transporte: async (pedido) => {
        if (pedido.metodo === "POST") throw new pagamentos.proxypay.ErroDeTransporte("caiu", false);
        return base.transporte(pedido);
      },
    };
    const r = await correr(["pagar", "--loja", TENANT], STAGING, () => semResposta);
    assert.equal(r.saida, 1);
    assert.deepEqual(r.outcomes, [
      "sandbox_cobranca_emitida",
      "sandbox_get_payments_200",
      "sandbox_post_payments_sem_resposta",
      "sandbox_pagar_recusado",
    ]);
  });

  it("uma falha inesperada da base: saida 1, com a classe e sem a mensagem", async () => {
    m = await montar();
    const falha = { ...dependencias(m), transaccao: async () => Promise.reject(new Error("ligacao 123456789 recusada")) };
    const r = await correr(["pagar", "--loja", TENANT], STAGING, () => falha as DependenciasDaSandbox);
    assert.equal(r.saida, 1);
    assert.deepEqual(r.outcomes, ["sandbox_falhou"]);
    assert.equal(r.linhas[0]?.error_code, "sandbox_falhou:Error");
    assert.ok(!r.texto.includes("123456789"));
  });
});

/** O transporte dos ensaios, com uma resposta trocada para os pedidos que `quais` escolhe. */
function trocar(
  base: DependenciasDaSandbox,
  quais: (pedido: pagamentos.proxypay.PedidoHttp, n: number) => boolean,
  resposta: () => Promise<pagamentos.proxypay.RespostaHttp>,
): DependenciasDaSandbox {
  let n = 0;
  return {
    ...base,
    transporte: async (pedido) => (quais(pedido, (n += 1)) ? resposta() : base.transporte(pedido)),
  };
}

const ePagamento = (p: pagamentos.proxypay.PedidoHttp): boolean =>
  p.metodo === "POST" && new URL(p.url).pathname === "/payments";
const eDeleteDeReferencia = (p: pagamentos.proxypay.PedidoHttp): boolean =>
  p.metodo === "DELETE" && new URL(p.url).pathname.startsWith("/references/");

describe("sandbox: cancelamento, a rota do cancelCharge medida com controlo", () => {
  it("o controlo paga, a cancelada recusa, e a fila fica limpa", async () => {
    m = await montar();
    const r = await correr(["cancelamento", "--loja", TENANT], STAGING, () => dependencias(m as Montagem));
    assert.equal(r.saida, 0);
    assert.deepEqual(r.outcomes, [
      "sandbox_post_reference_ids_200",
      "sandbox_put_references_204",
      "sandbox_post_reference_ids_200",
      "sandbox_put_references_204",
      "sandbox_post_payments_200",
      "sandbox_delete_references_204",
      "sandbox_delete_references_404",
      "sandbox_post_payments_404",
      "sandbox_get_payments_200",
      "sandbox_delete_payments_204",
      "sandbox_fila_limpa",
      "sandbox_cancelamento_verificado",
    ]);
    // As referencias de 1,00 Kz sao do comando, a base nao mudou, e a fila nao guarda nada.
    assert.deepEqual(m.base.consultas, ["SQL_CONTA_DA_LOJA"]);
    assert.equal(m.base.estado.cobrancas.size, 0);
    assert.deepEqual(m.servidor.fila(CHAVE), []);
  });

  for (const estado of [400, 401, 404, 415, 422]) {
    it(`o pagamento com forma errada (${estado}) nao da a rota por medida`, async () => {
      m = await montar();
      // O DELETE nao apaga nada, e o POST /payments recusa por outra razao: sem o
      // controlo, a recusa parecia a da referencia cancelada.
      let deps = trocar(dependencias(m), ePagamento, async () => ({ estado, corpo: "" }));
      deps = trocar(deps, eDeleteDeReferencia, async () => ({ estado: 204, corpo: "" }));
      const r = await correr(["cancelamento", "--loja", TENANT], STAGING, () => deps);
      assert.equal(r.saida, 1);
      assert.equal(fim(r), "sandbox_cancelamento_sem_controlo");
      assert.equal(r.outcomes.filter((o) => o.startsWith("sandbox_post_payments_")).length, 1, "a cancelada nao se paga");
    });
  }

  it("uma rota que nao cancela: o pagamento e aceite, a saida e 1, e os dois saem da fila", async () => {
    m = await montar();
    const deps = trocar(dependencias(m), eDeleteDeReferencia, async () => ({ estado: 204, corpo: "" }));
    const r = await correr(["cancelamento", "--loja", TENANT], STAGING, () => deps);
    assert.equal(r.saida, 1);
    assert.equal(fim(r), "sandbox_cancelamento_nao_cancela");
    assert.equal(r.outcomes.at(-2), "sandbox_fila_limpa");
    assert.deepEqual(m.servidor.fila(CHAVE), []);
  });

  for (const [nome, resposta] of [
    ["responde 500", async () => ({ estado: 500, corpo: "" })],
    ["nao responde", async () => Promise.reject(new pagamentos.proxypay.ErroDeTransporte("caiu", false))],
  ] as const) {
    it(`o primeiro DELETE ${nome}: nao se paga a referencia, e nao fica orfao`, async () => {
      m = await montar();
      const deps = trocar(dependencias(m), eDeleteDeReferencia, resposta);
      const r = await correr(["cancelamento", "--loja", TENANT], STAGING, () => deps);
      assert.equal(r.saida, 1);
      assert.equal(fim(r), "sandbox_cancelamento_delete_falhou");
      assert.equal(r.outcomes.filter((o) => o.startsWith("sandbox_post_payments_")).length, 1, "so o controlo");
      assert.deepEqual(m.servidor.fila(CHAVE), []);
    });
  }

  it("o DELETE aceite e o pagamento da cancelada sem resposta: por verificar", async () => {
    m = await montar();
    let pagamentosPedidos = 0;
    const deps = trocar(
      dependencias(m),
      (p) => ePagamento(p) && (pagamentosPedidos += 1) === 2,
      async () => Promise.reject(new pagamentos.proxypay.ErroDeTransporte("caiu", false)),
    );
    const r = await correr(["cancelamento", "--loja", TENANT], STAGING, () => deps);
    assert.equal(r.saida, 1);
    assert.equal(fim(r), "sandbox_cancelamento_por_verificar");
    assert.ok(r.outcomes.includes("sandbox_post_payments_sem_resposta"));
  });

  it("a fila que nao se le no fim: fila por limpar", async () => {
    m = await montar();
    const deps = trocar(
      dependencias(m),
      (p) => p.metodo === "GET" && new URL(p.url).pathname === "/payments",
      async () => ({ estado: 503, corpo: "" }),
    );
    const r = await correr(["cancelamento", "--loja", TENANT], STAGING, () => deps);
    assert.equal(r.saida, 0, "a medicao vale; a limpeza e a parte");
    assert.equal(r.outcomes.at(-2), "sandbox_fila_por_limpar");
    assert.equal(m.servidor.fila(CHAVE).length, 1);
  });
});

describe("sandbox: o que sai", () => {
  it("a rota perde os numeros", () => {
    assert.equal(rotaSemNumeros(`${BASE_DA_SANDBOX}/references/123456789`), "/references/{id}");
    assert.equal(rotaSemNumeros(`${BASE_DA_SANDBOX}/payments?n=100`), "/payments");
    assert.equal(rotaSemNumeros("nao e url"), "?");
  });

  it("o outcome de um pedido leva so as palavras da rota", () => {
    assert.equal(outcomeDoPedido({ metodo: "DELETE", rota: "/references/{id}", estado: 204 }), "sandbox_delete_references_204");
    assert.equal(outcomeDoPedido({ metodo: "POST", rota: "/payments", estado: null }), "sandbox_post_payments_sem_resposta");
    assert.equal(outcomeDoPedido({ metodo: "GET", rota: "?", estado: 200 }), "sandbox_get_rota_desconhecida_200");
    assert.equal(outcomeDoPedido({ metodo: "GET", rota: "/v2/x", estado: 200 }), "sandbox_get_rota_desconhecida_200");
  });
});

describe("sandbox: as dependencias reais", () => {
  it("nao abrem ligacao ao criar, e a chave vem do ambiente pela credenciais_ref", async () => {
    const fechar: Array<() => Promise<void>> = [];
    const deps = dependenciasReais(
      { KAMBA_PAY_DB_URL: "postgresql://ninguem@127.0.0.1:1/nenhuma", KAMBA_SECRET_PROXYPAY_API_KEY: CHAVE },
      fechar,
    );
    assert.equal(await deps.chaves(REF_DA_CHAVE), CHAVE);
    await assert.rejects(deps.transaccao(TENANT, async () => 1));
    assert.equal(fechar.length, 1);
    await Promise.all(fechar.map((f) => f()));
    assert.equal(PRAZO_DA_SANDBOX_MS, 10_000);
  });
});
