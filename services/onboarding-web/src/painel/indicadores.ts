/**
 * A página «Vendas» do painel (KAM-412): os indicadores dos últimos 7 e 30 dias, por dia e por semana.
 *
 *     GET   /painel/indicadores
 *
 * As contas fá-las um *job* do COM uma vez por dia, até à véspera; a página só as mostra. **O que não se sabe
 * diz-se «sem dados», e nunca zero.** Sem a `KAMBA_INDICADORES`, a rota responde 404 e o menu não mostra a página.
 * Como se calcula cada número está em `docs/com/indicadores-de-vendas.md`, e resumido no fundo da própria página.
 */

import type { Hono } from "hono";

import type { Actor, Resposta } from "./comercio.ts";
import { escapar, kz, moldura, paginaIndisponivel, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";
import { quando } from "./preparacao.ts";
import { actor, html, nonce, type ContextoDoPainel } from "./rotas_comum.ts";

/** Uma janela de `dias` dias que acaba em `dia`, inclusive, como o COM a devolve. `null` é «sem dados». */
export interface Janela {
  readonly dia: string;
  readonly dias: number;
  readonly conversas: number | null;
  readonly conversasDesde: string | null;
  readonly consultas: number | null;
  readonly clientesConsulta: number | null;
  readonly consultasDesde: string | null;
  readonly carrinhos: number | null;
  readonly carrinhosItens: number | null;
  readonly carrinhosEncomendados: number | null;
  readonly carrinhosAbandonados: number | null;
  readonly clientesCarrinho: number | null;
  readonly carrinhosDesde: string | null;
  readonly pedidosCriados: number;
  readonly clientesPedido: number;
  readonly pedidosPagos: number;
  readonly clientesPago: number;
  readonly pedidosCancelados: number;
  readonly pedidosExpirados: number;
  readonly gmvPagoMinor: bigint;
  readonly devolvidoMinor: bigint;
  readonly pedidosDevolvidos: number;
  readonly pagoMedianaS: number | null;
}

export interface Procurado {
  readonly nome: string;
  readonly vezes: number;
}

export interface Procura {
  readonly termos: readonly Procurado[];
  readonly produtos: readonly Procurado[];
  readonly encontrados: number;
}

export interface Indicadores {
  readonly ate: string | null;
  readonly calculadoAt: string | null;
  readonly atrasado: boolean;
  readonly janelas: readonly Janela[];
  readonly procuraDesde: string | null;
  readonly procura: Readonly<Record<"7" | "30", Procura | null>> | null;
}

/** O que a página pede ao COM. O tenant é o da sessão, como no `Comercio`. */
export interface LeitorDosIndicadores {
  lerIndicadores(tenantId: string, a: Actor): Promise<Resposta<Indicadores>>;
}

/** A mesma do COM, do *job* e do AGR. */
export const indicadoresLigados = (ambiente: Readonly<Record<string, string | undefined>>): boolean =>
  ambiente["KAMBA_INDICADORES"]?.trim() === "ligada";

const SEM_DADOS = "sem dados";
const DIA_MS = 86_400_000;

const recuar = (dia: string, dias: number): string => new Date(Date.parse(`${dia}T00:00:00Z`) - dias * DIA_MS).toISOString().slice(0, 10);
/** `2026-12-25` como `25/12`. */
const curto = (dia: string): string => `${dia.slice(8, 10)}/${dia.slice(5, 7)}`;
const primeiroDia = (j: Janela): string => recuar(j.dia, j.dias - 1);

/** Uma parte de um todo, em percentagem inteira. Só diz 0 % sem nenhuma, e 100 % com todas. */
export function percentagem(parte: number, todo: number): string {
  if (todo === 0) return SEM_DADOS;
  const p = Math.round((100 * parte) / todo);
  return `${parte === 0 ? 0 : parte === todo ? 100 : Math.min(99, Math.max(1, p))} %`;
}

/** Uma duração como se diz: «8 min», «2 h 10 min», «3 dias 4 h». */
export function duracao(segundos: number): string {
  const minutos = Math.floor(segundos / 60);
  if (minutos < 1) return "menos de 1 min";
  if (minutos < 60) return `${minutos} min`;
  const horas = Math.floor(minutos / 60);
  if (horas < 24) return minutos % 60 === 0 ? `${horas} h` : `${horas} h ${minutos % 60} min`;
  const dias = Math.floor(horas / 24);
  const nome = dias === 1 ? "1 dia" : `${dias} dias`;
  return horas % 24 === 0 ? nome : `${nome} ${horas % 24} h`;
}

const conta = (v: number | null): string => (v === null ? SEM_DADOS : String(v));

/** O valor, e desde quando se conta quando a fonte nasceu a meio da janela. */
function comDesde(valor: string, desde: string | null, j: Janela): string {
  return desde !== null && desde > primeiroDia(j) ? `${valor}<br><small>só desde ${curto(desde)}</small>` : valor;
}

const porPagar = (j: Janela): number => j.pedidosCriados - j.pedidosPagos - j.pedidosCancelados - j.pedidosExpirados;

/** O que ficou na loja, a dividir pelas que não foram devolvidas por inteiro (KAM-520). */
function valorMedio(j: Janela): string {
  const n = BigInt(j.pedidosPagos - j.pedidosDevolvidos);
  if (n <= 0n) return SEM_DADOS;
  // Ao cêntimo mais próximo, em inteiros.
  return escapar(kz(((j.gmvPagoMinor - j.devolvidoMinor) * 2n + n) / (2n * n)));
}

function abandono(j: Janela): string {
  if (j.carrinhosAbandonados === null || j.carrinhosEncomendados === null) return SEM_DADOS;
  const acabados = j.carrinhosAbandonados + j.carrinhosEncomendados;
  return acabados === 0 ? SEM_DADOS : `${percentagem(j.carrinhosAbandonados, acabados)}<br><small>${j.carrinhosAbandonados} de ${acabados}</small>`;
}

type LinhaDaTabela = readonly [string, (j: Janela) => string];

const PESSOAS: readonly LinhaDaTabela[] = [
  ["Procuraram um produto", (j) => comDesde(conta(j.clientesConsulta), j.consultasDesde, j)],
  ["Puseram no carrinho", (j) => comDesde(conta(j.clientesCarrinho), j.carrinhosDesde, j)],
  ["Encomendaram", (j) => String(j.clientesPedido)],
  ["Pagaram", (j) => String(j.clientesPago)],
];

const ENCOMENDAS: readonly LinhaDaTabela[] = [
  ["Encomendas confirmadas", (j) => String(j.pedidosCriados)],
  ["Pagas", (j) => String(j.pedidosPagos)],
  ["Ainda por pagar", (j) => String(porPagar(j))],
  ["Canceladas", (j) => String(j.pedidosCancelados)],
  ["Expiradas sem pagamento", (j) => String(j.pedidosExpirados)],
  ["Valor médio das pagas", valorMedio],
  ["Devolvido aos clientes", (j) => escapar(kz(j.devolvidoMinor))],
  ["Tempo até ao pagamento", (j) => (j.pagoMedianaS === null ? SEM_DADOS : duracao(j.pagoMedianaS))],
];

const ANTES: readonly LinhaDaTabela[] = [
  ["Conversas começadas", (j) => comDesde(conta(j.conversas), j.conversasDesde, j)],
  ["Pesquisas", (j) => comDesde(conta(j.consultas), j.consultasDesde, j)],
  ["Carrinhos criados", (j) => comDesde(conta(j.carrinhos), j.carrinhosDesde, j)],
  ["Artigos nos carrinhos", (j) => comDesde(conta(j.carrinhosItens), j.carrinhosDesde, j)],
  ["Carrinhos abandonados", (j) => comDesde(abandono(j), j.carrinhosDesde, j)],
];

/** Como se calcula cada número, e o que ele não diz. O texto comprido está no `docs/com/indicadores-de-vendas.md`. */
export const COMO_SE_CALCULA: readonly (readonly [string, string])[] = [
  ["Encomendas que foram pagas", "Das encomendas feitas nestes dias, quantas já estão pagas. As mais recentes ainda podem ser pagas, por isso o número pode subir. Uma encomenda devolvida depois de paga continua a contar como paga."],
  ["Pessoas", "Cada pessoa conta uma vez, mesmo que tenha voltado noutro dia. Por isso, a soma dos dias pode ser maior do que o total. Quem encomendou pode ter procurado antes destes dias."],
  ["Conversas começadas", "Uma mensagem escrita de um cliente depois de mais de 24 horas sem escrever. Quem só toca em botões ou só envia imagens não conta, nem o que se escreve enquanto uma pessoa da loja está a atender."],
  ["Pesquisas", "Quantas vezes o Assistente procurou no catálogo a pedido de um cliente. Pedir para ver mais resultados conta outra vez."],
  ["Produtos encontrados", "Quantas vezes uma pesquisa encontrou o produto. O cliente nem sempre os vê todos: quando pede logo uma quantidade, só um vai para o carrinho."],
  ["Carrinhos", "Os que começaram nestes dias, com os artigos que tinham no fim. Um artigo tirado não conta. Abandonado é o que o cliente esvaziou ou deixou passar do prazo; os que ainda estão abertos e os trocados por outro não entram na percentagem."],
  ["Valor médio", "Só das encomendas pagas, com a entrega incluída e sem o que devolveu ou deixou em crédito. As devolvidas por inteiro não entram na conta."],
  ["Devolvido aos clientes", "Das encomendas pagas destes dias, o que a loja já registou como devolvido ou deixado em crédito. O que ainda está por devolver não conta. O que recebeu a mais e devolveu também não, porque nunca fez parte do valor da encomenda."],
  ["Tempo até ao pagamento", "Metade das encomendas pagas levou menos do que isto, e a outra metade levou mais. Conta até a loja confirmar o dinheiro, e não até o cliente o enviar. No pagamento na entrega inclui o tempo da entrega."],
  ["Mais procurados", "Só palavras que estão no nome dos seus produtos, e só a partir de 3 vezes. O que os clientes procuram e a loja não tem não aparece aqui, porque era preciso mostrar-lhe o que eles escreveram."],
  ["Quem não conta", "As conversas e as encomendas do seu número, do que tinha antes se o trocou, e as do ensaio da loja."],
];

const tabela = (cabecas: readonly string[], linhas: readonly (readonly string[])[]): string =>
  `<table><thead><tr>${cabecas.map((c) => `<th scope="col">${c}</th>`).join("")}</tr></thead><tbody>${linhas
    .map(([nome, ...valores]) => `<tr><th scope="row">${nome}</th>${valores.map((v) => `<td>${v}</td>`).join("")}</tr>`)
    .join("")}</tbody></table>`;

const lado = (linhas: readonly LinhaDaTabela[], sete: Janela, trinta: Janela): string[][] =>
  linhas.map(([nome, valor]) => [nome, valor(sete), valor(trinta)]);

function lista(titulo: string, itens: readonly Procurado[]): string {
  const corpo =
    itens.length === 0
      ? "<p>Ainda nada chegou a 3 vezes.</p>"
      : `<ol>${itens.map((i) => `<li>${escapar(i.nome)}: ${i.vezes} vezes</li>`).join("")}</ol>`;
  return `<h4>${titulo}</h4>${corpo}`;
}

function procurados(i: Indicadores, sete: Janela, trinta: Janela): string {
  if (i.procura === null) return `<p>Mais procurados: ${SEM_DADOS}. Só se começa a contar quando um cliente pesquisa.</p>`;
  const uma = (nome: string, p: Procura | null, j: Janela): string => {
    if (p === null) return `<div class="cartao"><h3>${nome}</h3><p>${SEM_DADOS}</p></div>`;
    const desde = i.procuraDesde !== null && i.procuraDesde > primeiroDia(j) ? `<p><small>Só desde ${curto(i.procuraDesde)}.</small></p>` : "";
    return `<div class="cartao"><h3>${nome}</h3>${desde}<p>Produtos encontrados: ${p.encontrados} vezes.</p>${lista("Palavras", p.termos)}${lista("Produtos", p.produtos)}</div>`;
  };
  return uma("Últimos 7 dias", i.procura["7"], sete) + uma("Últimos 30 dias", i.procura["30"], trinta);
}

export function paginaDosIndicadores(n: string, i: Indicadores): string {
  const sete = i.janelas.find((j) => j.dias === 7 && j.dia === i.ate);
  const trinta = i.janelas.find((j) => j.dias === 30);
  if (i.ate === null || i.calculadoAt === null || sete === undefined || trinta === undefined) {
    return moldura(n, "Vendas", "<p>Ainda não há contas feitas. Fazem-se uma vez por dia, de madrugada.</p>");
  }
  const conversao = (nome: string, j: Janela): string =>
    `<div class="cartao"><strong>${percentagem(j.pedidosPagos, j.pedidosCriados)}</strong><br>${nome}<br><small>${
      j.pedidosCriados === 0 ? "nenhuma encomenda" : `${j.pedidosPagos} de ${j.pedidosCriados}, ${porPagar(j)} ainda por pagar`
    }</small></div>`;
  const periodos = (dias: 1 | 7, nome: (j: Janela) => string): string[][] =>
    i.janelas
      .filter((j) => j.dias === dias)
      .map((j) => [
        nome(j),
        comDesde(conta(j.clientesConsulta), j.consultasDesde, j),
        comDesde(conta(j.clientesCarrinho), j.carrinhosDesde, j),
        String(j.pedidosCriados),
        String(j.pedidosPagos),
      ]);
  const cabecas = ["Procuraram", "Carrinho", "Encomendas", "Pagas"];
  const [ano, mes, dia] = i.ate.split("-");
  return moldura(
    n,
    "Vendas",
    `<p>Contas até ${dia}/${mes}/${ano}, inclusive, em dias de Luanda. Feitas a ${quando(i.calculadoAt)}. As contas de um dia aparecem na madrugada seguinte.</p>
${i.atrasado ? '<p class="aviso">As contas de ontem ainda não se fizeram. Estes números são de antes.</p>' : ""}<h2>Encomendas que foram pagas</h2>
<div class="contagens">${conversao("Últimos 7 dias", sete)}${conversao("Últimos 30 dias", trinta)}</div>
<h2>Quantas pessoas</h2>${tabela(["Pessoas que", "7 dias", "30 dias"], lado(PESSOAS, sete, trinta))}
<h2>As encomendas</h2>${tabela(["", "7 dias", "30 dias"], lado(ENCOMENDAS, sete, trinta))}
<h2>Antes da encomenda</h2>${tabela(["", "7 dias", "30 dias"], lado(ANTES, sete, trinta))}
<h2>Mais procurados</h2>${procurados(i, sete, trinta)}
<h2>Por semana</h2>${tabela(["Dias", ...cabecas], periodos(7, (j) => `${curto(primeiroDia(j))} a ${curto(j.dia)}`))}
<h2>Por dia</h2>${tabela(["Dia", ...cabecas], periodos(1, (j) => curto(j.dia)))}
<p>«Procuraram» e «Carrinho» contam pessoas. «Pagas» são as encomendas feitas nesse dia que já foram pagas, mesmo noutro dia.</p>
<h2>Como se fazem as contas</h2><p>«Sem dados» quer dizer que não se sabe, e não que foi zero.</p>
<dl>${COMO_SE_CALCULA.map(([nome, texto]) => `<dt><strong>${nome}</strong></dt><dd>${texto}</dd>`).join("")}</dl>`,
  );
}

export function rotasDosIndicadores(app: Hono, { opcoes, metricas, falhou, sessaoDe }: ContextoDoPainel): void {
  app.get("/painel/indicadores", async (c) => {
    metricas.pedido("indicadores");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("indicadores", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    if (opcoes.indicadores === undefined) {
      falhou("indicadores", "nao_encontrado");
      return html(paginaNaoEncontrada(n), 404, n, sessao.renovar);
    }
    const r = await opcoes.indicadores.lerIndicadores(sessao.s.tenantId, actor(sessao.s));
    if (r.tipo !== "ok") {
      falhou("indicadores", "indisponivel");
      return html(paginaIndisponivel(n), 503, n, sessao.renovar);
    }
    return html(paginaDosIndicadores(n, r.valor), 200, n, sessao.renovar);
  });
}
