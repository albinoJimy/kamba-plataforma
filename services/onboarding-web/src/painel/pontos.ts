/**
 * A página «Pontos de levantamento» do painel (KAM-397).
 *
 *     GET   /painel/pontos   os pontos da loja, um por formulário, e um vazio no fim
 *     POST  /painel/pontos   grava um: sem `id` é novo, com `id` pede a versão lida
 *
 * Quem valida, conta os dez activos e guarda é o COM (`levantamento/pontos.ts` de lá). Um
 * ponto não se apaga, desliga-se: há encomendas que o apontam.
 *
 * O horário de cada dia escreve-se em quatro horas, e daqui sai na forma do COM
 * (`08:00-12:30,14:00-18:00`). Um campo de hora não sabe escrever 24:00: quem fecha à
 * meia-noite escreve 00:00.
 *
 * Sem a `COM_PONTOS_DE_LEVANTAMENTO`, as duas rotas respondem 404 e o menu não mostra a página.
 */

import type { Hono } from "hono";

import type { Actor, Resposta } from "./comercio.ts";
import { guiaoDaLista, tratadoresDaLista, type OpcoesDaLista } from "./lista_da_loja.ts";
import { escapar, moldura } from "./pagina.ts";

/** Um ponto, como o COM o devolve ao dono. */
export interface Ponto {
  readonly id: string;
  readonly nome: string;
  readonly endereco: string;
  readonly contactoPublico: string | null;
  /** Sete textos, de segunda a domingo. Vazio é fechado. */
  readonly horario: readonly string[];
  readonly preparacaoMin: number;
  readonly activo: boolean;
  readonly versao: number;
}

/** O que o dono grava. Sem `id`, é um ponto novo e a `versao` é 0. */
export type GravacaoDePonto = Omit<Ponto, "id"> & { readonly id: string | null };

/** O que a página pede ao COM. O tenant é o da sessão, como no `Comercio`. */
export interface PontosDoPainel {
  listarPontos(tenantId: string, a: Actor): Promise<Resposta<readonly Ponto[]>>;
  gravarPonto(tenantId: string, a: Actor, ponto: GravacaoDePonto): Promise<Resposta<Ponto>>;
}

/** Os limites do COM (`LIMITES_DO_PONTO`), que o ensaio confronta. */
export const LIMITES = { nome: 24, endereco: 120, activos: 10, preparacaoMin: 2_880 } as const;
export const CORPO_MAXIMO_DO_PONTO = 4 * 1024;

const DIAS = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"] as const;
const HORA = /^([01][0-9]|2[0-3]):[0-5][0-9]$/;

const TEXTOS = {
  campos: `Confirme os campos. O nome tem até ${LIMITES.nome} letras e o endereço entre 5 e ${LIMITES.endereco}, sem telefones, preços nem ligações. O contacto é um número angolano.`,
  horario: "Confirme o horário. Cada período precisa da hora de abrir e da de fechar, por ordem, e a loja abre pelo menos num dia.",
  preparacao: `O tempo de preparação escreve-se em minutos inteiros, até ${LIMITES.preparacaoMin}.`,
  cheia: `A loja já tem ${LIMITES.activos} pontos activos. Desligue um para ligar outro.`,
  nome_repetido: "Já tem um ponto activo com este nome. Mude esse, ou escolha outro nome.",
} as const;

export const GUIAO_DOS_PONTOS = [
  guiaoDaLista("ponto", "/painel/pontos", [
    "nome: e.nome.value, endereco: e.endereco.value, contacto: e.contacto.value,",
    "horario: Array.from(f.querySelectorAll('.dia')).map(function (d) {",
    "  return Array.from(d.querySelectorAll('input')).map(function (h) { return h.value; }); }),",
    "preparacao_min: e.preparacao_min.value.trim(), activo: e.activo.checked",
  ]),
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
  const [abre, fecha, reabre, encerra] = horasDoDia(dia).map(escapar);
  const hora = (rotulo: string, valor: string | undefined): string =>
    `<input type="time" aria-label="${nome}, ${rotulo}" value="${valor ?? ""}">`;
  return `<div class="dia"><strong>${nome}</strong><br>${hora("abre", abre)} às ${hora("fecha", fecha)} e ${hora("volta a abrir", reabre)} às ${hora("volta a fechar", encerra)}</div>`;
}

function formulario(p: Ponto | null): string {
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
<button type="submit">Gravar</button> <span class="saida" role="status"></span></form></details>`;
}

/** A página: um ponto por cartão, e o novo no fim. */
export function paginaDosPontos(nonce: string, pontos: readonly Ponto[]): string {
  const activos = pontos.filter((p) => p.activo).length;
  const semPontos =
    activos === 0
      ? '<p class="aviso">Ainda não tem pontos activos. Enquanto for assim, o Assistente não consegue dizer ao cliente onde levantar, e pode deixar de registar encomendas.</p>'
      : `<p>${activos} de ${LIMITES.activos} pontos activos.</p>`;
  return moldura(
    nonce,
    "Pontos de levantamento",
    `<p>Diga onde e a que horas o cliente levanta a encomenda. O que escrever aqui é público e chega ao cliente tal e qual: não ponha a morada da sua casa, a não ser que seja lá a loja.</p>
${semPontos}${pontos.map(formulario).join("\n")}${formulario(null)}`,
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

export interface OpcoesDosPontos extends OpcoesDaLista {
  /** Ausente com a `COM_PONTOS_DE_LEVANTAMENTO` desligada, e as duas rotas dão 404. */
  readonly pontos: PontosDoPainel | undefined;
}

/** Monta as duas rotas na aplicação do painel. */
export function rotasDosPontos(app: Hono, o: OpcoesDosPontos): void {
  const { pontos } = o;
  const { pagina, gravar } = tratadoresDaLista<Ponto, GravacaoDePonto, "horario" | "preparacao">(o, {
    rotas: { ler: "pontos", gravar: "ponto_gravar" },
    corpoMaximo: CORPO_MAXIMO_DO_PONTO,
    textos: TEXTOS,
    operacoes: pontos && {
      listar: (tenantId, a) => pontos.listarPontos(tenantId, a),
      gravar: (tenantId, a, ponto) => pontos.gravarPonto(tenantId, a, ponto),
    },
    ler: lerPonto,
    desenhar: paginaDosPontos,
  });
  app.get("/painel/pontos", pagina);
  app.post("/painel/pontos", gravar);
}
