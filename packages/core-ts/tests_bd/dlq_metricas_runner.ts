/**
 * O que o líder do consumidor publica sobre a DLQ, lido uma vez (KAM-465).
 *
 * Não é um teste: é o que `db/tests_eventos_consumo/` lança para comparar as
 * métricas com o que pôs na tabela. A idade calcula-se em SQL, e uma base falsa
 * não diz se o SQL está certo.
 *
 *   KAMBA_CONSUMIDOR_OPS_DB_URL  ligação ao PostgreSQL como `kamba_batch` (obrigatória)
 *   KAMBA_DLQ_REGISTO            ficheiro onde fica uma linha JSON com as métricas
 */

import { appendFileSync } from 'node:fs';

import { Client } from 'pg';

import { publicarAbertas } from '../src/eventos/dlq.ts';
import { Metricas } from '../src/eventos/metricas.ts';

const bd = new Client({ connectionString: process.env.KAMBA_CONSUMIDOR_OPS_DB_URL });
await bd.connect();
const metricas = new Metricas();
await publicarAbertas(bd, metricas);
await bd.end();
const registo = process.env.KAMBA_DLQ_REGISTO ?? '';
if (registo !== '') appendFileSync(registo, `${JSON.stringify(metricas.ler())}\n`, 'utf8');
