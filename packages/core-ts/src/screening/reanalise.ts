/**
 * A re-análise do catálogo publicado quando a política muda de versão
 * (KAM-088, critério 7).
 *
 * **Sem cursor guardado.** O leitor devolve os produtos publicados que ainda
 * não têm decisão **para a versão corrente e para o conteúdo publicado**
 * (KAM-119: o `conteudo_sha256` da entrada), e o `screen` grava-a; a execução
 * seguinte recomeça onde esta parou, sem estado nenhum além da própria
 * `screening_decision`. Uma execução interrompida a meio não perde nem repete
 * nada que já tenha gravado.
 *
 * **Com orçamento.** Cada execução trata no máximo `maximoPorExecucao`
 * produtos, em lotes de `tamanhoDoLote`: a mudança de versão de um catálogo de
 * milhares de produtos não pode virar uma rajada de chamadas ao classificador.
 *
 * **Sem suspensão.** Uma violação — a decisão nova é `bloqueada` — emite
 * `screening.violation_detected`: quem decide o que fazer ao tenant é o
 * KAM-097, que consome o evento. Uma `condicional` não é violação: vai à fila
 * de revisão (KAM-089) como qualquer outra.
 *
 * **Mas o produto sai do catálogo visível** (KAM-253, decisão A do fundador de
 * 2026-11-24, que emenda o critério 4 do KAM-191 na metade «nem despublicar»).
 * Na mesma transacção por produto, depois da decisão e **antes** da violação,
 * a `retirada` tira-o de `publicado` para `rascunho` e emite o
 * `catalog.product_changed`, como o `/internal/screen` do COM desde o KAM-245.
 * Uma falha de qualquer dos quatro desfaz os quatro.
 *
 * **A ordem é a das trancas, e não é cosmética** (achado 1 da revisão
 * adversarial do KAM-253). O `evt_emitir` tranca a linha da sequência do
 * agregado (`evt_agregado_seq`, o par `product`/`sku`) até à confirmação, e o
 * `/internal/screen` e o rascunho do dono trancam a oferta **antes** de
 * emitir. Uma re-análise que emitisse a violação e só depois trancasse a
 * oferta fazia a ordem contrária, e o PostgreSQL resolvia o impasse com
 * `40P01`. A retirada tranca a oferta primeiro, como eles.
 *
 * ## A ficha do produto (KAM-479)
 *
 * O nome e a ficha analisam-se em separado, o nome primeiro. **Uma ficha
 * recusada só se cala**: o produto continua à venda, e o dono lê no painel que
 * tem de a corrigir. Recusada é o mesmo que ao gravar — tudo o que não for
 * publicável, e não só `bloqueada`. Não emite `screening.violation_detected`:
 * esse evento conta para limitar a loja, e uma frase numa descrição não é um
 * produto proibido à venda. A ficha lê-se também fora da venda, porque publicar
 * só confere o nome.
 *
 * ## Sem veredicto do classificador não se decide (KAM-499)
 *
 * Vale para a ficha, como ao gravá-la, e para o nome: uma falha de um instante deixava
 * uma `condicional` para sempre, que recusava o mesmo texto quando o dono o voltasse a
 * publicar. Segue-se em frente, pela posição da última linha tratada: quem chama passa a
 * `ultima` à execução seguinte até `terminou`, e recomeça do princípio enquanto houver
 * `semVeredicto`. Só um `ConteudoIlegivelError` fecha o caso, com a
 * `classificador_desistiu`. Quem chama é o `releitura.ts`.
 *
 * ## O produto que se tentou pôr à venda e ninguém leu (KAM-500)
 *
 * Lê-se também, embora não esteja à venda. Recusado, não emite violação: nenhum cliente o viu, e
 * é a regra do `/internal/screen` (KAM-245). Aprovado, quem o põe à venda é o COM
 * (`services/com/src/releitura/publicar.ts`), e só se o dono o tiver pedido.
 *
 * **O classificador lê fora da transacção do produto**: são até 15 s, e a ligação não fica
 * parada com uma transacção aberta à espera dele.
 */

import { ConteudoIlegivelError, lerVeredicto, prepararPedido, type VeredictoDoClassificador } from "./classificador.ts";
import {
  conteudoSha256,
  precisaDoClassificador,
  REGRA_CLASSIFICADOR_DESISTIU,
  REGRA_CLASSIFICADOR_INDISPONIVEL,
  screen,
  type DependenciasDoScreen,
} from "./motor.ts";
import { avaliarRegras } from "./regras.ts";
import type { EntradaDoScreen } from "./tipos.ts";

export interface ProdutoPublicado {
  readonly tenantId: string;
  readonly sku: string;
  /** A categoria declarada do tenant, lida da sua decisão de categoria. */
  readonly categoriaDeclarada: string;
  readonly textos: readonly string[];
  /** `true` se os `textos` são os da ficha (KAM-479); senão são os do nome. */
  readonly ficha?: boolean;
  /** Só numa ficha: já há decisão, e falta acertar com ela o que o cliente lê. */
  readonly decidida?: boolean;
  /** Não estava à venda quando se leu a lista (KAM-500): uma recusa dele não é uma violação. */
  readonly foraDaVenda?: boolean;
}

/** A última linha tratada, pela ordem do leitor. */
export type PosicaoNoCatalogo = Pick<ProdutoPublicado, "tenantId" | "sku" | "ficha">;

export interface LeitorDoCatalogo {
  /** Até `limite` nomes de publicados e fichas sem decisão para `versao` e para o seu conteúdo, por ordem estável. */
  porReanalisar(
    versao: string,
    limite: number,
    depoisDe?: PosicaoNoCatalogo | null,
  ): Promise<readonly ProdutoPublicado[]>;
}

export interface Violacao {
  readonly tenantId: string;
  readonly sku: string;
  readonly regras: readonly string[];
  readonly versaoPolitica: string;
  /**
   * O sha256 do conteúdo decidido — o mesmo `conteudoSha256` que o `screen`
   * gravou na decisão (KAM-191). Diz ao consumidor **que versão** do produto
   * violou, sem levar o texto dela.
   */
  readonly conteudoSha256: Uint8Array;
}

export interface EmissorDeViolacoes {
  emitir(violacao: Violacao): Promise<void>;
}

/**
 * Tira do catálogo visível o produto cuja decisão acabada de gravar o bloqueou
 * (KAM-253). Corre na transacção do produto, depois da decisão e antes da
 * violação (ver a nota do módulo).
 *
 * Devolve `true` se o tirou, e `false` se não havia nada a tirar: o produto já
 * não está publicado com o conteúdo lido, ou o `assertPublishable` não diz
 * `bloqueada` para a `politica` (uma `permitida` humana desta versão ganha). A
 * `politica` é a do próprio `reanalisar`, para não haver duas versões. O
 * adaptador de produção é o `RetiradaSql` de `retirada.ts`.
 */
export interface RetiradaDoCatalogo {
  retirar(produto: ProdutoPublicado, politica: DependenciasDoScreen["politica"]): Promise<boolean>;
}

/**
 * Cala a ficha que a decisão acabada de gravar recusou, ou volta a mostrar a que
 * ela aprovou (KAM-479). Corre na transacção do produto, depois da decisão.
 */
export interface VisibilidadeDaFicha {
  acertar(produto: ProdutoPublicado, politica: DependenciasDoScreen["politica"]): Promise<void>;
}

export interface Orcamento {
  readonly tamanhoDoLote: number;
  readonly maximoPorExecucao: number;
  /** A `ultima` da execução anterior, se ela parou pelo orçamento. */
  readonly depoisDe?: PosicaoNoCatalogo | null;
  /** Pergunta-se antes de cada linha; `false` pára, como o fim do orçamento. */
  readonly continuar?: () => boolean;
}

export interface ResultadoDaReanalise {
  readonly analisados: number;
  readonly violacoes: number;
  /** Os nomes e as fichas que o classificador não leu: ficam para a execução seguinte. */
  readonly semVeredicto: number;
  /** `true` se o leitor ficou vazio antes de o orçamento acabar. */
  readonly terminou: boolean;
  /** Por onde a execução seguinte continua, ou `null` se terminou. */
  readonly ultima: PosicaoNoCatalogo | null;
}

/**
 * A unidade de trabalho de um produto: abre a transacção com o contexto do
 * tenant dele, corre `trabalho` e confirma — ou desfaz se `trabalho` lançar.
 *
 * **É o que liga a decisão à violação** (achados F11 e F12 da revisão
 * adversarial). Sem ela, um emissor que falhasse depois de o `screen` gravar
 * perdia a violação para sempre — a execução seguinte já não via o produto —;
 * e um escritor único para um lote de vários tenants batia na RLS `WITH CHECK`
 * no primeiro produto do segundo tenant. Em produção, o escritor e o emissor
 * do `trabalho` usam o cliente desta transacção (o emissor pelo `evt_emitir`,
 * no mesmo *outbox*). A omissão corre sem transacção, e serve só aos ensaios.
 *
 * O emissor de produção é o `EmissorSql` de `emissor.ts` (KAM-191), construído
 * sobre o cliente **desta** transacção — o mesmo do `EscritorSql`.
 */
export type PorProduto = <T>(tenantId: string, trabalho: () => Promise<T>) => Promise<T>;

const SEM_TRANSACCAO: PorProduto = (_tenant, trabalho) => trabalho();

export async function reanalisar(
  /** Com o `classificador` a `null` decide-se só o que as regras decidem. */
  dependencias: DependenciasDoScreen & {
    readonly catalogo: LeitorDoCatalogo;
    readonly emissor: EmissorDeViolacoes;
    /** Obrigatória: sem ela, o publicado bloqueado ficava visível em silêncio. */
    readonly retirada: RetiradaDoCatalogo;
    readonly fichas: VisibilidadeDaFicha;
    readonly porProduto?: PorProduto;
  },
  orcamento: Orcamento,
): Promise<ResultadoDaReanalise> {
  if (!(orcamento.tamanhoDoLote >= 1 && orcamento.maximoPorExecucao >= 1)) {
    throw new RangeError("orcamento da reanalise sem lote ou sem maximo");
  }
  const versao = dependencias.politica.versao;
  let analisados = 0;
  let violacoes = 0;
  let semVeredicto = 0;
  let ultima: PosicaoNoCatalogo | null = orcamento.depoisDe ?? null;
  while (analisados < orcamento.maximoPorExecucao) {
    const limite = Math.min(orcamento.tamanhoDoLote, orcamento.maximoPorExecucao - analisados);
    const lote = await dependencias.catalogo.porReanalisar(versao, limite, ultima);
    if (lote.length === 0) return { analisados, violacoes, semVeredicto, terminou: true, ultima: null };
    const porProduto = dependencias.porProduto ?? SEM_TRANSACCAO;
    for (const produto of lote.slice(0, limite)) {
      if (orcamento.continuar?.() === false) return { analisados, violacoes, semVeredicto, terminou: false, ultima };
      ultima = { tenantId: produto.tenantId, sku: produto.sku, ficha: produto.ficha === true };
      analisados += 1;
      if (produto.decidida === true) {
        await porProduto(produto.tenantId, () => dependencias.fichas.acertar(produto, dependencias.politica));
        continue;
      }
      const entrada = { categoria_declarada: produto.categoriaDeclarada, textos: produto.textos };
      const leitura = await ler(produto.tenantId, entrada, dependencias);
      if (leitura === "por_ler") {
        semVeredicto += 1;
        continue;
      }
      const violou = await porProduto(produto.tenantId, async () => {
        const resultado = await screen(
          { tenantId: produto.tenantId, sujeitoTipo: "produto", sujeitoRef: produto.sku },
          entrada,
          comALeitura(dependencias, leitura),
        );
        if (produto.ficha === true) {
          await dependencias.fichas.acertar(produto, dependencias.politica);
          return false;
        }
        if (resultado.decisao !== "bloqueada") return false;
        const saiu = await dependencias.retirada.retirar(produto, dependencias.politica);
        if (produto.foraDaVenda === true && !saiu) return false;
        await dependencias.emissor.emitir({
          tenantId: produto.tenantId,
          sku: produto.sku,
          regras: resultado.regras,
          versaoPolitica: versao,
          conteudoSha256: conteudoSha256(entrada),
        });
        return true;
      });
      if (violou) violacoes += 1;
    }
    if (lote.length < limite) return { analisados, violacoes, semVeredicto, terminou: true, ultima: null };
  }
  return { analisados, violacoes, semVeredicto, terminou: false, ultima };
}

/** O veredicto, `nao_precisa` se as regras chegam, `por_ler` se ninguém respondeu, `ilegivel` se não vale a pena repetir. */
type Leitura = VeredictoDoClassificador | "nao_precisa" | "por_ler" | "ilegivel";

async function ler(tenantId: string, entrada: EntradaDoScreen, d: DependenciasDoScreen): Promise<Leitura> {
  const regras = avaliarRegras(d.politica, entrada.categoria_declarada, entrada.textos);
  if (!precisaDoClassificador(regras, entrada)) return "nao_precisa";
  if (d.classificador === null) return "por_ler";
  try {
    return lerVeredicto(
      await d.classificador.classificar(prepararPedido(entrada.categoria_declarada, entrada.textos), { tenantId }),
    );
  } catch (erro) {
    return erro instanceof ConteudoIlegivelError ? "ilegivel" : "por_ler";
  }
}

/** As dependências do `screen` com a leitura já feita. Sem ela, a regra diz que se desistiu, e não que falhou agora. */
function comALeitura(d: DependenciasDoScreen, leitura: Exclude<Leitura, "por_ler">): DependenciasDoScreen {
  if (typeof leitura === "object") return { ...d, classificador: { classificar: async () => leitura } };
  return {
    ...d,
    classificador: null,
    escritor: {
      gravar: (linha) =>
        d.escritor.gravar({
          ...linha,
          regras: linha.regras.map((r) => (r === REGRA_CLASSIFICADOR_INDISPONIVEL ? REGRA_CLASSIFICADOR_DESISTIU : r)),
        }),
    },
  };
}
