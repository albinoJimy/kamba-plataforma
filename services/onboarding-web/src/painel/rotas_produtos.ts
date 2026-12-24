/**
 * Os produtos do painel: a lista, um produto e a gravação do preço e do stock (KAM-430).
 *
 *     GET   /painel/produtos        a lista, sem formulários (KAM-206)
 *     GET   /painel/produtos/:id    um produto, com o formulário (critério 2)
 *     PATCH /painel/produtos/:id    o preço e, com a `COM_STOCK_DO_DONO`, o stock,
 *                                   com `Idempotency-Key` e versão
 *
 * ## A revogação vê-se duas vezes num `PATCH`
 *
 * À entrada, como em todas as rotas, e outra vez **imediatamente antes** de a
 * escrita ir ao COM. Um pedido que estava a meio quando a sessão foi revogada
 * — à espera da lista para o critério dos 50%, por exemplo — não grava. O que
 * já tinha chegado ao COM quando a revogação chegou acaba: o COM não tem forma
 * de desfazer uma transacção confirmada, e uma revogação não é um *rollback*.
 * Fica dito na verificação do bloco.
 */

import type { Hono } from "hono";

import { FORMA_DA_CHAVE, type Guardada } from "./idempotencia.ts";
import type { MotivoDeErro } from "./metricas.ts";
import { paginaDeProdutos, paginaDoProduto, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";
import { actor, canonico, CORPO_MAXIMO_DO_PAINEL, html, json, nonce, type ContextoDoPainel, type Corpo } from "./rotas_comum.ts";
import { lerPedido, pedeConfirmacao, variacaoPct } from "./validacao.ts";

/** Um `bigint` sai como cadeia de dígitos. */
function semBigInt(valor: unknown): unknown {
  return JSON.parse(JSON.stringify(valor, (_k, v) => (typeof v === "bigint" ? v.toString() : v)));
}

export function rotasDosProdutos(app: Hono, { opcoes, comercio, log, idempotencia, metricas, maximoKz, stockDoDono, falhou, sessaoDe }: ContextoDoPainel): void {
  app.get("/painel/produtos", async (c) => {
    metricas.pedido("produtos");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("produtos", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    const r = await comercio.listarOfertas(sessao.s.tenantId, actor(sessao.s));
    if (r.tipo !== "ok") {
      falhou("produtos", "indisponivel");
      return html(paginaNaoEncontrada(n), 503, n, sessao.renovar);
    }
    return html(paginaDeProdutos(n, r.valor.itens, r.valor.truncada, stockDoDono), 200, n, sessao.renovar);
  });

  // **Um produto, pelo `get-offer`** (KAM-206): o formulário do preço saiu da
  // lista, que era pesada de mais para um telemóvel em 3G. O `sku` procura-se no
  // tenant da sessão, e um `sku` de outro tenant é o mesmo 404 de um que não
  // existe (critério 8 do KAM-099).
  app.get("/painel/produtos/:id", async (c) => {
    metricas.pedido("produto");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("produto", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    const r = await comercio.obterOferta(sessao.s.tenantId, actor(sessao.s), c.req.param("id"));
    if (r.tipo === "ok") return html(paginaDoProduto(n, r.valor, stockDoDono), 200, n, sessao.renovar);
    const indisponivel = r.tipo !== "erro" || (r.erro !== "NOT_FOUND" && r.erro !== "VALIDATION_ERROR");
    falhou("produto", indisponivel ? "indisponivel" : "nao_encontrado");
    return html(paginaNaoEncontrada(n), indisponivel ? 503 : 404, n, sessao.renovar);
  });

  app.patch("/painel/produtos/:id", async (c) => {
    metricas.pedido("gravar");
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("gravar", "sem_sessao");
      return json({ erro: "sessao" }, 401);
    }
    const { s, renovar } = sessao;
    // **Só JSON.** Um `<form>` de outra origem não consegue mandar
    // `application/json` sem *preflight*, e o `SameSite=Lax` já não lhe dava o
    // cookie num `PATCH`; as duas barreiras juntas fecham o CSRF.
    if (!(c.req.header("content-type") ?? "").toLowerCase().startsWith("application/json")) {
      falhou("gravar", "invalido");
      return json({ erro: "tipo_de_conteudo" }, 415, renovar);
    }
    const chave = c.req.header("idempotency-key") ?? "";
    if (!FORMA_DA_CHAVE.test(chave)) {
      falhou("gravar", "invalido");
      return json({ erro: "idempotency_key" }, 400, renovar);
    }
    const texto = await c.req.text();
    let corpo: Corpo;
    try {
      const lido: unknown = Buffer.byteLength(texto, "utf8") > CORPO_MAXIMO_DO_PAINEL ? null : JSON.parse(texto);
      if (typeof lido !== "object" || lido === null || Array.isArray(lido)) throw new Error("corpo");
      corpo = lido as Corpo;
    } catch {
      falhou("gravar", "invalido");
      return json({ erro: "corpo" }, 400, renovar);
    }
    const sku = c.req.param("id");
    const leitura = lerPedido(corpo, maximoKz, stockDoDono);
    if (leitura.tipo === "erro") {
      falhou("gravar", "invalido");
      return json({ erro: "campo", campo: leitura.campo }, 400, renovar);
    }
    const pedido = leitura.pedido;
    // A impressao e o corpo **canonico** (chaves ordenadas), e nao o texto: o
    // mesmo pedido com outro espacamento e o mesmo pedido.
    const impressao = `${sku}\u0000${canonico(corpo)}`;

    const desfecho = await idempotencia.uma(s.tenantId, chave, impressao, async (): Promise<Guardada> => {
      // **Uma oferta, e não a lista** (KAM-190): o preço anterior lê-se pelo
      // `get-offer` do COM, e uma oferta para lá da 200.ª deixou de dar 404.
      const lida = await comercio.obterOferta(s.tenantId, actor(s), sku);
      if (lida.tipo === "erro" && (lida.erro === "NOT_FOUND" || lida.erro === "VALIDATION_ERROR")) {
        return { estado: 404, corpo: { erro: "nao_encontrado" } };
      }
      if (lida.tipo !== "ok") return { estado: 503, corpo: { erro: "indisponivel" } };
      const antes = lida.valor;
      const { preco } = pedido;
      if (preco !== null && !pedido.confirmarVariacao && pedeConfirmacao(antes.precoMinor, preco.minor)) {
        return {
          estado: 422,
          corpo: { erro: "confirmacao", variacao_pct: String(variacaoPct(antes.precoMinor, preco.minor)) },
        };
      }
      // A segunda leitura da revogação: ver a nota do módulo.
      if (await opcoes.revogacoes.revogada(s)) return { estado: 401, corpo: { erro: "sessao" }, guardar: false };
      const r = await comercio.alterarOferta(s.tenantId, actor(s), {
        sku,
        preco,
        versao: pedido.versao,
        ...(pedido.stock === null ? {} : { stock: pedido.stock }),
      });
      if (r.tipo === "ok" && pedido.stock !== null && r.valor.stockQuantidade !== pedido.stock) {
        // O COM tem a `COM_STOCK_DO_DONO` desligada e não gravou a quantidade: um
        // «gravado» aqui deixava o bot vender o que o dono pôs a zero.
        return { estado: 503, corpo: { erro: "indisponivel" } };
      }
      if (r.tipo === "ok") return { estado: 200, corpo: semBigInt({ versao: r.valor.versao, oferta: r.valor }) };
      if (r.tipo === "conflito") return { estado: 409, corpo: semBigInt({ erro: "conflito", versao: r.valor.versao, oferta: r.valor }) };
      if (r.erro === "NOT_FOUND") return { estado: 404, corpo: { erro: "nao_encontrado" } };
      if (r.erro === "VALIDATION_ERROR" && pedido.stock !== null) {
        // O COM recusa uma quantidade abaixo do reservado (KAM-390). Lê-se outra
        // vez para dizer o mínimo de agora, e não o de quando a página abriu.
        const agora = await comercio.obterOferta(s.tenantId, actor(s), sku);
        if (agora.tipo === "ok" && pedido.stock < agora.valor.stockReservada) {
          return { estado: 409, corpo: { erro: "stock_reservado", minimo: agora.valor.stockReservada } };
        }
      }
      if (r.erro === "VALIDATION_ERROR") return { estado: 400, corpo: { erro: "campo", campo: "pedido" } };
      return { estado: 503, corpo: { erro: "indisponivel" } };
    });

    if (desfecho.tipo === "reutilizada") {
      falhou("gravar", "invalido");
      return json({ erro: "idempotency_key_reutilizada" }, 422, renovar);
    }
    const { estado, corpo: resposta } = desfecho.resposta;
    const motivo: MotivoDeErro | null =
      estado === 404 ? "nao_encontrado" : estado === 409 ? "conflito" : estado === 422 ? "confirmacao"
        : estado === 401 ? "sem_sessao" : estado >= 500 ? "indisponivel" : estado >= 400 ? "invalido" : null;
    if (motivo !== null) falhou("gravar", motivo);
    if (estado === 200 && desfecho.tipo === "nova") log?.info({ outcome: "painel_oferta_gravada" });
    return json(resposta, estado, desfecho.tipo === "repetida" ? { ...renovar, "idempotent-replayed": "true" } : renovar);
  });
}
