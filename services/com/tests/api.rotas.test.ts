/**
 * As rotas que o COM serve de facto, e a operação que cada uma chama (KAM-431).
 *
 * O `api.interna.test.ts` percorre a constante `ROTAS`, e por isso não vê uma rota
 * montada fora dela. Este ensaio lê o que o Hono registou.
 *
 * **As listas são literais de propósito**: derivá-las da `ROTAS` ou da tabela do
 * `interna.ts` fazia uma rota nova, ou duas trocadas, nascerem verdes.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import type { OperacoesDoCom } from "../src/adapters/registo_proprio/index.ts";
import {
  CABECALHO_INTERNO,
  CABECALHO_TENANT,
  type DependenciasDaApi,
} from "../src/api/interna.ts";
import { createApp } from "../src/app.ts";
import type { OperacoesDosCarrinhos } from "../src/carrinhos/index.ts";
import type { OperacoesDosClientes } from "../src/clientes/index.ts";
import type { OperacoesDoStockPorPonto } from "../src/stock/index.ts";
import type { OperacoesDaFicha, OperacoesDaFotografia, OperacoesDasVariantes } from "../src/produtos/index.ts";
import type { OperacoesDasDevolucoes } from "../src/devolucoes/index.ts";
import type { OperacoesDasDefinicoes } from "../src/definicoes/index.ts";
import type { OperacoesDasZonas } from "../src/entregas/index.ts";
import type { OperacoesDasMoradas } from "../src/moradas/index.ts";
import type { OperacoesDosPontos } from "../src/levantamento/index.ts";
import type { OperacoesDoCancelamento } from "../src/cancelamento/index.ts";
import type { OperacoesDoDia } from "../src/dia/index.ts";
import type { OperacoesDaGestao } from "../src/gestao/index.ts";
import type { OperacoesDaAprovacao } from "../src/aprovacao/index.ts";
import type { OperacoesDosIndicadores } from "../src/indicadores/index.ts";
import type { OperacoesDaPreparacao } from "../src/preparacao/index.ts";
import type { OperacoesDaSaida } from "../src/saida/index.ts";
import { erro } from "../src/port/index.ts";
import { Logger } from "@kamba/core-ts/logger";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const CREDENCIAL = "ensaio-rotas";
const UUID = "7c1d5e3a-2b4f-4a6c-8d0e-1f2a3b4c5d6e";

/** As únicas rotas sem credencial: a sonda e as métricas. */
const SEM_CREDENCIAL = ["GET /healthz", "GET /metrics"];

const CARRINHO = {
  contact_id: UUID,
  draft_id: "d1",
  draft_version: 1,
  entrega_modo: "levantamento",
  linhas: [{ sku: "s", qty: 1 }],
};

/** Cada rota, a operação que tem de chamar e um corpo que valida. */
const ROTAS_ESPERADAS: readonly (readonly [string, string, Record<string, unknown>])[] = [
  ["/internal/offer-view", "porta.getOfferView", { sku: "s" }],
  ["/internal/propose-cart", "proposeCart", CARRINHO],
  ["/internal/create-order", "createOrder", { ...CARRINHO, cart_id: "c", total_esperado_minor: "1" }],
  ["/internal/get-order", "porta.getOrder", { order_id: UUID }],
  ["/internal/list-orders", "porta.listOrders", {}],
  ["/internal/transition", "porta.transition", { order_id: UUID, para: "paga", expected_version: 1, causa: "c" }],
  ["/internal/request-owner-confirmation", "porta.requestOwnerConfirmation", { order_id: UUID }],
  ["/internal/list-offers", "listarOfertas", {}],
  ["/internal/update-offer", "alterarOferta", { sku: "s", versao: "v", stock: 1 }],
  ["/internal/get-offer", "obterOferta", { sku: "s" }],
  ["/internal/channel-view", "vistaDoCanal", {}],
  ["/internal/screen", "screen", { sujeito_tipo: "produto", sujeito_ref: "r", textos: ["t"], finalidade: "f", prazo_ms: 1 }],
  ["/internal/upsert-product-draft", "porta.upsertProductDraft", { sku: "s", nome: "n", preco_tipo: "fixo", preco_minor: "1" }],
  ["/internal/publish-product", "publicarProduto", { sku: "s", confirmacao: { actor_id: UUID, em: "2026-12-24T00:00:00Z" } }],
  ["/internal/order-contact", "contactoDaEncomenda", { order_id: UUID }],
  ["/internal/order-payment-reference", "referenciaDaEncomenda", { order_id: UUID }],
  ["/internal/change-payment-method", "mudarMeio", { order_id: UUID, contact_id: UUID }],
  ["/internal/payment-methods", "meiosDaLoja", { contact_id: UUID }],
  ["/internal/order-by-intent", "situacaoDaIntencao", { contact_id: UUID, draft_id: "d1", draft_version: 1 }],
  ["/internal/store-settings", "definicoes.listar", {}],
  ["/internal/update-store-setting", "definicoes.alterar", { chave: "c", valor: null, versao: 0 }],
  [
    "/internal/import-catalog",
    "importarCatalogo",
    { conteudo_base64: "", preco_maximo_minor: "1", publicar: false, confirmar_variacao: false, repetir: false },
  ],
  ["/internal/get-import", "obterImportacao", {}],
  ["/internal/delivery-zones", "zonas.listar", {}],
  [
    "/internal/save-delivery-zone",
    "zonas.gravar",
    { versao: 0, nome: "n", provincia: "p", municipio: "m", bairros: [], preco_minor: "1", currency: "AOA", activa: true },
  ],
  ["/internal/pickup-points", "pontos.listar", {}],
  [
    "/internal/save-pickup-point",
    "pontos.gravar",
    { versao: 0, nome: "n", endereco: "e", horario: [], preparacao_min: 0, activo: true },
  ],
  ["/internal/mark-pickup-days", "pontos.marcar", { pontos: [UUID], de: "2026-12-25", ate: "2026-12-25", horas: "" }],
  ["/internal/refund-cases", "devolucoes.listarCasos", {}],
  ["/internal/resolve-refund", "devolucoes.resolver", { refund_case_id: UUID, desfecho: "credito" }],
  ["/internal/refund-undelivered", "devolucoes.devolverTudo", { order_id: UUID }],
  ["/internal/bank-entries", "devolucoes.listarEntradas", {}],
  ["/internal/import-bank-statement", "devolucoes.carregar", { data: "24/12/2026", valor_kz: "1", referencia: "" }],
  ["/internal/settle-bank-entry", "devolucoes.associar", { bank_entry_id: UUID, versao: 1, destino: "fora" }],
  [
    "/internal/save-cart",
    "carrinhos.guardar",
    { contact_id: UUID, guardado_id: null, draft_id: "d1", total_minor: "1", linhas: [{ sku: "s", qty: 1, preco_minor: "1" }] },
  ],
  ["/internal/saved-cart", "carrinhos.ler", { contact_id: UUID }],
  ["/internal/drop-cart", "carrinhos.largar", { contact_id: UUID }],
  ["/internal/customer-details", "clientes.falta", { contact_id: UUID }],
  ["/internal/save-customer-detail", "clientes.guardar", { contact_id: UUID, campo: "nome", resposta: "dado", valor: "Ana" }],
  ["/internal/delete-customer-details", "clientes.largarObservacoes", { contact_id: UUID, so_observacoes: true }],
  ["/internal/preparations", "preparacao.listar", {}],
  ["/internal/report-missing-item", "preparacao.registarFalta", { order_id: UUID, linhas: [{ sku: "s", qty: 1 }] }],
  ["/internal/resolve-missing-item", "preparacao.fecharFalta", { falta_id: UUID }],
  ["/internal/day-board", "dia.ler", {}],
  ["/internal/sales-indicators", "indicadores.ler", {}],
  ["/internal/stock-points", "stock.listar", {}],
  ["/internal/save-stock-point", "stock.gravar", { versao: 0, nome: "n", activo: true }],
  ["/internal/split-stock", "stock.repartir", { sku: "s", versao: "v", pontos: [] }],
  ["/internal/save-delivery-address", "moradas.guardar", { contact_id: UUID, zona_id: UUID }],
  ["/internal/order-address", "moradaDaEncomenda", { order_id: UUID }],
  ["/internal/product-details", "fichas.ler", { sku: "s" }],
  ["/internal/save-product-details", "fichas.gravar", { sku: "s", garantia: "12 meses", versao: "v" }],
  ["/internal/remove-product-photo", "fotografias.tirar", { sku: "s" }],
  ["/internal/set-product-photo", "fotografias.por", { sku: "s", foto_ref: "f" }],
  ["/internal/set-product-on-sale", "mudarAVenda", { sku: "s", a_venda: false }],
  ["/internal/product-variants", "variantes.ler", { sku: "s" }],
  ["/internal/save-product-variants", "variantes.gravar", { sku: "s", nome: "n", eixos: [], combinacoes: [], versao: "v" }],
  ["/internal/pending-approvals", "aprovacao.porAprovar", {}],
  ["/internal/decide-order", "aprovacao.decidir", { order_id: UUID, aceite: true }],
  ["/internal/cancel-order", "cancelamento.cancelar", { order_id: UUID, contact_id: UUID }],
  ["/internal/resolve-cancellation", "cancelamento.decidir", { cancelamento_id: UUID, aceite: true }],
  ["/internal/active-reservations", "gestao.reservas", {}],
  ["/internal/release-reservation", "gestao.libertar", { order_id: UUID }],
  ["/internal/extend-reservation", "gestao.prolongar", { order_id: UUID, horas: 6, prazo: "2026-12-27T10:00:00Z" }],
  ["/internal/propose-correction", "gestao.propor", { order_id: UUID, motivo: "outro", linhas: [{ sku: "s", qty: 1 }] }],
  ["/internal/withdraw-correction", "gestao.retirar", { correccao_id: UUID }],
  ["/internal/answer-correction", "gestao.responder", { correccao_id: UUID, contact_id: UUID, aceite: true }],
  ["/internal/order-corrections", "gestao.correccoes", { order_id: UUID }],
  ["/internal/request-partial-refund", "gestao.reembolsar", { order_id: UUID, valor_minor: "1", motivo: "outro", maximo_minor: "9" }],
  ["/internal/lost-sales", "gestao.vendas", {}],
  ["/internal/customer-record", "gestao.ficha", { order_id: UUID }],
  [
    "/internal/reschedule-delivery",
    "saida.reagendar",
    { order_id: UUID, contact_id: UUID, dia: "2026-12-26", periodo: "manha" },
  ],
  ["/internal/confirm-receipt", "saida.responderSeRecebeu", { order_id: UUID, contact_id: UUID, recebeu: true }],
];

/** O COM montado como o `server.ts` o monta, com *logger*, e com duplos que recusam tudo com `NOT_FOUND` e guardam o nome da operação. */
function montar() {
  const chamadas: string[] = [];
  const duplo = (prefixo: string, extra: Record<string, unknown> = {}): unknown =>
    new Proxy(extra, {
      get: (alvo, nome) =>
        typeof nome === "string" && nome in alvo
          ? alvo[nome]
          : async () => {
              chamadas.push(`${prefixo}${String(nome)}`);
              return erro("NOT_FOUND");
            },
    });
  const log = new Logger("com", { destino: { write: () => true } });
  const api: DependenciasDaApi = {
    log,
    credencial: CREDENCIAL,
    operacoes: duplo("", { porta: duplo("porta.") }) as OperacoesDoCom,
    definicoes: duplo("definicoes.") as OperacoesDasDefinicoes,
    zonas: duplo("zonas.") as OperacoesDasZonas,
    pontos: duplo("pontos.") as OperacoesDosPontos,
    devolucoes: duplo("devolucoes.") as OperacoesDasDevolucoes,
    carrinhos: duplo("carrinhos.") as OperacoesDosCarrinhos,
    clientes: duplo("clientes.") as OperacoesDosClientes,
    preparacao: duplo("preparacao.") as OperacoesDaPreparacao,
    saida: duplo("saida.") as OperacoesDaSaida,
    cancelamento: duplo("cancelamento.") as OperacoesDoCancelamento,
    dia: duplo("dia.") as OperacoesDoDia,
    gestao: duplo("gestao.") as OperacoesDaGestao,
    aprovacao: duplo("aprovacao.") as OperacoesDaAprovacao,
    indicadores: duplo("indicadores.") as OperacoesDosIndicadores,
    moradas: duplo("moradas.") as OperacoesDasMoradas,
    fichas: duplo("fichas.") as OperacoesDaFicha,
    fotografias: duplo("fotografias.") as OperacoesDaFotografia,
    variantes: duplo("variantes.") as OperacoesDasVariantes,
    stock: duplo("stock.") as OperacoesDoStockPorPonto,
  };
  return { aplicacao: createApp(log, api), chamadas };
}

test("KAM-431: o COM serve exactamente estas rotas", () => {
  const { aplicacao } = montar();
  assert.deepEqual(
    // O `ALL` é o `use` da credencial, e não uma rota.
    aplicacao.routes.filter((r) => r.method !== "ALL").map((r) => `${r.method} ${r.path}`).sort(),
    [...SEM_CREDENCIAL, ...ROTAS_ESPERADAS.map(([rota]) => `POST ${rota}`)].sort(),
  );
  assert.deepEqual(
    aplicacao.routes.filter((r) => r.method === "ALL").map((r) => r.path),
    ["/internal/*"],
    "um `all` ou um `use` novo tem de entrar aqui, com a razão",
  );
});

test("KAM-431: tudo o que o Hono registou, menos a sonda e as metricas, recusa sem credencial", async () => {
  const { aplicacao, chamadas } = montar();
  const pedidas = aplicacao.routes.filter((r) => !SEM_CREDENCIAL.includes(`${r.method} ${r.path}`));
  assert.ok(pedidas.length > 0);
  for (const r of pedidas) {
    const resposta = await aplicacao.request(r.path, {
      method: r.method === "ALL" ? "POST" : r.method,
      headers: { [CABECALHO_TENANT]: TENANT },
    });
    assert.equal(resposta.status, 401, `${r.method} ${r.path}`);
  }
  assert.deepEqual(chamadas, [], "uma operacao correu sem credencial");
});

test("KAM-431: cada rota chama a sua operacao, e so essa", async () => {
  for (const [rota, operacao, corpo] of ROTAS_ESPERADAS) {
    const { aplicacao, chamadas } = montar();
    const resposta = await aplicacao.request(rota, {
      method: "POST",
      headers: { [CABECALHO_INTERNO]: CREDENCIAL, [CABECALHO_TENANT]: TENANT },
      body: JSON.stringify({ ...corpo, actor: { kind: "dono", id: UUID }, trace_id: "t" }),
    });
    assert.deepEqual(chamadas, [operacao], rota);
    assert.equal(resposta.status, 404, rota);
    assert.deepEqual(await resposta.json(), { tipo: "erro", erro: "NOT_FOUND" }, rota);
  }
});
