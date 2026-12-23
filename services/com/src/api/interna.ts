/**
 * A API interna do COM — `POST /internal/...` (KAM-178, critérios 2, 3 e 4).
 *
 * A forma é a do `/internal/turn` e `/internal/resume` do AGR (KAM-025):
 * credencial no cabeçalho, comparação em **tempo constante**, autenticação
 * **antes** de se ler o corpo, e o segredo no inventário. «Mínima» é o
 * adjectivo, e cumpre-se: vinte rotas, nenhuma de administração, nenhuma que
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
 * tenants. O `lint_arch medusa` tem uma sentinela que exige o `x-kamba-tenant`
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
 */

import { timingSafeEqual } from "node:crypto";
import { Hono } from "hono";
import type { Logger } from "@kamba/core-ts/logger";
import { METRICAS_DA_GUARDA } from "@kamba/core-ts/tenant_guard";

import {
  CtxEmFaltaError,
  eUuid,
  type Ctx,
  type Erro,
  type OrderFilter,
  type OrderState,
  type ProductDraft,
} from "../port/index.ts";
import type { AlteracaoDeDefinicao, OperacoesDasDefinicoes } from "../definicoes/index.ts";
import type { OperacoesDoCom } from "../adapters/registo_proprio/index.ts";
import { exposicao, TIPO_DE_CONTEUDO } from "../metricas.ts";
import { BYTES_MAXIMOS_DA_FOLHA, type AlteracaoDeOferta, type PedidoDeImportacao } from "../produtos/index.ts";
import { PRAZO_MAXIMO_MS, type PedidoDePublicacao, type PedidoDeScreen } from "../screening/index.ts";
import type {
  ErroDaCriacao,
  PedidoDeCriacao,
  RascunhoDoCarrinho,
} from "../orders/index.ts";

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

/**
 * O tecto de uma rota que não cabe no `CORPO_MAXIMO`, em octetos (KAM-119).
 *
 * **Duas.** O `/internal/import-catalog` leva um CSV de até 1 MiB em base64
 * (KAM-390). O `/internal/screen` leva 32 KiB. Os textos de um produto do
 * Catálogo AI — até vinte e quatro valores de duzentos caracteres, em UTF-8 —
 * passam os oito KiB, e um 413 ali recusava o produto antes de o motor o ler.
 * O tecto global não sobe com ela: as outras rotas continuam sem pedido que o
 * precise, e um tecto mais largo do que o pedido é `JSON.parse` de graça para
 * quem não devia ter corpo grande. A limitação do `CORPO_MAXIMO` vale igual —
 * mede-se depois de ler, e quem impede a leitura é o proxy (KAM-076).
 */
export const CORPO_MAXIMO_POR_ROTA: Readonly<Partial<Record<(typeof ROTAS)[number], number>>> = {
  "/internal/screen": 32 * 1024,
  "/internal/import-catalog": CORPO_MAXIMO_DA_IMPORTACAO,
};

/** O tecto do corpo de uma rota: o dela, ou o `CORPO_MAXIMO`. */
export function corpoMaximo(rota: (typeof ROTAS)[number]): number {
  return CORPO_MAXIMO_POR_ROTA[rota] ?? CORPO_MAXIMO;
}

/**
 * As vinte rotas: as sete pela ordem em que a cadeia grafo → TLS → COM as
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
 * **E as duas últimas** (KAM-390): carregar um CSV de produtos, preços e stock, e
 * ler a importação mais recente (`../produtos/importacao.ts`). Só o `dono`, e só
 * com a `COM_STOCK_DO_DONO` ligada.
 *
 * **As duas do painel não são administração**, e é a distinção que o «nenhuma
 * de administração» acima defende: servem um dono a ler e a corrigir o **seu**
 * catálogo, com o tenant no `x-kamba-tenant` e o `actor` `dono` no corpo, e a
 * escrita passa pelo CAS do módulo `produtos`. O Medusa Admin continua sem
 * superfície (DoD do KAM-099).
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
  "/internal/store-settings",
  "/internal/update-store-setting",
  "/internal/import-catalog",
  "/internal/get-import",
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

/** O que a API interna precisa que lhe dêem. */
export interface DependenciasDaApi {
  readonly operacoes: OperacoesDoCom;
  /**
   * A credencial, já lida do cofre.
   *
   * **Um valor e não um anel**, pela razão que o inventário escreve para o
   * `agr_internal_token`: a comparação é em tempo constante contra **um** valor,
   * e um anel obrigava a comparar contra dois — o que duplica a superfície de um
   * segredo que roda sem corte de serviço, porque quem chama repete o pedido.
   */
  readonly credencial: string;
  /** KAM-425: as definições da loja. Ausente com a flag desligada, e as duas rotas dão 501. */
  readonly definicoes?: OperacoesDasDefinicoes | undefined;
  readonly log?: Logger;
}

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
 * As unidades de uma linha do carrinho (KAM-426). ***Proposta***, a calibrar: apanha um
 * engano de digitação, e quem limita uma compra é o stock e o tecto em dinheiro. O mesmo
 * número está no contrato da *tool* (`QUANTIDADE_MAXIMA`, `tls/vendedor.py` do AGR), que
 * recusa antes de cá chegar.
 */
export const QUANTIDADE_MAXIMA_POR_LINHA = 9_999;

/** O rascunho do carrinho que o corpo descreve, ou `null`. */
function rascunhoDoCorpo(
  corpo: Record<string, unknown>,
): RascunhoDoCarrinho | null {
  const contactId = corpo["contact_id"];
  const draftId = corpo["draft_id"];
  const draftVersion = corpo["draft_version"];
  const entregaModo = corpo["entrega_modo"];
  const linhas = corpo["linhas"];
  if (!eUuid(contactId)) return null;
  if (typeof draftId !== "string" || draftId.length === 0) return null;
  if (!Number.isInteger(draftVersion) || (draftVersion as number) < 1) return null;
  if (entregaModo !== "levantamento" && entregaModo !== "entrega") return null;
  if (!Array.isArray(linhas) || linhas.length === 0) return null;

  const resolvidas: { sku: string; qty: number }[] = [];
  for (const item of linhas) {
    if (typeof item !== "object" || item === null) return null;
    const sku = (item as Record<string, unknown>)["sku"];
    const qty = (item as Record<string, unknown>)["qty"];
    if (typeof sku !== "string" || sku.length === 0) return null;
    if (!Number.isInteger(qty) || (qty as number) < 1) return null;
    if ((qty as number) > QUANTIDADE_MAXIMA_POR_LINHA) return null;
    resolvidas.push({ sku, qty: qty as number });
  }
  return {
    contactId: contactId.toLowerCase(),
    draftId,
    draftVersion: draftVersion as number,
    entregaModo,
    linhas: resolvidas,
  };
}

/**
 * Um inteiro em unidade menor, de um corpo JSON. **Cadeia ou número inteiro.**
 *
 * O `total_minor` é `bigint` na porta e não cabe num `number` do JSON acima de
 * 2^53 cêntimos — e o `JSON.parse` arredonda-o em silêncio. Por isso a forma
 * canónica no corpo é uma **cadeia de dígitos**; um `number` aceita-se só se for
 * inteiro e seguro, para que quem chama de um cliente simples não tenha de o
 * codificar.
 */
function emMinor(valor: unknown): bigint | null {
  if (typeof valor === "string" && /^[0-9]+$/.test(valor)) return BigInt(valor);
  if (typeof valor === "number" && Number.isSafeInteger(valor) && valor >= 0) {
    return BigInt(valor);
  }
  return null;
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
 * A alteração de oferta que o corpo descreve, ou `null` (KAM-099).
 *
 * O `preco_minor` é `null` **explícito** para `sob_consulta` e uma cadeia de
 * dígitos (ou inteiro seguro) para os outros dois; o resto da validação — o par
 * modo/preço, a forma da versão — é do módulo, que é quem a repete para quem o
 * use sem esta API.
 */
function alteracaoDoCorpo(corpo: Record<string, unknown>): AlteracaoDeOferta | null {
  const sku = corpo["sku"];
  const precoTipo = corpo["preco_tipo"];
  const versao = corpo["versao"];
  const stock = corpo["stock"];
  if (typeof sku !== "string" || sku.length === 0) return null;
  if (typeof versao !== "string") return null;
  const bruto = corpo["preco_minor"];
  // Sem nenhum dos dois, só o stock (KAM-390). Um sozinho é um corpo mal feito.
  const semPreco = precoTipo === undefined && bruto === undefined;
  if (!semPreco && typeof precoTipo !== "string") return null;
  const precoMinor = bruto === null || semPreco ? null : emMinor(bruto);
  if (!semPreco && bruto !== null && precoMinor === null) return null;
  if (stock !== undefined && !Number.isSafeInteger(stock)) return null;
  return {
    sku,
    preco: semPreco
      ? null
      : { tipo: precoTipo as NonNullable<AlteracaoDeOferta["preco"]>["tipo"], minor: precoMinor },
    versao,
    ...(stock === undefined ? {} : { stock: stock as number }),
  };
}

/**
 * Quantos textos o `screen` recebe por pedido: o tecto de textos do
 * `LIMITES_DA_ENTRADA`. **Não** o tecto de caracteres: o corpo inteiro cabe nos
 * 32 KiB que o `CORPO_MAXIMO_POR_ROTA` dá a esta rota, e um corpo maior é 413,
 * que também fecha. Chega para as condições de um orçamento (até 200
 * caracteres) e para os textos de um produto do Catálogo AI (KAM-119: até
 * vinte e quatro valores de 200 caracteres) — foi o tecto do corpo que o
 * KAM-119 reviu, e não este.
 */
export const TEXTOS_MAXIMOS_DO_SCREEN = 50;

/**
 * O pedido de `screen` que o corpo descreve, ou `null` (KAM-222).
 *
 * `categoria_declarada` ausente ou `null` quer dizer «a do tenant», que é o caso
 * das condições de um orçamento. Os textos são uma lista não vazia de cadeias:
 * uma lista vazia não é um conteúdo que se possa aprovar. O `sujeito_tipo` aqui
 * só tem de ser uma cadeia não vazia: quem o confronta com os sujeitos aceites é
 * a operação (`SUJEITOS_DA_ROTA`), e recusa com o mesmo `VALIDATION_ERROR`.
 */
function pedidoDeScreenDoCorpo(corpo: Record<string, unknown>): PedidoDeScreen | null {
  const sujeitoTipo = corpo["sujeito_tipo"];
  const sujeitoRef = corpo["sujeito_ref"];
  const categoria = corpo["categoria_declarada"] ?? null;
  const textos = corpo["textos"];
  const finalidade = corpo["finalidade"];
  const prazoMs = corpo["prazo_ms"];
  if (typeof sujeitoTipo !== "string" || sujeitoTipo.length === 0) return null;
  // KAM-230: a finalidade de transferência e o prazo de quem chama. A operação
  // confere a finalidade com a do sujeito; aqui só a forma.
  if (typeof finalidade !== "string" || finalidade.length === 0) return null;
  if (!Number.isInteger(prazoMs) || (prazoMs as number) < 1 || (prazoMs as number) > PRAZO_MAXIMO_MS) return null;
  if (typeof sujeitoRef !== "string" || sujeitoRef.length === 0 || sujeitoRef.length > 200) return null;
  if (categoria !== null && typeof categoria !== "string") return null;
  if (!Array.isArray(textos) || textos.length === 0 || textos.length > TEXTOS_MAXIMOS_DO_SCREEN) return null;
  if (!textos.every((t) => typeof t === "string")) return null;
  return {
    sujeitoTipo,
    sujeitoRef,
    categoriaDeclarada: categoria,
    textos: textos as string[],
    finalidade,
    prazoMs: prazoMs as number,
  };
}

/**
 * O rascunho de produto que o corpo descreve, como `ProductDraft` da porta, ou
 * `null` (KAM-119).
 *
 * Os termos de preço vão no `atributos`, que é por onde o `rascunhoDoDraft` do
 * adaptador os lê (o §3.39 fecha o `ProductDraft` em cinco campos). O
 * `preco_minor` é obrigatório: `null` **explícito** para `sob_consulta` e uma
 * cadeia de dígitos (ou inteiro seguro) para os outros, como no `update-offer`.
 * O par modo/preço e o domínio do `preco_tipo` e do `stock_modo` são do
 * adaptador e do módulo, que os recusam com o mesmo `VALIDATION_ERROR`.
 */
function rascunhoDeProdutoDoCorpo(corpo: Record<string, unknown>): ProductDraft | null {
  const sku = corpo["sku"];
  const nome = corpo["nome"];
  const precoTipo = corpo["preco_tipo"];
  const stockModo = corpo["stock_modo"];
  if (typeof sku !== "string" || sku.length === 0) return null;
  if (typeof nome !== "string" || nome.length === 0) return null;
  if (typeof precoTipo !== "string") return null;
  if (!("preco_minor" in corpo)) return null;
  const bruto = corpo["preco_minor"];
  const precoMinor = bruto === null ? null : emMinor(bruto);
  if (bruto !== null && precoMinor === null) return null;
  if (stockModo !== undefined && typeof stockModo !== "string") return null;
  // KAM-209: a categoria da lista fechada, opcional. O domínio é do adaptador
  // (`rascunhoDoDraft`), que recusa uma fora da lista com o mesmo `VALIDATION_ERROR`.
  const categoria = corpo["categoria"];
  if (categoria !== undefined && typeof categoria !== "string") return null;
  return {
    sku,
    nome,
    ...(categoria === undefined ? {} : { categoria }),
    atributos: {
      preco_tipo: precoTipo,
      // Cadeia de dígitos e não `bigint`: o `rascunhoDoDraft` aceita as duas, e
      // um `atributos` é um registo aberto que não devia levar tipos que o JSON
      // não tem.
      preco_minor: precoMinor === null ? null : precoMinor.toString(),
      ...(stockModo === undefined ? {} : { stock_modo: stockModo }),
    },
  };
}

/**
 * O pedido de publicação que o corpo descreve, ou `null` (KAM-119).
 *
 * A confirmação é a do dono, e o `kind` **não** vem do corpo: é sempre `dono`,
 * porque é a única que o `confirmacaoValida` aceita — um corpo que pudesse dizer
 * `agente` só servia para ser recusado mais à frente. O `actor_id` é quem
 * confirmou: o AGR manda o `contact_id` do dono, e não o id da mensagem que o
 * critério 4 do KAM-043 descreve, porque a mesma confirmação repete-se com o
 * mesmo botão quando o Registo não a recebeu, e o actor tem de ser o mesmo. O
 * `em` é um instante ISO, que a operação confere.
 */
function pedidoDePublicacaoDoCorpo(corpo: Record<string, unknown>): PedidoDePublicacao | null {
  const sku = corpo["sku"];
  const confirmacao = corpo["confirmacao"];
  if (typeof sku !== "string" || sku.length === 0) return null;
  if (typeof confirmacao !== "object" || confirmacao === null || Array.isArray(confirmacao)) return null;
  const actorId = (confirmacao as Record<string, unknown>)["actor_id"];
  const em = (confirmacao as Record<string, unknown>)["em"];
  if (typeof actorId !== "string" || actorId.length === 0) return null;
  if (typeof em !== "string" || em.length === 0) return null;
  // KAM-231: a quantidade que o dono confirmou, inteiro seguro e não negativo.
  const stock = corpo["stock"];
  if (stock !== undefined && (!Number.isSafeInteger(stock) || (stock as number) < 0)) return null;
  return {
    sku,
    confirmacao: { actor: { kind: "dono", id: actorId }, em },
    ...(stock === undefined ? {} : { stock: stock as number }),
  };
}

/**
 * O pedido de importação do corpo, ou `null` (KAM-390). O ficheiro vem em base64
 * porque os seus octetos podem ser Windows-1252, que um JSON não leva; quem os lê
 * é o módulo.
 */
function pedidoDeImportacaoDoCorpo(corpo: Record<string, unknown>): PedidoDeImportacao | null {
  const conteudo = corpo["conteudo_base64"];
  const maximo = emMinor(corpo["preco_maximo_minor"]);
  const publicar = corpo["publicar"];
  const confirmarVariacao = corpo["confirmar_variacao"];
  const repetir = corpo["repetir"];
  if (typeof conteudo !== "string" || conteudo.length % 4 !== 0 || !/^[A-Za-z0-9+/]*={0,2}$/.test(conteudo)) return null;
  if (maximo === null) return null;
  if (typeof publicar !== "boolean" || typeof confirmarVariacao !== "boolean" || typeof repetir !== "boolean") return null;
  return {
    conteudo: Buffer.from(conteudo, "base64"),
    precoMaximoMinor: maximo,
    publicar,
    confirmarVariacao,
    repetir,
  };
}

/** O filtro do `listOrders` que o corpo descreve. A validação é do módulo. */
function filtroDoCorpo(corpo: Record<string, unknown>): OrderFilter {
  const filtro: {
    estado?: OrderState;
    contactId?: string;
    cursor?: string | null;
    limite?: number;
    criadoDesde?: string;
    criadoAte?: string;
  } = {};
  if (typeof corpo["estado"] === "string") {
    filtro.estado = corpo["estado"] as OrderState;
  }
  if (typeof corpo["contact_id"] === "string") {
    filtro.contactId = corpo["contact_id"];
  }
  if (typeof corpo["cursor"] === "string") filtro.cursor = corpo["cursor"];
  if (typeof corpo["limite"] === "number") filtro.limite = corpo["limite"];
  // O intervalo do painel (KAM-190). Um valor que não é cadeia passa como cadeia
  // vazia, que o módulo recusa: ignorá-lo devolvia o histórico inteiro a quem
  // pediu um intervalo mal escrito.
  for (const [campo, chave] of [["criado_desde", "criadoDesde"], ["criado_ate", "criadoAte"]] as const) {
    const valor = corpo[campo];
    // O `null` é «sem esta ponta», como o contrato escreve (`string | null`).
    if (valor !== undefined && valor !== null) filtro[chave] = typeof valor === "string" ? valor : "";
  }
  return filtro;
}

/**
 * A alteração de uma definição que o corpo descreve, ou `null` (KAM-425).
 *
 * Só a forma: a chave e os limites são do catálogo, que a operação confere. O
 * `valor` tem de **vir**, porque o `null` repõe a omissão e uma ausência não é isso.
 */
function alteracaoDeDefinicaoDoCorpo(corpo: Record<string, unknown>): AlteracaoDeDefinicao | null {
  const { chave, valor, versao } = corpo;
  if (typeof chave !== "string" || typeof versao !== "number" || !Number.isInteger(versao) || versao < 0) return null;
  if (valor !== null && typeof valor !== "boolean" && typeof valor !== "number" && typeof valor !== "string") return null;
  return { chave, valor, versao };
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
   * Um `app.use` e não uma linha em cada rota: vinte rotas e vinte
   * verificações era a décima nona a nascer sem ela. O `/metrics` não passa por aqui — ver a nota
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
        return await despachar(rota, ctx, corpo, deps);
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
function responder(
  resultado:
    | { readonly tipo: "ok"; readonly valor: unknown }
    | { readonly tipo: "conflito"; readonly valor: unknown }
    | { readonly tipo: "erro"; readonly erro: Erro | ErroDaCriacao },
): Response {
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
    { tipo: "erro", erro: resultado.erro },
    ESTADO_POR_ERRO[resultado.erro],
  );
}

/** As vinte rotas, uma a uma. O despacho é por igualdade e não por padrão. */
async function despachar(
  rota: (typeof ROTAS)[number],
  ctx: Ctx,
  corpo: Record<string, unknown>,
  deps: DependenciasDaApi,
): Promise<Response> {
  const { porta } = deps.operacoes;

  if (rota === "/internal/offer-view") {
    const sku = corpo["sku"];
    if (typeof sku !== "string" || sku.length === 0) {
      return json({ tipo: "erro", erro: "VALIDATION_ERROR" }, 400);
    }
    return responder(await porta.getOfferView(ctx, sku));
  }

  if (rota === "/internal/propose-cart") {
    const rascunho = rascunhoDoCorpo(corpo);
    if (rascunho === null) {
      return json({ tipo: "erro", erro: "VALIDATION_ERROR" }, 400);
    }
    // KAM-392: quem sabe ler as `recusadas` pede-as; os outros têm a recusa inteira.
    const porLinha = corpo["recusa_por_linha"] === true;
    const resultado = await deps.operacoes.proposeCart(ctx, rascunho, porLinha);
    if (resultado.tipo === "erro") return responder(resultado);
    // O `draftHash` é um `Buffer` e **não sai**: é estado interno da saga, e um
    // *hash* de rascunho na resposta de uma tool `read` era um valor que o
    // modelo podia citar sem o entender.
    const { cartId, totalMinor, currency, linhas, recusadas, exigeConfirmacaoDoDono } =
      resultado.valor;
    if (porLinha) {
      for (const recusada of recusadas) {
        deps.log?.info({ outcome: "linha_do_carrinho_recusada", error_code: recusada.erro });
      }
    }
    return responder({
      tipo: "ok",
      valor: {
        cart_id: cartId,
        total_minor: totalMinor,
        currency,
        exige_confirmacao_do_dono: exigeConfirmacaoDoDono,
        linhas,
        ...(porLinha ? { recusadas } : {}),
      },
    });
  }

  if (rota === "/internal/create-order") {
    const rascunho = rascunhoDoCorpo(corpo);
    const total = emMinor(corpo["total_esperado_minor"]);
    const cartId = corpo["cart_id"];
    // **O `cart_id` é obrigatório nesta rota, e a primeira versão deixava-o
    // opcional.** O `cartIdValido` do `create_order.ts` — a comparação em tempo
    // constante que liga o botão `confirm:{cart_id}` ao rascunho, e que a
    // revisão adversarial do KAM-046 pôs lá — só corre **se** o pedido o
    // trouxer. Omiti-lo saltava a barreira **sem recusa**, com a identidade da
    // intenção a vir inteiramente do chamador; a superfície nova deixava optar
    // por não ter a barreira. Achado da revisão adversarial.
    //
    // Pela TLS ele vem sempre (`ArgumentosDeCriarPedido.cart_id` tem
    // `min_length=1`), pelo que exigi-lo aqui não fecha nenhum caminho
    // legítimo — fecha o caminho que não devia existir.
    if (
      rascunho === null ||
      total === null ||
      typeof cartId !== "string" ||
      cartId.length === 0
    ) {
      return json({ tipo: "erro", erro: "VALIDATION_ERROR" }, 400);
    }
    const pedido: PedidoDeCriacao = {
      rascunho,
      totalEsperadoMinor: total,
      cartId,
    };
    return responder(await deps.operacoes.createOrder(ctx, pedido));
  }

  if (rota === "/internal/get-order") {
    const orderId = corpo["order_id"];
    if (typeof orderId !== "string") {
      return json({ tipo: "erro", erro: "VALIDATION_ERROR" }, 400);
    }
    return responder(await porta.getOrder(ctx, orderId));
  }

  if (rota === "/internal/list-orders") {
    return responder(await porta.listOrders(ctx, filtroDoCorpo(corpo)));
  }

  if (rota === "/internal/list-offers") {
    return responder(await deps.operacoes.listarOfertas(ctx));
  }

  if (rota === "/internal/get-offer") {
    const sku = corpo["sku"];
    if (typeof sku !== "string" || sku.length === 0) {
      return json({ tipo: "erro", erro: "VALIDATION_ERROR" }, 400);
    }
    return responder(await deps.operacoes.obterOferta(ctx, sku));
  }

  if (rota === "/internal/channel-view") {
    return responder(await deps.operacoes.vistaDoCanal(ctx));
  }

  if (rota === "/internal/screen") {
    const pedido = pedidoDeScreenDoCorpo(corpo);
    if (pedido === null) {
      return json({ tipo: "erro", erro: "VALIDATION_ERROR" }, 400);
    }
    return responder(await deps.operacoes.screen(ctx, pedido));
  }

  if (rota === "/internal/upsert-product-draft") {
    const rascunho = rascunhoDeProdutoDoCorpo(corpo);
    if (rascunho === null) {
      return json({ tipo: "erro", erro: "VALIDATION_ERROR" }, 400);
    }
    const resultado = await porta.upsertProductDraft(ctx, rascunho);
    if (resultado.tipo !== "ok") return responder(resultado);
    return responder({
      tipo: "ok",
      valor: { sku: resultado.valor.sku, registo_id: resultado.valor.registoId },
    });
  }

  if (rota === "/internal/publish-product") {
    const pedido = pedidoDePublicacaoDoCorpo(corpo);
    if (pedido === null) {
      return json({ tipo: "erro", erro: "VALIDATION_ERROR" }, 400);
    }
    // `{tipo: "ok"}` sem `valor`: a operação devolve `void`, como o
    // `publishProduct` da porta. **Não se ecoa o `sku` do pedido** — a resposta
    // leva só o que a operação devolve, que é o que a bateria X-01 mede.
    return responder(await deps.operacoes.publicarProduto(ctx, pedido));
  }

  if (rota === "/internal/order-contact") {
    const orderId = corpo["order_id"];
    if (typeof orderId !== "string") {
      return json({ tipo: "erro", erro: "VALIDATION_ERROR" }, 400);
    }
    // O telefone em claro nunca chega aqui: a operação devolve só a máscara, e
    // nenhum *log* desta rota leva o identificador, o contacto ou a máscara.
    return responder(await deps.operacoes.contactoDaEncomenda(ctx, orderId));
  }

  if (rota === "/internal/order-payment-reference") {
    const orderId = corpo["order_id"];
    if (typeof orderId !== "string") {
      return json({ tipo: "erro", erro: "VALIDATION_ERROR" }, 400);
    }
    // Sem telefone: a resposta leva o `contact_id`, e o Outbound resolve-o.
    return responder(await deps.operacoes.referenciaDaEncomenda(ctx, orderId));
  }

  if (rota === "/internal/import-catalog") {
    const pedido = pedidoDeImportacaoDoCorpo(corpo);
    if (pedido === null) {
      return json({ tipo: "erro", erro: "VALIDATION_ERROR" }, 400);
    }
    return responder(await deps.operacoes.importarCatalogo(ctx, pedido));
  }

  if (rota === "/internal/get-import") {
    return responder(await deps.operacoes.obterImportacao(ctx));
  }

  if (rota === "/internal/update-offer") {
    const alteracao = alteracaoDoCorpo(corpo);
    if (alteracao === null) {
      return json({ tipo: "erro", erro: "VALIDATION_ERROR" }, 400);
    }
    return responder(await deps.operacoes.alterarOferta(ctx, alteracao));
  }

  if (rota === "/internal/store-settings") {
    if (deps.definicoes === undefined) return responder({ tipo: "erro", erro: "NOT_IMPLEMENTED" });
    return responder(await deps.definicoes.listar(ctx));
  }

  if (rota === "/internal/update-store-setting") {
    if (deps.definicoes === undefined) return responder({ tipo: "erro", erro: "NOT_IMPLEMENTED" });
    const alteracao = alteracaoDeDefinicaoDoCorpo(corpo);
    if (alteracao === null) {
      return json({ tipo: "erro", erro: "VALIDATION_ERROR" }, 400);
    }
    return responder(await deps.definicoes.alterar(ctx, alteracao));
  }

  if (rota === "/internal/transition") {
    const orderId = corpo["order_id"];
    const para = corpo["para"];
    const version = corpo["expected_version"];
    const causa = corpo["causa"];
    if (
      typeof orderId !== "string" ||
      typeof para !== "string" ||
      !Number.isInteger(version) ||
      typeof causa !== "string" ||
      causa.length === 0
    ) {
      return json({ tipo: "erro", erro: "VALIDATION_ERROR" }, 400);
    }
    const eventoId = corpo["evento_id"];
    return responder(
      await porta.transition(ctx, orderId, para as OrderState, version as number, {
        causa,
        eventoId: typeof eventoId === "string" ? eventoId : null,
      }),
    );
  }

  const orderId = corpo["order_id"];
  if (typeof orderId !== "string") {
    return json({ tipo: "erro", erro: "VALIDATION_ERROR" }, 400);
  }
  return responder(await porta.requestOwnerConfirmation(ctx, orderId));
}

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
