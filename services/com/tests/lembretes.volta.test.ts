/**
 * A volta do *job* dos lembretes e a saída, com duplos (KAM-438).
 *
 * O que precisa da base — as trancas, a chave única, a RLS, o reinício do processo —
 * mede-se em `db/tests_servicos/test_lembretes.py`, com o mesmo `varrer.ts`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  SQL_ADIADO,
  SQL_CONVERSA,
  SQL_EMITIDO,
  SQL_ESCREVER_RESPOSTA,
  SQL_SALTADO,
  SQL_TRANCAR_LEMBRETE,
} from "../src/lembretes/consultas.ts";
import { lembretesLigados, type ClienteSql, type Desfecho, type Tratador } from "../src/lembretes/contrato.ts";
import { MARGEM_DA_JANELA_MS, pelaResposta } from "../src/lembretes/saida.ts";
import { ADIAMENTO_MS, darVolta, DURACAO_DA_VOLTA_MS, type Observacao } from "../src/lembretes/volta.ts";
import type { CorpoDeTemplate, CorpoLivre } from "@kamba/core-ts/outbound";

const T = "11111111-1111-4111-8111-111111111111";
const L = "22222222-2222-4222-8222-222222222222";
const R = "33333333-3333-4333-8333-333333333333";
const C = "44444444-4444-4444-8444-444444444444";
const V = "55555555-5555-4555-8555-555555555555";
const AGORA = new Date("2026-11-10T09:00:00.000Z");
const mais = (min: number): Date => new Date(AGORA.getTime() + min * 60_000);

interface Montagem {
  readonly enviarAt?: Date;
  readonly validadeAte?: Date;
  readonly motivo?: string | null;
  readonly trancado?: boolean;
  readonly desfecho?: Desfecho | Error;
}

async function volta(m: Montagem) {
  const sqls: [string, readonly unknown[]][] = [];
  const ordem: string[] = [];
  const vistas: Observacao[] = [];
  const cliente: ClienteSql = {
    async query(sql, params = []) {
      sqls.push([sql, params]);
      if (sql !== SQL_TRANCAR_LEMBRETE) return { rows: [] };
      ordem.push("lembrete");
      if (m.trancado === false) return { rows: [] };
      const linha = {
        contact_id: C,
        enviar_at: m.enviarAt ?? mais(-3),
        validade_ate: m.validadeAte ?? mais(120),
        motivo: m.motivo ?? null,
      };
      return { rows: [linha] };
    },
  };
  let tratou = 0;
  const tratador: Tratador = {
    trancar: async () => void ordem.push("referencia"),
    tratar: async () => {
      tratou += 1;
      if (m.desfecho instanceof Error) throw m.desfecho;
      return m.desfecho ?? { tipo: "emitido", chave: "k" };
    },
  };
  const r = await darVolta({
    semTenant: async () => [{ reminder_id: L, tenant_id: T, tipo: "marcacao", referencia_id: R }],
    noTenant: async (_t, trabalho) => trabalho(cliente),
    tratadores: { marcacao: tratador },
    agora: () => AGORA,
    observar: (_v, o) => vistas.push(o),
  });
  const de = (sql: string) => sqls.filter(([s]) => s === sql).map(([, p]) => p);
  return { r, de, ordem, vistas, tratou: () => tratou };
}

test("emitido: grava a chave e regista o atraso contra a hora marcada", async () => {
  const v = await volta({ enviarAt: mais(-42) });
  assert.deepEqual(v.r, { lidos: 1, emitidos: 1, falhados: 0 });
  assert.deepEqual(v.de(SQL_EMITIDO), [[T, L, "k"]]);
  assert.deepEqual(v.vistas, [{ desfecho: "emitido", atrasoMs: 42 * 60_000 }]);
});

test("tranca a marcacao antes do lembrete, como quem cancela", async () => {
  assert.deepEqual((await volta({})).ordem, ["referencia", "lembrete"]);
});

test("adiado: um quarto de hora depois, com o motivo, e nunca para la da validade", async () => {
  const desfecho: Desfecho = { tipo: "adiado", motivo: "CONVERSA_PAUSADA" };
  const longe = await volta({ desfecho });
  assert.deepEqual(longe.de(SQL_ADIADO), [
    [T, L, "CONVERSA_PAUSADA", new Date(AGORA.getTime() + ADIAMENTO_MS).toISOString()],
  ]);
  const perto = await volta({ desfecho, validadeAte: mais(4) });
  assert.equal(perto.de(SQL_ADIADO)[0]?.[3], mais(4).toISOString());
});

test("a hora passou: salta sem tratar, com o motivo que o travou", async () => {
  for (const [motivo, esperado] of [["WINDOW_CLOSED", "WINDOW_CLOSED"], [null, "FORA_DE_TEMPO"]] as const) {
    const v = await volta({ motivo, validadeAte: AGORA });
    assert.equal(v.tratou(), 0);
    assert.deepEqual(v.de(SQL_SALTADO), [[T, L, esperado]]);
  }
});

test("o que outra volta tratou nao se trata outra vez", async () => {
  const v = await volta({ trancado: false });
  assert.equal(v.tratou(), 0);
  assert.deepEqual(v.vistas, [{ desfecho: "de_outra_volta" }]);
});

test("um lembrete que falha conta, diz o erro e vai para tras na fila", async () => {
  const erro = new Error("ligacao caida");
  const v = await volta({ desfecho: erro });
  assert.deepEqual(v.r, { lidos: 1, emitidos: 0, falhados: 1 });
  assert.deepEqual(v.vistas, [{ desfecho: "falhado", erro }]);
  assert.deepEqual(v.de(SQL_ADIADO), [[T, L, "FALHA_TECNICA", mais(15).toISOString()]]);
});

test("le lotes ate acabarem os vencidos, e para ao fim do tempo da volta", async () => {
  const cheia = (n: number) => Array.from({ length: n }, () => ({ reminder_id: L, tenant_id: T, tipo: "marcacao", referencia_id: R }));
  const correr = async (lotes: number[], passoMs: number) => {
    let i = 0;
    let relogio = AGORA.getTime();
    const r = await darVolta({
      semTenant: async () => {
        relogio += passoMs;
        return cheia(lotes[i++] ?? 0);
      },
      noTenant: async (_t, trabalho) => trabalho({ query: async () => ({ rows: [] }) }),
      tratadores: { marcacao: { trancar: async () => {}, tratar: async () => ({ tipo: "adiado", motivo: "X" }) } },
      agora: () => new Date(relogio),
    }, 2);
    return r.lidos;
  };
  assert.equal(await correr([2, 2, 1, 2], 0), 5);
  assert.equal(await correr([2, 2, 2, 2], DURACAO_DA_VOLTA_MS / 2), 4);
});

test("a flag nasce desligada", () => {
  assert.equal(lembretesLigados({}), false);
  assert.equal(lembretesLigados({ KAMBA_LEMBRETES: "true" }), false);
  assert.equal(lembretesLigados({ KAMBA_LEMBRETES: "ligada" }), true);
});

// ------------------------------------------------------------------ a saida

async function sair(conversa: Record<string, unknown>, corpo: CorpoLivre | CorpoDeTemplate, template: Record<string, unknown> | null = null) {
  const sqls: [string, readonly unknown[]][] = [];
  const cliente: ClienteSql = {
    async query(sql, params = []) {
      sqls.push([sql, params]);
      if (sql === SQL_CONVERSA) {
        const base = { mode: "bot", window_expires_at: mais(60), estado_tenant: "ativo", estado_canal: "ativo", parou: false };
        return { rows: [{ ...base, ...conversa }] };
      }
      if (sql === SQL_ESCREVER_RESPOSTA) return { rows: [{ reply_id: L }] };
      return { rows: template === null ? [] : [template] };
    },
  };
  const r = await pelaResposta(cliente, {
    agora: AGORA,
    validadeAte: mais(120),
    textoDoTemplate: (p) => `corpo ${p.join("|")}`,
  }).enviar({
    tenantId: T,
    channelId: R,
    contactId: C,
    conversationId: V,
    phoneNumberId: "1",
    idempotencyKey: "k",
    corpo,
    doBot: true,
    turnoIniciadoEm: AGORA,
  });
  return { r, escritas: sqls.filter(([s]) => s === SQL_ESCREVER_RESPOSTA).map(([, p]) => p) };
}

const LIVRE: CorpoLivre = { tipo: "texto", texto: "ola" };
const TEMPLATE: CorpoDeTemplate = { tipo: "template", nome: "lembrete_marcacao", idioma: "pt_PT", parametros: ["Corte", "x", "y"] };
const APROVADO = { name: "lembrete_marcacao", lang: "pt_PT", category: "utility", status: "approved", quality: "high", bloqueado_em: null };

test("a pausa, a pessoa e o PARAR nao escrevem nada, cada um com o seu motivo", async () => {
  for (const [conversa, motivo] of [
    [{ mode: "pausada", parou: true }, "CONTACTO_PAROU"],
    [{ mode: "pausada" }, "CONVERSA_PAUSADA"],
    [{ mode: "dono" }, "CONVERSA_COM_PESSOA"],
    [{ mode: "humano" }, "CONVERSA_COM_PESSOA"],
  ] as const) {
    const { r, escritas } = await sair(conversa, LIVRE);
    assert.equal(r.ok ? null : r.motivo, motivo);
    assert.equal(escritas.length, 0);
  }
});

test("texto livre so com a janela a durar mais do que a margem", async () => {
  const limite = new Date(AGORA.getTime() + MARGEM_DA_JANELA_MS);
  const justa = await sair({ window_expires_at: limite }, LIVRE);
  assert.equal(justa.r.ok ? null : justa.r.motivo, "WINDOW_CLOSED");
  const folgada = await sair({ window_expires_at: new Date(limite.getTime() + 1) }, LIVRE);
  assert.equal(folgada.r.ok, true);
  assert.deepEqual(folgada.escritas[0]?.slice(4, 9), ["ola", AGORA.toISOString(), null, [], mais(120).toISOString()]);
});

test("com a janela fechada so sai o template aprovado, e a linha leva o texto por extenso", async () => {
  const semLinha = await sair({ window_expires_at: null }, TEMPLATE);
  assert.equal(semLinha.r.ok ? null : semLinha.r.motivo, "TEMPLATE_NOT_APPROVED");
  const pendente = await sair({ window_expires_at: null }, TEMPLATE, { ...APROVADO, status: "pending" });
  assert.equal(pendente.r.ok ? null : pendente.r.motivo, "TEMPLATE_NOT_APPROVED");
  const { r, escritas } = await sair({ window_expires_at: null }, TEMPLATE, APROVADO);
  assert.equal(r.ok, true);
  assert.deepEqual(escritas[0]?.slice(4, 8), ["corpo Corte|x|y", AGORA.toISOString(), "lembrete_marcacao", ["Corte", "x", "y"]]);
});
