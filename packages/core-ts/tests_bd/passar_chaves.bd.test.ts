/**
 * KAM-577: trocar duas vezes seguidas cada chave de cifra da base sem perder nada, com o comando verdadeiro
 * (`services/onboarding-web/src/passar_chaves.ts`) e os papéis verdadeiros. Corre-o o `db/tests_lote/test_passar_chaves.py`.
 */

import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { randomBytes, randomInt, randomUUID } from "node:crypto";
import { join } from "node:path";
import { after, before, describe, it } from "node:test";

import type pg from "pg";

import { lerLojas, passar, saida, SQL_LOJAS, type Portas } from "../../../services/onboarding-web/src/passar_chaves.ts";
import { cifraDoContacto } from "../src/avisos/cifra.ts";
import { EnvKeyProvider, gerarChaveVersionada, Identidade } from "../src/identity/index.ts";
import { anelDosDados, cifrarDadoDoCaso, decifrarDadoDoCaso } from "../src/inscricao/dados_do_caso.ts";
import { cifrarTelefoneDoCaso, decifrarTelefoneDoCaso, lerAnelDoTelefone, TelefoneDoCasoEmClaro } from "../src/inscricao/telefone_do_caso.ts";
import { passarContactosDoDono, passarTelefonesDoCaso } from "../src/keyring/guardados.ts";
import { EnvSecretProvider, nomeDaVariavel, SUFIXO_ANTERIOR } from "../src/secrets/index.ts";
import { bsuidDeEnsaio, criarTenant, daquiAUmAno, ligar, telefoneDeEnsaio } from "./apoio.ts";

const COMANDO = join(import.meta.dirname, "../../../services/onboarding-web/src/passar_chaves.ts");
const CHAVES = ["kek_contact_dek", "kek_contacto_dono", "kek_telefone_do_caso", "kek_dados_do_caso"] as const;

const env: Record<string, string> = { KAMBA_ENV: "dev" };
const cofre = new EnvSecretProvider({ ambiente: "dev", env });
let admin: pg.Client, id: pg.Client, batch: pg.Client, app: pg.Client;
let identidade: Identidade;

/** A nova entra como actual, e a que lá estava passa a anterior: a mais antiga sai do anel. */
function rodar(kid: string): void {
  for (const chave of CHAVES) {
    const variavel = nomeDaVariavel(chave);
    if (env[variavel] !== undefined) env[variavel + SUFIXO_ANTERIOR] = env[variavel];
    env[variavel] = gerarChaveVersionada(kid);
  }
}

/** Só a actual: a prova de que a antiga já não faz falta. */
function semAnterior(): () => void {
  const guardadas = CHAVES.map((c) => nomeDaVariavel(c) + SUFIXO_ANTERIOR).map((v) => [v, env[v]] as const);
  for (const [v] of guardadas) delete env[v];
  return () => {
    for (const [v, valor] of guardadas) if (valor !== undefined) env[v] = valor;
  };
}

interface Loja {
  readonly tenant: string;
  readonly caso: string;
  readonly troca: string;
  readonly contactos: readonly { readonly id: string; readonly telefone: string; readonly bsuid: string }[];
  readonly telefone: string;
  readonly novo: string;
  readonly sms: string;
}

/** Um número de dono, fictício: 999 não está atribuído. */
const numeroDoDono = () => `+244999${String(randomInt(1_000_000)).padStart(6, "0")}`;
const claro = (valor: string) => ({ revelar: () => valor });

/** Uma loja por aprovar: tem o caso, com o telefone e o NIF cifrados, e nenhuma linha na `tenants`. */
async function porAprovar(): Promise<{ tenant: string; caso: string; telefone: string }> {
  const [tenant, caso, telefone] = [randomUUID(), randomUUID(), numeroDoDono()];
  const deste = { tenantId: tenant, onboardingId: caso };
  const dosDados = anelDosDados("kek_dados_do_caso", await cofre.getRing("kek_dados_do_caso"));
  await admin.query(
    `INSERT INTO platform.onboarding_case
       (id, tenant_id, fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac, email_enc)
     VALUES ($1, $2, 'kyc_pendente', 'convite', 'Loja por aprovar', 'alimentar', $3, $4, $5, $6, NULL)`,
    [
      caso, tenant, cifrarDadoDoCaso(dosDados, deste, "nif_enc", claro("5417000578")), randomBytes(32),
      cifrarTelefoneDoCaso(await lerAnelDoTelefone(cofre), deste, new TelefoneDoCasoEmClaro(telefone)), randomBytes(32),
    ],
  );
  return { tenant, caso, telefone };
}

async function loja(contactos = 3): Promise<Loja> {
  const tenant = await criarTenant(admin, "passar-chaves");
  const pessoas = [];
  for (let n = 0; n < contactos; n += 1) {
    const [bsuid, telefone] = [bsuidDeEnsaio(), telefoneDeEnsaio()];
    const { contactId } = await identidade.resolveContact(id, {
      tenantId: tenant, bsuid, telefone, guardarTelefone: { finalidade: "entrega", expiraAt: daquiAUmAno() },
    });
    pessoas.push({ id: contactId, telefone, bsuid });
  }
  const [caso, troca, telefone, novo, sms] = [randomUUID(), randomUUID(), numeroDoDono(), numeroDoDono(), numeroDoDono()];
  const doTelefone = await lerAnelDoTelefone(cofre);
  const dosDados = anelDosDados("kek_dados_do_caso", await cofre.getRing("kek_dados_do_caso"));
  const deste = { tenantId: tenant, onboardingId: caso };
  await admin.query(
    `INSERT INTO platform.onboarding_case
       (id, tenant_id, fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac, email_enc)
     VALUES ($1, $2, 'kyc_pendente', 'convite', 'Loja de ensaio', 'alimentar', $3, $4, $5, $6, $7)`,
    [
      caso, tenant, cifrarDadoDoCaso(dosDados, deste, "nif_enc", claro("5417000577")), randomBytes(32),
      cifrarTelefoneDoCaso(doTelefone, deste, new TelefoneDoCasoEmClaro(telefone)), randomBytes(32),
      cifrarDadoDoCaso(dosDados, deste, "email_enc", claro("dono@exemplo.test")),
    ],
  );
  await admin.query(
    `INSERT INTO platform.owner_phone_changes
       (change_id, tenant_id, pedido, telefone_hmac, owner_channel_wa, prazo, estado, contact_id, decidido_at, telefone_enc)
     VALUES ($1, $2, $3, $4, true, now(), 'feita', $5, now(), $6)`,
    [
      troca, tenant, `troca:${troca}`, randomBytes(32).toString("hex"), pessoas[0]?.id,
      cifrarTelefoneDoCaso(doTelefone, { tenantId: tenant, onboardingId: troca }, new TelefoneDoCasoEmClaro(novo)),
    ],
  );
  await admin.query("INSERT INTO platform.owner_contacts (tenant_id, canal, endereco_enc, verificado_at) VALUES ($1, 'sms', $2, now())", [
    tenant, await cifraDoContacto(cofre).cifrar(tenant, sms),
  ]);
  return { tenant, caso, troca, contactos: pessoas, telefone, novo, sms };
}

/** Lê tudo o que a loja tem cifrado, com o anel de agora. Levanta se alguma coisa não abrir. */
async function lerTudo(l: Loja): Promise<void> {
  for (const c of l.contactos) {
    const lidos = await identidade.lerEndpoints(id, l.tenant, c.id);
    assert.deepEqual([lidos.bsuids, lidos.telefones.map((t) => t.telefone)], [[c.bsuid], [c.telefone]]);
  }
  const [linha] = (await admin.query("SELECT phone_enc, nif_enc, email_enc FROM platform.onboarding_case WHERE id = $1", [l.caso])).rows;
  const [mudou] = (await admin.query("SELECT telefone_enc FROM platform.owner_phone_changes WHERE change_id = $1", [l.troca])).rows;
  const [dono] = (await admin.query("SELECT endereco_enc, verificado_at FROM platform.owner_contacts WHERE tenant_id = $1", [l.tenant])).rows;
  const doTelefone = await lerAnelDoTelefone(cofre);
  const dosDados = anelDosDados("kek_dados_do_caso", await cofre.getRing("kek_dados_do_caso"));
  const deste = { tenantId: l.tenant, onboardingId: l.caso };
  assert.equal(decifrarTelefoneDoCaso(doTelefone, deste, linha.phone_enc).revelar(), l.telefone);
  assert.equal(decifrarTelefoneDoCaso(doTelefone, { tenantId: l.tenant, onboardingId: l.troca }, mudou.telefone_enc).revelar(), l.novo);
  assert.equal(decifrarDadoDoCaso(dosDados, deste, "nif_enc", linha.nif_enc), "5417000577");
  assert.equal(decifrarDadoDoCaso(dosDados, deste, "email_enc", linha.email_enc), "dono@exemplo.test");
  assert.equal(await cifraDoContacto(cofre).decifrar(l.tenant, dono.endereco_enc), l.sms);
  assert.notEqual(dono.verificado_at, null, "a prova do número do dono mantém-se");
}

function url(papel: string, senha: string): string {
  const u = new URL(`postgresql://${process.env["KAMBA_DB_HOST"] ?? "127.0.0.1"}:${process.env["KAMBA_DB_PORT"] ?? "5432"}/${process.env["KAMBA_DB_NAME"]}`);
  u.username = papel;
  u.password = process.env[senha] ?? "";
  return u.href;
}

/** O comando num processo seu, como num contentor: só com as variáveis de lá. */
async function correr(argumentos: readonly string[], entrada = ""): Promise<{ codigo: number | null; saida: string; erros: string }> {
  const filho = spawn(process.execPath, [COMANDO, ...argumentos], {
    env: {
      PATH: process.env["PATH"] ?? "", ...env,
      KAMBA_LOTE_DB_URL: url("kamba_batch", "KAMBA_SECRET_DB_BATCH_PASSWORD"),
      KAMBA_LOTE_IDENTITY_DB_URL: url("kamba_identity", "KAMBA_SECRET_DB_IDENTITY_PASSWORD"),
      ONBOARDING_IDENTITY_DB_URL: url("kamba_identity", "KAMBA_SECRET_DB_IDENTITY_PASSWORD"),
    },
  });
  let [lido, erros] = ["", ""];
  filho.stdio[1].setEncoding("utf8").on("data", (d: string) => (lido += d));
  filho.stdio[2].setEncoding("utf8").on("data", (d: string) => (erros += d));
  filho.stdin.end(entrada);
  const codigo = await new Promise<number | null>((r) => filho.on("close", r));
  return { codigo, saida: lido, erros };
}

const linha = (outcome: string, tenant_id?: string) => `${JSON.stringify({ level: "info", outcome, tenant_id })}\n`;
const lista = (...lojas: readonly Loja[]) => lojas.map((l) => linha("loja_a_passar", l.tenant)).join("") + linha(`lojas_a_passar_${lojas.length}`);
const outcomes = (saida: string): string[] => saida.trim().split("\n").map((l) => JSON.parse(l).outcome);

/** As portas do comando só com as lojas deste ensaio: a base tem as dos outros, cifradas com chaves que já ninguém tem. */
function portas(...lojas: readonly Loja[]): Portas {
  const doLote = {
    query: async (sql: string, valores?: unknown[]) => {
      const r = await batch.query(sql, valores);
      return sql === SQL_LOJAS ? { ...r, rows: r.rows.filter((l) => lojas.some((x) => x.tenant === l.id)) } : r;
    },
  };
  const por: Record<string, unknown> = { KAMBA_LOTE_DB_URL: doLote, KAMBA_LOTE_IDENTITY_DB_URL: id, ONBOARDING_IDENTITY_DB_URL: id };
  return { env, ligar: async (v) => por[v] as never, entrada: async () => lista(...lojas) };
}

describe("KAM-577", () => {
  before(async () => {
    [admin, id, batch, app] = await Promise.all([ligar("admin"), ligar("identity"), ligar("batch"), ligar("app")]);
    // A versão do HMAC é de toda a base: se outro ensaio já registou uma, este usa-lhe o nome com uma chave sua.
    const [viva] = (await admin.query("SELECT kid FROM platform.hmac_key_versions WHERE estado = 'actual'")).rows;
    env[nomeDaVariavel("pepper_contact_hmac")] = gerarChaveVersionada(viva?.kid ?? "k577");
    rodar("v1");
    identidade = await Identidade.arrancar({ chaves: new EnvKeyProvider({ ambiente: "dev", env }), env });
    if (viva === undefined) await identidade.iniciarRotacao(id, "k577");
  });
  after(async () => {
    await Promise.all([admin, id, batch, app].map((c) => c.end()));
  });

  it("duas trocas seguidas de cada chave não perdem nada, e no fim a chave antiga não faz falta", async () => {
    const [a, b] = [await loja(), await loja()];
    for (const kid of ["v2", "v3"]) {
      rodar(kid);
      for (const chave of CHAVES) {
        const contar = await passar(chave, portas(a, b), true);
        assert.ok(contar.porPassar > 0 && contar.passadas === 0, `${chave}: contar não escreve`);
        assert.equal(saida(contar), 3);
        const antes = chave === "kek_contacto_dono" ? contar.ilegiveis : 0;
        const r = await passar(chave, portas(a, b), false);
        assert.equal(r.passadas, { kek_contact_dek: 6, kek_contacto_dono: 2, kek_telefone_do_caso: 4, kek_dados_do_caso: 4 }[chave], chave);
        assert.equal(r.porPassar - antes, 0, chave);
        assert.equal(r.ilegiveis, antes, chave);
        assert.equal((await passar(chave, portas(a, b), false)).passadas, 0, `${chave}: repetir não faz nada`);
      }
      const repor = semAnterior();
      await lerTudo(a);
      await lerTudo(b);
      repor();
    }
  });

  it("sem passar, a segunda troca deixa tudo ilegível, e o comando conta-o e não lhe toca", async () => {
    const a = await loja(1);
    const fotografia = async () =>
      JSON.stringify((await admin.query(
        `SELECT wrapped_dek, kek_id, phone_enc, nif_enc, endereco_enc FROM platform.contact_deks d
           JOIN platform.onboarding_case c USING (tenant_id) JOIN platform.owner_contacts o USING (tenant_id) WHERE d.tenant_id = $1`,
        [a.tenant])).rows);
    rodar("w1");
    rodar("w2");
    const antes = await fotografia();
    await assert.rejects(lerTudo(a), /não tem a versão|nao esta no anel|não está no anel/);
    for (const chave of ["kek_contact_dek", "kek_telefone_do_caso", "kek_dados_do_caso"] as const) {
      const r = await passar(chave, portas(a), false);
      assert.deepEqual([r.passadas, r.ilegiveis === r.vistas, r.porPassar === r.vistas, r.vistas > 0], [0, true, true, true], chave);
      assert.equal(saida(r), 3);
    }
    assert.equal((await identidade.reembrulharDeks(id, a.tenant)).ilegiveis.length, 1, "conta-se qual não abre");
    await passar("kek_contacto_dono", portas(a), false);
    assert.equal(await fotografia(), antes);
  });

  it("cortada a meio, retoma onde ficou", async () => {
    const a = await loja(5);
    rodar("x1");
    let escritas = 0;
    const cortada = {
      query: async (sql: string, valores?: unknown[]) => {
        if (sql.startsWith("UPDATE platform.contact_deks") && (escritas += 1) === 4) throw new Error("a rede caiu");
        return id.query(sql, valores);
      },
    };
    await assert.rejects(identidade.reembrulharDeks(cortada as never, a.tenant, { lote: 2 }), /a rede caiu/);
    const contagem = await identidade.reembrulharDeks(id, a.tenant, { soContar: true });
    assert.deepEqual([contagem.vistas, contagem.passadas, contagem.porPassar], [5, 0, 3], "a página cortada desfez-se");
    await lerTudo(a);
    const resto = await identidade.reembrulharDeks(id, a.tenant, { lote: 2 });
    assert.deepEqual([resto.vistas, resto.passadas, resto.porPassar, resto.ilegiveis.length], [5, 3, 0, 0]);
    for (const chave of CHAVES.slice(1)) await passar(chave, portas(a), false);
    semAnterior();
    await lerTudo(a);
  });

  it("um contacto apagado a meio fica apagado, e um telefone gravado a meio fica o novo", async () => {
    const a = await loja(2);
    rodar("y1");
    const [vitima, outro] = a.contactos;
    const outra = await ligar("identity");
    let apagou = false;
    const entremeada = {
      query: async (sql: string, valores?: unknown[]) => {
        const r = await id.query(sql, valores);
        // Depois de ler os embrulhos e antes de escrever: o apagamento a pedido passa à frente.
        if (sql.startsWith("SELECT dek_id, wrapped_dek") && !apagou) {
          apagou = true;
          await identidade.eraseContact(outra, a.tenant, vitima?.id ?? "");
        }
        return r;
      },
    };
    const r = await identidade.reembrulharDeks(entremeada as never, a.tenant);
    await outra.end();
    assert.deepEqual([r.passadas, r.porPassar], [1, 0]);
    const deks = (await admin.query("SELECT contact_id, wrapped_dek, destroyed_at FROM platform.contact_deks WHERE tenant_id = $1", [a.tenant])).rows;
    const dela = deks.find((d) => d.contact_id === vitima?.id);
    assert.deepEqual([dela.wrapped_dek, dela.destroyed_at === null], [null, false], "a chave destruída não volta");
    assert.equal((await identidade.lerEndpoints(id, a.tenant, outro?.id ?? "")).telefones[0]?.telefone, outro?.telefone);

    const novo = await cifraDoContacto(cofre).cifrar(a.tenant, a.novo);
    let gravou = false;
    const noMeio = {
      query: async (sql: string, valores?: unknown[]) => {
        const lidas = await batch.query(sql, valores);
        if (lidas.rows.some((l) => l.tenant_id === a.tenant) && !gravou) {
          gravou = true;
          await admin.query("UPDATE platform.owner_contacts SET endereco_enc = $2 WHERE tenant_id = $1", [a.tenant, novo]);
        }
        return lidas;
      },
    };
    await passarContactosDoDono({ sql: noMeio, cofre });
    const [dono] = (await admin.query("SELECT endereco_enc FROM platform.owner_contacts WHERE tenant_id = $1", [a.tenant])).rows;
    assert.deepEqual(dono.endereco_enc, novo);
  });

  it("duas trocas da chave de pesquisa: cada contacto continua a ser encontrado, só com a chave nova", async () => {
    const a = await loja(2);
    const variavel = nomeDaVariavel("pepper_contact_hmac");
    const encontrar = async (bsuid: string) => {
      const so = { ...env };
      delete so[variavel + SUFIXO_ANTERIOR];
      const nova = await Identidade.arrancar({ chaves: new EnvKeyProvider({ ambiente: "dev", env: so }), env: so });
      return nova.resolveContact(id, { tenantId: a.tenant, bsuid });
    };
    // Um contacto de que só se guardou a pesquisa do telefone, sem o número: não se pode refazer.
    const semNumero = { bsuid: bsuidDeEnsaio(), telefone: telefoneDeEnsaio() };
    const { contactId } = await identidade.resolveContact(id, { tenantId: a.tenant, ...semNumero });
    for (const volta of ["1", "2"]) {
      env[variavel + SUFIXO_ANTERIOR] = env[variavel] as string;
      env[variavel] = gerarChaveVersionada(`p${volta}.${randomBytes(4).toString("hex")}`);
      const conta = await passar("pepper_contact_hmac", portas(a), true);
      assert.deepEqual([conta.passadas, conta.porPassar > 0], [0, true], "contar não escreve");
      if (volta === "1") {
        const falta = await passar("pepper_contact_hmac", portas(a), false);
        assert.deepEqual([falta.passadas, falta.porPassar, saida(falta)], [5, 2, 3], "o telefone sem número, e a versão antiga ainda registada");
      }
      const r = await passar("pepper_contact_hmac", portas(a), false, true);
      assert.deepEqual([r.porPassar, saida(r)], [0, 0]);
      assert.equal((await passar("pepper_contact_hmac", portas(a), false)).passadas, 0, "repetir não faz nada");
      for (const c of a.contactos) assert.equal((await encontrar(c.bsuid)).contactId, c.id);
      assert.equal((await encontrar(semNumero.bsuid)).contactId, contactId, "sem a pesquisa por telefone, reconhece-se pelo BSUID");
    }
    delete env[variavel + SUFIXO_ANTERIOR];
    identidade = await Identidade.arrancar({ chaves: new EnvKeyProvider({ ambiente: "dev", env }), env });
  });

  it("uma loja por aprovar também passa: a lista não é só a das lojas que já nasceram", async () => {
    const p = await porAprovar();
    rodar("n1");
    const lojas = await correr(["--lojas"]);
    assert.ok(lerLojas(lojas.saida).includes(p.tenant), "a loja por aprovar ficou de fora da lista");
    for (const chave of ["kek_telefone_do_caso", "kek_dados_do_caso"] as const) {
      assert.equal((await passar(chave, portas({ tenant: p.tenant } as Loja), false)).passadas, 1, chave);
    }
    const repor = semAnterior();
    const [linha] = (await admin.query("SELECT phone_enc FROM platform.onboarding_case WHERE id = $1", [p.caso])).rows;
    const lido = decifrarTelefoneDoCaso(await lerAnelDoTelefone(cofre), { tenantId: p.tenant, onboardingId: p.caso }, linha.phone_enc);
    assert.equal(lido.revelar(), p.telefone);
    repor();
  });

  it("com o papel errado recusa, em vez de ler zero e dizer que acabou", async () => {
    await assert.rejects(passarContactosDoDono({ sql: app, cofre }), /kamba_batch/);
    const trocadas: Portas = { ...portas(), ligar: async () => app as never };
    await assert.rejects(passar("kek_contact_dek", trocadas, false), /papel_errado/);
    const a = await loja(1);
    for (const outro of [batch, app]) {
      const errada: Portas = { ...portas(a), ligar: async () => outro as never };
      for (const chave of ["kek_telefone_do_caso", "kek_dados_do_caso"] as const) await assert.rejects(passar(chave, errada, false), /papel_errado/);
    }
  });

  it("quem passa o registo só mexe na loja do contexto", async () => {
    const [a, b] = [await loja(1), await loja(1)];
    rodar("z1");
    // Sem filtro de loja no SQL: só a RLS separa as duas. O caso de B muda no contexto de B, e em mais nenhum.
    const mudar = async (tenant: string | null) => {
      await id.query("BEGIN");
      if (tenant !== null) await id.query("SELECT set_config('app.tenant_id', $1, true)", [tenant]);
      const r = await id.query("UPDATE platform.onboarding_case SET phone_enc = phone_enc WHERE id = $1 RETURNING id", [b.caso]).then((x) => x.rows.length, (e: { code?: string }) => e.code);
      await id.query("ROLLBACK");
      return r;
    };
    assert.deepEqual([await mudar(b.tenant), await mudar(a.tenant)], [1, 0]);
    assert.notEqual(await mudar(null), 1, "sem loja no contexto não se muda nada");
    const anel = await lerAnelDoTelefone(cofre);
    assert.equal((await passarTelefonesDoCaso({ sql: id, tenantId: a.tenant, anel })).passadas, 2);
    assert.equal((await passarTelefonesDoCaso({ sql: id, tenantId: b.tenant, anel, soContar: true })).porPassar, 2);
  });

  it("o comando: a lista das lojas sai de um processo e entra no outro, e nenhum valor aparece", async () => {
    const a = await loja(1);
    rodar("c1");
    const lojas = await correr(["--lojas"]);
    assert.equal(lojas.codigo, 0, lojas.erros);
    assert.ok(lerLojas(lojas.saida).includes(a.tenant));
    const telefones = await correr(["--chave", "kek_telefone_do_caso"], lista(a));
    assert.deepEqual([telefones.codigo, outcomes(telefones.saida)], [0, ["vistas_2", "passadas_2", "ilegiveis_0", "por_passar_0"]], telefones.erros);
    const contactos = await correr(["--chave", "kek_contact_dek"]);
    assert.match(outcomes(contactos.saida)[1] ?? "", /^passadas_[1-9]/, contactos.erros);
    for (const [entrada, falta] of [
      [linha("loja_a_passar", a.tenant), "lista_de_lojas_cortada"], [linha("loja_a_passar", a.tenant) + linha("lojas_a_passar_2"), "lista_de_lojas_cortada"],
      [linha("lojas_a_passar_0"), "sem_lojas"], ["", "lista_de_lojas_cortada"], [`${a.tenant}\n`, "lista_de_lojas_estranha"],
      [linha("loja_a_passar", "x") + linha("lojas_a_passar_1"), "lista_de_lojas_estranha"],
    ] as const) {
      const r = await correr(["--chave", "kek_dados_do_caso"], entrada);
      assert.equal(r.codigo, 1);
      assert.match(r.saida, new RegExp(`"error_code":"${falta}"`));
    }
    assert.equal((await correr(["--chave", "kek_documentos_da_loja"])).codigo, 1);
    const tudo = [lojas, telefones, contactos].map((r) => r.saida + r.erros).join("");
    for (const segredo of [a.telefone, a.novo, a.sms, ...CHAVES.map((c) => env[nomeDaVariavel(c)]?.split(":")[1] ?? "?")]) {
      assert.ok(!tudo.includes(segredo));
    }
  });
});

