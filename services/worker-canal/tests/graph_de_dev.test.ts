/**
 * A base da Graph fora do `outbound` (KAM-345): a entrada envia ao Graph falso só em `dev`.
 */

import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { BaseDaGraphRecusadaError, VARIAVEL_DA_BASE_DA_GRAPH, baseDaGraphNoAmbiente } from '../src/graph_de_dev.ts';

describe('baseDaGraphNoAmbiente (KAM-345)', () => {
  it('em dev devolve a origem, e sem a variável a omissão', () => {
    assert.equal(baseDaGraphNoAmbiente('dev', { [VARIAVEL_DA_BASE_DA_GRAPH]: 'http://127.0.0.1:3026' }), 'http://127.0.0.1:3026');
    assert.equal(baseDaGraphNoAmbiente('dev', {}), undefined);
  });

  it('fora de dev a variável definida recusa, com qualquer valor', () => {
    for (const ambiente of ['staging', 'prod']) {
      assert.throws(
        () => baseDaGraphNoAmbiente(ambiente, { [VARIAVEL_DA_BASE_DA_GRAPH]: 'http://127.0.0.1:3026' }),
        BaseDaGraphRecusadaError,
      );
      assert.equal(baseDaGraphNoAmbiente(ambiente, {}), undefined);
    }
  });

  it('em dev um valor sem forma recusa e não cai na Graph real', () => {
    assert.throws(() => baseDaGraphNoAmbiente('dev', { [VARIAVEL_DA_BASE_DA_GRAPH]: 'http://x/caminho' }), BaseDaGraphRecusadaError);
  });
});
