/**
 * A importação de produtos, preços e stock por CSV (KAM-390).
 *
 * ```text
 * iniciar    lê a folha, guarda as linhas e responde; as linhas aplicam-se em fundo
 * estado     a importação mais recente do tenant; se ficou parada, retoma-a
 * aplicar    uma linha de cada vez, cada uma na sua transacção
 * ```
 *
 * ## Uma transacção por linha, com a marca lá dentro
 *
 * A transacção que aplica a linha é a que sobe a `proxima`. Se o processo cair,
 * a linha ficou inteira ou não ficou, e quem retoma começa na `proxima`. Uma
 * recusa **lança** para desfazer o que a linha já tinha escrito, e regista-se
 * numa transacção a seguir. Cada passo tranca a linha da importação e confirma a
 * marca: dois processos nunca aplicam a mesma linha, e o que chega atrasado pára.
 *
 * ## O mesmo ficheiro outra vez
 *
 * Aplicar um nível duas vezes dá o mesmo catálogo — menos o stock que se vendeu
 * entre as duas: o ficheiro de ontem repunha as unidades de hoje. Por isso um
 * ficheiro já importado devolve o relatório dessa vez sem mexer em nada, e só se
 * reaplica se o dono o pedir.
 *
 * **O da última importação com outras opções aplica-se, sem o stock** das linhas
 * que já entraram: é o que o relatório manda fazer para publicar ou para aceitar
 * um preço, e não é um pedido para repor quantidades.
 *
 * ## Uma retoma tardia
 *
 * Quem retoma pode chegar no dia seguinte. Passados 15 minutos, um produto que
 * mudou depois de o ficheiro ser carregado recusa-se (`mudou_entretanto`): as
 * vendas e as correcções do dono são mais novas do que a linha.
 *
 * ## Um produto novo nasce em rascunho
 *
 * Só se publica se o dono o pediu ao carregar o ficheiro (`publicar`), com
 * categoria e com o screening a permitir. O pedido vale para tudo o que o ficheiro
 * traz e ainda não está à venda, e não só para os novos: o painel não tem outro
 * sítio onde publicar, e um rascunho da primeira importação ficava preso. Os que
 * não se publicam contam-se em `porPublicar`.
 */

import { createHash } from "node:crypto";

import { codigoDaBase } from "@kamba/core-ts/logger";

import {
  erro,
  ok,
  type Actor,
  type Ctx,
  type ResultadoFinal,
} from "../port/contrato.ts";
import type { Registo } from "../adapters/registo_proprio/index.ts";
import {
  SQL_AVANCAR_IMPORTACAO,
  SQL_CONCLUIR_IMPORTACAO,
  SQL_LINHAS_DA_IMPORTACAO,
  SQL_MUDOU_DEPOIS_DA_IMPORTACAO,
  SQL_OFERTA_DO_PAINEL,
  SQL_RECUSAR_LINHA_DA_IMPORTACAO,
  SQL_TRANCAR_IMPORTACAO,
  SQL_ULTIMA_IMPORTACAO,
  SQL_SKUS_EM_RASCUNHO,
  SQL_ULTIMA_IMPORTACAO_DO_FICHEIRO,
} from "./consultas.ts";
import type { EstadoDaOferta } from "./contrato.ts";
import type { ConferenciaDoTipo, TipoConferido } from "./ficha.ts";
import { lerFolha, type LinhaDaFolha, type RecusaDaFolha, type RecusaDaLinha } from "./folha.ts";
import {
  ajustarStock,
  codigoEmUso,
  gravarCodigoDeBarras,
  lerParaEscrita,
  publishProduct,
  repartidoPorPontos,
  upsertProductDraft,
} from "./produtos.ts";

/** Porque se recusa uma linha ao aplicá-la. Lista fechada, ao lado das `RECUSAS_DA_LINHA`. */
export const RECUSAS_AO_APLICAR = [
  "produto_novo_incompleto",
  "produto_arquivado",
  "variacao_por_confirmar",
  "abaixo_do_reservado",
  "codigo_barras_de_outro_produto",
  "stock_repartido",
  "produto_com_variantes",
  "ficha_cheia",
  "tipo_recusado",
  "tipo_por_verificar",
  "mudou_entretanto",
  "recusada_pela_base",
] as const;
export type RecusaAoAplicar = (typeof RECUSAS_AO_APLICAR)[number];

/**
 * A variação do preço que pede confirmação, em pontos percentuais. ***Proposta***:
 * 50, o `VARIACAO_QUE_PEDE_CONFIRMACAO` do painel (`onboarding-web`).
 */
export const VARIACAO_POR_CONFIRMAR_PCT = 50n;

/** As esperas entre tentativas da mesma linha com a base em baixo, em ms. ***Proposta***. */
export const ESPERAS_MS: readonly number[] = [1_000, 2_000, 5_000, 10_000];

/** Uma linha que não entrou. O `minimo` só vem no `abaixo_do_reservado`. */
export interface LinhaPorImportar {
  readonly numero: number;
  readonly sku: string | null;
  readonly motivo: RecusaDaLinha | RecusaAoAplicar;
  readonly minimo?: number;
}

export interface EstadoDaImportacao {
  readonly id: string;
  readonly estado: "em_curso" | "concluida";
  /** Linhas do ficheiro, com as recusadas na leitura. */
  readonly linhas: number;
  /** Linhas já tratadas, aplicadas ou recusadas. */
  readonly tratadas: number;
  readonly criadas: number;
  readonly actualizadas: number;
  readonly iguais: number;
  /** Aplicadas a um produto que não está à venda. */
  readonly porPublicar: number;
  readonly recusadas: readonly LinhaPorImportar[];
  readonly criadoAt: string;
  readonly concluidaAt: string | null;
}

export interface PedidoDeImportacao {
  readonly conteudo: Uint8Array;
  readonly precoMaximoMinor: bigint;
  readonly publicar: boolean;
  readonly confirmarVariacao: boolean;
  /** Reaplica um ficheiro já importado, com o stock dele. */
  readonly repetir: boolean;
}

export type RespostaDaImportacao =
  | { readonly resultado: "recusada"; readonly motivo: RecusaDaFolha; readonly coluna: string | null }
  | { readonly resultado: "em_curso" | "repetida" | "aceite"; readonly importacao: EstadoDaImportacao };

export interface DependenciasDaImportacao {
  /** A `COM_CODIGO_DE_BARRAS`: a folha aceita a coluna `codigo_barras` (KAM-385). */
  readonly codigoDeBarras?: boolean;
  /** Uma transacção com o contexto do tenant (`comRegisto`). Lançar desfaz. */
  readonly abrir: <T>(ctx: Ctx, trabalho: (r: Registo) => Promise<T>) => Promise<T>;
  /** Passa um nome pelo screening e diz se se pode publicar. Lança com a base em baixo. */
  readonly publicavel: (ctx: Ctx, sku: string, nome: string) => Promise<boolean>;
  /**
   * KAM-668, com a `COM_FICHA_DO_PRODUTO`: a folha aceita a coluna `tipo`. Conferir corre fora da
   * transacção da linha, e gravar dentro dela. Lançar repete a linha.
   */
  readonly tipo?: {
    readonly conferir: (ctx: Ctx, sku: string, nome: string, tipo: string) => Promise<ConferenciaDoTipo>;
    readonly gravar: (r: Registo, sku: string, conferido: TipoConferido) => Promise<boolean>;
  };
  readonly esperar?: (ms: number) => Promise<void>;
  /** Como correu a aplicação em fundo. Só o desfecho e o código do erro: nem `sku`, nem conteúdo. */
  readonly aviso?: (desfecho: "importacao_concluida" | "importacao_interrompida", codigo?: string) => void;
}

export interface Importacoes {
  iniciar(ctx: Ctx, pedido: PedidoDeImportacao): Promise<ResultadoFinal<RespostaDaImportacao>>;
  /** A mais recente, ou `null`. Retoma-a se estiver parada. */
  estado(ctx: Ctx): Promise<ResultadoFinal<EstadoDaImportacao | null>>;
  /** Aplica o que falta, e diz se a acabou. O `iniciar` e o `estado` chamam-na em fundo. */
  aplicar(ctx: Ctx, id: string): Promise<boolean>;
}

/** Uma recusa de domínio: lança-se para desfazer a transacção da linha. */
class LinhaRecusadaError extends Error {
  readonly motivo: RecusaDaLinha | RecusaAoAplicar;
  readonly minimo: number | undefined;
  constructor(motivo: RecusaDaLinha | RecusaAoAplicar, minimo?: number) {
    super(motivo);
    this.motivo = motivo;
    this.minimo = minimo;
  }
}

/** A publicação foi recusada: a linha repete-se sem publicar. */
class PublicacaoRecusadaError extends Error {}

/** A marca não está nesta linha. */
class UltrapassadaError extends Error {
  readonly proxima: number | null;
  constructor(proxima: number | null) {
    super("ultrapassada");
    this.proxima = proxima;
  }
}

type LinhaGuardada = Omit<LinhaDaFolha, "preco"> & {
  readonly preco?: { readonly tipo: NonNullable<LinhaDaFolha["preco"]>["tipo"]; readonly minor: string | null };
};

/** O que uma importação em curso tem de saber para aplicar uma linha. */
interface Trabalho {
  readonly id: string;
  readonly publicar: boolean;
  readonly confirmarVariacao: boolean;
  readonly antiga: boolean;
  readonly dono: Actor;
  readonly confirmadoEm: string;
}

export function importacoes(deps: DependenciasDaImportacao): Importacoes {
  const esperar = deps.esperar ?? ((ms) => new Promise<void>((feito) => setTimeout(feito, ms)));
  // shortcut: a retoma depende de alguém abrir a página ou carregar outro ficheiro, porque um varrimento de todos os tenants pede um papel que o COM não tem; rever se uma importação ficar parada mais de um dia
  // shortcut: uma importação em curso não se cancela, porque sem publicar acaba em segundos ou minutos; rever se um dono ficar preso a um ficheiro errado
  const aCorrer = new Set<string>();

  async function ultima(ctx: Ctx): Promise<Readonly<Record<string, unknown>> | null> {
    return deps.abrir(ctx, async (r) => (await r.repo.noTenant(SQL_ULTIMA_IMPORTACAO))[0] ?? null);
  }

  function emFundo(ctx: Ctx, id: string): void {
    if (aCorrer.has(id)) return;
    aCorrer.add(id);
    void aplicar(ctx, id)
      .then(
        (acabou) => (acabou ? deps.aviso?.("importacao_concluida") : undefined),
        (excepcao: unknown) => {
          const codigo = (excepcao as { code?: unknown } | null)?.code;
          deps.aviso?.("importacao_interrompida", typeof codigo === "string" ? codigoDaBase(codigo) : "sem_codigo");
        },
      )
      .finally(() => aCorrer.delete(id));
  }

  async function iniciar(ctx: Ctx, pedido: PedidoDeImportacao): Promise<ResultadoFinal<RespostaDaImportacao>> {
    // O dono é quem responde pelos preços e pela publicação, como no `alterarOferta`.
    if (ctx.actor.kind !== "dono") return erro("VALIDATION_ERROR");
    const folha = lerFolha(pedido.conteudo, pedido.precoMaximoMinor, deps.codigoDeBarras === true, deps.tipo !== undefined);
    if (folha.tipo === "recusada") {
      return ok({ resultado: "recusada", motivo: folha.motivo, coluna: folha.coluna ?? null });
    }
    const sha = createHash("sha256").update(pedido.conteudo).digest("hex");

    const anterior = await ultima(ctx);
    if (anterior !== null && anterior["estado"] === "em_curso") {
      if (anterior["parada"] === true) emFundo(ctx, String(anterior["id"]));
      return ok({ resultado: "em_curso", importacao: lerEstado(anterior) });
    }
    let linhasPorAplicar = folha.linhas;
    if (!pedido.repetir) {
      const igual = await deps.abrir(
        ctx,
        async (r) => (await r.repo.noTenant(SQL_ULTIMA_IMPORTACAO_DO_FICHEIRO, [sha]))[0] ?? null,
      );
      if (igual !== null) {
        const outrasOpcoes =
          igual["publicar"] !== pedido.publicar || igual["confirmar_variacao"] !== pedido.confirmarVariacao;
        const repetida = { resultado: "repetida" as const, importacao: lerEstado(igual) };
        if (igual["id"] !== anterior?.["id"]) return ok(repetida);
        const porEntrar = new Set(repetida.importacao.recusadas.map((l) => l.numero));
        if (!outrasOpcoes) {
          // KAM-500: o mesmo pedido outra vez só serve ao que ficou por publicar, e não toca no resto.
          if (!pedido.publicar || repetida.importacao.porPublicar === 0) return ok(repetida);
          const fora = await deps.abrir(ctx, (r) => r.repo.noTenant(SQL_SKUS_EM_RASCUNHO));
          const emRascunho = new Set(fora.map((o) => String(o["sku"])));
          linhasPorAplicar = folha.linhas.filter((l) => emRascunho.has(l.sku) && !porEntrar.has(l.numero));
          if (linhasPorAplicar.length === 0) return ok(repetida);
        }
        linhasPorAplicar = linhasPorAplicar.map((l) => (porEntrar.has(l.numero) ? l : semStock(l)));
      }
    }

    const criada = await deps.abrir(ctx, async (r) => {
      const linhas = await r.repo.inserirNoTenant({
        tabela: "platform.catalog_imports",
        valores: {
          ficheiro_sha256: sha,
          publicar: pedido.publicar,
          confirmar_variacao: pedido.confirmarVariacao,
          linhas: JSON.stringify(linhasPorAplicar, (_chave, valor) => (typeof valor === "bigint" ? valor.toString() : valor)),
          total: linhasPorAplicar.length,
          relatorio: JSON.stringify(folha.recusadas),
          criado_por: ctx.actor.id,
        },
        // Duas ao mesmo tempo: o índice parcial deixa entrar uma, e a outra lê-a.
        sufixo: "ON CONFLICT (tenant_id) WHERE estado = 'em_curso' DO NOTHING RETURNING id",
      });
      return linhas[0] === undefined ? null : String(linhas[0]["id"]);
    });
    if (criada !== null) emFundo(ctx, criada);
    const actual = await ultima(ctx);
    if (actual === null) return erro("UPSTREAM_DOWN");
    return ok({ resultado: criada === null ? "em_curso" : "aceite", importacao: lerEstado(actual) });
  }

  async function estado(ctx: Ctx): Promise<ResultadoFinal<EstadoDaImportacao | null>> {
    // Ler também retoma, e retomar escreve.
    if (ctx.actor.kind !== "dono") return erro("VALIDATION_ERROR");
    const actual = await ultima(ctx);
    if (actual === null) return ok(null);
    if (actual["parada"] === true) emFundo(ctx, String(actual["id"]));
    return ok(lerEstado(actual));
  }

  async function aplicar(ctx: Ctx, id: string): Promise<boolean> {
    const guardada = await comNovasTentativas(() =>
      deps.abrir(ctx, async (r) => (await r.repo.noTenant(SQL_LINHAS_DA_IMPORTACAO, [id]))[0] ?? null),
    );
    // Já acabou, ou não é deste tenant.
    if (guardada === null) return false;
    const linhas = lista<LinhaGuardada>(guardada["linhas"]);
    const trabalho: Trabalho = {
      id,
      publicar: guardada["publicar"] === true,
      confirmarVariacao: guardada["confirmar_variacao"] === true,
      antiga: guardada["antiga"] === true,
      // Quem carregou o ficheiro, e não quem retomou: a auditoria é dele.
      dono: { kind: "dono", id: String(guardada["criado_por"]) },
      confirmadoEm: instante(guardada["criado_at"]) ?? "",
    };
    const doDono: Ctx = { ...ctx, actor: trabalho.dono };
    try {
      for (let i = Number(guardada["proxima"]); i < linhas.length; i += 1) {
        await comNovasTentativas(async (tentativa) => {
          try {
            await tratarLinha(doDono, trabalho, i, comoLida(linhas[i]!));
          } catch (excepcao) {
            // A resposta do `COMMIT` perdeu-se, e a linha ficou aplicada.
            const jaFeita = tentativa > 0 && excepcao instanceof UltrapassadaError && excepcao.proxima === i + 1;
            if (!jaFeita) throw excepcao;
          }
        });
      }
    } catch (excepcao) {
      if (excepcao instanceof UltrapassadaError) return false;
      throw excepcao;
    }
    const fechada = await comNovasTentativas(() =>
      deps.abrir(doDono, (r) => r.repo.noTenant(SQL_CONCLUIR_IMPORTACAO, [id])),
    );
    return fechada.length === 1;
  }

  /** Repete enquanto a base estiver em baixo. Esgotadas as tentativas, a importação fica `em_curso`. */
  async function comNovasTentativas<T>(trabalho: (tentativa: number) => Promise<T>): Promise<T> {
    for (const [tentativa, ms] of ESPERAS_MS.entries()) {
      try {
        return await trabalho(tentativa);
      } catch (excepcao) {
        if (excepcao instanceof UltrapassadaError) throw excepcao;
        await esperar(ms);
      }
    }
    return trabalho(ESPERAS_MS.length);
  }

  async function tratarLinha(ctx: Ctx, t: Trabalho, indice: number, linha: LinhaDaFolha): Promise<void> {
    let aPublicar = await nomePublicavel(ctx, t, linha);
    const tipo = await tipoConferido(ctx, linha);
    for (;;) {
      try {
        await deps.abrir(ctx, async (r) => {
          await exigirMarca(r, t.id, indice);
          const feita = await aplicarLinha(r, t, linha, aPublicar, tipo);
          await r.repo.noTenant(SQL_AVANCAR_IMPORTACAO, [
            t.id,
            feita.efeito === "criada" ? 1 : 0,
            feita.efeito === "actualizada" ? 1 : 0,
            feita.efeito === "igual" ? 1 : 0,
            feita.publicada ? 0 : 1,
          ]);
        });
        return;
      } catch (excepcao) {
        if (excepcao instanceof PublicacaoRecusadaError) {
          aPublicar = null;
          continue;
        }
        const recusa = comoRecusa(excepcao);
        if (recusa === null) throw excepcao;
        const entrada: LinhaPorImportar = {
          numero: linha.numero,
          sku: linha.sku,
          motivo: recusa.motivo,
          ...(recusa.minimo === undefined ? {} : { minimo: recusa.minimo }),
        };
        await deps.abrir(ctx, async (r) => {
          await exigirMarca(r, t.id, indice);
          await r.repo.noTenant(SQL_RECUSAR_LINHA_DA_IMPORTACAO, [t.id, JSON.stringify([entrada])]);
        });
        return;
      }
    }
  }

  /**
   * O screening do nome, **fora** da transacção da linha: chama o classificador, e
   * uma ligação não fica presa à espera dele. Só corre para o que vai ficar à
   * venda: o que se vai publicar, ou um publicado que muda de nome (KAM-202).
   * Quem decide sob a tranca é a base (`offer_terms_publicacao_segura`).
   *
   * Devolve o nome que passou, para a publicação só correr sobre ele, ou `null`.
   */
  async function nomePublicavel(ctx: Ctx, t: Trabalho, linha: LinhaDaFolha): Promise<string | null> {
    const antes = await deps.abrir(ctx, async (r) => (await r.repo.noTenant(SQL_OFERTA_DO_PAINEL, [linha.sku]))[0]);
    const nome = linha.nome ?? (antes === undefined ? undefined : String(antes["nome"]));
    if (nome === undefined || antes?.["estado"] === "arquivado") return null;
    if (antes?.["estado"] === "publicado") {
      if (antes["nome"] !== nome) await deps.publicavel(ctx, linha.sku, nome);
      return null;
    }
    // KAM-643: o que o dono retirou da venda não volta por um ficheiro com o catálogo todo. Põe-se de volta na página dele.
    if (!t.publicar || antes?.["estado"] === "pausado") return null;
    // Um produto novo sem estas duas não chega a publicar-se: poupa o classificador.
    if (antes === undefined && (linha.categoria === undefined || linha.preco === undefined)) return null;
    return (await deps.publicavel(ctx, linha.sku, nome)) ? nome : null;
  }

  /**
   * O tipo com a ficha inteira conferida (KAM-668), a recusa dele, ou `null` se não há nada a
   * mudar. A recusa só se dá dentro da transacção, depois das que não dependem do screening.
   */
  async function tipoConferido(ctx: Ctx, linha: LinhaDaFolha): Promise<GravarTipo | RecusaAoAplicar | null> {
    const { tipo: daFicha } = deps;
    if (daFicha === undefined || linha.tipo === undefined) return null;
    const antes = await deps.abrir(ctx, async (r) => (await r.repo.noTenant(SQL_OFERTA_DO_PAINEL, [linha.sku]))[0]);
    const nome = linha.nome ?? (antes === undefined ? undefined : String(antes["nome"]));
    // O que a transacção vai recusar por si poupa o classificador.
    if (nome === undefined || antes?.["estado"] === "arquivado") return null;
    const visto = await daFicha.conferir(ctx, linha.sku, nome, linha.tipo);
    if (visto.desfecho === "serve") return (r) => daFicha.gravar(r, linha.sku, visto.conferido);
    return RECUSA_DO_TIPO[visto.desfecho];
  }

  return { iniciar, estado, aplicar };
}

/** Grava o tipo já conferido, na transacção da linha. `false` se foi recusado entretanto. */
type GravarTipo = (r: Registo) => Promise<boolean>;

const RECUSA_DO_TIPO = {
  igual: null,
  ficha_cheia: "ficha_cheia",
  recusado: "tipo_recusado",
  por_verificar: "tipo_por_verificar",
} as const satisfies Record<Exclude<ConferenciaDoTipo["desfecho"], "serve">, RecusaAoAplicar | null>;

/** Tranca a importação e confirma que esta linha ainda é a próxima. */
async function exigirMarca(r: Registo, id: string, indice: number): Promise<void> {
  const marca = (await r.repo.noTenant(SQL_TRANCAR_IMPORTACAO, [id]))[0];
  const proxima = marca === undefined ? null : Number(marca["proxima"]);
  if (proxima !== indice) throw new UltrapassadaError(proxima);
}

/** Escreve uma linha, na transacção de quem chama. Lança para a desfazer. */
async function aplicarLinha(
  r: Registo,
  t: Trabalho,
  linha: LinhaDaFolha,
  aPublicar: string | null,
  tipo: GravarTipo | RecusaAoAplicar | null,
): Promise<{ readonly efeito: "criada" | "actualizada" | "igual"; readonly publicada: boolean }> {
  const antes = await lerParaEscrita(r, linha.sku);
  if (antes?.estado === "arquivado") throw new LinhaRecusadaError("produto_arquivado");
  if (t.antiga && (await r.repo.noTenant(SQL_MUDOU_DEPOIS_DA_IMPORTACAO, [linha.sku, t.id])).length > 0) {
    throw new LinhaRecusadaError("mudou_entretanto");
  }
  const nome = linha.nome ?? antes?.nome;
  const preco = linha.preco ?? (antes === null ? undefined : { tipo: antes.precoTipo, minor: antes.precoMinor });
  if (nome === undefined || preco === undefined) throw new LinhaRecusadaError("produto_novo_incompleto");
  // KAM-630: um produto que já estava a 0 Kz só se mexe com um preço, e a folha diz qual é o problema.
  if (preco.minor === 0n) throw new LinhaRecusadaError("preco_invalido");
  // KAM-389: o nome muda-se na página do produto, e o stock é o das combinações.
  const daCombinacao = (antes?.varianteDe ?? null) !== null;
  if (
    ((antes?.comVariantes === true || daCombinacao) && antes?.nome !== nome) ||
    (antes?.comVariantes === true && linha.stock !== undefined) ||
    (daCombinacao && linha.categoria !== undefined && linha.categoria !== antes?.categoria) ||
    // KAM-668: a ficha é a do produto, e a combinação não tem a sua.
    (daCombinacao && tipo !== null)
  ) {
    throw new LinhaRecusadaError("produto_com_variantes");
  }
  if (linha.stock !== undefined && antes !== null && BigInt(linha.stock) < antes.stockReservada) {
    throw new LinhaRecusadaError("abaixo_do_reservado", Number(antes.stockReservada));
  }
  if (linha.stock !== undefined && antes !== null && antes.stockQuantidade !== BigInt(linha.stock)) {
    if (await repartidoPorPontos(r, linha.sku)) throw new LinhaRecusadaError("stock_repartido");
  }
  if (!t.confirmarVariacao && antes !== null && variaDemais(antes.precoMinor, preco.minor)) {
    throw new LinhaRecusadaError("variacao_por_confirmar");
  }
  // A flag tambem conta na retoma de um ficheiro que entrou com ela ligada.
  const mudaOCodigo = r.codigoDeBarras === true && linha.codigoBarras !== undefined && linha.codigoBarras !== antes?.codigoBarras;
  if (mudaOCodigo && (await codigoEmUso(r, linha.sku, linha.codigoBarras!))) {
    throw new LinhaRecusadaError("codigo_barras_de_outro_produto");
  }

  if (typeof tipo === "string") throw new LinhaRecusadaError(tipo);

  const categoria = linha.categoria ?? antes?.categoria ?? undefined;
  const escrita = await upsertProductDraft(
    r,
    {
      sku: linha.sku,
      nome,
      precoTipo: preco.tipo,
      precoMinor: preco.minor,
      // Um preço que veio no ficheiro é o de agora, e larga a validade antiga.
      precoValidoAte: linha.preco === undefined ? (antes?.precoValidoAte ?? null) : null,
      ...(antes === null ? {} : { stockModo: antes.stockModo }),
      ...(categoria === undefined ? {} : { categoria }),
    },
    "importacao_do_dono",
  );
  // O `UPSTREAM_DOWN` do módulo é um `sku` apagado: a chave existe e não se lê.
  if (escrita.tipo !== "ok") {
    const apagado = escrita.tipo === "erro" && escrita.erro === "UPSTREAM_DOWN";
    throw new LinhaRecusadaError(apagado ? "produto_arquivado" : "recusada_pela_base");
  }
  if (linha.stock !== undefined) {
    const ajuste = await ajustarStock(r, { sku: linha.sku, qty: linha.stock, motivo: "ajuste_do_dono" });
    if (ajuste.tipo !== "ok") throw new LinhaRecusadaError("recusada_pela_base");
  }
  if (mudaOCodigo) {
    await gravarCodigoDeBarras(r, linha.sku, antes?.codigoBarras ?? null, linha.codigoBarras!, "importacao_do_dono");
  }
  if (tipo !== null && !(await tipo(r))) throw new LinhaRecusadaError("tipo_recusado");
  if (aPublicar !== null) {
    const publicada = await publishProduct(
      r,
      { sku: linha.sku, registoId: null },
      { actor: t.dono, em: t.confirmadoEm },
      { nomeEsperado: aPublicar },
    );
    if (publicada.tipo !== "ok") throw new PublicacaoRecusadaError();
  }

  const depois = (await r.repo.noTenant(SQL_OFERTA_DO_PAINEL, [linha.sku]))[0];
  const publicada = (depois?.["estado"] as EstadoDaOferta | undefined) === "publicado";
  if (antes === null) return { efeito: "criada", publicada };
  const mudou =
    (publicada && antes.estado !== "publicado") ||
    antes.nome !== nome ||
    antes.precoTipo !== preco.tipo ||
    antes.precoMinor !== preco.minor ||
    (linha.preco !== undefined && antes.precoValidoAte !== null) ||
    antes.categoria !== (categoria ?? null) ||
    (linha.stock !== undefined && antes.stockQuantidade !== BigInt(linha.stock)) ||
    mudaOCodigo ||
    tipo !== null;
  return { efeito: mudou ? "actualizada" : "igual", publicada };
}

function semStock(linha: LinhaDaFolha): LinhaDaFolha {
  const { stock: _stock, ...resto } = linha;
  return resto;
}

/** Mais de ±50% sobre o preço que lá está. O primeiro preço não é uma variação. */
function variaDemais(antes: bigint | null, depois: bigint | null): boolean {
  if (antes === null || depois === null) return false;
  const diferenca = depois > antes ? depois - antes : antes - depois;
  return diferenca * 100n > antes * VARIACAO_POR_CONFIRMAR_PCT;
}

/**
 * A recusa que uma excepção é, ou `null` se for do ambiente e se deva repetir.
 *
 * As classes `22` e `23` do PostgreSQL falam dos **dados** da linha: repeti-las
 * dava sempre o mesmo, e uma linha assim prendia a importação para sempre.
 */
function comoRecusa(excepcao: unknown): LinhaRecusadaError | null {
  if (excepcao instanceof LinhaRecusadaError) return excepcao;
  const codigo = (excepcao as { code?: unknown } | null)?.code;
  if (typeof codigo === "string" && /^2[23][0-9A-Z]{3}$/.test(codigo)) {
    return new LinhaRecusadaError("recusada_pela_base");
  }
  return null;
}

/** Um `jsonb` como lista: o *driver* devolve-o lido ou em texto. */
function lista<T>(valor: unknown): readonly T[] {
  const lido: unknown = typeof valor === "string" ? JSON.parse(valor) : valor;
  return Array.isArray(lido) ? (lido as T[]) : [];
}

function comoLida(linha: LinhaGuardada): LinhaDaFolha {
  const { preco, ...resto } = linha;
  if (preco === undefined) return resto;
  return { ...resto, preco: { tipo: preco.tipo, minor: preco.minor === null ? null : BigInt(preco.minor) } };
}

function instante(valor: unknown): string | null {
  if (valor === null || valor === undefined) return null;
  return valor instanceof Date ? valor.toISOString() : String(valor);
}

function lerEstado(linha: Readonly<Record<string, unknown>>): EstadoDaImportacao {
  const recusadas = lista<LinhaPorImportar>(linha["relatorio"]);
  const criadas = Number(linha["criadas"]);
  const actualizadas = Number(linha["actualizadas"]);
  const iguais = Number(linha["iguais"]);
  // As recusadas na leitura não entram no `total` da base, que só conta as que se aplicam.
  const recusadasAoAplicar = Number(linha["proxima"]) - criadas - actualizadas - iguais;
  const naLeitura = recusadas.length - recusadasAoAplicar;
  return {
    id: String(linha["id"]),
    estado: linha["estado"] as EstadoDaImportacao["estado"],
    linhas: Number(linha["total"]) + naLeitura,
    tratadas: Number(linha["proxima"]) + naLeitura,
    criadas,
    actualizadas,
    iguais,
    porPublicar: Number(linha["por_publicar"]),
    recusadas: [...recusadas].sort((a, b) => a.numero - b.numero),
    criadoAt: instante(linha["criado_at"]) ?? "",
    concluidaAt: instante(linha["concluida_at"]),
  };
}
