/**
 * O número por onde o dono recebe SMS quando o WhatsApp não deixa avisá-lo (KAM-483).
 *
 *     GET   /painel/avisos             a página: o estado, com o número mascarado
 *     POST  /painel/avisos             grava o número e manda-lhe o código
 *     POST  /painel/avisos/confirmar   confere o código; só daí em diante saem SMS
 *     POST  /painel/avisos/retirar     apaga o número, e é assim que se desligam
 *
 * Sem a `KAMBA_AVISOS_POR_SMS` as quatro respondem 404 e o menu não mostra a página. O número
 * nunca volta inteiro na resposta. Pedir e conferir gastam do limite por rede, como a troca de
 * telefone (KAM-211): sem ele, uma sessão mandava SMS a números diferentes até esgotar o
 * orçamento diário dos códigos de todos os registos.
 */

import type { Hono } from "hono";

import type { ContactoPorSms, EstadoDoContacto } from "@kamba/core-ts/avisos";
import { type Contadores, IdentificadorInvalidoError, Telefone } from "@kamba/core-ts/inscricao";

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
import { PROCURAR_O_SMS } from "../procurar_o_sms.ts";

export interface OpcoesDosAvisosPorSms {
  readonly contacto: Pick<ContactoPorSms, "estado" | "pedir" | "confirmar" | "retirar">;
  /** O anel do `pepper_onboarding_ident`: cunha o `Telefone` e a chave da rede. */
  readonly anelDoPepper: readonly [Uint8Array, ...(Uint8Array | null)[]];
  readonly contadores: Pick<Contadores, "anotar">;
  readonly proxiesDeConfianca?: number | undefined;
}

/** O guião da página. **Literal**, pela razão da nota do `./pagina.ts`. */
export const GUIAO_DOS_AVISOS = [
  "async function enviar(caminho, corpo) {",
  "  return fetch(caminho, { method: 'POST', credentials: 'same-origin',",
  "    headers: { 'content-type': 'application/json' }, body: JSON.stringify(corpo) });",
  "}",
  "var textos = { campo: 'Verifique o número: tem de ser um telemóvel de Angola.', codigo: 'O código não está certo, ou já passou o prazo. Pode pedir outro.',",
  "  limite: 'Já pediu várias vezes. Espere um pouco e tente de novo.', sessao: 'A sessão terminou. Entre outra vez.' };",
  "function ligar(id, caminho, ler) {",
  "  var f = document.getElementById(id);",
  "  if (!f) return;",
  "  f.addEventListener('submit', async function (ev) {",
  "    ev.preventDefault();",
  "    var saida = f.querySelector('.saida'), botao = f.querySelector('button');",
  "    if (id === 'retirar' && !window.confirm('Deixar de receber avisos por SMS?')) return;",
  "    botao.disabled = true;",
  "    try {",
  "      var r = await enviar(caminho, ler(f));",
  "      if (r.ok) { location.reload(); return; }",
  "      var j = await r.json().catch(function () { return {}; });",
  "      saida.textContent = textos[j.erro] || 'Não foi possível. Tente de novo daqui a pouco.';",
  "    } catch (e) { saida.textContent = 'Sem ligação. Tente de novo.'; }",
  "    botao.disabled = false;",
  "  });",
  "}",
  "ligar('numero', '/painel/avisos', function (f) { return { telefone: f.elements.telefone.value }; });",
  "ligar('codigo', '/painel/avisos/confirmar', function (f) { return { codigo: f.elements.codigo.value.trim() }; });",
  "ligar('retirar', '/painel/avisos/retirar', function () { return {}; });",
].join("\n");

const FRASES = {
  do_anterior: "O dono desta loja mudou de número, e por isso os SMS para o número de antes pararam. Escreva o número onde os quer receber.",
  ilegivel: "Já não conseguimos ler o número que nos deu. Escreva-o outra vez para voltar a receber SMS.",
  por_provar: "Falta confirmar este número. Escreva o código que lhe mandámos por SMS.",
  provado: "Os avisos por SMS estão ligados.",
  recusado: "O último SMS para este número foi recusado, e por isso parámos. Confirme o número outra vez, ou ponha outro.",
} as const;

export function paginaDosAvisos(n: string, c: EstadoDoContacto): string {
  const numero =
    c.estado === "nenhum"
      ? "<p>Ainda não há nenhum número. Sem ele, não mandamos SMS.</p>"
      : `<div class="cartao">${"numeroMascarado" in c ? `<p>Número: <strong>${escapar(c.numeroMascarado)}</strong></p>` : ""}<p>${FRASES[c.estado]}</p>${
          c.estado === "por_provar"
            ? `<form id="codigo"><label>Código <input name="codigo" inputmode="numeric" autocomplete="one-time-code" pattern="[0-9]{6}" maxlength="6" required></label>
<button type="submit">Confirmar</button> <span class="saida" role="status"></span></form>`
            : ""
        }
<form id="retirar"><button type="submit">Retirar o número</button> <span class="saida" role="status"></span></form></div>`;
  return moldura(
    n,
    "Avisos por SMS",
    `<p>Os avisos da loja chegam-lhe pelo WhatsApp. Quando passam mais de 24 horas sem escrever ao Assistente, o WhatsApp não nos deixa avisá-lo. Se houver pedidos ou pagamentos à sua espera, mandamos então um SMS.</p>
<p>O SMS diz só quantos são, sem nomes nem valores. Mandamos no máximo três por dia, e nenhum entre as 20h e as 8h.</p>
${PROCURAR_O_SMS}
${numero}
<form id="numero" class="cartao"><label>${c.estado === "nenhum" ? "Número de telemóvel" : "Mudar para outro número"} <input name="telefone" type="tel" inputmode="tel" autocomplete="tel" required></label>
<p>Mandamos-lhe um código para confirmar que o número é seu.${c.estado === "provado" ? " Até o confirmar, não recebe SMS." : ""}</p>
<button type="submit">Mandar o código</button> <span class="saida" role="status"></span></form>`,
    `<script nonce="${escapar(n)}">${GUIAO_DOS_AVISOS}</script>`,
  );
}

type RotaDosAvisos = Extract<RotaDoPainel, `avisos_sms_${string}`>;

export function rotasDosAvisosPorSms(app: Hono, { opcoes, log, relogio, metricas, falhou, sessaoDe }: ContextoDoPainel): void {
  const o = opcoes.avisosPorSms;

  app.get("/painel/avisos", async (c) => {
    metricas.pedido("avisos_sms");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("avisos_sms", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    if (o === undefined) {
      falhou("avisos_sms", "nao_encontrado");
      return html(paginaNaoEncontrada(n), 404, n, sessao.renovar);
    }
    return html(paginaDosAvisos(n, await o.contacto.estado(sessao.s.tenantId)), 200, n, sessao.renovar);
  });

  app.post("/painel/avisos", async (c) => {
    const p = await pedido(c, "avisos_sms_pedir");
    if (p instanceof Response) return p;
    let telefone: Telefone;
    try {
      telefone = new Telefone(p.corpo["telefone"], p.o.anelDoPepper);
    } catch (erro) {
      if (!(erro instanceof IdentificadorInvalidoError)) throw erro;
      return recusar("avisos_sms_pedir", "invalido", "campo", 400, p.renovar);
    }
    const r = await p.o.contacto.pedir(p.tenantId, telefone);
    if (!r.enviado) return recusar("avisos_sms_pedir", "limite", "limite", 429, p.renovar);
    log?.info({ outcome: "painel_sms_pedido" });
    return json({ ok: true }, 200, p.renovar);
  });

  app.post("/painel/avisos/confirmar", async (c) => {
    const p = await pedido(c, "avisos_sms_confirmar");
    if (p instanceof Response) return p;
    const codigo = p.corpo["codigo"];
    if (typeof codigo !== "string") return recusar("avisos_sms_confirmar", "invalido", "corpo", 400, p.renovar);
    if ((await p.o.contacto.confirmar(p.tenantId, codigo, new Date(p.emitida * 1000))) !== "acertou") {
      return recusar("avisos_sms_confirmar", "invalido", "codigo", 422, p.renovar);
    }
    log?.info({ outcome: "painel_sms_ligado" });
    return json({ ok: true }, 200, p.renovar);
  });

  app.post("/painel/avisos/retirar", async (c) => {
    const p = await pedido(c, "avisos_sms_retirar");
    if (p instanceof Response) return p;
    await p.o.contacto.retirar(p.tenantId);
    log?.info({ outcome: "painel_sms_desligado" });
    return json({ ok: true }, 200, p.renovar);
  });

  // No fim: a enumeração do *gate* 6 nomeia cada rota pela última função antes dela.

  /** As barreiras das três gravações, por ordem: a sessão, a flag, o limite por rede e o corpo. */
  async function pedido(c: Parameters<typeof corpoDaReentrada>[0] & Parameters<typeof redeDoPedido>[0], rota: RotaDosAvisos) {
    metricas.pedido(rota);
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) return recusar(rota, "sem_sessao", "sessao", 401);
    const { s, renovar } = sessao;
    if (o === undefined) return recusar(rota, "nao_encontrado", "nao_encontrado", 404, renovar);
    // Retirar não gasta do limite: quem quer deixar de receber não espera por uma hora.
    if (rota !== "avisos_sms_retirar") {
      const rede = redeDoPedido(c, o, o.anelDoPepper[0]);
      if ((await o.contadores.anotar(`painel:${rota}:${rede}`, relogio(), JANELA_DO_LIMITE_MS)) > LIMITE_POR_REDE) {
        return recusar(rota, "limite", "limite", 429, renovar);
      }
    }
    const corpo = await corpoDaReentrada(c);
    if (corpo === null) return recusar(rota, "invalido", "corpo", 400, renovar);
    return { o, tenantId: s.tenantId, emitida: s.emitida, corpo, renovar };
  }

  function recusar(rota: RotaDosAvisos, motivo: MotivoDeErro, erro: string, estado: number, renovar: Record<string, string> = {}) {
    falhou(rota, motivo);
    return json({ erro }, estado, renovar);
  }
}
