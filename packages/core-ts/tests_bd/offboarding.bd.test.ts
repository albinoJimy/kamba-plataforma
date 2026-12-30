/**
 * O off-boarding contra um PostgreSQL real, pelo código TypeScript (KAM-098).
 *
 * Corre na suite `tests_lote` do *gate* 8. O que só aqui se prova:
 *
 * 1. **O pedido** exige as duas confirmações do titular, e com só a sessão
 *    (adversarial a) nada se escreve; escreve as sete fases com os prazos D0–D30
 *    numa transacção, e repetir não abre outro. T&S só encerra um `suspenso` com
 *    uma sanção de encerramento do KAM-097, e toma um pedido vivo do titular.
 * 2. **O canal** cancela a subscrição de *webhooks* pelo guarda da saga, desliga
 *    o canal na base, e **nenhuma chamada** toca no WABA nem no número; o CHR lê
 *    `desligado` e a matriz não deixa chegar ao AGR (critério 3).
 * 3. **O cancelamento em D3** religa o canal ao estado de antes e nenhuma fase
 *    seguinte corre (adversarial b); depois do D7 já não se cancela.
 * 4. **A revogação** no D7, só com a exportação concluída: as três portas da
 *    saga, os entitlements a `false`, os canais `encerrado`, o tenant
 *    `encerrado` com **um** `tenant.closed`; um *crash* a meio retoma no passo
 *    seguinte e repetir não emite outro evento (critérios 5 e 9).
 *
 * **A limpeza segue a do KAM-092**: o `tenant_state_log` é *append-only* também
 * para o dono, e as linhas da transição para `encerrado` envenenavam as descidas
 * de uma suite com ensaios de `downgrade`. No `after`, como administrador,
 * desliga-se o gatilho, apagam-se só as linhas dos tenants deste ensaio e
 * volta-se a ligar.
 *
 * Nada aqui é um dado real.
 */

import assert from "node:assert/strict";
import { randomBytes, randomUUID } from "node:crypto";
import { after, before, describe, it } from "node:test";

import type pg from "pg";
import pgModulo from "pg";

import { ResolvedorDeCanal } from "../src/chr/canal.ts";
import { arquivarContaDoTenant } from "../src/hnd/arquivo.ts";
import {
  AVISO_DA_APP_BUSINESS,
  ConfirmacaoIncompletaError,
  EstadoDoTenantError,
  FaseForaDeOrdemError,
  PedidoError,
  abrirPedido,
  cancelarPedido,
  desligarCanal,
  revogar,
  verificarPendentes,
  CicloDoOffboarding,
  MetricasDoOffboarding,
  PortaSemAdaptadorError,
  CONFERIDA_NO_PAINEL,
  JANELA_DA_CONFIRMACAO_MIN,
  ProvasNaBase,
  REVOGACAO_SEM_ADAPTADOR,
  provasConferidasNaBase,
  SQL_USAR_PROVA,
  resumoDoToken,
  SQL_CONTAGEM_DAS_FASES,
  type CanalDaMeta,
  type PortasDaRevogacao,
  type ProvasDoTitular,
  ACTOR_DO_ENCERRAMENTO,
  telefonesPeloCofre,
  type PoolDaIdentidade,
  type PortaDosTelefones,
  canceladoEm,
  certificadoDaSaida,
  certificadoEntregue,
  fecharOPainelSeTrocou,
  certificadosPorEntregar,
  estadoDaSaida,
  INTERVALO_DA_ENTREGA_MS,
  pacoteDaSaida,
  pedirNovaExportacao,
} from "../src/offboarding/index.ts";
import { ContadoresEmMemoria, OtpPorSmsLocal, Telefone } from "../src/inscricao/index.ts";
import type { ConjuntoSql } from "../src/revisao/sql.ts";
import { FakeSmsProvider } from "../src/sms/index.ts";
import { tenantGate } from "../src/ten/estados.ts";
import { criarStorageFake } from "../src/storage/index.ts";
import {
  BASE_DESCARTAVEL,
  ChavesDeTeste,
  activarTenant,
  criarCanal,
  criarTenant,
  daquiAUmAno,
  ligar,
  poolDe,
  telefoneDeEnsaio,
} from "./apoio.ts";

const MS_POR_DIA = 86_400_000;
const D0 = new Date(Date.now() - 10 * MS_POR_DIA);
const dia = (n: number) => new Date(D0.getTime() + n * MS_POR_DIA);

/** Os telefones de ensaio: uma chave na forma do STO, e nenhum telefone (os ensaios do ciclo). */
const TELEFONES_DE_ENSAIO: PortaDosTelefones = {
  entregar: async ({ tenantId }) => ({ chave: `t/${tenantId}/dsar/2026/01/${randomUUID()}`, contactos: 0, telefones: 0 }),
};

let admin: pg.Client;
let lote: pg.Client;
const meus: string[] = [];

/** As provas: o OTP «123456» e o token «tok» conferem, e mais nada. */
const provas: ProvasDoTitular = {
  otpConfere: async (_t, codigo) => codigo === "123456",
  ligacaoDoEmailConfere: async (_t, token) => token === "tok",
};

/** A Meta espiã: conta cada método, incluindo os que nunca se podem chamar. */
function metaEspia() {
  const chamadas: string[] = [];
  const canal: CanalDaMeta = {
    numeroDoTenant: async () => null,
    subscreverWebhooks: async (w) => void chamadas.push(`subscrever:${w}`),
    cancelarSubscricao: async (w) => void chamadas.push(`cancelar:${w}`),
    removerRota: async (p) => void chamadas.push(`remover_rota:${p}`),
    apagarWaba: async (w) => void chamadas.push(`APAGAR_WABA:${w}`),
    apagarNumero: async (p) => void chamadas.push(`APAGAR_NUMERO:${p}`),
  };
  return { canal, chamadas };
}

async function tenantAtivo(rotulo: string): Promise<{ tenant: string; pnid: string; waba: string }> {
  const tenant = await criarTenant(admin, rotulo);
  meus.push(tenant);
  await activarTenant(admin, tenant);
  const c = await criarCanal(admin, tenant);
  const { rows } = await admin.query("SELECT waba_id FROM platform.tenant_channels WHERE tenant_id = $1", [tenant]);
  return { tenant, pnid: c.phoneNumberId, waba: String(rows[0]?.waba_id) };
}

async function fases(tenant: string): Promise<Record<string, { estado: string; prazo: Date; resultado: Record<string, unknown> }>> {
  const { rows } = await admin.query(
    "SELECT fase, estado, prazo_at, resultado FROM platform.offboarding_run WHERE tenant_id = $1",
    [tenant],
  );
  return Object.fromEntries(
    rows.map((r) => [String(r.fase), { estado: String(r.estado), prazo: r.prazo_at as Date, resultado: r.resultado }]),
  );
}

async function pedidoVerificado(tenant: string): Promise<void> {
  await abrirPedido(lote, { tenantId: tenant, origem: "titular", otp: "123456", tokenDoEmail: "tok", agora: D0 }, provas);
}

/** Uma sanção `encerramento` do KAM-097, humana e com caso, como o Trust a grava. */
async function sancionar(tenant: string): Promise<string> {
  const caso = await admin.query(
    "INSERT INTO platform.review_case (tipo, tenant_id, motivo_codigo, motivo_interno, motivo_publico, " +
      "recomendacao, sla_alerta_at, sla_due_at) VALUES ('trust', $1, $2, 'ensaio do off-boarding', " +
      "'nao_foi_possivel_validar', 'rejeitar', now() + interval '19 hours', now() + interval '24 hours') " +
      "RETURNING id::text AS id",
    [tenant, `sancao_encerramento:${randomUUID().slice(0, 12)}`],
  );
  const id = String(caso.rows[0]?.id);
  const s = await admin.query(
    "INSERT INTO platform.ts_sanction (tenant_id, chave, passo, origem, motivo_interno, motivo_publico, " +
      "autor, case_id, justificacao_salto) VALUES ($1, $2, 'encerramento', 'humana', 'ensaio do off-boarding', " +
      "'loja_encerrada', $3, $4, 'ensaio do off-boarding: salto directo ao encerramento') RETURNING id::text AS id",
    [tenant, `caso:${id}`, randomUUID(), id],
  );
  return String(s.rows[0]?.id);
}

before(async () => {
  admin = await ligar("admin");
  lote = await ligar("batch");
});

after(async () => {
  // A limpeza do KAM-092: o registo de estados é imutável também para o dono.
  if (meus.length > 0) {
    await admin.query("ALTER TABLE platform.tenant_state_log DISABLE TRIGGER USER");
    try {
      await admin.query("DELETE FROM platform.tenant_state_log WHERE tenant_id = ANY($1::uuid[])", [meus]);
    } finally {
      await admin.query("ALTER TABLE platform.tenant_state_log ENABLE ALWAYS TRIGGER tenant_state_log_imutavel");
    }
    await admin.query("DELETE FROM platform.offboarding_run WHERE tenant_id = ANY($1::uuid[])", [meus]);
    await admin.query("ALTER TABLE platform.ts_sanction DISABLE TRIGGER USER");
    try {
      await admin.query("DELETE FROM platform.ts_sanction WHERE tenant_id = ANY($1::uuid[])", [meus]);
    } finally {
      // Os gatilhos da `ts_sanction` estao todos em modo de origem (`O`), e nao `ALWAYS`.
      await admin.query("ALTER TABLE platform.ts_sanction ENABLE TRIGGER USER");
    }
  }
  await lote?.end();
  await admin?.end();
});

describe("o off-boarding contra a base", () => {
  it("o pedido exige as duas confirmações: só com a sessão é recusado e nada se escreve", async () => {
    const { tenant } = await tenantAtivo("off-pedido");
    for (const [otp, token, falta] of [
      [null, null, /otp, email/],
      ["123456", null, /email/],
      [null, "tok", /otp/],
      ["000000", "tok", /otp/],
    ] as const) {
      await assert.rejects(
        abrirPedido(lote, { tenantId: tenant, origem: "titular", otp, tokenDoEmail: token, agora: D0 }, provas),
        (e: Error) => e instanceof ConfirmacaoIncompletaError && falta.test(e.message),
      );
    }
    assert.deepEqual(await fases(tenant), {}, "nada se escreveu");

    // Sem a porta das provas, nem com os códigos certos.
    await assert.rejects(
      abrirPedido(lote, { tenantId: tenant, origem: "titular", otp: "123456", tokenDoEmail: "tok", agora: D0 }),
      ConfirmacaoIncompletaError,
    );
    const r = await abrirPedido(lote, { tenantId: tenant, origem: "titular", otp: "123456", tokenDoEmail: "tok", agora: D0 }, provas);
    assert.equal(r.aberto, true);
    assert.equal(r.aviso, AVISO_DA_APP_BUSINESS);
    const f = await fases(tenant);
    assert.equal(Object.keys(f).length, 7);
    assert.equal(f.verificacao?.estado, "concluida");
    assert.deepEqual(f.verificacao?.resultado.confirmacoes, ["otp", "email"]);
    for (const [fase, d] of Object.entries({ verificacao: 0, canal: 1, pendentes: 7, exportacao: 7, revogacao: 7, purga: 30, certificado: 30 })) {
      assert.equal(f[fase]?.prazo.getTime(), dia(d).getTime(), fase);
    }
    // Repetir devolve o pedido que existe, e não abre outro.
    const outra = await abrirPedido(lote, { tenantId: tenant, origem: "titular", otp: "123456", tokenDoEmail: "tok", agora: dia(1) }, provas);
    assert.equal(outra.aberto, false);
    assert.equal(outra.d0.getTime(), D0.getTime());
  });

  it("T&S só encerra um tenant suspenso com uma sanção de encerramento, e o titular não a cancela", async () => {
    const { tenant } = await tenantAtivo("off-ts");
    const sancao = await sancionar(tenant);
    await assert.rejects(
      abrirPedido(lote, { tenantId: tenant, origem: "trust_safety", decisaoRef: sancao, agora: D0 }),
      EstadoDoTenantError,
    );
    await admin.query("UPDATE platform.tenants SET estado = 'suspenso' WHERE id = $1", [tenant]);
    for (const ref of ["sancao-ensaio", randomUUID()]) {
      await assert.rejects(
        abrirPedido(lote, { tenantId: tenant, origem: "trust_safety", decisaoRef: ref, agora: D0 }),
        ConfirmacaoIncompletaError,
        "sem uma sanção de encerramento em vigor, T&S não encerra",
      );
    }
    const r = await abrirPedido(lote, { tenantId: tenant, origem: "trust_safety", decisaoRef: sancao, agora: D0 });
    assert.equal(r.aberto, true);
    assert.equal((await fases(tenant)).verificacao?.resultado.origem, "trust_safety");
    await assert.rejects(
      cancelarPedido(lote, { tenantId: tenant, canal: metaEspia().canal, agora: dia(1) }),
      PedidoError,
    );
  });

  it("um pedido de T&S toma o pedido vivo do titular, que deixa de se poder cancelar", async () => {
    const { tenant } = await tenantAtivo("off-ts-toma");
    await pedidoVerificado(tenant);
    await admin.query("UPDATE platform.tenants SET estado = 'suspenso' WHERE id = $1", [tenant]);
    const sancao = await sancionar(tenant);
    const r = await abrirPedido(lote, { tenantId: tenant, origem: "trust_safety", decisaoRef: sancao, agora: dia(1) });
    assert.equal(r.aberto, false);
    assert.equal(r.d0.getTime(), D0.getTime(), "o calendário é o do pedido que já corria");
    assert.equal((await fases(tenant)).verificacao?.resultado.origem, "trust_safety");
    await assert.rejects(
      cancelarPedido(lote, { tenantId: tenant, canal: metaEspia().canal, agora: dia(2) }),
      PedidoError,
    );
  });

  it("o canal: cancela a subscrição, desliga o canal, e nenhuma chamada toca no WABA nem no número; o CHR deixa de encaminhar", async () => {
    const { tenant, pnid, waba } = await tenantAtivo("off-canal");
    await pedidoVerificado(tenant);
    const meta = metaEspia();
    const r = await desligarCanal(lote, { tenantId: tenant, canal: meta.canal, agora: D0 });
    assert.equal(r.desligados, 1);
    assert.deepEqual(meta.chamadas, [`cancelar:${waba}`]);
    assert.equal(meta.chamadas.filter((c) => c.startsWith("APAGAR")).length, 0);
    const f = await fases(tenant);
    assert.equal(f.canal?.estado, "concluida");
    assert.deepEqual(f.canal?.resultado.canais, [{ id: (f.canal?.resultado.canais as { id: string }[])[0]?.id, waba_id: waba, de: "ativo" }]);
    // O CHR lê o canal desligado, e a matriz não deixa a mensagem chegar ao AGR.
    const lido = await new ResolvedorDeCanal(admin).resolver(pnid);
    assert.equal(lido.resolvido?.contexto.estado_canal, "desligado");
    assert.equal(tenantGate(lido.resolvido?.contexto.estado_tenant, "desligado", "processar_entrada").permitido, false);
    // Repetir não chama a Meta outra vez.
    assert.equal((await desligarCanal(lote, { tenantId: tenant, canal: meta.canal, agora: dia(1) })).desligados, 0);
    assert.equal(meta.chamadas.length, 1);
  });

  it("cancelado em D3: o canal volta ao que era, e nenhuma fase seguinte corre", async () => {
    const { tenant, waba } = await tenantAtivo("off-cancelar");
    await pedidoVerificado(tenant);
    const meta = metaEspia();
    await desligarCanal(lote, { tenantId: tenant, canal: meta.canal, agora: D0 });
    assert.equal((await cancelarPedido(lote, { tenantId: tenant, canal: meta.canal, agora: dia(3) })).religados, 1);
    assert.deepEqual(meta.chamadas, [`cancelar:${waba}`, `subscrever:${waba}`]);
    const { rows } = await admin.query("SELECT estado FROM platform.tenant_channels WHERE tenant_id = $1", [tenant]);
    assert.equal(rows[0]?.estado, "ativo");
    const f = await fases(tenant);
    for (const fase of ["pendentes", "exportacao", "revogacao", "purga", "certificado"]) {
      assert.equal(f[fase]?.estado, "cancelada", fase);
    }
    await assert.rejects(verificarPendentes(lote, { tenantId: tenant, agora: dia(4), telefones: TELEFONES_DE_ENSAIO }), FaseForaDeOrdemError);
    await assert.rejects(desligarCanal(lote, { tenantId: tenant, canal: meta.canal, agora: dia(4) }), FaseForaDeOrdemError);
    // Repetir o cancelamento não religa nada outra vez.
    assert.equal((await cancelarPedido(lote, { tenantId: tenant, canal: meta.canal, agora: dia(4) })).religados, 0);
    // Um pedido novo, verificado de novo, reabre-o: o calendário recomeça do D0 novo.
    const reaberto = await abrirPedido(
      lote, { tenantId: tenant, origem: "titular", otp: "123456", tokenDoEmail: "tok", agora: dia(5) }, provas);
    assert.equal(reaberto.aberto, true);
    const depois = await fases(tenant);
    assert.equal(depois.purga?.prazo.getTime(), dia(35).getTime());
    assert.equal(depois.canal?.estado, "pendente");
    assert.equal(depois.verificacao?.resultado.cancelado_at, undefined);
    assert.equal(depois.verificacao?.resultado.reaberto_de, D0.toISOString());
    // Depois do D7 já não se cancela.
    const outro = await tenantAtivo("off-tarde");
    await pedidoVerificado(outro.tenant);
    await assert.rejects(cancelarPedido(lote, { tenantId: outro.tenant, canal: meta.canal, agora: dia(7) }), PedidoError);
  });

  it("os pendentes: sem encomendas, reservas nem reembolsos abertos, a fase conclui com os telefones no STO", async () => {
    const { tenant } = await tenantAtivo("off-pendentes");
    await pedidoVerificado(tenant);
    // KAM-233 (Q2 = B, Q2b = A): a porta real, como `kamba_identity`, com o STO em memória.
    const chaves = new ChavesDeTeste("k233");
    const identidade = await chaves.identidade();
    const identidades = poolDe("identity", 1);
    const sto = criarStorageFake();
    try {
      const id = await identidades.connect();
      const telefone = telefoneDeEnsaio();
      let contactId: string;
      try {
        await identidade.iniciarRotacao(id, "k233").catch(() => {});
        ({ contactId } = await identidade.resolveContact(id, {
          tenantId: tenant,
          telefone,
          guardarTelefone: { finalidade: "entrega", expiraAt: daquiAUmAno() },
        }));
      } finally {
        id.release();
      }
      const porta = telefonesPeloCofre({
        pool: identidades as unknown as PoolDaIdentidade,
        identidade,
        armazenamento: sto.storage,
      });
      const r = await verificarPendentes(lote, { tenantId: tenant, agora: dia(1), telefones: porta });
      assert.equal(r.concluida, true);
      assert.deepEqual(r.pendentes, { encomendas: 0, disputas: 0, reservas: 0, reembolsos: 0 });
      const f = await fases(tenant);
      assert.equal(f.pendentes?.estado, "concluida");
      const guardado = f.pendentes?.resultado.telefones as { chave: string; contactos: number; telefones: number };
      assert.equal(guardado.contactos, 1);
      assert.equal(guardado.telefones, 1);
      assert.ok(!JSON.stringify(f.pendentes?.resultado).includes(telefone), "o telefone nao fica na fase");
      // O objecto: no tenant, na classe do pacote, a expirar com a purga, e os três campos.
      assert.match(guardado.chave, new RegExp(`^t/${tenant}/dsar/`));
      const [ref] = await sto.storage.list({ tenantId: tenant }, `t/${tenant}/dsar/`);
      assert.equal(ref?.key, guardado.chave);
      const info = await sto.storage.head({ tenantId: tenant }, ref!);
      assert.equal(info.retainUntil.getTime(), f.purga?.prazo.getTime());
      const partes: Uint8Array[] = [];
      for await (const parte of await sto.storage.get({ tenantId: tenant }, ref!)) partes.push(parte);
      const doc = JSON.parse(Buffer.concat(partes).toString("utf8")) as { linhas: Record<string, string>[] };
      assert.deepEqual(doc.linhas, [{ contact_id: contactId, finalidade: "entrega", telefone: doc.linhas[0]?.telefone ?? "" }]);
      assert.ok(doc.linhas[0]?.telefone.endsWith(telefone.slice(-9)), "o telefone decifrado");
      // A auditoria: uma linha, como `kamba_identity`, do contacto, sem o telefone.
      const auditoria = await admin.query(
        "SELECT actor_type, actor_id, action, entity, entity_id, payload_hash FROM platform.audit_log WHERE tenant_id = $1",
        [tenant],
      );
      // As linhas **deste tenant**, e só duas: o `batch.run` da fase `verificacao`, que o
      // `pedidoVerificado` acima escreve (KAM-098), e a decifra do único contacto. O fecho dos
      // `pendentes` não escreve `batch.run`, e cada contacto decifrado dá uma linha e uma só.
      // Comparadas como conjunto: a ordem do `audit_log` é a da cadeia, que não é deste ensaio.
      const linhasDaAuditoria = auditoria.rows
        .map((l) => [l.actor_type, l.actor_id, l.action, l.entity, l.entity_id].join(" / "))
        .sort();
      assert.deepEqual(linhasDaAuditoria, [
        ["system", ACTOR_DO_ENCERRAMENTO, "batch.run", "offboarding_verificacao", tenant].join(" / "),
        ["system", "offboarding", "privacy.telefones_exportados", "contact", contactId].join(" / "),
      ].sort());
      assert.ok(!JSON.stringify(auditoria.rows).includes(telefone.slice(-9)));
    } finally {
      await admin.query("ALTER TABLE platform.audit_log DISABLE TRIGGER audit_log_sem_update_nem_delete");
      try {
        await admin.query("DELETE FROM platform.audit_log WHERE tenant_id = $1", [tenant]);
      } finally {
        await admin.query("ALTER TABLE platform.audit_log ENABLE ALWAYS TRIGGER audit_log_sem_update_nem_delete");
      }
      await admin.query("DELETE FROM platform.audit_heads WHERE tenant_id = $1", [tenant]);
      await identidades.end();
    }
  });

  it("a revogação no D7: as portas da saga, os entitlements, os canais e um tenant.closed; um crash a meio retoma", async () => {
    const { tenant } = await tenantAtivo("off-revogar");
    await pedidoVerificado(tenant);
    const caso = randomUUID();
    for (const [step, ext] of [["chave_llm", "llm-ensaio"], ["inbox_e_rota", "inbox-ensaio"]]) {
      await admin.query(
        "INSERT INTO platform.provisioning_step (onboarding_id, tenant_id, step, status, attempt, external_id) " +
          "VALUES ($1, $2, $3, 'concluido', 1, $4)",
        [caso, tenant, step, ext],
      );
    }
    await admin.query("INSERT INTO platform.entitlements (tenant_id, modulo) VALUES ($1, 'vendedor')", [tenant]);
    // A conta do Chatwoot do tenant (KAM-233): lê-se da `handoff_accounts` pela
    // ligação do lote, como o processo a lê, e só o arquivo do provedor é duplo.
    const conta = Math.floor(Math.random() * 1e9) + 1;
    await admin.query(
      "INSERT INTO platform.handoff_accounts (tenant_id, provedor, account_id, inbox_id, bot_id, provider_user_id, token_ref, user_token_ref) " +
        "VALUES ($1, 'chatwoot', $2, 1, 1, $2, 'ref-do-bot', 'ref-do-utilizador')",
      [tenant, conta],
    );
    const chamadas: string[] = [];
    let falhar = true;
    const portas: PortasDaRevogacao = {
      chaveDeLlm: {
        revogarDoTenant: async (t) => {
          chamadas.push(`alias:${t}`);
          return "revogada";
        },
      },
      contaDeAtendimento: {
        archiveAccount: (t) =>
          arquivarContaDoTenant({
            bd: lote,
            arquivo: {
              arquivarConta: async (id) => {
                chamadas.push(`conta:${id}`);
                return "arquivada";
              },
            },
            tenantId: t,
            provedor: "chatwoot",
          }),
      },
      sessoesDoPainel: { revogarDoTenant: async (t, ate) => void chamadas.push(`painel:${t === tenant}:${ate}`) },
      inbox: {
        desligar: async (id) => {
          if (falhar) {
            falhar = false;
            throw new Error("o Chatwoot caiu a meio");
          }
          chamadas.push(`desligar:${id}`);
        },
      },
    };

    await assert.rejects(revogar(lote, { tenantId: tenant, portas, agora: dia(6) }), FaseForaDeOrdemError, "antes do D7");
    await assert.rejects(revogar(lote, { tenantId: tenant, portas, agora: dia(7) }), FaseForaDeOrdemError, "sem exportação");
    // A exportação é do lado Python; aqui marca-se como ele a marca.
    await admin.query("UPDATE platform.offboarding_run SET estado = 'concluida' WHERE tenant_id = $1 AND fase = 'exportacao'", [tenant]);
    await assert.rejects(revogar(lote, { tenantId: tenant, portas, agora: dia(7) }), /o canal nao foi desligado/);
    await desligarCanal(lote, { tenantId: tenant, canal: metaEspia().canal, agora: D0 });
    // Um tenant que ficou restrito: recusa **antes** de qualquer porta.
    await admin.query("UPDATE platform.tenants SET estado = 'restrito' WHERE id = $1", [tenant]);
    await assert.rejects(revogar(lote, { tenantId: tenant, portas, agora: dia(7) }), /restrito/);
    assert.deepEqual(chamadas, [], "nada revogado num tenant que não se pode encerrar");
    await admin.query("UPDATE platform.tenants SET estado = 'ativo' WHERE id = $1", [tenant]);

    await assert.rejects(revogar(lote, { tenantId: tenant, portas, agora: dia(7) }), /o Chatwoot caiu a meio/);
    assert.deepEqual((await fases(tenant)).revogacao?.resultado.passos, { chave_llm: "concluido" });
    const r = await revogar(lote, { tenantId: tenant, portas, agora: dia(7) });
    assert.equal(r.encerrado, true);
    assert.deepEqual(
      chamadas,
      [
        `alias:${tenant}`,
        "desligar:inbox-ensaio",
        `conta:${conta}`,
        `painel:true:${Math.floor(dia(7).getTime() / 1000)}`,
      ],
      "a chave sai pelo alias, uma vez, mesmo com o token na saga",
    );
    const passos = (await fases(tenant)).revogacao?.resultado.passos as Record<string, string> | undefined;
    assert.equal(passos?.conta_atendimento, "concluido");
    assert.equal(passos?.sessoes_do_painel, "concluido");

    const estado = await admin.query("SELECT estado FROM platform.tenants WHERE id = $1", [tenant]);
    assert.equal(estado.rows[0]?.estado, "encerrado");
    const ent = await admin.query("SELECT ativo FROM platform.entitlements WHERE tenant_id = $1", [tenant]);
    assert.deepEqual(ent.rows.map((x) => x.ativo), [false]);
    const canais = await admin.query("SELECT estado FROM platform.tenant_channels WHERE tenant_id = $1", [tenant]);
    assert.deepEqual(canais.rows.map((x) => x.estado), ["encerrado"]);
    const log = await admin.query("SELECT de, para, motivo FROM platform.tenant_state_log WHERE tenant_id = $1", [tenant]);
    assert.deepEqual(log.rows.map((x) => [x.de, x.para, x.motivo]), [["ativo", "encerrado", "pedido_do_titular"]]);
    const eventos = await admin.query(
      "SELECT envelope -> 'payload' AS payload FROM platform.events_outbox WHERE tenant_id = $1 AND tipo = 'tenant.closed'",
      [tenant],
    );
    assert.deepEqual(eventos.rows.map((x) => x.payload), [{ motivo: "pedido_do_titular" }]);
    assert.equal((await fases(tenant)).revogacao?.estado, "concluida");

    // Repetir não chama as portas nem emite outro evento.
    const outra = await revogar(lote, { tenantId: tenant, portas, agora: dia(8) });
    assert.equal(outra.encerrado, false);
    assert.equal(chamadas.length, 4);
    const depois = await admin.query("SELECT count(*)::int AS n FROM platform.events_outbox WHERE tenant_id = $1 AND tipo = 'tenant.closed'", [tenant]);
    assert.equal(depois.rows[0]?.n, 1);
  });
});

// ------------------------------------------------- o ciclo do processo (KAM-210)

/** Um `pg.Pool` do `kamba_batch`, só sobre a base descartável: o conjunto do processo de lote. */
function conjuntoDoLote(): pg.Pool {
  const base = process.env.KAMBA_DB_NAME ?? "";
  if (base !== BASE_DESCARTAVEL) throw new Error(`KAMBA_DB_NAME nao e ${BASE_DESCARTAVEL}`);
  return new pgModulo.Pool({
    host: process.env.KAMBA_DB_HOST ?? "127.0.0.1",
    port: Number(process.env.KAMBA_DB_PORT ?? "5432"),
    database: base,
    user: "kamba_batch",
    password: process.env.KAMBA_SECRET_DB_BATCH_PASSWORD ?? "",
    application_name: "kamba-offboarding-teste:lote",
    max: 4,
  });
}

function paradas(texto: string, fase: string): number {
  const linha = texto.split("\n").find((l) => l.startsWith(`offboarding_fases_paradas{fase="${fase}"} `));
  return Number(linha?.split(" ").at(-1) ?? "NaN");
}

describe("o ciclo do processo de lote (KAM-210, critério 1)", () => {
  it("leva um tenant do pedido à revogação pelo calendário, e duas voltas seguidas não repetem efeitos", async () => {
    const { tenant, waba } = await tenantAtivo("off-ciclo");
    await pedidoVerificado(tenant);
    const meta = metaEspia();
    const chamadas: string[] = [];
    const portas: PortasDaRevogacao = {
      chaveDeLlm: {
        revogarDoTenant: async (t) => {
          chamadas.push(`alias:${t === tenant}`);
          return "revogada";
        },
      },
      inbox: { desligar: async (id) => void chamadas.push(`desligar:${id}`) },
      contaDeAtendimento: { archiveAccount: async () => "sem_conta" },
      sessoesDoPainel: { revogarDoTenant: async () => {} },
    };
    await admin.query(
      "INSERT INTO platform.provisioning_step (onboarding_id, tenant_id, step, status, attempt, external_id) " +
        "VALUES ($1, $2, 'chave_llm', 'concluido', 1, 'llm-ciclo')",
      [randomUUID(), tenant],
    );
    const pool = conjuntoDoLote();
    try {
      let agora = dia(1);
      const metricas = new MetricasDoOffboarding();
      const ciclo = new CicloDoOffboarding({
        lote: pool as unknown as ConjuntoSql,
        portas: { canal: meta.canal, revogacao: portas, telefones: TELEFONES_DE_ENSAIO },
        metricas,
        relogio: () => agora,
      });

      // Volta 1, no D1: o canal e os pendentes. A revogação não entra (antes do D7, e sem a exportação).
      await ciclo.correr();
      let f = await fases(tenant);
      assert.equal(f.canal?.estado, "concluida");
      assert.equal(f.pendentes?.estado, "concluida");
      assert.equal(f.revogacao?.estado, "pendente");
      assert.deepEqual(meta.chamadas.filter((c) => c.endsWith(waba)), [`cancelar:${waba}`]);
      assert.equal(meta.chamadas.filter((c) => c.startsWith("APAGAR")).length, 0);
      assert.deepEqual(chamadas, []);

      // Volta 2, no D8 sem a exportação: a revogação continua de fora.
      agora = dia(8);
      await ciclo.correr();
      assert.equal((await fases(tenant)).revogacao?.estado, "pendente");

      // A exportação é do lado dos dados; marca-se como o Python a marca.
      await admin.query(
        "UPDATE platform.offboarding_run SET estado = 'concluida' WHERE tenant_id = $1 AND fase = 'exportacao'",
        [tenant],
      );
      await ciclo.correr();
      f = await fases(tenant);
      assert.equal(f.revogacao?.estado, "concluida");
      assert.deepEqual(chamadas, ["alias:true"]);
      const estado = await admin.query("SELECT estado FROM platform.tenants WHERE id = $1", [tenant]);
      assert.equal(estado.rows[0]?.estado, "encerrado");

      // Mais duas voltas: nenhuma chamada nova à Meta nem às portas, e um só tenant.closed.
      await ciclo.correr();
      await ciclo.correr();
      assert.deepEqual(meta.chamadas.filter((c) => c.endsWith(waba)), [`cancelar:${waba}`]);
      assert.deepEqual(chamadas, ["alias:true"]);
      const ev = await admin.query(
        "SELECT count(*)::int AS n FROM platform.events_outbox WHERE tenant_id = $1 AND tipo = 'tenant.closed'",
        [tenant],
      );
      assert.equal(ev.rows[0]?.n, 1);
    } finally {
      await pool.end();
    }
  });

  it("um pedido cancelado não corre; uma fase sem adaptador falha pelo nome e, passado o prazo e a folga, conta como parada", async () => {
    const cancelado = await tenantAtivo("off-ciclo-cancelado");
    await pedidoVerificado(cancelado.tenant);
    await cancelarPedido(lote, { tenantId: cancelado.tenant, canal: metaEspia().canal, agora: dia(1) });
    const parado = await tenantAtivo("off-ciclo-parado");
    await pedidoVerificado(parado.tenant);

    const pool = conjuntoDoLote();
    try {
      const metricas = new MetricasDoOffboarding();
      const meta = metaEspia();
      // A Meta só falha no WABA do tenant parado: os outros tenants da base (de outros ensaios) seguem.
      const canal: CanalDaMeta = {
        ...meta.canal,
        cancelarSubscricao: async (w) => {
          if (w === parado.waba) throw new PortaSemAdaptadorError("meta");
          await meta.canal.cancelarSubscricao(w);
        },
      };
      const r = await new CicloDoOffboarding({
        lote: pool as unknown as ConjuntoSql,
        portas: { canal, revogacao: REVOGACAO_SEM_ADAPTADOR, telefones: TELEFONES_DE_ENSAIO },
        metricas,
        relogio: () => dia(3),
      }).correr();
      assert.ok(r.falhas.includes("canal"));
      assert.doesNotMatch(JSON.stringify(r), new RegExp(parado.tenant));
      assert.equal(meta.chamadas.filter((c) => c.endsWith(cancelado.waba)).length, 0, "o cancelado não correu");
      assert.equal((await fases(cancelado.tenant)).canal?.estado, "cancelada");
      assert.equal((await fases(parado.tenant)).canal?.estado, "pendente", "a fase ficou onde estava");
      // O prazo do canal é o D1; no D3, com a folga de 24 h, está parada.
      assert.ok(paradas(metricas.exposicao(), "canal") >= 1);
      assert.match(metricas.exposicao(), /offboarding_execucoes_total\{fase="canal",desfecho="falhou"\} [1-9]/);
    } finally {
      await pool.end();
    }
  });

  it("a contagem das paradas: a fase que espera outra não conta, e a que podia correr e não correu conta", async () => {
    const tenant = (await tenantAtivo("off-ciclo-contagem")).tenant;
    await pedidoVerificado(tenant);
    const contar = async (): Promise<Record<string, number>> => {
      const { rows } = await admin.query(SQL_CONTAGEM_DAS_FASES, [dia(40), 24]);
      const total: Record<string, number> = {};
      for (const r of rows) total[String(r.fase)] = (total[String(r.fase)] ?? 0) + Number(r.paradas);
      return total;
    };
    const marcar = (fase: string, estado: string) =>
      admin.query("UPDATE platform.offboarding_run SET estado = $3 WHERE tenant_id = $1 AND fase = $2", [tenant, fase, estado]);
    // Uma purga suspensa por disputa, e o certificado atrás dela: nenhum dos dois está parado.
    for (const fase of ["canal", "pendentes", "exportacao", "revogacao"]) await marcar(fase, "concluida");
    const antes = await contar();
    await marcar("purga", "suspensa_disputa");
    const comDisputa = await contar();
    // Antes, a purga pendente com a revogação concluída podia correr e não correu: contava.
    assert.equal((comDisputa.purga ?? 0) - (antes.purga ?? 0), -1, "a disputa não é paragem");
    assert.equal(comDisputa.certificado ?? 0, antes.certificado ?? 0,
      "o certificado pendente atrás de uma purga por concluir não conta");
    // Com a purga concluída, o certificado podia correr e não correu: conta.
    await marcar("purga", "concluida");
    const semEntrega = await contar();
    assert.equal((semEntrega.certificado ?? 0) - (comDisputa.certificado ?? 0), 1);
    // E uma falhada conta sempre.
    await marcar("certificado", "falhada");
    assert.equal((await contar()).certificado, semEntrega.certificado);
  });
});

// ------------------------------------------------- as provas do titular (KAM-248)

const PEPPER_DAS_PROVAS = Buffer.alloc(32, 0x5a);
const PEPPER_DO_DESTINO_DAS_PROVAS = Buffer.alloc(32, 0x71);
const T0_DAS_PROVAS = new Date(Date.now() - 2 * 60 * 60 * 1000);

/** As provas sobre a base como o processo do dono as monta: `kamba_app`, o SMS falso e um relógio na mão. */
function provasNaBase(app: pg.Client) {
  const relogio = { agora: T0_DAS_PROVAS };
  const sms = new FakeSmsProvider({ relogio: () => relogio.agora });
  const provas = new ProvasNaBase({
    bd: app,
    relogio: () => relogio.agora,
    otp: {
      contadores: new ContadoresEmMemoria(),
      provedor: new OtpPorSmsLocal({ sms, pepperDoDestino: PEPPER_DO_DESTINO_DAS_PROVAS }),
      chave: PEPPER_DAS_PROVAS,
      relogio: () => relogio.agora,
    },
  });
  const codigo = (): string => {
    const achado = /([0-9]{6})/.exec(sms.enviados.at(-1)?.corpo ?? "")?.[1];
    assert.ok(achado, "o SMS do codigo nao saiu");
    return achado;
  };
  return { provas, relogio, sms, codigo };
}

describe("as provas do titular na base (KAM-248)", () => {
  let app: pg.Client;
  before(async () => {
    app = await ligar("app");
  });
  after(async () => {
    await admin.query("DELETE FROM platform.offboarding_prova WHERE tenant_id = ANY($1::uuid[])", [meus]);
    await app.end();
  });

  it("o OTP e a ligação conferem uma vez cada, e a base guarda só os resumos", async () => {
    const tenant = await criarTenant(admin, "off-provas");
    meus.push(tenant);
    const { provas, codigo } = provasNaBase(app);
    const envio = await provas.emitirOtp(tenant, new Telefone("+244 999 000 611", [PEPPER_DAS_PROVAS]));
    assert.equal(envio.enviado, true);
    const { token } = await provas.emitirLigacao(tenant);
    const otp = codigo();

    const { rows } = await admin.query(
      "SELECT prova, segredo_hmac, tentativas, usado_at FROM platform.offboarding_prova WHERE tenant_id = $1 ORDER BY prova",
      [tenant],
    );
    assert.deepEqual(rows.map((r) => r.prova), ["email", "otp"]);
    // Só os resumos: o do e-mail é o `sha256` do token, e o do OTP um HMAC de 64 hexadecimais.
    assert.equal(rows[0].segredo_hmac, resumoDoToken(token));
    assert.match(rows[1].segredo_hmac, /^[0-9a-f]{64}$/);
    assert.ok(rows.every((r) => r.segredo_hmac !== otp && r.segredo_hmac !== token), "o código e o token não se guardam");

    assert.equal(await provas.otpConfere(tenant, otp), true);
    assert.equal(await provas.otpConfere(tenant, otp), false, "uso único do OTP");
    assert.equal(await provas.ligacaoDoEmailConfere(tenant, token), true);
    assert.equal(await provas.ligacaoDoEmailConfere(tenant, token), false, "uso único da ligação");
  });

  it("a ligação vencida, a de outro tenant e o token errado não conferem; o OTP esgota às cinco erradas", async () => {
    const a = await criarTenant(admin, "off-provas-a");
    const b = await criarTenant(admin, "off-provas-b");
    meus.push(a, b);
    const { provas, relogio, codigo } = provasNaBase(app);

    const { token } = await provas.emitirLigacao(a);
    assert.equal(await provas.ligacaoDoEmailConfere(b, token), false, "o token de A não serve a B");
    assert.equal(await provas.ligacaoDoEmailConfere(a, `${token}x`), false);
    relogio.agora = new Date(T0_DAS_PROVAS.getTime() + 31 * 60_000);
    assert.equal(await provas.ligacaoDoEmailConfere(a, token), false, "vencida aos 30 minutos");

    await provas.emitirOtp(b, new Telefone("+244 999 000 612", [PEPPER_DAS_PROVAS]));
    const certo = codigo();
    const errado = certo === "000000" ? "000001" : "000000";
    for (let i = 0; i < 5; i += 1) assert.equal(await provas.otpConfere(b, errado), false);
    assert.equal(await provas.otpConfere(b, certo), false, "esgotado, o certo já não confere");
  });

  it("o pedido do titular abre com as duas provas da base, e o resultado não leva nada do dono", async () => {
    const { tenant } = await tenantAtivo("off-provas-pedido");
    const { provas, codigo, relogio } = provasNaBase(app);
    relogio.agora = new Date();
    await provas.emitirOtp(tenant, new Telefone("+244 999 000 613", [PEPPER_DAS_PROVAS]));
    const otp = codigo();
    const { token } = await provas.emitirLigacao(tenant);
    await assert.rejects(
      abrirPedido(lote, { tenantId: tenant, origem: "titular", otp: otp === "999999" ? "999998" : "999999", tokenDoEmail: token, agora: D0 }, provas),
      (e: unknown) => e instanceof ConfirmacaoIncompletaError && /falta: otp$/.test(e.message),
    );
    // KAM-332: o OTP errado não gasta a ligação — a mesma serve com o código certo.
    await abrirPedido(lote, { tenantId: tenant, origem: "titular", otp, tokenDoEmail: token, agora: D0 }, provas);
    const v = (await fases(tenant)).verificacao;
    assert.ok(v !== undefined);
    const texto = JSON.stringify(v.resultado);
    assert.ok(!texto.includes(otp) && !texto.includes(token), "nem o código nem o token no resultado");
    assert.deepEqual(v.resultado.confirmacoes, ["otp", "email"]);
  });

  it("de dois acertos concorrentes do mesmo OTP, só um confere", async () => {
    const tenant = await criarTenant(admin, "off-provas-corrida");
    meus.push(tenant);
    const app2 = await ligar("app");
    try {
      const um = provasNaBase(app);
      await um.provas.emitirOtp(tenant, new Telefone("+244 999 000 614", [PEPPER_DAS_PROVAS]));
      const otp = um.codigo();
      // O segundo pedido pára à porta do `apagar`, depois de já ter comparado: a
      // janela da corrida, aberta de propósito e não por sorte.
      let chegou!: () => void;
      const chegada = new Promise<void>((r) => { chegou = r; });
      let soltar!: () => void;
      const solto = new Promise<void>((r) => { soltar = r; });
      const bd2 = {
        async query(sql: string, valores?: readonly unknown[]) {
          if (sql === SQL_USAR_PROVA) { chegou(); await solto; }
          return app2.query(sql, valores as unknown[]);
        },
      };
      const dois = new ProvasNaBase({
        bd: bd2 as unknown as pg.Client,
        relogio: () => um.relogio.agora,
        otp: {
          contadores: new ContadoresEmMemoria(),
          provedor: new OtpPorSmsLocal({ sms: um.sms, pepperDoDestino: PEPPER_DO_DESTINO_DAS_PROVAS }),
          chave: PEPPER_DAS_PROVAS,
          relogio: () => um.relogio.agora,
        },
      });
      const segundo = dois.otpConfere(tenant, otp);
      await chegada;
      assert.equal(await um.provas.otpConfere(tenant, otp), true, "o primeiro a marcar confere");
      soltar();
      assert.equal(await segundo, false, "o que perdeu a corrida não confere");
    } finally {
      await app2.end();
    }
  });
});

describe("o pedido aberto pelo lote com as provas que o painel consumiu (KAM-332)", () => {
  let app: pg.Client;
  before(async () => {
    app = await ligar("app");
  });
  after(async () => {
    await admin.query("DELETE FROM platform.offboarding_prova WHERE tenant_id = ANY($1::uuid[])", [meus]);
    await app.end();
  });

  it("sem as duas provas consumidas nada abre; consumidas no painel, o lote abre como kamba_batch", async () => {
    const { tenant } = await tenantAtivo("off-provas-lote");
    const { provas, codigo, relogio } = provasNaBase(app);
    relogio.agora = new Date();
    const conferidas = provasConferidasNaBase(app);
    const marca = CONFERIDA_NO_PAINEL;
    const pedido = { tenantId: tenant, origem: "titular" as const, otp: marca, tokenDoEmail: marca, agora: D0 };

    await provas.emitirOtp(tenant, new Telefone("+244 999 000 615", [PEPPER_DAS_PROVAS]));
    const otp = codigo();
    const { token } = await provas.emitirLigacao(tenant);
    // Emitidas e não consumidas: o lote recusa as duas.
    await assert.rejects(abrirPedido(lote, pedido, conferidas), /falta: otp, email$/);
    // Só o OTP consumido: nenhuma das duas tem a marca, que só o consumo da
    // ligação escreve, e nas duas linhas (KAM-339).
    assert.equal(await provas.otpConfere(tenant, otp), true);
    await assert.rejects(abrirPedido(lote, pedido, conferidas), /falta: otp, email$/);
    assert.equal(await provas.ligacaoDoEmailConfere(tenant, token), true);

    // Um código a sério no lugar do marcador não serve: o lote não confere códigos.
    await assert.rejects(abrirPedido(lote, { ...pedido, otp }, conferidas), /falta: otp$/);
    const r = await abrirPedido(lote, pedido, conferidas);
    assert.equal(r.aberto, true);
    assert.deepEqual((await fases(tenant)).verificacao?.resultado.confirmacoes, ["otp", "email"]);
  });

  it("as provas consumidas de outro tenant, ou fora da janela, não abrem", async () => {
    const a = await tenantAtivo("off-provas-lote-a");
    const b = await tenantAtivo("off-provas-lote-b");
    const { provas, codigo, relogio } = provasNaBase(app);
    relogio.agora = new Date();
    await provas.emitirOtp(a.tenant, new Telefone("+244 999 000 616", [PEPPER_DAS_PROVAS]));
    assert.equal(await provas.otpConfere(a.tenant, codigo()), true);
    const { token } = await provas.emitirLigacao(a.tenant);
    assert.equal(await provas.ligacaoDoEmailConfere(a.tenant, token), true);

    const marca = CONFERIDA_NO_PAINEL;
    const pedidoDeB = { tenantId: b.tenant, origem: "titular" as const, otp: marca, tokenDoEmail: marca, agora: D0 };
    await assert.rejects(abrirPedido(lote, pedidoDeB, provasConferidasNaBase(app)), ConfirmacaoIncompletaError);
    const depois = () => new Date(Date.now() + (JANELA_DA_CONFIRMACAO_MIN + 1) * 60_000);
    await assert.rejects(
      abrirPedido(lote, { ...pedidoDeB, tenantId: a.tenant }, provasConferidasNaBase(app, depois)),
      ConfirmacaoIncompletaError,
    );
  });

  it("uma marca no futuro não deixa a janela aberta (revisão de segurança)", async () => {
    const { tenant } = await tenantAtivo("off-provas-lote-futuro");
    const { provas, codigo, relogio } = provasNaBase(app);
    relogio.agora = new Date();
    await provas.emitirOtp(tenant, new Telefone("+244 999 000 617", [PEPPER_DAS_PROVAS]));
    assert.equal(await provas.otpConfere(tenant, codigo()), true);
    const { token } = await provas.emitirLigacao(tenant);
    assert.equal(await provas.ligacaoDoEmailConfere(tenant, token), true);
    await admin.query(
      "UPDATE platform.offboarding_prova SET acertado_at = now() + interval '1 day' WHERE tenant_id = $1",
      [tenant],
    );
    const marca = CONFERIDA_NO_PAINEL;
    const pedido = { tenantId: tenant, origem: "titular" as const, otp: marca, tokenDoEmail: marca, agora: D0 };
    await assert.rejects(abrirPedido(lote, pedido, provasConferidasNaBase(app)), ConfirmacaoIncompletaError);
  });

  it("o kamba_app não escreve a marca, e o usado_at escrito à mão sem ela não abre (KAM-339)", async () => {
    const { tenant } = await tenantAtivo("off-provas-lote-a-mao");
    const outro = await criarTenant(admin, "off-provas-lote-a-mao-outro");
    meus.push(outro);
    const { provas, relogio } = provasNaBase(app);
    relogio.agora = new Date();
    await provas.emitirOtp(tenant, new Telefone("+244 999 000 618", [PEPPER_DAS_PROVAS]));
    await provas.emitirLigacao(tenant);

    /** Uma escrita como `kamba_app`, no contexto de `contexto`, e o código do erro. */
    const comoApp = async (contexto: string, sql: string): Promise<string | number> => {
      await app.query("BEGIN");
      try {
        await app.query("SELECT set_config('app.tenant_id', $1, true)", [contexto]);
        const r = await app.query(sql, [tenant]);
        await app.query("COMMIT");
        return r.rowCount ?? 0;
      } catch (erro) {
        await app.query("ROLLBACK");
        return (erro as { code?: string }).code ?? "sem_codigo";
      }
    };
    const marcar = "UPDATE platform.offboarding_prova SET acertado_at = now() WHERE tenant_id = $1";
    const inserir =
      "INSERT INTO platform.offboarding_prova (tenant_id, prova, segredo_hmac, expira_at, acertado_at) " +
      "VALUES ($1, 'otp', repeat('c', 64), now() + interval '5 minutes', now())";
    // A escrita directa da marca falha por privilégio, no próprio tenant e no contexto de outro.
    assert.equal(await comoApp(tenant, marcar), "42501");
    assert.equal(await comoApp(outro, marcar), "42501");
    assert.equal(await comoApp(tenant, inserir), "42501");
    assert.equal(await comoApp(outro, inserir), "42501");

    // O `usado_at` o `kamba_app` escreve-o (é o esgotamento do OTP): as duas «consumidas» à mão.
    assert.equal(await comoApp(tenant, "UPDATE platform.offboarding_prova SET usado_at = now() WHERE tenant_id = $1"), 2);
    const marca = CONFERIDA_NO_PAINEL;
    const pedido = { tenantId: tenant, origem: "titular" as const, otp: marca, tokenDoEmail: marca, agora: D0 };
    await assert.rejects(abrirPedido(lote, pedido, provasConferidasNaBase(app)), /falta: otp, email$/);
    assert.equal((await fases(tenant)).verificacao, undefined, "nada abriu");
  });

  it("acertadas e depois reemitidas, as provas não abrem: a marca fica, mas a prova voltou a estar por usar (KAM-339)", async () => {
    const { tenant } = await tenantAtivo("off-provas-lote-reemitidas");
    const { provas, codigo, relogio } = provasNaBase(app);
    relogio.agora = new Date();
    await provas.emitirOtp(tenant, new Telefone("+244 999 000 619", [PEPPER_DAS_PROVAS]));
    assert.equal(await provas.otpConfere(tenant, codigo()), true);
    const { token } = await provas.emitirLigacao(tenant);
    assert.equal(await provas.ligacaoDoEmailConfere(tenant, token), true);
    const marca = CONFERIDA_NO_PAINEL;
    const pedido = { tenantId: tenant, origem: "titular" as const, otp: marca, tokenDoEmail: marca, agora: D0 };
    // O controlo: acertadas, as duas conferem no lote.
    const conferidas = provasConferidasNaBase(app);
    assert.equal(await conferidas.otpConfere(tenant, marca), true);
    assert.equal(await conferidas.ligacaoDoEmailConfere(tenant, marca), true);
    // Reemitidas: a marca continua na base, e o lote já não as conta.
    await provas.emitirLigacao(tenant);
    relogio.agora = new Date(relogio.agora.getTime() + 61_000);
    await provas.emitirOtp(tenant, new Telefone("+244 999 000 619", [PEPPER_DAS_PROVAS]));
    const { rows } = await admin.query(
      "SELECT count(*)::int AS n FROM platform.offboarding_prova WHERE tenant_id = $1 AND acertado_at IS NOT NULL",
      [tenant],
    );
    assert.equal(rows[0].n, 2, "reemitir não apaga a marca");
    await assert.rejects(abrirPedido(lote, pedido, conferidas), /falta: otp, email$/);
  });
});

// ------------------------------------------- o que o dono vê e pede depois (KAM-098)

describe("a saída vista pelo dono, contra a base (KAM-098)", () => {
  const certificados: string[] = [];
  const escrever = (tenant: string, fase: string, estado: string, resultado: object) =>
    admin.query("UPDATE platform.offboarding_run SET estado = $3, resultado = $4 WHERE tenant_id = $1 AND fase = $2", [
      tenant, fase, estado, JSON.stringify(resultado),
    ]);
  const auditados = async (tenant: string): Promise<number> =>
    Number((await admin.query("SELECT count(*) AS n FROM platform.audit_log WHERE tenant_id = $1 AND entity = 'offboarding_exportacao'", [tenant])).rows[0]?.n);

  it("um pedido cancelado não se reabre com as provas que já serviram, e reabre-se com outras", async () => {
    const app = await ligar("app");
    try {
      const { tenant } = await tenantAtivo("off-reabrir");
      const { provas, codigo, relogio } = provasNaBase(app);
      relogio.agora = new Date();
      const provar = async (): Promise<void> => {
        await provas.emitirOtp(tenant, new Telefone("+244 999 000 617", [PEPPER_DAS_PROVAS]));
        assert.equal(await provas.otpConfere(tenant, codigo()), true);
        const { token } = await provas.emitirLigacao(tenant);
        assert.equal(await provas.ligacaoDoEmailConfere(tenant, token), true);
      };
      const marca = CONFERIDA_NO_PAINEL;
      const conferidas = { otp: marca, tokenDoEmail: marca };
      const abrir = async () =>
        abrirPedido(
          lote,
          { tenantId: tenant, origem: "titular", ...conferidas, agora: new Date() },
          provasConferidasNaBase(app, undefined, await canceladoEm(lote, tenant)),
        );
      await provar();
      assert.equal(await canceladoEm(lote, tenant), null);
      assert.equal((await abrir()).aberto, true);
      await cancelarPedido(lote, { tenantId: tenant, canal: metaEspia().canal, agora: new Date() });
      assert.ok((await canceladoEm(lote, tenant)) instanceof Date);
      await assert.rejects(abrir(), ConfirmacaoIncompletaError);
      relogio.agora = new Date(relogio.agora.getTime() + 61_000);
      await provar();
      assert.equal((await abrir()).aberto, true);
    } finally {
      await admin.query("DELETE FROM platform.offboarding_prova WHERE tenant_id = ANY($1::uuid[])", [meus]);
      await app.end();
    }
  });

  it("o estado segue o pedido: sem ele não há, até ao D7 cancela-se, e a loja do lado não aparece", async () => {
    const { tenant } = await tenantAtivo("off-vista");
    const { tenant: outra } = await tenantAtivo("off-vista-b");
    assert.equal(await estadoDaSaida(lote, tenant, D0), null);
    await pedidoVerificado(tenant);
    await escrever(tenant, "pendentes", "em_curso", { encomendas: 2, reservas: 0, reembolsos: 1 });
    const v = await estadoDaSaida(lote, tenant, dia(3));
    assert.deepEqual([v?.origem, v?.d0, v?.canceladoAt, v?.cancelavelAte], ["titular", D0, null, dia(7)]);
    assert.deepEqual(v?.fases.map((f) => f.fase), ["verificacao", "canal", "pendentes", "exportacao", "revogacao", "purga", "certificado"]);
    assert.deepEqual(v?.porFechar, { encomendas: 2, reservas: 0, reembolsos: 1 });
    assert.deepEqual(v?.dados, { estado: "por_fazer", geradoAt: null, podeRefazer: false });
    assert.equal(v?.certificado, false);
    assert.equal((await estadoDaSaida(lote, tenant, dia(7)))?.cancelavelAte, null);
    assert.equal(await estadoDaSaida(lote, outra, dia(3)), null);
  });

  it("os dados: outra geração pede-se uma vez por hora e antes da purga, e o pacote de antes serve até lá", async () => {
    const { tenant } = await tenantAtivo("off-dados");
    await pedidoVerificado(tenant);
    assert.equal(await pacoteDaSaida(lote, tenant), null);
    await assert.rejects(pedirNovaExportacao(lote, tenant, dia(8)), PedidoError);
    const chave = `t/${tenant}/dsar/2026/01/${randomUUID()}`;
    await escrever(tenant, "exportacao", "concluida", { chave, gerado_at: dia(8).toISOString() });
    const cedo = new Date(dia(8).getTime() + 59 * 60_000);
    assert.equal((await estadoDaSaida(lote, tenant, cedo))?.dados.podeRefazer, false);
    await assert.rejects(pedirNovaExportacao(lote, tenant, cedo), PedidoError);
    assert.equal((await estadoDaSaida(lote, tenant, dia(9)))?.dados.podeRefazer, true);
    await assert.rejects(pedirNovaExportacao(lote, tenant, dia(29)), PedidoError, "a 24 horas da purga já não");
    await pedirNovaExportacao(lote, tenant, dia(9));
    assert.equal((await fases(tenant)).exportacao?.estado, "pendente");
    assert.deepEqual((await estadoDaSaida(lote, tenant, dia(9)))?.dados, { estado: "a_refazer", geradoAt: dia(8), podeRefazer: false });
    const antes = await auditados(tenant);
    assert.equal(await pacoteDaSaida(lote, tenant), chave);
    assert.equal(await auditados(tenant), antes + 1, "levar os dados fica na auditoria");
    // Parada por uma disputa, a purga ainda não apagou nada. A correr, já não há o que levar.
    await escrever(tenant, "purga", "suspensa_disputa", {});
    assert.equal(await pacoteDaSaida(lote, tenant), chave);
    await escrever(tenant, "purga", "suspensa_disputa", { apagou: true });
    assert.equal(await pacoteDaSaida(lote, tenant), null, "parou a meio: o pacote pode já não estar lá");
    await escrever(tenant, "purga", "em_curso", {});
    assert.equal(await pacoteDaSaida(lote, tenant), null);
    assert.equal((await estadoDaSaida(lote, tenant, dia(30)))?.dados.estado, "fechados");
  });

  it("com a entrega, o painel fecha-se só na loja que mudou de dono: o número de antes não volta a entrar", async () => {
    const app = await ligar("app");
    const contactos: string[] = [];
    try {
      const { tenant: trocou } = await tenantAtivo("off-trocou");
      const { tenant: pediu } = await tenantAtivo("off-pediu");
      const { tenant: igual } = await tenantAtivo("off-igual");
      const contacto = async (t: string): Promise<string> => {
        const id = String((await admin.query("INSERT INTO platform.contacts (tenant_id) VALUES ($1) RETURNING contact_id::text", [t])).rows[0]?.["contact_id"]);
        contactos.push(id);
        return id;
      };
      for (const [t, estado] of [[trocou, "feita"], [pediu, "cancelada"]] as const) {
        await admin.query(
          `INSERT INTO platform.owner_phone_changes (tenant_id, pedido, telefone_hmac, owner_channel_wa, prazo, estado, contact_id, decidido_at, telefone_enc)
           VALUES ($1, $2, $3, true, now(), $4, $5, now(), '\\x01')`,
          [t, `troca:${randomUUID()}`, randomBytes(32).toString("hex"), estado, await contacto(t)],
        );
      }
      for (const t of [trocou, pediu, igual, trocou]) await fecharOPainelSeTrocou(app, t);
      const { rows } = await admin.query("SELECT tenant_id::text AS t, ate FROM platform.painel_revogacao WHERE tenant_id = ANY($1::uuid[])", [[trocou, pediu, igual]]);
      assert.deepEqual(rows.map((r) => r["t"]), [trocou]);
      assert.ok(Number(rows[0]?.["ate"]) > dia(365_000).getTime() / 1000);
    } finally {
      await admin.query("DELETE FROM platform.painel_revogacao WHERE tenant_id = ANY($1::uuid[])", [meus]);
      await admin.query("DELETE FROM platform.owner_phone_changes WHERE tenant_id = ANY($1::uuid[])", [meus]);
      await admin.query("DELETE FROM platform.contacts WHERE contact_id = ANY($1::uuid[])", [contactos]);
      await app.end();
    }
  });

  it("o certificado: reserva-se uma vez de cada vez, volta a tentar-se horas depois, e a primeira entrega é a que fica", async () => {
    const documento = { versao: "1.3.0", tabelas: [] };
    for (const r of ["off-cert-a", "off-cert-b", "off-cert-c"]) {
      const { tenant } = await tenantAtivo(r);
      await pedidoVerificado(tenant);
      certificados.push(tenant);
    }
    const [a, b, semDocumento] = certificados as [string, string, string];
    for (const t of [a, b]) await escrever(t, "certificado", "em_curso", { documento });
    await escrever(semDocumento, "certificado", "em_curso", {});
    const nossos = async (agora: Date): Promise<string[]> =>
      (await certificadosPorEntregar(lote, agora)).map((c) => (assert.deepEqual(c.documento, documento), c.tenantId)).filter((t) => certificados.includes(t)).sort();
    assert.deepEqual(await nossos(dia(31)), [a, b].sort());
    assert.deepEqual(await nossos(dia(31)), [], "reservados: outra volta não os manda");
    await certificadoEntregue(lote, a, "email", dia(31));
    await certificadoEntregue(lote, a, "painel", dia(32));
    await certificadoEntregue(lote, semDocumento, "painel", dia(32));
    assert.deepEqual((await fases(a)).certificado?.resultado.entrega, { canal: "email", at: dia(31).toISOString() });
    assert.equal((await fases(semDocumento)).certificado?.resultado.entrega, undefined, "sem documento não há o que entregar");
    assert.deepEqual(await nossos(new Date(dia(31).getTime() + INTERVALO_DA_ENTREGA_MS)), [b]);
    assert.deepEqual(await certificadoDaSaida(lote, a), documento);
    assert.equal(await certificadoDaSaida(lote, semDocumento), null);
    assert.equal((await estadoDaSaida(lote, a, dia(32)))?.certificado, true);
  });
});
