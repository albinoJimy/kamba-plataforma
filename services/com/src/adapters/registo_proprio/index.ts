/**
 * O adaptador do **registo próprio**: a porta `CommerceRegistry` sobre o
 * esquema `platform`, em Postgres (KAM-042, KAM-178).
 *
 * ## A decisão que o fixa
 *
 * A D3 fechou a 2026-12-22 pela opção C, na variante `platform`, por decisão
 * do fundador (`specs/tickets/KAM-381.md`). O registo de comércio do Piloto é
 * este, atrás da porta, e o Medusa sai do Piloto. O adaptador chamou-se
 * `adapters/medusa` até ao KAM-417. A história das opções avaliadas está no
 * relatório do spike, `docs/spikes/KAM-041-medusa.md`.
 *
 * A porta (`services/com/src/port/contrato.ts`) e o repo-base
 * (`services/com/src/repo-base/`) **não** vivem aqui: não dependem do registo
 * que estiver atrás delas.
 *
 * ## O que este adaptador faz hoje
 *
 * **Onze dos doze métodos estão ligados**: os três do catálogo (KAM-043), as
 * quatro reservas (KAM-045), e o `requestOwnerConfirmation`, o `transition`, o
 * `getOrder` e o `listOrders` (KAM-178). A tabela está em
 * `docs/com/port-coverage.md`.
 *
 * O que falta é o `createOrder`, que devolve `NOT_IMPLEMENTED`, e o credor dele
 * não é um ticket de implementação: é uma **decisão** sobre o §3.39 que ninguém
 * tomou (dívida 180), e está escrita no comentário desse método abaixo. A
 * *saga* do §6.3 **existe e serve-se** — pela API interna (`../../api/interna.ts`),
 * que é a superfície do COM e não a porta.
 *
 * O que **não** é adiado, porque é a costura e não a funcionalidade:
 *
 *   1. o `ctx` verifica-se nas doze, antes de qualquer outra coisa (ISO-09);
 *   2. um tenant que não existe em `platform.tenants` **falha** em vez de ler
 *      uma loja vazia;
 *   3. nenhuma consulta sai sem `tenant_id = $1` — e isso é do repo-base, que
 *      recusa a consulta que não o nomeie (critério 4).
 */

import {
  conflito,
  erro,
  eUuid,
  exigirCtx,
  naoImplementado,
  ok,
  PRECO_TIPOS,
  STOCK_MODOS,
  type Cause,
  type ClienteSql,
  type CommerceRegistry,
  type ComTenant,
  type Ctx,
  type Duration,
  type MotivoDeLibertacao,
  type OfferView,
  type OrderFilter,
  type OrderIntent,
  type OrderRef,
  type OrderState,
  type OrderView,
  type OwnerConfirmation,
  type Page,
  type ProductDraft,
  type ProductRef,
  type Reservation,
  type Resultado,
  type ResultadoFinal,
} from "../../port/contrato.ts";
import {
  comoResultadoDaPorta,
  createOrder as createOrderDaSaga,
  filtroLido,
  eNumeroPublico,
  getOrder as getOrderDoModulo,
  lerEncomenda as lerEncomendaDoModulo,
  listOrders as listOrdersDoModulo,
  proposeCart as proposeCartDoModulo,
  requestOwnerConfirmation as requestOwnerConfirmationDoModulo,
  situacaoDaIntencao as situacaoDaIntencaoDoModulo,
  transition as transitionDoModulo,
  type AnelDoSegredo,
  type AutoridadeDeStock,
  type Encomendas,
  type PedidoDeCriacao,
  type PedidoDeSituacao,
  type Proposta,
  type RascunhoDoCarrinho,
  type ResultadoDaCriacao,
  type SituacaoDaIntencao,
} from "../../orders/index.ts";
// As quatro primitivas de reserva (KAM-045), mais a autoridade de stock que
// fecha o `OUT_OF_STOCK` do `createOrder`. Os nomes levam `DoModulo` como os do
// `orders`, para que a chamada diga de onde vem.
import { fecharComAEncomenda } from "../../carrinhos/index.ts";
import { prenderObservacoes, type LeitorDosDados, type NumeroDeixado } from "../../clientes/index.ts";
import {
  autoridadeDeStock as autoridadeDeStockDoModulo,
  commitReservation as commitReservationDoModulo,
  extendReservation as extendReservationDoModulo,
  releaseReservation as releaseReservationDoModulo,
  reserveStock as reserveStockDoModulo,
} from "../../reservations/index.ts";
import {
  exigirTenant,
  repoBase,
  type RepoBase,
} from "../../repo-base/index.ts";
import { SQL_TRANCAR_COBRANCA_DA_ENCOMENDA } from "@kamba/core-ts/pagamentos";
import { SQL_TECTO } from "@kamba/core-ts/ten";
import { eCategoriaDeProduto } from "@kamba/core-ts/trust";
import {
  politicaCorrente,
  type ClassificadorDeCategorias,
  type PoliticaCompilada,
} from "@kamba/core-ts/screening";
import {
  FINALIDADE_DO_SUJEITO,
  PRAZO_DO_NOME_NOVO_MS,
  SUJEITO_DO_PRODUTO,
  operacaoDePublicar,
  operacaoDeScreen,
  screeningDoNomeNovo,
  type PedidoDePublicacao,
  type PedidoDeScreen,
  type ResultadoDoScreenDoCom,
} from "../../screening/index.ts";

import { vistaDoCanal as vistaDoCanalDoModulo, type VistaDoCanal } from "../../canal/vista.ts";
import {
  contactoDaEncomenda as contactoDaEncomendaDoModulo,
  type ContactoDaEncomenda,
  type LeitorDeContactos,
} from "../../orders/contacto.ts";
import {
  referenciaDaEncomenda as referenciaDaEncomendaDoModulo,
  type ReferenciaDaEncomenda,
} from "../../payments/referencia_ao_cliente.ts";
import {
  SQL_ABRIR_CRIACAO,
  SQL_DESFAZER_CRIACAO,
  SQL_FECHAR_CRIACAO,
  SQL_GRAFO,
  SQL_LIGAR_ENTREGA,
} from "../../orders/consultas.ts";
import type { ClienteSql as ClienteSqlDoModulo } from "../../orders/contrato.ts";
import type { MontagemDaCriacao } from "../../orders/index.ts";
import { comOsQuePassam, limiteDaLoja, produtosAcima } from "../../orders/acima_do_limite.ts";
import { SQL_CABE_POR_ENTREGAR, maximoPorPedido, meiosQueCabem, modalidadeAoReceber, pagaAoReceber } from "../../orders/tecto.ts";
import {
  SQL_ABRIR_ZONA,
  SQL_FECHAR_ZONA,
  SQL_PRAZO_DA_ZONA,
  SQL_REPOR_ZONA,
  comEntrega,
  opcoesDeEntrega,
  taxaDoRascunho,
  type ErroDaEntrega,
} from "../../entregas/index.ts";
import { lerComPrazo, SQL_ZONAS_ACTIVAS, type LeituraDaTaxa, type ZonaDeEntrega } from "../../entregas/index.ts";
import { comoZona } from "../../entregas/zonas.ts";
import { lerPontosDoCarrinho, pontoDoRascunho, type PontosLidos } from "../../levantamento/index.ts";
import {
  moradaDaEncomenda as moradaDaEncomendaDoModulo,
  type CofreDasMoradas,
  type MontagemDaMorada,
  type MoradaDaEncomenda,
} from "../../moradas/index.ts";
import {
  type ErroDoMeio,
  type MeioDaEncomenda,
  type MeioDePagamento,
  meiosActivos,
  meiosComQuemConfirme,
  mudarMeio as mudarMeioDoModulo,
  type PedidoDeMudanca,
} from "../../meios/index.ts";
import { prazosDosMeios } from "../../meios/prazos.ts";
import { maximoDeUmaPessoa } from "../../meios/segunda_pessoa.ts";
import {
  RELOGIO_DO_SISTEMA,
  SQL_AUDITAR,
  SQL_EMITIR,
  SQL_FICHA,
  SQL_GRAVAR_FOTO,
  conferirTipo,
  gravarTipo,
  ajustarStock as ajustarStockDoModulo,
  alterarOferta as alterarOfertaDoModulo,
  confirmacaoValida,
  getOfferView as getOfferViewDoModulo,
  importacoes,
  retirarDaVenda,
  voltarAPorAVenda,
  type DesfechoDaVenda,
  listarOfertas as listarOfertasDoModulo,
  obterOferta as obterOfertaDoModulo,
  publishProduct as publishProductDoModulo,
  upsertProductDraft as upsertProductDraftDoModulo,
  validarRascunho,
  type AlteracaoDeOferta,
  type DependenciasDaImportacao,
  type EstadoDaImportacao,
  type ListaDoPainel,
  type OfertaDoPainel,
  type PedidoDeImportacao,
  type RascunhoDeProduto,
  type Relogio,
  type RespostaDaImportacao,
} from "../../produtos/index.ts";

/**
 * As cadeias que o `Registo.emitir` aceita. Lista **fechada**, e **quatro**
 * desde o KAM-178.
 *
 * As duas primeiras são chamadas de função que escrevem (`evt_emitir`,
 * `audit_append`). As duas que entram agora são **leituras sem filtro de
 * tenant**, e nenhuma é uma excepção aberta a quem vier depois:
 *
 * ```text
 * SQL_TECTO   SELECT platform.ten_tecto($1, $2)   chamada de funcao, nao le tabela
 * SQL_GRAFO   platform.order_state_graph          tabela SEM coluna tenant_id
 * ```
 *
 * O `SQL_TECTO` é do `@kamba/core-ts/ten` e é por onde o `transition` e o
 * `reservarIntencao` lêem o tecto do tenant — o **mínimo** entre os módulos
 * activos, que uma leitura directa a `entitlements.limites` perdia. O
 * `SQL_GRAFO` é o grafo de transições, e o `orders/consultas.ts` já escreveu
 * por que razão ele vem por aqui: «não tem filtro de tenant porque a tabela não
 * tem `tenant_id`: as transições válidas de um sistema não são configuração de
 * tenant. Por isso **não** entra pelo repo-base — entra pela porta estreita das
 * chamadas de função, como o `evt_emitir`». Esta lista é o que faz dessa frase
 * uma propriedade em vez de uma intenção.
 *
 * **Sem elas, ligar a porta era impossível e falhava em execução:** o
 * `checkCeiling` e o `lerGrafo` recebem o `emitir` e levantavam
 * `ChamadaNaoPermitidaError` na primeira transição para `pendente_confirmacao`
 * e em toda a transição — isto é, a barreira recusava o uso correcto, que é o
 * defeito que o `repo-base/index.ts` nomeia («uma barreira que recusa o uso
 * correcto e aceita o contorno não protege: ensina o contorno»).
 *
 * A comparação continua a ser por **igualdade com a constante**, pelo que
 * acrescentar um nome aqui é uma linha visível em revisão — e não um padrão que
 * passa a aceitar uma família de consultas.
 *
 * **KAM-279: as três do *savepoint* da criação** (`SAVEPOINT com_criacao`, o
 * `ROLLBACK TO` e o `RELEASE`). A encomenda e a reserva nascem juntas ou nenhuma
 * (2A do KAM-277), e o `concluirIntencao` volta ao *savepoint* pelo `emitir`. São
 * controlo de transacção e não lêem tabela nenhuma, que é o que esta lista
 * protege. Sem elas toda a criação pela API interna morria aqui com 500 — os
 * ensaios TS da saga não o viam, porque o duplo do `emitir` não tem esta
 * barreira; apanhou-o o circuito com o servidor real
 * (`db/tests_entrada/test_circuito_da_paga.py`).
 *
 * **KAM-396: as quatro da leitura das zonas** (`SAVEPOINT com_zona`, o prazo da
 * instrução, o `ROLLBACK TO` e o `RELEASE`). Também não lêem tabela: a leitura das
 * zonas é do repo-base, com o filtro de tenant. O KAM-397 lê os pontos pelas mesmas quatro.
 *
 * **KAM-400: a tranca da cobrança da encomenda**, a mesma que a emissão do PAY pede. É uma
 * chamada de função e não lê tabela.
 *
 * **KAM-408: a bandeira da entrega na transacção** (`set_config`, com o nome e o valor fixos). Sem
 * ela nenhuma transição da entrega passava por aqui: a base recusa-as.
 *
 * **KAM-676: o que a loja tem pago e por entregar.** É uma função, que lê só a loja do contexto. Os ensaios TS também não
 * viam a falta: apanhou-a o `db/tests_entrada/test_devolucoes.py`.
 */
const CHAMADAS_PERMITIDAS: readonly string[] = [
  SQL_EMITIR,
  SQL_AUDITAR,
  SQL_TECTO,
  SQL_GRAFO,
  SQL_LIGAR_ENTREGA,
  SQL_ABRIR_CRIACAO,
  SQL_DESFAZER_CRIACAO,
  SQL_FECHAR_CRIACAO,
  SQL_ABRIR_ZONA,
  SQL_PRAZO_DA_ZONA,
  SQL_REPOR_ZONA,
  SQL_FECHAR_ZONA,
  SQL_TRANCAR_COBRANCA_DA_ENCOMENDA,
  SQL_CABE_POR_ENTREGAR,
];

/** Uma consulta chegou ao `Registo.emitir` que não é uma das duas chamadas. */
export class ChamadaNaoPermitidaError extends Error {
  override readonly name = "ChamadaNaoPermitidaError";
  constructor(sql: string) {
    super(
      "o Registo.emitir aceita catorze cadeias e mais nenhuma: o " +
        "platform.evt_emitir, o platform.audit_append, o platform.ten_tecto, " +
        "o SELECT do platform.order_state_graph, as tres do savepoint " +
        "com_criacao, as quatro do com_zona, a bandeira da entrega, a tranca da cobranca e o platform.por_entregar_cabe. Nao e um cliente " +
        "SQL — e a porta estreita para as duas chamadas de funcao que o " +
        "repo-base nao pode verificar, porque nao tem WHERE. Uma leitura de " +
        "tabela por aqui saia sem filtro de tenant, sem o contador de recusas " +
        "e so com a RLS atras (KAM-043; KAM-042 criterio 4). " +
        `Usa o r.repo. SQL recusado: ${sql.replace(/\s+/g, " ").trim().slice(0, 120)}`,
    );
  }
}

/**
 * O cliente embrulhado: só as **catorze** cadeias da lista passam.
 *
 * A comparação é por **igualdade com a constante** e não por padrão: um
 * `includes("evt_emitir")` deixava passar
 * `SELECT * FROM product; -- evt_emitir`, e o que se quer afirmar é que o texto
 * é exactamente um dos quatro que este repositório escreveu.
 *
 * **Eram duas e a mensagem do erro dizia duas depois de serem quatro** — achado
 * da revisão adversarial, e não é cosmético: quem estiver a depurar uma
 * `ChamadaNaoPermitidaError` procura as cadeias que a mensagem nomeia, e duas
 * de quatro mandam-no procurar no sítio errado.
 *
 * **Devolve `rowCount` e o `ClienteSql` da porta não o tem.** A forma larga é a
 * do `orders/contrato.ts`, e é a que o `checkCeiling` do `ten` exige na
 * assinatura — com a estreita, o `tsc` recusa a passagem (`TS2345`, medido no
 * *gate* 2 e escrito naquele ficheiro). O `pg` devolve as duas; quando o
 * cliente por baixo não der `rowCount`, usa-se o número de linhas, e isso é
 * exacto para as quatro chamadas de função desta lista porque **as quatro são
 * `SELECT`**; as dos dois *savepoints* não devolvem linhas e ninguém lhes lê a
 * contagem. Nenhuma é um `UPDATE` sem `RETURNING`, que é o único caso em que as
 * duas contagens divergem.
 */
function chamadasDeFuncao(cliente: ClienteSql): ClienteSqlDoModulo {
  return {
    async query(sql: string, parametros?: readonly unknown[]) {
      if (!CHAMADAS_PERMITIDAS.includes(sql)) {
        throw new ChamadaNaoPermitidaError(sql);
      }
      const resposta = await cliente.query(sql, parametros);
      const linhas = resposta.rows as Record<string, unknown>[];
      const contagem = (resposta as { rowCount?: number | null }).rowCount;
      return { rows: linhas, rowCount: contagem ?? linhas.length };
    },
  };
}

/**
 * O `ProductDraft` da porta como rascunho do módulo, ou `null` se não serve.
 *
 * **Os termos de preço vêm do `atributos`**, que é o único campo aberto que o
 * `ProductDraft` do §3.2 dá. É deliberado e não um atalho: o §3.39 do dicionário
 * fecha a porta em doze métodos e o `ProductDraft` em cinco campos, pinados por
 * `port.contrato.test.ts`; acrescentar `precoTipo` e `precoMinor` ao tipo era
 * alargar um contrato que outro ticket fechou, por um ticket que é dono da
 * implementação e não da forma.
 *
 * O que fica dito, porque é uma fronteira e não um detalhe: um `atributos` sem
 * `preco_tipo` é recusado em vez de assumir `sob_consulta`. Assumir punha «preço
 * sob consulta» num produto que o dono queria publicar com preço — e o dono só
 * descobria quando um cliente perguntasse.
 *
 * O `preco_minor` aceita `bigint`, `number` inteiro e `string` de dígitos, e
 * **recusa** um `number` com parte decimal: a coluna é `bigint` e 1200,5
 * cêntimos não existe. `BigInt(1200.5)` lança sozinho, mas lança sem dizer de
 * onde veio.
 */
export function rascunhoDoDraft(d: ProductDraft): RascunhoDeProduto | null {
  if (d === null || d === undefined) return null;
  const atributos = (d.atributos ?? {}) as Readonly<Record<string, unknown>>;

  const precoTipo = atributos["preco_tipo"];
  if (
    typeof precoTipo !== "string" ||
    !(PRECO_TIPOS as readonly string[]).includes(precoTipo)
  ) {
    return null;
  }

  const stockBruto = atributos["stock_modo"];
  if (
    stockBruto !== undefined &&
    (typeof stockBruto !== "string" ||
      !(STOCK_MODOS as readonly string[]).includes(stockBruto))
  ) {
    return null;
  }

  let precoMinor: bigint | null;
  try {
    precoMinor = emMinorDoAtributo(atributos["preco_minor"]);
  } catch {
    return null;
  }

  const validoAte = atributos["preco_valido_ate"];
  if (validoAte !== undefined && validoAte !== null) {
    if (typeof validoAte !== "string" || !Number.isFinite(Date.parse(validoAte))) {
      return null;
    }
  }

  // O `stockModo` entra **só se vier**, e não como `undefined` explícito: o
  // `tsconfig` deste repositório tem `exactOptionalPropertyTypes: true`, pelo
  // que `{stockModo: undefined}` e `{}` são tipos diferentes — e o certo aqui é
  // o segundo, porque quem decide a omissão (`indicativo`) é o módulo e não o
  // adaptador, e passar `undefined` obrigava-o a tratar os dois casos.
  // KAM-209: a `categoria` do `ProductDraft` é a da lista fechada, e passa a
  // ter coluna (`offer_terms.categoria`, revisão `0088`). Fora da lista recusa;
  // ausente (ou nula) não vai, e o módulo guarda a que a oferta já tem.
  const categoria = d.categoria;
  if (categoria !== undefined && categoria !== null && !eCategoriaDeProduto(categoria)) return null;
  const base = {
    sku: String(d.sku ?? ""),
    nome: String(d.nome ?? ""),
    precoTipo: precoTipo as RascunhoDeProduto["precoTipo"],
    precoMinor,
    precoValidoAte: typeof validoAte === "string" ? validoAte : null,
    ...(categoria === undefined || categoria === null ? {} : { categoria }),
  };
  return stockBruto === undefined
    ? base
    : {
        ...base,
        // `NonNullable` e nao o tipo da propriedade: ela e opcional, pelo que
        // `RascunhoDeProduto["stockModo"]` inclui `undefined` — e com
        // `exactOptionalPropertyTypes` isso nao e atribuivel a si mesmo neste
        // ramo, onde ja sabemos que ha valor.
        stockModo: stockBruto as NonNullable<RascunhoDeProduto["stockModo"]>,
      };
}

/** O `preco_minor` de um atributo, ou `null`. Lança sobre o que não serve. */
function emMinorDoAtributo(valor: unknown): bigint | null {
  if (valor === null || valor === undefined) return null;
  if (typeof valor === "bigint") return valor;
  if (typeof valor === "number") {
    if (!Number.isInteger(valor)) {
      throw new TypeError("preco_minor nao inteiro");
    }
    return BigInt(valor);
  }
  if (typeof valor === "string" && /^[0-9]+$/.test(valor)) return BigInt(valor);
  throw new TypeError("preco_minor nao e um inteiro em unidade menor");
}

/** O que o adaptador precisa que lhe dêem. */
export interface Dependencias {
  /**
   * A transacção com `app.tenant_id` definido.
   *
   * O papel é o `kamba_app` (critério 8): `NOBYPASSRLS`, sem DDL. Quem o liga
   * é o serviço, e não este ficheiro — ver o `ComTenant`.
   */
  readonly comTenant: ComTenant;
  /**
   * O anel `[actual, anterior]` do `segredo_intents` (§3.44).
   *
   * **Obrigatório, e é o que torna o arranque sem segredo um arranque que não
   * serve pedidos** (KAM-178, critério 6): sem anel não há `intent_key`, não há
   * `cart_id` e não há cursor assinado. Quem o lê do cofre é o serviço, pelo
   * `Secrets.getRing` do KAM-010 — este ficheiro não fala com o cofre, pela
   * mesma razão por que não escolhe ligações.
   */
  readonly anel: AnelDoSegredo;
  /**
   * As bandeiras ligadas, para o grafo de estados do `transition`.
   *
   * Vazio no Piloto, onde o `COM_DELIVERY_ENABLED` está desligado. A base
   * confirma-as por `current_setting('app.com_delivery_enabled')` e, se as duas
   * não concordarem, **ganha a base**.
   */
  readonly bandeiras?: readonly string[];
  /**
   * KAM-279: o `createOrder` reserva com a encomenda. Ver o `reservarNaCriacao`
   * do `../../orders/create_order.ts`; desligado por omissão.
   */
  readonly reservarNaCriacao?: boolean;
  /**
   * KAM-390 (`COM_STOCK_DO_DONO`): o dono escreve a `stock_quantidade`, no painel
   * e por CSV, e a vista da oferta diz «sem stock» em qualquer modo. Desligado por
   * omissão: o ajuste só audita e emite, como antes.
   */
  readonly stockDoDono?: boolean;
  /**
   * KAM-385 (`COM_CODIGO_DE_BARRAS`): o dono escreve o código de barras, no painel e por CSV.
   * Desligado por omissão: o código não se grava, e a coluna do CSV é desconhecida.
   */
  readonly codigoDeBarras?: boolean;
  /** KAM-668 (`COM_FICHA_DO_PRODUTO`): o CSV aceita a coluna `tipo`, que se grava na ficha. */
  readonly fichaDoProduto?: boolean;
  /**
   * KAM-396 (`COM_ZONAS_DE_ENTREGA`): uma entrega pede uma zona activa da loja e soma a
   * taxa dela. Desligado por omissão. Ver o `zonasDeEntrega` do `create_order.ts`.
   */
  readonly zonasDeEntrega?: boolean;
  /**
   * KAM-395 (`COM_MORADA_DE_ENTREGA`): uma entrega não nasce sem morada, **mesmo sem o cofre**;
   * com ele, o cliente escolhe a modalidade. Desligado por omissão.
   */
  readonly moradaDeEntrega?: boolean;
  /**
   * O cofre das moradas. Lê-se sem a flag: desligá-la não esconde ao dono a morada de uma
   * entrega que já está a preparar.
   */
  readonly moradas?: CofreDasMoradas | null;
  /**
   * KAM-393 (`KAMBA_CARRINHO_GUARDADO`): a encomenda fecha o carrinho guardado de que
   * nasceu, e cala o lembrete dele. Desligado por omissão.
   */
  readonly carrinhoGuardado?: boolean;
  /** O que aconteceu à entrega de uma encomenda (KAM-396), para o registo do serviço. */
  readonly avisoDaEntrega?: NonNullable<MontagemDaCriacao["avisoDaEntrega"]>;
  /**
   * KAM-397 (`COM_PONTOS_DE_LEVANTAMENTO`): a proposta e a encomenda levam o ponto de
   * levantamento. Desligado por omissão. Ver o `pontosDeLevantamento` do `create_order.ts`.
   */
  readonly pontosDeLevantamento?: boolean;
  /** O que aconteceu ao levantamento de uma encomenda (KAM-397), para o registo do serviço. */
  readonly avisoDoLevantamento?: NonNullable<MontagemDaCriacao["avisoDoLevantamento"]>;
  /** Os meios de pagamento que a plataforma oferece (KAM-400). Vazio, o cliente não escolhe. */
  readonly meiosOferecidos?: readonly MeioDePagamento[];
  /** KAM-433 (`COM_SEGUNDA_PESSOA`): ver o `segundaPessoa` do `create_order.ts`. */
  readonly segundaPessoa?: boolean;
  readonly avisoDoMeio?: NonNullable<MontagemDaCriacao["avisoDoMeio"]>;
  /** KAM-398 (`KAMBA_REVISAO_DA_ENCOMENDA`): o prazo para pagar é o que a loja escolheu. */
  readonly prazoDaLoja?: boolean;
  /** KAM-432 (`COM_APROVACAO_DO_DONO`): a encomenda pode nascer à espera de que a loja a aceite. */
  readonly aprovacaoDaLoja?: boolean;
  /** Como acabou uma importação em fundo (KAM-390), para o registo do serviço. */
  readonly falhouAFicha?: () => void;
  /** O limite da loja não se leu, e a lista do painel foi sem o aviso (KAM-683). */
  readonly falhouOLimite?: () => void;
  readonly avisoDaImportacao?: NonNullable<DependenciasDaImportacao["aviso"]>;
  /**
   * A autoridade do stock. Opcional: sem ela, o `createOrder` da *saga* não
   * confere quantidades. Ver a `AutoridadeDeStock` do `create_order.ts`; a
   * fonte são as colunas de quantidade da `offer_terms` (revisão `0033`, KAM-045).
   */
  readonly stockDisponivel?: AutoridadeDeStock;
  /**
   * O classificador do `screen` (KAM-222), pelo AGR. **`null` por omissão**, e o
   * `screen` lê-o como indisponível: uma `permitida` das regras com confiança
   * baixa fica `condicional`. Quem o liga é o `server.ts`.
   */
  readonly classificador?: ClassificadorDeCategorias | null;
  /** A política. Por omissão a `politicaCorrente()`; um ensaio pode dar outra. */
  readonly politica?: PoliticaCompilada;
  /**
   * Quem lê os telefones do contacto, como `kamba_identity` (KAM-206, decisão do
   * fundador de 2026-11-20). **`null` por omissão**: sem a ligação, o contacto
   * da encomenda responde `UPSTREAM_DOWN` e o resto do COM serve igual. Quem o
   * liga é o `server.ts`.
   */
  readonly contactos?: LeitorDeContactos | null;
  /**
   * KAM-394 (`KAMBA_IDENTIFICACAO_DO_CLIENTE`): a encomenda leva as observações do cliente, e
   * o dono vê o que ele disse de si. Desligado por omissão.
   */
  readonly identificacaoDoCliente?: boolean;
  /** Quem abre esses dados para o dono. `null` sem a ligação do `kamba_identity`. */
  readonly dadosDoCliente?: LeitorDosDados | null;
  /**
   * A `COM_PREPARACAO` (KAM-406). Sem ela, uma preparação já começada deixa de abrir ao dono o
   * contacto e a morada de uma encomenda por pagar (KAM-401). Desligado por omissão.
   */
  readonly preparacao?: boolean;
}

/**
 * O que uma operação do Registo recebe, já com as barreiras postas.
 *
 * Quem a escrever — KAM-043, KAM-044, KAM-045 — recebe um `repo` que **não
 * consegue** emitir uma consulta sem filtro. Não há caminho por onde uma implementação
 * futura chegue à base sem passar por aqui, e é essa a forma do critério 4.
 */
export interface Registo {
  readonly repo: RepoBase;
  readonly ctx: ReturnType<typeof exigirCtx>;
  /** A `COM_STOCK_DO_DONO`. Ver o `stockDoDono` das `Dependencias`. */
  readonly stockDoDono?: boolean;
  /** A `COM_CODIGO_DE_BARRAS`. Ver o `codigoDeBarras` das `Dependencias`. */
  readonly codigoDeBarras?: boolean;
  /**
   * A porta estreita para as **chamadas de função** da transacção.
   *
   * **Não é o `ClienteSql` cru de volta**, e a diferença é o que ela deixa
   * fazer. O repo-base recusa, por desenho, uma consulta sem `WHERE` — e
   * `SELECT platform.evt_emitir(...)` e `SELECT platform.audit_append(...)` não
   * têm `WHERE` nenhum, porque não leem tabela: são chamadas a funções que
   * escrevem no outbox e na cadeia de auditoria, as duas com a sua própria
   * barreira de tenant. O `evt_emitir` é `SECURITY INVOKER` de propósito, para
   * que o `WITH CHECK` da política `tenant_iso` do `events_outbox` continue a
   * aplicar-se; o `audit_append` escreve numa tabela com RLS `FORCE`, e o
   * `audit_encadear` é quem escreve a cadeia.
   *
   * Sem isto, as três escritas deste ticket tinham de sair da transacção da
   * escrita de negócio — e então o preço mudava sem evento, ou o evento saía sem
   * o preço ter mudado, que é precisamente o que o outbox existe para impedir.
   *
   * **E é estreito por execução, não por nota.** A primeira versão deste
   * ticket punha aqui o `cliente` cru e dizia que o que a mantinha estreita era
   * «esta nota e a revisão» — e a revisão adversarial respondeu o que era
   * preciso responder: um ticket futuro escreve
   * `r.emitir.query("SELECT * FROM product WHERE sku = $1", [sku])`, sem filtro
   * de tenant, sem o contador `com_repo_filtro_em_falta_total` a disparar e
   * só com a RLS atrás. Era reabrir com outro nome o caminho
   * que a revisão adversarial do KAM-042 fechou — «uma barreira que é uma frase
   * não é uma barreira», e esta era uma frase.
   *
   * Agora o `comRegisto` passa um `ClienteSql` **embrulhado** que recusa
   * qualquer SQL que não seja uma das duas constantes (`chamadasDeFuncao`), e a
   * recusa é uma excepção com a razão escrita. O tipo continua a ser
   * `ClienteSql` de propósito: é o que o `evt_emitir` e o `audit_append` do
   * módulo `produtos` precisam, e mudá-lo obrigava aqueles dois ficheiros a
   * conhecer esta fronteira. O que mudou é que a fronteira passou a morder.
   */
  readonly emitir: ClienteSqlDoModulo;
}

/*
 * **O `ClienteSql` cru não está aqui, e esteve.** A primeira versão passava-o
 * ao lado do `repo`, e a revisão adversarial mostrou o que isso vale: o KAM-043
 * escrevia `r.cliente.query("SELECT * FROM product")` — sem filtro, sem recusa,
 * sem contador — e a frase «não há caminho por onde uma implementação futura
 * chegue à base sem passar por aqui» passava a ser a única barreira. Uma
 * barreira que é uma frase não é uma barreira. Quem precisar do cliente cru
 * tem de o pedir ao `comTenant`, que é uma linha visível em revisão.
 *
 * O que fica ao alcance é o `repoBase`, exportado do `repo-base/` porque os
 * testes dele o constroem. Chamá-lo com um `tenant_id` que não venha do `ctx` é
 * possível — e isso é disciplina, não tipo. Fica dito em vez de ser dado por
 * fechado.
 */

/**
 * Abre uma operação: valida o `ctx`, entra na transacção, confere o tenant.
 *
 * **Esta é a função que torna o critério 1 e o critério 5 executáveis.** O
 * `exigirCtx` corre **fora** do `comTenant`, de propósito: um `ctx` sem
 * `tenantId` nunca chega a abrir transacção, e por isso ISO-09 não depende de
 * haver base de dados. O que falha, falha antes de custar uma ligação.
 */
/** O `ajustarStock` da publicação recusou (KAM-231): leva a recusa para fora da transacção. */
class StockDaPublicacaoRecusado extends Error {
  readonly resultado: Resultado<void>;
  constructor(resultado: Resultado<void>) {
    super("o stock da publicacao foi recusado");
    this.name = "StockDaPublicacaoRecusado";
    this.resultado = resultado;
  }
}

export async function comRegisto<T>(
  deps: Pick<Dependencias, "comTenant" | "stockDoDono" | "codigoDeBarras">,
  ctx: Ctx,
  trabalho: (r: Registo) => Promise<T>,
): Promise<T> {
  const validado = exigirCtx(ctx);
  return deps.comTenant(validado.tenantId, async (cliente) => {
    await exigirTenant(cliente, validado.tenantId);
    return trabalho({
      ctx: validado,
      stockDoDono: deps.stockDoDono === true,
      codigoDeBarras: deps.codigoDeBarras === true,
      repo: repoBase(cliente, validado.tenantId),
      emitir: chamadasDeFuncao(cliente),
    });
  });
}

/**
 * O `Registo` na forma de `ClienteSql`, para a escrita da ficha (KAM-668). Não abre caminho novo: o
 * que lê tabelas passa pelo `repo`, com o filtro de tenant verificado, e o resto são as chamadas
 * de função que o `emitir` já deixa.
 */
function clienteDoRegisto(r: Registo): ClienteSqlDoModulo {
  return {
    async query(sql: string, parametros: readonly unknown[] = []) {
      if (CHAMADAS_PERMITIDAS.includes(sql)) return r.emitir.query(sql, parametros);
      if (parametros[0] !== r.ctx.tenantId) throw new ChamadaNaoPermitidaError(sql);
      const rows = [...(await r.repo.noTenant(sql, parametros.slice(1)))];
      return { rows, rowCount: rows.length };
    },
  };
}

/**
 * O adaptador do registo próprio.
 *
 * Os doze métodos verificam o `ctx` antes de tudo o resto, incluindo o
 * `createOrder`, o único que devolve `NOT_IMPLEMENTED`. **A verificação não é
 * cerimónia:** sem ela, um chamador que montasse o `ctx` mal descobria-o como um
 * resultado errado em vez de uma excepção.
 *
 * A conferência do tenant **não** corre no método vazio: custava uma ida
 * à base para devolver um erro que não depende dela. Corre no `comRegisto`, que
 * é por onde cada implementação entra, e prova-se no seu próprio teste.
 */
export function adaptadorRegisto(
  deps: Dependencias,
  agora: Relogio = RELOGIO_DO_SISTEMA,
): CommerceRegistry {
  // KAM-202: o nome novo de um publicado passa pelo `screen` antes de se
  // escrever. A nota está no `screeningDoNomeNovo`.
  const conferirNomeNovo = screeningDoNomeNovo({
    comTenant: deps.comTenant,
    screen: operacaoDeScreen({
      comTenant: deps.comTenant,
      politica: deps.politica ?? politicaCorrente(),
      classificador: deps.classificador ?? null,
    }),
  });
  return {
    /**
     * KAM-043, critério 4. **Implementado** — já não é `NOT_IMPLEMENTED`.
     *
     * **KAM-202:** mudar o nome de um produto `publicado` repete o screening
     * antes de escrever (`screeningDoNomeNovo`), e a base decide se ele
     * continua publicado com o nome novo (*trigger*
     * `offer_terms_publicacao_segura`).
     *
     * O `ProductDraft` da porta tem `sku`, `nome`, `descricao`, `categoria` e
     * `atributos`; o módulo escreve os três primeiros campos que a
     * `offer_terms` tem e os termos de preço e de stock. A `descricao` e os
     * `atributos` **não têm coluna** na revisão `0028` e não se perdem em
     * silêncio: pertencem ao Registo, que é quem guarda o produto (§3.3), e o
     * perfil de completude que os valida é o **KAM-049**. Ver a verificação do
     * bloco. A `categoria` tem coluna desde a revisão `0088` (KAM-209), e é a
     * da lista fechada de `policy/categorias_de_produto.yaml`.
     *
     * Os termos de preço entram pelo `d.atributos`, que é o único campo aberto
     * que a porta dá — e é assim e não com um método novo porque o §3.39 fecha a
     * porta em doze. Um `atributos` sem `preco_tipo` é `VALIDATION_ERROR`: o
     * `offer_terms_preco_ck` exige o par, e adivinhar `sob_consulta` punha
     * preço nenhum num produto que o dono queria publicar com preço.
     */
    async upsertProductDraft(
      ctx: Ctx,
      d: ProductDraft,
    ): Promise<Resultado<ProductRef>> {
      const rascunho = rascunhoDoDraft(d);
      if (rascunho === null) {
        // O `exigirCtx` corre primeiro de qualquer modo (dentro do
        // `comRegisto`), e corre aqui também para que um `ctx` mal montado
        // **não** se esconda atrás de um erro de validação do `d`: a ordem das
        // duas barreiras é a do ISO-09, e é a que o teste afirma.
        exigirCtx(ctx);
        return erro("VALIDATION_ERROR");
      }
      // A validação do módulo primeiro: um rascunho que ele recusa não grava
      // uma decisão de screening nem chama o classificador (achado 10 da
      // revisão adversarial). O módulo repete-a por dentro.
      if (validarRascunho(rascunho) === null) {
        const recusa = await conferirNomeNovo(ctx, rascunho.sku, rascunho.nome);
        if (recusa !== null) return recusa;
      }
      return comRegisto(deps, ctx, (r) =>
        upsertProductDraftDoModulo(r, rascunho),
      );
    },

    /**
     * KAM-043, critério 4. **Implementado.**
     *
     * A confirmação verifica-se **antes** do `comRegisto`, pela razão que este
     * ficheiro já escreveu para o `exigirCtx`: «o que falha, falha antes de
     * custar uma ligação». O módulo repete a verificação por dentro, para quem
     * o use sem a porta — é uma função e duas chamadas, não duas regras.
     */
    async publishProduct(
      ctx: Ctx,
      ref: ProductRef,
      c: OwnerConfirmation,
    ): Promise<Resultado<void>> {
      if (!confirmacaoValida(c)) {
        // O `ctx` primeiro, pela ordem do ISO-09: um `ctx` mal montado não se
        // esconde atrás de um erro de validação do argumento.
        exigirCtx(ctx);
        return erro("VALIDATION_ERROR");
      }
      return comRegisto(deps, ctx, (r) => publishProductDoModulo(r, ref, c));
    },

    /** KAM-043, critérios 2 e 3. **Implementado.** */
    async getOfferView(ctx: Ctx, sku: string): Promise<Resultado<OfferView>> {
      return comRegisto(deps, ctx, (r) =>
        getOfferViewDoModulo(r, sku, agora()),
      );
    },

    /**
     * **Continua `NOT_IMPLEMENTED`, e o credor não é um ticket: é uma decisão.**
     *
     * A *saga* do §6.3 existe, está medida e **serve-se** — pelo
     * `POST /internal/create-order` da API interna (`../../api/interna.ts`), que é
     * a superfície do COM. O que não se consegue ligar é **este método**, e a
     * razão está no tipo do argumento e não em trabalho que falte.
     *
     * O `OrderIntent` do §3.2 tem quatro campos — `intentKey`, `contactId`,
     * `linhas`, `entregaModo` — e o `createOrder` do KAM-046 precisa de três
     * que ele não tem:
     *
     * ```text
     * draftId, draftVersion    a `intent_key` DERIVA-SE deles (§6.3), e o
     *                          modulo recusa uma chave do chamador por escrito:
     *                          «nenhum dos dois se aceita do chamador»
     * totalEsperadoMinor       e por ele que se mede o PRICE_CHANGED; sem ele a
     *                          revalidacao nao tem com o que comparar
     * ```
     *
     * E o terceiro **não é uma omissão a preencher**: o `OrderIntent` diz, na
     * sua própria nota, «nenhuma linha leva preço, e é regra da porta e não
     * omissão» (§3.2, regra 4). O total que o cliente confirmou é um número do
     * chamador, e acrescentá-lo contradiz essa regra escrita.
     *
     * Logo ligar este método pede um **terceiro movimento** no §3.39 — alargar o
     * `OrderIntent` e resolver, por escrito, a tensão com a regra 4 —, e a
     * decisão de 2026-11-04 autoriza **dois**: os nove códigos e o terceiro caso
     * do `Resultado`. Alargá-lo por conta própria era resolver em silêncio um
     * conflito entre o §3.39 e o §3.44, que é o defeito que a ordem das fontes
     * existe para impedir. Fica **devolvido com o credor escrito** na
     * verificação do bloco KAM-178, e em `docs/com/port-coverage.md` §2.
     */
    async createOrder(ctx: Ctx, i: OrderIntent): Promise<Resultado<OrderRef>> {
      exigirCtx(ctx);
      void i;
      return naoImplementado();
    },

    /**
     * **Ligado** ao `owner_confirmation.ts` do KAM-046 (KAM-178, critério 3).
     *
     * Os três casos do módulo atravessam a porta um a um — e o `conflito` é o
     * terceiro caso do `Resultado` e não um `VALIDATION_ERROR`: a encomenda já
     * saiu de `criada`, ou o subestado é outro, e o que quem chama tem de fazer
     * é reler.
     *
     * **O limite, que fica dito:** o `Resultado<void>` do §3.2 não leva o
     * subestado relido, porque o `void` não tem onde o levar. Quem o precisa
     * lê-o com o `getOrder`. Ver a nota do `Conflito` no `../../port/contrato.ts`.
     */
    async requestOwnerConfirmation(
      ctx: Ctx,
      orderId: string,
    ): Promise<Resultado<void>> {
      return comRegisto(deps, ctx, async (r) => {
        const resultado = await requestOwnerConfirmationDoModulo(
          encomendasDe(deps, r),
          orderId,
        );
        if (resultado.tipo === "ok") return ok(undefined);
        if (resultado.tipo === "erro") return erro(resultado.erro);
        return conflito(undefined);
      });
    },

    /**
     * **Ligado** ao `reservations/reserve.ts` do KAM-045 (critérios 1 e 2).
     *
     * As linhas vêm do `lines_snapshot` da encomenda e **não** do chamador: o
     * `reserveStock(ctx, orderId, ttl)` do §3.2 não leva linhas, e tem razão —
     * as linhas de uma encomenda são as que ela tem, e aceitá-las do chamador
     * deixava reservar stock de um SKU que a encomenda não pede.
     *
     * O `line_no` é o **índice** no `lines_snapshot`, que é o que lhe dá
     * identidade: aquele `jsonb` é uma lista sem chaves próprias (§10.1), e a
     * `stock_reservations_linha_uq` da revisão `0033` fixa o par
     * `(order_id, line_no)`.
     *
     * **A atomicidade por encomenda é do `comTenant`**, que abre uma
     * transacção: uma linha sem stock devolve `OUT_OF_STOCK` e o `rollback`
     * desfaz as que já tinham passado. Ver a nota do módulo das reservas para a
     * razão de não haver compensação em código.
     */
    async reserveStock(
      ctx: Ctx,
      orderId: string,
      ttl: Duration,
    ): Promise<Resultado<readonly Reservation[]>> {
      return comRegisto(deps, ctx, async (r) => {
        const encomenda = await lerEncomendaDoModulo(
          encomendasDe(deps, r),
          orderId,
        );
        if (encomenda === null) return erro("NOT_FOUND");
        // **O `jsonb` pode chegar como cadeia, e o precedente é do próprio
        // serviço:** o `comoCriada` do `../../orders/create_order.ts` escreve
        // `typeof bruto === "string" ? JSON.parse(bruto) : (bruto ?? [])`. A
        // primeira versão disto devolvia `VALIDATION_ERROR` nesse caso —
        // divergência do precedente da casa, apanhada pela revisão
        // adversarial: duas leituras do mesmo `lines_snapshot` no mesmo serviço
        // não podem discordar sobre a forma em que ele chega.
        const bruto = encomenda["lines_snapshot"];
        const snapshot =
          typeof bruto === "string" ? JSON.parse(bruto) : (bruto ?? []);
        if (!Array.isArray(snapshot)) return erro("VALIDATION_ERROR");
        const linhas = snapshot.map((linha, indice) => ({
          lineNo: indice,
          sku: String((linha as Record<string, unknown>)["sku"] ?? ""),
          qty: Number((linha as Record<string, unknown>)["qty"] ?? 0),
        }));
        // **`provisoria: false`, e isso é o achado 7 da revisão adversarial.**
        //
        // A omissão do módulo é `true` — a reserva nasce com dois minutos à
        // espera do `charge.issued` —, e isso é o certo para o caminho interno
        // do checkout, que reserva **antes** de pedir a cobrança. Mas este
        // método recebe um `ttl` do chamador, e com a omissão **o `ttl` era
        // silenciosamente descartado**: toda a reserva feita pela porta durava
        // dois minutos, e a fórmula do critério 2 (`fim_validade + 15 min`)
        // nunca corria por aqui.
        //
        // Um argumento que a operação aceita e ignora é pior do que um
        // argumento que ela não tem.
        //
        // **O `via` fica na omissão (`referencia`), e isso é um limite e não um
        // descuido:** o `reserveStock(ctx, orderId, ttl)` do §3.2 não tem onde
        // levar a via, pelo que uma reserva Express **não é alcançável pela
        // porta** — `ttlAceitavel(30 min, "referencia")` é falso e a chamada
        // devolve `VALIDATION_ERROR`. A saída tentadora era deduzir a via do
        // próprio `ttl`, e não se faz: um `ttl` curto passaria a ser aceite como
        // Express, o que anula a banda de 24–72 h que o critério 2 manda impor
        // «sem corrigir». Quem reserva Express chama o módulo, que é quem sabe
        // que a cobrança é *push*; alargar a assinatura é do ticket que mexer no
        // §3.39, como o `createOrder`.
        const resultado = await reserveStockDoModulo({ repo: r.repo }, {
          orderId,
          linhas,
          ttlMs: ttl,
          provisoria: false,
        });
        if (resultado.tipo === "erro") return erro(resultado.erro);
        return ok(
          resultado.valor.map((reserva) => ({
            reservationId: reserva.reservationId,
            sku: reserva.sku,
            qty: reserva.qty,
            expiraAt: reserva.expiraAt,
          })),
        );
      });
    },

    /**
     * **Ligado** ao `reservations/reserve.ts` (critério 7).
     *
     * **A condição «só em `aguarda_pagamento`» é imposta aqui**, e é dito por
     * escrito no módulo: ele não lê o `orders_mirror`, e esta é a camada que já
     * tem o estado da encomenda em mão. As outras duas condições do critério —
     * o tecto de 72 h e «exige cobrança com validade correspondente» — estão no
     * `SQL_ESTENDER`, contra a base.
     */
    async extendReservation(
      ctx: Ctx,
      orderId: string,
      until: string,
    ): Promise<Resultado<void>> {
      return comRegisto(deps, ctx, async (r) => {
        const encomenda = await lerEncomendaDoModulo(
          encomendasDe(deps, r),
          orderId,
        );
        if (encomenda === null) return erro("NOT_FOUND");
        if (String(encomenda["estado"]) !== "aguarda_pagamento") {
          return erro("VALIDATION_ERROR");
        }
        const resultado = await extendReservationDoModulo(
          { repo: r.repo },
          orderId,
          until,
        );
        if (resultado.tipo === "erro") return erro(resultado.erro);
        return ok(undefined);
      });
    },

    /**
     * **Ligado** ao `reservations/reserve.ts` (critério 6, lado `consumida`).
     *
     * Idempotente: a segunda chamada muda zero linhas e devolve `ok`, porque
     * «já estava consumida» é o estado que quem chama queria. Ver a nota do
     * `commitReservation` do módulo.
     */
    async commitReservation(
      ctx: Ctx,
      orderId: string,
    ): Promise<Resultado<void>> {
      return comRegisto(deps, ctx, async (r) => {
        // **A encomenda lê-se antes, e é o ISO-01..08 e não zelo.**
        //
        // O módulo devolve `ok` com zero reservas mudadas, e tem de o fazer: é
        // a idempotência do critério 4 («já estava consumida» é o estado que
        // quem chama queria). Mas `ok` para uma encomenda que **não é do
        // chamador** confundia duas coisas diferentes — «não havia nada a
        // consumir» e «isso não é teu» —, e o critério 6 do KAM-042 pede que a
        // segunda seja `NOT_FOUND`.
        //
        // Com a leitura, as duas ficam distintas: a encomenda existe e é do
        // tenant do `ctx`, pelo que zero linhas é mesmo idempotência. Custa
        // uma leitura por chamada e é o que separa um caminho seguro de um
        // caminho que **parece** seguro.
        const encomenda = await lerEncomendaDoModulo(
          encomendasDe(deps, r),
          orderId,
        );
        if (encomenda === null) return erro("NOT_FOUND");
        const resultado = await commitReservationDoModulo(
          { repo: r.repo },
          orderId,
        );
        if (resultado.tipo === "erro") return erro(resultado.erro);
        return ok(undefined);
      });
    },

    /**
     * **Ligado** ao `reservations/reserve.ts` (critério 6, lado `libertada`).
     *
     * O `motivo` atravessa intacto: o domínio dele é o `MOTIVOS_DE_LIBERTACAO`
     * do `../../port/contrato.ts` e o `stock_reservations_motivo_ck` da revisão
     * `0033`, e os dois têm os mesmos três nomes.
     */
    async releaseReservation(
      ctx: Ctx,
      orderId: string,
      motivo: MotivoDeLibertacao,
    ): Promise<Resultado<void>> {
      return comRegisto(deps, ctx, async (r) => {
        // A leitura primeiro, pela razão do `commitReservation` acima: separa
        // «não havia nada a libertar» de «isso não é teu».
        const encomenda = await lerEncomendaDoModulo(
          encomendasDe(deps, r),
          orderId,
        );
        if (encomenda === null) return erro("NOT_FOUND");
        const resultado = await releaseReservationDoModulo(
          { repo: r.repo },
          orderId,
          motivo,
        );
        if (resultado.tipo === "erro") return erro(resultado.erro);
        return ok(undefined);
      });
    },

    /**
     * **Ligado** à primitiva do KAM-044 (KAM-178, critério 3).
     *
     * O `comoResultadoDaPorta` leva os três casos intactos, com o `conflito` a
     * trazer a releitura: é o segundo movimento da decisão de 2026-11-04, e é o
     * que torna o §6.2 («falha de CAS ⇒ reler e reavaliar, nunca forçar»)
     * observável do lado de quem chama a porta.
     *
     * **O `expirada` não é alcançável por aqui, e é do tipo e não do módulo:**
     * exige um instante quando a encomenda não tem `expira_at`, e o `Cause` do
     * §3.2 é `{causa, eventoId}` e não o leva, pelo que responde
     * `VALIDATION_ERROR` por esta via. É o mesmo credor do `createOrder` — uma
     * decisão sobre o §3.39 — e está escrito na verificação do bloco; alcança-se
     * pelo módulo, que é por onde o varrimento de expiração o chama.
     *
     * O `entregue` **passou a ser alcançável** pelo KAM-204: o papel deixou de
     * vir do chamador e vem do `ctx` (`PAPEL_POR_ACTOR`), pelo que o `Cause`
     * chega. Um `ctx` de `ops` continua a responder `VALIDATION_ERROR`, porque
     * o `ops` não declara entregas.
     */
    async transition(
      ctx: Ctx,
      orderId: string,
      to: OrderState,
      expectedVersion: number,
      causa: Cause,
    ): Promise<Resultado<OrderRef>> {
      return comRegisto(deps, ctx, async (r) => {
        const resultado = await transitionDoModulo(encomendasDe(deps, r), {
          orderId,
          para: to,
          expectedVersion,
          causa: { causa: causa?.causa ?? "", eventoId: causa?.eventoId ?? null },
        });
        return comoResultadoDaPorta(resultado);
      });
    },

    /**
     * **Ligado** ao `listagem.ts` (KAM-178, critério 3).
     *
     * O `orderId` verifica-se **antes** do `comRegisto`, pela regra que este
     * ficheiro já escreve para o `exigirCtx` e para a `OwnerConfirmation`: «o
     * que falha, falha antes de custar uma ligação». O módulo repete a
     * verificação por dentro, para quem o use sem a porta.
     */
    async getOrder(ctx: Ctx, orderId: string): Promise<Resultado<OrderView>> {
      if (!eUuid(orderId) && !eNumeroPublico(orderId)) {
        // O `ctx` primeiro, pela ordem do ISO-09: um `ctx` mal montado não se
        // esconde atrás de um erro de validação do argumento.
        exigirCtx(ctx);
        return erro("VALIDATION_ERROR");
      }
      return comRegisto(deps, ctx, (r) =>
        getOrderDoModulo({ ctx: r.ctx, repo: r.repo }, orderId),
      );
    },

    /**
     * **Ligado** ao `listagem.ts`, com o cursor opaco (KAM-178, critérios 3 e 4).
     *
     * O anel vem das dependências e não do argumento: é com ele que o cursor se
     * assina, e um cursor cuja chave viesse de fora era um cursor que quem chama
     * pode fabricar.
     */
    async listOrders(
      ctx: Ctx,
      f: OrderFilter,
    ): Promise<Resultado<Page<OrderView>>> {
      // **Os três casos do ISO-10 recusam-se aqui, antes da transacção**, e é
      // uma correcção que um caso vermelho apanhou: com a validação só dentro
      // do módulo, um filtro vazio pagava uma ida à base (o `exigirTenant` do
      // `comRegisto`) para devolver um erro que não depende dela. O `filtroLido`
      // é puro e precisa só do anel e do tenant, que existem antes de haver
      // ligação.
      const validado = exigirCtx(ctx);
      const lido = filtroLido(deps.anel, validado.tenantId, f);
      if (lido.tipo === "erro") return lido;
      return comRegisto(deps, ctx, (r) =>
        listOrdersDoModulo({ ctx: r.ctx, repo: r.repo }, deps.anel, f),
      );
    },
  };
}

/**
 * O `Encomendas` que os módulos do KAM-044 e do KAM-046 recebem.
 *
 * O `Registo` do `comRegisto` já tem as três peças — `ctx` validado, `repo` que
 * recusa uma consulta sem filtro, `emitir` estreito às catorze cadeias — e esta
 * função só lhes dá o nome que aqueles módulos esperam. As bandeiras vêm das
 * dependências porque são **configuração do serviço** e não argumento de
 * negócio, e entram **só se vierem**: com `exactOptionalPropertyTypes`,
 * `{bandeiras: undefined}` e `{}` são tipos diferentes, e o certo é o segundo —
 * quem decide a omissão é o módulo.
 */
/** As zonas a oferecer. Sem as conseguir ler, a loja só levanta: não se promete uma entrega às cegas. */
async function zonasActivas(l: LeituraDaTaxa): Promise<readonly ZonaDeEntrega[]> {
  return ((await lerComPrazo(l, SQL_ZONAS_ACTIVAS)) ?? []).map(comoZona);
}

/**
 * A leitura da encomenda é o `getOrder` da porta, como `kamba_app`: a de outro tenant é `NOT_FOUND` pela RLS.
 * O contacto antes de paga só passa com a preparação ligada (KAM-401).
 */
function lerParaODono(porta: Pick<CommerceRegistry, "getOrder">, preparacao: boolean | undefined): MontagemDaMorada["lerEncomenda"] {
  return async (ctx, id) => {
    const r = await porta.getOrder(ctx, id);
    if (r.tipo === "erro") return r;
    if (r.tipo === "conflito") return { tipo: "erro", erro: "NOT_FOUND" };
    const { orderId, estado, contactId, contactoAntesDePaga } = r.valor;
    return { tipo: "ok", valor: { orderId, estado, contactId, ...(preparacao === true && contactoAntesDePaga === true ? { contactoAntesDePaga } : {}) } };
  };
}

function encomendasDe(deps: Dependencias, r: Registo): Encomendas {
  const base = { ctx: r.ctx, repo: r.repo, emitir: r.emitir };
  return deps.bandeiras === undefined
    ? base
    : { ...base, bandeiras: deps.bandeiras };
}

/** Os meios que a loja tem activos, sem falar de uma encomenda. `null` com a escolha desligada. */
async function meiosDaLojaActivos(deps: Dependencias, r: Registo, e: Encomendas): Promise<readonly MeioDePagamento[] | null> {
  const oferecidos = deps.meiosOferecidos ?? [];
  if (oferecidos.length === 0) return null;
  // O numerário na entrega só conta para quem o pode usar: a loja tem de ter uma zona.
  const entrega = deps.zonasDeEntrega === true && (await zonasActivas(r)).length > 0;
  return meiosActivos(e, oferecidos, entrega ? "entrega" : "levantamento");
}

/**
 * As operações do COM: a porta, mais as duas que a porta não nomeia.
 *
 * ## Porque é que isto existe, e porque é que não é um décimo-terceiro método
 *
 * O §3.39 fecha a porta em **doze** métodos, e a contagem está presa num teste.
 * Duas operações que a API interna serve não estão lá:
 *
 * ```text
 * proposeCart   le e nao escreve; e a tool `propose_cart` do §6.2, e o
 *               `cart.ts` do KAM-046 e que a implementa
 * createOrder   a saga do §6.3, com as DUAS transaccoes e o pedido completo
 *               (`PedidoDeCriacao`), que o `OrderIntent` do §3.2 nao expressa
 * ```
 *
 * Acrescentá-las à porta era alargar um contrato que o dicionário fecha — a
 * mesma recusa que o `rascunhoDoDraft` deste ficheiro já escreveu para o
 * `precoTipo`. Por isso a API interna consome **esta** interface, e a porta
 * continua a ser a costura do PA-03-1: trocar de Registo troca o adaptador, e
 * estas duas vêm com ele.
 */
export interface OperacoesDoCom {
  /** A porta, com os sete métodos ligados. */
  readonly porta: CommerceRegistry;
  /** O `propose_cart` do §6.2. Lê e não escreve. */
  proposeCart(
    ctx: Ctx,
    rascunho: RascunhoDoCarrinho,
    /** KAM-392: confere o stock, e recusa a linha em vez do carrinho. */
    recusaPorLinha?: boolean,
    /** KAM-397: diz também onde se levanta, ou o que falta para o saber. */
    comPonto?: boolean,
    /** KAM-400: diz também por onde se pode pagar. */
    comMeios?: boolean,
    /** KAM-398: diz também quanto tempo há para pagar. */
    comPrazos?: boolean,
    /** KAM-395: diz também as modalidades e as zonas, e uma zona por escolher não recusa. */
    comOpcoes?: boolean,
    /** KAM-682: diz também o valor máximo de um pedido, quando este o passa. */
    comMaximo?: boolean,
  ): Promise<ResultadoFinal<Proposta> | ErroDaEntrega>;
  /** A *saga* do §6.3, idempotente por `intent_key`. */
  createOrder(ctx: Ctx, pedido: PedidoDeCriacao): Promise<ResultadoDaCriacao>;
  /**
   * As ofertas do tenant, para o painel do dono (KAM-099). Lê e não escreve.
   *
   * **Não é método da porta**, pela razão do `proposeCart`: o §3.39 fecha-a em
   * doze, e a lista de edição é de um consumidor só, o painel.
   */
  listarOfertas(ctx: Ctx): Promise<Resultado<ListaDoPainel>>;
  /** Uma oferta do tenant, para o painel (KAM-190). Lê e não escreve. */
  obterOferta(ctx: Ctx, sku: string): Promise<Resultado<OfertaDoPainel>>;
  /**
   * O estado do canal do tenant, para o painel (KAM-190). Lê e não escreve. A
   * razão de viver no COM está na nota do `../../canal/vista.ts`.
   */
  vistaDoCanal(ctx: Ctx): Promise<Resultado<VistaDoCanal>>;
  /** Preço e stock de uma oferta, com CAS sobre o `atualizado_at` (KAM-099). */
  alterarOferta(ctx: Ctx, a: AlteracaoDeOferta): Promise<Resultado<OfertaDoPainel>>;
  /**
   * O `screen` do KAM-088 para quem não é TypeScript (KAM-222). **Não é método
   * da porta**, pela razão do `proposeCart`: o §3.39 fecha-a em doze. A nota
   * está no `../../screening/index.ts`.
   */
  screen(ctx: Ctx, pedido: PedidoDeScreen): Promise<Resultado<ResultadoDoScreenDoCom>>;
  /**
   * Publica com a decisão do screening conferida (KAM-119): o
   * `assertPublishable` sobre o `nome` e a categoria do tenant, e o
   * `publishProduct` do módulo com esse `nome` sob a tranca. **Não é o
   * `porta.publishProduct`**, que não confere decisão nenhuma e cuja
   * assinatura o §3.39 fecha. A nota está no `../../screening/index.ts`.
   */
  publicarProduto(ctx: Ctx, pedido: PedidoDePublicacao): Promise<Resultado<void>>;
  /**
   * O contacto de uma encomenda, mascarado, ao dono (KAM-206). **Não é método
   * da porta**, pela razão do `proposeCart`. A nota está no
   * `../../orders/contacto.ts`.
   */
  contactoDaEncomenda(ctx: Ctx, orderId: string, ver?: NumeroDeixado | null): Promise<ResultadoFinal<ContactoDaEncomenda>>;
  /** A morada de uma encomenda, em claro e auditada, ao dono (KAM-395). Ver o `../../moradas/moradas.ts`. */
  moradaDaEncomenda(ctx: Ctx, orderId: string): Promise<ResultadoFinal<MoradaDaEncomenda>>;
  /**
   * A referência de pagamento de uma encomenda, ao agente (KAM-284, forma 7A do
   * KAM-277). **Não é método da porta**, pela razão do `proposeCart`. A nota
   * está no `../../payments/referencia_ao_cliente.ts`.
   */
  referenciaDaEncomenda(ctx: Ctx, orderId: string): Promise<ResultadoFinal<ReferenciaDaEncomenda>>;
  /** O meio de pagamento de uma encomenda, e a mudança dele (KAM-400). Ver `../../meios/mudanca.ts`. */
  mudarMeio(ctx: Ctx, pedido: PedidoDeMudanca): Promise<ResultadoFinal<MeioDaEncomenda> | ErroDoMeio>;
  /** Por onde se paga nesta loja, a quem o pergunta antes de haver encomenda (KAM-681). Só lê. */
  meiosDaLoja(ctx: Ctx, contactId: string): Promise<ResultadoFinal<readonly MeioDePagamento[]>>;
  /** A encomenda desta intenção existe? Só lê, e só ao agente (KAM-440). Ver `../../orders/situacao.ts`. */
  situacaoDaIntencao(ctx: Ctx, pedido: PedidoDeSituacao): Promise<ResultadoFinal<SituacaoDaIntencao>>;
  /**
   * Recebe um CSV do dono e aplica-o em fundo (KAM-390). `NOT_IMPLEMENTED` com a
   * `COM_STOCK_DO_DONO` desligada. A nota está no `../../produtos/importacao.ts`.
   */
  importarCatalogo(ctx: Ctx, pedido: PedidoDeImportacao): Promise<ResultadoFinal<RespostaDaImportacao>>;
  /** O dono retira um produto da venda, ou volta a pô-lo (KAM-643, `../../produtos/venda.ts`). */
  mudarAVenda(ctx: Ctx, sku: string, aVenda: boolean): Promise<Resultado<DesfechoDaVenda>>;
  /** A importação mais recente do tenant, ou `null`. */
  obterImportacao(ctx: Ctx): Promise<ResultadoFinal<EstadoDaImportacao | null>>;
}

/**
 * As operações do COM, montadas sobre o adaptador do registo próprio.
 *
 * **O `abrir` da *saga* é `comRegisto` chamado outra vez**, e é o que lhe dá as
 * duas transacções do §6.3: cada chamada entra num `comTenant` novo, que
 * confirma quando o trabalho devolve um valor. As chamadas da *saga* são
 * **sequenciais** e nunca aninhadas — é o que o `LigacaoEmUsoError` do
 * `tenant_guard` exige de quem partilha uma ligação —, e o `esperarPorOutra`
 * dela corre fora de transacção de propósito, porque sob `READ COMMITTED` uma
 * transacção aberta lê o mesmo recibo quantas vezes o leia.
 */
export function operacoesDoCom(
  deps: Dependencias,
  agora: Relogio = RELOGIO_DO_SISTEMA,
): OperacoesDoCom {
  const screenDoCom = operacaoDeScreen({
    comTenant: deps.comTenant,
    politica: deps.politica ?? politicaCorrente(),
    classificador: deps.classificador ?? null,
  });
  const publicarDoCom = operacaoDePublicar({
    comTenant: deps.comTenant,
    politica: deps.politica ?? politicaCorrente(),
    // KAM-231. A quantidade que o dono deu chega ao Registo **na mesma
    // transacção** da publicação, pelo `ajustarStock` do módulo (auditado, com o
    // `stock.adjusted`). Um stock recusado **lança** dentro da transacção, e o
    // `comTenant` desfaz a publicação com ele: não fica um produto publicado
    // sem a quantidade, e a repetição do botão refaz as duas.
    publicar: async (ctx, ref, c, nomeEsperado, stock, fotoRef) => {
      try {
        return await comRegisto(deps, ctx, async (r) => {
          // KAM-362: a fotografia chega depois da publicação, e não publica: o dono pode ter posto o produto em pausa.
          if (fotoRef !== undefined) {
            const gravada = await r.repo.noTenant(SQL_GRAVAR_FOTO, [ref.sku, fotoRef]);
            return gravada.length > 0 ? { tipo: "ok", valor: undefined } : { tipo: "erro", erro: "NOT_FOUND" };
          }
          const publicado = await publishProductDoModulo(r, ref, c, { nomeEsperado });
          if (publicado.tipo !== "ok") return publicado;
          if (stock === undefined) return publicado;
          const ajustado = await ajustarStockDoModulo(r, {
            sku: ref.sku,
            qty: stock,
            motivo: "ajuste_do_dono",
          });
          if (ajustado.tipo !== "ok") throw new StockDaPublicacaoRecusado(ajustado);
          return ajustado;
        });
      } catch (excepcao) {
        if (excepcao instanceof StockDaPublicacaoRecusado) return excepcao.resultado;
        throw excepcao;
      }
    },
  });
  const porta = adaptadorRegisto(deps, agora);
  const nomePublicavel = async (ctx: Ctx, sku: string, nome: string): Promise<Resultado<boolean>> => {
    const decidido = await screenDoCom(ctx, {
      sujeitoTipo: SUJEITO_DO_PRODUTO,
      sujeitoRef: sku,
      categoriaDeclarada: null,
      textos: [nome],
      finalidade: FINALIDADE_DO_SUJEITO[SUJEITO_DO_PRODUTO]!,
      prazoMs: PRAZO_DO_NOME_NOVO_MS,
    });
    return decidido.tipo === "ok" ? { tipo: "ok", valor: decidido.valor.publicavel === true } : (decidido as Resultado<never>);
  };
  const importacao = importacoes({
    codigoDeBarras: deps.codigoDeBarras === true,
    abrir: (ctx, trabalho) => comRegisto(deps, ctx, trabalho),
    async publicavel(ctx, sku, nome) {
      const decidido = await nomePublicavel(ctx, sku, nome);
      // Sem decisão gravada não se escreve o nome: a linha repete-se.
      if (decidido.tipo !== "ok") throw new Error("o screening do nome importado nao respondeu");
      return decidido.valor;
    },
    ...(deps.fichaDoProduto !== true
      ? {}
      : {
          tipo: {
            async conferir(ctx, sku, nome, tipo) {
              const linha = await comRegisto(deps, ctx, async (r) => (await r.repo.noTenant(SQL_FICHA, [sku, true]))[0]);
              return conferirTipo(ctx, sku, linha, nome, tipo, screenDoCom);
            },
            gravar: (r, sku, conferido) => gravarTipo(clienteDoRegisto(r), r.ctx, sku, conferido),
          },
        }),
    ...(deps.avisoDaImportacao === undefined ? {} : { aviso: deps.avisoDaImportacao }),
  });
  return {
    porta,

    async proposeCart(ctx: Ctx, rascunho: RascunhoDoCarrinho, recusaPorLinha = false, comPonto = false, comMeios = false, comPrazos = false, comOpcoes = false, comMaximo = false) {
      return comRegisto(deps, ctx, async (r) => {
        const proposta = await proposeCartDoModulo(
          { ctx: r.ctx, repo: r.repo },
          deps.anel,
          rascunho,
          agora(),
          recusaPorLinha ? { reservaNaCriacao: deps.reservarNaCriacao === true } : undefined,
        );
        if (proposta.tipo === "erro") return proposta;
        // KAM-396: a zona e a taxa, na mesma transacção que leu os preços.
        const taxa = await taxaDoRascunho(r, rascunho, deps.zonasDeEntrega === true);
        // KAM-395. Com as opções pedidas, uma zona que falta é uma pergunta e não uma recusa. O
        // `prazo` continua a recusar: as zonas não se leram, e não há o que perguntar.
        const escolhe =
          comOpcoes && deps.moradaDeEntrega === true && deps.moradas != null && deps.zonasDeEntrega === true;
        const porEscolher =
          escolhe && taxa.tipo === "erro" && "entrega" in taxa && taxa.entrega.motivo !== "prazo" ? taxa : null;
        if (taxa.tipo === "erro" && porEscolher === null) return taxa;
        let opcoes: Pick<Proposta, "opcoesDeEntrega"> = {};
        let pontos: PontosLidos | undefined;
        if (escolhe) {
          const lidas = porEscolher?.entrega.zonas ?? (rascunho.entregaModo === "entrega" && taxa.tipo === "ok" ? taxa.zonas : await zonasActivas(r));
          // Só com zonas é que os pontos decidem a modalidade. Sem os conseguir ler, a loja levanta:
          // é o que quem propõe já trata a seguir.
          if (lidas.length > 0 && deps.pontosDeLevantamento === true) pontos = await lerPontosDoCarrinho(r, rascunho);
          opcoes = { opcoesDeEntrega: opcoesDeEntrega(lidas, pontos?.length !== 0, porEscolher) };
        }
        const oferecidos = deps.meiosOferecidos ?? [];
        // KAM-400. Com a escolha desligada o campo não vem, e o Vendedor não pergunta.
        const e = encomendasDe(deps, r);
        let escolha = comMeios && oferecidos.length > 0 ? await meiosActivos(e, oferecidos, rascunho.entregaModo) : null;
        const total = comEntrega(proposta.valor, taxa.tipo === "ok" ? taxa.taxa : null);
        // KAM-682. Um pedido que nunca vai caber diz-se já, com o valor: a criação só o recusava depois de tudo escolhido.
        const limite = comMaximo ? await maximoPorPedido(e, (escolha ?? []).some(pagaAoReceber)) : null;
        let maximo = limite !== null && total.totalMinor > limite ? limite : null;
        if (deps.segundaPessoa === true) {
          // KAM-433: antes de qualquer instrução de pagamento, e não depois de o cliente pagar.
          const comQuemConfirme = await meiosComQuemConfirme(e, rascunho.contactId, total.totalMinor, escolha);
          if (comQuemConfirme === "sem_quem_confirme") {
            const deUma = limite === null ? null : await maximoDeUmaPessoa(e);
            if (limite === null || deUma === null) return erro("LIMIT_EXCEEDED");
            maximo = deUma < limite ? deUma : limite;
          } else if (escolha !== null) escolha = comQuemConfirme;
        }
        // KAM-676: pagar antes só se oferece se couber no que a loja pode ter por entregar. Sem escolha, paga-se antes.
        const cabem = await meiosQueCabem(e, total.totalMinor, escolha ?? ["transferencia"], { contactId: rascunho.contactId });
        if (cabem.length === 0 && escolha?.length !== 0) {
          // Nesta modalidade não há como pagar. Se na outra se paga ao receber, é só essa que se oferece.
          const ha = opcoes.opcoesDeEntrega;
          const outra = escolha === null || ha === undefined ? null : await modalidadeAoReceber(e, oferecidos, ha.modalidades, rascunho.entregaModo);
          if (ha !== undefined && outra !== null) {
            opcoes = { opcoesDeEntrega: { ...ha, modalidades: [outra] } };
            // Lá paga-se ao receber, e o máximo é o do plano.
            const la = maximo === null ? null : await maximoPorPedido(e, true);
            maximo = la !== null && total.totalMinor > la ? la : null;
          } else if (maximo === null) return erro("LIMIT_EXCEEDED");
        }
        if (escolha !== null && maximo === null) escolha = cabem;
        const meios: Pick<Proposta, "meios"> = escolha === null ? {} : { meios: escolha };
        // KAM-398. Sem escolha de meio há um só prazo, o de quem paga pela conta da loja.
        const prazos =
          comPrazos && deps.prazoDaLoja === true ? { prazos: await prazosDosMeios(e, meios.meios ?? [null]) } : {};
        const comTaxa = { ...total, ...meios, ...prazos, ...opcoes, ...(maximo === null ? {} : { maximoMinor: maximo }) };
        // KAM-397. Quem não o pede não o sabe ler, e continua a vender como antes.
        // Com a flag desligada a meio de um carrinho, o ponto ignora-se: a resposta vem sem o
        // campo, e o Vendedor larga-o. Recusar aqui prendia o carrinho.
        if (deps.pontosDeLevantamento !== true || !comPonto || rascunho.entregaModo !== "levantamento") return ok(comTaxa);
        return ok({ ...comTaxa, levantamento: await pontoDoRascunho(r, rascunho, agora(), pontos) });
      });
    },

    async createOrder(ctx: Ctx, pedido: PedidoDeCriacao) {
      // O `exigirCtx` corre **antes** da primeira transacção, como em todo o
      // resto deste ficheiro: um `ctx` sem tenant não abre ligação nenhuma
      // (ISO-09), e aqui isso vale duas vezes porque a saga abre três.
      exigirCtx(ctx);
      const aoCriar = [
        ...(deps.carrinhoGuardado === true ? [fecharComAEncomenda] : []),
        ...(deps.identificacaoDoCliente === true ? [prenderObservacoes] : []),
      ];
      const montagem = {
        abrir: <T>(trabalho: (e: Encomendas) => Promise<T>): Promise<T> =>
          comRegisto(deps, ctx, (r) => trabalho(encomendasDe(deps, r))),
        anel: deps.anel,
        agora: () => agora(),
        reservarNaCriacao: deps.reservarNaCriacao === true,
        zonasDeEntrega: deps.zonasDeEntrega === true,
        ...(aoCriar.length === 0
          ? {}
          : {
              aoCriar: async (...args: Parameters<typeof fecharComAEncomenda>): Promise<void> => {
                for (const passo of aoCriar) await passo(...args);
              },
            }),
        moradaDeEntrega: deps.moradaDeEntrega === true,
        ...(deps.avisoDaEntrega === undefined ? {} : { avisoDaEntrega: deps.avisoDaEntrega }),
        pontosDeLevantamento: deps.pontosDeLevantamento === true,
        ...(deps.avisoDoLevantamento === undefined ? {} : { avisoDoLevantamento: deps.avisoDoLevantamento }),
        meiosOferecidos: deps.meiosOferecidos ?? [],
        prazoDaLoja: deps.prazoDaLoja === true,
        aprovacaoDaLoja: deps.aprovacaoDaLoja === true,
        segundaPessoa: deps.segundaPessoa === true,
        ...(deps.avisoDoMeio === undefined ? {} : { avisoDoMeio: deps.avisoDoMeio }),
        // **A fonte do `OUT_OF_STOCK`, e é a dívida que o KAM-045 vem pagar.**
        //
        // O `AutoridadeDeStock` do `../../orders/create_order.ts` é um *hook*
        // desde o KAM-046 e a nota dele dizia «a **passagem** do código está
        // implementada e medida … e a **fonte** falta. Credor: o **KAM-045**».
        // Com a `offer_terms.stock_quantidade` da revisão `0033`, a fonte
        // existe: o `autoridadeDeStock` lê quantidade menos reservada por SKU.
        //
        // O `deps.stockDisponivel` continua a ganhar quando vem dado, e isso
        // não é indecisão: é o que deixa um ensaio injectar uma autoridade que
        // recusa sem precisar de uma base com stock, e é o que deixará o
        // inventário do Registo substituir esta leitura sem tocar aqui.
        //
        // **O que deixou de existir é o caso «sem autoridade nenhuma».** Era um
        // *fail-open* consciente enquanto não havia fonte; com fonte, deixá-lo
        // de pé era escolher não olhar para o número que agora temos.
        //
        // **Lê na transacção que pergunta** (KAM-452), e nunca por outro `comRegisto`:
        // era uma segunda ligação pedida com a primeira na mão.
        stockDisponivel:
          deps.stockDisponivel ??
          ((linhas, e) => autoridadeDeStockDoModulo({ repo: e.repo })(linhas)),
      };
      return createOrderDaSaga(montagem, pedido);
    },

    async listarOfertas(ctx: Ctx) {
      const lista = await comRegisto(deps, ctx, (r) => listarOfertasDoModulo(r));
      if (lista.tipo !== "ok") return lista;
      try {
        // KAM-683. Noutra transacção, e depois: é um aviso, e um limite que não se consegue ler não fecha a lista.
        return await comRegisto(deps, ctx, async (r) => {
          const e = encomendasDe(deps, r);
          const limite = await limiteDaLoja(e, await meiosDaLojaActivos(deps, r, e), deps.segundaPessoa === true);
          return limite === null ? lista : ok(comOsQuePassam(lista.valor, limite, await produtosAcima(e, limite.maximoMinor)));
        });
      } catch {
        deps.falhouOLimite?.();
        return lista;
      }
    },

    async obterOferta(ctx: Ctx, sku: string) {
      return comRegisto(deps, ctx, (r) => obterOfertaDoModulo(r, sku));
    },

    async vistaDoCanal(ctx: Ctx) {
      // **Pelo `comTenant` e não pelo `comRegisto`** (KAM-190): a consulta do canal
      // já junta a `tenants`, e conferir o tenant antes era outra ida à base.
      const validado = exigirCtx(ctx);
      return deps.comTenant(validado.tenantId, (cliente) =>
        vistaDoCanalDoModulo({ repo: repoBase(cliente, validado.tenantId) }),
      );
    },

    async alterarOferta(ctx: Ctx, a: AlteracaoDeOferta) {
      return comRegisto(deps, ctx, (r) => alterarOfertaDoModulo(r, a));
    },

    async screen(ctx: Ctx, pedido: PedidoDeScreen) {
      return screenDoCom(ctx, pedido);
    },

    async publicarProduto(ctx: Ctx, pedido: PedidoDePublicacao) {
      return publicarDoCom(ctx, pedido);
    },

    async contactoDaEncomenda(ctx: Ctx, orderId: string, ver: NumeroDeixado | null = null) {
      return contactoDaEncomendaDoModulo(
        {
          lerEncomenda: lerParaODono(porta, deps.preparacao),
          contactos: deps.contactos ?? null,
          dados: deps.dadosDoCliente ?? null,
          ...(deps.falhouAFicha === undefined ? {} : { falhouAFicha: deps.falhouAFicha }),
          agora: () => agora(),
        },
        ctx,
        orderId,
        ver,
      );
    },

    async moradaDaEncomenda(ctx: Ctx, orderId: string) {
      return moradaDaEncomendaDoModulo({ lerEncomenda: lerParaODono(porta, deps.preparacao), cofre: deps.moradas ?? null }, ctx, orderId);
    },

    async mudarMeio(ctx: Ctx, pedido: PedidoDeMudanca) {
      // Só o Assistente, a pedido do cliente. O dono não muda a escolha de quem paga.
      if (exigirCtx(ctx).actor.kind !== "agente") return erro("NOT_FOUND");
      return comRegisto(deps, ctx, (r) =>
        mudarMeioDoModulo(encomendasDe(deps, r), deps.meiosOferecidos ?? [], pedido, {
          prazoDaLoja: deps.prazoDaLoja === true,
          duasPessoas: deps.segundaPessoa === true,
        }),
      );
    },

    async meiosDaLoja(ctx: Ctx, contactId: string) {
      if (exigirCtx(ctx).actor.kind !== "agente") return erro("NOT_FOUND");
      if ((deps.meiosOferecidos ?? []).length === 0) return ok([]);
      return comRegisto(deps, ctx, async (r) => {
        const e = encomendasDe(deps, r);
        const activos = (await meiosDaLojaActivos(deps, r, e)) ?? [];
        // O total ainda não existe, e pergunta-se pelo menor: o resto dos limites diz-se com o carrinho. Ficam de
        // fora os meios que hoje não serviam a ninguém: com as confirmações paradas (KAM-495), a conta da loja; com
        // a loja no limite do que tem por entregar (KAM-676), pagar antes.
        const comQuemConfirme = deps.segundaPessoa === true ? await meiosComQuemConfirme(e, contactId, 1n, activos) : activos;
        return ok(await meiosQueCabem(e, 1n, comQuemConfirme === "sem_quem_confirme" ? [] : comQuemConfirme, { contactId }));
      });
    },

    async situacaoDaIntencao(ctx: Ctx, pedido: PedidoDeSituacao) {
      if (exigirCtx(ctx).actor.kind !== "agente") return erro("NOT_FOUND");
      return comRegisto(deps, ctx, async (r) =>
        ok(await situacaoDaIntencaoDoModulo(encomendasDe(deps, r), deps.anel, pedido, agora())),
      );
    },

    async referenciaDaEncomenda(ctx: Ctx, orderId: string) {
      // O `ctx` primeiro, pela ordem do ISO-09, e o identificador antes de
      // custar uma ligação: as duas recusas não dependem da base.
      const validado = exigirCtx(ctx);
      if (validado.actor.kind !== "agente" || !eUuid(orderId)) return erro("NOT_FOUND");
      return comRegisto(deps, ctx, (r) => referenciaDaEncomendaDoModulo({ ctx: r.ctx, repo: r.repo }, orderId));
    },

    async mudarAVenda(ctx: Ctx, sku: string, aVenda: boolean) {
      if (!aVenda) return comRegisto(deps, ctx, (r) => retirarDaVenda(r, sku));
      return voltarAPorAVenda({
        abrir: (trabalho) => comRegisto(deps, ctx, trabalho),
        publicavel: (qual, nome) => nomePublicavel(ctx, qual, nome),
        agora,
      }, sku);
    },

    async importarCatalogo(ctx: Ctx, pedido: PedidoDeImportacao) {
      const validado = exigirCtx(ctx);
      if (deps.stockDoDono !== true) return erro("NOT_IMPLEMENTED");
      return importacao.iniciar(validado, pedido);
    },

    async obterImportacao(ctx: Ctx) {
      const validado = exigirCtx(ctx);
      if (deps.stockDoDono !== true) return erro("NOT_IMPLEMENTED");
      return importacao.estado(validado);
    },
  };
}
