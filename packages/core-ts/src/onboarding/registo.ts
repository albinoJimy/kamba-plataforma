/**
 * O registo na Meta de um número ligado em `cloud_only` (KAM-548).
 *
 * Sem o `POST /{phone_number_id}/register` a Meta não deixa o número enviar. O pedido leva o PIN que o
 * `Onboarding` guardou no cofre, e que passa a ser a verificação em dois passos do número. Corre no `gwy-canais`, como
 * `kamba_batch`, numa volta que se repete até a Meta aceitar.
 *
 * ## Só depois de a ligação estar escrita
 *
 * A volta lê o `pin_ref` da base, e por isso nenhum PIN chega à Meta sem que a base saiba onde ele está: um processo
 * morto antes do `COMMIT` da ligação deixa no cofre um PIN que nunca se usou. Morto depois de a Meta aceitar, a volta
 * seguinte pede outra vez **com o mesmo PIN**. A Meta diz que se pode registar de novo; com o mesmo PIN é INDÍCIO até se
 * medir com um número verdadeiro (KAM-102).
 *
 * ## Só com o número confirmado
 *
 * O registo muda o PIN do número. O de outra pessoa não se toca (KAM-541).
 *
 * ## A Meta conta os pedidos
 *
 * Dez por número em 72 horas, e ao décimo primeiro bloqueia-o (133016, CONFIRMADO). As esperas crescem e não passam de
 * oito nesse tempo. A tentativa escreve-se **antes** de falar com a Meta, para uma morte a meio também contar.
 *
 * O endereço, o corpo e os códigos estão CONFIRMADOS na documentação da Meta (lida a 2026-12-27).
 */

import { linhas } from "../inscricao/sql.ts";
import type { Logger } from "../logger/index.ts";
import { tokenDoWabaPeloCofre } from "../offboarding/meta.ts";
import type { SecretProvider } from "../secrets/index.ts";
import type { ClienteSql, Graph } from "./contrato.ts";
import { GraphRecusouError } from "./graph.ts";

/** Quantos números uma volta regista, no máximo, ao mesmo tempo. *Proposta*. */
export const REGISTOS_POR_VOLTA = 10;

/** Quanto se espera depois de cada tentativa falhada, em minutos; a última repete-se. *Proposta*: oito em 72 horas. */
export const ESPERAS_DO_REGISTO_MIN: readonly number[] = [5, 30, 120, 360, 720, 1440];

/** Quanto se espera quando não se chegou a falar com a Meta, em minutos. *Proposta*. */
const SEM_CREDENCIAL_MIN = 5;

/** O bloqueio da Meta ao fim de dez pedidos. CONFIRMADO. */
const BLOQUEIO_MIN = 72 * 60;

/** Um número novo por registar, com o número confirmado, de uma loja que não encerrou. */
const POR_REGISTAR = `platform.channel_onboarding o
  JOIN platform.tenant_channels k ON k.tenant_id = o.tenant_id AND k.id = o.channel_id AND k.waba_id = o.waba_id
   AND k.channel_mode = 'cloud_only' AND k.estado NOT IN ('desligado', 'encerrado')
  JOIN platform.onboarding_guia g ON g.tenant_id = k.tenant_id AND g.phone_number_id = k.phone_number_id AND g.waba_id = k.waba_id
   AND g.numero_confirmado
 WHERE o.registado_em IS NULL AND o.pin_ref IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM platform.tenants t WHERE t.id = o.tenant_id AND t.estado = 'encerrado')
   AND NOT EXISTS (SELECT 1 FROM platform.offboarding_run r WHERE r.tenant_id = o.tenant_id AND r.estado <> 'cancelada')`;

/** Reclama os que estão na hora, e escreve a tentativa e a hora da seguinte. */
export const SQL_RECLAMAR_POR_REGISTAR = `
UPDATE platform.channel_onboarding y
   SET registo_tentativas = y.registo_tentativas + 1,
       registo_proxima_em = $1::timestamptz + make_interval(mins => ($3::int[])[least(y.registo_tentativas + 1, cardinality($3::int[]))])
  FROM (SELECT o.id, k.waba_id, k.phone_number_id
          FROM ${POR_REGISTAR}
           AND (o.registo_proxima_em IS NULL OR o.registo_proxima_em <= $1)
         ORDER BY o.registo_proxima_em NULLS FIRST
         LIMIT $2
           FOR UPDATE OF o SKIP LOCKED) p
 WHERE y.id = p.id
RETURNING y.id::text AS id, y.tenant_id::text AS tenant_id, y.pin_ref, p.waba_id, p.phone_number_id`;

/** A Meta aceitou. Pelo PIN: uma ligação refeita entretanto com outro continua por registar. */
export const SQL_REGISTADO = `
UPDATE platform.channel_onboarding
   SET registado_em = $3, registo_tentativas = 0, registo_proxima_em = NULL, registo_motivo = NULL
 WHERE id = $1 AND pin_ref = $2 AND registado_em IS NULL
RETURNING id`;

/** Não aceitou. Com `$4`, a hora seguinte é essa em vez da que a tentativa escreveu; com `$5`, a tentativa não conta. */
export const SQL_REGISTO_FALHADO = `
UPDATE platform.channel_onboarding
   SET registo_motivo = $3, registo_proxima_em = coalesce($4::timestamptz, registo_proxima_em),
       registo_tentativas = greatest(registo_tentativas - CASE WHEN $5::boolean THEN 1 ELSE 0 END, 0)
 WHERE id = $1 AND pin_ref = $2 AND registado_em IS NULL`;

/** Há quanto tempo espera o número novo mais antigo por registar; 0 sem nenhum. */
export const SQL_NUMERO_POR_REGISTAR = `
  SELECT coalesce(max(extract(epoch FROM now() - g.numero_ligado_at)), 0)::float8 AS valor FROM ${POR_REGISTAR}`;

/** O PIN com que este número já pode estar registado, de qualquer ligação anterior da mesma loja. */
export const SQL_PIN_DO_NUMERO = `
  SELECT pin_ref FROM platform.channel_onboarding
   WHERE tenant_id = $1::uuid AND phone_number_id = $2 AND pin_ref IS NOT NULL
   ORDER BY registado_em DESC NULLS LAST, actualizado_at DESC LIMIT 1`;

/** Porque é que um pedido falhou, sem nada do corpo: nem o PIN nem o número saem daqui. */
export function motivoDoRegisto(erro: unknown): string {
  if (!(erro instanceof GraphRecusouError)) return "meta_sem_resposta";
  // 133005: o PIN não é o do número. 133008: já houve PIN errados a mais.
  if (erro.codigo === 133005 || erro.codigo === 133008) return "pin_recusado";
  if (erro.codigo === 133016) return "limite_da_meta";
  return erro.codigo === null ? `meta_http_${erro.estado}` : `meta_${erro.codigo}`;
}

export interface OpcoesDoRegisto {
  readonly sql: ClienteSql;
  readonly graph: Pick<Graph, "registar">;
  readonly cofre: Pick<SecretProvider, "get" | "getRing" | "versions">;
  readonly limite?: number;
  readonly agora?: () => Date;
  readonly log?: Logger;
}

export interface VoltaDoRegisto {
  readonly registados: number;
  /** Um por número que ficou por registar. */
  readonly motivos: readonly string[];
}

/** Uma volta. Levanta só se a base não responder; um número que falha não impede os outros. */
export async function registarNumeros(o: OpcoesDoRegisto): Promise<VoltaDoRegisto> {
  const agora = o.agora ?? ((): Date => new Date());
  const daquiA = (minutos: number): Date => new Date(agora().getTime() + minutos * 60_000);
  const tokenDoWaba = tokenDoWabaPeloCofre({ bd: o.sql, cofre: o.cofre });
  const reclamados = await linhas(o.sql, SQL_RECLAMAR_POR_REGISTAR, [agora(), o.limite ?? REGISTOS_POR_VOLTA, ESPERAS_DO_REGISTO_MIN]);

  const desfechos = await Promise.all(
    reclamados.map(async (l): Promise<string | null> => {
      const [id, pinRef, tenantId] = [String(l["id"]), String(l["pin_ref"]), String(l["tenant_id"])];
      const falhou = async (motivo: string, quando: Date | null, naoConta: boolean): Promise<string> => {
        await o.sql.query(SQL_REGISTO_FALHADO, [id, pinRef, motivo, quando, naoConta]);
        o.log?.warn({ outcome: "numero_por_registar", error_code: motivo, tenant_id: tenantId });
        return motivo;
      };
      let pin: string;
      let token: string;
      try {
        pin = await o.cofre.get(pinRef); // kamba:secrets-inventory dinamico o pin_ref que o onboarding guardou; alcanca meta_pin_2fa, instancia do tenant
        token = await tokenDoWaba(String(l["waba_id"]), tenantId);
      } catch {
        return falhou("sem_credencial", daquiA(SEM_CREDENCIAL_MIN), true);
      }
      try {
        await o.graph.registar(String(l["phone_number_id"]), pin, token);
      } catch (erro) {
        const motivo = motivoDoRegisto(erro);
        return falhou(motivo, motivo === "limite_da_meta" ? daquiA(BLOQUEIO_MIN) : null, false);
      }
      await o.sql.query(SQL_REGISTADO, [id, pinRef, agora()]);
      o.log?.info({ outcome: "numero_registado", tenant_id: tenantId });
      return null;
    }),
  );
  const motivos = desfechos.filter((d) => d !== null);
  return { registados: desfechos.length - motivos.length, motivos };
}
