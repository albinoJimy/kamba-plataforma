/**
 * O pedido do cliente para cancelar uma encomenda paga, no painel (KAM-399).
 *
 *     POST  /painel/encomendas/:id/cancelamento   a loja aceita ou recusa, em JSON
 *
 * Os pedidos por responder mostram-se no topo das encomendas, sejam quais forem os filtros, e os
 * dois botões na página de cada uma. Quem decide e guarda é o COM (`cancelamento/` de lá), e a
 * plataforma não move dinheiro (ADR-004). Uma encomenda por pagar cancela-a o cliente sozinho.
 *
 * Sem a `COM_CANCELAMENTO`, a rota responde 404 e nada se mostra.
 */

import { linhasDaInscricao, numaLigacaoDaInscricao, type PoolDaInscricao } from "@kamba/core-ts/inscricao";
import { comTenant } from "@kamba/core-ts/tenant_guard";
import type { Hono } from "hono";

import type { Actor, Encomenda, Resposta } from "./comercio.ts";
import { lerAte } from "./importacao.ts";
import type { MotivoDeErro } from "./metricas.ts";
import { dataEmLuanda, escapar, horaEmLuanda, kz } from "./pagina.ts";
import { actor, type ContextoDoPainel } from "./rotas_comum.ts";

/** Quantos pedidos se mostram, do mais antigo ao mais novo. Os outros aparecem à medida que se respondem. */
export const TECTO_DOS_PEDIDOS = 20;
const CORPO_MAXIMO_DA_DECISAO = 1024;

export const SQL_CANCELAMENTOS_POR_DECIDIR = `
  SELECT o.id::text AS order_id, o.numero_publico, o.total_minor, r.pedido_at
    FROM platform.order_cancel_requests r
    JOIN platform.orders_mirror o ON o.tenant_id = r.tenant_id AND o.id = r.order_id AND o.deleted_at IS NULL
   WHERE r.tenant_id = $1 AND r.decisao IS NULL
   ORDER BY r.pedido_at, r.id
   LIMIT $2`;

export interface PedidoPorDecidir {
  readonly orderId: string;
  readonly numeroPublico: string;
  readonly totalMinor: bigint;
  readonly pedidoAt: string;
}

/** `motivo` é uma das chaves dos `TEXTOS_DAS_RECUSAS_DA_DECISAO`. */
export type DecisaoFeita = { readonly feito: true } | { readonly feito: false; readonly motivo: string };

export interface CancelamentosDoPainel {
  porDecidir(tenantId: string): Promise<readonly PedidoPorDecidir[]>;
  decidirCancelamento(tenantId: string, a: Actor, pedidoId: string, aceite: boolean): Promise<Resposta<DecisaoFeita>>;
}

/** Lê os pedidos na base, como `kamba_app` e sob a RLS do tenant da sessão, e decide pelo COM. */
export class CancelamentosNaBase implements CancelamentosDoPainel {
  readonly #pool: PoolDaInscricao;
  readonly #com: Pick<CancelamentosDoPainel, "decidirCancelamento">;

  constructor(pool: PoolDaInscricao, com: Pick<CancelamentosDoPainel, "decidirCancelamento">) {
    this.#pool = pool;
    this.#com = com;
  }

  async porDecidir(tenantId: string): Promise<readonly PedidoPorDecidir[]> {
    const linhas = await numaLigacaoDaInscricao(this.#pool, (bd) =>
      comTenant(bd, tenantId, (tx) => linhasDaInscricao(tx, SQL_CANCELAMENTOS_POR_DECIDIR, [tenantId, TECTO_DOS_PEDIDOS])),
    );
    return linhas.map((l) => ({
      orderId: String(l["order_id"]),
      numeroPublico: String(l["numero_publico"]),
      totalMinor: BigInt(String(l["total_minor"])),
      pedidoAt: new Date(l["pedido_at"] as string | Date).toISOString(),
    }));
  }

  decidirCancelamento(tenantId: string, a: Actor, pedidoId: string, aceite: boolean): Promise<Resposta<DecisaoFeita>> {
    return this.#com.decidirCancelamento(tenantId, a, pedidoId, aceite);
  }
}

/** Porque a resposta não se gravou. As chaves são as do COM, que o ensaio confronta. */
export const TEXTOS_DAS_RECUSAS_DA_DECISAO: Readonly<Record<string, string>> = {
  ja_decidido: "Este pedido já foi respondido. Recarregue a página.",
  ja_nao_se_cancela: "A encomenda já saiu para entrega ou já foi entregue, e não se cancela por aqui. Recuse o pedido e fale com o cliente.",
  ja_em_reembolso: "A encomenda já está cancelada, com o dinheiro por devolver. Aceite o pedido, para o cliente ficar a saber.",
};
const MUDOU = "A encomenda mudou entretanto. Recarregue a página.";
const INDISPONIVEL = "Não foi possível gravar. Tente outra vez daqui a pouco.";

/** A parte da página das encomendas. Vazia sem pedidos; `null` é «não se leu». */
export function parteDosPedidos(pedidos: readonly PedidoPorDecidir[] | null): string {
  if (pedidos === null) {
    return '<p class="aviso">Não foi possível ver se há pedidos de cancelamento. Recarregue a página.</p>';
  }
  if (pedidos.length === 0) return "";
  const linhas = pedidos.map(
    (p) =>
      `<li><a href="/painel/encomendas/${encodeURIComponent(p.orderId)}">${escapar(p.numeroPublico)}</a>, ${escapar(kz(p.totalMinor))}, pedido a ${escapar(dataEmLuanda(p.pedidoAt))} às ${escapar(horaEmLuanda(p.pedidoAt))}</li>`,
  );
  return `<div class="cartao" data-cancelamentos><p class="aviso">Clientes que pediram para cancelar uma encomenda paga, e esperam pela sua resposta:</p><ul>${linhas.join("\n")}</ul></div>`;
}

/** O guião dos dois botões. **Literal**, pela razão do `GUIAO_DOS_PRODUTOS`. */
export const GUIAO_DO_CANCELAMENTO = [
  "document.querySelectorAll('form.cancelamento').forEach(function (f) {",
  "  var saida = f.querySelector('.saida'), botoes = f.querySelectorAll('button');",
  "  f.addEventListener('submit', async function (ev) {",
  "    ev.preventDefault();",
  "    var b = ev.submitter;",
  "    if (!b || !window.confirm(b.dataset.confirmar)) return;",
  "    botoes.forEach(function (x) { x.disabled = true; });",
  "    saida.textContent = 'A gravar...';",
  "    try {",
  "      var r = await fetch(f.action, { method: 'POST', credentials: 'same-origin',",
  "        headers: { 'content-type': 'application/json' },",
  "        body: JSON.stringify({ pedido: f.dataset.pedido, aceite: b.value === 'sim' }) });",
  "      var j = await r.json().catch(function () { return {}; });",
  "      if (r.ok) { window.location.assign(f.dataset.volta); return; }",
  "      saida.textContent = r.status === 401 ? 'A sessão terminou. Entre outra vez.' : (j.texto || 'Não foi possível gravar.');",
  "    } catch (x) { saida.textContent = 'Sem ligação. Tente outra vez.'; }",
  "    botoes.forEach(function (x) { x.disabled = false; });",
  "  });",
  "});",
].join("\n");

/** Os dois botões, na página da encomenda. Vazio quando não há pedido por responder. */
export function parteDaDecisao(nonce: string, e: Encomenda): string {
  if (e.cancelamentoPedido === undefined) return "";
  const volta = `/painel/encomendas/${encodeURIComponent(e.orderId)}`;
  const valor = escapar(kz(e.totalMinor));
  const ja = e.devolvidoMinor === undefined ? "" : ` Já devolveu, ou tem por devolver, ${escapar(kz(e.devolvidoMinor))} desta encomenda: desconte-os.`;
  return `<form class="cartao cancelamento" method="post" action="${escapar(volta)}/cancelamento" data-volta="${escapar(volta)}" data-pedido="${escapar(e.cancelamentoPedido)}">
<p class="aviso">O cliente pediu para cancelar esta encomenda, já paga: ${valor}.</p>
<p>Se aceitar, a encomenda cancela-se e é a loja que devolve o dinheiro.${ja} Os artigos não voltam sozinhos: reponha a quantidade deles na página dos produtos. Se recusar, a encomenda segue como está. O Assistente diz a resposta ao cliente se ele tiver escrito nas últimas 24 horas.</p>
<button type="submit" value="sim" data-confirmar="Cancelar a encomenda? Não se volta atrás. A KAMBÁ não move o dinheiro: é a loja que devolve ${valor} ao cliente.${ja}">Aceitar e cancelar</button>
<button type="submit" value="nao" data-confirmar="Recusar o pedido? A encomenda segue como está.">Recusar</button><div class="saida" role="status"></div></form>
<script nonce="${escapar(nonce)}">${GUIAO_DO_CANCELAMENTO}</script>`;
}

const MOTIVO_POR_ESTADO: Readonly<Record<number, MotivoDeErro>> = {
  401: "sem_sessao",
  404: "nao_encontrado",
  409: "conflito",
  503: "indisponivel",
};

function resposta(r: Resposta<DecisaoFeita>): readonly [number, unknown] {
  if (r.tipo === "ok") {
    return r.valor.feito
      ? [200, {}]
      : [409, { erro: "recusado", texto: TEXTOS_DAS_RECUSAS_DA_DECISAO[r.valor.motivo] ?? MUDOU }];
  }
  const mudou = r.tipo === "conflito" || r.erro === "NOT_FOUND" || r.erro === "VALIDATION_ERROR";
  return mudou ? [409, { erro: "conflito", texto: MUDOU }] : [503, { erro: "indisponivel", texto: INDISPONIVEL }];
}

/**
 * Só JSON, corpo com tecto e a segunda leitura da revogação, como as outras gravações do painel.
 * Sem `Idempotency-Key`: o pedido só se decide uma vez, e a repetição ouve que já foi respondido.
 */
export function rotaDoCancelamento(app: Hono, { opcoes, metricas, falhou, sessaoDe }: ContextoDoPainel): void {
  app.post("/painel/encomendas/:id/cancelamento", async (c) => {
    metricas.pedido("cancelamento_decidir");
    const responder = (estado: number, corpo: unknown, extra: Record<string, string> = {}): Response => {
      if (estado !== 200) falhou("cancelamento_decidir", MOTIVO_POR_ESTADO[estado] ?? "invalido");
      return new Response(JSON.stringify(corpo), {
        status: estado,
        headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", ...extra },
      });
    };
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) return responder(401, { erro: "sessao" });
    const { s, renovar } = sessao;
    if (opcoes.cancelamentos === undefined) return responder(404, { erro: "nao_encontrado" }, renovar);
    if (!(c.req.header("content-type") ?? "").toLowerCase().startsWith("application/json")) {
      return responder(415, { erro: "tipo_de_conteudo" }, renovar);
    }
    const bytes = await lerAte(c.req.raw, CORPO_MAXIMO_DA_DECISAO);
    let corpo: { pedido?: unknown; aceite?: unknown } | null = null;
    try {
      if (bytes !== null) corpo = JSON.parse(Buffer.from(bytes).toString("utf8"));
    } catch {
      // Fica `null`, e recusa-se já a seguir.
    }
    const { pedido, aceite } = corpo ?? {};
    if (typeof pedido !== "string" || typeof aceite !== "boolean") return responder(400, { erro: "campos", texto: MUDOU }, renovar);
    if (await opcoes.revogacoes.revogada(s)) return responder(401, { erro: "sessao" });
    const [estado, dito] = resposta(await opcoes.cancelamentos.decidirCancelamento(s.tenantId, actor(s), pedido, aceite));
    return responder(estado, dito, renovar);
  });
}
