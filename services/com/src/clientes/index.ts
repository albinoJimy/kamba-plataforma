/** Os dados que o cliente dá de si, cifrados com a chave dele (KAM-394). */

export {
  CAMPOS,
  eCampo,
  identificacaoLigada,
  normalizar,
  VARIAVEL_DA_IDENTIFICACAO,
  type Campo,
  type DadosDoCliente,
  eNumeroDeixado,
  type NumeroDeixado,
  type OperacoesDosClientes,
  type Resposta,
} from "./contrato.ts";
export {
  encomendasComObservacao,
  leitorDosDados,
  operacoesDosClientes,
  prenderObservacoes,
  type CofreDosClientes,
  type EncomendasComObservacao,
  type LeitorDosDados,
} from "./dados.ts";
