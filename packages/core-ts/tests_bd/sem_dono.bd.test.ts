/**
 * A volta das credenciais sem dono contra a base (KAM-514), como `kamba_batch` e com um cofre em memória.
 *
 * O cofre é o par `DopplerGravador`/`DopplerSecretProvider` verdadeiro sobre um transporte falso: o que se
 * ensaia é o nome que um escreve, o outro lista e a base aponta.
 */

import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { after, before, beforeEach, describe, it } from "node:test";

import type pg from "pg";

import {
  LeituraIncompletaError,
  TECTO_SEM_DONO,
  voltaDoSemDono,
  type ClienteSql,
} from "../src/onboarding/index.ts";
import {
  CofreInacessivelError,
  DopplerGravador,
  DopplerSecretProvider,
  EscritorPeloGravador,
  FAMILIAS_DOS_TOKENS_DO_WABA,
  type PedidoHttp,
  type PedidoHttpDeEscrita,
} from "../src/secrets/index.ts";
import { criarTenant, ligar } from "./apoio.ts";

const DO_CANAL = "meta_client_token";
const PIN = "meta_pin_2fa";
const nomeDe = (ref: string) => `KAMBA_SECRET_${ref.replace("/", "__").toUpperCase()}`;
const digitos = () => String(randomBytes(6).readUIntBE(0, 6));

/** Um projecto do Doppler em memória, com a resposta da lista à mão. */
function cofre() {
  const segredos = new Map<string, string>([["DOPPLER_CONFIG", "stg"]]);
  const estado = { lista: null as null | { status: number; corpo: string }, aoListar: async () => {}, pedidos: [] as string[] };
  const comum = { ambiente: "staging", projecto: "kamba-meta-tokens", config: "stg", tokenServico: "de-ensaio" } as const;
  const leitor = new DopplerSecretProvider({
    ...comum,
    transporte: async (p: PedidoHttp) => {
      estado.pedidos.push(p.url);
      const lista = estado.lista ?? { status: 200, corpo: JSON.stringify({ names: [...segredos.keys()] }) };
      await estado.aoListar();
      return lista;
    },
  });
  const escritor = new EscritorPeloGravador(
    new DopplerGravador({
      ...comum,
      familias: FAMILIAS_DOS_TOKENS_DO_WABA,
      transporte: async (p: PedidoHttpDeEscrita) => {
        if (p.metodo === "DELETE") return { status: segredos.delete(new URL(p.url).searchParams.get("name")!) ? 204 : 404, corpo: "" };
        for (const [n, v] of Object.entries((JSON.parse(p.corpo) as { secrets: Record<string, string> }).secrets)) segredos.set(n, v);
        return { status: 200, corpo: "{}" };
      },
    }),
  );
  return { segredos, estado, leitor, cunhar: (familia = DO_CANAL) => escritor.cunhar(familia, "criptograma"), revogar: (r: string) => escritor.revogar(r) };
}

describe("as credenciais sem dono contra a base (KAM-514)", () => {
  let admin: pg.Client;
  let app: pg.Client;
  let batch: pg.Client;
  let c: ReturnType<typeof cofre>;
  let estados: { id: string; estado: string }[] = [];
  const tenants: string[] = [];

  const portas = (o: { revogar?: boolean; sql?: pg.Client } = {}) => ({
    sql: (o.sql ?? batch) as unknown as ClienteSql,
    nomes: () => c.leitor.nomes(),
    ...(o.revogar === false ? {} : { revogar: c.revogar }),
  });
  /** Passa um dia sobre o que já se viu. */
  const umDiaDepois = () =>
    admin.query("UPDATE platform.cofre_sem_dono SET visto_desde = visto_desde - interval '24 hours', visto_at = visto_at - interval '24 hours'");
  const tem = (ref: string) => c.segredos.has(nomeDe(ref));
  const auditadas = async () =>
    (await admin.query<{ n: number }>("SELECT count(*)::int AS n FROM platform.audit_log WHERE action = 'secret.revoke' AND actor_id = 'kamba_batch:cofre_sem_dono'")).rows[0]!.n;

  async function canal(tokenRef: string, estado = "ativo"): Promise<string> {
    const t = await criarTenant(admin, "sem dono");
    tenants.push(t);
    const { rows } = await admin.query<{ id: string }>(
      `INSERT INTO platform.tenant_channels (tenant_id, waba_id, phone_number_id, channel_mode, vertical, origem, estado, token_ref)
       VALUES ($1, $2, $3, 'cloud_only', 'vendedor', 'pme', $4, $5) RETURNING id::text AS id`,
      [t, digitos(), digitos(), estado, tokenRef],
    );
    return rows[0]!.id;
  }

  async function tentativa(fase: string, o: { pin?: string; recursos?: readonly { recurso: string; ref: string }[] } = {}): Promise<void> {
    const t = await criarTenant(admin, "sem dono");
    tenants.push(t);
    await admin.query(
      `INSERT INTO platform.channel_onboarding (tenant_id, waba_id, phone_number_id, code_hash, fase, pin_ref, recursos_criados, motivo)
       VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, 'ensaio')`,
      [t, digitos(), digitos(), randomBytes(32), fase, o.pin ?? null, JSON.stringify(o.recursos ?? [])],
    );
  }

  before(async () => {
    [admin, app, batch] = await Promise.all([ligar("admin"), ligar("app"), ligar("batch")]);
    // Os canais que os outros ficheiros deixaram não estão neste cofre.
    estados = (await admin.query("SELECT id::text AS id, token_ref AS estado FROM platform.tenant_channels")).rows;
    await admin.query("UPDATE platform.tenant_channels SET token_ref = $1", [`${DO_CANAL}/DE_OUTRO_ENSAIO`]);
  });

  beforeEach(async () => {
    c = cofre();
    await admin.query("DELETE FROM platform.cofre_sem_dono");
    await admin.query("DELETE FROM platform.channel_onboarding WHERE tenant_id = ANY ($1::uuid[])", [tenants]);
    await admin.query("DELETE FROM platform.tenant_channels WHERE tenant_id = ANY ($1::uuid[])", [tenants]);
  });

  after(async () => {
    await admin.query("DELETE FROM platform.cofre_sem_dono");
    await admin.query("DELETE FROM platform.channel_onboarding WHERE tenant_id = ANY ($1::uuid[])", [tenants]);
    await admin.query("DELETE FROM platform.tenant_channels WHERE tenant_id = ANY ($1::uuid[])", [tenants]);
    await admin.query("DELETE FROM platform.tenants WHERE id = ANY ($1::uuid[])", [tenants]);
    for (const { id, estado } of estados) await admin.query("UPDATE platform.tenant_channels SET token_ref = $2 WHERE id = $1", [id, estado]);
    await Promise.all([admin.end(), app.end(), batch.end()]);
  });

  it("um segredo sem dono ha um dia e revogado e auditado; os que alguem aponta ficam", async () => {
    const [doCanal, doEncerrado, daTentativa, porDesfazer, pinPorDesfazer] = [
      await c.cunhar(), await c.cunhar(), await c.cunhar(PIN), await c.cunhar(), await c.cunhar(PIN),
    ];
    await canal(doCanal);
    await canal(doEncerrado, "encerrado");
    await tentativa("iniciado", { pin: daTentativa });
    await tentativa("falhado", { recursos: [{ recurso: "token", ref: porDesfazer }, { recurso: "subscricao", ref: digitos() }, { recurso: "pin", ref: pinPorDesfazer }] });
    const orfaos = [await c.cunhar(), await c.cunhar(PIN)];
    // Do mesmo projecto, e nunca se tocam: outra família, um nome posto à mão e uma versão anterior.
    const outros = ["KAMBA_SECRET_META_APP_SECRET", "KAMBA_SECRET_META_CLIENT_TOKEN__STAGING", `${nomeDe(doCanal)}_ANTERIOR`];
    for (const n of outros) c.segredos.set(n, "x");
    const antes = await auditadas();

    assert.deepEqual(await voltaDoSemDono(portas()), { semDono: 2, maduros: 0, revogados: 0, acimaDoTecto: false });
    assert.ok(orfaos.every(tem), "na primeira volta nao se revoga nada");
    await umDiaDepois();
    assert.deepEqual(await voltaDoSemDono(portas()), { semDono: 2, maduros: 0, revogados: 2, acimaDoTecto: false });
    assert.deepEqual(orfaos.map(tem), [false, false]);
    assert.ok([doCanal, doEncerrado, daTentativa, porDesfazer, pinPorDesfazer].every(tem));
    assert.ok(outros.every((n) => c.segredos.has(n)));
    assert.equal(await auditadas(), antes + 2);
    const { rows } = await admin.query("SELECT nome FROM platform.cofre_sem_dono WHERE revogado_at IS NOT NULL ORDER BY nome");
    assert.deepEqual(rows.map((r) => r.nome), orfaos.map(nomeDe).sort());
    assert.ok(c.estado.pedidos.every((u) => u.includes("/secrets/names?")), "os valores nao se pedem");

    // Quem o repuser no cofre recomeça a margem.
    c.segredos.set(nomeDe(orfaos[0]!), "x");
    assert.deepEqual(await voltaDoSemDono(portas()), { semDono: 1, maduros: 0, revogados: 0, acimaDoTecto: false });
  });

  it("sem com que revogar, so conta", async () => {
    const orfao = await c.cunhar();
    await voltaDoSemDono(portas({ revogar: false }));
    await umDiaDepois();
    assert.deepEqual(await voltaDoSemDono(portas({ revogar: false })), { semDono: 1, maduros: 1, revogados: 0, acimaDoTecto: false });
    assert.ok(tem(orfao));
  });

  it("23 horas nao chegam", async () => {
    const orfao = await c.cunhar();
    await voltaDoSemDono(portas());
    await admin.query("UPDATE platform.cofre_sem_dono SET visto_desde = now() - interval '23 hours 59 minutes'");
    assert.equal((await voltaDoSemDono(portas())).revogados, 0);
    assert.ok(tem(orfao));
  });

  it("uma ligacao que confirma na base entre as duas leituras, ou a seguir a elas, nao perde o segredo", async () => {
    // Gravado depois de o cofre responder e confirmado antes de a base se ler: não está na lista.
    c.estado.aoListar = async () => {
      c.estado.aoListar = async () => {};
      await tentativa("iniciado", { pin: await c.cunhar(PIN) });
    };
    assert.equal((await voltaDoSemDono(portas())).semDono, 0);

    // Visto sem dono ontem e confirmado durante a volta de hoje, depois da primeira leitura da base.
    const ref = await c.cunhar();
    await voltaDoSemDono(portas());
    await umDiaDepois();
    let leituras = 0;
    const sql = {
      query: async (texto: string, valores?: readonly unknown[]) => {
        if (texto.includes("rolbypassrls") && ++leituras === 2) await canal(ref);
        return batch.query(texto, valores as unknown[]);
      },
    } as unknown as pg.Client;
    assert.deepEqual(await voltaDoSemDono(portas({ sql })), { semDono: 1, maduros: 0, revogados: 0, acimaDoTecto: false });
    assert.ok(tem(ref));
    // E deixa de estar na lista: se um dia o largarem, a margem conta do princípio.
    assert.equal((await voltaDoSemDono(portas())).semDono, 0);
    assert.equal((await admin.query("SELECT 1 FROM platform.cofre_sem_dono")).rowCount, 0);
  });

  it("uma leitura que falha ou vem incompleta nao revoga nada", async () => {
    const orfao = await c.cunhar();
    await voltaDoSemDono(portas());
    await umDiaDepois();
    const parou = async (erro: (e: unknown) => boolean, o: Parameters<typeof portas>[0] = {}) => {
      await assert.rejects(voltaDoSemDono(portas(o)), erro);
      assert.ok(tem(orfao));
    };
    const motivo = (m: string) => (e: unknown) => e instanceof LeituraIncompletaError && e.motivo === m;
    const doCofre = (e: unknown) => e instanceof CofreInacessivelError;

    for (const lista of [
      { status: 500, corpo: "" },
      { status: 403, corpo: "" },
      { status: 200, corpo: `{"names": ["${nomeDe(orfao)}", "KAM` },
      { status: 200, corpo: `["${nomeDe(orfao)}"]` },
      { status: 200, corpo: `{"names": ["${nomeDe(orfao)}", null]}` },
      { status: 200, corpo: "null" },
    ]) {
      c.estado.lista = lista;
      await parou(doCofre);
    }
    c.estado.lista = null;

    // A lista não tem o token de um canal vivo: não é a deste ambiente, ou falta-lhe um bocado.
    const vivo = await canal(`${DO_CANAL}/${randomBytes(16).toString("hex")}`);
    await parou(motivo("cofre_incompleto"));
    await admin.query("DELETE FROM platform.tenant_channels WHERE id = $1", [vivo]);

    // Um canal desligado não: a religação que falhou no fim deixa-o a apontar um token já revogado.
    const desligado = await canal(`${DO_CANAL}/${randomBytes(16).toString("hex")}`, "desligado");
    assert.equal((await voltaDoSemDono(portas({ revogar: false }))).maduros, 1);
    await admin.query("DELETE FROM platform.tenant_channels WHERE id = $1", [desligado]);

    // A RLS esconde tudo a outro papel, sem erro. Aqui o `kamba_app` nem lê a tabela.
    await parou(motivo("sem_papel_de_lote"), { sql: app });
    const falso = (linha: object) => ({ query: async () => ({ rows: [linha] }) }) as unknown as pg.Client;
    await parou(motivo("sem_papel_de_lote"), { sql: falso({ atravessa: false, vivos: [], refs: [] }) });
    await parou(motivo("base_sem_referencias"), { sql: falso({ atravessa: true, vivos: ["litellm/x"], refs: [] }) });
    await parou((e) => (e as Error).name === "SecretRefInvalidaError", { sql: falso({ atravessa: true, vivos: [], refs: [`${DO_CANAL}/a b`] }) });
    const emBaixo = { query: async () => Promise.reject(new Error("base em baixo")) } as unknown as pg.Client;
    await parou((e) => (e as Error).message === "base em baixo", { sql: emBaixo });

    // Lidas as duas, revoga-se: o que parou as de cima foi a leitura.
    assert.equal((await voltaDoSemDono(portas())).revogados, 1);
  });

  it("acima do tecto nao se revoga nenhum, e diz-se", async () => {
    const refs = await Promise.all(Array.from({ length: TECTO_SEM_DONO + 1 }, () => c.cunhar()));
    await voltaDoSemDono(portas());
    await umDiaDepois();
    assert.deepEqual(await voltaDoSemDono(portas()), { semDono: 6, maduros: 6, revogados: 0, acimaDoTecto: true });
    assert.ok(refs.every(tem));
    c.segredos.delete(nomeDe(refs[0]!));
    assert.equal((await voltaDoSemDono(portas())).revogados, TECTO_SEM_DONO);
  });

  it("o cofre que falha a apagar para a volta, e a seguinte acaba", async () => {
    const orfao = await c.cunhar();
    await voltaDoSemDono(portas());
    await umDiaDepois();
    const revogar = async () => Promise.reject(new CofreInacessivelError("doppler", "ensaio"));
    await assert.rejects(voltaDoSemDono({ ...portas(), revogar }), CofreInacessivelError);
    assert.ok(tem(orfao));
    assert.equal((await voltaDoSemDono(portas())).revogados, 1);
  });

  it("a tabela e so do lote, e so aceita nomes cunhados", async () => {
    await assert.rejects(app.query("SELECT 1 FROM platform.cofre_sem_dono"), { code: "42501" });
    for (const nome of ["KAMBA_SECRET_META_APP_SECRET", `KAMBA_SECRET_META_CLIENT_TOKEN__${"a".repeat(32)}`]) {
      await assert.rejects(batch.query("INSERT INTO platform.cofre_sem_dono (nome) VALUES ($1)", [nome]), { code: "23514" });
    }
  });
});
