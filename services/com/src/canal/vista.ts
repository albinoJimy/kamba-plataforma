/**
 * O estado do canal que o painel do dono mostra (KAM-190, critério 7 do KAM-099).
 *
 * ```text
 * vistaDoCanal(r)   SQL_CANAL_DO_PAINEL         platform.tenant_channels, e o
 *                                               tenants.owner_channel_wa (KAM-216)
 *                   SQL_SINCRONIZACAO_DO_CANAL  platform.channel_coexistence (uma por canal)
 *                   SQL_NIVEL_DO_TENANT         platform.trust_level   (KAM-096)
 *                   ServicoDeTrust.avisosDoPainel                      (KAM-097)
 * ```
 *
 * ## Porque é que vive no COM, que não é o dono do canal
 *
 * O `onboarding-web` não tem rota para a base: em `prod` está só na rede `app`
 * (`infra/compose/docker-compose.prod.yml`), e dar-lhe a `data` era pôr uma
 * ligação ao PostgreSQL no único serviço que serve páginas a um navegador. Das
 * superfícies internas que ele já alcança, a do COM é a que tem as duas
 * barreiras que esta leitura precisa — a credencial (`com_internal_token`) e o
 * tenant num cabeçalho, que o repo-base injecta e a RLS confirma. A do GWY
 * (`/internal/channels`, KAM-016) não tem credencial, e o tenant vem no corpo.
 * **Lê e não escreve**: nenhuma das quatro consultas muda uma linha.
 *
 * ## O tenant é o do `ctx`, nas quatro leituras
 *
 * As três consultas deste ficheiro passam pelo `repo.noTenant`, que exige o
 * `tenant_id = $1` e o injecta. Os avisos passam pelo `RepositorioDeTrustSql` do
 * KAM-097, em modo `app`, sobre um cliente que **só** aceita o tenant do `ctx`
 * como primeiro parâmetro (`clienteDoTenant`): a consulta dele é a mesma forma, e
 * um tenant diferente levanta em vez de ler.
 *
 * ## Os quatro estados do painel, a partir de seis e de quatro
 *
 * `tenant_channels.estado` tem seis valores (§3.2) e a `channel_coexistence.estado`
 * quatro (§3.21); o painel mostra quatro (§3.56):
 *
 * ```text
 * sem linha em tenant_channels                         sem_canal
 * desligado, suspenso, encerrado                       desligado
 * pendente                                             a_sincronizar
 * ativo, restrito  + sincronização a_sincronizar       a_sincronizar
 * ativo, restrito  + o resto, ou sem sincronização     ativo
 * ```
 *
 * O `restrito` não vira um estado do painel: o canal continua ligado, e o que o
 * dono precisa de saber é que está limitado — vai no `restrito`, com a qualidade
 * ao lado. O `suspenso` e o `encerrado` são `desligado` **e** `restrito`: o
 * número não funciona, e religá-lo não é o que o dono deve fazer.
 */

import { avisoDoNumero, avisosDaBase, type QueAviso } from "@kamba/core-ts/avisos_meta";
import type { ClienteSql } from "@kamba/core-ts/eventos";
import { ServicoDeTrust, RepositorioDeTrustSql } from "@kamba/core-ts/trust";

import type { Registo } from "../adapters/registo_proprio/index.ts";
import { ok, type Resultado } from "../port/contrato.ts";

/** Os quatro estados do canal no painel (dicionário §3.56). */
export const ESTADOS_DO_CANAL_NO_PAINEL = ["ativo", "a_sincronizar", "desligado", "sem_canal"] as const;
export type EstadoDoCanalNoPainel = (typeof ESTADOS_DO_CANAL_NO_PAINEL)[number];

/** Quanto os clientes já pagaram e ainda não receberam, em unidade menor (KAM-676). */
export interface PorEntregar {
  readonly limiteMinor: bigint;
  readonly presoMinor: bigint;
  /** As encomendas por pagar, que já ocupam lugar. */
  readonly porPagarMinor: bigint;
  /** Por agora a loja só vende a quem paga ao receber. */
  readonly parada: boolean;
  /** O que pode valer uma encomenda de quem paga ao receber: só o limite do plano. */
  readonly tectoAoReceberMinor: bigint | null;
  /** Os números das encomendas que os clientes dizem que não receberam. */
  readonly naoRecebidas: readonly string[];
}

/** O que o painel mostra. Nenhum telefone, nenhum `phone_number_id`, nenhum identificador da Meta. */
export interface VistaDoCanal {
  readonly estado: EstadoDoCanalNoPainel;
  /**
   * O canal está limitado ou suspenso, e **religá-lo não é o passo**:
   * `tenant_channels.estado` em `restrito`, `suspenso` ou `encerrado`, ou a conta desactivada pela Meta. A página
   * não oferece a ligação a um canal destes — repetir o ES sobre uma suspensão
   * da Meta ou de T&S era o dano que o `sem_canal` existe para evitar.
   */
  readonly restrito: boolean;
  /** O que a Meta disse do número e está em vigor, e até quando (KAM-441), ou `null`. */
  readonly aviso: { readonly que: QueAviso; readonly ate: string | null } | null;
  /** A qualidade canónica do KAM-021 (`tenant_channels.quality_rating`), ou `null`. */
  readonly qualidade: string | null;
  /** O escalão de conversas que a Meta anunciou (`tenant_channels.messaging_limit`), ou `null`. */
  readonly escalao: string | null;
  /** O nível de confiança do KAM-096 (`trust_level.nivel`), ou `null` antes do K1. */
  readonly nivel: number | null;
  /** Em que ponto está a visita da KAMBÁ à loja (KAM-677). O nível 2 pede-a `confirmada`. `null` sem nível. */
  readonly visita: "falta" | "registada" | "confirmada" | null;
  /** O tecto por pedido do KAM-096, em unidade menor, ou `null`. */
  readonly tectoPedidoMinor: bigint | null;
  /** O que a loja tem pago e por entregar, e o limite (KAM-676). `null` com a regra desligada. */
  readonly porEntregar: PorEntregar | null;
  readonly currency: string | null;
  /** Os códigos públicos das sanções em vigor, do mais recente para o mais antigo (KAM-097). */
  readonly avisos: readonly string[];
  /**
   * O canal do dono que a troca de telefone guardou (`tenants.owner_channel_wa`,
   * KAM-216): `true`, `false`, ou `null` sem canal ou sem valor. **Não decide**:
   * quem decide é o `canalNoPainel` do `onboarding-web`, que só abre o WhatsApp
   * com o `true` exacto e o canal `ativo`. É um booleano e não um telefone.
   */
  readonly ownerChannelWa: boolean | null;
}

/**
 * O canal da PME do tenant. **Um**, e escolhido por uma ordem total: o que está
 * ligado primeiro, e o `id` a desempatar, para a resposta não depender do plano.
 * Os de `origem = 'plataforma'` não entram: são o Fluxo B, que o ADR-011 recusa
 * em produção, e não são o número do dono.
 *
 * **Com o canal do dono do tenant na mesma linha** (KAM-216): o
 * `tenants.owner_channel_wa`, pelo `JOIN` na chave. A `tenants` não tem
 * `tenant_id`, e o repo-base só aceita uma consulta com `tenant_id = $1`; o
 * filtro é o do canal, e a RLS das duas tabelas é a do contexto. Sem canal não
 * há linha, e sem canal o dono tem o painel de qualquer modo.
 */
export const SQL_CANAL_DO_PAINEL = `
  SELECT c.id::text AS channel_id, c.estado, c.quality_rating, c.messaging_limit,
         c.motivo_restricao, c.avisos_meta, t.owner_channel_wa
    FROM platform.tenant_channels c
    JOIN platform.tenants t ON t.id = c.tenant_id
   WHERE c.tenant_id = $1 AND c.origem = 'pme'
   ORDER BY CASE c.estado
              WHEN 'ativo' THEN 0
              WHEN 'restrito' THEN 1
              WHEN 'pendente' THEN 2
              ELSE 3
            END,
            c.id
   LIMIT 1
`;

/**
 * A sincronização de um canal (KAM-017). **Uma por canal**, pela
 * `channel_coexistence_canal_uq` da `0018`: o predicado que decide é o
 * `channel_id`, e é ele que o *gate* 8 mede.
 */
export const SQL_SINCRONIZACAO_DO_CANAL = `
  SELECT estado
    FROM platform.channel_coexistence
   WHERE tenant_id = $1 AND channel_id = $2::uuid
`;

/** O nível do tenant (KAM-096), e quanto vale uma encomenda: o menor entre o tecto dele e o do plano, como no `cabeNoTecto` (KAM-439). */
export const SQL_NIVEL_DO_TENANT = `
  SELECT t.nivel, least(t.tecto_pedido_minor, platform.ten_tecto(t.tenant_id, 'manual_max_minor')) AS tecto_pedido_minor, t.currency,
         platform.ten_tecto(t.tenant_id, 'manual_max_minor') AS tecto_ao_receber_minor,
         t.por_entregar_max_minor, p.preso_minor, p.por_pagar_minor, p.parado, p.nao_recebidas,
         coalesce((SELECT v.estado FROM platform.store_visit v
                    WHERE v.tenant_id = t.tenant_id AND v.estado IN ('registada', 'confirmada')), 'falta') AS visita
    FROM platform.trust_level t
    LEFT JOIN LATERAL platform.por_entregar(NULL) p ON t.por_entregar_max_minor IS NOT NULL
   WHERE t.tenant_id = $1
`;

/** O estado do painel, pela tabela da nota do módulo. */
export function estadoNoPainel(estadoDoCanal: string | null, sincronizacao: string | null): EstadoDoCanalNoPainel {
  if (estadoDoCanal === null) return "sem_canal";
  if (estadoDoCanal === "desligado" || estadoDoCanal === "suspenso" || estadoDoCanal === "encerrado") return "desligado";
  if (estadoDoCanal === "pendente") return "a_sincronizar";
  return sincronizacao === "a_sincronizar" ? "a_sincronizar" : "ativo";
}

/**
 * Um `ClienteSql` sobre o repo-base, que **só** serve o tenant do `ctx`.
 *
 * O `RepositorioDeTrustSql` passa o tenant como `$1`; o repo-base injecta-o e
 * exige o `tenant_id = $1` na consulta. Um primeiro parâmetro diferente é um
 * defeito de quem chama — levanta, em vez de ler outro tenant.
 */
export function clienteDoTenant(r: Pick<Registo, "repo">): ClienteSql {
  return {
    async query(sql, parametros = []) {
      if (parametros[0] !== r.repo.tenantId) {
        throw new Error("o cliente do painel so le o tenant do ctx");
      }
      const rows = (await r.repo.noTenant(sql, parametros.slice(1))) as Record<string, unknown>[];
      return { rows, rowCount: rows.length };
    },
  };
}

function texto(valor: unknown): string | null {
  return valor === null || valor === undefined ? null : String(valor);
}

function porEntregar(l: Readonly<Record<string, unknown>> | undefined): PorEntregar | null {
  if (l === undefined || (l["por_entregar_max_minor"] ?? null) === null) return null;
  const minor = (coluna: string): bigint => BigInt(String(l[coluna] ?? 0));
  return {
    limiteMinor: minor("por_entregar_max_minor"),
    presoMinor: minor("preso_minor"),
    porPagarMinor: minor("por_pagar_minor"),
    parada: l["parado"] === true,
    tectoAoReceberMinor: (l["tecto_ao_receber_minor"] ?? null) === null ? null : minor("tecto_ao_receber_minor"),
    naoRecebidas: ((l["nao_recebidas"] ?? []) as readonly { numero: unknown }[]).map((n) => String(n.numero)),
  };
}

/** O estado do canal do tenant do `ctx`. Lê e não escreve. */
function visita(v: unknown): VistaDoCanal["visita"] {
  return v === "falta" || v === "registada" || v === "confirmada" ? v : null;
}

export async function vistaDoCanal(r: Pick<Registo, "repo">): Promise<Resultado<VistaDoCanal>> {
  const canal = (await r.repo.noTenant(SQL_CANAL_DO_PAINEL))[0];
  const channelId = canal === undefined ? null : String(canal["channel_id"]);
  const sincronizacao =
    channelId === null ? undefined : (await r.repo.noTenant(SQL_SINCRONIZACAO_DO_CANAL, [channelId]))[0];
  const nivel = (await r.repo.noTenant(SQL_NIVEL_DO_TENANT))[0];
  const trust = new ServicoDeTrust({ repositorio: new RepositorioDeTrustSql(clienteDoTenant(r), "app") });
  const avisos = await trust.avisosDoPainel(r.repo.tenantId);
  const estadoDoCanal = texto(canal?.["estado"]);
  const aviso =
    canal === undefined || estadoDoCanal === null || estadoDoCanal === "suspenso" || estadoDoCanal === "encerrado"
      ? null
      : avisoDoNumero(estadoDoCanal, texto(canal["motivo_restricao"]), avisosDaBase(canal["avisos_meta"]), new Date());
  return ok({
    estado: estadoNoPainel(estadoDoCanal, texto(sincronizacao?.["estado"])),
    restrito: estadoDoCanal === "restrito" || estadoDoCanal === "suspenso" || estadoDoCanal === "encerrado" || aviso?.que === "conta_desactivada",
    aviso,
    qualidade: texto(canal?.["quality_rating"]),
    escalao: texto(canal?.["messaging_limit"]),
    nivel: nivel === undefined ? null : Number(nivel["nivel"]),
    visita: visita(nivel?.["visita"]),
    tectoPedidoMinor: nivel === undefined ? null : BigInt(String(nivel["tecto_pedido_minor"])),
    porEntregar: porEntregar(nivel),
    currency: texto(nivel?.["currency"]),
    avisos,
    ownerChannelWa: typeof canal?.["owner_channel_wa"] === "boolean" ? canal["owner_channel_wa"] : null,
  });
}
