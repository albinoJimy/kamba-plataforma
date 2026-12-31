/**
 * A comparação dos recursos de fora com as lojas da base (KAM-537, ponto a), como `kamba_batch`.
 *
 * O que está lá fora dá-se à mão; o que se ensaia é de quem a base diz que cada um é.
 */

import assert from "node:assert/strict";
import { randomBytes, randomInt, randomUUID } from "node:crypto";
import { after, before, describe, it } from "node:test";

import type pg from "pg";

import {
  ListaIncompletaError,
  RECURSOS_DE_UMA_LOJA,
  procurarOrfaos,
  type ClienteSql,
  type FontesDosOrfaos,
  type RecursoVisto,
} from "../src/provisioning/index.ts";
import { apagarLojas, criarCanal, criarTenant, ligar } from "./apoio.ts";

/** Todos os recursos de uma loja, com a conta dela, e só um que falha se `partida` o disser. */
function fontes(visto: readonly RecursoVisto[], partida?: string): FontesDosOrfaos {
  return Object.fromEntries(
    RECURSOS_DE_UMA_LOJA.map((r) => [
      r,
      async () => {
        if (r === partida) throw new TypeError("a meio da lista");
        return r === "conta_atendimento" ? visto : visto.map(({ tenantId }) => ({ tenantId }));
      },
    ]),
  ) as unknown as FontesDosOrfaos;
}

describe("os recursos sem loja contra a base (KAM-537)", () => {
  let admin: pg.Client;
  let app: pg.Client;
  let batch: pg.Client;
  const criadas: string[] = [];

  before(async () => {
    [admin, app, batch] = await Promise.all([ligar("admin"), ligar("app"), ligar("batch")]);
  });
  after(async () => {
    try {
      await apagarLojas(admin, criadas);
    } finally {
      await Promise.all([admin?.end(), app?.end(), batch?.end()]);
    }
  });

  /** Uma loja com a conta registada. */
  async function loja(o: { fase?: string; fechadaHaH?: number; conta?: boolean } = {}): Promise<{ tenantId: string; conta: number }> {
    const tenantId = await criarTenant(admin, "orfaos");
    criadas.push(tenantId);
    const conta = randomInt(1_000_000, 2_000_000_000);
    if (o.conta !== false) {
      await admin.query(
        `INSERT INTO platform.handoff_accounts (tenant_id, provedor, account_id, inbox_id, bot_id, provider_user_id, token_ref, user_token_ref)
         VALUES ($1, 'chatwoot', $2, $3, $4, $5, $6, $7)`,
        [tenantId, conta, conta + 1, conta + 2, conta + 3, `chatwoot_bot_token/${tenantId}`, `chatwoot_user_token/${tenantId}`],
      );
    }
    if (o.fase !== undefined) {
      await admin.query(
        `INSERT INTO platform.onboarding_case
           (id, tenant_id, fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac)
         VALUES ($1, $2, $3, 'convite', 'Loja da Ana', 'alimentar', $4, $5, $4, $6)`,
        [randomUUID(), tenantId, o.fase, randomBytes(40), randomBytes(32), randomBytes(32)],
      );
      // A hora da fase é da base: só com os *triggers* parados se recua.
      await admin.query("SET session_replication_role = replica");
      await admin.query("UPDATE platform.onboarding_case SET fase_at = now() - make_interval(hours => $2) WHERE tenant_id = $1", [tenantId, o.fechadaHaH ?? 0]);
      await admin.query("SET session_replication_role = origin");
    }
    return { tenantId, conta };
  }
  const encerrar = async (tenantId: string, revogacao: string, purga: string) => {
    await admin.query("UPDATE platform.tenants SET estado = 'encerrado' WHERE id = $1", [tenantId]);
    await admin.query(
      "INSERT INTO platform.offboarding_run (tenant_id, fase, estado, prazo_at) VALUES ($1, 'revogacao', $2, now()), ($1, 'purga', $3, now())",
      [tenantId, revogacao, purga],
    );
  };
  const procurar = (visto: readonly RecursoVisto[], partida?: string, sql: pg.Client = batch) =>
    procurarOrfaos({ sql: sql as unknown as ClienteSql, fontes: fontes(visto, partida) });
  const deQuem = (r: Awaited<ReturnType<typeof procurar>>[keyof Awaited<ReturnType<typeof procurar>>]) =>
    "falha" in r ? r.falha : r.orfaos.map((o) => o.tenantId);

  it("uma chave, uma conta e um segredo sem loja contam-se; os de tres lojas nao", async () => {
    const lojas = [await loja(), await loja({ fase: "aguarda_es" }), await loja({ conta: false })];
    const solto = { tenantId: randomUUID(), conta: 7 };
    const r = await procurar([...lojas, solto]);
    for (const recurso of RECURSOS_DE_UMA_LOJA) assert.deepEqual(deQuem(r[recurso]), [solto.tenantId], recurso);
  });

  it("um nome que nao e de loja nenhuma conta-se, e a conta registada vale com qualquer nome", async () => {
    const a = await loja();
    const r = await procurar([{ tenantId: null, conta: a.conta }, { tenantId: null, conta: 8 }, { tenantId: a.tenantId, conta: 9 }]);
    assert.deepEqual("orfaos" in r.conta_atendimento && r.conta_atendimento.orfaos.map((o) => o.conta), [8, 9], "a segunda conta da mesma loja nao e dela");
    assert.deepEqual(deQuem(r.chave_llm), [null, null]);
  });

  it("um registo fechado sem loja so conta passado um dia, e nunca com o numero ligado", async () => {
    const [ha23, ha25, comCanal] = [
      await loja({ fase: "cancelado", fechadaHaH: 23 }),
      await loja({ fase: "abandonado", fechadaHaH: 25 }),
      await loja({ fase: "abandonado", fechadaHaH: 25 }),
    ];
    await criarCanal(admin, comCanal.tenantId);
    const r = await procurar([ha23, ha25, comCanal]);
    for (const recurso of RECURSOS_DE_UMA_LOJA) assert.deepEqual(deQuem(r[recurso]), [ha25.tenantId], recurso);
  });

  it("numa loja encerrada a chave conta depois da revogacao, e o atendimento so depois da purga", async () => {
    const [porRevogar, porPurgar, purgada, viva] = [await loja(), await loja(), await loja(), await loja()];
    await encerrar(porRevogar.tenantId, "em_curso", "pendente");
    await encerrar(porPurgar.tenantId, "concluida", "pendente");
    await encerrar(purgada.tenantId, "concluida", "concluida");
    const r = await procurar([porRevogar, porPurgar, purgada, viva]);
    for (const recurso of ["chave_llm", "segredo_llm"] as const) assert.deepEqual(deQuem(r[recurso]), [porPurgar.tenantId, purgada.tenantId]);
    for (const recurso of ["conta_atendimento", "segredo_atendimento"] as const) assert.deepEqual(deQuem(r[recurso]), [purgada.tenantId]);
  });

  it("uma lista que falha nao da zero, e nao tira a contagem as outras", async () => {
    const [viva, solto] = [await loja(), { tenantId: randomUUID(), conta: 6 }];
    const r = await procurar([viva, solto], "chave_llm");
    assert.deepEqual(r.chave_llm, { falha: "TypeError" });
    for (const recurso of ["conta_atendimento", "segredo_llm", "segredo_atendimento"] as const) assert.deepEqual(deQuem(r[recurso]), [solto.tenantId]);
  });

  it("uma lista vazia, com lojas que criaram os seus, e a de outro sitio", async () => {
    const { tenantId } = await loja({ fase: "aguarda_es" });
    await admin.query(
      `INSERT INTO platform.provisioning_step (onboarding_id, tenant_id, step, status, attempt)
       SELECT c.id, c.tenant_id, s, 'concluido', 1 FROM platform.onboarding_case c, unnest(ARRAY['chave_llm', 'conta_atendimento']) s
        WHERE c.tenant_id = $1`,
      [tenantId],
    );
    const r = await procurar([]);
    for (const recurso of RECURSOS_DE_UMA_LOJA) assert.deepEqual(r[recurso], { falha: "nenhum_dos_esperados" });
  });

  it("com um papel que nao ve todas as lojas, para", async () => {
    await assert.rejects(procurar([], undefined, app), (e) => e instanceof ListaIncompletaError || (e as { code?: string }).code === "42501");
    const cego = { query: async () => ({ rows: [{ atravessa: false, tenant_id: null, conta: null }] }) } as unknown as pg.Client;
    await assert.rejects(procurar([], undefined, cego), (e) => (e as ListaIncompletaError).motivo === "sem_papel_de_lote");
  });
});
