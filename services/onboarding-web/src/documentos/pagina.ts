/**
 * As páginas dos documentos de uma loja nova (KAM-531).
 *
 * Os guiões são literais: nada que venha de um pedido entra neles, e o que o servidor responde escreve-se
 * com `textContent`. A página do dono só promete o que o processo faz; o passo dos contratos é o da página
 * `../contratos/pagina.ts` (KAM-444), quando está montada.
 */

import { LIMIARES_POR_OMISSAO, type TipoDeDocumento } from "@kamba/core-ts/kyc";
import type { MotivoPublico } from "@kamba/core-ts/revisao";

import { NOME_DO_HONEYPOT } from "@kamba/core-ts/inscricao";

import { exigirComunicacaoLimpa } from "../comunicacao.ts";
import type { EstadoDoDocumento, EtapaDoRegisto } from "../lote/documentos/estado.ts";
import type { RecusaDoFicheiro } from "../lote/documentos/servico.ts";
import { GUIAO_DA_PROVA } from "../pagina.ts";
import { PROCURAR_O_SMS, VALIDADE_DO_CODIGO } from "../procurar_o_sms.ts";

const NOMES: Readonly<Record<TipoDeDocumento, string>> = {
  nif: "Cartão do NIF",
  alvara: "Alvará ou licença comercial",
  bi: "Bilhete de Identidade do dono",
  banco: "Prova da conta bancária do negócio",
};

const ESTADOS: Readonly<Record<EstadoDoDocumento, string>> = {
  em_falta: "Falta enviar.",
  repetir: "Não conseguimos ler o que enviou. Envie outra vez, com boa luz e a folha inteira.",
  pedido: "Pedimos-lhe este documento outra vez.",
  recebido: "Recebido.",
};

/** O que acontece a um documento que não se lê, dito antes de acontecer (KAM-690). Com zero pedidos, quem o vê é uma pessoa. */
const TENTATIVAS = {
  restam: "Se à terceira ainda não o conseguirmos ler, uma pessoa da KAMBÁ vê-o por si.",
  nenhuma: "Não conseguimos ler o que enviou. Uma pessoa da KAMBÁ vai vê-lo.",
  melhor: "Se tiver uma fotografia melhor, ainda a pode enviar.",
};

const ETAPAS: Readonly<Record<EtapaDoRegisto, string>> = {
  documentos: "Envie os documentos abaixo, um de cada vez. Pode fotografar com o telemóvel ou escolher um PDF.",
  avaliacao: "Recebemos os quatro documentos. Estamos a conferi-los.",
  // A previsão é o prazo de docs/revisao.md, proposta (KAM-690).
  pessoa: "Uma pessoa da KAMBÁ vai ver o seu pedido. Não precisa de fazer mais nada. Contamos responder num dia útil, por SMS, e pode voltar a esta página. Se passar esse tempo, fale com o seu contacto da KAMBÁ.",
  contratos: "Os seus documentos estão certos. Falta ler e aceitar os contratos.",
  recusado: "O seu pedido não foi aprovado.",
  ligar: "A sua loja está criada. Falta ligar o número do WhatsApp.",
  vaga: "A sua loja está criada, e espera vez para ligar o número do WhatsApp: só podemos ligar algumas por semana. Volte a esta página para ver se já chegou a sua vez.",
  cartao: "O número da sua loja está ligado. Falta juntar um cartão à conta da loja na Meta. Depois, falta ter produtos à venda e fazer uma mensagem de teste.",
  preparar: "O número da sua loja está ligado. Falta ter produtos à venda e fazer uma mensagem de teste.",
  aberta: "A sua loja está aberta.",
  suspensa: "A sua loja está parada, e os clientes não conseguem comprar. Para saber porquê, fale com o seu contacto da KAMBÁ.",
  cancelado: "O seu pedido foi cancelado, e a loja não abriu. Para saber porquê ou recomeçar, fale com o seu contacto da KAMBÁ.",
  parado: "Este pedido parou, e já não segue. Para recomeçar, fale com o seu contacto da KAMBÁ.",
  recurso: "Recebemos o seu recurso. Outra pessoa da KAMBÁ vai ver o seu pedido. Não precisa de fazer mais nada. Contamos responder num dia útil, por SMS. Se passar esse tempo, fale com o seu contacto da KAMBÁ.",
  aprovado: "O seu pedido foi aprovado. Estamos a criar a sua loja, e não tem de fazer nada. Avisamos por SMS quando puder ligar o número do WhatsApp.",
};

const RECURSOS: Readonly<Record<"aceite" | "aceite_e_recusado" | "mantido", string>> = {
  aceite: "O seu recurso foi aceite.",
  aceite_e_recusado: "O seu recurso foi aceite, mas o pedido não foi aprovado por outra razão.",
  mantido: "Uma pessoa da KAMBÁ viu o seu recurso, e a decisão mantém-se. É final.",
};

const MOTIVOS: Readonly<Record<MotivoPublico, string>> = {
  nao_foi_possivel_validar: "Não foi possível validar os documentos.",
  documento_expirado: "Um dos documentos está fora da validade.",
  categoria_nao_permitida: "O que declarou vender não pode ser vendido na plataforma.",
  informacao_em_falta: "Faltou informação para analisar o pedido.",
};

const RECUSAS: Readonly<Record<RecusaDoFicheiro, string>> = {
  caso: "Este documento já não se pode enviar. Actualizámos a página.",
  formato: "Esse ficheiro não serve. Envie uma fotografia (JPEG ou PNG) ou um PDF sem palavra-passe.",
  tamanho: "O ficheiro é grande demais. O máximo são 8 MB.",
  paginas: "O PDF tem páginas a mais. Envie só as páginas do documento.",
  antivirus: "Esse ficheiro não passou na verificação de segurança. Envie outro.",
  ja_recebido: "Já recebemos este mesmo ficheiro. Envie outro.",
  limite: "Fez demasiadas tentativas. Tente outra vez daqui a uma hora.",
  esgotado: "Já recebemos o máximo de ficheiros deste pedido. Fale com o seu contacto da KAMBÁ.",
  chega: "Já temos ficheiros que cheguem deste documento. Uma pessoa da KAMBÁ vai vê-lo. Envie os outros.",
  ocupado: "Estamos a receber muitos documentos. Tente daqui a uns minutos.",
  demora: "Não tivemos resposta a tempo. Veja abaixo se o documento entrou. Se não, envie outra vez.",
  mais_tarde: "Agora não conseguimos receber o documento. Não ficou guardado. Tente mais tarde.",
};

const ESTILO = `
body { font-family: system-ui, sans-serif; margin: 0 auto; max-width: 34rem; padding: 1.5rem; line-height: 1.5; }
section { border-top: 1px solid #ccc; padding: 0.75rem 0; }
h2 { font-size: 1.1rem; margin: 0; }
p { margin: 0.4rem 0; }
button { padding: 0.75rem 1.25rem; font-size: 1rem; }
input[type=file] { display: block; margin: 0.5rem 0; font-size: 1rem; max-width: 100%; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; font: inherit; border: 1px solid #ccc; padding: 0.75rem; }
.acto { font-weight: 400; margin: 1rem 0; }
.acto input { width: 1.25rem; height: 1.25rem; vertical-align: middle; }
li.nova { font-weight: 600; }
canvas { display: block; max-width: 100%; margin: 1rem 0; border: 1px solid #ccc; }
.ardil { position: absolute; left: -9999px; width: 1px; height: 1px; overflow: hidden; }
label { display: block; font-weight: 600; margin-top: 1rem; }
.aviso { background: #f6f3e8; border-left: 4px solid #8a6d1f; padding: 0.75rem 1rem; margin: 1rem 0; }
[hidden] { display: none; }
`.trim();

const GUIAO_DO_DONO = `
const RECURSOS = ${JSON.stringify(RECURSOS)};
const NOMES = ${JSON.stringify(NOMES)};
const ESTADOS = ${JSON.stringify(ESTADOS)};
const TENTATIVAS = ${JSON.stringify(TENTATIVAS)};
const ETAPAS = ${JSON.stringify(ETAPAS)};
const MOTIVOS = ${JSON.stringify(MOTIVOS)};
const RECUSAS = ${JSON.stringify(RECUSAS)};
const SEM_SESSAO = "A sua sessão acabou. Confirme outra vez o telefone para ver o seu pedido. O que já enviou não se perde.";
const SEM_RESPOSTA = "Não conseguimos falar com a KAMBÁ. Confirme a sua ligação à Internet e tente outra vez.";
const LIMITE = 7864320;
const PIXEIS = ${LIMIARES_POR_OMISSAO.pixeisMaximos};
const PIXEIS_A_MAIS = "A fotografia tem resolução a mais, e este telemóvel não a conseguiu reduzir. Baixe a resolução da câmara e tire outra.";
const lista = document.getElementById("documentos");
const etapa = document.getElementById("etapa");
const motivo = document.getElementById("motivo");
const recurso = document.getElementById("recurso");
const contacto = document.getElementById("contacto");
const aviso = document.getElementById("estado");
const decidido = document.getElementById("recurso-decidido");
const passos = { contratos: document.getElementById("contratos"), ligar: document.getElementById("ligar"), painel: document.getElementById("painel"), falar: document.getElementById("falar") };
const voltar = document.getElementById("voltar");
const novos = document.getElementById("contratos-novos");
let aEnviar = false;
let recebeFicheiros = true;
let relogio = null;

const espera = (ms) => new Promise((r) => setTimeout(r, ms));

function mostrar(e) {
  etapa.textContent = ETAPAS[e.etapa];
  motivo.hidden = e.motivo === null;
  motivo.textContent = e.motivo === null ? "" : MOTIVOS[e.motivo];
  recurso.hidden = !e.podeRecorrer;
  decidido.hidden = e.recurso === null;
  decidido.textContent = e.recurso === null ? "" : RECURSOS[e.recurso === "aceite" && e.etapa === "recusado" ? "aceite_e_recusado" : e.recurso];
  // Só um dos três: a ligação que há para dar o passo seguinte, ou com quem falar se não houver.
  const passo = { contratos: "contratos", ligar: "ligar", cartao: "ligar", preparar: "painel", aberta: "painel" }[e.etapa];
  for (const [nome, no] of Object.entries(passos)) {
    if (no !== null) no.hidden = passo === undefined || nome !== (passos[passo] === null ? "falar" : passo);
  }
  if (passos.ligar !== null) passos.ligar.firstElementChild.textContent = e.etapa === "cartao" ? "Ver como juntar o cartão" : "Ligar o número";
  contacto.hidden = !(e.etapa === "recusado" && !e.podeRecorrer);
  if (novos !== null) void verContratos(e.etapa);
  const emFalta = recebeFicheiros = e.etapa === "documentos";
  const nos = [];
  for (const tipo of Object.keys(NOMES)) {
    const s = document.createElement("section");
    const t = document.createElement("h2");
    t.textContent = NOMES[tipo];
    const p = document.createElement("p");
    const repetir = e.documentos[tipo] === "repetir";
    // Fora desta etapa não há onde enviar outro: quem o vê é uma pessoa. Um servidor de antes do KAM-690 não diz as tentativas.
    const comPessoa = repetir && (!emFalta || e.tentativas?.[tipo] === 0);
    p.textContent = comPessoa
      ? TENTATIVAS.nenhuma + (emFalta ? " " + TENTATIVAS.melhor : "")
      : ESTADOS[e.documentos[tipo]] + (repetir && e.tentativas?.[tipo] !== undefined ? " " + TENTATIVAS.restam : "");
    s.append(t, p);
    if (emFalta && e.documentos[tipo] !== "recebido") {
      const i = document.createElement("input");
      i.type = "file";
      i.accept = "image/jpeg,image/png,application/pdf";
      i.setAttribute("aria-label", "Escolher: " + NOMES[tipo]);
      i.addEventListener("change", () => { if (i.files.length > 0) void enviar(tipo, i.files[0]); });
      s.append(i);
    }
    nos.push(s);
  }
  lista.replaceChildren(...(["documentos", "avaliacao", "pessoa"].includes(e.etapa) ? nos : []));
  clearTimeout(relogio);
  if (e.etapa === "avaliacao") relogio = setTimeout(() => void actualizar(), 5000);
  else if (["pessoa", "recurso", "aprovado", "vaga"].includes(e.etapa)) relogio = setTimeout(() => void actualizar(), 60000);
}

// Depois da aprovação, uma versão nova volta a pedir o aceite. Sem resposta não se diz nada: a página dos contratos di-lo.
async function verContratos(etapa) {
  novos.hidden = true;
  if (!["aprovado", "ligar", "vaga", "preparar", "aberta"].includes(etapa)) return;
  novos.hidden = false;
  try {
    const r = await fetch("/api/contratos", { cache: "no-store" });
    const nova = r.ok && (await r.json()).contratos.some((c) => c.estado === "versao_nova" || c.estado === "por_aceitar");
    novos.querySelector("a").textContent = nova ? "Há contratos novos por aceitar: ler e aceitar" : "Ver os contratos que aceitou";
  } catch {}
}

// O que cá estava pode já não ser de quem abre a página agora: sai tudo.
function semSessao() {
  etapa.textContent = SEM_SESSAO;
  voltar.hidden = false;
  lista.replaceChildren();
  for (const no of [motivo, recurso, contacto, decidido, novos, ...Object.values(passos)]) if (no !== null) no.hidden = true;
}

// Diz se há um estado à vista. Se não há, já escreveu porquê.
async function actualizar() {
  if (aEnviar) return false;
  try {
    const r = await fetch("/api/documentos", { cache: "no-store" });
    if (r.status === 403) { semSessao(); return false; }
    if (r.ok) {
      mostrar(await r.json());
      if (!recebeFicheiros && aviso.textContent === SEM_RESPOSTA) aviso.textContent = "";
      return true;
    }
  } catch {}
  aviso.textContent = SEM_RESPOSTA;
  clearTimeout(relogio);
  relogio = setTimeout(() => void actualizar(), 30000);
  return false;
}

// Uma fotografia grande encolhe-se no telemovel: gasta menos dados, e as letras continuam a ler-se. Conta tambem pelos
// pixeis, porque os telefones de 48 megapixels guardam-na em poucos MB e o conversor recusa-a (KAM-596).
async function encolher(f) {
  if (!f.type.startsWith("image/")) return f;
  const pixeis = await pixeisDe(f);
  if (f.size <= LIMITE && pixeis <= PIXEIS) return f;
  try {
    const b = await createImageBitmap(f);
    const k = Math.min(1, 3000 / Math.max(b.width, b.height));
    const t = document.createElement("canvas");
    t.width = Math.round(b.width * k);
    t.height = Math.round(b.height * k);
    const c = t.getContext("2d");
    c.fillStyle = "#fff";
    c.fillRect(0, 0, t.width, t.height);
    c.drawImage(b, 0, 0, t.width, t.height);
    b.close();
    const menor = await new Promise((r) => t.toBlob(r, "image/jpeg", 0.85));
    if (menor) return menor;
  } catch { /* o telemovel nao a abriu */ }
  if (pixeis > PIXEIS) throw new RangeError(PIXEIS_A_MAIS);
  return f;
}

// So o cabecalho: abrir a fotografia gastava ate 190 MB de memoria do telemovel. O que nao se le da zero, e decide o servidor.
async function pixeisDe(f) {
  try {
    const v = new DataView(await f.slice(0, 1048576).arrayBuffer());
    if (v.getUint32(0) === 0x89504e47) return v.getUint32(16) * v.getUint32(20);
    if (v.getUint16(0) !== 0xffd8) return 0;
    for (let i = 2; v.getUint8(i) === 0xff; i += 2 + v.getUint16(i + 2)) {
      while (v.getUint8(i + 1) === 0xff) i += 1;
      const m = v.getUint8(i + 1);
      if (m >= 0xc0 && m <= 0xcf && m !== 0xc4 && m !== 0xc8 && m !== 0xcc) return v.getUint16(i + 5) * v.getUint16(i + 7);
    }
  } catch { /* cabecalho cortado */ }
  return 0;
}

async function enviar(tipo, ficheiro) {
  if (aEnviar) return;
  aEnviar = true;
  clearTimeout(relogio);
  for (const i of lista.querySelectorAll("input")) i.disabled = true;
  let texto = SEM_RESPOSTA;
  // O que fica escrito se o pedido já não receber ficheiros: pedir outro sem haver onde o pôr era mentira (KAM-691).
  let fechado = "";
  let novo = null;
  try {
    aviso.textContent = "A enviar: " + NOMES[tipo] + ". Pode demorar um minuto. Não feche a página.";
    const corpo = await encolher(ficheiro);
    // Acima do limite o servidor fecha a ligacao a meio do envio, e a resposta podia nao chegar.
    if (corpo.size > ${8 * 1024 * 1024}) throw new RangeError();
    for (let vez = 0; vez < 12; vez += 1) {
      const r = await fetch("/api/documentos/" + tipo, {
        method: "POST",
        headers: { "content-type": "application/octet-stream" },
        body: corpo,
      });
      if (r.status === 403) { texto = ""; break; }
      if (!r.ok) { texto = RECUSAS.demora; break; }
      const j = await r.json();
      if (j.aceite) {
        novo = j.estado;
        texto = NOMES[tipo] + ": " + (j.legivel ? "recebido." : "não conseguimos ler. Envie outra vez, com boa luz e a folha inteira.");
        if (!j.legivel && novo.tentativas?.[tipo] === 0) texto = NOMES[tipo] + ": não conseguimos ler. Uma pessoa da KAMBÁ vai vê-lo.";
        fechado = j.legivel || novo.etapa !== "recusado" ? texto : NOMES[tipo] + ": não conseguimos ler.";
        break;
      }
      texto = RECUSAS[j.motivo];
      if (["caso", "esgotado"].includes(j.motivo)) fechado = texto;
      if (j.motivo !== "ocupado") break;
      aviso.textContent = "Há outros documentos à frente. A tentar de novo...";
      await espera(5000);
    }
  } catch (erro) { if (erro instanceof RangeError) texto = erro.message || RECUSAS.tamanho; }
  aEnviar = false;
  aviso.textContent = "";
  // Só depois de saber a etapa: quem ouve a página não pode ouvir um pedido que já não se cumpre.
  if (novo !== null) mostrar(novo);
  else if (!(await actualizar())) return;
  aviso.textContent = recebeFicheiros ? texto : fechado;
}

document.getElementById("recorrer").addEventListener("click", async (ev) => {
  ev.target.disabled = true;
  try {
    const r = await fetch("/api/recurso-do-registo", {
      method: "POST", headers: { "content-type": "application/json" }, body: "{}",
    });
    if (r.status === 403) aviso.textContent = "";
    else if (!r.ok) aviso.textContent = SEM_RESPOSTA;
    else aviso.textContent = "";
  } catch { aviso.textContent = SEM_RESPOSTA; }
  ev.target.disabled = false;
  await actualizar();
});

void actualizar();
`.trim();

const GUIAO_DO_DOCUMENTO = `
const chave = location.hash.slice(1);
history.replaceState(null, "", location.pathname);
const botao = document.getElementById("abrir");
const aviso = document.getElementById("estado");
const paginas = document.getElementById("paginas");
if (chave === "") {
  botao.hidden = true;
  aviso.textContent = "Falta a chave. Copie a ligação inteira que a consola escreveu.";
}
botao.addEventListener("click", async () => {
  botao.hidden = true;
  aviso.textContent = "A abrir...";
  try {
    const r = await fetch("/api/documento-aberto", {
      method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ chave }),
    });
    if (r.status === 404) {
      aviso.textContent = "Esta ligação já foi usada ou passou do prazo. Peça outra na consola.";
      return;
    }
    if (!r.ok) throw new Error();
    const b = await r.arrayBuffer();
    const n = new DataView(b).getUint32(0);
    const cabeca = JSON.parse(new TextDecoder().decode(new Uint8Array(b, 4, n)));
    let em = 4 + n;
    for (const p of cabeca.paginas) {
      const cinza = new Uint8Array(b, em, p.largura * p.altura);
      em += cinza.length;
      const t = document.createElement("canvas");
      t.width = p.largura;
      t.height = p.altura;
      const x = t.getContext("2d");
      const i = x.createImageData(p.largura, p.altura);
      for (let k = 0; k < cinza.length; k += 1) {
        i.data[4 * k] = i.data[4 * k + 1] = i.data[4 * k + 2] = cinza[k];
        i.data[4 * k + 3] = 255;
      }
      x.putImageData(i, 0, 0);
      paginas.append(t);
    }
    aviso.textContent = "Feche esta página quando acabar.";
    // Um documento aberto nao fica esquecido no ecra. O prazo e proposta.
    setTimeout(() => { paginas.replaceChildren(); aviso.textContent = "Fechámos o documento. Peça outra ligação na consola se precisar."; }, 600000);
  } catch {
    aviso.textContent = "Não foi possível abrir o documento. Peça outra ligação na consola.";
  }
});
`.trim();

export function pagina(titulo: string, nonce: string, corpo: string, guiao: string): string {
  return `<!doctype html>
<html lang="pt">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${titulo}</title>
<style nonce="${nonce}">
${ESTILO}
</style>
</head>
<body>
${corpo}
<script nonce="${nonce}">
${guiao}
</script>
</body>
</html>
`;
}

/** A página do dono. O `nonce` é hexadecimal, cunhado pela rota; `ha` diz que passos seguintes estão montados. */
export function paginaDosDocumentos(nonce: string, ha: { readonly ligar: boolean; readonly painel: boolean; readonly contratos: boolean }): string {
  const html = pagina(
    "KAMBÁ — os documentos do seu negócio",
    nonce,
    `<h1>Os documentos do seu negócio</h1>
<p id="etapa" role="status">A carregar...</p>
<p id="voltar" hidden><a href="/entrar/voltar">Confirmar o telefone</a></p>
<p id="recurso-decidido" hidden></p>
<p id="motivo" class="aviso" hidden></p>
${ha.contratos ? '<p id="contratos" hidden><a href="/entrar/contratos">Ler e aceitar os contratos</a></p>\n<p id="contratos-novos" hidden><a href="/entrar/contratos">Ver os contratos que aceitou</a></p>' : ""}
${ha.ligar ? '<p id="ligar" hidden><a href="/ligar">Ligar o número</a></p>' : ""}
${ha.painel ? '<p id="painel" hidden><a href="/painel/entrar">Entrar no painel da loja</a></p>' : ""}
<p id="falar" hidden>Para dar este passo, fale com o seu contacto da KAMBÁ.</p>
<div id="recurso" hidden>
<p>Se acha que nos enganámos, pode pedir que uma pessoa da KAMBÁ que ainda não viu o seu pedido o veja.</p>
<button id="recorrer" type="button">Recorrer</button>
</div>
<p id="contacto" hidden>Para saber mais, fale com o seu contacto da KAMBÁ.</p>
<p id="estado" role="status"></p>
<div id="documentos"></div>
<p class="aviso">Os documentos guardam-se cifrados e só servem para avaliar o seu pedido. O serviço
implica NIF e registo de vendas.</p>`,
    GUIAO_DO_DONO,
  );
  exigirComunicacaoLimpa(html);
  return html;
}

/** Sem sessão: como lá voltar. */
export function paginaSemSessao(): string {
  return `<!doctype html>
<html lang="pt">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>KAMBÁ</title></head>
<body>
<h1>Confirme primeiro o seu telefone</h1>
<p>Se já se registou, <a href="/entrar/voltar">confirme o telefone</a> para ver o seu pedido. Se já enviou documentos,
continuam cá.</p>
<p>Se ainda não se registou, abra a ligação que recebeu da KAMBÁ.</p>
</body>
</html>
`;
}

const GUIAO_DA_VOLTA = `
${GUIAO_DA_PROVA}

const f = document.getElementById("pedir");
const g = document.getElementById("codigo-form");
const aviso = document.getElementById("estado");
const SEM_RESPOSTA = "Não conseguimos falar com a KAMBÁ. Confirme a sua ligação à Internet e tente outra vez.";
const RECUSAS = {
  campo: "Esse NIF não está certo. Confirme-o e tente outra vez.",
  limite: "Há demasiados pedidos desta rede. Tente outra vez daqui a uma hora.",
  abuso: "A página ficou aberta demasiado tempo, ou respondeu depressa demais. Recarregue-a e tente outra vez.",
  indisponivel: "Agora não conseguimos enviar códigos. Tente mais tarde, ou fale com o seu contacto da KAMBÁ.",
};
let referencia = null;

async function mandar(caminho, corpo) {
  return fetch(caminho, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(corpo) });
}

f.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const botao = f.querySelector("button");
  botao.disabled = true;
  aviso.textContent = "A verificar...";
  try {
    const dados = new FormData(f);
    const r = await mandar("/api/voltar", {
      nif: dados.get("nif"),
      honeypot: dados.get(${JSON.stringify(NOME_DO_HONEYPOT)}),
      desafio: f.dataset.desafio,
      solucao: await resolver(f.dataset.desafio, Number(f.dataset.dificuldade)),
    });
    const j = await r.json().catch(() => ({}));
    if (r.ok) {
      referencia = j.referencia;
      g.hidden = false;
      aviso.textContent = "Se houver um pedido com este NIF, enviámos um código por SMS ao telefone com que se registou. Pode demorar dois minutos. Se não chegar, tente mais tarde ou fale com o seu contacto da KAMBÁ.";
    } else aviso.textContent = RECUSAS[j.erro] || SEM_RESPOSTA;
  } catch { aviso.textContent = SEM_RESPOSTA; }
  botao.disabled = false;
});

g.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    const r = await mandar("/api/voltar/codigo", { referencia, codigo: new FormData(g).get("codigo") });
    const j = await r.json().catch(() => ({}));
    if (r.ok && j.certo === true) { location.assign("/entrar/documentos"); return; }
    aviso.textContent = r.status === 429 ? RECUSAS.limite : r.ok || r.status === 403
      ? "O código não está certo ou já passou do prazo. Se não chegou nenhum, confirme o NIF ou fale com o seu contacto da KAMBÁ."
      : SEM_RESPOSTA;
  } catch { aviso.textContent = SEM_RESPOSTA; }
});
`.trim();

/**
 * Quem já se registou e quer ver o estado (KAM-538). Só pede o NIF, e não diz se ele tem registo. O desafio é
 * assinado por nós, com um alfabeto que não precisa de escape: letras, algarismos, `.`, `-` e `_`.
 */
export function paginaDeVolta(nonce: string, desafio: string, dificuldade: number): string {
  if (!/^[A-Za-z0-9._-]+$/.test(desafio)) throw new TypeError("desafio fora da forma");
  const html = pagina(
    "KAMBÁ — ver o seu pedido",
    nonce,
    `<h1>Ver o seu pedido</h1>
<p>Escreva o NIF com que se registou. Enviamos um código por SMS ao telefone que indicou nessa altura.</p>
<form id="pedir" data-desafio="${desafio}" data-dificuldade="${dificuldade}">
<label for="nif">NIF</label>
<input id="nif" name="nif" required maxlength="32" autocomplete="off">
<div class="ardil" aria-hidden="true"><label for="alt">Empresa alternativa</label><input id="alt" name="${NOME_DO_HONEYPOT}" tabindex="-1" autocomplete="off"></div>
<button type="submit">Enviar o código</button>
</form>
<p id="estado" role="status"></p>
<form id="codigo-form" hidden>
<p>${VALIDADE_DO_CODIGO}</p>
${PROCURAR_O_SMS}
<label for="codigo">Código recebido por SMS</label>
<input id="codigo" name="codigo" required inputmode="numeric" maxlength="8" autocomplete="one-time-code">
<button type="submit">Ver o meu pedido</button>
</form>
<p>Se mudou de telefone, fale com o seu contacto da KAMBÁ.</p>
<p>O serviço da KAMBÁ implica NIF e registo de vendas.</p>`,
    GUIAO_DA_VOLTA,
  );
  exigirComunicacaoLimpa(html);
  return html;
}

/** A página de quem avalia. Não mostra nada sem a chave da consola, e a chave não chega ao servidor no endereço. */
export function paginaDoDocumento(nonce: string): string {
  return pagina(
    "KAMBÁ — abrir um documento",
    nonce,
    `<h1>Abrir um documento</h1>
<p>A ligação serve uma vez, durante cinco minutos. Já ficou escrito quem a pediu. Não guarde nem fotografe o documento.</p>
<button id="abrir" type="button">Abrir</button>
<p id="estado" role="status"></p>
<div id="paginas"></div>`,
    GUIAO_DO_DOCUMENTO,
  );
}
