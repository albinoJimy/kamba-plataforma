/**
 * As rotas da API interna do COM sobre as devoluções e o extracto do banco (KAM-404).
 *
 * O caminho de cada uma está na tabela `TRATADORES` do `interna.ts`, que é também quem
 * autentica e responde. Ver o `comum.ts`. **O extracto não vai para o registo**: é a
 * conta do banco da loja.
 */

import {
  DESFECHOS_DO_DONO,
  DESTINOS_DA_ENTRADA,
  MOTIVOS_DA_FALHA,
  type DesfechoDoDono,
  type DestinoDaEntrada,
  type MotivoDaFalha,
} from "../devolucoes/index.ts";
import { CORPO_INVALIDO, type Tratador } from "./comum.ts";

const DESLIGADA = { tipo: "erro", erro: "NOT_IMPLEMENTED" } as const;

function umDe<T extends string>(lista: readonly T[], valor: unknown): T | null {
  return (lista as readonly unknown[]).includes(valor) ? (valor as T) : null;
}

/** `POST /internal/refund-cases` */
export const listarCasos: Tratador = async (ctx, _corpo, deps) =>
  deps.devolucoes === undefined ? DESLIGADA : await deps.devolucoes.listarCasos(ctx);

/** `POST /internal/resolve-refund` */
export const resolverCaso: Tratador = async (ctx, corpo, deps) => {
  if (deps.devolucoes === undefined) return DESLIGADA;
  const { refund_case_id: casoId, motivo_da_falha: motivo = null, prova_ref: provaRef = null } = corpo;
  const desfecho = umDe<DesfechoDoDono>(DESFECHOS_DO_DONO, corpo["desfecho"]);
  const motivoDaFalha = umDe<MotivoDaFalha>(MOTIVOS_DA_FALHA, motivo);
  if (typeof casoId !== "string" || desfecho === null || (motivo !== null && motivoDaFalha === null)) return CORPO_INVALIDO;
  if (provaRef !== null && typeof provaRef !== "string") return CORPO_INVALIDO;
  return await deps.devolucoes.resolver(ctx, { casoId, desfecho, motivoDaFalha, provaRef });
};

/** `POST /internal/refund-undelivered`: devolver tudo a quem diz que não recebeu (KAM-676). */
export const devolverTudo: Tratador = async (ctx, corpo, deps) => {
  if (deps.devolucoes === undefined) return DESLIGADA;
  const { order_id: orderId } = corpo;
  return typeof orderId === "string" ? await deps.devolucoes.devolverTudo(ctx, orderId) : CORPO_INVALIDO;
};

/** `POST /internal/bank-entries` */
export const listarEntradas: Tratador = async (ctx, _corpo, deps) =>
  deps.devolucoes === undefined ? DESLIGADA : await deps.devolucoes.listarEntradas(ctx);

/** `POST /internal/import-bank-statement`: o ficheiro em base64, ou uma transferência escrita à mão. */
export const carregarExtracto: Tratador = async (ctx, corpo, deps) => {
  if (deps.devolucoes === undefined) return DESLIGADA;
  const { conteudo_base64: conteudo, data, valor_kz: valorKz, referencia, outra = false } = corpo;
  if (typeof conteudo === "string") {
    if (!/^[A-Za-z0-9+/]*={0,2}$/.test(conteudo)) return CORPO_INVALIDO;
    return await deps.devolucoes.carregar(ctx, { conteudo: Buffer.from(conteudo, "base64") });
  }
  if (typeof data !== "string" || typeof valorKz !== "string" || typeof referencia !== "string") return CORPO_INVALIDO;
  if (typeof outra !== "boolean") return CORPO_INVALIDO;
  return await deps.devolucoes.carregar(ctx, { data, valorKz, referencia, outra });
};

/** `POST /internal/settle-bank-entry` */
export const associarEntrada: Tratador = async (ctx, corpo, deps) => {
  if (deps.devolucoes === undefined) return DESLIGADA;
  const { bank_entry_id: entradaId, versao, numero_publico: numeroPublico = null, mesmo_dinheiro: mesmoDinheiro = null } = corpo;
  const destino = umDe<DestinoDaEntrada>(DESTINOS_DA_ENTRADA, corpo["destino"]);
  if (typeof entradaId !== "string" || typeof versao !== "number" || destino === null) return CORPO_INVALIDO;
  if (numeroPublico !== null && typeof numeroPublico !== "string") return CORPO_INVALIDO;
  if (mesmoDinheiro !== null && typeof mesmoDinheiro !== "boolean") return CORPO_INVALIDO;
  return await deps.devolucoes.associar(ctx, { entradaId, versao, destino, numeroPublico, mesmoDinheiro });
};
