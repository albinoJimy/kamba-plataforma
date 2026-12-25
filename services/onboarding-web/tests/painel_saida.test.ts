/**
 * A saída e a entrega na página «Preparação» (KAM-408): o que se mostra, o que se lê e o que vai ao COM.
 */

import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { after, before, test } from "node:test";

import { ComercioPorHttp } from "../src/painel/comercio.ts";
import { lerAccao, paginaDaPreparacao, TEXTOS_DAS_RECUSAS, type EncomendaAPreparar } from "../src/painel/preparacao.ts";
import {
  type EntregaDaEncomenda,
  NOMES_DA_ENTREGA,
  NOMES_DE_QUEM_RECEBE,
  NOMES_DO_MOTIVO,
  saidaLigada,
  TEXTOS_DAS_RECUSAS_DA_ENTREGA,
} from "../src/painel/saida.ts";

const ORDEM = "11111111-1111-4111-8111-111111111111";
const PRONTA: EncomendaAPreparar = {
  orderId: ORDEM, numeroPublico: "ABCDEFGH", estado: "paga", version: 5, entregaModo: "entrega",
  criadoAt: "2026-12-23T23:30:00.000Z", linhas: [{ sku: "cinto", nome: "Cinto", qty: 1 }], semEle: [],
  preparacao: { estado: "pronta", version: 3, prazoAt: "2026-12-24T23:30:00.000Z", atrasada: false },
  entrega: null, prepara: true, clientePorAvisar: false, cancelamentoPedido: false, falta: null, porDevolverMinor: 0n, devolvidoMinor: 0n,
};
const EM_TRANSITO: EntregaDaEncomenda = {
  estado: "em_transito", version: 1, saiuAt: "2026-12-24T09:00:00.000Z", prazoAt: "2026-12-24T15:00:00.000Z",
  atrasada: false, falhas: 0, motivo: null, novoDia: null,
};
const com = (estado: string, entrega: Partial<EntregaDaEncomenda>, resto: Partial<EncomendaAPreparar> = {}): EncomendaAPreparar => ({
  ...PRONTA, estado, prepara: estado === "paga" || estado === "aguarda_pagamento", entrega: { ...EM_TRANSITO, ...entrega }, ...resto,
});
const pagina = (...encomendas: EncomendaAPreparar[]): string =>
  paginaDaPreparacao("n", { encomendas, haMais: false, conferencia: true, prazoHoras: 24 });
/** Os passos que a página oferece: `accao:valor`, com a versão que leva. */
const passos = (html: string): string[] =>
  [...html.matchAll(/data-accao="(entrega|reembolso)"[^>]*data-versao="(\d+)">[\s\S]*?<button type="submit"(?: name="entrega" value="([a-z_]+)")?/g)].map(
    (m) => `${m[3] ?? m[1]}@${m[2]}`,
  );

const antes = process.env["COM_SAIDA_E_ENTREGA"];
before(() => {
  process.env["COM_SAIDA_E_ENTREGA"] = "1";
});
after(() => {
  if (antes === undefined) delete process.env["COM_SAIDA_E_ENTREGA"];
  else process.env["COM_SAIDA_E_ENTREGA"] = antes;
});

test("uma pronta sai para entrega, ou levanta-se e diz-se quem a levou", () => {
  assert.deepEqual(passos(pagina(PRONTA)), ["em_transito@0"]);
  const levantar = pagina({ ...PRONTA, entregaModo: "levantamento" });
  assert.deepEqual(passos(levantar), ["entregue@0"]);
  assert.match(levantar, /Foi levantada/);
  assert.match(levantar, /name="recebido"><option value="cliente">O cliente<\/option><option value="outra_pessoa">/);
});

test("uma em dinheiro sai por pagar; por levantar, confirma-se primeiro o pagamento", () => {
  assert.deepEqual(passos(pagina({ ...PRONTA, estado: "aguarda_pagamento" })), ["em_transito@0"]);
  const levantar = pagina({ ...PRONTA, estado: "aguarda_pagamento", entregaModo: "levantamento" });
  assert.deepEqual(passos(levantar), []);
  assert.match(levantar, /Confirme o pagamento antes de a dar por levantada/);
});

test("o que não está pronto, já não se prepara ou o cliente quer cancelar não sai", () => {
  for (const e of [
    { ...PRONTA, preparacao: null },
    { ...PRONTA, preparacao: { ...PRONTA.preparacao!, estado: "em_conferencia" } },
    { ...PRONTA, prepara: false, estado: "expirada" },
    { ...PRONTA, cancelamentoPedido: true },
  ]) {
    assert.deepEqual(passos(pagina(e)), []);
  }
});

test("a caminho diz-se se chegou ou porque não, com o prazo e as horas de Luanda", () => {
  const html = pagina(com("em_entrega", {}));
  assert.deepEqual(passos(html), ["entregue@1", "falhada@1"]);
  assert.match(html, /<h2>Entregas<\/h2>/);
  assert.match(html, /Entrega: <strong>A caminho<\/strong>, saiu a 24\/12\/2026 às 10:00/);
  assert.match(html, /Diga como correu até 24\/12\/2026 às 16:00/);
  assert.match(html, /Pagamento: <strong>Paga<\/strong>/);
  assert.doesNotMatch(html, /role="alert"|Preparação: <strong>|Não a prepare/);
  const porPagar = pagina(com("aguarda_pagamento", {}));
  assert.match(porPagar, /Por pagar, em dinheiro/);
  assert.match(porPagar, /O dinheiro confirma-se à parte/);
});

test("passado o prazo, avisa na encomenda e no cimo", () => {
  const atrasada = com("em_entrega", { atrasada: true });
  assert.match(pagina(atrasada), /Passou do prazo da loja \(24\/12\/2026 às 16:00\) e ainda não disse se chegou/);
  assert.match(pagina(atrasada), /role="alert">Há 1 encomenda que saiu para entrega[^<]*se chegou\./);
  assert.match(pagina(atrasada, atrasada), /Há 2 encomendas que saíram para entrega[^<]*se chegaram\./);
});

test("uma falhada volta a sair, e uma paga pode devolver-se", () => {
  const falhada = { estado: "falhada", version: 2, falhas: 1, motivo: "cliente_ausente" };
  const paga = pagina(com("entrega_falhada", falhada));
  assert.deepEqual(passos(paga), ["em_transito@2", "reembolso@5"]);
  assert.match(paga, /Não estava ninguém\./);
  assert.match(paga, /ainda não escolheu outro dia/);
  assert.match(paga, /data-porque="entrega_falhada"/);
  assert.deepEqual(passos(pagina(com("aguarda_pagamento", falhada))), ["em_transito@2"]);
  const escolhida = pagina(com("entrega_falhada", { ...falhada, falhas: 2, novoDia: { dia: "2026-12-28", periodo: "tarde" } }));
  assert.match(escolhida, /O cliente escolheu 28\/12\/2026, à tarde\./);
  assert.match(escolhida, /Já falhou 2 vezes/);
});

test("falhou e o cliente mudou de meio: não se diz que é em dinheiro nem se volta a sair antes de paga", () => {
  const html = pagina(com("aguarda_pagamento", { estado: "falhada", version: 2, falhas: 1 }, { prepara: false }));
  assert.deepEqual(passos(html), []);
  assert.match(html, /Pagamento: <strong>Por pagar<\/strong>/);
  assert.match(html, /Só volta a sair depois de paga/);
});

test("entregue e por pagar espera pelo dinheiro; entregue e paga fecha-se à mão", () => {
  const entregue = { estado: "entregue", version: 2, prazoAt: null };
  const espera = pagina(com("aguarda_pagamento", entregue));
  assert.deepEqual(passos(espera), ["falhada@2"], "por pagar, a loja corrige o que marcou por engano");
  assert.match(espera, /name="motivo" value="outro"/);
  assert.match(espera, /O Assistente não avisa o cliente/);
  assert.match(espera, /Falta confirmar o dinheiro\. Quando o tiver, escreva ao Assistente/);
  assert.deepEqual(passos(pagina(com("paga", entregue))), ["entregue@2"]);
  assert.deepEqual(passos(pagina(com("entregue", entregue, { porDevolverMinor: 5n }))), []);
});

test("cancelada ou em reembolso depois de falhar, a página diz para parar e não para entregar", () => {
  const html = pagina(com("reembolso_pendente", { estado: "falhada" }));
  assert.deepEqual(passos(html), []);
  assert.match(html, /Não a prepare nem a entregue/);
  assert.doesNotMatch(html, /<h2>Entregas/);
});

test("sem a flag nada se mostra", () => {
  process.env["COM_SAIDA_E_ENTREGA"] = "";
  try {
    assert.deepEqual(passos(pagina(PRONTA)), []);
  } finally {
    process.env["COM_SAIDA_E_ENTREGA"] = "1";
  }
  assert.equal(saidaLigada({ COM_SAIDA_E_ENTREGA: "ligada" }), false);
});

test("lê só o que cada passo pede", () => {
  const ler = (campos: Record<string, string>) => lerAccao({ accao: "entrega", encomenda: ORDEM, versao: "1", ...campos });
  const base = { tipo: "entrega", orderId: ORDEM, version: 1 };
  assert.deepEqual(ler({ entrega: "em_transito" }), { ...base, entrega: "em_transito" });
  assert.deepEqual(ler({ entrega: "entregue", recebido: "outra_pessoa" }), { ...base, entrega: "entregue", recebidoPor: "outra_pessoa" });
  assert.deepEqual(ler({ entrega: "falhada", motivo: "outro" }), { ...base, entrega: "falhada", motivo: "outro" });
  for (const mau of [{}, { entrega: "paga" }, { entrega: "entregue" }, { entrega: "falhada", motivo: "x" }, { entrega: "em_transito", versao: "x" }]) {
    assert.equal(ler(mau), null, JSON.stringify(mau));
  }
  assert.deepEqual(lerAccao({ accao: "reembolso", encomenda: ORDEM, versao: "5", porque: "entrega_falhada" }), {
    tipo: "reembolso", orderId: ORDEM, version: 5, porque: "entrega_falhada",
  });
});

test("vai ao COM com os nomes da API interna", async () => {
  const vistos: unknown[] = [];
  const comercio = new ComercioPorHttp("http://com:3002", "x", async (url, init) => {
    const { actor: _, trace_id: __, ...corpo } = JSON.parse(String(init.body)) as Record<string, unknown>;
    vistos.push([new URL(url).pathname, corpo]);
    return Response.json({ tipo: "ok", valor: { feito: false, motivo: "por_pagar" } });
  });
  const base = { tipo: "entrega", orderId: "o", version: 1 } as const;
  const a = { id: "d", traceId: "t" };
  assert.deepEqual(await comercio.preparar("t", a, { ...base, entrega: "em_transito" }), {
    tipo: "ok", valor: { feito: false, motivo: "por_pagar" },
  });
  await comercio.preparar("t", a, { ...base, entrega: "entregue", recebidoPor: "cliente" });
  await comercio.preparar("t", a, { ...base, entrega: "falhada", motivo: "outro" });
  assert.deepEqual(vistos, [
    ["/internal/transition", { order_id: "o", entrega: "em_transito", expected_version: 1 }],
    ["/internal/transition", { order_id: "o", entrega: "entregue", expected_version: 1, recebido_por: "cliente" }],
    ["/internal/transition", { order_id: "o", entrega: "falhada", expected_version: 1, motivo: "outro" }],
  ]);
});

test("há um texto para cada código do COM", async () => {
  const contrato = await readFile(new URL("../../com/src/saida/contrato.ts", import.meta.url), "utf8");
  const codigos = (nome: string) =>
    [...contrato.split(`${nome} = [`)[1]!.split("] as const;")[0]!.matchAll(/"([a-z_]+)"/g)].map((m) => m[1]!).sort();
  assert.deepEqual(Object.keys(NOMES_DA_ENTREGA).sort(), codigos("ESTADOS_DA_ENTREGA"));
  assert.deepEqual(Object.keys(NOMES_DO_MOTIVO).sort(), codigos("MOTIVOS_DA_FALHA"));
  assert.deepEqual(Object.keys(NOMES_DE_QUEM_RECEBE).sort(), codigos("QUEM_RECEBE"));
  assert.deepEqual(Object.keys(TEXTOS_DAS_RECUSAS_DA_ENTREGA).sort(), codigos("RECUSAS_DA_ENTREGA"));
  // A página procura os dois no mesmo sítio: um código comum às duas listas tinha de querer dizer o mesmo.
  const comuns = Object.keys(TEXTOS_DAS_RECUSAS).filter((c) => c in TEXTOS_DAS_RECUSAS_DA_ENTREGA);
  assert.deepEqual(comuns.filter((c) => TEXTOS_DAS_RECUSAS[c] !== TEXTOS_DAS_RECUSAS_DA_ENTREGA[c]), []);
});
