/**
 * Responder a um caso na página dos gestores (KAM-654): escreve-se o motivo, confirma-se o que se vai assinar, e assina-se.
 *
 * **Nada disto decide.** A página relê o caso, escreve o texto e mostra-o; quem confere a assinatura e chama a base é o
 * porteiro. Por isso o que aqui se compara (o caso que mudou, o motivo) é para a pessoa perceber cedo, e não a regra.
 */

import type { Context, Hono } from "hono";

import { codigoDoErro } from "./chaves.ts";
import { type Pedido, desafioDo, desfechoDe, lerPedido, motivoServe, provaDe, regraDe, textoDoPedido, valorEscrito } from "./decisoes.ts";
import type { Entrada } from "./entrada.ts";
import type { Gestor } from "./leituras.ts";
import { paginaDaAssinatura, paginaDoDesfecho, paginaDoMotivo, paginaDoQueMudou, paginaSimples } from "./pagina.ts";
import type { Porteiro, RecusaDoPorteiro } from "./porteiro.ts";
import { campo, formulario } from "./rotas_da_entrada.ts";
import { type OpcoesDaGestao, type Resposta, naoHa, servir } from "./servir.ts";
import { type Caso, type Facto, type Lista, type Resposta as Opcao, casosDaLista } from "./textos.ts";

/** Cabe o que a pessoa leu num caso com muitas mudanças. */
const CORPO_MAXIMO = 65_536;

const PORQUE: Partial<Record<RecusaDoPorteiro, string>> = {
  desconhecida: "Esta chave não está na lista de pessoas.",
  outra_pessoa: "A chave que usou é de outra pessoa. Use a sua, ou saia e entre outra vez.",
  copia_se: "Esta chave pode ser copiada para outros aparelhos, e não serve para decidir.",
  sem_pessoa: "A chave não pediu PIN nem impressão digital, e sem isso não se decide.",
};

/** Recusas de um pedido que pode já ter sido entregue: quem carregou duas vezes não pode ler que nada mudou. */
const TALVEZ_ENTREGUE: Partial<Record<RecusaDoPorteiro, string>> = {
  prazo: "Passou demasiado tempo entre confirmar e assinar.",
  contador: "A chave já confirmou isto, ou outra coisa depois.",
};

/** Como se vê se uma resposta ficou, quando não se sabe. Parar e manter preso não tiram o caso da lista. */
const comoSeVe = (resposta: string): string =>
  resposta === "parar" ? "Veja em «Confirmações paradas» se a loja já lá está: se não estiver, responda outra vez."
    : resposta === "libertar" || resposta === "retomar" ? "Veja o caso: se disser que já aprovou, ou se já estiver decidido, ficou. Se não, responda outra vez."
    : resposta === "manter-numero" ? "O caso fica na lista de qualquer maneira, e responder outra vez não faz mal."
      : "Veja o caso: se ainda lá estiver por responder, responda outra vez.";

/** Os factos que o formulário trouxe. Vieram do navegador: mostram-se, e não decidem nada. */
function factosLidos(texto: string): readonly Facto[] {
  try {
    const lido = JSON.parse(texto) as unknown;
    return Array.isArray(lido) ? lido.filter((f): f is Facto => Array.isArray(f) && f.length === 2 && f.every((x) => typeof x === "string")) : [];
  } catch {
    return [];
  }
}

export function rotasDasDecisoes(app: Hono, opcoes: OpcoesDaGestao, entrada: Entrada, porteiro: Porteiro): void {
  const deFora = (nonce: string): Resposta => [403, paginaSimples(nonce, "Nada mudou", "Este pedido não veio desta página. Abra o caso e responda outra vez.", ["/", "Voltar à lista"])];

  /** Relê a lista, e dá o caso e a resposta se ainda se puder responder assim. */
  const comCaso = (c: Context, fazer: (nonce: string, gestor: Gestor, caso: Caso, opcao: Opcao) => Promise<Resposta>): Promise<Response> =>
    servir(opcoes, c, async (nonce, gestor, listas) => {
      const lista: Lista | undefined = listas.find((l) => l === c.req.param("lista"));
      if (lista === undefined) return naoHa(nonce);
      const caso = casosDaLista(lista, await opcoes.ler(lista, gestor), gestor.pessoa).find((x) => x.id === c.req.param("id"));
      const opcao = caso?.respostas.find((r) => r.comando === c.req.param("resposta") && regraDe(r.comando) !== undefined);
      return caso === undefined || opcao === undefined ? naoHa(nonce) : fazer(nonce, gestor, caso, opcao);
    });

  app.get("/decidir/:lista/:id/:resposta", (c) => comCaso(c, async (nonce, gestor, caso, opcao) => [200, paginaDoMotivo(nonce, gestor.pessoa, caso, opcao, { motivo: "", valor: "", prova: "", erro: "" })]));

  app.post("/decidir/:lista/:id/:resposta", (c) =>
    comCaso(c, async (nonce, gestor, caso, opcao) => {
      const f = await formulario(c, entrada, CORPO_MAXIMO);
      if (f === null) return deFora(nonce);
      if (campo(f, "vista") !== caso.vista) return [200, paginaDoQueMudou(nonce, gestor.pessoa, caso, opcao, factosLidos(campo(f, "lido")))];
      const motivo = campo(f, "motivo").trim();
      const verificado = campo(f, "verificado") === "sim";
      const valor = campo(f, "valor"), prova = campo(f, "prova");
      const visto = opcao.comando === "libertar" ? valorEscrito(valor) : null;
      const provou = opcao.comando === "retomar" ? provaDe(prova) ?? null : null;
      const erro = opcao.comando === "libertar" && visto === null ? "Escreva o valor que viu entrar, só com algarismos. Os cêntimos, se houver, vão depois de uma vírgula."
        : opcao.comando === "retomar" && provou === null ? "Diga como provou de quem é o número."
        : !motivoServe(opcao.comando, motivo) ? "Escreva o que viu, em 5 letras ou mais, sem números de telefone nem IBAN."
        : !verificado && regraDe(opcao.comando)?.semVerificar !== true ? "Faça primeiro as verificações, e diga que as fez." : "";
      if (erro !== "") return [200, paginaDoMotivo(nonce, gestor.pessoa, caso, opcao, { motivo, valor, prova, erro })];
      let numero: string;
      try {
        numero = await porteiro.numero();
      } catch (falha) {
        opcoes.falhou?.(codigoDoErro(falha));
        return [503, paginaSimples(nonce, "Agora não dá para responder aqui", "Nada mudou. Tente daqui a um minuto. Se for urgente, use a consola do servidor.", ["/", "Voltar à lista"])];
      }
      const pedido: Pedido = {
        numero, pessoa: gestor.pessoa, lista: caso.lista, caso: caso.id, vista: caso.vista, loja: caso.lojaId,
        valor_minor: caso.valorMinor, moeda: caso.moeda, resposta: opcao.comando, verificado,
        valor_visto_minor: visto, prova: provou, motivo,
      };
      const texto = textoDoPedido(pedido);
      return [200, paginaDaAssinatura(nonce, caso, opcao, pedido, texto, desafioDo(texto), entrada.sitio.nome), true];
    }));

  app.post("/assinar", (c) =>
    servir(opcoes, c, async (nonce, gestor) => {
      const f = await formulario(c, entrada, CORPO_MAXIMO);
      const pedido = f === null ? null : lerPedido(campo(f, "pedido"));
      if (f === null || pedido === null) return deFora(nonce);
      try {
        const r = await porteiro.decidir({
          pedido: campo(f, "pedido"), credencial: campo(f, "credencial"), cliente: campo(f, "cliente"), autenticador: campo(f, "autenticador"), assinatura: campo(f, "assinatura"),
        });
        if ("desfecho" in r) return [200, paginaDoDesfecho(nonce, gestor.pessoa, desfechoDe(r.desfecho), pedido)];
        const talvez = TALVEZ_ENTREGUE[r.recusa];
        if (talvez !== undefined) {
          return [403, paginaSimples(nonce, "Desta vez não contou", `${talvez} Se já a tinha enviado antes, a resposta pode ter ficado. ${comoSeVe(pedido.resposta)}`, ["/", "Voltar à lista"])];
        }
        return [403, paginaSimples(nonce, "Nada mudou", PORQUE[r.recusa] ?? "A chave não confirmou esta resposta. Responda outra vez.", [`/caso/${pedido.lista}/${pedido.caso}`, "Ver o caso outra vez"])];
      } catch (falha) {
        opcoes.falhou?.(codigoDoErro(falha));
        return [503, paginaSimples(nonce, "Não sabemos se a resposta ficou",
          `O sistema não respondeu a tempo. Espere um minuto. ${comoSeVe(pedido.resposta)} Se for urgente, use a consola do servidor.`, ["/", "Voltar à lista"])];
      }
    }));
}
