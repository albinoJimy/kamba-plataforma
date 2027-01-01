/**
 * As rotas da API interna do COM sobre o catálogo: ofertas, produtos e a
 * importação por CSV (KAM-431).
 *
 * O caminho de cada uma está na tabela `TRATADORES` do `interna.ts`, que é também
 * quem autentica e responde. Ver o `comum.ts`.
 */

import type { ProductDraft } from "../port/index.ts";
import type { AlteracaoDeOferta, Caracteristica, GravacaoDeFicha, GravacaoDeVariantes, PedidoDeImportacao } from "../produtos/index.ts";
import type { PedidoDePublicacao } from "../screening/index.ts";
import { CORPO_INVALIDO, emMinor, type Tratador } from "./comum.ts";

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
  const codigo = corpo["codigo_barras"];
  if (typeof sku !== "string" || sku.length === 0) return null;
  if (typeof versao !== "string") return null;
  const bruto = corpo["preco_minor"];
  // Sem nenhum dos dois, só o stock (KAM-390) ou o código de barras (KAM-385). Um sozinho é um corpo mal feito.
  const semPreco = precoTipo === undefined && bruto === undefined;
  if (!semPreco && typeof precoTipo !== "string") return null;
  const precoMinor = bruto === null || semPreco ? null : emMinor(bruto);
  if (!semPreco && bruto !== null && precoMinor === null) return null;
  if (stock !== undefined && !Number.isSafeInteger(stock)) return null;
  if (codigo !== undefined && codigo !== null && typeof codigo !== "string") return null;
  return {
    sku,
    preco: semPreco
      ? null
      : { tipo: precoTipo as NonNullable<AlteracaoDeOferta["preco"]>["tipo"], minor: precoMinor },
    versao,
    ...(stock === undefined ? {} : { stock: stock as number }),
    ...(codigo === undefined ? {} : { codigoBarras: codigo as string | null }),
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
  // KAM-362: a chave da fotografia que o cliente vê. A classe e o tenant confere-os a operação.
  const fotoRef = corpo["foto_ref"];
  if (fotoRef !== undefined && typeof fotoRef !== "string") return null;
  return {
    sku,
    confirmacao: { actor: { kind: "dono", id: actorId }, em },
    ...(stock === undefined ? {} : { stock: stock as number }),
    ...(fotoRef === undefined ? {} : { fotoRef }),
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

/** A ficha que o corpo descreve, ou `null` (KAM-388). Só a forma: os limites são da operação. */
function fichaDoCorpo(corpo: Record<string, unknown>): GravacaoDeFicha | null {
  const { sku, descricao = null, garantia = null, caracteristicas = [], versao = null } = corpo;
  if (typeof sku !== "string" || sku.length === 0) return null;
  if (descricao !== null && typeof descricao !== "string") return null;
  if (garantia !== null && typeof garantia !== "string") return null;
  if (versao !== null && typeof versao !== "string") return null;
  if (!Array.isArray(caracteristicas) || !caracteristicas.every(eCaracteristica)) return null;
  return { sku, textos: { descricao, garantia, caracteristicas }, versao };
}

function eCaracteristica(valor: unknown): valor is Caracteristica {
  const { nome, valor: texto } = (valor ?? {}) as Record<string, unknown>;
  return typeof nome === "string" && typeof texto === "string";
}

/** `POST /internal/offer-view` */
export const verOferta: Tratador = async (ctx, corpo, deps) => {
  const sku = corpo["sku"];
  if (typeof sku !== "string" || sku.length === 0) {
    return CORPO_INVALIDO;
  }
  return await deps.operacoes.porta.getOfferView(ctx, sku);
};

/** `POST /internal/list-offers` */
export const listarOfertas: Tratador = async (ctx, _corpo, deps) => {
  return await deps.operacoes.listarOfertas(ctx);
};

/** `POST /internal/get-offer` */
export const obterOferta: Tratador = async (ctx, corpo, deps) => {
  const sku = corpo["sku"];
  if (typeof sku !== "string" || sku.length === 0) {
    return CORPO_INVALIDO;
  }
  return await deps.operacoes.obterOferta(ctx, sku);
};

/** `POST /internal/update-offer` */
export const alterarOferta: Tratador = async (ctx, corpo, deps) => {
  const alteracao = alteracaoDoCorpo(corpo);
  if (alteracao === null) {
    return CORPO_INVALIDO;
  }
  return await deps.operacoes.alterarOferta(ctx, alteracao);
};

/** `POST /internal/upsert-product-draft` */
export const guardarRascunhoDeProduto: Tratador = async (ctx, corpo, deps) => {
  const rascunho = rascunhoDeProdutoDoCorpo(corpo);
  if (rascunho === null) {
    return CORPO_INVALIDO;
  }
  const resultado = await deps.operacoes.porta.upsertProductDraft(ctx, rascunho);
  if (resultado.tipo !== "ok") return resultado;
  return {
    tipo: "ok",
    valor: { sku: resultado.valor.sku, registo_id: resultado.valor.registoId },
  };
};

/** `POST /internal/publish-product` */
export const publicarProduto: Tratador = async (ctx, corpo, deps) => {
  const pedido = pedidoDePublicacaoDoCorpo(corpo);
  if (pedido === null) {
    return CORPO_INVALIDO;
  }
  // `{tipo: "ok"}` sem `valor`: a operação devolve `void`, como o
  // `publishProduct` da porta. **Não se ecoa o `sku` do pedido** — a resposta
  // leva só o que a operação devolve, que é o que a bateria X-01 mede.
  return await deps.operacoes.publicarProduto(ctx, pedido);
};

/** `POST /internal/import-catalog` */
export const importarCatalogo: Tratador = async (ctx, corpo, deps) => {
  const pedido = pedidoDeImportacaoDoCorpo(corpo);
  if (pedido === null) {
    return CORPO_INVALIDO;
  }
  return await deps.operacoes.importarCatalogo(ctx, pedido);
};

/** `POST /internal/get-import` */
export const obterImportacao: Tratador = async (ctx, _corpo, deps) => {
  return await deps.operacoes.obterImportacao(ctx);
};

/** `POST /internal/product-details` */
export const lerFicha: Tratador = async (ctx, corpo, deps) => {
  if (deps.fichas === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const { sku } = corpo;
  return typeof sku === "string" && sku.length > 0 ? await deps.fichas.ler(ctx, sku) : CORPO_INVALIDO;
};

/** `POST /internal/save-product-details` */
export const gravarFicha: Tratador = async (ctx, corpo, deps) => {
  if (deps.fichas === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const ficha = fichaDoCorpo(corpo);
  return ficha === null ? CORPO_INVALIDO : await deps.fichas.gravar(ctx, ficha);
};

/** `POST /internal/remove-product-photo` (KAM-606) */
export const tirarFotografia: Tratador = async (ctx, corpo, deps) => {
  if (deps.fotografias === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const { sku } = corpo;
  return typeof sku === "string" && sku.length > 0 ? await deps.fotografias.tirar(ctx, sku) : CORPO_INVALIDO;
};

/** `POST /internal/set-product-photo` (KAM-614) */
export const porFotografia: Tratador = async (ctx, corpo, deps) => {
  if (deps.fotografias === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const { sku, foto_ref: fotoRef } = corpo;
  return typeof sku === "string" && sku.length > 0 && typeof fotoRef === "string"
    ? await deps.fotografias.por(ctx, sku, fotoRef)
    : CORPO_INVALIDO;
};

/** `POST /internal/product-variants` */
export const lerVariantes: Tratador = async (ctx, corpo, deps) => {
  if (deps.variantes === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const { sku } = corpo;
  return typeof sku === "string" && sku.length > 0 ? await deps.variantes.ler(ctx, sku) : CORPO_INVALIDO;
};

/** `POST /internal/save-product-variants` */
export const gravarVariantes: Tratador = async (ctx, corpo, deps) => {
  if (deps.variantes?.gravar === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const pedido = variantesDoCorpo(corpo);
  return pedido === null ? CORPO_INVALIDO : await deps.variantes.gravar(ctx, pedido);
};

const saoTextos = (valor: unknown): valor is readonly string[] => Array.isArray(valor) && valor.every((t) => typeof t === "string");

/** As variantes que o corpo descreve, ou `null` (KAM-389). Só a forma: os limites são da operação. */
function variantesDoCorpo(corpo: Record<string, unknown>): GravacaoDeVariantes | null {
  const { sku, nome, eixos, combinacoes, versao } = corpo;
  if (typeof sku !== "string" || sku.length === 0 || typeof nome !== "string" || typeof versao !== "string") return null;
  if (!Array.isArray(eixos) || !Array.isArray(combinacoes)) return null;
  const lidos: GravacaoDeVariantes["eixos"][number][] = [];
  for (const bruto of eixos) {
    const { nome: eixo, valores } = (bruto ?? {}) as Record<string, unknown>;
    if (typeof eixo !== "string" || !saoTextos(valores)) return null;
    lidos.push({ nome: eixo, valores });
  }
  const lidas: GravacaoDeVariantes["combinacoes"][number][] = [];
  for (const bruta of combinacoes) {
    const { valores, stock, precoMinor = null } = (bruta ?? {}) as Record<string, unknown>;
    const preco = precoMinor === null ? null : emMinor(precoMinor);
    if (!saoTextos(valores) || typeof stock !== "number" || (precoMinor !== null && preco === null)) return null;
    lidas.push({ valores, stock, precoMinor: preco });
  }
  return { sku, nome, eixos: lidos, combinacoes: lidas, versao };
}

/** `POST /internal/set-product-on-sale` (KAM-643) */
export const mudarAVenda: Tratador = async (ctx, corpo, deps) => {
  const { sku, a_venda: aVenda } = corpo;
  return typeof sku === "string" && sku.length > 0 && typeof aVenda === "boolean"
    ? await deps.operacoes.mudarAVenda(ctx, sku, aVenda)
    : CORPO_INVALIDO;
};
