/**
 * Os comprovativos que o cliente mandou, na página onde a loja confirma o pagamento (KAM-402).
 *
 *     GET  /painel/encomendas/:id/comprovativos/:asset   um ficheiro, pelo lote
 *
 * **Não são prova** (ADR-013): ajudam a encontrar a transferência na app do banco, e a página
 * continua a pedir o valor que lá se viu. A lista lê-se na base, sob a RLS da loja da sessão; o
 * ficheiro lê-o o lote (`lote/comprovativo.ts`), porque a credencial de armazenamento do painel só
 * grava (KAM-252).
 *
 * O ficheiro vem de fora. Uma imagem abre-se sem mais nada poder correr na página dela, e um PDF
 * descarrega-se em vez de se abrir aqui.
 *
 * Sem a `KAMBA_COMPROVATIVO_DE_TRANSFERENCIA`, a rota responde 404 e nada se mostra.
 */

import { linhasDaInscricao, numaLigacaoDaInscricao, type PoolDaInscricao } from "@kamba/core-ts/inscricao";
import { comTenant } from "@kamba/core-ts/tenant_guard";
import type { Hono } from "hono";

import type { Comprovativo, LerComprovativo } from "../lote/comprovativo.ts";
import { dataEmLuanda, escapar, horaEmLuanda, paginaIndisponivel, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";
import { html, nonce, type ContextoDoPainel } from "./rotas_comum.ts";

/** Os quatro estados da `media_assets`, e `apagado` quando a linha já saiu. */
export type EstadoDoFicheiro = "pendente" | "armazenado" | "falhou" | "apagado";

export interface ComprovativoNaLista {
  readonly assetId: string;
  readonly estado: EstadoDoFicheiro;
  readonly pdf: boolean;
  readonly recebidoAt: string;
}

export interface ComprovativosDoPainel {
  /** Os da encomenda, do mais novo ao mais antigo. */
  daEncomenda(tenantId: string, orderId: string): Promise<readonly ComprovativoNaLista[]>;
  /** Um ficheiro. Levanta se o lote não respondeu. */
  readonly abrir: LerComprovativo;
}

/** `$1` a loja, `$2` a encomenda. O ficheiro fora do prazo conta como apagado: a purga da noite leva-o. O que não chegou em
 *  três horas já não chega: a `med-recuperar` desiste ao fim de uma. */
export const SQL_COMPROVATIVOS_DA_ENCOMENDA = `
  SELECT substr(m.canal_msg_id, length('comprovativo:') + 1) AS asset_id, m.criado_at, a.classe,
         CASE WHEN a.asset_id IS NULL OR a.retain_until <= now() THEN 'apagado'
              WHEN a.estado = 'rejeitado' OR (a.estado = 'pendente' AND a.criado_at < now() - interval '3 hours') THEN 'falhou'
              ELSE a.estado END AS estado
    FROM platform.manual_confirmations m
    JOIN platform.payment_charges c ON c.tenant_id = m.tenant_id AND c.id = m.charge_id
    LEFT JOIN platform.media_assets a
           ON a.tenant_id = m.tenant_id AND m.canal_msg_id = 'comprovativo:' || a.asset_id::text
   WHERE m.tenant_id = $1 AND c.order_id = $2::uuid AND m.fase = 'comprovativo_cliente'
   ORDER BY m.criado_at DESC, m.id
`;

export class ComprovativosNaBase implements ComprovativosDoPainel {
  readonly #pool: PoolDaInscricao;
  readonly abrir: LerComprovativo;

  constructor(pool: PoolDaInscricao, abrir: LerComprovativo) {
    this.#pool = pool;
    this.abrir = abrir;
  }

  async daEncomenda(tenantId: string, orderId: string): Promise<readonly ComprovativoNaLista[]> {
    const linhas = await numaLigacaoDaInscricao(this.#pool, (bd) =>
      comTenant(bd, tenantId, (tx) => linhasDaInscricao(tx, SQL_COMPROVATIVOS_DA_ENCOMENDA, [tenantId, orderId])),
    );
    return linhas.map((l) => ({
      assetId: String(l["asset_id"]),
      estado: l["estado"] as EstadoDoFicheiro,
      pdf: l["classe"] === "media_documento",
      recebidoAt: new Date(l["criado_at"] as string | Date).toISOString(),
    }));
  }
}

// *Proposta*, todos os textos: o Armando aprova-os antes de a flag se ligar em produção.
const SEM_FICHEIRO: Readonly<Record<Exclude<EstadoDoFicheiro, "armazenado">, string>> = {
  pendente: "O ficheiro ainda está a chegar. Recarregue a página daqui a uns minutos.",
  falhou: "O ficheiro não chegou até nós. Se precisar dele, peça-o ao cliente.",
  apagado: "O ficheiro já foi apagado.",
};

/** A parte da página do pagamento. Vazia sem comprovativos; `null` é «não se leu». */
export function parteDosComprovativos(orderId: string, lista: readonly ComprovativoNaLista[] | null): string {
  if (lista === null) {
    return '<p class="aviso">Não foi possível ver se o cliente mandou um comprovativo. Recarregue a página.</p>';
  }
  if (lista.length === 0) return "";
  const linhas = lista.map((c) => {
    const quando = `${escapar(dataEmLuanda(c.recebidoAt))} às ${escapar(horaEmLuanda(c.recebidoAt))}`;
    if (c.estado !== "armazenado") return `<li>${quando}. ${SEM_FICHEIRO[c.estado]}</li>`;
    const caminho = `/painel/encomendas/${encodeURIComponent(orderId)}/comprovativos/${encodeURIComponent(c.assetId)}`;
    const texto = c.pdf ? "Descarregar o PDF" : "Ver a imagem";
    return `<li>${quando}. <a href="${escapar(caminho)}" target="_blank" rel="noopener">${texto}</a></li>`;
  });
  return `<div class="cartao" data-comprovativos><p>O que o cliente mandou. Não prova que o dinheiro entrou: use-o só para encontrar a transferência na app do banco.</p><ul>${linhas.join("\n")}</ul></div>`;
}

/** Uma resposta com o ficheiro. Nada nele corre como página nossa, nem fica em caches. */
export function respostaDoFicheiro({ bytes, contentType }: Comprovativo, extra: Record<string, string>): Response {
  const pdf = contentType === "application/pdf";
  const nome = pdf ? "comprovativo.pdf" : contentType === "image/png" ? "comprovativo.png" : "comprovativo.jpg";
  return new Response(new Uint8Array(bytes), {
    status: 200,
    headers: {
      "content-type": contentType,
      "content-disposition": `${pdf ? "attachment" : "inline"}; filename="${nome}"`,
      "content-security-policy": "default-src 'none'; sandbox",
      "x-content-type-options": "nosniff",
      "referrer-policy": "no-referrer",
      "cache-control": "no-store",
      ...extra,
    },
  });
}

const FORMA_DO_UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export function rotasDosComprovativos(app: Hono, contexto: ContextoDoPainel): void {
  const { opcoes, metricas, falhou, sessaoDe, log } = contexto;

  app.get("/painel/encomendas/:id/comprovativos/:asset", async (c) => {
    metricas.pedido("comprovativo");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("comprovativo", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    const [id, asset] = [c.req.param("id").toLowerCase(), c.req.param("asset").toLowerCase()];
    let ficheiro: Comprovativo | null = null;
    if (opcoes.comprovativos !== undefined && FORMA_DO_UUID.test(id) && FORMA_DO_UUID.test(asset)) {
      try {
        ficheiro = await opcoes.comprovativos.abrir(sessao.s.tenantId, id, asset);
      } catch (erro) {
        log?.warn({ outcome: "painel_comprovativo_indisponivel", error_code: erro instanceof Error ? erro.name : "desconhecido" });
        falhou("comprovativo", "indisponivel");
        return html(paginaIndisponivel(n), 503, n, sessao.renovar);
      }
    }
    if (ficheiro === null) {
      falhou("comprovativo", "nao_encontrado");
      return html(paginaNaoEncontrada(n), 404, n, sessao.renovar);
    }
    return respostaDoFicheiro(ficheiro, sessao.renovar);
  });
}
