/**
 * A ponte da fila para o HTTP, que o `db/tests_eventos_consumo/` lança (KAM-492).
 *
 *   KAMBA_QUEUE_URL        ligação à fila
 *   KAMBA_PONTE_CONSUMERS  os consumidores, separados por vírgulas
 *   KAMBA_PONTE_ALVO       o endereço que recebe os eventos
 *
 * Não se lança o `services/worker-canal/src/ponte.ts`: esse carrega o `dist` do `@kamba/core-ts`, e a prova por
 * mutação só muda o `src`. Os `import` são relativos, pela razão do `consumidor_runner.ts`.
 */

import { criarPonte } from '../src/eventos/ponte_bullmq.ts';

function exigir(nome: string): string {
  const valor = (process.env[nome] ?? '').trim();
  if (valor === '') throw new Error(`falta a variável de ambiente ${nome}`);
  return valor;
}

const ponte = criarPonte({
  url: exigir('KAMBA_QUEUE_URL'),
  consumidores: exigir('KAMBA_PONTE_CONSUMERS').split(','),
  alvo: exigir('KAMBA_PONTE_ALVO'),
  credencial: () => Promise.resolve('ensaio'),
});

for (const sinal of ['SIGTERM', 'SIGINT'] as const) {
  process.once(sinal, () => void ponte.fechar().then(() => process.exit(0)));
}
