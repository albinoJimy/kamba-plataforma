/**
 * A fotografia de um produto no painel (KAM-606): o dono sabe se os clientes a vêem, e tira-a.
 *
 * A secção vive na página do produto, e o pedido é `POST /painel/produtos/:id/fotografia` (`./rotas_produtos.ts`). Sem
 * fotografia não há secção. A imagem não se mostra: este processo não chega ao armazenamento.
 */

import type { Actor, Resposta } from "./comercio.ts";
import type { Guardada } from "./idempotencia.ts";
import { escapar } from "./pagina.ts";
import { guiaoDaSeccao } from "./seccao.ts";

export interface FotografiaDoPainel {
  tirarFotografia(tenantId: string, a: Actor, sku: string): Promise<Resposta<unknown>>;
}

const TEXTOS: Readonly<Record<string, string>> = {
  corpo: "Não foi possível ler o pedido. Recarregue a página.",
  nao_encontrado: "Este produto já não existe.",
  sessao: "A sessão terminou. Entre outra vez.",
  indisponivel: "Não foi possível tirar a fotografia. Tente outra vez daqui a pouco.",
};

export const recusaDaFotografia = (estado: number, erro: string): Guardada => ({
  estado, corpo: { erro, texto: TEXTOS[erro] }, guardar: false,
});

export function respostaDaFotografia(r: Resposta<unknown>): Guardada {
  if (r.tipo === "ok") return { estado: 200, corpo: {} };
  return r.tipo === "erro" && r.erro === "NOT_FOUND"
    ? recusaDaFotografia(404, "nao_encontrado")
    : recusaDaFotografia(503, "indisponivel");
}

export function seccaoDaFotografia(sku: string): string {
  return `<form class="fotografia cartao" data-sku="${escapar(sku)}"><h2>Fotografia</h2>
<p>Este produto tem uma fotografia, a do dia em que o publicou, e o assistente pode mostrá-la aos clientes. Se a tirar, deixa de a mostrar. As que já foram enviadas ficam no WhatsApp de quem as recebeu, e uma resposta que já vá a caminho ainda a pode levar.</p>
<label><input type="checkbox" name="confirmar" required> Quero tirar a fotografia. Não a posso voltar a pôr aqui no painel.</label>
<button type="submit">Tirar fotografia</button> <span class="saida" role="status"></span></form>`;
}

export const GUIAO_DA_FOTOGRAFIA = guiaoDaSeccao("fotografia", []);
