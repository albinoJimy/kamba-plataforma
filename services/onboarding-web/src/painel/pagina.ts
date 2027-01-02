/**
 * As páginas do painel do dono (KAM-099). Móvel primeiro, sem scripts de
 * terceiros, em português de Angola.
 *
 * ## Tudo o que vem de fora passa pelo `escapar`
 *
 * O nome de um produto é escrito pelo dono — ou pelo catálogo por foto do
 * KAM-049 — e é texto livre: um `<script>` no nome era código a correr na
 * sessão do dono. Cada valor interpolado vai pelo `escapar`, incluindo os que
 * hoje têm alfabeto fechado (o `sku` e a versão): a segurança não pode depender
 * de um alfabeto que outro ticket alarga.
 *
 * ## O guião é literal, e o único
 *
 * A página dos produtos leva um guião com o `nonce` da CSP, e é o único. Não
 * interpola nada: lê o `sku` e a versão de atributos `data-` (escapados) e
 * manda o `PATCH` com `fetch`. A CSP é a do registo (`../pagina.ts`):
 * `default-src 'none'`, `connect-src 'self'`.
 *
 * ## Confirmação antes de gravar (critério 2)
 *
 * O guião pede `confirm()` com o valor novo **antes** do primeiro `PATCH`. Se o
 * servidor responder que a variação passa de 50% (critério 5), pede uma segunda
 * confirmação e reenvia com `confirmar_variacao` — e com **outra** chave de
 * idempotência, porque é outro pedido.
 *
 * ## As datas são de Luanda (KAM-190)
 *
 * O `criadoAt` vem em UTC; a página mostra o dia de `Africa/Luanda` (§2), que é
 * o mesmo dia por que o filtro procura. Mostrar o dia UTC punha uma encomenda
 * das 23h30 de Luanda no dia seguinte da lista e no dia certo do filtro.
 */

import { CONDICOES_DO_GO_LIVE, type CondicaoDoGoLive, type FaltaDeGoLive } from "@kamba/core-ts/activacao";
import { avisosPorSmsLigados, codigoPorEmailLigado } from "@kamba/core-ts/avisos";
import { saidaDaLojaLigada } from "@kamba/core-ts/offboarding";
import { CONFIGURACAO_DA_CONFIANCA } from "@kamba/core-ts/confianca";
import { type DefinicaoDaLoja, definicoesLigadas } from "@kamba/core-ts/definicoes";
import { assistenteNoPainelLigado, type CanalDoDono } from "@kamba/core-ts/dono";
import { mensalidadeLigada } from "@kamba/core-ts/pagamentos";
import { TECTO_POR_ESCALAO } from "@kamba/core-ts/qualidade";

import { comprovativosLigados } from "../lote/comprovativo.ts";
import { cabecalhos } from "../pagina.ts";
import type { PorEntregar, VistaDoCanal } from "./canal.ts";
import {
  comContacto,
  ESTADOS_DA_ENCOMENDA,
  type ContactoDaEncomenda,
  type DadosDoCliente,
  type MoradaDaEncomenda,
  type NumeroDeixado,
  type Encomenda,
  type FaltaParaVender,
  type NomePorAprovar,
  type Oferta,
  type LinhaDaEncomenda,
  type LimiteDaLoja,
} from "./comercio.ts";
import { corpoDasDefinicoes, GUIAO_DAS_DEFINICOES } from "./definicoes.ts";
import { FORMA_DE_KZ } from "./kz.ts";
import { PROCURAR_O_SMS, VALIDADE_DO_CODIGO } from "../procurar_o_sms.ts";

export { cabecalhos };

export function escapar(texto: string): string {
  return texto
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/** Um valor em unidade menor como «12 500 Kz». Sem vírgula flutuante. */
export function kz(minor: bigint): string {
  const negativo = minor < 0n;
  const inteiro = (negativo ? -minor : minor) / 100n;
  const centimos = (negativo ? -minor : minor) % 100n;
  const milhares = inteiro.toString().replace(/\B(?=(\d{3})+(?!\d))/g, " ");
  const resto = centimos === 0n ? "" : `,${centimos.toString().padStart(2, "0")}`;
  return `${negativo ? "-" : ""}${milhares}${resto} Kz`;
}

/** O preço como o dono o lê, com o modo. */
export function precoLegivel(o: Pick<Oferta, "precoTipo" | "precoMinor">): string {
  if (o.precoTipo === "sob_consulta" || o.precoMinor === null) return "preço sob consulta";
  return o.precoTipo === "a_partir_de" ? `a partir de ${kz(o.precoMinor)}` : kz(o.precoMinor);
}

export const NOMES_DOS_ESTADOS: Readonly<Record<string, string>> = {
  criada: "Criada",
  aguarda_pagamento: "À espera de pagamento",
  pendente_confirmacao: "Por confirmar",
  paga: "Paga",
  expirada: "Expirada",
  em_entrega: "Em entrega",
  entrega_falhada: "Entrega falhada",
  entregue: "Entregue",
  em_disputa: "Em disputa",
  reembolso_pendente: "Reembolso pendente",
  reembolsada: "Reembolsada",
  cancelada: "Cancelada",
};

/** O dia de `Africa/Luanda` (UTC+1, sem hora de Verão) de um instante UTC. */
export function diaEmLuanda(iso: string): string {
  const ms = Date.parse(iso);
  return Number.isFinite(ms) ? new Date(ms + 3_600_000).toISOString().slice(0, 10) : iso.slice(0, 10);
}

/** O mesmo dia como se lê, `26/12/2026`. O `diaEmLuanda` fica para comparar e para os campos de data. */
export const dataEmLuanda = (iso: string): string => diaEmLuanda(iso).split("-").reverse().join("/");

/** A hora de `Africa/Luanda` de um instante UTC, `15:30`. */
export function horaEmLuanda(iso: string): string {
  return new Date(Date.parse(iso) + 3_600_000).toISOString().slice(11, 16);
}

/**
 * O texto de cada código público de T&S (dicionário §3.68). O código é o que o
 * COM devolve; o dono lê a frase. Um código fora da lista sai tal e qual,
 * escapado: é melhor do que esconder um aviso. Os dois de recurso não estão: o
 * `emVigor` do KAM-097 tira as linhas de recurso dos avisos, e não chegam aqui.
 */
const TEXTOS_DOS_AVISOS: Readonly<Record<string, string>> = {
  conduta_em_analise: "A actividade da loja está em análise.",
  actividade_limitada: "A actividade da loja está limitada.",
  loja_suspensa: "A loja está suspensa.",
  loja_encerrada: "A loja foi encerrada.",
};

const NOMES_DO_CANAL: Readonly<Record<string, string>> = {
  ativo: "Activo",
  a_sincronizar: "A sincronizar",
  desligado: "Desligado",
  sem_canal: "Ainda sem número de WhatsApp ligado",
};

function estilo(nonce: string): string {
  return `<style nonce="${escapar(nonce)}">
body{font-family:system-ui,sans-serif;margin:0;padding:0 12px 24px;max-width:640px;margin-inline:auto;color:#1a1a1a;background:#fff}
nav{display:flex;gap:12px;flex-wrap:wrap;padding:12px 0;border-bottom:1px solid #ddd}
nav a{color:#0b5;font-weight:600;text-decoration:none}
.cartao{border:1px solid #ddd;border-radius:8px;padding:12px;margin:12px 0}
label{display:block;margin-top:8px}
input,select,textarea,button{font-size:16px;padding:6px;max-width:100%}
.aviso{color:#a40}
.contagens{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.contagens .cartao{margin:0}
.contagens strong{font-size:28px}
table{width:100%;border-collapse:collapse}
td,th{text-align:left;padding:6px 4px;border-bottom:1px solid #eee}
</style>`;
}

export function moldura(nonce: string, titulo: string, corpo: string, guiao = ""): string {
  // KAM-425: sem a flag a página dá 503, e o menu não a mostra.
  const definicoes = definicoesLigadas(process.env) ? '<a href="/painel/definicoes">Definições</a>' : "";
  // KAM-396: o mesmo, com a página das zonas.
  const zonas = process.env["COM_ZONAS_DE_ENTREGA"]?.trim() === "1" ? '<a href="/painel/zonas">Entregas</a>' : "";
  // KAM-397: e com a dos pontos de levantamento.
  const pontos = process.env["COM_PONTOS_DE_LEVANTAMENTO"]?.trim() === "1" ? '<a href="/painel/pontos">Levantamento</a>' : "";
  // KAM-391: e com a dos pontos de stock.
  const stock = process.env["COM_PONTOS_DE_STOCK"]?.trim() === "1" ? '<a href="/painel/pontos-de-stock">Pontos de stock</a>' : "";
  // KAM-404: o mesmo, com a página das devoluções.
  const devolucoes =
    process.env["COM_REEMBOLSOS_DO_DONO"]?.trim() === "1" ? '<a href="/painel/devolucoes">Devoluções</a>' : "";
  // KAM-406: o mesmo, com a da preparação das encomendas.
  const preparacao = process.env["COM_PREPARACAO"]?.trim() === "1" ? '<a href="/painel/preparacao">Preparação</a>' : "";
  // KAM-433: o mesmo, com a página da segunda pessoa.
  const segunda =
    process.env["COM_SEGUNDA_PESSOA"]?.trim() === "1" ? '<a href="/painel/segunda-pessoa">Segunda pessoa</a>' : "";
  // KAM-402: o mesmo, com a da conta para onde o cliente transfere.
  const conta = comprovativosLigados(process.env) ? '<a href="/painel/conta-bancaria">Conta bancária</a>' : "";
  // KAM-483: o mesmo, com a do número para SMS.
  const avisos = avisosPorSmsLigados(process.env) ? '<a href="/painel/avisos">Avisos</a>' : "";
  // KAM-580: o mesmo, com a do email para entrar.
  const email = codigoPorEmailLigado(process.env) ? '<a href="/painel/email">Email para entrar</a>' : "";
  // KAM-534: o mesmo, com a da mensalidade.
  const mensalidade = mensalidadeLigada(process.env) ? '<a href="/painel/mensalidade">Mensalidade</a>' : "";
  // KAM-098: a de encerrar a loja, que precisa do email.
  const saida =
    saidaDaLojaLigada(process.env) && codigoPorEmailLigado(process.env) ? '<a href="/painel/encerramento">Encerrar a loja</a>' : "";
  // KAM-551: a do número do dono, onde a troca está montada (o `montarTroca` do `../server.ts`).
  const telefone = (process.env["ONBOARDING_IDENTITY_DB_URL"] ?? "").trim() === "" ? "" : '<a href="/painel/telefone">Número do dono</a>';
  // KAM-410: o mesmo, com a do dia, que vem primeiro.
  const dia = process.env["COM_PAINEL_DO_DIA"]?.trim() === "1" ? '<a href="/painel/dia">Hoje</a>' : "";
  // KAM-412: o mesmo, com a dos indicadores de vendas.
  const indicadores = process.env["KAMBA_INDICADORES"]?.trim() === "ligada" ? '<a href="/painel/indicadores">Vendas</a>' : "";
  // KAM-411: o mesmo, com a das reservas e das vendas perdidas.
  const gestao = process.env["COM_PAINEL_DE_GESTAO"]?.trim() === "1" ? '<a href="/painel/gestao">Reservas</a>' : "";
  // KAM-526: o mesmo, com a da conversa com o Assistente.
  const assistente = assistenteNoPainelLigado(process.env) ? '<a href="/painel/assistente">Assistente</a>' : "";
  return `<!doctype html>
<html lang="pt-AO"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>${escapar(titulo)} — KAMBÁ</title>${estilo(nonce)}</head>
<body><nav>${dia}${assistente}${indicadores}<a href="/painel/produtos">Produtos</a><a href="/painel/encomendas">Encomendas</a>${gestao}${preparacao}<a href="/painel/canal">Canal</a><a href="/painel/social">Social</a>${zonas}${pontos}${stock}${devolucoes}${conta}${segunda}${avisos}${telefone}${email}${mensalidade}${definicoes}${saida}
<form method="post" action="/painel/sair"><button type="submit">Sair</button></form></nav>
<h1>${escapar(titulo)}</h1>
${corpo}${guiao}</body></html>`;
}

/**
 * O guião da página dos produtos. **Literal**: sem crases e sem interpolação,
 * pela razão da nota do módulo e pela do `node --test` (uma crase dentro de um
 * *template literal* parte o ficheiro em modo *strip-only*).
 */
export const GUIAO_DOS_PRODUTOS = [
  "var FORMA_DE_KZ = new RegExp(" + JSON.stringify(FORMA_DE_KZ) + ", 'i');",
  "document.querySelectorAll('form.oferta').forEach(function (f) {",
  // O preço e o stock de cima são os da base (KAM-644). Se não se lerem, tiram-se: um valor antigo passava por certo.
  "  async function relerOCimo() {",
  "    var cimo = f.querySelector('.agora');",
  "    if (!cimo) return;",
  "    try {",
  "      var r = await fetch(window.location.href, { credentials: 'same-origin' });",
  "      var novo = r.ok && new DOMParser().parseFromString(await r.text(), 'text/html').querySelector('form.oferta .agora');",
  "      cimo.textContent = novo ? novo.textContent : 'Recarregue a página para ver o preço de agora.';",
  "    } catch (x) { cimo.textContent = 'Recarregue a página para ver o preço de agora.'; }",
  "  }",
  "  f.addEventListener('submit', async function (ev) {",
  "    ev.preventDefault();",
  "    var saida = f.querySelector('.saida');",
  "    var botao = f.querySelector('button[type=submit]');",
  "    var tipo = f.elements.preco_tipo.value;",
  "    var corpo = { versao: f.dataset.versao };",
  "    var escrito = f.elements.preco_kz.value.replace(/\\s+/g, ' ').trim();",
  "    var lido = FORMA_DE_KZ.exec(escrito);",
  "    if (lido && lido[3] && lido[3] !== '00') lido = null;",
  "    var kz = lido ? lido[1].replace(/[ .]/g, '').replace(/^0+(?=.)/, '') : escrito;",
  "    var mudaPreco = tipo !== f.dataset.tipo || kz !== f.dataset.kz;",
  "    var campo = f.elements.stock;",
  "    var stock = campo ? campo.value.trim() : '';",
  "    var mudaStock = !!campo && stock !== f.dataset.stock;",
  "    var campoDoCodigo = f.elements.codigo_barras;",
  "    var codigo = campoDoCodigo ? campoDoCodigo.value.trim() : '';",
  "    var mudaCodigo = !!campoDoCodigo && codigo !== f.dataset.codigo;",
  "    if (!mudaPreco && !mudaStock && !mudaCodigo) { saida.textContent = 'Sem alterações.'; return; }",
  "    var resumo = [];",
  "    if (mudaPreco) {",
  "      corpo.preco_tipo = tipo;",
  "      if (tipo !== 'sob_consulta') {",
  "        if (!lido) { saida.textContent = 'Não se percebe o preço. Escreva-o em Kz inteiros, como 1500, 1 500 ou 1.500,00.'; return; }",
  "        if (kz === '0') { saida.textContent = 'O preço tem de ser maior do que zero. Se não quer dizer o preço, escolha «Sob consulta».'; return; }",
  "        corpo.preco_minor = kz + '00';",
  "      }",
  "      resumo.push(tipo === 'sob_consulta' ? 'preco sob consulta' : kz + ' Kz');",
  "    }",
  "    if (mudaStock) {",
  "      if (!/^[0-9]{1,7}$/.test(stock)) { saida.textContent = 'Escreva a quantidade só com algarismos. Se esgotou, escreva 0.'; return; }",
  "      corpo.stock = Number(stock);",
  "      resumo.push(corpo.stock + ' em stock');",
  "    }",
  "    if (mudaCodigo) {",
  "      corpo.codigo_barras = codigo;",
  "      resumo.push(codigo ? 'o código de barras ' + codigo : 'sem código de barras');",
  "    }",
  "    if (!window.confirm('Gravar ' + resumo.join(' e ') + '?')) { saida.textContent = ''; return; }",
  "    async function enviar(c) {",
  "      return fetch('/painel/produtos/' + encodeURIComponent(f.dataset.sku), {",
  "        method: 'PATCH', credentials: 'same-origin',",
  "        headers: { 'content-type': 'application/json', 'idempotency-key': crypto.randomUUID() },",
  "        body: JSON.stringify(c) });",
  "    }",
  "    saida.textContent = 'A gravar...';",
  "    botao.disabled = true;",
  "    try {",
  "    var r = await enviar(corpo);",
  "    var j = await r.json().catch(function () { return {}; });",
  "    if (r.status === 422 && j.erro === 'confirmacao') {",
  "      if (!window.confirm('O preço muda mais de 50%. Confirma?')) { saida.textContent = 'Não se gravou nada.'; return; }",
  "      corpo.confirmar_variacao = true;",
  "      r = await enviar(corpo);",
  "      j = await r.json().catch(function () { return {}; });",
  "    }",
  "    if (r.ok) {",
  "      document.querySelectorAll('form[data-versao]').forEach(function (x) { x.dataset.versao = j.versao; });",
  "      if (mudaPreco) { f.dataset.tipo = tipo; f.dataset.kz = kz; }",
  "      if (mudaStock) f.dataset.stock = stock;",
  "      if (mudaCodigo) f.dataset.codigo = codigo;",
  "      await relerOCimo();",
  "      saida.textContent = 'Gravado.'; return;",
  "    }",
  "    if (r.status === 409 && j.erro === 'stock_reservado') { saida.textContent = 'Há ' + j.minimo + ' reservadas em encomendas por pagar, e a quantidade não pode ser menor. Se esgotou, escreva ' + j.minimo + ': ninguém compra mais nenhuma. Quando essas encomendas forem pagas ou expirarem, acerte a quantidade.'; return; }",
  "    if (r.status === 409 && j.erro === 'codigo_repetido') { saida.textContent = 'Outro produto da loja já tem esse código de barras. Tire-o de lá primeiro.'; return; }",
  "    if (r.status === 400 && j.campo === 'codigo_barras') { saida.textContent = 'Esse código de barras não está certo. Confira todos os algarismos.'; return; }",
  "    if (r.status === 409) { await relerOCimo(); saida.textContent = 'Outra alteração chegou primeiro, e nada do que escreveu se gravou. Em cima está o que vale agora. Recarregue a página para mudar.'; return; }",
  "    if (r.status === 401) { saida.textContent = 'A sessão terminou. Entre outra vez.'; return; }",
  "    saida.textContent = 'Não foi possível gravar (' + (j.erro || r.status) + ').';",
  "    } catch (x) {",
  "      saida.textContent = 'Sem ligação. Não se sabe se ficou gravado: recarregue a página para ver.';",
  "    } finally { botao.disabled = false; }",
  "  });",
  "});",
].join("\n");

function opcoesDoModo(actual: string): string {
  const nomes: Record<string, string> = { fixo: "Preço fixo", a_partir_de: "A partir de", sob_consulta: "Sob consulta" };
  return Object.entries(nomes)
    .map(([v, n]) => `<option value="${v}"${v === actual ? " selected" : ""}>${n}</option>`)
    .join("");
}

function stockLegivel(o: Oferta): string {
  if (o.comVariantes === true) return "stock por variante";
  return o.stockQuantidade === null
    ? `stock ${escapar(o.stockModo)}, sem quantidade declarada`
    : `${o.stockQuantidade} em stock (${o.stockReservada} reservadas)`;
}

/**
 * Porque o nome não deixa o produto estar à venda (KAM-500). *Proposta*. «Por verificar» não é uma recusa, e di-lo:
 * o dono não fez nada de errado, e mudar o nome não ajuda.
 */
const NOME_POR_APROVAR: Record<NomePorAprovar, readonly [string, string]> = {
  por_ler: ["Nome por verificar", "Ainda não está à venda, porque falta verificar o nome. Não foi recusado, e não precisa de o mudar."],
  por_rever: ["Nome por rever", "Ainda não está à venda, porque uma pessoa da KAMBÁ tem de ver o nome. Já lhe foi pedido. Quando este aviso sair, já o pode pôr à venda."],
  bloqueada: ["Nome recusado", "Não está à venda, porque as regras de conteúdos não aceitam este nome. Se achar que é engano, fale com a KAMBÁ."],
};

/** O que falta a um produto, além do nome (KAM-549). *Proposta*. Diz onde se resolve: o painel não tem outro sítio. */
const FALTA_PARA_VENDER: Record<FaltaParaVender, readonly [string, string]> = {
  categoria_restrita: ["Não se pode vender", "Não está à venda, porque a KAMBÁ não aceita produtos deste tipo. Se achar que é engano, fale com a KAMBÁ."],
  sem_categoria: ["Falta a categoria", "Sem categoria, este produto não pode ser posto à venda. Escreva-a num ficheiro CSV, com o código do produto, e carregue-o com «Pôr à venda» marcado."],
  por_publicar: ["Por pôr à venda", "Os clientes ainda não vêem este produto. Para o pôr à venda, carregue um ficheiro CSV com ele e com «Pôr à venda» marcado."],
  retirado: ["Retirado da venda", "Retirou este produto da venda, e os clientes não o encontram."],
};

/** O que falta a um produto, cada coisa em curto (0) ou por extenso (1). */
function oQueFalta(o: Oferta, forma: 0 | 1): readonly string[] {
  return [
    ...(o.nomePorAprovar === undefined ? [] : [NOME_POR_APROVAR[o.nomePorAprovar][forma]]),
    ...(o.faltaParaVender === undefined ? [] : [FALTA_PARA_VENDER[o.faltaParaVender][forma]]),
  ];
}

/** O que o dono pode fazer, pelo que decide o valor (KAM-683). */
const COMO_SUBIR_O_LIMITE: Readonly<Record<string, string>> = {
  segunda_pessoa: 'Acima desse valor, um pagamento precisa de duas pessoas da loja que o confirmem: o dono e outra. Para vender mais, veja em <a href="/painel/segunda-pessoa">Segunda pessoa</a> se falta alguma.',
  confianca: 'O valor sobe com o nível da loja, e o nível sobe com as vendas concluídas: veja em <a href="/painel/canal">Canal</a>.',
  confianca_e_plano: 'Para o valor subir, têm de subir o nível e o plano da loja. O nível sobe com as vendas concluídas: veja em <a href="/painel/canal">Canal</a>. Sobre o plano, fale com o seu contacto da KAMBÁ.',
  plano: "É o valor do plano da loja. Para o mudar, fale com o seu contacto da KAMBÁ.",
};

/** O aviso dos produtos que o assistente não consegue vender, por custarem mais do que uma encomenda pode ter (KAM-683). */
export function acimaDoLimite(l: LimiteDaLoja | undefined): string {
  if (l === undefined) return "";
  const todos = l.produtos === 0 ? "" : ` Produtos acima desse valor: ${l.produtos}. O assistente não os consegue vender, e quem os quiser tem de falar com uma pessoa da loja.`;
  const parte = l.emParte === 0 ? "" : ` Produtos com só parte das opções acima desse valor: ${l.emParte}.`;
  return `<p class="aviso" data-acima-do-limite="${escapar(l.porque)}">O valor máximo de uma encomenda nesta loja é ${escapar(kz(l.maximoMinor))}.${todos}${parte} ${COMO_SUBIR_O_LIMITE[l.porque] ?? ""}</p>`;
}

/** O mesmo, ao lado do produto. */
const MARCA_DO_LIMITE = { todo: "Acima do valor máximo de uma encomenda", parte: "Parte das opções acima do valor máximo de uma encomenda" } as const;

/**
 * A lista de produtos (critério 2 do KAM-099), **sem formulários e sem guião**
 * (KAM-206).
 *
 * O KAM-190 mediu esta página em 3G simulado com 200 produtos e um formulário
 * por produto: 1,7 a 4,5 s até o DOM estar pronto, e o peso era de CPU e não de
 * rede (com gzip não melhorava). Uma linha de tabela por produto, com a ligação
 * para a página dele, é o que o telemóvel desenha sem montar 600 controlos; o
 * formulário e o guião vivem na página de **um** produto (`paginaDoProduto`).
 */
export function paginaDeProdutos(nonce: string, ofertas: readonly Oferta[], truncada: boolean, importar = false, comFicha = false, faixa = ""): string {
  const linhas = ofertas
    .map(
      (o) =>
        `<tr><td><a href="/painel/produtos/${escapar(encodeURIComponent(o.sku))}">${escapar(o.nome)}</a>${comFicha && o.fichaPorCorrigir === true ? "<br><strong>Detalhes por corrigir</strong>" : ""}${oQueFalta(o, 0).map((f) => `<br><strong>${f}</strong>`).join("")}${o.acimaDoLimite === undefined ? "" : `<br><strong>${MARCA_DO_LIMITE[o.acimaDoLimite]}</strong>`}</td><td>${escapar(precoLegivel(o))}</td><td>${stockLegivel(o)}</td></tr>`,
    )
    .join("\n");
  const tabela =
    ofertas.length === 0
      ? "<p>Ainda não há produtos no catálogo.</p>"
      : `<table><thead><tr><th>Produto</th><th>Preço</th><th>Stock</th></tr></thead><tbody>${linhas}</tbody></table>`;
  const aviso = truncada ? '<p class="aviso">A lista mostra os primeiros 200 produtos.</p>' : "";
  const ligacao = importar ? '<p><a href="/painel/importacao">Importar produtos por CSV</a></p>' : "";
  return moldura(nonce, "Produtos", `${faixa}${ligacao}${aviso}${tabela}`);
}

/**
 * Um produto, com o formulário do preço (critério 2 do KAM-099; KAM-206) e, com a
 * `COM_STOCK_DO_DONO`, o da quantidade (KAM-390); com a `COM_CODIGO_DE_BARRAS`, o do código
 * de barras (KAM-385).
 *
 * A quantidade é a que o COM guarda: inclui o reservado por encomendas por pagar, e
 * o pago já saiu dela. A frase ao lado do campo di-lo, porque o dono conta caixas
 * na prateleira e as pagas por levantar ainda lá estão.
 *
 * `seccoes` são as que se gravam à parte (`./ficha.ts` e `./stock_por_ponto.ts`), e `guioes` os guiões delas.
 * Vazios com as flags desligadas.
 */
export function paginaDoProduto(nonce: string, o: Oferta, campos: CamposDoProduto = {}, seccoes = "", guioes = ""): string {
  const { stockDoDono = false, codigoDeBarras = false } = campos;
  // **Um preço com cêntimos não se pré-preenche.** O campo é em Kz inteiros
  // (critério 5), e pôr lá o valor arredondado fazia uma gravação qualquer
  // cortar os cêntimos sem o dono ver. Fica vazio, e o preço exacto está no
  // texto ao lado. Achado da revisão adversarial.
  const kzActual = o.precoMinor === null || o.precoMinor % 100n !== 0n ? "" : (o.precoMinor / 100n).toString();
  const aviso = oQueFalta(o, 1).map((f) => `<p class="aviso">${f}</p>\n`).join("");
  const formulario = `${aviso}<form class="oferta cartao" data-sku="${escapar(o.sku)}" data-versao="${escapar(o.versao)}" data-tipo="${escapar(o.precoTipo)}" data-kz="${escapar(kzActual)}"${stockDoDono ? ` data-stock="${o.stockQuantidade ?? ""}"` : ""}${codigoDeBarras ? ` data-codigo="${escapar(o.codigoBarras ?? "")}"` : ""}>
<p class="agora">${escapar(precoLegivel(o))} · ${stockLegivel(o)}</p>
<label>Modo do preço <select name="preco_tipo">${opcoesDoModo(o.precoTipo)}</select></label>
<label>Preço em Kz <input name="preco_kz" inputmode="decimal" value="${escapar(kzActual)}"></label>${stockDoDono ? campoDoStock(o) : ""}${codigoDeBarras ? campoDoCodigo(o) : ""}
<button type="submit">Gravar</button> <span class="saida" role="status"></span></form>
${seccoes}
<p><a href="/painel/produtos">Voltar aos produtos</a></p>`;
  return moldura(nonce, o.nome, formulario, `<script nonce="${escapar(nonce)}">${GUIAO_DOS_PRODUTOS}\n${guioes}</script>`);
}

/** Os campos do produto que uma bandeira liga. */
export interface CamposDoProduto {
  readonly stockDoDono?: boolean;
  readonly codigoDeBarras?: boolean;
}

function campoDoCodigo(o: Oferta): string {
  return `
<label>Código de barras <input name="codigo_barras" inputmode="numeric" maxlength="20" value="${escapar(o.codigoBarras ?? "")}"></label>
<p>Os algarismos por baixo das barras. O cliente que os escrever encontra este produto. Se não tem, deixe vazio.</p>`;
}

function campoDoStock(o: Oferta): string {
  const reservadas =
    o.stockReservada === 0 ? "" : ` Inclua as ${o.stockReservada} reservadas em encomendas por pagar.`;
  return `
<label>Quantidade na loja <input name="stock" inputmode="numeric" pattern="[0-9]*" value="${o.stockQuantidade ?? ""}"></label>
<p>Não conte o que já está pago e por levantar.${reservadas} Se esgotou, escreva ${o.stockReservada === 0 ? "0" : `${o.stockReservada}, e ninguém compra mais nenhuma`}.</p>`;
}

/**
 * O mesmo, com a encomenda à mão: a que a loja ainda não aceitou (KAM-432) paga-se logo a seguir, e o
 * valor visto agora era o que o dono escrevia depois.
 */
const semValor = (e: Encomenda): boolean => valorPorVer(e.estado) || e.aprovacaoAte !== undefined;

/**
 * O valor de uma encomenda por pagar não se mostra a quem confirma o pagamento (KAM-410): o que o dono
 * escreve tem de vir do banco, ou do dinheiro que contou, e não daqui (KAM-403).
 *
 * shortcut: todos os meios de hoje são confirmados pela loja, e por isso basta o estado; rever quando
 * houver pagamentos por referência, que não esperam por ela.
 */
export const valorPorVer = (estado: string): boolean => estado === "aguarda_pagamento" || estado === "pendente_confirmacao";
export const VALOR_POR_VER = "Valor: veja-o na sua app do banco, ou conte o dinheiro. Aparece aqui depois de paga.";

/**
 * O que a loja já confirmou, a quem falta confirmar o resto (KAM-510). **Sem o que falta nem o total**: com
 * os dois, o dono escrevia-os sem os ver no banco. *Proposta*.
 */
export const jaRecebido = (minor: bigint | null | undefined, antes = ""): string =>
  minor === null || minor === undefined || minor <= 0n ? "" : `${antes}Já confirmou ${escapar(kz(minor))} desta encomenda. Falta confirmar o resto.`;

/** Com as confirmações paradas pela KAMBÁ (KAM-495). Não diz porquê: pode lê-lo quem roubou o telefone. *Proposta*. */
export const CONFIRMACOES_PARADAS = "A KAMBÁ parou as confirmações de pagamento desta loja. Fale com a KAMBÁ para as voltar a ligar.";

/** O que as páginas das encomendas fazem com o painel do dia ligado (KAM-410). */
export interface OpcoesDaEncomenda {
  readonly escondeOValor: boolean;
  readonly confirmaAqui: boolean;
}
const SEM_O_DIA: OpcoesDaEncomenda = { escondeOValor: false, confirmaAqui: false };

/** Os filtros da lista de encomendas, já validados. */
export interface FiltroDasEncomendas {
  readonly estado: string;
  readonly desde: string | null;
  readonly ate: string | null;
}

/** A lista de encomendas, só leitura (critério 6). Nenhum telefone. */
export function paginaDeEncomendas(
  nonce: string,
  f: FiltroDasEncomendas,
  itens: readonly Encomenda[],
  proximo: string | null = null,
  avisos = "",
  escondeOValor = false,
): string {
  const opcoes = ESTADOS_DA_ENCOMENDA.map(
    (e) => `<option value="${e}"${e === f.estado ? " selected" : ""}>${escapar(NOMES_DOS_ESTADOS[e] ?? e)}</option>`,
  ).join("");
  const filtro = `<form method="get" action="/painel/encomendas" class="cartao">
<label>Estado <select name="estado">${opcoes}</select></label>
<label>Desde <input type="date" name="desde" value="${escapar(f.desde ?? "")}"></label>
<label>Até <input type="date" name="ate" value="${escapar(f.ate ?? "")}"></label>
<button type="submit">Filtrar</button></form>`;
  const linhas = itens
    .map(
      (e) => `<tr><td><a href="/painel/encomendas/${encodeURIComponent(e.orderId)}">${escapar(e.numeroPublico)}</a></td>
<td>${escapar(NOMES_DOS_ESTADOS[e.estado] ?? e.estado)}</td><td>${escapar(escondeOValor && semValor(e) ? "Depois de paga" : kz(e.totalMinor))}</td><td>${escapar(dataEmLuanda(e.criadoAt))}</td></tr>`,
    )
    .join("\n");
  const tabela =
    itens.length === 0
      ? "<p>Não há encomendas com este filtro.</p>"
      : `<table><thead><tr><th>Referência</th><th>Estado</th><th>Valor</th><th>Data</th></tr></thead><tbody>${linhas}</tbody></table>`;
  // A página seguinte leva o **mesmo** filtro: o COM prende o intervalo ao
  // cursor, e um cursor com outro intervalo é recusado (KAM-190).
  const consulta = new URLSearchParams({ estado: f.estado });
  if (f.desde !== null) consulta.set("desde", f.desde);
  if (f.ate !== null) consulta.set("ate", f.ate);
  if (proximo !== null) consulta.set("cursor", proximo);
  const seguinte = proximo === null ? "" : `<p><a href="/painel/encomendas?${escapar(consulta.toString())}">Mais antigas</a></p>`;
  return moldura(nonce, "Encomendas", `${avisos}${filtro}${tabela}${seguinte}`);
}

const NOMES_DOS_DADOS: readonly (readonly [Exclude<keyof DadosDoCliente, "numeroInteiro">, string, NumeroDeixado?])[] = [
  ["nome", "Nome"],
  ["outroNumeroMascarado", "Outro número", "numero"],
  ["segundoContactoMascarado", "Segundo contacto", "segundo_contacto"],
  ["nif", "NIF"],
  ["email", "Email"],
  ["observacoes", "Observações"],
];

/**
 * O que o cliente disse de si (KAM-394). Só as linhas que ele preencheu. Um número vem mascarado,
 * com um botão que o pede por inteiro; o pedido fica no `audit_log`.
 */
function parteDosDados(dados: DadosDoCliente | null | undefined, orderId: string): string {
  if (dados === undefined) return "";
  const linhas = NOMES_DOS_DADOS.flatMap(([chave, nome, numero]) => {
    const valor = dados?.[chave] ?? null;
    if (valor === null) return [];
    if (numero !== undefined && dados?.numeroInteiro?.campo === numero) {
      const inteiro = escapar(`+${dados.numeroInteiro.numero}`);
      return [`<p>${nome}: <strong data-numero="${numero}"><a href="tel:${inteiro}">${inteiro}</a></strong></p>`];
    }
    const linha = `<p>${nome}: <strong data-cliente="${chave}">${escapar(valor)}</strong></p>`;
    if (numero === undefined) return [linha];
    return [
      `${linha}<form method="post" action="/painel/encomendas/${escapar(encodeURIComponent(orderId))}/contacto?ver=${numero}">
<button type="submit">Ver número</button> Fica registado que o viu.</form>`,
    ];
  });
  return `<div class="cartao">${linhas.length === 0 ? "<p>O cliente ainda não deu o nome nem outros dados.</p>" : linhas.join("\n")}</div>`;
}

/** A morada, ou o botão que a pede (KAM-395): como o contacto, nunca vem por omissão. */
function parteDaMorada(e: Encomenda, morada: MoradaDaEncomenda | null): string {
  if (e.entrega === undefined || !comContacto(e)) return "";
  if (morada === null) {
    return `<form method="post" action="/painel/encomendas/${escapar(encodeURIComponent(e.orderId))}/morada" class="cartao">
<p>Vai preparar a entrega? A consulta da morada fica registada.</p><button type="submit">Ver a morada de entrega</button></form>`;
  }
  const { bairro, referencia, pin } = morada;
  const linhas = [
    bairro === null ? "" : `<p>Bairro: ${escapar(bairro)}</p>`,
    referencia === null ? "" : `<p>Referência: ${escapar(referencia)}</p>`,
    // Os números vão escritos e a ligação é do sistema: nada sai do painel sem o dono tocar.
    pin === null
      ? ""
      : `<p>Localização: <a href="geo:${pin.latitude},${pin.longitude}">${pin.latitude}, ${pin.longitude}</a></p>`,
  ].join("");
  return `<div class="cartao" data-morada><p>Entrega em ${escapar(e.entrega.zona)}</p>${linhas}</div>`;
}

/** O cliente ainda não sabe o que mudou nesta encomenda (KAM-475). */
export const AVISO_POR_DAR =
  '<p class="aviso"><strong>Cliente por avisar.</strong> O que mudou nesta encomenda ainda não lhe foi dito. Se for urgente, fale com ele.</p>';

function parteDasLinhas(linhas: readonly LinhaDaEncomenda[], comPreco: boolean): string {
  if (linhas.length === 0) return "";
  const preco = (l: LinhaDaEncomenda): string =>
    !comPreco || l.precoMinor === null ? "" : l.cotada ? `, ${kz(l.precoMinor)} no total` : `, ${kz(l.precoMinor)} cada`;
  return `<h2>Artigos</h2><ul>${linhas.map((l) => `<li>${l.qty} × ${escapar(l.nome)}${escapar(preco(l))}</li>`).join("")}</ul>`;
}

/**
 * Uma encomenda. **O contacto não vem por omissão** (KAM-206): nos estados em
 * que o dono age, a página tem o botão que o pede, e só a resposta a esse pedido
 * — auditada no COM — traz o telefone, mascarado. O `contactId` nunca aparece.
 */
export function paginaDaEncomenda(
  nonce: string,
  e: Encomenda,
  contacto: ContactoDaEncomenda | null = null,
  morada: MoradaDaEncomenda | null = null,
  cancelamento = "",
  { escondeOValor, confirmaAqui }: OpcoesDaEncomenda = SEM_O_DIA,
): string {
  const porVer = escondeOValor && semValor(e);
  // A taxa já está no total: mostra-se em separado para o dono não a tomar por venda (KAM-395).
  const valores = porVer
    ? `<p>${e.aprovacaoAte === undefined ? VALOR_POR_VER : "Valor: aparece aqui depois de paga."}</p>${e.entrega === undefined ? "" : `<p>Entrega em ${escapar(e.entrega.zona)}</p>`}`
    : e.entrega === undefined
      ? `<p>Valor: ${escapar(kz(e.totalMinor))}</p>`
      : `<p>Artigos: ${escapar(kz(e.totalMinor - e.entrega.taxaMinor))}</p>
<p>Entrega em ${escapar(e.entrega.zona)}: ${escapar(kz(e.entrega.taxaMinor))}</p>
<p>Total: ${escapar(kz(e.totalMinor))}</p>`;
  const dados = `<div class="cartao"><p>Estado: ${escapar(NOMES_DOS_ESTADOS[e.estado] ?? e.estado)}</p>
${valores}${e.recebidoMinor === undefined ? "" : `<p>${jaRecebido(e.recebidoMinor)}</p>`}<p>Data: ${escapar(dataEmLuanda(e.criadoAt))}</p>${e.clientePorAvisar === true ? AVISO_POR_DAR : ""}${
    e.levantamentoPonto === undefined ? "" : `<p>Levantar em: ${escapar(e.levantamentoPonto)}</p>`
  }${
    confirmaAqui && valorPorVer(e.estado)
      ? `<p><a href="/painel/encomendas/${escapar(encodeURIComponent(e.orderId))}/pagamento">Confirmar o pagamento</a></p>`
      : ""
  }</div>`;
  let parteDoContacto = "";
  if (contacto !== null) {
    parteDoContacto =
      contacto.telefoneMascarado === null
        ? '<div class="cartao"><p>Esta encomenda não tem telefone do cliente para mostrar.</p></div>'
        : `<div class="cartao"><p>Telefone do cliente: <strong data-contacto>${escapar(contacto.telefoneMascarado)}</strong></p>
<p>Mostramos só os últimos três algarismos. Responda ao cliente pela conversa da loja.</p></div>`;
    parteDoContacto += parteDosDados(contacto.dados, e.orderId);
  } else if (comContacto(e)) {
    parteDoContacto = `<form method="post" action="/painel/encomendas/${escapar(encodeURIComponent(e.orderId))}/contacto" class="cartao">
<p>Precisa de reconhecer o cliente, ou de ler o que ele deixou escrito? O pedido fica registado.</p><button type="submit">Ver o contacto do cliente</button></form>`;
  }
  return moldura(nonce, `Encomenda ${e.numeroPublico}`, `${dados}${parteDasLinhas(e.linhas ?? [], !porVer)}${cancelamento}${parteDaMorada(e, morada)}${parteDoContacto}`);
}

/** A página das definições da loja (KAM-425). O corpo e o guião vêm do `./definicoes.ts`. */
export function paginaDasDefinicoes(nonce: string, itens: readonly DefinicaoDaLoja[]): string {
  return moldura(
    nonce,
    "Definições da loja",
    corpoDasDefinicoes(itens),
    `<script nonce="${escapar(nonce)}">${GUIAO_DAS_DEFINICOES}</script>`,
  );
}

/** O canal do dono por omissão: o painel, que funciona sempre (KAM-216). */
const PAINEL_DO_DONO: CanalDoDono = { owner_channel_wa: false, canal: "painel" };

/**
 * Onde o dono fala com o Assistente do Dono (KAM-216). **Literal e sem número**:
 * a página diz o canal, e não mostra o telefone da loja nem o do dono.
 */
const TEXTOS_DO_CANAL_DO_DONO: Readonly<Record<CanalDoDono["canal"], string>> = {
  whatsapp: "Fale com o assistente da loja pelo WhatsApp: escreva do seu telemóvel para o número da loja.",
  painel: "Fale com o assistente da loja aqui no painel.",
};

/** O mesmo, com a ligação para a página do Assistente (KAM-526). */
function ondeFalaODono(canal: CanalDoDono["canal"]): string {
  if (!assistenteNoPainelLigado(process.env)) return TEXTOS_DO_CANAL_DO_DONO[canal];
  const aqui = '<a href="/painel/assistente">aqui no painel</a>';
  return canal === "painel" ? `Fale com o assistente da loja ${aqui}.` : `${TEXTOS_DO_CANAL_DO_DONO.whatsapp} Também pode falar com ele ${aqui}.`;
}

const TEXTOS_DO_QUE_NAO_SE_LEU: Readonly<Record<CondicaoDoGoLive, string>> = {
  destino: "Não conseguimos confirmar os serviços que tratam dados da loja. Tentamos outra vez sozinhos.",
  dpa: "Não conseguimos confirmar o contrato de tratamento de dados. Tentamos outra vez sozinhos.",
  mapa: "Não conseguimos confirmar o registo do tratamento de dados. Tentamos outra vez sozinhos.",
};

const TEXTOS_DO_QUE_FALTA: Readonly<Record<CondicaoDoGoLive, string>> = {
  destino: "Falta autorizar um dos serviços que guardam ou tratam dados da loja. A equipa KAMBÁ trata disto.",
  dpa: "Falta aceitar o contrato de tratamento de dados com a KAMBÁ.",
  mapa: "Falta a KAMBÁ concluir o registo do tratamento de dados. A equipa KAMBÁ trata disto.",
};

/** O que falta para a loja abrir (KAM-442). Uma frase por condição; nada, se nada falta. */
function oQueFaltaParaAbrir(faltas: readonly FaltaDeGoLive[]): string {
  if (faltas.length === 0) return "";
  const frases = CONDICOES_DO_GO_LIVE.filter((c) => faltas.some((f) => f.condicao === c)).map((c) =>
    // Só com o que falta de facto: o que não se leu não se afirma em falta.
    faltas.some((f) => f.condicao === c && f.razao !== "ilegivel")
      ? TEXTOS_DO_QUE_FALTA[c]
      : TEXTOS_DO_QUE_NAO_SE_LEU[c],
  );
  return `<h2>O que falta para a loja abrir</h2><ul>${frases.map((f) => `<li class="aviso">${escapar(f)}</li>`).join("")}</ul>`;
}

/** O que a Meta disse do número, em palavras do dono (KAM-441). *Proposta*. `{ate}` é «até 05/01/2027 às 14:00». */
export const TEXTOS_DO_NUMERO: Readonly<Record<string, string>> = {
  conta_desactivada:
    "A Meta desactivou a conta de WhatsApp da sua loja. O assistente não recebe nem envia mensagens. Não volte a ligar o número: fale com a equipa KAMBÁ.",
  desligado:
    "O número deixou de estar ligado à KAMBÁ, e o assistente não recebe nem envia mensagens. Se o quer de volta, ligue-o outra vez.",
  respostas_bloqueadas:
    "A Meta não deixa a sua loja enviar mensagens pelo WhatsApp{ate}. As mensagens dos clientes chegam, mas o assistente não lhes consegue responder.",
  inicio_bloqueado:
    "A Meta não deixa a sua loja começar conversas{ate}. O assistente continua a responder a quem lhe escreve, mas os lembretes e os avisos a quem não escreveu nas últimas 24 horas não saem.",
  qualidade:
    "A Meta classificou o seu número com qualidade baixa, porque alguns clientes o bloquearam ou se queixaram. O assistente responde a quem lhe escreve, mas não começa conversas até a qualidade subir.",
  pagamento:
    "Falta um método de pagamento válido na sua conta da Meta. O assistente responde a quem lhe escreve, mas não começa conversas até o juntar.",
  conta_em_risco:
    "A Meta avisou que a conta de WhatsApp da sua loja não cumpre uma regra dela, e pode vir a limitá-la ou a desactivá-la. Por agora tudo funciona. Fale com a equipa KAMBÁ.",
};

const NAO_SE_SABE = "ainda não se sabe";

/** O que a Meta mede (`QUALIDADES` do core). Um valor que não se conhece diz-se assim, e não se traduz à sorte (KAM-648). */
function qualidadeLegivel(valor: string | null): string {
  if (valor === null) return NAO_SE_SABE;
  return new Map([["green", "boa"], ["yellow", "média"], ["red", "baixa"]]).get(valor) ?? "a Meta deu um valor que não conhecemos";
}

/** Quantos clientes a loja pode contactar por iniciativa dela em 24 horas, pelo escalão da Meta. */
function escalaoLegivel(valor: string | null): string {
  if (valor === null) return NAO_SE_SABE;
  const tecto = Object.hasOwn(TECTO_POR_ESCALAO, valor) ? TECTO_POR_ESCALAO[valor]! : null;
  if (tecto === null) return "a Meta deu um valor que não conhecemos";
  return tecto === Number.POSITIVE_INFINITY ? "sem limite" : `com até ${String(tecto).replace(/\B(?=(\d{3})+$)/g, " ")} clientes em 24 horas`;
}

function avisoDoNumero(a: NonNullable<VistaDoCanal["aviso"]>): string {
  const ate = a.ate === null ? "" : ` até ${dataEmLuanda(a.ate)} às ${horaEmLuanda(a.ate)}`;
  const texto = (TEXTOS_DO_NUMERO[a.que] ?? "O número está ligado, mas com envio limitado.").replace("{ate}", ate);
  return `<p class="aviso" data-numero="${escapar(a.que)}">${escapar(texto)}</p>`;
}

const CONTRATOS_NOVOS =
  '<div class="cartao"><h2>Contratos</h2><p>Há uma versão nova dos contratos da sua loja por ler e aceitar. A loja continua a vender. <a href="/entrar/contratos">Ver os contratos</a></p></div>';

/**
 * O estado do canal (critério 7), e o canal do dono (KAM-216).
 *
 * **A ligação de reconexão é o `/painel/ligar`** (KAM-190), e não o `/ligar` do
 * KAM-093: este exige a sessão do registo, de 24 h, e um dono que só tinha a do
 * painel recebia 403. A rota do painel cunha a do registo e reencaminha.
 */
/** O que os clientes já pagaram e não receberam (KAM-676): quanto é, o limite, e o que fazer quando a loja está parada. */
function porEntregar(p: PorEntregar): string {
  const aoReceber = p.tectoAoReceberMinor === null ? "" : `\n<p>Valor máximo de cada encomenda paga ao receber: ${escapar(kz(p.tectoAoReceberMinor))}</p>`;
  const queixas = p.naoRecebidas.length === 0 ? "" :
    `\n<p class="aviso">Clientes que dizem que não receberam: ${p.naoRecebidas.map(escapar).join(", ")}. Trate-os em <a href="/painel/devolucoes">Devoluções</a>.</p>`;
  const livre = p.limiteMinor - p.presoMinor - p.porPagarMinor;
  const estado = p.parada
    ? '<p class="aviso">Por agora, a loja só aceita quem paga ao receber, porque dois clientes dizem que não receberam. Volta ao normal quando eles disserem que receberam, ou quando a KAMBÁ responder aos dois casos. Se não houver prova da entrega, devolva-lhes o dinheiro e avise a KAMBÁ.</p>'
    : livre <= 0n
      ? '<p class="aviso">Chegou ao limite. Até entregar, a loja só aceita quem paga ao receber.</p>'
      : `<p>Ainda pode receber adiantado: ${escapar(kz(livre))}</p>`;
  return `${aoReceber}
<p>Pago pelos clientes e ainda por entregar: ${escapar(kz(p.presoMinor))}, de um limite de ${escapar(kz(p.limiteMinor))}${p.porPagarMinor === 0n ? "" : `. Mais ${escapar(kz(p.porPagarMinor))} de encomendas à espera de pagamento`}</p>
<p>Uma encomenda deixa de contar quando o cliente diz que a recebeu, ou 3 dias depois de entregue, se ele não disser nada.</p>${estado}${queixas}`;
}

/** O que falta para o nível mais alto (KAM-677): a visita, e como a pedir, ou só as vendas. */
function atePodeVenderMais(v: VistaDoCanal): string {
  // Com uma sanção em vigor ninguém sobe, e o que aqui se pede não bastava.
  const parada = v.avisos.some((a) => a === "actividade_limitada" || a === "loja_suspensa" || a === "loja_encerrada");
  if (v.visita === null || parada || (v.nivel !== 0 && v.nivel !== 1)) return "";
  const { niveis, patamaresDoNivel2: p } = CONFIGURACAO_DA_CONFIANCA;
  const vendas = `${p.pedidosParaSubir.valor} vendas de ${escapar(kz(p.valorMinimoMinor.valor))} ou mais em ${p.janelaMovelDias.valor} dias, a pelo menos ${p.compradoresDistintos.valor} clientes diferentes que digam que receberam`;
  const conta = `Cada venda conta ${p.janelaAntiFraudeDias.valor} dias depois da entrega, e de cada cliente conta uma por dia${v.nivel === 0 ? ". As que fizer antes de chegar ao nível 1 não contam para aqui" : ""}.`;
  const visita = {
    falta: v.nivel === 0 ? "A visita pede-se à KAMBÁ quando a loja chegar ao nível 1." : "Falta a visita: peça-a ao seu contacto da KAMBÁ.",
    registada: "A visita está registada, e falta a KAMBÁ confirmá-la.",
    confirmada: "A KAMBÁ já visitou a loja: faltam as vendas.",
  }[v.visita];
  return `
<p data-visita="${v.visita}">Para vender até ${escapar(kz(niveis[2].tectoPedidoMinor.valor))} por encomenda paga antes da entrega, no plano pago, a loja precisa de chegar ao nível 2: ${vendas}, e uma visita da KAMBÁ. ${conta} ${visita}</p>`;
}

export function paginaDoCanal(
  nonce: string,
  v: VistaDoCanal,
  dono: CanalDoDono = PAINEL_DO_DONO,
  porAbrir: readonly FaltaDeGoLive[] = [],
  limitacao = "",
  contratos = false,
): string {
  const religar =
    (v.estado === "desligado" || v.estado === "sem_canal") && !v.restrito
      ? '<p><a href="/painel/ligar">Ligar o número de WhatsApp</a></p>'
      : "";
  const avisos =
    v.avisos.length === 0
      ? "<p>Sem avisos em vigor.</p>"
      : `<ul>${v.avisos.map((a) => `<li class="aviso">${escapar(TEXTOS_DOS_AVISOS[a] ?? a)}</li>`).join("")}</ul>`;
  const restrito = v.aviso !== null
    ? avisoDoNumero(v.aviso)
    : !v.restrito
    ? ""
    : v.estado === "desligado"
      ? '<p class="aviso">O número está suspenso. Não o volte a ligar sem falar com a equipa KAMBÁ.</p>'
      : '<p class="aviso">O número está ligado, mas com envio limitado.</p>';
  return moldura(
    nonce,
    "Canal",
    `<div class="cartao"><p>Estado: ${escapar(NOMES_DO_CANAL[v.estado] ?? v.estado)}</p>${restrito}
<p>Qualidade do número, dada pela Meta: ${escapar(qualidadeLegivel(v.qualidade))}</p>
<p>Conversas que a loja pode começar: ${escapar(escalaoLegivel(v.escalao))}</p>
<p>Nível da loja na KAMBÁ: ${v.nivel === null ? NAO_SE_SABE : `${escapar(String(v.nivel))}. Começa em 0 e sobe com as vendas concluídas.`}</p>${atePodeVenderMais(v)}
<p>Valor máximo de cada encomenda${v.porEntregar === null ? "" : " paga antes da entrega"}: ${v.tectoPedidoMinor === null ? NAO_SE_SABE : escapar(kz(v.tectoPedidoMinor))}</p>${v.porEntregar === null ? "" : porEntregar(v.porEntregar)}
<p data-canal-do-dono="${dono.canal}">${ondeFalaODono(dono.canal)}</p>${religar}</div>
${oQueFaltaParaAbrir(porAbrir)}${limitacao}${contratos ? CONTRATOS_NOVOS : ""}<h2>Avisos</h2>${avisos}`,
    limitacao === "" ? "" : `<script nonce="${escapar(nonce)}">${GUIAO_DA_LIMITACAO}</script>`,
  );
}

/** O guião do recurso de uma loja limitada (KAM-529). **Literal**, pela razão do dos produtos. */
export const GUIAO_DA_LIMITACAO = [
  "document.querySelectorAll('form.limitacao').forEach(function (f) {",
  "  f.addEventListener('submit', async function (ev) {",
  "    ev.preventDefault();",
  "    var botao = f.querySelector('button');",
  "    var saida = f.querySelector('.saida');",
  "    botao.disabled = true;",
  "    saida.textContent = 'A enviar...';",
  "    try {",
  "      var r = await fetch('/painel/limitacao/recurso', { method: 'POST', credentials: 'same-origin',",
  "        headers: { 'content-type': 'application/json' }, body: '{}' });",
  "      if (r.ok) { window.location.reload(); return; }",
  "      var j = await r.json().catch(function () { return {}; });",
  "      saida.textContent = r.status === 401 ? 'A sessão terminou. Entre outra vez.' : j.texto || 'Não foi possível enviar. Tente outra vez daqui a pouco.';",
  "    } catch (x) {",
  "      saida.textContent = 'Sem ligação. Tente outra vez.';",
  "    }",
  "    botao.disabled = false;",
  "  });",
  "});",
].join("\n");

/** O guião do «Já transferi» da mensalidade (KAM-605). **Literal**, pela razão do dos produtos. */
export const GUIAO_DA_TRANSFERENCIA = [
  "document.querySelectorAll('form.transferi').forEach(function (f) {",
  "  f.addEventListener('submit', async function (ev) {",
  "    ev.preventDefault();",
  "    var botao = f.querySelector('button');",
  "    var saida = f.querySelector('.saida');",
  "    botao.disabled = true;",
  "    saida.textContent = 'A enviar...';",
  "    try {",
  "      var r = await fetch('/painel/mensalidade/transferi', { method: 'POST', credentials: 'same-origin',",
  "        headers: { 'content-type': 'application/json' },",
  "        body: JSON.stringify({ mes: f.dataset.mes, referencia: f.elements.referencia.value }) });",
  "      if (r.ok) { window.location.reload(); return; }",
  "      var j = await r.json().catch(function () { return {}; });",
  "      saida.textContent = r.status === 401 ? 'A sessão terminou. Entre outra vez.' : j.texto || 'Não foi possível enviar. Tente outra vez daqui a pouco.';",
  "    } catch (x) {",
  "      saida.textContent = 'Sem ligação. Tente outra vez.';",
  "    }",
  "    botao.disabled = false;",
  "  });",
  "});",
].join("\n");

/**
 * O guião da reentrada (KAM-190). **Literal**, pela razão do dos produtos: pede
 * o código, confere-o, e vai para os produtos. Não guarda nada no navegador além
 * do bilhete numa variável, que morre com a página.
 */
const GUIAO_DA_REENTRADA = [
  "var bilhete = null, porEmail = false;",
  "var saida = document.getElementById('saida');",
  "async function enviar(rota, corpo) {",
  "  var r = await fetch(rota, { method: 'POST', credentials: 'same-origin',",
  "    headers: { 'content-type': 'application/json' }, body: JSON.stringify(corpo) });",
  "  var j = await r.json().catch(function () { return {}; });",
  "  return { r: r, j: j };",
  "}",
  "document.getElementById('pedir').addEventListener('submit', async function (ev) {",
  "  ev.preventDefault();",
  "  var x = await enviar('/painel/codigo', { telefone: ev.target.elements.telefone.value });",
  "  if (x.r.status === 429) { saida.textContent = 'Muitos pedidos desta rede. Tente daqui a uma hora.'; return; }",
  "  if (x.r.status === 503) { saida.textContent = 'Agora não conseguimos enviar códigos por SMS. Tente mais tarde, ou fale com a KAMBÁ.'; return; }",
  "  if (!x.r.ok) { saida.textContent = 'Verifique o número de telefone.'; return; }",
  "  bilhete = x.j.referencia;",
  "  porEmail = false;",
  "  document.getElementById('conferir').hidden = false;",
  "  saida.textContent = 'Se o número tiver painel, recebe um código por SMS.';",
  "});",
  "var outro = document.getElementById('por-email');",
  "if (outro) outro.addEventListener('click', async function () {",
  "  var x = await enviar('/painel/codigo', { telefone: document.getElementById('pedir').elements.telefone.value, por: 'email' });",
  "  if (x.r.status === 429) { saida.textContent = 'Muitos pedidos desta rede. Tente daqui a uma hora.'; return; }",
  "  if (!x.r.ok) { saida.textContent = 'Verifique o número de telefone.'; return; }",
  "  bilhete = x.j.referencia;",
  "  porEmail = true;",
  "  saida.textContent = 'Se tiver um email confirmado no painel, recebe lá um código. Procure também na pasta de spam.';",
  "});",
  "document.getElementById('conferir').addEventListener('submit', async function (ev) {",
  "  ev.preventDefault();",
  "  var codigo = ev.target.elements.codigo.value, x = null;",
  // Quem pediu por email pode ter encontrado o SMS entretanto: o código de um não serve no outro, e tentam-se os dois.
  "  if (porEmail) x = await enviar('/painel/verificar', { referencia: bilhete, codigo: codigo, por: 'email' });",
  "  if (!x || x.r.status === 401) x = await enviar('/painel/verificar', { referencia: bilhete, codigo: codigo, por: 'sms' });",
  "  if (x.r.ok) { window.location.assign('/painel/produtos'); return; }",
  "  saida.textContent = 'O código não está certo, ou já passou o prazo. Peça outro.';",
  "});",
].join("\n");

/**
 * A página de quem não tem sessão. Não diz se a sessão existiu.
 *
 * **Com a reentrada** (KAM-190): o telefone, e o código que chega por SMS. Não
 * depende da sessão do registo — ver a nota do `./rotas_entrada.ts`.
 */
export function paginaSemSessao(nonce: string): string {
  return `<!doctype html><html lang="pt-AO"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Entrar — KAMBÁ</title>${estilo(nonce)}</head>
<body><h1>Entrar no painel</h1><p>A sua sessão terminou ou não existe. Entre outra vez com o código que recebe por SMS.</p>
<form id="pedir" method="post" class="cartao"><label>Telefone <input name="telefone" type="tel" inputmode="tel" autocomplete="tel" required></label>
<button type="submit">Receber código</button></form>
<form id="conferir" method="post" class="cartao" hidden><p>${VALIDADE_DO_CODIGO} Se passar, peça outro.</p>${PROCURAR_O_SMS}<label>Código <input name="codigo" inputmode="numeric" pattern="[0-9]*" autocomplete="one-time-code" required></label>
<button type="submit">Entrar</button>${
    codigoPorEmailLigado(process.env) ? ' <button type="button" id="por-email">Não recebi o SMS: mandar para o meu email</button>' : ""
  }</form>
<p id="saida" role="status"></p>
<script nonce="${escapar(nonce)}">${GUIAO_DA_REENTRADA}</script></body></html>`;
}

/**
 * O guião do código da ligação (KAM-190). Literal, pela razão do dos produtos.
 * O bilhete vem num atributo `data-` (escapado), e o código certo leva ao
 * `/ligar` do KAM-093.
 */
const GUIAO_DA_LIGACAO = [
  "var f = document.getElementById('conferir');",
  "var saida = document.getElementById('saida');",
  "f.addEventListener('submit', async function (ev) {",
  "  ev.preventDefault();",
  "  var r = await fetch('/painel/verificar', { method: 'POST', credentials: 'same-origin',",
  "    headers: { 'content-type': 'application/json' },",
  "    body: JSON.stringify({ referencia: f.dataset.bilhete, codigo: f.elements.codigo.value, destino: 'ligar' }) });",
  "  var j = await r.json().catch(function () { return {}; });",
  "  if (r.ok && j.seguinte === '/ligar') { window.location.assign('/ligar'); return; }",
  "  saida.textContent = r.status === 429 ? 'Muitas tentativas desta rede. Tente daqui a uma hora.' : 'O código não está certo, ou já passou o prazo. Recarregue a página para receber outro.';",
  "});",
].join("\n");

/**
 * O passo do código antes da ligação (KAM-190). O código foi mandado ao telefone
 * registado no onboarding; a página não diz qual é.
 */
export function paginaDoCodigoDaLigacao(nonce: string, bilhete: string): string {
  return moldura(
    nonce,
    "Ligar o número",
    `<p>Mandámos um código por SMS para o telefone com que se registou. Escreva-o para continuar. ${VALIDADE_DO_CODIGO} Se passar, recarregue a página para receber outro. Se não chegar, espere uma hora e recarregue outra vez.</p>
${PROCURAR_O_SMS}
<form id="conferir" method="post" class="cartao" data-bilhete="${escapar(bilhete)}"><label>Código <input name="codigo" inputmode="numeric" pattern="[0-9]*" autocomplete="one-time-code" required></label>
<button type="submit">Continuar</button></form><p id="saida" role="status"></p>`,
    `<script nonce="${escapar(nonce)}">${GUIAO_DA_LIGACAO}</script>`,
  );
}

/**
 * A ligação fechada: o caso já não está no passo do ES, que é o único em que o
 * `/ligar` do KAM-093 abre. **Não manda SMS nem mostra o formulário.**
 */
export function paginaDaLigacaoFechada(nonce: string): string {
  return moldura(
    nonce,
    "Ligar o número",
    "<p>O passo de ligação do número não está disponível para a sua loja neste momento. Contacte a equipa KAMBÁ.</p>",
  );
}

/** O envio de SMS desligado (KAM-574): não há código, e di-lo. */
export function paginaSemCodigos(nonce: string): string {
  return moldura(nonce, "Ligar o número", "<p>Agora não conseguimos enviar códigos por SMS. Fale com a equipa KAMBÁ.</p>");
}

/** A página de um recurso que não existe — ou que não é deste dono. A mesma. */
/**
 * A página Social (KAM-246), com o corpo já montado por `corpoDoSocial`
 * (`./social.ts`), que escapa tudo o que vem de fora. Aqui só a moldura.
 */
export function paginaDoSocial(nonce: string, corpo: string): string {
  return moldura(nonce, "Social", corpo);
}

export function paginaIndisponivel(nonce: string): string {
  return moldura(nonce, "Sem resposta", "<p>Não conseguimos abrir esta página agora. Tente outra vez daqui a pouco.</p>");
}

export function paginaNaoEncontrada(nonce: string): string {
  return moldura(nonce, "Não encontrado", "<p>Não encontrámos o que procura.</p>");
}
