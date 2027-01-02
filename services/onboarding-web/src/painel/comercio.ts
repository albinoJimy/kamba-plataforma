/**
 * O que o painel pede ao COM, e as duas maneiras de lho pedir (KAM-099).
 *
 *     ComercioPorHttp     a API interna do COM (`/internal/*`), em produção
 *     ComercioEmMemoria   o duplo de `dev`, de `staging` e das baterias
 *
 * ## O tenant é um argumento, e quem o passa é a sessão
 *
 * Cada método recebe o `tenantId` como **primeiro** argumento, e quem o
 * chama (as rotas do painel) passa-lhe o da sessão. O adaptador HTTP
 * põe-no no `x-kamba-tenant`, que é o cabeçalho que o COM lê para montar o `ctx`
 * — e não lê de mais lado nenhum: não há campo do corpo nem parâmetro do caminho
 * por onde um pedido do navegador chegue a esse cabeçalho. É essa a ligação que
 * a bateria muta.
 *
 * ## Toda a escrita passa pelo COM, e o COM tem o CAS
 *
 * O painel **não** fala SQL e não tem cliente de base de dados (o
 * `package.json` deste serviço não tem `pg`). A escrita é o `update-offer` do
 * COM, que corre o `alterarOferta` do módulo `produtos`: CAS sobre o
 * `atualizado_at`, `audit_log` e `catalog.price_changed`/`stock.adjusted` na
 * mesma transacção.
 *
 * ## As duas leituras do KAM-190
 *
 * O `get-offer` dá ao `PATCH` o preço anterior de **uma** oferta (o critério dos
 * 50%), em vez de o procurar na lista de 200; e o `channel-view` dá ao painel o
 * estado do canal — ver o `./canal.ts`. O `list-orders` passa a levar o
 * intervalo de criação, que o COM aplica na consulta e prende ao cursor.
 *
 * ## O contacto de uma encomenda (KAM-206)
 *
 * O `order-contact` dá o telefone do cliente **mascarado** (os últimos três
 * dígitos) de uma encomenda do tenant, quando o dono o pede com o botão. O
 * telefone decifra-se no COM e não sai de lá em claro; o COM escreve a linha de
 * `audit_log` antes de responder. Fora dos estados da regra, ou numa encomenda
 * de outro tenant, a resposta é a mesma `NOT_FOUND`.
 */

import type { DefinicaoDaLoja } from "@kamba/core-ts/definicoes";

import type { VistaDoCanal } from "./canal.ts";
import type { AlteracaoDeDefinicao, DefinicoesDoPainel } from "./definicoes.ts";
import type { GravacaoDePonto, MarcacaoDeDias, Ponto, PontosDoPainel } from "./pontos.ts";
import type {
  DesfechoDaReparticao,
  GravacaoDePontoDeStock,
  PontoDeStock,
  Reparticao,
  StockDaLoja,
  StockPorPontoDoPainel,
} from "./stock_por_ponto.ts";
import type {
  Associacao,
  Caso,
  DevolucoesDoPainel,
  Entrada,
  Extracto,
  Feito,
  ListaDeCasos,
  ListaDeEntradas,
  NaoRecebida,
  Resolucao,
  ResultadoDoExtracto,
} from "./devolucoes.ts";
import type { EncomendaDoDia, LeitorDoDia, PainelDoDia } from "./dia.ts";
import type {
  CorreccaoDaEncomenda,
  CorreccoesDaEncomenda,
  FeitoDaGestao,
  PedidoDeDevolucao,
  FichaDoCliente,
  GestaoDoPainel,
  Lista,
  PedidoDeCorreccao,
  ReservaActiva,
  VendasPorFazer,
} from "./gestao.ts";
import type { Indicadores, LeitorDosIndicadores } from "./indicadores.ts";
import type { DesfechoDaFicha, Ficha, FichaDoPainel, GravacaoDaFicha } from "./ficha.ts";
import type { CombinacaoDoPainel, DesfechoDasVariantes, GravacaoDasVariantes, LojaComVariantes, VariantesDoPainel } from "./variantes.ts";
import type { EncomendaPorAceitar, RespostaDaLoja } from "./aprovacao.ts";
import type { DecisaoFeita } from "./cancelamento.ts";
import type { Accao, EncomendaAPreparar, Feito as PassoFeito, ListaDePreparacoes, PreparacaoDoPainel } from "./preparacao.ts";
import { pedidoDaEntrega } from "./saida.ts";
import type { GravacaoDeZona, Zona, ZonasDoPainel } from "./zonas.ts";

/** Os três modos de preço (dicionário §3.3, `preco_tipo`). */
export const PRECO_TIPOS = ["fixo", "a_partir_de", "sob_consulta"] as const;
export type PrecoTipo = (typeof PRECO_TIPOS)[number];

/**
 * Os estados de uma encomenda, pela ordem do dicionário §3.3.
 *
 * **Uma cópia da lista da porta do COM**, e é a única: o `onboarding-web` não
 * importa código de outro serviço (`lint_arch`). O ensaio deste serviço
 * confronta-a com o texto do `services/com/src/port/contrato.ts`.
 */
export const ESTADOS_DA_ENCOMENDA = [
  "criada",
  "aguarda_pagamento",
  "pendente_confirmacao",
  "paga",
  "expirada",
  "em_entrega",
  "entrega_falhada",
  "entregue",
  "em_disputa",
  "reembolso_pendente",
  "reembolsada",
  "cancelada",
] as const;
export type EstadoDaEncomenda = (typeof ESTADOS_DA_ENCOMENDA)[number];

/**
 * Os estados em que o painel oferece o botão do contacto (KAM-206, decisão do
 * fundador de 2026-11-20). **Uma cópia da regra do COM**
 * (`services/com/src/orders/contacto.ts`), pela razão da lista de cima, e o
 * ensaio confronta-a com o texto de lá. Quem decide é o COM: um botão a mais dá
 * 404, e um a menos esconde um contacto que o dono podia ver.
 */
export const ESTADOS_COM_CONTACTO: readonly EstadoDaEncomenda[] = [
  "pendente_confirmacao",
  "paga",
  "em_entrega",
  "entrega_falhada",
];

/** O que o cliente disse de si (KAM-394). Os números vêm mascarados, como o do WhatsApp. */
export interface DadosDoCliente {
  readonly nome: string | null;
  readonly outroNumeroMascarado: string | null;
  readonly segundoContactoMascarado: string | null;
  readonly nif: string | null;
  readonly email: string | null;
  readonly observacoes: string | null;
  /** O número que o dono pediu por inteiro, e só esse. Fica no `audit_log`, no COM. */
  readonly numeroInteiro?: { readonly campo: NumeroDeixado; readonly numero: string };
}

/** Os números que o cliente deixa, e que o dono pode pedir por inteiro (decisão de 2026-12-24). */
export type NumeroDeixado = "numero" | "segundo_contacto";
export function eNumeroDeixado(valor: unknown): valor is NumeroDeixado {
  return valor === "numero" || valor === "segundo_contacto";
}

/** O contacto de uma encomenda, como o COM o devolve: do telefone, **só** a máscara. */
export interface ContactoDaEncomenda {
  readonly orderId: string;
  /** `••• ••• 789`, ou `null` se a encomenda não tem telefone a mostrar. */
  readonly telefoneMascarado: string | null;
  /** Ausente com a `KAMBA_IDENTIFICACAO_DO_CLIENTE` desligada no COM; `null` se não disse nada. */
  readonly dados?: DadosDoCliente | null;
}

/** Os dados do cliente do corpo do COM, ou `undefined` se vier inteiro um número que não se pediu. */
function dadosDoCliente(bruto: unknown, ver: NumeroDeixado | null): DadosDoCliente | null | undefined {
  if (bruto === null) return null;
  if (typeof bruto !== "object") return undefined;
  const b = bruto as Record<string, unknown>;
  const texto = (chave: keyof DadosDoCliente): string | null => (typeof b[chave] === "string" ? b[chave] : null);
  const dados: DadosDoCliente = {
    nome: texto("nome"),
    outroNumeroMascarado: texto("outroNumeroMascarado"),
    segundoContactoMascarado: texto("segundoContactoMascarado"),
    nif: texto("nif"),
    email: texto("email"),
    observacoes: texto("observacoes"),
  };
  const mascarados = [dados.outroNumeroMascarado, dados.segundoContactoMascarado];
  if (!mascarados.every((m) => m === null || FORMA_DA_MASCARA.test(m))) return undefined;
  const inteiro = b["numeroInteiro"] as { campo?: unknown; numero?: unknown } | undefined;
  if (inteiro === undefined) return dados;
  if (ver === null || inteiro?.campo !== ver || typeof inteiro.numero !== "string" || !/^\d{9,15}$/.test(inteiro.numero)) {
    return undefined;
  }
  return { ...dados, numeroInteiro: { campo: ver, numero: inteiro.numero } };
}

const NOMES_POR_APROVAR = ["por_ler", "por_rever", "bloqueada"] as const;
export type NomePorAprovar = (typeof NOMES_POR_APROVAR)[number];
const FALTAS_PARA_VENDER = ["categoria_restrita", "retirado", "sem_categoria", "por_publicar"] as const;
export type FaltaParaVender = (typeof FALTAS_PARA_VENDER)[number];

/** Uma oferta, como a lista do painel a mostra. */
export interface Oferta {
  readonly sku: string;
  readonly nome: string;
  readonly precoTipo: PrecoTipo;
  readonly precoMinor: bigint | null;
  readonly currency: string;
  readonly stockModo: string;
  readonly stockQuantidade: number | null;
  readonly stockReservada: number;
  /** O código de barras (KAM-385). */
  readonly codigoBarras?: string | null;
  readonly estado: string;
  readonly versao: string;
  /** Só na lista: os detalhes deixaram de sair ao cliente (KAM-479). */
  readonly fichaPorCorrigir?: boolean;
  /** Vende-se em combinações, que têm o stock (KAM-389). */
  readonly comVariantes?: boolean;
  /** Os clientes vêem uma fotografia dele (KAM-606). */
  readonly comFotografia?: boolean;
  /** Fora da venda por causa do nome: por ler, por rever por uma pessoa, ou recusado (KAM-500). */
  readonly nomePorAprovar?: NomePorAprovar;
  /** O que falta, além do nome, para estar à venda e contar para activar a loja (KAM-549). */
  readonly faltaParaVender?: FaltaParaVender;
  /** Só na lista: custa mais do que a loja pode receber por encomenda, em todas as opções ou em parte delas (KAM-683). */
  readonly acimaDoLimite?: "todo" | "parte";
}

/** Até quanto vai uma encomenda nesta loja, o que o decide, e quantos produtos o passam (KAM-683). */
export interface LimiteDaLoja {
  readonly maximoMinor: bigint;
  /** `confianca`, `plano`, `confianca_e_plano` ou `segunda_pessoa`. Um que esta versão não conheça fica sem conselho. */
  readonly porque: string;
  readonly produtos: number;
  /** Os que só passam em parte das opções. */
  readonly emParte: number;
}

/** A lista dos produtos. `limite` só vem quando há algum acima dele. */
export interface ListaDeOfertas {
  readonly itens: readonly Oferta[];
  readonly truncada: boolean;
  readonly limite?: LimiteDaLoja;
}

/** Uma linha da encomenda, com o preço que o cliente aceitou. */
export interface LinhaDaEncomenda {
  /** Só a correcção a pede (KAM-411). */
  readonly sku?: string;
  readonly nome: string;
  readonly qty: number;
  readonly precoMinor: bigint | null;
  /** O preço é o da linha inteira: o dono cotou-a (KAM-123). */
  readonly cotada: boolean;
}

/** Uma encomenda, **sem telefone**: o contacto vai por `contactId`. */
export interface Encomenda {
  readonly orderId: string;
  readonly numeroPublico: string;
  readonly estado: EstadoDaEncomenda;
  readonly totalMinor: bigint;
  readonly currency: string;
  readonly criadoAt: string;
  readonly contactId: string;
  /** As linhas (KAM-410). A lista não as mostra. */
  readonly linhas?: readonly LinhaDaEncomenda[];
  /** O ponto onde o cliente levanta (KAM-397). Ausente sem ponto. */
  readonly levantamentoPonto?: string;
  /** A zona e a taxa da entrega, já dentro do `totalMinor` (KAM-395). Ausente sem entrega. */
  readonly entrega?: { readonly zona: string; readonly taxaMinor: bigint };
  /** Em dinheiro na entrega e já em preparação: o contacto e a morada vêem-se por pagar (KAM-401). */
  readonly contactoAntesDePaga?: true;
  /** Há um aviso desta encomenda que o cliente ainda não recebeu (KAM-475). */
  readonly clientePorAvisar?: true;
  /** O pedido do cliente para a cancelar, à espera da loja (KAM-399). */
  readonly cancelamentoPedido?: string;
  /** Até quando a loja responde se a aceita (KAM-432). Ausente quando não espera por ela. */
  readonly aprovacaoAte?: string;
  /** O que a loja já devolveu dela, dos artigos que faltaram (KAM-406). Ausente a zero. */
  readonly devolvidoMinor?: bigint;
  /** O que a loja já confirmou de um pagamento por fechar (KAM-510). Ausente a zero, e na lista. */
  readonly recebidoMinor?: bigint;
}

/** Se o painel oferece o contacto e a morada. Como a lista, é cópia da regra do COM, e quem decide é ele. */
export const comContacto = (e: Pick<Encomenda, "estado" | "contactoAntesDePaga">): boolean =>
  ESTADOS_COM_CONTACTO.includes(e.estado) || e.contactoAntesDePaga === true;

/** A morada de uma encomenda, em claro (KAM-395). **Só** pelo botão, com a leitura auditada no COM. */
export interface MoradaDaEncomenda {
  readonly bairro: string | null;
  readonly referencia: string | null;
  readonly pin: { readonly latitude: number; readonly longitude: number } | null;
}

/** O pedido de gravação, já validado pelo painel. */
export interface Alteracao {
  readonly sku: string;
  /** `null` quando o dono só gravou o stock: o COM não mexe no preço nem na validade. */
  readonly preco: { readonly tipo: PrecoTipo; readonly minor: bigint | null } | null;
  readonly stock?: number | undefined;
  /** O código de barras (KAM-385): `null` tira-o, e ausente não lhe mexe. */
  readonly codigoBarras?: string | null | undefined;
  readonly versao: string;
}

/** Uma linha do ficheiro que não entrou (KAM-390). */
export interface LinhaPorImportar {
  readonly numero: number;
  readonly sku: string | null;
  readonly motivo: string;
  readonly minimo?: number | undefined;
}

/** Uma importação por CSV, como o COM a conta (KAM-390). */
export interface Importacao {
  readonly estado: "em_curso" | "concluida";
  readonly linhas: number;
  readonly tratadas: number;
  readonly criadas: number;
  readonly actualizadas: number;
  readonly iguais: number;
  readonly porPublicar: number;
  readonly recusadas: readonly LinhaPorImportar[];
}

export interface PedidoDeImportacao {
  readonly conteudo: Uint8Array;
  readonly precoMaximoMinor: bigint;
  readonly publicar: boolean;
  readonly confirmarVariacao: boolean;
  readonly repetir: boolean;
}

/** O que o COM fez ao ficheiro. */
export type RespostaDaImportacao =
  | { readonly resultado: "aceite" | "repetida" | "em_curso" }
  | { readonly resultado: "recusada"; readonly motivo: string; readonly coluna: string | null };

/** O resultado de uma chamada: os três casos do `Resultado` da porta. */
export type Resposta<T> =
  | { readonly tipo: "ok"; readonly valor: T }
  | { readonly tipo: "conflito"; readonly valor: T }
  | { readonly tipo: "erro"; readonly erro: string };

/** Quem pede: o dono, com o `onboarding_id` do caso como identificador. */
export interface Actor {
  readonly id: string;
  readonly traceId: string;
}

/**
 * O filtro da lista de encomendas. O intervalo é de **instantes** UTC —
 * `criadoDesde` inclusive, `criadoAte` exclusive —, e o COM aplica-o na consulta.
 */
export interface FiltroDeEncomendas {
  readonly estado: EstadoDaEncomenda;
  readonly cursor?: string | undefined;
  readonly criadoDesde?: string | undefined;
  readonly criadoAte?: string | undefined;
}

export interface Comercio {
  listarOfertas(tenantId: string, a: Actor): Promise<Resposta<ListaDeOfertas>>;
  /** Uma oferta só (KAM-190). `NOT_FOUND` para a de outro tenant e para a arquivada. */
  obterOferta(tenantId: string, a: Actor, sku: string): Promise<Resposta<Oferta>>;
  alterarOferta(tenantId: string, a: Actor, alteracao: Alteracao): Promise<Resposta<Oferta>>;
  listarEncomendas(
    tenantId: string,
    a: Actor,
    filtro: FiltroDeEncomendas,
  ): Promise<Resposta<{ itens: readonly Encomenda[]; proximo: string | null }>>;
  obterEncomenda(tenantId: string, a: Actor, orderId: string): Promise<Resposta<Encomenda>>;
  /** O contacto mascarado de uma encomenda (KAM-206). Auditado no COM. */
  contactoDaEncomenda(tenantId: string, a: Actor, orderId: string, ver?: NumeroDeixado | null): Promise<Resposta<ContactoDaEncomenda>>;
  /** A morada de uma encomenda para entregar (KAM-395). Auditada no COM. */
  moradaDaEncomenda(tenantId: string, a: Actor, orderId: string): Promise<Resposta<MoradaDaEncomenda>>;
  /** Entrega um CSV ao COM, que o aplica em fundo (KAM-390). */
  importarCatalogo(tenantId: string, a: Actor, p: PedidoDeImportacao): Promise<Resposta<RespostaDaImportacao>>;
  /** A última importação, ou `null` (KAM-390). */
  obterImportacao(tenantId: string, a: Actor): Promise<Resposta<Importacao | null>>;
}

// ------------------------------------------------------------ o adaptador HTTP

/** Os dois cabeçalhos da API interna do COM (dicionário §3.24 e §3.39). */
export const CABECALHO_INTERNO = "x-kamba-interno";
export const CABECALHO_TENANT = "x-kamba-tenant";

/** Quantas encomendas uma página do painel pede ao COM: o máximo do `listOrders`. */
export const LIMITE_DA_PAGINA_DE_ENCOMENDAS = 100;

/** O tecto de uma chamada ao COM, em milissegundos. ***Proposta***: 5 s. */
export const TECTO_DO_COM_MS = 5_000;
/** O da gravação da ficha (KAM-388) e o de voltar a pôr à venda (KAM-643): o COM manda o texto ao classificador, com 6 s para isso. */
export const TECTO_DA_FICHA_MS = 8_000;
/** O das variantes (KAM-389): os mesmos 6 s, e até cem combinações para escrever. ***Proposta***. */
export const TECTO_DAS_VARIANTES_MS = 12_000;

type Buscar = (url: string, init: RequestInit) => Promise<Response>;

function minor(valor: unknown): bigint | null {
  if (valor === null || valor === undefined) return null;
  if (typeof valor === "string" && /^-?[0-9]+$/.test(valor)) return BigInt(valor);
  if (typeof valor === "number" && Number.isSafeInteger(valor)) return BigInt(valor);
  throw new Error("valor monetario ilegivel vindo do COM");
}

function oferta(bruto: Record<string, unknown>): Oferta {
  const porAprovar = NOMES_POR_APROVAR.find((m) => m === bruto["nomePorAprovar"]);
  const falta = FALTAS_PARA_VENDER.find((m) => m === bruto["faltaParaVender"]);
  return {
    sku: String(bruto["sku"]),
    nome: String(bruto["nome"]),
    precoTipo: bruto["precoTipo"] as PrecoTipo,
    precoMinor: minor(bruto["precoMinor"]),
    currency: String(bruto["currency"]),
    stockModo: String(bruto["stockModo"]),
    stockQuantidade: bruto["stockQuantidade"] === null ? null : Number(bruto["stockQuantidade"]),
    stockReservada: Number(bruto["stockReservada"] ?? 0),
    codigoBarras: typeof bruto["codigoBarras"] === "string" ? bruto["codigoBarras"] : null,
    estado: String(bruto["estado"]),
    versao: String(bruto["versao"]),
    ...(bruto["fichaPorCorrigir"] === true ? { fichaPorCorrigir: true } : {}),
    ...(bruto["comVariantes"] === true ? { comVariantes: true } : {}),
    ...(bruto["comFotografia"] === true ? { comFotografia: true } : {}),
    ...(porAprovar === undefined ? {} : { nomePorAprovar: porAprovar }),
    ...(falta === undefined ? {} : { faltaParaVender: falta }),
    ...(bruto["acimaDoLimite"] === "todo" || bruto["acimaDoLimite"] === "parte" ? { acimaDoLimite: bruto["acimaDoLimite"] } : {}),
  };
}

/** O valor máximo e as contagens. Um COM anterior não os manda, e a lista fica como era. */
function limiteDaLoja(bruto: unknown): { limite?: LimiteDaLoja } {
  const l = bruto as Record<string, unknown> | null | undefined;
  const maximoMinor = l == null ? null : minor(l["maximoMinor"]);
  if (l == null || maximoMinor === null) return {};
  return { limite: { maximoMinor, porque: String(l["porque"]), produtos: Number(l["produtos"]), emParte: Number(l["emParte"]) } };
}

function linha(bruto: Record<string, unknown>): LinhaDaEncomenda {
  return {
    ...(typeof bruto["sku"] === "string" ? { sku: bruto["sku"] } : {}),
    nome: String(bruto["nome"]),
    qty: Number(bruto["qty"]),
    precoMinor: minor(bruto["precoMinor"]),
    cotada: bruto["origemPreco"] === "cotacao_dono",
  };
}

function encomenda(bruto: Record<string, unknown>): Encomenda {
  const entrega = bruto["entrega"] as Record<string, unknown> | null | undefined;
  return {
    orderId: String(bruto["orderId"]),
    numeroPublico: String(bruto["numeroPublico"]),
    estado: bruto["estado"] as EstadoDaEncomenda,
    totalMinor: minor(bruto["totalMinor"]) ?? 0n,
    currency: String(bruto["currency"]),
    criadoAt: String(bruto["criadoAt"]),
    contactId: String(bruto["contactId"]),
    ...(Array.isArray(bruto["linhas"]) ? { linhas: (bruto["linhas"] as Record<string, unknown>[]).map(linha) } : {}),
    ...(bruto["contactoAntesDePaga"] === true ? { contactoAntesDePaga: true as const } : {}),
    ...(typeof bruto["levantamentoPonto"] === "string" ? { levantamentoPonto: bruto["levantamentoPonto"] } : {}),
    ...(typeof entrega === "object" && entrega !== null
      ? { entrega: { zona: String(entrega["zona"]), taxaMinor: minor(entrega["taxaMinor"]) ?? 0n } }
      : {}),
    ...(bruto["clientePorAvisar"] === true ? { clientePorAvisar: true as const } : {}),
    ...(typeof bruto["cancelamentoPedido"] === "string" ? { cancelamentoPedido: bruto["cancelamentoPedido"] } : {}),
    ...(typeof bruto["aprovacaoAte"] === "string" ? { aprovacaoAte: bruto["aprovacaoAte"] } : {}),
    ...((minor(bruto["devolvidoMinor"]) ?? 0n) > 0n ? { devolvidoMinor: minor(bruto["devolvidoMinor"]) ?? 0n } : {}),
    ...((minor(bruto["recebidoMinor"]) ?? 0n) > 0n ? { recebidoMinor: minor(bruto["recebidoMinor"]) ?? 0n } : {}),
  };
}

function ponto(bruto: Record<string, unknown>): Ponto {
  return {
    id: String(bruto["id"]),
    nome: String(bruto["nome"]),
    endereco: String(bruto["endereco"]),
    contactoPublico: (bruto["contactoPublico"] ?? null) === null ? null : String(bruto["contactoPublico"]),
    horario: (bruto["horario"] as unknown[]).map(String),
    diasMarcados: ((bruto["diasMarcados"] ?? []) as unknown[]).map(String),
    preparacaoMin: Number(bruto["preparacaoMin"]),
    activo: bruto["activo"] === true,
    versao: Number(bruto["versao"]),
  };
}

function zona(bruto: Record<string, unknown>): Zona {
  return {
    id: String(bruto["id"]),
    nome: String(bruto["nome"]),
    provincia: String(bruto["provincia"]),
    municipio: String(bruto["municipio"]),
    bairros: (bruto["bairros"] as unknown[]).map(String),
    precoMinor: minor(bruto["precoMinor"]) ?? 0n,
    currency: String(bruto["currency"]),
    activa: bruto["activa"] === true,
    versao: Number(bruto["versao"]),
  };
}

/** O que o COM manda sobre uma devolução ou uma entrada, com o dinheiro lido como inteiro. */
function comValor<T extends { readonly valorMinor: bigint }>(bruto: Record<string, unknown>): T {
  return { ...bruto, valorMinor: minor(bruto["valorMinor"]) ?? 0n } as unknown as T;
}

function porEntregar(bruto: unknown): VistaDoCanal["porEntregar"] {
  if (typeof bruto !== "object" || bruto === null) return null;
  const v = bruto as Record<string, unknown>;
  return {
    limiteMinor: minor(v["limiteMinor"]) ?? 0n,
    presoMinor: minor(v["presoMinor"]) ?? 0n,
    porPagarMinor: minor(v["porPagarMinor"]) ?? 0n,
    parada: v["parada"] === true,
    tectoAoReceberMinor: minor(v["tectoAoReceberMinor"]),
    naoRecebidas: Array.isArray(v["naoRecebidas"]) ? (v["naoRecebidas"] as unknown[]).map(String) : [],
  };
}

function encomendaAPreparar(bruto: Record<string, unknown>): EncomendaAPreparar {
  const falta = bruto["falta"] as Record<string, unknown> | null;
  return {
    ...bruto,
    falta: falta === null ? null : comValor(falta),
    porDevolverMinor: minor(bruto["porDevolverMinor"]) ?? 0n,
    devolvidoMinor: minor(bruto["devolvidoMinor"]) ?? 0n,
  } as unknown as EncomendaAPreparar;
}

/** A rota e o corpo de cada acção da página, com os nomes da API interna. */
function pedidoDaPreparacao(x: Exclude<Accao, { tipo: "reembolso" }>): readonly [string, Record<string, unknown>] {
  switch (x.tipo) {
    case "passo":
      return ["/internal/transition", { order_id: x.orderId, preparacao: x.para, expected_version: x.version }];
    case "entrega":
      return ["/internal/transition", pedidoDaEntrega(x)];
    case "falta":
      return ["/internal/report-missing-item", { order_id: x.orderId, linhas: x.linhas }];
    case "resolvida":
      return ["/internal/resolve-missing-item", { falta_id: x.faltaId }];
    case "devolvida":
      return ["/internal/resolve-missing-item", { order_id: x.orderId, valor_minor: x.valorMinor.toString() }];
  }
}

/** Os erros do COM que o painel distingue. O resto é «indisponível». */
const ERROS_CONHECIDOS = new Set(["NOT_FOUND", "VALIDATION_ERROR", "TENANT_MISMATCH", "LIMIT_EXCEEDED"]);

/**
 * A API interna do COM, por HTTP.
 *
 * Um `TENANT_MISMATCH` do COM vira `NOT_FOUND` aqui: para o dono, um recurso de
 * outro tenant **não existe** (critério 8, «404, não 403»), e distinguir os dois
 * era dizer-lhe que acertou num identificador alheio.
 */
export class ComercioPorHttp
  implements Comercio, DefinicoesDoPainel, ZonasDoPainel, PontosDoPainel, StockPorPontoDoPainel, DevolucoesDoPainel, PreparacaoDoPainel, FichaDoPainel, LojaComVariantes, LeitorDoDia, LeitorDosIndicadores, GestaoDoPainel
{
  readonly #base: string;
  readonly #credencial: string;
  readonly #buscar: Buscar;

  constructor(base: string, credencial: string, buscar: Buscar = (u, i) => fetch(u, i)) {
    this.#base = base.replace(/\/+$/, "");
    this.#credencial = credencial;
    this.#buscar = buscar;
  }

  async #chamar(
    rota: string, tenantId: string, a: Actor, corpo: Record<string, unknown>, tectoMs = TECTO_DO_COM_MS,
  ): Promise<Resposta<unknown>> {
    let r: Response;
    try {
      r = await this.#buscar(`${this.#base}${rota}`, {
        method: "POST",
        headers: {
          "content-type": "application/json",
          [CABECALHO_INTERNO]: this.#credencial,
          [CABECALHO_TENANT]: tenantId,
        },
        body: JSON.stringify({ ...corpo, actor: { kind: "dono", id: a.id }, trace_id: a.traceId }),
        signal: AbortSignal.timeout(tectoMs),
      });
    } catch {
      return { tipo: "erro", erro: "UPSTREAM_DOWN" };
    }
    let lido: unknown;
    try {
      lido = await r.json();
    } catch {
      return { tipo: "erro", erro: "UPSTREAM_DOWN" };
    }
    const c = (lido ?? {}) as Record<string, unknown>;
    if (c["tipo"] === "ok" || c["tipo"] === "conflito") {
      return { tipo: c["tipo"], valor: c["valor"] };
    }
    const codigo = typeof c["erro"] === "string" ? c["erro"] : "UPSTREAM_DOWN";
    if (codigo === "TENANT_MISMATCH") return { tipo: "erro", erro: "NOT_FOUND" };
    return { tipo: "erro", erro: ERROS_CONHECIDOS.has(codigo) ? codigo : "UPSTREAM_DOWN" };
  }

  async listarOfertas(tenantId: string, a: Actor) {
    const r = await this.#chamar("/internal/list-offers", tenantId, a, {});
    if (r.tipo !== "ok") return r as Resposta<never>;
    const v = r.valor as { itens: Record<string, unknown>[]; truncada: boolean; limite?: unknown };
    return { tipo: "ok" as const, valor: { itens: v.itens.map(oferta), truncada: v.truncada === true, ...limiteDaLoja(v.limite) } };
  }

  async obterOferta(tenantId: string, a: Actor, sku: string) {
    const r = await this.#chamar("/internal/get-offer", tenantId, a, { sku });
    if (r.tipo !== "ok") return r as Resposta<never>;
    return { tipo: "ok" as const, valor: oferta(r.valor as Record<string, unknown>) };
  }

  /** O estado do canal do tenant (KAM-190). Ver o `./canal.ts`. */
  async vistaDoCanal(tenantId: string, a: Actor): Promise<Resposta<VistaDoCanal>> {
    const r = await this.#chamar("/internal/channel-view", tenantId, a, {});
    if (r.tipo !== "ok") return r as Resposta<never>;
    const v = r.valor as Record<string, unknown>;
    const estado = String(v["estado"]);
    if (!["ativo", "a_sincronizar", "desligado", "sem_canal"].includes(estado)) {
      return { tipo: "erro", erro: "UPSTREAM_DOWN" };
    }
    const texto = (x: unknown): string | null => (x === null || x === undefined ? null : String(x));
    const aviso = v["aviso"] as Record<string, unknown> | null | undefined;
    return {
      tipo: "ok",
      valor: {
        aviso: aviso === null || aviso === undefined ? null : { que: String(aviso["que"]), ate: texto(aviso["ate"]) },
        estado: estado as VistaDoCanal["estado"],
        restrito: v["restrito"] === true,
        qualidade: texto(v["qualidade"]),
        escalao: texto(v["escalao"]),
        nivel: v["nivel"] === null || v["nivel"] === undefined ? null : Number(v["nivel"]),
        visita: v["visita"] === "falta" || v["visita"] === "registada" || v["visita"] === "confirmada" ? v["visita"] : null,
        tectoPedidoMinor: minor(v["tectoPedidoMinor"]),
        porEntregar: porEntregar(v["porEntregar"]),
        avisos: Array.isArray(v["avisos"]) ? (v["avisos"] as unknown[]).map(String) : [],
        // Só um booleano passa; o resto é «não se sabe», que dá painel (KAM-216).
        ownerChannelWa: typeof v["ownerChannelWa"] === "boolean" ? v["ownerChannelWa"] : null,
      },
    };
  }

  /** As definições da loja (KAM-425). Ver o `./definicoes.ts`. */
  async listarDefinicoes(tenantId: string, a: Actor): Promise<Resposta<readonly DefinicaoDaLoja[]>> {
    const r = await this.#chamar("/internal/store-settings", tenantId, a, {});
    if (r.tipo !== "ok") return r as Resposta<never>;
    return { tipo: "ok", valor: (r.valor as { itens: DefinicaoDaLoja[] }).itens };
  }

  async alterarDefinicao(
    tenantId: string,
    a: Actor,
    x: AlteracaoDeDefinicao,
  ): Promise<Resposta<DefinicaoDaLoja>> {
    const r = await this.#chamar("/internal/update-store-setting", tenantId, a, { ...x });
    return r.tipo === "erro" ? r : { tipo: r.tipo, valor: r.valor as DefinicaoDaLoja };
  }

  /** As zonas de entrega, com as desligadas (KAM-396). Ver o `./zonas.ts`. */
  async listarZonas(tenantId: string, a: Actor): Promise<Resposta<readonly Zona[]>> {
    const r = await this.#chamar("/internal/delivery-zones", tenantId, a, { todas: true });
    if (r.tipo !== "ok") return r as Resposta<never>;
    return { tipo: "ok", valor: (r.valor as { zonas: Record<string, unknown>[] }).zonas.map(zona) };
  }

  async gravarZona(tenantId: string, a: Actor, z: GravacaoDeZona): Promise<Resposta<Zona>> {
    const { precoMinor, ...resto } = z;
    const r = await this.#chamar("/internal/save-delivery-zone", tenantId, a, {
      ...resto,
      preco_minor: precoMinor.toString(),
      currency: "AOA",
    });
    return r.tipo === "erro" ? r : { tipo: r.tipo, valor: zona(r.valor as Record<string, unknown>) };
  }

  /** A ficha de um produto (KAM-388). Ver o `./ficha.ts`. */
  async lerFicha(tenantId: string, a: Actor, sku: string): Promise<Resposta<Ficha>> {
    return (await this.#chamar("/internal/product-details", tenantId, a, { sku })) as Resposta<Ficha>;
  }

  async gravarFicha(tenantId: string, a: Actor, sku: string, g: GravacaoDaFicha): Promise<Resposta<DesfechoDaFicha>> {
    const r = await this.#chamar("/internal/save-product-details", tenantId, a, { sku, ...g }, TECTO_DA_FICHA_MS);
    return r as Resposta<DesfechoDaFicha>;
  }

  /** Ver o `./fotografia.ts` (KAM-606). */
  async tirarFotografia(tenantId: string, a: Actor, sku: string): Promise<Resposta<unknown>> {
    return await this.#chamar("/internal/remove-product-photo", tenantId, a, { sku });
  }

  /** Ver o `./venda.ts` (KAM-643). */
  async mudarAVenda(tenantId: string, a: Actor, sku: string, aVenda: boolean): Promise<Resposta<{ readonly estado: string; readonly falta?: "categoria" | "aprovacao" }>> {
    const r = await this.#chamar("/internal/set-product-on-sale", tenantId, a, { sku, a_venda: aVenda }, TECTO_DA_FICHA_MS);
    return r as Resposta<{ readonly estado: string; readonly falta?: "categoria" | "aprovacao" }>;
  }

  /** A chave da cópia que o AGR guardou (KAM-614). */
  async porFotografia(tenantId: string, a: Actor, sku: string, fotoRef: string): Promise<Resposta<{ readonly posta: boolean }>> {
    const r = await this.#chamar("/internal/set-product-photo", tenantId, a, { sku, foto_ref: fotoRef });
    return r as Resposta<{ readonly posta: boolean }>;
  }

  /** As variantes de um produto (KAM-389). Ver o `./variantes.ts`. */
  async lerVariantes(tenantId: string, a: Actor, sku: string): Promise<Resposta<VariantesDoPainel>> {
    const r = await this.#chamar("/internal/product-variants", tenantId, a, { sku });
    if (r.tipo !== "ok") return r as Resposta<never>;
    const v = r.valor as Omit<VariantesDoPainel, "combinacoes"> & { combinacoes: Record<string, unknown>[] };
    const combinacoes = v.combinacoes.map((c) => ({ ...c, precoMinor: minor(c["precoMinor"]) }) as unknown as CombinacaoDoPainel);
    return { tipo: "ok", valor: { ...v, combinacoes } };
  }

  async gravarVariantes(tenantId: string, a: Actor, sku: string, g: GravacaoDasVariantes): Promise<Resposta<DesfechoDasVariantes>> {
    const r = await this.#chamar("/internal/save-product-variants", tenantId, a, { sku, ...g }, TECTO_DAS_VARIANTES_MS);
    return r as Resposta<DesfechoDasVariantes>;
  }

  /** O stock por ponto da loja (KAM-391). Ver o `./stock_por_ponto.ts`. */
  async lerStock(tenantId: string, a: Actor, sku: string | null): Promise<Resposta<StockDaLoja>> {
    return (await this.#chamar("/internal/stock-points", tenantId, a, { sku })) as Resposta<StockDaLoja>;
  }

  async gravarPontoDeStock(tenantId: string, a: Actor, p: GravacaoDePontoDeStock): Promise<Resposta<PontoDeStock>> {
    const { levantamentoPontoId, ...resto } = p;
    const corpo = { ...resto, levantamento_ponto_id: levantamentoPontoId };
    return (await this.#chamar("/internal/save-stock-point", tenantId, a, corpo)) as Resposta<PontoDeStock>;
  }

  async repartirStock(tenantId: string, a: Actor, sku: string, r: Reparticao): Promise<Resposta<DesfechoDaReparticao>> {
    return (await this.#chamar("/internal/split-stock", tenantId, a, { sku, ...r })) as Resposta<DesfechoDaReparticao>;
  }

  /** Os pontos de levantamento, com os desligados (KAM-397). Ver o `./pontos.ts`. */
  async listarPontos(tenantId: string, a: Actor): Promise<Resposta<readonly Ponto[]>> {
    const r = await this.#chamar("/internal/pickup-points", tenantId, a, { todos: true });
    if (r.tipo !== "ok") return r as Resposta<never>;
    const { pontos, porLevantar } = r.valor as {
      pontos: Record<string, unknown>[];
      porLevantar?: Record<string, number>;
    };
    return { tipo: "ok", valor: pontos.map(ponto).map((p) => (porLevantar ? { ...p, porLevantar: porLevantar[p.id] ?? 0 } : p)) };
  }

  async marcarDias(tenantId: string, a: Actor, m: MarcacaoDeDias): Promise<Resposta<readonly Ponto[]>> {
    const r = await this.#chamar("/internal/mark-pickup-days", tenantId, a, { ...m });
    if (r.tipo !== "ok") return r as Resposta<never>;
    return { tipo: "ok", valor: (r.valor as { pontos: Record<string, unknown>[] }).pontos.map(ponto) };
  }

  async gravarPonto(tenantId: string, a: Actor, p: GravacaoDePonto): Promise<Resposta<Ponto>> {
    const { contactoPublico, preparacaoMin, ...resto } = p;
    const r = await this.#chamar("/internal/save-pickup-point", tenantId, a, {
      ...resto,
      contacto_publico: contactoPublico,
      preparacao_min: preparacaoMin,
    });
    return r.tipo === "erro" ? r : { tipo: r.tipo, valor: ponto(r.valor as Record<string, unknown>) };
  }

  /** As devoluções e o extracto do banco (KAM-404). Ver o `./devolucoes.ts`. */
  async listarCasos(tenantId: string, a: Actor): Promise<Resposta<ListaDeCasos>> {
    const r = await this.#chamar("/internal/refund-cases", tenantId, a, {});
    if (r.tipo !== "ok") return r as Resposta<never>;
    const v = r.valor as { casos: Record<string, unknown>[]; prazoDias: number; naoRecebidas?: Record<string, unknown>[] };
    return { tipo: "ok", valor: {
      prazoDias: v.prazoDias, casos: v.casos.map((c) => comValor<Caso>(c)),
      naoRecebidas: (v.naoRecebidas ?? []).map((n) => comValor<NaoRecebida>(n)),
    } };
  }

  async devolverTudo(tenantId: string, a: Actor, orderId: string): Promise<Resposta<Feito>> {
    return (await this.#chamar("/internal/refund-undelivered", tenantId, a, { order_id: orderId })) as Resposta<Feito>;
  }

  async listarEntradas(tenantId: string, a: Actor): Promise<Resposta<ListaDeEntradas>> {
    const r = await this.#chamar("/internal/bank-entries", tenantId, a, {});
    if (r.tipo !== "ok") return r as Resposta<never>;
    const v = r.valor as { entradas: Record<string, unknown>[]; porAssociar: number };
    return { tipo: "ok", valor: { porAssociar: v.porAssociar, entradas: v.entradas.map((e) => comValor<Entrada>(e)) } };
  }

  async resolverCaso(tenantId: string, a: Actor, x: Resolucao): Promise<Resposta<Feito>> {
    return (await this.#chamar("/internal/resolve-refund", tenantId, a, {
      refund_case_id: x.casoId,
      desfecho: x.desfecho,
      motivo_da_falha: x.motivoDaFalha,
      prova_ref: x.provaRef,
    })) as Resposta<Feito>;
  }

  async associarEntrada(tenantId: string, a: Actor, x: Associacao): Promise<Resposta<Feito>> {
    return (await this.#chamar("/internal/settle-bank-entry", tenantId, a, {
      bank_entry_id: x.entradaId,
      versao: x.versao,
      destino: x.destino,
      numero_publico: x.numeroPublico,
      mesmo_dinheiro: x.mesmoDinheiro,
    })) as Resposta<Feito>;
  }

  async carregarExtracto(tenantId: string, a: Actor, e: Extracto): Promise<Resposta<ResultadoDoExtracto>> {
    const corpo =
      "conteudo" in e
        ? { conteudo_base64: Buffer.from(e.conteudo).toString("base64") }
        : { data: e.data, valor_kz: e.valorKz, referencia: e.referencia, outra: e.outra };
    return (await this.#chamar("/internal/import-bank-statement", tenantId, a, corpo)) as Resposta<ResultadoDoExtracto>;
  }

  /** A resposta da loja a um pedido de cancelamento (KAM-399). Ver o `./cancelamento.ts`. */
  async decidirCancelamento(tenantId: string, a: Actor, pedidoId: string, aceite: boolean): Promise<Resposta<DecisaoFeita>> {
    return (await this.#chamar("/internal/resolve-cancellation", tenantId, a, {
      cancelamento_id: pedidoId,
      aceite,
    })) as Resposta<DecisaoFeita>;
  }

  /** As encomendas que esperam pela loja (KAM-432). Ver o `./aprovacao.ts`. */
  async porAceitar(tenantId: string, a: Actor): Promise<Resposta<readonly EncomendaPorAceitar[]>> {
    const r = (await this.#chamar("/internal/pending-approvals", tenantId, a, {})) as Resposta<{ itens: readonly EncomendaPorAceitar[] }>;
    return r.tipo === "ok" ? { tipo: "ok", valor: r.valor.itens } : (r as Resposta<never>);
  }

  async responderEncomenda(tenantId: string, a: Actor, orderId: string, recusa: string | null): Promise<Resposta<RespostaDaLoja>> {
    return (await this.#chamar("/internal/decide-order", tenantId, a, {
      order_id: orderId,
      aceite: recusa === null,
      ...(recusa === null ? {} : { motivo: recusa }),
    })) as Resposta<RespostaDaLoja>;
  }

  /** O painel do dia (KAM-410). Ver o `./dia.ts`. */
  async lerODia(tenantId: string, a: Actor): Promise<Resposta<PainelDoDia>> {
    const r = await this.#chamar("/internal/day-board", tenantId, a, {});
    if (r.tipo !== "ok") return r as Resposta<never>;
    const v = r.valor as Omit<PainelDoDia, "fila"> & { fila: Record<string, unknown>[] };
    const fila = v.fila.map((e) => ({ ...e, totalMinor: minor(e["totalMinor"]) ?? 0n, recebidoMinor: minor(e["recebidoMinor"]) }) as unknown as EncomendaDoDia);
    return { tipo: "ok", valor: { ...v, fila } };
  }

  /** A gestão das vendas (KAM-411). Ver o `./gestao.ts`. */
  async reservasActivas(tenantId: string, a: Actor): Promise<Resposta<Lista<ReservaActiva>>> {
    return (await this.#chamar("/internal/active-reservations", tenantId, a, {})) as Resposta<Lista<ReservaActiva>>;
  }

  async vendasPorFazer(tenantId: string, a: Actor): Promise<Resposta<VendasPorFazer>> {
    return (await this.#chamar("/internal/lost-sales", tenantId, a, {})) as Resposta<VendasPorFazer>;
  }

  async libertarReserva(tenantId: string, a: Actor, orderId: string): Promise<Resposta<FeitoDaGestao>> {
    return (await this.#chamar("/internal/release-reservation", tenantId, a, { order_id: orderId })) as Resposta<FeitoDaGestao>;
  }

  async prolongarReserva(tenantId: string, a: Actor, orderId: string, horas: number, prazoAt: string): Promise<Resposta<FeitoDaGestao>> {
    return (await this.#chamar("/internal/extend-reservation", tenantId, a, { order_id: orderId, horas, prazo: prazoAt })) as Resposta<FeitoDaGestao>;
  }

  async proporCorreccao(tenantId: string, a: Actor, orderId: string, p: PedidoDeCorreccao): Promise<Resposta<FeitoDaGestao>> {
    return (await this.#chamar("/internal/propose-correction", tenantId, a, { order_id: orderId, ...p })) as Resposta<FeitoDaGestao>;
  }

  async retirarCorreccao(tenantId: string, a: Actor, correccaoId: string): Promise<Resposta<FeitoDaGestao>> {
    return (await this.#chamar("/internal/withdraw-correction", tenantId, a, { correccao_id: correccaoId })) as Resposta<FeitoDaGestao>;
  }

  async devolverParte(tenantId: string, a: Actor, orderId: string, p: PedidoDeDevolucao): Promise<Resposta<FeitoDaGestao>> {
    const r = await this.#chamar("/internal/request-partial-refund", tenantId, a, {
      order_id: orderId,
      valor_minor: p.valorMinor.toString(),
      motivo: p.motivo,
      maximo_minor: p.maximoMinor.toString(),
    });
    if (r.tipo !== "ok") return r as Resposta<never>;
    const v = r.valor as Record<string, unknown>;
    if (v["feito"] === true) return { tipo: "ok", valor: { feito: true } };
    const maximoMinor = minor(v["maximoMinor"]);
    return { tipo: "ok", valor: { feito: false, motivo: String(v["motivo"]), ...(maximoMinor === null ? {} : { maximoMinor }) } };
  }

  async correccoesDaEncomenda(tenantId: string, a: Actor, orderId: string): Promise<Resposta<CorreccoesDaEncomenda>> {
    const r = await this.#chamar("/internal/order-corrections", tenantId, a, { order_id: orderId });
    if (r.tipo !== "ok") return r as Resposta<never>;
    const v = r.valor as Omit<CorreccoesDaEncomenda, "correccoes"> & { correccoes: Record<string, unknown>[] };
    const correccoes = v.correccoes.map((c) => ({ ...c, valorMinor: minor(c["valorMinor"]) }) as unknown as CorreccaoDaEncomenda);
    return { tipo: "ok", valor: { ...v, correccoes, maximoMinor: minor(v.maximoMinor) ?? 0n } };
  }

  async fichaDoCliente(tenantId: string, a: Actor, orderId: string): Promise<Resposta<FichaDoCliente>> {
    const r = await this.#chamar("/internal/customer-record", tenantId, a, { order_id: orderId });
    if (r.tipo !== "ok") return r as Resposta<never>;
    const v = r.valor as FichaDoCliente;
    const linhas = v.encomendas.linhas.map((e) => ({ ...e, totalMinor: minor(e.totalMinor) ?? 0n }));
    const totais = { ...v.totais, pagoMinor: minor(v.totais.pagoMinor) ?? 0n };
    return { tipo: "ok", valor: { ...v, encomendas: { ...v.encomendas, linhas }, totais } };
  }

  /** Os indicadores de vendas (KAM-412). Ver o `./indicadores.ts`. */
  async lerIndicadores(tenantId: string, a: Actor): Promise<Resposta<Indicadores>> {
    const r = await this.#chamar("/internal/sales-indicators", tenantId, a, {});
    if (r.tipo !== "ok") return r as Resposta<never>;
    const v = r.valor as Omit<Indicadores, "janelas"> & { janelas: Record<string, unknown>[] };
    const janelas: Indicadores["janelas"][number][] = [];
    for (const j of v.janelas) {
      const [gmvPagoMinor, devolvidoMinor] = [minor(j["gmvPagoMinor"]), minor(j["devolvidoMinor"])];
      // Um valor que não se lê não passa a zero.
      if (gmvPagoMinor == null || devolvidoMinor == null) return { tipo: "erro", erro: "UPSTREAM_DOWN" };
      janelas.push({ ...j, gmvPagoMinor, devolvidoMinor } as unknown as Indicadores["janelas"][number]);
    }
    return { tipo: "ok", valor: { ...v, janelas } };
  }

  /** A preparação das encomendas (KAM-406). Ver o `./preparacao.ts`. */
  async listarPreparacoes(tenantId: string, a: Actor): Promise<Resposta<ListaDePreparacoes>> {
    const r = await this.#chamar("/internal/preparations", tenantId, a, {});
    if (r.tipo !== "ok") return r as Resposta<never>;
    const v = r.valor as Omit<ListaDePreparacoes, "encomendas"> & { encomendas: Record<string, unknown>[] };
    return { tipo: "ok", valor: { ...v, encomendas: v.encomendas.map(encomendaAPreparar) } };
  }

  async preparar(tenantId: string, a: Actor, x: Accao): Promise<Resposta<PassoFeito>> {
    if (x.tipo === "reembolso") {
      // A encomenda, e não a preparação: é a aresta do KAM-050 que abre o caso.
      const r = await this.#chamar("/internal/transition", tenantId, a, {
        order_id: x.orderId,
        para: "reembolso_pendente",
        expected_version: x.version,
        causa: x.porque,
      });
      return r.tipo === "ok" ? { tipo: "ok", valor: { feito: true } } : (r as Resposta<never>);
    }
    const [rota, corpo] = pedidoDaPreparacao(x);
    return (await this.#chamar(rota, tenantId, a, corpo)) as Resposta<PassoFeito>;
  }

  async alterarOferta(tenantId: string, a: Actor, x: Alteracao) {
    const r = await this.#chamar("/internal/update-offer", tenantId, a, {
      sku: x.sku,
      ...(x.preco === null ? {} : { preco_tipo: x.preco.tipo, preco_minor: x.preco.minor?.toString() ?? null }),
      versao: x.versao,
      ...(x.stock === undefined ? {} : { stock: x.stock }),
      ...(x.codigoBarras === undefined ? {} : { codigo_barras: x.codigoBarras }),
    });
    if (r.tipo === "erro") return r;
    return { tipo: r.tipo, valor: oferta(r.valor as Record<string, unknown>) };
  }

  async listarEncomendas(tenantId: string, a: Actor, f: FiltroDeEncomendas) {
    const r = await this.#chamar("/internal/list-orders", tenantId, a, {
      estado: f.estado,
      // O máximo do `listOrders` do KAM-044. O intervalo vai ao COM, que o aplica
      // na consulta e o prende ao cursor (KAM-190).
      limite: LIMITE_DA_PAGINA_DE_ENCOMENDAS,
      ...(f.cursor === undefined ? {} : { cursor: f.cursor }),
      ...(f.criadoDesde === undefined ? {} : { criado_desde: f.criadoDesde }),
      ...(f.criadoAte === undefined ? {} : { criado_ate: f.criadoAte }),
    });
    if (r.tipo !== "ok") return r as Resposta<never>;
    const v = r.valor as { itens: Record<string, unknown>[]; proximo: string | null };
    return { tipo: "ok" as const, valor: { itens: v.itens.map(encomenda), proximo: v.proximo ?? null } };
  }

  async obterEncomenda(tenantId: string, a: Actor, orderId: string) {
    const r = await this.#chamar("/internal/get-order", tenantId, a, { order_id: orderId });
    if (r.tipo !== "ok") return r as Resposta<never>;
    return { tipo: "ok" as const, valor: encomenda(r.valor as Record<string, unknown>) };
  }

  async contactoDaEncomenda(
    tenantId: string,
    a: Actor,
    orderId: string,
    ver: NumeroDeixado | null = null,
  ): Promise<Resposta<ContactoDaEncomenda>> {
    const pedido = { order_id: orderId, ...(ver === null ? {} : { ver_numero: ver }) };
    const r = await this.#chamar("/internal/order-contact", tenantId, a, pedido);
    if (r.tipo !== "ok") return r as Resposta<never>;
    const v = r.valor as Record<string, unknown>;
    const mascara = v["telefoneMascarado"];
    // **Só passa uma máscara**: o que não tiver a forma dela não se mostra. Um
    // COM que, por defeito, devolvesse o telefone inteiro parava aqui.
    if (mascara !== null && (typeof mascara !== "string" || !FORMA_DA_MASCARA.test(mascara))) {
      return { tipo: "erro", erro: "UPSTREAM_DOWN" };
    }
    const contacto = { orderId: String(v["orderId"]), telefoneMascarado: mascara };
    if (v["dados"] === undefined) return { tipo: "ok", valor: contacto };
    const dados = dadosDoCliente(v["dados"], ver);
    return dados === undefined ? { tipo: "erro", erro: "UPSTREAM_DOWN" } : { tipo: "ok", valor: { ...contacto, dados } };
  }

  async moradaDaEncomenda(tenantId: string, a: Actor, orderId: string): Promise<Resposta<MoradaDaEncomenda>> {
    const r = await this.#chamar("/internal/order-address", tenantId, a, { order_id: orderId });
    if (r.tipo !== "ok") return r as Resposta<never>;
    const v = r.valor as Record<string, unknown>;
    const texto = (campo: string): string | null => (typeof v[campo] === "string" ? v[campo] : null);
    const pin = v["pin"] as Record<string, unknown> | null | undefined;
    const [latitude, longitude] = [pin?.["latitude"], pin?.["longitude"]];
    return {
      tipo: "ok",
      valor: {
        bairro: texto("bairro"),
        referencia: texto("referencia"),
        // Só números entram na ligação do mapa.
        pin: typeof latitude === "number" && typeof longitude === "number" ? { latitude, longitude } : null,
      },
    };
  }

  async importarCatalogo(tenantId: string, a: Actor, p: PedidoDeImportacao): Promise<Resposta<RespostaDaImportacao>> {
    const r = await this.#chamar("/internal/import-catalog", tenantId, a, {
      conteudo_base64: Buffer.from(p.conteudo).toString("base64"),
      preco_maximo_minor: p.precoMaximoMinor.toString(),
      publicar: p.publicar,
      confirmar_variacao: p.confirmarVariacao,
      repetir: p.repetir,
    });
    if (r.tipo !== "ok") return r as Resposta<never>;
    const v = r.valor as Record<string, unknown>;
    const resultado = v["resultado"];
    if (resultado === "recusada") {
      return {
        tipo: "ok",
        valor: { resultado, motivo: String(v["motivo"]), coluna: typeof v["coluna"] === "string" ? v["coluna"] : null },
      };
    }
    if (resultado !== "aceite" && resultado !== "repetida" && resultado !== "em_curso") {
      return { tipo: "erro", erro: "UPSTREAM_DOWN" };
    }
    return { tipo: "ok", valor: { resultado } };
  }

  async obterImportacao(tenantId: string, a: Actor): Promise<Resposta<Importacao | null>> {
    const r = await this.#chamar("/internal/get-import", tenantId, a, {});
    if (r.tipo !== "ok") return r as Resposta<never>;
    if (r.valor === null) return { tipo: "ok", valor: null };
    const v = r.valor as Record<string, unknown>;
    const n = (campo: string): number => Number(v[campo]);
    return {
      tipo: "ok",
      valor: {
        estado: v["estado"] === "em_curso" ? "em_curso" : "concluida",
        linhas: n("linhas"),
        tratadas: n("tratadas"),
        criadas: n("criadas"),
        actualizadas: n("actualizadas"),
        iguais: n("iguais"),
        porPublicar: n("porPublicar"),
        recusadas: (v["recusadas"] as Record<string, unknown>[]).map((l) => ({
          numero: Number(l["numero"]),
          sku: typeof l["sku"] === "string" ? l["sku"] : null,
          motivo: String(l["motivo"]),
          ...(typeof l["minimo"] === "number" ? { minimo: l["minimo"] } : {}),
        })),
      },
    };
  }
}

/** A forma da máscara do COM: três pontos, três pontos e os três últimos dígitos. */
export const FORMA_DA_MASCARA = /^••• ••• [0-9]{3}$/;

// ------------------------------------------------------------- o duplo

/** O microssegundo seguinte de uma versão. O `clock_timestamp()` do duplo. */
export function versaoSeguinte(versao: string): string {
  const [segundos, micro] = versao.slice(0, -1).split(".");
  return `${segundos}.${String(Number(micro) + 1).padStart(6, "0")}Z`;
}

/**
 * O COM em memória, **por tenant**. Para `dev`, `staging` e as baterias.
 *
 * Guarda as ofertas e as encomendas num mapa por tenant, e **só** lê do mapa do
 * tenant que recebe: um `sku` ou um `orderId` de outro tenant é `NOT_FOUND`,
 * como no COM. Conta as gravações, que é o que a bateria da idempotência mede.
 */
export class ComercioEmMemoria implements Comercio {
  readonly ofertas = new Map<string, Map<string, Oferta>>();
  readonly encomendas = new Map<string, Encomenda[]>();
  /** Gravações efectivas, por tenant e `sku`. */
  readonly gravacoes: { tenantId: string; sku: string; actor: string }[] = [];

  semear(tenantId: string, ofertas: readonly Oferta[], encomendas: readonly Encomenda[] = []): void {
    this.ofertas.set(tenantId, new Map(ofertas.map((o) => [o.sku, o])));
    this.encomendas.set(tenantId, [...encomendas]);
  }

  async listarOfertas(tenantId: string): Promise<Resposta<ListaDeOfertas>> {
    const itens = [...(this.ofertas.get(tenantId)?.values() ?? [])];
    return { tipo: "ok" as const, valor: { itens, truncada: false } };
  }

  async obterOferta(tenantId: string, _a: Actor, sku: string): Promise<Resposta<Oferta>> {
    const o = this.ofertas.get(tenantId)?.get(sku);
    return o === undefined || o.estado === "arquivado" ? { tipo: "erro", erro: "NOT_FOUND" } : { tipo: "ok", valor: o };
  }

  async alterarOferta(tenantId: string, a: Actor, x: Alteracao): Promise<Resposta<Oferta>> {
    const doTenant = this.ofertas.get(tenantId);
    const antes = doTenant?.get(x.sku);
    if (doTenant === undefined || antes === undefined) return { tipo: "erro", erro: "NOT_FOUND" };
    if (antes.versao !== x.versao) return { tipo: "conflito", valor: antes };
    if (x.stock !== undefined && x.stock < antes.stockReservada) return { tipo: "erro", erro: "VALIDATION_ERROR" };
    const { codigoBarras } = x;
    if (typeof codigoBarras === "string" && [...doTenant.values()].some((o) => o.sku !== x.sku && o.codigoBarras === codigoBarras)) {
      return { tipo: "erro", erro: "VALIDATION_ERROR" };
    }
    const depois: Oferta = {
      ...antes,
      ...(codigoBarras === undefined ? {} : { codigoBarras }),
      ...(x.preco === null ? {} : { precoTipo: x.preco.tipo, precoMinor: x.preco.minor }),
      stockQuantidade: x.stock ?? antes.stockQuantidade,
      versao: versaoSeguinte(antes.versao),
    };
    doTenant.set(x.sku, depois);
    this.gravacoes.push({ tenantId, sku: x.sku, actor: a.id });
    return { tipo: "ok", valor: depois };
  }

  /** Os filtros que o duplo recebeu, para as baterias. */
  readonly filtros: FiltroDeEncomendas[] = [];

  async listarEncomendas(
    tenantId: string,
    _a: Actor,
    f: FiltroDeEncomendas,
  ): Promise<Resposta<{ itens: readonly Encomenda[]; proximo: string | null }>> {
    this.filtros.push(f);
    // O intervalo como o COM o aplica: desde inclusive, até exclusive. Sem
    // cursor: o duplo devolve tudo numa página.
    const itens = (this.encomendas.get(tenantId) ?? []).filter(
      (e) =>
        e.estado === f.estado &&
        (f.criadoDesde === undefined || e.criadoAt >= f.criadoDesde) &&
        (f.criadoAte === undefined || e.criadoAt < f.criadoAte),
    );
    return { tipo: "ok" as const, valor: { itens, proximo: null } };
  }

  async obterEncomenda(tenantId: string, _a: Actor, orderId: string): Promise<Resposta<Encomenda>> {
    const e = (this.encomendas.get(tenantId) ?? []).find((x) => x.orderId === orderId);
    return e === undefined ? { tipo: "erro", erro: "NOT_FOUND" } : { tipo: "ok", valor: e };
  }

  /** As máscaras do duplo, por `orderId`. Sem entrada, a encomenda não tem telefone. */
  readonly mascaras = new Map<string, string>();
  /** O que o cliente disse de si, por `orderId` (KAM-394). Sem entrada, é como a flag desligada. */
  readonly dadosDosClientes = new Map<string, DadosDoCliente | null>();
  /** Os pedidos de contacto que o duplo recebeu, com o tenant: o que as baterias medem. */
  readonly contactosPedidos: { tenantId: string; orderId: string }[] = [];
  /** Os números que o cliente deixou, por inteiro: o duplo só dá o que se pede. */
  readonly numerosDeixados = new Map<string, Partial<Record<NumeroDeixado, string>>>();

  async contactoDaEncomenda(tenantId: string, _a: Actor, orderId: string, ver: NumeroDeixado | null = null): Promise<Resposta<ContactoDaEncomenda>> {
    this.contactosPedidos.push({ tenantId, orderId });
    const e = (this.encomendas.get(tenantId) ?? []).find((x) => x.orderId === orderId);
    // A regra como o COM a aplica: fora dela, o mesmo `NOT_FOUND`.
    if (e === undefined || !comContacto(e)) return { tipo: "erro", erro: "NOT_FOUND" };
    const contacto = { orderId, telefoneMascarado: this.mascaras.get(orderId) ?? null };
    const dados = this.dadosDosClientes.get(orderId);
    const numero = ver === null ? undefined : this.numerosDeixados.get(orderId)?.[ver];
    if (ver !== null && numero !== undefined && dados) {
      return { tipo: "ok", valor: { ...contacto, dados: { ...dados, numeroInteiro: { campo: ver, numero } } } };
    }
    return { tipo: "ok", valor: dados === undefined ? contacto : { ...contacto, dados } };
  }

  /** As moradas do duplo, por `orderId`, e os pedidos delas (KAM-395). */
  readonly moradas = new Map<string, MoradaDaEncomenda>();
  readonly moradasPedidas: { tenantId: string; orderId: string }[] = [];

  async moradaDaEncomenda(tenantId: string, _a: Actor, orderId: string): Promise<Resposta<MoradaDaEncomenda>> {
    this.moradasPedidas.push({ tenantId, orderId });
    const e = (this.encomendas.get(tenantId) ?? []).find((x) => x.orderId === orderId);
    const morada = this.moradas.get(orderId);
    if (e === undefined || morada === undefined || !comContacto(e)) {
      return { tipo: "erro", erro: "NOT_FOUND" };
    }
    return { tipo: "ok", valor: morada };
  }

  /** Os ficheiros que o duplo recebeu, e o que responde (KAM-390). Não os aplica: isso é do COM. */
  readonly importacoes: { tenantId: string; actor: string; pedido: PedidoDeImportacao }[] = [];
  respostaDaImportacao: RespostaDaImportacao = { resultado: "aceite" };
  readonly ultimaImportacao = new Map<string, Importacao>();

  async importarCatalogo(tenantId: string, a: Actor, pedido: PedidoDeImportacao): Promise<Resposta<RespostaDaImportacao>> {
    this.importacoes.push({ tenantId, actor: a.id, pedido });
    return { tipo: "ok", valor: this.respostaDaImportacao };
  }

  async obterImportacao(tenantId: string): Promise<Resposta<Importacao | null>> {
    return { tipo: "ok", valor: this.ultimaImportacao.get(tenantId) ?? null };
  }
}
