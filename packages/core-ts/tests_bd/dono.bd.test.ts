/**
 * O canal do dono contra o PostgreSQL: a troca de telefone com prova de posse
 * (KAM-211, KAM-217 e KAM-223) e a conversa do dono pelo painel (KAM-223).
 *
 * **Pelo caminho real e sem superutilizador**: o contacto resolve-se pelo
 * `resolveContact` do KAM-008, a troca persiste na `owner_phone_changes` e o
 * papel move-se pela `platform.definir_dono(…, 'troca_de_telefone')`, tudo como
 * `kamba_identity` e pelo `trocaPeloPool` que o `server.ts` do `onboarding-web`
 * chama. O `Otp` é o real do KAM-086, com o desafio **na troca**, e o SMS falso.
 * A conversa corre como `kamba_app`, pelo `conversaPeloPool`. O administrador só
 * cria o tenant, o canal e lê o resultado.
 *
 * O que só a base diz: que o papel **não** se move com o código do número novo,
 * que a troca e o código sobrevivem a um processo novo, que duas réplicas dão
 * uma troca, que a recusa do número antigo desfaz a transacção inteira, que o
 * tenant é o do contexto, e que a conversa de outro tenant não se lê nem se
 * escreve.
 *
 * Os números são fictícios, com 999, e escritos com espaços.
 */

import assert from "node:assert/strict";
import { after, before, describe, it } from "node:test";

import type pg from "pg";

import { SQL_PAPEL } from "../src/chr/consultas.ts";
import {
  ConversaDoDono,
  ESPERA_DA_TROCA_MS,
  canalNoPainel,
  completarTroca,
  RecuperacaoDoDono,
  pedidoDaRecuperacao,
  recuperacoesNaBase,
  resumoDaMetade,
  contactoDoNumero,
  conversaPeloPool,
  definirDonoNaBase,
  numaLigacao,
  personaDe,
  trocaNaBase,
  trocaPeloPool,
  type DestinoDoAviso,
  type MomentoDoAviso,
  type PoolDeIdentidade,
} from "../src/dono/index.ts";
import type { Identidade } from "../src/identity/index.ts";
import {
  ContadoresEmMemoria,
  Otp,
  OtpPorSmsLocal,
  Nif,
  Telefone,
  anelDoTelefone,
  anelDosDados,
  casosNaBase,
  cifraDoCaso,
  otpNaBase,
  type PoolDaInscricao,
  type RepositorioDeOtp,
} from "../src/inscricao/index.ts";
import { FakeSmsProvider } from "../src/sms/index.ts";
import { comTenant } from "../src/tenant_guard/index.ts";
import { RevogacoesNaBase } from "../../../services/onboarding-web/src/painel/revogacoes_sql.ts";
import { novaSessao } from "../../../services/onboarding-web/src/painel/sessao.ts";
import { ChavesDeTeste, conversasDe, criarCanal, criarTenant, ligar, poolDe } from "./apoio.ts";

/** Números fictícios, com 999. */
const NUMERO_ANTIGO = "+244 999 000 501";
const NUMERO_NOVO = "+244 999 000 502";
const NUMERO_DE_B = "+244 999 000 503";
const NUMERO_ALHEIO = "+244 999 000 504";
/** Um quarto numero, para as replicas: o `Otp` limita os envios por destino. */
const NUMERO_DA_REPLICA = "+244 999 000 505";

const PEPPER = Buffer.alloc(32, 0x5a);
/**
 * O HMAC do número da loja (KAM-216): o do telefone do caso, que nestes ensaios
 * é o do dono do provisionamento. O KAM-093 obriga os dois a coincidir.
 */
const LOJA_ANTIGA = new Telefone(NUMERO_ANTIGO, [PEPPER]).hmac;
const LOJA_DE_B = new Telefone(NUMERO_DE_B, [PEPPER]).hmac;
const PEPPER_DO_DESTINO = Buffer.alloc(32, 0x71);
const CIFRA = cifraDoCaso(
  anelDoTelefone([`tel-1:${Buffer.alloc(32, 0x21).toString("base64")}`, null]),
  anelDosDados("kek_dados_do_caso", [`dad-1:${Buffer.alloc(32, 0x22).toString("base64")}`, null]),
);
const INICIO = new Date("2026-11-19T10:00:00.000Z");

let admin: pg.Client;
let identidadeBd: pg.Client;
let app: pg.Client;
let identidade: Identidade;
let pool: pg.Pool;
let poolDaApp: pg.Pool;

before(async () => {
  admin = await ligar("admin");
  identidadeBd = await ligar("identity");
  app = await ligar("app");
  identidade = await new ChavesDeTeste("k-chr").identidade();
  pool = poolDe("identity", 4);
  poolDaApp = poolDe("app", 4);
});

after(async () => {
  await Promise.all([admin?.end(), identidadeBd?.end(), app?.end(), pool?.end(), poolDaApp?.end()]);
});

/** O papel de cada contacto do tenant, lido pelo administrador. */
async function papeis(tenant: string): Promise<Map<string, { papel: string; mudou: boolean }>> {
  const { rows } = await admin.query<{ contact_id: string; papel: string; mudou: boolean }>(
    "SELECT contact_id::text, papel, papel_mudou_at IS NOT NULL AS mudou FROM platform.contacts WHERE tenant_id = $1",
    [tenant],
  );
  return new Map(rows.map((r) => [r.contact_id, { papel: r.papel, mudou: r.mudou }]));
}

/** A persona com que o CHR trata uma mensagem deste contacto (o `SQL_PAPEL`, como `kamba_app`). */
async function personaPeloChr(tenant: string, contacto: string): Promise<string> {
  return comTenant(app, tenant, async (bd) => {
    const r = (await bd.query(SQL_PAPEL, [tenant, contacto])) as { rows: { papel?: unknown }[] };
    return personaDe(r.rows[0]?.papel);
  });
}

async function donoDoTenant(tenant: string): Promise<string | null> {
  const { rows } = await admin.query<{ dono: string | null }>(
    "SELECT owner_contact_id::text AS dono FROM platform.tenants WHERE id = $1",
    [tenant],
  );
  return rows[0]?.dono ?? null;
}

/** As trocas de um tenant, pelo administrador: o estado e se há telefone em claro. */
async function trocasDe(tenant: string): Promise<{ estado: string; colunas: string }[]> {
  const { rows } = await admin.query<{ estado: string; colunas: string }>(
    "SELECT estado, row_to_json(t)::text AS colunas FROM platform.owner_phone_changes t WHERE tenant_id = $1 ORDER BY criado_at",
    [tenant],
  );
  return rows;
}

/** Um tenant com o dono do provisionamento, pela porta e como `kamba_identity`. */
async function tenantComDono(rotulo: string, numero: string): Promise<{ tenant: string; dono: string }> {
  const tenant = await criarTenant(admin, rotulo);
  const { contactId } = await contactoDoNumero(identidade, identidadeBd)({
    tenantId: tenant,
    telefone: new Telefone(numero, [PEPPER]),
  });
  await definirDonoNaBase(identidadeBd)({ tenantId: tenant, contactId, origem: "provisionamento" });
  return { tenant, dono: contactId };
}

/**
 * Uma réplica do processo: o `trocaPeloPool` com o seu `Otp` e os seus
 * contadores, sobre o mesmo *pool* e o mesmo SMS falso. Duas réplicas não
 * partilham memória nenhuma — só a base.
 */
function replica(sms: FakeSmsProvider, relogio: { agora: Date }, recuperacoes = false) {
  const avisos: { tenantId: string; destino: DestinoDoAviso; momento: MomentoDoAviso }[] = [];
  const contadores = new ContadoresEmMemoria();
  const troca = trocaPeloPool({
    pool,
    identidade,
    cifrar: CIFRA.telefone,
    recuperacoes,
    relogio: () => relogio.agora,
    otp: (repositorio: RepositorioDeOtp) =>
      new Otp({
        repositorio,
        contadores,
        provedor: new OtpPorSmsLocal({ sms, pepperDoDestino: PEPPER_DO_DESTINO }),
        chave: PEPPER,
        relogio: () => relogio.agora,
      }),
    avisar: async (aviso) => {
      avisos.push(aviso);
    },
  });
  return { troca, avisos };
}

function montar() {
  const relogio = { agora: INICIO };
  const sms = new FakeSmsProvider({ relogio: () => relogio.agora });
  const codigo = (): string => {
    const achado = /([0-9]{6})/.exec(sms.enviados.at(-1)?.corpo ?? "")?.[1];
    assert.ok(achado, "o SMS do codigo nao saiu");
    return achado;
  };
  const { troca, avisos } = replica(sms, relogio);
  return { troca, avisos, codigo, relogio, sms, outra: () => replica(sms, relogio).troca, daKamba: replica(sms, relogio, true).troca };
}

const novo = (): Telefone => new Telefone(NUMERO_NOVO, [PEPPER]);
const antigo = (): Telefone => new Telefone(NUMERO_ANTIGO, [PEPPER]);

describe("KAM-223 — a troca com prova de posse, contra a base", () => {
  it("o codigo do numero novo poe a troca pendente e NAO move o papel; passadas as 72 h, move", async () => {
    const { tenant, dono } = await tenantComDono("pendente", NUMERO_ANTIGO);
    const m = montar();
    await m.troca.pedir("troca:sessao-1", tenant, novo(), LOJA_ANTIGA);
    const errado = m.codigo() === "000000" ? "111111" : "000000";
    assert.equal((await m.troca.verificar("troca:sessao-1", tenant, novo(), errado)).estado, "recusada");

    const desfecho = await m.troca.verificar("troca:sessao-1", tenant, novo(), m.codigo());
    assert.deepEqual(desfecho, { estado: "pendente", prazo: new Date(INICIO.getTime() + ESPERA_DA_TROCA_MS) });
    const { contactId: contactoNovo } = await contactoDoNumero(identidade, identidadeBd)({ tenantId: tenant, telefone: novo() });
    // A troca de SIM simulada: o numero novo e `cliente` enquanto a espera corre.
    assert.equal((await papeis(tenant)).get(contactoNovo)?.papel, "cliente");
    assert.equal(await personaPeloChr(tenant, contactoNovo), "cliente");
    assert.equal(await personaPeloChr(tenant, dono), "dono");
    assert.deepEqual(m.avisos.map((a) => `${a.destino}:${a.momento}`), ["numero_antigo:pendente", "email:pendente"]);

    m.relogio.agora = new Date(INICIO.getTime() + ESPERA_DA_TROCA_MS - 1);
    assert.deepEqual(await m.troca.concluir(tenant, novo()), { estado: "recusada", veredicto: "cedo" });
    assert.equal(await donoDoTenant(tenant), dono);
    m.relogio.agora = new Date(INICIO.getTime() + ESPERA_DA_TROCA_MS);
    assert.deepEqual(await m.troca.concluir(tenant, novo()), { estado: "feita", contactId: contactoNovo, anterior: dono });
    const depois = await papeis(tenant);
    assert.deepEqual(depois.get(contactoNovo), { papel: "dono", mudou: true });
    assert.deepEqual(depois.get(dono), { papel: "cliente", mudou: true });
    assert.equal(await donoDoTenant(tenant), contactoNovo);
    // Sem telefone em claro na linha: nem o numero, nem os digitos dele.
    for (const { colunas } of await trocasDe(tenant)) {
      assert.ok(!colunas.includes("999 000") && !colunas.includes("999000"), colunas);
    }
  });

  it("com o codigo do numero antigo a troca e imediata", async () => {
    const { tenant, dono } = await tenantComDono("imediata", NUMERO_ANTIGO);
    const m = montar();
    await m.troca.pedir("troca:sessao-1", tenant, novo(), LOJA_ANTIGA);
    await m.troca.verificar("troca:sessao-1", tenant, novo(), m.codigo());
    assert.equal((await m.troca.pedir("troca:sessao-1", tenant, antigo(), LOJA_ANTIGA, "antigo")).enviado, true);
    const feita = await m.troca.verificar("troca:sessao-1", tenant, antigo(), m.codigo(), "antigo", novo());
    assert.equal(feita.estado, "feita");
    assert.notEqual(await donoDoTenant(tenant), dono);
    assert.deepEqual((await trocasDe(tenant)).map((t) => t.estado), ["feita"]);
  });

  it("o codigo certo de um numero que nao e o do dono desfaz a transaccao: papel e troca como estavam", async () => {
    const { tenant, dono } = await tenantComDono("alheio", NUMERO_ANTIGO);
    const m = montar();
    await m.troca.pedir("troca:sessao-1", tenant, novo(), LOJA_ANTIGA);
    await m.troca.verificar("troca:sessao-1", tenant, novo(), m.codigo());
    const alheio = new Telefone(NUMERO_ALHEIO, [PEPPER]);
    await m.troca.pedir("troca:sessao-1", tenant, alheio, LOJA_ANTIGA, "antigo");
    assert.deepEqual(await m.troca.verificar("troca:sessao-1", tenant, alheio, m.codigo(), "antigo", novo()), {
      estado: "recusada",
      veredicto: "antigo_diferente",
    });
    assert.equal(await donoDoTenant(tenant), dono);
    assert.equal((await papeis(tenant)).get(dono)?.papel, "dono");
    assert.deepEqual((await trocasDe(tenant)).map((t) => t.estado), ["pendente"]);
  });

  it("KAM-551: a troca so se faz para o numero que quem conclui escreve", async () => {
    const { tenant, dono } = await tenantComDono("numero-escrito", NUMERO_ANTIGO);
    const m = montar();
    await m.troca.pedir("troca:sessao-1", tenant, novo(), LOJA_ANTIGA);
    await m.troca.verificar("troca:sessao-1", tenant, novo(), m.codigo());
    await m.troca.pedir("troca:sessao-1", tenant, antigo(), LOJA_ANTIGA, "antigo");
    const recusada = { estado: "recusada", veredicto: "novo_diferente" };
    assert.deepEqual(await m.troca.verificar("troca:sessao-1", tenant, antigo(), m.codigo(), "antigo", new Telefone(NUMERO_ALHEIO, [PEPPER])), recusada);
    m.relogio.agora = new Date(INICIO.getTime() + ESPERA_DA_TROCA_MS);
    assert.deepEqual(await m.troca.concluir(tenant, new Telefone(NUMERO_ALHEIO, [PEPPER])), recusada);
    assert.equal(await donoDoTenant(tenant), dono);
  });

  it("um processo novo a meio continua: o codigo do numero novo e a troca pendente estao na base", async () => {
    const { tenant, dono } = await tenantComDono("reinicio", NUMERO_ANTIGO);
    const m = montar();
    await m.troca.pedir("troca:sessao-1", tenant, novo(), LOJA_ANTIGA);
    // O processo reinicia entre o pedido e o codigo: outra replica, outra memoria.
    const depoisDoReinicio = m.outra();
    assert.equal((await depoisDoReinicio.verificar("troca:sessao-1", tenant, novo(), m.codigo())).estado, "pendente");
    // E outra vez entre a espera e a conclusao.
    m.relogio.agora = new Date(INICIO.getTime() + ESPERA_DA_TROCA_MS);
    assert.equal((await m.outra().concluir(tenant, novo())).estado, "feita");
    assert.notEqual(await donoDoTenant(tenant), dono);
  });

  it("o mesmo pedido em duas replicas: uma troca, uma recusa, e um dono so", async () => {
    const { tenant } = await tenantComDono("replicas", NUMERO_ANTIGO);
    const m = montar();
    await m.troca.pedir("troca:sessao-1", tenant, novo(), LOJA_ANTIGA);
    await m.troca.verificar("troca:sessao-1", tenant, novo(), m.codigo());
    m.relogio.agora = new Date(INICIO.getTime() + ESPERA_DA_TROCA_MS);
    const desfechos = await Promise.all([m.troca.concluir(tenant, novo()), m.outra().concluir(tenant, novo())]);
    assert.deepEqual(desfechos.map((d) => d.estado).sort(), ["feita", "recusada"]);
    assert.equal([...(await papeis(tenant)).values()].filter((p) => p.papel === "dono").length, 1);
    // E duas sessoes a abrir ao mesmo tempo noutro tenant: uma troca viva.
    const outro = await tenantComDono("replicas-abrir", NUMERO_DE_B);
    const pedidos = await Promise.all([
      m.troca.pedir("troca:sessao-x", outro.tenant, new Telefone(NUMERO_DA_REPLICA, [PEPPER]), LOJA_ANTIGA),
      m.outra().pedir("troca:sessao-y", outro.tenant, new Telefone(NUMERO_ALHEIO, [PEPPER]), LOJA_ANTIGA),
    ]);
    assert.deepEqual(pedidos.map((p) => p.enviado).sort(), [false, true]);
    assert.equal((await trocasDe(outro.tenant)).filter((t) => t.estado === "pedida").length, 1);
  });

  it("KAM-521: a mesma sessao pede cinco codigos ao mesmo tempo, a dois servidores: sai um, e serve", async () => {
    const { tenant } = await tenantComDono("cinco-cliques", NUMERO_ANTIGO);
    const m = montar();
    const outra = m.outra();
    const r = await Promise.all(
      Array.from({ length: 5 }, (_, i) => (i % 2 === 0 ? m.troca : outra).pedir("troca:sessao-1", tenant, novo(), LOJA_ANTIGA)),
    );
    assert.deepEqual(r.map((x) => (x.enviado ? "saiu" : x.recusa)).sort(), [...Array(4).fill("intervalo"), "saiu"]);
    assert.equal(m.sms.enviados.length, 1);
    assert.equal((await outra.verificar("troca:sessao-1", tenant, novo(), m.codigo())).estado, "pendente");
  });

  it("a sessao de A, com o tenant de B, nao verifica, nao conclui nem cancela a troca de B", async () => {
    const a = await tenantComDono("cruzado-a", NUMERO_ANTIGO);
    const b = await tenantComDono("cruzado-b", NUMERO_DE_B);
    const m = montar();
    await m.troca.pedir("troca:sessao-de-b", b.tenant, novo(), LOJA_ANTIGA);
    const codigoDeB = m.codigo();
    assert.deepEqual(await m.troca.verificar("troca:sessao-de-b", a.tenant, novo(), codigoDeB), {
      estado: "recusada",
      veredicto: "sem_pedido",
    });
    await m.troca.verificar("troca:sessao-de-b", b.tenant, novo(), codigoDeB);
    m.relogio.agora = new Date(INICIO.getTime() + ESPERA_DA_TROCA_MS);
    assert.equal((await m.troca.concluir(a.tenant, novo())).estado, "recusada");
    assert.equal(await m.troca.cancelar(a.tenant), false);
    assert.deepEqual((await trocasDe(b.tenant)).map((t) => t.estado), ["pendente"]);
    assert.equal(await donoDoTenant(a.tenant), a.dono);
    assert.equal(await donoDoTenant(b.tenant), b.dono);
  });

  it("cancelar a troca pendente impede a conclusao depois do prazo", async () => {
    const { tenant, dono } = await tenantComDono("cancelada", NUMERO_ANTIGO);
    const m = montar();
    await m.troca.pedir("troca:sessao-1", tenant, novo(), LOJA_ANTIGA);
    await m.troca.verificar("troca:sessao-1", tenant, novo(), m.codigo());
    assert.equal(await m.outra().cancelar(tenant), true);
    m.relogio.agora = new Date(INICIO.getTime() + ESPERA_DA_TROCA_MS + 1);
    assert.equal((await m.troca.concluir(tenant, novo())).estado, "recusada");
    assert.equal(await donoDoTenant(tenant), dono);
  });

  it("o kamba_app le da troca o que decide a entrada, so na loja do contexto, e nao escreve nem le o desafio", async () => {
    const a = await tenantComDono("app-troca-a", NUMERO_ANTIGO);
    const b = await tenantComDono("app-troca-b", NUMERO_DE_B);
    const m = montar();
    await m.troca.pedir("troca:sessao-a", a.tenant, novo(), LOJA_ANTIGA);
    const ver = (tenant: string) => comTenant(app, tenant, (bd) => bd.query("SELECT estado FROM platform.owner_phone_changes"));
    assert.deepEqual(((await ver(a.tenant)) as pg.QueryResult).rows, [{ estado: "pedida" }]);
    assert.deepEqual(((await ver(b.tenant)) as pg.QueryResult).rows, []);
    for (const sql of [
      "SELECT desafio_hmac FROM platform.owner_phone_changes",
      "SELECT pedido FROM platform.owner_phone_changes",
      "SELECT antigo_hmac FROM platform.owner_phone_changes",
      "UPDATE platform.owner_phone_changes SET estado = 'feita'",
      "UPDATE platform.owner_phone_changes SET telefone_enc = NULL",
      "DELETE FROM platform.owner_phone_changes",
    ]) {
      await assert.rejects(comTenant(app, a.tenant, (bd) => bd.query(sql)), (erro: { code?: string }) => erro.code === "42501", sql);
    }
  });
});

describe("KAM-545 — depois da troca, a entrada e do numero novo", () => {
  const inscricao = () => casosNaBase({ pool: poolDaApp as unknown as PoolDaInscricao, cifra: CIFRA, anelDoPepper: [PEPPER, null] });
  const claro = (numero: string): string => numero.replaceAll(" ", "");
  let nif = 5_419_700_000;

  /** Uma loja com o caso do registo dela, os dois com o mesmo telefone. */
  async function lojaComCaso(rotulo: string, numero: string) {
    const { tenant } = await tenantComDono(rotulo, numero);
    const { caso } = await inscricao().criar(
      {
        tenantId: tenant,
        origem: "convite",
        nomeNegocio: "Loja de ensaio",
        categoriaDeclarada: "mercearia",
        nif: new Nif(`${nif++}KB`, [PEPPER]),
        telefone: new Telefone(numero, [PEPPER]),
        email: null,
        dispositivoHmac: null,
        redeHmac: null,
        flags: [],
      },
      `kam-545-${tenant}`,
    );
    return { tenant, caso: caso.id };
  }
  const donos = async (numero: string): Promise<string[]> =>
    (await inscricao().casosDoDono(new Telefone(numero, [PEPPER]).hmac)).map((c) => c.id);
  /** Os números cifrados que a loja ainda guarda nas trocas. */
  const cifrados = async (tenant: string): Promise<number> =>
    Number((await admin.query("SELECT count(telefone_enc) AS n FROM platform.owner_phone_changes WHERE tenant_id = $1", [tenant])).rows[0].n);

  async function trocar(m: ReturnType<typeof montar>, tenant: string, numero: string, sessao: string): Promise<void> {
    const telefone = new Telefone(numero, [PEPPER]);
    await m.troca.pedir(`troca:${sessao}`, tenant, telefone, LOJA_ANTIGA);
    assert.equal((await m.troca.verificar(`troca:${sessao}`, tenant, telefone, m.codigo())).estado, "pendente");
    m.relogio.agora = new Date(m.relogio.agora.getTime() + ESPERA_DA_TROCA_MS);
    assert.equal((await m.troca.concluir(tenant, telefone)).estado, "feita");
  }

  after(async () => {
    await admin.query("DELETE FROM platform.onboarding_otp o USING platform.onboarding_case c WHERE c.id = o.onboarding_id AND c.chave_idem LIKE 'kam-545-%'");
    await admin.query("DELETE FROM platform.onboarding_case WHERE chave_idem LIKE 'kam-545-%'");
  });

  it("enquanto espera nada muda; feita, o codigo vai para o novo, que e o unico a entrar, e a loja continua com o numero dela", async () => {
    const [antes, depois] = ["+244 999 000 511", "+244 999 000 512"];
    const a = await lojaComCaso("entrada-a", antes);
    const b = await lojaComCaso("entrada-b", "+244 999 000 513");
    const m = montar();
    const telefone = new Telefone(depois, [PEPPER]);
    await m.troca.pedir("troca:s1", a.tenant, telefone, LOJA_ANTIGA);
    assert.equal(await cifrados(a.tenant), 0, "sem a prova, o numero nao se guarda");
    await m.troca.verificar("troca:s1", a.tenant, telefone, m.codigo());
    assert.equal(await cifrados(a.tenant), 1);
    assert.deepEqual([await donos(antes), await donos(depois)], [[a.caso], []]);
    assert.equal((await inscricao().telefoneDe(a.caso))?.revelar(), claro(antes));
    assert.equal(await inscricao().trocouDesde(a.caso, new Date(0)), false);

    m.relogio.agora = new Date(INICIO.getTime() + ESPERA_DA_TROCA_MS);
    await m.troca.concluir(a.tenant, telefone);
    assert.deepEqual([await donos(antes), await donos(depois)], [[], [a.caso]]);
    assert.equal((await inscricao().telefoneDe(a.caso))?.revelar(), claro(depois));
    // O numero da loja e o do registo, e a troca do dono nao lhe toca.
    assert.equal((await inscricao().porId(a.caso))?.telefoneHmac, new Telefone(antes, [PEPPER]).hmac);
    // As sessoes: a de antes e a do mesmo instante caem, a de depois fica.
    const em = m.relogio.agora.getTime();
    assert.deepEqual(
      await Promise.all([em - 1, em, em + 1].map((t) => inscricao().trocouDesde(a.caso, new Date(t)))),
      [true, true, false],
    );
    // E a outra loja nao deu por nada.
    assert.deepEqual(await donos("+244 999 000 513"), [b.caso]);
    assert.equal(await inscricao().trocouDesde(b.caso, new Date(0)), false);
    // KAM-556: o corte das sessoes do painel fecha tambem a do registo, so na loja dele, e ao segundo inteiro.
    const corte = Math.floor(em / 1000) + 60;
    await admin.query("INSERT INTO platform.painel_revogacao (tenant_id, ate, expira_at) VALUES ($1, $2, now() + interval '1 day')", [a.tenant, corte]);
    assert.deepEqual(
      await Promise.all([corte * 1000 - 1, corte * 1000 + 999, corte * 1000 + 1000].map((t) => inscricao().trocouDesde(a.caso, new Date(t)))),
      [true, true, false],
    );
    assert.equal(await inscricao().trocouDesde(b.caso, new Date(0)), false);
  });

  it("uma segunda troca deixa de fora os dois primeiros numeros, e so o ultimo fica cifrado", async () => {
    const numeros = ["+244 999 000 521", "+244 999 000 522", "+244 999 000 523"] as const;
    const { tenant, caso } = await lojaComCaso("entrada-duas", numeros[0]);
    const m = montar();
    await trocar(m, tenant, numeros[1], "s1");
    await trocar(m, tenant, numeros[2], "s2");
    assert.deepEqual(await Promise.all(numeros.map(donos)), [[], [], [caso]]);
    assert.equal((await inscricao().telefoneDe(caso))?.revelar(), claro(numeros[2]));
    assert.equal(await cifrados(tenant), 1);
    // Quem volta ao numero do registo entra por ele outra vez.
    await trocar(m, tenant, numeros[0], "s3");
    assert.deepEqual(await Promise.all(numeros.map(donos)), [[caso], [], []]);
  });

  it("cancelada, a troca larga o numero cifrado e quem entra e o de sempre", async () => {
    const { tenant, caso } = await lojaComCaso("entrada-cancelada", "+244 999 000 531");
    const m = montar();
    const telefone = new Telefone("+244 999 000 532", [PEPPER]);
    await m.troca.pedir("troca:s1", tenant, telefone, LOJA_ANTIGA);
    await m.troca.verificar("troca:s1", tenant, telefone, m.codigo());
    await m.troca.cancelar(tenant);
    assert.equal(await cifrados(tenant), 0);
    assert.deepEqual(await donos("+244 999 000 531"), [caso]);
    assert.deepEqual(await donos("+244 999 000 532"), []);
  });

  it("uma troca de antes desta revisao: o codigo nao vai a ninguem ate o dono escrever o numero, e so o dele a completa", async () => {
    const [antes, depois] = ["+244 999 000 541", "+244 999 000 542"];
    const { tenant, caso } = await lojaComCaso("entrada-velha", antes);
    const m = montar();
    await trocar(m, tenant, depois, "s1");
    await admin.query("UPDATE platform.owner_phone_changes SET telefone_enc = NULL WHERE tenant_id = $1", [tenant]);
    assert.equal(await inscricao().telefoneDe(caso), null, "o do registo ja nao e do dono");
    assert.deepEqual([await donos(antes), await donos(depois)], [[], [caso]]);

    // O antigo ainda entrou depois da troca, com o codigo anterior: nenhuma sessao vale, nem uma de amanha.
    const depoisDaTroca = new Date(m.relogio.agora.getTime() + 3_600_000);
    const revogacoes = new RevogacoesNaBase(poolDaApp as unknown as PoolDaInscricao);
    const revogada = (em: Date) => revogacoes.revogada(novaSessao(tenant, caso, em));
    assert.deepEqual([await inscricao().trocouDesde(caso, depoisDaTroca), await revogada(depoisDaTroca)], [true, true]);

    const completada = new Date(depoisDaTroca.getTime() + 1_000);
    const completar = completarTroca(pool, CIFRA.telefone, () => completada);
    await completar(tenant, new Telefone(antes, [PEPPER]));
    assert.equal(await inscricao().telefoneDe(caso), null, "o numero antigo nao se guarda como se fosse o novo");
    await completar(tenant, new Telefone(depois, [PEPPER]));
    assert.equal((await inscricao().telefoneDe(caso))?.revelar(), claro(depois));
    // Completa, a do antigo continua caida e a que o dono abrir a seguir vale. Outra vez nao muda a hora.
    await completarTroca(pool, CIFRA.telefone)(tenant, new Telefone(depois, [PEPPER]));
    const aSeguir = new Date(completada.getTime() + 1_000);
    assert.deepEqual([await inscricao().trocouDesde(caso, depoisDaTroca), await revogada(depoisDaTroca)], [true, true]);
    assert.deepEqual([await inscricao().trocouDesde(caso, aSeguir), await revogada(aSeguir)], [false, false]);
  });

  it("a sessao do painel cai com a troca, tambem a que a pediu, e a de outra loja fica", async () => {
    const { tenant, caso } = await lojaComCaso("entrada-sessao", "+244 999 000 561");
    const b = await lojaComCaso("entrada-sessao-b", "+244 999 000 562");
    const m = montar();
    const quemPede = novaSessao(tenant, caso, INICIO);
    const revogacoes = new RevogacoesNaBase(poolDaApp as unknown as PoolDaInscricao);
    await trocar(m, tenant, "+244 999 000 563", quemPede.sid);
    assert.equal(await revogacoes.revogada(quemPede), true);
    assert.equal(await revogacoes.revogada(novaSessao(tenant, caso, new Date(m.relogio.agora.getTime() + 1_000))), false);
    assert.equal(await revogacoes.revogada(novaSessao(b.tenant, b.caso, INICIO)), false);
  });

  it("quem entra e a troca esperam um pelo outro, e a hora da troca le-se depois da espera", async () => {
    const { tenant, caso } = await lojaComCaso("entrada-corrida", "+244 999 000 571");
    const m = montar();
    const telefone = new Telefone("+244 999 000 572", [PEPPER]);
    await m.troca.pedir("troca:s1", tenant, telefone, LOJA_ANTIGA);
    await m.troca.verificar("troca:s1", tenant, telefone, m.codigo());
    m.relogio.agora = new Date(INICIO.getTime() + ESPERA_DA_TROCA_MS);
    const chave = "hashtextextended('platform.owner_phone_changes:' || $1::text, 0)";
    const comATranca = async <T>(funcao: string, trabalho: () => Promise<T>, entretanto: () => void = () => undefined): Promise<T> => {
      await admin.query("BEGIN");
      try {
        await admin.query(`SELECT ${funcao}(${chave})`, [tenant]);
        let acabou = false;
        const r = trabalho().finally(() => (acabou = true));
        r.catch(() => undefined);
        const fim = Date.now() + 5_000;
        const aEspera = async () =>
          Number((await admin.query("SELECT count(*) AS n FROM pg_locks WHERE locktype = 'advisory' AND NOT granted")).rows[0].n);
        while ((await aEspera()) === 0) {
          assert.ok(!acabou && Date.now() < fim, "nao esperou pela tranca");
          await new Promise((resolver) => setTimeout(resolver, 10));
        }
        entretanto();
        await admin.query("COMMIT");
        return await r;
      } catch (erro) {
        await admin.query("ROLLBACK");
        throw erro;
      }
    };
    // Quem confere uma entrada espera pela troca a meio.
    await comATranca("pg_advisory_xact_lock", () => inscricao().trocouDesde(caso, INICIO));
    await comATranca("pg_advisory_xact_lock", () => otpNaBase(poolDaApp as unknown as PoolDaInscricao).actual(caso));
    // E a troca espera por quem confere: a hora dela e a de depois.
    const depois = new Date(m.relogio.agora.getTime() + 5_000);
    await comATranca("pg_advisory_xact_lock_shared", () => m.troca.concluir(tenant, telefone), () => (m.relogio.agora = depois));
    assert.equal(await inscricao().trocouDesde(caso, depois), true, "uma sessao aberta durante a espera cai");
  });

  it("um codigo mandado ao numero antigo deixa de servir quando a troca se conclui, e o que se manda depois serve", async () => {
    const { tenant, caso } = await lojaComCaso("entrada-codigo", "+244 999 000 551");
    const m = montar();
    const otp = new Otp({
      repositorio: otpNaBase(poolDaApp as unknown as PoolDaInscricao),
      contadores: new ContadoresEmMemoria(),
      provedor: new OtpPorSmsLocal({ sms: m.sms, pepperDoDestino: PEPPER_DO_DESTINO }),
      chave: PEPPER,
      relogio: () => m.relogio.agora,
    });
    const telefone = new Telefone("+244 999 000 552", [PEPPER]);
    await m.troca.pedir("troca:s1", tenant, telefone, LOJA_ANTIGA);
    await m.troca.verificar("troca:s1", tenant, telefone, m.codigo());
    m.relogio.agora = new Date(INICIO.getTime() + ESPERA_DA_TROCA_MS - 60_000);
    await otp.enviar(caso, new Telefone("+244 999 000 551", [PEPPER]));
    const doAntigo = m.codigo();
    m.relogio.agora = new Date(INICIO.getTime() + ESPERA_DA_TROCA_MS);
    await m.troca.concluir(tenant, telefone);
    assert.equal(await otp.verificar(caso, doAntigo), "sem_desafio");
    m.relogio.agora = new Date(m.relogio.agora.getTime() + 60_000);
    // Quem leu o numero antigo antes da troca e so manda depois dela: o codigo foi ao antigo, e nao serve.
    await otp.enviar(caso, new Telefone("+244 999 000 551", [PEPPER]));
    assert.equal(await otp.verificar(caso, m.codigo()), "sem_desafio");
    m.relogio.agora = new Date(m.relogio.agora.getTime() + 120_000);
    await otp.enviar(caso, telefone);
    // Um guardado pelo codigo anterior nao diz a que numero foi: tambem nao serve.
    const destinos = (await admin.query("UPDATE platform.onboarding_otp o SET destinos = NULL FROM platform.onboarding_otp a WHERE a.onboarding_id = o.onboarding_id AND o.onboarding_id = $1 RETURNING a.destinos", [caso])).rows[0].destinos;
    assert.equal(await otp.verificar(caso, m.codigo()), "sem_desafio");
    await admin.query("UPDATE platform.onboarding_otp SET destinos = $2 WHERE onboarding_id = $1", [caso, destinos]);
    assert.equal(await otp.verificar(caso, m.codigo()), "acertou");
  });
});

describe("KAM-211/217 — a porta do dono, contra a base", () => {
  it("a porta com o contacto de A no contexto de B recusa: o tenant e o do contexto", async () => {
    const a = await tenantComDono("contexto-a", NUMERO_ANTIGO);
    const b = await tenantComDono("contexto-b", NUMERO_DE_B);
    await assert.rejects(
      trocaNaBase(identidadeBd)({ tenantId: b.tenant, contactId: a.dono, ownerChannelWa: true }),
      (erro: { code?: string }) => erro.code === "23503",
    );
    assert.equal(await donoDoTenant(b.tenant), b.dono);
  });

  it("com o papel da aplicação, a porta não executa", async () => {
    const { tenant, dono } = await tenantComDono("app", NUMERO_ANTIGO);
    await assert.rejects(
      trocaNaBase(app)({ tenantId: tenant, contactId: dono, ownerChannelWa: true }),
      (erro: { code?: string }) => erro.code === "42501",
    );
  });

  it("o provisionamento pela porta e idempotente e nao troca o dono", async () => {
    const { tenant, dono } = await tenantComDono("provisionamento", NUMERO_ANTIGO);
    for (let vez = 0; vez < 3; vez += 1) {
      await definirDonoNaBase(identidadeBd)({ tenantId: tenant, contactId: dono, origem: "provisionamento" });
    }
    const { contactId: outro } = await contactoDoNumero(identidade, identidadeBd)({ tenantId: tenant, telefone: novo() });
    await assert.rejects(
      definirDonoNaBase(identidadeBd)({ tenantId: tenant, contactId: outro, origem: "provisionamento" }),
      (erro: { code?: string }) => erro.code === "23505",
    );
    assert.equal([...(await papeis(tenant)).values()].filter((p) => p.papel === "dono").length, 1);
  });

  it("cinco pares de trocas concorrentes em dois tenants acabam cada uma no seu tenant", async () => {
    // Revisto no KAM-223: a troca faz-se pelo código do número antigo (regra
    // C), e são essas conclusões — as que movem o papel na base — que correm
    // todas ao mesmo tempo. Um número por dono e por pedido: o `Otp` limita os
    // envios por destino.
    const pares: { a: { tenant: string; dono: string }; b: { tenant: string; dono: string } }[] = [];
    const numeros = new Map<string, string>();
    for (let i = 0; i < 5; i += 1) {
      const deA = `+244 999 002 1${i}0`;
      const deB = `+244 999 002 2${i}0`;
      const par = { a: await tenantComDono(`pool-a-${i}`, deA), b: await tenantComDono(`pool-b-${i}`, deB) };
      numeros.set(par.a.tenant, deA);
      numeros.set(par.b.tenant, deB);
      pares.push(par);
    }
    const m = montar();
    const conclusoes: { pedido: string; tenant: string; novo: Telefone; antigo: Telefone; codigo: string }[] = [];
    for (const [i, par] of pares.entries()) {
      for (const [lado, tenant] of [["a", par.a.tenant], ["b", par.b.tenant]] as const) {
        const pedido = `troca:sessao-${lado}-${i}`;
        const novo = new Telefone(`+244 999 001 6${lado === "a" ? "0" : "5"}${i}`, [PEPPER]);
        const antigo = new Telefone(numeros.get(tenant) ?? "", [PEPPER]);
        assert.equal((await m.troca.pedir(pedido, tenant, novo, LOJA_ANTIGA)).enviado, true);
        assert.equal((await m.troca.verificar(pedido, tenant, novo, m.codigo())).estado, "pendente");
        assert.equal((await m.troca.pedir(pedido, tenant, antigo, LOJA_ANTIGA, "antigo")).enviado, true);
        conclusoes.push({ pedido, tenant, novo, antigo, codigo: m.codigo() });
      }
    }
    const desfechos = await Promise.all(
      conclusoes.map((c) => m.troca.verificar(c.pedido, c.tenant, c.antigo, c.codigo, "antigo", c.novo)),
    );
    assert.deepEqual(
      desfechos.map((d) => d.estado),
      conclusoes.map(() => "feita"),
    );
    for (const par of pares) {
      for (const { tenant, dono } of [par.a, par.b]) {
        const lidos = await papeis(tenant);
        const novo = await donoDoTenant(tenant);
        assert.notEqual(novo, dono, "o dono do tenant nao mudou");
        assert.equal(lidos.get(novo ?? "")?.papel, "dono");
        assert.equal(lidos.get(dono)?.papel, "cliente");
        assert.equal([...lidos.values()].filter((p) => p.papel === "dono").length, 1);
      }
    }
  });

  it("uma operacao que falha destroi a ligacao do pool, e uma que acerta devolve-a", async () => {
    const a = await tenantComDono("pool-falha-a", NUMERO_ANTIGO);
    const b = await tenantComDono("pool-falha-b", NUMERO_DE_B);
    const libertacoes: unknown[] = [];
    const espiao: PoolDeIdentidade = {
      async connect() {
        const ligacao = await pool.connect();
        const original = ligacao.release.bind(ligacao);
        ligacao.release = (destruir?: boolean | Error) => {
          libertacoes.push(destruir);
          original(destruir);
        };
        return ligacao;
      },
    };
    await assert.rejects(
      numaLigacao(espiao, (ligacao) => trocaNaBase(ligacao)({ tenantId: b.tenant, contactId: a.dono, ownerChannelWa: true })),
      (erro: { code?: string }) => erro.code === "23503",
    );
    assert.deepEqual(await numaLigacao(espiao, async () => "ok"), "ok");
    assert.deepEqual(libertacoes, [true, false]);
  });
});

describe("KAM-223 — a conversa do dono pelo painel, contra a base", () => {
  /** Um tenant com dono e canal, e a conversa como o processo a monta. */
  async function comCanal(rotulo: string, numero: string) {
    const t = await tenantComDono(rotulo, numero);
    const canal = await criarCanal(admin, t.tenant);
    return { ...t, canal: canal.id };
  }

  function conversa(invocacoes: Record<string, unknown>[] = []) {
    return new ConversaDoDono({
      ...conversaPeloPool(poolDaApp),
      invocar: async (invocacao) => {
        invocacoes.push(invocacao as unknown as Record<string, unknown>);
        return { estado: 200, desfecho: "executado" };
      },
    });
  }

  it("a conversa e a do dono no canal, abre-se sem janela, e a mensagem grava-se com o identificador na invocacao", async () => {
    const t = await comCanal("conversa", NUMERO_ANTIGO);
    const invocacoes: Record<string, unknown>[] = [];
    const c = conversa(invocacoes);
    const r = await c.enviar(t.tenant, "quanto vendi hoje?");
    assert.equal(r.enviado, true);
    const [linha] = await conversasDe(admin, t.tenant);
    assert.equal(linha?.contact_id, t.dono);
    assert.equal(linha?.channel_id, t.canal);
    assert.equal(linha?.last_inbound_at, null);
    assert.equal(linha?.window_expires_at, null);
    assert.equal(invocacoes[0]?.["thread_id"], `${t.tenant}:${t.dono}`);
    assert.equal(invocacoes[0]?.["conversation_id"], linha?.id);
    const { rows } = await admin.query("SELECT canal, texto FROM platform.agent_messages WHERE message_id = $1", [
      invocacoes[0]?.["message_id"],
    ]);
    assert.deepEqual(rows, [{ canal: "painel", texto: "quanto vendi hoje?" }]);
    // Uma segunda mensagem e a mesma conversa.
    await c.enviar(t.tenant, "e ontem?");
    assert.equal((await conversasDe(admin, t.tenant)).length, 1);
  });

  it("a leitura mostra as mensagens do dono e so as respostas entregues; o cursor de B da nao_encontrado", async () => {
    const a = await comCanal("leitura-a", NUMERO_ANTIGO);
    const b = await comCanal("leitura-b", NUMERO_DE_B);
    const c = conversa();
    const deA = await c.enviar(a.tenant, "ola de A");
    const deB = await c.enviar(b.tenant, "ola de B");
    assert.ok(deA.enviado && deB.enviado);
    const [conversaDeA] = await conversasDe(admin, a.tenant);
    // Duas respostas do AGR na conversa de A: uma entregue pelo consumidor `painel`, outra nao.
    for (const [chave, entregue] of [["painel.x:0", true], ["painel.x:1", false]] as const) {
      await admin.query(
        // O `entregue_at` e o `now()` da base, como o do consumidor: um relogio
        // do processo de ensaio desfasado do da base mudava a ordem.
        "INSERT INTO platform.agent_replies (tenant_id, chave, contact_id, conversation_id, canal, texto, entregue_at) " +
          "VALUES ($1, $2, $3, $4, 'painel', $5, CASE WHEN $6 THEN now() END)",
        [a.tenant, chave, a.dono, conversaDeA?.id, `resposta ${chave}`, entregue],
      );
    }
    const lidas = await c.ler(a.tenant, null);
    assert.ok(Array.isArray(lidas));
    assert.deepEqual(
      (lidas as { autor: string; texto: string }[]).map((e) => `${e.autor}:${e.texto}`),
      ["dono:ola de A", "assistente:resposta painel.x:0"],
    );
    assert.equal(await c.ler(a.tenant, deB.enviado ? deB.messageId : ""), "nao_encontrado");
    // Com a margem do cursor, a leitura depois da mensagem de A repete-a e traz a
    // resposta entregue; o painel deduplica pelo `id`.
    assert.deepEqual(await c.ler(a.tenant, deA.enviado ? deA.messageId : ""), lidas);
  });

  it("KAM-526: quem abre le as ultimas entradas, pela ordem, e nao as primeiras", async () => {
    const t = await comCanal("ultimas", NUMERO_ANTIGO);
    const c = conversa();
    await c.enviar(t.tenant, "abre");
    const [linha] = await conversasDe(admin, t.tenant);
    await admin.query(
      "INSERT INTO platform.agent_messages (tenant_id, contact_id, conversation_id, canal, texto, criado_at) " +
        "SELECT $1, $2, $3, 'painel', 'm' || n, now() - make_interval(hours => 100 - n) FROM generate_series(1, 60) n",
      [t.tenant, t.dono, linha?.id],
    );
    const lidas = (await c.ler(t.tenant, null)) as readonly { texto: string }[];
    assert.equal(lidas.length, 50);
    assert.equal(lidas[0]?.texto, "m12");
    assert.equal(lidas.at(-1)?.texto, "abre");
  });

  it("KAM-526: so se carrega um botao que uma resposta entregue no painel mostrou nesta conversa", async () => {
    const a = await comCanal("botao-a", NUMERO_ANTIGO);
    const b = await comCanal("botao-b", NUMERO_DE_B);
    const invocacoes: Record<string, unknown>[] = [];
    const c = conversa(invocacoes);
    await c.enviar(a.tenant, "ola de A");
    await c.enviar(b.tenant, "ola de B");
    invocacoes.length = 0;
    const [conversaDeA] = await conversasDe(admin, a.tenant);
    const resposta = async (canal: string, entregue: boolean): Promise<string> => {
      const { rows } = await admin.query(
        "INSERT INTO platform.agent_replies (tenant_id, chave, contact_id, conversation_id, canal, texto, botoes, entregue_at) " +
          "VALUES ($1, $2, $3, $4, $5, 'Publicar?', $6, CASE WHEN $7 THEN now() END) RETURNING reply_id::text AS id",
        [a.tenant, `b.${canal}.${entregue}:0`, a.dono, conversaDeA?.id, canal, JSON.stringify([{ id: "outro", titulo: "Mudar" }, { id: "confirm:x", titulo: "Publicar" }]), entregue],
      );
      return rows[0].id;
    };
    const boa = await resposta("painel", true);
    const recusado = { carregado: false, motivo: "nao_encontrado" };
    assert.deepEqual(await c.carregar(b.tenant, boa, "confirm:x"), recusado, "a sessao de B com a resposta de A");
    assert.deepEqual(await c.carregar(a.tenant, boa, "confirm:y"), recusado, "um botao que a resposta nao tem");
    assert.deepEqual(await c.carregar(a.tenant, boa, "Publicar"), recusado, "o titulo nao e o botao");
    assert.deepEqual(await c.carregar(a.tenant, await resposta("whatsapp", true), "confirm:x"), recusado);
    assert.deepEqual(await c.carregar(a.tenant, await resposta("painel", false), "confirm:x"), recusado);
    // Uma resposta de outra conversa da mesma loja, a de um cliente.
    const { rows: [cliente] } = await admin.query(
      "INSERT INTO platform.contacts (tenant_id, papel) VALUES ($1, 'cliente') RETURNING contact_id::text AS id", [a.tenant]);
    const { rows: [doCliente] } = await admin.query(
      "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id) SELECT tenant_id, $2, channel_id " +
        "FROM platform.conversations WHERE id = $1 RETURNING id::text AS id", [conversaDeA?.id, cliente.id]);
    const { rows: [alheia] } = await admin.query(
      "INSERT INTO platform.agent_replies (tenant_id, chave, contact_id, conversation_id, canal, texto, botoes, entregue_at) " +
        "VALUES ($1, 'b.cliente:0', $2, $3, 'painel', 'Publicar?', $4, now()) RETURNING reply_id::text AS id",
      [a.tenant, cliente.id, doCliente.id, JSON.stringify([{ id: "confirm:x", titulo: "Publicar" }])]);
    assert.deepEqual(await c.carregar(a.tenant, alheia.id, "confirm:x"), recusado, "a de outra conversa da loja");
    assert.deepEqual(invocacoes, []);
    assert.deepEqual(await c.carregar(a.tenant, boa, "confirm:x"), { carregado: true, desfecho: "executado" });
    assert.equal(invocacoes[0]?.["botao"], "confirm:x");
    // KAM-432: as linhas de uma lista sao botoes no painel, e carregam-se. Sem isto, a pergunta
    // «porque recusa este pedido?» chegava la sem nenhuma razao para escolher.
    const { rows: [comLista] } = await admin.query(
      "INSERT INTO platform.agent_replies (tenant_id, chave, contact_id, conversation_id, canal, texto, lista, lista_titulo, entregue_at) " +
        "VALUES ($1, 'b.lista:0', $2, $3, 'painel', 'Porque?', $4, 'Ver opções', now()) RETURNING reply_id::text AS id",
      [a.tenant, a.dono, conversaDeA?.id, JSON.stringify([{ id: "aprov:outro:x", titulo: "Outra razão" }])]);
    const entradas = await c.ler(a.tenant, null);
    assert.ok(Array.isArray(entradas));
    const lida = entradas.find((e) => e.id === comLista.id);
    assert.deepEqual(lida?.botoes, [{ id: "aprov:outro:x", titulo: "Outra razão" }]);
    assert.deepEqual(await c.carregar(a.tenant, comLista.id, "aprov:outro:x"), { carregado: true, desfecho: "executado" });
    assert.deepEqual(await c.carregar(a.tenant, comLista.id, "aprov:sim:x"), recusado);
  });

  it("sem dono, ou sem canal, nao ha conversa nem mensagem", async () => {
    const semDono = await criarTenant(admin, "sem-dono");
    await criarCanal(admin, semDono);
    assert.deepEqual(await conversa().enviar(semDono, "ola"), { enviado: false, motivo: "sem_dono" });
    const { tenant: semCanal } = await tenantComDono("sem-canal", NUMERO_ANTIGO);
    assert.deepEqual(await conversa().enviar(semCanal, "ola"), { enviado: false, motivo: "sem_canal" });
    const { rows } = await admin.query("SELECT count(*)::int AS n FROM platform.agent_messages WHERE tenant_id = ANY($1)", [
      [semDono, semCanal],
    ]);
    assert.equal(rows[0].n, 0);
  });

  it("uma mensagem na conversa de B com o tenant de A no contexto recusa", async () => {
    const a = await comCanal("fk-a", NUMERO_ANTIGO);
    const b = await comCanal("fk-b", NUMERO_DE_B);
    await conversa().enviar(b.tenant, "abre a conversa de B");
    const [conversaDeB] = await conversasDe(admin, b.tenant);
    await assert.rejects(
      conversaPeloPool(poolDaApp).gravar({
        tenantId: a.tenant,
        contactId: b.dono,
        conversationId: conversaDeB?.id ?? "",
        texto: "x",
      }),
      (erro: { code?: string }) => erro.code === "23503",
    );
  });

  it("o kamba_identity nao le a fonte persistida", async () => {
    const t = await comCanal("identidade-mensagens", NUMERO_ANTIGO);
    await assert.rejects(
      comTenant(identidadeBd, t.tenant, (bd) => bd.query("SELECT 1 FROM platform.agent_messages")),
      (erro: { code?: string }) => erro.code === "42501",
    );
  });
});

/**
 * O canal do dono guardado (KAM-216, decisão do fundador de 2026-11-19): a troca
 * escreve o `tenants.owner_channel_wa` pela `definir_dono`, na transacção que
 * move o papel. Os dois cenários do critério 3 — telefone igual e diferente do
 * número da loja — e o número ausente, pelo caminho real. A leitura do painel é a
 * do COM, como `kamba_app`, e mede-se em `db/tests/test_canal_do_painel.py`.
 */
describe("KAM-216 — o canal do dono guardado, contra a base", () => {
  async function guardado(tenant: string): Promise<boolean | null> {
    const { rows } = await admin.query<{ v: boolean | null }>(
      "SELECT owner_channel_wa AS v FROM platform.tenants WHERE id = $1",
      [tenant],
    );
    return rows[0]?.v ?? null;
  }

  /**
   * Revisto no KAM-223: a troca faz-se já com o código do número novo **e** o
   * do número do dono actual (a regra C); o canal vai com o papel, no `concluir`.
   */
  async function trocar(tenant: string, numero: string, actual: string, loja: string | null): Promise<void> {
    const m = montar();
    const pedido = `troca:canal-${numero.replace(/\D/g, "")}`;
    const novo = new Telefone(numero, [PEPPER]);
    const antigo = new Telefone(actual, [PEPPER]);
    await m.troca.pedir(pedido, tenant, novo, loja);
    assert.equal((await m.troca.verificar(pedido, tenant, novo, m.codigo())).estado, "pendente");
    assert.equal((await m.troca.pedir(pedido, tenant, antigo, loja, "antigo")).enviado, true);
    assert.equal((await m.troca.verificar(pedido, tenant, antigo, m.codigo(), "antigo", novo)).estado, "feita");
  }

  it("número ausente: o provisionamento deixa a coluna nula, e o painel mostra o painel", async () => {
    const { tenant } = await tenantComDono("canal-nulo", NUMERO_ANTIGO);
    assert.equal(await guardado(tenant), null);
    assert.equal(canalNoPainel(await guardado(tenant), "ativo").canal, "painel");
  });

  it("telefone diferente do número da loja: a troca guarda o WhatsApp, e o painel lê-o", async () => {
    const { tenant } = await tenantComDono("canal-diferente", NUMERO_ANTIGO);
    await trocar(tenant, NUMERO_NOVO, NUMERO_ANTIGO, LOJA_ANTIGA);
    assert.equal(await guardado(tenant), true);
    assert.equal(canalNoPainel(await guardado(tenant), "ativo").canal, "whatsapp");
  });

  it("telefone igual ao número da loja: o dono que volta ao número do registo tem o painel", async () => {
    const { tenant } = await tenantComDono("canal-igual", NUMERO_ANTIGO);
    await trocar(tenant, NUMERO_NOVO, NUMERO_ANTIGO, LOJA_ANTIGA);
    await trocar(tenant, NUMERO_ANTIGO, NUMERO_NOVO, LOJA_ANTIGA);
    assert.equal(await guardado(tenant), false);
    assert.equal(canalNoPainel(await guardado(tenant), "ativo").canal, "painel");
  });

  it("uma reentrega do provisionamento depois da troca não apaga o canal", async () => {
    const { tenant } = await tenantComDono("canal-reentrega", NUMERO_ANTIGO);
    await trocar(tenant, NUMERO_NOVO, NUMERO_ANTIGO, LOJA_ANTIGA);
    const novo = await donoDoTenant(tenant);
    assert.ok(novo);
    // A reentrega com o dono de agora é idempotente; com o antigo, recusa.
    await definirDonoNaBase(identidadeBd)({ tenantId: tenant, contactId: novo, origem: "provisionamento" });
    assert.equal(await guardado(tenant), true);
  });

  it("isolamento: a troca de B não escreve o canal de A", async () => {
    const a = await tenantComDono("canal-iso-a", NUMERO_ANTIGO);
    const b = await tenantComDono("canal-iso-b", NUMERO_DE_B);
    await trocar(b.tenant, NUMERO_NOVO, NUMERO_DE_B, LOJA_DE_B);
    assert.equal(await guardado(a.tenant), null);
    assert.equal(await guardado(b.tenant), true);
  });

  it("ninguém escreve a coluna por fora da porta: o kamba_identity e o kamba_app recebem 42501", async () => {
    const { tenant } = await tenantComDono("canal-escrita", NUMERO_ANTIGO);
    for (const cliente of [identidadeBd, app]) {
      await assert.rejects(
        comTenant(cliente, tenant, (bd) =>
          bd.query("UPDATE platform.tenants SET owner_channel_wa = true WHERE id = $1::uuid", [tenant]),
        ),
        (erro: { code?: string }) => erro.code === "42501",
      );
    }
    assert.equal(await guardado(tenant), null);
  });
});

describe("KAM-556 — o dono que perdeu o telemovel, contra a base", () => {
  const METADES = { a: ["ABCD-EFGH-JKLM", "NPQR-STUV-WXYZ"], b: ["2345-6789-ABCD", "EFGH-JKMN-PQRS"] } as const;

  /** Um pedido que duas pessoas ja confirmaram, escrito pelo administrador: a consola mede-se em `db/tests_pagamentos`. */
  async function confirmado(tenant: string, [uma, outra]: readonly [string, string], ate: Date): Promise<string> {
    const { rows } = await admin.query<{ id: string }>(
      `INSERT INTO platform.owner_recovery (tenant_id, estado, aberta_por, motivo, expira_em, primeira_por, primeira_prova, primeira_nota,
         primeira_sha256, primeira_em, segunda_por, segunda_prova, segunda_nota, segunda_sha256, segunda_em)
       VALUES ($1, 'confirmada', 'ana', 'perdeu o telemovel', $4, 'ana', 'presencial', 'com o bilhete', $2, now(), 'rui',
         'videochamada', 'com o bilhete', $3, now()) RETURNING recovery_id::text AS id`,
      [tenant, resumoDaMetade(uma), resumoDaMetade(outra), ate]);
    return rows[0]!.id;
  }
  /** Muito a frente: a base confere o prazo pelo relogio dela, e estes ensaios andam com um falso. */
  const LONGE = new Date("2999-01-01T00:00:00Z");
  const linha = async (id: string) =>
    (await admin.query("SELECT estado, avisado_em, expira_em FROM platform.owner_recovery WHERE recovery_id = $1", [id])).rows[0];

  function porta(m: ReturnType<typeof montar>) {
    const aviso = { sai: true };
    return Object.assign(new RecuperacaoDoDono({
      repositorio: recuperacoesNaBase(pool), troca: m.daKamba, relogio: () => m.relogio.agora,
      hmacDaLoja: async () => LOJA_ANTIGA, avisar: async () => aviso.sai,
    }), { aviso });
  }

  it("com as duas metades o papel muda ao fim das 72 horas, e so na loja delas", async () => {
    const { tenant, dono } = await tenantComDono("rec-a", NUMERO_ANTIGO);
    const { tenant: outraLoja, dono: outroDono } = await tenantComDono("rec-b", NUMERO_DE_B);
    const id = await confirmado(tenant, METADES.a, LONGE);
    const idDeB = await confirmado(outraLoja, METADES.b, LONGE);
    const m = montar();
    const p = porta(m);
    assert.deepEqual(await p.avancar(METADES.a[0], METADES.b[1], novo()), { estado: "recusada", motivo: "metades" });
    assert.deepEqual(await p.avancar(METADES.a[1], METADES.a[0], novo()), { estado: "codigo" });
    p.aviso.sai = false;
    assert.deepEqual(await p.confirmar(...METADES.a, novo(), m.codigo()), { estado: "pendente", prazo: null });
    assert.equal((await linha(id)).avisado_em, null);
    m.relogio.agora = new Date(m.relogio.agora.getTime() + ESPERA_DA_TROCA_MS);
    p.aviso.sai = true;
    const prazo = new Date(m.relogio.agora.getTime() + ESPERA_DA_TROCA_MS);
    assert.deepEqual(await p.avancar(...METADES.a, novo()), { estado: "pendente", prazo });
    assert.equal((await linha(id)).avisado_em.getTime(), m.relogio.agora.getTime());
    assert.equal(await donoDoTenant(tenant), dono);
    m.relogio.agora = prazo;
    assert.deepEqual(await m.troca.concluir(tenant, novo()), { estado: "recusada", veredicto: "sem_pedido" }, "o painel nao a conclui");
    assert.deepEqual(await p.avancar(...METADES.a, novo()), { estado: "feita" });
    assert.notEqual(await donoDoTenant(tenant), dono);
    assert.equal(await donoDoTenant(outraLoja), outroDono);
    assert.deepEqual([(await linha(id)).estado, (await linha(idDeB)).estado], ["feita", "confirmada"]);
    assert.deepEqual(await p.avancar(...METADES.a, novo()), { estado: "feita" }, "quem volta a pagina sabe que ja pode entrar");
  });

  it("o prazo do pedido estende-se com a espera, e nunca encolhe", async () => {
    const { tenant } = await tenantComDono("rec-prazo", NUMERO_ANTIGO);
    const daqui48 = new Date(Date.now() + 48 * 3_600_000);
    const id = await confirmado(tenant, ["3456-789A-BCDE", "FGHJ-KLMN-PQRS"], daqui48);
    const r = { tenantId: tenant, recoveryId: id };
    const repositorio = recuperacoesNaBase(pool);
    await repositorio.prolongar(r, LONGE);
    await repositorio.prolongar(r, daqui48);
    assert.equal((await linha(id)).expira_em.getTime(), LONGE.getTime());
    const primeira = await repositorio.avisado(r, INICIO);
    assert.deepEqual(await repositorio.avisado(r, LONGE), primeira, "o primeiro aviso e o que conta");
    const { tenant: outro } = await tenantComDono("rec-prazo-b", NUMERO_DE_B);
    assert.equal(await repositorio.ler({ tenantId: outro, recoveryId: id }), null);
  });

  it("cancelada por quem ainda entra no painel, as metades deixam de servir", async () => {
    const { tenant, dono } = await tenantComDono("rec-cancelada", NUMERO_ANTIGO);
    const metades = ["RSTU-VWXY-Z234", "5678-9ABC-DEFG"] as const;
    await confirmado(tenant, metades, LONGE);
    const m = montar();
    const p = porta(m);
    await p.avancar(...metades, novo());
    await p.confirmar(...metades, novo(), m.codigo());
    assert.equal(await m.troca.cancelar(tenant), true);
    assert.deepEqual(await p.avancar(...metades, novo()), { estado: "recusada", motivo: "cancelada" });
    assert.equal(await donoDoTenant(tenant), dono);
  });

  it("parada na consola a meio, nada muda", async () => {
    const { tenant, dono } = await tenantComDono("rec-parada", NUMERO_ANTIGO);
    const metades = ["ZYXW-VUTS-RQPN", "MLKJ-HGFE-DCBA"] as const;
    const id = await confirmado(tenant, metades, LONGE);
    const m = montar();
    const p = porta(m);
    await p.avancar(...metades, novo());
    await p.confirmar(...metades, novo(), m.codigo());
    const consola = await ligar("admin");
    try {
      await consola.query("BEGIN");
      await consola.query("SET LOCAL ROLE kamba_breakglass");
      await consola.query("SELECT set_config('app.tenant_id', $1, true)", [tenant]);
      const { rows } = await consola.query("SELECT platform.dono_recuperacao_parar($1, 'nao era o dono', 'eva') AS d", [id]);
      assert.equal(rows[0].d, "recuperacao_parada");
      await consola.query("COMMIT");
    } finally {
      await consola.end();
    }
    m.relogio.agora = new Date(m.relogio.agora.getTime() + ESPERA_DA_TROCA_MS);
    assert.deepEqual(await p.avancar(...metades, novo()), { estado: "recusada", motivo: "metades" });
    assert.deepEqual(await m.troca.concluir(tenant, novo()), { estado: "recusada", veredicto: "sem_pedido" });
    assert.equal(await donoDoTenant(tenant), dono);
    assert.equal(pedidoDaRecuperacao(id), (await admin.query("SELECT pedido FROM platform.owner_phone_changes WHERE tenant_id = $1", [tenant])).rows[0].pedido);
  });
});
