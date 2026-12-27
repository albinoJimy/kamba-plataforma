/**
 * A página da troca do número do dono (KAM-551), sobre as rotas do KAM-211 e do KAM-223 (`./rotas_conta.ts`).
 *
 * É o `GET /painel/telefone` de um navegador: quem não pede HTML continua a receber o estado em JSON. **A página não decide
 * nada**: a prova de posse e as 72 horas são da `TrocaDeTelefone`. Nenhum número aparece, porque o painel não o tem: a base
 * guarda-o cifrado, e o dono escreve-o outra vez ao lado do código.
 */

import type { VistaDaTroca } from "@kamba/core-ts/dono";

import { dataEmLuanda, escapar, horaEmLuanda, moldura } from "./pagina.ts";
import type { OpcoesDaTroca } from "./rotas_conta.ts";

const quando = (d: Date): string => `${dataEmLuanda(d.toISOString())} às ${horaEmLuanda(d.toISOString())}, hora de Luanda`;

const CAMPO_DO_CODIGO = '<label>Código <input name="codigo" inputmode="numeric" autocomplete="one-time-code" pattern="[0-9]{6}" maxlength="6" required></label>';
const campoDoNumero = (rotulo: string): string =>
  `<label>${rotulo} <input name="telefone" type="tel" inputmode="tel" autocomplete="tel" required></label>`;
const SAIDA = '<p class="saida" role="status"></p>';

/** O que muda, dito antes de pedir (critério 3). */
const O_QUE_MUDA = `<h2>O que muda</h2><ul>
<li>Passa a entrar no painel só com o número novo. O número de agora deixa de receber os códigos.</li>
<li>No WhatsApp, o Assistente passa a tratar o número novo como o do dono.</li>
<li>Os avisos da loja por SMS, se os tiver ligados, passam para o número novo.</li>
<li>Durante um dia, não pode confirmar pagamentos. É uma protecção, para o caso de não ter sido o dono a mudar.</li>
<li>Todas as sessões abertas acabam, também esta. Entra outra vez, com o número novo.</li>
</ul><p><strong>O número da loja no WhatsApp não muda</strong>, e os clientes não dão por nada.</p>`;

const O_QUE_FAZ_A_TROCA = "A sua sessão acaba nesse momento, e entra outra vez com o número novo.";

/** O pedido do número novo e o código dele. `falta` é `true` quando o código já saiu para esta sessão. */
const doNovo = (falta: boolean): string => `<form id="pedir" class="cartao"${falta ? " hidden" : ""}>${campoDoNumero("Número novo")}
<p>Mandamos-lhe um código por SMS, para confirmar que o número é seu.</p>
<button type="submit">Mandar o código</button>${SAIDA}</form>
<form id="confirmar" class="cartao"${falta ? "" : " hidden"}><p>Escreva o código que mandámos para o número novo.</p>${campoDoNumero("Número novo")}${CAMPO_DO_CODIGO}
<button type="submit">Confirmar</button> <button type="button" data-voltar="pedir">Pedir outro código</button>${SAIDA}</form>`;

const cancelar = (texto: string): string => `<form id="cancelar"><button type="submit">${texto}</button>${SAIDA}</form>`;

const DO_ANTIGO = `<h2>Ainda tem o número de agora?</h2><p>Então não precisa de esperar. Mandamos um código para esse número, e a troca faz-se logo. ${O_QUE_FAZ_A_TROCA}</p>
<form id="pedir-antigo" class="cartao">${campoDoNumero("Número de agora")}<button type="submit">Mandar o código</button>${SAIDA}</form>
<form id="confirmar-antigo" class="cartao" hidden><p>Escreva o código que mandámos para o número de agora.</p>${campoDoNumero("Número de agora")}${CAMPO_DO_CODIGO}
<button type="submit">Mudar o número já</button> <button type="button" data-voltar="pedir-antigo">Pedir outro código</button>${SAIDA}</form>`;

function oPonto(troca: VistaDaTroca | null, agora: Date): string {
  if (troca === null) {
    return `<p>É o número com que entra no painel e com que fala com o Assistente no WhatsApp.</p>${O_QUE_MUDA}
<h2>Mudar o número</h2><p>Depois de confirmar o código, a troca espera 72 horas. Se ainda tiver o número de agora, pode dispensar essa espera.</p>${doNovo(false)}`;
  }
  if (troca.estado === "pedida") {
    const ate = `até às ${horaEmLuanda(troca.prazo.toISOString())}, hora de Luanda`;
    return troca.daqui
      ? `<p>Falta confirmar o número novo. O pedido vale ${ate}.</p>${doNovo(true)}${cancelar("Desistir da troca")}`
      : `<p class="aviso">Pediram para mudar o número do dono, noutro telemóvel ou computador, e falta escrever o código. Só lá se pode escrever, ${ate}.</p>
<p>Se não foi o dono que pediu, cancele.</p>${cancelar("Cancelar a troca")}`;
  }
  const pronta = troca.prazo.getTime() <= agora.getTime();
  return `<div class="cartao"><p class="aviso">${
    pronta ? "As 72 horas passaram. Já pode mudar para o número novo." : `O número novo está confirmado. A troca pode concluir-se a partir de ${quando(troca.prazo)}.`
  }</p>${
    pronta
      ? `<form id="concluir"><p>${O_QUE_FAZ_A_TROCA}</p><button type="submit">Mudar o número agora</button>${SAIDA}</form>`
      : "<p>A troca não se faz sozinha: volte a esta página nessa altura. Até lá, entra com o número de agora.</p>"
  }
<p>Se não foi o dono que pediu, cancele já.</p>${cancelar("Cancelar a troca")}</div>${pronta ? "" : DO_ANTIGO}${O_QUE_MUDA}`;
}

/** O guião da página. **Literal**, pela razão da nota do `./pagina.ts`. */
export const GUIAO_DO_TELEFONE = [
  "var RECARREGUE = ' Recarregue a página para ver em que ponto está.';",
  "var textos = {",
  "  campo: 'Verifique o número: tem de ser um telemóvel de Angola.',",
  "  codigo: 'O código não está certo, já passou o prazo, ou não é o deste número. Verifique os dois. Se não der, peça outro código.',",
  "  limite: 'Já pediu há pouco. Espere um minuto e tente outra vez. Se continuar, tente daqui a uma hora.',",
  "  ocupado: 'Esta loja já tem uma troca à espera.' + RECARREGUE,",
  "  sem_troca: 'Esta troca já não está à espera.' + RECARREGUE,",
  "  cedo: 'Ainda não passaram as 72 horas.' + RECARREGUE,",
  "  fase: 'Só pode mudar o número com a loja aberta. Fale com a KAMBÁ.',",
  "  sessao: 'A sessão terminou. Recarregue a página e entre outra vez.' };",
  "function por(id) { return document.getElementById(id); }",
  "function ligar(id, caminho, corpo, feito) {",
  "  var f = por(id);",
  "  if (!f) return;",
  "  f.addEventListener('submit', async function (ev) {",
  "    ev.preventDefault();",
  "    var saida = f.querySelector('.saida'), botao = f.querySelector('button[type=submit]');",
  "    botao.disabled = true;",
  "    saida.textContent = 'Um momento...';",
  "    try {",
  "      var r = await fetch(caminho, { method: 'POST', credentials: 'same-origin',",
  "        headers: { 'content-type': 'application/json' }, body: JSON.stringify(corpo(f.elements)) });",
  "      var j = await r.json().catch(function () { return {}; });",
  "      saida.textContent = r.ok ? '' : id === 'pedir-antigo' && j.erro === 'campo'",
  "        ? 'Verifique o número: é o telemóvel que o dono usa hoje, e não o novo.' : textos[j.erro] || 'Algo falhou a meio.' + RECARREGUE;",
  "      if (r.ok) feito(j, f);",
  "    } catch (e) { saida.textContent = 'Sem ligação.' + RECARREGUE; }",
  "    botao.disabled = false;",
  "  });",
  "}",
  "function recarregar() { location.reload(); }",
  "function mudou(j) {",
  "  if (j.estado !== 'feita') { recarregar(); return; }",
  "  por('ponto').hidden = true; por('feita').hidden = false; por('feita').focus();",
  "}",
  "function trocar(de, para) {",
  "  por(para).elements.telefone.value = por(de).elements.telefone.value;",
  "  por(de).hidden = true; por(para).hidden = false;",
  "}",
  "function oCodigo(para) { return function (j, f) { trocar(f.id, para); por(para).elements.codigo.value = ''; por(para).elements.codigo.focus(); }; }",
  "function numero(qual) { return function (e) { return { telefone: e.telefone.value, numero: qual, codigo: e.codigo ? e.codigo.value.trim() : undefined }; }; }",
  "function nada() { return {}; }",
  "ligar('pedir', '/painel/telefone', numero('novo'), oCodigo('confirmar'));",
  "ligar('confirmar', '/painel/telefone/verificar', numero('novo'), mudou);",
  "ligar('pedir-antigo', '/painel/telefone', numero('antigo'), oCodigo('confirmar-antigo'));",
  "ligar('confirmar-antigo', '/painel/telefone/verificar', numero('antigo'), mudou);",
  "ligar('concluir', '/painel/telefone/concluir', nada, mudou);",
  "ligar('cancelar', '/painel/telefone/cancelar', nada, recarregar);",
  "document.querySelectorAll('button[data-voltar]').forEach(function (b) {",
  "  b.addEventListener('click', function () { trocar(b.form.id, b.dataset.voltar); b.form.querySelector('.saida').textContent = ''; });",
  "});",
].join("\n");

/** `troca` é `undefined` com a loja por abrir: a troca só existe na fase `activo`. */
export function paginaDoTelefone(n: string, troca: VistaDaTroca | null | undefined, agora: Date): string {
  if (troca === undefined) {
    return moldura(n, "Número do dono", "<p>Pode mudar o número do dono depois de a loja abrir. Se precisar de o mudar antes, fale com a KAMBÁ.</p>");
  }
  return moldura(
    n,
    "Número do dono",
    `<div id="ponto">${oPonto(troca, agora)}</div>
<div id="feita" class="cartao" tabindex="-1" role="status" hidden><p><strong>O número mudou.</strong> A sua sessão acabou. Entre outra vez, com o número novo.</p><p><a href="/painel/produtos">Entrar com o número novo</a></p></div>`,
    `<script nonce="${escapar(n)}">${GUIAO_DO_TELEFONE}</script>`,
  );
}

/** A faixa das páginas por onde se entra: um dono que não pediu a troca vê-a, e cancela-a. */
export async function faixaDaTroca(
  t: OpcoesDaTroca | undefined,
  tenantId: string,
  agora: Date,
  falhou: (erro: unknown) => void,
): Promise<string> {
  if (t === undefined) return "";
  try {
    const troca = await t.troca.estado(tenantId);
    if (troca?.estado !== "pendente") return "";
    const ponto = troca.prazo.getTime() <= agora.getTime() ? "Já pode concluir-se." : `Pode concluir-se a partir de ${quando(troca.prazo)}.`;
    return `<p class="aviso" data-troca="pendente">Pediram para mudar o número do dono desta loja. ${ponto} <a href="/painel/telefone">Ver a troca, ou cancelá-la se não foi o dono que pediu.</a></p>`;
  } catch (erro) {
    falhou(erro);
    return '<p class="aviso">Não foi possível ver se há uma troca do número do dono à espera. Recarregue a página.</p>';
  }
}
