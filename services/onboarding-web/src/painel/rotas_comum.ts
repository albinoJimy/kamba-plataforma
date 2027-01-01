/**
 * O que as rotas do painel têm em comum: a sessão, o corpo, os cabeçalhos e as opções (KAM-430).
 *
 * ## O tenant é o da sessão, e não há outro sítio de onde ele venha
 *
 * Nenhuma rota lê tenant do caminho, da consulta, do corpo ou de um cabeçalho.
 * O `:id` é um `sku` ou um `order_id`, e é **dentro do tenant da sessão** que se
 * procura: um `sku` de outro tenant não existe para este dono, e a resposta é
 * **404 e nunca 403** (critério 8) — um 403 dizia a quem tenta que acertou num
 * identificador alheio.
 *
 * ## Sem sessão é 401, e é o único 401
 *
 * «Sem sessão» não é «recurso alheio»: quem não se autenticou não aprende nada
 * com um 401, porque não chegou a perguntar por nenhum recurso de ninguém.
 */

import { randomBytes, randomUUID } from "node:crypto";

import { lerJsonAte } from "@kamba/core-ts";
import { DOMINIOS, hmacDe, prefixoDeIp } from "@kamba/core-ts/inscricao";
import type { Logger } from "@kamba/core-ts/logger";

import { enderecoDoPedido } from "../rotas.ts";
import type { LeitorDoCanal } from "./canal.ts";
import type { Comercio } from "./comercio.ts";
import type { DefinicoesDoPainel } from "./definicoes.ts";
import type { DevolucoesDoPainel } from "./devolucoes.ts";
import type { LeitorDoDia } from "./dia.ts";
import type { LeitorDosIndicadores } from "./indicadores.ts";
import type { FichaDoPainel } from "./ficha.ts";
import type { ConferenciaDaFotografia, FotografiaDoPainel } from "./fotografia.ts";
import type { GestaoDoPainel } from "./gestao.ts";
import { Idempotencia, type Deduplicacao } from "./idempotencia.ts";
import { MetricasDoPainel, type MotivoDeErro, type RotaDoPainel } from "./metricas.ts";
import { cabecalhos } from "./pagina.ts";
import type { PagamentoDoPainel } from "./pagamento.ts";
import type { PontosDoPainel } from "./pontos.ts";
import type { StockPorPontoDoPainel } from "./stock_por_ponto.ts";
import type { LojaComVariantes } from "./variantes.ts";
import type { LeitorDosAvisosAoDono } from "./avisos_ao_dono.ts";
import type { OpcoesDosAvisosPorSms } from "./avisos_sms.ts";
import type { OpcoesDoEmailDeEntrada } from "./email_de_entrada.ts";
import type { OpcoesDaSaida } from "./encerramento.ts";
import type { AprovacoesDoPainel } from "./aprovacao.ts";
import type { CancelamentosDoPainel } from "./cancelamento.ts";
import type { PreparacaoDoPainel } from "./preparacao.ts";
import type { EncerramentoDoPainel, OpcoesDaTroca, TesteDoPainel } from "./rotas_conta.ts";
import type { GateDeGoLive } from "@kamba/core-ts/activacao";
import type { OpcoesDaConversa, OpcoesDaFoto } from "./rotas_conversa.ts";
import type { OpcoesDaReentrada } from "./rotas_entrada.ts";
import {
  cabecalhoDaSessao,
  cookieDoPainel,
  cunharSessao,
  lerSessao,
  renovacao,
  type Revogacoes,
  type SessaoDoPainel,
} from "./sessao.ts";
import type { ComprovativosDoPainel } from "./comprovativos.ts";
import type { ContaBancariaDoPainel } from "./conta_bancaria.ts";
import type { SegundaPessoaDoPainel } from "./segunda_pessoa.ts";
import type { SocialDoPainel } from "./social.ts";
import type { LimitacaoDoPainel } from "./limitacao.ts";
import type { MensalidadeDoPainel } from "./mensalidade.ts";
import { PRECO_MAXIMO_KZ_POR_OMISSAO } from "./validacao.ts";
import type { VendaDoPainel } from "./venda.ts";
import type { ZonasDoPainel } from "./zonas.ts";

/**
 * As fases do caso em que o tenant já existe, e por isso o painel abre.
 *
 * Do `aguarda_es` em diante: o provisionamento já correu, e o dono que ainda não
 * ligou o número precisa do painel para ver o estado do canal e o passo de
 * reconexão (critério 7). As fases terminais (`rejeitado`, `abandonado`,
 * `cancelado`) e as anteriores ao provisionamento não abrem.
 */
export const FASES_COM_PAINEL = ["aguarda_es", "lista_espera", "aguarda_catalogo", "aguarda_teste", "activo"] as const;

/** O tecto do corpo de um `PATCH`, em octetos. */
export const CORPO_MAXIMO_DO_PAINEL = 4 * 1024;

/**
 * Quantos pedidos de código por rede (o prefixo do IP do `inscricao`) numa janela.
 * ***Proposta***: 10 por hora — mais do que um dono com rede partilhada precisa, e
 * pouco para quem sonda telefones.
 */
export const LIMITE_POR_REDE = 10;
export const JANELA_DO_LIMITE_MS = 3_600_000;

/** O que as rotas do painel precisam. */
export interface OpcoesDoPainel {
  readonly comercio: Comercio;
  /** KAM-425: as definições da loja. Ausente com a flag desligada, e as duas rotas dão 503. */
  readonly definicoes?: DefinicoesDoPainel | undefined;
  /** KAM-396: as zonas de entrega. Ausente com a flag desligada, e as duas rotas dão 404. */
  readonly zonas?: ZonasDoPainel | undefined;
  /** KAM-615: o cliente pode receber em casa. As zonas sozinhas não o deixam (KAM-395). */
  readonly entregaEmCasa?: boolean | undefined;
  /** KAM-397: os pontos de levantamento. Ausente com a flag desligada, e as duas rotas dão 404. */
  readonly pontos?: PontosDoPainel | undefined;
  /** KAM-391: o stock por ponto. Ausente com a flag desligada: as três rotas dão 404 e nada se mostra. */
  readonly stockPorPonto?: StockPorPontoDoPainel | undefined;
  /** KAM-389: as variantes de um produto. Ausente com a flag desligada, e a rota dá 404. */
  readonly variantes?: LojaComVariantes | undefined;
  /** KAM-404: as devoluções e o extracto. Ausente com a flag desligada, e as quatro rotas dão 404. */
  readonly devolucoes?: DevolucoesDoPainel | undefined;
  /** KAM-406: a preparação das encomendas. Ausente com a flag desligada, e as duas rotas dão 404. */
  readonly preparacao?: PreparacaoDoPainel | undefined;
  /** KAM-399: os pedidos de cancelamento. Ausente com a flag desligada: a rota dá 404 e nada se mostra. */
  readonly cancelamentos?: CancelamentosDoPainel | undefined;
  /** KAM-432: as encomendas por aceitar. Ausente com a flag desligada: a rota dá 404 e nada se mostra. */
  readonly aprovacoes?: AprovacoesDoPainel | undefined;
  /** KAM-410: o painel do dia. Ausente com a flag desligada, e a rota dá 404. */
  readonly dia?: LeitorDoDia | undefined;
  /** KAM-412: os indicadores de vendas. Ausente com a flag desligada, e a rota dá 404. */
  readonly indicadores?: LeitorDosIndicadores | undefined;
  /** KAM-411: a gestão das vendas. Ausente com a flag desligada: as quatro rotas dão 404 e nada se mostra. */
  readonly gestao?: GestaoDoPainel | undefined;
  /** KAM-410: confirmar um pagamento no painel. Ausente com a flag desligada, e as duas rotas dão 404. */
  readonly pagamento?: PagamentoDoPainel | undefined;
  /** KAM-388: a ficha do produto. Ausente com a flag desligada, e a rota dá 404. */
  readonly ficha?: FichaDoPainel | undefined;
  /** KAM-606: tirar a fotografia de um produto. Ausente, não há secção e a rota dá 404. */
  readonly fotografia?: FotografiaDoPainel | undefined;
  /** KAM-614: conferir uma fotografia nova. Ausente com a flag desligada: a rota dá 404 e a página não a pede. */
  readonly fotografiaNova?: ConferenciaDaFotografia | undefined;
  /** KAM-643: retirar um produto da venda e voltar a pô-lo. Ausente, não há secção e a rota dá 404. */
  readonly venda?: VendaDoPainel | undefined;
  /** KAM-434: os avisos ao dono por receber. Ausente com a flag desligada, e a página não os diz. */
  readonly avisosAoDono?: LeitorDosAvisosAoDono | undefined;
  /** KAM-433: quem dá a segunda confirmação. Ausente com a flag desligada, e as quatro rotas dão 404. */
  readonly segundaPessoa?: SegundaPessoaDoPainel | undefined;
  /** KAM-402: os comprovativos do cliente. Ausente com a flag desligada: a rota dá 404 e nada se mostra. */
  readonly comprovativos?: ComprovativosDoPainel | undefined;
  /** KAM-402: a conta para onde o cliente transfere. Ausente com a flag desligada, e as três rotas dão 404. */
  readonly contaBancaria?: ContaBancariaDoPainel | undefined;
  /** KAM-483: o número por onde o dono recebe SMS. Ausente com a flag desligada, e as quatro rotas dão 404. */
  readonly avisosPorSms?: OpcoesDosAvisosPorSms | undefined;
  /** KAM-580: o email para o código de entrada. Ausente com a flag desligada: as cinco rotas dão 404 e a entrada é só por SMS. */
  readonly emailDeEntrada?: OpcoesDoEmailDeEntrada | undefined;
  /** KAM-098: o que o dono vê e pede ao encerrar a loja. Ausente com a flag desligada: as rotas dão 404. */
  readonly saida?: OpcoesDaSaida | undefined;
  /** KAM-529: a limitação da loja, e o recurso do dono. Ausente sem base: nada se mostra, e o pedido dá 404. */
  readonly limitacao?: LimitacaoDoPainel | undefined;
  /** KAM-534: o que a loja paga à KAMBÁ. Ausente com a flag desligada, e a rota dá 404. */
  readonly mensalidade?: MensalidadeDoPainel | undefined;
  /** Há uma versão nova dos contratos por aceitar? (KAM-444) */
  readonly contratos?: { readonly versaoNova: (casoId: string) => Promise<boolean> } | undefined;
  readonly canal: LeitorDoCanal;
  readonly revogacoes: Revogacoes;
  /**
   * Os casos do KAM-086: o tenant e a fase na entrada, e o `telefoneHmac`, que é
   * o HMAC do número da loja para a troca de telefone (`canalDoDono`, KAM-216).
   * Sem ele, a troca guarda o painel.
   */
  readonly casos: {
    porId(
      id: string,
    ): Promise<{ readonly tenantId: string; readonly fase: string; readonly telefoneHmac?: string } | null>;
  };
  /** O caso da `sessao` do KAM-086 (`Registo.casoDaSessao`), que sabe das trocas de número. Sem ela não se entra por lá. */
  readonly casoDoRegisto?: ((cookie: string | undefined) => Promise<string | null>) | undefined;
  /** O anel da `segredo_onboarding_assinatura`: assina a sessão do painel e o bilhete da reentrada. */
  readonly anelDaAssinatura: readonly (Uint8Array | null)[];
  /** Sem ela, em memória (`Idempotencia`): só um processo. O `server.ts` dá a da base. */
  readonly idempotencia?: Deduplicacao | undefined;
  readonly metricas?: MetricasDoPainel | undefined;
  readonly reentrada?: OpcoesDaReentrada | undefined;
  readonly troca?: OpcoesDaTroca | undefined;
  readonly conversa?: OpcoesDaConversa | undefined;
  /** A foto do dono (KAM-243). Sem ela, o `POST /painel/foto` responde 503. */
  readonly foto?: OpcoesDaFoto | undefined;
  /** KAM-526: a página do Assistente e os botões dele. Sem ela, ou sem a `conversa`, as duas rotas dão 404. */
  readonly assistente?: boolean | undefined;
  /**
   * O início do teste ponta a ponta (KAM-202, critério 2): abre a tentativa pela
   * ligação da aplicação. **Opcional**: sem ele, o `POST /painel/teste` responde
   * 503 e o resto do painel serve igual.
   */
  readonly teste?: TesteDoPainel | undefined;
  /**
   * O gate de go-live, lido pela ligação da aplicação (KAM-442): a página do canal
   * diz ao dono o que falta para a loja abrir. **Só mostra**; quem decide é o lote.
   */
  readonly goLive?: GateDeGoLive | undefined;
  /**
   * A página Social (KAM-246): a lista e a ligação, pedidas ao AGR
   * (`socialPeloAgr`). **Opcional**: sem ela, as duas rotas respondem 503 e o
   * resto do painel serve igual.
   */
  readonly social?: SocialDoPainel | undefined;
  /**
   * O pedido de encerramento (KAM-332). **Opcional**: sem ele, as duas rotas
   * respondem 503. O código vai ao telefone do caso pela `reentrada`, que
   * também tem de estar.
   */
  readonly encerramento?: EncerramentoDoPainel | undefined;
  /** O preço máximo em Kz (critério 5). */
  readonly precoMaximoKz?: bigint | undefined;
  /**
   * A `COM_STOCK_DO_DONO` (KAM-390): o campo da quantidade e a importação por CSV.
   * Desligada por omissão. É a mesma do COM, e as duas ligam-se juntas.
   */
  readonly stockDoDono?: boolean | undefined;
  /**
   * A `COM_CODIGO_DE_BARRAS` (KAM-385): o campo do código de barras, e a coluna dele no CSV.
   * Desligada por omissão. É a mesma do COM, e as duas ligam-se juntas.
   */
  readonly codigoDeBarras?: boolean | undefined;
  readonly relogio?: (() => Date) | undefined;
  readonly log?: Logger | undefined;
}

export type Corpo = Record<string, unknown>;

export function nonce(): string {
  return randomBytes(12).toString("hex");
}

export function json(corpo: unknown, estado: number, extra: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(corpo), {
    status: estado,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", ...extra },
  });
}

export function html(corpo: string, estado: number, n: string, extra: Record<string, string> = {}): Response {
  return new Response(corpo, {
    status: estado,
    headers: { "content-type": "text/html; charset=utf-8", ...cabecalhos(n), ...extra },
  });
}

/** O JSON de um valor com as chaves ordenadas, a qualquer profundidade. */
export function canonico(valor: unknown): string {
  if (Array.isArray(valor)) return `[${valor.map(canonico).join(",")}]`;
  if (valor !== null && typeof valor === "object") {
    const pares = Object.keys(valor as Record<string, unknown>)
      .sort()
      .map((k) => `${JSON.stringify(k)}:${canonico((valor as Record<string, unknown>)[k])}`);
    return `{${pares.join(",")}}`;
  }
  return JSON.stringify(valor);
}

/**
 * O HMAC da rede de quem pede (o prefixo do IP, pela regra do `../rotas.ts`), para
 * a chave dos limites da reentrada. Função do módulo e não `const x = (` dentro
 * das rotas: a enumeração do *gate* 6 nomeia cada rota pela última função antes
 * dela, e uma declarada a meio mudava o nome das seguintes.
 */
export function redeDoPedido(
  c: { req: { header(n: string): string | undefined }; env?: unknown },
  r: Pick<OpcoesDaReentrada, "proxiesDeConfianca">,
  pepper: Uint8Array,
): string {
  const env = c.env as { incoming?: { socket?: { remoteAddress?: string } } } | undefined;
  const prefixo = prefixoDeIp(enderecoDoPedido(c.req.header("x-forwarded-for"), env?.incoming?.socket?.remoteAddress, r.proxiesDeConfianca ?? 0));
  return prefixo === null ? "sem-rede" : hmacDe(pepper, DOMINIOS.rede, prefixo).toString("hex");
}

/** O corpo JSON de um `POST` da reentrada, ou `null`. O tecto é o do `PATCH`, salvo outro. */
export async function corpoDaReentrada(
  c: { req: { header(n: string): string | undefined; raw: Request } },
  maximo: number = CORPO_MAXIMO_DO_PAINEL,
): Promise<Corpo | null> {
  if (!(c.req.header("content-type") ?? "").toLowerCase().startsWith("application/json")) return null;
  const lido = await lerJsonAte(c.req.raw, maximo);
  return typeof lido === "object" && lido !== null && !Array.isArray(lido) ? (lido as Corpo) : null;
}

/** Quem pede ao COM: o dono do caso da sessão. */
export const actor = (s: SessaoDoPainel) => ({ id: s.dono, traceId: randomUUID() });

/** O que cada ficheiro de rotas recebe: as opções já resolvidas, a sessão e as contagens. */
export type ContextoDoPainel = ReturnType<typeof contextoDoPainel>;

export function contextoDoPainel(opcoes: OpcoesDoPainel) {
  const relogio = opcoes.relogio ?? ((): Date => new Date());
  const idempotencia = opcoes.idempotencia ?? new Idempotencia(() => relogio().getTime());
  const metricas = opcoes.metricas ?? new MetricasDoPainel();
  const maximoKz = opcoes.precoMaximoKz ?? PRECO_MAXIMO_KZ_POR_OMISSAO;
  const stockDoDono = opcoes.stockDoDono === true;
  const codigoDeBarras = opcoes.codigoDeBarras === true;
  const { comercio, log } = opcoes;

  const falhou = (rota: RotaDoPainel, motivo: MotivoDeErro): void => {
    metricas.erro(rota, motivo);
    log?.info({ outcome: "painel_recusado", error_code: motivo });
  };

  /**
   * A sessão do painel, verificada **e** confrontada com as revogadas, ou `null`.
   *
   * Devolve também o `Set-Cookie` da renovação, quando é altura dela. A
   * renovação só se calcula aqui, depois das duas verificações — ver o
   * `./sessao.ts`.
   */
  async function sessaoDe(
    cabecalho: string | undefined,
  ): Promise<{
    s: SessaoDoPainel;
    renovar: Record<string, string>;
    fase: string;
    telefoneHmac: string | null;
  } | null> {
    const agora = relogio();
    const s = lerSessao(cookieDoPainel(cabecalho), opcoes.anelDaAssinatura, agora);
    if (s === null || (await opcoes.revogacoes.revogada(s))) return null;
    // **O caso lê-se outra vez a cada pedido.** Uma sessão de 30 dias sobre um
    // caso que entretanto foi `cancelado` ou `rejeitado` continuava a abrir o
    // catálogo até ao tecto; com esta leitura, mudar a fase do caso fecha o
    // painel no pedido seguinte. E o tenant tem de ser o do caso, e não só o
    // da assinatura. Achado da revisão adversarial.
    const caso = await opcoes.casos.porId(s.dono);
    if (caso === null || caso.tenantId.toLowerCase() !== s.tenantId) return null;
    if (!(FASES_COM_PAINEL as readonly string[]).includes(caso.fase)) return null;
    const nova = renovacao(s, agora);
    const chave = opcoes.anelDaAssinatura[0];
    const telefoneHmac = caso.telefoneHmac ?? null;
    if (nova === null || !(chave instanceof Uint8Array)) return { s, renovar: {}, fase: caso.fase, telefoneHmac };
    return {
      s,
      renovar: { "set-cookie": cabecalhoDaSessao(cunharSessao(nova, chave)) },
      fase: caso.fase,
      telefoneHmac,
    };
  }

  return { opcoes, comercio, log, relogio, idempotencia, metricas, maximoKz, stockDoDono, codigoDeBarras, falhou, sessaoDe };
}
