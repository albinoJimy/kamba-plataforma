/**
 * A página em que o dono lê e aceita os contratos (KAM-444).
 *
 * O guião é literal, e tudo o que o servidor responde, o texto dos contratos incluído, escreve-se com `textContent`.
 * **Os textos daqui não são jurídicos**: dizem o que fazer. O que se aceita é o texto publicado, inteiro.
 */

import type { Tipo } from "@kamba/core-ts/contratos";

import { exigirComunicacaoLimpa } from "../comunicacao.ts";
import { pagina } from "../documentos/pagina.ts";
import type { EstadoDoContrato, MotivoDoContrato, RespostaDoCodigo } from "./servico.ts";

const NOMES: Readonly<Record<Tipo, string>> = {
  tos: "Termos do serviço",
  dpa: "Acordo de tratamento de dados",
  privacidade: "Aviso de privacidade",
  subprocessadores: "Lista das empresas que tratam dados por nós",
};

const ESTADOS: Readonly<Record<EstadoDoContrato, string>> = {
  sem_texto: "Este texto ainda não está publicado.",
  por_aceitar: "Falta ler e aceitar.",
  versao_nova: "Há uma versão nova. Falta ler e aceitar.",
  aceite: "Aceite.",
};

const NUMERO_MUDOU = "O dono desta loja mudou de número depois do registo, e o código ia para o número antigo. Para aceitar, fale com o seu contacto da KAMBÁ.";

const RECUSAS: Readonly<Record<MotivoDoContrato, string>> = {
  sem_declaracao: "Falta confirmar que pode aceitar em nome do negócio.",
  sem_versao_vigente: "Falta publicar um dos textos. Por agora não pode aceitar: volte mais tarde.",
  documento_por_abrir: "Um dos textos mudou, ou ainda não o abriu. Leia-o e aceite outra vez.",
  texto_mudou: "Um dos textos mudou agora mesmo, e o código já não serve. Leia-o, peça outro código e aceite outra vez.",
  numero_mudou: NUMERO_MUDOU,
  otp: "O código não está certo ou já passou do prazo. Confirme-o, ou peça outro.",
  fechado: "Este pedido já não segue, e por isso não há nada a aceitar.",
};

const CODIGOS: Readonly<Record<Exclude<RespostaDoCodigo, "orcamento" | null> | "indisponivel", string>> = {
  intervalo: "Acabámos de enviar um código. Espere um minuto antes de pedir outro.",
  frequencia: "Já enviámos vários códigos nesta última hora. Tente outra vez mais tarde.",
  numero_mudou: NUMERO_MUDOU,
  nada_a_aceitar: "Não há nada por aceitar agora.",
  indisponivel: "Agora não conseguimos enviar códigos. Tente mais tarde, ou fale com o seu contacto da KAMBÁ.",
};

const GUIAO = `
const NOMES = ${JSON.stringify(NOMES)};
const ESTADOS = ${JSON.stringify(ESTADOS)};
const RECUSAS = ${JSON.stringify(RECUSAS)};
const CODIGOS = ${JSON.stringify(CODIGOS)};
const SEM_RESPOSTA = "Não conseguimos falar com a KAMBÁ. Confirme a sua ligação à Internet e tente outra vez.";
const SEM_SESSAO = "A sua sessão acabou. Confirme outra vez o telefone para ver os contratos.";
const etapa = document.getElementById("etapa");
const ensaio = document.getElementById("ensaio");
const lista = document.getElementById("contratos");
const f = document.getElementById("aceitar");
const aviso = document.getElementById("estado");
const pedir = document.getElementById("pedir-codigo");
const poderes = document.getElementById("poderes");
let porAceitar = [];

const elemento = (tipo, texto, classe) => {
  const n = document.createElement(tipo);
  if (texto !== undefined) n.textContent = texto;
  if (classe !== undefined) n.className = classe;
  return n;
};
const quando = (iso) => new Date(iso).toLocaleString("pt-PT", { timeZone: "Africa/Luanda", dateStyle: "short", timeStyle: "short" });
const ligacao = (texto, destino) => { const a = elemento("a", texto); a.href = destino; return a; };

function semSessao() {
  etapa.textContent = SEM_SESSAO;
  lista.replaceChildren();
  f.hidden = ensaio.hidden = true;
  document.getElementById("voltar").hidden = false;
  document.getElementById("prova").hidden = true;
}

function conferir() {
  const marcados = porAceitar.every((t) => document.getElementById("li-" + t)?.checked === true);
  for (const n of f.querySelectorAll("button, input")) n.disabled = !marcados;
}

async function ler(tipo, seccao, botao) {
  botao.disabled = true;
  try {
    const r = await fetch("/api/contratos/texto/" + tipo, { cache: "no-store" });
    if (r.status === 403) { semSessao(); return; }
    if (!r.ok) throw new Error();
    const t = await r.json();
    seccao.querySelector("div")?.remove();
    const d = elemento("div");
    if (t.mudou !== null) {
      d.append(elemento("h3", "O que mudou desde a versão " + t.mudou.desde + ", que aceitou"));
      const u = elemento("ul");
      for (const l of t.mudou.linhas) u.append(elemento("li", (l.o === "nova" ? "Entrou: " : "Saiu: ") + l.texto, l.o));
      if (t.mudou.linhas.length === 0) u.append(elemento("li", "Nenhuma linha do texto mudou."));
      d.append(u, elemento("h3", "O texto inteiro"));
    }
    d.append(elemento("pre", t.texto));
    if (porAceitar.includes(tipo)) {
      const l = elemento("label", undefined, "acto");
      const i = elemento("input");
      i.type = "checkbox";
      i.id = "li-" + tipo;
      i.value = t.recibo;
      i.addEventListener("change", conferir);
      l.append(i, " Li e aceito: " + NOMES[tipo] + ", versão " + t.versao);
      d.append(l);
    }
    seccao.append(d);
    botao.hidden = true;
    conferir();
  } catch { aviso.textContent = SEM_RESPOSTA; }
  botao.disabled = false;
}

function mostrar(e) {
  porAceitar = e.fechado ? [] : e.contratos.filter((c) => c.estado === "por_aceitar" || c.estado === "versao_nova").map((c) => c.tipo);
  const falta = e.contratos.some((c) => c.estado === "sem_texto");
  etapa.textContent = e.fechado ? RECUSAS.fechado : falta ? RECUSAS.sem_versao_vigente
    : porAceitar.length === 0 ? "Aceitou todos os contratos em vigor. Não tem de fazer mais nada aqui."
    : "Abra e leia cada texto, e marque o que aceita. No fim confirma com um código que enviamos por SMS.";
  ensaio.hidden = !e.contratos.some((c) => c.ensaio);
  f.hidden = falta || porAceitar.length === 0;
  document.getElementById("prova").hidden = !e.contratos.some((c) => c.aceites.length > 0);
  lista.replaceChildren(...Object.keys(NOMES).map((tipo) => {
    const c = e.contratos.find((x) => x.tipo === tipo);
    const s = elemento("section");
    s.append(elemento("h2", NOMES[tipo]), elemento("p", ESTADOS[c.estado] + (c.versao === null ? "" : " Versão " + c.versao + ".")));
    for (const a of c.aceites) {
      const p = elemento("p", "Aceitou a versão " + a.versao + " em " + quando(a.em) + ". ");
      p.append(ligacao("Descarregar", "/api/contratos/aceites/" + a.documento));
      s.append(p);
    }
    if (c.estado !== "sem_texto") {
      const b = elemento("button", "Ler o texto");
      b.type = "button";
      b.setAttribute("aria-label", "Ler: " + NOMES[tipo]);
      b.addEventListener("click", () => void ler(tipo, s, b));
      s.append(b);
    }
    return s;
  }));
  conferir();
}

async function actualizar() {
  try {
    const r = await fetch("/api/contratos", { cache: "no-store" });
    if (r.status === 403) { semSessao(); return; }
    if (r.ok) { mostrar(await r.json()); return; }
  } catch {}
  etapa.textContent = SEM_RESPOSTA;
}

const mandar = (caminho, corpo) =>
  fetch(caminho, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(corpo) });

pedir.addEventListener("click", async () => {
  pedir.disabled = true;
  aviso.textContent = "A enviar o código...";
  try {
    const r = await mandar("/api/contratos/codigo", {});
    if (r.status === 403) { semSessao(); aviso.textContent = ""; return; }
    if (!r.ok) throw new Error();
    const j = await r.json();
    aviso.textContent = j.enviado
      ? "Enviámos um código por SMS ao telefone do seu registo. Vale cinco minutos."
      : CODIGOS[j.motivo] || CODIGOS.indisponivel;
  } catch { aviso.textContent = SEM_RESPOSTA; }
  conferir();
});

f.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const botao = document.getElementById("confirmar");
  botao.disabled = true;
  aviso.textContent = "A guardar...";
  // Só vai o recibo do que está marcado.
  const recibos = {};
  for (const t of porAceitar) {
    const caixa = document.getElementById("li-" + t);
    if (caixa?.checked === true) recibos[t] = caixa.value;
  }
  try {
    const r = await mandar("/api/contratos/aceite", { codigo: document.getElementById("codigo").value.trim(), poderes: poderes.checked, recibos });
    if (r.status === 403) { semSessao(); aviso.textContent = ""; return; }
    if (!r.ok) throw new Error();
    const j = await r.json();
    aviso.textContent = j.aceite ? "Ficou guardado. Pode descarregar o que aceitou." : RECUSAS[j.motivo] || SEM_RESPOSTA;
    // Um código errado não apaga o que já leu e marcou.
    if (j.aceite || !["otp", "sem_declaracao"].includes(j.motivo)) { f.reset(); await actualizar(); }
  } catch { aviso.textContent = SEM_RESPOSTA; await actualizar(); }
  conferir();
});

void actualizar();
`.trim();

/** O `nonce` é hexadecimal, cunhado pela rota. */
export function paginaDosContratos(nonce: string): string {
  const html = pagina(
    "KAMBÁ — os contratos da sua loja",
    nonce,
    `<h1>Os contratos da sua loja</h1>
<p id="etapa" role="status">A carregar...</p>
<p id="voltar" hidden><a href="/entrar/voltar">Confirmar o telefone</a></p>
<p id="ensaio" class="aviso" hidden>Texto de ensaio. Ainda não é o contrato verdadeiro, e aceitá-lo não obriga a nada.</p>
<div id="contratos"></div>
<p id="prova" hidden><a href="/api/contratos/prova">Descarregar o registo do que aceitou</a></p>
<form id="aceitar" hidden autocomplete="off">
<h2>Confirmar</h2>
<label class="acto"><input id="poderes" type="checkbox" required> Posso aceitar estes contratos em nome do negócio.</label>
<button id="pedir-codigo" type="button">Enviar-me o código por SMS</button>
<label for="codigo">Código recebido por SMS</label>
<input id="codigo" name="codigo" required inputmode="numeric" maxlength="8" autocomplete="one-time-code">
<button id="confirmar" type="submit">Aceitar os contratos</button>
</form>
<p id="estado" role="status"></p>
<p><a href="/entrar/documentos">Voltar ao seu pedido</a></p>
<p>O serviço da KAMBÁ implica NIF e registo de vendas.</p>`,
    GUIAO,
  );
  exigirComunicacaoLimpa(html);
  return html;
}
