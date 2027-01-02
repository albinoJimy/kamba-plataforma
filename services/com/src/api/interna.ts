/**
 * A API interna do COM — `POST /internal/...` (KAM-178, critérios 2, 3 e 4).
 *
 * A forma é a do `/internal/turn` e `/internal/resume` do AGR (KAM-025):
 * credencial no cabeçalho, comparação em **tempo constante**, autenticação
 * **antes** de se ler o corpo, e o segredo no inventário. «Mínima» é o
 * adjectivo, e cumpre-se: cinquenta e três rotas, nenhuma de administração, nenhuma que
 * exista «para depois». A `/healthz` fica onde estava e **não** leva credencial
 * — é a sonda do *rolling deploy*, e uma sonda que precisa de segredo é uma
 * sonda que falha no dia em que o segredo roda.
 *
 * ## O `agr_internal_token` **não** se reaproveita
 *
 * Uma credencial por serviço, porque quem a tem alcança tudo o que o serviço
 * serve. O `com_internal_token` é entrada nova no `ops/secrets-inventory.yaml`,
 * com os três ambientes obrigatórios pela mesma razão que a do AGR: uma rota que
 * corre sem credencial em `dev` é uma rota que alguém esquece de proteger em
 * `prod`, e o que o impede é o `Secrets.arrancar`.
 *
 * ## Dois cabeçalhos, e não um
 *
 * ```text
 * x-kamba-interno   prova «vem de dentro da rede»        (§3.24)
 * x-kamba-tenant    prova «e este tenant»                (§3.39)
 * ```
 *
 * A distinção é a que o §3.32 escreveu para o `x-kamba-hnd-bot`, e os dois são
 * necessários: o primeiro sozinho dava a quem o tivesse o acesso a **todos** os
 * tenants. O `lint_arch api-interna` tem uma sentinela que exige o `x-kamba-tenant`
 * em qualquer rota `/internal/*` do COM — **estava verde sobre zero rotas**, e
 * este ficheiro é o primeiro objecto dela.
 *
 * ## *Fail-closed* é o desenho, e tem três portas
 *
 * ```text
 * sem credencial, ou errada      401, sem ler o corpo
 * sem x-kamba-tenant utilizavel  400, e o `exigirCtx` da porta e que decide
 * corpo que nao valida           400
 * ```
 *
 * Nenhuma delas responde `200` com um corpo que pareça legítimo, que é a letra
 * do ISO-09: «um `ctx` sem tenant não é uma recusa de domínio que o grafo deva
 * mostrar a um cliente — é um erro de quem montou a chamada». Por isso o `ctx`
 * **não se completa com valores de omissão**: um `actor` em falta é 400 e não
 * `{kind: "sistema"}`.
 *
 * ## O código canónico vai no corpo, e o estado HTTP é para quem opera
 *
 * O consumidor é o executor da ToolLayer, que precisa do `error_code` do §3.27
 * para o `ToolResult` — e um estado HTTP não o carrega sem perda: `409` serviria
 * `PRICE_CHANGED`, `OUT_OF_STOCK` e `INTENT_REUSED_WITH_DIFFERENT_CONTENT`, e o
 * grafo trata os três de maneiras diferentes (§6.5). Por isso **o corpo leva
 * sempre o nome do código** e o estado vem de uma tabela fixa, para que um
 * painel e um proxy vejam a diferença entre uma recusa de negócio e um cofre em
 * baixo.
 *
 * O `NOT_IMPLEMENTED` traduz-se para **501**, que é o que o §3.39 manda: ele
 * «pára na API interna do COM», e nenhuma tool o devolve a um cliente.
 *
 * ## Um ficheiro por assunto, e as portas aqui (KAM-431)
 *
 * O corpo de cada rota lê-se em `carrinhos.ts`, `catalogo.ts`, `clientes.ts`, `devolucoes.ts`, `encomendas.ts`,
 * `entregas.ts`, `levantamento.ts`, `loja.ts` e `screening.ts`. Este ficheiro tem o que vale para todas: a credencial, o `ctx`,
 * o tecto do corpo e a tradução do resultado para HTTP. Uma rota nova entra na
 * `ROTAS` e na `TRATADORES`, e a função dela vai para o ficheiro do assunto.
 */

import { timingSafeEqual } from "node:crypto";
import { Hono } from "hono";
import { METRICAS_DA_GUARDA } from "@kamba/core-ts/tenant_guard";

import { CtxEmFaltaError, eUuid, type Ctx, type Erro } from "../port/index.ts";
import { exposicao, TIPO_DE_CONTEUDO } from "../metricas.ts";
import { BYTES_MAXIMOS_DO_EXTRACTO } from "../devolucoes/index.ts";
import { BYTES_MAXIMOS_DA_FOLHA } from "../produtos/index.ts";
import type { ErroDaCriacao } from "../orders/index.ts";
import * as aprovacao from "./aprovacao.ts";
import * as cancelamento from "./cancelamento.ts";
import * as carrinhos from "./carrinhos.ts";
import * as clientes from "./clientes.ts";
import * as catalogo from "./catalogo.ts";
import type { DependenciasDaApi, ResultadoDaRota, Tratador } from "./comum.ts";
import * as devolucoes from "./devolucoes.ts";
import * as encomendas from "./encomendas.ts";
import * as entregas from "./entregas.ts";
import * as moradas from "./moradas.ts";
import * as levantamento from "./levantamento.ts";
import * as loja from "./loja.ts";
import * as preparacao from "./preparacao.ts";
import * as dia from "./dia.ts";
import * as gestao from "./gestao.ts";
import * as indicadores from "./indicadores.ts";
import * as screening from "./screening.ts";
import * as stock from "./stock.ts";

export type { DependenciasDaApi } from "./comum.ts";
export { QUANTIDADE_MAXIMA_POR_LINHA } from "./encomendas.ts";

/** O cabeçalho que leva a credencial interna. Dicionário §3.24. */
export const CABECALHO_INTERNO = "x-kamba-interno";

/** O cabeçalho que diz de quem é o pedido. Dicionário §3.39. */
export const CABECALHO_TENANT = "x-kamba-tenant";

/** O `id` do segredo no inventário (`ops/secrets-inventory.yaml`). */
export const SEGREDO_DA_API = "com_internal_token";

/**
 * O tecto do corpo, em octetos.
 *
 * **Mede depois de ler, e isso é uma limitação e não um descuido** — a mesma
 * que o `api_interna.py` do AGR escreve: o corpo já chegou quando este tecto se
 * aplica, e o que ele impede é o `JSON.parse` de um corpo grande. Quem impede a
 * leitura é o proxy de entrada (**KAM-076**). Oito KiB é a forma do
 * `CORPO_MAXIMO` daquele ficheiro, e os pedidos daqui têm no máximo vinte linhas
 * de carrinho.
 *
 * **E mede-se em octetos, com `Buffer.byteLength`.** O `String.length` conta
 * unidades UTF-16: 8192 caracteres de três octetos são ~24 KiB a entrar no
 * `JSON.parse`, que é precisamente o que este tecto diz impedir — e o caso que o
 * media usava ASCII, onde as duas contagens coincidem. Achado da revisão
 * adversarial.
 */
export const CORPO_MAXIMO = 8 * 1024;

/** O ficheiro da importação em base64 (4/3 do `BYTES_MAXIMOS_DA_FOLHA`), com folga para o resto do corpo. */
export const CORPO_MAXIMO_DA_IMPORTACAO = Math.ceil((BYTES_MAXIMOS_DA_FOLHA * 4) / 3) + 1024;

/** O extracto do banco em base64, pela mesma conta (KAM-404). */
export const CORPO_MAXIMO_DO_EXTRACTO = Math.ceil((BYTES_MAXIMOS_DO_EXTRACTO * 4) / 3) + 1024;

/**
 * O tecto de uma rota que não cabe no `CORPO_MAXIMO`, em octetos (KAM-119).
 *
 * O `/internal/import-catalog` leva um CSV de até 1 MiB em base64
 * (KAM-390), e o `/internal/import-bank-statement` um de até 256 KiB (KAM-404). O `/internal/screen` leva 32 KiB. Os textos de um produto do
 * Catálogo AI — até vinte e quatro valores de duzentos caracteres, em UTF-8 —
 * passam os oito KiB, e um 413 ali recusava o produto antes de o motor o ler.
 * O tecto global não sobe com ela: as outras rotas continuam sem pedido que o
 * precise, e um tecto mais largo do que o pedido é `JSON.parse` de graça para
 * quem não devia ter corpo grande. A limitação do `CORPO_MAXIMO` vale igual —
 * mede-se depois de ler, e quem impede a leitura é o proxy (KAM-076).
 */
export const CORPO_MAXIMO_POR_ROTA: Readonly<Partial<Record<(typeof ROTAS)[number], number>>> = {
  "/internal/screen": 32 * 1024,
  // KAM-389: cem combinações com três valores cada.
  "/internal/save-product-variants": 32 * 1024,
  "/internal/import-catalog": CORPO_MAXIMO_DA_IMPORTACAO,
  "/internal/import-bank-statement": CORPO_MAXIMO_DO_EXTRACTO,
};

/** O tecto do corpo de uma rota: o dela, ou o `CORPO_MAXIMO`. */
export function corpoMaximo(rota: (typeof ROTAS)[number]): number {
  return CORPO_MAXIMO_POR_ROTA[rota] ?? CORPO_MAXIMO;
}

/**
 * As sessenta e oito rotas: as sete pela ordem em que a cadeia grafo → TLS → COM as
 * toca, as duas do painel do dono (KAM-099), as duas leituras que o KAM-190 lhe
 * acrescenta — uma oferta só, e o estado do canal —, o `screen` do KAM-088
 * para quem não é TypeScript (KAM-222, `../screening/index.ts`) e as duas do
 * Catálogo AI (KAM-119): o rascunho de um produto e a publicação com a decisão
 * do screening conferida. **E a décima quinta** (KAM-206): o contacto de uma
 * encomenda ao dono, mascarado e auditado — o telefone decifra-se dentro do COM
 * e sai só a máscara. **E a décima sexta** (KAM-284, forma 7A do KAM-277): a
 * referência de pagamento de uma encomenda ao consumidor de eventos do AGR —
 * a entidade, a referência, o valor, o prazo e o `contact_id`, lidos da
 * cobrança emitida e sem telefone (`../payments/referencia_ao_cliente.ts`).
 * **E as duas das definições da loja** (KAM-425): a leitura e a alteração que o
 * painel do dono pede (`../definicoes/index.ts`). Sem a flag
 * `KAMBA_DEFINICOES_DA_LOJA` respondem 501.
 * **E as duas da importação** (KAM-390): carregar um CSV de produtos, preços e stock, e
 * ler a importação mais recente (`../produtos/importacao.ts`). Só o `dono`, e só
 * com a `COM_STOCK_DO_DONO` ligada.
 * **E as duas das zonas de entrega** (KAM-396): ler as zonas da loja, ou casar com elas
 * um destino escrito, e gravar uma (`../entregas/index.ts`). Sem a
 * `COM_ZONAS_DE_ENTREGA` respondem 501.
 * **E as duas dos pontos de levantamento** (KAM-397), com a mesma forma
 * (`../levantamento/index.ts`) e a `COM_PONTOS_DE_LEVANTAMENTO`. A terceira (KAM-474)
 * marca em vários de uma vez os dias em que fecham ou mudam de horas.
 * **E as cinco das devoluções** (KAM-404): os casos por resolver e a decisão do dono, as
 * entradas do extracto do banco, carregar um extracto e dizer a que encomenda pertence
 * uma entrada (`../devolucoes/index.ts`). Sem a `COM_REEMBOLSOS_DO_DONO` respondem 501.
 * **E a do meio de pagamento** (KAM-400): ler o de uma encomenda, ou mudá-lo enquanto não
 * está paga (`../meios/mudanca.ts`). Sem a `COM_MEIOS_DE_PAGAMENTO` não há por onde mudar.
 * **E a dos meios da loja** (KAM-681): por onde se paga, a quem o pergunta antes de encomendar.
 * Uma lista vazia se a loja não tem nenhum, ou se a plataforma não oferece a escolha.
 * **E as três do carrinho guardado** (KAM-393): guardá-lo, lê-lo e largá-lo
 * (`../carrinhos/index.ts`). Sem a `KAMBA_CARRINHO_GUARDADO` respondem 501.
 * **E as três dos dados do cliente** (KAM-394): que campos faltam, guardar um e apagá-los
 * (`../clientes/index.ts`). Nenhuma devolve um valor. Sem a `KAMBA_IDENTIFICACAO_DO_CLIENTE`
 * respondem 501.
 * **E as três da preparação** (KAM-406): a lista da loja, o artigo em falta e a resposta a ele
 * (`../preparacao/index.ts`). Sem a `COM_PREPARACAO` respondem 501, e a `/internal/transition`
 * também, quando o corpo traz `preparacao`.
 * **E as duas da morada** (KAM-395): guardar o que o cliente disse, e mostrá-la ao dono, em
 * claro e auditada (`../moradas/index.ts`). Sem a `COM_MORADA_DE_ENTREGA` a primeira responde 501.
 * **E as duas da ficha do produto** (KAM-388): lê-la e gravá-la (`../produtos/ficha.ts`).
 * **E a da fotografia** (KAM-606): o dono tira-a de um produto dele, ou põe outra (KAM-614, `../produtos/foto.ts`).
 *
 * **E a da venda** (KAM-643): o dono retira um produto da venda, ou volta a pô-lo (`../produtos/venda.ts`).
 * **E as duas das variantes** (KAM-389): lê-las, sempre, e gravá-las com a `COM_VARIANTES` (`../produtos/variantes.ts`).
 * Sem a `COM_FICHA_DO_PRODUTO` respondem 501.
 * **E as duas do cancelamento** (KAM-399): o cliente que cancela, e a loja que responde ao pedido de
 * uma encomenda paga (`../cancelamento/index.ts`). Sem a `COM_CANCELAMENTO` respondem 501.
 * **E a do novo dia de uma entrega** (KAM-408): o cliente que escolhe quando a loja volta a tentar
 * (`../saida/index.ts`). Sem a `COM_SAIDA_E_ENTREGA` responde 501, e a `/internal/transition`
 * também, quando o corpo traz `entrega`.
 * **E a do «recebeu?»** (KAM-675): a resposta do cliente a uma entrega feita. Sem a
 * `COM_PERGUNTA_SE_RECEBEU` responde 501.
 * **E a do painel do dia** (KAM-410): as contagens e a fila da loja (`../dia/index.ts`). Sem a
 * `COM_PAINEL_DO_DIA` responde 501.
 * **E a dos indicadores de vendas** (KAM-412): as contas da última volta diária (`../indicadores/index.ts`).
 * Sem a `KAMBA_INDICADORES` responde 501.
 * **E as três do stock por ponto** (KAM-391): os pontos da loja, com um artigo repartido por eles,
 * gravar um ponto e repartir o artigo (`../stock/index.ts`). Sem a `COM_PONTOS_DE_STOCK`
 * respondem 501.
 * **E a da encomenda incerta** (KAM-440): o agente pergunta se existe a encomenda que pediu e ficou sem
 * resposta. Só lê (`../orders/situacao.ts`).
 * **E as dez da gestão das vendas** (KAM-411): as reservas activas, com libertar e prolongar; a versão
 * nova de uma encomenda por pagar, com a resposta do cliente; o reembolso de uma parte; as vendas
 * perdidas; e a ficha de um cliente (`../gestao/index.ts`). Sem a `COM_PAINEL_DE_GESTAO` respondem 501.
 * **E as duas da aprovação** (KAM-432): as encomendas que esperam pela loja, e a resposta dela
 * (`../aprovacao/index.ts`). Respondem também sem a `COM_APROVACAO_DO_DONO`, que só decide as que nascem.
 *
 * **As duas do painel não são administração**, e é a distinção que o «nenhuma
 * de administração» acima defende: servem um dono a ler e a corrigir o **seu**
 * catálogo, com o tenant no `x-kamba-tenant` e o `actor` `dono` no corpo, e a
 * escrita passa pelo CAS do módulo `produtos`.
 */
export const ROTAS = [
  "/internal/offer-view",
  "/internal/propose-cart",
  "/internal/create-order",
  "/internal/get-order",
  "/internal/list-orders",
  "/internal/transition",
  "/internal/request-owner-confirmation",
  "/internal/list-offers",
  "/internal/update-offer",
  "/internal/get-offer",
  "/internal/channel-view",
  "/internal/screen",
  "/internal/upsert-product-draft",
  "/internal/publish-product",
  "/internal/order-contact",
  "/internal/order-payment-reference",
  "/internal/change-payment-method",
  "/internal/payment-methods",
  "/internal/store-settings",
  "/internal/update-store-setting",
  "/internal/import-catalog",
  "/internal/get-import",
  "/internal/delivery-zones",
  "/internal/save-delivery-zone",
  "/internal/pickup-points",
  "/internal/save-pickup-point",
  "/internal/mark-pickup-days",
  "/internal/refund-cases",
  "/internal/resolve-refund",
  "/internal/refund-undelivered",
  "/internal/bank-entries",
  "/internal/import-bank-statement",
  "/internal/settle-bank-entry",
  "/internal/save-cart",
  "/internal/saved-cart",
  "/internal/drop-cart",
  "/internal/customer-details",
  "/internal/save-customer-detail",
  "/internal/delete-customer-details",
  "/internal/preparations",
  "/internal/report-missing-item",
  "/internal/resolve-missing-item",
  "/internal/save-delivery-address",
  "/internal/order-address",
  "/internal/product-details",
  "/internal/save-product-details",
  "/internal/remove-product-photo",
  "/internal/set-product-photo",
  "/internal/set-product-on-sale",
  "/internal/product-variants",
  "/internal/save-product-variants",
  "/internal/pending-approvals",
  "/internal/decide-order",
  "/internal/cancel-order",
  "/internal/resolve-cancellation",
  "/internal/reschedule-delivery",
  "/internal/confirm-receipt",
  "/internal/day-board",
  "/internal/sales-indicators",
  "/internal/stock-points",
  "/internal/save-stock-point",
  "/internal/split-stock",
  "/internal/order-by-intent",
  "/internal/active-reservations",
  "/internal/release-reservation",
  "/internal/extend-reservation",
  "/internal/propose-correction",
  "/internal/withdraw-correction",
  "/internal/answer-correction",
  "/internal/order-corrections",
  "/internal/request-partial-refund",
  "/internal/lost-sales",
  "/internal/customer-record",
] as const;

/**
 * O estado HTTP de cada código. **Para quem opera**, não para quem decide: o
 * código canónico vai sempre no corpo. Ver a nota do módulo.
 */
export const ESTADO_POR_ERRO: Readonly<Record<Erro | ErroDaCriacao, number>> = {
  NOT_IMPLEMENTED: 501,
  NOT_FOUND: 404,
  VALIDATION_ERROR: 400,
  TENANT_MISMATCH: 403,
  PRICE_CHANGED: 409,
  OUT_OF_STOCK: 409,
  INTENT_REUSED_WITH_DIFFERENT_CONTENT: 409,
  LIMIT_EXCEEDED: 429,
  UPSTREAM_TIMEOUT: 504,
  UPSTREAM_DOWN: 503,
};

/** O estado de um conflito de CAS. «Relê e reavalia» é exactamente um 409. */
export const ESTADO_DO_CONFLITO = 409;

/** A credencial apresentada é a nossa? Em tempo constante. */
function credencialValida(apresentada: string | undefined, nossa: string): boolean {
  if (typeof apresentada !== "string" || apresentada.length === 0) return false;
  const a = Buffer.from(apresentada, "utf8");
  const b = Buffer.from(nossa, "utf8");
  // O `timingSafeEqual` **levanta** com comprimentos diferentes, e por isso o
  // comprimento compara-se primeiro. Isso vaza o comprimento do segredo e mais
  // nada — é a mesma propriedade do `hmac.compare_digest` do AGR, que também
  // sai cedo nesse caso.
  if (a.length !== b.length) return false;
  return timingSafeEqual(a, b);
}

/** Os quatro `kind` do §3.39. A lista vive na porta; aqui só se confronta. */
const ACTORES = ["agente", "dono", "sistema", "ops"] as const;

/**
 * O `ctx` do pedido, ou `null`.
 *
 * O `tenantId` vem do **cabeçalho** e os outros dois do corpo, e não é
 * arbitrário: o tenant é o que o chamador autenticado afirma na fronteira do
 * pedido — é o que o `lint_arch` exige e o que um proxy pode registar sem abrir
 * o corpo —, e o `actor` e o `traceId` são do turno que o produziu. Nenhum vem
 * do texto do cliente, que é a regra do §6.1 e do ADR-015.
 *
 * Devolve `null` em vez de completar o que falta. Ver a nota do módulo.
 */
function ctxDoPedido(
  tenantHeader: string | undefined,
  corpo: Record<string, unknown>,
): Ctx | null {
  if (!eUuid(tenantHeader)) return null;
  const actor = corpo["actor"];
  if (typeof actor !== "object" || actor === null) return null;
  const kind = (actor as Record<string, unknown>)["kind"];
  const id = (actor as Record<string, unknown>)["id"];
  if (typeof kind !== "string" || !(ACTORES as readonly string[]).includes(kind)) {
    return null;
  }
  if (typeof id !== "string" || id.length === 0) return null;
  const traceId = corpo["trace_id"];
  if (typeof traceId !== "string" || traceId.length === 0) return null;
  return {
    tenantId: tenantHeader.toLowerCase(),
    actor: { kind: kind as Ctx["actor"]["kind"], id },
    traceId,
  };
}

/**
 * Uma resposta JSON com o estado que lhe pertence.
 *
 * **Não é o `c.json` do Hono**, e a razão é de tipos e não de gosto: aquele
 * método fecha o estado numa união de literais, e os estados desta API vêm de
 * uma tabela (`ESTADO_POR_ERRO`) — um `number` não é atribuível à união, e o
 * caminho para o ser era um `as` por cada resposta. Uma `Response` é o que o
 * Hono devolve de qualquer modo.
 */
function json(corpo: unknown, estado: number): Response {
  return new Response(JSON.stringify(corpo), {
    status: estado,
    headers: { "content-type": "application/json; charset=utf-8" },
  });
}

/** Um `bigint` sai para JSON como cadeia de dígitos, e nunca como `number`. */
function semBigInt(valor: unknown): unknown {
  if (typeof valor === "bigint") return valor.toString();
  if (Array.isArray(valor)) return valor.map(semBigInt);
  if (valor !== null && typeof valor === "object") {
    return Object.fromEntries(
      Object.entries(valor as Record<string, unknown>).map(([k, v]) => [
        k,
        semBigInt(v),
      ]),
    );
  }
  return valor;
}

/**
 * A API interna, montada sobre as operações do COM.
 *
 * Devolve um `Hono` para o `app.ts` montar. Não escuta nada e não lê o cofre:
 * quem o faz é o `server.ts`, pela razão de sempre — quem monta é que sabe de
 * onde vêm as coisas.
 */
export function apiInterna(deps: DependenciasDaApi): Hono {
  const api = new Hono();

  /**
   * A autenticação, **antes** de o corpo ser lido.
   *
   * Um `app.use` e não uma linha em cada rota: N rotas e N - 1
   * verificações era a última a nascer sem ela. O `/metrics` não passa por aqui — ver a nota
   * da rota.
   */
  api.use("/internal/*", async (c, next) => {
    if (!credencialValida(c.req.header(CABECALHO_INTERNO), deps.credencial)) {
      // **401 e não 403**, que é o número que o critério do KAM-025 escreve, e
      // sem corpo nenhum: dizer «falta o cabeçalho» ou «o cabeçalho está
      // errado» a quem não tem credencial era um oráculo.
      deps.log?.warn({ outcome: "api_interna_nao_autorizada" });
      return json({ error: "unauthorized" }, 401);
    }
    return next();
  });

  for (const rota of ROTAS) {
    api.post(rota, async (c) => {
      const texto = await c.req.text();
      if (Buffer.byteLength(texto, "utf8") > corpoMaximo(rota)) {
        return json({ error: "payload_too_large" }, 413);
      }
      let corpo: Record<string, unknown>;
      try {
        const lido: unknown = texto.length === 0 ? {} : JSON.parse(texto);
        if (typeof lido !== "object" || lido === null || Array.isArray(lido)) {
          return json({ error: "bad_request" }, 400);
        }
        corpo = lido as Record<string, unknown>;
      } catch {
        return json({ error: "bad_request" }, 400);
      }

      const ctx = ctxDoPedido(c.req.header(CABECALHO_TENANT), corpo);
      if (ctx === null) {
        // *Fail-closed*: sem `ctx` utilizável não se chama operação nenhuma, e a
        // resposta não se parece com uma legítima (ISO-09).
        deps.log?.warn({ outcome: "api_interna_sem_ctx" });
        return json({ error: "ctx" }, 400);
      }

      try {
        return responder(await TRATADORES[rota](ctx, corpo, deps));
      } catch (excepcao) {
        if (excepcao instanceof CtxEmFaltaError) {
          // A segunda barreira do mesmo facto: o `exigirCtx` da porta lança, e
          // isso é 400 e não 500. Chegar aqui quer dizer que o `ctxDoPedido`
          // aceitou algo que a porta recusa — as duas verificações não têm de
          // concordar por acaso, e a que manda é a da porta.
          deps.log?.warn({ outcome: "api_interna_ctx_recusado" });
          return json({ error: "ctx" }, 400);
        }
        throw excepcao;
      }
    });
  }

  return api;
}

/** A resposta de um `Resultado` da porta, com o código canónico no corpo. */
function responder(resultado: ResultadoDaRota): Response {
  if (resultado.tipo === "ok") {
    return json({ tipo: "ok", valor: semBigInt(resultado.valor) }, 200);
  }
  if (resultado.tipo === "conflito") {
    return json(
      { tipo: "conflito", valor: semBigInt(resultado.valor) },
      ESTADO_DO_CONFLITO,
    );
  }
  return json(
    {
      tipo: "erro",
      erro: resultado.erro,
      ...(resultado.entrega === undefined
        ? {}
        : { motivo: resultado.entrega.motivo, zonas: semBigInt(resultado.entrega.zonas) }),
      ...(resultado.levantamento ?? {}),
      ...(resultado.meio ?? {}),
      ...(resultado.morada === undefined ? {} : (semBigInt(resultado.morada) as object)),
    },
    ESTADO_POR_ERRO[resultado.erro],
  );
}

/**
 * A função de cada rota. O `Record` sobre as `ROTAS` não deixa compilar uma rota sem
 * função, nem uma chave que não esteja na lista. Duas trocadas compilam: quem as
 * apanha é o `tests/api.rotas.test.ts`.
 *
 * Os caminhos escrevem-se aqui e não nos ficheiros por assunto, porque é aqui que
 * o `x-kamba-tenant` se exige — é o que o `lint_arch api-interna` pede a quem nomeia uma
 * rota `/internal/*`.
 */
const TRATADORES: Readonly<Record<(typeof ROTAS)[number], Tratador>> = {
  "/internal/offer-view": catalogo.verOferta,
  "/internal/propose-cart": encomendas.proporCarrinho,
  "/internal/create-order": encomendas.criarEncomenda,
  "/internal/get-order": encomendas.obterEncomenda,
  "/internal/list-orders": encomendas.listarEncomendas,
  "/internal/transition": encomendas.transitar,
  "/internal/request-owner-confirmation": encomendas.pedirConfirmacaoDoDono,
  "/internal/list-offers": catalogo.listarOfertas,
  "/internal/update-offer": catalogo.alterarOferta,
  "/internal/get-offer": catalogo.obterOferta,
  "/internal/channel-view": loja.verCanal,
  "/internal/screen": screening.analisar,
  "/internal/upsert-product-draft": catalogo.guardarRascunhoDeProduto,
  "/internal/publish-product": catalogo.publicarProduto,
  "/internal/order-contact": encomendas.contactoDaEncomenda,
  "/internal/order-payment-reference": encomendas.referenciaDaEncomenda,
  "/internal/change-payment-method": encomendas.mudarMeioDePagamento,
  "/internal/payment-methods": encomendas.meiosDaLoja,
  "/internal/store-settings": loja.listarDefinicoes,
  "/internal/update-store-setting": loja.alterarDefinicao,
  "/internal/import-catalog": catalogo.importarCatalogo,
  "/internal/get-import": catalogo.obterImportacao,
  "/internal/delivery-zones": entregas.listarZonas,
  "/internal/save-delivery-zone": entregas.gravarZona,
  "/internal/pickup-points": levantamento.listarPontos,
  "/internal/save-pickup-point": levantamento.gravarPonto,
  "/internal/mark-pickup-days": levantamento.marcarDias,
  "/internal/refund-cases": devolucoes.listarCasos,
  "/internal/resolve-refund": devolucoes.resolverCaso,
  "/internal/refund-undelivered": devolucoes.devolverTudo,
  "/internal/bank-entries": devolucoes.listarEntradas,
  "/internal/import-bank-statement": devolucoes.carregarExtracto,
  "/internal/settle-bank-entry": devolucoes.associarEntrada,
  "/internal/save-cart": carrinhos.guardarCarrinho,
  "/internal/saved-cart": carrinhos.lerCarrinho,
  "/internal/drop-cart": carrinhos.largarCarrinho,
  "/internal/customer-details": clientes.dadosEmFalta,
  "/internal/save-customer-detail": clientes.guardarDado,
  "/internal/delete-customer-details": clientes.apagarDados,
  "/internal/preparations": preparacao.listar,
  "/internal/report-missing-item": preparacao.registarFalta,
  "/internal/resolve-missing-item": preparacao.resolverFalta,
  "/internal/save-delivery-address": moradas.guardarMorada,
  "/internal/order-address": moradas.moradaDaEncomenda,
  "/internal/product-details": catalogo.lerFicha,
  "/internal/save-product-details": catalogo.gravarFicha,
  "/internal/remove-product-photo": catalogo.tirarFotografia,
  "/internal/set-product-photo": catalogo.porFotografia,
  "/internal/set-product-on-sale": catalogo.mudarAVenda,
  "/internal/product-variants": catalogo.lerVariantes,
  "/internal/save-product-variants": catalogo.gravarVariantes,
  "/internal/cancel-order": cancelamento.cancelar,
  "/internal/resolve-cancellation": cancelamento.decidir,
  "/internal/reschedule-delivery": encomendas.reagendarEntrega,
  "/internal/confirm-receipt": encomendas.confirmarRecepcao,
  "/internal/day-board": dia.ler,
  "/internal/sales-indicators": indicadores.ler,
  "/internal/stock-points": stock.listarPontos,
  "/internal/save-stock-point": stock.gravarPonto,
  "/internal/split-stock": stock.repartir,
  "/internal/order-by-intent": encomendas.situacaoDaIntencao,
  "/internal/pending-approvals": aprovacao.porAprovar,
  "/internal/decide-order": aprovacao.decidir,
  "/internal/active-reservations": gestao.reservas,
  "/internal/release-reservation": gestao.libertar,
  "/internal/extend-reservation": gestao.prolongar,
  "/internal/propose-correction": gestao.propor,
  "/internal/withdraw-correction": gestao.retirar,
  "/internal/answer-correction": gestao.responder,
  "/internal/order-corrections": gestao.correccoes,
  "/internal/request-partial-refund": gestao.reembolsar,
  "/internal/lost-sales": gestao.vendas,
  "/internal/customer-record": gestao.ficha,
};

/**
 * O `GET /metrics`, em formato Prometheus (critério 8).
 *
 * **Fora do `/internal/*` e por isso sem credencial**, e é uma escolha com
 * razão: o *scraper* do Prometheus não tem segredo nosso, e as duas séries que
 * saem daqui são contagens por filtro — sem `tenant_id`, sem `sku`, sem
 * identificador nenhum (`OBS-I`).
 *
 * **O que isto não é:** uma barreira de rede. O `infra/compose/docker-compose.dev.yml`
 * publica a porta do COM em `127.0.0.1:${COM_PORT:-3002}`, pelo que em `dev`
 * qualquer processo da máquina de quem desenvolve alcança este `/metrics` — e
 * com ele o `/internal/*`, que por isso **tem** credencial. A aplicação na rede
 * é o **KAM-076**, como para o AGR, e fica dito em vez de ficar por dizer.
 *
 * Vive neste ficheiro e não no `app.ts` porque é a mesma superfície HTTP
 * interna, e separá-la dava dois sítios onde se monta uma rota do COM.
 */
export function rotaDasMetricas(): Hono {
  const api = new Hono();
  api.get(
    "/metrics",
    () =>
      // KAM-219: e a recusa da base sobre o tecto, que o `comTenant` do COM ve.
      new Response(exposicao() + METRICAS_DA_GUARDA.exposicao(), {
        status: 200,
        headers: { "content-type": TIPO_DE_CONTEUDO },
      }),
  );
  return api;
}
