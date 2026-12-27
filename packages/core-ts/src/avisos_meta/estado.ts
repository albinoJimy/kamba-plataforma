/**
 * O que está em vigor num canal, por assunto, e o que isso manda fazer (KAM-441). Funções puras.
 *
 * Cada aviso mexe em um ou mais **assuntos**, e cada assunto guarda a data do último aviso que o mudou
 * (`tenant_channels.avisos_meta`). Um aviso mais antigo do que o guardado não muda nada: a Meta repete durante sete
 * dias e não promete ordem. São assuntos separados porque um não desfaz o outro: a conta voltar a ser activada não
 * religa um número que o dono desligou.
 *
 * **Uma restrição caduca sozinha.** A documentação não descreve aviso nenhum de levantamento; o que diz é a
 * `expiration`. Por isso o envio olha para a hora, e não só para a marca.
 */

import type { EstadoParaEnvio } from "../outbound/contrato.ts";
import type { ConteudoDeGestao } from "./leitura.ts";

export const ASSUNTOS = [
  /** A KAMBÁ ainda pode falar por este número. Só o dono a repõe, ao ligá-lo outra vez. */
  "parceria",
  /** A coexistência suspensa pela Meta (`ACCOUNT_OFFBOARDED`), que volta com o `ACCOUNT_RECONNECTED`. */
  "ligacao",
  /** A conta desactivada ou apagada. */
  "conta",
  /** A Meta avisou que pode desactivar a conta. Não muda o envio. */
  "conta_em_risco",
  /** Não pode começar conversas: nenhum *template* sai. */
  "iniciar_conversas",
  /** Nem responder pode. */
  "responder",
  /** Só a data do último limite, para um atrasado não o repor. */
  "limites",
] as const;
export type Assunto = (typeof ASSUNTOS)[number];

export interface Aviso {
  readonly activo: boolean;
  /** Quando a Meta o disse, em ISO-8601. */
  readonly em: string;
  readonly ate: string | null;
  readonly motivo: string;
  /** Só num desligamento de um canal que ainda não estava activo: a volta dele não o activa. */
  readonly antes?: "pendente";
}
export type Avisos = Partial<Record<Assunto, Aviso>>;
export type Mudanca = Omit<Aviso, "em" | "antes">;

const RESTRICAO: Readonly<Record<string, Assunto>> = {
  RESTRICTED_BIZ_INITIATED_MESSAGING: "iniciar_conversas",
  RESTRICTED_CUSTOMER_INITIATED_MESSAGING: "responder",
};

/** Os `reason` do `disconnection_info` traduzem-se no `coexistencia`; aqui só se guarda que houve um. */
function daConta(c: Extract<ConteudoDeGestao, { de: "conta" }>): Partial<Record<Assunto, Mudanca>> {
  const sim = (motivo: string, ate: string | null = null): Mudanca => ({ activo: true, ate, motivo });
  const nao = (motivo: string): Mudanca => ({ activo: false, ate: null, motivo });
  switch (c.evento) {
    case "PARTNER_REMOVED":
      return { parceria: sim("partner_removed") };
    case "PARTNER_APP_UNINSTALLED":
      return { parceria: sim("app_uninstalled") };
    case "ACCOUNT_OFFBOARDED":
      return { ligacao: sim("account_offboarded") };
    case "ACCOUNT_RECONNECTED":
      return { ligacao: nao("account_reconnected") };
    case "ACCOUNT_DELETED":
      return { conta: sim("account_deleted") };
    case "DISABLED_UPDATE":
      if (c.banimento === "DISABLE") return { conta: sim("account_disabled"), conta_em_risco: nao("account_disabled") };
      if (c.banimento === "REINSTATE") return { conta: nao("account_reinstated"), conta_em_risco: nao("account_reinstated") };
      return c.banimento === "SCHEDULE_FOR_DISABLE" ? { conta_em_risco: sim("disable_scheduled") } : {};
    case "ACCOUNT_VIOLATION":
      return { conta_em_risco: sim("account_violation") };
    case "ACCOUNT_RESTRICTION": {
      const saida: Partial<Record<Assunto, Mudanca>> = {};
      for (const r of c.restricoes) {
        const assunto = RESTRICAO[r.tipo];
        if (assunto === undefined) continue;
        const outra = saida[assunto];
        // Duas do mesmo tipo: vale a que dura mais, e a que não diz até quando dura mais do que todas.
        const ate = outra === undefined ? r.ate : outra.ate === null || r.ate === null ? null : outra.ate > r.ate ? outra.ate : r.ate;
        saida[assunto] = sim("account_restriction", ate);
      }
      return saida;
    }
    default:
      return {};
  }
}

/** Os assuntos em que um conteúdo mexe. Vazio: só se regista. */
export function mudancasDe(c: ConteudoDeGestao): Partial<Record<Assunto, Mudanca>> {
  if (c.de === "conta") return daConta(c);
  return c.de === "limites" ? { limites: { activo: false, ate: null, motivo: "limites" } } : {};
}

/** Junta as mudanças que não são mais antigas do que o guardado. `mudou` diz em que assuntos valeram. */
export function juntar(
  antes: Avisos,
  mudancas: Partial<Record<Assunto, Mudanca>>,
  em: Date,
): { readonly depois: Avisos; readonly mudou: readonly Assunto[] } {
  const depois: Avisos = { ...antes };
  const mudou: Assunto[] = [];
  for (const assunto of ASSUNTOS) {
    const nova = mudancas[assunto];
    const guardada = antes[assunto];
    if (nova === undefined || (guardada !== undefined && Date.parse(guardada.em) > em.getTime())) continue;
    depois[assunto] = { ...nova, em: em.toISOString() };
    mudou.push(assunto);
  }
  return { depois, mudou };
}

/**
 * Quanto vale um aviso que a Meta deu sem dizer até quando, e que ela não diz quando acaba (*proposta*). Sem isto, um
 * só aviso calava a loja para sempre; se a proibição durar mais, é a Meta que recusa o envio. Um desligamento não caduca.
 */
export const SEM_PRAZO_MS = 7 * 24 * 3_600_000;
const CADUCAM: ReadonlySet<Assunto> = new Set(["conta_em_risco", "iniciar_conversas", "responder"]);

/** O assunto está em vigor a esta hora. */
export function emVigor(avisos: Avisos, assunto: Assunto, agora: Date): boolean {
  const a = avisos[assunto];
  if (a === undefined || !a.activo) return false;
  if (a.ate !== null) return Date.parse(a.ate) > agora.getTime();
  return !CADUCAM.has(assunto) || Date.parse(a.em) + SEM_PRAZO_MS > agora.getTime();
}

/** Os assuntos que tiram o número do ar. */
export const DESLIGAM = ["parceria", "ligacao", "conta"] as const satisfies readonly Assunto[];

/** Porque é que o número não funciona de todo, ou `null`. */
export function desligadoPor(avisos: Avisos, agora: Date): (typeof DESLIGAM)[number] | null {
  return DESLIGAM.find((a) => emVigor(avisos, a, agora)) ?? null;
}

export function limitado(avisos: Avisos, agora: Date): boolean {
  return emVigor(avisos, "iniciar_conversas", agora) || emVigor(avisos, "responder", agora);
}

/** As restrições cujo prazo passou, já apagadas. `null` se não há nenhuma. */
export function semAsCaducadas(avisos: Avisos, agora: Date): Avisos | null {
  const caducadas = ASSUNTOS.filter((a) => avisos[a]?.activo === true && !emVigor(avisos, a, agora));
  if (caducadas.length === 0) return null;
  const depois: Avisos = { ...avisos };
  // O `em` não muda: é a data do aviso da Meta, e é contra ela que se compara o seguinte.
  for (const a of caducadas) depois[a] = { ...(avisos[a] as Aviso), activo: false };
  return depois;
}

/** Um `jsonb` da base. Uma entrada sem a forma certa não conta, em vez de parar o envio de uma loja. */
export function avisosDaBase(v: unknown): Avisos {
  if (typeof v !== "object" || v === null) return {};
  const saida: Avisos = {};
  for (const assunto of ASSUNTOS) {
    const a = (v as Record<string, unknown>)[assunto] as Partial<Aviso> | undefined;
    if (typeof a?.activo !== "boolean" || typeof a.em !== "string" || Number.isNaN(Date.parse(a.em))) continue;
    const ate = typeof a.ate === "string" && !Number.isNaN(Date.parse(a.ate)) ? a.ate : null;
    const antes = a.antes === "pendente" ? { antes: a.antes } : {};
    saida[assunto] = { activo: a.activo, em: a.em, ate, motivo: String(a.motivo ?? ""), ...antes };
  }
  return saida;
}

/** Os avisos que se dizem ao dono. O AGR diz os mesmos no WhatsApp (`eventos/canal_ao_dono.py`), e um ensaio confere-os. */
export const AVISOS_DO_NUMERO = [
  "conta_desactivada",
  "desligado",
  "respostas_bloqueadas",
  "inicio_bloqueado",
  "qualidade",
  "pagamento",
  "conta_em_risco",
] as const;
export type QueAviso = (typeof AVISOS_DO_NUMERO)[number];

/** O aviso que mais importa ao dono agora, e até quando dura, se a Meta o disse. `null`: está tudo bem. */
export function avisoDoNumero(
  estado: string,
  motivo: string | null,
  avisos: Avisos,
  agora: Date,
): { readonly que: QueAviso; readonly ate: string | null } | null {
  const com = (que: QueAviso, assunto?: Assunto) => ({ que, ate: (assunto === undefined ? null : avisos[assunto]?.ate) ?? null });
  // Uma conta apagada, ou um número que o dono tirou, volta-se a ligar; uma conta desactivada, não.
  if (emVigor(avisos, "conta", agora) && avisos.conta?.motivo === "account_disabled") return com("conta_desactivada");
  if (estado === "desligado" || desligadoPor(avisos, agora) !== null) return com("desligado");
  if (emVigor(avisos, "responder", agora)) return com("respostas_bloqueadas", "responder");
  if (emVigor(avisos, "iniciar_conversas", agora)) return com("inicio_bloqueado", "iniciar_conversas");
  if (estado === "restrito" && motivo === "quality") return com("qualidade");
  if (estado === "restrito" && motivo === "payment_method") return com("pagamento");
  return emVigor(avisos, "conta_em_risco", agora) ? com("conta_em_risco") : null;
}

/**
 * O que o envio tem de saber do canal (KAM-441), na forma que o `decidir` do KAM-015 já lê.
 *
 * Só a Meta fala aqui: um canal `pendente`, `suspenso` ou `encerrado` decide-se onde se decidia antes. «Não pode
 * responder» trata-se como `desligado`, que na matriz do KAM-009 não autoriza nada. `restrito` deixa responder e nega
 * qualquer *template*: um *template* é uma conversa que nós começamos.
 */
export function estadoParaEnvio(estado: string, motivo: string | null, avisos: Avisos, agora: Date): EstadoParaEnvio {
  const canal =
    estado === "desligado" || desligadoPor(avisos, agora) !== null || emVigor(avisos, "responder", agora)
      ? "desligado"
      : emVigor(avisos, "iniciar_conversas", agora) || (estado === "restrito" && motivo !== "policy")
        ? "restrito"
        : "ativo";
  return { estadoTenant: "ativo", estadoCanal: canal };
}
