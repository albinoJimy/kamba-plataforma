/**
 * Encerrar a loja, do pedido ao certificado (KAM-098).
 *
 *     GET   /painel/encerramento              a página: pedir, ou em que ponto está o pedido
 *     POST  /painel/encerramento/provas       manda o email e o SMS (`./rotas_conta.ts`, KAM-332)
 *     POST  /painel/encerramento              confere as duas provas e abre o pedido (idem)
 *     POST  /painel/encerramento/cancelar     cancela-o, até ao D7
 *     POST  /painel/encerramento/gerar        pede outra geração dos dados
 *     POST  /painel/encerramento/codigo       manda por SMS o código de levar os dados
 *     POST  /painel/encerramento/dados        confere esse código e devolve o ZIP
 *     GET   /painel/encerramento/certificado  o certificado de eliminação
 *     POST  /painel/encerramento/certificado  o dono já o tem: é isto, e não o GET, que conta como entrega
 *
 * Sem a `KAMBA_SAIDA_DA_LOJA` respondem 404 as que são daqui, e o menu não mostra a página.
 *
 * **Os dados pedem um código por SMS**, e cancelar não: o ZIP tem os telefones dos clientes, e um *cookie* roubado não o
 * leva. Cancelar deixa a loja como estava. O código é o do encerramento (`ProvasNaBase`) e não o de entrar: um pedido para
 * entrar não serve para levar os dados.
 *
 * O critério 4 pede uma ligação assinada de 24 horas. Está aqui uma página com sessão e código, porque uma ligação dessas
 * abre-a quem a tiver, sem dizer quem é.
 */

import type { Hono } from "hono";

import type { EmailDoDono, EstadoDoEmail } from "@kamba/core-ts/avisos";
import type { Contadores } from "@kamba/core-ts/inscricao";
import type { EstadoDaFase, Fase, VistaDaSaida } from "@kamba/core-ts/offboarding";

import { PROCURAR_O_SMS } from "../procurar_o_sms.ts";
import { SaidaRecusadaError, type Saida } from "../saida/contrato.ts";
import type { MotivoDeErro, RotaDoPainel } from "./metricas.ts";
import { escapar, moldura, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";
import { corpoDaReentrada, html, JANELA_DO_LIMITE_MS, json, nonce, type ContextoDoPainel } from "./rotas_comum.ts";

/** Quantas vezes por hora uma loja pede cada uma destas coisas. *Proposta*. */
export const LIMITE_DA_SAIDA_POR_LOJA = 5;

export interface OpcoesDaSaida {
  readonly saida: Saida;
  /** Para saber se o dono tem onde receber a ligação e o certificado, e para lho mandar (`../saida/rotas.ts`). */
  readonly contacto: Pick<EmailDoDono, "estado" | "mandar">;
  readonly contadores: Pick<Contadores, "anotar">;
  /** A credencial com que o lote pede que se mande o certificado. */
  readonly credencial: () => Promise<string>;
}

const NOMES: Readonly<Record<Fase, string>> = {
  verificacao: "Pedido confirmado",
  canal: "Número de WhatsApp desligado da KAMBÁ",
  pendentes: "Encomendas, reservas e reembolsos por fechar",
  exportacao: "Os seus dados, prontos a levar",
  revogacao: "Acessos da loja fechados",
  purga: "Dados apagados",
  certificado: "Certificado do que se apagou",
};
const ESTADOS: Readonly<Record<EstadoDaFase, string>> = {
  pendente: "por fazer",
  em_curso: "a fazer",
  concluida: "feito",
  falhada: "com um problema, estamos a ver",
  cancelada: "cancelado",
  suspensa_disputa: "parado por uma disputa de pagamento",
};

const DATA = new Intl.DateTimeFormat("pt-PT", { dateStyle: "long", timeStyle: "short", timeZone: "Africa/Luanda" });
const DIA = new Intl.DateTimeFormat("pt-PT", { dateStyle: "long", timeZone: "Africa/Luanda" });

/** O guião da página. **Literal**, pela razão da nota do `./pagina.ts`. */
export const GUIAO_DA_SAIDA = [
  "var textos = { sessao: 'A sessão terminou. Entre outra vez.', limite: 'Já pediu várias vezes. Espere uma hora.',",
  "  codigo: 'O código não está certo, ou já passou o prazo. Peça outro.',",
  "  confirmacao: 'O código ou o endereço do email não servem, ou já passaram o prazo. Peça outros.',",
  "  estado: 'Isso já não se pode fazer neste momento. Veja a página outra vez.', nao_encontrado: 'Os dados já não estão disponíveis.' };",
  "var token = /^#[A-Za-z0-9_-]{20,100}$/.test(location.hash) ? location.hash.slice(1) : '';",
  "if (location.hash) history.replaceState(null, '', location.pathname);",
  "var abrir = document.getElementById('abrir');",
  "if (abrir) {",
  "  document.getElementById('sem-endereco').hidden = token !== '';",
  "  abrir.hidden = token === '';",
  "}",
  "function ligar(id, caminho, ler, feito, pergunta) {",
  "  var f = document.getElementById(id);",
  "  if (!f) return;",
  "  f.addEventListener('submit', async function (ev) {",
  "    ev.preventDefault();",
  "    var saida = f.querySelector('.saida'), botao = f.querySelector('button');",
  "    if (pergunta && !window.confirm(pergunta)) return;",
  "    botao.disabled = true; saida.textContent = 'Um momento…';",
  "    try {",
  "      var r = await fetch(caminho, { method: 'POST', credentials: 'same-origin',",
  "        headers: { 'content-type': 'application/json' }, body: JSON.stringify(ler(f)) });",
  "      if (r.ok) { await feito(saida, r); botao.disabled = false; return; }",
  "      var j = await r.json().catch(function () { return {}; });",
  "      saida.textContent = textos[j.erro] || 'Não foi possível. Tente de novo daqui a pouco.';",
  "    } catch (e) { saida.textContent = 'Sem ligação. Tente de novo.'; }",
  "    botao.disabled = false;",
  "  });",
  "}",
  "function nada() { return {}; }",
  "function codigo(f) { return { codigo: f.elements.codigo.value.trim() }; }",
  "function recarregar() { location.reload(); }",
  "ligar('provas', '/painel/encerramento/provas', nada, async function (saida, r) {",
  "  var j = await r.json();",
  "  saida.textContent = j.sms ? 'Mandámos um email e um SMS. Abra o endereço que vai no email, neste mesmo navegador.'",
  "    : 'O SMS não saiu. Espere uns minutos e peça outra vez: vai receber outro email, e é esse que serve.'; });",
  "ligar('abrir', '/painel/encerramento', function (f) { return { otp: codigo(f).codigo, token: token }; }, recarregar,",
  "  'Encerrar a loja? O número sai da KAMBÁ e o assistente deixa de responder.');",
  "ligar('cancelar', '/painel/encerramento/cancelar', nada, recarregar, 'Cancelar o encerramento e voltar a abrir a loja?');",
  "ligar('gerar', '/painel/encerramento/gerar', nada, recarregar);",
  "ligar('codigo', '/painel/encerramento/codigo', nada, function (saida) {",
  "  document.getElementById('dados').hidden = false; saida.textContent = 'Mandámos um SMS para o número do dono.'; });",
  "ligar('dados', '/painel/encerramento/dados', codigo, async function (saida, r) {",
  "  saida.textContent = 'A descarregar. Não feche a página.';",
  "  var a = document.createElement('a');",
  "  a.href = URL.createObjectURL(await r.blob()); a.download = 'dados-da-loja.zip'; a.click();",
  "  saida.textContent = 'Está nas transferências deste aparelho. Guarde o ficheiro num sítio seguro.'; });",
  "var certificado = document.getElementById('certificado');",
  "if (certificado) certificado.addEventListener('click', async function (ev) {",
  "  ev.preventDefault();",
  "  var aviso = document.getElementById('certificado-aviso');",
  "  aviso.textContent = 'Um momento…';",
  "  try {",
  "    var r = await fetch(certificado.getAttribute('href'), { credentials: 'same-origin' });",
  "    if (!r.ok) throw new Error('certificado');",
  "    var a = document.createElement('a');",
  "    a.href = URL.createObjectURL(await r.blob()); a.download = 'certificado-kamba.json'; a.click();",
  "    aviso.textContent = 'Está nas transferências deste aparelho. Guarde-o.';",
  "  } catch (e) { aviso.textContent = 'Não foi possível. Tente de novo daqui a pouco.'; return; }",
  "  fetch('/painel/encerramento/certificado', { method: 'POST', credentials: 'same-origin',",
  "    headers: { 'content-type': 'application/json' }, body: '{}' }).catch(function () {});",
  "});",
].join("\n");

const CAMPO = '<label>Código do SMS <input name="codigo" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" required autocomplete="one-time-code"></label>';
const SAIDA = '<span class="saida" role="status"></span>';

function pedir(email: EstadoDoEmail): string {
  const antes = `<p>Encerrar a loja faz isto, por ordem:</p>
<ol><li>No próprio dia: o número de WhatsApp sai da KAMBÁ e o assistente deixa de responder.</li>
<li>Até ao sétimo dia: pode cancelar aqui, e fecham-se as encomendas, as reservas e os reembolsos que faltarem.</li>
<li>A partir do sétimo dia: prepara-se um ficheiro com os seus dados, que descarrega aqui, e fecham-se os acessos.</li>
<li>Ao fim de 30 dias: apagamos os dados da loja, menos os que temos de guardar, e mandamos-lhe por email um certificado que diz o que saiu e o que ficou.</li></ol>`;
  if (email.estado !== "provado") {
    return `${antes}<div class="cartao"><p>Primeiro precisa de um email confirmado. É para lá que vai a confirmação e, no fim, o certificado.</p>
<p><a href="/painel/email">Pôr ou confirmar o meu email</a></p></div>`;
  }
  return `${antes}<div class="cartao"><p>Para confirmar que é o dono, mandamos um email para <strong>${escapar(email.emailMascarado)}</strong> e um código por SMS. Precisa dos dois.</p>
${PROCURAR_O_SMS}
<form id="provas"><button type="submit">Mandar o email e o SMS</button> ${SAIDA}</form>
<p id="sem-endereco">Depois, abra o endereço que vai no email. A página volta aqui e pede-lhe o código do SMS.</p>
<form id="abrir" hidden>${CAMPO}
<button type="submit">Encerrar a loja</button> ${SAIDA}</form></div>`;
}

function falta({ encomendas, reservas, reembolsos }: VistaDaSaida["porFechar"]): string {
  const linhas = [
    [encomendas, "encomendas por acabar"],
    [reservas, "reservas por fechar"],
    [reembolsos, "reembolsos por fazer"],
  ].filter(([n]) => n !== 0);
  if (linhas.length === 0) return "";
  return `<div class="cartao"><p>Antes de lhe darmos os dados, falta fechar:</p><ul>${linhas.map(([n, o]) => `<li>${n} ${o}</li>`).join("")}</ul></div>`;
}

function dados({ estado, geradoAt, podeRefazer }: VistaDaSaida["dados"]): string {
  if (estado === "fechados") return "<p>Os dados já foram apagados, ou estão a ser. Já não se podem descarregar.</p>";
  if (estado === "por_fazer") return "<p>Ainda não estão prontos. Ficam aqui a partir do sétimo dia, com o que falta já fechado.</p>";
  const quando = geradoAt === null ? "" : ` São os de ${DATA.format(geradoAt)}.`;
  return `<p>O ficheiro tem os produtos, as encomendas, os clientes com os telefones, as conversas e as imagens.${quando} Descarregue-o antes de apagarmos os dados.</p>
${estado === "a_refazer" ? "<p>Já pedimos outro, com o que mudou. Fica pronto dentro de uma hora. Até lá, este continua a servir.</p>" : ""}
${PROCURAR_O_SMS}
<form id="codigo"><button type="submit">Mandar o código por SMS</button> ${SAIDA}</form>
<form id="dados" hidden>${CAMPO}
<button type="submit">Descarregar os dados</button> ${SAIDA}</form>
${podeRefazer ? `<form id="gerar"><button type="submit">Preparar outro ficheiro, com o que mudou</button> ${SAIDA}</form>` : ""}`;
}

function andamento(v: VistaDaSaida): string {
  const quem = v.origem === "titular" ? `Pediu para encerrar esta loja a ${DIA.format(v.d0)}.` : `A KAMBÁ encerrou esta loja a ${DIA.format(v.d0)}.`;
  const cancelar =
    v.cancelavelAte === null
      ? ""
      : `<div class="cartao"><p>Mudou de ideias? Pode cancelar até ${DATA.format(v.cancelavelAte)}. A loja volta ao que era e o número volta a ligar-se.</p>
<form id="cancelar"><button type="submit">Cancelar o encerramento</button> ${SAIDA}</form></div>`;
  const linhas = v.fases
    .map((f) => `<tr><td>${NOMES[f.fase]}</td><td>${DIA.format(f.prazoAt)}</td><td>${ESTADOS[f.estado]}</td></tr>`)
    .join("");
  return `<p>${quem}</p>${cancelar}${falta(v.porFechar)}
<h2>Os seus dados</h2><div class="cartao">${dados(v.dados)}</div>
${v.certificado ? '<h2>Certificado</h2><p>Diz o que se apagou e o que ficou, e porquê. <a id="certificado" href="/painel/encerramento/certificado" download>Descarregar o certificado</a> <span id="certificado-aviso" role="status"></span></p>' : ""}
<h2>Em que ponto está</h2><table><tr><th>Passo</th><th>Prazo</th><th>Estado</th></tr>${linhas}</table>`;
}

export function paginaDaSaida(n: string, vista: VistaDaSaida | null, email: EstadoDoEmail): string {
  const aberto = vista !== null && vista.canceladoAt === null;
  const cancelado = vista !== null && vista.canceladoAt !== null ? `<p>Cancelou o encerramento a ${DATA.format(vista.canceladoAt)}. A loja continua aberta.</p>` : "";
  return moldura(
    n,
    "Encerrar a loja",
    aberto ? andamento(vista) : `${cancelado}${pedir(email)}`,
    `<script nonce="${escapar(n)}">${GUIAO_DA_SAIDA}</script>`,
  );
}

type RotaDaSaida = Extract<RotaDoPainel, `saida${string}`>;

export function rotasDaSaidaDaLoja(app: Hono, { opcoes, log, relogio, metricas, falhou, sessaoDe }: ContextoDoPainel): void {
  const o = opcoes.saida;
  const r = opcoes.reentrada;
  const e = opcoes.encerramento;

  app.get("/painel/encerramento", async (c) => {
    metricas.pedido("saida");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("saida", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    if (o === undefined) {
      falhou("saida", "nao_encontrado");
      return html(paginaNaoEncontrada(n), 404, n, sessao.renovar);
    }
    const [vista, email] = await Promise.all([o.saida.estado(sessao.s.tenantId), o.contacto.estado(sessao.s.tenantId)]);
    return html(paginaDaSaida(n, vista, email), 200, n, sessao.renovar);
  });

  app.post("/painel/encerramento/cancelar", async (c) => {
    const p = await pedido(c, "saida_cancelar");
    if (p instanceof Response) return p;
    return tentar("saida_cancelar", p.renovar, async () => {
      await p.o.saida.cancelar(p.tenantId);
      log?.info({ outcome: "painel_encerramento_cancelado" });
      return json({ ok: true }, 200, p.renovar);
    });
  });

  app.post("/painel/encerramento/gerar", async (c) => {
    const p = await pedido(c, "saida_gerar");
    if (p instanceof Response) return p;
    return tentar("saida_gerar", p.renovar, async () => {
      await p.o.saida.gerar(p.tenantId);
      log?.info({ outcome: "painel_encerramento_nova_geracao" });
      return json({ ok: true }, 200, p.renovar);
    });
  });

  app.post("/painel/encerramento/codigo", async (c) => {
    const p = await pedido(c, "saida_codigo");
    if (p instanceof Response) return p;
    return tentar("saida_codigo", p.renovar, async () => {
      const telefone = await p.r.telefoneDoCaso(p.dono);
      if (telefone === null) return recusar("saida_codigo", "indisponivel", "indisponivel", 503, p.renovar);
      if (!(await p.e.comProvas((provas) => provas.emitirOtp(p.tenantId, telefone))).enviado) return recusar("saida_codigo", "limite", "limite", 429, p.renovar);
      return json({ ok: true }, 200, p.renovar);
    });
  });

  app.post("/painel/encerramento/dados", async (c) => {
    const p = await pedido(c, "saida_dados");
    if (p instanceof Response) return p;
    return tentar("saida_dados", p.renovar, async () => {
      const codigo = p.corpo["codigo"];
      if (typeof codigo !== "string" || !(await p.e.comProvas((provas) => provas.otpConfere(p.tenantId, codigo)))) {
        return recusar("saida_dados", "invalido", "codigo", 422, p.renovar);
      }
      const zip = await p.o.saida.pacote(p.tenantId);
      if (zip === null) return recusar("saida_dados", "nao_encontrado", "nao_encontrado", 404, p.renovar);
      log?.info({ outcome: "painel_encerramento_dados" });
      return new Response(zip, { status: 200, headers: anexo("application/zip", "dados-da-loja.zip", p.renovar) });
    });
  });

  app.get("/painel/encerramento/certificado", async (c) => {
    metricas.pedido("saida_certificado");
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) return recusar("saida_certificado", "sem_sessao", "sessao", 401);
    if (o === undefined) return recusar("saida_certificado", "nao_encontrado", "nao_encontrado", 404, sessao.renovar);
    return tentar("saida_certificado", sessao.renovar, async () => {
      const certificado = await o.saida.certificado(sessao.s.tenantId);
      if (certificado === null) return recusar("saida_certificado", "nao_encontrado", "nao_encontrado", 404, sessao.renovar);
      return new Response(JSON.stringify(certificado, null, 2), {
        status: 200,
        headers: anexo("application/json; charset=utf-8", "certificado-kamba.json", sessao.renovar),
      });
    });
  });

  app.post("/painel/encerramento/certificado", async (c) => {
    const p = await pedido(c, "saida_certificado");
    if (p instanceof Response) return p;
    return tentar("saida_certificado", p.renovar, async () => {
      await p.o.saida.entregue(p.tenantId, "painel");
      log?.info({ outcome: "painel_encerramento_certificado" });
      return json({ ok: true }, 200, p.renovar);
    });
  });

  // No fim: a enumeração do *gate* 6 nomeia cada rota pela última função antes dela.

  /** As barreiras das gravações, por ordem: a sessão, a flag, a origem, o limite por loja e o corpo. */
  async function pedido(c: Parameters<typeof corpoDaReentrada>[0], rota: RotaDaSaida) {
    metricas.pedido(rota);
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) return recusar(rota, "sem_sessao", "sessao", 401);
    const { s, renovar } = sessao;
    if (o === undefined || r === undefined || e === undefined) return recusar(rota, "nao_encontrado", "nao_encontrado", 404, renovar);
    const sitio = c.req.header("sec-fetch-site");
    const corpo = sitio === undefined || sitio === "same-origin" ? await corpoDaReentrada(c) : null;
    if (corpo === null) return recusar(rota, "invalido", "corpo", 400, renovar);
    if ((await o.contadores.anotar(`painel:${rota}:${s.tenantId}`, relogio(), JANELA_DO_LIMITE_MS)) > LIMITE_DA_SAIDA_POR_LOJA) {
      return recusar(rota, "limite", "limite", 429, renovar);
    }
    return { o, r, e, tenantId: s.tenantId, dono: s.dono, corpo, renovar };
  }

  /** Um «não» do lote é 409; um lote que não responde é 503. Só o nome do erro vai ao registo. */
  async function tentar(rota: RotaDaSaida, renovar: Record<string, string>, trabalho: () => Promise<Response>): Promise<Response> {
    try {
      return await trabalho();
    } catch (erro) {
      if (erro instanceof SaidaRecusadaError) return recusar(rota, "conflito", "estado", 409, renovar);
      log?.warn({ outcome: "painel_encerramento_falhou", error_code: erro instanceof Error ? erro.name : "desconhecido" });
      return recusar(rota, "indisponivel", "indisponivel", 503, renovar);
    }
  }

  function anexo(tipo: string, nome: string, renovar: Record<string, string>): Record<string, string> {
    return {
      "content-type": tipo,
      "content-disposition": `attachment; filename="${nome}"`,
      "x-content-type-options": "nosniff",
      "cache-control": "no-store",
      ...renovar,
    };
  }

  function recusar(rota: RotaDaSaida, motivo: MotivoDeErro, erro: string, estado: number, renovar: Record<string, string> = {}) {
    falhou(rota, motivo);
    return json({ erro }, estado, renovar);
  }
}
