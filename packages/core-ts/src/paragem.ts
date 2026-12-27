/**
 * Sair sem cortar pedidos quando o Pod é trocado (KAM-459), no `com` e no `onboarding-web` (KAM-521).
 *
 * Numa instalação o Pod novo já atende quando este recebe o `SIGTERM`, mas quem
 * resolveu o nome há instantes ainda tem o endereço antigo. Por isso continua-se a
 * atender um pouco, e só depois se fecha: os pedidos a meio acabam, e o processo sai.
 *
 * Quem já tinha uma ligação aberta não volta a resolver o nome: a entrada pública reutiliza-a
 * pedido após pedido. Por isso cada resposta depois do sinal pede que se largue a ligação, e
 * nenhum pedido vai a caminho por uma quando a porta fecha (KAM-521).
 *
 * O tecto é o do orquestrador: um pedido que ainda corra aos 30 s é cortado. A
 * importação por CSV corre em fundo e não é um pedido: pára onde estiver, com as
 * linhas feitas inteiras, e retoma-se como em qualquer reinício (`importacao.ts`).
 *
 * Sem isto o Node, que é o processo 1 do contentor, ignora o `SIGTERM`, e o
 * orquestrador mata-o ao fim de 30 s com o que estiver a meio.
 */

/**
 * Quanto se atende depois do sinal. ***Proposta***: o dobro dos 5 s que o resolvedor
 * do cluster deixa guardar um nome. Tem de caber nos 30 s do orquestrador com folga
 * para o último pedido.
 */
export const ATENDER_DEPOIS_DO_SINAL_MS = 10_000;

/** O que se usa do servidor: um `http.Server` serve. */
export interface Fechavel {
  close(feito: () => void): unknown;
  prependListener(
    evento: "request",
    ouvir: (pedido: unknown, resposta: { setHeader(nome: string, valor: string): unknown }) => void,
  ): unknown;
}

/** Atende mais `ms`, deixa de aceitar, espera pelos pedidos a meio e chama `sair`. */
export function pararSemCortar(
  servidor: Fechavel,
  sair: () => void,
  ms: number = ATENDER_DEPOIS_DO_SINAL_MS,
): void {
  servidor.prependListener("request", (_pedido, resposta) => resposta.setHeader("Connection", "close"));
  setTimeout(() => servidor.close(sair), ms);
}
