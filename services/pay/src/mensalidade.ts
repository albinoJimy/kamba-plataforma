/**
 * A mensalidade, do lado do `pay` (KAM-534): abre os meses e dá por pago o que duas pessoas aprovaram na consola.
 *
 * É a única parte deste processo que corre como `kamba_pay`, numa ligação dela, e só com a `KAMBA_MENSALIDADE` ligada.
 * O motor é o `@kamba/core-ts/pagamentos`; aqui liga-se, e diz-se no registo o que falhou, em números e nunca pela loja.
 */

import { randomUUID } from "node:crypto";

import { Pool } from "pg";
import { LIMITES_DE_UM_PEDIDO, vigiarConjunto } from "@kamba/core-ts";
import type { Logger } from "@kamba/core-ts/logger";
import {
  INTERVALO_DA_REGUA_MS,
  type RelatorioDaCobranca,
  VoltaDaCobranca,
  agendar,
} from "@kamba/core-ts/pagamentos";

type Registo = Pick<Logger, "info" | "warn" | "error">;

/** O que uma volta tem para dizer. Uma volta sem nada não escreve. */
export function registarVolta(log: Registo, r: RelatorioDaCobranca): void {
  if (r.aprovacoes.pagas.length > 0) log.info({ outcome: "mensalidade_paga" });
  if (r.aprovacoes.falhas.length > 0) log.error({ outcome: "mensalidade_por_dar_por_paga", error_code: "ledger_recusou" });
  const a = r.abertura;
  if (a === null) return;
  if (a.semConta) log.error({ outcome: "mensalidade_sem_conta", error_code: "sem_conta_da_kamba" });
  if (a.abertos.length > 0) log.info({ outcome: "mensalidade_meses_abertos" });
  if (a.semPreco.length > 0) log.error({ outcome: "mensalidade_sem_preco", error_code: "sem_preco" });
  if (a.falhas.length > 0) log.error({ outcome: "mensalidade_mes_por_abrir", error_code: "abertura_falhou" });
}

/** Liga a volta. Devolve quem a pára, que espera pela que está a meio e fecha a ligação. */
export function ligarMensalidade(url: string, log: Logger): () => Promise<void> {
  // Uma: a volta é uma de cada vez, e cada uma usa uma ligação do princípio ao fim. Ver `infra/ligacoes.yaml`.
  const conjunto = new Pool({ connectionString: url, max: 1, ...LIMITES_DE_UM_PEDIDO, application_name: "pay:mensalidade" });
  vigiarConjunto(conjunto, "ligacao_da_mensalidade_caiu", log);
  const volta = new VoltaDaCobranca();
  const parar = agendar(
    async () => {
      const bd = await conjunto.connect();
      try {
        registarVolta(log, await volta.correr(bd, { agora: new Date(), gerarId: randomUUID }));
      } finally {
        bd.release();
      }
    },
    INTERVALO_DA_REGUA_MS,
    (erro) => log.excepcao(erro, "mensalidade_falhou"),
  );
  return async () => {
    await parar();
    await conjunto.end();
  };
}
