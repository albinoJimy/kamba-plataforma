/**
 * O nome que fica por rever, do lado do lote e contra a base (KAM-503): a volta abre o caso, aplica o que uma pessoa
 * decidiu e emite o evento que avisa o dono. A decisão pela consola está em
 * `db/tests_pagamentos/test_uma_pessoa_decide_o_nome.py`.
 */

import assert from "node:assert/strict";
import { randomBytes, randomUUID } from "node:crypto";
import { after, before, beforeEach, describe, it } from "node:test";

import type pg from "pg";

import { efeitosDoLote, montarProcesso } from "../../../services/onboarding-web/src/lote/processo.ts";
import { SQL_NOMES_SEM_CASO, emitirNomeRevisto, type ClienteSql, type ConjuntoSql } from "../src/revisao/index.ts";
import { politicaCorrente } from "../src/screening/index.ts";
import { criarTenant, ligar, poolDe } from "./apoio.ts";

const VERSAO = politicaCorrente().versao;

describe("os nomes por rever contra a base (KAM-503)", () => {
  let admin: pg.Client;
  let lote: pg.Pool;
  let app: pg.Pool;
  let tenant: string;
  const todas: string[] = [];

  const montar = () =>
    montarProcesso({
      lote,
      app,
      efeitos: efeitosDoLote(lote as unknown as ConjuntoSql, { carenciaMs: 0 }),
      log: { warn: () => {} },
      limite: 500,
    }).ciclo;

  /** Uma decisão do motor sobre o nome que o produto tem agora. */
  const decidir = (sku: string, decisao: string, versao = VERSAO, regras = "{classificador_condicional}") =>
    admin.query(
      `INSERT INTO platform.screening_decision
         (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, versao_politica, origem, conteudo_sha256)
       SELECT o.tenant_id, 'produto', o.sku, $3, $5::text[], $4, 'llm', platform.conteudo_sha256_do_produto('moda', o.nome)
         FROM platform.offer_terms o WHERE o.tenant_id = $1 AND o.sku = $2`,
      [tenant, sku, decisao, versao, regras],
    );
  const produto = (sku: string, nome: string) =>
    admin.query(
      `INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, estado)
       VALUES ($1, $2, $3, 'fixo', 100000, 'rascunho')`,
      [tenant, sku, nome],
    );
  const vista = async () =>
    (
      await lote.query<{ sku: string; caso_id: string | null; caso_estado: string | null; parado: boolean }>(
        "SELECT sku, caso_id::text, caso_estado, parado FROM platform.v_nomes_por_rever WHERE tenant_id = $1 ORDER BY sku",
        [tenant],
      )
    ).rows;
  /** Os que a volta seguinte abria nesta loja. Pela fonte: o processo corre com a biblioteca já compilada. */
  const porAbrir = async () =>
    (await lote.query<{ tenant_id: string }>(SQL_NOMES_SEM_CASO, [500, VERSAO])).rows.filter((x) => x.tenant_id === tenant).length;
  const publicavel = async (sku: string) =>
    (
      await admin.query<{ m: string | null }>(
        "SELECT platform.oferta_publicavel(tenant_id, sku, nome) AS m FROM platform.offer_terms WHERE tenant_id = $1 AND sku = $2",
        [tenant, sku],
      )
    ).rows[0]!.m;
  const eventos = async () =>
    (
      await admin.query<{ payload: unknown }>(
        `SELECT envelope -> 'payload' AS payload FROM platform.events_outbox
          WHERE tenant_id = $1 AND tipo = 'catalog.name_reviewed' ORDER BY id`,
        [tenant],
      )
    ).rows.map((x) => x.payload);
  /** O que a `revisao_nome_decidir` deixa. */
  async function pessoa(sku: string, decisao: "aprovar" | "rejeitar", ha = "0 minutes"): Promise<void> {
    const caso = (await vista()).find((x) => x.sku === sku)!.caso_id;
    await admin.query(
      `INSERT INTO platform.review_decision_log (case_id, tenant_id, revisor_id, decisao, regra, em)
       VALUES ($1, $2, $3, $4, 'visto por uma pessoa', now() - $5::interval)`,
      [caso, tenant, randomUUID(), decisao, ha],
    );
    await admin.query("UPDATE platform.review_case SET estado = 'decidido', efeito_pendente_at = now() WHERE id = $1", [caso]);
  }

  before(async () => {
    admin = await ligar("admin");
    lote = poolDe("batch", 5);
    app = poolDe("app", 5);
  });
  beforeEach(async () => {
    tenant = await criarTenant(admin, "nomes");
    todas.push(tenant);
    await admin.query(
      `INSERT INTO platform.screening_decision
         (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, versao_politica, origem, conteudo_sha256)
       VALUES ($1, 'categoria', 'moda', 'permitida', '{}', '1.0.0+ensaio', 'regra', $2)`,
      [tenant, randomBytes(32)],
    );
  });
  after(async () => {
    await admin.query("UPDATE platform.offer_terms SET estado = 'arquivado' WHERE tenant_id = ANY($1::uuid[])", [todas]);
    await Promise.all([admin.end(), lote.end(), app.end()]);
  });

  it("só o que espera por uma pessoa abre caso, e a segunda volta não abre outro", async () => {
    for (const [sku, nome] of [["duvida", "Faca de mato"], ["bom", "Saia"], ["mau", "Vinho"], ["por-ler", "Blusa"]] as const) {
      await produto(sku, nome);
    }
    await decidir("duvida", "condicional");
    await decidir("bom", "permitida");
    await decidir("mau", "bloqueada", VERSAO, "{alcool}");
    await decidir("por-ler", "condicional", VERSAO, "{classificador_indisponivel}");
    assert.deepEqual((await vista()).map((x) => [x.sku, x.caso_id]), [["duvida", null]]);
    const ciclo = montar();
    assert.ok((await ciclo.correr()).nomes >= 1);
    const aberto = await vista();
    assert.deepEqual(aberto.map((x) => [x.sku, x.caso_estado, x.parado]), [["duvida", "aberto", false]]);
    assert.equal((await ciclo.correr()).nomes, 0);
    assert.deepEqual(await vista(), aberto);
  });

  it("aprovado: o nome já se pode publicar, sai um evento, e a volta seguinte não repete nada", async () => {
    await produto("a", "Faca de mato");
    await decidir("a", "condicional");
    const ciclo = montar();
    await ciclo.correr();
    await pessoa("a", "aprovar");
    assert.equal(await publicavel("a"), "por_rever");
    await ciclo.correr();
    assert.equal(await publicavel("a"), null);
    assert.deepEqual(await eventos(), [{ sku: "a", decisao: "permitida" }]);
    assert.deepEqual(await vista(), []);
    // O motor volta a achar o mesmo: a decisão da pessoa continua, e nenhum caso novo se abre.
    await decidir("a", "condicional");
    await ciclo.correr();
    assert.equal(await publicavel("a"), null);
    assert.equal((await eventos()).length, 1);
  });

  it("recusado: fica fora da venda, e o evento di-lo", async () => {
    await produto("a", "Faca de mato");
    await decidir("a", "condicional");
    const ciclo = montar();
    await ciclo.correr();
    await pessoa("a", "rejeitar");
    await ciclo.correr();
    assert.equal(await publicavel("a"), "bloqueada");
    assert.deepEqual(await eventos(), [{ sku: "a", decisao: "bloqueada" }]);
    assert.deepEqual(await vista(), []);
  });

  it("outro nome é outro caso, dois produtos com o mesmo nome são dois, e um produto à venda não entra", async () => {
    await produto("a", "Faca de mato");
    await produto("b", "Faca de mato");
    for (const sku of ["a", "b"]) await decidir(sku, "condicional");
    const ciclo = montar();
    await ciclo.correr();
    const antes = await vista();
    assert.equal(new Set(antes.map((x) => x.caso_id)).size, 2);
    await admin.query("UPDATE platform.offer_terms SET nome = 'Canivete' WHERE tenant_id = $1 AND sku = 'a'", [tenant]);
    assert.deepEqual((await vista()).map((x) => x.sku), ["b"], "um nome que ninguém leu não é uma dúvida");
    await decidir("a", "condicional");
    await ciclo.correr();
    const depois = await vista();
    assert.equal(depois.length, 2);
    assert.notEqual(depois[0]!.caso_id, antes[0]!.caso_id);
    await admin.query("UPDATE platform.offer_terms SET estado = 'arquivado' WHERE tenant_id = $1 AND sku = 'b'", [tenant]);
    assert.deepEqual((await vista()).map((x) => x.sku), ["a"]);
  });

  it("conta como parado o que ninguém abriu, decidiu ou aplicou a tempo", async () => {
    await produto("a", "Faca de mato");
    await admin.query(
      `INSERT INTO platform.screening_decision
         (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, versao_politica, origem, conteudo_sha256, criado_at)
       VALUES ($1, 'produto', 'a', 'condicional', '{classificador_condicional}', $2, 'llm',
               platform.conteudo_sha256_do_produto('moda', 'Faca de mato'), now() - interval '61 minutes')`,
      [tenant, VERSAO],
    );
    const parado = async () => (await vista())[0]!.parado;
    assert.equal(await parado(), true, "sem caso há mais de uma hora");
    const ciclo = montar();
    await ciclo.correr();
    assert.equal(await parado(), false);
    await admin.query("UPDATE platform.review_case SET fila_at = now() - interval '3 days', sla_alerta_at = now() - interval '1 second' WHERE tenant_id = $1", [tenant]);
    assert.equal(await parado(), true, "por decidir para lá do prazo");
    await ciclo.correr();
    assert.match(ciclo.metricas.exposicao(), /^review_nomes_parados [1-9]/m);
    await pessoa("a", "aprovar", "50 minutes");
    assert.equal(await parado(), false, "decidido há menos de uma hora");
    await produto("b", "Canivete");
    await decidir("b", "condicional");
    await ciclo.correr();
    await pessoa("b", "aprovar", "61 minutes");
    assert.deepEqual((await vista()).map((x) => [x.sku, x.parado]), [["b", true]], "o do a já se aplicou; o do b ficou por aplicar");
  });

  it("um caso que passou a quota do dia só conta como parado três dias depois", async () => {
    await produto("a", "Faca de mato");
    await decidir("a", "condicional");
    for (const [dias, parado] of [[2, false], [4, true]] as const) {
      await admin.query("DELETE FROM platform.review_case WHERE tenant_id = $1", [tenant]);
      await admin.query(
        `INSERT INTO platform.review_case (tenant_id, tipo, motivo_codigo, motivo_interno, motivo_publico, evidencias, estado,
                                           prioridade, criado_at, fila_at, sla_due_at, sla_alerta_at)
         SELECT tenant_id, 'catalogo', chave, 'x', 'categoria_nao_permitida', '[]', 'em_triagem_automatica', 5,
                now() - make_interval(days => $2), now(), now(), now() FROM platform.v_nomes_por_rever WHERE tenant_id = $1`,
        [tenant, dias],
      );
      assert.equal((await vista())[0]!.parado, parado, `há ${dias} dias`);
    }
  });

  it("um ficheiro com muitas dúvidas entra aos poucos, sem encher a triagem nem dar alerta por isso", async () => {
    for (let i = 0; i < 45; i++) {
      await produto(`p${i}`, `Faca ${i}`);
      await decidir(`p${i}`, "condicional");
    }
    const estados = async () => {
      const conta: Record<string, number> = {};
      for (const x of await vista()) conta[x.caso_estado ?? "sem caso"] = (conta[x.caso_estado ?? "sem caso"] ?? 0) + 1;
      return conta;
    };
    assert.equal(await porAbrir(), 20);
    const ciclo = montar();
    await ciclo.correr();
    assert.deepEqual(await estados(), { aberto: 20, "sem caso": 25 });
    await ciclo.correr();
    assert.deepEqual(await estados(), { aberto: 20, em_triagem_automatica: 20, "sem caso": 5 });
    assert.equal(await porAbrir(), 0, "com casos na triagem, a loja espera");
    assert.equal((await ciclo.correr()).nomes, 0);
    // Os cinco têm mais de uma hora e contam pelo prazo da triagem.
    await admin.query("SET session_replication_role = replica");
    await admin.query("UPDATE platform.screening_decision SET criado_at = criado_at - interval '2 hours' WHERE tenant_id = $1", [tenant]);
    await admin.query("SET session_replication_role = DEFAULT");
    assert.deepEqual((await vista()).filter((x) => x.parado), []);
  });

  it("um nome lido com a política antiga não abre caso: a releitura lê-o primeiro", async () => {
    await produto("a", "Faca de mato");
    await decidir("a", "condicional", "0.0.1+antiga");
    const ciclo = montar();
    await ciclo.correr();
    assert.deepEqual((await vista()).map((x) => x.caso_id), [null]);
    assert.equal(await porAbrir(), 0);
    await decidir("a", "condicional");
    await ciclo.correr();
    assert.deepEqual((await vista()).map((x) => x.caso_estado), ["aberto"]);
  });

  it("um código com a forma de um telefone não impede a decisão de se aplicar", async () => {
    await produto("244923456789", "Faca de mato");
    await decidir("244923456789", "condicional");
    const ciclo = montar();
    await ciclo.correr();
    await pessoa("244923456789", "aprovar");
    await ciclo.correr();
    assert.equal(await publicavel("244923456789"), null);
    assert.deepEqual(await eventos(), []);
    await emitirNomeRevisto(lote as unknown as ClienteSql, { tenantId: tenant, sku: "244923456789", decisao: "permitida" });
  });
});
