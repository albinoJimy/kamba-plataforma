/**
 * A página «Zonas de entrega» do painel (KAM-396).
 *
 *     GET   /painel/zonas   as zonas da loja, uma por formulário, e uma vazia no fim
 *     POST  /painel/zonas   grava uma: sem `id` é nova, com `id` pede a versão lida
 *
 * Quem valida, conta as dez activas e guarda é o COM (`entregas/zonas.ts` de lá). Daqui
 * passam o que o dono escreveu e o preço máximo do painel. Uma zona não se apaga,
 * desliga-se: há encomendas que a apontam.
 *
 * Sem a `COM_ZONAS_DE_ENTREGA`, as duas rotas respondem 404 e o menu não mostra a página.
 */

import type { Hono } from "hono";

import type { Actor, Resposta } from "./comercio.ts";
import { guiaoDaLista, tratadoresDaLista, type OpcoesDaLista } from "./lista_da_loja.ts";
import { escapar, kz, moldura } from "./pagina.ts";
import { CENTIMOS_POR_KZ, lerKz } from "./validacao.ts";

/** Uma zona, como o COM a devolve ao dono. */
export interface Zona {
  readonly id: string;
  readonly nome: string;
  readonly provincia: string;
  readonly municipio: string;
  readonly bairros: readonly string[];
  readonly precoMinor: bigint;
  readonly currency: string;
  readonly activa: boolean;
  readonly versao: number;
}

/** O que o dono grava. Sem `id`, é uma zona nova e a `versao` é 0. */
export type GravacaoDeZona = Omit<Zona, "id" | "currency"> & { readonly id: string | null };

/** O que a página pede ao COM. O tenant é o da sessão, como no `Comercio`. */
export interface ZonasDoPainel {
  listarZonas(tenantId: string, a: Actor): Promise<Resposta<readonly Zona[]>>;
  gravarZona(tenantId: string, a: Actor, zona: GravacaoDeZona): Promise<Resposta<Zona>>;
}

/** Os limites do COM (`LIMITES_DA_ZONA`), que o ensaio confronta. O corpo com todos no máximo cabe no tecto. */
export const LIMITES = { nome: 24, lugar: 40, bairros: 50, activas: 10 } as const;
export const CORPO_MAXIMO_DA_ZONA = 8 * 1024;

const TEXTOS = {
  campos: `Confirme os campos. O nome da zona e o de cada bairro têm até ${LIMITES.nome} letras, sem telefones nem ligações, e o preço escreve-se em Kz inteiros, como 1500 ou 1 500.`,
  ilegivel: "Não se percebe o preço da entrega. Escreva-o em Kz inteiros, como 1500, 1 500 ou 1.500,00.",
  preco: "O preço passa do máximo que o painel aceita. Confirme os zeros.",
  cheia: `A loja já tem ${LIMITES.activas} zonas activas. Desligue uma para ligar outra.`,
  nome_repetido: "Já tem uma zona activa com este nome. Mude essa, ou escolha outro nome.",
} as const;

export const GUIAO_DAS_ZONAS = guiaoDaLista("zona", "/painel/zonas", [
  "nome: e.nome.value, provincia: e.provincia.value, municipio: e.municipio.value,",
  "bairros: e.bairros.value.split(/[,;\\n]/).map(function (b) { return b.trim(); }).filter(Boolean),",
  "preco_kz: e.preco_kz.value.trim(), activa: e.activa.checked",
]);

function formulario(z: Zona | null): string {
  const texto = (nome: string, rotulo: string, valor: string, maximo: number): string =>
    `<label>${rotulo} <input name="${nome}" required maxlength="${maximo}" value="${escapar(valor)}"></label>`;
  const preco = z === null ? "" : (z.precoMinor / CENTIMOS_POR_KZ).toString();
  const resumo =
    z === null
      ? "Nova zona"
      : `${escapar(z.nome)}: ${z.precoMinor === 0n ? "entrega grátis" : escapar(kz(z.precoMinor))}${z.activa ? "" : " (desligada)"}`;
  return `<details class="cartao"${z === null ? " open" : ""}><summary>${resumo}</summary>
<form class="zona" data-id="${escapar(z?.id ?? "")}" data-versao="${z?.versao ?? 0}">
${texto("nome", "Nome da zona", z?.nome ?? "", LIMITES.nome)}
${texto("provincia", "Província", z?.provincia ?? "Luanda", LIMITES.lugar)}
${texto("municipio", "Município", z?.municipio ?? "", LIMITES.lugar)}
<label>Bairros, um por linha, com até ${LIMITES.nome} letras cada (vazio: o município inteiro) <textarea name="bairros" rows="4">${escapar((z?.bairros ?? []).join("\n"))}</textarea></label>
<label>Preço da entrega em Kz <input name="preco_kz" required inputmode="decimal" value="${preco}"></label>
<label><input type="checkbox" name="activa"${z === null || z.activa ? " checked" : ""}> Entregar nesta zona</label>
<button type="submit">Gravar</button> <span class="saida" role="status"></span></form></details>`;
}

/** A página: uma zona por cartão, e a nova no fim. */
export function paginaDasZonas(nonce: string, zonas: readonly Zona[]): string {
  const activas = zonas.filter((z) => z.activa).length;
  const semZonas =
    activas === 0
      ? '<p class="aviso">Ainda não tem zonas activas. Enquanto for assim, a loja não aceita encomendas para entregar.</p>'
      : `<p>${activas} de ${LIMITES.activas} zonas activas.</p>`;
  return moldura(
    nonce,
    "Zonas de entrega",
    `<p>Diga onde a loja entrega e quanto custa. O preço da zona soma-se ao total da encomenda. Um preço novo vale para as encomendas que ainda não foram confirmadas.</p>
${semZonas}${zonas.map(formulario).join("\n")}${formulario(null)}`,
    `<script nonce="${escapar(nonce)}">${GUIAO_DAS_ZONAS}</script>`,
  );
}

/** O corpo do `POST`, ou a chave do erro. Os limites de cada nome são do COM. */
export function lerZona(corpo: unknown, maximoKz: bigint): GravacaoDeZona | "campos" | "preco" | "ilegivel" {
  if (typeof corpo !== "object" || corpo === null || Array.isArray(corpo)) return "campos";
  const { id, versao, nome, provincia, municipio, bairros, preco_kz: preco, activa } = corpo as Record<string, unknown>;
  if (id !== null && typeof id !== "string") return "campos";
  if (typeof versao !== "number" || !Number.isInteger(versao) || versao < 0) return "campos";
  if (typeof nome !== "string" || typeof provincia !== "string" || typeof municipio !== "string") return "campos";
  if (!Array.isArray(bairros) || !bairros.every((b) => typeof b === "string")) return "campos";
  if (typeof activa !== "boolean" || typeof preco !== "string") return "campos";
  const lido = lerKz(preco);
  if (lido === null || lido.centimos !== "00") return "ilegivel";
  if (BigInt(lido.kz) > maximoKz) return "preco";
  return { id, versao, nome, provincia, municipio, bairros, precoMinor: BigInt(lido.kz) * CENTIMOS_POR_KZ, activa };
}

export interface OpcoesDasZonas extends OpcoesDaLista {
  /** Ausente com a `COM_ZONAS_DE_ENTREGA` desligada, e as duas rotas dão 404. */
  readonly zonas: ZonasDoPainel | undefined;
  readonly maximoKz: bigint;
}

/** Monta as duas rotas na aplicação do painel. */
export function rotasDasZonas(app: Hono, o: OpcoesDasZonas): void {
  const { zonas } = o;
  const { pagina, gravar } = tratadoresDaLista<Zona, GravacaoDeZona, "preco" | "ilegivel">(o, {
    rotas: { ler: "zonas", gravar: "zona_gravar" },
    corpoMaximo: CORPO_MAXIMO_DA_ZONA,
    textos: TEXTOS,
    operacoes: zonas && {
      listar: (tenantId, a) => zonas.listarZonas(tenantId, a),
      gravar: (tenantId, a, zona) => zonas.gravarZona(tenantId, a, zona),
    },
    ler: (corpo) => lerZona(corpo, o.maximoKz),
    desenhar: paginaDasZonas,
  });
  app.get("/painel/zonas", pagina);
  app.post("/painel/zonas", gravar);
}
