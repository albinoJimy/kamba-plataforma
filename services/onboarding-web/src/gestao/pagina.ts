/**
 * O HTML da página dos gestores (KAM-651). Tudo o que vem da base passa pelo `html`, que o escapa: o nome de uma loja ou de
 * um produto é escrito por quem a KAMBÁ está a avaliar.
 *
 * Nada de fora, e só as páginas que falam com a chave têm um guião: a CSP é a mais fechada que cada página aguenta.
 */

import { type Desfecho, type Pedido, documentoDe, provaDe, regraDe } from "./decisoes.ts";
import { type Caso, type Facto, type Lista, type Resposta, DOCUMENTOS, NOME_DA_LISTA, PROVAS, dia, dinheiro, idade } from "./textos.ts";

export class Seguro {
  readonly texto: string;
  constructor(texto: string) {
    this.texto = texto;
  }
}
export type Parte = string | number | Seguro | readonly Parte[];

const TROCAS: Readonly<Record<string, string>> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
const emHtml = (p: Parte): string =>
  p instanceof Seguro ? p.texto
  : Array.isArray(p) ? p.map(emHtml).join("")
  : String(p).replace(/[&<>"']/g, (c) => TROCAS[c] as string);

/** Escapa tudo o que se interpola, menos o que já saiu daqui. */
export function html(partes: TemplateStringsArray, ...valores: readonly Parte[]): Seguro {
  return new Seguro(partes.reduce((saida, p, i) => saida + emHtml(valores[i - 1] as Parte) + p));
}

/** `com_pedidos` é o da página dos documentos, a única que vai buscar alguma coisa, e só a esta mesma página. */
export type Guiao = boolean | "com_pedidos";
export const cabecalhos = (nonce: string, guiao: Guiao = false): Record<string, string> => ({
  "Content-Security-Policy": `default-src 'none'; style-src 'nonce-${nonce}';${guiao === false ? "" : ` script-src 'nonce-${nonce}';`}${guiao === "com_pedidos" ? " connect-src 'self';" : ""} form-action 'self'; frame-ancestors 'none'; base-uri 'none'`,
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
.ficha{display:grid;gap:14px;justify-items:start}.ficha .frase{width:100%}.ficha label.marca{display:flex;gap:10px;align-items:start}.marca input{margin:5px 0 0}
.resposta a{font-weight:700;justify-self:start;padding:6px 0}.mudou{border-left:4px solid #a3210f;padding-left:12px}label{display:grid;gap:4px}[hidden]{display:none}
canvas{display:block;max-width:100%;height:auto;border:1px solid #c9cfdc;margin-top:8px}@media print{canvas{display:none}}
code{background:#eef1f7;border-radius:4px;padding:2px 6px;overflow-wrap:anywhere}`;

/** O esqueleto de todas as páginas. O `corpo` já vem escapado. */
export function folha(nonce: string, titulo: string, pessoa: string, corpo: Seguro): string {
  return html`<!doctype html>
<html lang="pt-AO"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>${titulo}</title><style nonce="${nonce}">${new Seguro(ESTILO)}</style></head><body>
<header class="topo"><a href="/">KAMBÁ · Gestão</a>${pessoa === "" ? "" : html`<div><span>${pessoa}</span><form method="post" action="/sair"><button>Sair</button></form></div>`}</header>
<main>${corpo}</main></body></html>`.texto;
}

const plural = (n: number): string => (n === 1 ? "1 caso à espera" : `${n} casos à espera`);

const quando = (c: Caso): string => (c.segundos < 0 ? "" : ` · ${idade(c.segundos)}`);

export function paginaDaLista(nonce: string, pessoa: string, grupos: readonly (readonly [Lista, readonly Caso[]])[], agora: Date): string {
  const por = grupos.flatMap(([, casos]) => casos).filter((c) => c.nota === "").length;
  const comCasos = grupos.filter(([, casos]) => casos.length > 0);
  return folha(nonce, plural(por), pessoa, html`
<div><h1>${por === 0 ? "Nada à espera" : plural(por)}</h1><p class="leve">Visto a ${dia(agora.toISOString())}. Volte a abrir a página para ver o que mudou.</p></div>
${comCasos.map(([lista, casos]) => html`<section><h2>${NOME_DA_LISTA[lista]}</h2><ul class="casos">${casos.map((c) => html`
<li><a${new Seguro(c.urgente ? ' class="urgente-b"' : "")} href="/caso/${lista}/${encodeURIComponent(c.id)}">${c.urgente ? html`<span class="urgente">Ver primeiro</span>` : ""}
<strong>${c.titulo}</strong><span class="leve">${c.loja || "sem nome"}${quando(c)}${c.nota === "" ? "" : ` · ${c.nota}`}</span></a></li>`)}</ul></section>`)}
${grupos.some(([lista]) => lista === "mensalidades") ? html`<section><h2>As lojas e as contas</h2><p><a href="/mensalidades">O que cada loja paga</a></p><p><a href="/custos">Quanto custa cada loja</a></p>
<p class="leve">Convidar um comerciante faz-se na consola do servidor: <code>convidar</code>.</p></section>` : ""}`);
}

export const factosDe = (factos: readonly Facto[]): Seguro => html`<dl>${factos.map(([nome, valor]) => html`<div><dt>${nome}</dt><dd>${valor || "não se sabe"}</dd></div>`)}</dl>`;
const caminhoDe = (c: Caso, r: Resposta): string => `/decidir/${c.lista}/${encodeURIComponent(c.id)}/${r.comando}`;

function osDocumentos(c: Caso, abre: boolean): Parte {
  if (c.documentos.length === 0) return "";
  return html`<section><h2>Os documentos</h2>${abre ? html`<p>Abrem-se com a sua chave, uma vez, e fica escrito que os viu.</p>
<p><a href="/ver/${c.lista}/${encodeURIComponent(c.id)}">Ver os documentos</a></p>` : html`<p class="leve">Abrem-se na consola do servidor, um a um, depois de lá correr <code>${c.lista}</code>:</p>
${c.documentos.map((d) => html`<p>${d.nome}: <code>abrir ${d.id}</code></p>`)}`}</section>`;
}

/** `decide` diz se a página consegue entregar uma resposta, e `abre` se consegue mostrar documentos. Sem isso, diz-se o comando da consola. */
export function paginaDoCaso(nonce: string, pessoa: string, c: Caso, decide: boolean, abre = false): string {
  const aqui = (r: Resposta): boolean => decide && regraDe(r.comando) !== undefined;
  const consola = c.respostas.some((r) => !aqui(r));
  return folha(nonce, c.titulo, pessoa, html`
<div>${c.urgente ? html`<p class="urgente">Ver primeiro</p>` : ""}<h1>${c.titulo}</h1><p class="leve">${c.loja || "sem nome"}${quando(c)}</p></div>
<section><h2>O que aconteceu</h2><p>${c.que}</p></section>
${c.factos.length === 0 ? "" : html`<section>${factosDe(c.factos)}</section>`}
${c.espera === "" ? "" : html`<section class="espera"><h2>Se ninguém decidir</h2><p>${c.espera}</p></section>`}
${c.antes.length === 0 ? "" : html`<section><h2>Antes de decidir</h2><ol>${c.antes.map((p) => html`<li>${p}</li>`)}</ol></section>`}
${osDocumentos(c, abre)}
<section><h2>${c.respostas.length === 0 ? "O que fazer" : "O que se pode decidir"}</h2>${c.respostas.length === 0 ? html`<p>${c.semResposta ?? ""}</p>` : html`
${c.respostas.map((r) => html`<div class="resposta"><strong>${r.nome}</strong><span>${r.efeito}</span><span class="leve">${r.quem}</span>${aqui(r) ? html`<a href="${caminhoDe(c, r)}">Responder assim</a>` : html`<span class="leve">Na consola: <code>${r.comando} ${r.daLoja ? c.lojaId : c.id}</code></span>`}</div>`)}
${consola ? html`<p class="leve">O que diz «Na consola» responde-se na consola do servidor, e só depois de lá correr <code>${c.lista}</code>.</p>` : ""}`}</section>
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

const cabeca = (c: Caso, r: Resposta): Seguro =>
  html`<div><p class="leve">${c.loja || "sem nome"} · ${r.comando === "libertar" ? "Pagamento retido" : r.comando === "aprovar-mes" ? "Mensalidade por pagar" : c.titulo}</p><h1>${r.nome}</h1><p>${r.efeito}</p><p class="leve">${r.quem}</p></div>`;
const voltarAoCaso = (c: Caso): Seguro => html`<p><a href="/caso/${c.lista}/${encodeURIComponent(c.id)}">Voltar ao caso, sem responder</a></p>`;

const escolha = (pede: string, campo: string, opcoes: Readonly<Record<string, string>>, antes: string): Seguro =>
  html`<label>${pede}<select name="${campo}" required><option value="">Escolha</option>
${Object.entries(opcoes).map(([o, nome]) => html`<option value="${o}"${o === antes ? " selected" : ""}>${nome}</option>`)}</select></label>`;

/** O que só uma resposta pede. Ao libertar não se mostra o valor do pedido: quem o lê tende a repeti-lo. */
function pergunta(r: Resposta, antes: { readonly valor: string; readonly prova: string; readonly documento: string }): Parte {
  if (r.comando === "pedir-documento") return escolha("O documento que se pede ao dono", "documento", DOCUMENTOS, antes.documento);
  if (r.comando === "aprovar-mes") {
    return html`<label>O valor que entrou na conta da KAMBÁ, em kwanzas<input name="valor" value="${antes.valor}" required maxlength="24" inputmode="decimal" autocomplete="off"></label>
<p class="leve">Copie-o do extracto do banco. Exemplo: 1 500,50</p>`;
  }
  if (r.comando === "libertar") {
    return html`<label>O valor que viu entrar, em kwanzas<input name="valor" value="${antes.valor}" required maxlength="24" inputmode="decimal" autocomplete="off"></label>
<p class="leve">Copie-o do extracto do banco, ou do que a loja lhe provou se foi em dinheiro. Se o cliente pagou em partes, só a entrada que falta confirmar, e não a soma. Exemplo: 1 500,50</p>`;
  }
  return r.comando !== "retomar" ? "" : escolha("Como provou de quem é o número", "prova", PROVAS, antes.prova);
}

/** O que a pessoa leu vai no formulário, para se lhe mostrar o que mudou se o caso mudar enquanto escreve. */
export function paginaDoMotivo(nonce: string, pessoa: string, c: Caso, r: Resposta, antes: { readonly motivo: string; readonly valor: string; readonly prova: string; readonly documento: string; readonly erro: string }): string {
  const maximo = regraDe(r.comando)?.maximo ?? 0;
  const verifica = regraDe(r.comando)?.semVerificar !== true;
  return folha(nonce, r.nome, pessoa, html`${cabeca(c, r)}
${antes.erro === "" ? "" : html`<p class="urgente" role="alert">${antes.erro}</p>`}
${c.factos.length === 0 ? "" : html`<section><h2>O caso agora</h2>${factosDe(c.factos)}</section>`}
${verifica && c.antes.length > 0 ? html`<section><h2>Antes de decidir</h2><ol>${c.antes.map((p) => html`<li>${p}</li>`)}</ol></section>` : ""}
<form class="ficha" method="post" action="${caminhoDe(c, r)}">
<input type="hidden" name="vista" value="${c.vista}"><input type="hidden" name="lido" value="${JSON.stringify(c.factos)}">
${pergunta(r, antes)}
<label class="frase">O que viu, e porque decide assim<input class="frase" name="motivo" value="${antes.motivo}" required minlength="5" maxlength="${maximo}" autocomplete="off"></label>
<p class="leve">Até ${maximo} letras, e fica guardado. Sem números de telefone nem IBAN.</p>
${verifica ? html`<label class="marca"><input type="checkbox" name="verificado" value="sim" required>Fiz as verificações que estão aqui em cima.</label>` : ""}
<button>Continuar</button></form><p class="leve">Ainda não decide nada. A seguir confirma com a sua chave.</p>${voltarAoCaso(c)}`);
}

/** Duas colunas de factos, e o que mudou à vista. Não se segue daqui para a chave: volta-se a ler. */
export function paginaDoQueMudou(nonce: string, pessoa: string, c: Caso, r: Resposta, lidos: readonly Facto[]): string {
  const igual = (a: readonly Facto[], [nome, valor]: Facto): boolean => a.some(([n, v]) => n === nome && v === valor);
  const sairam = lidos.filter((f) => !igual(c.factos, f)), entraram = c.factos.filter((f) => !igual(lidos, f));
  return folha(nonce, "O caso mudou", pessoa, html`<div><h1>O caso mudou enquanto escrevia</h1><p>Nada ficou decidido. Leia o que mudou antes de responder.</p></div>
${sairam.length === 0 ? "" : html`<section class="mudou"><h2>O que leu, e já não é assim</h2>${factosDe(sairam)}</section>`}
${entraram.length === 0 ? "" : html`<section class="mudou"><h2>O que diz agora</h2>${factosDe(entraram)}</section>`}
${sairam.length + entraram.length === 0 ? html`<p>Mudou um pormenor que esta página não mostra. Abra o caso outra vez.</p>` : ""}
<p><a href="${caminhoDe(c, r)}">Responder outra vez: ${r.nome}</a></p>${voltarAoCaso(c)}`);
}

const ASSINAR = ENTRAR.slice(0, ENTRAR.lastIndexOf("\nsetTimeout("));

/** O que se assina, todo à vista. A chave assina o resumo do `texto`, e o porteiro faz só o que ele diz. */
export function paginaDaAssinatura(nonce: string, c: Caso, r: Resposta, p: Pedido, texto: string, desafio: string, nome: string): string {
  return folha(nonce, "Confirme antes de assinar", p.pessoa, html`<div><h1>Confirme antes de assinar</h1><p>É isto que a sua chave vai assinar, em seu nome.</p></div>
<section>${factosDe([[p.resposta === "ver-documentos" ? "O que pede" : "Decisão", r.nome], ["Loja", c.loja || "sem nome"], ["Caso", c.titulo],
    ...(p.valor_minor === null ? [] : [[p.lista === "mensalidades" ? "Valor do mês" : "Valor do pedido", dinheiro(p.valor_minor, p.moeda)] as Facto]),
    ...(p.valor_visto_minor === null ? [] : [["Valor que viu entrar", dinheiro(p.valor_visto_minor, p.moeda)] as Facto]),
    ...(p.prova === null ? [] : [["Como provou o número", PROVAS[provaDe(p.prova) ?? "presencial"]] as Facto]),
    ...(p.documento === null ? [] : [["Documento que se pede", DOCUMENTOS[documentoDe(p.documento) ?? "bi"]] as Facto]),
    ...(p.resposta === "ver-documentos" ? [] : [["O que escreveu", p.motivo] as Facto]), ...(p.verificado ? [["Verificações", "disse que as fez"] as Facto] : [])])}</section>
<section class="espera"><h2>O que acontece</h2><p>${r.efeito}</p><p>${r.quem}</p></section>
<form id="chave" class="ficha" method="post" action="/assinar" data-desafio="${desafio}" data-nome="${nome}">
<input type="hidden" name="pedido" value="${texto}">${campos("credencial", "cliente", "autenticador", "assinatura")}
<button id="usar">Assinar com a chave</button><p id="erro" class="urgente" role="alert" hidden></p></form>
<p class="leve">Tem cinco minutos. Referência do caso: <code>${c.id}</code></p>${voltarAoCaso(c)}${guiao(nonce, ASSINAR)}`);
}

/** Um documento de cada vez, porque o conversor é um só. Cada um apaga-se ao sair da página, e dez minutos depois de se abrir (*proposta*).
 * Tira-se o «Guardar imagem» do botão direito: não impede quem queira, e o `docs/gestao.md` §6 di-lo. */
const MOSTRAR = `
const todos=[...document.querySelectorAll("[data-chave]")],apagar=(s,t)=>{s.querySelector("div").replaceChildren();s.querySelector("[role=status]").textContent=t};
(async()=>{for(const s of todos){const aviso=s.querySelector("[role=status]");aviso.textContent="A abrir...";
try{const r=await fetch("/documento",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({chave:s.dataset.chave})});
if(!r.ok)throw new Error();const b=await r.arrayBuffer(),n=new DataView(b).getUint32(0);let em=4+n;
for(const p of JSON.parse(new TextDecoder().decode(new Uint8Array(b,4,n))).paginas){const cinza=new Uint8Array(b,em,p.largura*p.altura);em+=cinza.length;
const t=document.createElement("canvas");t.width=p.largura;t.height=p.altura;const x=t.getContext("2d"),i=x.createImageData(p.largura,p.altura);
for(let k=0;k<cinza.length;k+=1){i.data[4*k]=i.data[4*k+1]=i.data[4*k+2]=cinza[k];i.data[4*k+3]=255}x.putImageData(i,0,0);s.querySelector("div").append(t)}
aviso.textContent="";setTimeout(()=>apagar(s,"Fechámos este documento. Se ainda precisar, peça-os outra vez aqui em baixo."),600000)}catch{aviso.textContent="Não abriu. Use «Ver os documentos outra vez», aqui em baixo."}}})();
addEventListener("contextmenu",e=>{if(e.target.tagName==="CANVAS")e.preventDefault()});
addEventListener("pagehide",()=>todos.forEach(s=>apagar(s,"")));`;

/** Os documentos de um registo, e as respostas ao lado. As respostas abrem noutra janela: nesta, sair apaga o que se abriu. */
export function paginaDosDocumentos(nonce: string, pessoa: string, c: Caso, chaveDe: (documento: string) => string): string {
  return folha(nonce, "Os documentos", pessoa, html`<div><p class="leve">${c.loja || "sem nome"} · ${c.titulo}</p><h1>Os documentos</h1>
<p>Já ficou escrito que os viu. Não os guarde nem fotografe o ecrã. Feche esta janela quando acabar.</p></div>
<section>${factosDe(c.factos)}</section>
${c.documentos.map((d) => html`<section data-chave="${chaveDe(d.id)}"><h2>${d.nome}</h2><p class="leve">${d.quando}</p><p role="status">À espera.</p><div></div></section>`)}
<section><h2>O que se pode decidir</h2>${c.respostas.map((r) => html`<div class="resposta"><strong>${r.nome}</strong><span>${r.efeito}</span><span class="leve">${r.quem}</span>
<a href="${caminhoDe(c, r)}?vista=${c.vista}" target="_blank" rel="noopener">Responder assim, noutra janela</a></div>`)}</section>
<p><a href="/ver/${c.lista}/${encodeURIComponent(c.id)}">Ver os documentos outra vez</a></p><p><a href="/">Voltar à lista</a></p>${guiao(nonce, MOSTRAR)}`);
}

const COMO: Record<Desfecho["como"], string> = { feito: "Feito", a_aplicar: "Decidido, e ainda por aplicar", nada: "Nada mudou", falta_outra: "A sua aprovação ficou", repetida: "Esta resposta já tinha sido entregue" };
export function paginaDoDesfecho(nonce: string, pessoa: string, d: Desfecho, p: Pedido): string {
  return folha(nonce, COMO[d.como], pessoa, html`<div><h1>${COMO[d.como]}</h1><p>${d.texto}</p></div>
${d.como === "nada" || d.como === "repetida" ? html`<p><a href="/caso/${p.lista}/${p.caso}">Ver o caso outra vez</a></p>` : ""}
<p><a href="/">Voltar à lista</a></p>`);
}
