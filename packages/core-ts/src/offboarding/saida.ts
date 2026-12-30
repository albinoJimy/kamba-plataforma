/**
 * O que o dono vê e pede depois de encerrar a loja (KAM-098): o estado do pedido, outra geração dos dados, e o
 * certificado de eliminação.
 *
 * Corre no processo de lote, como `kamba_batch`: a `platform.offboarding_run` não se lê com o `kamba_app`. O
 * `onboarding-web` pergunta pela rota interna, com o tenant da sessão.
 *
 * ## O certificado passa de um lado para o outro pela fase
 *
 * O `offboarding-dados` (Python) assina o documento e guarda-o no `resultado` da fase `certificado`, que fica
 * `em_curso`. Não tem a chave do email do dono nem a senha da caixa, e por isso não o entrega. Quem entrega é o
 * `onboarding-web`: por email, a pedido do lote, ou quando o dono o descarrega no painel. A entrega escreve-se aqui, em
 * `resultado.entrega`, e na volta seguinte o Python apaga o contacto do dono e conclui a fase.
 *
 * O documento não leva dados pessoais (tabelas, contagens, fundamentos e o identificador da loja): pode ficar.
 */

import type { ClienteSql } from "./encerramento.ts";
import { auditar, emTransaccao, fases, marcar } from "./encerramento.ts";
import {
  DIAS_DE_CANCELAMENTO,
  FASES,
  PedidoError,
  cancelavel,
  type EstadoDaFase,
  type Fase,
  type Origem,
} from "./contrato.ts";

/**
 * A flag, no `onboarding-web` (a página e os emails) e no `onboarding-lote` (pedir que se mandem os certificados). Só
 * `ligada` a liga. O `onboarding-web` precisa também da `KAMBA_CODIGO_POR_EMAIL`.
 */
export const VARIAVEL_DA_SAIDA = "KAMBA_SAIDA_DA_LOJA";

export function saidaDaLojaLigada(env: Readonly<Record<string, string | undefined>>): boolean {
  return env[VARIAVEL_DA_SAIDA]?.trim() === "ligada";
}

const HORA_MS = 3_600_000;
const DIA_MS = 24 * HORA_MS;

/** Entre duas gerações pedidas pelo dono. *Proposta*: cada uma lê a loja inteira. */
export const INTERVALO_ENTRE_GERACOES_MS = HORA_MS;

/** A última geração pede-se até tantas horas antes da purga, para acabar antes dela. *Proposta*. */
export const FOLGA_ANTES_DA_PURGA_MS = DIA_MS;

/** Entre duas tentativas de mandar o mesmo certificado. *Proposta*. */
export const INTERVALO_DA_ENTREGA_MS = 6 * HORA_MS;

/** Quantos certificados se entregam por volta. *Proposta*. */
export const ENTREGAS_POR_VOLTA = 20;

export const CANAIS_DA_ENTREGA = ["email", "painel"] as const;
export type CanalDaEntrega = (typeof CANAIS_DA_ENTREGA)[number];

/** Como estão os dados que o dono leva: por fazer, prontos, prontos com outra geração a caminho, ou já fora de alcance. */
export type EstadoDosDados = "por_fazer" | "prontos" | "a_refazer" | "fechados";

export interface VistaDaSaida {
  readonly origem: Origem;
  readonly d0: Date;
  readonly canceladoAt: Date | null;
  /** `null` quando já não se cancela: passou o prazo, foi a KAMBÁ que fechou, ou já se cancelou. */
  readonly cancelavelAte: Date | null;
  readonly fases: readonly { readonly fase: Fase; readonly estado: EstadoDaFase; readonly prazoAt: Date }[];
  /** O que a loja ainda tem de fechar para os dados saírem. */
  readonly porFechar: { readonly encomendas: number; readonly reservas: number; readonly reembolsos: number };
  readonly dados: { readonly estado: EstadoDosDados; readonly geradoAt: Date | null; readonly podeRefazer: boolean };
  readonly certificado: boolean;
}

const instante = (valor: unknown): Date | null => {
  const d = typeof valor === "string" ? new Date(valor) : null;
  return d === null || Number.isNaN(d.getTime()) ? null : d;
};
const contagem = (valor: unknown): number => (typeof valor === "number" ? valor : 0);

type Linhas = Awaited<ReturnType<typeof fases>>;

/** Pode pedir-se outra geração? Só de um pedido vivo, com uma já feita, e com tempo antes da purga. */
function podeRefazer(linhas: Linhas, agora: Date): boolean {
  const e = linhas.get("exportacao");
  const purga = linhas.get("purga");
  if (e?.estado !== "concluida" || purga?.estado !== "pendente") return false;
  if (linhas.get("verificacao")?.resultado["cancelado_at"] !== undefined) return false;
  const gerado = instante(e.resultado["gerado_at"]);
  return (
    (gerado === null || agora.getTime() - gerado.getTime() >= INTERVALO_ENTRE_GERACOES_MS) &&
    purga.prazoAt.getTime() - agora.getTime() > FOLGA_ANTES_DA_PURGA_MS
  );
}

/**
 * Ainda há pacote? Antes da purga, e numa que uma disputa parou antes de apagar o que fosse (`apagou`).
 */
function haPacote(linhas: Linhas): boolean {
  const p = linhas.get("purga");
  return p?.estado === "pendente" || (p?.estado === "suspensa_disputa" && p.resultado["apagou"] !== true);
}

/**
 * A chave do pacote que o dono pode descarregar, ou `null`. Depois de a purga começar não há: o objecto sai com ela.
 * Uma geração nova a caminho não tira a anterior, que continua a descarregar-se.
 */
function chaveDoPacote(linhas: Linhas): string | null {
  const e = linhas.get("exportacao");
  if (e === undefined || !haPacote(linhas)) return null;
  if (linhas.get("verificacao")?.resultado["cancelado_at"] !== undefined) return null;
  const chave = e.resultado["chave"];
  return typeof chave === "string" && chave !== "" ? chave : null;
}

/** O pedido de encerramento desta loja, ou `null` se não há nenhum. */
export function estadoDaSaida(bd: ClienteSql, tenantId: string, agora: Date): Promise<VistaDaSaida | null> {
  return emTransaccao(bd, tenantId, async () => {
    const linhas = await fases(bd, tenantId);
    const v = linhas.get("verificacao");
    if (v === undefined) return null;
    const origem = v.resultado["origem"] as Origem;
    const canceladoAt = instante(v.resultado["cancelado_at"]);
    const ainda =
      canceladoAt === null && origem === "titular" && cancelavel(v.prazoAt, agora) && linhas.get("revogacao")?.estado !== "concluida";
    const pendentes = linhas.get("pendentes")?.resultado ?? {};
    const e = linhas.get("exportacao");
    const pronto = chaveDoPacote(linhas) !== null;
    const fechados = !haPacote(linhas) && canceladoAt === null;
    return {
      origem,
      d0: v.prazoAt,
      canceladoAt,
      cancelavelAte: ainda ? new Date(v.prazoAt.getTime() + DIAS_DE_CANCELAMENTO * DIA_MS) : null,
      fases: FASES.flatMap((fase) => {
        const l = linhas.get(fase);
        return l === undefined ? [] : [{ fase, estado: l.estado, prazoAt: l.prazoAt }];
      }).sort((a, b) => a.prazoAt.getTime() - b.prazoAt.getTime()),
      porFechar: {
        encomendas: contagem(pendentes["encomendas"]),
        reservas: contagem(pendentes["reservas"]),
        reembolsos: contagem(pendentes["reembolsos"]),
      },
      dados: {
        estado: fechados ? "fechados" : !pronto ? "por_fazer" : e?.estado === "concluida" ? "prontos" : "a_refazer",
        geradoAt: pronto ? instante(e?.resultado["gerado_at"]) : null,
        podeRefazer: podeRefazer(linhas, agora),
      },
      certificado: linhas.get("certificado")?.resultado["documento"] !== undefined,
    };
  });
}

/** Quando é que o último pedido desta loja se cancelou, ou `null`. Ver o `provasConferidasNaBase`. */
export async function canceladoEm(bd: ClienteSql, tenantId: string): Promise<Date | null> {
  return emTransaccao(bd, tenantId, async () => instante((await fases(bd, tenantId)).get("verificacao")?.resultado["cancelado_at"]));
}

/** Onde está o pacote dos dados, no armazenamento desta loja. */
export async function pacoteDaSaida(bd: ClienteSql, tenantId: string): Promise<string | null> {
  return emTransaccao(bd, tenantId, async () => {
    const chave = chaveDoPacote(await fases(bd, tenantId));
    if (chave !== null) await auditar(bd, tenantId, "exportacao", "descarregada");
    return chave;
  });
}

/**
 * Pede outra geração dos dados (critério 4: «nova geração a pedido»). A fase volta a `pendente`, e o
 * `offboarding-dados` corre-a na volta seguinte. O resultado fica, para o pacote anterior continuar a servir até lá.
 */
export function pedirNovaExportacao(bd: ClienteSql, tenantId: string, agora: Date): Promise<void> {
  return emTransaccao(bd, tenantId, async () => {
    const linhas = await fases(bd, tenantId);
    if (!podeRefazer(linhas, agora)) throw new PedidoError("agora nao se pede outra geracao");
    await marcar(bd, tenantId, "exportacao", "pendente", linhas.get("exportacao")?.resultado ?? {});
    await auditar(bd, tenantId, "exportacao", "geracao_pedida");
  });
}

/** O certificado assinado, como o `offboarding-dados` o guardou. */
export type Certificado = Readonly<Record<string, unknown>>;

/** O certificado desta loja, para o dono o descarregar, ou `null` se ainda não há. */
export function certificadoDaSaida(bd: ClienteSql, tenantId: string): Promise<Certificado | null> {
  return emTransaccao(bd, tenantId, async () => {
    const doc = (await fases(bd, tenantId)).get("certificado")?.resultado["documento"];
    return typeof doc === "object" && doc !== null ? (doc as Certificado) : null;
  });
}

/**
 * Reserva os certificados por entregar: escreve a tentativa **antes** de os devolver. Dois processos não mandam o mesmo, e
 * um que morra a meio deixa-o para daí a `INTERVALO_DA_ENTREGA_MS`.
 */
export const SQL_RESERVAR_CERTIFICADOS = `
  UPDATE platform.offboarding_run o
     SET resultado = o.resultado || jsonb_build_object('tentado_at', $1::text)
   WHERE o.fase = 'certificado' AND o.tenant_id IN (
     SELECT c.tenant_id FROM platform.offboarding_run c
      WHERE c.fase = 'certificado' AND c.estado = 'em_curso'
        AND c.resultado ? 'documento' AND NOT (c.resultado ? 'entrega')
        AND (NOT (c.resultado ? 'tentado_at') OR (c.resultado ->> 'tentado_at')::timestamptz <= $2::timestamptz)
      ORDER BY c.prazo_at, c.tenant_id
      LIMIT $3
      FOR UPDATE SKIP LOCKED)
  RETURNING o.tenant_id::text AS tenant_id, o.resultado -> 'documento' AS documento`;

export interface CertificadoPorEntregar {
  readonly tenantId: string;
  readonly documento: Certificado;
}

export async function certificadosPorEntregar(bd: ClienteSql, agora: Date): Promise<CertificadoPorEntregar[]> {
  const antes = new Date(agora.getTime() - INTERVALO_DA_ENTREGA_MS);
  const { rows } = await bd.query(SQL_RESERVAR_CERTIFICADOS, [agora.toISOString(), antes, ENTREGAS_POR_VOLTA]);
  return rows.map((r) => ({ tenantId: String(r["tenant_id"]), documento: r["documento"] as Certificado }));
}

/** Escreve por onde o dono recebeu o certificado. Só a primeira vez conta, e só se há certificado. */
export function certificadoEntregue(bd: ClienteSql, tenantId: string, canal: CanalDaEntrega, agora: Date): Promise<void> {
  return emTransaccao(bd, tenantId, async () => {
    const c = (await fases(bd, tenantId)).get("certificado");
    if (c === undefined || c.estado !== "em_curso" || c.resultado["documento"] === undefined || c.resultado["entrega"] !== undefined) return;
    await marcar(bd, tenantId, "certificado", c.estado, { ...c.resultado, entrega: { canal, at: agora.toISOString() } });
    await auditar(bd, tenantId, "certificado", `entregue:${canal}`);
  });
}

/** Um corte das sessões do painel que não passa: 9999-12-31. */
const PARA_SEMPRE = 253_402_300_799;

/**
 * Fecha o painel de uma loja que **mudou de dono**, antes de se escrever a entrega. A volta seguinte apaga a troca, e sem ela
 * o número do dono anterior voltava a entrar e a ler as encomendas que ficam. Numa loja que não trocou, o dono continua a entrar.
 */
export const SQL_FECHAR_O_PAINEL = `
  INSERT INTO platform.painel_revogacao AS r (tenant_id, ate, expira_at)
  SELECT $1::uuid, $2::bigint, to_timestamp($2::bigint)
   WHERE EXISTS (SELECT 1 FROM platform.owner_phone_changes WHERE tenant_id = $1::uuid AND estado = 'feita')
  ON CONFLICT (tenant_id) WHERE ate IS NOT NULL DO UPDATE
     SET ate = greatest(r.ate, EXCLUDED.ate), expira_at = greatest(r.expira_at, EXCLUDED.expira_at)`;

/** Como `kamba_app`, e sob a RLS da loja. */
export function fecharOPainelSeTrocou(bd: ClienteSql, tenantId: string): Promise<void> {
  return emTransaccao(bd, tenantId, async () => {
    await bd.query(SQL_FECHAR_O_PAINEL, [tenantId, PARA_SEMPRE]);
  });
}
