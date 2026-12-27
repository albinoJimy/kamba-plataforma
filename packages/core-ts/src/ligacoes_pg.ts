/**
 * Os ouvintes de `error` das ligações ao Postgres de longa duração (KAM-322).
 *
 * Um `pg.Client` ou um `pg.Pool` é um `EventEmitter`, e quando o servidor fecha
 * a ligação (um reinício, uma substituição do Pod, um `pg_terminate_backend`)
 * emite `error`. **Sem ouvinte, o `emit` lança**, a excepção não é de ninguém,
 * e o `instalar()` do *logger* regista `excepcao_nao_tratada` e sai com 1. Foi
 * o que derrubou cinco Pods do `worker-canal` em `staging` a 2026-12-07.
 *
 * Há três formas de ligação, e cada uma tem o seu ouvinte:
 *
 * - **O `Client` de arranque, usado para sempre** — `sairQuandoCair`. O `pg.Client`
 *   não religa, e quem o tem (um *lock* de sessão, uma guarda de arranque) não
 *   sabe reabri-lo: sai-se de forma ordenada, com o desfecho próprio no registo
 *   e código 1, e o orquestrador recria o processo.
 * - **O `Client` da fábrica `ligar`** do `criarTrabalhadores` — o ouvinte vive no
 *   `eventos/trabalhador_bullmq.ts` (`conjuntoDoConsumo`), e não em cada serviço.
 * - **O `pg.Pool`** — `vigiarConjunto`. O conjunto emite `error` quando cai uma
 *   ligação **parada**; uma ligação **emprestada** perde o ouvinte do conjunto
 *   enquanto está fora, e o `error` sai dela. Por isso dois ouvintes: no
 *   conjunto, e em cada cliente quando nasce (achado 7 do KAM-217).
 *
 * O registo é pelo código e pela classe, nunca pela mensagem (`docs/logs.md`).
 *
 * O ensaio de inventário (`tests/ligacoes_pg.test.ts`) falha quando aparece em
 * `services/*\/src` ou aqui um `new Client(` ou `new Pool(` sem um destes.
 */

/**
 * ## Os limites de tempo do consumidor (KAM-462)
 *
 * O envio de uma resposta usa duas ligações: a do consumo, que tranca a linha da
 * `agent_replies`, e a do envio, que escreve na `outbound_messages`. Um terceiro que
 * tranque as duas pela ordem contrária fecha um ciclo que passa pelo processo, e o
 * PostgreSQL não o vê: a 2026-12-24 durou cinco minutos e meio em `staging`. Sem
 * limites, nada o soltava. Os valores são *proposta*:
 *
 * - **5 s por uma tranca.** Acima do `deadlock_timeout` (1 s), para que um impasse que a
 *   base vê continue a sair como impasse.
 * - **15 s por instrução.** As deste caminho são de uma linha, por chave.
 * - **A tranca da conversa não cabe nos 5 s**, e tem prazo próprio: o AGR segura-a o turno
 *   inteiro, e o guarda do envio espera por ele de propósito (ADR-L004). 90 s é o tecto do
 *   próprio AGR para a mesma tranca (`ESPERA_TOTAL_MAXIMA_S`, `trancas.py`).
 * - **30 min de transacção parada no consumo.** É a rede, e não o que solta o ciclo: fica
 *   acima da soma dos prazos de um envio (imagem e texto, com a Meta a responder no fim do
 *   prazo), para nunca cortar um envio lento. Um ensaio faz a conta.
 * - **120 s do lado do cliente** (`query_timeout`), para uma base que deixa de responder na
 *   rede: aí o limite do servidor não chega a ninguém.
 */
const LIMITES_DE_UMA_INSTRUCAO = {
  lock_timeout: 5_000,
  statement_timeout: 15_000,
  query_timeout: 120_000,
} as const;

/** Quanto o guarda do envio espera pela tranca da conversa. Ver a nota de cima. */
export const ESPERA_PELA_CONVERSA_MS = 90_000;

/** Quanto um consumidor espera por abrir uma ligação. Sem prazo, uma base que não responde prendia o lugar. */
export const ESPERA_POR_LIGAR_MS = 10_000;

/**
 * Quantas ligações à base um consumidor de eventos abre, no máximo (KAM-494), *proposta*.
 *
 * Eram dezasseis, uma por fila, e nunca se largavam: os consumidores enchiam a base sozinhos. O número entra na
 * conta do `infra/ligacoes.yaml`, que soma todos os serviços, e um ensaio do `k3s_staging` prende os dois.
 */
export const LIGACOES_POR_CONSUMIDOR = 4;

/** O mesmo, num consumidor de eventos raros (a activação de uma loja, os sinais de confiança, a resposta no painel). */
export const LIGACOES_DE_UM_CONSUMIDOR_LEVE = 2;

/** Uma ligação do consumo. Todos os consumidores a usam: as filas partilham poucas, e uma presa sem fim pára as outras. */
export const LIMITES_DO_CONSUMO = {
  ...LIMITES_DE_UMA_INSTRUCAO,
  idle_in_transaction_session_timeout: 1_800_000,
  connectionTimeoutMillis: ESPERA_POR_LIGAR_MS,
} as const;

/**
 * O conjunto das ligações do envio.
 *
 * O `connectionTimeoutMillis` é também a espera por uma ligação livre: acima da tranca da
 * conversa, para que quem espera atrás de um turno longo não desista antes dele.
 */
export const LIMITES_DO_ENVIO = {
  ...LIMITES_DE_UMA_INSTRUCAO,
  idle_in_transaction_session_timeout: 60_000,
  connectionTimeoutMillis: 120_000,
} as const;

/** O conjunto da identidade: cada ligação serve uma leitura curta, e não espera pela conversa. */
export const LIMITES_DA_IDENTIDADE = { ...LIMITES_DO_ENVIO, connectionTimeoutMillis: 10_000 } as const;

/**
 * As três ligações da entrada das mensagens (KAM-466), que servem todas as lojas, uma mensagem de cada vez.
 *
 * **Sem `query_timeout`, de propósito**: é o cliente que desiste, e a instrução fica a correr na base com a
 * transacção aberta. O consumo e o envio destroem a ligação a seguir; estas vivem o processo inteiro. Uma base
 * que deixa de responder na rede fica para o `error` da ligação, que faz sair o processo (`sairQuandoCair`).
 */
export const LIMITES_DA_ENTRADA = {
  lock_timeout: LIMITES_DE_UMA_INSTRUCAO.lock_timeout,
  statement_timeout: LIMITES_DE_UMA_INSTRUCAO.statement_timeout,
  connectionTimeoutMillis: ESPERA_POR_LIGAR_MS,
} as const;

/**
 * O conjunto do HND (KAM-466). Quem espera por uma ligação livre tem prazo próprio, mais curto, no servidor.
 *
 * **10 s por uma tranca, e não 5**: a publicação de um rascunho segura a dela enquanto fala com o Chatwoot, e a
 * segunda espera pela primeira de propósito (KAM-377). 10 s é quanto o assistente espera pelo HND.
 */
export const LIMITES_DO_HND = {
  ...LIMITES_DE_UMA_INSTRUCAO,
  lock_timeout: 10_000,
  idle_in_transaction_session_timeout: 60_000,
} as const;

/**
 * Um pedido ao `com`, ao `pay` ou ao `onboarding-web` (KAM-539), *proposta*.
 *
 * - **3 s por uma tranca.** Acima do `deadlock_timeout` (1 s), e curto porque a criação de uma encomenda pode tentar
 *   a segunda transacção duas vezes, e as duas esperas cabem nos 8 s do assistente (`TIMEOUT_ESCRITA_POR_OMISSAO_MS`).
 *   O prazo é de cada espera, e não do pedido inteiro. As leituras do assistente desistem antes, aos 2 s.
 * - **8 s por instrução.** São esses mesmos 8 s: depois deles já ninguém espera pela resposta.
 * - **5 s por uma ligação livre.** Acima da tranca, para que quem espera atrás de pedidos presos ainda seja servido.
 *
 * shortcut: com 20 ou mais pedidos presos na mesma linha, dez ligações não chegam e os de outra loja também ouvem
 * «ocupado» ao fim de 5 s; revê-se, com um tecto de pedidos por loja, se `base_ocupada` aparecer no registo de produção.
 *
 * Sem `query_timeout`, pela razão da `LIMITES_DA_ENTRADA` e por outra: um corte do lado do cliente não diz se o
 * `COMMIT` se fez. Um limite do servidor diz sempre que não, e por isso repetir não duplica.
 */
export const LIMITES_DE_UM_PEDIDO = {
  lock_timeout: 3_000,
  statement_timeout: 8_000,
  idle_in_transaction_session_timeout: 60_000,
  connectionTimeoutMillis: 5_000,
} as const;

/**
 * A chave de um pedido do painel (KAM-240): o segundo toque espera pelo primeiro **de propósito**, para devolver a
 * resposta dele. O primeiro segura a chave enquanto fala com outro serviço: gravar um produto são até três chamadas
 * ao COM, de 5 s cada (`TECTO_DO_COM_MS`), e uma leitura das revogações.
 */
export const LIMITES_DA_CHAVE_DO_PEDIDO = {
  ...LIMITES_DE_UM_PEDIDO,
  lock_timeout: 30_000,
  statement_timeout: 35_000,
} as const;

/** O `lock_timeout` e o `statement_timeout` do PostgreSQL. */
const CODIGOS_DE_ESPERA: readonly unknown[] = ["55P03", "57014"];

/** A base desistiu de esperar? É atraso, e não defeito da mensagem: tentar mais tarde resolve. */
export function eLimiteDeEspera(erro: unknown): boolean {
  return typeof erro === "object" && erro !== null && CODIGOS_DE_ESPERA.includes((erro as { code?: unknown }).code);
}

/** O que o `pg` diz quando o `connectionTimeoutMillis` se esgota. Não traz código: um ensaio prende os dois textos. */
const SEM_LIGACAO_LIVRE: readonly string[] = [
  "timeout exceeded when trying to connect",
  "Connection terminated due to connection timeout",
];

/**
 * Esgotou-se a espera por uma tranca, por uma instrução ou por uma ligação livre? A transacção que falhou não gravou
 * nada; o que o mesmo pedido tenha confirmado antes, ficou. Quem atende pedidos responde 503, e nunca uma recusa.
 */
export function eBaseOcupada(erro: unknown): boolean {
  return eLimiteDeEspera(erro) || (erro instanceof Error && SEM_LIGACAO_LIVRE.includes(erro.message));
}

/**
 * Mais uma tentativa para uma transacção que não se pode perder, porque o passo anterior já não se repete: um código
 * que se gastou, uma ligação já feita na Meta. Só repete o que a base não acabou a tempo.
 */
export async function insistirUmaVez<T>(transaccao: () => Promise<T>): Promise<T> {
  try {
    return await transaccao();
  } catch (erro) {
    if (!eBaseOcupada(erro)) throw erro;
    return transaccao();
  }
}

/** O bocado de um `pg.Client` de que os ouvintes precisam. */
export interface EmissorDeErro {
  on(evento: "error", ouvinte: (erro: Error) => void): unknown;
}

/** O bocado de um `pg.Pool` de que os ouvintes precisam. */
export interface ConjuntoDeLigacoes {
  on(evento: "error", ouvinte: (erro: Error) => void): unknown;
  on(evento: "connect", ouvinte: (cliente: EmissorDeErro) => void): unknown;
}

/** O bocado do *logger* de que os ouvintes precisam. */
export interface RegistoDeErro {
  excepcao(erro: unknown, codigo?: string): void;
}

/** O código com que sai um processo cuja ligação de arranque caiu. */
export const SAIDA_DA_LIGACAO_QUE_CAIU = 1;

/**
 * Põe o ouvinte num `Client` de arranque: regista `codigo` e sai com 1.
 *
 * Chama-se logo a seguir ao `new Client(`, antes do `connect()`: um `error`
 * pode chegar a qualquer momento depois de a ligação abrir.
 */
export function sairQuandoCair(
  cliente: EmissorDeErro,
  codigo: string,
  registo: RegistoDeErro,
  sair: (codigo: number) => unknown = (c) => process.exit(c),
): void {
  cliente.on("error", (erro) => {
    registo.excepcao(erro, codigo);
    sair(SAIDA_DA_LIGACAO_QUE_CAIU);
  });
}

/**
 * Põe os dois ouvintes num `pg.Pool`: no conjunto e em cada cliente que nasce.
 *
 * O conjunto já tira a ligação parada que caiu, e a instrução de uma emprestada
 * falha na mesma para quem a fez: aqui só se regista, e o processo continua.
 */
export function vigiarConjunto(pool: ConjuntoDeLigacoes, codigo: string, registo: RegistoDeErro): void {
  pool.on("error", (erro) => registo.excepcao(erro, codigo));
  pool.on("connect", (cliente) => {
    cliente.on("error", (erro) => registo.excepcao(erro, codigo));
  });
}
