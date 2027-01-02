/**
 * As variantes de um produto no painel: «Cor», «Tamanho» e o que se vende de cada combinação (KAM-389).
 *
 * A secção vive na página do produto e grava-se em `POST /painel/produtos/:id/variantes`
 * (`./rotas_produtos.ts`), só com a `COM_VARIANTES`. O que cada campo pode ter, o que se recusa e o código de
 * cada combinação são do COM (`produtos/variantes.ts` de lá). Aqui estão a forma do corpo e o que se diz ao dono.
 *
 * Os valores escrevem-se separados por vírgulas, e a tabela refaz-se ao sair do campo: mostra **todas** as
 * combinações, e as que não existem («não há preto em S») deixam-se por marcar.
 */

import type { Actor, PrecoTipo, Resposta } from "./comercio.ts";
import type { Guardada } from "./idempotencia.ts";
import { escapar } from "./pagina.ts";
import { guiaoDaSeccao } from "./seccao.ts";
import { lerKz, STOCK_MAXIMO } from "./validacao.ts";

interface Nomeado {
  readonly nome: string;
  readonly chave: string;
}
export interface CombinacaoDoPainel {
  readonly sku: string;
  readonly nome: string;
  /** A `chave` de um valor por eixo. */
  readonly valores: readonly string[];
  readonly publicada: boolean;
  readonly precoTipo: PrecoTipo;
  readonly precoMinor: bigint | null;
  readonly stockQuantidade: number | null;
  readonly stockReservada: number;
  /** O stock desta diz-se por ponto (KAM-391), na página dela. */
  readonly repartido: boolean;
}
export interface VariantesDoPainel {
  /** O do produto, também quando se leu o de uma combinação. */
  readonly sku: string;
  readonly nome: string;
  readonly eixos: readonly (Nomeado & { readonly valores: readonly Nomeado[] })[];
  readonly combinacoes: readonly CombinacaoDoPainel[];
  readonly versao: string;
}

export interface GravacaoDasVariantes {
  readonly versao: string;
  readonly nome: string;
  readonly eixos: readonly { readonly nome: string; readonly valores: readonly string[] }[];
  /** `precoMinor` vai em algarismos, e a `null` é o preço do produto. */
  readonly combinacoes: readonly { readonly valores: readonly string[]; readonly stock: number; readonly precoMinor: string | null }[];
}

/** O que o COM faz de uma gravação. Ver o `DesfechoDasVariantes` de lá. */
export interface DesfechoDasVariantes {
  readonly desfecho: "gravada" | "mudou" | "invalida" | "recusada";
  readonly campo?: string;
  readonly motivo?: string;
  /** O nome da combinação que se recusou. */
  readonly qual?: string | null;
}

/** Ausente com a flag desligada: sem secção na página, e a rota dá 404. */
export interface LojaComVariantes {
  lerVariantes(tenantId: string, a: Actor, sku: string): Promise<Resposta<VariantesDoPainel>>;
  gravarVariantes(tenantId: string, a: Actor, sku: string, g: GravacaoDasVariantes): Promise<Resposta<DesfechoDasVariantes>>;
}

/** Os limites do COM (`LIMITES_DAS_VARIANTES`), que o ensaio confronta. */
export const LIMITES = { eixos: 3, valores: 30, combinacoes: 100, letras: 20, nome: 100 } as const;
/** Cem combinações com três valores de vinte letras acentuadas. */
export const CORPO_MAXIMO_DAS_VARIANTES = 32 * 1024;

const TEXTOS: Readonly<Record<string, string>> = {
  corpo: "Não foi possível ler o que escreveu. Recarregue a página.",
  nome: `O nome do produto leva até ${LIMITES.nome} letras.`,
  eixos: `Diga o que muda de um para outro, como «Cor» ou «Tamanho», sem repetir. São até ${LIMITES.eixos}, com ${LIMITES.letras} letras cada.`,
  valores: `Escreva os valores separados por vírgulas, sem repetir, como «Azul, Preto». São até ${LIMITES.valores}, com ${LIMITES.letras} letras cada. Preços não entram aqui.`,
  combinacoes: `Marque pelo menos uma combinação, e no máximo ${LIMITES.combinacoes}.`,
  stock: "Escreva a quantidade das combinações que vende, só com algarismos e até 1 000 000. Se esgotou, escreva 0.",
  preco: "Escreva o preço em Kz, como 1500, 1 500 ou 1.500,00. Para usar o preço do produto, deixe vazio.",
  sku: "O código do produto e os nomes dos valores são compridos demais juntos, ou dois ficam iguais. Encurte os valores.",
  textos: "As regras de conteúdos não deixam publicar estes textos, ou ficaram em dúvida. Nada se gravou. Tire o que não for sobre o produto, ou escreva-o de outra forma.",
  sem_categoria: "Este produto ainda não tem categoria. Dê-lha primeiro, no ficheiro da importação.",
  sem_preco: "O produto não tem um preço fixo. Escreva o preço desta combinação, ou dê um preço fixo ao produto.",
  reservado: "Há unidades reservadas numa encomenda por pagar. Espere que se pague ou expire, e tente outra vez.",
  repartido: "O stock está dito por ponto. Volte primeiro a um só total, em «Stock em cada ponto».",
  stock_por_ponto: "O stock desta combinação diz-se por ponto. Mude-o na página dela.",
  abaixo: "Há mais unidades reservadas em encomendas por pagar do que a quantidade que escreveu.",
  sku_ocupado: "O código que esta combinação teria já é de outro produto da loja. Mude o nome do valor.",
  conflito: "Este produto mudou entretanto, talvez por uma venda. Recarregue a página para ver o que há agora.",
  nao_encontrado: "Este produto já não existe.",
  sessao: "A sessão terminou. Entre outra vez.",
  indisponivel: "Não foi possível gravar. Tente outra vez daqui a pouco.",
};

/** A resposta a uma recusa, com o texto que o dono lê. Não se guarda: o mesmo pedido pode voltar. */
export const recusaDasVariantes = (estado: number, erro: string, qual: string | null = null): Guardada => ({
  estado, corpo: { erro, texto: qual === null ? TEXTOS[erro] : `${qual}: ${TEXTOS[erro]}` }, guardar: false,
});

const saoTextos = (v: unknown): v is readonly string[] => Array.isArray(v) && v.every((t) => typeof t === "string");

/** O corpo do `POST`, ou a chave do texto que diz o que está mal. */
export function lerGravacaoDasVariantes(corpo: Record<string, unknown> | null, maximoKz: bigint): GravacaoDasVariantes | string {
  const { versao, nome, eixos, combinacoes } = corpo ?? {};
  if (typeof versao !== "string" || typeof nome !== "string" || !Array.isArray(eixos) || !Array.isArray(combinacoes)) return "corpo";
  const lidos: GravacaoDasVariantes["eixos"][number][] = [];
  for (const bruto of eixos as unknown[]) {
    const { nome: eixo, valores } = (bruto ?? {}) as Record<string, unknown>;
    if (typeof eixo !== "string" || !saoTextos(valores)) return "corpo";
    lidos.push({ nome: eixo, valores });
  }
  const lidas: GravacaoDasVariantes["combinacoes"][number][] = [];
  for (const bruta of combinacoes as unknown[]) {
    const { valores, quantidade, preco } = (bruta ?? {}) as Record<string, unknown>;
    if (!saoTextos(valores) || typeof quantidade !== "string" || typeof preco !== "string") return "corpo";
    if (!/^[0-9]{1,7}$/.test(quantidade) || Number(quantidade) > STOCK_MAXIMO) return "stock";
    // Os cêntimos só chegam aqui de um preço que já os tinha: o campo mostra-os, para uma gravação não os cortar.
    const lido = lerKz(preco);
    if (preco !== "" && (lido === null || BigInt(lido.kz) > maximoKz || BigInt(lido.kz) === 0n)) return "preco";
    lidas.push({ valores, stock: Number(quantidade), precoMinor: lido === null ? null : lido.kz + lido.centimos });
  }
  return { versao, nome, eixos: lidos, combinacoes: lidas };
}

/** O que o COM respondeu, na resposta da rota. */
export function respostaDasVariantes(r: Resposta<DesfechoDasVariantes>): Guardada {
  if (r.tipo === "conflito") return recusaDasVariantes(409, "conflito");
  if (r.tipo === "erro") {
    return r.erro === "NOT_FOUND" ? recusaDasVariantes(404, "nao_encontrado") : recusaDasVariantes(503, "indisponivel");
  }
  const { desfecho, campo = "corpo", motivo = "textos", qual = null } = r.valor;
  if (desfecho === "gravada") return { estado: 200, corpo: { gravada: true } };
  if (desfecho === "invalida") return recusaDasVariantes(400, campo in TEXTOS ? campo : "corpo");
  if (desfecho === "recusada" && motivo in TEXTOS) return recusaDasVariantes(422, motivo, qual);
  return recusaDasVariantes(409, "conflito");
}

/** As combinações todas dos eixos, pela ordem deles. */
const todas = (eixos: VariantesDoPainel["eixos"]): readonly (readonly Nomeado[])[] =>
  eixos.length === 0 ? [] : eixos.reduce<readonly (readonly Nomeado[])[]>((ate, e) => ate.flatMap((c) => e.valores.map((v) => [...c, v])), [[]]);

const kzNoCampo = (minor: bigint): string => `${minor / 100n}${minor % 100n === 0n ? "" : `,${String(minor % 100n).padStart(2, "0")}`}`;

function linha(valores: readonly Nomeado[], c: CombinacaoDoPainel | undefined, precoDoProduto: bigint | null): string {
  const nome = valores.map((v) => v.nome).join(", ");
  const preco = c === undefined || c.precoMinor === null || c.precoMinor === precoDoProduto ? "" : kzNoCampo(c.precoMinor);
  const reservadas = c === undefined || c.stockReservada === 0 ? "" : ` (${c.stockReservada} ${c.stockReservada === 1 ? "reservada" : "reservadas"})`;
  const porPonto = c?.repartido === true ? " readonly" : "";
  const pagina = c === undefined ? "" : `<br><a href="/painel/produtos/${escapar(encodeURIComponent(c.sku))}">Código de barras${c.repartido ? " e stock por ponto" : ""}</a>`;
  return `<tr data-valores="${escapar(JSON.stringify(valores.map((v) => v.nome)))}"><td><label><input type="checkbox"${c === undefined ? "" : " checked"}> ${escapar(nome)}</label>${reservadas}${pagina}</td>
<td><input class="quantidade" aria-label="Quantidade de ${escapar(nome)}" inputmode="numeric" size="6" value="${c?.stockQuantidade ?? ""}"${porPonto}></td>
<td><input class="preco" aria-label="Preço de ${escapar(nome)}" inputmode="decimal" size="8" placeholder="o do produto" value="${preco}"></td></tr>`;
}

/**
 * A secção da página do produto. Com `null` não se leu: não se mostra vazia. Na página de uma combinação
 * fica só o caminho para o produto dela.
 */
export function seccaoDasVariantes(sku: string, v: VariantesDoPainel | null, precoDoProduto: bigint | null): string {
  if (v === null) {
    return '<section class="cartao"><h2>Cores, tamanhos e outras variantes</h2><p>Não foi possível ler as variantes. Recarregue a página.</p></section>';
  }
  if (v.sku !== sku) {
    return `<section class="cartao"><p>É uma variante de <a href="/painel/produtos/${escapar(encodeURIComponent(v.sku))}">${escapar(v.nome)}</a>. O nome, os detalhes e as outras variantes estão na página desse produto.</p></section>`;
  }
  const tem = v.eixos.length > 0;
  const campos = Array.from({ length: LIMITES.eixos }, (_, i) => {
    const e = v.eixos[i];
    return `<p class="eixo"><label>O que muda <input name="eixo" maxlength="${LIMITES.letras}" placeholder="${["Cor", "Tamanho", "Material"][i]}" value="${escapar(e?.nome ?? "")}"></label>
<label>Valores, separados por vírgulas <input name="valores" placeholder="${["Azul, Preto", "S, M, L", "Algodão, Linho"][i]}" value="${escapar(e?.valores.map((x) => x.nome).join(", ") ?? "")}"></label></p>`;
  });
  const linhas = todas(v.eixos).map((valores) =>
    linha(valores, v.combinacoes.find((c) => c.valores.join("\u0000") === valores.map((x) => x.chave).join("\u0000")), precoDoProduto),
  );
  const como = tem
    ? "O cliente escolhe uma de cada vez no WhatsApp, e só entre as que têm stock."
    : "Se o vende em cores ou tamanhos, diga-o aqui. O cliente escolhe no WhatsApp, e cada combinação fica com o seu stock. O stock de agora deixa de contar: escreva o de cada uma.";
  const tirar = tem ? ' <button type="submit" name="tirar" formnovalidate>Deixar de ter variantes</button>' : "";
  return `<form class="variantes cartao" data-sku="${escapar(sku)}" data-versao="${escapar(v.versao)}"><h2>Cores, tamanhos e outras variantes</h2>
<p>${como}</p>
<label>Nome do produto <input name="nome" required maxlength="${LIMITES.nome}" value="${escapar(v.nome)}"></label>
${campos.join("\n")}
<table${tem ? "" : " hidden"}><thead><tr><th>Vende</th><th>Quantidade</th><th>Preço em Kz</th></tr></thead><tbody>${linhas.join("\n")}</tbody></table>
<p>Deixe por marcar as que não existem. Na quantidade inclua as reservadas em encomendas por pagar, e não conte o que já está pago e por levantar.</p>
<button type="submit">Gravar variantes</button>${tirar} <span class="saida" role="status"></span></form>`;
}

/** Os eixos escritos, para os dois guiões. */
const EIXOS_ESCRITOS = [
  "function eixosEscritos(f) {",
  "  return Array.from(f.querySelectorAll('.eixo')).map(function (p) {",
  "    return { nome: p.querySelector('[name=eixo]').value.trim(),",
  "      valores: p.querySelector('[name=valores]').value.split(',').map(function (v) { return v.trim(); }).filter(Boolean) };",
  "  }).filter(function (e) { return e.nome || e.valores.length; });",
  "}",
];

/** Refaz a tabela com os valores escritos, e guarda o que já lá estava. Uma combinação nova vem marcada. */
const REFAZER_A_TABELA = [
  "document.querySelectorAll('form.variantes').forEach(function (f) {",
  "  var corpo = f.querySelector('tbody'), saida = f.querySelector('.saida');",
  "  function chave(valores) { return valores.join('\\u0000').toLowerCase(); }",
  "  f.addEventListener('change', function (ev) {",
  "    if (ev.target.name !== 'eixo' && ev.target.name !== 'valores') return;",
  "    var havia = {};",
  "    Array.from(corpo.children).forEach(function (l) { havia[chave(JSON.parse(l.dataset.valores))] = l; });",
  "    var eixos = eixosEscritos(f).filter(function (e) { return e.valores.length; });",
  "    var linhas = eixos.length ? [[]] : [];",
  `    var demais = eixos.reduce(function (n, e) { return n * e.valores.length; }, 1) > ${LIMITES.combinacoes};`,
  `    saida.textContent = demais ? 'São mais de ${LIMITES.combinacoes} combinações. Tire alguns valores.' : '';`,
  "    if (demais) return;",
  "    eixos.forEach(function (e) {",
  "      linhas = [].concat.apply([], linhas.map(function (l) { return e.valores.map(function (v) { return l.concat(v); }); }));",
  "    });",
  "    corpo.replaceChildren.apply(corpo, linhas.map(function (valores) {",
  "      var l = havia[chave(valores)], nome = valores.join(', ');",
  "      if (l) { l.dataset.valores = JSON.stringify(valores); return l; }",
  "      l = document.createElement('tr'); l.dataset.valores = JSON.stringify(valores);",
  "      var marca = document.createElement('input'); marca.type = 'checkbox'; marca.checked = true;",
  "      var rotulo = document.createElement('label'); rotulo.append(marca, ' ' + nome);",
  "      var celula = document.createElement('td'); celula.append(rotulo); l.append(celula);",
  "      [['quantidade', 6, '', 'Quantidade de '], ['preco', 8, 'o do produto', 'Preço de ']].forEach(function (c) {",
  "        var i = document.createElement('input'); i.className = c[0]; i.size = c[1]; i.placeholder = c[2]; i.inputMode = c[0] === 'preco' ? 'decimal' : 'numeric';",
  "        i.setAttribute('aria-label', c[3] + nome);",
  "        var td = document.createElement('td'); td.append(i); l.append(td);",
  "      });",
  "      return l;",
  "    }));",
  "    f.querySelector('table').hidden = linhas.length === 0;",
  "  });",
  "});",
];

export const GUIAO_DAS_VARIANTES = [
  ...EIXOS_ESCRITOS,
  ...REFAZER_A_TABELA,
  guiaoDaSeccao("variantes", [
    "nome: e.nome.value, eixos: ev.submitter && ev.submitter.name === 'tirar' ? [] : eixosEscritos(f),",
    "combinacoes: ev.submitter && ev.submitter.name === 'tirar' ? [] :",
    "  Array.from(f.querySelectorAll('tbody tr')).filter(function (l) { return l.querySelector('[type=checkbox]').checked; })",
    "    .map(function (l) { return { valores: JSON.parse(l.dataset.valores),",
    "      quantidade: l.querySelector('.quantidade').value.trim(), preco: l.querySelector('.preco').value.trim() }; })",
  ]),
].join("\n");
