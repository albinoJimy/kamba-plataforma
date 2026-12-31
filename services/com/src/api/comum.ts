/**
 * O que os ficheiros de rotas da API interna partilham (KAM-431).
 *
 * Cada assunto tem o seu ficheiro — `carrinhos.ts`, `catalogo.ts`, `clientes.ts`, `devolucoes.ts`, `dia.ts`, `encomendas.ts`,
 * `entregas.ts`, `indicadores.ts`, `levantamento.ts`, `loja.ts`, `preparacao.ts`, `screening.ts` e `stock.ts` — e cada rota é uma função `Tratador`: recebe o `ctx` já
 * autenticado e o corpo já lido, e devolve um **resultado**, nunca uma
 * `Response`. A credencial, o `tenant_id`, o tecto do corpo e a tradução do
 * código para o estado HTTP ficam no `interna.ts`, uma vez para todas.
 */

import type { Logger } from "@kamba/core-ts/logger";

import type { Ctx, Erro } from "../port/index.ts";
import type { OperacoesDasDefinicoes } from "../definicoes/index.ts";
import type { OperacoesDosCarrinhos } from "../carrinhos/index.ts";
import type { OperacoesDosClientes } from "../clientes/index.ts";
import type { OperacoesDasDevolucoes } from "../devolucoes/index.ts";
import type { OperacoesDasZonas, RecusaDaEntrega } from "../entregas/index.ts";
import type { FaltaDoLevantamento, OperacoesDosPontos } from "../levantamento/index.ts";
import type { FaltaDoMeio } from "../meios/index.ts";
import type { OperacoesDaFicha, OperacoesDaFotografia, OperacoesDasVariantes } from "../produtos/index.ts";
import type { OperacoesDoCom } from "../adapters/registo_proprio/index.ts";
import type { OperacoesDaAprovacao } from "../aprovacao/index.ts";
import type { OperacoesDoCancelamento } from "../cancelamento/index.ts";
import type { OperacoesDaPreparacao } from "../preparacao/index.ts";
import type { OperacoesDaSaida } from "../saida/index.ts";
import type { OperacoesDoDia } from "../dia/index.ts";
import type { OperacoesDaGestao } from "../gestao/index.ts";
import type { OperacoesDosIndicadores } from "../indicadores/index.ts";
import type { OperacoesDasMoradas, RecusaDaMorada } from "../moradas/index.ts";
import type { OperacoesDoStockPorPonto } from "../stock/index.ts";
import type { ErroDaCriacao } from "../orders/index.ts";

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
  /** KAM-396: as zonas de entrega. Ausente com a flag desligada, e as duas rotas dão 501. */
  readonly zonas?: OperacoesDasZonas | undefined;
  /** KAM-397: os pontos de levantamento. Ausente com a flag desligada, e as duas rotas dão 501. */
  readonly pontos?: OperacoesDosPontos | undefined;
  /** KAM-404: as devoluções e o extracto do banco. Ausente com a flag desligada, e as cinco rotas dão 501. */
  readonly devolucoes?: OperacoesDasDevolucoes | undefined;
  /** KAM-393: os carrinhos guardados. Ausente com a flag desligada, e as três rotas dão 501. */
  readonly carrinhos?: OperacoesDosCarrinhos | undefined;
  /** KAM-394: os dados do cliente. Ausente com a flag desligada, e as três rotas dão 501. */
  readonly clientes?: OperacoesDosClientes | undefined;
  /** KAM-406: a preparação das encomendas. Ausente com a flag desligada, e as três rotas dão 501. */
  readonly preparacao?: OperacoesDaPreparacao | undefined;
  /** KAM-408: a saída e a entrega. Ausente com a flag desligada, e a rota do novo dia dá 501. */
  readonly saida?: OperacoesDaSaida | undefined;
  /** O cancelamento de uma encomenda (KAM-399). Ausente, as duas rotas dele respondem 501. */
  readonly cancelamento?: OperacoesDoCancelamento | undefined;
  /** KAM-432: a resposta da loja a uma encomenda. Ausente com a flag desligada, e as duas rotas dão 501. */
  readonly aprovacao?: OperacoesDaAprovacao | undefined;
  /** KAM-410: o painel do dia. Ausente com a flag desligada, e a rota dá 501. */
  readonly dia?: OperacoesDoDia | undefined;
  /** KAM-411: a gestão das vendas. Ausente com a flag desligada, e as dez rotas dão 501. */
  readonly gestao?: OperacoesDaGestao | undefined;
  /** KAM-412: os indicadores de vendas. Ausente com a flag desligada, e a rota dá 501. */
  readonly indicadores?: OperacoesDosIndicadores | undefined;
  /** KAM-395: a morada de uma entrega. Ausente com a flag desligada, e a rota dá 501. */
  readonly moradas?: OperacoesDasMoradas | undefined;
  /** KAM-388: a ficha do produto. Ausente com a flag desligada, e as duas rotas dão 501. */
  readonly fichas?: OperacoesDaFicha | undefined;
  /** KAM-606 e KAM-614: tirar, pôr ou trocar a fotografia de um produto. Sem flag: só há o que tirar onde o KAM-362 a pôs. */
  readonly fotografias?: OperacoesDaFotografia | undefined;
  /** KAM-389: as variantes de um produto. Ler responde sempre; gravar dá 501 com a flag desligada. */
  readonly variantes?: OperacoesDasVariantes | undefined;
  /** KAM-391: o stock por ponto da loja. Ausente com a flag desligada, e as três rotas dão 501. */
  readonly stock?: OperacoesDoStockPorPonto | undefined;
  readonly log?: Logger;
}

/** O que uma rota devolve. Quem o traduz para HTTP é o `responder` do `interna.ts`. */
export type ResultadoDaRota =
  | { readonly tipo: "ok"; readonly valor: unknown }
  | { readonly tipo: "conflito"; readonly valor: unknown }
  | {
      readonly tipo: "erro";
      readonly erro: Erro | ErroDaCriacao;
      /** KAM-396: o que falta à entrega, e as zonas que a loja serve agora. */
      readonly entrega?: RecusaDaEntrega;
      /** KAM-397: o que falta ao levantamento, e os pontos que a loja tem agora. */
      readonly levantamento?: FaltaDoLevantamento;
      /** KAM-400: porque é que o meio de pagamento não serve, e os que servem agora. */
      readonly meio?: FaltaDoMeio;
      /** KAM-395: porque é que a morada não serve. */
      readonly morada?: RecusaDaMorada;
    };

/** Uma rota: o `ctx` autenticado, o corpo lido, e as operações do COM. */
export type Tratador = (
  ctx: Ctx,
  corpo: Record<string, unknown>,
  deps: DependenciasDaApi,
) => Promise<ResultadoDaRota>;

/** O corpo não tem a forma que a rota pede. Sai 400 pela `ESTADO_POR_ERRO`. */
export const CORPO_INVALIDO = { tipo: "erro", erro: "VALIDATION_ERROR" } as const;

/**
 * Um inteiro em unidade menor, de um corpo JSON. **Cadeia ou número inteiro.**
 *
 * O `total_minor` é `bigint` na porta e não cabe num `number` do JSON acima de
 * 2^53 cêntimos — e o `JSON.parse` arredonda-o em silêncio. Por isso a forma
 * canónica no corpo é uma **cadeia de dígitos**; um `number` aceita-se só se for
 * inteiro e seguro, para que quem chama de um cliente simples não tenha de o
 * codificar.
 */
export function emMinor(valor: unknown): bigint | null {
  if (typeof valor === "string" && /^[0-9]+$/.test(valor)) return BigInt(valor);
  if (typeof valor === "number" && Number.isSafeInteger(valor) && valor >= 0) {
    return BigInt(valor);
  }
  return null;
}
