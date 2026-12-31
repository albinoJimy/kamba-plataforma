/**
 * O arranque do consumidor recusa-se com uma subscrição de pagamento sem ordem
 * (KAM-006, critério 7).
 *
 * É a **segunda metade** do critério. A primeira é a restrição
 * `evt_subscricoes_payment_exige_ordem` da revisão 0005, que faz a base recusar
 * a configuração errada — essa tem prova em
 * `db/tests_eventos_consumo/test_consumo.py`, contra um PostgreSQL real. Esta
 * continua a valer se alguém largar a restrição, e é por isso que existem as
 * duas: uma guarda que depende da outra não é uma guarda.
 *
 * O que se exercita é a função, não o processo. Levantar o processo inteiro
 * para o ver falhar provava menos — não distinguiria «recusou por causa da
 * subscrição» de «não arrancou porque falta uma variável de ambiente» — e
 * demorava mais.
 */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { SQL_PAYMENT_SEM_ORDEM } from "@kamba/core-ts/eventos";

import { spawnSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { ESPERA_PELA_CONVERSA_MS } from "@kamba/core-ts";
import { ESPERA_MAXIMA_MS } from "@kamba/core-ts/agr";
import { ChavesDeIdentidadeEmFaltaError } from "@kamba/core-ts/identity";
import { cifrarToken } from "@kamba/core-ts/onboarding";
import { ArranqueAbortadoError, nomeDaVariavel } from "@kamba/core-ts/secrets";

import { ESPERA_DA_ENTRADA_PELA_CONVERSA_MS } from "../src/entrada.ts";
import {
  ArranqueRecusadoError,
  BaseDaGraphRecusadaError,
  SaidaSemPortasError,
  VARIAVEL_DA_BASE_DA_GRAPH,
  ambienteDoOutbound,
  criarApp,
  efeitoDoConsumidor,
  exigirOrdemNosPagamentos,
  portasDoOutbound,
  type PortasDoOutbound,
} from "../src/consumidor.ts";

/**
 * Base falsa: devolve as linhas que lhe dizem e guarda o que lhe perguntaram.
 *
 * O campo é declarado e atribuído à mão, e não por propriedade de parâmetro:
 * o `erasableSyntaxOnly` do `tsconfig.base.json` proíbe-a, porque é sintaxe
 * que o Node não consegue apagar ao correr TypeScript directamente.
 */
class BdFalsa {
  readonly instrucoes: string[] = [];
  readonly #linhas: Record<string, unknown>[];

  constructor(linhas: Record<string, unknown>[] = []) {
    this.#linhas = linhas;
  }

  async query(sql: string): Promise<{ rows: Record<string, unknown>[] }> {
    this.instrucoes.push(sql.trim());
    return { rows: this.#linhas };
  }
}

describe("as ligações do consumidor têm limites (KAM-462)", () => {
  it("a do consumo, a do envio e a da identidade; e o outbound recebe as marcas", () => {
    // O `principal` não se levanta sem base: confere-se a fonte, como o inventário do
    // `ligacoes_pg.test.ts`. O que os limites fazem está em `tests_bd/resposta.bd.test.ts`.
    // Sem os comentários: um limite comentado não é um limite.
    const fonte = readFileSync(new URL("../src/consumidor.ts", import.meta.url), "utf8").replace(/^\s*\/\/.*$/gm, "");
    const novas = [...fonte.matchAll(/new (?:pg\.)?(?:Client|Pool)\((\{[^;]*\})\);/g)].map((m) => m[1] ?? "");
    assert.equal(novas.length, 4);
    // A de operação fica de fora: não envia nem tranca, e é o reconciliador que a usa.
    const semLimites = novas.filter((n) => !/\.\.\.LIMITES_D(O_CONSUMO|O_ENVIO|A_IDENTIDADE)/.test(n));
    assert.equal(semLimites.length, 1);
    assert.match(semLimites[0] ?? "", /connectionString: urlDaOperacao,/);
    assert.match(fonte, /esperaPelaConversaMs: ESPERA_PELA_CONVERSA_MS/);
    assert.match(fonte, /^    marcas,$/m);
  });
});

describe("quanto a entrada e o HND esperam pelo turno do assistente (KAM-466)", () => {
  it("a entrada espera o que o canal espera, e o HND o mesmo que o envio", () => {
    // Como acima: o que o prazo faz está em `tests_bd/modos.bd.test.ts`.
    const fonte = (nome: string) => readFileSync(new URL(`../src/${nome}`, import.meta.url), "utf8");
    assert.match(fonte("entrada.ts"), /esperaPelaConversaMs: new EsperaPorConversa\(ESPERA_DA_ENTRADA_PELA_CONVERSA_MS, ESPERA_POR_UMA_CONVERSA_PRESA_MS\)/);
    assert.match(fonte("hnd_servidor.ts"), /esperaPelaConversaMs: ESPERA_PELA_CONVERSA_MS/);
    // O «resolvido» que esgota a espera vai para a fila; quem o repete está em `hnd_espelho.test.ts`.
    assert.match(fonte("hnd_servidor.ts"), /aoNaoResolver: async [^\n]+\n\s+await p\.fila\.enfileirar\(`modo:resolvido:\$\{handoffId\}`/);
    assert.equal(ESPERA_DA_ENTRADA_PELA_CONVERSA_MS, ESPERA_MAXIMA_MS);
    assert.ok(ESPERA_PELA_CONVERSA_MS > ESPERA_MAXIMA_MS, "acima do turno mais longo que o canal admite");
  });
});

describe("o arranque do consumidor", () => {
  it("passa quando não há subscrições de pagamento sem ordem", async () => {
    const bd = new BdFalsa([]);
    await exigirOrdemNosPagamentos(bd);
    assert.deepEqual(bd.instrucoes, [SQL_PAYMENT_SEM_ORDEM.trim()]);
  });

  it("recusa, e nomeia a subscrição culpada", async () => {
    const bd = new BdFalsa([
      { consumer: "pagamentos", tipo: "payment.confirmed" },
      { consumer: "contabilidade", tipo: "payment.failed" },
    ]);
    await assert.rejects(exigirOrdemNosPagamentos(bd), (erro: unknown) => {
      assert.ok(erro instanceof ArranqueRecusadoError);
      // Nomear importa: a mensagem é o que alguém lê às três da manhã, e
      // «arranque recusado» sem o nome da subscrição obriga a ir procurar.
      assert.match(erro.message, /pagamentos\/payment\.confirmed/);
      assert.match(erro.message, /contabilidade\/payment\.failed/);
      assert.deepEqual(erro.subscricoes, [
        "pagamentos/payment.confirmed",
        "contabilidade/payment.failed",
      ]);
      return true;
    });
  });

  it("a mensagem diz **porquê**, e não só que recusou", async () => {
    // Sem o motivo, a resposta óbvia a um arranque recusado é desligar a
    // verificação. Com ele — aplicar «paga» antes de «aguarda_pagamento» é uma
    // transição inválida — a resposta óbvia passa a ser corrigir a subscrição.
    const bd = new BdFalsa([{ consumer: "c", tipo: "payment.confirmed" }]);
    await assert.rejects(exigirOrdemNosPagamentos(bd), /transição inválida/);
  });
});

describe("o efeito do consumidor, pelo nome (KAM-224)", () => {
  const ligacaoQueNaoServe = {
    query: async () => {
      throw new Error("nao devia ser chamada");
    },
  };
  const semPortas: PortasDoOutbound = {
    meta: null,
    destinatario: null,
    tomar: async () => ligacaoQueNaoServe,
    devolver: () => {},
  };

  it("**o /metrics expoe as recusas da saida e as supressoes do guarda** (KAM-353, I1 e I3)", async () => {
    // As regras `resposta_com_janela_fechada`, `envio_desistido_pela_graph` e
    // `resposta_suprimida_sem_turno` leem estas tres; sem elas no `/metrics` do consumidor o
    // alerta nunca dispara.
    const texto = await (await criarApp().request("/metrics")).text();
    assert.match(texto, /^# TYPE outbound_window_closed_total counter$/m);
    assert.match(texto, /^outbound_refused_total\{destino="cliente"\} \d+$/m);
    assert.match(texto, /^# TYPE reply_suppressed_total counter$/m);
  });

  it("o outbound recusa arrancar sem o cliente da Meta e sem o destinatário, e nomeia os dois", () => {
    assert.throws(
      () => efeitoDoConsumidor("outbound", semPortas),
      (erro: unknown) => {
        assert.ok(erro instanceof SaidaSemPortasError);
        assert.deepEqual(erro.emFalta, ["o cliente da Meta", "o destinatario"]);
        assert.match(erro.message, /KAM-227/);
        return true;
      },
    );
  });

  it("basta faltar uma das duas para recusar", () => {
    const meta = async () => ({ enviar: async () => ({ ok: true as const, wamid: "w" }) });
    assert.throws(() => efeitoDoConsumidor("outbound", { ...semPortas, meta }), SaidaSemPortasError);
  });

  it("com as duas, o outbound tem efeito, e um evento de outro canal não toca na base", async () => {
    const efeito = efeitoDoConsumidor("outbound", {
      ...semPortas,
      meta: async () => ({ enviar: async () => ({ ok: true as const, wamid: "w" }) }),
      destinatario: async () => ({ bsuid: "AO.ENSAIOENSAIOENSAIO0001", telefone: null }),
    });
    const tenant = "3f1c2a9e-0d4b-4e55-9a7c-1b2c3d4e5f60";
    const contacto = "2b3c4d5e-6f70-4182-93a4-b5c6d7e8f901";
    const bd = new BdFalsa();
    await efeito(bd as never, {
      tipo: "agent.replied",
      tenant_id: tenant,
      payload: {
        reply_id: "0192f1c4-8c2d-7e3f-9a4b-5c6d7e8f9a0b",
        thread_id: `${tenant}:${contacto}`,
        conversation_id: "7a2b3c4d-5e6f-4a1b-8c2d-3e4f5a6b7c8d",
        contact_id: contacto,
        canal: "painel",
      },
    } as never);
    assert.deepEqual(bd.instrucoes, []);
  });

  it("os outros nomes ficam com o efeito do esqueleto, sem portas", async () => {
    const efeito = efeitoDoConsumidor("agr_vendedor", semPortas);
    const bd = new BdFalsa();
    await efeito(bd as never, {} as never);
    assert.deepEqual(bd.instrucoes, []);
  });
});

describe("as portas de produção do outbound, e o arranque em prod (KAM-227, critério 3)", () => {
  /** Uma chave versionada de ensaio, na forma do cofre: `<kid>:<base64 de 32 octetos>`. */
  const chave = (kid: string): string => `${kid}:${randomBytes(32).toString("base64")}`;
  /** O armazenamento da arte (KAM-246): configuração e as duas credenciais. */
  const armazenamento: Record<string, string> = {
    KAMBA_STORAGE_ENDPOINT: "http://sto.ensaio:8333",
    KAMBA_STORAGE_BUCKET: "kamba-ensaio",
    KAMBA_STORAGE_REGION: "ao-luanda-1",
    KAMBA_STORAGE_DESTINO_COUNTRY: "AO",
    KAMBA_STORAGE_DESTINO_PROVIDER: "seaweedfs",
    KAMBA_SECRET_STORAGE_ACCESS_KEY_ID: "id-de-ensaio",
    KAMBA_SECRET_STORAGE_SECRET_ACCESS_KEY: "segredo-de-ensaio",
  };
  const completo = (ambiente: string): Record<string, string> => ({
    KAMBA_ENV: ambiente,
    KAMBA_SECRET_KEK_TOKEN_CLIENTE: chave("t1"),
    KAMBA_SECRET_KEK_CONTACT_DEK: chave("k1"),
    ...armazenamento,
  });
  const ligacoes = {
    tomarIdentidade: async () => {
      throw new Error("o arranque nao abre ligacoes de identidade");
    },
    devolverIdentidade: () => {},
  };

  it("em staging, com o cofre completo, monta as duas portas sem abrir ligação nenhuma", async () => {
    const portas = await portasDoOutbound({ env: completo("staging"), ...ligacoes });
    assert.equal(typeof portas.meta, "function");
    assert.equal(typeof portas.destinatario, "function");
    assert.equal(typeof portas.nome, "function");
    assert.equal(typeof portas.morada, "function");
  });

  it("**em prod arranca**, com as chaves no ambiente do lançador (decisão do fundador, 2026-11-20)", async () => {
    // A medição do critério 3: o critério 9 do KAM-008 emendado deixa o
    // provedor de ambiente arrancar em `prod`, com as chaves lá.
    const portas = await portasDoOutbound({ env: completo("prod"), ...ligacoes });
    assert.equal(typeof portas.meta, "function");
    assert.equal(typeof portas.destinatario, "function");
    assert.equal(typeof portas.nome, "function");
    assert.equal(typeof portas.morada, "function");
  });

  it("em prod, sem a KEK das DEK de contacto (ausente, vazia ou mal formada), não arranca", async () => {
    // O fail-closed que ficou do critério 9 do KAM-008.
    for (const valor of [undefined, "", "   ", "k1:nao-e-base64"]) {
      const env = completo("prod");
      if (valor === undefined) delete env["KAMBA_SECRET_KEK_CONTACT_DEK"];
      else env["KAMBA_SECRET_KEK_CONTACT_DEK"] = valor;
      await assert.rejects(portasDoOutbound({ env, ...ligacoes }), (erro: unknown) => {
        if (!(erro instanceof ChavesDeIdentidadeEmFaltaError)) return false;
        assert.deepEqual(erro.refs, ["kek_contact_dek"]);
        return true;
      });
    }
  });

  it("em prod, o pepper do HMAC não é pedido: o outbound só lê endpoints", async () => {
    const env = completo("prod");
    assert.equal(env["KAMBA_SECRET_PEPPER_CONTACT_HMAC"], undefined);
    await portasDoOutbound({ env, ...ligacoes });
  });

  it("sem a kek_token_cliente o arranque aborta, e nomeia o segredo", async () => {
    const env = completo("prod");
    delete env["KAMBA_SECRET_KEK_TOKEN_CLIENTE"];
    await assert.rejects(portasDoOutbound({ env, ...ligacoes }), (erro: unknown) => {
      assert.ok(erro instanceof ArranqueAbortadoError);
      assert.match(erro.message, /kek_token_cliente/);
      return true;
    });
  });

  it("em dev a kek_token_cliente não é obrigatória, como no inventário", async () => {
    const env = completo("dev");
    delete env["KAMBA_SECRET_KEK_TOKEN_CLIENTE"];
    const portas = await portasDoOutbound({ env, ...ligacoes });
    assert.equal(typeof portas.meta, "function");
  });

  it("KAM-246: com o armazenamento, monta o leitor da arte", async () => {
    const portas = await portasDoOutbound({ env: completo("prod"), ...ligacoes });
    assert.equal(typeof portas.arte, "function");
  });

  it("KAM-246: em staging e prod, sem uma credencial do armazenamento, o arranque aborta e nomeia-a", async () => {
    for (const ambiente of ["staging", "prod"]) {
      for (const ref of ["STORAGE_ACCESS_KEY_ID", "STORAGE_SECRET_ACCESS_KEY"]) {
        const env = completo(ambiente);
        delete env[`KAMBA_SECRET_${ref}`];
        await assert.rejects(portasDoOutbound({ env, ...ligacoes }), (erro: unknown) => {
          assert.ok(erro instanceof ArranqueAbortadoError);
          assert.match(erro.message, new RegExp(ref.toLowerCase()));
          return true;
        });
      }
    }
  });

  it("KAM-246: em staging e prod, sem a configuração do armazenamento, o arranque aborta", async () => {
    for (const ambiente of ["staging", "prod"]) {
      const env = completo(ambiente);
      delete env["KAMBA_STORAGE_ENDPOINT"];
      await assert.rejects(portasDoOutbound({ env, ...ligacoes }), (erro: unknown) => {
        assert.ok(erro instanceof ArranqueAbortadoError);
        assert.match(erro.message, /armazenamento da arte.*KAMBA_STORAGE_ENDPOINT/);
        return true;
      });
    }
  });

  it("KAM-246: em dev arranca sem o armazenamento, e sem leitor da arte", async () => {
    const env = completo("dev");
    for (const nome of Object.keys(armazenamento)) delete env[nome];
    const portas = await portasDoOutbound({ env, ...ligacoes });
    assert.equal(portas.arte, null);
  });

  it("o ambiente não tem omissão: ausente ou desconhecido recusa", () => {
    assert.throws(() => ambienteDoOutbound({}), /KAMBA_ENV/);
    assert.throws(() => ambienteDoOutbound({ KAMBA_ENV: "producao" }), /KAMBA_ENV/);
    assert.equal(ambienteDoOutbound({ KAMBA_ENV: "prod" }), "prod");
  });

  describe("a base da Graph (KAM-265)", () => {
    const recusa = (erro: unknown): boolean => {
      assert.ok(erro instanceof BaseDaGraphRecusadaError);
      assert.match(erro.message, /KAMBA_META_GRAPH_BASE/);
      return true;
    };

    it("**em staging e prod, definida recusa o arranque, com que valor for**", async () => {
      for (const ambiente of ["staging", "prod"]) {
        for (const valor of ["http://graph.ensaio", "https://graph.facebook.com", "", "  ", "nao e um url"]) {
          const env = { ...completo(ambiente), [VARIAVEL_DA_BASE_DA_GRAPH]: valor };
          assert.throws(() => ambienteDoOutbound(env), recusa);
          await assert.rejects(portasDoOutbound({ env, ...ligacoes }), (erro: unknown) => {
            assert.ok(!(valor.trim() !== "" && (erro as Error).message.includes(valor)), "a mensagem leva o valor");
            return recusa(erro);
          });
        }
      }
    });

    it("em dev, um valor vazio ou que não é uma origem recusa, e não cai na Graph real", async () => {
      for (const valor of [
        "", "  ", "graph-falso:3026", "ftp://graph-falso", "http://graph-falso:3026/v23.0",
        "http://graph-falso:3026/?a=b", "http://graph-falso:3026/#a", "http://u:p@graph-falso:3026",
      ]) {
        const env = { ...completo("dev"), [VARIAVEL_DA_BASE_DA_GRAPH]: valor };
        await assert.rejects(portasDoOutbound({ env, ...ligacoes }), recusa, valor);
      }
    });

    it("**o processo sai com 1 e o registo nomeia a variável**, antes de abrir a base", () => {
      for (const [ambiente, valor] of [["staging", "http://graph.ensaio"], ["prod", ""], ["dev", "graph-falso"]] as const) {
        const { status, stdout, stderr } = spawnSync(
          process.execPath,
          [fileURLToPath(new URL("../src/consumidor.ts", import.meta.url))],
          {
            // Só isto: sem os URL da base, que o processo exigiria a seguir.
            env: { PATH: process.env["PATH"], KAMBA_CONSUMER: "outbound", KAMBA_ENV: ambiente, [VARIAVEL_DA_BASE_DA_GRAPH]: valor },
            encoding: "utf8",
            timeout: 60_000,
          },
        );
        assert.equal(status, 1, stderr);
        assert.match(stdout + stderr, /arranque_recusado/);
        assert.match(stdout + stderr, /KAMBA_META_GRAPH_BASE/);
      }
    });

    /** O que a porta do canal pede à Graph: os URL que o `fetch` recebeu, com a base do ambiente. */
    async function urlDoEnvio(ambiente: string, base?: string): Promise<{ url: string; autorizacao: string }> {
      const tenant = "00000000-0000-4000-8000-000000000265";
      const ref = `meta_client_token/${randomBytes(16).toString("hex")}`;
      const kek = randomBytes(32).toString("base64");
      const env: Record<string, string> = {
        ...completo(ambiente),
        KAMBA_SECRET_KEK_TOKEN_CLIENTE: `t1:${kek}`,
        [nomeDaVariavel(ref)]: cifrarToken(kek, "t1", tenant, "token-de-ensaio-kam265"),
        ...(base === undefined ? {} : { [VARIAVEL_DA_BASE_DA_GRAPH]: base }),
      };
      const portas = await portasDoOutbound({ env, ...ligacoes });
      const ligacao = {
        query: async (sql: string) => ({ rows: sql.includes("tenant_channels") ? [{ token_ref: ref }] : [] }),
      };
      // O `fetch` global antes de se montar o cliente, que o guarda: nada sai daqui.
      const original = globalThis.fetch;
      const vistos: { url: string; autorizacao: string }[] = [];
      globalThis.fetch = (async (url: string, init: RequestInit) => {
        vistos.push({ url, autorizacao: (init.headers as Record<string, string>)["authorization"] ?? "" });
        return new Response(JSON.stringify({ messages: [{ id: "wamid.ensaio" }] }), { status: 200 });
      }) as typeof fetch;
      try {
        const cliente = await portas.meta(ligacao as unknown as Parameters<typeof portas.meta>[0], {
          tenantId: tenant,
          channelId: "00000000-0000-4000-8000-000000000001",
          phoneNumberId: "100000000000265",
        });
        const r = await cliente.enviar("100000000000265", { bsuid: "AO.ENSAIO", telefone: null }, { tipo: "texto", texto: "ola" });
        assert.equal(r.ok, true);
      } finally {
        globalThis.fetch = original;
      }
      assert.equal(vistos.length, 1);
      return vistos[0]!;
    }

    it("**sem a variável, os três ambientes vão à Graph real, como hoje**", async () => {
      for (const ambiente of ["dev", "staging", "prod"]) {
        const { url } = await urlDoEnvio(ambiente);
        assert.equal(new URL(url).origin, "https://graph.facebook.com", ambiente);
      }
    });

    it("em dev, com a variável, o envio vai para ela", async () => {
      for (const base of ["http://graph-falso:3026", "http://graph-falso:3026/"]) {
        assert.deepEqual(await urlDoEnvio("dev", base), {
          url: "http://graph-falso:3026/v23.0/100000000000265/messages",
          autorizacao: "Bearer token-de-ensaio-kam265",
        });
      }
    });
  });
});
