/**
 * Corrigir uma encomenda (KAM-411), na transacção de quem chama.
 *
 * ```text
 * por pagar   propor      uma versão nova, e o cliente ouve o que muda
 *             retirar     a loja desiste antes de ele responder
 *             responder   aceite: nasce outra encomenda, e a antiga cancela-se. Recusada: fica como está
 * paga        reembolsar  só se devolve uma parte; a encomenda não muda
 * ```
 *
 * **Aceitar é uma transacção só.** A antiga cancela-se, o stock dela volta, a nova nasce e fica com o
 * dela. Se um artigo se esgotou entretanto, desfaz-se tudo e o cliente fica com a encomenda que tinha.
 * A cobrança da antiga anula-a o serviço de pagamentos, e a da nova nasce como a de qualquer outra.
 */

import { PRAZO_DE_OMISSAO_MIN } from "@kamba/core-ts/pagamentos";

import { prazoAGravar, prazoDaEncomenda, prazoProvisorioMs } from "../meios/prazos.ts";
import { SQL_ABRIR_CRIACAO, SQL_DESFAZER_CRIACAO, SQL_FECHAR_CRIACAO } from "../orders/consultas.ts";
import { emInteiroSeguro, EMISSOES, emitir, payloadDeCorreccaoProposta, payloadDeReembolsoPedido } from "../orders/eventos.ts";
import { linhasDoSnapshot } from "../orders/listagem.ts";
import { registar } from "../orders/mirror.ts";
import type { Encomendas } from "../orders/transition.ts";
import { emitirStockBaixo } from "../produtos/eventos.ts";
import { TTL_OMISSAO_MS } from "../reservations/contrato.ts";
import { reserveStock } from "../reservations/reserve.ts";
import {
  SQL_CORRECCAO,
  SQL_CORRECCAO_ABERTA,
  SQL_ENCOMENDA_DA_CORRECCAO,
  SQL_FECHAR_CORRECCAO,
  SQL_JA_A_DEVOLVER,
  SQL_PASSAR_A_MORADA,
  SQL_PASSAR_AS_OBSERVACOES,
  SQL_RETIRAR_A_ABERTA,
  SQL_TRANCAR_A_TROCA,
  TABELA_DAS_CORRECCOES,
} from "./consultas.ts";
import {
  CAUSA_DA_CORRECCAO,
  type MotivoDaCorreccao,
  type PedidoDeCorreccao,
  type RespostaAoCliente,
  type RespostaDeCorrigir,
  type RespostaDeRetirar,
  type RespostaDoReembolso,
} from "./contrato.ts";
import { auditar, cancelarELibertar, GestaoPorFazer, type Linha, recusaDeCorrigir, recusaPorEstado, trancar } from "./encomenda.ts";
import { comporVersao, meioDaVersao, type MontagemDaGestao, type VersaoNova } from "./proposta.ts";

async function gravar(e: Encomendas, orderId: string, valores: Readonly<Record<string, unknown>>): Promise<string> {
  const [linha] = await e.repo.inserirNoTenant({
    tabela: TABELA_DAS_CORRECCOES,
    valores: { order_id: orderId, actor_kind: e.ctx.actor.kind, actor_id: e.ctx.actor.id, ...valores },
    sufixo: "RETURNING id",
  });
  if (linha === undefined) throw new GestaoPorFazer(orderId, "a correccao nao se gravou");
  return String(linha["id"]);
}

/** A forma do `lines_snapshot`, que é a que a encomenda nova vai ter. */
const comoSnapshot = (linhas: VersaoNova["linhas"]): string =>
  JSON.stringify(
    linhas.map((l) => ({
      sku: l.sku,
      nome: l.nome,
      qty: l.qty,
      preco_minor: emInteiroSeguro(l.precoMinor, `preco_minor de ${l.sku}`),
      preco_tipo: l.precoTipo,
      origem_preco: l.origemPreco,
    })),
  );

/** `null` quando a encomenda não existe nesta loja. */
export async function propor(
  e: Encomendas,
  m: MontagemDaGestao,
  orderId: string,
  pedido: PedidoDeCorreccao,
): Promise<RespostaDeCorrigir | null> {
  const linha = await trancar(e, orderId);
  if (linha === null) return null;
  const recusa = recusaDeCorrigir(linha);
  if (recusa !== null) return { feito: false, motivo: recusa };
  const versao = await comporVersao(e, m, linha, pedido);
  if ("motivo" in versao) return { feito: false, ...versao };
  // Uma proposta de cada vez: a nova toma o lugar da que o cliente ainda não respondeu.
  await e.repo.noTenant(SQL_RETIRAR_A_ABERTA, [orderId]);
  const currency = String(linha["currency"]);
  const correccaoId = await gravar(e, orderId, {
    tipo: "versao_nova",
    motivo: pedido.motivo,
    estado: "proposta",
    linhas: comoSnapshot(versao.linhas),
    entrega_modo: versao.entregaModo,
    entrega_zona_id: versao.zona?.id ?? null,
    entrega_zona_nome: versao.zona?.nome ?? null,
    entrega_minor: versao.entregaMinor.toString(),
    levantamento_ponto_id: versao.ponto?.id ?? null,
    levantamento_ponto_nome: versao.ponto?.nome ?? null,
    total_minor: versao.totalMinor.toString(),
    currency,
  });
  await auditar(e, "order.correct", orderId, ["proposta", correccaoId, pedido.motivo, versao.totalMinor.toString()]);
  await emitir(e.emitir, e.ctx.tenantId, {
    ...EMISSOES.correccao,
    orderId,
    payload: payloadDeCorreccaoProposta(orderId, correccaoId),
  });
  return { feito: true, numeroPublico: String(linha["numero_publico"]), correccaoId, totalMinor: versao.totalMinor, currency };
}

async function fechar(e: Encomendas, correccaoId: string, estado: string, novaOrderId: string | null = null): Promise<void> {
  const [fechada] = await e.repo.noTenant(SQL_FECHAR_CORRECCAO, [correccaoId, estado, novaOrderId]);
  if (fechada === undefined) throw new GestaoPorFazer(correccaoId, "a proposta ja nao estava aberta");
}

/**
 * A loja desiste da proposta. O cliente não ouve nada, porque nada mudou para ele; se tocar no botão
 * antigo, lê que já não vale. `null` quando a proposta não existe nesta loja.
 */
export async function retirar(e: Encomendas, correccaoId: string): Promise<RespostaDeRetirar | null> {
  const aberta = await abrir(e, correccaoId, null);
  if (aberta === null) return null;
  if (aberta.correccao["estado"] !== "proposta") return { feito: false };
  await fechar(e, correccaoId, "retirada");
  await auditar(e, "order.correct", String(aberta.encomenda["id"]), ["retirada", correccaoId]);
  return { feito: true };
}

/** A encomenda trancada, e só depois a proposta: quem responde e quem retira esperam um pelo outro. */
async function abrir(
  e: Encomendas,
  correccaoId: string,
  contactId: string | null,
): Promise<{ readonly encomenda: Linha; readonly correccao: Linha } | null> {
  const [dela] = await e.repo.noTenant(SQL_ENCOMENDA_DA_CORRECCAO, [correccaoId, contactId]);
  if (dela === undefined) return null;
  const encomenda = await trancar(e, String(dela["order_id"]));
  const [correccao] = await e.repo.noTenant(SQL_CORRECCAO, [correccaoId]);
  return encomenda === null || correccao === undefined ? null : { encomenda, correccao };
}

/** `null` quando a proposta não existe, ou é de outro cliente. O segundo toque responde o mesmo. */
export async function responder(
  e: Encomendas,
  m: MontagemDaGestao,
  correccaoId: string,
  contactId: string,
  aceite: boolean,
): Promise<RespostaAoCliente | null> {
  const aberta = await abrir(e, correccaoId, contactId);
  if (aberta === null) return null;
  const { encomenda, correccao } = aberta;
  const numeroPublico = String(encomenda["numero_publico"]);
  const estado = String(correccao["estado"]);
  // Já a aceitou: qualquer toque a seguir ouve isso, com o número que passou a valer.
  if (estado === "aceite") return { feito: true, aceite: true, numeroPublico: String(correccao["novo_numero"]) };
  if (estado === "recusada" && !aceite) return { feito: true, aceite, numeroPublico };
  if (estado !== "proposta") return { feito: false, motivo: "ja_nao_vale", numeroPublico };
  // Paga, expirada ou cancelada entretanto: dizer «fica como estava» era falso.
  const fechada = recusaPorEstado(encomenda) !== null;
  if (!aceite && !fechada) {
    await fechar(e, correccaoId, "recusada");
    return { feito: true, aceite, numeroPublico };
  }
  const nova = fechada ? "ja_nao_vale" : await trocar(e, m, encomenda, correccao);
  if (typeof nova === "string") {
    // A encomenda de antes fica como estava. A loja vê a proposta fechada, e pode fazer outra.
    await fechar(e, correccaoId, "retirada");
    return { feito: false, motivo: nova, numeroPublico };
  }
  await fechar(e, correccaoId, "aceite", nova.orderId);
  return { feito: true, aceite, numeroPublico: nova.numeroPublico };
}

/** Cancela a encomenda de antes e faz nascer a nova, ou não faz nada. */
async function trocar(
  e: Encomendas,
  m: MontagemDaGestao,
  antes: Linha,
  correccao: Linha,
): Promise<{ readonly orderId: string; readonly numeroPublico: string } | "ja_nao_vale" | "sem_stock"> {
  const linhas = linhasDoSnapshot(correccao["linhas"]);
  const entregaModo = String(correccao["entrega_modo"]) as VersaoNova["entregaModo"];
  const totalMinor = BigInt(String(correccao["total_minor"]));
  const antigaId = String(antes["id"]);
  // O que a loja pode ter mudado desde que propôs. O preço não: é o que o cliente está a aceitar.
  const meio = await meioDaVersao(e, m, antes, { entregaModo, totalMinor });
  if (typeof meio === "object" && meio !== null) return "ja_nao_vale";
  const minutos = m.prazoDaLoja ? await prazoDaEncomenda(e, meio) : PRAZO_DE_OMISSAO_MIN;

  await e.repo.noTenant(SQL_TRANCAR_A_TROCA, [antigaId, linhas.map((l) => l.sku)]);
  await e.emitir.query(SQL_ABRIR_CRIACAO);
  await cancelarELibertar(e, antes, CAUSA_DA_CORRECCAO);
  const nova = await registar(e, {
    // Uma proposta faz uma encomenda, e a unicidade da chave prova-o na base.
    intentKey: `correccao:${String(correccao["id"])}`,
    contactId: String(antes["contact_id"]),
    totalMinor,
    currency: String(correccao["currency"]),
    entregaModo,
    entrega:
      (correccao["entrega_zona_id"] ?? null) === null
        ? null
        : {
            zonaId: String(correccao["entrega_zona_id"]),
            zonaNome: String(correccao["entrega_zona_nome"]),
            precoMinor: BigInt(String(correccao["entrega_minor"])),
          },
    levantamento:
      (correccao["levantamento_ponto_id"] ?? null) === null
        ? null
        : { id: String(correccao["levantamento_ponto_id"]), nome: String(correccao["levantamento_ponto_nome"]) },
    meioPagamento: meio,
    prazoReservaMin: prazoAGravar(minutos),
    linhas,
    // Quem a propôs foi a loja: não há o que lhe perguntar.
    confirmacaoDono: "nao_aplicavel",
    medusaOrderId: null,
  });
  if (m.reservarNaCriacao) {
    const reservada = await reserveStock(
      {
        repo: e.repo,
        ...(e.agora === undefined ? {} : { agora: e.agora }),
        aoBaixar: (sku, disponivel) => emitirStockBaixo(e.emitir, e.ctx.tenantId, sku, disponivel),
      },
      {
        orderId: nova.orderId,
        linhas: linhas.map((l, lineNo) => ({ lineNo, sku: l.sku, qty: l.qty })),
        ttlMs: TTL_OMISSAO_MS,
        provisoria: true,
        prazoProvisorioMs: prazoProvisorioMs(minutos),
      },
    );
    if (reservada.tipo === "erro") {
      await e.emitir.query(SQL_DESFAZER_CRIACAO);
      return reservada.erro === "OUT_OF_STOCK" ? "sem_stock" : "ja_nao_vale";
    }
  }
  if (entregaModo === "entrega") await e.repo.noTenant(SQL_PASSAR_A_MORADA, [antigaId, nova.orderId]);
  await e.repo.noTenant(SQL_PASSAR_AS_OBSERVACOES, [antigaId, nova.orderId]);
  await e.emitir.query(SQL_FECHAR_CRIACAO);
  return nova;
}

/** Uma versão nova como o cliente a lê, antes de responder. */
export interface CorreccaoAoCliente {
  readonly id: string;
  readonly linhas: readonly { readonly nome: string; readonly qty: number }[];
  readonly entregaModo: string;
  readonly zona: string | null;
  readonly ponto: string | null;
  /** A forma ou o sítio da entrega mudam, e não só os artigos. */
  readonly entregaMuda: boolean;
  readonly totalMinor: bigint;
  readonly currency: string;
}

/** A que espera por ele nesta encomenda. `null` se não há, ou se a encomenda já não está por pagar. */
export async function correccaoAoCliente(e: Pick<Encomendas, "repo">, orderId: string): Promise<CorreccaoAoCliente | null> {
  const [l] = await e.repo.noTenant(SQL_CORRECCAO_ABERTA, [orderId]);
  if (l === undefined) return null;
  const de = (coluna: string): string | null => ((l[coluna] ?? null) === null ? null : String(l[coluna]));
  return {
    id: String(l["id"]),
    linhas: linhasDoSnapshot(l["linhas"]).map(({ nome, qty }) => ({ nome, qty })),
    entregaModo: String(l["entrega_modo"]),
    zona: de("entrega_zona_nome"),
    ponto: de("levantamento_ponto_nome"),
    entregaMuda:
      de("entrega_modo") !== de("modo_de_agora") ||
      de("entrega_zona_nome") !== de("zona_de_agora") ||
      de("levantamento_ponto_nome") !== de("ponto_de_agora"),
    totalMinor: BigInt(String(l["total_minor"])),
    currency: String(l["currency"]),
  };
}

/** Em que estados se devolve uma parte. Em disputa, ou já em reembolso, quem decide é esse caminho. */
const SE_DEVOLVE: readonly string[] = ["paga", "em_entrega", "entrega_falhada", "entregue"];

/** Quanto ainda se pode devolver sem desfazer a encomenda. O todo é cancelar, e não corrigir. */
export async function maximoADevolver(e: Pick<Encomendas, "repo">, linha: Linha): Promise<bigint> {
  if (!SE_DEVOLVE.includes(String(linha["estado"]))) return 0n;
  const [ja] = await e.repo.noTenant(SQL_JA_A_DEVOLVER, [String(linha["id"])]);
  const maximo = BigInt(String(linha["total_minor"])) - BigInt(String(ja?.["a_devolver"] ?? 0)) - 1n;
  return maximo > 0n ? maximo : 0n;
}

/**
 * A plataforma pede, e quem devolve é a loja (ADR-004). `visto` é o máximo que a página mostrava: um
 * pedido repetido por a resposta se ter perdido já não o encontra, e não devolve duas vezes. `null`
 * quando a encomenda não existe nesta loja.
 */
export async function reembolsar(
  e: Encomendas,
  orderId: string,
  valorMinor: bigint,
  motivo: MotivoDaCorreccao,
  visto: bigint,
): Promise<RespostaDoReembolso | null> {
  const linha = await trancar(e, orderId);
  if (linha === null) return null;
  const estado = String(linha["estado"]);
  if (!SE_DEVOLVE.includes(estado)) {
    return {
      feito: false,
      motivo: ["reembolso_pendente", "reembolsada", "em_disputa"].includes(estado) ? "ja_em_reembolso" : "por_pagar",
    };
  }
  const currency = String(linha["currency"]);
  const maximoMinor = await maximoADevolver(e, linha);
  if (valorMinor > maximoMinor) return { feito: false, motivo: "valor_a_mais", maximoMinor, currency };
  if (maximoMinor !== visto) return { feito: false, motivo: "mudou" };
  const eventoId = await emitir(e.emitir, e.ctx.tenantId, {
    ...EMISSOES.reembolsoDaCorreccao,
    orderId,
    payload: payloadDeReembolsoPedido(orderId, "correccao_da_loja", valorMinor, currency),
  });
  const correccaoId = await gravar(e, orderId, {
    tipo: "reembolso_parcial",
    motivo,
    estado: "pedida",
    valor_minor: valorMinor.toString(),
    currency,
    pedido_evento_id: eventoId,
  });
  await auditar(e, "order.correct", orderId, ["reembolso", correccaoId, motivo, valorMinor.toString()]);
  return { feito: true, numeroPublico: String(linha["numero_publico"]), valorMinor, currency };
}
