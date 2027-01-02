/**
 * Fechar os registos que o dono deixou parados (KAM-537, ponto b), como `kamba_batch` e contra a base.
 *
 * Um registo por fase de espera, com 13 e com 15 dias; e cada razão por que a vez não é do dono.
 */

import assert from "node:assert/strict";
import { randomBytes, randomUUID } from "node:crypto";
import { after, before, describe, it } from "node:test";

import type pg from "pg";

import { abandonarParados } from "../../../services/onboarding-web/src/lote/documentos/abandono.ts";
import { SQL_ABANDONAR } from "../../../services/onboarding-web/src/lote/documentos/ciclo.ts";
import { SQL_AVISO_ULTRAPASSADO } from "../../../services/onboarding-web/src/lote/documentos/avisos.ts";
import { SQL_CASOS_POR_DESFAZER } from "../src/provisioning/ciclo.ts";
import { aceitarVigentes, apagarLojas, criarCanal, ligar, poolDe } from "./apoio.ts";

const SEM_AVISO = ["registo", "otp_pendente"];
const COM_AVISO = ["kyc_pendente", "em_revisao", "aguarda_es", "aguarda_catalogo", "aguarda_teste"];
const DE_NINGUEM = ["lista_espera", "aprovado", "provisionando", "rejeitado", "activo", "cancelado"];

interface Registo {
  readonly id: string;
  readonly tenant: string;
}

describe("os registos parados contra a base (KAM-537)", () => {
  let admin: pg.Client;
  let lote: pg.Pool;
  const criadas: string[] = [];

  before(async () => {
    admin = await ligar("admin");
    lote = poolDe("batch", 4);
  });
  after(async () => {
    try {
      await apagarLojas(admin, criadas);
    } finally {
      await Promise.all([admin?.end(), lote?.end()]);
    }
  });

  /** Escreve com as horas à mão, que os *triggers* da base não deixam. */
  async function semRegras<T>(fazer: () => Promise<T>): Promise<T> {
    await admin.query("SET session_replication_role = replica");
    try {
      return await fazer();
    } finally {
      await admin.query("SET session_replication_role = origin");
    }
  }

  async function registo(fase: string, dias: number, o: { avisoHa?: number; semLoja?: boolean } = {}): Promise<Registo> {
    const [id, tenant] = [randomUUID(), randomUUID()];
    criadas.push(tenant);
    if (o.semLoja !== true) await admin.query("INSERT INTO platform.tenants (id, tipo, nome) VALUES ($1, 'pme', 'Loja de ensaio')", [tenant]);
    await admin.query(
      `INSERT INTO platform.onboarding_case (id, tenant_id, fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac)
       VALUES ($1, $2, $3, 'convite', 'Loja da Ana', 'alimentar', $4, $5, $4, $6)`,
      [id, tenant, fase, randomBytes(40), randomBytes(32), randomBytes(32)],
    );
    // Em revisão, só a quem uma pessoa já aprovou os documentos e faltam os contratos é que a vez é do dono.
    if (fase === "em_revisao") await soFaltamContratos({ id, tenant }, dias);
    await semRegras(() => admin.query("UPDATE platform.onboarding_case SET fase_at = now() - make_interval(days => $2) WHERE id = $1", [id, dias]));
    if (o.avisoHa !== undefined) await avisado(id, o.avisoHa);
    return { id, tenant };
  }
  const avisado = (id: string, ha: number) =>
    admin.query(
      `INSERT INTO platform.onboarding_aviso (onboarding_id, tenant_id, aviso, criado_at, enviado_at)
       SELECT id, tenant_id, 'vai_fechar', now() - make_interval(days => $2), now() - make_interval(days => $2) FROM platform.onboarding_case WHERE id = $1`,
      [id, ha],
    );
  const documento = (r: Registo, tipo: string, resultado: string, dias: number) =>
    admin.query(
      `INSERT INTO platform.kyc_check (onboarding_id, tenant_id, doc_tipo, doc_ref, sha256, resultado, versao_regras, criado_at)
       VALUES ($1, $2, $3, $4, $5, $6, '1.0.0', now() - make_interval(days => $7))`,
      [r.id, r.tenant, tipo, `t/${r.tenant}/kyc_documento/2026/11/${randomUUID()}`, randomBytes(32), resultado, dias],
    );
  async function soFaltamContratos(r: Registo, dias: number): Promise<void> {
    await documento(r, "bi", "k1_ok", dias);
    await admin.query(
      `INSERT INTO platform.screening_decision (tenant_id, onboarding_id, sujeito_tipo, sujeito_ref, decisao, regras, versao_politica, origem, conteudo_sha256)
       VALUES ($1, $2, 'categoria', 'alimentar', 'permitida', ARRAY['alimentar'], '1.0.0+ensaio', 'regra', $3)`,
      [r.tenant, r.id, randomBytes(32)],
    );
  }
  /** Um caso de revisão, com a última decisão há `dias`, se a houver. */
  async function revisao(r: Registo, o: { decisao?: string; dias?: number; tipo?: string } = {}): Promise<string> {
    const id = randomUUID();
    await semRegras(async () => {
      await admin.query(
        `INSERT INTO platform.review_case (id, tenant_id, onboarding_id, tipo, prioridade, motivo_codigo, motivo_interno, motivo_publico, estado, fila_at, sla_alerta_at, sla_due_at)
         VALUES ($1, $2, $3, $4, 3, 'ensaio', 'ensaio', 'informacao_em_falta', 'aberto', now() - interval '40 days', now() - interval '39 days', now() - interval '39 days')`,
        [id, r.tenant, r.id, o.tipo ?? "kyc"],
      );
      if (o.decisao !== undefined) {
        await admin.query(
          "INSERT INTO platform.review_decision_log (case_id, tenant_id, revisor_id, decisao, regra, em) VALUES ($1, $2, $3, $4, 'ensaio', now() - make_interval(days => $5))",
          [id, r.tenant, randomUUID(), o.decisao, o.dias ?? 0],
        );
      }
    });
    return id;
  }
  const correr = (...so: Registo[]) => abandonarParados(lote as never, { so: so.map((r) => r.id) });
  const fase = async (r: Registo) => (await admin.query("SELECT fase FROM platform.onboarding_case WHERE id = $1", [r.id])).rows[0].fase as string;
  const avisos = async (r: Registo) =>
    (await admin.query("SELECT count(*)::int AS n FROM platform.onboarding_aviso WHERE onboarding_id = $1 AND aviso = 'vai_fechar'", [r.id])).rows[0].n as number;
  const nada = { avisados: 0, abandonados: 0, falhados: 0 };

  it("com os quatro contratos publicados, cada fase de espera fica com 13 dias e fecha com 15", async () => {
    await aceitarVigentes(admin, (await registo("activo", 0)).tenant);
    for (const f of [...SEM_AVISO, ...COM_AVISO]) {
      const aviso = COM_AVISO.includes(f) ? 3 : undefined;
      const [treze, quinze] = [await registo(f, 13, { ...(aviso === undefined ? {} : { avisoHa: 2 }) }), await registo(f, 15, { ...(aviso === undefined ? {} : { avisoHa: aviso }) })];
      assert.deepEqual(await correr(treze, quinze), { avisados: 0, abandonados: 1, falhados: 0 }, f);
      assert.deepEqual([await fase(treze), await fase(quinze)], [f, "abandonado"]);
      // Repetir não faz nada.
      assert.deepEqual(await correr(treze, quinze), nada, f);
    }
  });

  it("uma fase em que o dono nao pode fazer nada nunca fecha", async () => {
    for (const f of DE_NINGUEM) {
      const r = await registo(f, 60, { avisoHa: 4 });
      assert.deepEqual(await correr(r), nada, f);
      assert.equal(await fase(r), f);
    }
  });

  it("avisa ao dia 11, uma vez, e sem o aviso entregue ha tres dias nao fecha", async () => {
    const [dez, r] = [await registo("aguarda_es", 10), await registo("aguarda_es", 60)];
    assert.deepEqual(await correr(dez, r), { avisados: 1, abandonados: 0, falhados: 0 });
    assert.deepEqual(await correr(dez, r), nada);
    assert.deepEqual([await avisos(dez), await avisos(r)], [0, 1]);
    // Escrito há muito e por entregar, com os SMS em baixo: não fecha.
    await admin.query("UPDATE platform.onboarding_aviso SET criado_at = now() - interval '9 days' WHERE onboarding_id = $1", [r.id]);
    assert.deepEqual(await correr(r), nada);
    await admin.query("UPDATE platform.onboarding_aviso SET enviado_at = now() - interval '2 days' WHERE onboarding_id = $1", [r.id]);
    assert.deepEqual(await correr(r), nada);
    await admin.query("UPDATE platform.onboarding_aviso SET enviado_at = now() - interval '3 days' WHERE onboarding_id = $1", [r.id]);
    assert.equal((await correr(r)).abandonados, 1);
  });

  it("sem o telefone provado nao ha aviso", async () => {
    const r = await registo("otp_pendente", 12, { semLoja: true });
    assert.deepEqual(await correr(r), nada);
    assert.equal(await avisos(r), 0);
  });

  it("um passo do dono recomeca a conta, desmente o aviso, e pede outro", async () => {
    const r = await registo("kyc_pendente", 40, { avisoHa: 5 });
    const vale = async () =>
      (await lote.query(`SELECT NOT ${SQL_AVISO_ULTRAPASSADO} AS vale FROM platform.onboarding_aviso a WHERE a.onboarding_id = $1 ORDER BY a.criado_at`, [r.id])).rows.map((l) => l.vale);
    assert.deepEqual(await vale(), [true]);
    await documento(r, "bi", "pendente", 1);
    assert.deepEqual(await vale(), [false]);
    assert.deepEqual(await correr(r), nada);
    await semRegras(() => admin.query("UPDATE platform.kyc_check SET criado_at = now() - interval '12 days' WHERE onboarding_id = $1", [r.id]));
    await semRegras(() => admin.query("UPDATE platform.onboarding_aviso SET criado_at = now() - interval '20 days', enviado_at = now() - interval '20 days' WHERE onboarding_id = $1", [r.id]));
    assert.deepEqual(await correr(r), { avisados: 1, abandonados: 0, falhados: 0 });
    assert.deepEqual(await vale(), [false, true]);
  });

  it("quem espera pela KAMBA nunca fecha", async () => {
    const parado = (f = "kyc_pendente") => registo(f, 60, { avisoHa: 4 });
    const esperas: Record<string, Registo> = {};
    esperas["um caso de revisao aberto"] = await parado();
    await revisao(esperas["um caso de revisao aberto"]!);
    esperas["um caso de outra lista"] = await parado("aguarda_es");
    await revisao(esperas["um caso de outra lista"]!, { tipo: "es_falhado" });
    esperas["os quatro documentos por avaliar"] = await parado();
    for (const t of ["bi", "nif", "alvara", "banco"]) await documento(esperas["os quatro documentos por avaliar"]!, t, "pendente", 50);
    // KAM-692: o que se pediu as vezes todas sem se ler conta como mandado, e quem o ve e uma pessoa.
    const esgotado = (esperas["um documento esgotado e os outros tres avaliados"] = await parado());
    for (const t of ["nif", "nif", "nif"]) await documento(esgotado, t, "ilegivel", 50);
    for (const t of ["bi", "alvara", "banco"]) await documento(esgotado, t, "pendente", 50);
    esperas["o documento pedido que ja mandou"] = await parado();
    await revisao(esperas["o documento pedido que ja mandou"]!, { decisao: "pedir_info", dias: 30 });
    await documento(esperas["o documento pedido que ja mandou"]!, "bi", "pendente", 25);
    esperas["uma decisao por aplicar"] = await parado();
    const caso = await revisao(esperas["uma decisao por aplicar"]!, { decisao: "aprovar", dias: 30 });
    await semRegras(() => admin.query("UPDATE platform.review_case SET estado = 'decidido', efeito_pendente_at = now() WHERE id = $1", [caso]));
    esperas["um numero divergente"] = await parado("aguarda_es");
    const g = esperas["um numero divergente"]!;
    await admin.query(
      "INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, estado, motivo, actualizado_at) VALUES ($1, $2, 'falhado', 'numero_divergente', now() - interval '40 days')",
      [g.id, g.tenant],
    );
    for (const [estado, motivo] of [["es_concluido", null], ["a_sincronizar", null], ["falhado", "tecto_da_meta"]] as const) {
      const x = (esperas[`o guia em ${estado}`] = await parado("aguarda_es"));
      await admin.query(
        "INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, estado, motivo, actualizado_at) VALUES ($1, $2, $3, $4, now() - interval '40 days')",
        [x.id, x.tenant, estado, motivo]);
    }
    esperas["um canal ligado"] = await parado("aguarda_teste");
    await criarCanal(admin, esperas["um canal ligado"]!.tenant, { estado: "pendente" });
    esperas["a vez na fila da Meta"] = await parado("aguarda_es");
    const w = esperas["a vez na fila da Meta"]!;
    await admin.query("INSERT INTO platform.waitlist_entry (onboarding_id, tenant_id, aprovado_em, na_fila_desde) VALUES ($1, $2, now(), now())", [w.id, w.tenant]);
    for (const [porque, r] of Object.entries(esperas)) {
      const antes = await fase(r);
      assert.deepEqual(await correr(r), nada, porque);
      assert.equal(await fase(r), antes, porque);
    }
  });

  it("a regra dos 30 dias tambem nao fecha quem ja entregou tudo (KAM-692)", async () => {
    const [entregue, aMeio] = [await registo("kyc_pendente", 60), await registo("kyc_pendente", 60)];
    for (const r of [entregue, aMeio]) for (let n = 0; n < 3; n++) await documento(r, "nif", "ilegivel", 50);
    for (const t of ["bi", "alvara", "banco"]) await documento(entregue, t, "pendente", 50);
    await semRegras(() => admin.query("UPDATE platform.kyc_check SET extraido_enc = $2 WHERE onboarding_id = ANY($1::uuid[])", [[entregue.id, aMeio.id], randomBytes(40)]));
    await lote.query(SQL_ABANDONAR, [30]);
    assert.deepEqual([await fase(entregue), await fase(aMeio)], ["kyc_pendente", "abandonado"]);
  });

  it("o tempo em que esperou por nos nao conta, e entrar com o codigo recomeca a conta", async () => {
    const codigo = (r: Registo, usado: string | null, expira: string) =>
      admin.query(
        `INSERT INTO platform.onboarding_otp (onboarding_id, tenant_id, codigo_hmac, expira_at, usado_at)
         VALUES ($1, $2, $3, now() + $4::interval, now() + $5::interval)`, [r.id, r.tenant, randomBytes(32).toString("hex"), expira, usado]);
    const voltou = await registo("kyc_pendente", 40, { avisoHa: 4 });
    await codigo(voltou, "-1 minute", "5 minutes");
    const aPedir = await registo("otp_pendente", 15, { semLoja: true });
    await codigo(aPedir, null, "5 minutes");
    const acabadoDeSaber = await registo("aguarda_es", 40, { avisoHa: 4 });
    await admin.query("INSERT INTO platform.onboarding_aviso (onboarding_id, tenant_id, aviso, enviado_at) VALUES ($1, $2, 'ligar_numero', now())", [acabadoDeSaber.id, acabadoDeSaber.tenant]);
    assert.deepEqual(await correr(voltou, aPedir, acabadoDeSaber), nada);
    // Um código que passou do prazo há muito não segura ninguém.
    await admin.query("UPDATE platform.onboarding_otp SET expira_at = now() - interval '15 days' WHERE onboarding_id = $1", [aPedir.id]);
    assert.equal((await correr(aPedir)).abandonados, 1);
  });

  it("um aviso velho ja nao serve: avisa-se outra vez", async () => {
    const r = await registo("aguarda_es", 60, { avisoHa: 11 });
    assert.deepEqual(await correr(r), { avisados: 1, abandonados: 0, falhados: 0 });
    assert.equal(await avisos(r), 2);
  });

  it("um documento pedido que nao veio fecha com o caso de revisao, sem decisao escrita", async () => {
    const r = await registo("kyc_pendente", 40);
    const caso = await revisao(r, { decisao: "pedir_info", dias: 15 });
    await avisado(r.id, 4);
    assert.deepEqual(await correr(r), { avisados: 0, abandonados: 1, falhados: 0 });
    const { rows } = await admin.query(
      "SELECT r.estado, (SELECT count(*)::int FROM platform.review_decision_log l WHERE l.case_id = r.id) AS decisoes FROM platform.review_case r WHERE r.id = $1", [caso]);
    assert.deepEqual(rows, [{ estado: "decidido", decisoes: 1 }]);
  });

  it("os contratos por aceitar so contam com os quatro publicados, e desde esse dia", async () => {
    const r = await registo("kyc_pendente", 40, { avisoHa: 4 });
    await soFaltamContratos(r, 30);
    const { rows } = await admin.query("SELECT document_id, vigente_desde FROM platform.contract_document WHERE tipo = 'dpa'");
    const dpa = (quando: string) => semRegras(() => admin.query(`UPDATE platform.contract_document SET vigente_desde = ${quando} WHERE tipo = 'dpa'`));
    try {
      await dpa("now() + interval '1 year'");
      assert.deepEqual(await correr(r), nada);
      await dpa("now() - interval '1 day'");
      assert.deepEqual(await correr(r), nada);
      await dpa("now() - interval '20 days'");
      assert.equal((await correr(r)).abandonados, 1);
    } finally {
      for (const d of rows) await semRegras(() => admin.query("UPDATE platform.contract_document SET vigente_desde = $2 WHERE document_id = $1", [d.document_id, d.vigente_desde]));
    }
  });

  it("o que se criou fica por desfazer pelo ciclo das lojas, e quem volta a tempo nao fecha", async () => {
    const r = await registo("aguarda_es", 15, { avisoHa: 3 });
    await admin.query(
      "INSERT INTO platform.provisioning_step (onboarding_id, tenant_id, step, status, attempt) VALUES ($1, $2, 'chave_llm', 'concluido', 1)", [r.id, r.tenant]);
    // O dono abre o guia entre a lista e a tranca: a segunda pergunta vê-o.
    const conjunto = {
      query: lote.query.bind(lote),
      connect: async () => {
        await admin.query("INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, estado) VALUES ($1, $2, 'iniciado')", [r.id, r.tenant]);
        return lote.connect();
      },
    };
    assert.deepEqual(await abandonarParados(conjunto as never, { so: [r.id] }), nada);
    assert.equal(await fase(r), "aguarda_es");
    await admin.query("UPDATE platform.onboarding_guia SET actualizado_at = now() - interval '20 days' WHERE onboarding_id = $1", [r.id]);
    assert.equal((await correr(r)).abandonados, 1);
    const desfazer = await lote.query(SQL_CASOS_POR_DESFAZER, [["chave_llm"], 10, r.id]);
    assert.deepEqual(desfazer.rows.map((l) => l.onboarding_id), [r.id]);
  });
});
