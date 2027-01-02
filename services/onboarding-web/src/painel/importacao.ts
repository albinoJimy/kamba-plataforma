/**
 * A importação de produtos por CSV, no painel do dono (KAM-390).
 *
 *     GET   /painel/importacao          o formulário, ou o andamento, e o relatório
 *                                       da última importação
 *     GET   /painel/importacao/modelo   o modelo, para descarregar
 *     POST  /painel/importacao          o ficheiro: o corpo são os bytes
 *                                       (`text/csv`), e as opções vão na consulta
 *
 * Quem lê, valida e aplica o ficheiro é o COM (`produtos/importacao.ts` de lá),
 * linha a linha e em fundo; daqui passam os bytes, o preço máximo do painel e as
 * opções. O tenant é o da sessão.
 *
 * O `text/csv` não é um tipo que um `<form>` de outra origem mande sem
 * *preflight*: é a mesma barreira do JSON das outras rotas.
 *
 * Sem a `COM_STOCK_DO_DONO`, as três rotas respondem 404 e nenhuma página lhes
 * faz ligação.
 */

import { randomBytes } from "node:crypto";

import { lerAte } from "@kamba/core-ts";
import { CATEGORIAS_DE_PRODUTO } from "@kamba/core-ts/trust";
import type { Hono } from "hono";

import type { Actor, Comercio, Importacao, LimiteDaLoja } from "./comercio.ts";
import type { MotivoDeErro, RotaDoPainel } from "./metricas.ts";
import { acimaDoLimite, cabecalhos, escapar, moldura, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";
import { CENTIMOS_POR_KZ } from "./validacao.ts";

/** O tecto do ficheiro, em octetos: o `BYTES_MAXIMOS_DA_FOLHA` do COM, que o ensaio confronta. */
export const FICHEIRO_MAXIMO = 1024 * 1024;

/** As linhas do modelo, com cada coluna que uma flag liga no fim delas. */
const LINHAS_DO_MODELO = [
  ["sku;nome;categoria;preco_tipo;preco_kz;stock", "codigo_barras", "tipo"],
  ["ARR-5;Arroz 5 kg;mercearia;fixo;12500;40", "4006381333931", "Arroz"],
  ["BOLO-1;Bolo de aniversário;restauracao;sob_consulta;;", "", "Bolo"],
] as const;

/**
 * O modelo a descarregar: o `MODELO_DA_FOLHA` do COM, que o ensaio confronta, mais a coluna que a
 * `COM_CODIGO_DE_BARRAS` liga (KAM-385) e a da `COM_FICHA_DO_PRODUTO` (KAM-668).
 */
export const modelo = (codigoDeBarras: boolean, tipo: boolean): string =>
  `\ufeff${LINHAS_DO_MODELO.map(([base, codigo, doTipo]) => `${[base, ...(codigoDeBarras ? [codigo] : []), ...(tipo ? [doTipo] : [])].join(";")}\r\n`).join("")}`;

/** Porque o COM recusa o ficheiro inteiro. As chaves são as `RECUSAS_DA_FOLHA` de lá. */
export const TEXTOS_DO_FICHEIRO: Readonly<Record<string, string>> = {
  demasiado_grande: "O ficheiro passa de 1 MB. Divida-o em dois.",
  nao_e_csv: "Não conseguimos ler o ficheiro. Na folha de cálculo, guarde-o como CSV e carregue-o outra vez.",
  sem_sku: "Falta a coluna sku, que diz qual é o produto. Compare com o modelo.",
  coluna_desconhecida: "Há uma coluna que não é do modelo.",
  coluna_repetida: "Há uma coluna repetida.",
  sem_linhas: "O ficheiro não tem nenhum produto.",
  linhas_a_mais: "O ficheiro passa de 5 000 produtos. Divida-o em dois.",
};

/** Porque uma linha não entrou. As chaves são as `RECUSAS_DA_LINHA` e as `RECUSAS_AO_APLICAR` do COM. */
export const TEXTOS_DA_LINHA: Readonly<Record<string, string>> = {
  colunas_a_mais: "A linha tem mais células do que o cabeçalho.",
  sku_em_falta: "Falta o código do produto (sku).",
  sku_invalido: "O código do produto tem mais de 100 caracteres ou caracteres que não se podem usar.",
  sku_em_notacao_cientifica: "A folha de cálculo encurtou o código (por exemplo 5,6E+12). Ponha a coluna sku em formato de texto e escreva-o de novo.",
  sku_repetido: "O mesmo código aparece mais de uma vez no ficheiro. Deixe só uma linha.",
  nome_invalido: "O nome tem mais de 200 caracteres ou caracteres que não se podem usar.",
  categoria_desconhecida: "Esta categoria não existe. Veja a lista das categorias nesta página.",
  preco_tipo_desconhecido: "O modo do preço tem de ser fixo, a_partir_de ou sob_consulta.",
  preco_invalido: "Escreva o preço em Kz inteiros, maior do que zero, sem vírgula nem ponto.",
  preco_acima_do_maximo: "O preço passa do máximo que o painel aceita. Confirme os zeros.",
  preco_em_falta: "Falta o preço.",
  preco_em_sob_consulta: "Um produto sob consulta não leva preço.",
  stock_invalido: "Escreva o stock em unidades inteiras, de 0 a 1 000 000.",
  codigo_barras_invalido: "O código de barras não está certo. Confira todos os algarismos; se a folha de cálculo tirou um zero do princípio, ponha a coluna em formato de texto.",
  codigo_barras_em_notacao_cientifica: "A folha de cálculo encurtou o código de barras (por exemplo 5,6E+12). Ponha a coluna codigo_barras em formato de texto e escreva-o de novo.",
  codigo_barras_repetido: "O mesmo código de barras aparece em mais de um produto do ficheiro.",
  tipo_invalido: "O tipo de produto vai até 60 caracteres, e não leva preços, telefones nem ligações. Escreva, por exemplo, «Impressora».",
  nada_a_mudar: "A linha só tem o código, e não diz o que mudar.",
  produto_novo_incompleto: "Este produto ainda não existe na loja: para o criar, faltam o nome ou o preço.",
  produto_arquivado: "Este produto foi arquivado e não se altera. Use outro código.",
  variacao_por_confirmar: "O preço muda mais de 50%. Se está certo, marque «Aceitar preços que mudam mais de 50%» e carregue outra vez.",
  abaixo_do_reservado: "A quantidade é menor do que a que já está reservada em encomendas.",
  codigo_barras_de_outro_produto: "Outro produto da loja já tem este código de barras. Tire-o de lá na página desse produto e ponha-o aqui.",
  stock_repartido: "Este produto tem o stock repartido por pontos. Mude a quantidade na página dele, ou volte lá a um só total.",
  produto_com_variantes: "Este produto tem variantes, ou é uma delas. O nome, o stock e o tipo mudam-se na página do produto.",
  ficha_cheia: "Os detalhes deste produto já não têm espaço para o tipo, e o preço e o stock desta linha também não mudaram. Tire uma característica na página do produto e carregue a linha outra vez.",
  tipo_recusado: "As regras de conteúdos não aceitam os detalhes deste produto com este tipo, e o preço e o stock desta linha também não mudaram. Reveja-os na página do produto.",
  tipo_por_verificar: "Falta verificar o tipo, que não foi recusado. O preço e o stock desta linha também não mudaram. Carregue só esta linha mais tarde.",
  mudou_entretanto: "A importação parou e foi retomada mais tarde, e este produto mudou entretanto. Confirme os valores e carregue só esta linha.",
  recusada_pela_base: "Não foi possível gravar este produto. Se repetir e continuar, fale com a equipa KAMBÁ.",
};

const GUIAO = [
  "var f = document.getElementById('importar');",
  "var saida = document.getElementById('saida');",
  "var botao = f.querySelector('button');",
  "async function enviar(ficheiro, repetir) {",
  "  var q = new URLSearchParams();",
  "  if (f.elements.publicar.checked) q.set('publicar', '1');",
  "  if (f.elements.confirmar_variacao.checked) q.set('confirmar_variacao', '1');",
  "  if (repetir) q.set('repetir', '1');",
  "  var r = await fetch('/painel/importacao?' + q.toString(), { method: 'POST', credentials: 'same-origin',",
  "    headers: { 'content-type': 'text/csv' }, body: ficheiro });",
  "  return { r: r, j: await r.json().catch(function () { return {}; }) };",
  "}",
  "f.addEventListener('submit', async function (ev) {",
  "  ev.preventDefault();",
  "  var ficheiro = f.elements.ficheiro.files[0];",
  "  if (!ficheiro) { saida.textContent = 'Escolha o ficheiro primeiro.'; return; }",
  "  if (ficheiro.size > Number(f.dataset.maximo)) { saida.textContent = f.dataset.grande; return; }",
  "  botao.disabled = true;",
  "  saida.textContent = 'A enviar...';",
  "  try {",
  "    var x = await enviar(ficheiro, false);",
  "    if (x.r.ok && x.j.resultado === 'repetida') {",
  "      if (!window.confirm(f.dataset.repetida)) { saida.textContent = 'Nada mudou.'; return; }",
  "      x = await enviar(ficheiro, true);",
  "    }",
  "    if (x.r.ok || x.r.status === 409) { window.location.reload(); return; }",
  "    if (x.r.status === 401) { saida.textContent = 'A sessão terminou. Entre outra vez.'; return; }",
  "    saida.textContent = x.j.texto || 'Não foi possível importar. Tente outra vez daqui a pouco.';",
  "  } catch (e) {",
  "    saida.textContent = 'Sem ligação. Tente outra vez.';",
  "  } finally {",
  "    botao.disabled = false;",
  "  }",
  "});",
].join("\n");

const GUIAO_DO_ANDAMENTO = "setTimeout(function () { window.location.reload(); }, 5000);";

/** A página: com uma importação em curso, o andamento; senão, o formulário. */
export function paginaDaImportacao(nonce: string, i: Importacao | null, codigoDeBarras = false, comTipo = false, limite?: LimiteDaLoja): string {
  if (i !== null && i.estado === "em_curso") {
    return moldura(
      nonce,
      "Importar produtos",
      `<div class="cartao"><p role="status">A importar: ${i.tratadas} de ${i.linhas} linhas.</p>
<p>Pode sair desta página. O que já entrou está gravado.</p></div>${linhasRecusadas(i)}`,
      `<script nonce="${escapar(nonce)}">${GUIAO_DO_ANDAMENTO}</script>`,
    );
  }
  const repetida =
    "Este ficheiro é igual a um que já importou, e por isso nada mudou. Aplicar outra vez? O stock volta aos números do ficheiro, mesmo que já tenha vendido entretanto.";
  const formulario = `<p>Carregue um ficheiro CSV com os seus produtos. Uma célula vazia não mexe no que está gravado: para actualizar só o stock, bastam as colunas sku e stock.</p>
<p><a href="/painel/importacao/modelo">Descarregar o modelo</a></p>
<form id="importar" class="cartao" data-maximo="${FICHEIRO_MAXIMO}" data-grande="${escapar(TEXTOS_DO_FICHEIRO["demasiado_grande"]!)}" data-repetida="${escapar(repetida)}">
<label>Ficheiro CSV <input type="file" name="ficheiro" accept=".csv,text/csv" required></label>
<label><input type="checkbox" name="publicar"> Pôr à venda os produtos do ficheiro que ainda não estão</label>
<label><input type="checkbox" name="confirmar_variacao"> Aceitar preços que mudam mais de 50%</label>
<button type="submit">Importar</button> <span id="saida" role="status"></span></form>
<details><summary>Como preencher</summary>
<p>O stock é o que tem na loja, sem contar o que já está pago e por levantar. O número do ficheiro substitui o que está gravado: conte antes de carregar.</p>
<p>O preço escreve-se em Kz inteiros, sem vírgula nem ponto. O modo do preço é fixo, a_partir_de ou sob_consulta.</p>${codigoDeBarras ? "\n<p>O código de barras é opcional, e cada produto tem o seu. Ponha a coluna codigo_barras em formato de texto.</p>" : ""}${comTipo ? "\n<p>O tipo é opcional, e diz o que o produto é: «Portátil», «Impressora», «Rato». É por ele que o cliente encontra um produto cujo nome só tem a marca e o modelo, e fica nos detalhes do produto.</p>" : ""}
<p>Para um produto ficar à venda, precisa de categoria: ${CATEGORIAS_DE_PRODUTO.map(escapar).join(", ")}.</p></details>`;
  return moldura(
    nonce,
    "Importar produtos",
    `${i === null ? "" : relatorio(i)}${acimaDoLimite(limite)}${formulario}<p><a href="/painel/produtos">Voltar aos produtos</a></p>`,
    `<script nonce="${escapar(nonce)}">${GUIAO}</script>`,
  );
}

function relatorio(i: Importacao): string {
  const porPublicar =
    i.porPublicar === 0
      ? ""
      : `<p class="aviso">${i.porPublicar} ${i.porPublicar === 1 ? "produto do ficheiro não está" : "produtos do ficheiro não estão"} à venda. Para os pôr à venda, confirme que têm categoria, marque «Pôr à venda» e carregue o ficheiro outra vez. Na lista de produtos vê-se o que falta a cada nome. «Nome por verificar» não é uma recusa: para tentar outra vez, carregue o mesmo ficheiro mais tarde. Um produto que retirou da venda só volta na página dele.</p>`;
  return `<div class="cartao"><h2>Última importação</h2>
<p>${i.criadas} novos, ${i.actualizadas} actualizados, ${i.iguais} sem mudança, ${i.recusadas.length} por corrigir.</p>${porPublicar}</div>${linhasRecusadas(i)}`;
}

function linhasRecusadas(i: Importacao): string {
  if (i.recusadas.length === 0) return "";
  const linhas = i.recusadas
    .map((l) => {
      const minimo = l.minimo === undefined ? "" : ` O mínimo agora é ${l.minimo}.`;
      return `<tr><td>${l.numero}</td><td>${escapar(l.sku ?? "")}</td><td>${escapar((TEXTOS_DA_LINHA[l.motivo] ?? l.motivo) + minimo)}</td></tr>`;
    })
    .join("\n");
  return `<h2>Linhas por corrigir</h2><p>Estas linhas não entraram. As outras estão gravadas.</p>
<table><thead><tr><th>Linha</th><th>Código</th><th>O que corrigir</th></tr></thead><tbody>${linhas}</tbody></table>`;
}

/** A sessão já verificada, como o `./rotas.ts` a entrega. */
interface SessaoAberta {
  readonly tenantId: string;
  readonly actor: Actor;
  readonly renovar: Record<string, string>;
  /** Volta a perguntar se foi revogada: receber o ficheiro pode demorar. */
  readonly revogada: () => Promise<boolean>;
}

export interface OpcoesDaImportacao {
  /** A `COM_STOCK_DO_DONO`. Sem ela, as três rotas respondem 404. */
  readonly ligada: boolean;
  /** A `COM_CODIGO_DE_BARRAS` (KAM-385). */
  readonly codigoDeBarras: boolean;
  /** A `COM_FICHA_DO_PRODUTO` (KAM-668). */
  readonly comTipo: boolean;
  readonly comercio: Comercio;
  readonly maximoKz: bigint;
  readonly sessaoDe: (cookie: string | undefined) => Promise<SessaoAberta | null>;
  readonly pedido: (rota: RotaDoPainel) => void;
  readonly falhou: (rota: RotaDoPainel, motivo: MotivoDeErro) => void;
}

function resposta(corpo: unknown, estado: number, extra: Record<string, string>): Response {
  return new Response(JSON.stringify(corpo), {
    status: estado,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", ...extra },
  });
}

function pagina(corpo: string, estado: number, n: string, extra: Record<string, string> = {}): Response {
  return new Response(corpo, {
    status: estado,
    headers: { "content-type": "text/html; charset=utf-8", ...cabecalhos(n), ...extra },
  });
}

/** Monta as três rotas na aplicação do painel. */
export function rotasDaImportacao(app: Hono, o: OpcoesDaImportacao): void {
  app.get("/painel/importacao", async (c) => {
    o.pedido("importacao");
    const n = randomBytes(12).toString("hex");
    const sessao = await o.sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      o.falhou("importacao", "sem_sessao");
      return pagina(paginaSemSessao(n), 401, n);
    }
    if (!o.ligada) {
      o.falhou("importacao", "nao_encontrado");
      return pagina(paginaNaoEncontrada(n), 404, n, sessao.renovar);
    }
    const r = await o.comercio.obterImportacao(sessao.tenantId, sessao.actor);
    if (r.tipo !== "ok") {
      o.falhou("importacao", "indisponivel");
      return pagina(paginaNaoEncontrada(n), 503, n, sessao.renovar);
    }
    // KAM-683: é depois de carregar o ficheiro que o dono descobre preços que a loja não pode receber. Sem a lista, a página
    // segue sem o aviso, que também está nos produtos.
    const lista = r.valor === null || r.valor.estado === "em_curso" ? null : await o.comercio.listarOfertas(sessao.tenantId, sessao.actor);
    const limite = lista?.tipo === "ok" ? lista.valor.limite : undefined;
    return pagina(paginaDaImportacao(n, r.valor, o.codigoDeBarras, o.comTipo, limite), 200, n, sessao.renovar);
  });

  app.get("/painel/importacao/modelo", async (c) => {
    o.pedido("importacao_modelo");
    const n = randomBytes(12).toString("hex");
    const sessao = await o.sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      o.falhou("importacao_modelo", "sem_sessao");
      return pagina(paginaSemSessao(n), 401, n);
    }
    if (!o.ligada) {
      o.falhou("importacao_modelo", "nao_encontrado");
      return pagina(paginaNaoEncontrada(n), 404, n, sessao.renovar);
    }
    return new Response(modelo(o.codigoDeBarras, o.comTipo), {
      headers: {
        "content-type": "text/csv; charset=utf-8",
        "content-disposition": 'attachment; filename="modelo-de-produtos.csv"',
        "cache-control": "no-store",
        "x-content-type-options": "nosniff",
        ...sessao.renovar,
      },
    });
  });

  app.post("/painel/importacao", async (c) => {
    o.pedido("importar");
    const sessao = await o.sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      o.falhou("importar", "sem_sessao");
      return resposta({ erro: "sessao" }, 401, {});
    }
    if (!o.ligada) {
      o.falhou("importar", "nao_encontrado");
      return resposta({ erro: "nao_encontrado" }, 404, sessao.renovar);
    }
    if ((c.req.header("content-type") ?? "").split(";")[0]!.trim().toLowerCase() !== "text/csv") {
      o.falhou("importar", "invalido");
      return resposta({ erro: "tipo_de_conteudo" }, 415, sessao.renovar);
    }
    const conteudo = await lerAte(c.req.raw, FICHEIRO_MAXIMO);
    if (conteudo === null) {
      o.falhou("importar", "invalido");
      return resposta({ erro: "ficheiro", texto: TEXTOS_DO_FICHEIRO["demasiado_grande"] }, 413, sessao.renovar);
    }
    if (await sessao.revogada()) {
      o.falhou("importar", "sem_sessao");
      return resposta({ erro: "sessao" }, 401, {});
    }
    const r = await o.comercio.importarCatalogo(sessao.tenantId, sessao.actor, {
      conteudo,
      precoMaximoMinor: o.maximoKz * CENTIMOS_POR_KZ,
      publicar: c.req.query("publicar") === "1",
      confirmarVariacao: c.req.query("confirmar_variacao") === "1",
      repetir: c.req.query("repetir") === "1",
    });
    if (r.tipo !== "ok") {
      o.falhou("importar", "indisponivel");
      return resposta({ erro: "indisponivel" }, 503, sessao.renovar);
    }
    const v = r.valor;
    if (v.resultado === "recusada") {
      o.falhou("importar", "invalido");
      const texto = TEXTOS_DO_FICHEIRO[v.motivo] ?? v.motivo;
      return resposta({ erro: "ficheiro", texto: v.coluna === null ? texto : `${texto} Coluna: ${v.coluna}` }, 422, sessao.renovar);
    }
    if (v.resultado === "em_curso") {
      o.falhou("importar", "conflito");
      return resposta({ erro: "em_curso" }, 409, sessao.renovar);
    }
    return resposta({ resultado: v.resultado }, v.resultado === "aceite" ? 202 : 200, sessao.renovar);
  });
}
