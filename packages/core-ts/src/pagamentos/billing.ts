/**
 * Billing da plataforma: a KAMBÁ cobra a assinatura às PMEs com a mesma
 * interface (KAM-059; `docs/tecnica/04` §11).
 *
 * As barreiras vivem na revisão do KAM-059 e não aqui, pela razão que o KAM-053
 * escreveu para o ledger: uma regra de dinheiro que dependesse de código de
 * aplicação não era uma regra. O que a base impõe:
 *
 *     1 ciclo por período        `billing_cycles_periodo_uq`
 *     1 cobrança por tentativa   `payment_charges_billing_tentativa_uq` (0029)
 *     conta da KAMBÁ             o `assert_beneficiary` (G-1, 0027)
 *     `paga` só pelo ledger      o *trigger* `billing_cycles_transicao`
 *     só sombra                  `commission_accruals_so_sombra`
 *
 * O que fica aqui é o que se quer medir sem um PostgreSQL — o período, a validade de 72 h, o cálculo da sombra — e o *job* de abertura,
 * que é a composição do SQL abaixo com uma ligação recebida por argumento.
 *
 * ## Mora em `pagamentos/` e não em `services/pay/`
 *
 * O bloco escreve `services/pay/src/billing/{cycles,price_book,accruals}.ts`, e
 * `services/pay/` não existia — é a mesma divergência que o `index.ts` deste
 * directório regista para o KAM-052 (dívida documental 148, paga pelo KAM-278,
 * cujo serviço não corre a facturação). Um ficheiro e não
 * três, porque os três são o mesmo ciclo e o `ci/thresholds.yaml` já põe este
 * directório no estrato `critico`.
 *
 * ## O que este módulo **não** faz
 *
 * * **Não emite documento fiscal nenhum** (DP 71/25; D7; C-04). A porta
 *   `InvoiceProvider` está declarada abaixo como gancho e não tem
 *   implementação: é Clusters. A factura-recibo da assinatura é, no Piloto, um
 *   processo manual com software certificado pela AGT — ver o bloco.
 * * **Não decide preços nem o mapa plano → módulos.** São decisão de produto;
 *   vivem em dados (`price_book`, `registry/plans.yaml`) e não em constantes.
 * * **Não corre a régua** (D+3/D+7/D+10): é o `regua.ts` (KAM-058 e KAM-534).
 */

import type { ClienteSql } from "../eventos/publicador.ts";
import type { Minor, Uuid } from "./tipos.ts";

/** Os estados de `billing_cycles.estado` (`docs/tecnica/04` §11.2). */
export const ESTADOS_DO_CICLO = [
  "aberto",
  "cobranca_emitida",
  "paga",
  "em_atraso",
  "anulado",
] as const;
export type EstadoDoCiclo = (typeof ESTADOS_DO_CICLO)[number];

/** Os estados de `subscriptions.estado` (§11.2). */
export const ESTADOS_DA_SUBSCRICAO = ["ativa", "em_atraso", "suspensa", "cancelada"] as const;
export type EstadoDaSubscricao = (typeof ESTADOS_DA_SUBSCRICAO)[number];

/**
 * As subscrições que **abrem ciclo**: `ativa` e `em_atraso`.
 *
 * `em_atraso` abre, e não é distracção: a PME em atraso continua com os
 * limites até a régua a suspender (critério 8), e continua a dever o mês
 * seguinte. `suspensa` e `cancelada` não abrem — uma conta suspensa não usa o
 * serviço, e cobrar-lhe o período era facturar o que não se prestou.
 */
export const ESTADOS_QUE_ABREM_CICLO: readonly EstadoDaSubscricao[] = ["ativa", "em_atraso"];

/** `commission_accruals.modo` (§11.2). A base só aceita o primeiro. */
export const MODOS_DA_COMISSAO = ["sombra", "facturavel"] as const;

/**
 * A validade da cobrança do ciclo: **72 h** (§11.2: «`referencia`, validade
 * 72 h»; critério 2).
 */
export const HORAS_DE_VALIDADE = 72;

/** Quantos milissegundos tem uma hora. Escrito uma vez. */
const MS_POR_HORA = 3_600_000;

/**
 * O fuso de apresentação é `Africa/Luanda` (dicionário §2), que é **UTC+1 sem
 * hora de Verão** — CONFIRMADO pela base `tzdata` (zona `Africa/Lagos`, a que
 * `Africa/Luanda` é ligada). O dia do período conta-se em Luanda: um ciclo que
 * abre «no dia 1» abre à meia-noite de Luanda, que é 23:00 UTC do dia anterior.
 */
const DESVIO_DE_LUANDA_MS = MS_POR_HORA;

/** O dia de facturação vai de 1 a 28: todos os meses o têm. */
export const DIA_MAXIMO_DO_PERIODO = 28;

/** Uma data civil `AAAA-MM-DD`, sem hora nem fuso. */
export type DataCivil = string;

/** Um período `[inicio, fim)`: o `daterange` da `billing_cycles.periodo`. */
export type Periodo = { readonly inicio: DataCivil; readonly fim: DataCivil };

export class PeriodoInvalido extends Error {
  override readonly name = "PeriodoInvalido";
}

const DATA_CIVIL = /^(\d{4})-(\d{2})-(\d{2})$/;

/**
 * As tres partes de uma data civil, **sem `Number(`**: o `money_lint` recusa-o
 * neste directorio por desenho, e a data le-se pelo `Date`. Uma data que nao
 * existe (30 de Fevereiro) volta como outra, e a comparacao do texto recusa-a.
 */
function partes(data: DataCivil): [number, number, number] {
  if (!DATA_CIVIL.test(data)) throw new PeriodoInvalido(`'${data}' nao e uma data AAAA-MM-DD`);
  const lida = new Date(`${data}T00:00:00Z`);
  if (Number.isNaN(lida.getTime()) || lida.toISOString().slice(0, 10) !== data) {
    throw new PeriodoInvalido(`'${data}' nao existe no calendario`);
  }
  return [lida.getUTCFullYear(), lida.getUTCMonth() + 1, lida.getUTCDate()];
}

/** Um inteiro que a base devolve (`int2`, `int4`, `count(*)::int`), ou recusa. */
function inteiroDaBase(valor: unknown, campo: string): number {
  if (typeof valor === "number" && Number.isInteger(valor)) return valor;
  throw new TypeError(`${campo}: esperava-se um inteiro da base, veio ${String(valor)}`);
}

function civil(ano: number, mes: number, dia: number): DataCivil {
  const d = new Date(Date.UTC(ano, mes - 1, dia));
  return d.toISOString().slice(0, 10);
}

/** A data civil em Luanda de um instante. */
export function dataEmLuanda(agora: Date): DataCivil {
  return new Date(agora.getTime() + DESVIO_DE_LUANDA_MS).toISOString().slice(0, 10);
}

/**
 * O período que contém `hoje`, para uma subscrição com `periodo_dia = dia`.
 *
 * Mensal, de `dia` a `dia` do mês seguinte, meio-aberto. Com `dia = 10`, o dia
 * 9 de Março pertence a `[10 Fev, 10 Mar)` e o dia 10 a `[10 Mar, 10 Abr)`.
 *
 * O `dia` vai de 1 a 28 (o `subscriptions_periodo_dia_ck` da revisão), e a
 * razão é aritmética: um dia 31 não existe em Fevereiro, e qualquer regra de
 * recuo («o último dia do mês») fazia o período de Março começar num dia
 * diferente do de Abril — dois ciclos com fronteiras móveis, e um `UNIQUE
 * (subscription_id, periodo)` que deixava de ser «um por mês».
 */
export function periodoDe(hoje: DataCivil, dia: number): Periodo {
  if (!Number.isInteger(dia) || dia < 1 || dia > DIA_MAXIMO_DO_PERIODO) {
    throw new PeriodoInvalido(`periodo_dia ${dia} fora de 1..${DIA_MAXIMO_DO_PERIODO}`);
  }
  const [ano, mes, d] = partes(hoje);
  const [anoInicio, mesInicio] = d >= dia ? [ano, mes] : mes === 1 ? [ano - 1, 12] : [ano, mes - 1];
  return {
    inicio: civil(anoInicio, mesInicio, dia),
    fim: civil(anoInicio, mesInicio + 1, dia),
  };
}

/** O fim da validade da cobrança do ciclo: `agora + 72 h`. */
export function validadeDaCobranca(agora: Date): Date {
  return new Date(agora.getTime() + HORAS_DE_VALIDADE * MS_POR_HORA);
}

/** Pontos-base: 10 000 = 100%. */
export const BPS_POR_UNIDADE = 10_000n;

export class TaxaInvalida extends Error {
  override readonly name = "TaxaInvalida";
}

/**
 * A comissão **em sombra** de um pagamento: `floor(base × taxa / 10 000)`.
 *
 * **A taxa é `bigint`, e não `number`**, pela razão do `Minor`: entra numa
 * multiplicação de dinheiro, e o `money_lint` recusa um `number` com nome de
 * taxa neste directório.
 *
 * Em `bigint`, e por defeito e não por arredondamento ao mais próximo: a sombra
 * mede o que **se poderia** facturar, e um arredondamento para cima
 * sobrestimava-o em cêntimos que se somam ao longo de um mês de vendas. A taxa
 * **não tem omissão**: é «taxa por contrato» (§11.1), não está decidida, e uma
 * constante aqui era um preço inventado. Quem corre a sombra passa a taxa que
 * quer medir, e ela fica gravada em cada linha (`taxa_bps`).
 */
export function comissaoEmSombra(baseMinor: Minor, taxaBps: bigint): Minor {
  if (taxaBps < 0n || taxaBps > BPS_POR_UNIDADE) {
    throw new TaxaInvalida(`taxa_bps ${taxaBps} fora de 0..${BPS_POR_UNIDADE}`);
  }
  if (baseMinor < 0n) throw new TaxaInvalida(`base_minor ${baseMinor} negativa`);
  return (baseMinor * taxaBps) / BPS_POR_UNIDADE;
}

// --------------------------------------------------------------------------
// O gancho fiscal (critério 10). Declarado e **sem** implementação: Clusters.
// --------------------------------------------------------------------------

/** Referências opacas do parceiro fiscal (§13). */
export type OrgRef = { readonly orgId: string };
export type CustomerRef = { readonly customerId: string };
export type InvoiceRef = { readonly invoiceId: string };

/**
 * A porta definitiva do §13, à letra dos seus seis métodos. **Diferida**: o
 * parceiro certificado pela AGT está por decidir (D7) e nenhum candidato tem o
 * certificado validado na lista oficial (`docs/tecnica/04` §13, INDÍCIO).
 *
 * Existe declarada para que o processo manual do Piloto tenha onde encaixar
 * quando deixar de ser manual, e para que o ensaio do critério 9 possa afirmar
 * que **nenhuma** classe a implementa nesta árvore.
 */
export interface InvoiceProvider {
  ensureOrganisation(tenant: { readonly tenantId: Uuid }): Promise<OrgRef>;
  ensureCustomer(
    org: OrgRef,
    cliente: { readonly nome: string; readonly nif?: string },
  ): Promise<CustomerRef>;
  issueInvoiceReceipt(
    org: OrgRef,
    pedido: {
      readonly customer: CustomerRef;
      readonly valorMinor: Minor;
      readonly idempotencyKey: string;
    },
  ): Promise<InvoiceRef>;
  status(
    ref: InvoiceRef,
  ): Promise<{ estado: "pendente" | "emitida" | "falhada" | "cancelada"; numeroFiscal?: string }>;
  creditNote(ref: InvoiceRef, motivo: string): Promise<InvoiceRef>;
  verifyWebhook(raw: { readonly body: Uint8Array }): Promise<unknown>;
}

// --------------------------------------------------------------------------
// O SQL. As suites de base de dados leem estas cadeias deste ficheiro (o
// `ConsultaDoTypeScript`), pelo que o que se prova contra o PostgreSQL é o que
// este módulo envia, e não uma cópia.
// --------------------------------------------------------------------------

/**
 * As subscrições que abrem ciclo, de **todos** os tenants. Corre como
 * `kamba_pay`, a quem a política `pay_billing_subscricoes` dá a leitura.
 *
 * Com o assistente parado por falta de pagamento não se abre outro mês: a loja não o usa (KAM-534). E sem
 * `cobrar_desde` não se sabe quando acaba o teste, e não se cobra.
 */
export const SQL_BILLING_SUBSCRICOES = `
  SELECT id, tenant_id, periodo_dia, cobrar_desde::text AS cobrar_desde
    FROM platform.subscriptions
   WHERE estado IN ('ativa', 'em_atraso') AND cobrar_desde IS NOT NULL AND assistente_parado_em IS NULL
   ORDER BY tenant_id
`;

/** A conta onde a KAMBÁ recebe, e o que o dono lê para transferir. Sem IBAN não há para onde pagar, e não se cobra. */
export const SQL_BILLING_CONTA = `
  SELECT id, provider, banco || ' · ' || titular || ' · ' || iban AS pagar_para
    FROM platform.payment_accounts
   WHERE beneficiary_kind = 'plataforma_receita_propria' AND estado = 'ativo' AND iban IS NOT NULL
   ORDER BY criado_at DESC LIMIT 1
`;

/** O contexto do tenant, **local à transacção** (o `true`). */
export const SQL_BILLING_CONTEXTO = `
  SELECT set_config('app.tenant_id', $1, true)
`;

/**
 * Abre o ciclo com as parcelas dele, **ou nada**: o `ON CONFLICT` sobre o `UNIQUE (subscription_id,
 * periodo)` é o que faz o *job* correr duas vezes e abrir um (critério 2).
 *
 * Uma instrução: o valor e as parcelas saem da mesma leitura da `mensalidade_parcelas` (KAM-534), que é o único
 * sítio que diz o preço, e no início do período, para um atraso do *job* não mudar o valor de um mês. Sem a base,
 * `total` vem nulo e nada se abre: um ciclo de zero cobrava nada por um serviço prestado.
 */
export const SQL_BILLING_ABRIR_CICLO = `
  WITH p AS (
    SELECT * FROM platform.mensalidade_parcelas($2::uuid, $3::date)
  ), t AS (
    SELECT sum(valor_minor)::bigint AS total FROM p HAVING bool_or(tipo = 'base')
  ), c AS (
    INSERT INTO platform.billing_cycles (subscription_id, tenant_id, periodo, valor_minor, pagar_para)
    SELECT $1::uuid, $2::uuid, daterange($3::date, $4::date, '[)'), t.total, $5::text FROM t
    ON CONFLICT ON CONSTRAINT billing_cycles_periodo_uq DO NOTHING
    RETURNING id
  ), i AS (
    INSERT INTO platform.billing_cycle_items (tenant_id, billing_cycle_id, tipo, modulo, valor_minor, item_id)
    SELECT $2::uuid, c.id, p.tipo, p.modulo, p.valor_minor, p.item_id FROM c, p
  )
  SELECT (SELECT total FROM t)::text AS total, (SELECT id FROM c) AS id
`;

/**
 * A cobrança do ciclo, tentativa 1, na conta de receita própria **activa**.
 *
 * O `provider` lê-se da conta e não se recebe: e a conta tem de estar `ativo`,
 * que o `assert_beneficiary` (G-1) não confere — uma conta da KAMBÁ `suspenso`
 * ou `revogado` aceitava cobranças (achado da revisão adversarial). Sem linha
 * devolvida, o *job* recusa e reverte o ciclo que acabou de abrir. O G-1
 * continua a recusar uma conta de PME, e é a barreira; isto é a pergunta certa.
 */
export const SQL_BILLING_COBRANCA = `
  INSERT INTO platform.payment_charges (
      id, tenant_id, billing_cycle_id, tentativa, account_id, provider, metodo,
      referencia, amount_minor, currency, valid_until)
  SELECT $1, $2, $3, 1, a.id, a.provider, $5, $6, $7, 'AOA', $8
    FROM platform.payment_accounts a
   WHERE a.id = $4 AND a.beneficiary_kind = 'plataforma_receita_propria'
     AND a.estado = 'ativo'
  ON CONFLICT ON CONSTRAINT payment_charges_billing_tentativa_uq DO NOTHING
  RETURNING id
`;

/** `iniciada -> emitida` pela porta do ledger: o facto de ciclo de vida. */
export const SQL_BILLING_EMITIR = `
  SELECT estado_novo FROM platform.append_payment_event(
    p_charge_id => $1, p_tipo_evento => 'referencia_emitida',
    p_account_id => $2, p_valor_minor => $3, p_authn_method => 'sistema',
    p_authn_ok => true, p_decisao => 'informativo')
`;

/** `aberto -> cobranca_emitida`. O grafo é do *trigger*. */
export const SQL_BILLING_CICLO_EMITIDO = `
  UPDATE platform.billing_cycles SET estado = 'cobranca_emitida'
   WHERE id = $1 AND estado = 'aberto'
`;

/**
 * As cobranças de mês que duas pessoas aprovaram na consola e estão por pagar (KAM-534), de todas as lojas. A segunda
 * é a mais recente, e é ela que o *ledger* cita.
 */
export const SQL_BILLING_POR_CONCLUIR = `
  SELECT p.id, p.tenant_id, p.account_id, p.amount_minor::text AS valor_minor,
         (array_agg(a.actor_id ORDER BY a.criado_at DESC))[1] AS actor_id,
         (array_agg(a.motivo ORDER BY a.criado_at DESC))[1] AS motivo
    FROM platform.billing_ops_approvals a
    JOIN platform.payment_charges p ON p.id = a.charge_id AND p.tenant_id = a.tenant_id
   WHERE p.estado <> 'paga' AND a.valor_minor = p.amount_minor
   GROUP BY p.id
  HAVING count(DISTINCT a.actor_id) >= 2
   ORDER BY p.id
`;

/** O mês pago, no *ledger*. A tranca no ciclo é a da `billing_confirmar_ops`: dois processos escrevem um pagamento. */
export const SQL_BILLING_TRANCAR_CICLO = `
  SELECT c.id FROM platform.billing_cycles c JOIN platform.payment_charges p ON p.billing_cycle_id = c.id
   WHERE p.id = $1 FOR UPDATE OF c
`;
export const SQL_BILLING_CONCLUIR = `
  SELECT e.estado_novo
    FROM platform.payment_charges p
   CROSS JOIN LATERAL platform.append_payment_event(
           p_charge_id => p.id, p_tipo_evento => 'pagamento_confirmado', p_account_id => p.account_id,
           p_valor_minor => p.amount_minor, p_authn_method => 'manual', p_authn_ok => true, p_decisao => 'aceite',
           p_motivo => $3, p_actor_kind => 'ops', p_actor_id => $2::uuid) e
   WHERE p.id = $1 AND p.estado <> 'paga'
`;

/**
 * Uma aprovação de ops; a segunda, de outra pessoa, paga (critério 5).
 * `SECURITY INVOKER`, como `kamba_pay`, com o contexto do tenant que paga.
 */
export const SQL_BILLING_CONFIRMAR_OPS = `
  SELECT aprovacoes, concluida, repetida
    FROM platform.billing_confirmar_ops($1, $2, $3, $4)
`;

/**
 * Mudar o plano e os `entitlements` **numa só instrução** (critério 8).
 *
 * Uma instrução e não quatro numa transacção, e a diferença mede-se: com
 * quatro, a atomicidade dependia de quem chama abrir a transacção; com uma, não
 * há estado intermédio que alguém veja. Corre como `kamba_batch`, que é o único
 * papel com escrita em `entitlements` e no `tenants.plano` desde a revisão
 * `0007`.
 *
 * `$3` é a lista `{modulo, ativo, limites}` do plano, lida do
 * `registry/plans.yaml` por quem chama — o mapa plano → módulos é dado de
 * produto e não vive aqui. Os módulos que o plano novo **não** traz ficam
 * `ativo = false` (não se apagam: o histórico de entitlements é o que o
 * `ten_tecto` lê, e um `DELETE` tirava-o). Os que a loja paga à parte ficam (KAM-534).
 */
export const SQL_MUDAR_PLANO = `
  WITH plano AS (
    SELECT x.modulo, x.ativo, x.limites
      FROM jsonb_to_recordset($3::jsonb) AS x(modulo text, ativo boolean, limites jsonb)
  ), s AS (
    UPDATE platform.subscriptions SET plano = $2 WHERE tenant_id = $1::uuid
    RETURNING id
  ), t AS (
    UPDATE platform.tenants SET plano = $2 WHERE id = $1::uuid
    RETURNING id
  ), e AS (
    INSERT INTO platform.entitlements (tenant_id, modulo, ativo, limites)
    SELECT $1::uuid, p.modulo, p.ativo, p.limites FROM plano p
    ON CONFLICT (tenant_id, modulo)
      DO UPDATE SET ativo = EXCLUDED.ativo, limites = EXCLUDED.limites
    RETURNING modulo
  ), d AS (
    UPDATE platform.entitlements SET ativo = false
     WHERE tenant_id = $1::uuid AND ativo
       AND modulo NOT IN (SELECT modulo FROM plano)
       AND modulo NOT IN (SELECT i.modulo FROM platform.subscription_items i
                           WHERE i.tenant_id = $1::uuid AND i.tipo = 'modulo'
                             AND (i.valido_ate IS NULL OR i.valido_ate > (now() AT TIME ZONE 'Africa/Luanda')::date))
    RETURNING modulo
  )
  SELECT (SELECT count(*) FROM s)::int AS subscricoes,
         (SELECT count(*) FROM t)::int AS tenants,
         (SELECT count(*) FROM e)::int AS garantidos,
         (SELECT count(*) FROM d)::int AS desactivados
`;

/**
 * Os pagamentos de encomenda que a sombra ainda não mediu, no tenant em
 * contexto. Só os autenticados pelo facilitador (§11.1).
 */
export const SQL_SOMBRA_POR_MEDIR = `
  SELECT e.id, e.order_id, e.valor_minor
    FROM platform.payment_events e
   WHERE e.tipo_evento = 'pagamento_confirmado' AND e.decisao = 'aceite'
     AND e.authn_ok AND e.authn_method IN ('hmac', 'consulta')
     AND e.order_id IS NOT NULL
     AND NOT EXISTS (SELECT 1 FROM platform.commission_accruals a
                      WHERE a.payment_event_id = e.id)
   ORDER BY e.id
   LIMIT $1
`;

/** Uma linha de sombra. O `UNIQUE (payment_event_id)` absorve a repetição. */
export const SQL_SOMBRA_GRAVAR = `
  INSERT INTO platform.commission_accruals (
      tenant_id, order_id, payment_event_id, base_minor, taxa_bps, comissao_minor)
  VALUES ($1, $2, $3, $4, $5, $6)
  ON CONFLICT ON CONSTRAINT commission_accruals_evento_uq DO NOTHING
`;

// --------------------------------------------------------------------------
// Os jobs.
// --------------------------------------------------------------------------

export class ContaDeReceitaInactiva extends Error {
  override readonly name = "ContaDeReceitaInactiva";
}

/** A conta de receita própria da KAMBÁ com que se cobra. */
export type ContaDeReceita = { readonly id: Uuid; readonly provider: string };

/** O que o adaptador devolve ao emitir a cobrança do ciclo. */
export type Emissao = {
  readonly metodo: "referencia" | "manual";
  readonly referencia: string | null;
};

/**
 * Quem emite a cobrança. Uma porta, e não o `PaymentProvider` directo: o
 * `ManualProvider.createCharge` aplica o tecto manual **da PME** (M-2), que é
 * um limite às vendas dela e não à assinatura que ela paga à KAMBÁ.
 */
export type EmissorDeCobranca = (pedido: {
  readonly chargeId: Uuid;
  readonly tenantId: Uuid;
  readonly valorMinor: Minor;
  readonly conta: ContaDeReceita;
}) => Promise<Emissao>;

/**
 * O emissor do Piloto: transferência com instruções, sem referência. É o
 * *fallback* do §11.2 enquanto a KAMBÁ não tiver conta EMIS própria (D4, NÃO
 * VERIFICADO). As instruções lêem-se de `payment_accounts.manual_instrucoes`.
 */
export const emissorManual: EmissorDeCobranca = async () => ({
  metodo: "manual",
  referencia: null,
});

export type RelatorioDeAbertura = {
  /** Sem conta da KAMBÁ activa e com IBAN, nada se abre. */
  readonly semConta: boolean;
  readonly abertos: readonly Uuid[];
  readonly jaAbertos: number;
  /** Ainda no período de teste, ou à espera do primeiro mês depois de uma paragem. */
  readonly porComecar: number;
  readonly semPreco: readonly Uuid[];
  readonly falhas: readonly { readonly subscricao: Uuid; readonly erro: string }[];
};

function texto(valor: unknown): string {
  return String(valor);
}

function minorDe(valor: unknown): Minor {
  return BigInt(texto(valor));
}

/**
 * O *job* de abertura de ciclos (critério 2).
 *
 * Uma transacção **por subscrição**: uma PME sem preço ou com um erro não
 * impede as outras de serem cobradas, e o relatório diz quem ficou de fora. Em
 * cada uma, pela ordem: o contexto do tenant, o ciclo (ou nada, se já existe),
 * a cobrança com validade de 72 h, o `referencia_emitida` no ledger, e o ciclo
 * a `cobranca_emitida` — tudo ou nada.
 *
 * Só se abre o período que contém hoje, e só se começar no `cobrar_desde` ou depois: ninguém paga dias do teste, nem
 * dias com o assistente parado (KAM-534).
 *
 * `agora` e `gerarId` entram por argumento: o *job* não tem relógio nem fonte de
 * aleatoriedade própria, e é assim que o período e a validade se medem.
 */
export async function abrirCiclos(
  bd: ClienteSql,
  opcoes: { readonly agora: Date; readonly gerarId: () => Uuid; readonly emissor?: EmissorDeCobranca },
): Promise<RelatorioDeAbertura> {
  const hoje = dataEmLuanda(opcoes.agora);
  const emissor = opcoes.emissor ?? emissorManual;
  const abertos: Uuid[] = [];
  const semPreco: Uuid[] = [];
  const falhas: { subscricao: Uuid; erro: string }[] = [];
  let jaAbertos = 0;
  let porComecar = 0;
  const daKamba = (await bd.query(SQL_BILLING_CONTA)).rows[0];
  if (daKamba === undefined) return { semConta: true, abertos, jaAbertos, porComecar, semPreco, falhas };
  const conta: ContaDeReceita = { id: texto(daKamba.id), provider: texto(daKamba.provider) };

  for (const linha of (await bd.query(SQL_BILLING_SUBSCRICOES)).rows) {
    const subscricao = texto(linha.id);
    const tenant = texto(linha.tenant_id);
    try {
      const periodo = periodoDe(hoje, inteiroDaBase(linha.periodo_dia, "periodo_dia"));
      if (periodo.inicio < texto(linha.cobrar_desde)) {
        porComecar += 1;
        continue;
      }
      await bd.query("BEGIN");
      try {
        await bd.query(SQL_BILLING_CONTEXTO, [tenant]);
        const ciclo = (
          await bd.query(SQL_BILLING_ABRIR_CICLO, [subscricao, tenant, periodo.inicio, periodo.fim, texto(daKamba.pagar_para)])
        ).rows[0];
        if (ciclo?.total === null || ciclo?.total === undefined || ciclo.id === null) {
          if (ciclo?.id === null && ciclo.total !== null) jaAbertos += 1;
          else semPreco.push(subscricao);
          await bd.query("COMMIT");
          continue;
        }
        const cicloId = texto(ciclo.id);
        const valorMinor = minorDe(ciclo.total);
        const chargeId = opcoes.gerarId();
        const emissao = await emissor({ chargeId, tenantId: tenant, valorMinor, conta });
        const cobranca = await bd.query(SQL_BILLING_COBRANCA, [
          chargeId,
          tenant,
          cicloId,
          conta.id,
          emissao.metodo,
          emissao.referencia,
          valorMinor.toString(),
          validadeDaCobranca(opcoes.agora).toISOString(),
        ]);
        if (cobranca.rows.length === 0) {
          throw new ContaDeReceitaInactiva(`a conta ${conta.id} nao e uma conta de receita propria activa`);
        }
        await bd.query(SQL_BILLING_EMITIR, [chargeId, conta.id, valorMinor.toString()]);
        await bd.query(SQL_BILLING_CICLO_EMITIDO, [cicloId]);
        await bd.query("COMMIT");
        abertos.push(cicloId);
      } catch (erro) {
        await bd.query("ROLLBACK");
        throw erro;
      }
    } catch (erro) {
      falhas.push({ subscricao, erro: erro instanceof Error ? erro.message : String(erro) });
    }
  }
  return { semConta: false, abertos, jaAbertos, porComecar, semPreco, falhas };
}

export type RelatorioDasAprovacoes = {
  readonly pagas: readonly Uuid[];
  readonly falhas: readonly { readonly cobranca: Uuid; readonly erro: string }[];
};

/**
 * Dá por pagos os meses que duas pessoas aprovaram na consola (KAM-534). A consola só grava a aprovação: o *ledger* de
 * um mês só o `kamba_pay` o escreve, e o *trigger* do G-8 volta a exigir as duas pessoas.
 */
export async function concluirAprovadas(bd: ClienteSql): Promise<RelatorioDasAprovacoes> {
  const pagas: Uuid[] = [];
  const falhas: { cobranca: Uuid; erro: string }[] = [];
  for (const linha of (await bd.query(SQL_BILLING_POR_CONCLUIR)).rows) {
    const cobranca = texto(linha.id);
    try {
      await bd.query("BEGIN");
      try {
        await bd.query(SQL_BILLING_CONTEXTO, [texto(linha.tenant_id)]);
        await bd.query(SQL_BILLING_TRANCAR_CICLO, [cobranca]);
        const { rows } = await bd.query(SQL_BILLING_CONCLUIR, [cobranca, texto(linha.actor_id), texto(linha.motivo)]);
        await bd.query("COMMIT");
        if (rows.length > 0) pagas.push(cobranca);
      } catch (erro) {
        await bd.query("ROLLBACK");
        throw erro;
      }
    } catch (erro) {
      falhas.push({ cobranca, erro: erro instanceof Error ? erro.message : String(erro) });
    }
  }
  return { pagas, falhas };
}

/** As tarefas da mensalidade, e quando correram (`billing_checks`). */
export type TarefaDaMensalidade = "abertura" | "aprovacoes" | "regua";

export const SQL_BILLING_VOLTA = `
  UPDATE platform.billing_checks
     SET ultima_at = $2::timestamptz, ultima_ok_at = CASE WHEN $3::boolean THEN $2::timestamptz ELSE ultima_ok_at END
   WHERE tarefa = $1
`;

export function registarTarefa(bd: ClienteSql, tarefa: TarefaDaMensalidade, agora: Date, ok: boolean): Promise<unknown> {
  return bd.query(SQL_BILLING_VOLTA, [tarefa, agora.toISOString(), ok]);
}

/** Um módulo do plano, como o `registry/plans.yaml` o escreve. */
export type EntitlementDoPlano = {
  readonly modulo: string;
  readonly ativo: boolean;
  readonly limites: Readonly<Record<string, unknown>>;
};

export class SubscricaoInexistente extends Error {
  override readonly name = "SubscricaoInexistente";
}

/**
 * Muda o plano de um tenant e os `entitlements` dele (critério 8).
 *
 * A instrução é uma só (`SQL_MUDAR_PLANO`); a transacção à volta existe para a
 * **recusa**: um tenant sem subscrição não muda de plano, e sem o `ROLLBACK` os
 * `entitlements` dele mudavam na mesma.
 */
export async function mudarPlano(
  bd: ClienteSql,
  tenantId: Uuid,
  plano: string,
  modulos: readonly EntitlementDoPlano[],
): Promise<{ readonly garantidos: number; readonly desligados: number }> {
  await bd.query("BEGIN");
  try {
    const { rows } = await bd.query(SQL_MUDAR_PLANO, [
      tenantId,
      plano,
      JSON.stringify(modulos),
    ]);
    const r = rows[0] ?? {};
    if (r.subscricoes !== 1 || r.tenants !== 1) {
      throw new SubscricaoInexistente(
        `o tenant ${tenantId} nao tem subscricao (ou nao existe): o plano nao muda`,
      );
    }
    await bd.query("COMMIT");
    return {
      garantidos: inteiroDaBase(r.garantidos, "garantidos"),
      desligados: inteiroDaBase(r.desactivados, "desactivados"),
    };
  } catch (erro) {
    await bd.query("ROLLBACK");
    throw erro;
  }
}

export class MotivoEmFalta extends Error {
  override readonly name = "MotivoEmFalta";
}

/** O que a porta de ops respondeu. */
export type RespostaDeOps = {
  readonly aprovacoes: number;
  readonly concluida: boolean;
  readonly repetida: boolean;
};

/**
 * Uma aprovação de ops da confirmação manual de um ciclo (critério 5).
 *
 * O `actorId` é a identidade da equipa que a consola autenticou (KAM-196); o
 * `motivo` é obrigatório. A segunda pessoa conclui.
 */
export async function aprovarPorOps(
  bd: ClienteSql,
  pedido: {
    readonly tenantId: Uuid;
    readonly chargeId: Uuid;
    readonly actorId: Uuid;
    readonly motivo: string;
    readonly valorMinor: Minor;
  },
): Promise<RespostaDeOps> {
  if (pedido.motivo.trim() === "") {
    throw new MotivoEmFalta("uma aprovacao de ops sem motivo nao se envia");
  }
  await bd.query("BEGIN");
  try {
    await bd.query(SQL_BILLING_CONTEXTO, [pedido.tenantId]);
    const { rows } = await bd.query(SQL_BILLING_CONFIRMAR_OPS, [
      pedido.chargeId,
      pedido.actorId,
      pedido.motivo,
      pedido.valorMinor.toString(),
    ]);
    await bd.query("COMMIT");
    const r = rows[0] ?? {};
    return {
      aprovacoes: r.aprovacoes === undefined ? 0 : inteiroDaBase(r.aprovacoes, "aprovacoes"),
      concluida: r.concluida === true,
      repetida: r.repetida === true,
    };
  } catch (erro) {
    await bd.query("ROLLBACK");
    throw erro;
  }
}

/**
 * A sombra da comissão, por tenant (critério 7; §11.1).
 *
 * Corre **sempre**, com `commission_enabled` desligado: é isso que «modo
 * sombra» quer dizer — calcula-se para medir, e nunca se factura. A taxa entra
 * por argumento e não tem omissão (ver `comissaoEmSombra`).
 */
export async function acumularSombra(
  bd: ClienteSql,
  opcoes: { readonly tenants: readonly Uuid[]; readonly taxaBps: bigint; readonly lote: number },
): Promise<number> {
  comissaoEmSombra(0n, opcoes.taxaBps);
  let gravadas = 0;
  for (const tenant of opcoes.tenants) {
    await bd.query("BEGIN");
    try {
      await bd.query(SQL_BILLING_CONTEXTO, [tenant]);
      const { rows } = await bd.query(SQL_SOMBRA_POR_MEDIR, [opcoes.lote]);
      for (const r of rows) {
        const base = minorDe(r.valor_minor);
        const escrita = await bd.query(SQL_SOMBRA_GRAVAR, [
          tenant,
          texto(r.order_id),
          texto(r.id),
          base.toString(),
          opcoes.taxaBps.toString(),
          comissaoEmSombra(base, opcoes.taxaBps).toString(),
        ]);
        gravadas += escrita.rowCount ?? 0;
      }
      await bd.query("COMMIT");
    } catch (erro) {
      await bd.query("ROLLBACK");
      throw erro;
    }
  }
  return gravadas;
}

