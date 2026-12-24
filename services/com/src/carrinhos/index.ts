/** O carrinho guardado entre conversas, e o lembrete dele (KAM-393). */

export {
  carrinhosGuardados,
  lembreteDoCarrinhoLigado,
  type CarrinhoAGuardar,
  type LinhaAGuardar,
  type OperacoesDosCarrinhos,
} from "./contrato.ts";
export { fecharComAEncomenda, operacoesDosCarrinhos } from "./guardados.ts";
export { tratadorDosCarrinhos } from "./lembrete.ts";
