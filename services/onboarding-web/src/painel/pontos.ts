/**
 * A página «Pontos de levantamento» do painel (KAM-397).
 *
 *     GET   /painel/pontos   os pontos da loja, um por formulário, e um vazio no fim
 *     POST  /painel/pontos   grava um: sem `id` é novo, com `id` pede a versão lida
 *     POST  /painel/pontos/dias   os dias em que um ou mais fecham ou mudam de horas (KAM-474)
 *
 * Quem valida, conta os dez activos e guarda é o COM (`levantamento/pontos.ts` de lá). Um
 * ponto não se apaga, desliga-se: há encomendas que o apontam.
 *
 * O horário de cada dia escreve-se em quatro horas, e daqui sai na forma do COM
 * (`08:00-12:30,14:00-18:00`). Um campo de hora não sabe escrever 24:00: quem fecha à
 * meia-noite escreve 00:00.
 *
 * **Os feriados só se sugerem.** Um toque numa sugestão preenche o formulário, e nada muda até o
 * dono carregar em «Gravar os dias». A lista é a `FERIADOS_POR_OMISSAO` da equipa: só os que
 * calham sempre no mesmo dia, e a página di-lo.
 *
 * Sem a `COM_PONTOS_DE_LEVANTAMENTO`, as três rotas respondem 404 e o menu não mostra a página.
 */

import { diaEmLuanda, FERIADOS_POR_OMISSAO } from "@kamba/core-ts/revisao";
import type { Hono } from "hono";

import type { Actor, Resposta } from "./comercio.ts";
import { guiaoDaLista, tratadoresDaLista, type OpcoesDaLista } from "./lista_da_loja.ts";
import { escapar, moldura } from "./pagina.ts";
import { actor, type OpcoesDoPainel } from "./rotas_comum.ts";
import type { SessaoDoPainel } from "./sessao.ts";

/** Um ponto, como o COM o devolve ao dono. */
export interface Ponto {
  readonly id: string;
  readonly nome: string;
  readonly endereco: string;
  readonly contactoPublico: string | null;
  /** Sete textos, de segunda a domingo. Vazio é fechado. */
  readonly horario: readonly string[];
  /** `AAAA-MM-DD/AAAA-MM-DD=horas`, por ordem, sem os que já passaram. Sem horas, fechado. */
  readonly diasMarcados: readonly string[];
  readonly preparacaoMin: number;
  readonly activo: boolean;
  readonly versao: number;
  /** As encomendas por concluir que se levantam aqui. Só na lista. */
  readonly porLevantar?: number;
}

/** O que o dono grava. Sem `id`, é um ponto novo e a `versao` é 0. Os dias marcam-se à parte. */
export type GravacaoDePonto = Omit<Ponto, "id" | "diasMarcados" | "porLevantar"> & { readonly id: string | null };

/** Os dias a marcar em um ou mais pontos. `horas` vazias fecham, e a `null` desmarcam. */
export interface MarcacaoDeDias {
  readonly pontos: readonly string[];
  readonly de: string;
  readonly ate: string;
  readonly horas: string | null;
}

/** O que a página pede ao COM. O tenant é o da sessão, como no `Comercio`. */
export interface PontosDoPainel {
  listarPontos(tenantId: string, a: Actor): Promise<Resposta<readonly Ponto[]>>;
  gravarPonto(tenantId: string, a: Actor, ponto: GravacaoDePonto): Promise<Resposta<Ponto>>;
  marcarDias(tenantId: string, a: Actor, marcacao: MarcacaoDeDias): Promise<Resposta<readonly Ponto[]>>;
}

/**
 * A faixa das páginas por onde se entra (KAM-615): sem um ponto activo, o Assistente mostra os produtos e não regista
 * a encomenda (`loja_sem_pontos`). Uma zona activa também serve, mas só com a entrega em casa ligada: é o que decide
 * as modalidades no COM. Sem a leitura não se diz nada: era assustar sem saber. *Proposta.*
 */
export async function faixaDoLevantamento(
  { pontos, zonas, entregaEmCasa }: Pick<OpcoesDoPainel, "pontos" | "zonas" | "entregaEmCasa">,
  s: SessaoDoPainel,
  falhou: (erro: unknown) => void,
): Promise<string> {
  if (pontos === undefined) return "";
  const entregas = entregaEmCasa === true ? zonas : undefined;
  try {
    const [onde, para] = await Promise.all([pontos.listarPontos(s.tenantId, actor(s)), entregas?.listarZonas(s.tenantId, actor(s))]);
    if (onde.tipo !== "ok" || (para !== undefined && para.tipo !== "ok")) {
      falhou(new Error("o COM não deu os pontos ou as zonas"));
      return "";
    }
    if (onde.valor.some((p) => p.activo) || para?.valor.some((z) => z.activa) === true) return "";
    const ouEntrega = para === undefined ? "" : ', ou uma <a href="/painel/zonas">zona de entrega</a>';
    return `<p class="aviso" data-vender="sem_ponto">A sua loja não consegue registar pedidos: falta dizer onde se levantam. Escreva um <a href="/painel/pontos">ponto de levantamento</a>${ouEntrega}.</p>`;
  } catch (erro) {
    falhou(erro);
    return "";
  }
}

/** Os limites do COM (`LIMITES_DO_PONTO`), que o ensaio confronta. */
export const LIMITES = { nome: 24, endereco: 120, activos: 10, preparacaoMin: 2_880 } as const;
export const CORPO_MAXIMO_DO_PONTO = 4 * 1024;
/** Os dias de um período e os períodos de um ponto: os do COM, que o ensaio confronta. */
export const LIMITES_DOS_DIAS = { dias: 60, periodos: 40 } as const;
/** Quantos feriados se sugerem de cada vez. */
const FERIADOS_SUGERIDOS = 3;

const DIAS = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"] as const;
const MESES = [
  "Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho",
  "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro",
] as const;
const HORA = /^([01][0-9]|2[0-3]):[0-5][0-9]$/;

const TEXTOS = {
  campos: `Confirme os campos. O nome tem até ${LIMITES.nome} letras e o endereço entre 5 e ${LIMITES.endereco}, sem telefones, preços nem ligações. O contacto é um número angolano.`,
  horario: "Confirme o horário. Cada período precisa da hora de abrir e da de fechar, por ordem, e a loja abre pelo menos num dia.",
  preparacao: `O tempo de preparação escreve-se em minutos inteiros, até ${LIMITES.preparacaoMin}.`,
  cheia: `A loja já tem ${LIMITES.activos} pontos activos. Desligue um para ligar outro.`,
  nome_repetido: "Já tem um ponto activo com este nome. Mude esse, ou escolha outro nome.",
} as const;

const TEXTOS_DOS_DIAS = {
  campos: "Confirme os dias e tente outra vez.",
  datas: `Confirme as datas. O primeiro dia não pode ter passado, o último não pode vir antes dele, e cada período vai até ${LIMITES_DOS_DIAS.dias} dias.`,
  horas: "Confirme as horas. Cada período precisa da hora de abrir e da de fechar, por ordem.",
  cheia: `Um ponto guarda até ${LIMITES_DOS_DIAS.periodos} períodos marcados. Retire algum antes de juntar outro.`,
  nome_repetido: "Recarregue a página para ver o que está gravado.",
} as const;

export const GUIAO_DOS_PONTOS = [
  guiaoDaLista("ponto", "/painel/pontos", [
    "nome: e.nome.value, endereco: e.endereco.value, contacto: e.contacto.value,",
    "horario: Array.from(f.querySelectorAll('.dia')).map(function (d) {",
    "  return Array.from(d.querySelectorAll('input')).map(function (h) { return h.value; }); }),",
    "preparacao_min: e.preparacao_min.value.trim(), activo: e.activo.checked",
  ]),
  guiaoDaLista("dias", "/painel/pontos/dias", [
    "pontos: e.todos && e.todos.checked ? JSON.parse(f.dataset.todos) : [f.dataset.id],",
    "de: e.de.value, ate: e.ate.value || e.de.value, accao: e.accao.value,",
    "horas: Array.from(f.querySelectorAll('.horas input')).map(function (h) { return h.value; })",
  ]),
  "document.querySelectorAll('form.dias').forEach(function (f) {",
  "  var horas = f.querySelector('.horas');",
  "  if (!horas) { return; }",
  "  var acertar = function () { horas.hidden = f.elements.accao.value !== 'outras'; };",
  "  f.elements.accao.addEventListener('change', acertar);",
  "  acertar();",
  "  f.querySelectorAll('.feriado').forEach(function (b) {",
  "    b.addEventListener('click', function () {",
  "      f.elements.de.value = f.elements.ate.value = b.dataset.dia;",
  "      f.elements.accao.value = 'fechado';",
  "      acertar();",
  "      f.querySelector('.saida').textContent = 'Confirme e carregue em «Gravar os dias».';",
  "    });",
  "  });",
  "});",
  "document.querySelectorAll('form.ponto .repetir').forEach(function (b) {",
  "  b.addEventListener('click', function () {",
  "    var dias = b.form.querySelectorAll('.dia');",
  "    var segunda = dias[0].querySelectorAll('input');",
  "    for (var d = 1; d < 5; d++) {",
  "      dias[d].querySelectorAll('input').forEach(function (h, i) { h.value = segunda[i].value; });",
  "    }",
  "  });",
  "});",
].join("\n");

/** As quatro horas de um dia: abre, fecha, volta a abrir, fecha. */
function horasDoDia(dia: string): readonly string[] {
  const horas = dia === "" ? [] : dia.split(/[-,]/);
  return [0, 1, 2, 3].map((i) => (horas[i] ?? "").replace("24:00", "00:00"));
}

function linhaDoDia(nome: string, dia: string): string {
  return `<div class="dia"><strong>${nome}</strong><br>${quatroHoras(nome, dia)}</div>`;
}

function quatroHoras(nome: string, dia: string): string {
  const [abre, fecha, reabre, encerra] = horasDoDia(dia).map(escapar);
  const hora = (rotulo: string, valor: string | undefined): string =>
    `<input type="time" aria-label="${nome}, ${rotulo}" value="${valor ?? ""}">`;
  return `${hora("abre", abre)} às ${hora("fecha", fecha)} e ${hora("volta a abrir", reabre)} às ${hora("volta a fechar", encerra)}`;
}

/** `2026-12-25` como «25 de Dezembro de 2026». */
function porExtenso(data: string): string {
  return `${Number(data.slice(8))} de ${MESES[Number(data.slice(5, 7)) - 1] ?? ""} de ${data.slice(0, 4)}`;
}

/** Os próximos feriados de dia certo que ainda não estão marcados neste ponto. */
export function feriadosPorMarcar(marcados: readonly string[], agora: Date): readonly string[] {
  const hoje = diaEmLuanda(agora);
  const ano = Number(hoje.slice(0, 4));
  return [ano, ano + 1]
    .flatMap((a) => FERIADOS_POR_OMISSAO.fixos.map((dia) => `${a}-${dia}`))
    .sort()
    .filter((dia) => dia >= hoje && !marcados.some((m) => m.slice(0, 10) <= dia && dia <= m.slice(11, 21)))
    .slice(0, FERIADOS_SUGERIDOS);
}

/** Um período marcado, com o botão que o retira. */
function periodoMarcado(p: Ponto, marcado: string): string {
  const [de, ate, horas] = [marcado.slice(0, 10), marcado.slice(11, 21), marcado.slice(22)];
  const quando = de === ate ? porExtenso(de) : `De ${porExtenso(de)} a ${porExtenso(ate)}`;
  const como = horas === "" ? "fechado" : horas.replaceAll("-", " às ").replace(",", " e ");
  return `<form class="dias" data-id="${escapar(p.id)}"><input type="hidden" name="de" value="${escapar(de)}"><input type="hidden" name="ate" value="${escapar(ate)}"><input type="hidden" name="accao" value="normal">
${escapar(quando)}: ${escapar(como)} <button type="submit">Retirar</button> <span class="saida" role="status"></span></form>`;
}

/** Os dias marcados de um ponto, o formulário para marcar outros e os feriados que aí vêm. */
function diasDoPonto(p: Ponto, activos: readonly Ponto[], agora: Date): string {
  const hoje = diaEmLuanda(agora);
  const quantas = p.porLevantar;
  const emTodos = activos.reduce((soma, a) => soma + (a.porLevantar ?? 0), 0);
  // Um COM anterior ao KAM-474 não as conta, e «não há» seria mentira.
  const aviso =
    quantas === undefined
      ? ""
      : quantas === 0
      ? "<p>Não há encomendas por levantar neste ponto.</p>"
      : `<p class="aviso">Há ${quantas} ${quantas === 1 ? "encomenda" : "encomendas"} por levantar neste ponto. O Assistente não avisa sozinho estes clientes: se fechar num dia que lhes foi dito, fale com eles.</p>`;
  const sugeridos = feriadosPorMarcar(p.diasMarcados, agora)
    .map((dia) => `<button type="button" class="feriado" data-dia="${dia}">${porExtenso(dia)}</button>`)
    .join(" ");
  return `<h3>Dias em que fecha ou muda de horas</h3>
${p.diasMarcados.length === 0 ? "<p>Nenhum dia marcado.</p>" : p.diasMarcados.map((m) => periodoMarcado(p, m)).join("\n")}
${aviso}
<form class="dias" data-id="${escapar(p.id)}" data-todos="${escapar(JSON.stringify(activos.map((a) => a.id)))}">
<label>Primeiro dia <input name="de" type="date" required min="${hoje}"></label>
<label>Último dia (em branco, é só um) <input name="ate" type="date" min="${hoje}"></label>
<label>Nesses dias <select name="accao"><option value="fechado">está fechado</option><option value="outras">abre a outras horas</option><option value="normal">volta ao horário da semana</option></select></label>
<p class="horas">${quatroHoras("Dias marcados", "")}</p>
${activos.length > 1 ? `<label><input type="checkbox" name="todos"> Em todos os pontos activos${quantas === undefined ? "" : ` (encomendas por levantar em todos: ${emTodos})`}</label>` : ""}
<p>Próximos feriados: ${sugeridos}<br>Carregue num para o pôr aqui; só conta depois de gravar. A lista pode não estar completa: não traz o Carnaval, a Sexta-feira Santa nem as pontes.</p>
<button type="submit">Gravar os dias</button> <span class="saida" role="status"></span></form>`;
}

function formulario(p: Ponto | null, dias = ""): string {
  return `<details class="cartao"${p === null ? " open" : ""}><summary>${p === null ? "Novo ponto" : `${escapar(p.nome)}${p.activo ? "" : " (desligado)"}`}</summary>
<form class="ponto" data-id="${escapar(p?.id ?? "")}" data-versao="${p?.versao ?? 0}">
<label>Nome do ponto <input name="nome" required maxlength="${LIMITES.nome}" value="${escapar(p?.nome ?? "")}"></label>
<label>Endereço, com uma referência que o cliente conheça <textarea name="endereco" required maxlength="${LIMITES.endereco}" rows="2">${escapar(p?.endereco ?? "")}</textarea></label>
<label>Telefone que o cliente pode ver (opcional) <input name="contacto" type="tel" inputmode="tel" value="${escapar(p?.contactoPublico ?? "")}"></label>
<p>Horário. Deixe em branco os dias em que está fechado. O segundo par de horas é para quem fecha ao almoço.</p>
${DIAS.map((nome, i) => linhaDoDia(nome, p?.horario[i] ?? "")).join("\n")}
<button type="button" class="repetir">Repetir a segunda até sexta</button>
<label>Minutos para preparar uma encomenda, com a loja aberta <input name="preparacao_min" required inputmode="numeric" pattern="[0-9]*" value="${p?.preparacaoMin ?? ""}"></label>
<label><input type="checkbox" name="activo"${p === null || p.activo ? " checked" : ""}> O cliente pode levantar aqui</label>
<button type="submit">Gravar</button> <span class="saida" role="status"></span></form>${dias}</details>`;
}

/** A página: um ponto por cartão, e o novo no fim. */
export function paginaDosPontos(nonce: string, pontos: readonly Ponto[], agora: Date): string {
  const ligados = pontos.filter((p) => p.activo);
  const activos = ligados.length;
  const semPontos =
    activos === 0
      ? '<p class="aviso">Ainda não tem pontos activos. Enquanto for assim, o Assistente não consegue dizer ao cliente onde levantar, e pode deixar de registar encomendas.</p>'
      : `<p>${activos} de ${LIMITES.activos} pontos activos.</p>`;
  return moldura(
    nonce,
    "Pontos de levantamento",
    `<p>Diga onde e a que horas o cliente levanta a encomenda. O que escrever aqui é público e chega ao cliente tal e qual: não ponha a morada da sua casa, a não ser que seja lá a loja.</p>
${semPontos}${pontos.map((p) => formulario(p, diasDoPonto(p, ligados, agora))).join("\n")}${formulario(null)}`,
    `<script nonce="${escapar(nonce)}">${GUIAO_DOS_PONTOS}</script>`,
  );
}

/** As quatro horas de um dia na forma do COM, ou `null` se um período está a meio. */
function diaDoCom(horas: unknown): string | null {
  if (!Array.isArray(horas) || horas.length !== 4) return null;
  const periodos: string[] = [];
  for (const [abre, fecha] of [horas.slice(0, 2), horas.slice(2)]) {
    if (abre === "" && fecha === "") continue;
    if (typeof abre !== "string" || typeof fecha !== "string" || !HORA.test(abre) || !HORA.test(fecha)) return null;
    periodos.push(`${abre}-${fecha === "00:00" ? "24:00" : fecha}`);
  }
  // A ordem das horas é a mesma do texto: `HH:MM` compara-se como está.
  const ordem = periodos.join("-").split("-");
  return periodos.length === 0 || ordem.every((h, i) => i === 0 || h > (ordem[i - 1] ?? "")) ? periodos.join(",") : null;
}

/** O corpo do `POST`, ou a chave do erro. Os limites do nome, do endereço e do contacto são do COM. */
export function lerPonto(corpo: unknown): GravacaoDePonto | "campos" | "horario" | "preparacao" {
  if (typeof corpo !== "object" || corpo === null || Array.isArray(corpo)) return "campos";
  const { id, versao, nome, endereco, contacto, horario, preparacao_min: preparacao, activo } = corpo as Record<string, unknown>;
  if (id !== null && typeof id !== "string") return "campos";
  if (typeof versao !== "number" || !Number.isInteger(versao) || versao < 0) return "campos";
  if (typeof nome !== "string" || typeof endereco !== "string" || typeof contacto !== "string") return "campos";
  if (typeof activo !== "boolean") return "campos";
  if (!Array.isArray(horario) || horario.length !== DIAS.length) return "horario";
  const dias = horario.map(diaDoCom);
  if (!dias.every((d) => d !== null) || dias.every((d) => d === "")) return "horario";
  if (typeof preparacao !== "string" || !/^[0-9]{1,4}$/.test(preparacao)) return "preparacao";
  const preparacaoMin = Number(preparacao);
  if (preparacaoMin > LIMITES.preparacaoMin) return "preparacao";
  return {
    id, versao, nome, endereco, contactoPublico: contacto.trim() === "" ? null : contacto, horario: dias, preparacaoMin, activo,
  };
}

const DATA = /^20[0-9]{2}-[0-9]{2}-[0-9]{2}$/;

/** O corpo do `POST` dos dias, ou a chave do erro. Se as datas existem e cabem, o COM volta a ver. */
export function lerMarcacao(corpo: unknown, agora: Date): MarcacaoDeDias | "campos" | "datas" | "horas" {
  if (typeof corpo !== "object" || corpo === null || Array.isArray(corpo)) return "campos";
  const { pontos, de, ate, accao, horas } = corpo as Record<string, unknown>;
  if (!Array.isArray(pontos) || pontos.length === 0 || !pontos.every((p) => typeof p === "string")) return "campos";
  if (typeof de !== "string" || typeof ate !== "string" || !DATA.test(de) || !DATA.test(ate)) return "datas";
  const dias = (Date.parse(ate) - Date.parse(de)) / 86_400_000;
  // Um período que já começou ainda se retira; marcar é só de hoje em diante.
  if (!(dias >= 0 && dias < LIMITES_DOS_DIAS.dias) || (accao === "normal" ? ate : de) < diaEmLuanda(agora)) return "datas";
  if (accao === "normal") return { pontos, de, ate, horas: null };
  if (accao === "fechado") return { pontos, de, ate, horas: "" };
  if (accao !== "outras") return "campos";
  const dia = diaDoCom(horas);
  return dia === null || dia === "" ? "horas" : { pontos, de, ate, horas: dia };
}

export interface OpcoesDosPontos extends OpcoesDaLista {
  /** Ausente com a `COM_PONTOS_DE_LEVANTAMENTO` desligada, e as duas rotas dão 404. */
  readonly pontos: PontosDoPainel | undefined;
  readonly relogio: () => Date;
}

/** Monta as três rotas na aplicação do painel. */
export function rotasDosPontos(app: Hono, o: OpcoesDosPontos): void {
  const { pontos, relogio } = o;
  const { pagina, gravar } = tratadoresDaLista<Ponto, GravacaoDePonto, "horario" | "preparacao">(o, {
    rotas: { ler: "pontos", gravar: "ponto_gravar" },
    corpoMaximo: CORPO_MAXIMO_DO_PONTO,
    textos: TEXTOS,
    operacoes: pontos && {
      listar: (tenantId, a) => pontos.listarPontos(tenantId, a),
      gravar: (tenantId, a, ponto) => pontos.gravarPonto(tenantId, a, ponto),
    },
    ler: lerPonto,
    desenhar: (n, lista) => paginaDosPontos(n, lista, relogio()),
  });
  const { gravar: marcar } = tratadoresDaLista<Ponto, MarcacaoDeDias & { readonly id?: null }, "datas" | "horas">(o, {
    rotas: { ler: "pontos", gravar: "ponto_dias" },
    corpoMaximo: CORPO_MAXIMO_DO_PONTO,
    textos: TEXTOS_DOS_DIAS,
    operacoes: pontos && {
      listar: (tenantId, a) => pontos.listarPontos(tenantId, a),
      async gravar(tenantId, a, marcacao) {
        const r = await pontos.marcarDias(tenantId, a, marcacao);
        // A resposta do `POST` só leva o identificador e a versão, e a página recarrega.
        return r.tipo === "erro" ? r : { tipo: r.tipo, valor: r.valor[0] as Ponto };
      },
    },
    ler: (corpo) => lerMarcacao(corpo, relogio()),
    desenhar: (n, lista) => paginaDosPontos(n, lista, relogio()),
  });
  app.get("/painel/pontos", pagina);
  app.post("/painel/pontos", gravar);
  app.post("/painel/pontos/dias", marcar);
}
