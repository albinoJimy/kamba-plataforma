/**
 * A base da Graph de `dev` (KAM-265), partilhada pelos processos que enviam ao cliente.
 *
 * Nasceu no `consumidor.ts`; o KAM-346 tira-a de lá para a entrada (o aviso do
 * consentimento e a `mensagem_estatica`) enviar ao mesmo Graph falso nas jornadas do
 * cliente. As regras são as de sempre: só em `dev`, e só uma origem.
 */

/**
 * A base da Graph, **só em `dev`** (KAM-265, nome *proposta*): é por ela que o
 * *compose* de dev aponta o envio ao Graph falso do `tools/meta-sim`. Fora de `dev`
 * a variável definida, com que valor for, recusa o arranque: uma base trocada levava
 * o *token* do canal e a resposta ao cliente para onde ela dissesse.
 */
export const VARIAVEL_DA_BASE_DA_GRAPH = 'KAMBA_META_GRAPH_BASE';

/** A base da Graph configurada onde não pode, ou sem forma (KAM-265). A mensagem não leva o valor. */
export class BaseDaGraphRecusadaError extends Error {
  override readonly name = 'BaseDaGraphRecusadaError';

  constructor(motivo: string) {
    super(`arranque recusado: ${VARIAVEL_DA_BASE_DA_GRAPH} ${motivo}`);
  }
}

/**
 * A base da Graph de `dev`, ou `undefined` sem a variável: a omissão do cliente.
 *
 * Um valor vazio ou sem forma **recusa**, e não cai na omissão, que é a Graph real.
 */
export function baseDaGraph(env: Readonly<Record<string, string | undefined>>): string | undefined {
  const bruto = env[VARIAVEL_DA_BASE_DA_GRAPH];
  if (bruto === undefined) return undefined;
  const url = URL.canParse(bruto) ? new URL(bruto) : null;
  // Só a origem: um caminho, uma consulta ou uma credencial no URL não se usam.
  if (url === null || !['http:', 'https:'].includes(url.protocol) || `${url.origin}/` !== url.href) {
    throw new BaseDaGraphRecusadaError('tem de ser uma origem http ou https, sem mais nada');
  }
  return url.origin;
}

/**
 * A base da Graph de um processo que não é o `outbound` (KAM-346): fora de `dev` a variável
 * definida recusa, como no `ambienteDoOutbound`; em `dev`, a do `baseDaGraph`.
 */
export function baseDaGraphNoAmbiente(
  ambiente: string,
  env: Readonly<Record<string, string | undefined>>,
): string | undefined {
  if (ambiente !== 'dev') {
    if (env[VARIAVEL_DA_BASE_DA_GRAPH] !== undefined) throw new BaseDaGraphRecusadaError('só existe em dev');
    return undefined;
  }
  return baseDaGraph(env);
}
