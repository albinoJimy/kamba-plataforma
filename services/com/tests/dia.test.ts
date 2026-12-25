/**
 * O painel do dia (KAM-410): o que se decide sem base.
 *
 * As contagens, a fila e o isolamento correm no processo real, contra a base, em
 * `db/tests_entrada/test_painel_do_dia.py`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { ler } from "../src/api/dia.ts";
import type { DependenciasDaApi } from "../src/api/comum.ts";
import { ACCOES_DO_DIA, accaoSeguinte, inicioDoDiaDeLuanda, operacoesDoDia, type AccaoDoDia, type PontoDaEncomenda } from "../src/dia/index.ts";

const UUID = "7c1d5e3a-2b4f-4a6c-8d0e-1f2a3b4c5d6e";
const ctx = (kind: string) => ({ tenantId: UUID, actor: { kind, id: UUID }, traceId: "t" }) as never;

/** Uma encomenda paga, por começar, numa loja que confere. */
const ponto = (muda: Partial<PontoDaEncomenda>): PontoDaEncomenda => ({
  aConfirmar: false,
  faltaAlguem: null,
  paradas: false,
  paga: true,
  meioPagamento: "transferencia_manual",
  prepara: true,
  preparacao: null,
  comFalta: false,
  conferencia: true,
  entrega: null,
  cancelamentoPedido: false,
  ...muda,
});

test("o dia e o de Luanda: comeca as 23:00 UTC da vespera", () => {
  const inicio = (iso: string) => inicioDoDiaDeLuanda(new Date(iso)).toISOString();
  assert.equal(inicio("2026-12-25T22:59:59.999Z"), "2026-12-24T23:00:00.000Z");
  assert.equal(inicio("2026-12-25T23:00:00.000Z"), "2026-12-25T23:00:00.000Z");
  assert.equal(inicio("2026-12-25T00:30:00.000Z"), "2026-12-24T23:00:00.000Z");
});

test("cada encomenda tem um passo, e so um", () => {
  const casos: [Partial<PontoDaEncomenda>, AccaoDoDia][] = [
    [{}, "comecar"],
    [{ preparacao: "em_preparacao" }, "conferir"],
    [{ preparacao: "em_preparacao", conferencia: false }, "dar_por_pronta"],
    [{ preparacao: "em_conferencia" }, "dar_por_pronta"],
    [{ preparacao: "pronta" }, "entregar"],
    [{ preparacao: "em_preparacao", comFalta: true }, "resolver_falta"],
    // Em dinheiro na loja prepara-se primeiro, e recebe-se ao balcão.
    [{ paga: false, meioPagamento: "numerario_loja" }, "comecar"],
    [{ paga: false, meioPagamento: "numerario_loja", preparacao: "pronta" }, "confirmar_pagamento"],
    [{ paga: false, meioPagamento: "numerario_entrega", preparacao: "pronta" }, "entregar"],
    [{ paga: false, meioPagamento: "numerario_loja", preparacao: "pronta", aConfirmar: true, faltaAlguem: "exige_segunda" }, "esperar_segunda_pessoa"],
    // O dinheiro que o dono pode confirmar vai à frente da preparação.
    [{ paga: false, aConfirmar: true, preparacao: "em_preparacao" }, "confirmar_pagamento"],
    [{ paga: false, aConfirmar: true, prepara: false }, "confirmar_pagamento"],
    // O que só se espera não tapa o que se pode fazer.
    [{ paga: false, aConfirmar: true, prepara: false, faltaAlguem: "exige_segunda" }, "esperar_segunda_pessoa"],
    [{ paga: false, aConfirmar: true, prepara: false, faltaAlguem: "retem" }, "esperar_verificacao"],
    [{ paga: false, aConfirmar: true, faltaAlguem: "exige_segunda" }, "comecar"],
    // KAM-495: com as confirmações paradas, ninguém da loja confirma, e o resto segue.
    [{ paga: false, aConfirmar: true, prepara: false, paradas: true }, "confirmacoes_paradas"],
    [{ paga: false, aConfirmar: true, prepara: false, paradas: true, faltaAlguem: "exige_segunda" }, "confirmacoes_paradas"],
    [{ paga: false, preparacao: "pronta", entrega: "entregue", paradas: true }, "confirmacoes_paradas"],
    [{ paradas: true }, "comecar"],
    // KAM-399: com o cancelamento por responder, a base não a deixa sair.
    [{ preparacao: "pronta", cancelamentoPedido: true }, "responder_cancelamento"],
    [{ prepara: false, entrega: "falhada", cancelamentoPedido: true }, "responder_cancelamento"],
    // KAM-408: o que já saiu. Na rua, o dinheiro vem com quem a levou.
    [{ prepara: false, entrega: "em_transito" }, "dizer_como_correu"],
    [{ paga: false, aConfirmar: true, preparacao: "pronta", entrega: "em_transito" }, "dizer_como_correu"],
    [{ prepara: false, entrega: "falhada" }, "voltar_a_entregar"],
    [{ paga: false, preparacao: "pronta", entrega: "falhada" }, "voltar_a_entregar"],
    [{ paga: false, aConfirmar: true, preparacao: "pronta", entrega: "falhada" }, "confirmar_pagamento"],
    // Mudou de meio depois de falhar: só volta a sair paga.
    [{ paga: false, aConfirmar: true, prepara: false, entrega: "falhada", faltaAlguem: "retem" }, "esperar_verificacao"],
    [{ paga: false, preparacao: "pronta", entrega: "entregue" }, "confirmar_pagamento"],
    [{ paga: false, preparacao: "pronta", entrega: "entregue", aConfirmar: true, faltaAlguem: "exige_segunda" }, "esperar_segunda_pessoa"],
    [{ preparacao: "pronta", entrega: "entregue" }, "fechar_entrega"],
  ];
  for (const [muda, accao] of casos) assert.equal(accaoSeguinte(ponto(muda)), accao, JSON.stringify(muda));
  assert.deepEqual([...new Set(casos.map(([, a]) => a))].sort(), [...ACCOES_DO_DIA].sort());
});

test("com a flag desligada a rota responde que nao existe", async () => {
  assert.deepEqual(await ler(ctx("dono"), {}, {} as DependenciasDaApi), { tipo: "erro", erro: "NOT_IMPLEMENTED" });
});

test("so o dono e o ops leem o dia, e os outros nem chegam a base", async () => {
  let ligacoes = 0;
  const dia = operacoesDoDia((async () => (ligacoes++, {})) as never, true, true);
  for (const kind of ["agente", "sistema"]) {
    assert.deepEqual(await dia.ler(ctx(kind)), { tipo: "erro", erro: "VALIDATION_ERROR" }, kind);
  }
  assert.equal(ligacoes, 0);
  for (const kind of ["dono", "ops"]) assert.equal((await dia.ler(ctx(kind))).tipo, "ok", kind);
  assert.equal(ligacoes, 2);
});
