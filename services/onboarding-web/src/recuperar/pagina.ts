/**
 * A página do dono que perdeu o telemóvel (KAM-556). O guião é literal, e a página não sabe nada: nem a loja, nem se há pedido.
 *
 * As duas metades ficam só nos campos: não vão no endereço nem se guardam no aparelho, que pode ser emprestado.
 */

import { TTL_MINUTOS } from "@kamba/core-ts/inscricao";

import { pagina } from "../documentos/pagina.ts";
import { PROCURAR_O_SMS } from "../procurar_o_sms.ts";

const GUIAO = `
const f = document.getElementById("pedir");
const g = document.getElementById("confirmar");
const ponto = document.getElementById("ponto");
const aviso = document.getElementById("estado");
const SEM_RESPOSTA = "Não conseguimos falar com a KAMBÁ. Confirme a sua ligação à Internet e tente outra vez.";
const RECUSAS = {
  metades: "O código não está certo, ou já não serve. Confirme as duas partes. Se estiverem certas, fale com a KAMBÁ.",
  codigo: "O código do SMS não está certo, ou já passou do prazo. Confirme-o, ou peça outro.",
  cancelada: "Alguém cancelou esta mudança no painel da loja, e o código já não serve. Fale já com a KAMBÁ.",
  novo: "Esse não é o número que confirmou por SMS. Escreva o número novo que confirmou nessa altura.",
  limite: "Fez vários pedidos seguidos. Espere um minuto e tente outra vez. Se continuar, tente daqui a uma hora, ou amanhã.",
  campo: "Verifique o número novo: tem de ser um telemóvel de Angola.",
  indisponivel: "Agora não foi possível continuar. Se esperava um código por SMS, ele não saiu. Tente outra vez daqui a uns minutos.",
};
const quando = (iso) => new Date(iso).toLocaleString("pt-PT", { timeZone: "Africa/Luanda", dateStyle: "short", timeStyle: "short" });

function mostrar(j) {
  aviso.textContent = "";
  g.hidden = j.estado !== "codigo";
  f.hidden = true;
  if (j.estado === "codigo") { g.elements.codigo.value = ""; g.elements.codigo.focus(); return; }
  document.getElementById("entrar").hidden = j.estado !== "feita";
  document.getElementById("guardar").hidden = j.estado === "feita";
  document.getElementById("oque").textContent = j.estado === "feita"
    ? "O número mudou. Já pode entrar no painel com o número novo."
    : j.prazo === null
      ? "O número novo está confirmado, mas ainda não conseguimos avisar o número antigo. As 72 horas só contam depois disso. Volte a esta página amanhã. Se continuar assim, fale com a KAMBÁ."
      : "O número novo está confirmado, e avisámos o número antigo. Volte a esta página a partir de " + quando(j.prazo) + ", hora de Luanda. A mudança não se faz sozinha.";
  ponto.hidden = false;
  ponto.focus();
}

async function mandar(form, comCodigo) {
  const botao = form.querySelector("button[type=submit]");
  botao.disabled = true;
  aviso.textContent = "Um momento...";
  const corpo = { metade_1: f.elements.metade_1.value, metade_2: f.elements.metade_2.value, telefone: f.elements.telefone.value };
  if (comCodigo) corpo.codigo = g.elements.codigo.value.trim();
  try {
    const r = await fetch("/api/recuperar", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(corpo) });
    const j = await r.json().catch(() => ({}));
    if (r.ok) mostrar(j); else aviso.textContent = RECUSAS[j.erro] || SEM_RESPOSTA;
  } catch { aviso.textContent = SEM_RESPOSTA; }
  botao.disabled = false;
}

f.addEventListener("submit", (ev) => { ev.preventDefault(); void mandar(f, false); });
g.addEventListener("submit", (ev) => { ev.preventDefault(); void mandar(g, true); });
document.getElementById("outro").addEventListener("click", () => { g.hidden = true; f.hidden = false; aviso.textContent = ""; });
`.trim();

const metade = (n: 1 | 2, rotulo: string): string =>
  `<label for="metade_${n}">${rotulo}</label>
<input id="metade_${n}" name="metade_${n}" required maxlength="24" autocomplete="off" autocapitalize="characters" spellcheck="false" placeholder="XXXX-XXXX-XXXX">`;

/** O `nonce` é hexadecimal, cunhado pela rota. */
export function paginaDaRecuperacao(nonce: string): string {
  return pagina(
    "KAMBÁ: voltar à sua loja",
    nonce,
    `<h1>Voltar à sua loja com um número novo</h1>
<p>Esta página serve a quem perdeu o telemóvel e já falou com duas pessoas da KAMBÁ. Cada uma deu-lhe uma parte do código.</p>
<p class="aviso">Peça primeiro à sua operadora que bloqueie o cartão antigo. Quem o tiver ainda pode cancelar esta mudança.</p>
<form id="pedir" method="post" action="/api/recuperar">
${metade(1, "Primeira parte do código")}
${metade(2, "Segunda parte do código")}
<label for="telefone">Número novo</label>
<input id="telefone" name="telefone" type="tel" required inputmode="tel" maxlength="32" autocomplete="tel">
<p><button type="submit">Continuar</button></p>
</form>
<form id="confirmar" method="post" action="/api/recuperar" hidden>
<p>Mandámos um código por SMS para o número novo. Vale ${String(TTL_MINUTOS)} minutos.</p>
${PROCURAR_O_SMS}
<label for="codigo">Código recebido por SMS</label>
<input id="codigo" name="codigo" required inputmode="numeric" pattern="[0-9]{6}" maxlength="6" autocomplete="one-time-code">
<p><button type="submit">Confirmar</button> <button id="outro" type="button">Pedir outro código</button></p>
</form>
<div id="ponto" tabindex="-1" role="status" hidden>
<p id="oque"></p>
<p id="guardar"><strong>Guarde as duas partes do código.</strong> Vai precisar delas, e do número novo, quando voltar. Não as dê a ninguém: a KAMBÁ nunca lhas pede.</p>
<p id="entrar" hidden><a href="/painel/entrar">Entrar no painel</a></p>
</div>
<p id="estado" role="status"></p>
<p>Depois da mudança só o número novo entra no painel, e durante um dia não pode confirmar pagamentos. O número da loja no
WhatsApp não muda.</p>`,
    GUIAO,
  );
}
