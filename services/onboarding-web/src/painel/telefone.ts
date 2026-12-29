/**
 * A página da troca do número do dono (KAM-551), sobre as rotas do KAM-211 e do KAM-223 (`./rotas_conta.ts`).
 *
 * É o `GET /painel/telefone` de um navegador: quem não pede HTML continua a receber o estado em JSON. **A página não decide
 * nada**: a prova de posse e as 72 horas são da `TrocaDeTelefone`. Nenhum número aparece, porque o painel não o tem: a base
 * guarda-o cifrado, e o dono escreve-o outra vez ao lado do código.
 */

import type { VistaDaTroca } from "@kamba/core-ts/dono";

import { TTL_MINUTOS } from "@kamba/core-ts/inscricao";

import { dataEmLuanda, escapar, horaEmLuanda, moldura } from "./pagina.ts";
import type { OpcoesDaTroca } from "./rotas_conta.ts";
import { PROCURAR_O_SMS } from "../procurar_o_sms.ts";

const quando = (d: Date): string => `${dataEmLuanda(d.toISOString())} às ${horaEmLuanda(d.toISOString())}, hora de Luanda`;

const CAMPO_DO_CODIGO = '<label>Código <input name="codigo" inputmode="numeric" autocomplete="one-time-code" pattern="[0-9]{6}" maxlength="6" required></label>';
const campoDoNumero = (rotulo: string, nome = "telefone"): string =>
  `<label>${rotulo} <input name="${nome}" type="tel" inputmode="tel" autocomplete="tel" required></label>`;
/** Com `post`, um formulário enviado antes de o guião chegar não põe o número nem o código no endereço. */
const formulario = (id: string, caminho: string, atributos = ' class="cartao"'): string =>
  `<form id="${id}" method="post" action="/painel/telefone${caminho}"${atributos}>`;
const VALIDADE = `O código vale ${String(TTL_MINUTOS)} minutos. Se passar, peça outro.`;
const SAIDA = '<p class="saida" role="status"></p>';

/** O que muda, dito antes de pedir (critério 3). */
const O_QUE_MUDA = `<h2>O que muda</h2><ul>
<li>Passa a entrar no painel só com o número novo. O número de agora deixa de receber os códigos.</li>
<li>Se fala com o Assistente pelo WhatsApp, passa a falar com o número novo.</li>
<li>Os avisos da loja por SMS, se os tiver ligados, passam para o número novo.</li>
<li>Durante um dia, não pode confirmar pagamentos. É uma protecção, para o caso de não ter sido o dono a mudar.</li>
<li>Todas as sessões abertas acabam, também esta. Entra outra vez, com o número novo.</li>
</ul><p><strong>O número da loja no WhatsApp não muda</strong>, e os clientes não dão por nada.</p>`;

const O_QUE_FAZ_A_TROCA = "A sua sessão acaba nesse momento, e entra outra vez com o número novo.";

/** O pedido do número novo e o código dele. `falta` é `true` quando o código já saiu para esta sessão. */
const doNovo = (falta: boolean): string => `${formulario("pedir", "", ` class="cartao"${falta ? " hidden" : ""}`)}${campoDoNumero("Número novo")}
<p>Mandamos-lhe um código por SMS, para confirmar que o número é seu.</p>
<button type="submit">Mandar o código</button>${SAIDA}</form>
${formulario("confirmar", "/verificar", ` class="cartao"${falta ? "" : " hidden"}`)}<p>Escreva o código que mandámos para o número novo. ${VALIDADE}</p>${PROCURAR_O_SMS}${campoDoNumero("Número novo")}${CAMPO_DO_CODIGO}
<button type="submit">Confirmar</button> <button type="button" data-ir="pedir">Pedir outro código</button>${SAIDA}</form>`;

const cancelar = (texto: string): string => `${formulario("cancelar", "/cancelar", "")}<button type="submit">${texto}</button>${SAIDA}</form>`;

const DO_ANTIGO = `<h2>Ainda tem o número de agora?</h2><p>Então não precisa de esperar. Mandamos um código para esse número, e a troca faz-se logo. ${O_QUE_FAZ_A_TROCA}</p>
${formulario("pedir-antigo", "")}${campoDoNumero("Número de agora")}<button type="submit">Mandar o código</button> <button type="button" data-ir="confirmar-antigo">Já tenho o código</button>${SAIDA}</form>
${formulario("confirmar-antigo", "/verificar", ' class="cartao" hidden')}<p>Escreva o código que mandámos para o número de agora. ${VALIDADE}</p>${PROCURAR_O_SMS}${campoDoNumero("Número de agora")}${campoDoNumero("Número novo", "novo")}${CAMPO_DO_CODIGO}
<button type="submit">Mudar o número já</button> <button type="button" data-ir="pedir-antigo">Pedir outro código</button>${SAIDA}</form>`;

function oPonto(troca: VistaDaTroca | null, agora: Date): string {
  if (troca === null) {
    return `<p>É o número com que entra no painel.</p>${O_QUE_MUDA}
<h2>Mudar o número</h2><p>Depois de confirmar o código, a troca espera 72 horas. Se ainda tiver o número de agora, pode dispensar essa espera.</p>${doNovo(false)}`;
  }
  if (troca.estado === "pedida") {
    return troca.daqui
      ? `<p>Falta confirmar o número novo.</p>${doNovo(true)}${cancelar("Desistir da troca")}`
      : `<p class="aviso">Pediram para mudar o número do dono, noutra sessão, e falta escrever o código. Só nessa sessão se pode escrever.</p>
<p>Se não foi o dono que pediu, cancele. Se foi, e já não tem essa sessão aberta, cancele também, e peça outra vez aqui.</p>${cancelar("Cancelar a troca")}`;
  }
  if (troca.daKamba) {
    return `<div class="cartao"><p class="aviso">Duas pessoas da KAMBÁ confirmaram quem disse ser o dono desta loja e ter perdido o telemóvel, e está à espera a mudança para um número novo.</p>
<p>Se é o dono e não pediu isto, cancele já, e fale com a KAMBÁ. Se pediu, volte com as duas partes do código à página que a KAMBÁ lhe deu.</p>${cancelar("Cancelar a mudança")}</div>${O_QUE_MUDA}`;
  }
  const pronta = troca.prazo.getTime() <= agora.getTime();
  return `<div class="cartao"><p class="aviso">${
    pronta ? "As 72 horas passaram. Já pode mudar para o número novo." : `O número novo está confirmado. A troca pode concluir-se a partir de ${quando(troca.prazo)}.`
  }</p>${
    pronta
      ? `${formulario("concluir", "/concluir", "")}<p>Escreva o número novo, para sabermos que é o seu. ${O_QUE_FAZ_A_TROCA}</p>${campoDoNumero("Número novo")}<button type="submit">Mudar o número agora</button>${SAIDA}</form>`
      : "<p>A troca não se faz sozinha: volte a esta página nessa altura. Até lá, entra com o número de agora.</p><p><strong>Se já não tem o número de agora, não carregue em «Sair».</strong> Sem esta sessão não consegue voltar para concluir a troca, e tem de falar com a KAMBÁ.</p>"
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
  "  muitas: 'Muitas tentativas. Espere uma hora sem tentar, ou fale com a KAMBÁ.',",
  "  ocupado: 'Esta loja já tem uma troca à espera.' + RECARREGUE,",
  "  sem_troca: 'Esta troca já não está à espera.' + RECARREGUE,",
  "  cedo: 'Ainda não passaram as 72 horas.' + RECARREGUE,",
  "  fase: 'Só pode mudar o número com a loja aberta. Fale com a KAMBÁ.',",
  "  novo: 'O número novo que escreveu não é o que está à espera. Verifique-o. Se está certo, outra pessoa pediu esta troca: cancele-a já, e fale com a KAMBÁ.',",
  "  sessao: 'A sessão terminou. Recarregue a página e entre outra vez.' };",
  "var SE_JA_MUDOU = ' Se o número já tiver mudado, entre com o novo.';",
  "function oErro(id, erro) {",
  "  if (id === 'pedir-antigo' && erro === 'campo') return 'Verifique o número: é o telemóvel que o dono usa hoje, e não o novo.';",
  "  if (id === 'confirmar-antigo' && erro === 'codigo') return textos.codigo + ' O número de agora é aquele com que entra hoje no painel.';",
  "  if (erro === 'limite' && id.indexOf('pedir') !== 0) return textos.muitas;",
  "  if (erro === 'indisponivel' && id.indexOf('pedir') === 0) return 'Agora não conseguimos enviar códigos por SMS. Tente mais tarde, ou fale com a KAMBÁ.';",
  "  if (erro === 'sessao' && muda(id)) return textos.sessao + SE_JA_MUDOU;",
  "  return textos[erro] || 'Algo falhou a meio.' + RECARREGUE;",
  "}",
  "function muda(id) { return id === 'concluir' || id === 'confirmar-antigo'; }",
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
  "      saida.textContent = r.ok ? '' : oErro(id, j.erro);",
  "      if (r.ok) feito(j, f);",
  "    } catch (e) { saida.textContent = 'Sem ligação.' + RECARREGUE + (muda(id) ? SE_JA_MUDOU : ''); }",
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
  "function numero(qual) { return function (e) { return { telefone: e.telefone.value, numero: qual, codigo: e.codigo ? e.codigo.value.trim() : undefined, novo: e.novo ? e.novo.value : undefined }; }; }",
  "function nada() { return {}; }",
  "ligar('pedir', '/painel/telefone', numero('novo'), oCodigo('confirmar'));",
  "ligar('confirmar', '/painel/telefone/verificar', numero('novo'), mudou);",
  "ligar('pedir-antigo', '/painel/telefone', numero('antigo'), oCodigo('confirmar-antigo'));",
  "ligar('confirmar-antigo', '/painel/telefone/verificar', numero('antigo'), mudou);",
  "ligar('concluir', '/painel/telefone/concluir', numero('novo'), mudou);",
  "ligar('cancelar', '/painel/telefone/cancelar', nada, recarregar);",
  "document.querySelectorAll('button[data-ir]').forEach(function (b) {",
  "  b.addEventListener('click', function () { trocar(b.form.id, b.dataset.ir); b.form.querySelector('.saida').textContent = ''; });",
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
    const ponto = troca.daKamba ? "" : troca.prazo.getTime() <= agora.getTime() ? "Já pode concluir-se." : `Pode concluir-se a partir de ${quando(troca.prazo)}.`;
    return `<p class="aviso" data-troca="pendente">Pediram para mudar o número do dono desta loja. ${ponto} <a href="/painel/telefone">Ver a troca, ou cancelá-la se não foi o dono que pediu.</a></p>`;
  } catch (erro) {
    falhou(erro);
    return '<p class="aviso">Não foi possível ver se há uma troca do número do dono à espera. Recarregue a página.</p>';
  }
}
