/**
 * A regra do SMS ao dono quando o WhatsApp não deixa entregar (KAM-483).
 * As consultas, o envio e o código contra a base: `tests_bd/avisos_sms.bd.test.ts`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  avisosPorSmsLigados,
  decidirSms,
  DESFECHOS,
  emSilencio,
  FOLGA_MS,
  INTERVALO_MS,
  MetricasDoSms,
  RAZOES,
  TECTO_POR_DIA,
  VARIAVEL_DO_SMS,
  type Situacao,
} from "../src/avisos/index.ts";
import { construir } from "../src/sms/index.ts";

const AGORA = new Date("2026-12-24T12:00:00.000Z");
const ha = (ms: number): Date => new Date(AGORA.getTime() - ms);
const MINUTO = 60_000;
const SAI: Situacao = {
  pedidos: 1, pagamentos: 0, maisNovo: ha(FOLGA_MS), janelaAberta: false, ultimo: null, ultimoSaido: null, nasUltimas24h: 0,
};

test("sai com a janela fechada e um pedido à espera; cada razão cala-o", () => {
  assert.equal(decidirSms(SAI, AGORA), null);
  const casos: Readonly<Record<string, Partial<Situacao>>> = {
    nada_por_ver: { maisNovo: null },
    janela_aberta: { janelaAberta: true },
    ja_avisado: { ultimo: ha(2 * INTERVALO_MS), ultimoSaido: ha(2 * INTERVALO_MS), maisNovo: ha(2 * INTERVALO_MS + FOLGA_MS) },
    intervalo: { ultimo: ha(INTERVALO_MS - 1) },
    tecto_diario: { nasUltimas24h: TECTO_POR_DIA },
  };
  for (const [razao, troca] of Object.entries(casos)) assert.equal(decidirSms({ ...SAI, ...troca }, AGORA), razao);
  assert.equal(decidirSms(SAI, new Date("2026-12-24T22:00:00.000Z")), "silencio");
  assert.deepEqual([...Object.keys(casos), "silencio"].sort(), [...RAZOES].sort());
});

test("um pedido que o último SMS não contou volta a avisar, passado o intervalo", () => {
  // Chegou cinco minutos antes do último SMS: ainda estava na folga, e por isso não foi contado.
  const ultimo = ha(INTERVALO_MS);
  const novo = { ...SAI, ultimo, ultimoSaido: ultimo, nasUltimas24h: 1, maisNovo: new Date(ultimo.getTime() - 5 * MINUTO) };
  assert.equal(decidirSms(novo, AGORA), null);
});

test("um SMS recusado não conta como aviso dado, mas espera pela hora seguinte", () => {
  const falhado = { ...SAI, maisNovo: ha(3 * INTERVALO_MS), nasUltimas24h: 1 };
  assert.equal(decidirSms({ ...falhado, ultimo: ha(MINUTO) }, AGORA), "intervalo");
  assert.equal(decidirSms({ ...falhado, ultimo: ha(INTERVALO_MS) }, AGORA), null);
});

test("cala-se das 20 h às 8 h de Luanda", () => {
  const em = (hora: string): boolean => emSilencio(new Date(`2026-12-24T${hora}:00.000Z`));
  assert.deepEqual(["18:59", "19:00", "23:30", "06:59", "07:00"].map(em), [false, true, true, true, false]);
});

test("só `ligada` liga a flag", () => {
  assert.equal(avisosPorSmsLigados({ [VARIAVEL_DO_SMS]: " ligada " }), true);
  for (const v of [undefined, "", "1", "true", "Ligada", "desligada"]) assert.equal(avisosPorSmsLigados({ [VARIAVEL_DO_SMS]: v }), false);
});

test("o texto diz quantos, no singular e no plural, e nunca cresce com a fila", () => {
  const texto = (pedidos: number, pagamentos: number): string => construir("avisos_por_dar", { por_ver: { pedidos, pagamentos } });
  assert.equal(texto(1, 0), "KAMBA: a sua loja tem 1 pedido por ver. Escreva ola ao assistente no WhatsApp, ou veja no painel.");
  assert.match(texto(3, 1), /tem 3 pedidos por ver e 1 pagamento por confirmar\./);
  assert.match(texto(0, 2), /tem 2 pagamentos por confirmar\./);
  assert.match(texto(100, 5000), /tem mais de 99 pedidos por ver e mais de 99 pagamentos por confirmar\./);
  assert.ok(texto(100, 5000).length <= 160);
  for (const [a, b] of [[0, 0], [-1, 2], [1.5, 0], [Number.NaN, 1]] as const) assert.throws(() => texto(a, b));
});

test("os contadores aparecem todos a zero, e nenhum leva a loja", () => {
  const m = new MetricasDoSms();
  m.contar("enviado");
  const linhas = m.exposicao().split("\n").filter((l) => l.startsWith("owner_sms_total"));
  assert.deepEqual(linhas, DESFECHOS.map((d) => `owner_sms_total{desfecho="${d}"} ${d === "enviado" ? 1 : 0}`));
});
