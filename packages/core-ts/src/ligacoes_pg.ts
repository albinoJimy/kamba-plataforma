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
 *   `eventos/trabalhador_bullmq.ts` (`ligacaoPorFila`), e não em cada serviço.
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
