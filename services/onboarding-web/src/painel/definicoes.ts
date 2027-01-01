/**
 * A página «Definições da loja» do painel (KAM-425).
 *
 * As definições, os limites e as omissões vêm do catálogo (`@kamba/core-ts/definicoes`);
 * os valores da loja vêm do COM. Aqui ficam só os textos e a forma de cada campo:
 * uma definição nova pede uma entrada em `TEXTOS`, e a bateria falha sem ela.
 */

import {
  CATALOGO,
  type Definicao,
  type DefinicaoDaLoja,
  type ValorDaDefinicao,
} from "@kamba/core-ts/definicoes";

import type { Actor, Resposta } from "./comercio.ts";
import { escapar } from "./pagina.ts";

/** Uma alteração, como o COM a pede. `valor: null` repõe a omissão. */
export interface AlteracaoDeDefinicao {
  readonly chave: string;
  readonly valor: ValorDaDefinicao | null;
  readonly versao: number;
}

/** O que a página pede ao COM. O tenant é o da sessão, como no `Comercio`. */
export interface DefinicoesDoPainel {
  listarDefinicoes(tenantId: string, a: Actor): Promise<Resposta<readonly DefinicaoDaLoja[]>>;
  alterarDefinicao(tenantId: string, a: Actor, alteracao: AlteracaoDeDefinicao): Promise<Resposta<DefinicaoDaLoja>>;
}

/** Os interruptores de que uma definição pode depender. */
type Flag =
  | "KAMBA_LEMBRETES"
  | "KAMBA_CARRINHO_GUARDADO"
  | "KAMBA_LEMBRETE_DO_CARRINHO"
  | "KAMBA_SUGESTOES"
  | "KAMBA_IDENTIFICACAO_DO_CLIENTE"
  | "KAMBA_REVISAO_DA_ENCOMENDA"
  | "COM_PREPARACAO"
  | "COM_CANCELAMENTO"
  | "COM_APROVACAO_DO_DONO"
  | "COM_SAIDA_E_ENTREGA";

interface Textos {
  readonly titulo: string;
  readonly ajuda: string;
  /** O nome de cada opção de uma `escolha`, pelo código. */
  readonly opcoes?: Readonly<Record<string, string>>;
  /** As variáveis sem as quais a definição não tem efeito: até estarem ligadas, a página não a mostra. */
  readonly flags?: readonly Flag[];
}

/** O que o dono lê de cada definição, pela chave. */
export const TEXTOS: Readonly<Record<string, Textos>> = {
  "atendimento.silencio_dono_min": {
    titulo: "Quando o Assistente volta a responder",
    ajuda:
      "Quando responde a um cliente pelo seu telemóvel, o Assistente cala-se nessa conversa. " +
      "Se passar este tempo sem lhe escrever e o cliente mandar outra mensagem, o Assistente volta a responder. " +
      "Até lá, só a loja lhe responde: quanto maior o tempo, mais o cliente pode ficar à espera.",
  },
  "pagamentos.prazo_devolucao_dias": {
    titulo: "Prazo para resolver uma devolução",
    ajuda:
      "Quando há dinheiro de um cliente para devolver, a página «Devoluções» avisa se passar este prazo. " +
      "É só um aviso para si: nada se devolve nem se fecha sozinho.",
  },
  "encomendas.cancelar_paga": {
    titulo: "Cancelar sozinho as encomendas pagas",
    ajuda:
      "Uma encomenda por pagar, o cliente cancela-a sempre. Numa já paga, com «Não» é a loja que aceita ou recusa cada pedido. " +
      "Com «Sim», cancela-se logo se a preparação ainda não começou ou vai em «Em preparação», e a loja tem de devolver o dinheiro ao cliente.",
    flags: ["COM_CANCELAMENTO"],
  },
  "encomendas.aprovar": {
    titulo: "Aceitar cada encomenda antes do pagamento",
    ajuda:
      "Com «Sim», o cliente só recebe os dados para pagar depois de a loja aceitar a encomenda. " +
      "Com «Não», só espera pela loja a encomenda que tenha um produto marcado para confirmar consigo.",
    flags: ["COM_APROVACAO_DO_DONO"],
  },
  "encomendas.aprovacao_prazo_min": {
    titulo: "Quanto tempo tem para aceitar ou recusar",
    ajuda:
      "Se passar este tempo sem resposta sua, a encomenda cancela-se sozinha e o cliente é avisado. " +
      "Vale para as encomendas feitas depois de gravar.",
    flags: ["COM_APROVACAO_DO_DONO"],
  },
  "lembretes.marcacao": {
    titulo: "Lembrar as marcações aos clientes",
    ajuda: "Com «Sim», o Assistente avisa o cliente antes da hora marcada. Com «Não», nenhum aviso sai.",
    flags: ["KAMBA_LEMBRETES"],
  },
  "lembretes.marcacao_antecedencia_h": {
    titulo: "Quanto tempo antes sai o lembrete",
    ajuda:
      "Conta para trás a partir da hora marcada. Vale para as marcações feitas depois de gravar: " +
      "as que já existem mantêm a hora do lembrete que tinham.",
    flags: ["KAMBA_LEMBRETES"],
  },
  "carrinho.guardar_dias": {
    titulo: "Quantos dias se guarda o carrinho",
    ajuda:
      "O cliente que deixou artigos no carrinho e volta dentro deste prazo encontra-o, com os preços e o stock do dia. " +
      "Vale para os carrinhos a que o cliente mexer depois de gravar.",
    flags: ["KAMBA_CARRINHO_GUARDADO"],
  },
  "carrinho.lembrar": {
    titulo: "Lembrar o carrinho aos clientes",
    ajuda:
      "Com «Sim», quem deixou artigos no carrinho recebe um só lembrete, entre as oito da manhã e as oito da noite " +
      "e nas vinte e quatro horas depois da última mensagem dele. Com «Não», nenhum lembrete do carrinho sai.",
    flags: ["KAMBA_CARRINHO_GUARDADO", "KAMBA_LEMBRETE_DO_CARRINHO"],
  },
  "carrinho.lembrar_apos_min": {
    titulo: "Quanto tempo depois sai o lembrete do carrinho",
    ajuda: "Conta desde a última mensagem do cliente. Vale para os carrinhos a que o cliente mexer depois de gravar.",
    flags: ["KAMBA_CARRINHO_GUARDADO", "KAMBA_LEMBRETE_DO_CARRINHO"],
  },
  "carrinho.sugerir": {
    titulo: "Sugerir outros produtos",
    ajuda:
      "Com «Sim», quem junta um artigo ao carrinho vê até três produtos da sua loja que costumam ser comprados com ele " +
      "ou são da mesma categoria, uma só vez por carrinho. Com «Não», o Assistente não sugere nada.",
    flags: ["KAMBA_SUGESTOES"],
  },
  "cliente.pedir_segundo_contacto": {
    titulo: "Pedir um segundo contacto",
    ajuda:
      "Antes do primeiro pedido, o Assistente pergunta por outro número para a loja usar se não conseguir falar com o cliente. " +
      "O cliente pode saltar a pergunta.",
    flags: ["KAMBA_IDENTIFICACAO_DO_CLIENTE"],
  },
  "cliente.pedir_email": {
    titulo: "Pedir o email",
    ajuda: "Antes do primeiro pedido, o Assistente pergunta pelo email. O cliente pode saltar a pergunta.",
    flags: ["KAMBA_IDENTIFICACAO_DO_CLIENTE"],
  },
  "cliente.pedir_observacoes": {
    titulo: "Pedir observações para o pedido",
    ajuda: "Em cada pedido, o Assistente pergunta se há alguma observação para a loja. O cliente pode saltar a pergunta.",
    flags: ["KAMBA_IDENTIFICACAO_DO_CLIENTE"],
  },
  "cliente.exigir_nif": {
    titulo: "Pedir o NIF para facturar",
    ajuda:
      "Com «Sim», o Assistente pede o NIF antes do primeiro pedido, e sem ele o pedido não fica registado: " +
      "o cliente é encaminhado para a loja. Ligue só se precisa do NIF para facturar.",
    flags: ["KAMBA_IDENTIFICACAO_DO_CLIENTE"],
  },
  // KAM-406: a preparação das encomendas.
  "encomendas.conferencia": {
    titulo: "Conferir a encomenda antes de a dar por pronta",
    ajuda:
      "Com «Sim», a encomenda passa por «Em conferência» antes de o cliente ser avisado de que está pronta. " +
      "Com «Não», pode dá-la por pronta logo depois de a preparar.",
    flags: ["COM_PREPARACAO"],
  },
  "encomendas.preparacao_prazo_h": {
    titulo: "Prazo para preparar uma encomenda",
    ajuda:
      "Conta desde que a preparação começa. Se passar sem a encomenda ficar pronta, a página «Preparação» avisa. " +
      "É só um aviso para si, e vale para as encomendas que começarem depois de gravar.",
    flags: ["COM_PREPARACAO"],
  },
  "encomendas.falta_seguir": {
    titulo: "Artigo em falta: o cliente pode seguir sem ele",
    ajuda:
      "Com «Sim», quando faltar um artigo numa encomenda paga, o cliente pode escolher receber o resto. " +
      "A loja tem de lhe devolver o valor do que faltou, e a página «Preparação» lembra-o.",
    flags: ["COM_PREPARACAO"],
  },
  "encomendas.falta_reembolso": {
    titulo: "Artigo em falta: o cliente pode pedir o reembolso",
    ajuda:
      "Com «Sim», quando faltar um artigo numa encomenda paga, o cliente pode pedir o dinheiro de volta. " +
      "É só um pedido: é a loja que o aceita, e que devolve o dinheiro.",
    flags: ["COM_PREPARACAO"],
  },
  // KAM-408: a saída para entrega.
  "entregas.transito_prazo_h": {
    titulo: "Prazo para uma entrega chegar",
    ajuda:
      "Conta desde que marca «Saiu para entrega». Se passar sem dizer se chegou, a página «Preparação» avisa. " +
      "É só um aviso para si, e vale para as encomendas que saírem depois de gravar.",
    flags: ["COM_PREPARACAO", "COM_SAIDA_E_ENTREGA"],
  },
  "entregas.periodo_manha": voltaATentar("de manhã"),
  "entregas.periodo_tarde": voltaATentar("à tarde"),
  "entregas.periodo_noite": voltaATentar("à noite"),
  // KAM-400: só aparecem os meios que a plataforma oferece.
  "pagamento.transferencia": {
    titulo: "Receber por transferência bancária",
    ajuda:
      "O Assistente dá ao cliente os dados da sua conta, e a encomenda espera que confirme o pagamento. " +
      "Pede a conta de recebimento com os dados bancários. Se desligar todos os meios de pagamento, o Assistente deixa de registar encomendas.",
  },
  "pagamento.multicaixa_express": {
    titulo: "Receber por Multicaixa Express",
    ajuda:
      "O Assistente dá ao cliente uma referência para pagar, e o pagamento confirma-se sozinho. " +
      "Pede a conta do facilitador de pagamentos ligada.",
  },
  "pagamento.numerario_loja": {
    titulo: "Receber em dinheiro, na loja",
    ajuda: "O cliente paga quando for à loja, e é a loja que confirma que recebeu. Pede uma conta de recebimento.",
  },
  "pagamento.numerario_entrega": {
    titulo: "Receber em dinheiro, na entrega",
    ajuda:
      "O cliente paga a quem lhe leva a encomenda, e é a loja que confirma que recebeu. " +
      "Só aparece nas encomendas para entregar. Pede uma conta de recebimento.",
  },
  "reserva.prazo_transferencia_min": prazoParaPagar(
    "Prazo para pagar por transferência bancária",
    "Quanto tempo o cliente tem para fazer a transferência.",
  ),
  "reserva.prazo_multicaixa_express_min": prazoParaPagar(
    "Prazo para pagar por Multicaixa Express",
    "Quanto tempo a referência de pagamento fica válida.",
  ),
  "reserva.prazo_numerario_loja_min": prazoParaPagar(
    "Prazo para pagar em dinheiro, na loja",
    "Quanto tempo o cliente tem para ir à loja pagar. Conte com as horas em que a loja está fechada.",
  ),
  "reserva.prazo_numerario_entrega_min": prazoParaPagar(
    "Prazo para pagar em dinheiro, na entrega",
    "Quanto tempo a loja tem para entregar a encomenda e receber.",
  ),
};

/** KAM-398: o prazo para pagar, um por meio. O `COM` conta-o desde que a encomenda nasce. */
function prazoParaPagar(titulo: string, ajuda: string): Textos {
  return {
    titulo,
    ajuda:
      `${ajuda} Enquanto o prazo corre, os artigos ficam reservados para esse cliente. ` +
      "Vale para as encomendas feitas depois de gravar. Uma hora são 60 minutos, e um dia são 1440.",
    flags: ["KAMBA_REVISAO_DA_ENCOMENDA"],
  };
}

/** KAM-408: uma parte do dia em que a loja volta a tentar uma entrega que falhou. */
function voltaATentar(quando: string): Textos {
  return {
    titulo: `Voltar a tentar uma entrega ${quando}`,
    ajuda:
      `Com «Sim», quando não conseguir entregar uma encomenda, o Assistente deixa o cliente escolher que volte lá ${quando}, ` +
      "num dos três dias seguintes em que a loja abre. Se responder «Não» às três partes do dia, a conversa passa para si.",
    flags: ["COM_PREPARACAO", "COM_SAIDA_E_ENTREGA"],
  };
}

const SIM_OU_NAO: Readonly<Record<string, string>> = { sim: "Sim", nao: "Não" };

/** Um valor como o dono o lê. */
export function valorLegivel(d: Definicao, valor: ValorDaDefinicao): string {
  if (d.tipo === "booleano") return valor === true ? "Sim" : "Não";
  if (d.tipo === "inteiro") return `${valor} ${d.unidade}`;
  return TEXTOS[d.chave]?.opcoes?.[String(valor)] ?? String(valor);
}

function campo(d: Definicao, valor: ValorDaDefinicao): string {
  if (d.tipo === "inteiro") {
    return `<input name="valor" type="number" inputmode="numeric" step="1" required min="${d.minimo}" max="${d.maximo}" value="${escapar(String(valor))}">`;
  }
  const actual = d.tipo === "booleano" ? (valor === true ? "sim" : "nao") : String(valor);
  const opcoes: readonly (readonly [string, string])[] =
    d.tipo === "booleano" ? Object.entries(SIM_OU_NAO) : d.opcoes.map((o) => [o, valorLegivel(d, o)] as const);
  return `<select name="valor">${opcoes
    .map(([v, nome]) => `<option value="${escapar(v)}"${v === actual ? " selected" : ""}>${escapar(nome)}</option>`)
    .join("")}</select>`;
}

function formulario(d: Definicao, lida: DefinicaoDaLoja): string {
  const { titulo, ajuda } = TEXTOS[d.chave] ?? { titulo: d.chave, ajuda: "" };
  const limites = d.tipo === "inteiro" ? `Entre ${d.minimo} e ${d.maximo} ${d.unidade}. ` : "";
  const aviso = lida.foraDoCatalogo
    ? '<p class="aviso">O valor que tinha escolhido deixou de ser permitido. Está a valer o valor inicial.</p>'
    : "";
  const unidade = d.tipo === "inteiro" ? ` ${escapar(d.unidade)}` : "";
  return `<form class="definicao cartao" data-chave="${escapar(d.chave)}" data-tipo="${d.tipo}" data-versao="${lida.versao}">
<h3>${escapar(titulo)}</h3><p>${escapar(ajuda)}</p>${aviso}
<label>Valor ${campo(d, lida.valor)}${unidade}</label>
<p>${escapar(limites)}Valor inicial: ${escapar(valorLegivel(d, d.omissao))}.</p>
<button type="submit">Gravar</button> <button type="button" class="repor">Repor o valor inicial</button> <span class="saida" role="status"></span></form>`;
}

/** Os assuntos da página, pela ordem do índice, e o começo das chaves de cada um. Uma chave nova sem assunto falha no ensaio. */
export const ASSUNTOS: readonly { readonly id: string; readonly titulo: string; readonly chaves: readonly string[] }[] = [
  { id: "atendimento", titulo: "Atendimento", chaves: ["atendimento."] },
  { id: "encomendas", titulo: "Encomendas", chaves: ["encomendas."] },
  { id: "entregas", titulo: "Entregas", chaves: ["entregas."] },
  { id: "pagamentos", titulo: "Pagamentos e devoluções", chaves: ["pagamento.", "reserva.", "pagamentos."] },
  { id: "cliente", titulo: "O que se pergunta ao cliente", chaves: ["cliente."] },
  { id: "carrinho", titulo: "Carrinho e sugestões", chaves: ["carrinho."] },
  { id: "marcacoes", titulo: "Marcações", chaves: ["lembretes."] },
];
export const assuntoDa = (chave: string) => ASSUNTOS.find((a) => a.chaves.some((c) => chave.startsWith(c)));

/** Os formulários, um por definição do catálogo, por assunto e com o índice por cima (KAM-648). */
export function corpoDasDefinicoes(
  itens: readonly DefinicaoDaLoja[],
  catalogo: readonly Definicao[] = CATALOGO,
  ambiente: Readonly<Record<string, string | undefined>> = process.env,
): string {
  const lidas = new Map(itens.map((i) => [i.chave, i]));
  const valores: Readonly<Record<Flag, string | undefined>> = {
    KAMBA_LEMBRETES: ambiente["KAMBA_LEMBRETES"],
    KAMBA_CARRINHO_GUARDADO: ambiente["KAMBA_CARRINHO_GUARDADO"],
    KAMBA_LEMBRETE_DO_CARRINHO: ambiente["KAMBA_LEMBRETE_DO_CARRINHO"],
    KAMBA_SUGESTOES: ambiente["KAMBA_SUGESTOES"],
    KAMBA_IDENTIFICACAO_DO_CLIENTE: ambiente["KAMBA_IDENTIFICACAO_DO_CLIENTE"],
    KAMBA_REVISAO_DA_ENCOMENDA: ambiente["KAMBA_REVISAO_DA_ENCOMENDA"],
    // As flags do COM ligam-se com «1».
    COM_PREPARACAO: ambiente["COM_PREPARACAO"]?.trim() === "1" ? "ligada" : "",
    COM_CANCELAMENTO: ambiente["COM_CANCELAMENTO"]?.trim() === "1" ? "ligada" : "",
    COM_APROVACAO_DO_DONO: ambiente["COM_APROVACAO_DO_DONO"]?.trim() === "1" ? "ligada" : "",
    COM_SAIDA_E_ENTREGA: ambiente["COM_SAIDA_E_ENTREGA"]?.trim() === "1" ? "ligada" : "",
  };
  const mostra = (d: Definicao): boolean =>
    (TEXTOS[d.chave]?.flags ?? []).every((flag) => valores[flag]?.trim() === "ligada");
  // O COM ainda não a conhece (uma versão atrás): não se mostra um campo que não grava.
  const visiveis = catalogo.filter((d) => mostra(d) && lidas.has(d.chave));
  const grupos = [...ASSUNTOS, { id: "outras", titulo: "Outras", chaves: [] }]
    .map((a) => ({ ...a, suas: visiveis.filter((d) => (assuntoDa(d.chave)?.id ?? "outras") === a.id) }))
    .filter((a) => a.suas.length > 0);
  const indice = `<nav aria-label="Assuntos">${grupos.map((a) => `<a href="#${a.id}">${a.titulo}</a>`).join("")}</nav>`;
  return [
    ...(grupos.length > 1 ? [indice] : []),
    ...grupos.map((a) => `<section id="${a.id}"><h2>${a.titulo}</h2>\n${a.suas.map((d) => formulario(d, lidas.get(d.chave)!)).join("\n")}</section>`),
  ].join("\n");
}

/**
 * O guião da página. **Literal**, pela razão do `GUIAO_DOS_PRODUTOS`. Num conflito
 * mostra o valor em vigor e fica com a versão velha: gravar por cima pede recarregar.
 * Os botões param durante o pedido: um segundo toque era um conflito do dono consigo.
 */
export const GUIAO_DAS_DEFINICOES = [
  "document.querySelectorAll('form.definicao').forEach(function (f) {",
  "  var saida = f.querySelector('.saida');",
  "  var campo = f.elements.valor;",
  "  function mostrar(v) { campo.value = v === true ? 'sim' : v === false ? 'nao' : String(v); }",
  "  var botoes = f.querySelectorAll('button');",
  "  async function gravar(valor) {",
  "    botoes.forEach(function (b) { b.disabled = true; });",
  "    try { await pedir(valor); } finally { botoes.forEach(function (b) { b.disabled = false; }); }",
  "  }",
  "  async function pedir(valor) {",
  "    saida.textContent = 'A gravar...';",
  "    try {",
  "      var r = await fetch('/painel/definicoes/' + encodeURIComponent(f.dataset.chave), {",
  "        method: 'PATCH', credentials: 'same-origin',",
  "        headers: { 'content-type': 'application/json', 'idempotency-key': crypto.randomUUID() },",
  "        body: JSON.stringify({ valor: valor, versao: Number(f.dataset.versao) }) });",
  "      var j = await r.json().catch(function () { return {}; });",
  "    } catch (e) { saida.textContent = 'Sem ligação. Tente outra vez.'; return; }",
  "    // A resposta perdeu-se e a gravação tinha entrado: o conflito traz o valor pedido.",
  "    if (r.ok || (r.status === 409 && j.definicao.valor === valor)) {",
  "      f.dataset.versao = j.definicao.versao; mostrar(j.definicao.valor); saida.textContent = 'Gravado.';",
  "      var aviso = f.querySelector('.aviso'); if (aviso) aviso.remove(); return; }",
  "    if (r.status === 409) {",
  "      mostrar(j.definicao.valor);",
  "      saida.textContent = 'Outra alteração chegou primeiro: é o valor que vê agora. Recarregue a página para o mudar.';",
  "      return;",
  "    }",
  "    if (r.status === 401) { saida.textContent = 'A sessão terminou. Entre outra vez.'; return; }",
  "    // KAM-400: um meio de pagamento só se liga com a conta dele.",
  "    if (r.status === 404 && f.dataset.chave.indexOf('pagamento.') === 0) {",
  "      saida.textContent = 'Falta a conta de recebimento deste meio. Fale connosco para a ligar.'; return; }",
  "    saida.textContent = 'Não foi possível gravar (' + (j.erro || r.status) + ').';",
  "  }",
  "  f.addEventListener('submit', function (ev) {",
  "    ev.preventDefault();",
  "    var v = campo.value;",
  "    gravar(f.dataset.tipo === 'inteiro' ? Number(v) : f.dataset.tipo === 'booleano' ? v === 'sim' : v);",
  "  });",
  "  f.querySelector('.repor').addEventListener('click', function () { gravar(null); });",
  "});",
].join("\n");
