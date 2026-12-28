/**
 * Os avisos ao dono que não chegaram ao WhatsApp dele, vistos no painel (KAM-434).
 *
 * O AGR grava uma linha `dono` na `platform.held_notices` por aviso. Aqui mostram-se os que esperam
 * que ele escreva (`guardado`), os que talvez não tenham chegado e por isso não se repetem
 * (`por_avisar`), e a falta do contacto do dono, sem o qual nada sai. Só leitura, como `kamba_app`
 * e sob a RLS do tenant da sessão.
 */

import { linhasDaInscricao, numaLigacaoDaInscricao, type PoolDaInscricao } from "@kamba/core-ts/inscricao";
import { comTenant } from "@kamba/core-ts/tenant_guard";

import { dataEmLuanda, escapar } from "./pagina.ts";

/** Quantos avisos se mostram de cada tipo, e por quantos dias os que talvez não tenham chegado. */
export const TECTO_DOS_AVISOS = 20;
export const DIAS_DOS_INCERTOS = 7;
/** Um aviso por enviar há menos disto está a juntar-se aos seguintes, e não precisa do dono. */
export const MINUTOS_A_JUNTAR = 10;

export const SQL_AVISOS_AO_DONO = `
  SELECT h.tipo, h.estado, h.motivo, h.criado_at, o.id::text AS order_id, o.numero_publico
    FROM platform.held_notices h
    LEFT JOIN platform.orders_mirror o ON o.tenant_id = h.tenant_id AND o.id = h.order_id
   WHERE h.tenant_id = $1 AND h.destinatario = 'dono' AND h.estado = $2
     AND ($2 = 'guardado' OR h.mudado_at > now() - make_interval(days => $3::int))
     AND (h.motivo <> 'por_enviar' OR h.criado_at < now() - make_interval(mins => $4::int))
   ORDER BY h.criado_at DESC, h.event_id
   LIMIT $5`;

export const SQL_HA_DONO = `
  SELECT EXISTS (SELECT 1 FROM platform.contacts
                  WHERE tenant_id = $1 AND papel = 'dono' AND erased_at IS NULL AND merged_into IS NULL) AS ha`;

export interface AvisoAoDono {
  readonly tipo: string;
  readonly motivo: string;
  readonly criadoAt: string;
  readonly orderId: string | null;
  readonly numeroPublico: string | null;
}

export interface AvisosAoDono {
  readonly haDono: boolean;
  readonly porDar: readonly AvisoAoDono[];
  readonly incertos: readonly AvisoAoDono[];
}

export interface LeitorDosAvisosAoDono {
  avisosAoDono(tenantId: string): Promise<AvisosAoDono>;
}

export class AvisosAoDonoNaBase implements LeitorDosAvisosAoDono {
  readonly #pool: PoolDaInscricao;

  constructor(pool: PoolDaInscricao) {
    this.#pool = pool;
  }

  async avisosAoDono(tenantId: string): Promise<AvisosAoDono> {
    return numaLigacaoDaInscricao(this.#pool, (bd) =>
      comTenant(bd, tenantId, async (tx) => {
        const ler = async (estado: string): Promise<AvisoAoDono[]> =>
          (await linhasDaInscricao(tx, SQL_AVISOS_AO_DONO, [tenantId, estado, DIAS_DOS_INCERTOS, MINUTOS_A_JUNTAR, TECTO_DOS_AVISOS])).map((l) => ({
            tipo: String(l["tipo"]),
            motivo: String(l["motivo"]),
            criadoAt: new Date(l["criado_at"] as string | Date).toISOString(),
            orderId: l["order_id"] === null ? null : String(l["order_id"]),
            numeroPublico: l["numero_publico"] === null ? null : String(l["numero_publico"]),
          }));
        const [dono] = await linhasDaInscricao(tx, SQL_HA_DONO, [tenantId]);
        return { haDono: dono?.["ha"] === true, porDar: await ler("guardado"), incertos: await ler("por_avisar") };
      }),
    );
  }
}

const NOMES_DOS_AVISOS: Readonly<Record<string, string>> = {
  "order.created": "Nova encomenda",
  "payment.confirmed": "Pagamento confirmado",
  "payment.manual_confirmed": "Pagamento confirmado",
  "stock.low": "Stock baixo",
  "order.cancelled": "Encomenda cancelada pelo cliente",
  "order.exception": "Encomenda por resolver",
  "catalog.name_reviewed": "Nome de produto decidido",
  "tenant.limitation_changed": "Limitação da loja",
  "conversation.handoff_blocked": "Cliente à espera de uma pessoa",
  "channel.updated": "Mudança no número de WhatsApp da loja",
};

/** Os que se vêem na página do canal, e não na dos produtos. */
const A_PAGINA_DO_CANAL: ReadonlySet<string> = new Set(["tenant.limitation_changed", "channel.updated"]);

function lista(avisos: readonly AvisoAoDono[]): string {
  const linhas = avisos.map((a) => {
    const nome = escapar(NOMES_DOS_AVISOS[a.tipo] ?? "Aviso");
    // KAM-447: não há página do painel que o resolva, e o aviso sai sem ligação.
    if (a.tipo === "conversation.handoff_blocked") return `<li>${nome}, ${escapar(dataEmLuanda(a.criadoAt))}</li>`;
    const que =
      a.orderId === null || a.numeroPublico === null
        ? `<a href="/painel/${A_PAGINA_DO_CANAL.has(a.tipo) ? "canal" : "produtos"}">${nome}</a>`
        : `${nome} <a href="/painel/encomendas/${encodeURIComponent(a.orderId)}">${escapar(a.numeroPublico)}</a>`;
    return `<li>${que}, ${escapar(dataEmLuanda(a.criadoAt))}</li>`;
  });
  return `<ul>${linhas.join("\n")}</ul>`;
}

/** O que falta fazer para os avisos saírem. A conversa com um colega só se diz se for essa a razão. */
function comoOsRecebe(porDar: readonly AvisoAoDono[]): string {
  // Um aviso guardado com este motivo é um que o envio recusou por a Meta ter parado o número (KAM-441).
  if (porDar.some((a) => a.motivo === "nao_saiu")) {
    return 'O número de WhatsApp da loja está parado, e os avisos saem quando ele voltar a funcionar. Veja porquê em <a href="/painel/canal">Canal</a>.';
  }
  return porDar.some((a) => a.motivo === "dono_fora_do_assistente")
    ? "A sua conversa com o assistente está com um colega. Os avisos saem quando ela voltar ao assistente e lhe escrever."
    : "O WhatsApp só deixa o assistente escrever-lhe nas 24 horas a seguir à sua última mensagem. Escreva-lhe «olá» do seu número, e ele envia-lhe estes avisos.";
}

/** A parte da página das encomendas. Vazia quando não há nada que dizer; `null` é «não se leu». */
export function parteDosAvisosAoDono(a: AvisosAoDono | null): string {
  if (a === null) return '<p class="aviso">Não foi possível ver se há avisos por receber. Recarregue a página.</p>';
  const partes: string[] = [];
  if (!a.haDono) {
    partes.push(
      '<p class="aviso" data-avisos="sem-contacto">Falta o contacto do dono: esta loja não tem o número de WhatsApp de quem recebe os avisos de encomendas, pagamentos e stock.</p>',
    );
  }
  if (a.porDar.length > 0) {
    const como = a.haDono ? `<p>${comoOsRecebe(a.porDar)}</p>` : "";
    partes.push(`<div data-avisos="por-dar"><p class="aviso">Avisos que ainda não recebeu no WhatsApp:</p>${lista(a.porDar)}${como}</div>`);
  }
  if (a.incertos.length > 0) {
    partes.push(`<div data-avisos="incertos"><p>Avisos que podem não ter chegado ao seu WhatsApp:</p>${lista(a.incertos)}</div>`);
  }
  return partes.length === 0 ? "" : `<div class="cartao">${partes.join("\n")}</div>`;
}
