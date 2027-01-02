/**
 * Os produtos do painel: a lista, um produto e a gravação do preço e do stock (KAM-430).
 *
 *     GET   /painel/produtos        a lista, sem formulários (KAM-206)
 *     GET   /painel/produtos/:id    um produto, com o formulário (critério 2)
 *     PATCH /painel/produtos/:id    o preço e, com a `COM_STOCK_DO_DONO`, o stock,
 *                                   e com a `COM_CODIGO_DE_BARRAS` o código de barras,
 *                                   com `Idempotency-Key` e versão
 *     POST  /painel/produtos/:id/ficha   a ficha, com a `COM_FICHA_DO_PRODUTO` (KAM-388)
 *     POST  /painel/produtos/:id/fotografia   tira a fotografia que os clientes vêem (KAM-606)
 *     POST  /painel/produtos/:id/fotografia/nova   põe ou troca-a, com a `KAMBA_FOTO_DO_PRODUTO` (KAM-614)
 *     POST  /painel/produtos/:id/venda   retira-o da venda ou volta a pô-lo (KAM-643)
 *     POST  /painel/produtos/:id/stock   o stock por ponto, com a `COM_PONTOS_DE_STOCK` (KAM-391)
 *     POST  /painel/produtos/:id/variantes   as cores e os tamanhos, com a `COM_VARIANTES` (KAM-389)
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

import type { Context, Hono } from "hono";

import type { Actor } from "./comercio.ts";
import { GUIAO_DA_FICHA, lerGravacaoDaFicha, recusaDaFicha, respostaDaFicha, seccaoDaFicha, type GravacaoDaFicha } from "./ficha.ts";
import {
  FORMA_DO_ENVIO, GUIAO_DA_FOTOGRAFIA, GUIAO_DA_FOTOGRAFIA_NOVA, recusaDaFotografia, recusaDaNova, respostaDaFotografia, seccaoDaFotografia,
} from "./fotografia.ts";
import { FORMA_DA_CHAVE, type Guardada } from "./idempotencia.ts";
import type { MotivoDeErro, RotaDoPainel } from "./metricas.ts";
import { acimaDoLimite, paginaDeProdutos, paginaDoProduto, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";
import { actor, canonico, corpoDaReentrada, CORPO_MAXIMO_DO_PAINEL, html, json, nonce, type ContextoDoPainel, type Corpo } from "./rotas_comum.ts";
import { corpoDaFoto } from "./rotas_conversa.ts";
import { GUIAO_DO_STOCK, lerReparticao, recusaDaReparticao, repartido, respostaDaReparticao, seccaoDoStock, type Reparticao } from "./stock_por_ponto.ts";
import { faixaDaTroca } from "./telefone.ts";
import { lerPedido, pedeConfirmacao, variacaoPct } from "./validacao.ts";
import {
  CORPO_MAXIMO_DAS_VARIANTES, GUIAO_DAS_VARIANTES, lerGravacaoDasVariantes, recusaDasVariantes, respostaDasVariantes, seccaoDasVariantes,
  type GravacaoDasVariantes,
} from "./variantes.ts";
import { GUIAO_DA_VENDA, lerMudancaDaVenda, recusaDaVenda, respostaDaVenda, seccaoDaVenda } from "./venda.ts";

/** Um `bigint` sai como cadeia de dígitos. */
function semBigInt(valor: unknown): unknown {
  return JSON.parse(JSON.stringify(valor, (_k, v) => (typeof v === "bigint" ? v.toString() : v)));
}

const MOTIVO_DA_SECCAO: Readonly<Record<number, MotivoDeErro>> = {
  401: "sem_sessao", 404: "nao_encontrado", 409: "conflito", 429: "conflito", 503: "indisponivel",
};

/** Uma secção da página do produto que se grava à parte. Sem `gravar`, a flag dela está desligada. */
interface Seccao<P> {
  readonly recusa: (estado: number, erro: string) => Guardada;
  /** O corpo lido, ou a chave do texto que diz o que está mal. */
  readonly ler: (corpo: Corpo | null) => P | string;
  readonly gravar: ((tenantId: string, a: Actor, sku: string, pedido: P) => Promise<Guardada>) | undefined;
  readonly corpoMaximo?: number;
}

export function rotasDosProdutos(app: Hono, { opcoes, comercio, log, idempotencia, metricas, maximoKz, stockDoDono, codigoDeBarras, relogio, falhou, sessaoDe }: ContextoDoPainel): void {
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
    const faixa = await faixaDaTroca(opcoes.troca, sessao.s.tenantId, relogio(), (erro) => log?.excepcao(erro, "troca_do_dono"));
    return html(paginaDeProdutos(n, r.valor.itens, r.valor.truncada, stockDoDono, opcoes.ficha !== undefined, `${faixa}${acimaDoLimite(r.valor.limite)}`), 200, n, sessao.renovar);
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
    const sku = c.req.param("id");
    const [r, lida, porPonto, comVariantes] = await Promise.all([
      comercio.obterOferta(sessao.s.tenantId, actor(sessao.s), sku),
      opcoes.ficha?.lerFicha(sessao.s.tenantId, actor(sessao.s), sku),
      opcoes.stockPorPonto?.lerStock(sessao.s.tenantId, actor(sessao.s), sku),
      opcoes.variantes?.lerVariantes(sessao.s.tenantId, actor(sessao.s), sku),
    ]);
    if (r.tipo === "ok") {
      const seccoes: string[] = [];
      const guioes: string[] = [];
      const stock = porPonto?.tipo === "ok" ? porPonto.valor : null;
      const variantes = comVariantes?.tipo === "ok" ? comVariantes.valor : null;
      // Um produto com variantes não tem stock, e a ficha de uma combinação é a do produto.
      const combinacao = variantes !== null && variantes.sku !== sku;
      if (comVariantes !== undefined) {
        seccoes.push(seccaoDasVariantes(sku, variantes, r.valor.precoTipo === "fixo" ? r.valor.precoMinor : null));
        guioes.push(GUIAO_DAS_VARIANTES);
      }
      if (porPonto !== undefined && r.valor.comVariantes !== true) {
        seccoes.push(seccaoDoStock(sku, stock));
        guioes.push(GUIAO_DO_STOCK);
      }
      if (lida !== undefined && !combinacao) {
        seccoes.push(seccaoDaFicha(sku, lida.tipo === "ok" ? lida.valor : null));
        guioes.push(GUIAO_DA_FICHA);
      }
      if (opcoes.fotografia !== undefined) {
        // Uma variante mostra-se ao cliente sem fotografia: não se pede uma que ninguém ia ver.
        const nova = opcoes.fotografiaNova !== undefined && !combinacao && r.valor.comVariantes !== true;
        const tem = r.valor.comFotografia === true;
        if (tem || nova) seccoes.push(seccaoDaFotografia(sku, tem, nova));
        if (tem) guioes.push(GUIAO_DA_FOTOGRAFIA);
        if (nova) guioes.push(GUIAO_DA_FOTOGRAFIA_NOVA);
      }
      // Uma combinação sai com o produto dela, na página dele.
      const daVenda = opcoes.venda === undefined || combinacao ? "" : seccaoDaVenda(r.valor);
      if (daVenda !== "") {
        seccoes.push(daVenda);
        guioes.push(GUIAO_DA_VENDA);
      }
      const campos = { stockDoDono: stockDoDono && r.valor.comVariantes !== true && !repartido(stock), codigoDeBarras };
      const pagina = paginaDoProduto(n, r.valor, campos, seccoes.join("\n"), guioes.join("\n"));
      return html(pagina, 200, n, sessao.renovar);
    }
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
    const corpo = await corpoDaReentrada(c);
    if (corpo === null) {
      falhou("gravar", "invalido");
      return json({ erro: "corpo" }, 400, renovar);
    }
    const sku = c.req.param("id");
    const leitura = lerPedido(corpo, maximoKz, stockDoDono, codigoDeBarras);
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
        ...(pedido.codigoBarras === undefined ? {} : { codigoBarras: pedido.codigoBarras }),
      });
      if (r.tipo === "ok" && pedido.codigoBarras !== undefined && (r.valor.codigoBarras ?? null) !== pedido.codigoBarras) {
        // Como o stock, logo abaixo: a `COM_CODIGO_DE_BARRAS` só está ligada aqui.
        return { estado: 503, corpo: { erro: "indisponivel" } };
      }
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
      // A forma do código já se conferiu aqui: o que o COM recusa é outro produto da loja ter o mesmo.
      if (r.erro === "VALIDATION_ERROR" && typeof pedido.codigoBarras === "string") {
        return { estado: 409, corpo: { erro: "codigo_repetido" } };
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

  /** As mesmas barreiras do `PATCH`, e a mesma segunda leitura da revogação, para uma secção da página. */
  const daSeccao = <P>(rota: RotaDoPainel, outcome: string, x: Seccao<P>) => async (c: Context): Promise<Response> => {
    metricas.pedido(rota);
    const responder = (g: Guardada, extra: Record<string, string> = {}): Response => {
      const motivo = g.estado === 200 ? null : (MOTIVO_DA_SECCAO[g.estado] ?? "invalido");
      if (motivo !== null) falhou(rota, motivo);
      return json(g.corpo, g.estado, extra);
    };
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) return responder(x.recusa(401, "sessao"));
    const { s, renovar } = sessao;
    const { gravar } = x;
    if (gravar === undefined) return responder(x.recusa(404, "nao_encontrado"), renovar);
    const chave = c.req.header("idempotency-key") ?? "";
    const lido = FORMA_DA_CHAVE.test(chave) ? x.ler(await corpoDaReentrada(c, x.corpoMaximo)) : "corpo";
    if (typeof lido === "string") return responder(x.recusa(400, lido), renovar);
    const sku = c.req.param("id") ?? "";
    const desfecho = await idempotencia.uma(s.tenantId, chave, `${rota}\u0000${sku}\u0000${canonico(lido)}`, async () => {
      if (await opcoes.revogacoes.revogada(s)) return x.recusa(401, "sessao");
      return gravar(s.tenantId, actor(s), sku, lido);
    });
    if (desfecho.tipo === "reutilizada") return responder(x.recusa(422, "corpo"), renovar);
    if (desfecho.resposta.estado === 200 && desfecho.tipo === "nova") log?.info({ outcome });
    return responder(desfecho.resposta, desfecho.tipo === "repetida" ? { ...renovar, "idempotent-replayed": "true" } : renovar);
  };

  const { ficha, fotografia, stockPorPonto, variantes, venda } = opcoes;
  app.post("/painel/produtos/:id/ficha", daSeccao<GravacaoDaFicha>("ficha_gravar", "painel_ficha_gravada", {
    recusa: recusaDaFicha,
    ler: lerGravacaoDaFicha,
    gravar: ficha && (async (t, a, sku, g) => respostaDaFicha(await ficha.gravarFicha(t, a, sku, g))),
  }));
  app.post("/painel/produtos/:id/fotografia", daSeccao<Corpo>("fotografia_tirar", "painel_fotografia_tirada", {
    recusa: recusaDaFotografia,
    ler: (corpo) => corpo ?? "corpo",
    gravar: fotografia && (async (t, a, sku) => respostaDaFotografia(await fotografia.tirarFotografia(t, a, sku))),
  }));
  app.post("/painel/produtos/:id/venda", daSeccao<{ readonly aVenda: boolean }>("venda_mudar", "painel_venda_mudada", {
    recusa: recusaDaVenda,
    ler: lerMudancaDaVenda,
    gravar: venda && (async (t, a, sku, { aVenda }) => respostaDaVenda(await venda.mudarAVenda(t, a, sku, aVenda))),
  }));
  // A imagem demora a conferir, e a sessão lê-se outra vez antes de a pôr no produto, como no `PATCH`.
  app.post("/painel/produtos/:id/fotografia/nova", async (c) => {
    metricas.pedido("fotografia_por");
    const sessao = await sessaoDe(c.req.header("cookie"));
    const responder = (g: Guardada): Response => {
      if (g.estado !== 200) falhou("fotografia_por", MOTIVO_DA_SECCAO[g.estado] ?? "invalido");
      return json(g.corpo, g.estado, sessao?.renovar);
    };
    if (sessao === null) return responder(recusaDaNova(401, "sessao"));
    const conferencia = opcoes.fotografiaNova;
    if (conferencia === undefined || fotografia === undefined) return responder(recusaDaNova(404, "nao_encontrado"));
    const { s } = sessao;
    const sku = c.req.param("id");
    const envio = c.req.header("idempotency-key") ?? "";
    if (!FORMA_DO_ENVIO.test(envio)) return responder(recusaDaNova(400, "corpo"));
    const imagem = await corpoDaFoto(c);
    if (typeof imagem === "string") return responder(recusaDaNova(imagem === "tipo" ? 415 : 413, imagem));
    const oferta = await comercio.obterOferta(s.tenantId, actor(s), sku);
    if (oferta.tipo !== "ok") {
      const naoHa = oferta.tipo === "erro" && oferta.erro === "NOT_FOUND";
      return responder(naoHa ? recusaDaNova(404, "nao_encontrado") : recusaDaNova(503, "indisponivel"));
    }
    const porPor = { outcome: "painel_fotografia_por_por", tenant_id: s.tenantId };
    const conferida = await conferencia.guardar(s.tenantId, sku, imagem, envio);
    if (conferida.tipo === "recusada") return responder(recusaDaNova(422, conferida.motivo));
    if (conferida.tipo === "ocupado") return responder(recusaDaNova(429, "ocupado"));
    if (conferida.tipo !== "guardada") {
      if (conferida.tipo === "sem_resposta") log?.warn(porPor);
      return responder(recusaDaNova(503, conferida.tipo === "sem_quem_confira" ? "sem_quem_confira" : "indisponivel"));
    }
    if (await opcoes.revogacoes.revogada(s)) {
      log?.warn(porPor);
      return responder(recusaDaNova(401, "sessao"));
    }
    const posta = await fotografia.porFotografia(s.tenantId, actor(s), sku, conferida.fotoRef);
    if (posta.tipo !== "ok") {
      if (posta.tipo === "erro" && posta.erro === "NOT_FOUND") return responder(recusaDaNova(404, "nao_encontrado"));
      log?.warn(porPor);
      return responder(recusaDaNova(503, "indisponivel"));
    }
    if (!posta.valor.posta) return responder(recusaDaNova(409, "ultrapassada"));
    log?.info({ outcome: "painel_fotografia_posta" });
    return responder({ estado: 200, corpo: {} });
  });
  app.post("/painel/produtos/:id/stock", daSeccao<Reparticao>("stock_gravar", "painel_stock_repartido", {
    recusa: recusaDaReparticao,
    ler: lerReparticao,
    gravar: stockPorPonto && (async (t, a, sku, x) => respostaDaReparticao(await stockPorPonto.repartirStock(t, a, sku, x))),
  }));
  app.post("/painel/produtos/:id/variantes", daSeccao<GravacaoDasVariantes>("variantes_gravar", "painel_variantes_gravadas", {
    recusa: recusaDasVariantes,
    ler: (corpo) => lerGravacaoDasVariantes(corpo, maximoKz),
    gravar: variantes && (async (t, a, sku, g) => respostaDasVariantes(await variantes.gravarVariantes(t, a, sku, g))),
    corpoMaximo: CORPO_MAXIMO_DAS_VARIANTES,
  }));
}
