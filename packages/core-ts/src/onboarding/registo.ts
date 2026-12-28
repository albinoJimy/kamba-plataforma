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
 * Dez por número em 72 horas, e ao décimo primeiro bloqueia-o (133016, CONFIRMADO). Aqui param aos oito, contados por
 * número: uma ligação nova herda as horas da anterior (`SQL_REGISTO_ANTERIOR`), mesmo noutra conta da Meta, e recomeça
 * só a espera. O pedido escreve-se **antes** de falar com a Meta, para uma morte a meio também contar.
 *
 * ## Uma loja encerrada
 *
 * O PIN apaga-se do cofre depois de a loja encerrar, e antes de a purga levar a única linha que o nomeia. O número
 * continua a ser do dono: o aviso do encerramento diz-lhe que desligue a confirmação em dois passos.
 *
 * O endereço, o corpo e os códigos estão CONFIRMADOS na documentação da Meta (lida a 2026-12-27).
 */

import { linhas } from "../inscricao/sql.ts";
import type { Logger } from "../logger/index.ts";
import { tokenDoWabaPeloCofre, WabaSemTokenError } from "../offboarding/meta.ts";
import { SecretAusenteError } from "../secrets/index.ts";
import type { ClienteSql, Cofre, Graph } from "./contrato.ts";
import { GraphRecusouError } from "./graph.ts";

/** Quantos números uma volta regista, no máximo, ao mesmo tempo. *Proposta*. */
export const REGISTOS_POR_VOLTA = 10;

/** Quanto se espera depois de cada tentativa falhada, em minutos; a última repete-se. *Proposta*. */
export const ESPERAS_DO_REGISTO_MIN: readonly number[] = [5, 30, 120, 360, 720, 1440];

/** Quanto se espera quando não se chegou a falar com a Meta, em minutos. *Proposta*. */
const SEM_CREDENCIAL_MIN = 5;

/** Os pedidos por número em 72 horas. A Meta aceita dez (CONFIRMADO); os dois de folga são *proposta*. */
export const PEDIDOS_EM_72H = 8;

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
       registo_pedidos = ARRAY(SELECT h FROM unnest(y.registo_pedidos) h WHERE h > $1::timestamptz - interval '72 hours') || $1::timestamptz,
       registo_proxima_em = $1::timestamptz + make_interval(mins => ($3::int[])[least(y.registo_tentativas + 1, cardinality($3::int[]))])
  FROM (SELECT o.id, k.waba_id, k.phone_number_id
          FROM ${POR_REGISTAR}
           AND (o.registo_proxima_em IS NULL OR o.registo_proxima_em <= $1)
           AND (SELECT count(*) FROM unnest(o.registo_pedidos) h WHERE h > $1::timestamptz - interval '72 hours') < ${PEDIDOS_EM_72H}
         ORDER BY o.registo_proxima_em NULLS FIRST
         LIMIT $2
           FOR UPDATE OF o SKIP LOCKED) p
 WHERE y.id = p.id
RETURNING y.id::text AS id, y.tenant_id::text AS tenant_id, y.code_hash, y.pin_ref, p.waba_id, p.phone_number_id`;

/** A Meta aceitou. Pelo `code` da ligação: uma refeita entretanto tem o mesmo PIN, e continua por registar. */
export const SQL_REGISTADO = `
UPDATE platform.channel_onboarding
   SET registado_em = $3, registo_proxima_em = NULL, registo_motivo = NULL
 WHERE id = $1 AND code_hash = $2`;

/**
 * Não aceitou. **O `pin_recusado` fica** até a Meta aceitar ou o dono ligar outra vez: a Meta em baixo a seguir não
 * resolve o PIN, e a página deixava de dizer ao dono o que fazer.
 */
export const SQL_REGISTO_FALHADO = `
UPDATE platform.channel_onboarding
   SET registo_motivo = CASE WHEN registo_motivo = 'pin_recusado' THEN registo_motivo ELSE $3 END
 WHERE id = $1 AND code_hash = $2`;

/** A Meta bloqueou o número: o orçamento dele fica gasto, e a ligação seguinte herda-o. */
export const SQL_REGISTO_BLOQUEADO = `
UPDATE platform.channel_onboarding SET registo_pedidos = array_fill($3::timestamptz, ARRAY[${PEDIDOS_EM_72H}])
 WHERE id = $1 AND code_hash = $2`;

/** Não se chegou a falar com a Meta: o pedido não conta, e tenta-se outra vez daqui a pouco. */
export const SQL_PEDIDO_POR_FAZER = `
UPDATE platform.channel_onboarding
   SET registo_proxima_em = $3, registo_tentativas = greatest(registo_tentativas - 1, 0),
       registo_pedidos = registo_pedidos[1:cardinality(registo_pedidos) - 1]
 WHERE id = $1 AND code_hash = $2`;

/** Há quanto tempo espera o número novo mais antigo por registar; 0 sem nenhum. */
export const SQL_NUMERO_POR_REGISTAR = `
  SELECT coalesce(max(extract(epoch FROM now() - g.numero_ligado_at)), 0)::float8 AS valor FROM ${POR_REGISTAR}`;

/** O PIN com que este número já pode estar registado, e os pedidos já feitos, de qualquer ligação anterior da loja. */
export const SQL_REGISTO_ANTERIOR = `
  SELECT pin_ref, registo_pedidos FROM platform.channel_onboarding
   WHERE tenant_id = $1::uuid AND phone_number_id = $2 AND pin_ref IS NOT NULL
   ORDER BY registado_em DESC NULLS LAST, actualizado_at DESC LIMIT 1`;

export const SQL_HERDAR_REGISTO = `
  UPDATE platform.channel_onboarding SET pin_ref = $3, registo_pedidos = $4::timestamptz[]
   WHERE id = $1::uuid AND tenant_id = $2::uuid`;

/** Os PIN das lojas já encerradas. Enquanto o encerramento se pode cancelar, o PIN fica. */
export const SQL_PINS_DE_ENCERRADAS = `
  SELECT DISTINCT o.pin_ref FROM platform.channel_onboarding o JOIN platform.tenants t ON t.id = o.tenant_id
   WHERE o.pin_ref IS NOT NULL AND t.estado = 'encerrado' ORDER BY o.pin_ref LIMIT $1`;

export const SQL_ESQUECER_PIN = `
  UPDATE platform.channel_onboarding o SET pin_ref = NULL
   WHERE o.pin_ref = $1 AND EXISTS (SELECT 1 FROM platform.tenants t WHERE t.id = o.tenant_id AND t.estado = 'encerrado')`;

/** Porque é que um pedido falhou, sem nada do corpo: nem o PIN nem o número saem daqui. */
export function motivoDoRegisto(erro: unknown): string {
  if (!(erro instanceof GraphRecusouError)) return "meta_sem_resposta";
  // 133005: o PIN não é o do número. 133008: já houve PIN errados a mais.
  if (erro.codigo === 133005 || erro.codigo === 133008) return "pin_recusado";
  if (erro.codigo === 133016) return "limite_da_meta";
  return erro.codigo !== null && erro.codigo >= 0 ? `meta_${Math.trunc(erro.codigo)}` : `meta_http_${erro.estado}`;
}

export interface OpcoesDoRegisto {
  readonly sql: ClienteSql;
  readonly graph: Pick<Graph, "registarNumero">;
  readonly cofre: Pick<Cofre, "get" | "getRing" | "versions" | "revogar">;
  readonly limite?: number;
  readonly agora?: () => Date;
  readonly log?: Logger;
}

export interface VoltaDoRegisto {
  readonly registados: number;
  /** Um por número que ficou por registar. */
  readonly motivos: readonly string[];
}

/**
 * Apaga do cofre o PIN das lojas encerradas. A referência só sai da base depois de o cofre o apagar: morto entre os dois,
 * a volta seguinte repete, e apagar o que já não existe não é erro.
 */
export async function apagarPinsDeEncerradas(o: Pick<OpcoesDoRegisto, "sql" | "cofre" | "limite" | "log">): Promise<number> {
  const refs = (await linhas(o.sql, SQL_PINS_DE_ENCERRADAS, [o.limite ?? REGISTOS_POR_VOLTA])).map((l) => String(l["pin_ref"]));
  for (const ref of refs) {
    await o.cofre.revogar(ref);
    await o.sql.query(SQL_ESQUECER_PIN, [ref]);
    o.log?.info({ outcome: "pin_da_loja_encerrada_apagado" });
  }
  return refs.length;
}

/** Porque é que não houve com que pedir: o PIN perdeu-se, o *token* da loja não serve, ou o cofre não respondeu. */
function semCredencial(erro: unknown, pinLido: boolean): string {
  if (erro instanceof WabaSemTokenError) return `token_${erro.motivo}`;
  return !pinLido && erro instanceof SecretAusenteError ? "pin_perdido" : "cofre";
}

/** Uma volta. Levanta só se a base não responder, e depois de acabar os outros números. */
export async function registarNumeros(o: OpcoesDoRegisto): Promise<VoltaDoRegisto> {
  const agora = o.agora ?? ((): Date => new Date());
  const daquiA = (minutos: number): Date => new Date(agora().getTime() + minutos * 60_000);
  const doWaba = tokenDoWabaPeloCofre({ bd: o.sql, cofre: o.cofre });
  const reclamados = await linhas(o.sql, SQL_RECLAMAR_POR_REGISTAR, [agora(), o.limite ?? REGISTOS_POR_VOLTA, ESPERAS_DO_REGISTO_MIN]);

  const feitos = await Promise.allSettled(
    reclamados.map(async (l): Promise<string | null> => {
      const [tenantId, estaLigacao] = [String(l["tenant_id"]), [l["id"], l["code_hash"]]];
      const falhou = async (motivo: string): Promise<string> => {
        await o.sql.query(SQL_REGISTO_FALHADO, [...estaLigacao, motivo]);
        o.log?.warn({ outcome: "numero_por_registar", error_code: motivo, tenant_id: tenantId });
        return motivo;
      };
      let pin: string | null = null;
      let token: string;
      try {
        pin = await o.cofre.get(String(l["pin_ref"])); // kamba:secrets-inventory dinamico o pin_ref que o onboarding guardou; alcanca meta_pin_2fa, instancia do tenant
        token = await doWaba(String(l["waba_id"]), tenantId);
      } catch (erro) {
        await o.sql.query(SQL_PEDIDO_POR_FAZER, [...estaLigacao, daquiA(SEM_CREDENCIAL_MIN)]);
        return falhou(semCredencial(erro, pin !== null));
      }
      try {
        await o.graph.registarNumero(String(l["phone_number_id"]), pin, token);
      } catch (erro) {
        const motivo = motivoDoRegisto(erro);
        if (motivo === "limite_da_meta") await o.sql.query(SQL_REGISTO_BLOQUEADO, [...estaLigacao, agora()]);
        return falhou(motivo);
      }
      await o.sql.query(SQL_REGISTADO, [...estaLigacao, agora()]);
      o.log?.info({ outcome: "numero_registado", tenant_id: tenantId });
      return null;
    }),
  );
  const desfechos = feitos.map((f) => {
    if (f.status === "rejected") throw f.reason;
    return f.value;
  });
  const motivos = desfechos.filter((d) => d !== null);
  return { registados: desfechos.length - motivos.length, motivos };
}
