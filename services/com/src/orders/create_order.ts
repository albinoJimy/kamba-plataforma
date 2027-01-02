/**
 * A *saga* de `createOrder`, idempotente por `intent_key` (KAM-046).
 *
 * ```text
 * T1  lê o recibo: se já decide, responde por ele (KAM-451)
 *     senão, revalida preço, stock e o tecto do tenant
 *     (e a zona de entrega, com a taxa que o cliente aceitou: KAM-396)
 *     INSERT order_intents … ON CONFLICT (tenant_id, intent_key) DO NOTHING
 *     perdeu?  ->  lê o recibo e decide (os casos da tabela)
 * --  Registo: criar a encomenda com metadata.intent_key   (não existe na Fase 0)
 * T2  relê a zona, escreve orders_mirror + order.created no outbox, e fecha o recibo
 * ```
 *
 * ## São **duas** transacções e não uma, e é isso que faz disto uma *saga*
 *
 * Com uma transacção só, o recibo e o espelho entravam juntos e o
 * `order_intents` **nunca** ficava `em_curso`: o processo que morresse a meio
 * abortava a transacção e o recibo desaparecia com ela. E então o estado
 * `em_curso` do `CHECK` da revisão `0030`, a retoma dos dois minutos do critério
 * 5 e a reconciliação do §10.3 descreviam um estado inalcançável — três
 * mecanismos a guardar uma porta que não existia.
 *
 * O §6.3 escreveu a saga em três passos, com o do meio **fora da base**: criar a
 * encomenda num Registo externo. O recibo confirma primeiro, só, e o espelho
 * depois, e o recibo `em_curso` é a prova de que alguém começou. Com o registo
 * próprio (D3, opção C) o passo do meio não existe — e as duas transacções ficam
 * de propósito, porque é delas que sai a propriedade e não do que corria entre
 * elas.
 *
 * ## O `ON CONFLICT DO NOTHING` é que serializa as cinquenta
 *
 * Não é um `SELECT` antes do `INSERT`, e a diferença é medível: cinquenta
 * leituras concorrentes vêem todas zero linhas e inserem todas. Com
 * `ON CONFLICT DO NOTHING` o PostgreSQL **espera** pela transacção que inseriu a
 * linha em conflito e só depois decide — salta se ela confirmou, insere se ela
 * abortou. É a mesma propriedade que o `upsertProductDraft` do KAM-043 comprou
 * para o SKU novo, e pela mesma razão: um `FOR UPDATE` não tranca uma linha que
 * ainda não existe.
 *
 * Com a T1 a confirmar sozinha, as quarenta e nove que perdem leem o recibo e
 * encontram-no `em_curso` — a T2 do vencedor ainda não correu. Esperam até
 * `TECTO_DE_ESPERA_MS`, releem, e devolvem **a mesma resposta** que o vencedor
 * escreveu. É o critério 3 e a terceira metade do critério 5 na mesma
 * mecânica.
 *
 * ## Os quatro casos de um recibo que já existe
 *
 * | O que o recibo diz | O que se faz |
 * |---|---|
 * | `draft_hash` diferente | `INTENT_REUSED_WITH_DIFFERENT_CONTENT`, **sem** criar nada (critério 4) |
 * | `concluida` | devolve-se a encomenda que ele aponta, com `repeticao: true` (critério 3) |
 * | `em_curso` recente | espera-se até `TECTO_DE_ESPERA_MS` e relê-se; ao fim, `UPSTREAM_TIMEOUT` **sem criar** |
 * | `em_curso` há mais de `MINUTOS_PARA_RETOMAR` | marca-se `falhada` e retoma-se (critério 5) |
 * | `falhada` | retoma-se por `UPDATE` condicional e segue-se |
 *
 * **A retoma é por `UPDATE` condicional e não por leitura-e-escrita**, porque
 * dois leitores de um recibo `falhada` liam os dois `falhada` e corriam os dois
 * a saga. O `WHERE estado = 'falhada'` deixa passar um. É a mesma lição que o
 * `idempotency.py` da TLS escreveu para a barreira do outro lado.
 *
 * ## O que esta função **não** faz, e o credor de cada um
 *
 * * **reserva stock desde o KAM-279, e só na encomenda que não espera pelo
 *   dono** — na T2, sob *savepoint*, pelo `reserveStock` do KAM-045 (2A e 3A do
 *   KAM-277); o critério 7 deste bloco continua a valer: a encomenda do
 *   `confirmar_dono` fica «sem referência nem reserva»;
 * * **não emite `charge.requested`** — esse tipo **não existe** no catálogo
 *   publicado (nenhuma pasta de `contratos/eventos/` é ele; o §3.5 do
 *   dicionário também não), e emiti-lo levantava `TipoDesconhecidoError` no
 *   `validarPayload` antes de o *gate* 7 ver o envelope. A divergência está na
 *   dívida documental **37** desde o KAM-007: o §12 do `docs/tecnica/03` é um
 *   segundo catálogo de eventos e discorda do `docs/tecnica/06` §5. Credor: o
 *   ticket que acrescentar o trigésimo-nono contrato — **KAM-054/055**, que são
 *   os donos do consumidor;
 * * **não emite estado de pagamento** — é a caixa de DoD «pagamento só por
 *   evento», e aqui é uma propriedade da assinatura: a `registar` do `mirror.ts`
 *   não passa `estado` nenhum (a omissão é `criada`, imposta pelo *trigger*
 *   `order_nasce_criada`) e esta função não chama a `transition`.
 */

import { PRAZO_DE_OMISSAO_MIN } from "@kamba/core-ts/pagamentos";

import {
  proposeCart,
  type PedidoDeProposta,
  type Proposta,
  type RascunhoDoCarrinho,
} from "./cart.ts";
import {
  comEntrega,
  taxaAceite,
  type MotivoDaEntrega,
  type RecusaDaEntrega,
} from "../entregas/index.ts";
import {
  pontoDaEncomenda,
  pontoDoRascunho,
  recusaDoLevantamento,
  semPonto,
  type FaltaDoLevantamento,
  type MotivoDoLevantamento,
  type PontoEscolhido,
} from "../levantamento/index.ts";
import { conferirMeio, type FaltaDoMeio, type MeioDePagamento, meiosActivos, meiosComQuemConfirme, recusaDoMeio } from "../meios/index.ts";
import { ligarMorada, moradaPronta, type RecusaDaMorada } from "../moradas/index.ts";
import { prazoDaAprovacao } from "../aprovacao/prazo.ts";
import { prazoAGravar, prazoDaEncomenda, prazoProvisorioMs } from "../meios/prazos.ts";
import { LigacaoIndisponivelError, type Erro } from "../port/contrato.ts";
import { eLimiteDeEspera } from "@kamba/core-ts";
import {
  SQLSTATE_UNICIDADE,
  type Ctx,
  type LinhaDaEncomenda,
  type OrderState,
} from "./contrato.ts";
import {
  SQL_ABRIR_CRIACAO,
  SQL_CONCLUIR_INTENCAO,
  SQL_DESFAZER_CRIACAO,
  SQL_ENCOMENDA_DA_CHAVE,
  SQL_FALHAR_INTENCAO,
  SQL_FALHAR_INTENCAO_SEM_STOCK,
  SQL_FECHAR_CRIACAO,
  SQL_LER_INTENCAO,
  SQL_PEDIDO_POR_PAGAR,
  SQL_RETOMAR_INTENCAO,
} from "./consultas.ts";
import { cabeNaConfianca, cabeNoTecto, pagaAoReceber } from "./tecto.ts";
import { TTL_OMISSAO_MS } from "../reservations/contrato.ts";
import { reserveStock } from "../reservations/reserve.ts";
import { emitirStockBaixo } from "../produtos/eventos.ts";
import {
  cartIdValido,
  chavesDoAnel,
  draftHash,
  mesmoDraftHash,
  type AnelDoSegredo,
  type PartesDaIntencao,
} from "./intents.ts";
import { registar } from "./mirror.ts";
import { lerEncomenda, type Encomendas } from "./transition.ts";

/**
 * A tabela do recibo de intenção (revisão `0030`), **qualificada pelo esquema**.
 *
 * `platform.order_intents` e não `order_intents`, e não é estilo: o `inserir` do
 * repo-base **constrói** o `INSERT` com o nome que esta constante dá, e nada
 * neste repositório põe o `search_path` — o `comTenant` só corre
 * `set_config('app.tenant_id', …)` e o `db/bootstrap.py` registra que um
 * `ALTER ROLE … SET search_path` é apagado pelo `RESET ALL`. Com o `search_path`
 * por omissão, o `platform` não está lá e o `INSERT` morre em `42P01`. Achado da
 * revisão adversarial.
 *
 * **E as três constantes irmãs do KAM-044 não estão qualificadas** — o
 * `TABELA_DO_ESPELHO` do `mirror.ts`, o `TABELA_DO_REGISTO` do `transition.ts` e
 * o `TABELA_DAS_DIVERGENCIAS` do `reconcile.ts`. Nenhuma está neste diff e
 * corrigi-las é mexer nos ficheiros daquele ticket, pelo que fica **relatado** e
 * não corrigido aqui: é o mesmo defeito latente em três sítios, e nenhum é
 * alcançável hoje porque a porta não está ligada e nada chama estes módulos em
 * produção.
 */
export const TABELA_DAS_INTENCOES = "platform.order_intents";

/**
 * Os códigos que esta operação devolve. Lista **fechada**, e nenhum é novo.
 *
 * **Qualificada pela superfície**, como o `ServicosModule.erro` do §3.3 e os
 * `OfferView.avisos` do §3.40: os **nove** valores são os do
 * `tool_audit.error_code` do §3.27, que o dicionário fecha em **treze** desde a
 * emenda 1.47, e
 * **importam-se** de lá pelo nome em vez de serem redeclarados com significado
 * novo. Nenhum nome novo entra no dicionário por causa desta lista.
 *
 * **E são agora os mesmos nove da porta `CommerceRegistry`** (§3.39, emenda
 * 1.59), que é a dívida documental **179** a ser paga pelo KAM-178. Esta nota
 * dizia que eles não eram os da porta, que «nenhum dos quatro códigos que os
 * critérios 4 e 6 nomeiam cabe lá» e que «ligar isto aos métodos 4 e 5 da porta
 * é alterar o §3.39 — o que é canon e não é deste ticket». **Das três, uma era
 * verdadeira, uma era falsa e a terceira era uma inferência errada**, e vale
 * separá-las porque foi a terceira que fez o dano:
 *
 *   verdadeira  alargar o `ERROS` **toca** o §3.39, que declara o contrato da
 *               porta, pelo que pede emenda
 *   falsa       «nenhum dos quatro cabe la» — os quatro sao precisamente nomes
 *               dos treze do §3.27, que e de onde o §3.39 manda importar
 *   inferencia  tratar «toca o §3.39» como «precisa do fundador», quando e uma
 *               emenda de linha **L5** que *segue* a regra que o §3.39 escreve
 *
 * O que **se preserva**, porque estava certo e foi o que decidiu o terceiro caso
 * do `Resultado<T>`: um `PRICE_CHANGED` traduzido para `VALIDATION_ERROR` dizia
 * ao cliente que o pedido dele não serve quando o que mudou foi o preço, e é
 * exactamente a mesma tensão que o KAM-044 encontrou com o `conflito` do CAS.
 * **A resolução foi a mesma para as duas e não a tradução:** a porta passou a
 * dizer o que os módulos dizem.
 */
export const ERROS_DA_CRIACAO = [
  "NOT_FOUND",
  "VALIDATION_ERROR",
  "TENANT_MISMATCH",
  "PRICE_CHANGED",
  "OUT_OF_STOCK",
  "LIMIT_EXCEEDED",
  "INTENT_REUSED_WITH_DIFFERENT_CONTENT",
  "UPSTREAM_TIMEOUT",
  "UPSTREAM_DOWN",
] as const;
export type ErroDaCriacao = (typeof ERROS_DA_CRIACAO)[number];

/**
 * Ao fim de quantos minutos um recibo `em_curso` se considera **abandonado**.
 *
 * Dois, que é o `MINUTOS_PARA_RETOMAR` do §3.28 do dicionário e o ponto 4 do
 * §6.3 do `docs/tecnica/03`: «intenções `em_curso` > 2 min são retomadas ou
 * marcadas `falhada`». **Dois e não os 8,5 s do tecto da classe `money`:** o
 * tecto diz quanto a operação *pode* demorar, e retomar por cima de uma saga
 * viva é o que duplica o efeito.
 */
export const MINUTOS_PARA_RETOMAR = 2;

/**
 * Quanto se espera por um recibo `em_curso` de outro. O «poll ≤ 3 s» do §6.3.
 *
 * É o `TECTO_DE_ESPERA_MS` do §3.28, e **não** é variável de ambiente, pela
 * razão que aquela linha escreve: vem do desenho e não da afinação de um
 * ambiente.
 */
export const TECTO_DE_ESPERA_MS = 3_000;

/**
 * Quanto se dorme entre leituras. Não é configurável: o que o critério nomeia é
 * o tecto, e este valor só decide quantas leituras cabem dentro dele.
 */
export const INTERVALO_DE_ESPERA_MS = 50;

/**
 * A janela do «já tem o pedido K7H3Q9 por pagar» (critério 8).
 *
 * Trinta minutos, e é o mesmo número que a validade do carrinho do §3.31
 * (*proposta*, emenda 1.40): passados trinta minutos o carrinho anterior já não
 * é confirmável, pelo que perguntar por ele era oferecer ao cliente um pedido
 * que ele não consegue pagar sem recomeçar.
 */
export const MINUTOS_DO_PEDIDO_POR_PAGAR = 30;

/** Os três estados em que uma encomenda está «por pagar» (critério 8). */
export const ESTADOS_POR_PAGAR = [
  "criada",
  "aguarda_pagamento",
  "pendente_confirmacao",
] as const;

/** Os cinco subestados de `orders_mirror.confirmacao_dono` (revisão `0030`). */
export const CONFIRMACOES_DO_DONO = [
  "nao_aplicavel",
  "pendente",
  "confirmada",
  "recusada",
  "expirada",
] as const;
export type ConfirmacaoDoDono = (typeof CONFIRMACOES_DO_DONO)[number];

/**
 * Uma transacção com `app.tenant_id` posto, pronta a usar.
 *
 * **Isto é o que torna a saga uma saga**, e é a única peça que este módulo não
 * consegue cumprir com a forma do `transition.ts`: aquela função corre dentro da
 * transacção de quem chama, e aqui são precisas **duas** que confirmem em
 * instantes diferentes. Quem a fornece é quem monta o módulo — o adaptador, com
 * o `comTenant` do `tenant_guard` —, pela mesma razão de sempre: o módulo não
 * escolhe ligações.
 */
export type AbrirTransaccao = <T>(
  trabalho: (e: Encomendas) => Promise<T>,
) => Promise<T>;

/**
 * O pedido de criação. **Não leva `intent_key`, nem preço, nem linhas à parte.**
 *
 * As linhas vêm do `rascunho` e de mais nenhum sítio — ver a nota do
 * `RascunhoDoCarrinho`, que diz o que a primeira versão fez e o que isso custou.
 */
export interface PedidoDeCriacao {
  readonly rascunho: RascunhoDoCarrinho;
  /**
   * O total que o cliente confirmou, em unidade menor.
   *
   * É o que o botão `confirm:{cart_id}` cita e o que o `args_hash` da TLS já
   * fixou (KAM-029, critério 3). **É por ele que se mede o `PRICE_CHANGED`**: a
   * revalidação soma outra vez do `offer_terms` e da cotação, e se o número
   * mudou a encomenda **não** se cria. Sem ele, a revalidação não tinha com o
   * que comparar e o critério 6 era inatingível — recalcular e aceitar o número
   * novo é precisamente cobrar um preço que o cliente não viu.
   */
  readonly totalEsperadoMinor: bigint;
  /**
   * A taxa de entrega que o cliente viu (KAM-396). **Vem se e só se há zona**: sem ela não
   * se sabia se o que mudou foi a entrega ou um produto. Já está no `totalEsperadoMinor`.
   */
  readonly entregaEsperadaMinor?: bigint | undefined;
  /**
   * Por onde o cliente escolheu pagar (KAM-400). Ausente quando ninguém perguntou, e a
   * cobrança sai pela regra antiga. **Fora do rascunho** porque não muda o que se compra
   * nem o preço: um segundo toque noutro meio é a mesma intenção, e devolve a encomenda
   * que já existe com o meio que ela tem.
   */
  readonly meioPagamento?: MeioDePagamento | undefined;
  /**
   * A morada que o cliente deu (KAM-395). **Fora do rascunho**, como o meio: não muda o que se
   * compra nem o preço, que é da zona. Só com uma entrega com zona.
   */
  readonly moradaId?: string | undefined;
  /** O `cart_id` que o botão citou, para confronto por re-derivação. Opcional. */
  readonly cartId?: string;
}

/** O facto do critério 8. É uma **resposta**, nunca um bloqueio. */
export interface PedidoPorPagar {
  readonly orderId: string;
  readonly numeroPublico: string;
  readonly estado: OrderState;
  readonly totalMinor: bigint;
  readonly currency: string;
  readonly criadoAt: string;
}

/** O que a criação devolve. */
export interface EncomendaCriada {
  readonly orderId: string;
  readonly numeroPublico: string;
  readonly estado: OrderState;
  readonly version: number;
  /** As linhas, sem a entrega. Os três somam: `subtotalMinor + entregaMinor = totalMinor`. */
  readonly subtotalMinor: bigint;
  readonly entregaMinor: bigint;
  /** A zona, com o nome que tinha quando a encomenda nasceu. `null` sem zona. */
  readonly entregaZona: { readonly id: string; readonly nome: string } | null;
  /** Onde e a partir de quando se levanta, lido agora (KAM-397). `null` sem ponto. */
  readonly levantamento: PontoEscolhido | null;
  /** O meio de pagamento **da encomenda**, que numa repetição pode não ser o do pedido. */
  readonly meioPagamento: string | null;
  readonly totalMinor: bigint;
  readonly currency: string;
  readonly confirmacaoDono: ConfirmacaoDoDono;
  /** KAM-432. Até quando a loja responde, em ISO UTC. Ausente se a encomenda não espera por ela. */
  readonly aprovacaoAte?: string;
  readonly linhas: readonly LinhaDaEncomenda[];
  /** `true` quando esta resposta repete uma criação anterior (critério 3). */
  readonly repeticao: boolean;
  /** O facto do critério 8, ou `null`. */
  readonly pedidoPorPagar: PedidoPorPagar | null;
}

/** O resultado, em duas formas. O `erro` é do domínio desta operação. */
export type ResultadoDaCriacao =
  | { readonly tipo: "ok"; readonly valor: EncomendaCriada }
  | RecusaDaCriacao;

/** Um código, e o que falta à entrega (KAM-396), ao levantamento (KAM-397) ou ao meio de pagamento (KAM-400). */
export interface RecusaDaCriacao {
  readonly tipo: "erro";
  readonly erro: ErroDaCriacao;
  readonly entrega?: RecusaDaEntrega;
  readonly levantamento?: FaltaDoLevantamento;
  readonly meio?: FaltaDoMeio;
  /** KAM-395: a entrega não tem para onde ir. */
  readonly morada?: RecusaDaMorada;
}

/** A entrega sem morada que sirva. Quem fala com o cliente volta a pedi-la. */
const SEM_MORADA: RecusaDaCriacao = {
  tipo: "erro",
  erro: "VALIDATION_ERROR",
  morada: { motivo: "morada_em_falta" },
};

/** Se a morada do pedido serve. Só lê: quem a prende, com as mesmas condições, é o `ligarMorada`. */
async function moradaServe(
  e: Encomendas,
  rascunho: RascunhoDoCarrinho,
  moradaId: string | undefined,
  exigida: boolean,
): Promise<boolean> {
  const { contactId, entregaZonaId: zonaId, entregaModo } = rascunho;
  if (moradaId === undefined) return !(exigida && entregaModo === "entrega");
  return exigida && zonaId !== undefined && (await moradaPronta(e, { moradaId, contactId, zonaId }));
}

function recusar(codigo: ErroDaCriacao): RecusaDaCriacao {
  return { tipo: "erro", erro: codigo };
}

/**
 * `true` se a recusa quer dizer «outra saga está a correr com esta chave».
 *
 * O `UPSTREAM_TIMEOUT` com `entrega` ou `levantamento` é outra coisa: a leitura das zonas ou
 * dos pontos passou o prazo, e ninguém está a criar a encomenda. Esperar por ela gastava os três segundos para nada.
 */
function outraEstaACorrer(recusa: RecusaDaCriacao): boolean {
  return recusa.erro === "UPSTREAM_TIMEOUT" && recusa.entrega === undefined && recusa.levantamento === undefined;
}

/**
 * Um erro da porta traduzido para o domínio desta operação.
 *
 * **Quatro dos cinco são o mesmo nome**, porque a porta já os importa do §3.27
 * (ver a nota do `ERROS_DA_CRIACAO`). O quinto — `NOT_IMPLEMENTED` — não é um
 * `tool_audit.error_code` e não pode sair daqui: ele descreve a ausência de uma
 * implementação, pára na API interna do COM e traduz-se para 501 (§3.39). Se
 * chegasse por esta função, chegaria de um módulo que diz não estar
 * implementado — e isso é um defeito de montagem, não uma recusa a mostrar ao
 * cliente, pelo que se levanta em vez de se mascarar num código de domínio.
 *
 * Escreve-se como um `switch` e não com um `as`: um `as` deixava um
 * `NOT_IMPLEMENTED` atravessar sem o `tsc` ver nada.
 *
 * **E agora são nove e não quatro**, pela emenda 1.59 do dicionário (KAM-178):
 * o `ERROS` da porta passou a ter os nove deste domínio, pelo que a tradução é
 * a identidade em nove casos e o `switch` cobre a lista inteira. **O `switch`
 * fica**, e é o que importa: ele é que faz o `tsc` recusar a lista no dia em que
 * um décimo-primeiro nome entrar na porta sem alguém decidir o que ele quer
 * dizer aqui.
 */
function doDominio(erroDaPorta: Erro): ErroDaCriacao {
  switch (erroDaPorta) {
    case "NOT_FOUND":
    case "VALIDATION_ERROR":
    case "TENANT_MISMATCH":
    case "PRICE_CHANGED":
    case "OUT_OF_STOCK":
    case "LIMIT_EXCEEDED":
    case "INTENT_REUSED_WITH_DIFFERENT_CONTENT":
    case "UPSTREAM_TIMEOUT":
    case "UPSTREAM_DOWN":
      return erroDaPorta;
    case "NOT_IMPLEMENTED":
      throw new Error(
        "o propose_cart devolveu NOT_IMPLEMENTED a partir do createOrder: " +
          "aquele codigo nao e um tool_audit.error_code e nao sai para um " +
          "cliente (dicionario 3.39). E defeito de montagem (KAM-046)",
      );
  }
}

/**
 * A autoridade do stock, injectada. **Ausente na Fase 0, e é dito.**
 *
 * O `OUT_OF_STOCK` do critério 6 pede uma autoridade que diga «já não há», e
 * essa autoridade é o Registo: a `offer_terms` do KAM-043 **não tem coluna de
 * quantidade** — o §5.4 põe o stock no Registo e dá àquela tabela o *modo* e o
 * instante da última conferência —, e o Registo externo da opção B não existe
 * (D3, opção C).
 *
 * Por isso a verificação é um *hook* e não uma consulta: a **passagem** do
 * código está implementada e medida (um *hook* que recusa devolve
 * `OUT_OF_STOCK` e não cria nada), e a **fonte** falta. Credor: o **KAM-045**,
 * que cria a `stock_reservations` e o `UPDATE … WHERE quantidade - reservada >=
 * :q` do §6.4, e o ticket que ligar o inventário do Registo.
 *
 * Sem *hook*, não se recusa — e isso é um *fail-open* consciente e não um
 * descuido: recusar tudo por não haver autoridade fechava o caminho da encomenda
 * em toda a Fase 0, e o que protege o cliente entretanto é o `stock_modo`
 * (`indicativo` diz «a confirmar» e `confirmar_dono` manda perguntar ao dono).
 *
 * **Recebe a transacção de quem pergunta, e lê nela** (KAM-452). Abrir outra pedia uma
 * segunda ligação com a primeira na mão, e dez criações assim paravam o COM inteiro.
 */
export type AutoridadeDeStock = (
  linhas: readonly LinhaDaEncomenda[],
  e: Encomendas,
) => Promise<boolean>;

/** O que o registo do serviço diz de uma entrega (KAM-396). `tentativa` é a repetição da T2. */
export type DesfechoDaEntrega = "zona_aceite" | "tentativa" | "morada_em_falta" | MotivoDaEntrega;

/** O mesmo, de um levantamento com ponto (KAM-397). */
export type DesfechoDoLevantamento = "ponto_aceite" | "tentativa" | MotivoDoLevantamento;

/** O que o `createOrder` recebe além do pedido. */
export interface MontagemDaCriacao {
  readonly abrir: AbrirTransaccao;
  readonly anel: AnelDoSegredo;
  /** Ver a `AutoridadeDeStock`. Ausente na Fase 0. */
  readonly stockDisponivel?: AutoridadeDeStock;
  /**
   * KAM-279: reservar na T2, com a encomenda (2A e 3A do KAM-277). **Desligado
   * por omissão**, e ligado só onde o caminho inteiro corre: em `staging`, pelo
   * `COM_RESERVA_NA_CRIACAO` do *compose*. Onde ninguém declara a quantidade
   * (5A: só o comando da loja de `staging` a escreve) nem consome a reserva (o
   * consumidor de pagamentos não corre), reservar recusava toda a oferta
   * `garantido` e prendia o stock do `indicativo` para sempre.
   */
  readonly reservarNaCriacao?: boolean;
  /**
   * KAM-396 (`COM_ZONAS_DE_ENTREGA`): uma entrega pede uma zona activa da loja, e a taxa
   * dela entra no total. **Desligado por omissão**, e então a entrega não tem taxa.
   */
  readonly zonasDeEntrega?: boolean;
  /**
   * KAM-395 (`COM_MORADA_DE_ENTREGA`): uma entrega pede a morada, e a encomenda não nasce sem
   * ela. **Desligado por omissão**, e então um pedido com morada é recusado.
   */
  readonly moradaDeEntrega?: boolean;
  /** O que aconteceu à entrega, para o registo do serviço. Sem zona nem destino. */
  readonly avisoDaEntrega?: (desfecho: DesfechoDaEntrega) => void;
  /**
   * KAM-397 (`COM_PONTOS_DE_LEVANTAMENTO`): a encomenda pode levar o ponto onde se levanta.
   * **Desligado por omissão**, e então um rascunho com ponto é recusado. Ligado, um rascunho
   * sem ele continua a criar: é o carrinho de quem confirmou antes de haver pontos.
   */
  readonly pontosDeLevantamento?: boolean;
  /** O que aconteceu ao levantamento, para o registo do serviço. */
  readonly avisoDoLevantamento?: (desfecho: DesfechoDoLevantamento) => void;
  /** KAM-400 (`COM_MEIOS_DE_PAGAMENTO`): os meios que a plataforma oferece. Vazio, não se escolhe. */
  readonly meiosOferecidos?: readonly MeioDePagamento[];
  /**
   * KAM-433 (`COM_SEGUNDA_PESSOA`): acima do limiar das duas pessoas, uma loja que não as tem
   * não vende pela conta manual. **Desligado por omissão.**
   */
  readonly segundaPessoa?: boolean;
  /** O meio com que a encomenda nasceu, ou porque foi recusado. Para o registo do serviço. */
  readonly avisoDoMeio?: (desfecho: "meio_aceite" | FaltaDoMeio["motivo"]) => void;
  /** KAM-398 (`KAMBA_REVISAO_DA_ENCOMENDA`): o prazo é o que a loja escolheu. Senão, 24 h. */
  readonly prazoDaLoja?: boolean;
  /**
   * KAM-432 (`COM_APROVACAO_DO_DONO`): a loja pode querer aceitar cada encomenda, e tem o prazo
   * dela para responder. **Desligado por omissão**: só espera o artigo «a confirmar com o dono»,
   * e quinze minutos.
   */
  readonly aprovacaoDaLoja?: boolean;
  /**
   * KAM-393: corre na T2, depois de a encomenda escrita e antes de confirmar. O que lançar
   * desfaz a encomenda.
   */
  readonly aoCriar?: (e: Encomendas, rascunho: RascunhoDoCarrinho, orderId: string) => Promise<void>;
  /** O relógio. Injectável para que a fronteira da janela seja um ensaio. */
  readonly agora?: () => Date;
  /** A espera. Injectável para que o ensaio do `em_curso` não durma 3 s. */
  readonly dormir?: (ms: number) => Promise<void>;
}

function dormirPorOmissao(ms: number): Promise<void> {
  return new Promise((resolver) => {
    setTimeout(resolver, ms);
  });
}

/**
 * Um recibo de `order_intents`, como a base o tem.
 *
 * **Exportado** porque o `decidirSobreRecibo` o tem na assinatura, e essa
 * função é pura de propósito: a decisão sobre um recibo que já existe mede-se
 * sem base de dados, e só a retoma precisa de uma.
 */
export interface Recibo {
  readonly intentKey: string;
  readonly draftHash: Buffer;
  readonly estado: "em_curso" | "concluida" | "falhada";
  readonly orderId: string | null;
  readonly criadoAt: Date;
}

function lerRecibo(linha: Readonly<Record<string, unknown>>): Recibo {
  const bruto = linha["draft_hash"];
  return {
    intentKey: String(linha["intent_key"]),
    draftHash: Buffer.isBuffer(bruto)
      ? bruto
      : Buffer.from(String(bruto ?? ""), "hex"),
    estado: String(linha["estado"]) as Recibo["estado"],
    orderId: linha["order_id"] === null ? null : String(linha["order_id"]),
    criadoAt:
      linha["criado_at"] instanceof Date
        ? (linha["criado_at"] as Date)
        : new Date(String(linha["criado_at"])),
  };
}

/** Lê o recibo de qualquer das chaves do anel. O mais recente primeiro. */
export async function lerRecibos(
  e: Encomendas,
  chaves: readonly string[],
): Promise<readonly Recibo[]> {
  const linhas = await e.repo.noTenant(SQL_LER_INTENCAO, [[...chaves]]);
  return linhas.map(lerRecibo);
}

/**
 * O facto do critério 8, ou `null`.
 *
 * **Nunca lança e nunca bloqueia.** O critério diz «nunca bloqueia em silêncio»,
 * e a forma de o cumprir é esta: a função devolve um facto, e quem chama
 * põe-no na resposta ao lado da encomenda que criou. O agente é que pergunta.
 */
export async function pedidoPorPagar(
  e: Encomendas,
  contactId: string,
  hash: Buffer,
  chaveActual: string,
  agora: Date,
): Promise<PedidoPorPagar | null> {
  const desde = new Date(
    agora.getTime() - MINUTOS_DO_PEDIDO_POR_PAGAR * 60_000,
  ).toISOString();
  const linhas = await e.repo.noTenant(SQL_PEDIDO_POR_PAGAR, [
    hash,
    contactId,
    desde,
    chaveActual,
  ]);
  const linha = linhas[0];
  if (linha === undefined) return null;
  return {
    orderId: String(linha["id"]),
    numeroPublico: String(linha["numero_publico"]),
    estado: String(linha["estado"]) as OrderState,
    totalMinor: BigInt(String(linha["total_minor"])),
    currency: String(linha["currency"]),
    criadoAt:
      linha["criado_at"] instanceof Date
        ? (linha["criado_at"] as Date).toISOString()
        : String(linha["criado_at"]),
  };
}

/** O SQLSTATE de um erro do *driver*, se ele tiver um. */
function sqlstateDe(erro: unknown): string | null {
  const codigo = (erro as { code?: unknown } | null)?.code;
  return typeof codigo === "string" ? codigo : null;
}

/**
 * A encomenda que **esta chave** já tem, ou `null`. Usada quando o `23505` chega.
 *
 * Lê pela `intent_key` e não pelo `order_id`, porque quando o `23505` chega não
 * se sabe o `order_id`: sabe-se a chave, que é o que a unicidade violada
 * compara.
 */
async function encomendaDaChave(
  e: Encomendas,
  chave: string,
  porPagar: PedidoPorPagar | null,
): Promise<EncomendaCriada | null> {
  const linhas = await e.repo.noTenant(SQL_ENCOMENDA_DA_CHAVE, [chave]);
  const linha = linhas[0];
  return linha === undefined ? null : await comoCriada(e, linha, porPagar);
}

/** Até quando a loja responde, enquanto a encomenda espera por ela (KAM-432). */
function aprovacaoPorDar(linha: Readonly<Record<string, unknown>>): { readonly aprovacaoAte?: string } {
  const ate = linha["confirmacao_dono_ate"] ?? null;
  const espera = linha["estado"] === "criada" && linha["confirmacao_dono"] === "pendente" && ate !== null;
  return espera ? { aprovacaoAte: new Date(ate as string | Date).toISOString() } : {};
}

/** A encomenda que um recibo `concluida` aponta, na forma da resposta. */
async function encomendaDoRecibo(
  e: Encomendas,
  orderId: string,
  porPagar: PedidoPorPagar | null,
): Promise<EncomendaCriada | null> {
  const linha = await lerEncomenda(e, orderId);
  return linha === null ? null : await comoCriada(e, linha, porPagar);
}

/**
 * Uma linha de `orders_mirror` na forma da resposta, com `repeticao: true`.
 *
 * **Um projector e não dois**: as duas releituras desta operação — pelo
 * `order_id` de um recibo `concluida` e pela `intent_key` depois de um `23505` —
 * devolvem a mesma forma, e escrevê-la duas vezes era duas fontes para o mesmo
 * mapeamento.
 */
async function comoCriada(
  e: Encomendas,
  linha: Readonly<Record<string, unknown>>,
  porPagar: PedidoPorPagar | null,
): Promise<EncomendaCriada> {
  const bruto = linha["lines_snapshot"];
  const snapshot = (
    typeof bruto === "string" ? JSON.parse(bruto) : (bruto ?? [])
  ) as readonly Record<string, unknown>[];
  const totalMinor = BigInt(String(linha["total_minor"]));
  const entregaMinor = BigInt(String(linha["entrega_minor"] ?? 0));
  const zonaId = linha["entrega_zona_id"] ?? null;
  return {
    orderId: String(linha["id"]),
    numeroPublico: String(linha["numero_publico"]),
    estado: String(linha["estado"]) as OrderState,
    version: Number(linha["version"]),
    subtotalMinor: totalMinor - entregaMinor,
    entregaMinor,
    entregaZona: zonaId === null ? null : { id: String(zonaId), nome: String(linha["entrega_zona_nome"]) },
    // A preparação conta da criação, e não desta repetição.
    levantamento: await pontoDaEncomenda(e, linha, new Date(linha["criado_at"] as Date | string)),
    meioPagamento: (linha["meio_pagamento"] ?? null) as string | null,
    totalMinor,
    currency: String(linha["currency"]),
    confirmacaoDono: String(linha["confirmacao_dono"]) as ConfirmacaoDoDono,
    ...aprovacaoPorDar(linha),
    linhas: snapshot.map((item) => ({
      sku: String(item["sku"]),
      nome: String(item["nome"] ?? ""),
      qty: Number(item["qty"]),
      precoMinor: BigInt(String(item["preco_minor"])),
      precoTipo: String(item["preco_tipo"]),
      origemPreco: String(item["origem_preco"]),
    })),
    repeticao: true,
    pedidoPorPagar: porPagar,
  };
}

/**
 * O que a fase 1 decidiu. Exactamente um dos três vale.
 *
 * O `nosso` leva a **chave operativa** e não só a proposta, e é por causa do
 * anel: quando o recibo que encontrámos está sob uma versão **anterior** do
 * segredo, é essa chave que a encomenda tem de levar — senão o espelho nasce com
 * uma `intent_key` que o recibo não conhece, e as duas barreiras do Contexto
 * deixam de falar da mesma intenção.
 */
type DesfechoDaFase1 =
  | {
      readonly tipo: "nosso";
      readonly proposta: Proposta;
      readonly chave: string;
    }
  | { readonly tipo: "repeticao"; readonly orderId: string }
  | RecusaDaCriacao;

/** O que a revalidação deu: a proposta de agora, ou a recusa. */
type Revalidacao =
  | { readonly tipo: "ok"; readonly proposta: Proposta }
  | RecusaDaCriacao;

/**
 * O recibo que já decide este pedido, ou `null` se nenhum decide (KAM-451).
 *
 * Decide um `concluida` (a encomenda existe), um `em_curso` recente (está a nascer, e
 * espera-se) e um de outro rascunho. **Não decide** o que se retoma: esse volta a criar, e
 * criar pede o preço e o stock de agora. Lê todas as versões do anel e não só a mais
 * recente: com dois recibos, quem vale é a encomenda que existe.
 */
async function decididoPorRecibo(
  e: Encomendas,
  chaves: readonly string[],
  hash: Buffer,
  agora: Date,
): Promise<DesfechoDaFase1 | null> {
  let primeiro: DesfechoDaFase1 | null = null;
  for (const recibo of await lerRecibos(e, chaves)) {
    const decidido = decidirSobreRecibo(recibo, hash, agora);
    if (decidido.tipo === "repeticao") return decidido;
    if (decidido.tipo !== "retomar") primeiro ??= decidido;
  }
  return primeiro;
}

/** KAM-433: o meio pede duas pessoas que a loja não tem. Com outro meio activo, diz qual. */
async function recusaSemQuemConfirme(
  e: Encomendas,
  m: MontagemDaCriacao,
  pedido: PedidoDeCriacao,
  totalMinor: bigint,
): Promise<RecusaDaCriacao | null> {
  const { meioPagamento, rascunho } = pedido;
  const escolha =
    meioPagamento === undefined ? null : await meiosActivos(e, m.meiosOferecidos ?? [], rascunho.entregaModo);
  const meios = await meiosComQuemConfirme(e, rascunho.contactId, totalMinor, escolha);
  if (meios === "sem_quem_confirme") return { tipo: "erro", erro: "LIMIT_EXCEEDED" };
  if (meioPagamento === undefined || meios.includes(meioPagamento)) return null;
  return recusaDoMeio("meio_inactivo", meios);
}

/**
 * Não cabe no limite da loja. Se ela aceita pagamento ao receber, é esse que se diz (KAM-676): quem fala com o cliente propõe
 * outra vez, já só com os que servem. Sem nenhum, `LIMIT_EXCEEDED`, e o cliente fala com um colega.
 */
async function recusaDoLimite(
  e: Encomendas,
  oferecidos: readonly MeioDePagamento[],
  entregaModo: string,
  meio: MeioDePagamento | undefined,
  totalMinor: bigint,
): Promise<RecusaDaCriacao> {
  if (meio !== undefined && !pagaAoReceber(meio)) {
    const aoReceber = (await meiosActivos(e, oferecidos, entregaModo)).filter(pagaAoReceber);
    const [primeiro] = aoReceber;
    if (primeiro !== undefined && (await cabeNoTecto(e, totalMinor, { meio: primeiro }))) return recusaDoMeio("meio_inactivo", aoReceber);
  }
  return { tipo: "erro", erro: "LIMIT_EXCEEDED" };
}

/** Preço, entrega, stock e tecto de agora (critério 6). Só lê. */
async function revalidar(
  e: Encomendas,
  m: MontagemDaCriacao,
  pedido: PedidoDeCriacao,
  agora: Date,
): Promise<Revalidacao> {
  const proposta = await proposeCart(e, m.anel, pedido.rascunho, agora);
  if (proposta.tipo === "erro") {
    return { tipo: "erro", erro: doDominio(proposta.erro) };
  }
  // KAM-396. Antes do total: com a taxa mudada, o que o cliente tem de saber é que foi ela.
  const taxa = await taxaAceite(e, pedido.rascunho, m.zonasDeEntrega === true, pedido.entregaEsperadaMinor);
  if (taxa.tipo === "erro") return taxa;
  const valor = comEntrega(proposta.valor, taxa.taxa);
  // KAM-395. Para onde vai?
  if (!(await moradaServe(e, pedido.rascunho, pedido.moradaId, m.moradaDeEntrega === true))) return SEM_MORADA;
  // KAM-397. O ponto que o cliente escolheu ainda serve?
  if (pedido.rascunho.levantamentoPontoId !== undefined) {
    // Desligada depois do resumo: com o motivo, quem chama propõe outra vez, já sem o ponto.
    if (m.pontosDeLevantamento !== true) return recusaDoLevantamento({ motivo: "ponto_indisponivel", pontos: [] });
    const ponto = await pontoDoRascunho(e, pedido.rascunho, agora);
    if (semPonto(ponto)) return recusaDoLevantamento(ponto);
  }
  if (pedido.meioPagamento !== undefined) {
    const recusa = await conferirMeio(e, m.meiosOferecidos ?? [], pedido.rascunho.entregaModo, pedido.meioPagamento);
    if (recusa !== null) return recusa;
  }

  // O critério 6: «mudança devolve `PRICE_CHANGED` … e não cria».
  if (valor.totalMinor !== pedido.totalEsperadoMinor) {
    return { tipo: "erro", erro: "PRICE_CHANGED" };
  }

  if (m.stockDisponivel !== undefined) {
    const disponivel = await m.stockDisponivel(valor.linhas, e);
    if (!disponivel) return { tipo: "erro", erro: "OUT_OF_STOCK" };
  }

  // O tecto do tenant: «total acima do limite do tenant devolve `LIMIT_EXCEEDED`». É o da
  // cobrança, e não só o do plano (KAM-439): ver o `tecto.ts`.
  if (valor.totalMinor > BigInt(Number.MAX_SAFE_INTEGER)) {
    return { tipo: "erro", erro: "VALIDATION_ERROR" };
  }
  if (!(await cabeNoTecto(e, valor.totalMinor, { meio: pedido.meioPagamento ?? null, contactId: pedido.rascunho.contactId }))) {
    return await recusaDoLimite(e, m.meiosOferecidos ?? [], pedido.rascunho.entregaModo, pedido.meioPagamento, valor.totalMinor);
  }
  if (m.segundaPessoa === true) {
    const recusa = await recusaSemQuemConfirme(e, m, pedido, valor.totalMinor);
    if (recusa !== null) return recusa;
  }
  return { tipo: "ok", proposta: valor };
}

/**
 * O recibo, e só se ele não decidir é que se revalida (KAM-451).
 *
 * Uma recusa relê o recibo: a primeira volta pode ter confirmado entre a leitura e a
 * medição, e então quem gastou o stock foi ela. A reserva confirma com o recibo já escrito,
 * pelo que quem a vê também o vê. Só as recusas pagam a segunda leitura.
 *
 * **Fica uma janela**, anterior a isto: o recibo retomado guarda o `criado_at` antigo, que a
 * `kamba_app` não pode escrever (revisão `0030`), e com mais de dois minutos lê-se como
 * abandonado. Se o preço ou o tecto mudarem nesse instante, recusa-se com a encomenda a nascer.
 */
async function decidirOuRevalidar(
  e: Encomendas,
  m: MontagemDaCriacao,
  pedido: PedidoDeCriacao,
  chaves: readonly string[],
  hash: Buffer,
  agora: Date,
): Promise<Revalidacao | DesfechoDaFase1> {
  const decidido = await decididoPorRecibo(e, chaves, hash, agora);
  if (decidido !== null) return decidido;
  const revalidado = await revalidar(e, m, pedido, agora);
  if (revalidado.tipo === "ok") return revalidado;
  return (await decididoPorRecibo(e, chaves, hash, agora)) ?? revalidado;
}

/**
 * A fase 1 do §6.3: lê o recibo, revalida, e **só então** o reserva.
 *
 * Corre inteira numa transacção que confirma antes de a fase 2 começar, e é essa
 * confirmação que torna o `em_curso` observável. Ver a nota do módulo.
 *
 * ## A ordem mudou, e a razão é que a antiga fechava o carrinho por dois minutos
 *
 * A primeira versão reservava o recibo **primeiro** e revalidava depois. O
 * `comTenant` **confirma** quando o trabalho devolve um valor e só desfaz num
 * `throw` (`packages/core-ts/src/tenant_guard/index.ts`), pelo que toda a recusa
 * posterior ao `INSERT` — `PRICE_CHANGED`, `LIMIT_EXCEEDED`, `OUT_OF_STOCK`, o
 * `VALIDATION_ERROR` do `cart_id` — **confirmava** um recibo `em_curso` e
 * devolvia o erro.
 *
 * O que isso fazia, medido: um preço que muda não muda nenhuma das quatro partes
 * da chave nem as linhas do rascunho, pelo que o cliente que aceita o preço novo
 * volta com a **mesma** `intent_key` e o **mesmo** `draft_hash`, encontra o
 * recibo `em_curso` recente, espera três segundos e recebe `UPSTREAM_TIMEOUT`.
 * O caminho normal do critério 6 ficava fechado dois minutos depois de uma
 * recusa legítima, e cada recusa deixava um recibo órfão que ninguém limpa —
 * porque um recibo sem encomenda não é nenhum dos cinco tipos de divergência do
 * §10.3. Achado da revisão adversarial.
 *
 * A correcção é a ordem: **nada se escreve antes de a decisão estar tomada**. As
 * duas leituras que a revalidação paga (os termos e a cotação) são `SELECT`, e
 * N concorrentes pagam-nas N vezes — é o preço de uma recusa não deixar rasto, e
 * é mais barato do que um carrinho envenenado.
 *
 * ## O recibo lê-se **antes** de revalidar (KAM-451)
 *
 * Se a resposta da primeira volta se perde, o AGR repete o mesmo pedido, e a
 * revalidação recusava-o por causa da própria encomenda: `OUT_OF_STOCK` da
 * reserva dela, ou `PRICE_CHANGED` se o preço mudou entretanto. Para o AGR são
 * respostas definitivas, e ao preço mudado ele propõe um carrinho novo: o cliente
 * confirmava e ficava com duas. Ler primeiro não reabre o defeito de cima, porque
 * continua a não se escrever nada antes de decidir.
 *
 * ## O anel procura-se **antes** do `INSERT`, e só quando há anel
 *
 * O `INSERT … ON CONFLICT (tenant_id, intent_key) DO NOTHING` desempata pela
 * chave **actual**: um recibo derivado com a versão anterior do segredo não
 * gera conflito nenhum, a saga ganha, e nasce uma **segunda** encomenda para o
 * mesmo rascunho — a unicidade da revisão `0030` não junta o que a derivação
 * separou. Medido: duas linhas em `orders_mirror`, e o `SQL_LER_INTENCAO` nunca
 * corrido. Era o anel a ser código morto na saga, com a propriedade contrária
 * escrita no §3.44 do dicionário e no inventário de segredos.
 *
 * Por isso, quando o anel tem mais do que uma versão, procura-se o recibo pelas
 * **antigas** antes de inserir pela actual. Com uma versão só, quem serializa é o
 * `INSERT`, e a leitura do recibo que a precede não decide a corrida.
 *
 * A janela que fica é a da própria rotação: dois chamadores concorrentes podem
 * os dois ler o recibo antigo, e aí o que os separa é o estado dele (um replay,
 * ou uma espera, ou o `UPDATE` condicional da retoma). É estreita por construção
 * e está dita.
 */
export async function reservarIntencao(
  e: Encomendas,
  m: MontagemDaCriacao,
  pedido: PedidoDeCriacao,
  chaves: readonly string[],
  hash: Buffer,
  agora: Date,
): Promise<DesfechoDaFase1> {
  const chaveActual = chaves[0] as string;

  // **Pelo `cartIdValido` e não por `!==`**, e são duas diferenças: ele
  // compara em tempo constante — o candidato vem de fora, e uma comparação
  // que sai no primeiro caractere diferente mede quantos acertou — e conhece
  // as **duas** versões do anel, pelo que um `cart_id` emitido antes de uma
  // rotação continua a valer. A primeira versão fazia
  // `pedido.cartId !== valor.cartId`, que não tem nenhuma das duas; achado da
  // revisão adversarial, que notou também que a caixa 5 do DoD afirmava o
  // contrário do que o código fazia.
  //
  // Antes do recibo, para que uma repetição também tenha de o citar.
  if (
    pedido.cartId !== undefined &&
    !cartIdValido(
      m.anel,
      {
        tenantId: e.ctx.tenantId,
        contactId: pedido.rascunho.contactId,
        draftId: pedido.rascunho.draftId,
        draftVersion: pedido.rascunho.draftVersion,
      },
      pedido.cartId,
    )
  ) {
    return { tipo: "erro", erro: "VALIDATION_ERROR" };
  }

  // --------------------- 1. o recibo, e só depois revalidar; nada se escreve

  const revalidado = await decidirOuRevalidar(e, m, pedido, chaves, hash, agora);
  if (revalidado.tipo !== "ok") return revalidado;
  const valor = revalidado.proposta;

  // ----------------------------- 2. o anel: há recibo sob uma versão anterior?

  if (chaves.length > 1) {
    const antigo = (await lerRecibos(e, chaves.slice(1)))[0];
    if (antigo !== undefined) {
      return await sobreReciboExistente(e, antigo, valor, hash, agora);
    }
  }

  // --------------------------------------------- 3. reservar o recibo, e só aqui

  const inseridas = await e.repo.inserirNoTenant({
    tabela: TABELA_DAS_INTENCOES,
    valores: { intent_key: chaveActual, draft_hash: hash },
    sufixo:
      "ON CONFLICT (tenant_id, intent_key) DO NOTHING " +
      "RETURNING intent_key, draft_hash, estado, order_id, criado_at",
  });
  if (inseridas.length > 0) {
    return { tipo: "nosso", proposta: valor, chave: chaveActual };
  }

  const recibo = (await lerRecibos(e, chaves))[0];
  if (recibo === undefined) {
    // O `INSERT` não escreveu e não há recibo: só sobra a linha ter sido
    // apagada entre as duas instruções (a retenção do KAM-071 corre como
    // `kamba_batch`). Reler outra vez era um laço; quem chama repete.
    return { tipo: "erro", erro: "UPSTREAM_DOWN" };
  }
  return await sobreReciboExistente(e, recibo, valor, hash, agora);
}

/**
 * O que fazer com um recibo que já existe: decidir e, se for de retomar, retomar.
 *
 * A decisão é pura (`decidirSobreRecibo`) e a retoma é uma escrita, pelo que
 * ficam separadas: a primeira mede-se sem base de dados e a segunda é que precisa
 * de uma.
 */
async function sobreReciboExistente(
  e: Encomendas,
  recibo: Recibo,
  proposta: Proposta,
  hash: Buffer,
  agora: Date,
): Promise<DesfechoDaFase1> {
  const decidido = decidirSobreRecibo(recibo, hash, agora);
  if (decidido.tipo !== "retomar") return decidido;

  // **São duas instruções e não uma**, e cada uma tem o estado esperado no
  // predicado: de N concorrentes passa uma em cada passo. Um `em_curso`
  // abandonado fecha-se primeiro (`em_curso` + velho → `falhada`), e só um
  // `falhada` se reabre — que é a letra do critério 5, «é retomada **ou**
  // marcada `falhada`».
  if (recibo.estado === "em_curso") {
    const falhadas = await e.repo.noTenant(SQL_FALHAR_INTENCAO, [
      recibo.intentKey,
      new Date(agora.getTime() - MINUTOS_PARA_RETOMAR * 60_000).toISOString(),
    ]);
    if (falhadas.length === 0) {
      // Outro fechou-a entretanto. Não se insiste: o estado dele é que vale.
      return { tipo: "erro", erro: "UPSTREAM_TIMEOUT" };
    }
  }
  const retomadas = await e.repo.noTenant(SQL_RETOMAR_INTENCAO, [
    recibo.intentKey,
  ]);
  if (retomadas.length === 0) return { tipo: "erro", erro: "UPSTREAM_TIMEOUT" };
  // A chave operativa é a **do recibo**: com o anel a rodar, a encomenda tem de
  // nascer com a `intent_key` que ele conhece.
  return { tipo: "nosso", proposta, chave: recibo.intentKey };
}

/**
 * O que um recibo que já existe manda fazer. **Função pura**, e por isso medível.
 *
 * Os quatro casos da tabela da nota do módulo, mais um quinto resultado que a
 * tabela não tem porque não é um desfecho: `retomar` quer dizer «é teu, reabre-o»,
 * e quem o faz é quem chama, porque reabrir é escrever.
 *
 * **O `draft_hash` compara-se primeiro**, antes do estado: um recibo `em_curso`
 * com conteúdo diferente não é uma saga a correr para este pedido, e esperar por
 * ela três segundos era esperar pelo trabalho de outro rascunho para depois
 * recusar de qualquer forma (critério 4).
 */
export function decidirSobreRecibo(
  recibo: Recibo,
  hash: Buffer,
  agora: Date,
): DesfechoDaFase1 | { readonly tipo: "retomar" } {
  if (!mesmoDraftHash(recibo.draftHash, hash)) {
    return { tipo: "erro", erro: "INTENT_REUSED_WITH_DIFFERENT_CONTENT" };
  }
  if (recibo.estado === "concluida" && recibo.orderId !== null) {
    return { tipo: "repeticao", orderId: recibo.orderId };
  }
  if (recibo.estado === "em_curso") {
    const idade = agora.getTime() - recibo.criadoAt.getTime();
    if (idade <= MINUTOS_PARA_RETOMAR * 60_000) {
      // Recente: é outra saga a correr. O caminho é esperar, e esse corre
      // **fora** desta transacção — ver o `esperarPorOutra`.
      return { tipo: "erro", erro: "UPSTREAM_TIMEOUT" };
    }
  }
  return { tipo: "retomar" };
}

/** A recusa da fase 2 antes de escrever: o recibo fecha-se `falhada`, e o cliente pode repetir já. */
async function desistir(
  e: Encomendas,
  chaveActual: string,
  recusa: RecusaDaCriacao,
  porPagar: PedidoPorPagar | null,
): Promise<ResultadoDaCriacao> {
  const falhadas = await e.repo.noTenant(SQL_FALHAR_INTENCAO_SEM_STOCK, [chaveActual]);
  // O recibo já não estava em curso: outra saga fechou-o, e a encomenda dela é a resposta.
  const existente = falhadas.length === 0 ? await encomendaDaChave(e, chaveActual, porPagar) : null;
  return existente === null ? recusa : { tipo: "ok", valor: existente };
}

/**
 * A fase 2 do §6.3: escreve o espelho, emite `order.created` e fecha o recibo.
 *
 * Os três entram na **mesma** transacção, e é o que faz do outbox um outbox: a
 * `registar` do `mirror.ts` emite o evento na transacção de quem chama, e o
 * recibo só diz `concluida` se a encomenda existir — o
 * `order_intents_concluida_exige_encomenda_ck` da revisão `0030` impõe os dois
 * lados ao mesmo tempo.
 *
 * **O `confirmacao_dono` entra no `INSERT` e não num `UPDATE` a seguir** (critério
 * 7): a encomenda nasce `criada` com `pendente` quando alguma linha é
 * `confirmar_dono`, e nasce `nao_aplicavel` quando não é. Num `UPDATE` a seguir
 * havia um instante em que a encomenda estava `criada` com `nao_aplicavel` — e
 * quem a lesse nesse instante concluía que podia emitir referência.
 */
export async function concluirIntencao(
  e: Encomendas,
  chaveActual: string,
  proposta: Proposta,
  rascunho: RascunhoDoCarrinho,
  porPagar: PedidoPorPagar | null,
  reservar = false,
  agora: Date = new Date(),
  meio?: { readonly escolhido: MeioDePagamento | undefined; readonly oferecidos: readonly MeioDePagamento[] },
  prazoDaLoja = false,
  morada?: { readonly id: string | undefined; readonly exigida: boolean },
  aprovacaoDaLoja = false,
): Promise<ResultadoDaCriacao> {
  // KAM-432: o prazo lê-se nesta transacção, e fica gravado na encomenda.
  const ate = aprovacaoDaLoja ? await prazoDaAprovacao(e, proposta.exigeConfirmacaoDoDono, agora) : null;
  const confirmacao: ConfirmacaoDoDono = proposta.exigeConfirmacaoDoDono || ate !== null
    ? "pendente"
    : "nao_aplicavel";

  // **KAM-396: a zona relê-se aqui**, na transacção que escreve. Entre as duas o dono pode
  // desligá-la ou mudar-lhe o preço, e o cliente aceitou outro: não se cria, e o recibo
  // fecha-se `falhada` para que a nova aceitação possa seguir já.
  if (proposta.entrega !== null) {
    const taxa = await taxaAceite(e, rascunho, true, proposta.entrega.precoMinor);
    if (taxa.tipo === "erro") return await desistir(e, chaveActual, taxa, porPagar);
  }
  // **KAM-395: a morada também.** Sem a trancar: ver o `SQL_MORADA_PRONTA`.
  if (!(await moradaServe(e, rascunho, morada?.id, morada?.exigida === true))) {
    return await desistir(e, chaveActual, SEM_MORADA, porPagar);
  }
  // **KAM-397: o ponto também**, e é esta leitura que dá o horário que a confirmação mostra.
  let levantamento: PontoEscolhido | null = null;
  if (rascunho.levantamentoPontoId !== undefined) {
    const ponto = await pontoDoRascunho(e, rascunho, agora);
    if (semPonto(ponto)) return await desistir(e, chaveActual, recusaDoLevantamento(ponto), porPagar);
    levantamento = ponto;
  }
  // **KAM-400: o meio também.** O dono pode desligá-lo entre as duas transacções.
  if (meio?.escolhido !== undefined) {
    const recusa = await conferirMeio(e, meio.oferecidos, rascunho.entregaModo, meio.escolhido);
    if (recusa !== null) return await desistir(e, chaveActual, recusa, porPagar);
  }
  // **KAM-676: e o limite, com a loja trancada até ao fim desta transacção.** Duas compras ao mesmo tempo liam ambas o mesmo
  // espaço na primeira fase; aqui a segunda espera, e já vê a encomenda da outra.
  const escolhido = meio?.escolhido ?? null;
  if (!(await cabeNaConfianca(e, proposta.totalMinor, { meio: escolhido, contactId: rascunho.contactId, trancar: true }))) {
    const recusa = await recusaDoLimite(e, meio?.oferecidos ?? [], rascunho.entregaModo, meio?.escolhido, proposta.totalMinor);
    return await desistir(e, chaveActual, recusa, porPagar);
  }

  // shortcut: o prazo é o de agora, e não se compara com o que o resumo mostrou. Se a loja o
  // mudar entre as duas coisas vale o novo, que o cliente lê na mensagem do pagamento.
  // Revê-se se uma loja mudar os prazos com frequência.
  const minutos = prazoDaLoja ? await prazoDaEncomenda(e, meio?.escolhido ?? null) : PRAZO_DE_OMISSAO_MIN;

  // **KAM-279 (2A e 3A do KAM-277): a encomenda e a reserva nascem juntas, ou
  // nenhuma.** O *savepoint* abre antes da encomenda e fecha depois da reserva:
  // sem stock, desfaz-se a encomenda, o `order.created` do *outbox* e as linhas
  // já reservadas, e o recibo fecha-se `falhada` **nesta** transacção — senão
  // ficava `em_curso` e o cliente esperava dois minutos para poder repetir.
  await e.emitir.query(SQL_ABRIR_CRIACAO);
  let estado;
  try {
    estado = await registar(e, {
      intentKey: chaveActual,
      contactId: rascunho.contactId,
      totalMinor: proposta.totalMinor,
      currency: proposta.currency,
      entregaModo: rascunho.entregaModo,
      entrega: proposta.entrega,
      levantamento,
      meioPagamento: meio?.escolhido ?? null,
      prazoReservaMin: prazoAGravar(minutos),
      linhas: proposta.linhas.map((linha) => ({
        sku: linha.sku,
        nome: linha.nome,
        qty: linha.qty,
        precoMinor: linha.precoMinor,
        precoTipo: linha.precoTipo,
        origemPreco: linha.origemPreco,
      })),
      confirmacaoDono: confirmacao,
      confirmacaoDonoAte: ate,
    });
  } catch (erro) {
    // **O `23505` da `orders_mirror_intent_uq` é a resposta, não uma avaria.**
    //
    // Chega aqui quando duas sagas correram para a mesma chave, e isso é
    // alcançável: o `UPDATE_DA_APP_EM_INTENCOES` da revisão `0030` não dá o
    // `criado_at` ao `kamba_app`, pelo que um recibo retomado continua a parecer
    // velho e um segundo chamador pode falhá-lo e retomá-lo por cima de uma saga
    // viva. Quem os separa é a unicidade da base — que é a «segunda barreira
    // independente» que o Contexto do bloco nomeia —, e sem este `catch` ela
    // chegava como **excepção**, fora do `Resultado` que a operação promete:
    // numa operação de classe `money`, um 500 em vez da encomenda que existe.
    //
    // Achado da revisão adversarial. O que ele apanhou não foi a corrida — essa
    // está travada —, foi a **forma** com que o travão chega.
    if (sqlstateDe(erro) !== SQLSTATE_UNICIDADE) throw erro;
    // O `23505` abortou o que corria desde o *savepoint*; sem voltar a ele, a
    // leitura seguinte morria com `25P02` (transacção abortada).
    await e.emitir.query(SQL_DESFAZER_CRIACAO);
    const existente = await encomendaDaChave(e, chaveActual, porPagar);
    if (existente === null) throw erro;
    return { tipo: "ok", valor: existente };
  }

  // A reserva, **só** quando a encomenda não espera pelo dono: o critério 7 do
  // KAM-046 deixa essa «sem referência nem reserva», e quem a reserva é a resposta
  // da loja (`../aprovacao/decidir.ts`, KAM-432). Provisória: o prazo fixa-o o
  // `payment.reference_issued`, no consumidor de pagamentos (`fixarPrazo`).
  // Até lá vive **o prazo da encomenda + 15 min** (24 h por omissão, KAM-398) e não
  // dois minutos (KAM-289, 2A): a
  // referência nasce por evento e pode nascer tarde, e quem liberta uma
  // encomenda sem cobrança é o cancelamento por prazo (`./sem_referencia.ts`),
  // com a tranca que o serviço de pagamentos também toma.
  // Uma oferta `garantido` sem quantidade declarada recusa no `SQL_RESERVAR`,
  // e é o `OUT_OF_STOCK` da 3A.
  if (reservar && confirmacao === "nao_aplicavel") {
    const reservada = await reserveStock(
      {
        repo: e.repo,
        ...(e.agora === undefined ? {} : { agora: e.agora }),
        aoBaixar: (sku, disponivel) => emitirStockBaixo(e.emitir, e.ctx.tenantId, sku, disponivel),
      },
      {
        orderId: estado.orderId,
        linhas: proposta.linhas.map((linha, indice) => ({ lineNo: indice, sku: linha.sku, qty: linha.qty })),
        ttlMs: TTL_OMISSAO_MS,
        provisoria: true,
        prazoProvisorioMs: prazoProvisorioMs(minutos),
      },
    );
    if (reservada.tipo === "erro") {
      await e.emitir.query(SQL_DESFAZER_CRIACAO);
      await e.repo.noTenant(SQL_FALHAR_INTENCAO_SEM_STOCK, [chaveActual]);
      return recusar(doDominio(reservada.erro));
    }
  }
  // KAM-395. Entre a leitura e aqui o cliente pode ter mudado de zona: sem morada, não nasce.
  if (morada?.id !== undefined) {
    const pedida = { moradaId: morada.id, contactId: rascunho.contactId, zonaId: rascunho.entregaZonaId ?? "" };
    if (!(await ligarMorada(e, pedida, estado.orderId))) {
      await e.emitir.query(SQL_DESFAZER_CRIACAO);
      return await desistir(e, chaveActual, SEM_MORADA, porPagar);
    }
  }
  await e.emitir.query(SQL_FECHAR_CRIACAO);

  const fechadas = await e.repo.noTenant(SQL_CONCLUIR_INTENCAO, [
    chaveActual,
    estado.orderId,
  ]);
  if (fechadas.length === 0) {
    // O recibo não estava `em_curso`: outra saga fechou-o entre a fase 1 e a
    // fase 2. **Levanta**, e não devolve um erro: a encomenda que acabámos de
    // escrever nesta transacção ficaria órfã de recibo, e o que tem de acontecer
    // é a transacção reverter inteira — é exactamente o que a reconciliação do
    // §10.3 existe para não ter de limpar.
    throw new Error(
      `platform.order_intents nao fechou o recibo ${chaveActual}: a saga ` +
        "escreveu o espelho e o recibo nao estava em_curso, pelo que outra " +
        "fechou-o entretanto. A transaccao reverte inteira, por desenho " +
        "(KAM-046, criterio 3; docs/tecnica/03 secao 6.3)",
    );
  }

  return {
    tipo: "ok",
    valor: {
      orderId: estado.orderId,
      numeroPublico: estado.numeroPublico,
      estado: estado.estado,
      version: estado.version,
      subtotalMinor: proposta.subtotalMinor,
      entregaMinor: proposta.entrega?.precoMinor ?? 0n,
      entregaZona:
        proposta.entrega === null ? null : { id: proposta.entrega.zonaId, nome: proposta.entrega.zonaNome },
      levantamento,
      meioPagamento: meio?.escolhido ?? null,
      totalMinor: estado.totalMinor,
      currency: estado.currency,
      confirmacaoDono: confirmacao,
      ...(ate === null ? {} : { aprovacaoAte: ate.toISOString() }),
      linhas: proposta.linhas.map((linha) => ({
        sku: linha.sku,
        nome: linha.nome,
        qty: linha.qty,
        precoMinor: linha.precoMinor,
        precoTipo: linha.precoTipo,
        origemPreco: linha.origemPreco,
      })),
      repeticao: false,
      pedidoPorPagar: porPagar,
    },
  };
}

/**
 * Espera que a saga de outro feche, e devolve a encomenda dela.
 *
 * O «poll ≤ 3 s» do §6.3, e corre **fora** de transacção: cada leitura é a sua
 * própria transacção, porque sob `READ COMMITTED` uma transacção aberta vê o
 * mesmo recibo quantas vezes o leia — o `em_curso` nunca mudava, e o laço gastava
 * três segundos a ler uma fotografia.
 */
async function esperarPorOutra(
  m: MontagemDaCriacao,
  pedido: PedidoDeCriacao,
  chaves: readonly string[],
  hash: Buffer,
): Promise<ResultadoDaCriacao> {
  const dormir = m.dormir ?? dormirPorOmissao;
  const relogio = m.agora ?? (() => new Date());
  const chaveActual = chaves[0] as string;
  const limite = relogio().getTime() + TECTO_DE_ESPERA_MS;
  // **O laço tem um tecto de iterações e não só de tempo**, e não é zelo: a
  // saída pelo relógio depende de um relógio **injectado**, e um que não ande
  // deixa este laço sem saída nenhuma. Medido: um ensaio com `agora` fixo e
  // `dormir` que não avança pendurou a suite do COM inteira. Em produção o
  // relógio anda e é o tempo que decide; isto é a barreira para quando não
  // anda, e o tecto é generoso (o dobro das leituras que cabem na janela) para
  // nunca cortar antes do tempo.
  const tecto = Math.ceil(TECTO_DE_ESPERA_MS / INTERVALO_DE_ESPERA_MS) * 2;
  for (let volta = 0; volta < tecto; volta += 1) {
    await dormir(INTERVALO_DE_ESPERA_MS);
    const desfecho = await m.abrir<ResultadoDaCriacao | null>(async (e) => {
      // A saga de que se espera pode ter acabado em `falhada`, sem stock: então a recusa
      // é a de agora, e não se gasta o resto da espera para dizer «não sei».
      const visto = await decidirOuRevalidar(e, m, pedido, chaves, hash, relogio());
      if (visto.tipo === "erro") {
        return outraEstaACorrer(visto) ? null : visto;
      }
      if (visto.tipo !== "repeticao") return null;
      // O facto do critério 8 vale também aqui, e aponta para **outra**
      // encomenda: o `$5` exclui esta chave, pelo que o que ele devolve é um
      // pedido anterior do mesmo contacto com o mesmo rascunho — que é
      // exactamente a pergunta que o agente tem de fazer.
      const porPagar = await pedidoPorPagar(
        e,
        pedido.rascunho.contactId,
        hash,
        chaveActual,
        relogio(),
      );
      const encomenda = await encomendaDoRecibo(e, visto.orderId, porPagar);
      if (encomenda === null) return recusar("UPSTREAM_DOWN");
      return { tipo: "ok", valor: encomenda };
    });
    if (desfecho !== null) return desfecho;
    if (relogio().getTime() >= limite) break;
  }
  // **`UPSTREAM_TIMEOUT` sem criar nada**, que é a letra do critério 5 do
  // KAM-029 para a barreira do outro lado e a única resposta honesta aqui:
  // criar uma segunda encomenda porque a primeira demora era duplicar
  // exactamente o que esta chave existe para impedir.
  return recusar("UPSTREAM_TIMEOUT");
}

/**
 * `createOrder`: a *saga* do §6.3, idempotente por `intent_key`.
 *
 * Ver a nota do módulo para as duas transacções, para a razão de o
 * `ON CONFLICT DO NOTHING` serializar, e para os quatro casos de um recibo que
 * já existe.
 */
export async function createOrder(
  m: MontagemDaCriacao,
  pedido: PedidoDeCriacao,
): Promise<ResultadoDaCriacao> {
  const resultado = await criar(m, pedido);
  if (resultado.tipo === "erro") {
    if (resultado.entrega !== undefined) m.avisoDaEntrega?.(resultado.entrega.motivo);
    if (resultado.levantamento !== undefined) m.avisoDoLevantamento?.(resultado.levantamento.motivo);
    if (resultado.meio !== undefined) m.avisoDoMeio?.(resultado.meio.motivo);
    if (resultado.morada !== undefined) m.avisoDaEntrega?.("morada_em_falta");
  } else if (!resultado.valor.repeticao) {
    if (resultado.valor.entregaZona !== null) m.avisoDaEntrega?.("zona_aceite");
    if (resultado.valor.levantamento !== null) m.avisoDoLevantamento?.("ponto_aceite");
    if (resultado.valor.meioPagamento !== null) m.avisoDoMeio?.("meio_aceite");
  }
  return resultado;
}

/** Nada se gravou: ou não houve ligação, ou a base desistiu de esperar e desfez a transacção. */
const baseIndisponivel = (erro: unknown): boolean => erro instanceof LigacaoIndisponivelError || eLimiteDeEspera(erro);

/** Até quando ainda cabe uma segunda conclusão nos 8 s de quem chama. *Proposta*: chega para uma tranca de 3 s. */
const TEMPO_PARA_CONCLUIR_MS = 4_500;

async function criar(m: MontagemDaCriacao, pedido: PedidoDeCriacao): Promise<ResultadoDaCriacao> {
  const inicio = performance.now();
  const relogio = m.agora ?? (() => new Date());
  const agora = relogio();

  let chaves: readonly string[];
  let hash: Buffer;
  try {
    hash = draftHash(pedido.rascunho);
    chaves = await m.abrir(async (e) =>
      chavesDoAnel(m.anel, {
        tenantId: e.ctx.tenantId,
        contactId: pedido.rascunho.contactId,
        draftId: pedido.rascunho.draftId,
        draftVersion: pedido.rascunho.draftVersion,
      } satisfies PartesDaIntencao),
    );
  } catch (erro) {
    // Sem ligação não se validou nada: dizer que o pedido não serve calava a repetição.
    if (baseIndisponivel(erro)) throw erro;
    return recusar("VALIDATION_ERROR");
  }
  const chaveActual = chaves[0] as string;

  const fase1 = await m.abrir((e) =>
    reservarIntencao(e, m, pedido, chaves, hash, agora),
  );

  if (fase1.tipo === "repeticao") {
    return await m.abrir(async (e) => {
      const porPagar = await pedidoPorPagar(
        e,
        pedido.rascunho.contactId,
        hash,
        chaveActual,
        agora,
      );
      const encomenda = await encomendaDoRecibo(e, fase1.orderId, porPagar);
      return encomenda === null
        ? recusar("NOT_FOUND")
        : ({ tipo: "ok", valor: encomenda } as ResultadoDaCriacao);
    });
  }

  if (fase1.tipo === "erro") {
    // O `UPSTREAM_TIMEOUT` da fase 1 **não é a resposta final**: é o sinal de que
    // há uma saga viva com esta chave, e o que o critério 5 manda é esperar por
    // ela até três segundos e devolver a mesma resposta. Os outros códigos são
    // finais.
    if (!outraEstaACorrer(fase1)) return fase1;
    return await esperarPorOutra(
      m,
      pedido,
      chaves,
      hash,
    );
  }

  // O facto do critério 8 lê-se **antes** de escrever, e com o recibo desta
  // intenção ainda `em_curso`: assim ele não aparece como o seu próprio pedido
  // por pagar. O `$5` do `SQL_PEDIDO_POR_PAGAR` fecha o caso da repetição.
  const concluir = () => m.abrir(async (e) => {
    const porPagar = await pedidoPorPagar(
      e,
      pedido.rascunho.contactId,
      hash,
      chaveActual,
      agora,
    );
    const criada = await concluirIntencao(
      e,
      // **A chave do desfecho e nao a actual**: com o anel a rodar, a saga
      // pode estar a retomar um recibo sob a versao anterior do segredo, e a
      // encomenda tem de nascer com a `intent_key` que esse recibo conhece.
      fase1.chave,
      fase1.proposta,
      pedido.rascunho,
      porPagar,
      m.reservarNaCriacao === true,
      agora,
      { escolhido: pedido.meioPagamento, oferecidos: m.meiosOferecidos ?? [] },
      m.prazoDaLoja === true,
      { id: pedido.moradaId, exigida: m.moradaDeEntrega === true },
      m.aprovacaoDaLoja === true,
    );
    if (criada.tipo === "ok") await m.aoCriar?.(e, pedido.rascunho, criada.valor.orderId);
    return criada;
  });
  try {
    return await concluir();
  } catch (erro) {
    // O recibo já está `em_curso`: desistir aqui fechava o carrinho dois minutos. Sem
    // ligação esta transacção não chegou a abrir, e com uma tranca que não se soltou a
    // tempo desfez-se inteira: tenta-se mais uma vez (KAM-452, KAM-539).
    if (!baseIndisponivel(erro)) throw erro;
    // Uma instrução inteira esgotada são 8 s, e o assistente já desistiu: não se repete.
    if (performance.now() - inicio > TEMPO_PARA_CONCLUIR_MS) throw erro;
    if (pedido.rascunho.entregaZonaId !== undefined) m.avisoDaEntrega?.("tentativa");
    if (pedido.rascunho.levantamentoPontoId !== undefined) m.avisoDoLevantamento?.("tentativa");
    return await concluir();
  }
}

/** O `Ctx` reexportado, para não obrigar quem usa este módulo a importar a porta. */
export type { Ctx };
