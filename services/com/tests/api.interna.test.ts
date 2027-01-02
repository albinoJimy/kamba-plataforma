/**
 * A API interna do COM: credencial, `ctx` e *fail-closed* (KAM-178, critério 2).
 *
 * ## O que esta suite prova
 *
 * As três portas do *fail-closed*, uma asserção por cada, e todas **sem** chegar
 * a operação nenhuma — as operações de ensaio contam quantas vezes foram
 * chamadas, e o que os casos de recusa afirmam é **zero**:
 *
 * ```text
 * credencial ausente, errada, ou de outro servico   401, sem ler o corpo
 * x-kamba-tenant ausente, nao-UUID, ou ctx a meio   400, sem chamar a porta
 * corpo que nao valida                              400
 * ```
 *
 * E prova a tradução que o §3.39 fixa: o `NOT_IMPLEMENTED` «pára na API interna
 * do COM, que o traduz para **501**», e o conflito de CAS sai como **409** com o
 * `tipo: "conflito"` — e não como um dos dez `ERROS`, que é o segundo movimento
 * da decisão de 2026-11-04.
 *
 * ## A credencial de «outro serviço» é um caso e não uma variante
 *
 * O critério pede «credencial ausente, errada e **de outro serviço**», e os três
 * são a mesma resposta por desenho: o `agr_internal_token` é um valor válido
 * noutro serviço e **não** aqui, e é exactamente por isso que o inventário tem
 * duas entradas. Se o COM aceitasse o do AGR, quem tivesse a credencial do
 * runtime criava encomendas.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { createApp } from "../src/app.ts";
import { Logger } from "@kamba/core-ts/logger";
import { contactoDaEncomenda, type MontagemDoContacto } from "../src/orders/contacto.ts";
import { FiltroEmFaltaError, repoBase } from "../src/repo-base/index.ts";
import {
  CABECALHO_INTERNO,
  CABECALHO_TENANT,
  CORPO_MAXIMO,
  CORPO_MAXIMO_POR_ROTA,
  ESTADO_POR_ERRO,
  ROTAS,
  type DependenciasDaApi,
  QUANTIDADE_MAXIMA_POR_LINHA,
} from "../src/api/interna.ts";
import { TIPO_DE_CONTEUDO } from "../src/metricas.ts";
import { METRICAS_DA_GUARDA, comTenant } from "@kamba/core-ts/tenant_guard";
import type { OperacoesDoCom } from "../src/adapters/registo_proprio/index.ts";
import { BYTES_MAXIMOS_DA_FOLHA, type PedidoDeImportacao } from "../src/produtos/index.ts";
import type { AlteracaoDeOferta } from "../src/produtos/index.ts";
import type { PedidoDePublicacao, PedidoDeScreen } from "../src/screening/index.ts";
import {
  conflito,
  erro,
  naoImplementado,
  ok,
  type CommerceRegistry,
  type Ctx,
  type ProductDraft,
} from "../src/port/index.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const CONTACTO = "7c1d5e3a-2b4f-4a6c-8d0e-1f2a3b4c5d6e";
const ORDER = "0000000a-0000-4000-8000-000000000000";

const CREDENCIAL = "a-credencial-do-com";
/** A do AGR. **Válida noutro serviço e inválida aqui** — ver a nota do módulo. */
const CREDENCIAL_DO_AGR = "a-credencial-do-agr";

/** Quantas vezes cada operação foi chamada. Os casos de recusa afirmam zero. */
interface Chamadas {
  readonly contagem: Map<string, number>;
}

/** O que o `update-offer` entregou ao módulo. */
const alteracoes: AlteracaoDeOferta[] = [];
/** O tenant do `ctx` de cada `listarOfertas`. */
const tenantsDasOfertas: string[] = [];
/** O `ctx` e o `sku` de cada leitura do KAM-190. */
const leiturasDoPainel: { metodo: string; tenantId: string; sku?: string }[] = [];
/** O `ctx` e o pedido de cada importação (KAM-390). */
const importacoesPedidas: { tenantId: string; pedido: PedidoDeImportacao }[] = [];
/** O `ctx` e o pedido de cada `screen` (KAM-222). */
const pedidosDeScreen: { tenantId: string; pedido: PedidoDeScreen }[] = [];
/** O `ctx` e o rascunho de cada `upsertProductDraft` (KAM-119). */
const rascunhosDeProduto: { tenantId: string; d: ProductDraft }[] = [];
/** O `ctx` e o pedido de cada `publicarProduto` (KAM-119). */
const publicacoes: { tenantId: string; pedido: PedidoDePublicacao }[] = [];
/** Os filtros que chegaram ao `listOrders`. */
const filtrosDasEncomendas: unknown[] = [];

/** Os pedidos de contacto do duplo (KAM-206), com o tenant e o actor. */
const contactosPedidos: { tenantId: string; actor: string; orderId: string }[] = [];
const referenciasPedidas: { tenantId: string; actor: string; orderId: string }[] = [];

function operacoesDeEnsaio(): { operacoes: OperacoesDoCom; chamadas: Chamadas } {
  const contagem = new Map<string, number>();
  const contar = (nome: string) => {
    contagem.set(nome, (contagem.get(nome) ?? 0) + 1);
  };
  const porta = {
    async getOfferView(_ctx: Ctx, sku: string) {
      contar("getOfferView");
      return ok({
        sku,
        precoTipo: "fixo" as const,
        precoDisplay: "12 500 Kz",
        stockModo: "garantido" as const,
        disponibilidade: "disponivel",
        atualizadoAt: "2026-11-04T10:00:00.000Z",
        nome: "Arroz 5 kg",
        precoMinor: 1_250_000n,
        currency: "AOA",
        stockQuantidade: 20n,
        stockReservada: 1n,
      });
    },
    async getOrder(_ctx: Ctx, orderId: string) {
      contar("getOrder");
      return ok({
        orderId,
        numeroPublico: "K7H3Q1",
        estado: "criada" as const,
        version: 1,
        contactId: CONTACTO,
        // **`bigint`**: a resposta sai com o total como cadeia de dígitos, e é
        // isso que este caso mede mais abaixo.
        totalMinor: 9_007_199_254_740_993n,
        currency: "AOA",
        linhas: [],
        criadoAt: "2026-11-04T10:00:00.000Z",
      });
    },
    async listOrders(_ctx: Ctx, filtro: unknown) {
      contar("listOrders");
      filtrosDasEncomendas.push(filtro);
      return ok({ itens: [], proximo: null });
    },
    async transition(_ctx: Ctx, orderId: string) {
      contar("transition");
      // O terceiro caso do `Resultado`: «relê e reavalia».
      return conflito({
        orderId,
        numeroPublico: "K7H3Q1",
        estado: "paga" as const,
        version: 7,
      });
    },
    async requestOwnerConfirmation() {
      contar("requestOwnerConfirmation");
      return ok(undefined);
    },
    async createOrder() {
      contar("createOrder");
      return naoImplementado();
    },
    async upsertProductDraft(ctx: Ctx, d: ProductDraft) {
      contar("upsertProductDraft");
      rascunhosDeProduto.push({ tenantId: ctx.tenantId, d });
      return ok({ sku: d.sku, registoId: null });
    },
    async publishProduct() {
      contar("publishProduct");
      return ok(undefined);
    },
    async reserveStock() {
      return naoImplementado();
    },
    async extendReservation() {
      return naoImplementado();
    },
    async commitReservation() {
      return naoImplementado();
    },
    async releaseReservation() {
      return naoImplementado();
    },
  } as unknown as CommerceRegistry;

  const operacoes: OperacoesDoCom = {
    porta,
    async meiosDaLoja() {
      contar("meiosDaLoja");
      return ok(["transferencia"]);
    },
    async moradaDaEncomenda() {
      contar("moradaDaEncomenda");
      return naoImplementado();
    },
    async proposeCart(_ctx, rascunho, recusaPorLinha) {
      contar("proposeCart");
      return ok({
        cartId: "C7H3Q9ABCDEFGHJKMNPQRSTVWX",
        subtotalMinor: 2_350_000n,
        entrega: { zonaId: ORDER, zonaNome: "Kilamba", precoMinor: 150_000n },
        levantamento: null,
        totalMinor: 2_500_000n,
        currency: "AOA",
        linhas: [],
        recusadas: recusaPorLinha
          ? rascunho.linhas.map((l) => ({ ...l, erro: "OUT_OF_STOCK" as const }))
          : [],
        exigeConfirmacaoDoDono: false,
        draftHash: Buffer.alloc(32, 1),
      });
    },
    async createOrder() {
      contar("createOrderDaSaga");
      return {
        tipo: "ok" as const,
        valor: {
          orderId: ORDER,
          numeroPublico: "K7H3Q1",
          estado: "criada" as const,
          version: 1,
          subtotalMinor: 2_500_000n,
          entregaMinor: 0n,
          entregaZona: null,
          levantamento: null,
          meioPagamento: null,
          totalMinor: 2_500_000n,
          currency: "AOA",
          confirmacaoDono: "nao_aplicavel" as const,
          linhas: [],
          repeticao: false,
          pedidoPorPagar: null,
        },
      };
    },
    async listarOfertas(ctx: Ctx) {
      contar("listarOfertas");
      tenantsDasOfertas.push(ctx.tenantId);
      return ok({ itens: [], truncada: false });
    },
    async obterOferta(ctx: Ctx, sku: string) {
      contar("obterOferta");
      leiturasDoPainel.push({ metodo: "obterOferta", tenantId: ctx.tenantId, sku });
      return ok({
        sku,
        nome: "Arroz 5 kg",
        precoTipo: "fixo" as const,
        precoMinor: 9_007_199_254_740_993n,
        currency: "AOA",
        precoValidoAte: null,
        stockModo: "indicativo" as const,
        stockQuantidade: null,
        stockReservada: 0,
        stockVerificadoAt: null,
        codigoBarras: null,
        estado: "publicado" as const,
        versao: "2026-11-02T11:00:00.000001Z",
      });
    },
    async vistaDoCanal(ctx: Ctx) {
      contar("vistaDoCanal");
      leiturasDoPainel.push({ metodo: "vistaDoCanal", tenantId: ctx.tenantId });
      return ok({
        estado: "ativo" as const,
        restrito: false, aviso: null,
        qualidade: "verde",
        escalao: "TIER_1K",
        nivel: 1,
        visita: "falta",
        tectoPedidoMinor: 5_000_000n,
        porEntregar: null,
        currency: "AOA",
        avisos: ["conduta_em_analise"],
        ownerChannelWa: null,
      });
    },
    async alterarOferta(_ctx: Ctx, a) {
      contar("alterarOferta");
      alteracoes.push(a);
      return ok({
        sku: a.sku,
        nome: "Arroz 5 kg",
        precoTipo: a.preco?.tipo ?? ("fixo" as const),
        precoMinor: a.preco?.minor ?? null,
        currency: "AOA",
        precoValidoAte: null,
        stockModo: "indicativo" as const,
        stockQuantidade: null,
        stockReservada: 0,
        stockVerificadoAt: null,
        codigoBarras: null,
        estado: "publicado" as const,
        versao: "2026-11-02T11:00:00.000002Z",
      });
    },
    async screen(ctx: Ctx, pedido: PedidoDeScreen) {
      contar("screen");
      pedidosDeScreen.push({ tenantId: ctx.tenantId, pedido });
      return ok({ decisao: "permitida" as const, regras: ["moda"], versao_politica: "2026.11.0", confianca: 0.95 });
    },
    async publicarProduto(ctx: Ctx, pedido: PedidoDePublicacao) {
      contar("publicarProduto");
      publicacoes.push({ tenantId: ctx.tenantId, pedido });
      return ok(undefined);
    },
    // KAM-206: o contacto da encomenda. O duplo devolve uma máscara fixa de A.
    async contactoDaEncomenda(ctx: Ctx, orderId: string) {
      contar("contactoDaEncomenda");
      contactosPedidos.push({ tenantId: ctx.tenantId, actor: ctx.actor.kind, orderId });
      return ok({ orderId, telefoneMascarado: "••• ••• 789" });
    },
    // KAM-284: a referência da encomenda. O duplo devolve uma cobrança fixa.
    async referenciaDaEncomenda(ctx: Ctx, orderId: string) {
      contar("referenciaDaEncomenda");
      referenciasPedidas.push({ tenantId: ctx.tenantId, actor: ctx.actor.kind, orderId });
      return ok({
        orderId,
        numeroPublico: "K7Q2M9XA",
        estado: "aguarda_pagamento",
        contactId: CONTACTO,
        cobranca: {
          chargeId: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
          entidade: "99999",
          referencia: "999000123",
          valorMinor: 2_450_000n,
          currency: "AOA",
          validaAte: "2026-12-03T13:30:00.000Z",
          provider: "proxypay",
          tentativa: 1,
          metodo: "referencia",
          instrucoes: null,
          dadosBancarios: null,
        },
        meioPagamento: null,
        pago: null,
        comprovativo: null,
        pagamento: null,
        lidoEm: "2026-12-02T10:00:00.000Z",
      });
    },
    async mudarMeio(_ctx: Ctx, { orderId }: { readonly orderId: string }) {
      contar("mudarMeio");
      return ok({ orderId, numeroPublico: "K7Q2M9XA", meio: "transferencia" as const, meios: [], mudou: false });
    },
    async situacaoDaIntencao() {
      contar("situacaoDaIntencao");
      return ok({
        intentKey: "0123456789ABCDEFGHJKMNPQRS",
        situacao: "criada" as const,
        encomenda: { orderId: "o-1", numeroPublico: "K7Q2M9XA", estado: "criada" as const },
      });
    },
    // KAM-390: a importação. O duplo guarda o que chegou ao módulo.
    async importarCatalogo(ctx: Ctx, pedido: PedidoDeImportacao) {
      contar("importarCatalogo");
      importacoesPedidas.push({ tenantId: ctx.tenantId, pedido });
      return ok({ resultado: "recusada" as const, motivo: "sem_linhas" as const, coluna: null });
    },
    async mudarAVenda() {
      contar("mudarAVenda");
      return erro("NOT_FOUND");
    },
    async obterImportacao(ctx: Ctx) {
      contar("obterImportacao");
      leiturasDoPainel.push({ metodo: "obterImportacao", tenantId: ctx.tenantId });
      return ok(null);
    },
  };
  return { operacoes, chamadas: { contagem } };
}

function app(deps?: Partial<DependenciasDaApi>) {
  const { operacoes, chamadas } = operacoesDeEnsaio();
  const aplicacao = createApp(undefined, {
    operacoes,
    credencial: CREDENCIAL,
    ...deps,
  });
  return { aplicacao, chamadas };
}

/** Um `POST` com os dois cabeçalhos, salvo o que o caso quiser omitir. */
function pedido(
  rota: string,
  corpo: unknown,
  cabecalhos: Record<string, string>,
): Request {
  return new Request(`http://127.0.0.1${rota}`, {
    method: "POST",
    headers: { "content-type": "application/json", ...cabecalhos },
    body: JSON.stringify(corpo),
  });
}

const CTX_DO_CORPO = {
  actor: { kind: "agente", id: "grafo-vendedor" },
  trace_id: "trace-1",
};

const BONS = {
  [CABECALHO_INTERNO]: CREDENCIAL,
  [CABECALHO_TENANT]: TENANT,
};

// ------------------------------------------------------------------- a credencial

test("criterio 2: todas as rotas sem credencial dao 401, e nenhuma operacao corre", async () => {
  assert.equal(ROTAS.length, 73);
  const { aplicacao, chamadas } = app();
  for (const rota of ROTAS) {
    const r = await aplicacao.fetch(
      pedido(rota, CTX_DO_CORPO, { [CABECALHO_TENANT]: TENANT }),
    );
    assert.equal(r.status, 401, rota);
    assert.deepEqual(await r.json(), { error: "unauthorized" });
  }
  assert.equal(chamadas.contagem.size, 0, "uma operacao correu sem credencial");
});

test("criterio 2: credencial errada, vazia e de outro servico dao 401", async () => {
  const { aplicacao, chamadas } = app();
  const maus = ["", "errada", CREDENCIAL_DO_AGR, `${CREDENCIAL}x`, CREDENCIAL.slice(0, -1)];
  for (const credencial of maus) {
    const r = await aplicacao.fetch(
      pedido("/internal/get-order", { ...CTX_DO_CORPO, order_id: ORDER }, {
        ...BONS,
        [CABECALHO_INTERNO]: credencial,
      }),
    );
    assert.equal(r.status, 401, JSON.stringify(credencial));
  }
  assert.equal(chamadas.contagem.size, 0);
});

// --------------------------------------------------------------- o `ctx`

test("criterio 2: sem x-kamba-tenant utilizavel e 400 fail-closed, e a porta nao e chamada", async () => {
  const { aplicacao, chamadas } = app();
  const maus: (string | undefined)[] = [
    undefined,
    "",
    "   ",
    "nao-e-uuid",
    "' OR 1=1 --",
    // Um UUID sem a forma canónica: o `eUuid` da porta recusa-o, e recusá-lo
    // aqui é a primeira das duas barreiras do mesmo facto.
    "aaaaaaaaaaaa4aaa8aaaaaaaaaaaaaaa",
  ];
  for (const tenant of maus) {
    const cabecalhos: Record<string, string> = {
      [CABECALHO_INTERNO]: CREDENCIAL,
    };
    if (tenant !== undefined) cabecalhos[CABECALHO_TENANT] = tenant;
    const r = await aplicacao.fetch(
      pedido("/internal/get-order", { ...CTX_DO_CORPO, order_id: ORDER }, cabecalhos),
    );
    assert.equal(r.status, 400, JSON.stringify(tenant));
    assert.deepEqual(await r.json(), { error: "ctx" });
  }
  assert.equal(chamadas.contagem.size, 0, "a porta foi chamada sem ctx");
});

test("criterio 2: um ctx a meio no corpo e 400, e nao se completa por omissao", async () => {
  // **Um `actor` em falta é 400 e não `{kind: \"sistema\"}`**: completar o `ctx`
  // dava ao pedido de uma conversa o actor que o §6.2 reserva ao PAY.
  const { aplicacao, chamadas } = app();
  const corpos = [
    { order_id: ORDER },
    { order_id: ORDER, trace_id: "t" },
    { order_id: ORDER, actor: { kind: "agente", id: "g" } },
    { order_id: ORDER, actor: { kind: "root", id: "g" }, trace_id: "t" },
    { order_id: ORDER, actor: { kind: "agente", id: "" }, trace_id: "t" },
    { order_id: ORDER, actor: "agente", trace_id: "t" },
  ];
  for (const corpo of corpos) {
    const r = await aplicacao.fetch(pedido("/internal/get-order", corpo, BONS));
    assert.equal(r.status, 400, JSON.stringify(corpo));
    assert.deepEqual(await r.json(), { error: "ctx" });
  }
  assert.equal(chamadas.contagem.size, 0);
});

test("um corpo que nao e JSON, ou nao e objecto, e 400", async () => {
  const { aplicacao, chamadas } = app();
  for (const bruto of ["nao-e-json", "[1,2,3]", '"uma cadeia"', "null"]) {
    const r = await aplicacao.fetch(
      new Request("http://127.0.0.1/internal/get-order", {
        method: "POST",
        headers: { ...BONS, "content-type": "application/json" },
        body: bruto,
      }),
    );
    assert.equal(r.status, 400, bruto);
  }
  assert.equal(chamadas.contagem.size, 0);
});

test("um corpo acima do tecto e 413, e nao chega ao JSON.parse", async () => {
  const { aplicacao, chamadas } = app();
  const r = await aplicacao.fetch(
    new Request("http://127.0.0.1/internal/get-order", {
      method: "POST",
      headers: { ...BONS, "content-type": "application/json" },
      body: `{"x":"${"a".repeat(9 * 1024)}"}`,
    }),
  );
  assert.equal(r.status, 413);
  assert.equal(chamadas.contagem.size, 0);
});

// ------------------------------------------------------- os codigos e os estados

test("o NOT_IMPLEMENTED da 501 e o codigo vai no corpo (§3.39)", async () => {
  // **Medido na rota e não no mapa**, que é a diferença entre um caso e uma
  // tautologia: a primeira versão deste caso afirmava
  // `ESTADO_POR_ERRO.NOT_IMPLEMENTED === 501` e mais nada — comparava a tabela
  // consigo mesma e não media tradução nenhuma.
  //
  // O método de ensaio devolve `naoImplementado()`, que é o que os quatro do
  // KAM-045 devolvem hoje, e a asserção é a resposta HTTP: **501**, com o nome
  // do código no corpo. O §3.39 di-lo por extenso: aquele código «pára na API
  // interna do COM, que o traduz para 501».
  const { operacoes } = operacoesDeEnsaio();
  const porta = operacoes.porta as unknown as Record<string, unknown>;
  porta["getOfferView"] = async () => naoImplementado();
  const aplicacao = createApp(undefined, { operacoes, credencial: CREDENCIAL });

  const r = await aplicacao.fetch(
    pedido("/internal/offer-view", { ...CTX_DO_CORPO, sku: "arroz-5kg" }, BONS),
  );
  assert.equal(r.status, 501);
  assert.deepEqual(await r.json(), {
    tipo: "erro",
    erro: "NOT_IMPLEMENTED",
  });
  assert.equal(ESTADO_POR_ERRO.NOT_IMPLEMENTED, 501);
});

test("cada um dos dez codigos sai com o estado da tabela, e o nome no corpo", async () => {
  // **A tabela inteira exercitada pela rota**, e não só a entrada do
  // `NOT_IMPLEMENTED`: o consumidor é o executor da ToolLayer, que precisa do
  // nome para o `ToolResult` (§6.5 trata os três 409 de maneiras diferentes), e
  // o estado é para quem opera. Um código sem entrada na tabela daria
  // `undefined` no estado, que o `Response` recusa — pelo que este caso também
  // afirma que a tabela cobre os dez.
  for (const [codigo, estado] of Object.entries(ESTADO_POR_ERRO)) {
    const { operacoes } = operacoesDeEnsaio();
    const porta = operacoes.porta as unknown as Record<string, unknown>;
    porta["getOrder"] = async () => ({ tipo: "erro" as const, erro: codigo });
    const aplicacao = createApp(undefined, { operacoes, credencial: CREDENCIAL });
    const r = await aplicacao.fetch(
      pedido("/internal/get-order", { ...CTX_DO_CORPO, order_id: ORDER }, BONS),
    );
    assert.equal(r.status, estado, codigo);
    assert.deepEqual(await r.json(), { tipo: "erro", erro: codigo }, codigo);
  }
});

test("o conflito de CAS sai como 409 com tipo conflito, e nao como um erro", async () => {
  // **O segundo movimento da decisão de 2026-11-04, visto de fora.** Antes
  // dela, o `transition` traduzia o conflito para `VALIDATION_ERROR` — isto é,
  // dizia a quem perdeu a corrida que o pedido dele não serve.
  const { aplicacao } = app();
  const r = await aplicacao.fetch(
    pedido(
      "/internal/transition",
      {
        ...CTX_DO_CORPO,
        order_id: ORDER,
        para: "paga",
        expected_version: 3,
        causa: "payment.confirmed",
        evento_id: "e1",
      },
      BONS,
    ),
  );
  assert.equal(r.status, 409);
  const corpo = (await r.json()) as { tipo: string; valor: { version: number } };
  assert.equal(corpo.tipo, "conflito");
  // E **traz a releitura**, que é o que permite reavaliar sem segunda viagem.
  assert.equal(corpo.valor.version, 7);
});

test("um bigint sai como cadeia de digitos, e nao como number", async () => {
  // Acima de 2^53 cêntimos o `JSON.parse` de quem lê arredondava em silêncio, e
  // é a fronteira por onde o `bigint` do PAY entra na porta.
  const { aplicacao } = app();
  const r = await aplicacao.fetch(
    pedido("/internal/get-order", { ...CTX_DO_CORPO, order_id: ORDER }, BONS),
  );
  assert.equal(r.status, 200);
  const texto = await r.text();
  assert.ok(
    texto.includes('"totalMinor":"9007199254740993"'),
    `o total nao saiu como cadeia: ${texto}`,
  );
});

test("KAM-331: o offer-view leva o nome e o precoMinor como cadeia de digitos", async () => {
  // O AGR faz o *fact* `price` deste campo; um `number` arredondava acima de 2^53.
  const { aplicacao } = app();
  const r = await aplicacao.fetch(
    pedido("/internal/offer-view", { ...CTX_DO_CORPO, sku: "arroz-5kg" }, BONS),
  );
  assert.equal(r.status, 200);
  const corpo = (await r.json()) as { valor: Record<string, unknown> };
  assert.equal(corpo.valor["nome"], "Arroz 5 kg");
  assert.equal(corpo.valor["precoMinor"], "1250000");
  assert.equal(corpo.valor["currency"], "AOA");
});

test("KAM-334: o offer-view leva a quantidade e a reservada como cadeias de digitos", async () => {
  // O AGR faz o *fact* `stock` da diferenca; como o `precoMinor`, sao `bigint`.
  const { aplicacao } = app();
  const r = await aplicacao.fetch(
    pedido("/internal/offer-view", { ...CTX_DO_CORPO, sku: "arroz-5kg" }, BONS),
  );
  assert.equal(r.status, 200);
  const corpo = (await r.json()) as { valor: Record<string, unknown> };
  assert.equal(corpo.valor["stockQuantidade"], "20");
  assert.equal(corpo.valor["stockReservada"], "1");
});

test("o propose-cart recusa um rascunho sem identidade, sem chamar o modulo", async () => {
  const { aplicacao, chamadas } = app();
  const incompletos = [
    { contact_id: CONTACTO },
    { contact_id: CONTACTO, draft_id: "d1" },
    { contact_id: CONTACTO, draft_id: "d1", draft_version: 0, entrega_modo: "levantamento", linhas: [{ sku: "s", qty: 1 }] },
    { contact_id: CONTACTO, draft_id: "d1", draft_version: 1, entrega_modo: "aviao", linhas: [{ sku: "s", qty: 1 }] },
    { contact_id: CONTACTO, draft_id: "d1", draft_version: 1, entrega_modo: "levantamento", linhas: [] },
    { contact_id: CONTACTO, draft_id: "d1", draft_version: 1, entrega_modo: "levantamento", linhas: [{ sku: "s", qty: 0 }] },
    { contact_id: CONTACTO, draft_id: "d1", draft_version: 1, entrega_modo: "levantamento", linhas: [{ sku: "s", qty: QUANTIDADE_MAXIMA_POR_LINHA + 1 }] },
    { contact_id: "nao-e-uuid", draft_id: "d1", draft_version: 1, entrega_modo: "levantamento", linhas: [{ sku: "s", qty: 1 }] },
  ];
  for (const corpo of incompletos) {
    const r = await aplicacao.fetch(
      pedido("/internal/propose-cart", { ...CTX_DO_CORPO, ...corpo }, BONS),
    );
    assert.equal(r.status, 400, JSON.stringify(corpo));
    assert.deepEqual(await r.json(), {
      tipo: "erro",
      erro: "VALIDATION_ERROR",
    });
  }
  assert.equal(chamadas.contagem.get("proposeCart"), undefined);
});

test("o propose-cart nao devolve o draft_hash", async () => {
  // Um *hash* de rascunho na resposta de uma tool `read` era um valor que o
  // modelo podia citar sem o entender, e é estado interno da *saga*.
  const { aplicacao } = app();
  const r = await aplicacao.fetch(
    pedido(
      "/internal/propose-cart",
      {
        ...CTX_DO_CORPO,
        contact_id: CONTACTO,
        draft_id: "d1",
        draft_version: 1,
        entrega_modo: "levantamento",
        linhas: [{ sku: "arroz-5kg", qty: 2 }],
      },
      BONS,
    ),
  );
  assert.equal(r.status, 200);
  const texto = await r.text();
  assert.ok(!texto.includes("draftHash"), texto);
  assert.ok(!texto.includes("draft_hash"), texto);
  assert.ok(texto.includes('"total_minor":"2500000"'), texto);
});

test("o propose-cart so devolve as recusadas a quem as pede (KAM-392)", async () => {
  const { aplicacao } = app();
  const corpo = {
    ...CTX_DO_CORPO,
    contact_id: CONTACTO,
    draft_id: "d1",
    draft_version: 1,
    entrega_modo: "levantamento",
    linhas: [{ sku: "arroz-5kg", qty: 2 }],
  };
  for (const pedida of [undefined, false, "true", 1]) {
    const r = await aplicacao.fetch(
      pedido("/internal/propose-cart", { ...corpo, recusa_por_linha: pedida }, BONS),
    );
    const { valor } = (await r.json()) as { valor: Record<string, unknown> };
    assert.equal("recusadas" in valor, false, String(pedida));
  }
  const r = await aplicacao.fetch(
    pedido("/internal/propose-cart", { ...corpo, recusa_por_linha: true }, BONS),
  );
  const { valor } = (await r.json()) as { valor: Record<string, unknown> };
  assert.deepEqual(valor["recusadas"], [{ sku: "arroz-5kg", qty: 2, erro: "OUT_OF_STOCK" }]);
});

// ------------------------------------------------------------------ as outras rotas

test("o create-order sem cart_id e 400, e a saga nao corre", async () => {
  // **O `cart_id` é obrigatório nesta rota desde a revisão adversarial.** O
  // `cartIdValido` do `create_order.ts` — a comparação em tempo constante que
  // liga o botão `confirm:{cart_id}` ao rascunho — só corre se o pedido o
  // trouxer: omiti-lo saltava a barreira **sem recusa**, e a superfície nova
  // deixava optar por não a ter. O caso anterior mandava exactamente esse corpo
  // e afirmava **200** — codificava o contorno como aceitável.
  const { aplicacao, chamadas } = app();
  const base = {
    ...CTX_DO_CORPO,
    contact_id: CONTACTO,
    draft_id: "d1",
    draft_version: 1,
    entrega_modo: "levantamento",
    linhas: [{ sku: "arroz-5kg", qty: 1 }],
    total_esperado_minor: "2500000",
  };
  for (const cartId of [undefined, "", 42, null]) {
    const corpo =
      cartId === undefined ? base : { ...base, cart_id: cartId as never };
    const r = await aplicacao.fetch(pedido("/internal/create-order", corpo, BONS));
    assert.equal(r.status, 400, JSON.stringify(cartId));
    assert.deepEqual(await r.json(), { tipo: "erro", erro: "VALIDATION_ERROR" });
  }
  assert.equal(chamadas.contagem.get("createOrderDaSaga"), undefined);

  // E o caminho legítimo, **sem o qual os quatro de cima não dizem nada**: com
  // `cart_id`, a saga corre.
  const r = await aplicacao.fetch(
    pedido(
      "/internal/create-order",
      { ...base, cart_id: "C7H3Q9ABCDEFGHJKMNPQRSTVWX" },
      BONS,
    ),
  );
  assert.equal(r.status, 200);
  assert.equal(chamadas.contagem.get("createOrderDaSaga"), 1);
});

test("um corpo com caracteres multi-octeto conta em octetos e nao em UTF-16", async () => {
  // O `CORPO_MAXIMO` diz «em octetos» e o `String.length` conta unidades
  // UTF-16: 8192 caracteres de três octetos são ~24 KiB a entrar no
  // `JSON.parse`, que é o que o tecto diz impedir. O caso que o media usava
  // ASCII, onde as duas contagens coincidem. Achado da revisão adversarial.
  const { aplicacao, chamadas } = app();
  const tresOctetos = "\u4e00".repeat(3 * 1024); // 3072 caracteres, 9216 octetos
  assert.ok(tresOctetos.length < CORPO_MAXIMO, "o caso deixou de medir o UTF-16");
  assert.ok(Buffer.byteLength(tresOctetos, "utf8") > CORPO_MAXIMO);
  const r = await aplicacao.fetch(
    new Request("http://127.0.0.1/internal/get-order", {
      method: "POST",
      headers: { ...BONS, "content-type": "application/json" },
      body: `{"x":"${tresOctetos}"}`,
    }),
  );
  assert.equal(r.status, 413);
  assert.equal(chamadas.contagem.size, 0);
});

test("um GET numa rota /internal/* nao e servido, e nao devolve 200", async () => {
  // As rotas são `POST`. Um `GET` que respondesse era uma superfície que
  // ninguém desenhou — e um `GET` é o que um *crawler* tenta primeiro.
  const { aplicacao } = app();
  for (const rota of ROTAS) {
    const r = await aplicacao.fetch(
      new Request(`http://127.0.0.1${rota}`, { method: "GET", headers: BONS }),
    );
    assert.notEqual(r.status, 200, rota);
  }
});

test("sem a API montada, o /internal/* responde 503 e nao 404", async () => {
  // Um 404 dizia «essa rota não existe» — e ela existe, só não está montada,
  // que é um defeito de arranque e não um pedido errado.
  const aplicacao = createApp();
  for (const rota of ROTAS) {
    const r = await aplicacao.fetch(pedido(rota, CTX_DO_CORPO, BONS));
    assert.equal(r.status, 503, rota);
  }
});

// ------------------------------------------------------------------- /metrics

test("criterio 8: o /metrics serve as duas metricas, sem credencial e em texto", async () => {
  // **Os contadores sobem primeiro, e isso é o que torna a asserção do `OBS-I`
  // falsificável.** A primeira versão deste caso corria sobre uma população
  // vazia: o `!corpo.includes(TENANT)` passava mesmo que a exposição ganhasse
  // uma etiqueta de tenant, porque não havia série nenhuma com valor. Achado da
  // revisão adversarial.
  //
  // Faz-se subir pelo caminho real — uma consulta sem filtro é recusada pelo
  // `repoBase` e incrementa o `com_repo_filtro_em_falta_total`, e uma com filtro
  // incrementa o `com_repo_consultas_total` —, e não chamando o contador à mão:
  // o que se quer medir é que o que o repo-base conta é o que a rota serve.
  const repo = repoBase(
    { async query() { return { rows: [] }; } },
    TENANT,
  );
  await assert.rejects(() => repo.noTenant("SELECT 1", []), FiltroEmFaltaError);
  await repo.noTenant("SELECT 1 WHERE tenant_id = $1", []);

  const { aplicacao } = app();
  const r = await aplicacao.fetch(
    new Request("http://127.0.0.1/metrics", { method: "GET" }),
  );
  assert.equal(r.status, 200);
  assert.equal(r.headers.get("content-type"), TIPO_DE_CONTEUDO);
  const corpo = await r.text();
  for (const nome of [
    "com_repo_filtro_em_falta_total",
    "com_repo_consultas_total",
  ]) {
    assert.ok(corpo.includes(`# TYPE ${nome} counter`), nome);
    assert.ok(corpo.includes(`${nome}{filtro="tenant"}`), nome);
  }
  // **As duas séries do `tenant` têm valor**, pelo que a asserção de baixo corre
  // sobre uma população que existe. Lê-se o número do corpo e não do contador,
  // que é o ponto: é a exposição que se mede.
  for (const nome of [
    "com_repo_filtro_em_falta_total",
    "com_repo_consultas_total",
  ]) {
    const achado = new RegExp(`${nome}\\{filtro="tenant"\\} (\\d+)`).exec(corpo);
    assert.ok(achado !== null, nome);
    assert.ok(Number(achado?.[1]) > 0, `${nome} ficou a zero: ${achado?.[1]}`);
  }
  // **Nenhum identificador em etiqueta** (`OBS-I`): a única etiqueta é o filtro.
  assert.ok(!corpo.includes(TENANT), "um tenant_id saiu numa etiqueta");
});

test("o /healthz continua sem credencial", async () => {
  const { aplicacao } = app();
  const r = await aplicacao.fetch(
    new Request("http://127.0.0.1/healthz", { method: "GET" }),
  );
  assert.equal(r.status, 200);
});

// ------------------------------------------------- KAM-099: o painel do dono

test("KAM-099: o list-offers chama a operacao com o tenant do cabecalho", async () => {
  tenantsDasOfertas.length = 0;
  const { aplicacao, chamadas } = app();
  const r = await aplicacao.fetch(
    pedido(
      "/internal/list-offers",
      { actor: { kind: "dono", id: "dono-1" }, trace_id: "t", tenant_id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb" },
      BONS,
    ),
  );
  assert.deepEqual(tenantsDasOfertas, [TENANT]);
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), { tipo: "ok", valor: { itens: [], truncada: false } });
  assert.equal(chamadas.contagem.get("listarOfertas"), 1);
});

test("KAM-099: o update-offer le o preco como bigint e devolve-o como cadeia", async () => {
  alteracoes.length = 0;
  const { aplicacao } = app();
  const r = await aplicacao.fetch(
    pedido(
      "/internal/update-offer",
      {
        actor: { kind: "dono", id: "dono-1" },
        trace_id: "t",
        sku: "arroz-5kg",
        preco_tipo: "fixo",
        preco_minor: "1500000",
        stock: 7,
        versao: "2026-11-02T11:00:00.000001Z",
      },
      BONS,
    ),
  );
  assert.equal(r.status, 200);
  const corpo = (await r.json()) as { valor: { precoMinor: unknown } };
  assert.equal(corpo.valor.precoMinor, "1500000");
  assert.equal(alteracoes[0]?.preco?.minor, 1_500_000n);
  assert.equal(alteracoes[0]?.stock, 7);
});

test("KAM-390: o update-offer so com o stock nao leva preco nenhum", async () => {
  alteracoes.length = 0;
  const { aplicacao } = app();
  const corpo = {
    actor: { kind: "dono", id: "dono-1" }, trace_id: "t", sku: "arroz-5kg", stock: 7,
    versao: "2026-11-02T11:00:00.000001Z",
  };
  assert.equal((await aplicacao.fetch(pedido("/internal/update-offer", corpo, BONS))).status, 200);
  assert.deepEqual([alteracoes[0]?.preco, alteracoes[0]?.stock], [null, 7]);
});

test("KAM-385: o update-offer le o codigo de barras, e o null que o tira", async () => {
  const { aplicacao } = app();
  for (const codigo of ["4006381333931", null]) {
    alteracoes.length = 0;
    const corpo = { sku: "arroz-5kg", versao: "2026-11-02T11:00:00.000001Z", codigo_barras: codigo, actor: { kind: "dono", id: "d" }, trace_id: "t" };
    assert.equal((await aplicacao.fetch(pedido("/internal/update-offer", corpo, BONS))).status, 200);
    assert.deepEqual([alteracoes[0]?.preco, alteracoes[0]?.codigoBarras], [null, codigo]);
  }
  const numero = { sku: "arroz-5kg", versao: "v", codigo_barras: 4006381333931, actor: { kind: "dono", id: "d" }, trace_id: "t" };
  assert.equal((await aplicacao.fetch(pedido("/internal/update-offer", numero, BONS))).status, 400);
});

test("KAM-099: o update-offer sem versao, com preco fracionario ou stock nao inteiro e 400", async () => {
  const base = {
    actor: { kind: "dono", id: "dono-1" },
    trace_id: "t",
    sku: "arroz-5kg",
    preco_tipo: "fixo",
    preco_minor: "1500000",
    versao: "2026-11-02T11:00:00.000001Z",
  };
  const maus = [
    { ...base, versao: undefined },
    { ...base, preco_minor: 12.5 },
    { ...base, preco_minor: "-3" },
    { ...base, stock: 2.5 },
    { ...base, stock: "7" },
    { ...base, sku: "" },
    // KAM-390: o preço falta inteiro ou não falta.
    { ...base, stock: 7, preco_tipo: undefined },
    { ...base, stock: 7, preco_minor: undefined },
  ];
  for (const corpo of maus) {
    const { aplicacao, chamadas } = app();
    const r = await aplicacao.fetch(pedido("/internal/update-offer", corpo, BONS));
    assert.equal(r.status, 400, JSON.stringify(corpo));
    assert.equal(chamadas.contagem.get("alterarOferta"), undefined);
  }
});

// ------------------------------------------------ KAM-190: as leituras do painel

test("KAM-190: o get-offer chama a operacao com o tenant do cabecalho e o sku, e o preco sai como cadeia", async () => {
  leiturasDoPainel.length = 0;
  const { aplicacao } = app();
  const r = await aplicacao.fetch(
    pedido(
      "/internal/get-offer",
      { actor: { kind: "dono", id: "dono-1" }, trace_id: "t", sku: "arroz-5kg", tenant_id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb" },
      BONS,
    ),
  );
  assert.equal(r.status, 200);
  const corpo = (await r.json()) as { valor: { precoMinor: unknown } };
  assert.equal(corpo.valor.precoMinor, "9007199254740993");
  assert.deepEqual(leiturasDoPainel, [{ metodo: "obterOferta", tenantId: TENANT, sku: "arroz-5kg" }]);
});

test("KAM-190: o get-offer sem sku, ou com um sku que nao e cadeia, e 400 e nao chama nada", async () => {
  for (const sku of [undefined, "", 7, null]) {
    const { aplicacao, chamadas } = app();
    const r = await aplicacao.fetch(pedido("/internal/get-offer", { actor: { kind: "dono", id: "d" }, trace_id: "t", sku }, BONS));
    assert.equal(r.status, 400, JSON.stringify(sku));
    assert.equal(chamadas.contagem.get("obterOferta"), undefined);
  }
});

test("KAM-190: o channel-view chama a operacao com o tenant do cabecalho, e um tenant no corpo nao a desloca", async () => {
  leiturasDoPainel.length = 0;
  const { aplicacao } = app();
  const r = await aplicacao.fetch(
    pedido(
      "/internal/channel-view",
      { actor: { kind: "dono", id: "dono-1" }, trace_id: "t", tenant_id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb" },
      BONS,
    ),
  );
  assert.equal(r.status, 200);
  const corpo = (await r.json()) as { valor: Record<string, unknown> };
  assert.equal(corpo.valor["tectoPedidoMinor"], "5000000");
  assert.deepEqual(corpo.valor["avisos"], ["conduta_em_analise"]);
  assert.deepEqual(leiturasDoPainel, [{ metodo: "vistaDoCanal", tenantId: TENANT }]);
});

test("KAM-190: o list-orders passa o intervalo do corpo ao filtro, e um valor que nao e cadeia passa vazio", async () => {
  filtrosDasEncomendas.length = 0;
  const { aplicacao } = app();
  const base = { actor: { kind: "dono", id: "d" }, trace_id: "t", estado: "paga" };
  await aplicacao.fetch(pedido("/internal/list-orders", { ...base, criado_desde: "2026-11-01T00:00:00Z", criado_ate: "2026-11-02T00:00:00Z" }, BONS));
  await aplicacao.fetch(pedido("/internal/list-orders", { ...base, criado_desde: 17 }, BONS));
  await aplicacao.fetch(pedido("/internal/list-orders", base, BONS));
  await aplicacao.fetch(pedido("/internal/list-orders", { ...base, criado_desde: null, criado_ate: null }, BONS));
  assert.deepEqual(filtrosDasEncomendas, [
    { estado: "paga", criadoDesde: "2026-11-01T00:00:00Z", criadoAte: "2026-11-02T00:00:00Z" },
    // Ignora-lo devolvia o historico inteiro a quem pediu um intervalo mal escrito.
    { estado: "paga", criadoDesde: "" },
    { estado: "paga" },
    // O `null` e «sem esta ponta», que e o contrato (`string | null`).
    { estado: "paga" },
  ]);
});

test("KAM-409: o list-orders passa o nao_concluidas tal como veio, para o modulo o recusar", async () => {
  filtrosDasEncomendas.length = 0;
  const { aplicacao } = app();
  const base = { actor: { kind: "agente", id: "g" }, trace_id: "t", contact_id: "c" };
  for (const valor of [true, "sim"]) {
    await aplicacao.fetch(pedido("/internal/list-orders", { ...base, nao_concluidas: valor }, BONS));
  }
  assert.deepEqual(filtrosDasEncomendas, [
    { contactId: "c", naoConcluidas: true },
    { contactId: "c", naoConcluidas: "sim" },
  ]);
});

/** KAM-219: faz subir o contador da guarda pelo caminho real — um `comTenant` cuja base recusa o tecto. */
async function recusaNoTecto(): Promise<number> {
  const cliente = { async query() { return { rows: [] }; } };
  const erro = Object.assign(new Error("permission denied for table trust_level"), { code: "42501" });
  await assert.rejects(comTenant(cliente, "0b6f1d2e-3c4a-4b5c-8d6e-7f8091a2b3c4", async () => { throw erro; }));
  return METRICAS_DA_GUARDA.recusas();
}

test("KAM-219: o /metrics do COM serve a recusa da base sobre o tecto, com o valor do processo", async () => {
  const n = await recusaNoTecto();
  assert.ok(n >= 1);
  const { aplicacao } = app();
  const corpo = await (await aplicacao.fetch(new Request("http://127.0.0.1/metrics", { method: "GET" }))).text();
  assert.match(corpo, /^# TYPE tenant_guard_tecto_recusado_total counter$/m);
  assert.match(corpo, new RegExp(`^tenant_guard_tecto_recusado_total ${n}$`, "m"));
});

// ------------------------------------------------------------- /internal/screen

test("KAM-222: o screen recebe o tenant do cabecalho e o pedido do corpo", async () => {
  pedidosDeScreen.length = 0;
  const { aplicacao, chamadas } = app();
  const r = await aplicacao.fetch(
    pedido(
      "/internal/screen",
      {
        ...CTX_DO_CORPO,
        sujeito_tipo: "condicoes",
        sujeito_ref: ORDER,
        textos: ["entrega combinada consigo"],
        finalidade: "classificacao_de_condicoes",
        prazo_ms: 6_000,
        // Um tenant no corpo não desloca o `ctx`.
        tenant_id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
      },
      BONS,
    ),
  );
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), {
    tipo: "ok",
    valor: { decisao: "permitida", regras: ["moda"], versao_politica: "2026.11.0", confianca: 0.95 },
  });
  assert.equal(chamadas.contagem.get("screen"), 1);
  assert.deepEqual(pedidosDeScreen, [
    {
      tenantId: TENANT,
      pedido: {
        sujeitoTipo: "condicoes",
        sujeitoRef: ORDER,
        categoriaDeclarada: null,
        textos: ["entrega combinada consigo"],
        finalidade: "classificacao_de_condicoes",
        prazoMs: 6_000,
      },
    },
  ]);
});

test("KAM-222: um corpo de screen que nao valida da 400, e o screen nao corre", async () => {
  const { aplicacao, chamadas } = app();
  // O sujeito aceite decide-o a operação (`screening.test.ts`); aqui, só a forma.
  const bom = {
    sujeito_tipo: "condicoes",
    sujeito_ref: ORDER,
    textos: ["x"],
    finalidade: "classificacao_de_condicoes",
    prazo_ms: 6_000,
  };
  const maus: Record<string, unknown>[] = [
    { ...bom, sujeito_tipo: "" },
    { ...bom, sujeito_tipo: 7 },
    { ...bom, sujeito_tipo: undefined },
    { ...bom, sujeito_ref: "" },
    { ...bom, sujeito_ref: "r".repeat(201) },
    { ...bom, categoria_declarada: 7 },
    { ...bom, textos: [] },
    { ...bom, textos: "x" },
    { ...bom, textos: ["x", 1] },
    { ...bom, textos: Array.from({ length: 51 }, () => "x") },
    // KAM-230: a finalidade e o prazo, obrigatórios. Que a finalidade seja a
    // do sujeito decide-o a operação; aqui, só a forma.
    { ...bom, finalidade: undefined },
    { ...bom, finalidade: "" },
    { ...bom, finalidade: 7 },
    { ...bom, prazo_ms: undefined },
    { ...bom, prazo_ms: 0 },
    { ...bom, prazo_ms: 1.5 },
    { ...bom, prazo_ms: "6000" },
    { ...bom, prazo_ms: 20_001 },
  ];
  for (const corpo of maus) {
    const r = await aplicacao.fetch(pedido("/internal/screen", { ...CTX_DO_CORPO, ...corpo }, BONS));
    assert.equal(r.status, 400, JSON.stringify(corpo).slice(0, 60));
    assert.deepEqual(await r.json(), { tipo: "erro", erro: "VALIDATION_ERROR" });
  }
  assert.equal(chamadas.contagem.get("screen") ?? 0, 0);
});

test("KAM-222: um screen que falha sai 503 com o codigo, e nao 200", async () => {
  const { operacoes } = operacoesDeEnsaio();
  const aplicacao = createApp(undefined, {
    operacoes: { ...operacoes, screen: async () => erro("UPSTREAM_DOWN") },
    credencial: CREDENCIAL,
  });
  const r = await aplicacao.fetch(
    pedido(
      "/internal/screen",
      {
        ...CTX_DO_CORPO,
        sujeito_tipo: "condicoes",
        sujeito_ref: ORDER,
        textos: ["x"],
        finalidade: "classificacao_de_condicoes",
        prazo_ms: 6_000,
      },
      BONS,
    ),
  );
  assert.equal(r.status, 503);
  assert.deepEqual(await r.json(), { tipo: "erro", erro: "UPSTREAM_DOWN" });
});

// ------------------------------------------------- KAM-119: o tecto do screen

/** Um corpo de `screen` com `octetos` de texto, em caracteres de dois octetos. */
function corpoDeScreenCom(octetos: number): string {
  return JSON.stringify({
    ...CTX_DO_CORPO,
    sujeito_tipo: "produto",
    sujeito_ref: "vestido-01",
    finalidade: "classificacao_de_catalogo",
    prazo_ms: 10_000,
    // «é» tem dois octetos em UTF-8: o tecto mede-se em octetos.
    textos: Array.from({ length: 24 }, () => "\u00e9".repeat(Math.floor(octetos / 48))),
  });
}

test("KAM-119: o screen aceita um corpo de 20 KiB, e as outras rotas nao", async () => {
  assert.equal(CORPO_MAXIMO_POR_ROTA["/internal/screen"], 32 * 1024);
  pedidosDeScreen.length = 0;
  const { aplicacao, chamadas } = app();
  const corpo = corpoDeScreenCom(20 * 1024);
  assert.ok(Buffer.byteLength(corpo, "utf8") > 20 * 1024 - 512);
  assert.ok(Buffer.byteLength(corpo, "utf8") > CORPO_MAXIMO);
  const r = await aplicacao.fetch(
    new Request("http://127.0.0.1/internal/screen", {
      method: "POST",
      headers: { ...BONS, "content-type": "application/json" },
      body: corpo,
    }),
  );
  assert.equal(r.status, 200);
  assert.equal(chamadas.contagem.get("screen"), 1);
  assert.equal(pedidosDeScreen[0]?.pedido.sujeitoTipo, "produto");

  // O mesmo tamanho noutra rota é 413, e não chega a operação nenhuma.
  for (const rota of ["/internal/get-offer", "/internal/upsert-product-draft", "/internal/publish-product"]) {
    const outra = await aplicacao.fetch(
      new Request(`http://127.0.0.1${rota}`, {
        method: "POST",
        headers: { ...BONS, "content-type": "application/json" },
        body: corpo,
      }),
    );
    assert.equal(outra.status, 413, rota);
  }
  assert.equal(chamadas.contagem.get("obterOferta") ?? 0, 0);
  assert.equal(chamadas.contagem.get("upsertProductDraft") ?? 0, 0);
  assert.equal(chamadas.contagem.get("publicarProduto") ?? 0, 0);
});

test("KAM-119: acima dos 32 KiB o screen tambem e 413", async () => {
  const { aplicacao, chamadas } = app();
  const corpo = corpoDeScreenCom(33 * 1024);
  assert.ok(Buffer.byteLength(corpo, "utf8") > 32 * 1024);
  const r = await aplicacao.fetch(
    new Request("http://127.0.0.1/internal/screen", {
      method: "POST",
      headers: { ...BONS, "content-type": "application/json" },
      body: corpo,
    }),
  );
  assert.equal(r.status, 413);
  assert.equal(chamadas.contagem.get("screen") ?? 0, 0);
});

// ------------------------------------- KAM-119: /internal/upsert-product-draft

const RASCUNHO_BOM = { sku: "vestido-01", nome: "Vestido de festa", preco_tipo: "fixo", preco_minor: "1250000" };

test("KAM-119: o upsert-product-draft passa o tenant do cabecalho e os termos no atributos", async () => {
  rascunhosDeProduto.length = 0;
  const { aplicacao, chamadas } = app();
  const r = await aplicacao.fetch(
    pedido(
      "/internal/upsert-product-draft",
      { ...CTX_DO_CORPO, ...RASCUNHO_BOM, stock_modo: "garantido", tenant_id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb" },
      BONS,
    ),
  );
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), { tipo: "ok", valor: { sku: "vestido-01", registo_id: null } });
  assert.equal(chamadas.contagem.get("upsertProductDraft"), 1);
  assert.deepEqual(rascunhosDeProduto, [
    {
      tenantId: TENANT,
      d: {
        sku: "vestido-01",
        nome: "Vestido de festa",
        atributos: { preco_tipo: "fixo", preco_minor: "1250000", stock_modo: "garantido" },
      },
    },
  ]);

  // `sob_consulta`, com `preco_minor` nulo e sem `stock_modo`: o `atributos` não
  // leva a chave, e quem decide a omissão é o módulo.
  rascunhosDeProduto.length = 0;
  const sob = await aplicacao.fetch(
    pedido(
      "/internal/upsert-product-draft",
      { ...CTX_DO_CORPO, sku: "bolo", nome: "Bolo por encomenda", preco_tipo: "sob_consulta", preco_minor: null },
      BONS,
    ),
  );
  assert.equal(sob.status, 200);
  assert.deepEqual(rascunhosDeProduto[0]?.d.atributos, { preco_tipo: "sob_consulta", preco_minor: null });
});

test("KAM-209: a categoria do corpo vai no ProductDraft, e uma que nao e texto da 400", async () => {
  rascunhosDeProduto.length = 0;
  const { aplicacao, chamadas } = app();
  const r = await aplicacao.fetch(
    pedido("/internal/upsert-product-draft", { ...CTX_DO_CORPO, ...RASCUNHO_BOM, categoria: "moda" }, BONS),
  );
  assert.equal(r.status, 200);
  assert.equal(rascunhosDeProduto[0]?.d.categoria, "moda");
  // Sem categoria no corpo, o `ProductDraft` não leva a chave.
  rascunhosDeProduto.length = 0;
  await aplicacao.fetch(pedido("/internal/upsert-product-draft", { ...CTX_DO_CORPO, ...RASCUNHO_BOM }, BONS));
  assert.equal("categoria" in (rascunhosDeProduto[0]?.d ?? {}), false);
  const antes = chamadas.contagem.get("upsertProductDraft") ?? 0;
  const mau = await aplicacao.fetch(
    pedido("/internal/upsert-product-draft", { ...CTX_DO_CORPO, ...RASCUNHO_BOM, categoria: 3 }, BONS),
  );
  assert.equal(mau.status, 400);
  assert.equal(chamadas.contagem.get("upsertProductDraft") ?? 0, antes);
});

test("KAM-119: um corpo de upsert-product-draft que nao valida da 400, e a porta nao e chamada", async () => {
  const { aplicacao, chamadas } = app();
  const maus: Record<string, unknown>[] = [
    { ...RASCUNHO_BOM, sku: "" },
    { ...RASCUNHO_BOM, sku: 7 },
    { ...RASCUNHO_BOM, nome: "" },
    { ...RASCUNHO_BOM, nome: ["x"] },
    { ...RASCUNHO_BOM, preco_tipo: 1 },
    { ...RASCUNHO_BOM, preco_minor: undefined },
    { ...RASCUNHO_BOM, preco_minor: "12,5" },
    { ...RASCUNHO_BOM, preco_minor: 12.5 },
    { ...RASCUNHO_BOM, preco_minor: "-1" },
    { ...RASCUNHO_BOM, stock_modo: 3 },
  ];
  for (const corpo of maus) {
    const r = await aplicacao.fetch(pedido("/internal/upsert-product-draft", { ...CTX_DO_CORPO, ...corpo }, BONS));
    assert.equal(r.status, 400, JSON.stringify(corpo));
    assert.deepEqual(await r.json(), { tipo: "erro", erro: "VALIDATION_ERROR" });
  }
  assert.equal(chamadas.contagem.get("upsertProductDraft") ?? 0, 0);
});

test("KAM-119: uma recusa do upsert-product-draft sai com o codigo e o estado da tabela", async () => {
  const { operacoes } = operacoesDeEnsaio();
  const aplicacao = createApp(undefined, {
    operacoes: { ...operacoes, porta: { ...operacoes.porta, upsertProductDraft: async () => erro("VALIDATION_ERROR") } },
    credencial: CREDENCIAL,
  });
  const r = await aplicacao.fetch(pedido("/internal/upsert-product-draft", { ...CTX_DO_CORPO, ...RASCUNHO_BOM }, BONS));
  assert.equal(r.status, 400);
  assert.deepEqual(await r.json(), { tipo: "erro", erro: "VALIDATION_ERROR" });
});

// ------------------------------------------- KAM-119: /internal/publish-product

const PUBLICACAO_BOA = { sku: "vestido-01", confirmacao: { actor_id: "msg-1", em: "2026-11-19T10:00:00Z" } };

test("KAM-119: o publish-product passa o tenant do cabecalho e a confirmacao como do dono", async () => {
  publicacoes.length = 0;
  const { aplicacao, chamadas } = app();
  const r = await aplicacao.fetch(
    pedido(
      "/internal/publish-product",
      // O `kind` do corpo não conta: a confirmação é sempre do dono.
      { ...CTX_DO_CORPO, ...PUBLICACAO_BOA, confirmacao: { ...PUBLICACAO_BOA.confirmacao, kind: "agente" }, tenant_id: "b" },
      BONS,
    ),
  );
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), { tipo: "ok" });
  assert.equal(chamadas.contagem.get("publicarProduto"), 1);
  // A porta não é chamada: a publicação é a operação que confere a decisão.
  assert.equal(chamadas.contagem.get("publishProduct") ?? 0, 0);
  assert.deepEqual(publicacoes, [
    {
      tenantId: TENANT,
      pedido: { sku: "vestido-01", confirmacao: { actor: { kind: "dono", id: "msg-1" }, em: "2026-11-19T10:00:00Z" } },
    },
  ]);
});

test("KAM-231: o publish-product passa a quantidade do dono, e so um inteiro nao negativo", async () => {
  publicacoes.length = 0;
  const { aplicacao, chamadas } = app();
  const r = await aplicacao.fetch(
    pedido("/internal/publish-product", { ...CTX_DO_CORPO, ...PUBLICACAO_BOA, stock: 12 }, BONS),
  );
  assert.equal(r.status, 200);
  assert.equal((publicacoes[0] as { pedido: { stock?: number } }).pedido.stock, 12);
  for (const stock of [-1, 1.5, "12", null, true]) {
    const mau = await aplicacao.fetch(
      pedido("/internal/publish-product", { ...CTX_DO_CORPO, ...PUBLICACAO_BOA, stock }, BONS),
    );
    assert.equal(mau.status, 400, JSON.stringify(stock));
  }
  assert.equal(chamadas.contagem.get("publicarProduto"), 1);
});

test("KAM-362: o publish-product passa a chave da fotografia, e so texto", async () => {
  publicacoes.length = 0;
  const { aplicacao } = app();
  const enviar = (foto_ref: unknown) =>
    aplicacao.fetch(pedido("/internal/publish-product", { ...CTX_DO_CORPO, ...PUBLICACAO_BOA, foto_ref }, BONS));
  assert.equal((await enviar("t/x")).status, 200);
  assert.equal((publicacoes[0] as { pedido: { fotoRef?: string } }).pedido.fotoRef, "t/x");
  for (const mau of [1, null, ["t/x"]]) assert.equal((await enviar(mau)).status, 400);
  assert.equal(publicacoes.length, 1);
});

test("KAM-119: um corpo de publish-product que nao valida da 400, e a operacao nao corre", async () => {
  const { aplicacao, chamadas } = app();
  const maus: Record<string, unknown>[] = [
    { ...PUBLICACAO_BOA, sku: "" },
    { ...PUBLICACAO_BOA, sku: 1 },
    { ...PUBLICACAO_BOA, confirmacao: undefined },
    { ...PUBLICACAO_BOA, confirmacao: "msg-1" },
    { ...PUBLICACAO_BOA, confirmacao: [] },
    { ...PUBLICACAO_BOA, confirmacao: { em: "2026-11-19T10:00:00Z" } },
    { ...PUBLICACAO_BOA, confirmacao: { actor_id: "", em: "2026-11-19T10:00:00Z" } },
    { ...PUBLICACAO_BOA, confirmacao: { actor_id: "msg-1" } },
    { ...PUBLICACAO_BOA, confirmacao: { actor_id: "msg-1", em: 7 } },
  ];
  for (const corpo of maus) {
    const r = await aplicacao.fetch(pedido("/internal/publish-product", { ...CTX_DO_CORPO, ...corpo }, BONS));
    assert.equal(r.status, 400, JSON.stringify(corpo));
    assert.deepEqual(await r.json(), { tipo: "erro", erro: "VALIDATION_ERROR" });
  }
  assert.equal(chamadas.contagem.get("publicarProduto") ?? 0, 0);
});

test("KAM-119: o publish-product devolve a recusa e o conflito com o estado da tabela", async () => {
  const { operacoes } = operacoesDeEnsaio();
  for (const [resultado, estado, corpo] of [
    [erro<void>("VALIDATION_ERROR"), 400, { tipo: "erro", erro: "VALIDATION_ERROR" }],
    [erro<void>("NOT_FOUND"), 404, { tipo: "erro", erro: "NOT_FOUND" }],
    [erro<void>("UPSTREAM_DOWN"), 503, { tipo: "erro", erro: "UPSTREAM_DOWN" }],
    // O nome mudou entre a conferência e a tranca: «relê e reavalia».
    [conflito<void>(undefined), 409, { tipo: "conflito" }],
  ] as const) {
    const aplicacao = createApp(undefined, {
      operacoes: { ...operacoes, publicarProduto: async () => resultado },
      credencial: CREDENCIAL,
    });
    const r = await aplicacao.fetch(pedido("/internal/publish-product", { ...CTX_DO_CORPO, ...PUBLICACAO_BOA }, BONS));
    assert.equal(r.status, estado);
    assert.deepEqual(await r.json(), corpo);
  }
});

test("KAM-119: sem x-kamba-tenant, as duas rotas novas sao 400 e nada corre", async () => {
  const { aplicacao, chamadas } = app();
  for (const [rota, corpo] of [
    ["/internal/upsert-product-draft", RASCUNHO_BOM],
    ["/internal/publish-product", PUBLICACAO_BOA],
  ] as const) {
    const r = await aplicacao.fetch(pedido(rota, { ...CTX_DO_CORPO, ...corpo }, { [CABECALHO_INTERNO]: CREDENCIAL }));
    assert.equal(r.status, 400, rota);
    const semCredencial = await aplicacao.fetch(pedido(rota, { ...CTX_DO_CORPO, ...corpo }, { [CABECALHO_TENANT]: TENANT }));
    assert.equal(semCredencial.status, 401, rota);
  }
  assert.equal(chamadas.contagem.size, 0);
});

// ------------------------------------------- KAM-206: /internal/order-contact

test("KAM-206: o order-contact leva o tenant do cabecalho e o actor do corpo, e devolve so a mascara", async () => {
  contactosPedidos.length = 0;
  const { aplicacao, chamadas } = app();
  const r = await aplicacao.fetch(
    pedido("/internal/order-contact", { ...CTX_DO_CORPO, actor: { kind: "dono", id: "caso-a" }, order_id: ORDER, tenant_id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb" }, BONS),
  );
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), { tipo: "ok", valor: { orderId: ORDER, telefoneMascarado: "••• ••• 789" } });
  assert.deepEqual(contactosPedidos, [{ tenantId: TENANT, actor: "dono", orderId: ORDER }]);
  assert.equal(chamadas.contagem.get("contactoDaEncomenda"), 1);
  const semId = await aplicacao.fetch(pedido("/internal/order-contact", { ...CTX_DO_CORPO }, BONS));
  assert.equal(semId.status, 400);
  assert.equal(chamadas.contagem.get("contactoDaEncomenda"), 1);
});

test("KAM-206: adversarial - o telefone em claro nao sai na resposta, nos logs nem no /metrics", async (t) => {
  const consola: unknown[][] = [];
  for (const metodo of ["error", "log", "warn", "info"] as const) {
    t.mock.method(console, metodo, (...argumentos: unknown[]) => {
      consola.push(argumentos);
    });
  }
  let escrito = "";
  const log = new Logger("com", {
    destino: { write: (pedaco: string) => (escrito += pedaco) },
    relogio: () => new Date("2026-01-01T00:00:00.000Z"),
    estrito: true,
  });
  const TELEFONE = "+244 999 000 789";
  const montagem = (falhar: boolean): MontagemDoContacto => ({
    async lerEncomenda(_ctx, orderId) {
      return { tipo: "ok", valor: { orderId, estado: "paga", contactId: CONTACTO } };
    },
    contactos: {
      async telefones(_t, _c, antes) {
        await antes({ async query() { return { rows: [] }; } });
        if (falhar) throw new Error(`a decifra falhou para ${TELEFONE}`);
        return [{ finalidade: "contacto_pedido", telefone: TELEFONE, expiraAt: new Date("2099-01-01T00:00:00.000Z") }];
      },
    },
    agora: () => new Date("2026-11-20T10:00:00.000Z"),
  });
  const { operacoes } = operacoesDeEnsaio();
  for (const falhar of [false, true]) {
    const aplicacao = createApp(log, {
      operacoes: { ...operacoes, contactoDaEncomenda: (ctx, id) => contactoDaEncomenda(montagem(falhar), ctx, id) },
      credencial: CREDENCIAL,
      log,
    });
    const r = await aplicacao.fetch(
      pedido("/internal/order-contact", { ...CTX_DO_CORPO, actor: { kind: "dono", id: "caso-a" }, order_id: ORDER }, BONS),
    );
    const corpo = await r.text();
    if (falhar) {
      assert.equal(r.status, 500);
    } else {
      assert.equal(r.status, 200);
      assert.match(corpo, /••• ••• 789/);
    }
    assert.doesNotMatch(corpo, /999|244/);
    const metricas = await (await aplicacao.fetch(new Request("http://127.0.0.1/metrics"))).text();
    assert.doesNotMatch(metricas, /999 000|244999|caso-a/);
  }
  assert.doesNotMatch(escrito, /999|789/, escrito);
  assert.doesNotMatch(JSON.stringify(consola), /999|789/);
});

// ------------------------------------ KAM-284: /internal/order-payment-reference

test("KAM-284: o order-payment-reference leva o tenant do cabecalho e devolve a cobranca sem telefone", async () => {
  referenciasPedidas.length = 0;
  const { aplicacao, chamadas } = app();
  const r = await aplicacao.fetch(
    pedido("/internal/order-payment-reference", { ...CTX_DO_CORPO, order_id: ORDER, tenant_id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb" }, BONS),
  );
  assert.equal(r.status, 200);
  const corpo = (await r.json()) as { tipo: string; valor: Record<string, unknown> };
  assert.equal(corpo.tipo, "ok");
  assert.equal(corpo.valor["contactId"], CONTACTO);
  // O `bigint` sai como cadeia, pela regra do `semBigInt`: o AGR lê-o inteiro.
  assert.deepEqual((corpo.valor["cobranca"] as Record<string, unknown>)["valorMinor"], "2450000");
  assert.deepEqual(referenciasPedidas, [{ tenantId: TENANT, actor: "agente", orderId: ORDER }]);
  const semId = await aplicacao.fetch(pedido("/internal/order-payment-reference", { ...CTX_DO_CORPO }, BONS));
  assert.equal(semId.status, 400);
  assert.equal(chamadas.contagem.get("referenciaDaEncomenda"), 1);
});

// ------------------------------------------------- a importação por CSV (KAM-390)

const IMPORTACAO = {
  actor: { kind: "dono", id: "dono-1" }, trace_id: "trace-390",
  preco_maximo_minor: "10000000000", publicar: true, confirmar_variacao: false, repetir: false,
};

test("KAM-390: o ficheiro chega ao modulo octeto a octeto, com o tenant do cabecalho", async () => {
  const { aplicacao } = app();
  // `ó` em Windows-1252: um texto em JSON não o levava.
  const octetos = Buffer.from([0x73, 0x6b, 0x75, 0x0a, 0xf3]);
  const r = await aplicacao.fetch(pedido("/internal/import-catalog", { ...IMPORTACAO, conteudo_base64: octetos.toString("base64") }, BONS));
  assert.equal(r.status, 200);
  const visto = importacoesPedidas.at(-1)!;
  assert.equal(visto.tenantId, TENANT);
  assert.deepEqual(Buffer.from(visto.pedido.conteudo), octetos);
  assert.deepEqual(
    [visto.pedido.precoMaximoMinor, visto.pedido.publicar, visto.pedido.confirmarVariacao, visto.pedido.repetir],
    [10_000_000_000n, true, false, false],
  );
});

test("KAM-390: um corpo mal formado e 400 e nao chega ao modulo", async () => {
  const { aplicacao, chamadas } = app();
  for (const mau of [
    {}, { conteudo_base64: "a" }, { conteudo_base64: "a*==" }, { conteudo_base64: "c2t1", preco_maximo_minor: "-1" },
    { conteudo_base64: "c2t1", publicar: "sim" }, { conteudo_base64: "c2t1", repetir: undefined },
  ]) {
    const r = await aplicacao.fetch(pedido("/internal/import-catalog", { ...IMPORTACAO, ...mau }, BONS));
    assert.equal(r.status, 400, JSON.stringify(mau));
  }
  assert.equal(chamadas.contagem.get("importarCatalogo"), undefined);
});

test("KAM-390: um ficheiro de 1 MiB cabe na rota, e o dobro e 413", async () => {
  const { aplicacao } = app();
  const enviar = (octetos: number) =>
    aplicacao.fetch(pedido("/internal/import-catalog", { ...IMPORTACAO, conteudo_base64: Buffer.alloc(octetos, 97).toString("base64") }, BONS));
  assert.equal((await enviar(BYTES_MAXIMOS_DA_FOLHA)).status, 200);
  assert.equal((await enviar(BYTES_MAXIMOS_DA_FOLHA * 2)).status, 413);
});

test("KAM-390: a leitura da importacao vai com o tenant do cabecalho", async () => {
  const { aplicacao } = app();
  const r = await aplicacao.fetch(pedido("/internal/get-import", { actor: IMPORTACAO.actor, trace_id: "t" }, BONS));
  assert.deepEqual([r.status, await r.json()], [200, { tipo: "ok", valor: null }]);
  assert.deepEqual(leiturasDoPainel.at(-1), { metodo: "obterImportacao", tenantId: TENANT });
});
