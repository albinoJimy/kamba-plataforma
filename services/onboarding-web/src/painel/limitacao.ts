/**
 * A loja limitada, e o recurso do dono (KAM-529).
 *
 *     POST  /painel/limitacao/recurso   pede que uma pessoa da KAMBÁ reveja a limitação em vigor
 *
 * O estado mostra-se na página «Canal», e uma faixa na das encomendas. A escada do KAM-097 limita uma loja sozinha, e
 * a limitação não acaba com o tempo: sem isto o dono não sabia porque deixou de poder pôr produtos à venda, nem a quem
 * o dizer.
 *
 * A faixa das encomendas diz também quantas vendas antigas estão por marcar como entregues: por si só deixaram de
 * limitar a loja, mas somam-se a outros sinais.
 *
 * **Não se diz ao dono o que a regra mediu** (KAM-097, critério 9): a `loja_limitacao` da revisão `0163` nem o devolve.
 */

import type { Hono } from "hono";

import { linhasDaInscricao, numaLigacaoDaInscricao, type PoolDaInscricao } from "@kamba/core-ts/inscricao";
import { comTenant } from "@kamba/core-ts/tenant_guard";

import type { MotivoDeErro } from "./metricas.ts";
import { dataEmLuanda, escapar } from "./pagina.ts";
import { saidaLigada } from "./saida.ts";
import { corpoDaReentrada, json, type ContextoDoPainel } from "./rotas_comum.ts";

export interface Limitacao {
  readonly desde: Date;
  /** `false`: decidiu-a uma pessoa, e o recurso dessa não se pede aqui. */
  readonly automatica: boolean;
  readonly recurso: "por_pedir" | "pedido" | "mantido";
}
export type DesfechoDoPedido = "pedido" | "ja_pedido" | "decidida_por_pessoa" | "sem_limitacao";

export interface LimitacaoDoPainel {
  /** `null`: a loja não está limitada. */
  ler(tenantId: string): Promise<Limitacao | null>;
  recorrer(tenantId: string): Promise<DesfechoDoPedido>;
  /** Quantas vendas pagas há mais de sete dias a loja não deu por entregues. */
  porMarcar(tenantId: string): Promise<number>;
}

export const SQL_LIMITACAO = "SELECT desde, automatica, recurso FROM platform.loja_limitacao()";
/** A condição do `SQL_NAO_ENTREGUES` do T&S, com os dias da política dele. */
export const SQL_POR_MARCAR = `SELECT count(*)::int AS n FROM platform.orders_mirror
 WHERE estado = 'paga' AND entregue_at IS NULL AND paga_at < now() - interval '7 days'`;
export const SQL_RECORRER = "SELECT platform.loja_recorrer_da_limitacao() AS desfecho";

/** Como `kamba_app`, no tenant da sessão. */
export class LimitacaoNaBase implements LimitacaoDoPainel {
  readonly #pool: PoolDaInscricao;

  constructor(pool: PoolDaInscricao) {
    this.#pool = pool;
  }

  async ler(tenantId: string): Promise<Limitacao | null> {
    const [l] = await this.#noTenant(tenantId, SQL_LIMITACAO);
    if (l === undefined) return null;
    return {
      desde: new Date(l["desde"] as string | Date),
      automatica: l["automatica"] === true,
      recurso: l["recurso"] as Limitacao["recurso"],
    };
  }

  async recorrer(tenantId: string): Promise<DesfechoDoPedido> {
    return (await this.#noTenant(tenantId, SQL_RECORRER))[0]!["desfecho"] as DesfechoDoPedido;
  }

  async porMarcar(tenantId: string): Promise<number> {
    return Number((await this.#noTenant(tenantId, SQL_POR_MARCAR))[0]!["n"]);
  }

  #noTenant(tenantId: string, sql: string) {
    return numaLigacaoDaInscricao(this.#pool, (bd) => comTenant(bd, tenantId, (tx) => linhasDaInscricao(tx, sql, [])));
  }
}

// *Proposta*, todos os textos: o Armando vê-os antes de produção.
const POR_LER = '<p class="aviso">Não foi possível ver se a loja está limitada. Recarregue a página.</p>';
const RECURSO: Readonly<Record<Limitacao["recurso"], string>> = {
  por_pedir: `<form class="limitacao"><p>Se acha que é engano, peça que uma pessoa da KAMBÁ a reveja.</p>
<button type="submit">Pedir que uma pessoa reveja</button> <span class="saida" role="status"></span></form>`,
  pedido: "<p><strong>Já pediu que uma pessoa a reveja.</strong> A resposta aparece aqui.</p>",
  mantido: "<p><strong>Uma pessoa da KAMBÁ reviu a loja e manteve a limitação.</strong> Se tiver dúvidas, fale com a KAMBÁ.</p>",
};

/** A parte da página «Canal». Vazia se a loja não está limitada. */
export async function parteDaLimitacao(
  porta: LimitacaoDoPainel | undefined,
  tenantId: string,
  falhou: (erro: unknown) => void,
): Promise<string> {
  if (porta === undefined) return "";
  let l: Limitacao | null;
  try {
    l = await porta.ler(tenantId);
  } catch (erro) {
    falhou(erro);
    return POR_LER;
  }
  if (l === null) return "";
  const quem = l.automatica
    ? `<p>Foi uma medida automática, porque o programa que protege os clientes contra fraudes viu sinais de risco na actividade da loja. Nenhuma pessoa a decidiu.</p>${RECURSO[l.recurso]}`
    : "<p>Foi uma pessoa da KAMBÁ que a decidiu. Para a rever, fale com a KAMBÁ.</p>";
  return `<div class="cartao" data-limitacao="${l.automatica ? l.recurso : "por_pessoa"}"><h2>A loja está limitada</h2>
<p>Desde ${escapar(dataEmLuanda(l.desde.toISOString()))}, não pode pôr produtos novos à venda, e cada pedido tem o valor máximo de uma loja nova.</p>
<p>Os produtos que já estão à venda continuam, e os clientes podem comprar e pagar.</p>
${quem}</div>
`;
}

/** A faixa das outras páginas. */
export async function faixaDaLimitacao(
  porta: LimitacaoDoPainel | undefined,
  tenantId: string,
  falhou: (erro: unknown) => void,
): Promise<string> {
  const parte = await parteDaLimitacao(porta, tenantId, falhou);
  if (parte === "" || parte === POR_LER) return parte;
  return '<p class="aviso" data-limitacao="faixa">A loja está limitada. <a href="/painel/canal">Veja o que muda e como pedir que a revejam.</a></p>';
}

/** Só com o botão «Foi entregue» ligado: sem ele o dono não tem como as marcar. */
export async function faixaDasVendasPorMarcar(
  porta: LimitacaoDoPainel | undefined,
  tenantId: string,
  falhou: (erro: unknown) => void,
): Promise<string> {
  if (porta === undefined || !saidaLigada()) return "";
  try {
    const n = await porta.porMarcar(tenantId);
    if (n === 0) return "";
    const [quantas, marque] = n === 1 ? ["uma encomenda antiga, já paga, por marcar como entregue", "a entregou, marque-a"] : [`${n} encomendas antigas, já pagas, por marcar como entregues`, "as entregou, marque-as"];
    return `<p class="aviso" data-por-marcar="${n}">Tem ${quantas}. Se já ${marque} em <a href="/painel/preparacao">Preparação</a>.</p>`;
  } catch (erro) {
    falhou(erro);
    return '<p class="aviso">Não foi possível ver que encomendas estão por marcar como entregues. Recarregue a página.</p>';
  }
}

const TEXTOS_DA_RECUSA: Readonly<Record<Exclude<DesfechoDoPedido, "pedido" | "ja_pedido">, string>> = {
  decidida_por_pessoa: "Foi uma pessoa da KAMBÁ que decidiu esta limitação. Fale com a KAMBÁ.",
  sem_limitacao: "A loja já não está limitada. Recarregue a página.",
};

export function rotasDaLimitacao(app: Hono, { opcoes, metricas, falhou, sessaoDe }: ContextoDoPainel): void {
  // Só JSON, que outro sítio não envia com o *cookie*, e a revogação lida outra vez antes de gravar.
  app.post("/painel/limitacao/recurso", async (c) => {
    metricas.pedido("limitacao_recorrer");
    const recusar = (estado: number, motivo: MotivoDeErro, corpo: object, extra: Record<string, string> = {}): Response => {
      falhou("limitacao_recorrer", motivo);
      return json(corpo, estado, extra);
    };
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) return recusar(401, "sem_sessao", { erro: "sessao" });
    const { s, renovar } = sessao;
    if (opcoes.limitacao === undefined) return recusar(404, "nao_encontrado", { erro: "nao_encontrado" }, renovar);
    if ((await corpoDaReentrada(c)) === null) return recusar(400, "invalido", { erro: "corpo" }, renovar);
    if (await opcoes.revogacoes.revogada(s)) return recusar(401, "sem_sessao", { erro: "sessao" });
    const r = await opcoes.limitacao.recorrer(s.tenantId);
    // Dois toques no botão são o mesmo pedido.
    if (r === "pedido" || r === "ja_pedido") return json({ recurso: "pedido" }, 200, renovar);
    return recusar(409, "conflito", { erro: r, texto: TEXTOS_DA_RECUSA[r] }, renovar);
  });
}
