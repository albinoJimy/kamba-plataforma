/**
 * `@kamba/core-ts/provisioning` — a saga que provisiona um tenant aprovado
 * (KAM-091).
 *
 * ```ts
 * import { Saga, reconciliar } from "@kamba/core-ts/provisioning";
 *
 * const saga = new Saga({ armazem, sql, chaveDeLlm, handoff, ... });
 * const desfecho = await saga.correr(caso);          // sete passos, idempotente
 * // `escalada` e o estado que dispara a compensacao: ao 3.o falhanco o passo
 * // fica terminal. `aguarda` **nao** compensa — o dono ainda pode agir.
 * if (desfecho.estado === "escalada") await saga.compensar(caso, desfecho.passo ?? "");
 * ```
 *
 * O gatilho é o `tenant.approved` (ADR-009; o canon §3.5 fixa **este** nome
 * como «gatilho do provisioning»). O consumidor idempotente por `event_id` e os
 * eventos `tenant.provisioned`/`tenant.activated` são do **KAM-092**; o que
 * este módulo entrega é a máquina de estados, a compensação em ordem inversa e
 * a reconciliação.
 *
 * **Em produção corre-a o `CicloDoProvisionamento`** (KAM-530), no processo de lote: os quatro passos de
 * antes do Embedded Signup, com os adaptadores verdadeiros. Os três seguintes, a reconciliação e o
 * `compensar` continuam sem quem os chame; a nota do `ciclo.ts` diz de quem é cada coisa.
 */

export {
  CLASSES_DE_DIVERGENCIA,
  ACCOES_POR_RECURSO,
  ESPERAS,
  ESPERA_DO_PASSO,
  ESTADOS_DE_PASSO,
  ETIQUETA_DA_SAGA,
  PASSOS,
  PASSOS_DE_ESPERA,
  RECURSOS,
  RECURSOS_DO_CLIENTE,
  TIPOS_DESTRUTIVOS,
  TIPOS_DE_ACCAO,
  AguardaEntradaError,
  RecursoDoClienteError,
  AccaoIncoerenteError,
  type AccaoDeCompensacao,
  type ArmazemDePassos,
  type CanalDoCliente,
  type Caso,
  type ChaveDeLlm,
  type ClasseDeDivergencia,
  type CofreDeChaves,
  type ClienteSql,
  type Divergencia,
  type Entitlements,
  type Espera,
  type EstadoDePasso,
  type InboxDeAtendimento,
  type Inventario,
  type InventarioExterno,
  type LeitorDeCasos,
  type LinhaDePasso,
  type Passo,
  type PedidoDeChave,
  type RecursoInventariado,
  type RefExterna,
  type PassoDeEspera,
  type RegistoDoCaso,
  type RotaDoCanal,
  type RelatorioDeReconciliacao,
  type Recurso,
  type TesteDeCanal,
  type TipoDeAccao,
} from "./contrato.ts";

export {
  accoesDoCanalDoCliente,
  executarNoCanalDoCliente,
  coerente,
  permitida,
  verificar,
} from "./compensacao.ts";

export {
  SQL_GARANTIR_TENANT,
  SQL_GUARDAR_CHAVE_LLM,
  SQL_GUARDAR_CONTA_ATENDIMENTO,
  aliasDoTenant,
  gerarValorDeChave,
  montarPassos,
  refDaChaveDoTenant,
  resumoDaChave,
  type DefinicaoDePasso,
} from "./passos.ts";

export {
  BACKOFF_BASE_MS,
  TENTATIVAS,
  Saga,
  atrasoDaTentativa,
  codigoDoErro,
  ordemInversa,
  type Desfecho,
} from "./saga.ts";

export {
  HORAS_PARA_COMPENSAR,
  classificar,
  compensavel,
  reconciliar,
  type EsperadoDoTenant,
} from "./reconciliacao.ts";

export {
  ListaIncompletaError,
  MARGEM_DO_FECHO_H,
  RECURSOS_DE_UMA_LOJA,
  SQL_CONTAS_CONHECIDAS,
  SQL_LOJAS_DOS_RECURSOS,
  procurarOrfaos,
  segredosDasLojas,
  type FontesDosOrfaos,
  type LeituraDosOrfaos,
  type RecursoDeUmaLoja,
  type RecursoVisto,
} from "./orfaos.ts";

export {
  CONTADORES,
  GAUGES,
  METRICAS,
  METRICA_COMPENSADO,
  METRICA_DURACAO,
  METRICA_ESCALADO,
  METRICA_FALHAS,
  METRICA_ORFAOS,
  METRICA_PRIMEIRA_TENTATIVA,
  Metricas,
  PASSOU,
} from "./metricas.ts";

export {
  ACTOR_DO_AVANCO,
  AvancoComFalhasError,
  PASSAGENS_POR_VOLTA,
  PASSOS_ANTES_DO_ES,
  SQL_AVANCAR_CASO,
  SQL_CASOS_POR_AVANCAR,
  SQL_TRANCAR_CASO,
  varrerProvisionamentos,
  type ConjuntoDoLote,
} from "./avanco.ts";

export {
  ATRASO_S,
  CASOS_POR_VOLTA,
  CicloDoProvisionamento,
  ESPERA_DEPOIS_DA_FALHA_S,
  MOTIVOS_DE_PARAGEM,
  type FalhaDoProvisionamento,
  type MotivoDeParagem,
  type OpcoesDoCicloDoProvisionamento,
  type PortasDoProvisionamento,
  type ResultadoDoProvisionamento,
} from "./ciclo.ts";

export { DIREITOS_DO_PLANO, PLANO_INICIAL, orcamentoDoPlano, variavelDaMensalidade } from "./planos.ts";

export { ArmazemSql, EntitlementsSql } from "./sql.ts";
