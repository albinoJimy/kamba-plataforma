/**
 * A ficha de um produto: descrição, características e garantia (KAM-388).
 *
 * ```text
 * ler(ctx, sku)      a ficha de um produto publicado; ao dono, a de qualquer um
 * gravar(ctx, ...)   o dono, com a versão que leu; ou a importação do Catálogo AI
 * ```
 *
 * **A importação nunca escreve por cima do dono**, mesmo que ele tenha apagado tudo, e
 * deixa de fora o que não serve em vez de recusar a ficha inteira: os textos dela já
 * foram confirmados na conversa, e um valor com um preço não impede os outros.
 *
 * **O texto passa pelo `screen` antes de se escrever**, com o nome do produto, e só entra
 * se o `assertPublishable` o deixasse publicar. É o que o cliente vai ler.
 *
 * shortcut: a re-análise de uma mudança de política só lê o nome, e não volta à ficha de
 * um produto já publicado. Revê-se com o ticket que a leve à ficha, antes de produção.
 */

import { createHash } from "node:crypto";

import { FINALIDADE_DO_CATALOGO, REGRA_CLASSIFICADOR_INDISPONIVEL } from "@kamba/core-ts/screening";

import {
  type ClienteSql,
  type ComTenant,
  conflito,
  type Ctx,
  erro,
  exigirCtx,
  ok,
  type Resultado,
} from "../port/index.ts";
import type { PedidoDeScreen, ResultadoDoScreenDoCom } from "../screening/index.ts";
import { ACTOR_AUDITADO, ENTIDADE_AUDITADA } from "./contrato.ts";
import { SQL_AUDITAR } from "./consultas.ts";
import { emitirProdutoAlterado } from "./eventos.ts";

export interface Caracteristica {
  readonly nome: string;
  readonly valor: string;
}

/** Os três textos, todos opcionais. */
export interface TextosDaFicha {
  readonly descricao: string | null;
  readonly caracteristicas: readonly Caracteristica[];
  readonly garantia: string | null;
}

/**
 * `do_dono`: se foi ele a escrevê-la. A `versao` é a do que o dono leu, e não a do produto:
 * uma venda ou um preço novo não lhe recusam o que está a escrever.
 */
export interface FichaDoProduto extends TextosDaFicha {
  readonly doDono: boolean;
  readonly versao: string;
}

export interface GravacaoDeFicha {
  readonly sku: string;
  readonly textos: TextosDaFicha;
  /** A versão que o dono leu. A importação não leva nenhuma. */
  readonly versao: string | null;
}

/**
 * ```text
 * gravada    ficou assim (ou já estava)
 * invalida   só ao dono: o campo que não serve
 * recusada   o screening não deixa publicar este texto
 * do_dono    só à importação: o dono já a escreveu, e fica a dele
 * mudou      vem num conflito: o produto já não é o que quem gravou leu
 * ```
 */
export type DesfechoDaFicha =
  | { readonly desfecho: "gravada" | "do_dono" | "mudou"; readonly ficha: FichaDoProduto }
  | { readonly desfecho: "invalida"; readonly campo: CampoDaFicha }
  | { readonly desfecho: "recusada" };
export type CampoDaFicha = "descricao" | "caracteristicas" | "garantia" | "tamanho";

export interface OperacoesDaFicha {
  ler(ctx: Ctx, sku: string): Promise<Resultado<FichaDoProduto>>;
  gravar(ctx: Ctx, pedido: GravacaoDeFicha): Promise<Resultado<DesfechoDaFicha>>;
}

/** Os limites da base (`CHECK` da `offer_terms`), para recusar antes de lá ir. *Proposta*. */
export const LIMITES_DA_FICHA = { descricao: 300, caracteristicas: 10, nome: 24, valor: 60, garantia: 80, total: 700 } as const;

/** O actor da importação: o grafo do dono, onde ela corre. */
const DA_IMPORTACAO = "grafo-dono";
/**
 * Cabe no tecto do painel para esta rota (8 s) com a leitura e a escrita, e deixa folga sobre
 * os 3 s que o classificador exige para começar. *Proposta*.
 */
const PRAZO_DO_SCREEN_MS = 6_000;

const LETRAS = "0-9A-Za-zÀ-ÖØ-öø-ÿ";
/** O que o PostgreSQL também lê como letra, e pode estar numa ficha. */
const LETRAS_E_ORDINAIS = `${LETRAS}ºª`;
const RESTO = `${LETRAS} .,;:/'’()ºª°&%+"²³½!?–-`;
const FORMA_DO_TEXTO = new RegExp(`^[${LETRAS}][${RESTO}]*$`);
const FORMA_DO_NOME = new RegExp(`^[${LETRAS}][${LETRAS} .,/()ºª-]*$`);
const LETRA = "A-Za-zÀ-ÖØ-öø-ÿºª";
/**
 * Nove dígitos sem uma letra pelo meio, um ponto colado que o telemóvel lê como ligação, moeda,
 * ou um número a seguir a «preço» e «custa». Igual ao da revisão da ficha.
 *
 * shortcut: um preço sem moeda nem essas palavras («só 5000») passa, e um tamanho escrito
 * «EUR 42» não. Revê-se com as fichas reais, quando a primeira loja as escrever.
 */
const NUNCA = new RegExp(
  `(?:[0-9][^${LETRAS}]*){9}|//|[${LETRAS_E_ORDINAIS}]\\.[a-z]` +
    `|(?<![${LETRA}])(?:kzs?|akz|aoa|usd|eur|euros?|d[oóOÓ]lar(?:es)?|kwanzas?)(?![${LETRA}])` +
    `|(?<![${LETRA}])(?:pre[cçCÇ]o|custam?)[^0-9]{0,15}[0-9]`,
  "i",
);

const COLUNAS = "nome, estado, descricao, caracteristicas, garantia, ficha_origem";

/** `$3`: também os que não estão publicados, que só o dono vê. */
export const SQL_FICHA = `
  SELECT ${COLUNAS}
    FROM platform.offer_terms
   WHERE tenant_id = $1 AND sku = $2 AND deleted_at IS NULL AND ($3::boolean OR estado = 'publicado')
`;

/** A tranca é a das escritas do preço (`SQL_TERMOS_PARA_ESCRITA`). */
export const SQL_FICHA_PARA_ESCRITA = `
  SELECT ${COLUNAS}
    FROM platform.offer_terms
   WHERE tenant_id = $1 AND sku = $2 AND deleted_at IS NULL AND estado <> 'arquivado'
     FOR UPDATE
`;

export const SQL_GRAVAR_FICHA = `
  UPDATE platform.offer_terms
     SET descricao = $3, caracteristicas = $4::text[], garantia = $5, ficha_origem = $6,
         atualizado_at = clock_timestamp()
   WHERE tenant_id = $1 AND sku = $2
  RETURNING ${COLUNAS}
`;

const SEM_TEXTO: TextosDaFicha = { descricao: null, caracteristicas: [], garantia: null };

const emLinhas = (t: TextosDaFicha): string[] => t.caracteristicas.map((c) => `${c.nome}: ${c.valor}`);

function mesmosTextos(a: TextosDaFicha, b: TextosDaFicha): boolean {
  return a.descricao === b.descricao && a.garantia === b.garantia && emLinhas(a).join("\n") === emLinhas(b).join("\n");
}

const vazia = (t: TextosDaFicha): boolean => mesmosTextos(t, SEM_TEXTO);

/** Uma linha da base na forma da ficha. */
function comoFicha(linha: Readonly<Record<string, unknown>>): FichaDoProduto {
  const texto = (valor: unknown): string | null => (valor === null || valor === undefined ? null : String(valor));
  const textos: TextosDaFicha = {
    descricao: texto(linha["descricao"]),
    caracteristicas: (linha["caracteristicas"] as readonly unknown[]).map((bruta) => {
      const corte = String(bruta).indexOf(": ");
      return { nome: String(bruta).slice(0, corte), valor: String(bruta).slice(corte + 2) };
    }),
    garantia: texto(linha["garantia"]),
  };
  const doDono = linha["ficha_origem"] === "dono";
  const lido = [linha["nome"], doDono, textos.descricao ?? "", ...emLinhas(textos), "", textos.garantia ?? ""];
  return { ...textos, doDono, versao: createHash("sha256").update(lido.join("\u001f")).digest("hex").slice(0, 32) };
}

/** Uma linha: quebras e espaços repetidos passam a um. O «1200×600» lê-se com a letra. */
const limpo = (texto: string): string => texto.normalize("NFC").replaceAll("×", "x").trim().replace(/\s+/g, " ");

const serve = (texto: string, forma: RegExp, maximo: number): boolean =>
  texto.length <= maximo && forma.test(texto) && !NUNCA.test(texto);

const tamanho = (t: TextosDaFicha): number =>
  (t.descricao?.length ?? 0) + (t.garantia?.length ?? 0) + emLinhas(t).join(" ").length;

/**
 * Os textos arrumados, ou o campo que não serve. Com `aproveitar`, o que não serve sai e o
 * resto fica: é a importação.
 */
export function arrumarFicha(t: TextosDaFicha, aproveitar: boolean): TextosDaFicha | CampoDaFicha {
  const L = LIMITES_DA_FICHA;
  const uma = (bruto: string | null, maximo: number): string | null | undefined => {
    const texto = limpo(bruto ?? "");
    if (texto === "") return null;
    return serve(texto, FORMA_DO_TEXTO, maximo) ? texto : undefined;
  };
  const descricao = uma(t.descricao, L.descricao);
  const garantia = uma(t.garantia, L.garantia);
  if (!aproveitar && descricao === undefined) return "descricao";
  if (!aproveitar && garantia === undefined) return "garantia";
  const escritas = t.caracteristicas
    .map((c) => ({ nome: limpo(c.nome), valor: limpo(c.valor) }))
    .filter((c) => c.nome !== "" || c.valor !== "");
  const boas = escritas.filter(
    (c) =>
      serve(c.nome, FORMA_DO_NOME, L.nome) && serve(c.valor, FORMA_DO_TEXTO, L.valor) && !NUNCA.test(`${c.nome}: ${c.valor}`),
  );
  if (!aproveitar && (boas.length < escritas.length || boas.length > L.caracteristicas)) return "caracteristicas";
  const ficha = { descricao: descricao ?? null, garantia: garantia ?? null };
  const caracteristicas = boas.slice(0, L.caracteristicas);
  while (tamanho({ ...ficha, caracteristicas }) > L.total) {
    if (!aproveitar) return "tamanho";
    caracteristicas.pop();
  }
  return { ...ficha, caracteristicas };
}

async function gravarUma(
  cliente: ClienteSql,
  tenantId: string,
  actor: Ctx["actor"],
  { sku, versao }: GravacaoDeFicha,
  textos: TextosDaFicha,
  nomeVisto: string,
): Promise<Resultado<DesfechoDaFicha>> {
  const [linha] = (await cliente.query(SQL_FICHA_PARA_ESCRITA, [tenantId, sku])).rows;
  if (linha === undefined) return erro("NOT_FOUND");
  const antes = comoFicha(linha);
  const doDono = actor.kind === "dono";
  if (!doDono && antes.doDono) return ok({ desfecho: "do_dono", ficha: antes });
  // A mesma gravação outra vez, com a resposta da primeira perdida, não é um conflito.
  if (antes.doDono === doDono && mesmosTextos(antes, textos)) return ok({ desfecho: "gravada", ficha: antes });
  // O nome mudou depois do `screen`: o que se conferiu já não é o que o cliente lê.
  if ((doDono && antes.versao !== versao) || String(linha["nome"]) !== nomeVisto) {
    return conflito({ desfecho: "mudou", ficha: antes });
  }
  const [gravada] = (
    await cliente.query(SQL_GRAVAR_FICHA, [
      tenantId, sku, textos.descricao, emLinhas(textos), textos.garantia, doDono ? "dono" : "ingestao",
    ])
  ).rows;
  if (gravada === undefined) throw new Error("um produto trancado deixou de se poder escrever");
  // O resumo do antes e do depois, e nunca o texto, como nas definições da loja.
  const resumo = [sku, ...[antes, textos].flatMap((t) => [t.descricao ?? "", ...emLinhas(t), t.garantia ?? "", ""])];
  await cliente.query(SQL_AUDITAR, [
    tenantId, ACTOR_AUDITADO[actor.kind], actor.id, "settings.update", ENTIDADE_AUDITADA, sku, null, resumo.join("\u001f"),
  ]);
  // KAM-386: a pesquisa encontra o produto pela ficha. Um por publicar emite quando se publicar.
  if (gravada["estado"] === "publicado") await emitirProdutoAlterado(cliente, tenantId, sku, "publicado");
  return ok({ desfecho: "gravada", ficha: comoFicha(gravada) });
}

/** As operações, sobre a transacção de tenant e o `screen` de quem as monta. */
export function operacoesDaFicha(
  comTenant: ComTenant,
  screen: (ctx: Ctx, pedido: PedidoDeScreen) => Promise<Resultado<ResultadoDoScreenDoCom>>,
  /** O que aconteceu à ficha de uma importação, que não o diz a ninguém. Sem o texto. */
  avisarDaImportacao: (desfecho: string) => void = () => {},
): OperacoesDaFicha {
  const lida = (tenantId: string, sku: string, todas: boolean) =>
    comTenant(tenantId, async (cliente) => (await cliente.query(SQL_FICHA, [tenantId, sku, todas])).rows[0]);
  const operacoes: OperacoesDaFicha = {
    async ler(ctx, sku) {
      const { tenantId, actor } = exigirCtx(ctx);
      const linha = await lida(tenantId, sku, actor.kind === "dono");
      return linha === undefined ? erro("NOT_FOUND") : ok(comoFicha(linha));
    },

    async gravar(ctx, pedido) {
      const { tenantId, actor } = exigirCtx(ctx);
      const doDono = actor.kind === "dono";
      if (!doDono && !(actor.kind === "agente" && actor.id === DA_IMPORTACAO)) return erro("VALIDATION_ERROR");
      if (doDono === (pedido.versao === null)) return erro("VALIDATION_ERROR");
      const textos = arrumarFicha(pedido.textos, !doDono);
      if (typeof textos === "string") return ok({ desfecho: "invalida", campo: textos });
      const linha = await lida(tenantId, pedido.sku, true);
      if (linha === undefined) return erro("NOT_FOUND");
      const antes = comoFicha(linha);
      if (!doDono && antes.doDono) return ok({ desfecho: "do_dono", ficha: antes });
      // Sem nada que sirva, a importação não apaga o que uma anterior trouxe.
      if (!doDono && vazia(textos)) return ok({ desfecho: "gravada", ficha: antes });
      if (doDono && antes.versao !== pedido.versao && !mesmosTextos(antes, textos)) {
        return conflito({ desfecho: "mudou", ficha: antes });
      }
      const nome = String(linha["nome"]);
      if (!vazia(textos)) {
        // Fora de qualquer transacção: o classificador é uma chamada à rede.
        const visto = await screen(ctx, {
          sujeitoTipo: "produto",
          sujeitoRef: pedido.sku,
          categoriaDeclarada: null,
          textos: [nome, textos.descricao, emLinhas(textos).join("; "), textos.garantia].filter((t): t is string => !!t),
          finalidade: FINALIDADE_DO_CATALOGO,
          prazoMs: PRAZO_DO_SCREEN_MS,
          soComVeredicto: true,
        });
        if (visto.tipo !== "ok") return erro(visto.tipo === "erro" ? visto.erro : "UPSTREAM_DOWN");
        if (visto.valor.publicavel !== true) {
          // Ninguém leu o texto: tenta-se outra vez, e não se diz que foi recusado.
          return visto.valor.regras.includes(REGRA_CLASSIFICADOR_INDISPONIVEL)
            ? erro("UPSTREAM_DOWN")
            : ok({ desfecho: "recusada" });
        }
      }
      return comTenant(tenantId, (cliente) => gravarUma(cliente, tenantId, actor, pedido, textos, nome));
    },
  };
  return {
    ler: operacoes.ler,
    async gravar(ctx, pedido) {
      const avisar = (desfecho: string): void => {
        if (ctx.actor.kind !== "dono") avisarDaImportacao(desfecho);
      };
      try {
        const r = await operacoes.gravar(ctx, pedido);
        avisar(r.tipo === "erro" ? r.erro : r.valor.desfecho);
        return r;
      } catch (excepcao) {
        avisar("excepcao");
        throw excepcao;
      }
    },
  };
}
