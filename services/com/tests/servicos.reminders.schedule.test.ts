/**
 * Quando sai o lembrete de uma marcação, com relógio dado (KAM-048, critério 1;
 * antecedência por loja e fila na base desde o KAM-438).
 *
 * A outra metade do critério 4 — reverificar a marcação no disparo — está em
 * `servicos.reminders.deliver.test.ts`, e a fila em `lembretes.volta.test.ts`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { ANTECEDENCIA_DO_LEMBRETE } from "@kamba/core-ts/definicoes";

import { ESTADOS, type Estado } from "../src/servicos/index.ts";
import { ESTADO_QUE_LEMBRA, MINIMO_PARA_ENVIO_MS, agendamentoDaMarcacao } from "../src/servicos/reminders/index.ts";

const HORA = 60 * 60 * 1_000;
const DIA = 24 * HORA;
/** `2026-11-10T09:00:00Z` — a marcação de referência. */
const INICIO = "2026-11-10T09:00:00.000Z";

const marcacao = (sobrepor: { inicioAt?: string; estado?: Estado } = {}) => ({
  inicioAt: sobrepor.inicioAt ?? INICIO,
  estado: sobrepor.estado ?? ("confirmada" as Estado),
});
const antesDoInicio = (ms: number): Date => new Date(Date.parse(INICIO) - ms);
const motivo = (d: ReturnType<typeof agendamentoDaMarcacao>): string | null => (d.agenda ? null : d.motivo);
const quando = (d: ReturnType<typeof agendamentoDaMarcacao>): string | null =>
  d.agenda ? d.enviarAt.toISOString() : null;

test("os numeros por omissao: 24 h de antecedencia e 2 h de minimo", () => {
  assert.equal(ANTECEDENCIA_DO_LEMBRETE.omissao, 24);
  assert.equal(MINIMO_PARA_ENVIO_MS, 2 * HORA);
});

test("sai a antecedencia da loja antes do inicio", () => {
  const agora = antesDoInicio(5 * DIA);
  assert.equal(quando(agendamentoDaMarcacao(agora, marcacao(), DIA)), "2026-11-09T09:00:00.000Z");
  assert.equal(quando(agendamentoDaMarcacao(agora, marcacao(), 72 * HORA)), "2026-11-07T09:00:00.000Z");
  assert.equal(quando(agendamentoDaMarcacao(agora, marcacao(), 2 * HORA)), "2026-11-10T07:00:00.000Z");
});

test("marcada ja dentro da antecedencia, sai agora, e nao num instante passado", () => {
  const agora = antesDoInicio(5 * HORA);
  assert.equal(quando(agendamentoDaMarcacao(agora, marcacao(), DIA)), agora.toISOString());
});

test("com o inicio a 2 h ou menos nao se marca; um milissegundo acima, marca-se", () => {
  for (const falta of [MINIMO_PARA_ENVIO_MS, MINIMO_PARA_ENVIO_MS - 1, 60_000]) {
    assert.equal(motivo(agendamentoDaMarcacao(antesDoInicio(falta), marcacao(), DIA)), "antecedencia_curta");
  }
  assert.equal(agendamentoDaMarcacao(antesDoInicio(MINIMO_PARA_ENVIO_MS + 1), marcacao(), DIA).agenda, true);
});

test("uma marcacao que ja comecou nao leva lembrete", () => {
  for (const passado of [0, 1_000, HORA]) {
    assert.equal(motivo(agendamentoDaMarcacao(antesDoInicio(-passado), marcacao(), DIA)), "ja_comecou");
  }
});

test("um inicio_at que nao e data nao marca, e nao levanta", () => {
  assert.equal(
    motivo(agendamentoDaMarcacao(antesDoInicio(2 * DIA), marcacao({ inicioAt: "nao e uma data" }), DIA)),
    "inicio_invalido",
  );
});

test("so a marcacao confirmada leva lembrete, e os outros estados nao", () => {
  // Exaustivo sobre o domínio da revisão `0025`: um estado novo aparece aqui.
  const levam = ESTADOS.filter((estado) =>
    agendamentoDaMarcacao(antesDoInicio(2 * DIA), marcacao({ estado }), DIA).agenda,
  );
  assert.deepEqual(levam, [ESTADO_QUE_LEMBRA]);
});
