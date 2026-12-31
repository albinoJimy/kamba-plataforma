/**
 * A resposta do AGR de ponta a ponta, contra o PostgreSQL e o `GraphFalso` (KAM-224).
 *
 *     AGR      INSERT agent_replies + evt_emitir('agent.replied')   (o SQL do saida.py)
 *     outbox   o envelope que a evt_emitir construiu
 *     consumo  processar() do KAM-006, consumidor outbound ou painel
 *     Saida    o Outbound do KAM-015, numa ligação própria, com o PreSendGuard
 *     Graph    o servidor falso do KAM-024, que conta as chamadas
 *
 * **O lado do AGR corre com as instruções do próprio `saida.py`**, lidas do
 * ficheiro e com os `%s` do condutor Python traduzidos para `$n`: o AGR é Python
 * e esta bateria é Node, e uma cópia do SQL aqui era uma segunda fonte que
 * podia divergir sem ninguém ver. A transacção é a mesma — `SET LOCAL` do
 * tenant, o `INSERT ... ON CONFLICT DO NOTHING RETURNING` e, se a linha nasceu,
 * a `evt_emitir`. O ensaio do lado Python, contra a mesma base, é o
 * `db/tests_agr/test_agent_replies.py`.
 *
 * O que só aqui se prova, por grupo:
 *
 * - **um turno com resposta dá 1 envio** pelo `Saida`, contado pelo Graph;
 * - **a reentrega 3× continua a dar 1**, e o turno repetido não emite;
 * - **o evento de outro tenant não chega**: o `reply_id` de A num envelope de B
 *   não encontra linha sob a RLS de B, e vai à DLQ sem enviar;
 * - **canal desconhecido vai à DLQ**, e não sai pelo WhatsApp;
 * - **turno → evento → painel**: o consumidor do painel marca a linha, e o do
 *   WhatsApp ignora-a;
 * - **a guarda do KAM-018 suprime** a resposta de uma conversa em modo humano;
 * - **as portas de produção do KAM-227**: o *token* do canal lido pelo
 *   `token_ref` sob a RLS, o destinatário pelo `lerEndpoints` numa ligação
 *   `kamba_identity`, e o *token* de A na linha de B que não abre;
 * - **o reenvio pela chave derivada**: uma linha `queued` da chave do turno, e
 *   uma falha da Meta na primeira tentativa, dão um envio, e um só.
 */

import assert from "node:assert/strict";
import { randomBytes, randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { after, before, describe, it } from "node:test";

import type pg from "pg";

import { GraphFalso, Gerador as GeradorDeFixtures } from "@kamba/meta-sim";

import type { Envelope } from "../src/eventos/index.ts";
import { processar } from "../src/eventos/trabalho.ts";
import { iniciarMorada, juntarPin, type Identidade } from "../src/identity/index.ts";
import { ESPERA_PELA_CONVERSA_MS, LIMITES_DO_CONSUMO, LIMITES_DO_ENVIO } from "../src/ligacoes_pg.ts";
import { SQL_TRANCAR_CONVERSA } from "../src/modos/consultas.ts";
import { cifrarToken } from "../src/onboarding/cifra.ts";
import { SQL_RESPOSTAS_POR_SAIR } from "../src/avisos_meta/index.ts";
import { ClienteDaGraph, type ClienteDaMeta, type Destinatario } from "../src/outbound/index.ts";
import {
  CONSUMIDOR_DO_OUTBOUND,
  CONSUMIDOR_DO_PAINEL,
  CanalSemCredencialError,
  ESPERA_DO_REENVIO_S,
  MarcasPorGravar,
  arteDoSto,
  clienteDaGraphPorCanal,
  destinatarioPelaIdentidade,
  efeitoDoOutbound,
  efeitoDoPainel,
  envioPeloSaida,
  MARCA_DA_MORADA_NO_RESUMO,
  MARCA_DA_COPIA,
  MARCA_DO_NOME,
  moradaPelaIdentidade,
  nomePelaIdentidade,
  resumoDaChave,
  type DesfechoDaResposta,
} from "../src/resposta/index.ts";
import { VARIAVEL_DOS_AVISOS_DA_META } from "../src/resposta/envio.ts";
import { EnvSecretProvider, nomeDaVariavel } from "../src/secrets/index.ts";
import { comTenant } from "../src/tenant_guard/index.ts";
import { criarStorageFake, novaChave, type StorageProvider } from "../src/storage/index.ts";
import {
  BASE_DESCARTAVEL,
  ChavesDeTeste,
  apagarTenant,
  bsuidDeEnsaio,
  criarCanal,
  criarTenant,
  ligar,
  poolDe,
} from "./apoio.ts";

/** Uma constante de SQL do `saida.py`, com os `%s` em `$n`. */
function sqlDoAgr(nome: string): string {
  const fonte = readFileSync(
    new URL("../../../services/agr/src/kamba_agr/saida.py", import.meta.url),
    "utf8",
  );
  const bloco = new RegExp(`^${nome}: Final = \\(\\n([\\s\\S]*?)\\n\\)`, "m").exec(fonte);
  assert.ok(bloco, `o saida.py nao tem ${nome}`);
  const partes = [...bloco[1]!.matchAll(/"((?:[^"\\]|\\.)*)"/g)].map((m) => m[1]!);
  let n = 0;
  return partes.join("").replace(/%s/g, () => `$${++n}`);
}

const SQL_INSERIR = sqlDoAgr("SQL_INSERIR");
const SQL_EMITIR = sqlDoAgr("SQL_EMITIR");
/** KAM-246: a linha com a chave da arte. */
const SQL_INSERIR_COM_MEDIA = sqlDoAgr("SQL_INSERIR_COM_MEDIA");
/** KAM-375: a linha com a lista do P13 e o titulo do botao. */
const SQL_INSERIR_COM_LISTA = sqlDoAgr("SQL_INSERIR_COM_LISTA");

describe("a resposta do AGR contra a base", () => {
  let admin: pg.Client;
  let consumo: pg.Client;
  let produtor: pg.Client;
  let envios: pg.Pool;
  let identidades: pg.Pool;
  let identidade: Identidade;
  let graph: GraphFalso;
  const chaves = new ChavesDeTeste("k227");
  /** O ambiente do cofre dos ensaios de produção: a KEK e os criptogramas. */
  const cofreEnv: Record<string, string> = {
    KAMBA_SECRET_KEK_TOKEN_CLIENTE: `t1:${randomBytes(32).toString("base64")}`,
  };
  const KEK = cofreEnv["KAMBA_SECRET_KEK_TOKEN_CLIENTE"]!.slice(3);
  /** Falhar a próxima chamada à Meta com um código que o `Saida` não repete. */
  let falharProxima = false;
  const tenants: string[] = [];

  interface Conversa {
    readonly tenant: string;
    readonly contacto: string;
    readonly conversa: string;
  }

  async function conversaNova(rotulo: string, modo = "bot"): Promise<Conversa> {
    const tenant = await criarTenant(admin, rotulo);
    tenants.push(tenant);
    const canal = await criarCanal(admin, tenant);
    const contacto = (
      await admin.query<{ contact_id: string }>(
        "INSERT INTO platform.contacts (tenant_id) VALUES ($1) RETURNING contact_id::text AS contact_id",
        [tenant],
      )
    ).rows[0]!.contact_id;
    const conversa = (
      await admin.query<{ id: string }>(
        "INSERT INTO platform.conversations " +
          "(tenant_id, contact_id, channel_id, mode, last_inbound_at, window_expires_at) " +
          "VALUES ($1, $2, $3, $4, now(), now() + interval '24 hours') RETURNING id::text AS id",
        [tenant, contacto, canal.id, modo],
      )
    ).rows[0]!.id;
    return { tenant, contacto, conversa };
  }

  /** O que o `enfileirar` do AGR faz: linha e evento, numa transacção. */
  async function turno(c: Conversa, chave: string, canal = "whatsapp", botoes: unknown[] = []): Promise<string | null> {
    await produtor.query("BEGIN");
    try {
      await produtor.query("SELECT set_config('app.tenant_id', $1, true)", [c.tenant]);
      const { rows } = await produtor.query<{ reply_id: string }>(SQL_INSERIR, [
        c.tenant,
        chave,
        c.contacto,
        c.conversa,
        canal,
        "Temos em stock.",
        JSON.stringify(botoes),
        new Date(Date.now() - 2_000),
      ]);
      const reply = rows[0]?.reply_id ?? null;
      if (reply !== null) {
        const payload = {
          reply_id: String(reply),
          thread_id: `${c.tenant}:${c.contacto}`,
          conversation_id: c.conversa,
          contact_id: c.contacto,
          canal,
        };
        await produtor.query(SQL_EMITIR, ["agent.replied", c.tenant, c.conversa, JSON.stringify(payload)]);
      }
      await produtor.query("COMMIT");
      return reply === null ? null : String(reply);
    } catch (erro) {
      await produtor.query("ROLLBACK");
      throw erro;
    }
  }

  async function envelopes(tenant: string): Promise<Envelope[]> {
    const { rows } = await admin.query<{ envelope: Envelope }>(
      "SELECT envelope FROM platform.events_outbox WHERE tenant_id = $1 AND tipo = 'agent.replied' ORDER BY agregado_seq",
      [tenant],
    );
    return rows.map((r) => r.envelope);
  }

  const meta: ClienteDaMeta = {
    enviar: async (phoneNumberId, para, corpo) => {
      if (falharProxima) {
        falharProxima = false;
        return { ok: false, codigo: 131000, estadoHttp: 500, esperar: null };
      }
      const resposta = graph.responder({
        metodo: "POST",
        caminho: `/v23.0/${phoneNumberId}/messages`,
        consulta: {},
        corpo: { to: para.bsuid ?? para.telefone ?? "", tipo: corpo.tipo },
        cabecalhos: {},
      });
      if (resposta.estado !== 200 || resposta.corpo instanceof Uint8Array) {
        return { ok: false, codigo: 130429, estadoHttp: resposta.estado, esperar: null };
      }
      const mensagens = resposta.corpo.messages as { id: string }[];
      return { ok: true, wamid: mensagens[0]?.id ?? "" };
    },
  };

  const desfechos: DesfechoDaResposta[] = [];
  function outbound(flags?: Readonly<Record<string, string>>) {
    return efeitoDoOutbound(
      envioPeloSaida({
        tomar: async () => envios.connect(),
        devolver: (l, erro) => (l as pg.PoolClient).release(erro instanceof Error ? erro : undefined),
        meta: async () => meta,
        // O destinatário entra por porta: só `kamba_identity` lê os endpoints.
        destinatario: async (): Promise<Destinatario> => ({ bsuid: "AO.ENSAIOENSAIOENSAIO0224", telefone: null }),
        ...(flags === undefined ? {} : { ambiente: flags }),
      }),
      { aoTratar: (d) => desfechos.push(d) },
    );
  }

  function consumir(consumer: string, envelope: Envelope, tentativa = 1, flags?: Readonly<Record<string, string>>) {
    return processar(
      { bd: consumo, consumer, envelope, exigeOrdem: false, tentativa },
      consumer === CONSUMIDOR_DO_OUTBOUND ? outbound(flags) : efeitoDoPainel({ aoTratar: (d) => desfechos.push(d) }),
    );
  }

  async function enviadas(tenant: string): Promise<string[]> {
    const { rows } = await admin.query<{ chave: string }>(
      "SELECT idempotency_key AS chave FROM platform.outbound_messages WHERE tenant_id = $1 AND state <> 'suppressed_by_human' ORDER BY 1",
      [tenant],
    );
    return rows.map((r) => r.chave);
  }

  async function entregue(reply: string): Promise<boolean> {
    const { rows } = await admin.query<{ e: boolean }>(
      "SELECT entregue_at IS NOT NULL AS e FROM platform.agent_replies WHERE reply_id = $1",
      [reply],
    );
    return rows[0]!.e;
  }

  async function dlq(tenant: string, consumer: string): Promise<string[]> {
    const { rows } = await admin.query<{ erro: string }>(
      "SELECT erro FROM platform.events_dlq WHERE tenant_id = $1 AND consumer = $2",
      [tenant, consumer],
    );
    return rows.map((r) => r.erro);
  }

  before(async () => {
    admin = await ligar("admin");
    consumo = await ligar("app");
    produtor = await ligar("app");
    envios = poolDe("app", 2);
    identidades = poolDe("identity", 2);
    identidade = await chaves.identidade();
    // A chave de pesquisa do HMAC tem de estar registada para o `resolveContact`
    // dos ensaios de produção. Idempotente; outra suite pode já a ter registado.
    const id = await identidades.connect();
    try {
      await identidade.iniciarRotacao(id, "k227").catch(() => {});
    } finally {
      id.release();
    }
    const nome = await admin.query<{ base: string }>("SELECT current_database() AS base");
    assert.equal(nome.rows[0]?.base, BASE_DESCARTAVEL, "esta suite so corre contra a base descartavel do gate 8");
    graph = new GraphFalso(new GeradorDeFixtures("resposta-bd"));
  });

  after(async () => {
    for (const tenant of tenants) {
      for (const tabela of ["events_consumed", "events_dlq"]) {
        await admin.query(`DELETE FROM platform.${tabela} WHERE tenant_id = $1`, [tenant]);
      }
      await apagarTenant(admin, tenant);
    }
    await envios.end();
    await identidades.end();
    await Promise.allSettled([consumo.end(), produtor.end()]);
    await admin.end();
  });

  describe("um turno, um envio (criterio 4)", () => {
    it("**um turno com resposta dá 1 envio pelo Saida, e a reentrega 3× continua a dar 1**", async () => {
      const c = await conversaNova("resposta-um");
      const reply = await turno(c, "wamid.um:0", "whatsapp", [{ id: "falar_com_humano", titulo: "Falar com um colega" }]);
      assert.ok(reply);
      const [envelope] = await envelopes(c.tenant);
      assert.ok(envelope);
      assert.equal(envelope.payload["reply_id"], reply);
      assert.equal("texto" in envelope.payload, false, "o texto nao vai no evento");

      const antes = graph.envios;
      assert.equal((await consumir(CONSUMIDOR_DO_OUTBOUND, envelope)).desfecho, "aplicado");
      for (let i = 0; i < 3; i += 1) {
        assert.equal((await consumir(CONSUMIDOR_DO_OUTBOUND, envelope)).desfecho, "duplicado");
      }
      assert.equal(graph.envios - antes, 1, "uma chamada a Meta, contada pelo servidor falso");
      assert.deepEqual(await enviadas(c.tenant), ["wamid.um:0"], "uma linha, com a chave do turno");
      assert.equal(await entregue(reply), true);
    });

    it("o turno repetido pelo shim não emite outra vez, e não envia outra vez", async () => {
      const c = await conversaNova("resposta-repetido");
      const primeira = await turno(c, "wamid.rep:0");
      const repetidas = [await turno(c, "wamid.rep:0"), await turno(c, "wamid.rep:0"), await turno(c, "wamid.rep:0")];
      assert.ok(primeira);
      assert.deepEqual(repetidas, [null, null, null]);
      const todos = await envelopes(c.tenant);
      assert.equal(todos.length, 1);
      const antes = graph.envios;
      await consumir(CONSUMIDOR_DO_OUTBOUND, todos[0]!);
      assert.equal(graph.envios - antes, 1);
    });

    it("um segundo evento sobre uma resposta já entregue pára no entregue_at e não chama o Saida", async () => {
      const c = await conversaNova("resposta-segundo");
      await turno(c, "wamid.seg:0");
      const [envelope] = await envelopes(c.tenant);
      await consumir(CONSUMIDOR_DO_OUTBOUND, envelope!);
      const antes = graph.envios;
      // O mesmo conteúdo num envelope novo: o `events_consumed` não o trava.
      const outro = { ...envelope!, id: randomUUID() };
      assert.equal((await consumir(CONSUMIDOR_DO_OUTBOUND, outro)).desfecho, "aplicado");
      assert.equal(graph.envios - antes, 0);
    });

    it("KAM-441: com o número proibido de responder nada sai, e a resposta sai uma vez quando ele volta", async () => {
      const c = await conversaNova("resposta-parado");
      const proibir = (activo: boolean) =>
        admin.query("UPDATE platform.tenant_channels SET avisos_meta = $2::jsonb WHERE tenant_id = $1", [
          c.tenant, JSON.stringify({ responder: { activo, em: new Date().toISOString(), ate: null, motivo: "account_restriction" } }),
        ]);
      const ligada = { [VARIAVEL_DOS_AVISOS_DA_META]: "ligada" };
      await proibir(true);
      const reply = await turno(c, "wamid.parado:0");
      const [envelope] = await envelopes(c.tenant);
      const antes = graph.envios;
      assert.equal((await consumir(CONSUMIDOR_DO_OUTBOUND, envelope!, 1, ligada)).desfecho, "aplicado");
      assert.equal(graph.envios - antes, 0);
      assert.deepEqual(await enviadas(c.tenant), []);
      // KAM-603: quem insiste com o número parado passa do ritmo, e o aviso não toma o lugar da resposta.
      await turno(c, "wamid.parado-insiste:ritmo");
      assert.equal(await entregue(reply!), false);

      await proibir(false);
      const { rows } = await admin.query("SELECT id::text AS id FROM platform.tenant_channels WHERE tenant_id = $1", [c.tenant]);
      const repor = () => comTenant(produtor, c.tenant, () => produtor.query(SQL_RESPOSTAS_POR_SAIR, [c.tenant, rows[0].id]));
      await repor();
      await repor();
      const novos = (await envelopes(c.tenant)).filter((e) => e.id !== envelope!.id && e.payload.reply_id === reply);
      assert.equal(novos.length, 2);
      for (const e of novos) await consumir(CONSUMIDOR_DO_OUTBOUND, e, 1, ligada);
      assert.equal(graph.envios - antes, 1, "dois eventos da mesma resposta, um so envio");
      assert.equal(await entregue(reply!), true);
      assert.equal((await repor()).rows.length, 0);

      // Sem a flag, o envio é o de antes.
      await proibir(true);
      await turno(c, "wamid.parado:1");
      const ultimo = (await envelopes(c.tenant)).at(-1);
      await consumir(CONSUMIDOR_DO_OUTBOUND, ultimo!);
      assert.equal(graph.envios - antes, 2);
    });

    it("uma resposta com a validade passada não chama a Meta e fica por entregar (KAM-438)", async () => {
      const c = await conversaNova("resposta-caducada");
      const reply = await turno(c, "wamid.cad:0");
      await admin.query("UPDATE platform.agent_replies SET validade_ate = now() - interval '1 second' WHERE reply_id = $1", [
        reply,
      ]);
      const [envelope] = await envelopes(c.tenant);
      const antes = graph.envios;
      assert.equal((await consumir(CONSUMIDOR_DO_OUTBOUND, envelope!)).desfecho, "aplicado");
      assert.equal(graph.envios - antes, 0);
      assert.deepEqual(await enviadas(c.tenant), []);
      assert.equal(await entregue(reply!), false);
    });
  });

  describe("no máximo uma vez, e o reenvio uma vez (KAM-015, KAM-227)", () => {
    it("uma linha do Outbound que ficou queued para a chave do turno reenvia uma vez, pela chave derivada", async () => {
      // O processo morreu entre a linha do Outbound e a rede: a linha existe,
      // `queued`, e o `Saida` responde `repetido` sem chamar a Meta.
      const c = await conversaNova("resposta-queued");
      const reply = await turno(c, "wamid.q:0");
      const canal = (
        await admin.query<{ channel_id: string }>(
          "SELECT channel_id::text AS channel_id FROM platform.conversations WHERE id = $1",
          [c.conversa],
        )
      ).rows[0]!.channel_id;
      await admin.query(
        "INSERT INTO platform.outbound_messages " +
          "(tenant_id, channel_id, contact_id, conversation_id, idempotency_key, kind, state) " +
          "VALUES ($1, $2, $3, $4, 'wamid.q:0', 'service', 'queued')",
        [c.tenant, canal, c.contacto, c.conversa],
      );
      const [envelope] = await envelopes(c.tenant);
      const antes = graph.envios;
      desfechos.length = 0;
      assert.equal((await consumir(CONSUMIDOR_DO_OUTBOUND, envelope!)).desfecho, "aplicado");
      assert.equal(graph.envios - antes, 1, "um envio, e só pela chave derivada");
      assert.deepEqual(desfechos, ["reenviada"]);
      assert.deepEqual(await enviadas(c.tenant), ["wamid.q:0", "wamid.q:0:reenvio"]);
      assert.equal(await entregue(reply!), true);
      // Um segundo evento sobre a mesma resposta pára no entregue_at: não há terceira.
      assert.equal((await consumir(CONSUMIDOR_DO_OUTBOUND, { ...envelope!, id: randomUUID() })).desfecho, "aplicado");
      assert.equal(graph.envios - antes, 1);
    });

    it("uma falha da Meta na primeira tentativa adia, e a segunda reenvia: um envio que saiu, e um só", async () => {
      const c = await conversaNova("resposta-falha");
      const reply = await turno(c, "wamid.f:0");
      const [envelope] = await envelopes(c.tenant);
      const antes = graph.envios;
      desfechos.length = 0;
      falharProxima = true;
      // O `Adiar` de 60 s: a fila devolveria o evento um minuto depois.
      const adiado = await consumir(CONSUMIDOR_DO_OUTBOUND, envelope!, 1);
      assert.equal(adiado.desfecho, "adiado");
      assert.equal(adiado.adiamento, ESPERA_DO_REENVIO_S);
      assert.equal(await entregue(reply!), false);
      assert.equal((await consumir(CONSUMIDOR_DO_OUTBOUND, envelope!, 2)).desfecho, "aplicado");
      for (let i = 0; i < 3; i += 1) {
        assert.equal((await consumir(CONSUMIDOR_DO_OUTBOUND, envelope!, 1)).desfecho, "duplicado");
      }
      assert.equal(graph.envios - antes, 1, "a primeira falhou na Meta; a derivada saiu");
      assert.deepEqual(desfechos, ["reenviada"]);
      assert.deepEqual(await enviadas(c.tenant), ["wamid.f:0", "wamid.f:0:reenvio"]);
      assert.equal(await entregue(reply!), true);
    });
  });

  describe("as portas de produção (KAM-227)", () => {
    /** O `fetch` do cliente da Graph, ligado ao servidor falso, que guarda o cabeçalho. */
    const autorizacoes: string[] = [];
    let ultimoCorpo: unknown = null;
    const buscar = (async (url: string, init: RequestInit) => {
      const cabecalhos = init.headers as Record<string, string>;
      autorizacoes.push(cabecalhos["authorization"] ?? "");
      const corpo = JSON.parse(String(init.body)) as Record<string, unknown>;
      ultimoCorpo = corpo;
      const r = graph.responder({
        metodo: "POST",
        caminho: new URL(url).pathname,
        consulta: {},
        corpo: { ...corpo, to: corpo["to"] ?? corpo["recipient"] ?? "" },
        cabecalhos: {},
      });
      return new Response(JSON.stringify(r.corpo), { status: r.estado });
    }) as unknown as typeof fetch;

    /** Guarda o criptograma do *token* de um canal no cofre e aponta o `token_ref` para ele. */
    async function tokenDoCanal(tenant: string, canal: string, token: string): Promise<string> {
      const ref = `meta_client_token/${randomBytes(16).toString("hex")}`;
      cofreEnv[nomeDaVariavel(ref)] = cifrarToken(KEK, "t1", tenant, token);
      await admin.query("UPDATE platform.tenant_channels SET token_ref = $3 WHERE tenant_id = $1 AND id = $2", [
        tenant,
        canal,
        ref,
      ]);
      return ref;
    }

    async function canalDe(c: { conversa: string }): Promise<string> {
      return (
        await admin.query<{ channel_id: string }>(
          "SELECT channel_id::text AS channel_id FROM platform.conversations WHERE id = $1",
          [c.conversa],
        )
      ).rows[0]!.channel_id;
    }

    function producao() {
      return efeitoDoOutbound(
        envioPeloSaida({
          tomar: async () => envios.connect(),
          devolver: (l, erro) => (l as pg.PoolClient).release(erro instanceof Error ? erro : undefined),
          meta: clienteDaGraphPorCanal({
            cofre: new EnvSecretProvider({ ambiente: "dev", env: cofreEnv }),
            buscar,
            base: "http://graph.ensaio",
          }),
          destinatario: destinatarioPelaIdentidade({
            identidade,
            tomar: async () => identidades.connect(),
            devolver: (l, erro) => (l as pg.PoolClient).release(erro instanceof Error ? erro : undefined),
          }),
          morada: moradaPelaIdentidade({
            identidade,
            tomar: async () => identidades.connect(),
            devolver: (l, erro) => (l as pg.PoolClient).release(erro instanceof Error ? erro : undefined),
          }),
          origem: "https://loja.invalid",
          nome: nomePelaIdentidade({
            identidade,
            tomar: async () => identidades.connect(),
            devolver: (l, erro) => (l as pg.PoolClient).release(erro instanceof Error ? erro : undefined),
          }),
        }),
        { aoTratar: (d, m) => desfechos.push(m === undefined ? d : (`${d}:${m}` as DesfechoDaResposta)) },
      );
    }

    /** Uma conversa cujo contacto nasceu pela identidade, com um BSUID de ensaio. */
    async function conversaComBsuid(rotulo: string): Promise<{ tenant: string; contacto: string; conversa: string }> {
      const c = await conversaNova(rotulo);
      const ligacao = await identidades.connect();
      try {
        const { contactId } = await identidade.resolveContact(ligacao, { tenantId: c.tenant, bsuid: bsuidDeEnsaio("P227") });
        await admin.query("UPDATE platform.conversations SET contact_id = $2 WHERE id = $1", [c.conversa, contactId]);
        return { ...c, contacto: contactId };
      } finally {
        ligacao.release();
      }
    }

    it("o token do canal pelo token_ref e o BSUID pela identidade: um envio, com o token certo", async () => {
      const c = await conversaComBsuid("resposta-producao");
      await tokenDoCanal(c.tenant, await canalDe(c), "token-de-ensaio-kam227-a");
      const reply = await turno(c, "wamid.prod:0");
      const [envelope] = await envelopes(c.tenant);
      const antes = graph.envios;
      desfechos.length = 0;
      autorizacoes.length = 0;
      const r = await processar({ bd: consumo, consumer: CONSUMIDOR_DO_OUTBOUND, envelope: envelope!, exigeOrdem: false, tentativa: 1 }, producao());
      assert.equal(r.desfecho, "aplicado");
      assert.deepEqual(desfechos, ["enviada"]);
      assert.equal(graph.envios - antes, 1);
      assert.deepEqual(autorizacoes, ["Bearer token-de-ensaio-kam227-a"]);
      assert.equal(await entregue(reply!), true);
    });

    it("KAM-398: o nome sai do cofre só para a Meta, e na base fica a marca; apagado, sai sem a linha", async () => {
      const c = await conversaComBsuid("resposta-nome");
      await tokenDoCanal(c.tenant, await canalDe(c), "token-de-ensaio-kam398");
      const resumo = `Nome: ${MARCA_DO_NOME}\nTotal: 12 500 Kz`;
      const mandar = async (chave: string): Promise<unknown> => {
        const reply = await turno(c, chave);
        await admin.query("UPDATE platform.agent_replies SET texto = $2 WHERE reply_id = $1", [reply, resumo]);
        const envelope = (await envelopes(c.tenant)).at(-1)!;
        await processar({ bd: consumo, consumer: CONSUMIDOR_DO_OUTBOUND, envelope, exigeOrdem: false, tentativa: 1 }, producao());
        assert.equal(await entregue(reply!), true);
        return ultimoCorpo;
      };
      assert.doesNotMatch(JSON.stringify(await mandar("wamid.nome1:0")), /Nome/, "ainda não deu o nome");

      const ligacao = await identidades.connect();
      try {
        await identidade.comSelo(ligacao, c.tenant, c.contacto, async (s) => {
          const { cifra, dekId } = await s.selar("detalhe_nome", "Zuleica De Ensaio");
          await ligacao.query(
            "INSERT INTO platform.contact_details (tenant_id, contact_id, campo, estado, valor_enc, dek_id) VALUES ($1, $2, 'nome', 'dado', $3, $4)",
            [c.tenant, s.contactId, cifra, dekId],
          );
        });
      } finally {
        ligacao.release();
      }
      assert.match(JSON.stringify(await mandar("wamid.nome2:0")), /Nome: Zuleica De Ensaio\\nTotal/);
      const { rows } = await admin.query(
        "SELECT (SELECT string_agg(o::text, '') FROM platform.outbound_messages o WHERE tenant_id = $1) || (SELECT string_agg(r::text, '') FROM platform.agent_replies r WHERE tenant_id = $1) AS tudo",
        [c.tenant],
      );
      assert.ok(rows[0].tudo.includes(MARCA_DO_NOME));
      assert.equal(rows[0].tudo.includes("Zuleica"), false);

      await admin.query("DELETE FROM platform.contact_details WHERE tenant_id = $1 AND campo = 'nome'", [c.tenant]);
      assert.doesNotMatch(JSON.stringify(await mandar("wamid.nome3:0")), /Nome/, "o nome foi apagado");
    });

    it("KAM-576: o endereço da cópia sai só para a Meta; na base ficam a marca e o resumo, e o pedido fecha", async (t) => {
      const c = await conversaComBsuid("resposta-copia");
      await tokenDoCanal(c.tenant, await canalDe(c), "token-de-ensaio-kam576");
      await admin.query(
        "INSERT INTO platform.dsar_requests (tenant_id, contact_id, tipo, estado, papel_kamba, recebido_at, prazo_dias, prazo_interno_at) VALUES ($1, $2, 'exportacao', 'recebido', 'subcontratada', now(), 30, now() + interval '30 days')",
        [c.tenant, c.contacto],
      );
      // Antes da limpeza da suite: o pedido aponta para o contacto.
      t.after(() => admin.query("DELETE FROM platform.dsar_requests WHERE tenant_id = $1", [c.tenant]));
      const reply = await turno(c, "wamid.copia:0");
      await admin.query("UPDATE platform.agent_replies SET texto = $2 WHERE reply_id = $1", [reply, `Aqui está: ${MARCA_DA_COPIA}`]);
      const envelope = (await envelopes(c.tenant)).at(-1)!;
      await processar({ bd: consumo, consumer: CONSUMIDOR_DO_OUTBOUND, envelope, exigeOrdem: false, tentativa: 1 }, producao());
      assert.equal(await entregue(reply!), true);
      const chave = /https:\/\/loja\.invalid\/os-meus-dados#([\w-]{43})/.exec(JSON.stringify(ultimoCorpo))?.[1] ?? "";
      assert.notEqual(chave, "");
      const { rows } = await admin.query(
        `SELECT d.estado, d.copia_hash,
                (SELECT string_agg(o::text, '') FROM platform.outbound_messages o WHERE tenant_id = $1) ||
                (SELECT string_agg(r::text, '') FROM platform.agent_replies r WHERE tenant_id = $1) || d::text AS tudo
           FROM platform.dsar_requests d WHERE tenant_id = $1`,
        [c.tenant],
      );
      assert.deepEqual([rows[0].estado, rows[0].copia_hash], ["concluido", resumoDaChave(chave)]);
      assert.ok(rows[0].tudo.includes(MARCA_DA_COPIA));
      assert.equal(rows[0].tudo.includes(chave), false);

      // O consumo morre depois de a Meta aceitar, e a fila entrega outra vez: nada sai, e o endereço que já lá está vale.
      await admin.query("UPDATE platform.dsar_requests SET estado = 'em_curso', concluido_at = NULL WHERE tenant_id = $1", [c.tenant]);
      await admin.query("DELETE FROM platform.events_consumed WHERE event_id = $1", [envelope.id]);
      const antes = graph.envios;
      await processar({ bd: consumo, consumer: CONSUMIDOR_DO_OUTBOUND, envelope, exigeOrdem: false, tentativa: 1 }, producao());
      assert.equal(graph.envios, antes);
      const agora = await admin.query("SELECT estado, copia_hash FROM platform.dsar_requests WHERE tenant_id = $1", [c.tenant]);
      assert.deepEqual(agora.rows, [{ estado: "em_curso", copia_hash: resumoDaChave(chave) }]);

      // Um pedido fechado há mais de uma hora já não dá endereço: diz-se, e a chave de antes fica como estava.
      await admin.query("UPDATE platform.dsar_requests SET estado = 'concluido', concluido_at = now(), recebido_at = recebido_at - interval '2 hours' WHERE tenant_id = $1", [c.tenant]);
      const outra = await turno(c, "wamid.copia:1");
      await admin.query("UPDATE platform.agent_replies SET texto = $2 WHERE reply_id = $1", [outra, `Aqui está: ${MARCA_DA_COPIA}`]);
      const segundo = (await envelopes(c.tenant)).at(-1)!;
      await processar({ bd: consumo, consumer: CONSUMIDOR_DO_OUTBOUND, envelope: segundo, exigeOrdem: false, tentativa: 1 }, producao());
      assert.doesNotMatch(JSON.stringify(ultimoCorpo), /os-meus-dados/);
      assert.match(JSON.stringify(ultimoCorpo), /Não consegui preparar a cópia/);
    });

    it("KAM-398: a morada em recolha sai só para a Meta, e na base fica a marca; de outro contacto não sai", async () => {
      const [c, outro] = [await conversaComBsuid("resposta-morada"), await conversaComBsuid("resposta-morada-de-outro")];
      for (const quem of [c, outro]) await tokenDoCanal(quem.tenant, await canalDe(quem), "token-de-ensaio-kam398");
      const resumo = `Entrega ao domicílio: ${MARCA_DA_MORADA_NO_RESUMO}\nTotal: 15 500 Kz`;
      let vez = 0;
      const mandar = async (quem: typeof c): Promise<string> => {
        const reply = await turno(quem, `wamid.morada${(vez += 1)}:0`);
        await admin.query("UPDATE platform.agent_replies SET texto = $2 WHERE reply_id = $1", [reply, resumo]);
        const envelope = (await envelopes(quem.tenant)).at(-1)!;
        await processar({ bd: consumo, consumer: CONSUMIDOR_DO_OUTBOUND, envelope, exigeOrdem: false, tentativa: 1 }, producao());
        assert.equal(await entregue(reply!), true);
        return JSON.stringify(ultimoCorpo);
      };
      assert.doesNotMatch(await mandar(c), /domicílio/, "ainda não deu a morada");

      const zona = await admin.query(
        "INSERT INTO platform.delivery_zones (tenant_id, nome, provincia, municipio, bairros, preco_minor, activa, actor_type, actor_id) " +
          "VALUES ($1, 'Maianga', 'Luanda', 'Luanda', ARRAY['Cassenda'], 150000, true, 'owner', 'dono-1') RETURNING id",
        [c.tenant],
      );
      const ligacao = await identidades.connect();
      try {
        const pedido = { tenantId: c.tenant, contactId: c.contacto, zonaId: String(zona.rows[0].id) };
        await iniciarMorada(identidade, ligacao, { ...pedido, bairro: "Cassenda", referencia: "Rua Zuleica,\ncasa azul" });
        await juntarPin(identidade, ligacao, { ...pedido, pin: { latitude: -8.83, longitude: 13.23 } });
      } finally {
        ligacao.release();
      }
      assert.match(await mandar(c), /domicílio: Cassenda, Rua Zuleica, casa azul, localização enviada\\nTotal/);
      assert.doesNotMatch(await mandar(outro), /domicílio|Zuleica/);
      const { rows } = await admin.query(
        "SELECT (SELECT string_agg(o::text, '') FROM platform.outbound_messages o WHERE tenant_id = $1) || (SELECT string_agg(r::text, '') FROM platform.agent_replies r WHERE tenant_id = $1) AS tudo",
        [c.tenant],
      );
      assert.ok(rows[0].tudo.includes(MARCA_DA_MORADA_NO_RESUMO));
      assert.equal(rows[0].tudo.includes("Zuleica"), false);

      await admin.query("UPDATE platform.delivery_addresses SET expira_at = now() - interval '1 minute' WHERE tenant_id = $1", [c.tenant]);
      assert.doesNotMatch(await mandar(c), /domicílio/, "a morada passou o prazo");
    });

    it("**isolamento:** o token_ref de A na linha de B não abre sob B, e nada sai", async () => {
      const a = await conversaComBsuid("resposta-token-a");
      const b = await conversaComBsuid("resposta-token-b");
      const refDeA = await tokenDoCanal(a.tenant, await canalDe(a), "token-de-ensaio-kam227-de-a");
      await admin.query("UPDATE platform.tenant_channels SET token_ref = $3 WHERE tenant_id = $1 AND id = $2", [
        b.tenant,
        await canalDe(b),
        refDeA,
      ]);
      const reply = await turno(b, "wamid.iso2:0");
      const [envelope] = await envelopes(b.tenant);
      const antes = graph.envios;
      desfechos.length = 0;
      const r = await processar({ bd: consumo, consumer: CONSUMIDOR_DO_OUTBOUND, envelope: envelope!, exigeOrdem: false, tentativa: 1 }, producao());
      assert.equal(r.desfecho, "aplicado");
      assert.deepEqual(desfechos, ["sem_credencial:nao_abre"]);
      assert.equal(graph.envios - antes, 0);
      assert.deepEqual(await enviadas(b.tenant), [], "sem credencial, a linha do Outbound nem nasce");
      assert.equal(await entregue(reply!), false);
    });

    it("**token em falta** no cofre: sem_credencial, sem linha do Outbound, e a chave fica por gastar", async () => {
      const c = await conversaComBsuid("resposta-sem-token");
      await admin.query("UPDATE platform.tenant_channels SET token_ref = $3 WHERE tenant_id = $1 AND id = $2", [
        c.tenant,
        await canalDe(c),
        `meta_client_token/${randomBytes(16).toString("hex")}`,
      ]);
      const reply = await turno(c, "wamid.semtoken:0");
      const [envelope] = await envelopes(c.tenant);
      desfechos.length = 0;
      await processar({ bd: consumo, consumer: CONSUMIDOR_DO_OUTBOUND, envelope: envelope!, exigeOrdem: false, tentativa: 1 }, producao());
      assert.deepEqual(desfechos, ["sem_credencial:sem_segredo"]);
      assert.deepEqual(await enviadas(c.tenant), []);
      assert.equal(await entregue(reply!), false);
    });

    it("**destinatário sem BSUID nem telefone**: NO_RECIPIENT, e nada sai", async () => {
      // O contacto da `conversaNova` nasce sem endpoints: é o caso de um
      // contacto cujo telefone ficou só em HMAC (`chr/chr.ts`).
      const c = await conversaNova("resposta-sem-destino");
      await tokenDoCanal(c.tenant, await canalDe(c), "token-de-ensaio-kam227-c");
      const reply = await turno(c, "wamid.semdest:0");
      const [envelope] = await envelopes(c.tenant);
      const antes = graph.envios;
      desfechos.length = 0;
      await processar({ bd: consumo, consumer: CONSUMIDOR_DO_OUTBOUND, envelope: envelope!, exigeOrdem: false, tentativa: 1 }, producao());
      assert.deepEqual(desfechos, ["recusada:NO_RECIPIENT"]);
      assert.equal(graph.envios - antes, 0);
      assert.equal(await entregue(reply!), false);
    });

    it("a credencial lê-se como kamba_app sob a RLS: o canal de outro tenant não se vê", async () => {
      const a = await conversaComBsuid("resposta-rls-a");
      const b = await conversaComBsuid("resposta-rls-b");
      const canalDeA = await canalDe(a);
      await tokenDoCanal(a.tenant, canalDeA, "token-de-ensaio-kam227-rls");
      const numero = (
        await admin.query<{ n: string }>("SELECT phone_number_id AS n FROM platform.tenant_channels WHERE id = $1", [canalDeA])
      ).rows[0]!.n;
      const ligacao = await envios.connect();
      try {
        const ler = clienteDaGraphPorCanal({ cofre: new EnvSecretProvider({ ambiente: "dev", env: cofreEnv }) });
        await ler(ligacao, { tenantId: a.tenant, channelId: canalDeA, phoneNumberId: numero });
        await assert.rejects(
          ler(ligacao, { tenantId: b.tenant, channelId: canalDeA, phoneNumberId: numero }),
          (erro: unknown) => erro instanceof CanalSemCredencialError && erro.motivo === "sem_canal",
        );
      } finally {
        ligacao.release();
      }
    });
  });

  describe("isolamento: o tenant é o do envelope", () => {
    it("o reply_id de A num envelope de B não envia nada e vai à DLQ de B", async () => {
      const a = await conversaNova("resposta-a");
      const b = await conversaNova("resposta-b");
      await turno(a, "wamid.iso:0");
      const [deA] = await envelopes(a.tenant);
      const forjado: Envelope = {
        ...deA!,
        id: randomUUID(),
        tenant_id: b.tenant,
        payload: { ...deA!.payload, thread_id: `${b.tenant}:${String(deA!.payload["contact_id"])}` },
      };
      const antes = graph.envios;
      // A primeira tentativa recua; a última abre a DLQ.
      await assert.rejects(consumir(CONSUMIDOR_DO_OUTBOUND, forjado, 1), /RespostaInexistente|sem linha/);
      assert.equal((await consumir(CONSUMIDOR_DO_OUTBOUND, forjado, 6)).desfecho, "dlq");
      assert.equal(graph.envios - antes, 0);
      assert.deepEqual(await enviadas(a.tenant), []);
      assert.deepEqual(await enviadas(b.tenant), []);
      assert.equal((await dlq(b.tenant, CONSUMIDOR_DO_OUTBOUND)).length, 1);
      assert.equal(await entregue(String(deA!.payload["reply_id"])), false);
    });
  });

  describe("adversarial", () => {
    it("**um evento com canal desconhecido vai à DLQ**, e não sai pelo WhatsApp", async () => {
      const c = await conversaNova("resposta-canal");
      const reply = await turno(c, "wamid.canal:0");
      const [envelope] = await envelopes(c.tenant);
      const forjado: Envelope = { ...envelope!, id: randomUUID(), payload: { ...envelope!.payload, canal: "sms" } };
      const antes = graph.envios;
      const r = await consumir(CONSUMIDOR_DO_OUTBOUND, forjado, 6);
      assert.equal(r.desfecho, "dlq");
      assert.match(r.erro ?? "", /^erro_tecnico:RespostaInvalidaError( em |$)/);
      assert.equal(graph.envios - antes, 0);
      assert.equal(await entregue(reply!), false);
      assert.equal((await dlq(c.tenant, CONSUMIDOR_DO_OUTBOUND)).length, 1);
    });

    it("a guarda do KAM-018 suprime a resposta de uma conversa em modo humano", async () => {
      const c = await conversaNova("resposta-humano", "humano");
      const reply = await turno(c, "wamid.hum:0");
      const [envelope] = await envelopes(c.tenant);
      const antes = graph.envios;
      desfechos.length = 0;
      assert.equal((await consumir(CONSUMIDOR_DO_OUTBOUND, envelope!)).desfecho, "aplicado");
      assert.equal(graph.envios - antes, 0);
      assert.deepEqual(desfechos, ["recusada"]);
      assert.equal(await entregue(reply!), false);
    });
  });

  describe("o aviso de um evento que não sai fica por dar (KAM-475)", () => {
    const PEDIDO = "9b2f6c1a-7e3d-4c80-b5a1-2d9e8f7a6b50";
    const eventos: string[] = [];

    after(async () => {
      await admin.query("DELETE FROM platform.events_log WHERE event_id = ANY($1::uuid[])", [eventos]);
    });

    /** Um evento já no arquivo, como a relay o deixa. */
    async function arquivado(tenant: string): Promise<string> {
      const evento = randomUUID();
      eventos.push(evento);
      await admin.query(
        "INSERT INTO platform.events_log (event_id, tipo, versao, tenant_id, agregado_tipo, agregado_id, agregado_seq, " +
          "ocorrido_em, registado_em, classe_pii, envelope) " +
          "VALUES ($1, 'order.paid', 1, $2, 'order', $3, 1, now(), now(), 'P0', $4)",
        [evento, tenant, PEDIDO, JSON.stringify({ id: evento, tipo: "order.paid", payload: { order_id: PEDIDO } })],
      );
      return evento;
    }

    /** O AGR escreve a resposta e o Outbound consome-a. */
    async function enviar(c: Conversa, chave: string): Promise<void> {
      assert.ok(await turno(c, chave));
      const envelope = (await envelopes(c.tenant)).at(-1);
      assert.equal((await consumir(CONSUMIDOR_DO_OUTBOUND, envelope!)).desfecho, "aplicado");
    }

    async function porDar(tenant: string): Promise<unknown[]> {
      const { rows } = await admin.query(
        "SELECT consumer, event_id::text, destinatario, tipo, order_id::text, contact_id::text, conversation_id::text, " +
          "estado, motivo, supressoes FROM platform.held_notices WHERE tenant_id = $1",
        [tenant],
      );
      return rows;
    }

    async function emitidos(tenant: string): Promise<unknown[]> {
      const { rows } = await admin.query<{ p: unknown }>(
        "SELECT envelope->'payload' AS p FROM platform.events_outbox WHERE tenant_id = $1 AND tipo = 'conversation.notice_held'",
        [tenant],
      );
      return rows.map((r) => r.p);
    }

    it("calado porque um colega entrou entretanto, volta a guardado, com o pedido e o evento da volta", async () => {
      const c = await conversaNova("aviso-calado", "humano");
      const evento = await arquivado(c.tenant);
      await enviar(c, `agr_vendedor:${evento}:notificar_cliente`);
      assert.deepEqual(await porDar(c.tenant), [
        {
          consumer: "agr_vendedor", event_id: evento, destinatario: "cliente", tipo: "order.paid", order_id: PEDIDO,
          contact_id: c.contacto, conversation_id: c.conversa, estado: "guardado", motivo: "calado_no_envio", supressoes: 1,
        },
      ]);
      assert.deepEqual(await emitidos(c.tenant), [
        { thread_id: `${c.tenant}:${c.contacto}`, conversation_id: c.conversa, contact_id: c.contacto },
      ]);
    });

    it("os pedidos que iam na mesma mensagem voltam com ela, e só esses (KAM-477)", async () => {
      const c = await conversaNova("aviso-juntos", "humano");
      const [leva, junto, alheio] = [await arquivado(c.tenant), await arquivado(c.tenant), await arquivado(c.tenant)];
      for (const [evento, juntoA] of [[leva, null], [junto, leva], [alheio, randomUUID()]]) {
        await admin.query(
          "INSERT INTO platform.held_notices (tenant_id, consumer, event_id, destinatario, tipo, contact_id, conversation_id, estado, motivo, junto_a, nota_at) " +
            "VALUES ($1, 'agr_vendedor', $2, 'cliente', 'order.expired', $3, $4, 'enviado', 'conversa_voltou', $5, now())",
          [c.tenant, evento, c.contacto, c.conversa, juntoA],
        );
      }
      await enviar(c, `agr_vendedor:${leva}:notificar_cliente`);
      const { rows } = await admin.query<{ event_id: string; estado: string; motivo: string; junto_a: string | null; nota: boolean }>(
        "SELECT event_id::text, estado, motivo, junto_a::text, nota_at IS NOT NULL AS nota FROM platform.held_notices WHERE tenant_id = $1",
        [c.tenant],
      );
      const linhas = new Map(rows.map((l) => [l.event_id, l]));
      for (const evento of [leva, junto]) {
        assert.deepEqual([linhas.get(evento!)?.estado, linhas.get(evento!)?.motivo], ["guardado", "calado_no_envio"]);
      }
      assert.equal(linhas.get(junto!)?.junto_a, null);
      assert.equal(linhas.get(junto!)?.nota, false, "o colega novo tem de saber também deste");
      assert.equal(linhas.get(alheio!)?.estado, "enviado");
      assert.equal((await emitidos(c.tenant)).length, 1);
    });

    it("à quinta vez calado deixa de insistir, e a loja vê-o por avisar", async () => {
      const c = await conversaNova("aviso-teimoso", "humano");
      const evento = await arquivado(c.tenant);
      const vistos: unknown[] = [];
      for (let vez = 0; vez < 5; vez += 1) {
        await enviar(c, `agr_vendedor:${evento}:notificar_cliente${vez === 0 ? "" : `:volta-${vez}`}`);
        vistos.push((await porDar(c.tenant)).map((l) => (l as { estado: string }).estado));
      }
      assert.deepEqual(vistos, [["guardado"], ["guardado"], ["guardado"], ["guardado"], ["por_avisar"]]);
      assert.equal((await emitidos(c.tenant)).length, 4, "quem ficou por avisar já não chama o AGR");
    });

    it("com a janela fechada fica logo por avisar", async () => {
      const c = await conversaNova("aviso-janela");
      await admin.query(
        "UPDATE platform.conversations SET last_inbound_at = now() - interval '25 hours', window_expires_at = now() - interval '1 hour' WHERE id = $1",
        [c.conversa],
      );
      const evento = await arquivado(c.tenant);
      await enviar(c, `agr_vendedor:${evento}:notificar_cliente`);
      const [linha] = (await porDar(c.tenant)) as { estado: string; motivo: string; supressoes: number }[];
      assert.deepEqual([linha?.estado, linha?.motivo, linha?.supressoes], ["por_avisar", "janela_fechada", 0]);
      assert.deepEqual(await emitidos(c.tenant), []);
    });

    it("a resposta de um turno calada, e um aviso que saiu, não deixam nada por dar", async () => {
      const calada = await conversaNova("aviso-turno", "humano");
      await enviar(calada, "wamid.nao-e-aviso:0");
      const saiu = await conversaNova("aviso-saiu");
      await enviar(saiu, `agr_vendedor:${await arquivado(saiu.tenant)}:notificar_cliente`);
      assert.deepEqual([await porDar(calada.tenant), await porDar(saiu.tenant)], [[], []]);
    });

    it("um evento de outra loja na chave não deixa linha nenhuma", async () => {
      const a = await conversaNova("aviso-loja-a");
      const b = await conversaNova("aviso-loja-b", "humano");
      await enviar(b, `agr_vendedor:${await arquivado(a.tenant)}:notificar_cliente`);
      assert.deepEqual([await porDar(a.tenant), await porDar(b.tenant)], [[], []]);
    });
  });

  describe("turno → evento → painel", () => {
    it("o consumidor do painel marca a resposta uma vez, e o do WhatsApp ignora-a", async () => {
      const c = await conversaNova("resposta-painel");
      const reply = await turno(c, "painel.um:0", "painel");
      const [envelope] = await envelopes(c.tenant);
      const antes = graph.envios;
      assert.equal((await consumir(CONSUMIDOR_DO_OUTBOUND, envelope!)).desfecho, "aplicado");
      assert.equal(await entregue(reply!), false, "o consumidor do WhatsApp nao toca na do painel");
      assert.equal((await consumir(CONSUMIDOR_DO_PAINEL, envelope!)).desfecho, "aplicado");
      assert.equal(await entregue(reply!), true);
      for (let i = 0; i < 3; i += 1) {
        assert.equal((await consumir(CONSUMIDOR_DO_PAINEL, envelope!)).desfecho, "duplicado");
      }
      assert.equal(graph.envios - antes, 0);
    });

    it("o consumidor do painel ignora a resposta do WhatsApp", async () => {
      const c = await conversaNova("resposta-painel-wa");
      const reply = await turno(c, "wamid.pw:0");
      const [envelope] = await envelopes(c.tenant);
      assert.equal((await consumir(CONSUMIDOR_DO_PAINEL, envelope!)).desfecho, "aplicado");
      assert.equal(await entregue(reply!), false);
    });
  });

  describe("a arte como imagem, antes do texto (KAM-246)", () => {
    const JPEG = new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 0x10, 0x4a, 0x46, 0x49, 0x46, 0, 1, 2, 3]);

    /** O que o `enfileirar` do AGR faz com imagem: a linha com a chave da arte, e o evento. */
    async function turnoComImagem(c: Conversa, chave: string, media: string, botoes = "[]"): Promise<string | null> {
      await produtor.query("BEGIN");
      try {
        await produtor.query("SELECT set_config('app.tenant_id', $1, true)", [c.tenant]);
        const { rows } = await produtor.query<{ reply_id: string }>(SQL_INSERIR_COM_MEDIA, [
          c.tenant,
          chave,
          c.contacto,
          c.conversa,
          "whatsapp",
          "Pre-visualizacao. Legenda: Vestidos novos.",
          botoes,
          new Date(Date.now() - 2_000),
          media,
        ]);
        const reply = rows[0]?.reply_id ?? null;
        if (reply !== null) {
          const payload = {
            reply_id: String(reply),
            thread_id: `${c.tenant}:${c.contacto}`,
            conversation_id: c.conversa,
            contact_id: c.contacto,
            canal: "whatsapp",
          };
          await produtor.query(SQL_EMITIR, ["agent.replied", c.tenant, c.conversa, JSON.stringify(payload)]);
        }
        await produtor.query("COMMIT");
        return reply === null ? null : String(reply);
      } catch (erro) {
        await produtor.query("ROLLBACK");
        throw erro;
      }
    }

    /** A Meta pelo HTTP do servidor falso: o cliente da Graph de verdade, com o carregamento. */
    async function comAGraphAEscuta<T>(trabalho: (efeito: ReturnType<typeof efeitoDoOutbound>, sto: StorageProvider) => Promise<T>): Promise<T> {
      const { base, fechar } = await graph.ouvir();
      const { storage: sto } = criarStorageFake();
      try {
        const efeito = efeitoDoOutbound(
          envioPeloSaida({
            tomar: async () => envios.connect(),
            devolver: (l, erro) => (l as pg.PoolClient).release(erro instanceof Error ? erro : undefined),
            meta: async () => new ClienteDaGraph({ token: "ensaio", base }),
            destinatario: async (): Promise<Destinatario> => ({ bsuid: "AO.ENSAIOENSAIOENSAIO0246", telefone: null }),
          }),
          { aoTratar: (d) => desfechos.push(d), lerArte: arteDoSto(sto) },
        );
        return await trabalho(efeito, sto);
      } finally {
        await fechar();
      }
    }

    async function guardarArte(sto: StorageProvider, tenant: string, classe = "arte"): Promise<string> {
      const chave = novaChave({ tenantId: tenant }, classe);
      await sto.put({ tenantId: tenant }, chave, JPEG, {
        contentType: "image/jpeg",
        classe,
        retainUntil: new Date(Date.now() + 86_400_000),
      });
      return chave;
    }

    it("aprovação → pré-visualização com imagem: 1 carregamento, a imagem e o texto, e a reentrega 3× continua a dar 1", async () => {
      const c = await conversaNova("resposta-imagem");
      await comAGraphAEscuta(async (efeito, sto) => {
        const arte = await guardarArte(sto, c.tenant);
        const reply = await turnoComImagem(c, "wamid.img:0", arte);
        const [envelope] = await envelopes(c.tenant);
        assert.equal(envelope!.payload["reply_id"], reply);
        assert.equal(JSON.stringify(envelope!.payload).includes(arte), false, "a chave da arte nao vai no evento");
        const antes = { envios: graph.envios, carregamentos: graph.carregamentos };
        const correr = () => processar({ bd: consumo, consumer: CONSUMIDOR_DO_OUTBOUND, envelope: envelope!, exigeOrdem: false, tentativa: 1 }, efeito);
        assert.equal((await correr()).desfecho, "aplicado");
        for (let i = 0; i < 3; i += 1) assert.equal((await correr()).desfecho, "duplicado");
        assert.equal(graph.carregamentos - antes.carregamentos, 1, "um carregamento na Meta");
        assert.equal(graph.envios - antes.envios, 2, "a imagem e o texto, uma vez cada");
        assert.deepEqual(await enviadas(c.tenant), ["wamid.img:0", "wamid.img:0:imagem"]);
        assert.equal(await entregue(reply!), true);
        // O JPEG chegou à Meta tal e qual (sem o recodificar: o KAM-122 já o deu sem EXIF).
        const carregado = graph.registo.filter((r) => r.pedido.caminho.endsWith("/media")).at(-1)!;
        const id = (carregado.resposta.corpo as { id: string }).id;
        assert.ok(Buffer.from(graph.midia(id)!.bytes).includes(Buffer.from(JPEG)));
        // E a imagem foi pelo `id`, antes do texto.
        const mensagens = graph.registo.filter((r) => r.pedido.caminho.endsWith("/messages")).slice(-2);
        assert.deepEqual(mensagens[0]!.pedido.corpo?.["image"], { id });
        assert.equal(mensagens[1]!.pedido.corpo?.["type"], "text");
      });
    });

    it("a fotografia de um produto com botões é uma só mensagem, com a imagem no cabeçalho (KAM-362)", async () => {
      const c = await conversaNova("resposta-foto-do-produto");
      const botoes = JSON.stringify([{ id: "art:outro", titulo: "Outro produto" }]);
      await comAGraphAEscuta(async (efeito, sto) => {
        const foto = await guardarArte(sto, c.tenant, "produto");
        const reply = await turnoComImagem(c, "wamid.foto:0", foto, botoes);
        const [envelope] = await envelopes(c.tenant);
        const antes = { envios: graph.envios, carregamentos: graph.carregamentos };
        const correr = () => processar({ bd: consumo, consumer: CONSUMIDOR_DO_OUTBOUND, envelope: envelope!, exigeOrdem: false, tentativa: 1 }, efeito);
        assert.equal((await correr()).desfecho, "aplicado");
        assert.equal((await correr()).desfecho, "duplicado");
        assert.equal(graph.carregamentos - antes.carregamentos, 1);
        assert.equal(graph.envios - antes.envios, 1, "a imagem e o texto numa mensagem");
        assert.deepEqual(await enviadas(c.tenant), ["wamid.foto:0"]);
        assert.equal(await entregue(reply!), true);
        const carregado = graph.registo.filter((r) => r.pedido.caminho.endsWith("/media")).at(-1)!;
        const enviada = graph.registo.filter((r) => r.pedido.caminho.endsWith("/messages")).at(-1)!;
        const interactivo = enviada.pedido.corpo?.["interactive"] as { header?: unknown };
        assert.deepEqual(interactivo.header, { type: "image", image: { id: (carregado.resposta.corpo as { id: string }).id } });
      });
    });

    it("uma chave de outro tenant na linha: a base recusa-a, e nada chega à Meta", async () => {
      const a = await conversaNova("resposta-imagem-a");
      const b = await conversaNova("resposta-imagem-b");
      await comAGraphAEscuta(async (_efeito, sto) => {
        const deB = await guardarArte(sto, b.tenant);
        const antes = { envios: graph.envios, carregamentos: graph.carregamentos };
        await assert.rejects(turnoComImagem(a, "wamid.alheia:0", deB), (erro: { code?: string }) => erro.code === "23514");
        assert.deepEqual(await envelopes(a.tenant), []);
        assert.equal(graph.carregamentos - antes.carregamentos, 0);
        assert.equal(graph.envios - antes.envios, 0);
      });
    });

    it("fora da janela do dono: 0 carregamentos e 0 envios, e a resposta não se marca", async () => {
      const c = await conversaNova("resposta-imagem-janela");
      // Os dois tempos andam juntos (`conversations_janela_ck`): a janela abriu há 25 h e fechou há 1 h.
      await admin.query(
        "UPDATE platform.conversations SET last_inbound_at = now() - interval '25 hours', " +
          "window_expires_at = now() - interval '1 hour' WHERE id = $1",
        [c.conversa],
      );
      await comAGraphAEscuta(async (efeito, sto) => {
        const arte = await guardarArte(sto, c.tenant);
        const reply = await turnoComImagem(c, "wamid.fora:0", arte);
        const [envelope] = await envelopes(c.tenant);
        const antes = { envios: graph.envios, carregamentos: graph.carregamentos };
        await processar({ bd: consumo, consumer: CONSUMIDOR_DO_OUTBOUND, envelope: envelope!, exigeOrdem: false, tentativa: 1 }, efeito);
        assert.equal(graph.carregamentos - antes.carregamentos, 0);
        assert.equal(graph.envios - antes.envios, 0);
        assert.equal(await entregue(reply!), false);
      });
    });
  });

  describe("a lista do P13 pela Meta (KAM-375)", () => {
    const LINHAS = [
      { id: "opt:SKU-100", titulo: "Camisa Azul", descricao: "preço sob consulta" },
      { id: "opt:SKU-200", titulo: "Vestido" },
    ];

    it("a linha com lista sai como mensagem de lista, uma vez, e a reentrega 3× continua a dar 1", async () => {
      const c = await conversaNova("resposta-lista");
      await produtor.query("BEGIN");
      let reply: string;
      try {
        await produtor.query("SELECT set_config('app.tenant_id', $1, true)", [c.tenant]);
        const { rows } = await produtor.query<{ reply_id: string }>(SQL_INSERIR_COM_LISTA, [
          c.tenant, "wamid.lista:0", c.contacto, c.conversa, "whatsapp", "Escolha uma opção.", "[]",
          new Date(Date.now() - 2_000), JSON.stringify(LINHAS), "Ver opções",
        ]);
        reply = String(rows[0]!.reply_id);
        const payload = {
          reply_id: reply,
          thread_id: `${c.tenant}:${c.contacto}`,
          conversation_id: c.conversa,
          contact_id: c.contacto,
          canal: "whatsapp",
        };
        await produtor.query(SQL_EMITIR, ["agent.replied", c.tenant, c.conversa, JSON.stringify(payload)]);
        await produtor.query("COMMIT");
      } catch (erro) {
        await produtor.query("ROLLBACK");
        throw erro;
      }
      const [envelope] = await envelopes(c.tenant);
      assert.equal(JSON.stringify(envelope!.payload).includes("opt:SKU-100"), false, "as linhas nao vao no evento");
      const { base, fechar } = await graph.ouvir();
      try {
        const efeito = efeitoDoOutbound(
          envioPeloSaida({
            tomar: async () => envios.connect(),
            devolver: (l, erro) => (l as pg.PoolClient).release(erro instanceof Error ? erro : undefined),
            meta: async () => new ClienteDaGraph({ token: "ensaio", base }),
            destinatario: async (): Promise<Destinatario> => ({ bsuid: "AO.ENSAIOENSAIOENSAIO0375", telefone: null }),
          }),
        );
        const antes = graph.envios;
        const correr = () => processar({ bd: consumo, consumer: CONSUMIDOR_DO_OUTBOUND, envelope: envelope!, exigeOrdem: false, tentativa: 1 }, efeito);
        assert.equal((await correr()).desfecho, "aplicado");
        for (let i = 0; i < 3; i += 1) assert.equal((await correr()).desfecho, "duplicado");
        assert.equal(graph.envios - antes, 1, "uma mensagem, contada pelo servidor falso");
      } finally {
        await fechar();
      }
      const enviada = graph.registo.filter((r) => r.pedido.caminho.endsWith("/messages")).at(-1)!;
      const interactivo = enviada.pedido.corpo?.["interactive"] as {
        type: string;
        action: { button: string; sections: { rows: Record<string, string>[] }[] };
      };
      assert.equal(interactivo.type, "list");
      assert.equal(interactivo.action.button, "Ver opções");
      assert.deepEqual(interactivo.action.sections[0]!.rows, [
        { id: "opt:SKU-100", title: "Camisa Azul", description: "preço sob consulta" },
        { id: "opt:SKU-200", title: "Vestido" },
      ]);
      assert.equal(await entregue(reply), true);
    });
  });

  describe("o envio tem fim (KAM-462)", () => {
    /** Os limites de produção, com a espera por uma tranca encurtada para o ensaio. */
    const CURTO = { lock_timeout: 600 } as const;

    /** Sem a mensagem do PostgreSQL: a prova por mutação lê-a como falha da infra-estrutura. */
    const falhou = () => "falhou";

    /** Um processo do consumidor `outbound`, com as suas ligações e o seu cliente da Meta. */
    async function processo(o: {
      readonly limites?: boolean;
      readonly esperasMs?: readonly number[];
      readonly curto?: Readonly<Record<string, number>>;
      readonly aoChamarAMeta: () => Promise<Awaited<ReturnType<ClienteDaMeta["enviar"]>> | void>;
    }) {
      const comLimites = o.limites !== false;
      const curto = o.curto ?? CURTO;
      const abrir = () => ligar("app", comLimites ? { ...LIMITES_DO_CONSUMO, ...curto } : {});
      const conjunto = poolDe("app", 2, comLimites ? { ...LIMITES_DO_ENVIO, ...curto } : {});
      conjunto.on("error", () => {});
      const tomar = async () => conjunto.connect();
      const devolver = (l: unknown, erro?: unknown) =>
        (l as pg.PoolClient).release(erro instanceof Error ? erro : undefined);
      let guardadas = 0;
      const marcas = new MarcasPorGravar({
        tomar,
        devolver,
        aoGuardar: () => {
          guardadas += 1;
        },
        // Por omissão, sem relógio: é a reentrega que tem de a gravar.
        esperasMs: o.esperasMs ?? [],
      });
      let chamadas = 0;
      const vistos: DesfechoDaResposta[] = [];
      const efeito = efeitoDoOutbound(
        envioPeloSaida({
          tomar,
          devolver,
          meta: async () => ({
            enviar: async () => {
              chamadas += 1;
              const wamid = `wamid.KAM462${randomUUID()}`;
              return (await o.aoChamarAMeta()) ?? { ok: true as const, wamid };
            },
          }),
          destinatario: async (): Promise<Destinatario> => ({ bsuid: "AO.ENSAIOENSAIOENSAIO0462", telefone: null }),
          ...(comLimites ? { marcas, esperaPelaConversaMs: ESPERA_PELA_CONVERSA_MS } : {}),
        }),
        { aoTratar: (d) => vistos.push(d) },
      );
      let bd = await abrir();
      bd.on("error", () => {});
      return {
        marcas,
        vistos,
        chamadas: () => chamadas,
        guardadas: () => guardadas,
        pid: async () => (await bd.query<{ pid: number }>("SELECT pg_backend_pid() AS pid")).rows[0]!.pid,
        consumir: (envelope: Envelope, tentativa = 1) =>
          processar({ bd, consumer: CONSUMIDOR_DO_OUTBOUND, envelope, exigeOrdem: false, tentativa }, efeito),
        religar: async () => {
          await bd.end().catch(() => {});
          bd = await abrir();
          bd.on("error", () => {});
        },
        fechar: async () => {
          for (const largar of [...porLargar]) await largar();
          await marcas.fechar();
          await Promise.allSettled([bd.end(), conjunto.end()]);
        },
      };
    }

    async function linhas(tenant: string) {
      const { rows } = await admin.query<{ chave: string; state: string; wamid: string | null }>(
        "SELECT idempotency_key AS chave, state, wamid FROM platform.outbound_messages WHERE tenant_id = $1 ORDER BY 1",
        [tenant],
      );
      return rows;
    }

    /** As trancas por largar: um ensaio que falhe a meio não pode deixar o processo preso. */
    const porLargar = new Set<() => Promise<void>>();

    /** Uma transacção de administrador que tranca a linha do envio até se largar. */
    async function trancarOEnvio(tenant: string) {
      const dono = await ligar("admin", { lock_timeout: 2_000 });
      const largar = async () => {
        if (!porLargar.delete(largar)) return;
        await dono.query("ROLLBACK");
        await dono.end();
      };
      porLargar.add(largar);
      await dono.query("BEGIN");
      const { rowCount } = await dono.query(
        "SELECT 1 FROM platform.outbound_messages WHERE tenant_id = $1 FOR UPDATE",
        [tenant],
      );
      assert.equal(rowCount, 1, "a linha do envio nasce antes da chamada a Meta");
      return largar;
    }

    /** A limpeza de 2026-12-24: apaga o envio e fica à espera da resposta, que o consumo tranca. */
    async function limpezaAMeio(tenant: string) {
      const dono = await ligar("admin");
      const { rows } = await dono.query<{ pid: number }>("SELECT pg_backend_pid() AS pid");
      await dono.query("BEGIN");
      await dono.query("DELETE FROM platform.outbound_messages WHERE tenant_id = $1", [tenant]);
      const fim = dono
        .query("DELETE FROM platform.agent_replies WHERE tenant_id = $1", [tenant])
        .then(() => dono.query("COMMIT"))
        .then(
          () => "apagou",
          () => "cortada",
        )
        .finally(() => dono.end());
      return { pid: rows[0]!.pid, fim };
    }

    for (const limites of [true, false]) {
      it(
        limites
          ? "**o ciclo de 2026-12-24 solta-se sozinho**, com uma só mensagem"
          : "e **sem os limites fica parado** até alguém cortar a limpeza (o controlo)",
        async () => {
          const c = await conversaNova(`ciclo-${String(limites)}`);
          await turno(c, "wamid.ciclo:0");
          const [envelope] = await envelopes(c.tenant);
          let limpeza: Awaited<ReturnType<typeof limpezaAMeio>> | undefined;
          const p = await processo({
            limites,
            aoChamarAMeta: async () => {
              limpeza = await limpezaAMeio(c.tenant);
            },
          });
          try {
            const consumo = p.consumir(envelope!).then((r) => r.desfecho, falhou);
            const parado = new Promise<string>((r) => setTimeout(() => r("parado"), 4_000));
            assert.equal(await Promise.race([consumo, parado]), limites ? "aplicado" : "parado");
            if (!limites) await admin.query("SELECT pg_cancel_backend($1)", [limpeza!.pid]);
            assert.equal(await consumo, "aplicado");
            assert.equal(await limpeza!.fim, limites ? "apagou" : "cortada");
            assert.equal(p.chamadas(), 1, "uma mensagem");
          } finally {
            await p.fechar();
          }
        },
      );
    }

    it("a resposta trancada por outro volta à fila, a seguinte é tratada, e depois sai uma vez", async () => {
      const presa = await conversaNova("presa");
      const livre = await conversaNova("livre");
      const reply = await turno(presa, "wamid.presa:0");
      await turno(livre, "wamid.livre:0");
      const [daPresa] = await envelopes(presa.tenant);
      const [daLivre] = await envelopes(livre.tenant);
      const p = await processo({ aoChamarAMeta: async () => {} });
      const dono = await ligar("admin");
      try {
        await dono.query("BEGIN");
        await dono.query("SELECT 1 FROM platform.agent_replies WHERE reply_id = $1 FOR UPDATE", [reply]);
        await assert.rejects(p.consumir(daPresa!), { code: "55P03" });
        assert.equal((await p.consumir(daLivre!)).desfecho, "aplicado", "a mesma ligação serve a seguinte");
        assert.equal(p.chamadas(), 1);
        await dono.query("ROLLBACK");
        assert.equal((await p.consumir(daPresa!, 2)).desfecho, "aplicado");
        assert.equal(p.chamadas(), 2);
        assert.equal(await entregue(reply!), true);
      } finally {
        await dono.end();
        await p.fechar();
      }
    });

    it("**o limite cai depois de a Meta aceitar e o consumo também se perde: uma só mensagem**", async () => {
      const c = await conversaNova("aceite");
      const reply = await turno(c, "wamid.aceite:0");
      const [envelope] = await envelopes(c.tenant);
      let largar: (() => Promise<void>) | undefined;
      const p = await processo({
        aoChamarAMeta: async () => {
          if (largar !== undefined) return;
          largar = await trancarOEnvio(c.tenant);
          await admin.query("SELECT pg_terminate_backend($1)", [pid]);
        },
      });
      const pid = await p.pid();
      try {
        await assert.rejects(p.consumir(envelope!));
        assert.equal(p.guardadas(), 1);
        assert.deepEqual((await linhas(c.tenant)).map((l) => [l.state, l.wamid]), [["queued", null]]);
        // A reentrega com a linha ainda trancada: não sabe, e por isso não envia.
        await p.religar();
        await assert.rejects(p.consumir(envelope!, 2), { code: "55P03" });
        assert.equal(p.chamadas(), 1);
        await largar!();
        assert.equal((await p.consumir(envelope!, 3)).desfecho, "aplicado");
        assert.equal(p.chamadas(), 1, "uma chamada a Meta nas três entregas");
        const [linha, ...resto] = await linhas(c.tenant);
        assert.deepEqual(resto, [], "sem a chave do reenvio");
        assert.equal(linha!.state, "sent");
        assert.match(linha!.wamid ?? "", /^wamid\.KAM462/);
        assert.deepEqual(p.vistos, ["repetida"]);
        assert.equal(await entregue(reply!), true);
        assert.equal(p.marcas.total, 0);
      } finally {
        await p.fechar();
      }
    });

    it("o mesmo com uma falha ambígua da Meta: não se reenvia o que pode ter saído", async () => {
      const c = await conversaNova("ambigua");
      await turno(c, "wamid.ambigua:0");
      const [envelope] = await envelopes(c.tenant);
      let largar: (() => Promise<void>) | undefined;
      const p = await processo({
        aoChamarAMeta: async () => {
          if (largar !== undefined) return;
          largar = await trancarOEnvio(c.tenant);
          await admin.query("SELECT pg_terminate_backend($1)", [pid]);
          return { ok: false, codigo: -1, estadoHttp: 0, esperar: null };
        },
      });
      const pid = await p.pid();
      try {
        await assert.rejects(p.consumir(envelope!));
        await largar!();
        await p.religar();
        assert.equal((await p.consumir(envelope!, 2)).desfecho, "aplicado");
        assert.equal(p.chamadas(), 1);
        assert.deepEqual(p.vistos, ["falhou", "repetida_sem_envio"]);
      } finally {
        await p.fechar();
      }
    });

    it("e uma recusa que se sabe não ter saído continua a reenviar-se uma vez", async () => {
      const c = await conversaNova("recusada");
      const reply = await turno(c, "wamid.recusada:0");
      const [envelope] = await envelopes(c.tenant);
      let largar: (() => Promise<void>) | undefined;
      const p = await processo({
        aoChamarAMeta: async () => {
          if (largar !== undefined) return;
          largar = await trancarOEnvio(c.tenant);
          return { ok: false, codigo: 131000, estadoHttp: 500, esperar: null };
        },
      });
      try {
        assert.deepEqual(await p.consumir(envelope!).catch(falhou), { desfecho: "adiado", adiamento: ESPERA_DO_REENVIO_S });
        await largar!();
        assert.equal((await p.consumir(envelope!, 2)).desfecho, "aplicado");
        assert.deepEqual(
          (await linhas(c.tenant)).map((l) => [l.chave, l.state]),
          [["wamid.recusada:0", "failed"], ["wamid.recusada:0:reenvio", "sent"]],
        );
        assert.equal(await entregue(reply!), true);
      } finally {
        await p.fechar();
      }
    });

    it("com o consumo confirmado, a marca grava-se sozinha quando a tranca se larga", async () => {
      const c = await conversaNova("relogio");
      await turno(c, "wamid.relogio:0");
      const [envelope] = await envelopes(c.tenant);
      let largar: (() => Promise<void>) | undefined;
      const p = await processo({
        esperasMs: [50, 50, 200, 200, 200, 200],
        aoChamarAMeta: async () => {
          largar = await trancarOEnvio(c.tenant);
        },
      });
      try {
        assert.equal(await p.consumir(envelope!).then((r) => r.desfecho, falhou), "aplicado");
        assert.deepEqual(p.vistos, ["enviada"]);
        assert.equal(p.marcas.total, 1);
        await largar!();
        const fim = Date.now() + 5_000;
        while (p.marcas.total > 0 && Date.now() < fim) await new Promise((r) => setTimeout(r, 25));
        const [linha] = await linhas(c.tenant);
        assert.equal(linha!.state, "sent");
        assert.match(linha!.wamid ?? "", /^wamid\.KAM462/);
      } finally {
        await p.fechar();
      }
    });

    it("um turno do AGR mais longo do que o limite das trancas não faz falhar o envio", async () => {
      const c = await conversaNova("turno-longo");
      const reply = await turno(c, "wamid.longo:0");
      const [envelope] = await envelopes(c.tenant);
      const p = await processo({ aoChamarAMeta: async () => {} });
      const agr = await ligar("admin");
      try {
        // A tranca do `trancas.py`: a mesma chave, de sessão, o turno inteiro.
        await agr.query(SQL_TRANCAR_CONVERSA.replace("pg_advisory_xact_lock", "pg_advisory_lock"), [
          c.tenant,
          c.contacto,
        ]);
        const envio = p.consumir(envelope!).then((r) => r.desfecho, falhou);
        await new Promise((r) => setTimeout(r, CURTO.lock_timeout * 3));
        assert.equal(p.chamadas(), 0, "o envio espera pelo turno");
        await agr.query("SELECT pg_advisory_unlock_all()");
        assert.equal(await envio, "aplicado", "à primeira");
        assert.equal(p.chamadas(), 1);
        assert.equal(await entregue(reply!), true);
      } finally {
        await agr.end();
        await p.fechar();
      }
    });

    it("**a Meta mais lenta do que os limites da base não é cortada**: sai uma vez, e o consumo confirma", async () => {
      const c = await conversaNova("meta-lenta");
      const reply = await turno(c, "wamid.lenta:0");
      const [envelope] = await envelopes(c.tenant);
      const p = await processo({
        curto: { lock_timeout: 300, statement_timeout: 600 },
        aoChamarAMeta: async () => new Promise((r) => setTimeout(r, 2_000)),
      });
      try {
        assert.equal((await p.consumir(envelope!)).desfecho, "aplicado");
        assert.equal(p.chamadas(), 1);
        assert.equal(p.guardadas(), 0);
        assert.equal(await entregue(reply!), true);
      } finally {
        await p.fechar();
      }
    });

    it("um débito da Meta com espera longa larga a fila, e a resposta sai uma vez depois dela", async () => {
      const c = await conversaNova("debito-longo");
      const reply = await turno(c, "wamid.debito:0");
      const [envelope] = await envelopes(c.tenant);
      let recusou = false;
      const p = await processo({
        aoChamarAMeta: async () => {
          if (recusou) return;
          recusou = true;
          return { ok: false, codigo: 130429, estadoHttp: 429, esperar: 61 };
        },
      });
      try {
        assert.deepEqual(await p.consumir(envelope!), { desfecho: "adiado", adiamento: 61 });
        assert.equal(p.chamadas(), 1, "não insiste dentro do tempo que a Meta pediu");
        assert.equal((await p.consumir(envelope!, 2)).desfecho, "aplicado");
        assert.deepEqual(p.vistos, ["reenviada"]);
        assert.equal(await entregue(reply!), true);
      } finally {
        await p.fechar();
      }
    });

    it("o prazo da conversa vale só para a tranca dela", async () => {
      const c = await conversaNova("prazo");
      const reposto: string[] = [];
      const conjunto = poolDe("app", 1, { ...LIMITES_DO_ENVIO, ...CURTO });
      try {
        const enviar = envioPeloSaida({
          tomar: async () => {
            const l = await conjunto.connect();
            const original = l.query.bind(l) as (sql: string, v?: readonly unknown[]) => Promise<{ rows: unknown[] }>;
            return {
              query: async (sql: string, v?: readonly unknown[]) => {
                const r = await original(sql, v);
                if (sql.startsWith("SET LOCAL statement_timeout")) {
                  const { rows } = await original(
                    "SELECT current_setting('lock_timeout') || ' ' || current_setting('statement_timeout') AS v",
                  );
                  reposto.push((rows[0] as { v: string }).v);
                }
                return r as never;
              },
              release: () => l.release(),
            } as never;
          },
          devolver: (l) => (l as unknown as { release(): void }).release(),
          meta: async () => ({ enviar: async () => ({ ok: true, wamid: `wamid.${randomUUID()}` }) }),
          destinatario: async () => ({ bsuid: "AO.ENSAIOENSAIOENSAIO0462", telefone: null }),
          esperaPelaConversaMs: ESPERA_PELA_CONVERSA_MS,
        });
        const canal = (
          await admin.query<{ id: string; numero: string }>(
            "SELECT id::text AS id, phone_number_id AS numero FROM platform.tenant_channels WHERE tenant_id = $1",
            [c.tenant],
          )
        ).rows[0]!;
        const r = await enviar({
          tenantId: c.tenant,
          channelId: canal.id,
          contactId: c.contacto,
          conversationId: c.conversa,
          phoneNumberId: canal.numero,
          idempotencyKey: "wamid.prazo:0",
          corpo: { tipo: "texto", texto: "ola" },
          doBot: true,
          turnoIniciadoEm: new Date(),
        });
        assert.equal(r.ok, true);
        assert.deepEqual(reposto, ["600ms 15s"]);
      } finally {
        await conjunto.end();
      }
    });
  });
});
