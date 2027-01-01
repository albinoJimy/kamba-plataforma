/**
 * O HTML da página dos gestores (KAM-651). Tudo o que vem da base passa pelo `html`, que o escapa: o nome de uma loja ou de
 * um produto é escrito por quem a KAMBÁ está a avaliar.
 *
 * Sem guião nenhum e sem nada de fora: a CSP é a mais fechada que a página aguenta.
 */

import { type Caso, type Lista, NOME_DA_LISTA, dia, idade } from "./textos.ts";

class Seguro {
  readonly texto: string;
  constructor(texto: string) {
    this.texto = texto;
  }
}
type Parte = string | number | Seguro | readonly Parte[];

const TROCAS: Readonly<Record<string, string>> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
const emHtml = (p: Parte): string =>
  p instanceof Seguro ? p.texto
  : Array.isArray(p) ? p.map(emHtml).join("")
  : String(p).replace(/[&<>"']/g, (c) => TROCAS[c] as string);

/** Escapa tudo o que se interpola, menos o que já saiu daqui. */
export function html(partes: TemplateStringsArray, ...valores: readonly Parte[]): Seguro {
  return new Seguro(partes.reduce((saida, p, i) => saida + emHtml(valores[i - 1] as Parte) + p));
}

export const cabecalhos = (nonce: string): Record<string, string> => ({
  "Content-Security-Policy": `default-src 'none'; style-src 'nonce-${nonce}'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'`,
  "Referrer-Policy": "no-referrer",
  "X-Content-Type-Options": "nosniff",
  "X-Frame-Options": "DENY",
  "Cross-Origin-Opener-Policy": "same-origin",
  "Cross-Origin-Resource-Policy": "same-origin",
  "Cache-Control": "no-store",
});

const ESTILO = `
*{box-sizing:border-box}body{margin:0;background:#fff;color:#16181d;font:16px/1.5 system-ui,sans-serif}
h1,h2,p,ul,ol,dl,dd{margin:0}a{color:#1746a2}a:focus-visible{outline:3px solid #1746a2;outline-offset:2px}
.topo{background:#16213a;color:#fff;padding:14px 20px;display:flex;flex-wrap:wrap;gap:4px 24px;justify-content:space-between}
.topo a{color:#fff;font-weight:700;text-decoration:none}main{max-width:820px;margin:0 auto;padding:24px 20px 48px;display:grid;gap:24px}
h1{font-size:28px;line-height:1.15}h2{font-size:19px;margin-bottom:8px}.leve{color:#4c5362}
.casos{list-style:none;padding:0;display:grid;gap:10px}
.casos a{display:block;color:inherit;text-decoration:none;border:2px solid #c9cfdc;border-radius:10px;padding:12px 16px}
.casos a:hover{border-color:#1746a2}.casos strong{display:block;line-height:1.3}.urgente{color:#a3210f;font-weight:700}
.casos .urgente-b{border-color:#a3210f}
.espera{background:#fff3d6;border-radius:10px;padding:14px 18px}ol{padding-left:22px;display:grid;gap:8px}
dl{display:grid;gap:12px}dt{color:#4c5362;font-size:14px}dd{font-weight:600;overflow-wrap:anywhere}
.resposta{border:2px solid #c9cfdc;border-radius:10px;padding:14px 16px;margin-bottom:10px;display:grid;gap:4px}
code{background:#eef1f7;border-radius:4px;padding:2px 6px;overflow-wrap:anywhere}`;

function folha(nonce: string, titulo: string, pessoa: string, corpo: Seguro): string {
  return html`<!doctype html>
<html lang="pt-AO"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>${titulo}</title><style nonce="${nonce}">${new Seguro(ESTILO)}</style></head><body>
<header class="topo"><a href="/">KAMBÁ · Gestão</a>${pessoa === "" ? "" : html`<span>${pessoa}</span>`}</header>
<main>${corpo}</main></body></html>`.texto;
}

const plural = (n: number): string => (n === 1 ? "1 caso à espera" : `${n} casos à espera`);

export function paginaDaLista(nonce: string, pessoa: string, grupos: readonly (readonly [Lista, readonly Caso[]])[], agora: Date): string {
  const por = grupos.flatMap(([, casos]) => casos).filter((c) => c.nota === "").length;
  const comCasos = grupos.filter(([, casos]) => casos.length > 0);
  return folha(nonce, plural(por), pessoa, html`
<div><h1>${por === 0 ? "Nada à espera" : plural(por)}</h1><p class="leve">Visto a ${dia(agora.toISOString())}. Volte a abrir a página para ver o que mudou.</p></div>
${comCasos.map(([lista, casos]) => html`<section><h2>${NOME_DA_LISTA[lista]}</h2><ul class="casos">${casos.map((c) => html`
<li><a${new Seguro(c.urgente ? ' class="urgente-b"' : "")} href="/caso/${lista}/${encodeURIComponent(c.id)}">${c.urgente ? html`<span class="urgente">Ver primeiro</span>` : ""}
<strong>${c.titulo}</strong><span class="leve">${c.loja || "sem nome"} · ${idade(c.segundos)}${c.nota === "" ? "" : ` · ${c.nota}`}</span></a></li>`)}</ul></section>`)}`);
}

export function paginaDoCaso(nonce: string, pessoa: string, c: Caso): string {
  return folha(nonce, c.titulo, pessoa, html`
<div>${c.urgente ? html`<p class="urgente">Ver primeiro</p>` : ""}<h1>${c.titulo}</h1><p class="leve">${c.loja || "sem nome"} · ${idade(c.segundos)}</p></div>
<section><h2>O que aconteceu</h2><p>${c.que}</p></section>
${c.factos.length === 0 ? "" : html`<section><dl>${c.factos.map(([nome, valor]) => html`<div><dt>${nome}</dt><dd>${valor || "não se sabe"}</dd></div>`)}</dl></section>`}
${c.espera === "" ? "" : html`<section class="espera"><h2>Se ninguém decidir</h2><p>${c.espera}</p></section>`}
${c.antes.length === 0 ? "" : html`<section><h2>Antes de decidir</h2><ol>${c.antes.map((p) => html`<li>${p}</li>`)}</ol></section>`}
<section><h2>${c.respostas.length === 0 ? "O que fazer" : "O que se pode decidir"}</h2>${c.respostas.length === 0 ? html`<p>${c.semResposta ?? ""}</p>` : html`
${c.respostas.map((r) => html`<div class="resposta"><strong>${r.nome}</strong><span>${r.efeito}</span><span class="leve">${r.quem}</span><span class="leve">Na consola: <code>${r.comando} ${c.id}</code></span></div>`)}
<p class="leve">Esta página ainda só mostra. A resposta dá-se na consola do servidor, e só depois de lá correr <code>${c.lista}</code>.</p>`}</section>
<p class="leve">Referência do caso: <code>${c.id}</code><br>Referência da loja: <code>${c.lojaId}</code></p>
<p><a href="/">Voltar à lista</a></p>`);
}

export function paginaSimples(nonce: string, titulo: string, frase: string): string {
  return folha(nonce, titulo, "", html`<div><h1>${titulo}</h1><p>${frase}</p></div>`);
}
