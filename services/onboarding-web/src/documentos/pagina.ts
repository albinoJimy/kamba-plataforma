/**
 * As páginas dos documentos de uma loja nova (KAM-531).
 *
 * Os guiões são literais: nada que venha de um pedido entra neles, e o que o servidor responde escreve-se
 * com `textContent`. A página do dono só promete o que o processo faz; o passo dos contratos é do KAM-444,
 * que troca o texto da etapa `contratos` por uma ligação.
 */

import type { TipoDeDocumento } from "@kamba/core-ts/kyc";
import type { MotivoPublico } from "@kamba/core-ts/revisao";

import { exigirComunicacaoLimpa } from "../comunicacao.ts";
import type { EstadoDoDocumento, EtapaDoRegisto } from "../lote/documentos/estado.ts";
import type { RecusaDoFicheiro } from "../lote/documentos/servico.ts";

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

const ETAPAS: Readonly<Record<EtapaDoRegisto, string>> = {
  documentos: "Envie os documentos abaixo, um de cada vez. Pode fotografar com o telemóvel ou escolher um PDF.",
  avaliacao: "Recebemos os quatro documentos. Estamos a conferi-los.",
  pessoa: "Uma pessoa da KAMBÁ vai ver o seu pedido. Avisamos por SMS quando houver resposta, e pode voltar a esta página.",
  contratos: "Os seus documentos estão certos. Falta aceitar os contratos: fale com o seu contacto da KAMBÁ.",
  recusado: "O seu pedido não foi aprovado.",
  recurso: "Recebemos o seu recurso. Uma pessoa da KAMBÁ vai ver o seu pedido, e avisamos por SMS quando houver resposta.",
  aprovado: "O seu pedido foi aprovado.",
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
canvas { display: block; max-width: 100%; margin: 1rem 0; border: 1px solid #ccc; }
.aviso { background: #f6f3e8; border-left: 4px solid #8a6d1f; padding: 0.75rem 1rem; margin: 1rem 0; }
[hidden] { display: none; }
`.trim();

const GUIAO_DO_DONO = `
const NOMES = ${JSON.stringify(NOMES)};
const ESTADOS = ${JSON.stringify(ESTADOS)};
const ETAPAS = ${JSON.stringify(ETAPAS)};
const MOTIVOS = ${JSON.stringify(MOTIVOS)};
const RECUSAS = ${JSON.stringify(RECUSAS)};
const SEM_SESSAO = "A sua sessão acabou. Abra outra vez a ligação que recebeu da KAMBÁ, preencha os mesmos dados e confirme o telefone. O que já enviou não se perde.";
const SEM_RESPOSTA = "Não conseguimos falar com a KAMBÁ. Confirme a sua ligação à Internet e tente outra vez.";
const LIMITE = 7864320;
const lista = document.getElementById("documentos");
const etapa = document.getElementById("etapa");
const motivo = document.getElementById("motivo");
const recurso = document.getElementById("recurso");
const contacto = document.getElementById("contacto");
const aviso = document.getElementById("estado");
let aEnviar = false;
let relogio = null;

const espera = (ms) => new Promise((r) => setTimeout(r, ms));

function mostrar(e) {
  etapa.textContent = ETAPAS[e.etapa];
  motivo.hidden = e.motivo === null;
  motivo.textContent = e.motivo === null ? "" : MOTIVOS[e.motivo];
  recurso.hidden = !e.podeRecorrer;
  contacto.hidden = !(e.etapa === "recusado" && !e.podeRecorrer);
  const emFalta = e.etapa === "documentos";
  const nos = [];
  for (const tipo of Object.keys(NOMES)) {
    const s = document.createElement("section");
    const t = document.createElement("h2");
    t.textContent = NOMES[tipo];
    const p = document.createElement("p");
    p.textContent = ESTADOS[e.documentos[tipo]];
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
  else if (e.etapa === "pessoa" || e.etapa === "recurso") relogio = setTimeout(() => void actualizar(), 60000);
}

async function actualizar() {
  if (aEnviar) return;
  try {
    const r = await fetch("/api/documentos", { cache: "no-store" });
    if (r.status === 403) { etapa.textContent = SEM_SESSAO; lista.replaceChildren(); return; }
    if (r.ok) { mostrar(await r.json()); return; }
  } catch {}
  aviso.textContent = SEM_RESPOSTA;
  clearTimeout(relogio);
  relogio = setTimeout(() => void actualizar(), 30000);
}

// Uma fotografia grande encolhe-se no telemovel: gasta menos dados, e as letras continuam a ler-se.
async function encolher(f) {
  if (f.size <= LIMITE || !f.type.startsWith("image/")) return f;
  try {
    const b = await createImageBitmap(f);
    const k = Math.min(1, 3000 / Math.max(b.width, b.height));
    const t = document.createElement("canvas");
    t.width = Math.round(b.width * k);
    t.height = Math.round(b.height * k);
    t.getContext("2d").drawImage(b, 0, 0, t.width, t.height);
    return (await new Promise((r) => t.toBlob(r, "image/jpeg", 0.85))) || f;
  } catch { return f; }
}

async function enviar(tipo, ficheiro) {
  if (aEnviar) return;
  aEnviar = true;
  clearTimeout(relogio);
  for (const i of lista.querySelectorAll("input")) i.disabled = true;
  let texto = SEM_RESPOSTA;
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
      if (r.status === 403) { texto = SEM_SESSAO; break; }
      if (!r.ok) { texto = RECUSAS.demora; break; }
      const j = await r.json();
      if (j.aceite) {
        novo = j.estado;
        texto = NOMES[tipo] + ": " + (j.legivel ? "recebido." : "não conseguimos ler. Envie outra vez, com boa luz e a folha inteira.");
        break;
      }
      texto = RECUSAS[j.motivo];
      if (j.motivo !== "ocupado") break;
      aviso.textContent = "Há outros documentos à frente. A tentar de novo...";
      await espera(5000);
    }
  } catch (erro) { if (erro instanceof RangeError) texto = RECUSAS.tamanho; }
  aEnviar = false;
  aviso.textContent = texto;
  if (novo !== null) mostrar(novo);
  else await actualizar();
}

document.getElementById("recorrer").addEventListener("click", async (ev) => {
  ev.target.disabled = true;
  try {
    const r = await fetch("/api/recurso-do-registo", {
      method: "POST", headers: { "content-type": "application/json" }, body: "{}",
    });
    if (r.status === 403) aviso.textContent = SEM_SESSAO;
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

function pagina(titulo: string, nonce: string, corpo: string, guiao: string): string {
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

/** A página do dono. O `nonce` é hexadecimal, cunhado pela rota. */
export function paginaDosDocumentos(nonce: string): string {
  const html = pagina(
    "KAMBÁ — os documentos do seu negócio",
    nonce,
    `<h1>Os documentos do seu negócio</h1>
<p id="etapa" role="status">A carregar...</p>
<p id="motivo" class="aviso" hidden></p>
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

/** Sem sessão: como lá voltar. O registo com os mesmos dados não abre outro, e manda o código ao telefone dele. */
export function paginaSemSessao(): string {
  return `<!doctype html>
<html lang="pt">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>KAMBÁ</title></head>
<body>
<h1>Confirme primeiro o seu telefone</h1>
<p>Abra a ligação de registo que recebeu da KAMBÁ, preencha os mesmos dados e escreva o código que lhe enviamos por SMS.
Se já enviou documentos, continuam cá.</p>
<p>Se a ligação já não abre, peça outra ao seu contacto da KAMBÁ.</p>
</body>
</html>
`;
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
