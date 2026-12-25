/** A morada de uma entrega (KAM-395). */

export { cofrePelaIdentidade, type CofreDasMoradas } from "./cofre.ts";
export {
  FALTAS_DA_MORADA,
  LIMITE_DO_BAIRRO,
  moradaDaEncomenda,
  MOTIVOS_DA_MORADA,
  operacoesDasMoradas,
  SQL_AUDITAR_MORADA,
  textoDaAuditoriaDaMorada,
  type FaltaDaMorada,
  type MontagemDaMorada,
  type MoradaDaEncomenda,
  type MoradaEmRecolha,
  type MotivoDaMorada,
  type OperacoesDasMoradas,
  type PedidoDeMorada,
  type RecusaDaMorada,
} from "./moradas.ts";
export { SQL_LIGAR_MORADA, SQL_MORADA_PRONTA, ligarMorada, moradaPronta } from "./encomenda.ts";
