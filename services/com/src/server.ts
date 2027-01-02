/**
 * Arranque do com.
 *
 * Escuta em `127.0.0.1` por omissão. Dentro de um contentor é preciso escutar em
 * `0.0.0.0` para que a rede do compose chegue ao processo, e é por isso que o
 * `Dockerfile` define `HOST=0.0.0.0` — mas nunca o faz o código por si, para que
 * correr o serviço à mão na máquina de alguém não abra uma porta na rede local
 * (`specs/01` §6, princípio 7, e o DoD do KAM-001: nada além de localhost).
 *
 * ## Os dois segredos são **obrigatórios**, e é isso que o critério 6 pede
 *
 * ```text
 * segredo_intents      o anel [actual, anterior] da intent_key e do cart_id (§3.44)
 * com_internal_token   a credencial da API interna                          (§3.24)
 * ```
 *
 * «Um arranque sem o segredo **não serve pedidos**» é a letra do critério, e o
 * que o cumpre é o `Secrets.arrancar` do KAM-010: um obrigatório ausente é
 * `ArranqueAbortadoError` e o processo sai com **2** antes de haver porta aberta.
 * Em `prod` o cofre inacessível também aborta; fora de `prod` avisa e segue, e o
 * passo seguinte aborta de qualquer modo — com uma mensagem melhor, porque nomeia
 * o segredo.
 *
 * O `segredo_intents` entra nos três ambientes no `ops/secrets-inventory.yaml`
 * por causa deste ficheiro: a entrada dizia `obrigatorio_em: []` com a razão
 * escrita — «o COM não serve a saga na Fase 0 (a API interna do COM não existe),
 * pelo que exigi-lo ao arranque travava um serviço que só tem `/healthz`; entra
 * nos três ambientes no ticket que ligar a porta». É este.
 *
 * ## A base lê-se na **primeira ligação** e não no arranque
 *
 * A mesma escolha que o compose escreve para o AGR, e pela mesma razão: o
 * `/healthz` tem de responder com a base em baixo, senão a sonda do *rolling
 * deploy* reprova um serviço que está vivo. Um `Pool` é preguiçoso por natureza,
 * pelo que não há nada a fazer para o conseguir — só não ir à base aqui.
 *
 * ## É um `Pool` e o resto da casa usa um `Client`, e a diferença é o tráfego
 *
 * O `services/worker-canal` abre **um** `Client` por processo e passa-o ao
 * `comTenant`, e isso basta-lhe porque trata um *job* de cada vez. O COM serve
 * HTTP: dois pedidos concorrentes no mesmo `Client` dão `LigacaoEmUsoError` — e
 * se não dessem seria pior, porque o `tenant_guard` escreve o que acontece sem
 * essa guarda («o segundo `BEGIN` é um aviso, o segundo `set_config` sobrepõe o
 * primeiro, e o pedido de um tenant lê as linhas de outro»).
 *
 * Por isso cada transacção **toma uma ligação do `Pool`** e devolve-a no fim. O
 * que se passa ao `comTenant` é a ligação tomada e nunca o `Pool`: ele recusa um
 * *pool* à entrada (`PoolRecusadoError`), e com razão — cada `query` podia ir a
 * uma ligação diferente, e o `BEGIN` ficava numa e a consulta noutra, **sem
 * contexto**.
 */

import { serve } from "@hono/node-server";
import { Pool } from "pg";
import { LIMITES_DE_UM_PEDIDO, pararSemCortar, port, vigiarConjunto } from "@kamba/core-ts";
import { instalar } from "@kamba/core-ts/logger";
import {
  EnvSecretProvider,
  Secrets,
  isAmbiente,
  type Ambiente,
} from "@kamba/core-ts/secrets";
import { definicoesLigadas } from "@kamba/core-ts/definicoes";
import { comTenant } from "@kamba/core-ts/tenant_guard";
import { EnvKeyProvider, Identidade } from "@kamba/core-ts/identity";
import { classificadorPeloAgr, type ClassificadorDeCategorias } from "@kamba/core-ts/screening";

import { createApp } from "./app.ts";
import { DEFAULT_PORT, SERVICE } from "./meta.ts";
import { operacoesDoCom } from "./adapters/registo_proprio/index.ts";
import { SEGREDO_DA_API } from "./api/interna.ts";
import { carrinhosGuardados, operacoesDosCarrinhos } from "./carrinhos/index.ts";
import { encomendasComObservacao, identificacaoLigada, leitorDosDados, operacoesDosClientes, type CofreDosClientes } from "./clientes/index.ts";
import { operacoesDasDefinicoes } from "./definicoes/index.ts";
import { operacoesDasDevolucoes } from "./devolucoes/index.ts";
import { operacoesDasZonas } from "./entregas/index.ts";
import { operacoesDaFicha, operacoesDaFotografia, operacoesDasVariantes } from "./produtos/index.ts";
import { operacoesDosPontos } from "./levantamento/index.ts";
import { BANDEIRA_DA_SEGUNDA_PESSOA, meiosOferecidos } from "./meios/index.ts";
import { cofrePelaIdentidade, operacoesDasMoradas } from "./moradas/index.ts";
import { revisaoLigada } from "./meios/prazos.ts";
import { aprovacaoLigada, operacoesDaAprovacao } from "./aprovacao/index.ts";
import { cancelamentoLigado, operacoesDoCancelamento } from "./cancelamento/index.ts";
import { operacoesDaPreparacao, preparacaoLigada } from "./preparacao/index.ts";
import { BANDEIRA_DA_ENTREGA, operacoesDaSaida, perguntaLigada, saidaLigada } from "./saida/index.ts";
import { gestaoLigada, operacoesDaGestao } from "./gestao/index.ts";
import { indicadoresLigados, operacoesDosIndicadores } from "./indicadores/index.ts";
import { BANDEIRA_DO_PAINEL_DO_DIA, operacoesDoDia } from "./dia/index.ts";
import { operacoesDoStockPorPonto } from "./stock/index.ts";
import { REF_SEGREDO_DE_INTENTS, lerSegredo } from "./orders/index.ts";
import { leitorPelaIdentidade, type PoolDaIdentidade } from "./orders/contacto_identidade.ts";
import type { LeitorDeContactos } from "./orders/contacto.ts";
import { LigacaoIndisponivelError, type ClienteSql, type ComTenant } from "./port/index.ts";

/** A variável com a cadeia de ligação. Lida na primeira ligação, não aqui. */
export const VARIAVEL_DA_BASE = "KAMBA_COM_DB_URL";

/**
 * A base do AGR, para o classificador do `screen` (KAM-222).
 *
 * **Opcional.** Sem ela o classificador fica `null`, e o `screen` lê-o como
 * indisponível: uma `permitida` das regras com confiança baixa sai
 * `condicional`, e o chamador recusa. É fechado. Com ela, a credencial
 * `agr_screening_token` passa a obrigatória no arranque, pela regra do
 * `com_internal_token` no `onboarding-web`: só a pede quem a usa.
 */
export const VARIAVEL_DO_AGR = "KAMBA_AGR_URL";

/** O `id` da credencial da rota do classificador (`ops/secrets-inventory.yaml`). */
export const SEGREDO_DO_CLASSIFICADOR = "agr_screening_token";

/**
 * A base do `kamba_identity`, para o contacto de uma encomenda (KAM-206,
 * decisão do fundador de 2026-11-20, opção A).
 *
 * **Opcional**, pela regra do `KAMBA_AGR_URL`: sem ela o contacto da encomenda
 * responde `UPSTREAM_DOWN` e o resto do COM serve igual. Com ela, a
 * `kek_contact_dek` passa a obrigatória no arranque — só a pede quem a usa —, e
 * o `Identidade.arrancar` recusa uma chave de ambiente em `prod`.
 */
export const VARIAVEL_DA_IDENTIDADE = "KAMBA_COM_IDENTITY_DB_URL";

/** A KEK das DEK de contacto (`ops/secrets-inventory.yaml`). Só a decifra a usa. */
export const SEGREDO_DA_KEK_DE_CONTACTO = "kek_contact_dek";

/**
 * Quantas ligações do `kamba_identity` o COM abre, no máximo. ***Proposta***: o
 * contacto pede-se por um botão do dono, uma leitura por pedido. Calibra-se com
 * a carga real (KAM-084).
 */
const LIGACOES_DA_IDENTIDADE = 4;

/** As do conjunto da aplicação: a omissão do `pg`, escrita. Entra na conta do `infra/ligacoes.yaml`. */
const LIGACOES = 10;

/**
 * Quanto uma instrução da identidade pode demorar (KAM-395). ***Proposta***. O cliente espera
 * pela resposta enquanto a morada se guarda, e quatro pedidos presos enchiam o conjunto.
 * A tranca desiste antes, para o registo dizer que foi ela (KAM-539).
 */
const PRAZO_DA_INSTRUCAO_DE_IDENTIDADE_MS = 2_000;
const ESPERA_DA_IDENTIDADE_POR_UMA_TRANCA_MS = 1_500;

/** A variável que diz o ambiente. O domínio é o `AMBIENTES` do `secrets`. */
export const VARIAVEL_DO_AMBIENTE = "KAMBA_ENV";

/**
 * KAM-279: reservar o stock com a encomenda (2A e 3A do KAM-277). Só `"1"` liga,
 * e só o *compose* de `staging` o põe: ver o `reservarNaCriacao` do
 * `orders/create_order.ts`.
 */
export const BANDEIRA_DA_RESERVA = "COM_RESERVA_NA_CRIACAO";

/**
 * KAM-390: o dono escreve a quantidade em stock, no painel e por CSV. Só `"1"`
 * liga. O `onboarding-web` lê o mesmo nome para mostrar os campos.
 */
export const BANDEIRA_DO_STOCK_DO_DONO = "COM_STOCK_DO_DONO";

/**
 * KAM-385: o dono escreve o código de barras dos produtos, no painel e por CSV. Só `"1"`
 * liga. O `onboarding-web` lê o mesmo nome para mostrar o campo.
 */
export const BANDEIRA_DO_CODIGO_DE_BARRAS = "COM_CODIGO_DE_BARRAS";

/**
 * KAM-396: a loja declara zonas de entrega, e uma encomenda para entregar leva a zona e a
 * taxa. Só `"1"` liga. O `onboarding-web` lê o mesmo nome para mostrar a página.
 */
export const BANDEIRA_DAS_ZONAS_DE_ENTREGA = "COM_ZONAS_DE_ENTREGA";

/**
 * KAM-395: o cliente escolhe entre entrega e levantamento, e uma entrega leva a morada,
 * cifrada. Só `"1"` liga, e pede a `COM_ZONAS_DE_ENTREGA`.
 */
export const BANDEIRA_DA_MORADA = "COM_MORADA_DE_ENTREGA";

/**
 * KAM-397: a loja declara os pontos onde se levanta, e a encomenda leva o escolhido. Só
 * `"1"` liga. O `onboarding-web` lê o mesmo nome para mostrar a página.
 */
export const BANDEIRA_DOS_PONTOS_DE_LEVANTAMENTO = "COM_PONTOS_DE_LEVANTAMENTO";

/**
 * KAM-404: o dono resolve as devoluções e carrega o extracto do banco. Só `"1"` liga. O
 * `onboarding-web` lê o mesmo nome para mostrar a página. Pede o consumidor de reembolsos
 * a correr: sem ele um caso não abre nem fecha.
 */
export const BANDEIRA_DAS_DEVOLUCOES = "COM_REEMBOLSOS_DO_DONO";

/**
 * KAM-388: a descrição, as características e a garantia de um produto. Só `"1"` liga. O
 * `onboarding-web` lê o mesmo nome para mostrar o formulário.
 */
export const BANDEIRA_DA_FICHA_DO_PRODUTO = "COM_FICHA_DO_PRODUTO";

/**
 * KAM-391: a loja declara os pontos onde tem stock e reparte os artigos por eles. Só `"1"` liga, e
 * pede a `COM_STOCK_DO_DONO`. O `onboarding-web` lê o mesmo nome para mostrar a página. Desligada
 * deixa de se poder repartir, e o que está repartido continua a reservar-se por ponto.
 */
export const BANDEIRA_DOS_PONTOS_DE_STOCK = "COM_PONTOS_DE_STOCK";

/**
 * KAM-389: o dono dá eixos e combinações a um produto. Só `"1"` liga, e pede a `COM_STOCK_DO_DONO`. O
 * `onboarding-web` lê o mesmo nome para mostrar a secção. Desligada deixa de se poder criar ou mudar, e as
 * que existem continuam a ler-se e a vender-se.
 */
export const BANDEIRA_DAS_VARIANTES = "COM_VARIANTES";

/** As bandeiras ligadas, lidas do ambiente. Vazio no Piloto. */
function bandeirasDoAmbiente(): readonly string[] {
  return process.env[BANDEIRA_DA_ENTREGA]?.trim() === "1"
    ? [BANDEIRA_DA_ENTREGA]
    : [];
}

/** O ambiente, ou `dev`. Um valor desconhecido **levanta** em vez de assumir. */
function ambienteDoProcesso(): Ambiente {
  const bruto = process.env[VARIAVEL_DO_AMBIENTE]?.trim();
  if (bruto === undefined || bruto === "") return "dev";
  if (!isAmbiente(bruto)) {
    throw new Error(
      `${VARIAVEL_DO_AMBIENTE} tem um valor que nao e um ambiente. ` +
        "Assumir `dev` a partir de um valor desconhecido era servir em `prod` " +
        "com a tolerancia de `dev` (KAM-010)",
    );
  }
  return bruto;
}

// Antes de tudo o resto: a partir daqui, um erro por tratar — incluindo uma
// `PORT` inválida, mais abaixo — sai como uma linha sem conteúdo, e não como a
// pilha com a mensagem no `stderr` (KAM-068, `docs/logs.md`).
const log = instalar(SERVICE);

const ambiente = ambienteDoProcesso();

const urlDoAgr = process.env[VARIAVEL_DO_AGR]?.trim().replace(/\/+$/, "") || null;
const urlDaIdentidade = process.env[VARIAVEL_DA_IDENTIDADE]?.trim() || null;

let anel: readonly [string, string | null];
let credencial: string;
let classificador: ClassificadorDeCategorias | null = null;
try {
  const segredos = await Secrets.arrancar({
    servico: SERVICE,
    provider: new EnvSecretProvider({ ambiente }),
    obrigatorios: [
      REF_SEGREDO_DE_INTENTS,
      SEGREDO_DA_API,
      ...(urlDoAgr === null ? [] : [SEGREDO_DO_CLASSIFICADOR]),
      ...(urlDaIdentidade === null ? [] : [SEGREDO_DA_KEK_DE_CONTACTO]),
    ],
    // O aviso do cofre não leva valores, por construção — ver o `arranque.ts`.
    aviso: () => log.warn({ outcome: "cofre_indisponivel_no_arranque" }),
  });
  // As duas referências são **constantes** e não literais, e o `tools/secrets_inventory`
  // pede o literal para poder ligar o uso à entrada do inventário. Aqui o
  // literal era a segunda cópia de um nome que já tem um dono em código — o
  // `REF_SEGREDO_DE_INTENTS` do `orders/intents.ts` existe por isso, e está
  // escrito lá: «escrito duas vezes, divergiu». Por isso as linhas levam o
  // marcador que a própria ferramenta prevê, com a razão.
  anel = await segredos.getRing(REF_SEGREDO_DE_INTENTS); // kamba:secrets-inventory dinamico a constante REF_SEGREDO_DE_INTENTS e o dono do nome em codigo
  credencial = await segredos.get(SEGREDO_DA_API); // kamba:secrets-inventory dinamico a constante SEGREDO_DA_API do api/interna.ts e o dono do nome em codigo
  // **A forma do `segredo_intents` verifica-se aqui, e não no primeiro pedido.**
  // O `Secrets.arrancar` prova que o segredo **existe**; o `lerSegredo` é que
  // prova que ele serve — `<kid>:<base64 de 32 octetos>`. Sem esta linha, um
  // valor com a forma errada passava o arranque e falhava na primeira
  // `intent_key`, isto é, no primeiro cliente a confirmar um carrinho: um
  // `mude-me-localmente` no `.env` dava um serviço com a sonda verde e a tool
  // `money` quebrada. Achado da revisão adversarial, que notou que «troque-o
  // localmente» é uma frase e não uma barreira.
  //
  // As **duas** versões do anel se verificam: uma `anterior` mal formada só
  // falharia a ler um recibo antigo, que é o caminho mais raro e o mais difícil
  // de diagnosticar.
  for (const valor of anel) {
    if (valor !== null) lerSegredo(valor);
  }
  if (urlDoAgr !== null) {
    classificador = classificadorPeloAgr({
      url: urlDoAgr,
      // Lida a cada chamada: roda no cofre sem reinício.
      credencial: () => segredos.get(SEGREDO_DO_CLASSIFICADOR), // kamba:secrets-inventory dinamico a constante SEGREDO_DO_CLASSIFICADOR deste ficheiro e o dono do nome em codigo
      fetch: globalThis.fetch,
    });
  }
} catch (erro) {
  log.excepcao(erro, "cofre_indisponivel");
  // **Dois e não um**, que é o código que o AGR usa para a mesma falha: um
  // arranque sem segredos obrigatórios não é uma avaria genérica.
  process.exit(2);
}

/**
 * O `Pool`. Preguiçoso: nenhuma ligação se abre até ao primeiro pedido.
 *
 * A cadeia de ligação pode não estar definida, e isso **não** aborta o arranque:
 * o `/healthz` tem de responder com a base em baixo. O que falha é o primeiro
 * pedido a `/internal/*`, com 503 e `UPSTREAM_DOWN` — que é a falha certa,
 * porque é onde a base é mesmo necessária.
 *
 * **O `application_name` não é enfeite**: é o `produtor` do envelope, por omissão
 * do `evt_emitir` (revisão `0004`). Sem ele saía vazio, e o publicador bloqueava
 * todos os eventos do COM com `envelope_invalido` (KAM-266).
 */
const pool = new Pool({
  connectionString: process.env[VARIAVEL_DA_BASE],
  max: LIGACOES,
  ...LIMITES_DE_UM_PEDIDO,
  application_name: "com",
});
// Uma ligacao que cai, parada ou emprestada, nao derruba o processo (KAM-322).
vigiarConjunto(pool, "ligacao_da_base_caiu", log);

/** Uma transacção com contexto de tenant, numa ligação tomada ao `Pool`. */
const transaccaoDeTenant: ComTenant = async (tenantId, trabalho) => {
  // Nunca de dentro de `trabalho`: com o conjunto cheio, pedir a segunda ligação com a
  // primeira na mão é esperar por si próprio (KAM-452).
  const cliente = await pool.connect().catch((erro: unknown) => {
    log.excepcao(erro, "ligacao_da_base_indisponivel");
    throw new LigacaoIndisponivelError();
  });
  try {
    return await comTenant(cliente, tenantId, () =>
      trabalho(cliente as unknown as ClienteSql),
    );
  } finally {
    // **No `finally` e não no caminho de sucesso**: uma ligação não devolvida é
    // uma vaga perdida para sempre, e o `Pool` acaba a servir nenhuma.
    cliente.release();
  }
};

/**
 * O leitor de contactos (KAM-206), **só com a ligação do `kamba_identity`**. As
 * chaves são as do `EnvKeyProvider`, como no `onboarding-web` e no CHR, e o
 * `Identidade.arrancar` recusa-as se o `KAMBA_ENV` não for este ambiente. O COM
 * lê os telefones e, desde o KAM-394, cifra e abre o que o cliente disse de si; não procura
 * por HMAC, e por isso arranca com `soLeEndpoints`: em `prod` confere-se só a KEK, e o
 * *pepper* não lhe tem de chegar (KAM-227).
 */
async function montarIdentidade(): Promise<CofreDosClientes & { readonly contactos: LeitorDeContactos } | null> {
  if (urlDaIdentidade === null) {
    log.info({ outcome: "contacto_da_encomenda_desligado" });
    return null;
  }
  let identidade: Identidade;
  try {
    identidade = await Identidade.arrancar({ chaves: new EnvKeyProvider({ ambiente }), soLeEndpoints: true });
  } catch (erro) {
    // **O contacto cai, e o COM não.** Em `prod` o `Identidade.arrancar` recusa
    // sem a KEK das DEK (critério 9 do KAM-008, emendado a 2026-11-20), e o
    // `KAMBA_ENV` errado recusa em qualquer ambiente: sair aqui derrubava a saga
    // do dinheiro por causa de uma rota de leitura do painel. Fica registado, e
    // o contacto responde `UPSTREAM_DOWN`.
    log.excepcao(erro, "contacto_da_encomenda_sem_chaves");
    return null;
  }
  const poolDaIdentidade = new Pool({
    connectionString: urlDaIdentidade,
    max: LIGACOES_DA_IDENTIDADE,
    ...LIMITES_DE_UM_PEDIDO,
    lock_timeout: ESPERA_DA_IDENTIDADE_POR_UMA_TRANCA_MS,
    statement_timeout: PRAZO_DA_INSTRUCAO_DE_IDENTIDADE_MS,
    application_name: "com:identidade",
  });
  // Uma ligação que cai não pode derrubar o processo: inactiva, o `pg` emite
  // `error` no *pool*; emprestada, no cliente (achado 7 da revisão adversarial
  // do KAM-217; o ouvinte é o do KAM-322).
  vigiarConjunto(poolDaIdentidade, "identidade_bd_falhou", log);
  const pool = poolDaIdentidade as unknown as PoolDaIdentidade;
  return { pool, identidade, contactos: leitorPelaIdentidade({ pool, identidade }) };
}

const cofre = await montarIdentidade();

// Sem reservas, o pagamento não tem o que consumir e a quantidade que o dono
// escreve nunca desce: vendia-se sem limite o que se declarou uma vez.
if (
  process.env[BANDEIRA_DO_STOCK_DO_DONO]?.trim() === "1" &&
  process.env[BANDEIRA_DA_RESERVA]?.trim() !== "1"
) {
  throw new Error(`${BANDEIRA_DO_STOCK_DO_DONO}=1 pede ${BANDEIRA_DA_RESERVA}=1`);
}

// O total de um artigo repartido é a soma do que o dono declara em cada ponto.
const comPontosDeStock = process.env[BANDEIRA_DOS_PONTOS_DE_STOCK]?.trim() === "1";
if (comPontosDeStock && process.env[BANDEIRA_DO_STOCK_DO_DONO]?.trim() !== "1") {
  throw new Error(`${BANDEIRA_DOS_PONTOS_DE_STOCK}=1 pede ${BANDEIRA_DO_STOCK_DO_DONO}=1`);
}

// Uma combinação nasce com o número que o dono escreveu.
const comVariantes = process.env[BANDEIRA_DAS_VARIANTES]?.trim() === "1";
if (comVariantes && process.env[BANDEIRA_DO_STOCK_DO_DONO]?.trim() !== "1") {
  throw new Error(`${BANDEIRA_DAS_VARIANTES}=1 pede ${BANDEIRA_DO_STOCK_DO_DONO}=1`);
}

const comZonas = process.env[BANDEIRA_DAS_ZONAS_DE_ENTREGA]?.trim() === "1";
const comCarrinhos = carrinhosGuardados(process.env);
const comIdentificacao = identificacaoLigada(process.env);
const comPontos = process.env[BANDEIRA_DOS_PONTOS_DE_LEVANTAMENTO]?.trim() === "1";

// A taxa é da zona: sem zonas, a morada não tinha preço.
const comMoradas = process.env[BANDEIRA_DA_MORADA]?.trim() === "1";
if (comMoradas && !comZonas) throw new Error(`${BANDEIRA_DA_MORADA}=1 pede ${BANDEIRA_DAS_ZONAS_DE_ENTREGA}=1`);
/**
 * O cofre das moradas (KAM-395). Sem a identidade a loja só levanta, e o resto do COM serve
 * igual. Monta-se sem a flag, que manda na recolha e não na leitura do dono.
 */
const cofreDasMoradas = cofre !== null ? cofrePelaIdentidade(cofre) : null;
if (comMoradas && cofre === null) log.warn({ outcome: "morada_de_entrega_sem_identidade" });

/** Os meios de pagamento que o cliente pode escolher (KAM-400). Vazio, não se pergunta. */
const meios = meiosOferecidos(process.env);

/** O prazo para pagar que cada loja escolhe (KAM-398), só com `KAMBA_REVISAO_DA_ENCOMENDA=ligada`. */
const comRevisao = revisaoLigada(process.env);

const operacoes = operacoesDoCom({
  comTenant: transaccaoDeTenant,
  anel,
  bandeiras: bandeirasDoAmbiente(),
  reservarNaCriacao: process.env[BANDEIRA_DA_RESERVA]?.trim() === "1",
  stockDoDono: process.env[BANDEIRA_DO_STOCK_DO_DONO]?.trim() === "1",
  codigoDeBarras: process.env[BANDEIRA_DO_CODIGO_DE_BARRAS]?.trim() === "1",
  fichaDoProduto: process.env[BANDEIRA_DA_FICHA_DO_PRODUTO]?.trim() === "1",
  zonasDeEntrega: comZonas,
  moradaDeEntrega: comMoradas,
  moradas: cofreDasMoradas,
  preparacao: preparacaoLigada(process.env),
  carrinhoGuardado: comCarrinhos,
  avisoDaEntrega: (desfecho) =>
    desfecho === "zona_aceite"
      ? log.info({ outcome: "entrega_com_zona" })
      : log.warn({ outcome: "entrega_por_confirmar", error_code: desfecho }),
  pontosDeLevantamento: comPontos,
  avisoDoLevantamento: (desfecho) =>
    desfecho === "ponto_aceite"
      ? log.info({ outcome: "levantamento_com_ponto" })
      : log.warn({ outcome: "levantamento_por_confirmar", error_code: desfecho }),
  meiosOferecidos: meios,
  prazoDaLoja: comRevisao,
  aprovacaoDaLoja: aprovacaoLigada(process.env),
  segundaPessoa: process.env[BANDEIRA_DA_SEGUNDA_PESSOA]?.trim() === "1",
  avisoDoMeio: (desfecho) =>
    desfecho === "meio_aceite"
      ? log.info({ outcome: "encomenda_com_meio" })
      : log.warn({ outcome: "meio_por_confirmar", error_code: desfecho }),
  falhouOLimite: () => log.error({ outcome: "limite_da_loja", error_code: "nao_se_leu" }),
  falhouAFicha: () => log.error({ outcome: "ficha_do_cliente", error_code: "nao_abriu" }),
  avisoDaImportacao: (desfecho, codigo) =>
    codigo === undefined ? log.info({ outcome: desfecho }) : log.warn({ outcome: desfecho, error_code: codigo }),
  classificador,
  contactos: cofre?.contactos ?? null,
  identificacaoDoCliente: comIdentificacao,
  dadosDoCliente: comIdentificacao && cofre !== null ? leitorDosDados(cofre) : null,
});

/** As definições da loja (KAM-425), só com `KAMBA_DEFINICOES_DA_LOJA=ligada`. */
const definicoes = definicoesLigadas(process.env) ? operacoesDasDefinicoes(transaccaoDeTenant, meios, comRevisao) : undefined;

/** As zonas de entrega da loja (KAM-396), só com a flag. */
const zonas = comZonas ? operacoesDasZonas(transaccaoDeTenant) : undefined;

/** A morada de uma entrega (KAM-395), só com a flag. */
const moradas =
  comMoradas && cofreDasMoradas !== null ? operacoesDasMoradas(transaccaoDeTenant, cofreDasMoradas) : undefined;

/** Os pontos de levantamento da loja (KAM-397), só com a flag. */
const pontos = comPontos ? operacoesDosPontos(transaccaoDeTenant) : undefined;

/** O stock por ponto da loja (KAM-391), só com a flag. */
const stock = comPontosDeStock ? operacoesDoStockPorPonto(transaccaoDeTenant) : undefined;

/** As devoluções e o extracto do banco (KAM-404), só com a flag. */
const devolucoes =
  process.env[BANDEIRA_DAS_DEVOLUCOES]?.trim() === "1"
    ? operacoesDasDevolucoes({ comTenant: transaccaoDeTenant, bandeiras: bandeirasDoAmbiente() })
    : undefined;

/** Os carrinhos guardados entre conversas (KAM-393), só com a flag. */
const carrinhos = comCarrinhos ? operacoesDosCarrinhos(transaccaoDeTenant, process.env) : undefined;

/** O que o cliente diz de si (KAM-394), só com a flag. Sem o cofre, respondem `UPSTREAM_DOWN`. */
const clientes = comIdentificacao ? operacoesDosClientes(transaccaoDeTenant, cofre) : undefined;

/** De que encomendas há observações do cliente (KAM-637), só com a identificação dele ligada. */
const observacoesDaPreparacao =
  comIdentificacao
    ? {
        das: cofre === null ? () => Promise.reject(new Error("sem a ligação de identidade")) : encomendasComObservacao(cofre),
        falhou: (e: unknown) => log.excepcao(e, "observacoes_da_preparacao_por_ler"),
      }
    : undefined;

/** A preparação das encomendas (KAM-406), só com a flag. */
const preparacao = preparacaoLigada(process.env) ? operacoesDaPreparacao(transaccaoDeTenant, observacoesDaPreparacao) : undefined;
/** A saída e a entrega (KAM-408), só com a flag e com a da preparação. */
const saida = saidaLigada(process.env)
  ? operacoesDaSaida(transaccaoDeTenant, bandeirasDoAmbiente(), undefined, perguntaLigada(process.env))
  : undefined;
/** O cancelamento de uma encomenda (KAM-399), só com a flag. */
const cancelamento = cancelamentoLigado(process.env)
  ? operacoesDoCancelamento(transaccaoDeTenant, bandeirasDoAmbiente())
  : undefined;

/** A resposta da loja a uma encomenda (KAM-432). Sem a flag nenhuma nasce à espera, e as que já esperam respondem-se. */
const aprovacao = operacoesDaAprovacao(transaccaoDeTenant, {
  reservarNaCriacao: process.env[BANDEIRA_DA_RESERVA]?.trim() === "1",
  bandeiras: bandeirasDoAmbiente(),
});

/** O painel do dia (KAM-410), só com a flag. */
const dia =
  process.env[BANDEIRA_DO_PAINEL_DO_DIA]?.trim() === "1"
    ? operacoesDoDia(transaccaoDeTenant, preparacaoLigada(process.env), saidaLigada(process.env))
    : undefined;

/** A gestão das vendas (KAM-411), só com a flag. */
const gestao = gestaoLigada(process.env)
  ? operacoesDaGestao({
      comTenant: transaccaoDeTenant,
      bandeiras: bandeirasDoAmbiente(),
      meiosOferecidos: meios,
      prazoDaLoja: comRevisao,
      segundaPessoa: process.env[BANDEIRA_DA_SEGUNDA_PESSOA]?.trim() === "1",
      reservarNaCriacao: process.env[BANDEIRA_DA_RESERVA]?.trim() === "1",
      dados: comIdentificacao && cofre !== null ? leitorDosDados(cofre) : null,
      falhouONome: () => log.error({ outcome: "ficha_do_cliente", error_code: "nao_abriu" }),
    })
  : undefined;

/** Os indicadores de vendas (KAM-412), só com a flag. */
const indicadores = indicadoresLigados(process.env) ? operacoesDosIndicadores(transaccaoDeTenant) : undefined;

/** A ficha dos produtos (KAM-388), só com a flag. */
const fichas =
  process.env[BANDEIRA_DA_FICHA_DO_PRODUTO]?.trim() === "1"
    ? operacoesDaFicha(transaccaoDeTenant, operacoes.screen, (desfecho) =>
        desfecho === "gravada" || desfecho === "do_dono"
          ? log.info({ outcome: "ficha_da_importacao" })
          : log.warn({ outcome: "ficha_da_importacao", error_code: desfecho }),
      )
    : undefined;

/** Tirar a fotografia de um produto (KAM-606). */
const fotografias = operacoesDaFotografia(transaccaoDeTenant);

/** As variantes dos produtos (KAM-389). Lê-las não depende da flag: as que há têm de se poder vender. */
const variantes = operacoesDasVariantes(transaccaoDeTenant, operacoes.screen, comVariantes);

const hostname = process.env.HOST?.trim() || "127.0.0.1";
const listenPort = port(DEFAULT_PORT);

const servidor = serve(
  {
    fetch: createApp(log, { operacoes, credencial, definicoes, zonas, pontos, devolucoes, carrinhos, clientes, moradas, preparacao, saida, cancelamento, aprovacao, dia, gestao, indicadores, fichas, fotografias, variantes, stock, log }).fetch,
    hostname,
    port: listenPort,
  },
  () => {
    // O anfitrião e a porta não estão na *allowlist* de `docs/tecnica/08` §7.3,
    // e por isso não saem: quem os quer saber lê a configuração do contentor.
    log.info({ outcome: "service_started" });
  },
);

// Só o `SIGTERM`, que é o do orquestrador: um Ctrl-C à mão continua a sair logo.
process.once("SIGTERM", () => pararSemCortar(servidor, () => process.exit(0)));
