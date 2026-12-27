/**
 * As definições da loja (KAM-425): o catálogo e a leitura comum.
 *
 * A escrita é do COM (`services/com/src/definicoes/`), e só dele.
 */

export {
  ANTECEDENCIA_DO_LEMBRETE,
  CARRINHO_GUARDAR_DIAS,
  CARRINHO_LEMBRAR,
  CARRINHO_LEMBRAR_APOS,
  CARRINHO_SUGERIR,
  CATALOGO,
  CLIENTE_EMAIL,
  CLIENTE_NIF,
  CLIENTE_OBSERVACOES,
  CLIENTE_SEGUNDO_CONTACTO,
  definicaoDe,
  ENCOMENDAS_APROVACAO_PRAZO,
  ENCOMENDAS_APROVAR,
  ENCOMENDAS_CANCELAR_PAGA,
  ENCOMENDAS_CONFERENCIA,
  ENCOMENDAS_FALTA_REEMBOLSO,
  ENCOMENDAS_FALTA_SEGUIR,
  ENCOMENDAS_PRAZO,
  ENTREGAS_MANHA,
  ENTREGAS_NOITE,
  ENTREGAS_PRAZO,
  ENTREGAS_TARDE,
  LEMBRAR_MARCACOES,
  PAGAMENTO_MULTICAIXA_EXPRESS,
  PAGAMENTO_NUMERARIO_ENTREGA,
  PAGAMENTO_NUMERARIO_LOJA,
  PAGAMENTO_TRANSFERENCIA,
  PRAZO_DA_DEVOLUCAO,
  PRAZO_MULTICAIXA_EXPRESS,
  PRAZO_NUMERARIO_ENTREGA,
  PRAZO_NUMERARIO_LOJA,
  PRAZO_TRANSFERENCIA,
  SILENCIO_DO_DONO,
  valorAceite,
  VERSAO_DO_CATALOGO,
  type Definicao,
  type ValorDaDefinicao,
} from "./catalogo.ts";
export {
  lerDefinicoes,
  resolver,
  SQL_LER_DEFINICOES,
  type ClienteDasDefinicoes,
  type DefinicaoDaLoja,
} from "./leitura.ts";

/**
 * O interruptor da plataforma, lido pelo COM (as rotas), pelo `onboarding-web` (a
 * página) e pelo `worker-canal` (o silêncio do dono). **Liga-se nos três ou em
 * nenhum**: sem o `worker-canal`, o dono gravava uma escolha que ninguém cumpria.
 */
export const VARIAVEL_DAS_DEFINICOES = "KAMBA_DEFINICOES_DA_LOJA";

/** `true` só com `KAMBA_DEFINICOES_DA_LOJA=ligada`: nasce desligado. */
export function definicoesLigadas(ambiente: Readonly<Record<string, string | undefined>>): boolean {
  return (ambiente[VARIAVEL_DAS_DEFINICOES] ?? "").trim() === "ligada";
}
