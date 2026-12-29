/**
 * O email por onde o dono recebe o código de entrada quando o SMS não aparece (KAM-580).
 *
 *     GET   /painel/email             a página: o estado, com o email mascarado
 *     POST  /painel/email/codigo      manda um código por SMS ao número do dono
 *     POST  /painel/email             confere esse código, grava o email e manda-lhe outro
 *     POST  /painel/email/confirmar   confere o código do email; só daí em diante serve para entrar
 *     POST  /painel/email/retirar     apaga o email
 *
 * Sem a `KAMBA_CODIGO_POR_EMAIL` as cinco respondem 404, e a entrada não mostra o botão. O email nunca volta inteiro.
 *
 * **O código do SMS vem primeiro, e no mesmo pedido que o email.** Sem ele, um *cookie* roubado punha o email de quem o roubou
 * e ficava com uma porta para sempre. Em pedidos separados, quem tivesse o *cookie* trocava o email entre os dois, e o dono
 * confirmava com o código dele um email que não era o seu.
 */

import type { Hono } from "hono";

import type { EmailDoDono, EstadoDoEmail } from "@kamba/core-ts/avisos";
import { type Contadores, Email, IdentificadorInvalidoError } from "@kamba/core-ts/inscricao";

import { PROCURAR_O_SMS } from "../procurar_o_sms.ts";
import type { MotivoDeErro, RotaDoPainel } from "./metricas.ts";
import { escapar, moldura, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";
import {
  corpoDaReentrada,
  html,
  JANELA_DO_LIMITE_MS,
  json,
  LIMITE_POR_REDE,
  nonce,
  redeDoPedido,
  type ContextoDoPainel,
} from "./rotas_comum.ts";

export interface OpcoesDoEmailDeEntrada {
  readonly contacto: Pick<EmailDoDono, "estado" | "podePedir" | "pedir" | "confirmar" | "retirar" | "mandarEntrada" | "verificarEntrada">;
  /** O *pepper* da inscrição: a chave da rede. */
  readonly pepper: Uint8Array;
  readonly contadores: Pick<Contadores, "anotar">;
  readonly proxiesDeConfianca?: number | undefined;
}

/** O guião da página. **Literal**, pela razão da nota do `./pagina.ts`. */
export const GUIAO_DO_EMAIL = [
  "var textos = { campo: 'Verifique o email.', codigo: 'O código não está certo, ou já passou o prazo. Peça outro.',",
  "  limite: 'Já pediu várias vezes. Espere uns minutos e peça outro código.', sessao: 'A sessão terminou. Entre outra vez.',",
  "  envio: 'Não conseguimos mandar o email. Peça outro código por SMS e tente de novo.' };",
  "function ligar(id, caminho, ler, feito) {",
  "  var f = document.getElementById(id);",
  "  if (!f) return;",
  "  f.addEventListener('submit', async function (ev) {",
  "    ev.preventDefault();",
  "    var saida = f.querySelector('.saida'), botao = f.querySelector('button');",
  "    if (id === 'retirar' && !window.confirm('Retirar este email? Deixa de poder entrar por ele.')) return;",
  "    botao.disabled = true;",
  "    try {",
  "      var r = await fetch(caminho, { method: 'POST', credentials: 'same-origin',",
  "        headers: { 'content-type': 'application/json' }, body: JSON.stringify(ler(f)) });",
  "      if (r.ok) { feito(saida); botao.disabled = false; return; }",
  "      var j = await r.json().catch(function () { return {}; });",
  "      saida.textContent = textos[j.erro] || 'Não foi possível. Tente de novo daqui a pouco.';",
  "    } catch (e) { saida.textContent = 'Sem ligação. Tente de novo.'; }",
  "    botao.disabled = false;",
  "  });",
  "}",
  "function recarregar() { location.reload(); }",
  "ligar('pedir', '/painel/email/codigo', function () { return {}; }, function (saida) {",
  "  document.getElementById('email').hidden = false; saida.textContent = 'Mandámos um SMS para o número do dono.'; });",
  "ligar('email', '/painel/email', function (f) { return { email: f.elements.email.value, codigo: f.elements.codigo.value.trim() }; }, recarregar);",
  "ligar('confirmar', '/painel/email/confirmar', function (f) { return { codigo: f.elements.codigo.value.trim() }; }, recarregar);",
  "ligar('retirar', '/painel/email/retirar', function () { return {}; }, recarregar);",
].join("\n");

const FRASES = {
  do_anterior: "O dono desta loja mudou de número, e por isso o email de antes deixou de servir para entrar. Ponha-o outra vez.",
  ilegivel: "Já não conseguimos ler o email que nos deu. Escreva-o outra vez.",
  por_provar: "Falta confirmar este email. Escreva o código que lhe mandámos para lá. Se não o vir, procure na pasta de spam.",
  provado: "Se o SMS não aparecer, pode receber neste email o código para entrar.",
} as const;

const CAMPO_DO_CODIGO = 'name="codigo" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" required';

export function paginaDoEmail(n: string, e: EstadoDoEmail): string {
  const actual =
    e.estado === "nenhum"
      ? "<p>Ainda não há nenhum email. Sem ele, só entra com o código que chega por SMS.</p>"
      : `<div class="cartao">${"emailMascarado" in e ? `<p>Email: <strong>${escapar(e.emailMascarado)}</strong></p>` : ""}<p>${FRASES[e.estado]}</p>${
          e.estado === "por_provar"
            ? `<form id="confirmar"><label>Código do email <input ${CAMPO_DO_CODIGO} autocomplete="off"></label>
<button type="submit">Confirmar</button> <span class="saida" role="status"></span></form>`
            : ""
        }
<form id="retirar"><button type="submit">Retirar o email</button> <span class="saida" role="status"></span></form></div>`;
  return moldura(
    n,
    "Email para entrar",
    `<p>O código para entrar no painel chega por SMS. Alguns telefones escondem esse SMS, e por isso pode também recebê-lo por email.</p>
<p>Quem abrir este email consegue entrar no painel da loja. Use um que só o senhor ou a senhora abra. Retirar o email não fecha as sessões já abertas.</p>
${actual}
<div class="cartao"><p>${e.estado === "nenhum" ? "Para pôr um email," : "Para mudar de email,"} mandamos primeiro um código por SMS ao número do dono.${
      e.estado === "provado" ? " O email de agora deixa de servir até confirmar o novo." : ""
    }</p>
${PROCURAR_O_SMS}
<form id="pedir"><button type="submit">Mandar o código por SMS</button> <span class="saida" role="status"></span></form>
<form id="email" hidden><label>Código do SMS <input ${CAMPO_DO_CODIGO} autocomplete="one-time-code"></label>
<label>Email <input name="email" type="email" autocomplete="email" maxlength="254" required></label>
<button type="submit">Guardar o email</button> <span class="saida" role="status"></span></form></div>`,
    `<script nonce="${escapar(n)}">${GUIAO_DO_EMAIL}</script>`,
  );
}

type RotaDoEmail = Extract<RotaDoPainel, "email" | `email_${string}`>;

export function rotasDoEmailDeEntrada(app: Hono, { opcoes, log, relogio, metricas, falhou, sessaoDe }: ContextoDoPainel): void {
  const o = opcoes.emailDeEntrada;
  const r = opcoes.reentrada;

  app.get("/painel/email", async (c) => {
    metricas.pedido("email");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("email", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    if (o === undefined) {
      falhou("email", "nao_encontrado");
      return html(paginaNaoEncontrada(n), 404, n, sessao.renovar);
    }
    return html(paginaDoEmail(n, await o.contacto.estado(sessao.s.tenantId)), 200, n, sessao.renovar);
  });

  app.post("/painel/email/codigo", async (c) => {
    const p = await pedido(c, "email_codigo");
    if (p instanceof Response) return p;
    const telefone = await p.r.telefoneDoCaso(p.dono);
    if (telefone === null) return recusar("email_codigo", "indisponivel", "indisponivel", 503, p.renovar);
    const e = await p.r.otp.enviar(p.dono, telefone);
    if (!e.enviado) return recusar("email_codigo", "limite", "limite", 429, p.renovar);
    return json({ ok: true }, 200, p.renovar);
  });

  app.post("/painel/email", async (c) => {
    const p = await pedido(c, "email_pedir");
    if (p instanceof Response) return p;
    // O email antes do código: um engano a escrevê-lo não gasta o do SMS.
    let email: Email;
    try {
      email = new Email(p.corpo["email"]);
    } catch (erro) {
      if (!(erro instanceof IdentificadorInvalidoError)) throw erro;
      return recusar("email_pedir", "invalido", "campo", 400, p.renovar);
    }
    const telefone = await p.r.telefoneDoCaso(p.dono);
    if (telefone === null) return recusar("email_pedir", "indisponivel", "indisponivel", 503, p.renovar);
    // O limite também: um código certo não se gasta num pedido que não pode sair.
    if (!(await p.o.contacto.podePedir(p.tenantId, telefone))) return recusar("email_pedir", "limite", "limite", 429, p.renovar);
    if ((await p.r.otp.verificar(p.dono, p.corpo["codigo"])) !== "acertou") {
      return recusar("email_pedir", "invalido", "codigo", 422, p.renovar);
    }
    try {
      if (!(await p.o.contacto.pedir(p.tenantId, telefone, email)).enviado) return recusar("email_pedir", "limite", "limite", 429, p.renovar);
    } catch (erro) {
      log?.excepcao(erro, "painel_email_falhou");
      return recusar("email_pedir", "indisponivel", "envio", 503, p.renovar);
    }
    log?.info({ outcome: "painel_email_pedido" });
    return json({ ok: true }, 200, p.renovar);
  });

  app.post("/painel/email/confirmar", async (c) => {
    const p = await pedido(c, "email_confirmar");
    if (p instanceof Response) return p;
    const codigo = p.corpo["codigo"];
    if (typeof codigo !== "string") return recusar("email_confirmar", "invalido", "corpo", 400, p.renovar);
    if ((await p.o.contacto.confirmar(p.tenantId, codigo, new Date(p.emitida * 1000))) !== "acertou") {
      return recusar("email_confirmar", "invalido", "codigo", 422, p.renovar);
    }
    log?.info({ outcome: "painel_email_ligado" });
    return json({ ok: true }, 200, p.renovar);
  });

  app.post("/painel/email/retirar", async (c) => {
    const p = await pedido(c, "email_retirar");
    if (p instanceof Response) return p;
    await p.o.contacto.retirar(p.tenantId);
    log?.info({ outcome: "painel_email_desligado" });
    return json({ ok: true }, 200, p.renovar);
  });

  // No fim: a enumeração do *gate* 6 nomeia cada rota pela última função antes dela.

  /** As barreiras das quatro gravações, por ordem: a sessão, a flag, o limite por rede e o corpo. */
  async function pedido(c: Parameters<typeof corpoDaReentrada>[0] & Parameters<typeof redeDoPedido>[0], rota: RotaDoEmail) {
    metricas.pedido(rota);
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) return recusar(rota, "sem_sessao", "sessao", 401);
    const { s, renovar } = sessao;
    if (o === undefined || r === undefined) return recusar(rota, "nao_encontrado", "nao_encontrado", 404, renovar);
    // Retirar não gasta do limite: quem quer fechar esta porta não espera por uma hora.
    if (rota !== "email_retirar") {
      if ((await o.contadores.anotar(`painel:${rota}:${redeDoPedido(c, o, o.pepper)}`, relogio(), JANELA_DO_LIMITE_MS)) > LIMITE_POR_REDE) {
        return recusar(rota, "limite", "limite", 429, renovar);
      }
    }
    const corpo = await corpoDaReentrada(c);
    if (corpo === null) return recusar(rota, "invalido", "corpo", 400, renovar);
    return { o, r, tenantId: s.tenantId, dono: s.dono, emitida: s.emitida, corpo, renovar };
  }

  function recusar(rota: RotaDoEmail, motivo: MotivoDeErro, erro: string, estado: number, renovar: Record<string, string> = {}) {
    falhou(rota, motivo);
    return json({ erro }, estado, renovar);
  }
}
