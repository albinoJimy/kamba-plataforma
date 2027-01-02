/**
 * O que cada loja paga à KAMBÁ, a conta onde se recebe, e o que cada loja custou (KAM-657). Aqui só se lê: um mês
 * confirma-se no caso dele (`./textos.ts`), e a conta muda-se na consola.
 *
 * Os valores vêm das funções da consola. As contas dos custos são as dela (`_mostrar_custos`), com os mesmos números: o
 * `test_uma_pessoa_ve_as_mensalidades_na_pagina.py` lê as duas com os mesmos dados, e falha se um valor for diferente.
 */

import { folha, html } from "./pagina.ts";
import { type Linha, avisosPorDar, data, declarado, dinheiro, estadoDaLoja, idade, lista, naoSegura, numero, porDizer, texto } from "./textos.ts";

/** Kwanzas por dólar, os da consola (`CAMBIO`). Envelhece, e por isso a página mostra-o. */
const CAMBIO = 981n;
/** O que não cresce com as lojas, em dólares por mês: a estimativa da consola (`FIXO_ESTIMADO`). */
const FIXO = ["470", "730"] as const;
/** Um SMS, em cêntimos (`SMS_MINOR`). */
const SMS_MINOR = 2_800n;

/** Dólares em texto para cêntimos de kwanza, sem passar por vírgula flutuante. Metade arredonda para cima, como na consola. */
export function emMinor(dolares: unknown): bigint {
  const lido = /^(\d+)(?:\.(\d+))?$/.exec(texto(dolares));
  if (lido === null) throw new Error("custo_ilegivel");
  const escala = 10n ** BigInt((lido[2] ?? "").length);
  return (BigInt((lido[1] as string) + (lido[2] ?? "")) * CAMBIO * 100n * 2n + escala) / (2n * escala);
}

interface Conta {
  readonly linha: Linha;
  readonly modelo: bigint;
  readonly imagens: bigint;
  readonly sms: bigint;
  readonly custo: bigint;
  readonly deixa: bigint;
}

function contaDe(linha: Linha): Conta {
  const modelo = emMinor(linha["modelo_usd"]), imagens = emMinor(linha["imagens_usd"]), sms = BigInt(numero(linha["sms"])) * SMS_MINOR;
  const custo = modelo + imagens + sms;
  return { linha, modelo, imagens, sms, custo, deixa: BigInt(numero(linha["pago_minor"])) - custo };
}

const quantos = (v: unknown, um: string, varios: string): string => `${numero(v)} ${numero(v) === 1 ? um : varios}`;
const chamadas = (v: unknown): string => quantos(v, "chamada", "chamadas");
const kz = (v: bigint): string => `${v < 0n ? "-" : ""}${dinheiro(v < 0n ? -v : v)}`;

const daLoja = ({ linha: l, modelo, imagens, sms, custo, deixa }: Conta, mes: string) => html`
<div class="resposta"><strong>${texto(l["nome"]) || "sem nome"}</strong>
<span>Custou-nos ${kz(custo)}: modelo ${kz(modelo)} (${chamadas(l["chamadas"])}), ${numero(l["sms"])} SMS ${kz(sms)}, imagens ${kz(imagens)}.</span>
<span>${l["cobrado_minor"] === null ? `Nada se cobrou neste mês${texto(l["teste_ate"]) > mes ? `: está em teste até ${data(l["teste_ate"])}` : ""}.`
    : `Cobrou-se ${dinheiro(l["cobrado_minor"])}, e pagou ${dinheiro(l["pago_minor"])}.`}</span>
<span>Deixou ${kz(deixa)} para o custo fixo.</span>
<span class="leve">À parte, a Meta: ${kz(emMinor(l["meta_usd"]))}. Contamos que é a loja a pagá-la, na conta dela (por decidir).${
    numero(l["meta_sem_preco"]) > 0 ? ` Há ${quantos(l["meta_sem_preco"], "mensagem", "mensagens")} sem preço conhecido.` : ""}</span>
${numero(l["sem_preco"]) > 0 ? html`<span class="urgente">Há ${chamadas(l["sem_preco"])} sem preço conhecido: o custo verdadeiro é maior.</span>` : ""}
${numero(l["sms_incertos"]) > 0 ? html`<span class="urgente">Há ${numero(l["sms_incertos"])} SMS sem resposta do fornecedor. Não se sabe se ${numero(l["sms_incertos"]) === 1 ? "saiu, e não está" : "saíram, e não estão"} na conta.</span>` : ""}</div>`;

/** Quantas lojas a pagar cobrem o custo fixo, se todas custarem como a mais cara. */
function quantas(base: unknown, contas: readonly Conta[]): string {
  if (base === null || base === undefined) return "Este mês não tem preço de base, e não se diz quantas lojas pagam o custo fixo.";
  const cara = contas.reduce((m, c) => (c.custo > m ? c.custo : m), 0n), sobra = BigInt(numero(base)) - cara;
  const se = `A ${dinheiro(base)} por loja, e se todas custarem como a mais cara (${kz(cara)})`;
  return sobra <= 0n ? `${se}, nenhum número de lojas paga o custo fixo.`
    : `${se}, pagam-no ${FIXO.map((f) => String((emMinor(f) + sobra - 1n) / sobra)).join(" a ")} lojas.`;
}

/** `meses` são as linhas da `gestao_custos`: a primeira é o mês que corre. */
export function paginaDosCustos(nonce: string, pessoa: string, meses: readonly Linha[]): string {
  return folha(nonce, "Quanto custa cada loja", pessoa, html`<div><h1>Quanto custa cada loja</h1>
<p>A ${CAMBIO.toString()} Kz por dólar. O custo fixo por mês é uma estimativa: ${FIXO.map((f) => kz(emMinor(f))).join(" a ")}.</p></div>
${meses.map((m, i) => {
    const mes = texto(m["mes"]), contas = lista(m["lojas"]).map(contaDe).sort((a, b) => (a.deixa < b.deixa ? -1 : a.deixa > b.deixa ? 1 : 0));
    return html`<section><h2>${data(mes).slice(3)}${i === 0 ? ", que ainda não acabou" : ""}</h2>
${contas.length === 0 ? html`<p>Nenhuma loja custou nem pagou nada.</p>` : contas.map((c) => daLoja(c, mes))}
<p>${i === 0 ? "Este mês ainda vai custar mais, e por isso não se diz quantas lojas pagam o custo fixo." : quantas(m["base_minor"], contas)}</p></section>`;
  })}
<p class="leve">Não conta pessoas nem impostos (o IVA, se o houver, está dentro da mensalidade), nem os SMS que não são avisos do dia a dia: códigos de entrada, sanções, respostas ao registo e mudanças de número.</p>
<p class="leve">Outro mês, outro câmbio ou o custo fixo verdadeiro: na consola do servidor, <code>custos 2027-01 600 981</code>.</p>
<p><a href="/mensalidades">Ver as mensalidades</a></p><p><a href="/">Voltar à lista</a></p>`);
}

/** Todas as lojas com assinatura, as que devem primeiro, e a conta onde a KAMBÁ recebe. */
export function paginaDasMensalidades(nonce: string, pessoa: string, linhas: readonly Linha[]): string {
  const meses = linhas.filter((l) => l["tipo"] === "mes"), contas = linhas.filter((l) => l["tipo"] === "conta");
  const dela = (loja: Linha): readonly Linha[] => meses.filter((m) => m["loja"] === loja["loja"]);
  const maisAntigo = (loja: Linha): number => Math.max(-1, ...dela(loja).map((m) => numero(m["segundos"])));
  const lojas = linhas.filter((l) => l["tipo"] === "loja").sort((a, b) => maisAntigo(b) - maisAntigo(a));
  return folha(nonce, "Mensalidades", pessoa, html`<div><h1>Mensalidades</h1><p>O que cada loja paga à KAMBÁ, e o que está por pagar.</p></div>
<section><h2>As lojas</h2>${lojas.length === 0 ? html`<p>Nenhuma loja tem assinatura.</p>` : lojas.map((l) => html`
<div class="resposta"><strong>${texto(l["nome"]) || "sem nome"}</strong><span>${estadoDaLoja(l, dela(l).length > 0)}</span>
${dela(l).map((m) => html`<span>Por pagar: ${dinheiro(m["valor_minor"])}, de ${data(m["inicio"])} a ${data(m["fim"])}, pedido ${idade(numero(m["segundos"]))}.${
    declarado(m) === "" ? "" : ` O dono diz que transferiu ${declarado(m)}.`}${naoSegura(m) ? " Desta vez isso não segura o assistente." : ""}${
    lista(m["avisos"]).length === 0 ? "" : ` Não lhe chegou: ${avisosPorDar(m)}.`}${
    Array.isArray(m["aprovou"]) && m["aprovou"].length > 0 ? ` Já viu o dinheiro: ${m["aprovou"].map(texto).join(" e ")}.` : ""}</span><a href="/caso/mensalidades/${encodeURIComponent(texto(m["id"]))}">Ver este mês</a>`)}
<span class="leve">Próximo mês, a ${data(l["proximo"])}: ${l["proximo_minor"] === null ? "sem preço, e por isso não se abre" : dinheiro(l["proximo_minor"])}.</span>
${porDizer(l) ? html`<span>O dono ainda não sabe o valor novo.</span><a href="/caso/mensalidades/${encodeURIComponent(texto(l["id"]))}">Dizer-lho</a>` : ""}
${lista(l["itens"]).map((i) => html`<span class="leve">${i["tipo"] === "acordo" ? `Acordo de mais ${dinheiro(i["valor_minor"])}` : `Módulo ${texto(i["modulo"])}`}, desde ${data(i["de"])}${
    i["ate"] ? `, até ${data(i["ate"])}` : ""}. ${texto(i["por"])}: «${texto(i["motivo"])}»</span>`)}</div>`)}</section>
<section><h2>A conta onde a KAMBÁ recebe</h2>${contas.length === 0 ? html`<p class="urgente">Não há conta, e por isso nenhum mês se abre.</p>` : contas.map((c) => html`
<div class="resposta"><strong>${texto(c["banco"])}, ${texto(c["titular"])}</strong><span>IBAN que acaba em ${texto(c["fim"])}</span>
<span class="leve">${c["estado"] === "proposta" ? `Proposta por ${texto(c["propos"])}, ${idade(numero(c["segundos"]))}. Falta outra pessoa, e ainda não se usa.`
    : `Em uso. Proposta por ${texto(c["propos"])} e confirmada por ${texto(c["confirmou"])}.`}</span></div>`)}
<p class="leve">Não se muda aqui. Muda-se na consola do servidor, por duas pessoas: <code>propor-conta</code> e <code>confirmar-conta</code>. Os acordos e os módulos também.</p></section>
<p><a href="/custos">Ver quanto custa cada loja</a></p><p><a href="/">Voltar à lista</a></p>`);
}
