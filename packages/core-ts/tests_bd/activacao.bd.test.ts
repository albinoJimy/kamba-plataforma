/**
 * A activação no processo de lote contra a base (KAM-202, critérios 1 e 2).
 *
 * Corre a montagem **real** do lote (`montarProcesso` do
 * `services/onboarding-web/src/lote/processo.ts`, com os dois conjuntos) e o
 * adaptador real da página do dono (`testeDaActivacao`, sobre o `kamba_app`):
 *
 * ```text
 * catalogo minimo   cinco publicados e permitidos: o lote grava o gate e o caso
 *                   sai de aguarda_catalogo
 * a pagina          abre a tentativa pela ligacao da aplicacao
 * o teste           o «teste» de um corpo de webhook da o sinal (explosao), o CHR
 *                   grava-o com as instrucoes dele, e com a resposta, a entrega e
 *                   o consentimento o lote fecha ok, marca o e2e e o is_test, e o
 *                   activar e chamado — e recusa, porque falta a ligacao da Meta
 * os sinais         o lote escreve o dpa pelos aceites e o consentimento pelo aviso
 *                   em vigor, e liga o canal na transaccao da activacao (KAM-547)
 * sem entrega       depois da janela, o lote fecha `falhou` com `sem_entrega`
 * o go-live         com o caso levado pela sequencia do KAM-092 ate aos seis gates
 *                   verdes, `prod` nao activa e diz o que falta, `staging` avisa
 *                   e activa (KAM-442)
 * ```
 *
 * **O que não se mede aqui, e onde se mede.** A sequência do KAM-092 em
 * `db/tests/test_eventos_do_tenant.py`; cada falta do go-live, uma a uma, em
 * `tests/activacao.test.ts` e `tests/golive.test.ts`. O `delivered_at` e o `consent_event` são
 * semeados pelo administrador: em produção, hoje, ninguém os escreve (credor no
 * bloco do KAM-202), e é por isso que o observador falha fechado.
 */

import assert from "node:assert/strict";
import { randomBytes, randomInt, randomUUID } from "node:crypto";
import { after, before, describe, it } from "node:test";

import pg from "pg";

import { readFileSync } from "node:fs";

import { Gerador, estado as estadoDoSimulador, interlocutorDe } from "@kamba/meta-sim";

import { aceitarVigentes, BASE_DESCARTAVEL, criarCanal, ligar } from "./apoio.ts";
import { GATES_DE_ACTIVACAO, ObservadorSql, SinaisSql, SQL_ACTIVACAO_PARADA, type MapaDeTratamentos } from "../src/activacao/index.ts";
import { ResolvedorDeCanal, SQL_ABRIR_CONVERSA, SQL_MARCAR_TESTE_RECEBIDO, SQL_TESTE_ABERTO } from "../src/chr/index.ts";
import { ConsentGate, resumoDoTexto } from "../src/consentimento/index.ts";
import { sha256Hex, tratarCorpo, type Encaminhador } from "../src/entrada/index.ts";
import { explodir } from "../src/entrada/explosao.ts";
import { estagioDosStatuses } from "../src/outbound/index.ts";
import { conteudoSha256, politicaCorrente } from "../src/screening/index.ts";
import { SQL_GUARDAR_CONTA } from "../src/hnd/consultas.ts";
import type { ConjuntoSql } from "../src/revisao/index.ts";
import type { CofreDaLigacao } from "../src/secrets/index.ts";
import { comTenant } from "../src/tenant_guard/index.ts";
import { efeitosDoLote, montarProcesso } from "../../../services/onboarding-web/src/lote/processo.ts";
import { goLiveDoPainel, testeDaActivacao } from "../../../services/onboarding-web/src/painel/teste.ts";

const T = new Date("2026-11-20T10:00:00.000Z");
const LOJA = "Loja Kamba de Ensaio";
const CATEGORIA = "moda";
const NOMES = ["Camisola azul", "Saia de linho", "Vestido curto", "Casaco longo", "Blusa branca"];

function exigir(nome: string): string {
  const valor = process.env[nome] ?? "";
  if (valor === "") throw new Error(`a variável de ambiente ${nome} não está definida`);
  return valor;
}

function conjunto(papel: "batch" | "app"): pg.Pool {
  const base = exigir("KAMBA_DB_NAME");
  if (base !== BASE_DESCARTAVEL) throw new Error(`KAMBA_DB_NAME não é ${BASE_DESCARTAVEL}`);
  return new pg.Pool({
    host: process.env.KAMBA_DB_HOST ?? "127.0.0.1",
    port: Number(process.env.KAMBA_DB_PORT ?? "5432"),
    database: base,
    user: papel === "batch" ? "kamba_batch" : "kamba_app",
    password: exigir(papel === "batch" ? "KAMBA_SECRET_DB_BATCH_PASSWORD" : "KAMBA_SECRET_DB_APP_PASSWORD"),
    application_name: `kamba-activacao-teste:${papel}`,
    max: 6,
  });
}

let admin: pg.Client;
let lote: pg.Pool;
let app: pg.Pool;
let agora = T;
const relogio = (): Date => agora;
const tenants: string[] = [];

/** Os ensaios dizem o mapa: com o da imagem, a primeira aprovação verdadeira partia-os. */
const POR_APROVAR: MapaDeTratamentos = { aprovada: null, viva: "1.0+0123456789ab" };

function processo(ambiente?: string, mapa: MapaDeTratamentos = POR_APROVAR, atendimento?: Pick<CofreDaLigacao, "ler">) {
  return montarProcesso({
    lote: lote as unknown as ConjuntoSql,
    app: app as unknown as ConjuntoSql,
    efeitos: efeitosDoLote(lote as unknown as ConjuntoSql, { carenciaMs: 0 }),
    log: { warn: () => {} },
    relogio,
    ambiente,
    mapa,
    ...(atendimento === undefined ? {} : { atendimento }),
  });
}

/** A conta do atendimento da loja, e um cofre com os três segredos dela (KAM-448). */
async function comAtendimento(tenant: string): Promise<Pick<CofreDaLigacao, "ler">> {
  const numero = randomInt(1, 2 ** 31);
  await admin.query(SQL_GUARDAR_CONTA, [
    tenant, "chatwoot", numero, numero, numero, numero, `chatwoot_bot_token/${tenant}`, `chatwoot_user_token/${tenant}`,
  ]);
  return { ler: async (refs) => new Map(refs.map((ref) => [ref, "valor-de-ensaio"])) };
}

/** Um caso na `fase`, com o tenant que o KAM-092 já teria provisionado. */
async function caso(fase: string): Promise<[string, string]> {
  const r = await admin.query<{ id: string; tenant_id: string }>(
    `INSERT INTO platform.onboarding_case
       (fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac)
     VALUES ($1, 'convite', 'Loja de ensaio', $2, $3, $4, $3, $5)
     RETURNING id::text AS id, tenant_id::text AS tenant_id`,
    [fase, CATEGORIA, randomBytes(40), randomBytes(32), randomBytes(32)],
  );
  const [onb, tenant] = [r.rows[0]!.id, r.rows[0]!.tenant_id];
  await admin.query("INSERT INTO platform.tenants (id, tipo, nome) VALUES ($1, 'pme', $2)", [tenant, LOJA]);
  tenants.push(tenant);
  return [onb, tenant];
}

/** A ingestão de uma fotografia que o dono confirmou (KAM-049). */
async function ingestaoPublicada(tenant: string, sku: string): Promise<void> {
  const ingestao = await admin.query<{ id: string }>(
    `INSERT INTO platform.catalog_ingestions (tenant_id, media_ref, estado, extraido, sku)
     VALUES ($1, $2, 'rascunho', $3, $4) RETURNING id`,
    [tenant, `t/${tenant}/catalogo/2026/11/${randomUUID()}`, JSON.stringify({ categoria: { valor: "roupa" } }), sku],
  );
  await admin.query(
    `UPDATE platform.catalog_ingestions SET estado = 'publicada', confirmado_at = now(),
       confirmado_por = 'mensagem de ensaio' WHERE id = $1`,
    [ingestao.rows[0]!.id],
  );
}

/**
 * Cinco produtos publicados, confirmados pelo dono e com a decisão `permitida` do conteúdo de agora.
 *
 * De `ficheiro` ficam como a importação por CSV os deixa (KAM-390): a categoria na oferta e nenhuma ingestão.
 */
async function catalogo(tenant: string, origem: "fotografia" | "ficheiro" = "fotografia"): Promise<void> {
  const versao = politicaCorrente().versao;
  await admin.query(
    `INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras,
       versao_politica, origem, conteudo_sha256)
     VALUES ($1, 'categoria', $2, 'permitida', ARRAY[]::text[], $3, 'regra', $4)`,
    [tenant, CATEGORIA, versao, randomBytes(32)],
  );
  for (const [i, nome] of NOMES.entries()) {
    const sku = `sku-${String.fromCharCode(97 + i)}`;
    // Pelo administrador, que e o dono da tabela: as sementes ficam de fora do
    // *trigger* da publicacao segura (ver a revisao).
    await admin.query(
      `INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, estado, categoria)
       VALUES ($1, $2, $3, 'fixo', 100000, 'publicado', $4)`,
      [tenant, sku, nome, origem === "ficheiro" ? "moda" : null],
    );
    if (origem === "fotografia") await ingestaoPublicada(tenant, sku);
    await admin.query(
      `INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras,
         versao_politica, origem, conteudo_sha256)
       VALUES ($1, 'produto', $2, 'permitida', ARRAY[]::text[], $3, 'regra', $4)`,
      [tenant, sku, versao, Buffer.from(conteudoSha256({ categoria_declarada: CATEGORIA, textos: [nome] }))],
    );
  }
}

/** O corpo da Meta de um «teste», como o simulador o manda. */
function corpoDoTeste(phoneNumberId: string): unknown {
  return {
    object: "whatsapp_business_account",
    entry: [
      {
        id: "999000000000021",
        changes: [
          {
            field: "messages",
            value: {
              messaging_product: "whatsapp",
              metadata: { display_phone_number: "244 999 000 000", phone_number_id: phoneNumberId },
              messages: [
                { id: `wamid.HBgLOTk5.${randomUUID()}`, from: "244 999 000 777", timestamp: "1763632800", type: "text", text: { body: "Teste" } },
              ],
            },
          },
        ],
      },
    ],
  };
}

/**
 * O «teste» a entrar: a explosão dá o sinal, e o CHR abre a conversa e grava o
 * instante com as instruções dele, pela ligação da aplicação. Devolve a conversa
 * e o contacto.
 */
async function chegaOTeste(tenant: string, em: Date): Promise<{ conversa: string; contacto: string }> {
  const canal = await criarCanal(admin, tenant);
  const { eventos } = explodir(corpoDoTeste(canal.phoneNumberId), "c".repeat(64));
  assert.equal(eventos.length, 1);
  assert.equal(eventos[0]!.eTeste, true, "o corpo do teste da o sinal");
  const contacto = (
    await admin.query<{ contact_id: string }>(
      "INSERT INTO platform.contacts (tenant_id) VALUES ($1) RETURNING contact_id::text AS contact_id",
      [tenant],
    )
  ).rows[0]!.contact_id;
  const ligacao = await app.connect();
  try {
    const conversa = await comTenant(ligacao, tenant, async () => {
      const aberta = await ligacao.query<{ id: string }>(SQL_ABRIR_CONVERSA, [
        tenant,
        contacto,
        canal.id,
        em,
        new Date(em.getTime() + 86_400_000),
      ]);
      const id = aberta.rows[0]!.id;
      await ligacao.query(SQL_MARCAR_TESTE_RECEBIDO, [tenant, id, em]);
      return id;
    });
    return { conversa, contacto };
  } finally {
    ligacao.release();
  }
}

async function responde(tenant: string, contacto: string, conversa: string, em: Date, texto: string) {
  await admin.query(
    `INSERT INTO platform.agent_replies (tenant_id, chave, contact_id, conversation_id, canal, texto, criado_at)
     VALUES ($1, $2, $3, $4, 'whatsapp', $5, $6)`,
    [tenant, `r-${randomUUID()}`, contacto, conversa, texto, em],
  );
}

/** A chave da última resposta do assistente, que é a do envio dela; sem resposta, a de outra mensagem. */
async function chaveDaResposta(conversa: string): Promise<string> {
  const r = await admin.query<{ chave: string }>(
    "SELECT chave FROM platform.agent_replies WHERE conversation_id = $1 ORDER BY criado_at DESC LIMIT 1",
    [conversa],
  );
  return r.rows[0]?.chave ?? `ik-${randomUUID()}`;
}

async function entregue(tenant: string, contacto: string, conversa: string, em: Date) {
  const canal = (
    await admin.query<{ channel_id: string }>("SELECT channel_id::text AS channel_id FROM platform.conversations WHERE id = $1", [conversa])
  ).rows[0]!.channel_id;
  await admin.query(
    `INSERT INTO platform.outbound_messages (tenant_id, channel_id, contact_id, conversation_id, idempotency_key,
       kind, state, wamid, delivered_at)
     VALUES ($1, $2, $3, $4, $5, 'service', 'delivered', $6, $7)`,
    [tenant, canal, contacto, conversa, await chaveDaResposta(conversa), `wamid.HBgLOTk5.saida.${randomUUID()}`, em],
  );
}

async function consentiu(tenant: string, contacto: string, em: Date) {
  await admin.query(
    `INSERT INTO platform.consent_event (tenant_id, contact_id, purpose, text_version, accepted, canal,
       evidence_hash, registado_em)
     VALUES ($1, $2, 'atendimento', 'v1', true, 'whatsapp', $3, $4)`,
    [tenant, contacto, randomBytes(32), em],
  );
}

async function linha<T>(sql: string, valores: readonly unknown[]): Promise<T | undefined> {
  return (await admin.query(sql, valores as unknown[])).rows[0] as T | undefined;
}

// ------------------------------------------------- KAM-235: os factos em produção

const SIMULADOR = new Gerador("kam-235-bd");
const CLIENTE_DO_TESTE = interlocutorDe(SIMULADOR);
const VERSAO_DO_AVISO = "kam235-v1";

/** A apresentação do vendedor do registo, com o nome da loja: o que o AGR envia (KAM-235). */
function apresentacaoDe(loja: string): string {
  const registo = readFileSync(new URL("../../../registry/vendedor.yaml", import.meta.url), "utf8");
  return /^\s*apresentacao:\s*"([^"]+)"/m.exec(registo)![1]!.replace("{loja}", loja);
}

/** Um instante de agora, ao segundo, menos `ms`: o `delivered_at` é o `now()` da base. */
function haPouco(ms: number): Date {
  return new Date(Math.floor(Date.now() / 1000) * 1000 - ms);
}

/** A resposta que saiu e espera pelos *statuses*: a linha que o `Saida.enviar` deixa em `sent`. */
async function saiu(tenant: string, contacto: string, conversa: string): Promise<string> {
  const canal = (
    await admin.query<{ channel_id: string }>("SELECT channel_id::text AS channel_id FROM platform.conversations WHERE id = $1", [conversa])
  ).rows[0]!.channel_id;
  const wamid = `wamid.HBgLOTk5.kam235.${randomUUID()}`;
  await admin.query(
    `INSERT INTO platform.outbound_messages (tenant_id, channel_id, contact_id, conversation_id, idempotency_key,
       kind, state, wamid)
     VALUES ($1, $2, $3, $4, $5, 'service', 'sent', $6)`,
    [tenant, canal, contacto, conversa, await chaveDaResposta(conversa), wamid],
  );
  return wamid;
}

/** O canal da conversa: o `id` e o `phone_number_id`. */
async function canalDa(conversa: string): Promise<{ id: string; pnid: string }> {
  return (
    await admin.query<{ id: string; pnid: string }>(
      `SELECT c.id::text AS id, c.phone_number_id AS pnid FROM platform.conversations v
         JOIN platform.tenant_channels c ON c.id = v.channel_id WHERE v.id = $1`,
      [conversa],
    )
  ).rows[0]!;
}

/** O corpo da Meta com o estado da resposta, pelo simulador do KAM-024. */
function corpoDoEstado(phoneNumberId: string, wamid: string, e: "delivered" | "read"): unknown {
  return {
    object: "whatsapp_business_account",
    entry: [
      {
        id: "waba-kam235-ensaio",
        changes: [
          {
            field: "messages",
            value: {
              messaging_product: "whatsapp",
              metadata: { phone_number_id: phoneNumberId },
              statuses: [estadoDoSimulador(SIMULADOR, { wamid, estado: e, recipienteId: CLIENTE_DO_TESTE.waId! })],
            },
          },
        ],
      },
    ],
  };
}

/** Um `ClienteSql` que corre cada instrução numa transacção com o contexto do tenant. */
function comContexto(ligacao: pg.PoolClient, tenant: string) {
  return {
    query: <T,>(texto: string, valores?: readonly unknown[]) =>
      comTenant(ligacao, tenant, async () => {
        const r = await ligacao.query(texto, valores === undefined ? [] : [...valores]);
        return { rows: r.rows as readonly T[] };
      }),
  };
}

/**
 * O corpo a entrar como no processo de entrada do `worker-canal`: o
 * `tratarCorpo` pela ligação da aplicação, e o braço `outbound` no estágio dos
 * `statuses`, com o tenant pelo resolvedor de canal e o `Saida.ingerir` sob o
 * contexto dele. É a montagem do `entrada.ts`.
 *
 * **O resolvedor lê pelo administrador, e não pelo `kamba_resolver`**: esta
 * suite não recebe a credencial dele (`db/tests_lote/node.py`), e o papel do
 * resolvedor mede-o a `tests_chr`, com a mesma `SQL_CANAL`. O que se mede aqui é
 * o estágio e a escrita do estado como `kamba_app`, que é a ligação dele.
 */
async function entraOCorpo(corpo: unknown) {
  const ligacao = await app.connect();
  try {
    const resolvedor = new ResolvedorDeCanal(admin);
    const estagio = estagioDosStatuses({
      tenantDe: async (pnid) => (await resolvedor.resolver(pnid)).resolvido?.contexto.tenant_id ?? null,
      comTenant: (tenant, trabalho) => comTenant(ligacao, tenant, () => trabalho(ligacao)),
    });
    const desfechos: string[] = [];
    const encaminhador: Encaminhador = {
      chr: async () => assert.fail("um statuses nao vai ao CHR"),
      outbound: async (evento) => {
        desfechos.push(await estagio(evento));
      },
      ingestao: async () => {},
      gestaoDeCanal: async () => {},
    };
    const bytes = Buffer.from(JSON.stringify(corpo), "utf8");
    const r = await tratarCorpo(
      ligacao,
      { corpo: bytes.toString("base64"), recebidoEm: 0 },
      encaminhador,
      sha256Hex(new Uint8Array(bytes)),
    );
    return { ...r, desfechos };
  } finally {
    ligacao.release();
  }
}

/** O `ConsentGate` montado, sobre a ligação da aplicação: o «Continuar» do aviso. */
async function continuaNoAviso(tenant: string, contacto: string, conversa: string): Promise<boolean> {
  const ligacao = await app.connect();
  try {
    const canal = await canalDa(conversa);
    const gate = new ConsentGate({ bd: comContexto(ligacao, tenant), enviar: async () => null });
    const r = await gate.tratar({
      tenantId: tenant,
      contactId: contacto,
      conversationId: conversa,
      channelId: canal.id,
      phoneNumberId: canal.pnid,
      wamid: `wamid.HBgLOTk5.botao.${randomUUID()}`,
      hora: new Date().toISOString(),
      entrada: { tipo: "botao", id: "continuar" },
    });
    return r.registou;
  } finally {
    ligacao.release();
  }
}

describe("a activação no lote contra a base", () => {
  before(async () => {
    admin = await ligar("admin");
    lote = conjunto("batch");
    app = conjunto("app");
    // KAM-235: o texto do aviso de 1.º contacto, publicado como a operação o
    // publica, para o `ConsentGate` montado ter o que mostrar.
    const aviso = "Ensaio KAM-235: aviso de primeiro contacto.";
    await admin.query(
      `INSERT INTO platform.consent_texts (version, purpose, texto, hash, vigente_desde)
       VALUES ($1, 'transacao', $2, $3, '2026-01-01T00:00:00Z') ON CONFLICT DO NOTHING`,
      [VERSAO_DO_AVISO, aviso, Buffer.from(resumoDoTexto(aviso))],
    );
  });

  after(async () => {
    // As tentativas e os gates têm FK para o caso; o resto do tenant fica (a base
    // é descartável), como nas outras suites do lote.
    for (const tenant of tenants) {
      await admin.query("DELETE FROM platform.onboarding_smoke WHERE tenant_id = $1", [tenant]);
      await admin.query("DELETE FROM platform.onboarding_gate WHERE tenant_id = $1", [tenant]);
      // Sem isto o `limpar` do `lote.bd` não apaga o caso, e a suite do lote fica presa até ao tempo máximo.
      await admin.query("DELETE FROM platform.onboarding_guia WHERE tenant_id = $1", [tenant]);
    }
    await admin.query("DELETE FROM platform.consent_texts WHERE version = $1", [VERSAO_DO_AVISO]);
    await admin.end();
    await lote.end();
    await app.end();
  });

  it("KAM-202: o lote conta o catalogo minimo, grava o gate e tira o caso de aguarda_catalogo", async () => {
    agora = T;
    const [onb, tenant] = await caso("aguarda_catalogo");
    await catalogo(tenant);
    const r = await processo().cicloDaActivacao.correr();
    assert.ok(r.catalogos >= 1);
    assert.deepEqual(await linha("SELECT fase FROM platform.onboarding_case WHERE id = $1", [onb]), { fase: "aguarda_teste" });
    assert.deepEqual(
      await linha("SELECT ok, evidencia_ref FROM platform.onboarding_gate WHERE onboarding_id = $1 AND gate = 'catalogo_minimo'", [onb]),
      { ok: true, evidencia_ref: "elegiveis:5/5" },
    );
  });

  it("KAM-549: cinco produtos carregados por ficheiro, sem nenhuma fotografia, tambem activam a loja", async () => {
    agora = T;
    const [onb, tenant] = await caso("aguarda_catalogo");
    await catalogo(tenant, "ficheiro");
    assert.deepEqual(
      await linha("SELECT count(*)::int AS n FROM platform.catalog_ingestions WHERE tenant_id = $1", [tenant]), { n: 0 });
    await processo().cicloDaActivacao.correr();
    assert.deepEqual(
      await linha("SELECT ok, evidencia_ref FROM platform.onboarding_gate WHERE onboarding_id = $1 AND gate = 'catalogo_minimo'", [onb]),
      { ok: true, evidencia_ref: "elegiveis:5/5" },
    );
    assert.deepEqual(await linha("SELECT fase FROM platform.onboarding_case WHERE id = $1", [onb]), { fase: "aguarda_teste" });
  });

  it("KAM-549: misturados contam todos, e nao contam o apagado, o recusado, o sem categoria, a combinacao nem os de outra loja", async () => {
    agora = T;
    const [onb, tenant] = await caso("aguarda_catalogo");
    const [, outra] = await caso("aguarda_catalogo");
    await catalogo(tenant, "ficheiro");
    await catalogo(outra, "ficheiro");
    await ingestaoPublicada(tenant, "sku-a");
    await ingestaoPublicada(tenant, "sku-b");
    const contagem = async () => {
      await processo().cicloDaActivacao.correr();
      return linha("SELECT ok, evidencia_ref FROM platform.onboarding_gate WHERE onboarding_id = $1 AND gate = 'catalogo_minimo'", [onb]);
    };
    const mudar = (que: string, sku: string) =>
      admin.query(`UPDATE platform.offer_terms SET ${que} WHERE tenant_id = $1 AND sku = $2`, [tenant, sku]);
    await mudar("deleted_at = now()", "sku-a");
    assert.deepEqual(await contagem(), { ok: false, evidencia_ref: "elegiveis:4/5" });
    await mudar("categoria = NULL", "sku-c");
    assert.deepEqual(await contagem(), { ok: false, evidencia_ref: "elegiveis:3/5" });
    await admin.query(
      `INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, versao_politica, origem, conteudo_sha256)
       SELECT tenant_id, sujeito_tipo, sujeito_ref, 'bloqueada', regras, versao_politica, 'regra', conteudo_sha256
         FROM platform.screening_decision WHERE tenant_id = $1 AND sujeito_ref = 'sku-d'`,
      [tenant],
    );
    assert.deepEqual(await contagem(), { ok: false, evidencia_ref: "elegiveis:2/5" });
    await mudar(`eixos = '[{"nome": "Tamanho", "valores": ["M", "L"]}]'`, "sku-e");
    await admin.query(
      `INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, estado, categoria, variante_de, variante_valores)
       SELECT tenant_id, 'sku-e-1', nome, preco_tipo, preco_minor, 'publicado', categoria, sku, ARRAY['M'] FROM platform.offer_terms
        WHERE tenant_id = $1 AND sku = 'sku-e'`,
      [tenant],
    );
    assert.deepEqual(await contagem(), { ok: false, evidencia_ref: "elegiveis:2/5" });
    // Repostos, os cinco contam, dois com fotografia e tres sem.
    await mudar("deleted_at = NULL", "sku-a");
    await mudar("categoria = 'moda'", "sku-c");
    assert.deepEqual(await contagem(), { ok: false, evidencia_ref: "elegiveis:4/5" });
    await admin.query("DELETE FROM platform.offer_terms WHERE tenant_id = $1 AND sku = 'sku-e-1'", [tenant]);
  });

  it("KAM-549: um produto do ficheiro que ficou em rascunho nao conta", async () => {
    agora = T;
    const [onb, tenant] = await caso("aguarda_catalogo");
    await catalogo(tenant, "ficheiro");
    await admin.query("UPDATE platform.offer_terms SET estado = 'rascunho' WHERE tenant_id = $1 AND sku = 'sku-a'", [tenant]);
    await processo().cicloDaActivacao.correr();
    assert.deepEqual(
      await linha("SELECT ok FROM platform.onboarding_gate WHERE onboarding_id = $1 AND gate = 'catalogo_minimo'", [onb]), { ok: false });
    assert.deepEqual(await linha("SELECT fase FROM platform.onboarding_case WHERE id = $1", [onb]), { fase: "aguarda_catalogo" });
  });

  it("KAM-202: com quatro elegiveis o gate fica vermelho e o caso nao avanca", async () => {
    agora = T;
    const [onb, tenant] = await caso("aguarda_catalogo");
    await catalogo(tenant);
    // Um nome mudado depois da decisão: o conteúdo de agora não tem decisão.
    await admin.query("UPDATE platform.offer_terms SET nome = 'Camisola de outra cor' WHERE tenant_id = $1 AND sku = 'sku-a'", [tenant]);
    await processo().cicloDaActivacao.correr();
    assert.deepEqual(await linha("SELECT fase FROM platform.onboarding_case WHERE id = $1", [onb]), { fase: "aguarda_catalogo" });
    assert.deepEqual(
      await linha("SELECT ok FROM platform.onboarding_gate WHERE onboarding_id = $1 AND gate = 'catalogo_minimo'", [onb]),
      { ok: false },
    );
  });

  it("KAM-202: a pagina abre a tentativa pela ligacao da aplicacao, e o lote fecha-a ok com os quatro factos", async () => {
    agora = T;
    const [onb, tenant] = await caso("aguarda_teste");
    const aberta = await testeDaActivacao(app as unknown as ConjuntoSql, relogio).iniciar(onb, tenant);
    assert.equal(aberta.expiraEm.toISOString(), new Date(T.getTime() + 300_000).toISOString());
    assert.deepEqual(await linha("SELECT resultado FROM platform.onboarding_smoke WHERE onboarding_id = $1", [onb]), {
      resultado: "pendente",
    });

    const { conversa, contacto } = await chegaOTeste(tenant, new Date(T.getTime() + 5_000));
    await consentiu(tenant, contacto, new Date(T.getTime() + 8_000));
    await responde(tenant, contacto, conversa, new Date(T.getTime() + 10_000), `Ola! Sou o assistente automatico de ${LOJA}.`);
    await entregue(tenant, contacto, conversa, new Date(T.getTime() + 12_000));

    agora = new Date(T.getTime() + 20_000);
    const r = await processo().cicloDaActivacao.correr();
    assert.ok(r.testes >= 1);
    assert.deepEqual(await linha("SELECT resultado, causa FROM platform.onboarding_smoke WHERE onboarding_id = $1", [onb]), {
      resultado: "ok",
      causa: null,
    });
    assert.deepEqual(
      await linha("SELECT ok FROM platform.onboarding_gate WHERE onboarding_id = $1 AND gate = 'e2e'", [onb]),
      { ok: true },
    );
    assert.deepEqual(await linha("SELECT is_test FROM platform.conversations WHERE id = $1", [conversa]), { is_test: true });
    // O `activar` correu e recusou: os outros quatro gates são de outros tickets.
    // A recusa não desfez o teste, e o caso continua à espera deles.
    assert.ok(r.recusadas >= 1);
    assert.deepEqual(await linha("SELECT fase FROM platform.onboarding_case WHERE id = $1", [onb]), { fase: "aguarda_teste" });
  });

  it("KAM-202: sem entrega, o lote fecha a tentativa falhada com sem_entrega depois da janela", async () => {
    agora = T;
    const [onb, tenant] = await caso("aguarda_teste");
    await testeDaActivacao(app as unknown as ConjuntoSql, relogio).iniciar(onb, tenant);
    const { conversa, contacto } = await chegaOTeste(tenant, new Date(T.getTime() + 5_000));
    await consentiu(tenant, contacto, new Date(T.getTime() + 8_000));
    await responde(tenant, contacto, conversa, new Date(T.getTime() + 10_000), `Sou o assistente automatico de ${LOJA}.`);

    // Dentro da janela, ainda não é falha.
    agora = new Date(T.getTime() + 30_000);
    await processo().cicloDaActivacao.correr();
    assert.deepEqual(await linha("SELECT resultado FROM platform.onboarding_smoke WHERE onboarding_id = $1", [onb]), {
      resultado: "pendente",
    });

    agora = new Date(T.getTime() + 301_000);
    await processo().cicloDaActivacao.correr();
    assert.deepEqual(await linha("SELECT resultado, causa FROM platform.onboarding_smoke WHERE onboarding_id = $1", [onb]), {
      resultado: "falhou",
      causa: "sem_entrega",
    });
    assert.deepEqual(
      await linha("SELECT ok FROM platform.onboarding_gate WHERE onboarding_id = $1 AND gate = 'e2e'", [onb]),
      { ok: false },
    );
  });
  it("KAM-235: o delivered do simulador escreve o delivered_at pelo estagio, uma vez, e o observador da entregue", async () => {
    const t = haPouco(5_000);
    agora = t;
    const [onb, tenant] = await caso("aguarda_teste");
    const { conversa, contacto } = await chegaOTeste(tenant, new Date(t.getTime() + 1_000));
    await responde(tenant, contacto, conversa, new Date(t.getTime() + 2_000), "Ola!");
    const wamid = await saiu(tenant, contacto, conversa);
    const { pnid } = await canalDa(conversa);
    const ate = new Date(t.getTime() + 60_000);
    const entregue = async (): Promise<boolean> => {
      const ligacao = await app.connect();
      try {
        return (await new ObservadorSql(comContexto(ligacao, tenant)).factos(onb, t, ate)).entregue;
      } finally {
        ligacao.release();
      }
    };
    assert.equal(await entregue(), false, "sem statuses, sem entrega");

    const r = await entraOCorpo(corpoDoEstado(pnid, wamid, "delivered"));
    assert.equal(r.registados, 1);
    assert.deepEqual(r.desfechos, ["avancou"]);
    const escrita = await linha<{ state: string; delivered_at: Date | null; pricing: { category?: string } | null }>(
      "SELECT state, delivered_at, pricing FROM platform.outbound_messages WHERE tenant_id = $1 AND wamid = $2",
      [tenant, wamid],
    );
    assert.equal(escrita?.state, "delivered");
    assert.ok(escrita?.delivered_at instanceof Date, "o delivered_at escreveu-se");
    assert.equal(escrita?.pricing?.category, "service");

    // A reentrega do mesmo `wamid:delivered` e duplicada, e o `read` nao muda o
    // instante da entrega: o primeiro fica.
    const outra = await entraOCorpo(corpoDoEstado(pnid, wamid, "delivered"));
    assert.equal(outra.duplicados, 1);
    assert.deepEqual(outra.desfechos, []);
    assert.deepEqual((await entraOCorpo(corpoDoEstado(pnid, wamid, "read"))).desfechos, ["avancou"]);
    const depois = await linha<{ state: string; delivered_at: Date }>(
      "SELECT state, delivered_at FROM platform.outbound_messages WHERE tenant_id = $1 AND wamid = $2",
      [tenant, wamid],
    );
    assert.equal(depois?.state, "read");
    assert.equal(depois?.delivered_at.getTime(), escrita?.delivered_at?.getTime());
    assert.equal(await entregue(), true);
  });

  it("KAM-235: ponta a ponta com o simulador, o ConsentGate montado e o lote fecha ok", async () => {
    const t = haPouco(5_000);
    agora = t;
    const [onb, tenant] = await caso("aguarda_teste");
    await testeDaActivacao(app as unknown as ConjuntoSql, relogio).iniciar(onb, tenant);
    const { conversa, contacto } = await chegaOTeste(tenant, new Date(t.getTime() + 1_000));
    assert.equal(await continuaNoAviso(tenant, contacto, conversa), true, "o gate registou o consentimento");
    await responde(tenant, contacto, conversa, new Date(t.getTime() + 2_000), `${apresentacaoDe(LOJA)}\nEm que posso ajudar?`);
    const wamid = await saiu(tenant, contacto, conversa);
    const { pnid } = await canalDa(conversa);
    assert.deepEqual((await entraOCorpo(corpoDoEstado(pnid, wamid, "delivered"))).desfechos, ["avancou"]);

    agora = new Date(t.getTime() + 50_000);
    await processo().cicloDaActivacao.correr();
    assert.deepEqual(await linha("SELECT resultado, causa FROM platform.onboarding_smoke WHERE onboarding_id = $1", [onb]), {
      resultado: "ok",
      causa: null,
    });
  });

  it("KAM-235: ponta a ponta com o simulador e sem o ConsentGate, o lote fecha falhou com sem_consentimento", async () => {
    const t = haPouco(5_000);
    agora = t;
    const [onb, tenant] = await caso("aguarda_teste");
    await testeDaActivacao(app as unknown as ConjuntoSql, relogio).iniciar(onb, tenant);
    const { conversa, contacto } = await chegaOTeste(tenant, new Date(t.getTime() + 1_000));
    await responde(tenant, contacto, conversa, new Date(t.getTime() + 2_000), `${apresentacaoDe(LOJA)}\nEm que posso ajudar?`);
    const wamid = await saiu(tenant, contacto, conversa);
    const { pnid } = await canalDa(conversa);
    assert.deepEqual((await entraOCorpo(corpoDoEstado(pnid, wamid, "delivered"))).desfechos, ["avancou"]);

    agora = new Date(t.getTime() + 301_000);
    await processo().cicloDaActivacao.correr();
    assert.deepEqual(await linha("SELECT resultado, causa FROM platform.onboarding_smoke WHERE onboarding_id = $1", [onb]), {
      resultado: "falhou",
      causa: "sem_consentimento",
    });
  });

  // ---------------------------------------------- o gate de go-live (KAM-442)

  /** Uma loja com os seis gates verdes e o teste `ok`, levada pela sequência do KAM-092. */
  async function prontaParaActivar(o: { fechadaHaMin?: number } = {}): Promise<[string, string]> {
    await contratosDefinitivos();
    const c = await admin.query<{ id: string; tenant_id: string }>(
      `INSERT INTO platform.onboarding_case
         (fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac)
       VALUES ('kyc_pendente', 'convite', 'Loja de ensaio', $1, $2, $3, $2, $4)
       RETURNING id::text AS id, tenant_id::text AS tenant_id`,
      [CATEGORIA, randomBytes(40), randomBytes(32), randomBytes(32)],
    );
    const [onb, tenant] = [c.rows[0]!.id, c.rows[0]!.tenant_id];
    tenants.push(tenant);
    await admin.query(
      `INSERT INTO platform.kyc_check (onboarding_id, tenant_id, doc_tipo, doc_ref, sha256, resultado, versao_regras)
       VALUES ($1, $2, 'bi', $3, $4, 'k1_ok', '1.0.0')`,
      [onb, tenant, `t/${tenant}/kyc_documento/2026/12/${randomUUID()}`, randomBytes(32)],
    );
    await admin.query(
      `INSERT INTO platform.screening_decision (tenant_id, onboarding_id, sujeito_tipo, sujeito_ref, decisao,
         regras, versao_politica, origem, conteudo_sha256)
       VALUES ($1, $2, 'categoria', $3, 'permitida', ARRAY[]::text[], '1.0.0+ensaio', 'regra', $4)`,
      [tenant, onb, CATEGORIA, randomBytes(32)],
    );
    await aceitarVigentes(admin, tenant);
    const avancar = async (eventos: readonly string[]) => {
      const ligacao = await lote.connect();
      try {
        for (const evento of eventos) {
          await comTenant(ligacao, tenant, () => ligacao.query("SELECT platform.advance_case($1, $2, 'ensaio')", [onb, evento]));
        }
      } finally {
        ligacao.release();
      }
    };
    await avancar(["aprovar", "saga_iniciada", "saga_concluida"]);
    await admin.query("INSERT INTO platform.tenants (id, tipo, nome) VALUES ($1, 'pme', $2)", [tenant, LOJA]);
    await criarCanal(admin, tenant, { estado: "pendente" });
    await avancar(["es_concluido", "catalogo_minimo"]);
    await catalogo(tenant);
    for (const gate of GATES_DE_ACTIVACAO) {
      await admin.query(
        `INSERT INTO platform.onboarding_gate (onboarding_id, tenant_id, gate, ok, evidencia_ref)
         VALUES ($1, $2, $3, true, 'ensaio')`,
        [onb, tenant, gate],
      );
    }
    await testeDaActivacao(app as unknown as ConjuntoSql, relogio).iniciar(onb, tenant);
    await admin.query(
      "UPDATE platform.onboarding_smoke SET resultado = 'ok', fechada_em = now() - make_interval(mins => $2) WHERE onboarding_id = $1",
      [onb, o.fechadaHaMin ?? 0],
    );
    return [onb, tenant];
  }

  async function destino(tenant: string, provider: string): Promise<void> {
    await admin.query(
      `INSERT INTO platform.tenant_destinations (tenant_id, provider, country, purpose, status, retencao_zero, sem_treino)
       VALUES ($1, $2, 'US', 'conversa', 'pendente', false, false)`,
      [tenant, provider],
    );
  }

  /** Versões definitivas dos quatro contratos: em `prod`, as de ensaio não contam (KAM-547). */
  async function contratosDefinitivos(): Promise<void> {
    for (const tipo of ["dpa", "privacidade", "subprocessadores", "tos"]) {
      await admin.query(
        `INSERT INTO platform.contract_document (tipo, versao, sha256, conteudo, vigente_desde, publicado_em)
         VALUES ($1, '1.0.0', sha256(convert_to($2, 'UTF8')), $2, '2000-01-02T00:00:00Z', '2000-01-02T00:00:00Z')
         ON CONFLICT DO NOTHING`,
        [tipo, `Contrato definitivo do ensaio (${tipo}).\n`],
      );
    }
  }

  const gateDe = (onb: string, gate: string) =>
    linha<{ ok: boolean; evidencia_ref: string }>(
      "SELECT ok, evidencia_ref FROM platform.onboarding_gate WHERE onboarding_id = $1 AND gate = $2",
      [onb, gate],
    );

  const estadoDaLoja = (tenant: string) =>
    linha(
      `SELECT t.estado, c.fase FROM platform.tenants t JOIN platform.onboarding_case c ON c.tenant_id = t.id WHERE t.id = $1`,
      [tenant],
    );

  it("KAM-442: em prod, com os seis gates verdes, a loja nao se activa sem o go-live, e diz-se uma vez o que falta", async () => {
    agora = haPouco(5_000);
    const [onb, tenant] = await prontaParaActivar();
    // De outra loja, e nao conta para esta.
    await destino(randomUUID(), "openai");
    const { cicloDaActivacao } = processo("prod");
    const daLoja = async () => (await cicloDaActivacao.correr()).goLive.filter((g) => g.tenantId === tenant);
    assert.deepEqual(await daLoja(), [{ tenantId: tenant, recusada: true, faltas: ["mapa_em_falta", "atendimento_sem_token_de_leitura"] }]);
    assert.deepEqual(await estadoDaLoja(tenant), { estado: "onboarding", fase: "aguarda_teste" });
    assert.deepEqual(await daLoja(), [], "a segunda volta nao repete o mesmo");

    await destino(tenant, "anthropic");
    assert.deepEqual(await daLoja(), [
      { tenantId: tenant, recusada: true, faltas: ["destino_nao_autorizado", "mapa_em_falta", "atendimento_sem_token_de_leitura"] },
    ]);
    await assert.rejects(testeDaActivacao(app as unknown as ConjuntoSql, relogio).iniciar(onb, tenant), /teste_feito/);
    // O painel, pela ligação da aplicação, vê o mesmo.
    const painel = await goLiveDoPainel(app as unknown as ConjuntoSql, "prod", POR_APROVAR).avaliar(tenant);
    assert.deepEqual(painel.faltas.map((f) => f.condicao), ["destino", "mapa"]);
    assert.equal(painel.recusa, true);
    assert.deepEqual(await estadoDaLoja(tenant), { estado: "onboarding", fase: "aguarda_teste" });
  });

  it("KAM-513: em prod a loja activa-se com a aprovacao da versao viva, e nao com a de outra", async () => {
    agora = haPouco(5_000);
    const [, tenant] = await prontaParaActivar();
    const viva = "1.0+0123456789ab";
    const atendimento = await comAtendimento(tenant);
    const volta = async (aprovada: string) =>
      (await processo("prod", { aprovada, viva }, atendimento).cicloDaActivacao.correr()).goLive.filter((g) => g.tenantId === tenant);
    assert.deepEqual(await volta("1.0+ba9876543210"), [{ tenantId: tenant, recusada: true, faltas: ["mapa_desactualizado"] }]);
    assert.deepEqual(await estadoDaLoja(tenant), { estado: "onboarding", fase: "aguarda_teste" });
    assert.deepEqual(await volta(viva), []);
    assert.deepEqual(await estadoDaLoja(tenant), { estado: "ativo", fase: "activo" });
  });

  it("KAM-442: sem ambiente dito, o processo decide como em prod", async () => {
    agora = haPouco(5_000);
    const [, tenant] = await prontaParaActivar();
    await processo().cicloDaActivacao.correr();
    assert.deepEqual(await estadoDaLoja(tenant), { estado: "onboarding", fase: "aguarda_teste" });
  });

  it("KAM-442: em staging avisa e activa, e uma volta de prod nao desactiva a loja", async () => {
    agora = haPouco(5_000);
    const [, tenant] = await prontaParaActivar();
    const r = await processo("staging").cicloDaActivacao.correr();
    assert.deepEqual(
      r.goLive.filter((g) => g.tenantId === tenant),
      [{ tenantId: tenant, recusada: false, faltas: ["mapa_em_falta", "atendimento_sem_token_de_leitura"] }],
    );
    assert.deepEqual(await estadoDaLoja(tenant), { estado: "ativo", fase: "activo" });
    await processo("prod").cicloDaActivacao.correr();
    assert.deepEqual(await estadoDaLoja(tenant), { estado: "ativo", fase: "activo" });
  });

  // ------------------------------------------- a activação que fecha (KAM-547)

  const canaisDe = async (tenant: string) =>
    (await admin.query<{ estado: string }>("SELECT estado FROM platform.tenant_channels WHERE tenant_id = $1 ORDER BY estado", [tenant])).rows.map((l) => l.estado);

  /** Os contratos de ensaio voltam a ser os vigentes: publica-se uma versão `0.x` mais recente. */
  async function contratosDeEnsaio(): Promise<() => Promise<void>> {
    await admin.query(
      `INSERT INTO platform.contract_document (tipo, versao, sha256, conteudo, vigente_desde, publicado_em)
       VALUES ('dpa', '0.9.0', sha256(convert_to($1, 'UTF8')), $1, '2000-01-03T00:00:00Z', '2000-01-03T00:00:00Z')
       ON CONFLICT DO NOTHING`,
      ["DPA de ensaio do KAM-547.\n"],
    );
    return async () => {
      // As duas tabelas só aceitam `INSERT`: para repor, publica-se uma definitiva mais recente.
      await admin.query(
        `INSERT INTO platform.contract_document (tipo, versao, sha256, conteudo, vigente_desde, publicado_em)
         VALUES ('dpa', '1.1.0', sha256(convert_to($1, 'UTF8')), $1, '2000-01-04T00:00:00Z', '2000-01-04T00:00:00Z')
         ON CONFLICT DO NOTHING`,
        ["DPA definitivo do KAM-547.\n"],
      );
    };
  }

  it("KAM-547: o lote escreve o dpa e o consentimento, e a activacao liga o canal pendente", async () => {
    agora = haPouco(5_000);
    await processo("staging").cicloDaActivacao.correr(); // o que os casos de cima deixaram
    const [onb, tenant] = await prontaParaActivar();
    await admin.query("DELETE FROM platform.onboarding_gate WHERE onboarding_id = $1 AND gate IN ('dpa', 'consentimento')", [onb]);
    assert.deepEqual(await canaisDe(tenant), ["pendente"]);
    // Zero esquecidos: o canal liga-se com a activacao, e nao pela rede que apanha os que ficaram.
    assert.equal((await processo("staging").cicloDaActivacao.correr()).canaisLigados, 0);
    assert.deepEqual(await gateDe(onb, "dpa"), { ok: true, evidencia_ref: "contratos:aceites" });
    assert.deepEqual(await gateDe(onb, "consentimento"), { ok: true, evidencia_ref: "aviso:em_vigor" });
    assert.deepEqual(await estadoDaLoja(tenant), { estado: "ativo", fase: "activo" });
    assert.deepEqual(await canaisDe(tenant), ["ativo"]);
  });

  it("KAM-547: sem o aceite, o gate que estava verde fecha-se, a loja fica por activar, e diz-se o que falta uma vez", async () => {
    agora = haPouco(5_000);
    const [onb, tenant] = await prontaParaActivar();
    const repor = await contratosDeEnsaio();
    try {
      const { cicloDaActivacao } = processo("staging");
      const daLoja = async () => (await cicloDaActivacao.correr()).goLive.filter((g) => g.tenantId === tenant);
      assert.deepEqual(await daLoja(), [{ tenantId: tenant, recusada: true, faltas: ["gate_dpa"] }]);
      assert.deepEqual(await daLoja(), []);
      assert.deepEqual(await gateDe(onb, "dpa"), { ok: false, evidencia_ref: "contratos:falta:dpa" });
      assert.deepEqual(await canaisDe(tenant), ["pendente"]);
      // Aceite a versao nova: em staging conta, em prod um texto de ensaio nao abre a activacao.
      await aceitarVigentes(admin, tenant);
      await processo("prod").cicloDaActivacao.correr();
      assert.deepEqual(await gateDe(onb, "dpa"), { ok: false, evidencia_ref: "contratos:de_ensaio" });
      await processo("staging").cicloDaActivacao.correr();
      assert.deepEqual(await estadoDaLoja(tenant), { estado: "ativo", fase: "activo" });
    } finally {
      await repor();
    }
  });

  it("KAM-547: um canal com restricao fica restrito, e um desligado nao se liga", async () => {
    agora = haPouco(5_000);
    const [, tenant] = await prontaParaActivar();
    await criarCanal(admin, tenant, { estado: "desligado" });
    await admin.query("UPDATE platform.tenant_channels SET motivo_restricao = 'quality' WHERE tenant_id = $1 AND estado = 'pendente'", [tenant]);
    await processo("staging").cicloDaActivacao.correr();
    assert.deepEqual(await estadoDaLoja(tenant), { estado: "ativo", fase: "activo" });
    assert.deepEqual(await canaisDe(tenant), ["desligado", "restrito"]);
    // A qualidade a vermelho, que a Meta disse com o canal por ligar.
    const [, vermelha] = await prontaParaActivar();
    await admin.query("UPDATE platform.tenant_channels SET quality_rating = 'red' WHERE tenant_id = $1", [vermelha]);
    await processo("staging").cicloDaActivacao.correr();
    assert.deepEqual(await linha("SELECT estado, motivo_restricao FROM platform.tenant_channels WHERE tenant_id = $1", [vermelha]), {
      estado: "restrito",
      motivo_restricao: "quality",
    });
  });

  it("KAM-547: a volta liga o canal esquecido de uma loja que ja vende, e nao o de outra nem o que falta confirmar", async () => {
    agora = haPouco(5_000);
    const [onb, tenant] = await prontaParaActivar();
    await processo("staging").cicloDaActivacao.correr();
    const [, porActivar] = await caso("aguarda_catalogo");
    await criarCanal(admin, porActivar, { estado: "pendente" });
    await admin.query("UPDATE platform.tenant_channels SET estado = 'pendente' WHERE tenant_id = $1", [tenant]);
    await admin.query(
      `INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, phone_number_id)
       SELECT $1, $2, phone_number_id FROM platform.tenant_channels WHERE tenant_id = $2`,
      [onb, tenant],
    );
    await processo("staging").cicloDaActivacao.correr();
    assert.deepEqual(await canaisDe(tenant), ["pendente"], "o numero ainda nao se confirmou");
    await admin.query("UPDATE platform.onboarding_guia SET phone_number_id = NULL WHERE onboarding_id = $1", [onb]);
    await processo("staging").cicloDaActivacao.correr();
    assert.deepEqual(await canaisDe(tenant), ["pendente"], "o dono recomecou a ligacao");
    await admin.query("UPDATE platform.onboarding_guia SET numero_confirmado = true WHERE onboarding_id = $1", [onb]);
    assert.ok((await processo("staging").cicloDaActivacao.correr()).canaisLigados >= 1);
    assert.deepEqual(await canaisDe(tenant), ["ativo"]);
    assert.deepEqual(await canaisDe(porActivar), ["pendente"]);
  });

  it("KAM-547: o CHR so ve o teste aberto na conversa de onde veio a palavra, e dentro da janela", async () => {
    agora = haPouco(5_000);
    const [onb, tenant] = await caso("aguarda_teste");
    const [, outra] = await caso("aguarda_teste");
    const antiga = await chegaOTeste(tenant, new Date(agora.getTime() - 60_000));
    await testeDaActivacao(app as unknown as ConjuntoSql, relogio).iniciar(onb, tenant);
    const { conversa } = await chegaOTeste(tenant, new Date(agora.getTime() + 1_000));
    const aberto = async (loja: string, qual: string, s: number) => {
      const ligacao = await app.connect();
      try {
        const r = await comTenant(ligacao, loja, () => ligacao.query(SQL_TESTE_ABERTO, [loja, qual, new Date(agora.getTime() + s * 1000)]));
        return r.rows[0]!.aberto as boolean;
      } finally {
        ligacao.release();
      }
    };
    assert.equal(await aberto(tenant, conversa, 2), true);
    assert.equal(await aberto(tenant, conversa, 299), true);
    assert.equal(await aberto(tenant, conversa, 301), false, "a janela fechou");
    assert.equal(await aberto(tenant, antiga.conversa, 2), false, "um «teste» de antes desta tentativa");
    assert.equal(await aberto(outra, conversa, 2), false, "outra loja");
    await admin.query("UPDATE platform.onboarding_smoke SET resultado = 'ok', fechada_em = now() WHERE onboarding_id = $1", [onb]);
    assert.equal(await aberto(tenant, conversa, 2), false, "o teste ja fechou");
  });

  it("KAM-547: so o aviso entregue nao chega; a resposta entregue, ou o reenvio dela, chega", async () => {
    agora = haPouco(20_000);
    const [onb, tenant] = await caso("aguarda_teste");
    await testeDaActivacao(app as unknown as ConjuntoSql, relogio).iniciar(onb, tenant);
    const { conversa, contacto } = await chegaOTeste(tenant, new Date(agora.getTime() + 1_000));
    await entregue(tenant, contacto, conversa, new Date(agora.getTime() + 2_000)); // o aviso
    await responde(tenant, contacto, conversa, new Date(agora.getTime() + 3_000), `Sou o assistente automatico de ${LOJA}.`);
    const factos = async () => {
      const l = await app.connect();
      try {
        return await comTenant(l, tenant, () => new ObservadorSql(l).factos(onb, agora, new Date(agora.getTime() + 60_000)));
      } finally {
        l.release();
      }
    };
    const f = await factos();
    assert.equal(f.resposta, true);
    assert.equal(f.entregue, false, "o aviso nao e a resposta");
    await entregue(tenant, contacto, conversa, new Date(agora.getTime() + 4_000));
    assert.equal((await factos()).entregue, true);
    await admin.query(
      "UPDATE platform.outbound_messages SET idempotency_key = idempotency_key || ':reenvio' WHERE conversation_id = $1 AND idempotency_key LIKE 'r-%'",
      [conversa],
    );
    assert.equal((await factos()).entregue, true, "o reenvio");
  });

  it("KAM-547: um erro ao activar guarda o teste passado, diz a loja de hora a hora e conta na medicao", async () => {
    agora = haPouco(5_000);
    const [onb, tenant] = await prontaParaActivar({ fechadaHaMin: 60 });
    // A categoria passou a bloqueada depois da aprovacao: so o `transition_tenant` o sabe, e recusa.
    await admin.query(
      `INSERT INTO platform.screening_decision (tenant_id, onboarding_id, sujeito_tipo, sujeito_ref, decisao,
         regras, versao_politica, origem, conteudo_sha256)
       VALUES ($1, $2, 'categoria', $3, 'bloqueada', ARRAY[]::text[], '1.0.0+ensaio', 'regra', $4)`,
      [tenant, onb, CATEGORIA, randomBytes(32)],
    );
    const { cicloDaActivacao } = processo("staging");
    const volta = async () => {
      const r = await cicloDaActivacao.correr();
      return { falhas: r.falhas, daLoja: r.goLive.filter((g) => g.tenantId === tenant) };
    };
    const r = await volta();
    assert.deepEqual(r.falhas, ["activacao"]);
    assert.equal(r.daLoja[0]?.recusada, true);
    assert.ok(r.daLoja[0]?.faltas.includes("erro_ao_activar"));
    assert.deepEqual((await volta()).daLoja, [], "o mesmo, na mesma hora, nao se repete");
    agora = new Date(agora.getTime() + 3_600_000);
    assert.equal((await volta()).daLoja.length, 1, "de hora a hora repete-se");
    assert.deepEqual(await estadoDaLoja(tenant), { estado: "onboarding", fase: "aguarda_teste" });
    assert.ok(Number((await lote.query(SQL_ACTIVACAO_PARADA)).rows[0]!.valor) >= 3600);
    await admin.query("DELETE FROM platform.onboarding_smoke WHERE onboarding_id = $1", [onb]);
  });

  it("KAM-547: o teste que fecha na volta em que a activacao da erro fica passado", async () => {
    const t = haPouco(5_000);
    agora = t;
    const [onb, tenant] = await prontaParaActivar();
    await admin.query("DELETE FROM platform.onboarding_smoke WHERE onboarding_id = $1", [onb]);
    await admin.query("DELETE FROM platform.kyc_check WHERE onboarding_id = $1", [onb]);
    await testeDaActivacao(app as unknown as ConjuntoSql, relogio).iniciar(onb, tenant);
    const { conversa, contacto } = await chegaOTeste(tenant, new Date(t.getTime() + 1_000));
    await responde(tenant, contacto, conversa, new Date(t.getTime() + 2_000), `Sou o assistente automatico de ${LOJA}.`);
    await entregue(tenant, contacto, conversa, new Date(t.getTime() + 3_000));
    await consentiu(tenant, contacto, new Date(t.getTime() + 1_500));
    agora = new Date(t.getTime() + 10_000);
    assert.deepEqual((await processo("staging").cicloDaActivacao.correr()).falhas, ["activacao"]);
    assert.deepEqual(await linha("SELECT resultado FROM platform.onboarding_smoke WHERE onboarding_id = $1", [onb]), { resultado: "ok" });
    await admin.query("DELETE FROM platform.onboarding_smoke WHERE onboarding_id = $1", [onb]);
  });

  it("KAM-547: dois processos ao mesmo tempo activam a loja uma vez", async () => {
    agora = haPouco(5_000);
    const [, tenant] = await prontaParaActivar();
    await Promise.all([processo("staging").cicloDaActivacao.correr(), processo("staging").cicloDaActivacao.correr()]);
    assert.deepEqual(await estadoDaLoja(tenant), { estado: "ativo", fase: "activo" });
    assert.deepEqual(await canaisDe(tenant), ["ativo"]);
    const e = await linha<{ n: string }>(
      "SELECT count(*) AS n FROM platform.events_outbox WHERE tenant_id = $1 AND tipo = 'tenant.activated'",
      [tenant],
    );
    assert.equal(Number(e?.n), 1);
  });

  it("KAM-547: em prod, um aviso com a versao 0.x e de ensaio, tenha ou nao a marca", async () => {
    try {
      await admin.query("BEGIN");
      await admin.query(
        `INSERT INTO platform.consent_texts (version, purpose, texto, hash, vigente_desde)
         VALUES ('0.9', 'transacao', 'Aviso sem a marca.', $1, now())`,
        [Buffer.from(resumoDoTexto("Aviso sem a marca."))],
      );
      const consentimento = async (ambiente: string) => (await new SinaisSql(admin as never, ambiente).avaliar(randomUUID()))[1];
      assert.deepEqual(await consentimento("prod"), { gate: "consentimento", ok: false, evidencia: "aviso:de_ensaio" });
      assert.equal((await consentimento("staging"))?.ok, true);
    } finally {
      await admin.query("ROLLBACK");
    }
  });

  it("KAM-547: a medicao conta desde o teste passado, e so de quem esta por activar", async () => {
    const valor = async () => Number((await lote.query(SQL_ACTIVACAO_PARADA)).rows[0]!.valor);
    assert.ok((await valor()) < 600);
    agora = haPouco(5_000);
    await prontaParaActivar({ fechadaHaMin: 120 });
    const v = await valor();
    assert.ok(v >= 7200 && v < 7300, String(v));
    await processo("staging").cicloDaActivacao.correr();
    assert.ok((await valor()) < 600);
  });
});
