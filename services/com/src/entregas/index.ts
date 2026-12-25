/** As zonas de entrega da loja e a taxa na encomenda (KAM-396). */

export { casarDestino, DESTINO_MAXIMO, type CasouPor, type ResultadoDoDestino } from "./destino.ts";
export { MODALIDADES, opcoesDeEntrega, type Modalidade, type OpcoesDeEntrega } from "./opcoes.ts";
export {
  comEntrega,
  lerComPrazo,
  MOTIVOS_DA_ENTREGA,
  PRAZO_DAS_ZONAS_MS,
  SQL_ABRIR_ZONA,
  SQL_FECHAR_ZONA,
  SQL_PRAZO_DA_ZONA,
  SQL_REPOR_ZONA,
  taxaAceite,
  taxaDoRascunho,
  type ErroDaEntrega,
  type LeituraDaTaxa,
  type MotivoDaEntrega,
  type RecusaDaEntrega,
  type TaxaDaEntrega,
} from "./taxa.ts";
export {
  LIMITES_DA_ZONA,
  operacoesDasZonas,
  SQL_ALTERAR_ZONA,
  SQL_CRIAR_ZONA,
  SQL_ZONAS_ACTIVAS,
  SQL_ZONAS_DA_LOJA,
  type GravacaoDeZona,
  type ListaDeZonas,
  type OperacoesDasZonas,
  type PedidoDeZonas,
  type ZonaDeEntrega,
} from "./zonas.ts";
