/**
 * O ponto de levantamento de um carrinho e de uma encomenda (KAM-397).
 *
 * ```text
 * pontoDoRascunho(l, rascunho, agora)   o ponto de agora, ou o que falta, com os activos
 * pontoDaEncomenda(l, linha, agora)     o de uma encomenda já criada, com o horário de agora
 * ```
 *
 * ## Uma proposta sem ponto não é um erro
 *
 * O carrinho está certo, só falta dizer onde se levanta: a proposta sai com o `motivo` e
 * os pontos, e quem fala com o cliente pergunta. **Com um só ponto não se pergunta**: vem
 * escolhido, e quem confirma repete o identificador dele. Já a criação recusa: uma
 * encomenda que cita um ponto desligado não se cria.
 *
 * A leitura tem o prazo da leitura das zonas (`lerComPrazo`), pela mesma razão.
 */

import { lerComPrazo, type LeituraDaTaxa } from "../entregas/taxa.ts";
import type { Erro } from "../port/index.ts";
import { prontoDesde } from "./horario.ts";
import { comoPonto, SQL_PONTO_DA_ENCOMENDA, SQL_PONTOS_ACTIVOS, type PontoDeLevantamento } from "./pontos.ts";

/** Porque é que não há ponto. Lista **fechada** (dicionário §3.97). */
export const MOTIVOS_DO_LEVANTAMENTO = ["ponto_em_falta", "ponto_indisponivel", "loja_sem_pontos", "prazo"] as const;
export type MotivoDoLevantamento = (typeof MOTIVOS_DO_LEVANTAMENTO)[number];

/** O que falta, com os pontos que o cliente pode escolher agora. */
export interface FaltaDoLevantamento {
  readonly motivo: MotivoDoLevantamento;
  readonly pontos: readonly PontoDeLevantamento[];
}

/**
 * O ponto, e a partir de quando se prevê a encomenda pronta. Numa encomenda já criada, o
 * nome é o que ele tinha nesse dia; o resto é o de agora, e nulo se não se conseguiu ler.
 */
export interface PontoEscolhido {
  readonly id: string;
  readonly nome: string;
  readonly endereco: string | null;
  readonly contactoPublico: string | null;
  readonly horario: readonly string[] | null;
  /** Os dias em que o horário é outro (KAM-474). Ver o `horario.ts`. */
  readonly diasMarcados: readonly string[] | null;
  readonly prontoDesde: string | null;
}

export type LevantamentoDoRascunho = PontoEscolhido | FaltaDoLevantamento;

export interface ErroDoLevantamento {
  readonly tipo: "erro";
  readonly erro: Extract<Erro, "VALIDATION_ERROR" | "UPSTREAM_TIMEOUT">;
  readonly levantamento: FaltaDoLevantamento;
}

export function semPonto(l: LevantamentoDoRascunho): l is FaltaDoLevantamento {
  return "motivo" in l;
}

/** A recusa da criação. O `prazo` pode repetir-se, os outros pedem uma escolha. */
export function recusaDoLevantamento(falta: FaltaDoLevantamento): ErroDoLevantamento {
  return {
    tipo: "erro",
    erro: falta.motivo === "prazo" ? "UPSTREAM_TIMEOUT" : "VALIDATION_ERROR",
    levantamento: falta,
  };
}

function escolhido(ponto: PontoDeLevantamento, agora: Date): PontoEscolhido {
  return {
    id: ponto.id,
    nome: ponto.nome,
    endereco: ponto.endereco,
    contactoPublico: ponto.contactoPublico,
    horario: ponto.horario,
    diasMarcados: ponto.diasMarcados,
    prontoDesde: prontoDesde(ponto, agora)?.toISOString() ?? null,
  };
}

/** As linhas dos pontos activos, ou `null` se a leitura passou o prazo. */
export type PontosLidos = Awaited<ReturnType<typeof lerComPrazo>>;

/**
 * O ponto que o rascunho pede; sem pedido, o único que a loja tiver. Quem já leu os pontos nesta
 * proposta dá as linhas (KAM-395): uma segunda leitura parada somava outro prazo ao do Vendedor.
 */
export async function pontoDoRascunho(
  l: LeituraDaTaxa,
  pontoId: string | undefined,
  agora: Date,
  lidos?: PontosLidos,
): Promise<LevantamentoDoRascunho> {
  const linhas = lidos === undefined ? await lerComPrazo(l, SQL_PONTOS_ACTIVOS) : lidos;
  if (linhas === null) return { motivo: "prazo", pontos: [] };
  const pontos = linhas.map(comoPonto);
  const [primeiro, segundo] = pontos;
  if (primeiro === undefined) return { motivo: "loja_sem_pontos", pontos };
  if (pontoId === undefined) {
    return segundo === undefined ? escolhido(primeiro, agora) : { motivo: "ponto_em_falta", pontos };
  }
  // O de outra loja não aparece na leitura: a resposta é a do desligado, e não diz que existe.
  const ponto = pontos.find((p) => p.id === pontoId.toLowerCase());
  return ponto === undefined ? { motivo: "ponto_indisponivel", pontos } : escolhido(ponto, agora);
}

/** O ponto de uma linha da `orders_mirror`, ou `null` se ela não o tem. Nunca falha por não o ler. */
export async function pontoDaEncomenda(
  l: LeituraDaTaxa,
  linha: Readonly<Record<string, unknown>>,
  agora: Date,
): Promise<PontoEscolhido | null> {
  const id = linha["levantamento_ponto_id"] ?? null;
  if (id === null) return null;
  const nome = String(linha["levantamento_ponto_nome"]);
  const [lida] = (await lerComPrazo(l, SQL_PONTO_DA_ENCOMENDA, [id])) ?? [];
  return lida === undefined
    ? { id: String(id), nome, endereco: null, contactoPublico: null, horario: null, diasMarcados: null, prontoDesde: null }
    : { ...escolhido(comoPonto(lida), agora), nome };
}
