/**
 * A página «Devoluções» do painel (KAM-404): o dinheiro a devolver, e o extracto do banco.
 *
 *     GET   /painel/devolucoes            os casos, e as entradas do extracto por associar
 *     GET   /painel/devolucoes/modelo     o modelo do extracto, para descarregar
 *     POST  /painel/devolucoes            uma acção do dono, em JSON (`lerAccao`)
 *     POST  /painel/devolucoes/extracto   o ficheiro: o corpo são os bytes (`text/csv`)
 *
 * Quem lê o ficheiro, decide e guarda é o COM (`devolucoes/` de lá). **A plataforma não
 * move dinheiro** (ADR-004): a página regista o que a loja já fez no banco dela, e diz-o.
 *
 * Sem a `COM_REEMBOLSOS_DO_DONO`, as rotas respondem 404 e o menu não mostra a página.
 */

import { randomBytes } from "node:crypto";

import type { Hono } from "hono";

import type { Actor, Resposta } from "./comercio.ts";
import { FORMA_DA_CHAVE, type Deduplicacao, type Guardada } from "./idempotencia.ts";
import { lerAte } from "@kamba/core-ts";
import type { MotivoDeErro, RotaDoPainel } from "./metricas.ts";
import { cabecalhos, diaEmLuanda, escapar, kz, moldura, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";

/** Um caso, como o COM o devolve ao dono. */
export interface Caso {
  readonly id: string;
  readonly numeroPublico: string;
  readonly motivo: string;
  readonly valorMinor: bigint;
  /** `null` enquanto o dono não decide. */
  readonly desfecho: string | null;
  readonly provaRef: string | null;
  readonly criadoAt: string;
  readonly prazoAt: string;
  readonly atrasado: boolean;
  readonly podeCredito: boolean;
  readonly falha: { readonly motivo: string; readonly em: string } | null;
  /** Outro caso da mesma encomenda e do mesmo valor: `por_resolver` ou `tratado`. */
  readonly repetido: string | null;
}

/** Uma entrada do extracto. */
export interface Entrada {
  readonly id: string;
  readonly data: string;
  readonly valorMinor: bigint;
  readonly referencia: string;
  readonly estado: string;
  readonly numeroPublico: string | null;
  /** A devolução desta entrada: `por_abrir`, `por_resolver`, `resolvido`, ou nenhuma. */
  readonly caso: string | null;
  readonly versao: number;
}

/** Uma encomenda entregue que o cliente diz que não recebeu (KAM-676). `valorMinor`: o que falta devolver. */
export interface NaoRecebida {
  readonly orderId: string;
  readonly numeroPublico: string;
  readonly valorMinor: bigint;
}

export interface ListaDeCasos {
  readonly naoRecebidas: readonly NaoRecebida[];
  readonly casos: readonly Caso[];
  readonly prazoDias: number;
}

export interface ListaDeEntradas {
  readonly entradas: readonly Entrada[];
  readonly porAssociar: number;
}

export type Extracto =
  | { readonly conteudo: Uint8Array }
  | { readonly data: string; readonly valorKz: string; readonly referencia: string; readonly outra: boolean };

export type ResultadoDoExtracto =
  | { readonly aceite: false; readonly motivo: string; readonly coluna: string | null }
  | {
      readonly aceite: true;
      readonly novas: number;
      readonly repetidas: number;
      readonly associadas: number;
      readonly recusadas: readonly { readonly numero: number; readonly motivo: string }[];
    };

/**
 * `motivo` diz porque a acção não se fez: uma das chaves dos `TEXTOS_DAS_RECUSAS`. `juntou`: a
 * entrada ficou numa devolução que já havia, em vez de abrir outra.
 */
export type Feito = { readonly feito: true; readonly juntou?: boolean } | { readonly feito: false; readonly motivo: string };

export interface Resolucao {
  readonly casoId: string;
  readonly desfecho: string;
  readonly motivoDaFalha: string | null;
  readonly provaRef: string | null;
}

export interface Associacao {
  readonly entradaId: string;
  readonly versao: number;
  readonly destino: string;
  readonly numeroPublico: string | null;
  /** A resposta ao `caso_ja_decidido`: é o dinheiro que a loja já devolveu, ou outro. */
  readonly mesmoDinheiro: boolean | null;
}

/** O que a página pede ao COM. O tenant é o da sessão, como no `Comercio`. */
export interface DevolucoesDoPainel {
  listarCasos(tenantId: string, a: Actor): Promise<Resposta<ListaDeCasos>>;
  listarEntradas(tenantId: string, a: Actor): Promise<Resposta<ListaDeEntradas>>;
  resolverCaso(tenantId: string, a: Actor, r: Resolucao): Promise<Resposta<Feito>>;
  devolverTudo(tenantId: string, a: Actor, orderId: string): Promise<Resposta<Feito>>;
  associarEntrada(tenantId: string, a: Actor, x: Associacao): Promise<Resposta<Feito>>;
  carregarExtracto(tenantId: string, a: Actor, e: Extracto): Promise<Resposta<ResultadoDoExtracto>>;
}

/** O tecto do ficheiro: o `BYTES_MAXIMOS_DO_EXTRACTO` do COM, que o ensaio confronta. */
export const EXTRACTO_MAXIMO = 256 * 1024;
export const CORPO_MAXIMO_DA_ACCAO = 2 * 1024;

/** O modelo a descarregar. **Uma cópia do `MODELO_DO_EXTRACTO` do COM**, que o ensaio confronta. */
export const MODELO_DO_EXTRACTO = "\ufeffdata;valor_kz;referencia\r\n24/12/2026;12500,00;TRF000123\r\n";

export const TEXTOS_DOS_MOTIVOS: Readonly<Record<string, string>> = {
  pagamento_duplicado: "O cliente pagou a mais: a encomenda já estava paga.",
  pagamento_apos_cancelamento: "O dinheiro chegou depois de a encomenda ser cancelada ou expirar.",
  disputa: "O pagamento desta encomenda é para devolver.",
  entrega_falhada: "A entrega falhou, e o pagamento é para devolver.",
  correccao_da_loja: "A loja decidiu devolver uma parte desta encomenda.",
};

export const TEXTOS_DA_FALHA: Readonly<Record<string, string>> = {
  conta_errada: "A conta do cliente está errada",
  recusado_pelo_banco: "O banco recusou a transferência",
  cliente_nao_responde: "O cliente não responde",
  outro: "Outro motivo",
};

export const TEXTOS_DOS_DESFECHOS: Readonly<Record<string, string>> = {
  reembolsado: "Devolvido",
  credito: "Guardado como crédito",
  engano: "Anulado: não havia nada a devolver",
};

const TEXTOS_DO_REPETIDO: Readonly<Record<string, string>> = {
  por_resolver:
    "Há outro caso por resolver com a mesma encomenda e o mesmo valor. Confirme no banco se o cliente pagou mesmo duas vezes a mais, para não devolver em dobro.",
  tratado:
    "A loja já tratou uma devolução deste valor nesta encomenda. Se for o mesmo dinheiro, escolha «Não há nada a devolver».",
};

const TEXTOS_DO_CASO: Readonly<Record<string, string>> = {
  por_abrir: " A devolução está a ser registada.",
  por_resolver: " Há uma devolução por resolver.",
};

export const TEXTOS_DOS_DESTINOS: Readonly<Record<string, string>> = {
  pagamento: "Pagou a encomenda",
  excedente: "Dinheiro a mais da encomenda",
  fora: "Não é de uma encomenda",
};

/** Porque uma acção não se fez. As chaves são as do COM, que o ensaio confronta. */
export const TEXTOS_DAS_RECUSAS: Readonly<Record<string, string>> = {
  caso_desconhecido: "Este caso já não existe. Recarregue a página.",
  caso_ja_resolvido: "Este caso já está resolvido. Recarregue a página para ver como ficou.",
  sem_credito: "Este dinheiro é o da encomenda: só se pode devolver.",
  encomenda_mudou: "A encomenda mudou entretanto e já não aceita a devolução. Veja a encomenda antes de repetir.",
  ja_a_devolver: "Esta devolução já está pedida. Recarregue a página para a ver em «Por resolver».",
  nao_se_queixou: "O cliente já disse que recebeu, ou a KAMBÁ já deu esta entrega por feita. Recarregue a página.",
  entrada_desconhecida: "Esta entrada já não existe. Recarregue a página.",
  entrada_mudou: "Esta entrada já foi tratada. Recarregue a página para ver como ficou.",
  encomenda_desconhecida: "Não há nenhuma encomenda com esse número. Confirme as oito letras e algarismos.",
  encomenda_por_pagar:
    "Essa encomenda ainda não está paga. O extracto não confirma pagamentos: se o dinheiro é dela, confirme primeiro o pagamento.",
  valor_diferente: "O valor é menor do que o total dessa encomenda. Confirme o número.",
  encomenda_ja_tem_entrada: "Essa encomenda já tem a transferência que a pagou. Se esta é outra, escolha «Dinheiro a mais».",
  caso_por_abrir:
    "Já há uma devolução deste valor a ser registada. Espere que apareça em «Por resolver» e tente outra vez. Se continuar assim, fale com o apoio da KAMBÁ.",
  caso_ja_decidido:
    "A loja já tratou uma devolução deste valor nesta encomenda. Esta transferência é esse mesmo dinheiro, ou é outra que o cliente fez a mais?",
};

export const TEXTOS_DO_EXTRACTO: Readonly<Record<string, string>> = {
  demasiado_grande: "O ficheiro passa de 256 KB. Divida-o por meses.",
  nao_e_csv: "Não conseguimos ler o ficheiro. Na folha de cálculo, guarde-o como CSV e carregue-o outra vez.",
  coluna_desconhecida: "Há uma coluna que não é do modelo. Deixe só data, valor_kz e referencia.",
  coluna_repetida: "Há uma coluna repetida.",
  coluna_em_falta: "Falta uma coluna do modelo.",
  sem_linhas: "O ficheiro não tem nenhuma linha.",
  linhas_a_mais: "O ficheiro passa de 2 000 linhas. Divida-o por meses.",
};

export const TEXTOS_DA_ENTRADA: Readonly<Record<string, string>> = {
  colunas_a_mais: "tem mais células do que o cabeçalho",
  data_invalida: "a data não se percebe; escreva-a como 24/12/2026",
  data_no_futuro: "a data ainda não chegou",
  valor_invalido: "o valor não se percebe; escreva-o como 12500 ou 12500,50, e separe as colunas com ponto e vírgula",
  valor_de_saida: "é dinheiro que saiu, e aqui só entram os recebidos",
  referencia_invalida: "a referência só leva números e letras, sem espaços, nomes, telefones nem IBAN",
};

const ERROS: Readonly<Record<string, string>> = {
  campos: "Confirme os campos.",
  resolver: "O número da transferência só leva números e letras, sem espaços, nomes, telefones nem IBAN.",
  associar: "Escreva o número da encomenda, com as oito letras e algarismos.",
  indisponivel: "Não foi possível gravar. Tente outra vez daqui a pouco.",
};

/**
 * O guião da página. **Literal**, pela razão do `GUIAO_DOS_PRODUTOS`. A chave é uma por
 * conteúdo: repetir o mesmo toque depois de uma resposta perdida não decide duas vezes.
 */
export const GUIAO_DAS_DEVOLUCOES = [
  "async function enviar(url, opcoes, saida) {",
  "  saida.textContent = 'A gravar...';",
  "  try {",
  "    var r = await fetch(url, Object.assign({ method: 'POST', credentials: 'same-origin' }, opcoes));",
  "    var j = await r.json().catch(function () { return {}; });",
  "    if (r.status === 401) { saida.textContent = 'A sessão terminou. Entre outra vez.'; return; }",
  "    if (r.ok && !j.texto) { window.location.reload(); return; }",
  "    saida.textContent = j.texto || 'Não foi possível gravar.';",
  "    (j.linhas || []).forEach(function (l) {",
  "      var p = document.createElement('p'); p.textContent = l; saida.appendChild(p); });",
  "    (j.escolhas || []).forEach(function (e) {",
  "      var b = document.createElement('button'); b.type = 'submit';",
  "      b.name = e.nome; b.value = e.valor; b.textContent = e.texto; saida.appendChild(b); });",
  "    if (r.ok) {",
  "      var a = document.createElement('a'); a.href = '/painel/devolucoes'; a.textContent = 'Ver a lista';",
  "      saida.appendChild(document.createElement('br')); saida.appendChild(a); }",
  "  } catch (x) { saida.textContent = 'Sem ligação. Tente outra vez.'; }",
  "}",
  "document.querySelectorAll('form.accao').forEach(function (f) {",
  "  var saida = f.querySelector('.saida'), botoes = f.querySelectorAll('button');",
  "  var ultimo = '', chave = '';",
  "  f.addEventListener('submit', async function (ev) {",
  "    ev.preventDefault();",
  "    var b = ev.submitter;",
  "    if (b && b.dataset.confirmar && !window.confirm(b.dataset.confirmar)) return;",
  "    var o = Object.assign({}, f.dataset);",
  "    new FormData(f).forEach(function (v, k) { o[k] = String(v).trim(); });",
  "    if (b && b.name) o[b.name] = b.value;",
  "    var corpo = JSON.stringify(o);",
  "    if (corpo !== ultimo) { ultimo = corpo; chave = crypto.randomUUID(); }",
  "    botoes.forEach(function (x) { x.disabled = true; });",
  "    await enviar('/painel/devolucoes', {",
  "      headers: { 'content-type': 'application/json', 'idempotency-key': chave }, body: corpo }, saida);",
  "    botoes.forEach(function (x) { x.disabled = false; });",
  "  });",
  "});",
  "var ex = document.getElementById('extracto');",
  "ex.addEventListener('submit', async function (ev) {",
  "  ev.preventDefault();",
  "  var saida = ex.querySelector('.saida'), botao = ex.querySelector('button');",
  "  var ficheiro = ex.elements.ficheiro.files[0];",
  "  if (!ficheiro) { saida.textContent = 'Escolha o ficheiro primeiro.'; return; }",
  "  if (ficheiro.size > Number(ex.dataset.maximo)) { saida.textContent = ex.dataset.grande; return; }",
  "  botao.disabled = true;",
  "  await enviar('/painel/devolucoes/extracto', { headers: { 'content-type': 'text/csv' }, body: ficheiro }, saida);",
  "  botao.disabled = false;",
  "});",
].join("\n");

const SAIDA = '<div class="saida" role="status"></div>';

/** `2026-12-24` como `24/12/2026`. */
function dia(iso: string): string {
  return iso.split("-").reverse().join("/");
}

function cartaoDoCaso(c: Caso): string {
  const motivo = TEXTOS_DOS_MOTIVOS[c.motivo] ?? c.motivo;
  const cabeca = `<h3>${escapar(kz(c.valorMinor))}, encomenda ${escapar(c.numeroPublico)}</h3><p>${escapar(motivo)}</p>`;
  if (c.desfecho !== null) {
    const prova = c.provaRef === null ? "" : ` Referência: ${escapar(c.provaRef)}.`;
    return `<div class="cartao">${cabeca}<p>${escapar(TEXTOS_DOS_DESFECHOS[c.desfecho] ?? c.desfecho)}.${prova}</p></div>`;
  }
  const prazo = dia(diaEmLuanda(c.prazoAt));
  const avisos = [
    c.atrasado ? `<p class="aviso">Passou do prazo da loja (${prazo}) e continua por resolver.</p>` : `<p>Resolver até ${prazo}.</p>`,
    c.falha === null
      ? ""
      : `<p class="aviso">A última tentativa, a ${dia(diaEmLuanda(c.falha.em))}, falhou: ${escapar((TEXTOS_DA_FALHA[c.falha.motivo] ?? c.falha.motivo).toLowerCase())}.</p>`,
    c.repetido === null ? "" : `<p class="aviso">${escapar(TEXTOS_DO_REPETIDO[c.repetido] ?? "")}</p>`,
  ].join("");
  const credito = c.podeCredito
    ? ' <button type="submit" name="desfecho" value="credito" data-confirmar="Guardar este valor como crédito do cliente? Fica o registo: o crédito não se desconta sozinho na próxima compra.">Guardar como crédito</button> <button type="submit" name="desfecho" value="engano" data-confirmar="Confirmou no banco que este dinheiro não entrou a mais? O caso fecha sem devolução, e fica registado.">Não há nada a devolver</button>'
    : "";
  const falhas = Object.entries(TEXTOS_DA_FALHA)
    .map(([v, nome]) => `<option value="${v}">${escapar(nome)}</option>`)
    .join("");
  return `<div class="cartao">${cabeca}${avisos}
<form class="accao" data-accao="resolver" data-caso="${escapar(c.id)}">
<label>Número da transferência que fez (pode ficar vazio) <input name="prova" maxlength="40" autocomplete="off"></label>
<button type="submit" name="desfecho" value="reembolsado" data-confirmar="Já fez a transferência para o cliente? A KAMBÁ não move o dinheiro: isto só regista que a loja o devolveu.">Já devolvi o dinheiro</button>${credito}
${SAIDA}</form>
<details><summary>A devolução falhou</summary><form class="accao" data-accao="resolver" data-caso="${escapar(c.id)}">
<label>Porquê <select name="falha">${falhas}</select></label>
<button type="submit" name="desfecho" value="falhou">Registar, e deixar por resolver</button>${SAIDA}</form></details></div>`;
}

function cartaoDaNaoRecebida(n: NaoRecebida): string {
  return `<div class="cartao"><h3>${escapar(kz(n.valorMinor))}, encomenda ${escapar(n.numeroPublico)}</h3>
<p>Fale com o cliente. Se ele afinal recebeu, peça-lhe que o diga na conversa com a loja. Se não recebeu, devolva-lhe o dinheiro.</p>
<form class="accao" data-accao="devolver" data-encomenda="${escapar(n.orderId)}">
<button type="submit" data-confirmar="Vai devolver ${escapar(kz(n.valorMinor))} a este cliente? A KAMBÁ não move o dinheiro: a loja transfere da conta dela, e regista-o em «Por resolver». A encomenda deixa de contar como venda entregue, e o nível da loja na KAMBÁ pode descer.">Vou devolver o dinheiro todo</button>${SAIDA}</form></div>`;
}

function cartaoDaEntrada(e: Entrada): string {
  const referencia = e.referencia === "" ? "sem referência" : `referência ${escapar(e.referencia)}`;
  const cabeca = `<p><strong>${escapar(kz(e.valorMinor))}</strong>, ${dia(escapar(e.data))}, ${referencia}</p>`;
  const accao = `<form class="accao" data-accao="associar" data-entrada="${escapar(e.id)}" data-versao="${e.versao}">`;
  if (e.estado !== "por_associar") {
    const de = e.numeroPublico === null ? "" : ` ${escapar(e.numeroPublico)}`;
    return `<div class="cartao">${cabeca}<p>${escapar(TEXTOS_DOS_DESTINOS[e.estado] ?? e.estado)}${de}.${escapar(TEXTOS_DO_CASO[e.caso ?? ""] ?? "")}</p>
${accao}<button type="submit" name="destino" value="por_associar">Desfazer</button>${SAIDA}</form></div>`;
  }
  return `<div class="cartao">${cabeca}${accao}
<label>Número da encomenda <input name="numero" maxlength="8" autocomplete="off" autocapitalize="characters"></label>
<button type="submit" name="destino" value="pagamento">${escapar(TEXTOS_DOS_DESTINOS["pagamento"]!)}</button>
<button type="submit" name="destino" value="excedente" data-confirmar="Os ${escapar(kz(e.valorMinor))} são todos para devolver? Se esta transferência também pagou a encomenda, escolha «${escapar(TEXTOS_DOS_DESTINOS["pagamento"]!)}»: só a diferença fica para devolver.">Dinheiro a mais</button>
<button type="submit" name="destino" value="fora">${escapar(TEXTOS_DOS_DESTINOS["fora"]!)}</button>${SAIDA}</form></div>`;
}

export function paginaDasDevolucoes(nonce: string, l: ListaDeCasos, x: ListaDeEntradas): string {
  const porResolver = l.casos.filter((c) => c.desfecho === null);
  const resolvidos = l.casos.filter((c) => c.desfecho !== null);
  const atrasados = porResolver.filter((c) => c.atrasado).length;
  const lembrete =
    atrasados === 0
      ? ""
      : `<p class="aviso" role="alert">${atrasados === 1 ? "Há 1 devolução que passou" : `Há ${atrasados} devoluções que passaram`} do prazo de ${l.prazoDias} ${l.prazoDias === 1 ? "dia" : "dias"} da loja.</p>`;
  const porAssociar = x.entradas.filter((e) => e.estado === "por_associar");
  const tratadas = x.entradas.filter((e) => e.estado !== "por_associar");
  const escondidas =
    x.porAssociar > porAssociar.length ? `<p>Mostram-se as ${porAssociar.length} mais recentes de ${x.porAssociar}.</p>` : "";
  const dobrada = (titulo: string, cartoes: readonly string[]): string =>
    cartoes.length === 0 ? "" : `<details><summary>${titulo} (${cartoes.length})</summary>${cartoes.join("\n")}</details>`;
  return moldura(
    nonce,
    "Devoluções",
    `${lembrete}<p>Quando um cliente paga a mais, a devolução aparece aqui. A KAMBÁ não move dinheiro: a loja devolve da conta dela e regista aqui que o fez.</p>
${l.naoRecebidas.length === 0 ? "" : `<h2>Clientes que dizem que não receberam</h2>${l.naoRecebidas.map(cartaoDaNaoRecebida).join("\n")}`}
<h2>Por resolver</h2>${porResolver.length === 0 ? "<p>Não há devoluções por resolver.</p>" : porResolver.map(cartaoDoCaso).join("\n")}
${dobrada("Resolvidas", resolvidos.map(cartaoDoCaso))}
<h2>Extracto do banco</h2>
<p>Carregue os recebimentos do banco para ver que transferências ainda não têm encomenda. Copie só a data, o valor e a referência: nunca nomes, telefones ou IBAN de clientes.</p>
<p><a href="/painel/devolucoes/modelo">Descarregar o modelo</a></p>
<form id="extracto" class="cartao" data-maximo="${EXTRACTO_MAXIMO}" data-grande="${escapar(TEXTOS_DO_EXTRACTO["demasiado_grande"]!)}">
<label>Ficheiro CSV <input type="file" name="ficheiro" accept=".csv,text/csv" required></label>
<button type="submit">Carregar</button>${SAIDA}</form>
<details><summary>Escrever uma transferência à mão</summary><form class="accao cartao" data-accao="escrever">
<label>Data <input name="data" required placeholder="24/12/2026" autocomplete="off"></label>
<label>Valor em Kz <input name="valor_kz" required inputmode="decimal" autocomplete="off"></label>
<label>Referência (pode ficar vazia) <input name="referencia" maxlength="40" autocomplete="off"></label>
<button type="submit">Acrescentar</button>${SAIDA}</form></details>
<h2>Transferências por associar</h2>${escondidas}${porAssociar.length === 0 ? "<p>Não há transferências por associar.</p>" : porAssociar.map(cartaoDaEntrada).join("\n")}
${dobrada("Já associadas", tratadas.map(cartaoDaEntrada))}`,
    `<script nonce="${escapar(nonce)}">${GUIAO_DAS_DEVOLUCOES}</script>`,
  );
}

type Accao =
  | { readonly tipo: "devolver"; readonly orderId: string }
  | { readonly tipo: "resolver"; readonly resolucao: Resolucao }
  | { readonly tipo: "associar"; readonly associacao: Associacao }
  | { readonly tipo: "escrever"; readonly escrita: Extract<Extracto, { data: string }> };

/** O corpo do `POST`, ou `null`. A página manda tudo em cadeias; os limites são do COM. */
export function lerAccao(corpo: unknown): Accao | null {
  if (typeof corpo !== "object" || corpo === null || Array.isArray(corpo)) return null;
  const c = corpo as Record<string, unknown>;
  const texto = (nome: string): string => (typeof c[nome] === "string" ? c[nome] : "").trim();
  if (c["accao"] === "resolver") {
    const desfecho = texto("desfecho");
    const prova = desfecho === "reembolsado" ? texto("prova").toUpperCase() : "";
    const falha = desfecho === "falhou" ? texto("falha") : "";
    return {
      tipo: "resolver",
      resolucao: { casoId: texto("caso"), desfecho, motivoDaFalha: falha || null, provaRef: prova || null },
    };
  }
  if (c["accao"] === "devolver") return { tipo: "devolver", orderId: texto("encomenda") };
  if (c["accao"] === "associar") {
    // `excedente:mesmo` e `excedente:outro` são as respostas ao `caso_ja_decidido`.
    const [destino = "", dinheiro] = texto("destino").split(":");
    const versao = Number(texto("versao"));
    if (!Number.isInteger(versao) || versao < 1) return null;
    const numero = destino === "pagamento" || destino === "excedente" ? texto("numero").toUpperCase() : null;
    const mesmoDinheiro = dinheiro === "mesmo" ? true : dinheiro === "outro" ? false : null;
    return { tipo: "associar", associacao: { entradaId: texto("entrada"), versao, destino, numeroPublico: numero, mesmoDinheiro } };
  }
  if (c["accao"] === "escrever") {
    const outra = texto("outra") === "sim";
    return { tipo: "escrever", escrita: { data: texto("data"), valorKz: texto("valor_kz"), referencia: texto("referencia"), outra } };
  }
  return null;
}

/** O que o dono lê depois de carregar: o que entrou, e cada linha que não entrou. */
function relatorio(r: Extract<ResultadoDoExtracto, { aceite: true }>): { texto: string; linhas: string[] } {
  const partes = [
    `${r.novas} ${r.novas === 1 ? "transferência nova" : "transferências novas"}`,
    `${r.associadas} ${r.associadas === 1 ? "associada" : "associadas"} pelo número da encomenda`,
  ];
  if (r.repetidas > 0) partes.push(`${r.repetidas} já cá ${r.repetidas === 1 ? "estava" : "estavam"}`);
  if (r.recusadas.length > 0) partes.push(`${r.recusadas.length} por corrigir`);
  return {
    texto: `${partes.join(", ")}.`,
    linhas: r.recusadas.map((l) => `Linha ${l.numero}: ${TEXTOS_DA_ENTRADA[l.motivo] ?? l.motivo}.`),
  };
}

function guardadaDoExtracto(r: Resposta<ResultadoDoExtracto>, escrita: boolean): Guardada {
  if (r.tipo !== "ok") return recusada(503, ERROS["indisponivel"]!);
  const v = r.valor;
  if (!v.aceite) {
    const coluna = v.coluna === null ? "" : ` A coluna é «${v.coluna}».`;
    return recusada(400, `${TEXTOS_DO_EXTRACTO[v.motivo] ?? v.motivo}${coluna}`);
  }
  const [primeira] = v.recusadas;
  if (escrita && primeira !== undefined) {
    return recusada(400, `Não entrou: ${TEXTOS_DA_ENTRADA[primeira.motivo] ?? primeira.motivo}.`);
  }
  if (escrita && v.novas === 0) {
    return recusada(409, "Já cá está uma transferência igual: a mesma data, o mesmo valor e a mesma referência.", [
      { nome: "outra", valor: "sim", texto: "É outra transferência: acrescentar" },
    ]);
  }
  return { estado: 200, corpo: relatorio(v) };
}

/** **Só um sucesso se guarda**: o mesmo pedido tem de poder entrar quando a razão passa. */
function recusada(estado: number, texto: string, escolhas?: readonly Escolha[]): Guardada {
  const corpo = { erro: estado === 409 ? "recusado" : "invalido", texto, ...(escolhas === undefined ? {} : { escolhas }) };
  return { estado, corpo, guardar: false };
}

/** Um botão que o guião acrescenta ao formulário: a pergunta que só o dono sabe responder. */
interface Escolha {
  readonly nome: string;
  readonly valor: string;
  readonly texto: string;
}

function guardadaDaAccao(v: Feito, accao: Accao): Guardada {
  if (v.feito) {
    const texto = "Esta transferência é o dinheiro de uma devolução que já havia: não se abriu outra.";
    return { estado: 200, corpo: v.juntou === true ? { texto } : {} };
  }
  const texto = TEXTOS_DAS_RECUSAS[v.motivo] ?? v.motivo;
  if (v.motivo !== "caso_ja_decidido" || accao.tipo !== "associar") return recusada(409, texto);
  const { destino } = accao.associacao;
  return recusada(409, texto, [
    { nome: "destino", valor: `${destino}:mesmo`, texto: "É o mesmo dinheiro" },
    { nome: "destino", valor: `${destino}:outro`, texto: "É outra, abrir uma devolução" },
  ]);
}

/** A sessão já verificada, como o `./rotas.ts` a entrega. */
interface SessaoAberta {
  readonly tenantId: string;
  readonly actor: Actor;
  readonly renovar: Record<string, string>;
  readonly revogada: () => Promise<boolean>;
}

export interface OpcoesDasDevolucoes {
  /** Ausente com a `COM_REEMBOLSOS_DO_DONO` desligada, e as rotas dão 404. */
  readonly devolucoes: DevolucoesDoPainel | undefined;
  readonly idempotencia: Deduplicacao;
  readonly sessaoDe: (cookie: string | undefined) => Promise<SessaoAberta | null>;
  readonly pedido: (rota: RotaDoPainel) => void;
  readonly falhou: (rota: RotaDoPainel, motivo: MotivoDeErro) => void;
}

function pagina(corpo: string, estado: number, n: string, extra: Record<string, string> = {}): Response {
  return new Response(corpo, {
    status: estado,
    headers: { "content-type": "text/html; charset=utf-8", ...cabecalhos(n), ...extra },
  });
}

const MOTIVO_POR_ESTADO: Readonly<Record<number, MotivoDeErro>> = {
  401: "sem_sessao",
  404: "nao_encontrado",
  409: "conflito",
  503: "indisponivel",
};

/** Monta as quatro rotas na aplicação do painel. */
export function rotasDasDevolucoes(app: Hono, o: OpcoesDasDevolucoes): void {
  /** A sessão e o COM, ou a página de recusa. */
  const abrir = async (rota: RotaDoPainel, cookie: string | undefined) => {
    o.pedido(rota);
    const n = randomBytes(12).toString("hex");
    const sessao = await o.sessaoDe(cookie);
    if (sessao === null) {
      o.falhou(rota, "sem_sessao");
      return pagina(paginaSemSessao(n), 401, n);
    }
    if (o.devolucoes === undefined) {
      o.falhou(rota, "nao_encontrado");
      return pagina(paginaNaoEncontrada(n), 404, n, sessao.renovar);
    }
    return { n, sessao, com: o.devolucoes };
  };

  app.get("/painel/devolucoes", async (c) => {
    const aberta = await abrir("devolucoes", c.req.header("cookie"));
    if (aberta instanceof Response) return aberta;
    const { n, sessao, com } = aberta;
    const [casos, entradas] = await Promise.all([
      com.listarCasos(sessao.tenantId, sessao.actor),
      com.listarEntradas(sessao.tenantId, sessao.actor),
    ]);
    if (casos.tipo !== "ok" || entradas.tipo !== "ok") {
      o.falhou("devolucoes", "indisponivel");
      return pagina(paginaNaoEncontrada(n), 503, n, sessao.renovar);
    }
    return pagina(paginaDasDevolucoes(n, casos.valor, entradas.valor), 200, n, sessao.renovar);
  });

  app.get("/painel/devolucoes/modelo", async (c) => {
    const aberta = await abrir("devolucoes_modelo", c.req.header("cookie"));
    if (aberta instanceof Response) return aberta;
    return new Response(MODELO_DO_EXTRACTO, {
      headers: {
        "content-type": "text/csv; charset=utf-8",
        "content-disposition": 'attachment; filename="modelo-do-extracto.csv"',
        "cache-control": "no-store",
        "x-content-type-options": "nosniff",
        ...aberta.sessao.renovar,
      },
    });
  });

  const responderEm = (rota: RotaDoPainel) => (estado: number, corpo: unknown, extra: Record<string, string> = {}): Response => {
    if (estado !== 200) o.falhou(rota, MOTIVO_POR_ESTADO[estado] ?? "invalido");
    return new Response(JSON.stringify(corpo), {
      status: estado,
      headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", ...extra },
    });
  };

  // As mesmas barreiras do `PATCH /painel/produtos/:id`, pelas razões de lá: só JSON,
  // `Idempotency-Key`, corpo com tecto e a segunda leitura da revogação.
  app.post("/painel/devolucoes", async (c) => {
    o.pedido("devolucao_gravar");
    const responder = responderEm("devolucao_gravar");
    const sessao = await o.sessaoDe(c.req.header("cookie"));
    if (sessao === null) return responder(401, { erro: "sessao" });
    const { tenantId, actor, renovar } = sessao;
    const { devolucoes: com } = o;
    if (com === undefined) return responder(404, { erro: "nao_encontrado" }, renovar);
    if (!(c.req.header("content-type") ?? "").toLowerCase().startsWith("application/json")) {
      return responder(415, { erro: "tipo_de_conteudo" }, renovar);
    }
    const chave = c.req.header("idempotency-key") ?? "";
    if (!FORMA_DA_CHAVE.test(chave)) return responder(400, { erro: "idempotency_key" }, renovar);
    const bytes = await lerAte(c.req.raw, CORPO_MAXIMO_DA_ACCAO);
    let corpo: unknown = null;
    try {
      if (bytes !== null) corpo = JSON.parse(Buffer.from(bytes).toString("utf8"));
    } catch {
      // Fica `null`, e recusa-se já a seguir.
    }
    const accao = lerAccao(corpo);
    if (accao === null) return responder(400, { erro: "campos", texto: ERROS["campos"] }, renovar);

    const desfecho = await o.idempotencia.uma(tenantId, chave, `devolucao\u0000${JSON.stringify(accao)}`, async (): Promise<Guardada> => {
      if (await sessao.revogada()) return { estado: 401, corpo: { erro: "sessao" }, guardar: false };
      if (accao.tipo === "escrever") {
        return guardadaDoExtracto(await com.carregarExtracto(tenantId, actor, accao.escrita), true);
      }
      const r =
        accao.tipo === "resolver"
          ? await com.resolverCaso(tenantId, actor, accao.resolucao)
          : accao.tipo === "devolver"
          ? await com.devolverTudo(tenantId, actor, accao.orderId)
          : await com.associarEntrada(tenantId, actor, accao.associacao);
      if (r.tipo === "ok") {
        return guardadaDaAccao(r.valor, accao);
      }
      return r.tipo === "erro" && r.erro === "VALIDATION_ERROR"
        ? recusada(400, ERROS[accao.tipo]!)
        : recusada(503, ERROS["indisponivel"]!);
    });
    if (desfecho.tipo === "reutilizada") return responder(422, { erro: "idempotency_key_reutilizada" }, renovar);
    const extra = desfecho.tipo === "repetida" ? { ...renovar, "idempotent-replayed": "true" } : renovar;
    return responder(desfecho.resposta.estado, desfecho.resposta.corpo, extra);
  });

  // Sem `Idempotency-Key`: a mesma linha duas vezes é a mesma entrada, na base.
  app.post("/painel/devolucoes/extracto", async (c) => {
    o.pedido("extracto_carregar");
    const responder = responderEm("extracto_carregar");
    const sessao = await o.sessaoDe(c.req.header("cookie"));
    if (sessao === null) return responder(401, { erro: "sessao" });
    const { tenantId, actor, renovar } = sessao;
    const { devolucoes: com } = o;
    if (com === undefined) return responder(404, { erro: "nao_encontrado" }, renovar);
    if ((c.req.header("content-type") ?? "").split(";")[0]!.trim().toLowerCase() !== "text/csv") {
      return responder(415, { erro: "tipo_de_conteudo" }, renovar);
    }
    const conteudo = await lerAte(c.req.raw, EXTRACTO_MAXIMO);
    if (conteudo === null) {
      return responder(413, { erro: "invalido", texto: TEXTOS_DO_EXTRACTO["demasiado_grande"] }, renovar);
    }
    if (await sessao.revogada()) return responder(401, { erro: "sessao" });
    const { estado, corpo } = guardadaDoExtracto(await com.carregarExtracto(tenantId, actor, { conteudo }), false);
    return responder(estado, corpo, renovar);
  });
}
