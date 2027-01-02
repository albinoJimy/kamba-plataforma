/**
 * O HTML da página dos gestores (KAM-651). Tudo o que vem da base passa pelo `html`, que o escapa: o nome de uma loja ou de
 * um produto é escrito por quem a KAMBÁ está a avaliar.
 *
 * Nada de fora, e só as duas páginas que falam com a chave têm um guião: a CSP é a mais fechada que cada página aguenta.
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

export const cabecalhos = (nonce: string, comGuiao = false): Record<string, string> => ({
  "Content-Security-Policy": `default-src 'none'; style-src 'nonce-${nonce}';${comGuiao ? ` script-src 'nonce-${nonce}';` : ""} form-action 'self'; frame-ancestors 'none'; base-uri 'none'`,
  // E não `no-referrer`: com esse, o navegador manda `Origin: null` nos formulários, e é por ele que se recusam os de fora.
  "Referrer-Policy": "same-origin",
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
button,input,select{font:inherit;padding:10px 16px;border:2px solid #c9cfdc;border-radius:10px;background:#fff;color:inherit}
button{background:#1746a2;border-color:#1746a2;color:#fff;font-weight:700;cursor:pointer}button:focus-visible{outline:3px solid #16181d;outline-offset:2px}
.topo form{display:inline}.topo button{background:none;border:0;padding:0 0 0 14px;text-decoration:underline;font-weight:400}
.ficha{display:grid;gap:14px;justify-items:start}label{display:grid;gap:4px}[hidden]{display:none}
code{background:#eef1f7;border-radius:4px;padding:2px 6px;overflow-wrap:anywhere}`;

function folha(nonce: string, titulo: string, pessoa: string, corpo: Seguro): string {
  return html`<!doctype html>
<html lang="pt-AO"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>${titulo}</title><style nonce="${nonce}">${new Seguro(ESTILO)}</style></head><body>
<header class="topo"><a href="/">KAMBÁ · Gestão</a>${pessoa === "" ? "" : html`<div><span>${pessoa}</span><form method="post" action="/sair"><button>Sair</button></form></div>`}</header>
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

export function paginaSimples(nonce: string, titulo: string, frase: string, seguir?: readonly [endereco: string, nome: string]): string {
  return folha(nonce, titulo, "", html`<div><h1>${titulo}</h1><p>${frase}</p></div>${seguir === undefined ? "" : html`<p><a href="${seguir[0]}">${seguir[1]}</a></p>`}`);
}

/** O que as duas páginas da chave partilham. O pedido segue num formulário: a página não precisa de ligações próprias. */
const GUIAO = `
const f=document.getElementById("chave"),b=document.getElementById("usar"),e=document.getElementById("erro");
const de=t=>Uint8Array.from(atob(t.replace(/-/g,"+").replace(/_/g,"/")),c=>c.charCodeAt(0));
const para=o=>btoa(String.fromCharCode(...new Uint8Array(o))).replace(/\\+/g,"-").replace(/\\//g,"_").replace(/=+$/,"");
const por=(n,v)=>{f.elements[n].value=v};
let ocupada=false,velha=false;
if(!window.PublicKeyCredential){b.disabled=true;e.textContent="Este navegador não sabe usar chaves. Use o Chrome ou o Edge, actualizados.";e.hidden=false}
f.addEventListener("submit",async ev=>{ev.preventDefault();if(ocupada)return;ocupada=true;e.hidden=true;
try{const c=await PEDIR();por("credencial",para(c.rawId));por("cliente",para(c.response.clientDataJSON));f.submit()}
catch{if(velha)return location.reload();ocupada=false;e.textContent="A chave não respondeu, ou o pedido foi cancelado. Tente outra vez.";e.hidden=false}});`;
const ENTRAR = `${GUIAO.replace("PEDIR()", "navigator.credentials.get({publicKey:{challenge:de(f.dataset.desafio),rpId:f.dataset.nome,userVerification:\"required\",timeout:60000}})")
  .replace("f.submit()", "por(\"autenticador\",para(c.response.authenticatorData));por(\"assinatura\",para(c.response.signature));f.submit()")}
setTimeout(()=>{velha=true;if(!ocupada)location.reload()},60000);`;
const INSCREVER = GUIAO.replace("PEDIR()", `navigator.credentials.create({publicKey:{challenge:de(f.dataset.desafio),rp:{id:f.dataset.nome,name:"KAMBÁ Gestão"},
hints:["security-key","client-device"],user:{id:new TextEncoder().encode("kamba:"+f.elements.pessoa.value),name:f.elements.pessoa.value,displayName:f.elements.pessoa.value},
pubKeyCredParams:[{type:"public-key",alg:-7},{type:"public-key",alg:-257}],attestation:"none",timeout:60000,
authenticatorSelection:{residentKey:"required",userVerification:"required"}}})`)
  .replace("f.submit()", "por(\"autenticador\",para(c.response.getAuthenticatorData()));por(\"algoritmo\",c.response.getPublicKeyAlgorithm());por(\"publica\",para(c.response.getPublicKey()));f.submit()");

const campos = (...nomes: readonly string[]): Seguro => html`${nomes.map((n) => html`<input type="hidden" name="${n}">`)}`;
const guiao = (nonce: string, texto: string): Seguro => html`<script nonce="${nonce}">${new Seguro(texto)}</script>`;

export function paginaDeEntrada(nonce: string, desafio: string, nome: string): string {
  return folha(nonce, "Entrar", "", html`<div><h1>Entrar</h1><p>Carregue no botão e use a sua chave. O computador pede o PIN, a impressão digital ou a chave física.</p></div>
<form id="chave" class="ficha" method="post" action="/entrar" data-desafio="${desafio}" data-nome="${nome}">${campos("credencial", "cliente", "autenticador", "assinatura")}
<button id="usar">Entrar com a chave</button><p id="erro" class="urgente" role="alert" hidden></p></form>
<p class="leve">Não há palavra-passe nem recuperação por email. Se perdeu a chave, fale com quem administra o servidor.</p>
<p class="leve"><a href="/inscrever">Preparar uma chave nova</a></p>${guiao(nonce, ENTRAR)}`);
}

export function paginaDeInscricao(nonce: string, desafio: string, nome: string, perfis: readonly string[]): string {
  return folha(nonce, "Preparar uma chave", "", html`<div><h1>Preparar uma chave</h1><p>Faça isto ao lado de quem administra o servidor. No fim aparece uma linha, e só essa pessoa a pode pôr na lista. Até lá, a chave não abre nada.</p></div>
<form id="chave" class="ficha" method="post" action="/inscrever" data-desafio="${desafio}" data-nome="${nome}">
<label>O seu código, igual ao da consola<input name="pessoa" required pattern="[a-z][a-z0-9\\-]{1,31}" autocomplete="off"></label>
<label>Perfil<select name="perfil">${perfis.map((p) => html`<option>${p}</option>`)}</select></label>
${campos("credencial", "cliente", "autenticador", "algoritmo", "publica")}
<button id="usar">Criar a chave</button><p id="erro" class="urgente" role="alert" hidden></p></form>${guiao(nonce, INSCREVER)}`);
}

export function paginaDaLinha(nonce: string, linha: string): string {
  return folha(nonce, "A chave está pronta", "", html`<div><h1>A chave está pronta</h1><p>Esta chave não se copia para outro aparelho. Quem administra o servidor acrescenta esta linha à lista de pessoas:</p></div>
<p><code>${linha}</code></p><p class="leve">A linha não é secreta, mas confirme-a ao lado da pessoa: quem entrar com esta chave conta como ela.</p>`);
}
