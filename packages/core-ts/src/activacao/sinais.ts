/**
 * Os gates `dpa` e `consentimento`, e o canal que a activação liga (KAM-547).
 *
 * ```text
 * dpa             a loja aceitou os contratos em vigor: a `platform.contrato_em_falta`, que é a pergunta que o
 *                 *trigger* do `tenants` faz ao activar
 * consentimento   há um texto do aviso em vigor para a finalidade `transacao` (*proposta*): sem ele o `ConsentGate`
 *                 não deixa o assistente responder a ninguém (KAM-022)
 * ```
 *
 * **Escrevem-se só aqui**, na volta do lote e nos dois sentidos: quem recolhe o aceite (KAM-444) só grava o aceite.
 * A volta só corre lojas por activar, e por isso uma versão nova dos contratos não pára quem já vende.
 *
 * **Fora de `dev` e de `staging`, um texto de ensaio é como se não existisse**: versão `0.x`, ou com a marca do
 * parecer que falta. É a regra do `Documento.ensaio` do KAM-444.
 */

import { TESTE_DO_NUMERO_DE_AGORA } from "./sql.ts";
import type { ClienteSql } from "../screening/sql.ts";
import type { GateDoKam094 } from "./contrato.ts";
import { ambienteQueAvisa } from "./golive.ts";

/** O marcador do texto jurídico que ainda não existe (KAM-104). */
const MARCA_DE_ENSAIO = "a confirmar por parecer";

export interface SinalDeGate {
  readonly gate: Extract<GateDoKam094, "dpa" | "consentimento">;
  readonly ok: boolean;
  readonly evidencia: string;
}

/** Os dois gates de uma loja, com o valor de agora. */
export interface SinaisDosGates {
  avaliar(tenantId: string): Promise<readonly SinalDeGate[]>;
}

/** `$1` a loja, `$2` a marca de ensaio. Uma linha. Corre como `kamba_batch`. */
export const SQL_SINAIS_DOS_GATES = `
WITH contratos AS (
  SELECT DISTINCT ON (d.tipo) d.versao, d.conteudo FROM platform.contract_document d
   WHERE d.vigente_desde <= now() ORDER BY d.tipo, d.vigente_desde DESC
), aviso AS (
  SELECT c.version, c.texto FROM platform.consent_texts c
   WHERE c.purpose = 'transacao' AND c.vigente_desde <= now() ORDER BY c.vigente_desde DESC LIMIT 1
), marca AS (SELECT '%' || $2::text || '%' AS m)
SELECT platform.contrato_em_falta($1::uuid, true) AS em_falta,
       EXISTS (SELECT 1 FROM contratos, marca WHERE versao LIKE '0.%' OR conteudo ILIKE m) AS contratos_de_ensaio,
       EXISTS (SELECT 1 FROM aviso) AS ha_aviso,
       EXISTS (SELECT 1 FROM aviso, marca WHERE version LIKE '0.%' OR texto ILIKE m) AS aviso_de_ensaio`;

export class SinaisSql implements SinaisDosGates {
  readonly #cliente: ClienteSql;
  readonly #aceitaEnsaio: boolean;

  constructor(cliente: ClienteSql, ambiente: string) {
    this.#cliente = cliente;
    this.#aceitaEnsaio = ambienteQueAvisa(ambiente);
  }

  async avaliar(tenantId: string): Promise<readonly SinalDeGate[]> {
    const { rows } = await this.#cliente.query<{
      em_falta: readonly string[];
      contratos_de_ensaio: boolean;
      ha_aviso: boolean;
      aviso_de_ensaio: boolean;
    }>(SQL_SINAIS_DOS_GATES, [tenantId, MARCA_DE_ENSAIO]);
    const l = rows[0];
    if (l === undefined) throw new Error("os sinais dos gates nao responderam");
    const contratos =
      l.em_falta.length > 0
        ? `contratos:falta:${l.em_falta.join(".")}`
        : l.contratos_de_ensaio && !this.#aceitaEnsaio
          ? "contratos:de_ensaio"
          : "contratos:aceites";
    const aviso = !l.ha_aviso ? "aviso:em_falta" : l.aviso_de_ensaio && !this.#aceitaEnsaio ? "aviso:de_ensaio" : "aviso:em_vigor";
    return [
      { gate: "dpa", ok: contratos === "contratos:aceites", evidencia: contratos },
      { gate: "consentimento", ok: aviso === "aviso:em_vigor", evidencia: aviso },
    ];
  }
}

/** Liga os canais de uma loja que acabou de se activar. */
export interface CanaisDaLoja {
  ligar(tenantId: string): Promise<void>;
}

/**
 * Um canal com restrição fica `restrito`, como no `SQL_RELIGAR_CANAL`, e um com a qualidade a vermelho também: a Meta
 * disse-o com o canal por ligar, e o `SQL_RESTRINGIR` só actua num `ativo`. Um desligado não se liga aqui.
 */
const LIGAR = `
       estado = CASE WHEN c.motivo_restricao IS NULL AND c.quality_rating IS DISTINCT FROM 'red' THEN 'ativo' ELSE 'restrito' END,
       motivo_restricao = coalesce(c.motivo_restricao, CASE WHEN c.quality_rating = 'red' THEN 'quality' END)`;

/** Corre na transacção da activação: a loja activa e o canal ligado são um facto. */
export const SQL_LIGAR_CANAIS = `
UPDATE platform.tenant_channels c SET ${LIGAR}
 WHERE c.tenant_id = $1 AND c.estado = 'pendente'`;

/**
 * Os canais `pendente` de lojas que já vendem: as activadas antes do KAM-547, um número novo de uma loja activa e um
 * que a Meta desligou antes da activação e repôs depois. Não toca num número que a KAMBÁ ainda não confirmou (KAM-541), nem
 * enquanto o dono recomeça a ligação e o guia não tem número.
 */
export const SQL_LIGAR_CANAIS_ESQUECIDOS = `
UPDATE platform.tenant_channels c SET ${LIGAR}
  FROM platform.tenants t
 WHERE t.id = c.tenant_id AND t.estado IN ('ativo', 'restrito') AND c.estado = 'pendente'
   AND NOT EXISTS (SELECT 1 FROM platform.onboarding_guia g
                    WHERE g.tenant_id = c.tenant_id AND NOT g.numero_confirmado
                      AND coalesce(g.phone_number_id, c.phone_number_id) = c.phone_number_id)
RETURNING c.id::text AS id`;

export class CanaisSql implements CanaisDaLoja {
  readonly #cliente: ClienteSql;

  constructor(cliente: ClienteSql) {
    this.#cliente = cliente;
  }

  async ligar(tenantId: string): Promise<void> {
    await this.#cliente.query(SQL_LIGAR_CANAIS, [tenantId]);
  }
}

/**
 * Há quanto tempo passou o teste da loja que o fez há mais tempo e ainda não se activou; 0 sem nenhuma. O que lhe
 * falta está no registo do lote, em `activacao_sem_go_live`.
 */
export const SQL_ACTIVACAO_PARADA = `
  SELECT coalesce(max(extract(epoch FROM now() - s.fechada_em)), 0)::float8 AS valor
    FROM platform.onboarding_case c
    JOIN LATERAL (SELECT resultado, fechada_em FROM platform.onboarding_smoke s
                   WHERE s.onboarding_id = c.id AND ${TESTE_DO_NUMERO_DE_AGORA} ORDER BY iniciada_em DESC, id DESC LIMIT 1) s ON s.resultado = 'ok'
   WHERE c.fase = 'aguarda_teste'`;
