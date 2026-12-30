/**
 * A loja tem como pagar à Meta? (KAM-544)
 *
 * A activação exige o `meta_pagamento` verde (KAM-093, critério 3), e o detector respondia sempre `desconhecido`: nenhuma
 * loja verdadeira se activava. **A Meta não diz a uma aplicação como a nossa se a conta tem método de pagamento.** O que
 * se apurou a 2026-12-27:
 *
 * ```text
 * primary_funding_id    existe no nó da conta (CONFIRMADO), mas só está documentado para a linha de crédito de um
 *                       parceiro de facturação; a uma aplicação como a nossa responde com o erro 10 (INDÍCIO)
 * health_status         diz se a conta pode enviar, e os erros dela (CONFIRMADO)
 * o erro 141006         nessa resposta quer dizer método de pagamento com problema (CONFIRMADO: a Meta di-lo no texto do erro, lido a 2026-12-30)
 * ```
 *
 * Um erro prova que há um problema; a ausência dele **não** prova que há cartão. Por isso o verde pede dois factos: o
 * dono dizer que juntou o cartão, e a Meta não mostrar um erro de pagamento **depois** disso. Corre na volta do guia do
 * `onboarding-lote`, como `kamba_batch`, com o *token* da própria loja:
 *
 * ```text
 * reclamar   as contas declaradas e por ler, e a hora da tentativa
 * ler        GET /{waba_id}?fields=health_status
 * gate       verde com os dois factos; vermelho em tudo o resto
 * vigiar     uma loja aberta a que apareça o erro fica `restrito` por pagamento, e volta quando ele desaparece. Lê-se
 *            sem ninguém ter declarado nada: aqui só se procura um erro
 * ```
 *
 * **Desligado por omissão** (`KAMBA_CARTAO_DA_META`): sem a variável não se lê conta nenhuma e o gate fica vermelho, como
 * antes. A volta corre na mesma, para desfazer o que ficou de quando esteve ligada: os verdes voltam a vermelho e os
 * canais limitados soltam-se. Se é o dono que confirma, ou uma pessoa da KAMBÁ, é decisão do fundador.
 *
 * Nada disto se provou com a conta de uma loja: espera pela aprovação da aplicação (KAM-102).
 */

import type { ClienteSql } from "../tenant_guard/index.ts";
import { linhas } from "../inscricao/sql.ts";
import { ANFITRIAO_DA_GRAPH, ESPERA_MAXIMA_MS, VERSAO_DA_GRAPH } from "../outbound/cliente.ts";
import { codigoDe } from "./conferencia.ts";

/** A variável que diz quem confirma o cartão. */
export const VARIAVEL_DO_CARTAO = "KAMBA_CARTAO_DA_META";

/**
 * Quem pode confirmar. A coluna já aceita `equipa`; juntá-la aqui pede também o comando com que a pessoa o escreve, e
 * sem ele um valor aceite era uma loja parada sem ninguém saber porquê.
 */
export const QUEM_CONFIRMA = ["dono"] as const;
export type QuemConfirma = (typeof QUEM_CONFIRMA)[number];

/** Quem confirma o cartão, ou `null` se está desligado. Um valor que não se conhece levanta no arranque. */
export function quemConfirmaOCartao(env: Readonly<Record<string, string | undefined>>): QuemConfirma | null {
  const v = (env[VARIAVEL_DO_CARTAO] ?? "").trim();
  if (v === "") return null;
  const quem = QUEM_CONFIRMA.find((q) => q === v);
  if (quem === undefined) throw new TypeError(`${VARIAVEL_DO_CARTAO} so aceita: ${QUEM_CONFIRMA.join(", ")}`);
  return quem;
}

/** Quantas contas uma volta lê, no máximo, ao mesmo tempo. *Proposta*. */
export const CONTAS_POR_VOLTA = 10;
/** Quanto espera uma conta com erro, ou que não se conseguiu ler, até à leitura seguinte. *Proposta*. */
export const MINUTOS_ENTRE_LEITURAS_DO_PAGAMENTO = 10;
/** De quantas em quantas horas se volta a ler uma conta sem erro. *Proposta*. */
export const HORAS_DE_UMA_LEITURA_LIMPA = 24;
/** Quanto vale uma leitura sem erro se a Meta deixar de responder: três leituras falhadas. *Proposta*. */
export const HORAS_QUE_VALE_UMA_LEITURA = 72;

/** Quem confirma (`$1`, nulo com tudo desligado) disse que **esta** conta tem cartão. */
const DECLARADO = "g.pagamento_declarado_por = $1::text AND g.pagamento_waba_id = g.waba_id";
/** O que a Meta mostrou é desta conta, e posterior à declaração, se houve uma. */
const LIDO = "g.pagamento_lido_waba_id = g.waba_id AND g.pagamento_lido_em >= coalesce(g.pagamento_declarado_em, '-infinity')";
const LIMPO = `${LIDO} AND g.pagamento_lido = 'limpo' AND g.pagamento_lido_em > now() - interval '${HORAS_QUE_VALE_UMA_LEITURA} hours'`;

/** Um caso que segue, de uma loja que não encerrou nem está a encerrar. */
const VIVO = `c.fase NOT IN ('rejeitado', 'abandonado', 'cancelado')
   AND NOT EXISTS (SELECT 1 FROM platform.tenants t WHERE t.id = c.tenant_id AND t.estado = 'encerrado')
   AND NOT EXISTS (SELECT 1 FROM platform.offboarding_run r WHERE r.tenant_id = c.tenant_id AND r.estado <> 'cancelada')`;

/**
 * Reclama as contas por ler e escreve a hora **antes** de falar com a Meta, como na conferência do número. O canal tem de
 * ser da loja do guia: a conta vem do navegador do dono, e só a ligação feita pelo `gwy` prova que é dele.
 */
export const SQL_RECLAMAR_PAGAMENTOS = `
UPDATE platform.onboarding_guia x SET pagamento_tentado_em = now()
  FROM (SELECT g.onboarding_id
          FROM platform.onboarding_guia g JOIN platform.onboarding_case c ON c.id = g.onboarding_id
         WHERE ((${DECLARADO}) OR c.fase = 'activo') AND ${VIVO}
           AND (g.pagamento_tentado_em IS NULL
                OR (g.pagamento_tentado_em <= now() - make_interval(mins => $3)
                    AND NOT coalesce(${LIDO} AND g.pagamento_lido = 'limpo' AND g.pagamento_lido_em > now() - make_interval(hours => $4), false)))
           AND EXISTS (SELECT 1 FROM platform.tenant_channels k
                        WHERE k.tenant_id = g.tenant_id AND k.phone_number_id = g.phone_number_id
                          AND k.waba_id = g.waba_id AND k.estado NOT IN ('desligado', 'encerrado'))
         ORDER BY g.pagamento_tentado_em NULLS FIRST, g.onboarding_id
         LIMIT $2
           FOR UPDATE OF g SKIP LOCKED) p
 WHERE x.onboarding_id = p.onboarding_id
RETURNING x.onboarding_id::text AS onboarding_id, x.tenant_id::text AS tenant_id, x.waba_id, x.pagamento_declarado_em::text AS declarado_em`;

/** Guarda o que a Meta mostrou, se a declaração ainda é a que se leu: a mesma conta e a mesma hora. */
export const SQL_GUARDAR_PAGAMENTO = `UPDATE platform.onboarding_guia
   SET pagamento_lido = $4, pagamento_lido_em = now(), pagamento_lido_waba_id = $2
 WHERE onboarding_id = $1 AND waba_id = $2 AND pagamento_declarado_em IS NOT DISTINCT FROM $3::timestamptz`;

const VERDE = `coalesce(${DECLARADO} AND ${LIMPO}, false)`;
const PORQUE = `CASE WHEN ${VERDE} THEN 'declarado_sem_erro'
       WHEN (${DECLARADO}) IS NOT TRUE THEN 'por_declarar'
       WHEN ${LIDO} AND g.pagamento_lido = 'com_erro' THEN 'erro_de_pagamento'
       ELSE 'por_ler' END`;

/**
 * O `meta_pagamento` igual aos dois factos, só onde difere. **Só em guias em que alguém declarou**: a quem nunca o fez não
 * se escreve nada, e a falta do gate já não deixa abrir. Uma loja aberta fica de fora: o que lhe acontece diz-se no canal.
 * O guia tranca-se `FOR SHARE` pela razão do `SQL_RECONCILIAR_META_ES`.
 */
export const SQL_RECONCILIAR_PAGAMENTO = `
INSERT INTO platform.onboarding_gate (onboarding_id, tenant_id, gate, ok, evidencia_ref)
SELECT g.onboarding_id, c.tenant_id, 'meta_pagamento', ${VERDE}, ${PORQUE}
  FROM platform.onboarding_guia g JOIN platform.onboarding_case c ON c.id = g.onboarding_id
  LEFT JOIN platform.onboarding_gate x ON x.onboarding_id = g.onboarding_id AND x.gate = 'meta_pagamento'
 WHERE g.pagamento_declarado_em IS NOT NULL AND c.fase <> 'activo' AND ${VIVO}
   AND (x.onboarding_id IS NULL OR x.ok IS DISTINCT FROM ${VERDE} OR x.evidencia_ref IS DISTINCT FROM ${PORQUE})
 ORDER BY g.onboarding_id
 LIMIT 200
   FOR SHARE OF g
ON CONFLICT (onboarding_id, gate) DO UPDATE SET ok = EXCLUDED.ok, evidencia_ref = EXCLUDED.evidencia_ref
RETURNING onboarding_id::text AS onboarding_id, ok`;

/** `verificado` e `pronto` distinguem-se só pelo pagamento, nos dois sentidos. A hora do guia não muda: a espera conta-se por ela. */
export const SQL_PRONTO_PELO_PAGAMENTO = `
UPDATE platform.onboarding_guia g SET estado = CASE WHEN ${VERDE} THEN 'pronto' ELSE 'verificado' END
  FROM platform.onboarding_case c
 WHERE c.id = g.onboarding_id AND c.fase <> 'activo' AND ${VIVO} AND g.pagamento_declarado_em IS NOT NULL
   AND g.estado = CASE WHEN ${VERDE} THEN 'verificado' ELSE 'pronto' END`;

/** O `channel.updated`, na mesma instrução que muda o canal: um processo que caia a meio não deixa o dono por avisar. */
const E_AVISAR = `SELECT m.tenant_id::text AS tenant_id,
       platform.evt_emitir('channel.updated', 2::smallint, m.tenant_id, 'tenant', m.tenant_id::text,
         jsonb_build_object('phone_number_id', m.phone_number_id, 'motivo', 'payment_method')) AS event_id
  FROM m`;

const CANAL_DE_LOJA_ABERTA = `k.tenant_id = g.tenant_id AND k.phone_number_id = g.phone_number_id AND k.waba_id = g.waba_id
     AND c.id = g.onboarding_id AND c.fase = 'activo' AND ${VIVO}`;

/** O erro está à vista na conta que o canal usa agora, e há quem o vigie. */
const COM_ERRO = `$1::text IS NOT NULL AND ${LIDO} AND g.pagamento_lido = 'com_erro'`;

/** Uma loja aberta com o erro: responde a quem lhe escreve e não começa conversas, que é o que a Meta diz do 141006. */
export const SQL_LIMITAR_POR_PAGAMENTO = `
WITH m AS (
  UPDATE platform.tenant_channels k SET estado = 'restrito', motivo_restricao = 'payment_method'
    FROM platform.onboarding_guia g, platform.onboarding_case c
   WHERE ${CANAL_DE_LOJA_ABERTA} AND ${COM_ERRO} AND k.estado = 'ativo'
  RETURNING k.tenant_id, k.phone_number_id)
${E_AVISAR}`;

/**
 * O erro desapareceu, ou deixou de ser desta loja: ligou outra conta, ou desligou-se a vigia. Com a qualidade vermelha continua restrito e passa a dizê-lo, como no `SQL_SOLTAR_CANAL` (KAM-441).
 */
export const SQL_SOLTAR_DO_PAGAMENTO = `
WITH m AS (
  UPDATE platform.tenant_channels k
     SET estado = CASE WHEN k.quality_rating = 'red' THEN 'restrito' ELSE 'ativo' END,
         motivo_restricao = CASE WHEN k.quality_rating = 'red' THEN 'quality' END
    FROM platform.onboarding_guia g, platform.onboarding_case c
   WHERE ${CANAL_DE_LOJA_ABERTA} AND (${COM_ERRO}) IS NOT TRUE AND k.estado = 'restrito' AND k.motivo_restricao = 'payment_method'
  RETURNING k.tenant_id, k.phone_number_id)
${E_AVISAR}`;

/**
 * Há quanto tempo espera a loja mais antiga a que só falta o pagamento; 0 sem nenhuma. Não olha para quem confirma nem
 * para a variável: com ela desligada, uma loja parada aqui tem de dar alerta na mesma. Conta desde que se ligou o número,
 * porque a hora do guia muda com o pré-voo, que o dono pode repetir.
 *
 * Conta também a loja aberta cuja conta se tenta ler e não responde, desde a última resposta.
 */
export const SQL_PAGAMENTO_POR_FECHAR = `
  SELECT coalesce(max(extract(epoch FROM now() - CASE WHEN c.fase = 'activo' THEN coalesce(g.pagamento_lido_em, g.numero_ligado_at, g.criado_at)
                                                      ELSE coalesce(g.numero_ligado_at, g.criado_at) END)), 0)::float8 AS valor
    FROM platform.onboarding_guia g JOIN platform.onboarding_case c ON c.id = g.onboarding_id
   WHERE ${VIVO}
     AND CASE WHEN c.fase = 'activo'
              THEN g.pagamento_tentado_em > now() - interval '1 day' AND g.pagamento_tentado_em > coalesce(g.pagamento_lido_em, '-infinity')
                   AND EXISTS (SELECT 1 FROM platform.tenant_channels k WHERE k.tenant_id = g.tenant_id AND k.phone_number_id = g.phone_number_id
                                  AND k.waba_id = g.waba_id AND k.estado NOT IN ('desligado', 'encerrado'))
              ELSE g.estado = 'verificado' AND NOT EXISTS (SELECT 1 FROM platform.onboarding_gate x
                      WHERE x.onboarding_id = g.onboarding_id AND x.gate = 'meta_pagamento' AND x.ok) END`;

/** Os códigos de um problema de pagamento: o do `health_status` (INDÍCIO) e o de uma mensagem recusada (CONFIRMADO), se também cá vier. */
const ERROS_DE_PAGAMENTO: ReadonlySet<number> = new Set([141006, 131042]);

/** Porque é que uma leitura não decidiu: um código, nunca o corpo nem o endereço. */
export class LeituraDoPagamentoError extends Error {
  override readonly name = "LeituraDoPagamentoError";
  readonly motivo: string;

  constructor(motivo: string) {
    super(`a Meta nao disse o estado da conta: ${motivo}`);
    this.motivo = motivo;
  }
}

export interface LeituraDoPagamento {
  readonly token: string;
  readonly wabaId: string;
  readonly base?: string;
  readonly versao?: string;
  readonly buscar?: typeof fetch;
}

interface Entidade {
  readonly entity_type?: unknown;
  readonly can_send_message?: unknown;
  readonly errors?: unknown;
}

/**
 * O que o `health_status` mostra do pagamento: `com_erro`, ou `limpo`, que quer dizer «sem erro à vista» e não «tem
 * cartão». Levanta no que não decide: outra conta, a entidade em falta, ou uma conta parada por uma razão que não se lê.
 */
export function pagamentoDoEstado(corpo: unknown, wabaId: string): "limpo" | "com_erro" {
  const c = corpo as { id?: unknown; health_status?: { entities?: unknown } } | null;
  if (c?.id !== undefined && String(c.id) !== wabaId) throw new LeituraDoPagamentoError("outra_conta");
  const bruto = c?.health_status?.entities;
  const entidades = (Array.isArray(bruto) ? bruto : []) as readonly (Entidade | null)[];
  const erros = (e: Entidade | null): readonly { readonly error_code?: unknown }[] => (Array.isArray(e?.errors) ? e.errors : []);
  if (entidades.some((e) => erros(e).some((x) => ERROS_DE_PAGAMENTO.has(Number(x?.error_code))))) return "com_erro";
  const conta = entidades.find((e) => e?.entity_type === "WABA");
  if (conta === undefined || conta === null) throw new LeituraDoPagamentoError("sem_a_conta");
  if (conta.can_send_message === "AVAILABLE") return "limpo";
  // Limitada por razões que a Meta nomeia, e nenhuma é o pagamento: por exemplo, a empresa por verificar.
  const nomeadas = erros(conta);
  if (conta.can_send_message === "LIMITED" && nomeadas.length > 0 && nomeadas.every((x) => Number.isInteger(Number(x?.error_code ?? NaN)))) return "limpo";
  throw new LeituraDoPagamentoError(conta.can_send_message === "BLOCKED" ? "conta_bloqueada" : "conta_por_perceber");
}

/** Lê o estado da conta na Meta. Levanta se ela recusar ou não responder a isto. */
export async function lerPagamentoNaMeta(o: LeituraDoPagamento): Promise<"limpo" | "com_erro"> {
  const url = `${o.base ?? ANFITRIAO_DA_GRAPH}/${o.versao ?? VERSAO_DA_GRAPH}/${encodeURIComponent(o.wabaId)}?fields=health_status`;
  const resposta = await (o.buscar ?? fetch)(url, {
    headers: { authorization: `Bearer ${o.token}` },
    signal: AbortSignal.timeout(ESPERA_MAXIMA_MS),
  });
  if (!resposta.ok) throw new LeituraDoPagamentoError(`recusada_${resposta.status}`);
  return pagamentoDoEstado(await resposta.json(), o.wabaId);
}

export interface OpcoesDoPagamento {
  readonly lote: ClienteSql;
  /** `null` com a variável desligada: não se lê nada, e desfaz-se o que ficou de quando esteve ligada. */
  readonly quem: QuemConfirma | null;
  /** O *token* que **aquela loja** tem para o WABA, pelo cofre (`tokenDoWabaPeloCofre`). Levanta sem ele. */
  readonly tokenDoWaba: (wabaId: string, tenantId: string) => Promise<string>;
  readonly versao?: string;
  readonly buscar?: typeof fetch;
  readonly limite?: number;
}

export interface VoltaDoPagamento {
  /** Os gates que passaram a verde, e os que ficaram ou passaram a vermelho. */
  readonly verdes: number;
  readonly vermelhos: number;
  /** As lojas abertas que se limitaram, e as que voltaram. */
  readonly limitadas: number;
  readonly soltas: number;
  /** Uma por conta que não se leu ou passo que a base recusou: o código dela. */
  readonly falhas: readonly string[];
}

/** Uma volta. Não levanta: um passo que falha diz-se em `falhas`, e os outros correm na mesma. */
export async function vigiarPagamentos(o: OpcoesDoPagamento): Promise<VoltaDoPagamento> {
  const falhas: string[] = [];
  const passo = async <T>(fazer: () => Promise<T>, senao: T): Promise<T> => {
    try {
      return await fazer();
    } catch (erro) {
      falhas.push(codigoDe(erro));
      return senao;
    }
  };
  const reclamadas = o.quem === null ? [] : await passo(
    () => linhas(o.lote, SQL_RECLAMAR_PAGAMENTOS, [o.quem, o.limite ?? CONTAS_POR_VOLTA, MINUTOS_ENTRE_LEITURAS_DO_PAGAMENTO, HORAS_DE_UMA_LEITURA_LIMPA]), [],
  );
  await Promise.all(
    reclamadas.map((l) =>
      passo(async () => {
        const wabaId = String(l["waba_id"]);
        const lido = await lerPagamentoNaMeta({
          token: await o.tokenDoWaba(wabaId, String(l["tenant_id"])),
          wabaId,
          ...(o.versao === undefined ? {} : { versao: o.versao }),
          ...(o.buscar === undefined ? {} : { buscar: o.buscar }),
        });
        await o.lote.query(SQL_GUARDAR_PAGAMENTO, [l["onboarding_id"], wabaId, l["declarado_em"], lido]);
      }, undefined),
    ),
  );
  const gates = await passo(() => linhas(o.lote, SQL_RECONCILIAR_PAGAMENTO, [o.quem]), []);
  await passo(() => linhas(o.lote, SQL_PRONTO_PELO_PAGAMENTO, [o.quem]), []);
  const soltas = await passo(() => linhas(o.lote, SQL_SOLTAR_DO_PAGAMENTO, [o.quem]), []);
  const limitadas = await passo(() => linhas(o.lote, SQL_LIMITAR_POR_PAGAMENTO, [o.quem]), []);
  const verdes = gates.filter((l) => l["ok"] === true).length;
  return { verdes, vermelhos: gates.length - verdes, limitadas: limitadas.length, soltas: soltas.length, falhas };
}
