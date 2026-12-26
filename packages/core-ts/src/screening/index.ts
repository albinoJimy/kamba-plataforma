/**
 * O screening de categorias (KAM-088): a política Meta ∪ lei como
 * *policy-as-code*, o motor de regras com classificador barato, o `screen`, o
 * `assertPublishable` e a re-análise por versão.
 *
 * A política vem de `policy/categorias/politica.yaml`, compilada no módulo
 * gerado; `politicaCorrente()` devolve-a já compilada, e falha alto se o
 * gerado não compilar.
 */

import { POLITICA } from "./politica.gerada.ts";
import { compilar, type PoliticaCompilada } from "./regras.ts";

export { POLITICA };

let compilada: PoliticaCompilada | undefined;

/** A política da versão corrente, compilada uma vez. */
export function politicaCorrente(): PoliticaCompilada {
  compilada ??= compilar(POLITICA);
  return compilada;
}

export * from "./tipos.ts";
export { normalizar, MINIMO_PARA_COMPACTA, type TextoNormalizado } from "./normalizar.ts";
export {
  avaliarRegras,
  bloqueadasEm,
  compilar,
  CONFIANCA,
  fundirSobreposicao,
  grau,
  LIMIAR_DE_CONFIANCA,
  LIMITES_DA_ENTRADA,
  maxRestricao,
  PREFIXO_APROXIMADO,
  REGRA_ENTRADA_EXCEDIDA,
  VERSAO_DO_MOTOR,
  PoliticaInvalidaError,
  REGRA_NAO_LISTADA,
  SobreposicaoRelaxaError,
  type DecisaoDasRegras,
  type EntradaCompilada,
  type EntradaDaSobreposicao,
  type PoliticaCompilada,
  type Sobreposicao,
} from "./regras.ts";
export {
  ALIAS_DO_CLASSIFICADOR,
  cabeNoPedido,
  classificadorPeloAgr,
  ConteudoIlegivelError,
  DestinoNegadoError,
  FINALIDADE_DAS_CONDICOES,
  FINALIDADE_DO_CATALOGO,
  FINALIDADE_DO_CONTEUDO,
  LIMITES_DO_PEDIDO,
  lerVeredicto,
  prepararPedido,
  ROTA_DO_SCREENING,
  semDadosPessoais,
  tecto,
  TEMPO_MAXIMO_MS,
  VeredictoInvalidoError,
  type ClassificadorDeCategorias,
  type ContextoDoClassificador,
  type OpcoesDoAgr,
  type PedidoAoClassificador,
  type VeredictoDoClassificador,
} from "./classificador.ts";
export {
  assertPublishable,
  conteudoSha256,
  NaoPublicavelError,
  precisaDoClassificador,
  REGRA_CLASSIFICADOR,
  REGRA_CLASSIFICADOR_DESISTIU,
  REGRA_CLASSIFICADOR_INDISPONIVEL,
  REGRA_CLASSIFICADOR_PARCIAL,
  screen,
  type ChaveDaDecisao,
  type DependenciasDoScreen,
  type EscritorDeDecisoes,
  type LeitorDeDecisoes,
  type LinhaDeDecisao,
  type ProdutoAPublicar,
  type Sujeito,
} from "./motor.ts";
export {
  reanalisar,
  type EmissorDeViolacoes,
  type LeitorDoCatalogo,
  type Orcamento,
  type PosicaoNoCatalogo,
  type PorProduto,
  type ProdutoPublicado,
  type ResultadoDaReanalise,
  type RetiradaDoCatalogo,
  type VisibilidadeDaFicha,
  type Violacao,
} from "./reanalise.ts";
export {
  AGREGADO_VIOLACAO,
  CLASSE_PII_VIOLACAO,
  dependenciasDaReanalise,
  EmissorSql,
  FINALIDADES_VIOLACAO,
  payloadDaViolacao,
  porProdutoSql,
  sha256EmBase32,
  SQL_EMITIR_VIOLACAO,
  TIPO_VIOLACAO,
  VERSAO_VIOLACAO,
  type LigacoesDaReanalise,
} from "./emissor.ts";
export {
  acertarFicha,
  fichaRecusada,
  AGREGADO_PRODUTO_ALTERADO,
  CLASSE_PII_PRODUTO_ALTERADO,
  despublicar,
  FichaSql,
  FINALIDADES_PRODUTO_ALTERADO,
  RetiradaSql,
  SQL_CALAR_FICHA,
  SQL_DESPUBLICAR,
  SQL_EMITIR_PRODUTO_ALTERADO,
  SQL_FICHA_SOB_TRANCA,
  SQL_PUBLICADO_SOB_TRANCA,
  TIPO_PRODUTO_ALTERADO,
  VERSAO_PRODUTO_ALTERADO,
} from "./retirada.ts";
export {
  CatalogoSql,
  EscritorSql,
  LeitorSql,
  SQL_CATEGORIA_DO_TENANT,
  SQL_DECISOES,
  SQL_GRAVAR,
  SQL_POR_REANALISAR,
  textosDaFicha,
  type ClienteSql,
  type FichaGuardada,
} from "./sql.ts";
export {
  darVoltaDaReleitura,
  GASTO_MAXIMO_DA_RELEITURA_USD,
  LIMITES_DA_VOLTA,
  SQL_GASTO_DO_SCREENING,
  SQL_IDADE_POR_LER,
  SQL_ILEGIVEIS,
  SQL_LOJAS_POR_LER,
  type LimitesDaVolta,
  type ParagemDaVolta,
  type ResultadoDaVolta,
} from "./releitura.ts";
