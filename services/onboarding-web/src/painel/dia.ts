/**
 * A página «Hoje» do painel (KAM-410): as contagens do dia e o que espera por um passo da loja.
 *
 *     GET   /painel/dia
 *
 * Quem escolhe o passo de cada encomenda é o COM (`dia/accao.ts` de lá), e a página traduz-o. Os da
 * preparação e da entrega gravam-se pelo `POST /painel/preparacao` (KAM-406), e o do pagamento na página dele
 * (`./pagamento.ts`). Sem a `COM_PAINEL_DO_DIA`, a rota responde 404 e o menu não mostra a página.
 */

import type { Hono } from "hono";

import { lerPorAceitar } from "./aprovacao.ts";
import type { Actor, Resposta } from "./comercio.ts";
import { CONFIRMACOES_PARADAS, escapar, jaRecebido, kz, moldura, NOMES_DOS_ESTADOS, paginaIndisponivel, paginaNaoEncontrada, paginaSemSessao, VALOR_POR_VER, valorPorVer } from "./pagina.ts";
import { BOTAO_DA_PRONTA, botaoDoPasso, formularioDoPasso, GUIAO_DA_PREPARACAO, NOMES_DA_PREPARACAO, quando } from "./preparacao.ts";
import { actor, html, nonce, type ContextoDoPainel } from "./rotas_comum.ts";
import { blocoDaEntrega, blocoDaSaida, NOMES_DA_ENTREGA, saidaLigada, type EntregaDaEncomenda } from "./saida.ts";
import { faixaDeReceber } from "./conta_bancaria.ts";
import { faixaDoLevantamento } from "./pontos.ts";
import { faixaDaTroca } from "./telefone.ts";

/** Uma encomenda da fila, como o COM a devolve ao dono. */
export interface EncomendaDoDia {
  readonly orderId: string;
  readonly numeroPublico: string;
  readonly estado: string;
  readonly totalMinor: bigint;
  /** O que a loja já confirmou de um pagamento por fechar (KAM-510). */
  readonly recebidoMinor?: bigint | null;
  readonly criadoAt: string;
  readonly entregaModo: string;
  readonly preparacao: { readonly estado: string; readonly version: number; readonly atrasada: boolean } | null;
  readonly version: number;
  /** `null` enquanto não saiu nem se levantou (KAM-408). */
  readonly entrega?: EntregaDaEncomenda | null;
  readonly prepara: boolean;
  readonly cancelamentoPedido: boolean;
  readonly accao: string;
  readonly comUmColega: boolean;
}

export interface PainelDoDia {
  readonly dia: string;
  readonly contagens: {
    readonly encomendas: number;
    readonly pagas: number;
    readonly porPagar: number;
    /** `null` com a preparação desligada. */
    readonly emPreparacao: number | null;
  };
  readonly fila: readonly EncomendaDoDia[];
  readonly haMais: boolean;
}

/** O que a página pede ao COM. O tenant é o da sessão, como no `Comercio`. */
export interface LeitorDoDia {
  lerODia(tenantId: string, a: Actor): Promise<Resposta<PainelDoDia>>;
}

const daEncomenda = (e: EncomendaDoDia): string => `/painel/encomendas/${encodeURIComponent(e.orderId)}`;
const ligacao = (para: string, texto: string): string => `<p><a href="${escapar(para)}">${escapar(texto)}</a></p>`;
const passo = (e: EncomendaDoDia, botao: string): string => formularioDoPasso(e.orderId, e.preparacao?.version ?? 0, [botao]);

const verEncomenda = (e: EncomendaDoDia, texto = "Ver a encomenda"): string => ligacao(daEncomenda(e), texto);
/** O que se marca de uma que já saiu, com os formulários da página «Preparação». */
const daEntrega = (e: EncomendaDoDia): string => (saidaLigada() ? blocoDaEntrega(e) : verEncomenda(e));

/** O passo de cada `accao` do COM. As chaves são as de lá, que o ensaio confronta. */
export const PASSOS_DO_DIA: Readonly<Record<string, (e: EncomendaDoDia, confirmaAqui: boolean) => string>> = {
  confirmar_pagamento: (e, confirmaAqui) =>
    confirmaAqui
      ? ligacao(`${daEncomenda(e)}/pagamento`, "Confirmar o pagamento")
      : `<p>Confirme o pagamento pelo WhatsApp: escreva ao número da loja ${escapar(e.numeroPublico)} e o valor que recebeu.</p>`,
  esperar_segunda_pessoa: () => "<p>A loja já confirmou o pagamento. Falta a segunda pessoa.</p>",
  esperar_verificacao: () => "<p>O pagamento está a ser verificado pela KAMBÁ. Não tem de fazer nada.</p>",
  confirmacoes_paradas: () => `<p class="aviso">${CONFIRMACOES_PARADAS}</p>`,
  responder_cancelamento: (e) => verEncomenda(e, "Responder ao pedido de cancelamento"),
  resolver_falta: () => ligacao("/painel/preparacao", "Resolver o artigo em falta"),
  comecar: (e) => passo(e, botaoDoPasso("em_preparacao", "Começar a preparar")),
  conferir: (e) => passo(e, botaoDoPasso("em_conferencia", "Passar à conferência")),
  dar_por_pronta: (e) => passo(e, BOTAO_DA_PRONTA),
  entregar: (e) =>
    `<p>Está pronta. ${e.entregaModo === "entrega" ? "Entregue-a ao cliente." : "Entregue-a quando o cliente vier."}</p>${saidaLigada() ? blocoDaSaida(e) : ""}`,
  dizer_como_correu: daEntrega,
  voltar_a_entregar: daEntrega,
  fechar_entrega: daEntrega,
};

function cartao(e: EncomendaDoDia, confirmaAqui: boolean): string {
  const { preparacao: p } = e;
  const entrega = e.entrega ?? null;
  // Uma `em_entrega` já diz onde vai pelo estado dela; uma por pagar, ou por fechar, só pela entrega.
  const passou = entrega === null ? NOMES_DA_PREPARACAO[p?.estado ?? ""] : ["em_entrega", "entrega_falhada"].includes(e.estado) ? undefined : NOMES_DA_ENTREGA[entrega.estado];
  const onde = passou === undefined ? "" : `, ${passou.toLowerCase()}`;
  const seguinte = PASSOS_DO_DIA[e.accao]?.(e, confirmaAqui) ?? verEncomenda(e);
  return `<div class="cartao"><h3>Encomenda <a href="${escapar(daEncomenda(e))}">${escapar(e.numeroPublico)}</a></h3>
<p><strong>${escapar(NOMES_DOS_ESTADOS[e.estado] ?? e.estado)}${escapar(onde)}</strong><br>${valorPorVer(e.estado) ? VALOR_POR_VER : escapar(kz(e.totalMinor))}${jaRecebido(e.recebidoMinor, "<br>")}<br>Pedida a ${quando(e.criadoAt)}</p>
${p?.atrasada === true ? '<p class="aviso">Passou do prazo da loja e ainda não está pronta.</p>' : ""}${e.comUmColega ? "<p>Um colega está a falar com este cliente.</p>" : ""}${seguinte}</div>`;
}

export function paginaDoDia(n: string, d: PainelDoDia, confirmaAqui: boolean, porAceitar = ""): string {
  const { encomendas, pagas, porPagar, emPreparacao } = d.contagens;
  const contagem = (valor: number, nome: string): string => `<div class="cartao"><strong>${valor}</strong><br>${nome}</div>`;
  const cartoes = [
    contagem(encomendas, "Encomendas de hoje"),
    contagem(pagas, "Pagas hoje"),
    contagem(porPagar, "Por pagar agora"),
    ...(emPreparacao === null ? [] : [contagem(emPreparacao, "Em preparação agora")]),
  ].join("");
  const fila = d.fila.map((e) => cartao(e, confirmaAqui)).join("\n");
  return moldura(
    n,
    "Hoje",
    `<p>${escapar(d.dia.split("-").reverse().join("/"))}, hora de Luanda.</p><div class="contagens">${cartoes}</div>${porAceitar}
<h2>O que fazer a seguir</h2><p>Da mais antiga para a mais nova.</p>
${d.haMais ? `<p class="aviso">Mostram-se ${d.fila.length} encomendas. As outras aparecem à medida que estas saem.</p>` : ""}${d.fila.length === 0 ? "<p>Nenhuma encomenda espera pela loja.</p>" : fila}`,
    `<script nonce="${escapar(n)}">${GUIAO_DA_PREPARACAO}</script>`,
  );
}

export function rotasDoDia(app: Hono, contexto: ContextoDoPainel): void {
  const { opcoes, log, relogio, metricas, falhou, sessaoDe } = contexto;
  app.get("/painel/dia", async (c) => {
    metricas.pedido("dia");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("dia", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    if (opcoes.dia === undefined) {
      falhou("dia", "nao_encontrado");
      return html(paginaNaoEncontrada(n), 404, n, sessao.renovar);
    }
    const r = await opcoes.dia.lerODia(sessao.s.tenantId, actor(sessao.s));
    if (r.tipo !== "ok") {
      falhou("dia", "indisponivel");
      return html(paginaIndisponivel(n), 503, n, sessao.renovar);
    }
    const [troca, receber, levantar, porAceitar] = await Promise.all([
      faixaDaTroca(opcoes.troca, sessao.s.tenantId, relogio(), (erro) => log?.excepcao(erro, "troca_do_dono")),
      faixaDeReceber(opcoes, sessao.s, sessao.fase, (erro) => log?.excepcao(erro, "por_onde_recebe")),
      faixaDoLevantamento(opcoes, sessao.s, (erro) => log?.excepcao(erro, "onde_se_levanta")),
      lerPorAceitar(contexto, sessao.s.tenantId, actor(sessao.s)),
    ]);
    return html(paginaDoDia(n, r.valor, opcoes.pagamento !== undefined, `${troca}${receber}${levantar}${porAceitar}`), 200, n, sessao.renovar);
  });
}
