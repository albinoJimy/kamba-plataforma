/**
 * A ficha de um produto no painel: a descrição, as características e a garantia (KAM-388).
 *
 * A secção vive na página do produto, e grava-se em `POST /painel/produtos/:id/ficha`
 * (`./rotas_produtos.ts`), só com a `COM_FICHA_DO_PRODUTO`. Os limites e o que se pode
 * escrever são do COM; aqui está a forma do corpo e o que se diz ao dono.
 */

import type { Actor, Resposta } from "./comercio.ts";
import type { Guardada } from "./idempotencia.ts";
import { escapar } from "./pagina.ts";

export interface Caracteristica {
  readonly nome: string;
  readonly valor: string;
}

export interface GravacaoDaFicha {
  readonly descricao: string;
  readonly caracteristicas: readonly Caracteristica[];
  readonly garantia: string;
  readonly versao: string;
}

export interface Ficha {
  readonly descricao: string | null;
  readonly caracteristicas: readonly Caracteristica[];
  readonly garantia: string | null;
  readonly doDono: boolean;
  /** Uma política de conteúdos nova recusou-a, e o cliente já não a lê (KAM-479). */
  readonly porCorrigir?: boolean;
  readonly versao: string;
}

/** O que o COM faz de uma gravação. Ver o `DesfechoDaFicha` de lá. */
export interface DesfechoDaFicha {
  readonly desfecho: "gravada" | "invalida" | "recusada" | "do_dono" | "mudou";
  readonly campo?: string;
  readonly ficha?: Ficha;
}

/** Ausente com a flag desligada: sem secção na página, e a rota dá 404. */
export interface FichaDoPainel {
  lerFicha(tenantId: string, a: Actor, sku: string): Promise<Resposta<Ficha>>;
  gravarFicha(tenantId: string, a: Actor, sku: string, g: GravacaoDaFicha): Promise<Resposta<DesfechoDaFicha>>;
}

const NAO_SE_ACEITA = "Preços, telefones, ligações e símbolos como @ ou _ não entram aqui.";
const POR_CORRIGIR =
  "Os clientes deixaram de ver estes detalhes, porque as regras de conteúdos mudaram. Isto não tira o produto da venda. Reveja o texto e grave para os detalhes voltarem.";
const TEXTOS: Readonly<Record<string, string>> = {
  corpo: "Não foi possível ler o que escreveu. Recarregue a página.",
  descricao: `A descrição leva até 300 letras. ${NAO_SE_ACEITA}`,
  caracteristicas: `Escreva uma característica por linha, com o nome, dois pontos e o valor, como «Cor: azul». São até 10, com 24 letras no nome e 60 no valor. ${NAO_SE_ACEITA}`,
  garantia: `A garantia leva até 80 letras, como «12 meses». ${NAO_SE_ACEITA}`,
  tamanho: "A ficha toda leva até 700 letras. Encurte a descrição ou tire características.",
  recusada: "Não conseguimos aprovar este texto. Tire o que não for sobre o produto ou escreva-o de outra forma.",
  conflito: "Estes detalhes mudaram entretanto. Copie o que escreveu e recarregue a página para ver o que está gravado.",
  nao_encontrado: "Este produto já não existe.",
  sessao: "A sessão terminou. Entre outra vez.",
  indisponivel: "Não foi possível gravar. Tente outra vez daqui a pouco.",
};

/** A resposta a uma recusa, com o texto que o dono lê. Não se guarda: o mesmo pedido pode voltar. */
export const recusaDaFicha = (estado: number, erro: string): Guardada => ({
  estado, corpo: { erro, texto: TEXTOS[erro] }, guardar: false,
});

/** O corpo do `POST`, ou a chave do texto que diz o que está mal. */
export function lerGravacaoDaFicha(corpo: Record<string, unknown> | null): GravacaoDaFicha | "corpo" | "caracteristicas" {
  const { descricao, caracteristicas, garantia, versao } = corpo ?? {};
  if ([descricao, caracteristicas, garantia, versao].some((v) => typeof v !== "string")) return "corpo";
  const linhas = String(caracteristicas).split("\n").filter((l) => l.trim() !== "");
  if (linhas.some((l) => !l.includes(":"))) return "caracteristicas";
  return {
    descricao: String(descricao),
    caracteristicas: linhas.map((l) => ({ nome: l.slice(0, l.indexOf(":")), valor: l.slice(l.indexOf(":") + 1) })),
    garantia: String(garantia),
    versao: String(versao),
  };
}

/** O que o COM respondeu, na resposta da rota. */
export function respostaDaFicha(r: Resposta<DesfechoDaFicha>): Guardada {
  if (r.tipo === "conflito") return recusaDaFicha(409, "conflito");
  if (r.tipo === "erro") {
    return r.erro === "NOT_FOUND" ? recusaDaFicha(404, "nao_encontrado") : recusaDaFicha(503, "indisponivel");
  }
  const { desfecho, campo, ficha } = r.valor;
  if (desfecho === "gravada") return { estado: 200, corpo: { versao: ficha?.versao } };
  return desfecho === "invalida" ? recusaDaFicha(400, campo ?? "corpo") : recusaDaFicha(422, "recusada");
}

/** A secção da página do produto. Com `null`, a ficha não se leu: não se mostra vazia. */
export function seccaoDaFicha(sku: string, ficha: Ficha | null): string {
  if (ficha === null) {
    return '<section class="cartao"><h2>Detalhes do produto</h2><p>Não foi possível ler os detalhes. Recarregue a página.</p></section>';
  }
  const linhas = ficha.caracteristicas.map((c) => `${c.nome}: ${c.valor}`).join("\n");
  const vazia = ficha.descricao === null && ficha.garantia === null && linhas === "";
  const origem = vazia
    ? "O cliente só vê os detalhes se os escrever."
    : ficha.doDono ? "" : "Estes detalhes vieram da foto e do que confirmou na conversa. Corrija o que não estiver certo.";
  const corrigir = ficha.porCorrigir === true ? `<p class="aviso">${escapar(POR_CORRIGIR)}</p>\n` : "";
  // A quebra a seguir ao `<textarea>` é a que o HTML come: sem ela perdia-se uma do dono.
  return `<form class="ficha cartao" data-sku="${escapar(sku)}" data-versao="${escapar(ficha.versao)}"><h2>Detalhes do produto</h2>
${corrigir}<p>O cliente lê-os no WhatsApp quando toca em «Ver detalhes». Uma linha com descontos, prazos de entrega, o código do produto ou comparações com outras lojas não lhe chega. ${origem}</p>
<label>Descrição <textarea name="descricao" rows="4" maxlength="300">
${escapar(ficha.descricao ?? "")}</textarea></label>
<label>Características, uma por linha <textarea name="caracteristicas" rows="5" placeholder="Cor: azul">
${escapar(linhas)}</textarea></label>
<label>Garantia <input name="garantia" maxlength="80" placeholder="12 meses" value="${escapar(ficha.garantia ?? "")}"></label>
<button type="submit">Gravar detalhes</button> <span class="saida" role="status"></span></form>`;
}

/**
 * O guião da secção. **Literal**, pela razão do `GUIAO_DOS_PRODUTOS`. A chave é uma por
 * conteúdo, como no `guiaoDaLista`. Recarrega no fim: a versão é a do produto, e o
 * formulário do preço também a leva.
 */
export const GUIAO_DA_FICHA = [
  "document.querySelectorAll('form.ficha').forEach(function (f) {",
  "  var saida = f.querySelector('.saida');",
  "  var botao = f.querySelector('button[type=submit]');",
  "  var ultimo = '', chave = '';",
  "  f.addEventListener('submit', async function (ev) {",
  "    ev.preventDefault();",
  "    var e = f.elements;",
  "    var corpo = JSON.stringify({ versao: f.dataset.versao, descricao: e.descricao.value,",
  "      caracteristicas: e.caracteristicas.value, garantia: e.garantia.value });",
  "    if (corpo !== ultimo) { ultimo = corpo; chave = crypto.randomUUID(); }",
  "    botao.disabled = true;",
  "    saida.textContent = 'A gravar...';",
  "    try {",
  "      var r = await fetch('/painel/produtos/' + encodeURIComponent(f.dataset.sku) + '/ficha', {",
  "        method: 'POST', credentials: 'same-origin',",
  "        headers: { 'content-type': 'application/json', 'idempotency-key': chave }, body: corpo });",
  "      if (r.ok) { window.location.reload(); return; }",
  "      var j = await r.json().catch(function () { return {}; });",
  "      saida.textContent = j.texto || 'Não foi possível gravar.';",
  "    } catch (x) {",
  "      saida.textContent = 'Sem ligação. Tente outra vez.';",
  "    } finally { botao.disabled = false; }",
  "  });",
  "});",
].join("\n");
