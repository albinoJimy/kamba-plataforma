/**
 * O que uma loja lê da mensalidade dela (KAM-534): a página «Mensalidade» do painel. Como `kamba_app`, no contexto
 * da loja. Só escreve uma coisa: que o dono diz que já transferiu (KAM-605).
 *
 * O dinheiro sai da base em texto: um `bigint` dentro de um `jsonb` chegava como vírgula flutuante.
 */

import type { ClienteSql } from "../eventos/publicador.ts";
import { type DataCivil, dataEmLuanda } from "./billing.ts";
import { type PassoDaRegua, ultimoDiaParaPagar } from "./regua.ts";
import type { Minor } from "./tipos.ts";

export type ParcelaDoMes = { readonly tipo: "base" | "acordo" | "modulo"; readonly modulo: string | null; readonly valorMinor: Minor };

export type DeclaracaoDoMes = {
  readonly referencia: string;
  readonly em: Date;
  /** Uma pessoa da KAMBÁ procurou, e não encontrou. */
  readonly recusada: boolean;
  /** Enquanto não houver resposta, o assistente não pára. Falso com o tecto passado, ou com a loja já parada. */
  readonly segura: boolean;
};

export type MesDaLoja = {
  /** A cobrança: o que o formulário do «já transferi» manda de volta. */
  readonly id: string;
  /** Os primeiros oito algarismos do id da cobrança: o que a loja escreve na transferência, e a consola mostra. */
  readonly referencia: string;
  readonly inicio: DataCivil;
  /** O último dia, inclusive. */
  readonly fim: DataCivil;
  readonly valorMinor: Minor;
  readonly paga: boolean;
  readonly pagarPara: string | null;
  readonly parcelas: readonly ParcelaDoMes[];
  /** Uma pessoa da KAMBÁ já viu o dinheiro, e falta a segunda. */
  readonly vista: boolean;
  /** O último dia para pagar, pelo último aviso que chegou ao dono. `null` antes do primeiro. */
  readonly ate: DataCivil | null;
  /** O dono já foi avisado de que o assistente pára. Só com a paragem ligada. */
  readonly avisadoDaParagem: boolean;
  /** O dono disse que já transferiu este mês (KAM-605). */
  readonly declarada: DeclaracaoDoMes | null;
};

export type MensalidadeDaLoja = {
  readonly estado: "ativa" | "em_atraso" | "suspensa";
  readonly paradoEm: Date | null;
  /** O primeiro dia que se paga. */
  readonly testeAte: DataCivil | null;
  readonly emTeste: boolean;
  /** O número só vive na plataforma: parado o assistente, ninguém tem um telemóvel onde responder. */
  readonly semTelemovel: boolean;
  /** O mês seguinte, com o que vai custar. Sem parcelas: não há preço, e nada se cobra. */
  readonly proximo: { readonly inicio: DataCivil; readonly parcelas: readonly ParcelaDoMes[] };
  /** Os que estão por pagar, e os três últimos pagos, do mais recente para o mais antigo. */
  readonly meses: readonly MesDaLoja[];
};

const PARCELA = "jsonb_build_object('tipo', i.tipo, 'modulo', i.modulo, 'valor', i.valor_minor::text) ORDER BY i.tipo <> 'base', i.tipo, i.modulo";

export const SQL_MENSALIDADE_DA_LOJA = `
  SELECT s.estado, s.assistente_parado_em, s.teste_ate::text, s.teste_ate > $2::date AS em_teste, n.inicio::text AS proximo,
         EXISTS (SELECT 1 FROM platform.tenant_channels k
                  WHERE k.tenant_id = s.tenant_id AND k.channel_mode = 'cloud_only'
                    AND k.estado IN ('ativo', 'restrito')) AS sem_telemovel,
         (SELECT jsonb_agg(${PARCELA}) FROM platform.mensalidade_parcelas(s.tenant_id, n.inicio) i) AS parcelas
    FROM platform.subscriptions s
    CROSS JOIN LATERAL (SELECT platform.mensalidade_proximo_inicio(s.tenant_id, $2::date) AS inicio) n
   WHERE s.tenant_id = $1::uuid AND s.estado <> 'cancelada'
`;

export const SQL_MESES_DA_LOJA = `
  SELECT p.id::text AS id, left(p.id::text, 8) AS referencia, lower(c.periodo)::text AS inicio, (upper(c.periodo) - 1)::text AS fim,
         p.amount_minor::text AS valor, c.estado, c.pagar_para,
         (SELECT jsonb_agg(${PARCELA}) FROM platform.billing_cycle_items i
           WHERE i.tenant_id = c.tenant_id AND i.billing_cycle_id = c.id) AS parcelas,
         EXISTS (SELECT 1 FROM platform.billing_ops_approvals a WHERE a.tenant_id = c.tenant_id AND a.charge_id = p.id) AS vista,
         d.passo, d.entregue_at,
         k.referencia AS declarada, k.declarado_at, k.recusado_at IS NOT NULL AS recusada, k.segura,
         k.recusado_at > d.entregue_at AS por_repetir
    FROM (SELECT x.*, row_number() OVER (PARTITION BY x.estado = 'paga' ORDER BY lower(x.periodo) DESC) AS n
            FROM platform.billing_cycles x
           WHERE x.tenant_id = $1::uuid AND x.estado IN ('cobranca_emitida', 'em_atraso', 'paga')) c
    JOIN platform.payment_charges p ON p.tenant_id = c.tenant_id AND p.billing_cycle_id = c.id
    LEFT JOIN LATERAL (SELECT b.passo, b.entregue_at FROM platform.billing_dunning_steps b
                        WHERE b.tenant_id = c.tenant_id AND b.billing_cycle_id = c.id AND b.entregue_at IS NOT NULL
                        ORDER BY b.entregue_at DESC LIMIT 1) d ON true
    LEFT JOIN platform.billing_payment_claims k ON k.tenant_id = c.tenant_id AND k.billing_cycle_id = c.id
   WHERE c.estado <> 'paga' OR c.n <= 3
   ORDER BY lower(c.periodo) DESC
`;

type EmJson = { readonly tipo: ParcelaDoMes["tipo"]; readonly modulo: string | null; readonly valor: string };
const parcelasDe = (v: unknown): ParcelaDoMes[] =>
  ((v ?? []) as EmJson[]).map((p) => ({ tipo: p.tipo, modulo: p.modulo, valorMinor: BigInt(p.valor) as Minor }));
const instante = (v: unknown): Date => (v instanceof Date ? v : new Date(String(v)));

export type DesfechoDaDeclaracao = "declarada" | "ja_declarada" | "ja_pago" | "sem_mes" | "referencia_invalida";
export const SQL_DECLARAR_TRANSFERENCIA = "SELECT platform.mensalidade_declarar($1::uuid, $2) AS desfecho";

/** O dono diz que já transferiu um mês (KAM-605). Só escreve a declaração: quem dá o mês por pago são duas pessoas da KAMBÁ. */
export async function declararTransferencia(cliente: ClienteSql, cobranca: string, referencia: string): Promise<DesfechoDaDeclaracao> {
  return (await cliente.query(SQL_DECLARAR_TRANSFERENCIA, [cobranca, referencia])).rows[0]!["desfecho"] as DesfechoDaDeclaracao;
}

/** `null`: a loja ainda não tem assinatura (não ficou activa, ou nunca correu a régua). */
export async function mensalidadeDaLoja(cliente: ClienteSql, tenantId: string, agora: Date): Promise<MensalidadeDaLoja | null> {
  const s = (await cliente.query(SQL_MENSALIDADE_DA_LOJA, [tenantId, dataEmLuanda(agora)])).rows[0];
  if (s === undefined) return null;
  const meses = (await cliente.query(SQL_MESES_DA_LOJA, [tenantId])).rows;
  const parcelas = parcelasDe(s["parcelas"]);
  return {
    estado: s["estado"] as MensalidadeDaLoja["estado"],
    paradoEm: s["assistente_parado_em"] === null ? null : instante(s["assistente_parado_em"]),
    testeAte: s["teste_ate"] as string | null,
    emTeste: s["em_teste"] === true,
    semTelemovel: s["sem_telemovel"] === true,
    proximo: { inicio: String(s["proximo"]), parcelas: parcelas.some((p) => p.tipo === "base") ? parcelas : [] },
    meses: meses.map((m) => ({
      id: String(m["id"]),
      referencia: String(m["referencia"]),
      inicio: String(m["inicio"]),
      fim: String(m["fim"]),
      valorMinor: BigInt(String(m["valor"])) as Minor,
      paga: m["estado"] === "paga",
      pagarPara: m["pagar_para"] as string | null,
      parcelas: parcelasDe(m["parcelas"]),
      vista: m["vista"] === true,
      // Um aviso de antes de não encontrarmos a transferência já não dá a data: sai outro (KAM-605).
      ate: m["passo"] === null || m["passo"] === "paragem" || m["por_repetir"] === true ? null : ultimoDiaParaPagar(m["passo"] as PassoDaRegua, dataEmLuanda(instante(m["entregue_at"]))),
      avisadoDaParagem: m["passo"] === "aviso",
      declarada:
        m["declarada"] === null
          ? null
          : { referencia: String(m["declarada"]), em: instante(m["declarado_at"]), recusada: m["recusada"] === true, segura: m["segura"] === true },
    })),
  };
}
