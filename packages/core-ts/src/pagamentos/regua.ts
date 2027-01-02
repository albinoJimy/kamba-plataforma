/**
 * A régua da mensalidade: o pedido, D+3 lembrete, D+7 aviso, D+10 o assistente pára, e a retoma (KAM-058, refeita
 * pelo KAM-534; `docs/tecnica/04` §11.2).
 *
 * ## O que ela faz, e o que não faz
 *
 *     pára o assistente          `subscriptions.assistente_parado_em`. A loja fica como estava: o dono responde à mão, as
 *                                encomendas pagas acabam, e o cliente não lê nada (fundador, 2026-12-27)
 *     não suspende               `tenants.estado` é do Trust & Safety e da Meta. Pagar não levanta uma sanção, porque a
 *                                régua nunca lhe toca
 *     não cobra nem abre meses   isso é do `billing.ts`, com o `kamba_pay`
 *
 * ## Um passo de cada vez, e só depois de o anterior ter chegado
 *
 * Cada passo conta os dias desde que o **anterior foi entregue**, e não desde o início do mês. É daí que sai tudo:
 * um processo que esteve três dias parado não manda dois avisos seguidos; um SMS que não saiu trava os seguintes, e o
 * assistente não pára sem os dois avisos; e a data que cada aviso promete nunca chega mais cedo.
 *
 * Um passo grava-se **antes** de se mandar o SMS, com o canal `ops`: até chegar, é uma tarefa para uma pessoa, à vista
 * na consola. Quando chega, passa a `dono`.
 *
 * ## Quem corre isto
 *
 * O `onboarding-lote`, como `kamba_batch`, que lê todas as lojas. O SMS sai pelo `Carteiro`, com o `kamba_app`.
 */

import type { ClienteSql } from "../eventos/publicador.ts";
import { emSilencio } from "../avisos/silencio.ts";
import { type DataCivil, SQL_BILLING_CONTEXTO, dataEmLuanda, registarTarefa } from "./billing.ts";
import { DIREITOS_DO_PLANO } from "../provisioning/planos.ts";
import type { Minor, Uuid } from "./tipos.ts";

/** Os passos, pela ordem. Os nomes não levam o dia: o dia é configuração. */
export const PASSOS_DA_REGUA = ["pedido", "lembrete", "aviso", "paragem"] as const;
export type PassoDaRegua = (typeof PASSOS_DA_REGUA)[number];

/** Os dias de teste grátis (fundador, 2026-12-27), a contar do dia em que a loja fica activa. */
export const DIAS_DE_TESTE = 30;
/** O plano da base no `price_book`, e o que a loja que paga passa a ter (KAM-439). */
export const PLANO_DA_BASE = "vendedor";

/** Uma versão da régua: o dia de cada passo, a contar do pedido. */
export type VersaoDaRegua = { readonly versao: string; readonly dias: Readonly<Record<PassoDaRegua, number>> };

/**
 * Dez dias até parar (fundador, 2026-12-27). Os outros dois são *proposta*. O aviso prévio que a lei pede para parar um
 * serviço pago está *(a confirmar por parecer)*, KAM-104. Mudar um valor pede uma versão nova: fica escrita em cada passo.
 */
export const REGUA: VersaoDaRegua = { versao: "2026-12-30.1", dias: { pedido: 0, lembrete: 3, aviso: 7, paragem: 10 } };

/**
 * Um aviso promete um dia. Passado esse dia e mais este tempo sem o assistente parar (a loja esteve suspensa, a paragem
 * esteve desligada, ou o `pay` esteve em baixo), o aviso já não vale, e sai outro com a data nova. *Proposta*.
 */
export const FOLGA_DO_AVISO_DIAS = 1;
/** O primeiro mês diz-se ao dono com esta antecedência (*proposta*). */
export const DIAS_ANTES_DO_PRIMEIRO_MES = 7;
/** Acima disto, uma paragem espera: ninguém está a dar por pago o que as pessoas aprovam. *Proposta*. */
export const PAY_PARADO_MIN = 10;
/** O alerta «muitas paragens num dia» do KAM-058. *Proposta*. */
export const LIMIAR_DE_PARAGENS_POR_DIA = 5;

const MS_POR_DIA = 86_400_000;

export function somarDias(data: DataCivil, dias: number): DataCivil {
  return new Date(Date.parse(`${data}T00:00:00Z`) + dias * MS_POR_DIA).toISOString().slice(0, 10);
}

/** O passo que se segue a `ultimo`, e o primeiro dia em que pode sair. `null` a seguir à paragem. */
export function passoSeguinte(
  ultimo: { readonly passo: PassoDaRegua; readonly entregue: DataCivil } | null,
  hoje: DataCivil,
  regua: VersaoDaRegua = REGUA,
): { readonly passo: PassoDaRegua; readonly desde: DataCivil } | null {
  if (ultimo === null) return { passo: "pedido", desde: hoje };
  const passo = PASSOS_DA_REGUA[PASSOS_DA_REGUA.indexOf(ultimo.passo) + 1];
  if (passo === undefined) return null;
  return { passo, desde: somarDias(ultimo.entregue, regua.dias[passo] - regua.dias[ultimo.passo]) };
}

/** O primeiro dia em que o assistente pode parar, com este aviso a chegar hoje: é a data que o SMS promete. */
export function diaDaParagem(passo: PassoDaRegua, hoje: DataCivil, regua: VersaoDaRegua = REGUA): DataCivil {
  return somarDias(hoje, regua.dias.paragem - regua.dias[passo]);
}

/** O último dia para pagar sem o assistente parar: a véspera da paragem. É o que o pedido, o lembrete e a página dizem. */
export function ultimoDiaParaPagar(passo: PassoDaRegua, hoje: DataCivil, regua: VersaoDaRegua = REGUA): DataCivil {
  return somarDias(diaDaParagem(passo, hoje, regua), -1);
}

// --------------------------------------------------------------------------
// O carteiro
// --------------------------------------------------------------------------

/** Os SMS da mensalidade. Os textos estão em `../sms/modelos.ts`, e só lá. */
export type AvisoDaMensalidade =
  | "mensalidade_pedido"
  | "mensalidade_lembrete"
  | "mensalidade_aviso"
  | "mensalidade_aviso_sem_telemovel"
  | "mensalidade_paragem"
  | "mensalidade_valor";

/**
 * Leva um aviso ao dono, uma vez por episódio. Devolve quando chegou, ou `null` se (ainda) não: sem número confirmado,
 * recusado, ou sem se saber o fim. Repetir o mesmo episódio é seguro.
 */
export interface Carteiro {
  mandar(pedido: {
    readonly tenantId: Uuid;
    readonly episodio: string;
    readonly aviso: AvisoDaMensalidade;
    readonly valorMinor: Minor;
    readonly data?: DataCivil;
    readonly agora: Date;
  }): Promise<Date | null>;
}

// --------------------------------------------------------------------------
// O SQL. Corre como `kamba_batch`.
// --------------------------------------------------------------------------

/**
 * A assinatura de cada loja que já está activa. `$1` hoje, `$2` os dias de teste, `$3` o plano. O teste conta da primeira
 * vez que a loja ficou activa; sem esse registo, de hoje. O dia do mês é o do fim do teste, ou 28. Uma loja que já passou
 * do teste começa a pagar no mês seguinte: não se cobra o que decorreu antes de haver assinatura.
 */
export const SQL_REGUA_CRIAR_SUBSCRICOES = `
  INSERT INTO platform.subscriptions (tenant_id, plano, periodo_dia, teste_ate, cobrar_desde)
  SELECT t.id, $3, least(extract(day FROM f.fim)::int, 28), f.fim, greatest(f.fim, $1::date)
    FROM platform.tenants t
   CROSS JOIN LATERAL (
         SELECT coalesce((SELECT (min(l.em) AT TIME ZONE 'Africa/Luanda')::date FROM platform.tenant_state_log l
                           WHERE l.tenant_id = t.id AND l.para = 'ativo'), $1::date) + $2::int AS fim) f
   WHERE t.estado IN ('ativo', 'restrito')
     AND NOT EXISTS (SELECT 1 FROM platform.subscriptions s WHERE s.tenant_id = t.id)
  ON CONFLICT ON CONSTRAINT subscriptions_tenant_uq DO NOTHING
  RETURNING tenant_id
`;

/**
 * Quem tem assinatura tem os limites do que paga (KAM-439), também nos dias de teste: sem isto pagava a base e ficava com os
 * tectos do plano gratuito. Só sai do `free`, e só mexe no módulo `vendedor`, com as chaves que o plano não traz guardadas.
 * O tecto de confiança não muda. `$1` o plano, `$2` os limites, `$3` o actor.
 */
export const SQL_REGUA_DAR_O_PLANO = `
  WITH l AS (
    UPDATE platform.tenants t SET plano = $1::text
      FROM platform.subscriptions s
     WHERE s.tenant_id = t.id AND s.plano = $1::text AND s.estado <> 'cancelada'
       AND t.plano = 'free' AND t.estado IN ('ativo', 'restrito')
       AND EXISTS (SELECT 1 FROM platform.entitlements e WHERE e.tenant_id = t.id AND e.modulo = 'vendedor' AND e.ativo)
    RETURNING t.id
  ), e AS (
    UPDATE platform.entitlements e SET limites = e.limites || $2::jsonb
      FROM l WHERE e.tenant_id = l.id AND e.modulo = 'vendedor'
    RETURNING e.tenant_id
  )
  SELECT e.tenant_id, platform.audit_append(e.tenant_id, 'system', $3, 'price.update', 'tenants', e.tenant_id::text, NULL,
                                            sha256(convert_to('free' || chr(31) || $1::text || chr(31) || 'mensalidade', 'UTF8')))
    FROM e
`;

/**
 * O que a loja é manda no que a assinatura faz. Suspensa pelo Trust & Safety, não se cobra nem se avisa; quando volta,
 * o mês seguinte é o primeiro que paga. Encerrada, acaba. `$1` é hoje.
 */
export const SQL_REGUA_SEGUIR_A_LOJA = `
  UPDATE platform.subscriptions s
     SET estado = e.novo,
         cobrar_desde = CASE WHEN e.novo = 'ativa' THEN greatest(s.cobrar_desde, $1::date) ELSE s.cobrar_desde END
    FROM platform.tenants t
   CROSS JOIN LATERAL (SELECT CASE t.estado WHEN 'suspenso' THEN 'suspensa' WHEN 'encerrado' THEN 'cancelada' ELSE 'ativa' END AS novo) e
   WHERE t.id = s.tenant_id AND s.estado <> 'cancelada'
     AND ((e.novo <> 'ativa' AND s.estado <> e.novo) OR (e.novo = 'ativa' AND s.estado = 'suspensa'))
  RETURNING s.tenant_id
`;

/**
 * Os módulos pagos que acabaram desligam-se no primeiro dia em que já não se pagam. `$1` é hoje. Só na semana a seguir:
 * depois disso, um módulo ligado foi alguém que o ligou, ou o plano novo que o traz.
 */
export const SQL_REGUA_DESLIGAR_MODULOS = `
  UPDATE platform.entitlements e SET ativo = false
   WHERE e.ativo
     AND EXISTS (SELECT 1 FROM platform.subscription_items i
                  WHERE i.tenant_id = e.tenant_id AND i.modulo = e.modulo AND i.valido_ate <= $1::date
                    AND i.valido_ate > $1::date - 7)
     AND NOT EXISTS (SELECT 1 FROM platform.subscription_items i
                      WHERE i.tenant_id = e.tenant_id AND i.modulo = e.modulo
                        AND (i.valido_ate IS NULL OR i.valido_ate > $1::date))
  RETURNING e.tenant_id
`;

/**
 * O assistente volta quando o mês por que parou deixa de estar em dívida. O mês seguinte a pagar começa hoje ou depois:
 * os dias parados não se cobram. Cada retoma deixa linha no `audit_log`. `$1` é hoje, `$2` o actor.
 */
export const SQL_REGUA_RETOMAR = `
  WITH r AS (
    UPDATE platform.subscriptions s
       SET assistente_parado_em = NULL, cobrar_desde = greatest(s.cobrar_desde, $1::date)
     WHERE s.assistente_parado_em IS NOT NULL
       AND NOT EXISTS (SELECT 1 FROM platform.billing_cycles c
                         JOIN platform.billing_dunning_steps d ON d.billing_cycle_id = c.id AND d.passo = 'paragem'
                        WHERE c.subscription_id = s.id AND c.estado IN ('cobranca_emitida', 'em_atraso'))
    RETURNING s.id, s.tenant_id
  )
  SELECT r.tenant_id, platform.audit_append(r.tenant_id, 'system', $2, 'batch.run', 'subscription', r.id::text, NULL,
                                            sha256(convert_to('assistente retomado', 'UTF8')))
    FROM r
`;

/** Quem já não deve nada de que tenha sido lembrado volta a `ativa`. */
export const SQL_REGUA_EM_DIA = `
  UPDATE platform.subscriptions s SET estado = 'ativa'
   WHERE s.estado = 'em_atraso'
     AND NOT EXISTS (SELECT 1 FROM platform.billing_cycles c
                       JOIN platform.billing_dunning_steps d ON d.billing_cycle_id = c.id AND d.passo <> 'pedido'
                      WHERE c.subscription_id = s.id AND c.estado IN ('cobranca_emitida', 'em_atraso'))
  RETURNING s.tenant_id
`;

/** Alguém da KAMBÁ já viu o dinheiro deste mês? */
export const HA_APROVACAO = `EXISTS (SELECT 1 FROM platform.billing_ops_approvals a
                   JOIN platform.payment_charges p ON p.id = a.charge_id AND p.tenant_id = a.tenant_id
                  WHERE p.billing_cycle_id = c.id)`;

/**
 * O dono disse que já transferiu este mês, e ninguém da KAMBÁ respondeu (KAM-605)? Enquanto assim for não se avisa nem se pára. O
 * tecto está na `mensalidade_declarar`: uma por mês, e nenhuma segura a loja que já teve duas por encontrar em 180 dias.
 */
export const HA_DECLARACAO = `EXISTS (SELECT 1 FROM platform.billing_payment_claims k
                  WHERE k.billing_cycle_id = c.id AND k.tenant_id = c.tenant_id AND k.segura AND k.recusado_at IS NULL)`;

/**
 * O mês em dívida **mais antigo** de cada loja, com o último passo dele. Um de cada vez: com dois meses por pagar, o dono
 * não recebe dois avisos no mesmo dia. Um mês por que já se parou uma vez, e que alguém soltou, não volta a parar.
 */
export const SQL_REGUA_EM_DIVIDA = `
  SELECT DISTINCT ON (c.tenant_id) c.id, c.tenant_id, c.subscription_id, c.valor_minor::text AS valor_minor,
         d.id AS passo_id, d.passo, (d.executado_at AT TIME ZONE 'Africa/Luanda')::date::text AS dado, (d.entregue_at AT TIME ZONE 'Africa/Luanda')::date::text AS entregue,
         ${HA_APROVACAO} AS a_aprovar, ${HA_DECLARACAO} AS declarada,
         EXISTS (SELECT 1 FROM platform.billing_payment_claims k
                  WHERE k.billing_cycle_id = c.id AND k.tenant_id = c.tenant_id AND k.recusado_at > d.entregue_at) AS por_repetir,
         EXISTS (SELECT 1 FROM platform.tenant_channels k
                  WHERE k.tenant_id = c.tenant_id AND k.channel_mode = 'cloud_only'
                    AND k.estado IN ('ativo', 'restrito')) AS sem_telemovel
    FROM platform.billing_cycles c
    JOIN platform.subscriptions s ON s.id = c.subscription_id AND s.tenant_id = c.tenant_id
    LEFT JOIN LATERAL (SELECT x.id, x.passo, x.executado_at, x.entregue_at FROM platform.billing_dunning_steps x
                        WHERE x.billing_cycle_id = c.id AND x.tenant_id = c.tenant_id
                        ORDER BY array_position($1::text[], x.passo) DESC LIMIT 1) d ON true
   WHERE c.estado IN ('cobranca_emitida', 'em_atraso') AND s.estado IN ('ativa', 'em_atraso')
     AND CASE WHEN s.assistente_parado_em IS NULL THEN d.passo IS DISTINCT FROM 'paragem'
              ELSE d.passo = 'paragem' AND d.entregue_at IS NULL END
   ORDER BY c.tenant_id, lower(c.periodo)
`;

/** O passo, com o canal `ops` até o SMS chegar. Volta a ver se o dono disse que transferiu entretanto, e a paragem também se alguém aprovou. O `UNIQUE (billing_cycle_id, passo)` deixa um processo escrevê-lo, e não dois. */
export const SQL_REGUA_GRAVAR_PASSO = `
  INSERT INTO platform.billing_dunning_steps (tenant_id, billing_cycle_id, passo, executado_at, resultado, canal, config_versao)
  SELECT $1, $2, $3, $4, $5, 'ops', $6
    FROM platform.billing_cycles c
   WHERE c.id = $2 AND c.tenant_id = $1 AND c.estado IN ('cobranca_emitida', 'em_atraso')
     AND NOT ${HA_DECLARACAO} AND ($3 <> 'paragem' OR NOT ${HA_APROVACAO})
  ON CONFLICT ON CONSTRAINT billing_dunning_steps_passo_uq DO NOTHING
  RETURNING id
`;

/** A tranca que a `mensalidade_declarar` também toma: sem ela, uma declaração a meio deste passo não se via. */
export const SQL_REGUA_TRANCAR = "SELECT pg_advisory_xact_lock(hashtextextended('mensalidade:' || $1::text, 0))";

/** O aviso prometeu um dia que passou: volta a estar por entregar, e sai com a data nova. `$3` é agora. */
export const SQL_REGUA_AVISAR_DE_NOVO = `
  UPDATE platform.billing_dunning_steps x
     SET executado_at = $3, canal = 'ops', entregue_at = NULL, entregue_por = NULL
    FROM platform.billing_cycles c
   WHERE x.id = $1 AND x.tenant_id = $2 AND x.passo = 'aviso' AND x.entregue_at IS NOT NULL
     AND c.id = x.billing_cycle_id AND c.tenant_id = x.tenant_id AND NOT ${HA_DECLARACAO}
  RETURNING x.id
`;

/** O SMS chegou. Um passo que uma pessoa já deu como dito fica como ela o deixou. */
export const SQL_REGUA_ENTREGUE = `
  UPDATE platform.billing_dunning_steps SET canal = 'dono', entregue_at = $3
   WHERE id = $1 AND tenant_id = $2 AND entregue_at IS NULL
`;

export const SQL_REGUA_EM_ATRASO = `
  UPDATE platform.subscriptions SET estado = 'em_atraso' WHERE id = $1 AND tenant_id = $2 AND estado = 'ativa'
`;

export const SQL_REGUA_PARAR = `
  UPDATE platform.subscriptions SET assistente_parado_em = $3
   WHERE id = $1 AND tenant_id = $2 AND assistente_parado_em IS NULL
  RETURNING id
`;

export const ACTOR_NO_AUDIT_LOG = "kamba_batch:regua_de_cobranca";

export const SQL_REGUA_AUDITAR = `
  SELECT platform.audit_append($1::uuid, 'system', $2, 'batch.run', 'subscription', $3::text, NULL,
                               sha256(convert_to($4, 'UTF8')))
`;

/** Quem dá por pago o que as pessoas aprovam correu bem há pouco? `$1` é agora, `$2` o limite em minutos. */
export const SQL_REGUA_PAY_VIVO = `
  SELECT ultima_ok_at > $1::timestamptz - make_interval(mins => $2::int) AS vivo
    FROM platform.billing_checks WHERE tarefa = 'aprovacoes'
`;

/**
 * As lojas a quem falta dizer quanto pagam no mês seguinte: o total mudou desde o último mês ou desde o último aviso, ou
 * está a chegar o primeiro mês depois do teste. As `decisoes` distinguem um acordo que se tirou e se voltou a pôr. `$1` é hoje, `$2` a antecedência do primeiro.
 */
export const SQL_REGUA_VALORES_NOVOS = `
  SELECT s.tenant_id, n.inicio::text AS inicio, v.total::text AS total,
         (SELECT count(*) + count(i.acabado_at) FROM platform.subscription_items i WHERE i.tenant_id = s.tenant_id)::text AS decisoes
    FROM platform.subscriptions s
   CROSS JOIN LATERAL (SELECT platform.mensalidade_proximo_inicio(s.tenant_id, $1::date) AS inicio) n
   CROSS JOIN LATERAL (SELECT sum(m.valor_minor)::bigint AS total FROM platform.mensalidade_parcelas(s.tenant_id, n.inicio) m
                       HAVING bool_or(m.tipo = 'base')) v
    LEFT JOIN LATERAL (SELECT c.valor_minor FROM platform.billing_cycles c
                        WHERE c.tenant_id = s.tenant_id ORDER BY lower(c.periodo) DESC LIMIT 1) u ON true
   WHERE s.estado IN ('ativa', 'em_atraso') AND s.cobrar_desde IS NOT NULL AND s.assistente_parado_em IS NULL
     AND (s.avisado_valor_minor, s.avisado_desde) IS DISTINCT FROM (v.total, n.inicio)
     AND CASE WHEN u.valor_minor IS NULL THEN n.inicio - $1::date <= $2::int
              ELSE v.total <> u.valor_minor OR s.avisado_desde = n.inicio END
   ORDER BY s.tenant_id
`;

export const SQL_REGUA_VALOR_AVISADO = `
  UPDATE platform.subscriptions SET avisado_valor_minor = $2, avisado_desde = $3 WHERE tenant_id = $1
`;

// --------------------------------------------------------------------------
// As métricas
// --------------------------------------------------------------------------

export const METRICA_PASSOS = "dunning_step_total";
export const METRICA_PARAGENS_ADIADAS = "mensalidade_paragens_adiadas";

/** Os passos dados, por passo, e as paragens que esperam por nós na última volta. Sem a loja (`OBS-I`). */
export class MetricasDaRegua {
  readonly #passos = new Map<PassoDaRegua, number>(PASSOS_DA_REGUA.map((p) => [p, 0]));
  #adiadas = 0;

  passo(p: PassoDaRegua): void {
    this.#passos.set(p, (this.#passos.get(p) ?? 0) + 1);
  }

  adiadas(n: number): void {
    this.#adiadas = n;
  }

  exposicao(): string {
    return [
      `# HELP ${METRICA_PASSOS} Passos da regua da mensalidade dados, por passo.`,
      `# TYPE ${METRICA_PASSOS} counter`,
      ...PASSOS_DA_REGUA.map((p) => `${METRICA_PASSOS}{passo="${p}"} ${this.#passos.get(p) ?? 0}`),
      `# HELP ${METRICA_PARAGENS_ADIADAS} Lojas cujo assistente devia parar e espera: ha uma aprovacao a meio, ou o pay esta parado.`,
      `# TYPE ${METRICA_PARAGENS_ADIADAS} gauge`,
      `${METRICA_PARAGENS_ADIADAS} ${this.#adiadas}`,
      "",
    ].join("\n");
  }
}

// --------------------------------------------------------------------------
// O motor
// --------------------------------------------------------------------------

export type OpcoesDaRegua = {
  /** O relógio, por argumento: o motor não chama `Date.now()`. */
  readonly agora: Date;
  /** Sem ele, cada aviso fica como tarefa para uma pessoa. */
  readonly carteiro: Carteiro | null;
  /** A paragem tem a sua flag, separada da que cobra. */
  readonly paragem: boolean;
  readonly metricas?: MetricasDaRegua;
};

export type RelatorioDaRegua = {
  readonly criadas: number;
  readonly retomados: readonly Uuid[];
  readonly passos: readonly { readonly tenantId: Uuid; readonly billingCycleId: Uuid; readonly passo: PassoDaRegua }[];
  readonly entregues: number;
  /** As paragens que esperam por nós. */
  readonly adiadas: readonly Uuid[];
  readonly falhas: readonly { readonly tenantId: Uuid | null; readonly erro: string }[];
};

type EmDivida = {
  readonly id: Uuid;
  readonly tenantId: Uuid;
  readonly subscricao: Uuid;
  readonly valorMinor: Minor;
  readonly semTelemovel: boolean;
};

const texto = (v: unknown): string => String(v);
const mensagem = (e: unknown): string => (e instanceof Error ? e.message : String(e));

/** Grava o passo com o efeito dele, tudo ou nada. `null` se outro processo o gravou ou o mês entretanto se pagou. */
async function darPasso(bd: ClienteSql, m: EmDivida, passo: PassoDaRegua, agora: Date): Promise<Uuid | null> {
  await bd.query("BEGIN");
  try {
    await bd.query(SQL_BILLING_CONTEXTO, [m.tenantId]);
    await bd.query(SQL_REGUA_TRANCAR, [m.id]);
    const resultado = passo === "paragem" ? "parado" : "notificado";
    const { rows } = await bd.query(SQL_REGUA_GRAVAR_PASSO, [m.tenantId, m.id, passo, agora.toISOString(), resultado, REGUA.versao]);
    const id = rows[0]?.id;
    if (id !== undefined && passo === "paragem") {
      await bd.query(SQL_REGUA_PARAR, [m.subscricao, m.tenantId, agora.toISOString()]);
      await bd.query(SQL_REGUA_AUDITAR, [m.tenantId, ACTOR_NO_AUDIT_LOG, m.subscricao, `assistente parado:${m.id}`]);
    } else if (id !== undefined && passo !== "pedido") {
      await bd.query(SQL_REGUA_EM_ATRASO, [m.subscricao, m.tenantId]);
    }
    await bd.query("COMMIT");
    return id === undefined ? null : texto(id);
  } catch (erro) {
    await bd.query("ROLLBACK");
    throw erro;
  }
}

/** O SMS de um passo já gravado. Repete-se em cada volta até chegar, ou até uma pessoa dizer que avisou. */
async function entregar(
  bd: ClienteSql, carteiro: Carteiro | null, m: EmDivida, passo: PassoDaRegua, passoId: Uuid, dado: DataCivil, agora: Date,
): Promise<boolean> {
  const quando = await carteiro?.mandar({
    tenantId: m.tenantId,
    episodio: `${m.id}:${passo}:${dado}`,
    aviso: passo === "aviso" && m.semTelemovel ? "mensalidade_aviso_sem_telemovel" : `mensalidade_${passo}`,
    valorMinor: m.valorMinor,
    ...(passo === "paragem" ? {} : { data: (passo === "aviso" ? diaDaParagem : ultimoDiaParaPagar)(passo, dataEmLuanda(agora)) }),
    agora,
  });
  if (quando === null || quando === undefined) return false;
  await bd.query(SQL_REGUA_ENTREGUE, [passoId, m.tenantId, quando.toISOString()]);
  return true;
}

/**
 * Uma volta. Corre a cada poucos segundos (`INTERVALO_DA_REGUA_MS`), por causa da retoma: o assistente volta em 60 s
 * depois da segunda aprovação. Nas horas de silêncio só se acerta e se retoma: nenhum aviso sai, e nenhum assistente pára.
 */
export async function correrRegua(bd: ClienteSql, o: OpcoesDaRegua): Promise<RelatorioDaRegua> {
  const { agora } = o;
  const hoje = dataEmLuanda(agora);
  const passos: { tenantId: Uuid; billingCycleId: Uuid; passo: PassoDaRegua }[] = [];
  const adiadas: Uuid[] = [];
  const falhas: { tenantId: Uuid | null; erro: string }[] = [];
  let entregues = 0;

  const criadas = (await bd.query(SQL_REGUA_CRIAR_SUBSCRICOES, [hoje, DIAS_DE_TESTE, PLANO_DA_BASE])).rows.length;
  await bd.query(SQL_REGUA_SEGUIR_A_LOJA, [hoje]);
  await bd.query(SQL_REGUA_DAR_O_PLANO, [PLANO_DA_BASE, JSON.stringify(DIREITOS_DO_PLANO[PLANO_DA_BASE]?.["vendedor"]), ACTOR_NO_AUDIT_LOG]);
  await bd.query(SQL_REGUA_DESLIGAR_MODULOS, [hoje]);
  const retomados: Uuid[] = [];
  const retomar = async (): Promise<void> => {
    const { rows } = await bd.query(SQL_REGUA_RETOMAR, [hoje, ACTOR_NO_AUDIT_LOG]);
    retomados.push(...rows.map((r) => texto(r.tenant_id)));
  };
  await retomar();
  await bd.query(SQL_REGUA_EM_DIA);

  if (!emSilencio(agora)) {
    const payVivo = (await bd.query(SQL_REGUA_PAY_VIVO, [agora.toISOString(), PAY_PARADO_MIN])).rows[0]?.vivo === true;
    for (const linha of (await bd.query(SQL_REGUA_EM_DIVIDA, [[...PASSOS_DA_REGUA]])).rows) {
      const m: EmDivida = {
        id: texto(linha.id),
        tenantId: texto(linha.tenant_id),
        subscricao: texto(linha.subscription_id),
        valorMinor: BigInt(texto(linha.valor_minor)),
        semTelemovel: linha.sem_telemovel === true,
      };
      // KAM-605: o dono diz que já transferiu, e quem deve a resposta somos nós.
      if (linha.declarada === true) continue;
      try {
        let passo = linha.passo === null ? null : (texto(linha.passo) as PassoDaRegua);
        let passoId = passo === null ? null : texto(linha.passo_id);
        let dado = linha.dado === null ? hoje : texto(linha.dado);
        if (passo === null || linha.entregue !== null) {
          const seguinte = passoSeguinte(passo === null ? null : { passo, entregue: texto(linha.entregue) }, hoje);
          if (seguinte === null || seguinte.desde > hoje) continue;
          // Sem a flag da paragem, nenhum aviso a promete.
          if (!o.paragem && seguinte.passo !== "pedido" && seguinte.passo !== "lembrete") continue;
          // Também depois de não se encontrar a transferência: o dono lê o aviso outra vez, com dias para pagar.
          const fora =
            seguinte.passo === "paragem" && (linha.por_repetir === true || hoje > somarDias(seguinte.desde, FOLGA_DO_AVISO_DIAS));
          if (seguinte.passo === "paragem") {
            if (!payVivo || linha.a_aprovar === true) {
              adiadas.push(m.id);
              continue;
            }
          }
          dado = hoje;
          if (fora) {
            if ((await bd.query(SQL_REGUA_AVISAR_DE_NOVO, [passoId, m.tenantId, agora.toISOString()])).rows.length === 0) continue;
          } else {
            passo = seguinte.passo;
            passoId = await darPasso(bd, m, passo, agora);
            if (passoId === null) continue;
            passos.push({ tenantId: m.tenantId, billingCycleId: m.id, passo });
            o.metricas?.passo(passo);
          }
        }
        if (passo !== null && passoId !== null && (await entregar(bd, o.carteiro, m, passo, passoId, dado, agora))) {
          entregues += 1;
          // Os SMS vão um a um. Quem pagou não espera por eles.
          await retomar();
        }
      } catch (erro) {
        falhas.push({ tenantId: m.tenantId, erro: mensagem(erro) });
      }
    }
    for (const linha of o.carteiro === null ? [] : (await bd.query(SQL_REGUA_VALORES_NOVOS, [hoje, DIAS_ANTES_DO_PRIMEIRO_MES])).rows) {
      const tenantId = texto(linha.tenant_id);
      const inicio = texto(linha.inicio);
      const total = texto(linha.total);
      try {
        const quando = await o.carteiro?.mandar({
          tenantId, episodio: `valor:${inicio}:${total}:${texto(linha.decisoes)}`, aviso: "mensalidade_valor", valorMinor: BigInt(total), data: inicio, agora,
        });
        if (quando === null || quando === undefined) continue;
        await bd.query(SQL_REGUA_VALOR_AVISADO, [tenantId, total, inicio]);
        entregues += 1;
      } catch (erro) {
        falhas.push({ tenantId, erro: mensagem(erro) });
      }
    }
    o.metricas?.adiadas(adiadas.length);
  }
  await registarTarefa(bd, "regua", agora, falhas.length === 0);
  return { criadas, retomados, passos, entregues, adiadas, falhas };
}
