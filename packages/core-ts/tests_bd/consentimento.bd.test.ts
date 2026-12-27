/**
 * O consentimento no 1.º contacto contra um PostgreSQL real (KAM-022).
 *
 * **O que só aqui se prova, e não se simula contra uma base falsa:**
 *
 * 1. **A idempotência do critério 2 é da base.** `ON CONFLICT (tenant_id,
 *    contact_id, purpose, evidence_hash) DO NOTHING RETURNING` devolve vazio na
 *    segunda — e, com duas ligações a disputar, é o índice único que serializa.
 *    Uma base falsa devolve o que se lhe mandou devolver.
 * 2. **A vista `consent_actual` respeita a RLS de quem a consulta.** É a
 *    primeira vista do esquema, e o `security_invoker = true` é o que a faz
 *    correr como quem pergunta. Sem ele, uma vista corre com os privilégios do
 *    dono e o isolamento passa a depender do `FORCE` — numa relação onde
 *    ninguém iria procurar. Aqui mede-se **pelo caminho do módulo**.
 * 3. **A contagem de avisos é um `LIKE` com prefixo sobre a chave de
 *    idempotência**, numa tabela de outro ticket (`outbound_messages`). Só um
 *    planeador prova que ela conta o que deve e nada mais.
 * 4. **A versão vigente é a de `vigente_desde` mais alto que já passou**, e o
 *    «já passou» só existe contra um `now()` real: uma versão publicada com data
 *    futura não vigora.
 * 5. **O ciclo inteiro**: sem consentimento sai o aviso e o AGR não corre;
 *    o «Continuar» escreve a linha e autoriza; a mensagem seguinte segue **sem
 *    escrever nada**, porque a vista já diz `valido`.
 *
 * O que **não** se mede aqui: a matriz de dezoito células, a detecção do
 * «PARAR», o `evidence_hash` e a propriedade das mil mensagens vivem em
 * `tests/consentimento.test.ts`, porque são funções puras e uma base real não
 * acrescenta nada à prova.
 */

import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { after, before, describe, it } from "node:test";

import type pg from "pg";

import {
  ConsentGate,
  MetricasDoConsentimento,
  SQL_AVISOS_ESGOTADOS,
  SQL_MENSAGEM_DISPENSADA,
  SQL_PAROU_DESDE,
  SQL_PAROU_NA_PASSAGEM,
  SQL_REGISTAR,
  SQL_REPETICAO_DISPENSADA,
  preencher,
  provaDeConsentimento,
  resumoDoTexto,
  type CorpoDoAviso,
  type DestinoDoAviso,
  type Entrada,
} from "../src/consentimento/index.ts";
import {
  Chr,
  type ClienteDoChr,
  type EntregaDoChr,
  MetricasDoChr,
  ResolvedorDeCanal,
  SQL_PERGUNTA_PENDENTE,
  messageIdDe,
  type AgentInvocation,
} from "../src/chr/index.ts";
import { SQL_EMITIR_MODE_CHANGED } from "../src/modos/consultas.ts";
import type { Modo } from "../src/modos/index.ts";
import { BOTAO_DO_COLEGA, consentimentoPelaMaquina } from "../src/modos/index.ts";
import { linhaDeCanal, mensagemDe } from "../tests/apoio/chr-base-falsa.ts";
import {
  BASE_DESCARTAVEL,
  apagarTenant,
  criarCanal,
  criarTenant,
  ligar,
} from "./apoio.ts";

/**
 * Põe o contexto de *tenant* na ligação, **de sessão**.
 *
 * `set_config(..., false)` e não `true`, pela razão que o `outbound.bd.test.ts`
 * escreveu: fora de um `BEGIN` explícito cada instrução é a sua própria
 * transacção, e com `true` a definição desaparecia antes da instrução seguinte.
 */
async function definirContexto(cliente: pg.Client, tenant: string): Promise<void> {
  await cliente.query("SELECT set_config('app.tenant_id', $1, false)", [tenant]);
}

const MARCADOR = "{loja}";
const TEXTO = `A ${MARCADOR} atende-o por um assistente automatico. Pode falar com uma pessoa.`;
const HORA = "2026-11-02T14:03:11.482Z";

let semente = 0;
function wamid(marca: string): string {
  semente += 1;
  return `wamid.ENSAIO${marca}${semente}`;
}

describe("o consentimento contra a base", () => {
  let admin: pg.Client;
  let app: pg.Client;
  // **Uma segunda ligacao de `kamba_app`**, e nao e luxo: a corrida pela chave
  // unica so e real com duas sessoes. Com uma, os dois `INSERT` saem em serie
  // pela mesma conexao e o teste prova que o JavaScript e sequencial.
  let app2: pg.Client;
  let tenantA = "";
  let tenantB = "";
  let canalA = "";
  let pnidA = "";
  let contactoA = "";
  let conversaA = "";
  let contactoB = "";
  let conversaB = "";
  let canalB = "";

  async function criarContacto(tenant: string): Promise<string> {
    const { rows } = await admin.query<{ contact_id: string }>(
      "INSERT INTO platform.contacts (tenant_id) VALUES ($1) RETURNING contact_id",
      [tenant],
    );
    return rows[0]?.contact_id ?? "";
  }

  async function abrirConversa(
    tenant: string,
    canal: string,
    contacto: string,
  ): Promise<string> {
    const { rows } = await admin.query<{ id: string }>(
      "INSERT INTO platform.conversations " +
        "(tenant_id, contact_id, channel_id, last_inbound_at, window_expires_at) " +
        "VALUES ($1, $2, $3, now(), now() + interval '24 hours') RETURNING id",
      [tenant, contacto, canal],
    );
    return rows[0]?.id ?? "";
  }

  /** Publica uma versão do aviso, como operação faria (papel de administração). */
  async function publicarTexto(
    version: string,
    texto: string,
    vigenteDesde: string,
  ): Promise<void> {
    await admin.query(
      "INSERT INTO platform.consent_texts " +
        "(version, purpose, texto, hash, vigente_desde) " +
        "VALUES ($1, 'transacao', $2, $3, $4)",
      [version, texto, Buffer.from(resumoDoTexto(texto)), vigenteDesde],
    );
  }

  function bdDe(tenant: string, cliente: pg.Client = app) {
    return {
      query: async <T,>(texto: string, valores?: readonly unknown[]) => {
        await definirContexto(cliente, tenant);
        const resultado = await cliente.query(
          texto,
          valores === undefined ? [] : [...valores],
        );
        return { rows: resultado.rows as readonly T[] };
      },
    };
  }

  function gateDe(
    tenant: string,
    opcoes: { readonly cliente?: pg.Client } = {},
  ): {
    gate: ConsentGate;
    metricas: MetricasDoConsentimento;
    enviadas: { destino: DestinoDoAviso; corpo: CorpoDoAviso }[];
    emitidos: string[];
    modos: string[];
  } {
    const metricas = new MetricasDoConsentimento();
    const enviadas: { destino: DestinoDoAviso; corpo: CorpoDoAviso }[] = [];
    const emitidos: string[] = [];
    const modos: string[] = [];
    const gate = new ConsentGate({
      bd: bdDe(tenant, opcoes.cliente ?? app),
      metricas,
      // **A porta de envio escreve a linha de `outbound_messages`**, porque é
      // dela que a contagem de avisos do critério 3 sai. Em produção quem a
      // liga é o `Saida` do KAM-015; aqui escreve-se directamente, porque o que
      // esta bateria mede é a **contagem** e não o envio.
      enviar: async (destino, corpo) => {
        enviadas.push({ destino, corpo });
        const id = wamid("AV");
        await admin.query(
          "INSERT INTO platform.outbound_messages " +
            "(tenant_id, channel_id, contact_id, conversation_id, " +
            " idempotency_key, kind, state, wamid) " +
            "VALUES ($1, $2, $3, $4, $5, 'service', 'sent', $6) " +
            "ON CONFLICT (tenant_id, idempotency_key) DO NOTHING",
          [
            destino.tenantId,
            destino.channelId,
            destino.contactId,
            destino.conversationId,
            destino.idempotencyKey,
            id,
          ],
        );
        return id;
      },
      emitir: async (tipo, _t, _c, finalidade) => {
        emitidos.push(`${tipo}:${finalidade}`);
      },
      modo: async (_t, _c, modo) => {
        modos.push(modo);
      },
      agora: () => new Date(HORA),
    });
    return { gate, metricas, enviadas, emitidos, modos };
  }

  function mensagem(
    entrada: Entrada,
    quem: { tenant: string; contacto: string; conversa: string; canal: string; pnid: string },
    marca = "M",
  ) {
    return {
      tenantId: quem.tenant,
      contactId: quem.contacto,
      conversationId: quem.conversa,
      channelId: quem.canal,
      phoneNumberId: quem.pnid,
      wamid: wamid(marca),
      hora: HORA,
      entrada,
    };
  }

  function de(a: boolean) {
    return a
      ? { tenant: tenantA, contacto: contactoA, conversa: conversaA, canal: canalA, pnid: pnidA }
      : { tenant: tenantB, contacto: contactoB, conversa: conversaB, canal: canalB, pnid: "" };
  }

  /** As provas de um *tenant*, pelo administrador (sem RLS pelo meio). */
  async function provasDe(tenant: string): Promise<
    readonly { readonly purpose: string; readonly accepted: boolean; readonly text_version: string }[]
  > {
    const { rows } = await admin.query(
      "SELECT purpose, accepted, text_version FROM platform.consent_event " +
        "WHERE tenant_id = $1 ORDER BY purpose, ocorrido_em",
      [tenant],
    );
    return rows as never;
  }

  before(async () => {
    admin = await ligar("admin");
    app = await ligar("app");
    app2 = await ligar("app");
    const nome = await admin.query<{ base: string }>("SELECT current_database() AS base");
    assert.equal(
      nome.rows[0]?.base,
      BASE_DESCARTAVEL,
      "esta suite so corre contra a base descartavel do gate 8",
    );

    tenantA = await criarTenant(admin, "consent-a");
    tenantB = await criarTenant(admin, "consent-b");
    const a = await criarCanal(admin, tenantA);
    const b = await criarCanal(admin, tenantB);
    canalA = a.id;
    pnidA = a.phoneNumberId;
    canalB = b.id;
    contactoA = await criarContacto(tenantA);
    contactoB = await criarContacto(tenantB);
    conversaA = await abrirConversa(tenantA, canalA, contactoA);
    conversaB = await abrirConversa(tenantB, canalB, contactoB);
    await publicarTexto("v1", TEXTO, "2026-01-01T00:00:00Z");
  });

  after(async () => {
    await apagarTenant(admin, tenantA);
    await apagarTenant(admin, tenantB);
    // O texto nao se apaga por tenant: nao tem `tenant_id`. Quem o semeia
    // apaga-o.
    await admin.query("DELETE FROM platform.consent_texts");
    await admin.end();
    await app.end();
    await app2.end();
  });

  // --------------------------------------------- o primeiro contacto (criterio 1)

  describe("o primeiro contacto (criterio 1)", () => {
    it("**sem consentimento: 1 aviso, 0 AGR, e a linha fica em outbound_messages**", async () => {
      const { gate, enviadas, metricas } = gateDe(tenantA);
      const r = await gate.tratar(
        mensagem({ tipo: "texto", texto: "bom dia" }, de(true)),
      );

      assert.equal(r.accao, "enviar_aviso");
      assert.equal(r.invocaAgr, false, "a letra do criterio 1");
      assert.equal(r.mensagens, 1);
      assert.equal(r.versao, "v1");
      // **O texto saiu preenchido**, com o nome da loja no lugar do marcador.
      const corpo = enviadas[0]?.corpo.texto ?? "";
      assert.ok(!corpo.includes(MARCADOR), "o marcador saiu em claro");
      assert.ok(corpo.includes("Loja de ensaio"), "o nome da loja nao entrou");
      assert.equal(metricas.ler()["consent_notice_sent_total"], 1);
      // E a chave do aviso ficou na base, que e o que a contagem le.
      const { rows } = await admin.query<{ n: string }>(
        "SELECT count(*)::text AS n FROM platform.outbound_messages " +
          "WHERE tenant_id = $1 AND idempotency_key LIKE $2",
        [tenantA, `aviso:${conversaA}:%`],
      );
      assert.equal(rows[0]?.n, "1");
      // E **nenhuma prova** foi escrita: o aviso nao e um consentimento.
      assert.deepEqual(await provasDe(tenantA), []);
    });

    it("**a contagem de avisos vem da base, pelo prefixo da chave**", async () => {
      // A segunda mensagem livre: o aviso repete-se, e a terceira ja o conta.
      const { gate } = gateDe(tenantA);
      const r = await gate.tratar(
        mensagem({ tipo: "texto", texto: "esta aberto?" }, de(true), "M2"),
      );
      assert.equal(r.accao, "enviar_aviso");
    });

    it("**ao terceiro, passa a uma pessoa e nao envia aviso** (criterio 3)", async () => {
      const { gate, enviadas, modos } = gateDe(tenantA);
      const r = await gate.tratar(mensagem({ tipo: "outro" }, de(true), "M3"));

      assert.equal(r.accao, "passar_a_humano");
      assert.equal(r.invocaAgr, false);
      assert.deepEqual(modos, ["humano"]);
      // «Falar com a loja» e a passagem por insistencia registram a
      // `atendimento`: o aviso **foi apresentado**, e isso e um facto.
      assert.deepEqual(enviadas, [], "a passagem a humano nao manda aviso");
      const provas = await provasDe(tenantA);
      assert.equal(provas.length, 1);
      assert.equal(provas[0]?.purpose, "atendimento");
    });
  });

  // ---------------------------------------------------- o «Continuar» (criterio 2)

  describe("o «Continuar» e o ciclo inteiro (criterio 2)", () => {
    it("**grava a prova, autoriza o AGR, e a mensagem seguinte segue sem escrever**", async () => {
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      const quem = { tenant: tenantA, contacto, conversa, canal: canalA, pnid: pnidA };

      const primeira = gateDe(tenantA);
      const r1 = await primeira.gate.tratar(
        mensagem({ tipo: "botao", id: "continuar" }, quem, "C1"),
      );
      assert.equal(r1.accao, "registar_e_seguir");
      assert.equal(r1.registou, true);
      assert.equal(r1.invocaAgr, true);
      assert.deepEqual(primeira.emitidos, ["consent.recorded:transacao"]);

      // **A linha esta na base, e a vista ja a reconhece.** E o que torna o
      // ciclo real: a segunda mensagem le `valido` e segue **sem** escrever.
      const segunda = gateDe(tenantA);
      const r2 = await segunda.gate.tratar(
        mensagem({ tipo: "texto", texto: "quanto custa?" }, quem, "C2"),
      );
      assert.equal(r2.estado, "valido");
      assert.equal(r2.accao, "seguir");
      assert.equal(r2.invocaAgr, true);
      assert.equal(r2.registou, false);
      assert.equal(r2.mensagens, 0);
      assert.deepEqual(segunda.emitidos, [], "seguir nao emite nada");
    });

    it("**o mesmo botao duas vezes: uma linha** (a prova e a mesma)", async () => {
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      const quem = { tenant: tenantA, contacto, conversa, canal: canalA, pnid: pnidA };
      const id = wamid("IDEM");
      const base = mensagem({ tipo: "botao", id: "continuar" }, quem, "X");

      const um = gateDe(tenantA);
      assert.equal((await um.gate.tratar({ ...base, wamid: id })).registou, true);
      const dois = gateDe(tenantA);
      const r = await dois.gate.tratar({ ...base, wamid: id });

      assert.equal(r.registou, false, "a prova ja estava registada");
      const { rows } = await admin.query<{ n: string }>(
        "SELECT count(*)::text AS n FROM platform.consent_event " +
          "WHERE tenant_id = $1 AND contact_id = $2",
        [tenantA, contacto],
      );
      assert.equal(rows[0]?.n, "1");
    });

    it("**dois cliques em paralelo: uma linha e um evento**", async () => {
      // **Com duas ligacoes**, que e o que torna a corrida verdadeira: e o
      // indice unico que serializa, e nao o JavaScript.
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      const quem = { tenant: tenantA, contacto, conversa, canal: canalA, pnid: pnidA };
      const id = wamid("CORRIDA");
      const base = mensagem({ tipo: "botao", id: "continuar" }, quem, "Y");

      const um = gateDe(tenantA);
      const dois = gateDe(tenantA, { cliente: app2 });
      const [a, b] = await Promise.all([
        um.gate.tratar({ ...base, wamid: id }),
        dois.gate.tratar({ ...base, wamid: id }),
      ]);

      assert.equal([a.registou, b.registou].filter(Boolean).length, 1);
      assert.equal([...um.emitidos, ...dois.emitidos].length, 1, "um evento e nao dois");
      const { rows } = await admin.query<{ n: string }>(
        "SELECT count(*)::text AS n FROM platform.consent_event " +
          "WHERE tenant_id = $1 AND contact_id = $2",
        [tenantA, contacto],
      );
      assert.equal(rows[0]?.n, "1");
    });

    it("**a prova guardada e a que se recalcula**: reprodutivel (criterio 7)", async () => {
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      const id = wamid("PROVA");
      const { gate } = gateDe(tenantA);
      await gate.tratar({
        ...mensagem({ tipo: "botao", id: "continuar" }, {
          tenant: tenantA,
          contacto,
          conversa,
          canal: canalA,
          pnid: pnidA,
        }),
        wamid: id,
      });

      // Recalcula-se a partir da linha e da versao do texto, como quem audita
      // faria — e tem de dar o mesmo octeto a octeto.
      const { rows } = await admin.query<{ nome: string }>(
        "SELECT nome FROM platform.tenants WHERE id = $1",
        [tenantA],
      );
      const esperado = provaDeConsentimento({
        textoMostrado: preencher(TEXTO, rows[0]?.nome ?? ""),
        contactId: contacto,
        wamid: id,
        hora: HORA,
      });
      const guardada = await admin.query<{ evidence_hash: Buffer }>(
        "SELECT evidence_hash FROM platform.consent_event WHERE contact_id = $1",
        [contacto],
      );
      assert.deepEqual(
        new Uint8Array(guardada.rows[0]?.evidence_hash ?? Buffer.alloc(0)),
        esperado,
      );
    });
  });

  // -------------------------------------------------------- o «PARAR» (criterio 5)

  describe("o «PARAR» (criterio 5)", () => {
    it("**grava a revogacao de marketing e pausa, sem tocar na transacao**", async () => {
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      const quem = { tenant: tenantA, contacto, conversa, canal: canalA, pnid: pnidA };

      const antes = gateDe(tenantA);
      await antes.gate.tratar(mensagem({ tipo: "botao", id: "continuar" }, quem, "P0"));
      const { gate, modos, emitidos } = gateDe(tenantA);
      const r = await gate.tratar(mensagem({ tipo: "texto", texto: "PARAR" }, quem, "P1"));

      assert.equal(r.accao, "registar_revogacao");
      assert.equal(r.registou, true);
      assert.equal(r.pausaAConversa, true);
      assert.deepEqual(modos, ["pausada"]);
      assert.deepEqual(emitidos, ["consent.withdrawn:marketing"]);

      // **Duas linhas e duas finalidades**, e a de transacao continua aceite: um
      // «PARAR» cala o marketing e nao a loja.
      const { rows } = await admin.query<{ purpose: string; accepted: boolean }>(
        "SELECT purpose, accepted FROM platform.consent_actual " +
          "WHERE tenant_id = $1 AND contact_id = $2 ORDER BY purpose",
        [tenantA, contacto],
      );
      assert.deepEqual(
        rows.map((l) => `${l.purpose}=${l.accepted}`),
        ["marketing=false", "transacao=true"],
      );
    });
  });

  // ---------------------------- KAM-343, fase 4: o colega em pausa e o «PARAR» com humano

  describe("o colega em pausa e o «PARAR» com um colega (KAM-343, fase 4)", () => {
    it("**em `pausada`, o «Falar com um colega» abre a passagem sem prova nem aviso** (decisao 3A, achado 3)", async () => {
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      const { gate, enviadas } = gateDe(tenantA);
      const pedidos: unknown[][] = [];
      const porta = consentimentoPelaMaquina({
        gate: () => gate,
        maquina: { disparar: async () => Promise.reject(new Error("nao devia disparar")) },
        colega: async (...a) => void pedidos.push(a),
      });
      const r = await porta({
        tenantId: tenantA,
        contactId: contacto,
        conversationId: conversa,
        channelId: canalA,
        phoneNumberId: pnidA,
        wamid: wamid("COLEGA"),
        hora: HORA,
        botao: BOTAO_DO_COLEGA,
        texto: null,
        modo: "pausada",
      });
      assert.deepEqual(r, { invocaAgr: false, modo: "humano" });
      assert.equal(pedidos.length, 1);
      assert.equal((pedidos[0]?.[3] as { pedido?: string }).pedido, "colega");
      // Nenhuma prova de um aviso que o cliente nao viu, e nenhum aviso.
      const { rows } = await admin.query("SELECT 1 FROM platform.consent_event WHERE tenant_id = $1 AND contact_id = $2", [
        tenantA,
        contacto,
      ]);
      assert.equal(rows.length, 0);
      assert.equal(enviadas.length, 0);
    });

    it("**o «PARAR» com um colega a responder revoga, pausa, e chega ao colega em `humano`** (criterio 9, achado 1)", async () => {
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      const { gate, modos } = gateDe(tenantA);
      const entregas: (Modo | null)[] = [];
      const base: ClienteDoChr = {
        query: async (sql: string) => {
          if (sql.includes("INSERT INTO platform.conversations")) return { rows: [{ id: conversa, mode: "humano" }] };
          if (/SELECT\s+papel\s+FROM\s+platform\.contacts/i.test(sql)) return { rows: [{ papel: "cliente" }] };
          return { rows: [] };
        },
      };
      const entrega: EntregaDoChr = {
        agr: async () => Promise.reject(new Error("o AGR nao corre")),
        dono: async (e) => void entregas.push(e.modo),
      };
      const chr = new Chr({
        resolvedor: new ResolvedorDeCanal({ query: async () => ({ rows: [linhaDeCanal({ tenant_id: tenantA, channel_id: canalA })] }) }),
        contacto: async () => ({ contactId: contacto }),
        entrega,
        quarentena: async () => {},
        metricas: new MetricasDoChr(),
        comTenant: async (_t, trabalho) => trabalho(base),
        modos: async () => "humano",
        consentimento: consentimentoPelaMaquina({
          gate: () => gate,
          maquina: { disparar: async () => Promise.reject(new Error("nao devia disparar")) },
        }),
      });
      const r = await chr.tratar(mensagemDe({ texto: "Parar.", hora: HORA, eventKey: wamid("PARAR"), phoneNumberId: pnidA }) as never);
      assert.equal(r.desfecho, "entregue_ao_dono");
      assert.deepEqual(modos, ["pausada"]);
      // O colega ve o «PARAR» no Chatwoot: a entrega vai em `humano`, que e o que o espelho leva.
      assert.deepEqual(entregas, ["humano"]);
      const { rows } = await admin.query<{ purpose: string; accepted: boolean }>(
        "SELECT purpose, accepted FROM platform.consent_actual WHERE tenant_id = $1 AND contact_id = $2",
        [tenantA, contacto],
      );
      assert.deepEqual(rows.map((l) => `${l.purpose}=${l.accepted}`), ["marketing=false"]);
    });

    it("**a pergunta do primeiro contacto e a que o AGR recebe depois do «Continuar»** (decisao 5A)", async () => {
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      const { gate, enviadas } = gateDe(tenantA);
      const real = bdDe(tenantA);
      const base: ClienteDoChr = {
        query: async (sql: string, valores?: readonly unknown[]) => {
          if (sql.includes("INSERT INTO platform.conversations")) return { rows: [{ id: conversa, mode: "bot" }] };
          if (/SELECT\s+papel\s+FROM\s+platform\.contacts/i.test(sql)) return { rows: [{ papel: "cliente" }] };
          // O texto e a pergunta pendente, na base a serio.
          return real.query(sql, valores) as never;
        },
      };
      const aoAgr: AgentInvocation[] = [];
      const chr = new Chr({
        resolvedor: new ResolvedorDeCanal({ query: async () => ({ rows: [linhaDeCanal({ tenant_id: tenantA, channel_id: canalA })] }) }),
        contacto: async () => ({ contactId: contacto }),
        entrega: { agr: async (i) => void aoAgr.push(i), dono: async () => Promise.reject(new Error("nao vai ao dono")) },
        quarentena: async () => {},
        metricas: new MetricasDoChr(),
        comTenant: async (_t, trabalho) => trabalho(base),
        consentimento: consentimentoPelaMaquina({
          gate: () => gate,
          maquina: { disparar: async () => Promise.reject(new Error("nao devia disparar")) },
        }),
      });
      const pergunta = wamid("PERGUNTA");
      const primeiro = await chr.tratar(mensagemDe({ texto: "tem arroz?", hora: HORA, eventKey: pergunta, phoneNumberId: pnidA }) as never);
      assert.equal(primeiro.desfecho, "barrado_pelo_consentimento");
      assert.equal(enviadas.length, 1);
      const r = await chr.tratar(
        mensagemDe({ waType: "interactive", botao: "continuar", hora: HORA, eventKey: wamid("CONTINUAR"), phoneNumberId: pnidA }) as never,
      );
      assert.equal(r.desfecho, "encaminhado");
      assert.equal(aoAgr.length, 1);
      assert.equal(aoAgr[0]?.message_id, messageIdDe(tenantA, pergunta));
      assert.equal(aoAgr[0]?.type, "text");
      assert.equal(aoAgr[0]?.botao, undefined);
      // O segundo «Continuar» ja nao grava consentimento, e nao responde outra vez a pergunta.
      await chr.tratar(
        mensagemDe({ waType: "interactive", botao: "continuar", hora: HORA, eventKey: wamid("CONTINUAR2"), phoneNumberId: pnidA }) as never,
      );
      assert.equal(aoAgr.length, 2);
      assert.equal(aoAgr[1]?.message_id, undefined);
      assert.equal(aoAgr[1]?.botao, "continuar");
    });

    it("com o colega a responder, uma mensagem que nao e «PARAR» nao passa pelo gate", async () => {
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      const tratados: unknown[] = [];
      const entregas: (Modo | null)[] = [];
      const base: ClienteDoChr = {
        query: async (sql: string) => {
          if (sql.includes("INSERT INTO platform.conversations")) return { rows: [{ id: conversa, mode: "humano" }] };
          if (/SELECT\s+papel\s+FROM\s+platform\.contacts/i.test(sql)) return { rows: [{ papel: "cliente" }] };
          return { rows: [] };
        },
      };
      const chr = new Chr({
        resolvedor: new ResolvedorDeCanal({ query: async () => ({ rows: [linhaDeCanal({ tenant_id: tenantA, channel_id: canalA })] }) }),
        contacto: async () => ({ contactId: contacto }),
        entrega: { agr: async () => {}, dono: async (e) => void entregas.push(e.modo) },
        quarentena: async () => {},
        metricas: new MetricasDoChr(),
        comTenant: async (_t, trabalho) => trabalho(base),
        modos: async () => "humano",
        consentimento: async (p) => {
          tratados.push(p);
          return { invocaAgr: false, modo: "pausada" };
        },
      });
      await chr.tratar(mensagemDe({ texto: "pode parar de me mandar isso?", hora: HORA, eventKey: wamid("FRASE") }) as never);
      assert.deepEqual(tratados, []);
      assert.deepEqual(entregas, ["humano"]);
    });
  });

  describe("as tres leituras do anfitriao do HND (KAM-343, fase 4, achado 7)", () => {
    const T = new Date("2026-12-13T10:00:00.000Z");
    const em = (ms: number) => new Date(T.getTime() + ms);

    async function saida(conversa: string, contacto: string, chave: string, estado: string, quando: Date): Promise<void> {
      await admin.query(
        "INSERT INTO platform.outbound_messages " +
          "(tenant_id, channel_id, contact_id, conversation_id, idempotency_key, kind, state, created_at) " +
          "VALUES ($1, $2, $3, $4, $5, 'service', $6, $7)",
        [tenantA, canalA, contacto, conversa, chave, estado, quando],
      );
    }

    async function prova(contacto: string, purpose: string, accepted: boolean, quando: Date): Promise<void> {
      await admin.query(
        "INSERT INTO platform.consent_event " +
          "(tenant_id, contact_id, purpose, text_version, accepted, canal, evidence_hash, ocorrido_em, registado_em) " +
          "VALUES ($1, $2, $3, 'v1', $4, 'whatsapp', $5, $6, $6)",
        [tenantA, contacto, purpose, accepted, Buffer.from(resumoDoTexto(`${contacto}:${purpose}:${quando.toISOString()}`)), quando],
      );
    }

    type Dispensa = { saiu: boolean; parou: boolean; sem_contacto: boolean };
    const NADA: Dispensa = { saiu: false, parou: false, sem_contacto: false };

    async function dispensada(conversa: string, original: string, tenant = tenantA): Promise<Dispensa> {
      const { rows } = await bdDe(tenant).query<Dispensa>(SQL_REPETICAO_DISPENSADA, [tenant, conversa, original]);
      return rows[0] ?? NADA;
    }

    it("**a repeticao: so conta o que chegou depois da linha falhada, nesta conversa**", async () => {
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      // Uma conversa por contacto e canal (`conversations_tenant_contact_channel_uq`): a outra e de outro contacto.
      const outroContacto = await criarContacto(tenantA);
      const outra = await abrirConversa(tenantA, canalA, outroContacto);
      const original = `aviso:${conversa}:1`;
      await saida(conversa, contacto, original, "failed", T);
      // Antes da falha, falhada depois, calada depois, e noutra conversa: nada disto e «saiu».
      await saida(conversa, contacto, `antes:${conversa}`, "read", em(-60_000));
      await saida(conversa, contacto, `${original}:r1`, "failed", em(60_000));
      await saida(conversa, contacto, `calada:${conversa}`, "suppressed_by_human", em(90_000));
      await saida(outra, outroContacto, `outra:${outra}`, "sent", em(120_000));
      assert.deepEqual(await dispensada(conversa, original), NADA);
      // Uma repeticao que chegou ao cliente dispensa as seguintes.
      await saida(conversa, contacto, `${original}:r2`, "sent", em(300_000));
      assert.equal((await dispensada(conversa, original)).saiu, true);
    });

    it("**a repeticao: um «PARAR» depois da falha dispensa-a, um antes nao; sem a original, tenta**", async () => {
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      const original = `aviso:${conversa}:1`;
      await saida(conversa, contacto, original, "failed", T);
      await prova(contacto, "marketing", false, em(-60_000));
      await prova(contacto, "transacao", false, em(30_000));
      assert.deepEqual(await dispensada(conversa, original), NADA);
      await prova(contacto, "marketing", false, em(30_000));
      assert.equal((await dispensada(conversa, original)).parou, true);
      assert.deepEqual(await dispensada(conversa, `aviso:${conversa}:9`), NADA);
    });

    it("**a repeticao: sem a conversa, com o contacto apagado, ou de outro tenant, nao ha a quem repetir (KAM-524)**", async () => {
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      const original = `aviso:${conversa}:1`;
      await saida(conversa, contacto, original, "failed", T);
      assert.equal((await dispensada(conversa, original)).sem_contacto, false);
      assert.equal((await dispensada(conversa, original, tenantB)).sem_contacto, true);
      // O contacto que pediu para ser apagado fica na base, com a data.
      await admin.query("UPDATE platform.contacts SET phone_hmac = NULL, hmac_kid = NULL, erased_at = now() WHERE contact_id = $1", [contacto]);
      assert.equal((await dispensada(conversa, original)).sem_contacto, true);
      // Fundido noutro, vale quem ficou: vivo, repete-se; apagado, nao.
      const [absorvido, ficou] = [await criarContacto(tenantA), await criarContacto(tenantA)];
      const pendurada = await abrirConversa(tenantA, canalA, absorvido);
      await admin.query("UPDATE platform.contacts SET merged_into = $2, merged_at = now() WHERE contact_id = $1", [absorvido, ficou]);
      assert.equal((await dispensada(pendurada, original)).sem_contacto, false);
      await admin.query("UPDATE platform.contacts SET phone_hmac = NULL, hmac_kid = NULL, erased_at = now() WHERE contact_id = $1", [ficou]);
      assert.equal((await dispensada(pendurada, original)).sem_contacto, true);
      // A conversa que ja nao existe: a limpeza das medicoes, ou a purga de uma loja que saiu.
      assert.equal((await dispensada(randomUUID(), original)).sem_contacto, true);
    });

    it("**a mensagem devida: dispensa-a outra que chegou, um «PARAR», ou a passagem fechada (KAM-487)**", async () => {
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      const chave = `hnd:${conversa}:msg`;
      const passagem = randomUUID();
      const ler = async (handoff: string | null) =>
        (
          await bdDe(tenantA).query<{ saiu: boolean; parou: boolean; passou: boolean }>(SQL_MENSAGEM_DISPENSADA, [
            tenantA, conversa, new Date(T), handoff, chave,
          ])
        ).rows[0];
      await admin.query("UPDATE platform.conversations SET last_inbound_at = $2 WHERE id = $1", [conversa, em(-60_000)]);
      // Antes da falha, falhada, calada, ou a propria linha: nada disto chegou ao cliente depois.
      await saida(conversa, contacto, `antes:${conversa}`, "read", em(-60_000));
      await saida(conversa, contacto, `falhou:${conversa}`, "failed", em(60_000));
      await saida(conversa, contacto, `calada:${conversa}`, "suppressed_by_human", em(60_000));
      await saida(conversa, contacto, chave, "sent", em(60_000));
      await prova(contacto, "marketing", false, em(-60_000));
      assert.deepEqual(await ler(null), { saiu: false, parou: false, passou: false });
      // Um aviso da pausa numa conversa que um colega ja recebeu.
      await admin.query("UPDATE platform.conversations SET mode = 'humano' WHERE id = $1", [conversa]);
      assert.equal((await ler(null))?.passou, true);
      // A passagem aberta deve a mensagem mesmo a quem voltou a escrever; fechada, ja nao.
      await admin.query(
        `INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, status, motivo)
         VALUES ($1, $2, $3, 'waiting', 'ensaio')`,
        [passagem, tenantA, conversa],
      );
      await admin.query("UPDATE platform.conversations SET last_inbound_at = $2 WHERE id = $1", [conversa, em(60_000)]);
      assert.equal((await ler(passagem))?.passou, false);
      assert.equal((await ler(null))?.passou, true);
      // Quem respondeu pela app do WhatsApp nao deixa linha de saida.
      const humano = "UPDATE platform.conversations SET last_human_activity_at = $2 WHERE id = $1";
      await admin.query(humano, [conversa, em(-1)]);
      assert.equal((await ler(passagem))?.passou, false);
      await admin.query(humano, [conversa, em(1)]);
      assert.equal((await ler(passagem))?.passou, true);
      await admin.query("UPDATE platform.conversations SET last_human_activity_at = NULL WHERE id = $1", [conversa]);
      await admin.query("UPDATE platform.handoffs SET status = 'resumed', resumed_at = now() WHERE handoff_id = $1", [passagem]);
      assert.equal((await ler(passagem))?.passou, true);
      await saida(conversa, contacto, `colega:${conversa}`, "sent", em(60_000));
      await prova(contacto, "marketing", false, em(30_000));
      assert.deepEqual(await ler(passagem), { saiu: true, parou: true, passou: true });
    });

    it("**o tecto 6A: so a ultima repeticao falhada de cada aviso, de todas as pausas, nesta conversa**", async () => {
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      const outroContacto = await criarContacto(tenantA);
      const outra = await abrirConversa(tenantA, canalA, outroContacto);
      const esgotados = async () =>
        Number(
          (await bdDe(tenantA).query<{ esgotados: string }>(SQL_AVISOS_ESGOTADOS, [tenantA, conversa, `aviso:${conversa}:%:r3%`]))
            .rows[0]?.esgotados,
        );
      await saida(conversa, contacto, `aviso:${conversa}:1`, "failed", T);
      await saida(conversa, contacto, `aviso:${conversa}:1:r1`, "failed", em(60_000));
      await saida(conversa, contacto, `aviso:${conversa}:1:r3`, "failed", em(120_000));
      // Uma r3 que saiu, a r3 de outro prefixo, e a de outra conversa: nao contam.
      await saida(conversa, contacto, `aviso:${conversa}:2:r3`, "sent", em(180_000));
      await saida(conversa, contacto, `parar:${conversa}:1:r3`, "failed", em(200_000));
      await saida(outra, outroContacto, `aviso:${outra}:1:r3`, "failed", em(220_000));
      assert.equal(await esgotados(), 1);
      // A de um aviso em pausa conta.
      await saida(conversa, contacto, `aviso:${conversa}:3:r3:pausa`, "failed", em(240_000));
      assert.equal(await esgotados(), 2);
    });

    it("**a pergunta pendente: a ultima mensagem a que so o gate respondeu** (KAM-343, decisao 5A)", async () => {
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      const agora = Date.now();
      const quando = (ms: number) => new Date(agora + ms);
      async function texto(q: Date): Promise<string> {
        const { rows } = await admin.query<{ message_id: string }>(
          "INSERT INTO platform.agent_messages (tenant_id, contact_id, conversation_id, canal, texto, criado_at) " +
            "VALUES ($1, $2, $3, 'whatsapp', 'ensaio', $4) RETURNING message_id::text",
          [tenantA, contacto, conversa, q],
        );
        return rows[0]?.message_id ?? "";
      }
      const pendente = async () =>
        (await bdDe(tenantA).query<{ message_id: string }>(SQL_PERGUNTA_PENDENTE, [tenantA, conversa])).rows[0]
          ?.message_id ?? null;

      assert.equal(await pendente(), null);
      // Uma pergunta antiga (mais de 24 h) nao conta.
      await texto(quando(-25 * 3_600_000));
      assert.equal(await pendente(), null);
      // A pergunta com o aviso, a repeticao e o «Saber mais» depois: continua pendente.
      const pergunta = await texto(quando(-120_000));
      await saida(conversa, contacto, `aviso:${conversa}:1`, "sent", quando(-110_000));
      await saida(conversa, contacto, `aviso:${conversa}:1:r1`, "sent", quando(-100_000));
      await saida(conversa, contacto, `enviar_politica:wamid.SM`, "sent", quando(-90_000));
      assert.equal(await pendente(), pergunta);
      // Uma resposta qualquer depois dela: ja foi respondida.
      await saida(conversa, contacto, `resposta:${conversa}`, "sent", quando(-60_000));
      assert.equal(await pendente(), null);
    });

    it("**o «PARAR» desde um instante, e desde que a passagem abriu**", async () => {
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      const passagem = `h-parou-${conversa}`;
      await admin.query(
        "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, motivo, opened_at) VALUES ($1, $2, $3, 'ensaio', $4)",
        [passagem, tenantA, conversa, T],
      );
      const desde = async (quando: Date) =>
        (await bdDe(tenantA).query<{ parou: boolean }>(SQL_PAROU_DESDE, [tenantA, conversa, quando])).rows[0]?.parou;
      const naPassagem = async () =>
        (await bdDe(tenantA).query<{ parou: boolean }>(SQL_PAROU_NA_PASSAGEM, [tenantA, passagem])).rows[0]?.parou;
      await prova(contacto, "marketing", false, em(-60_000));
      await prova(contacto, "marketing", true, em(60_000));
      assert.equal(await desde(T), false);
      assert.equal(await naPassagem(), false);
      await prova(contacto, "marketing", false, em(120_000));
      assert.equal(await desde(T), true);
      assert.equal(await desde(em(180_000)), false);
      assert.equal(await naPassagem(), true);
    });
  });

  // ------------------------------------------- a conversa em pausa (KAM-329)

  describe("a conversa em `pausada` (KAM-329, criterio 4)", () => {
    /** A entrada em `pausada`, como a maquina a deixa: o `mode_changed` v3 no outbox. */
    async function pausar(tenant: string, conversa: string): Promise<void> {
      await bdDe(tenant).query(SQL_EMITIR_MODE_CHANGED, [
        "conversation.mode_changed",
        3,
        tenant,
        "conversa",
        conversa,
        JSON.stringify({ thread_id: `thr-${conversa}`, modo: "pausada" }),
      ]);
    }

    it("**um aviso que falhou nao conta para o tecto** (KAM-343, decisao 2A)", async () => {
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      const quem = { tenant: tenantA, contacto, conversa, canal: canalA, pnid: pnidA };
      const { gate } = gateDe(tenantA);
      const texto: Entrada = { tipo: "texto", texto: "ola" };
      await gate.tratar(mensagem(texto, quem, "F1"));
      await gate.tratar(mensagem(texto, quem, "F2"));
      // O primeiro aviso nao chegou ao cliente: a Meta recusou-o.
      await admin.query(
        "UPDATE platform.outbound_messages SET state = 'failed' WHERE id = (SELECT id FROM platform.outbound_messages " +
          "WHERE tenant_id = $1 AND conversation_id = $2 ORDER BY created_at LIMIT 1)",
        [tenantA, conversa],
      );
      const r = await gate.tratar(mensagem(texto, quem, "F3"));
      assert.equal(r.accao, "enviar_aviso", "com o falhado a contar, passava a humano sem o cliente ver dois avisos");
      const { rows } = await admin.query<{ n: string }>(
        "SELECT count(*)::text AS n FROM platform.outbound_messages WHERE tenant_id = $1 AND conversation_id = $2",
        [tenantA, conversa],
      );
      assert.equal(rows[0]?.n, "3");
      // Com dois que chegaram, a mensagem seguinte passa a uma pessoa (o tecto do criterio 3).
      assert.equal((await gate.tratar(mensagem(texto, quem, "F4"))).accao, "passar_a_humano");
    });

    it("o «Saber mais» nao gasta um dos dois avisos", async () => {
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      const quem = { tenant: tenantA, contacto, conversa, canal: canalA, pnid: pnidA };
      const { gate } = gateDe(tenantA);
      const texto: Entrada = { tipo: "texto", texto: "ola" };
      await gate.tratar(mensagem(texto, quem, "S1"));
      assert.equal((await gate.tratar(mensagem({ tipo: "botao", id: "saber_mais" }, quem, "S2"))).accao, "enviar_politica");
      assert.equal((await gate.tratar(mensagem(texto, quem, "S3"))).accao, "enviar_aviso");
    });

    for (const emPausa of [false, true]) {
      it(`**a mensagem repetida da um so aviso e a mesma decisao** (KAM-466), ${emPausa ? "em pausa" : "fora da pausa"}`, async () => {
        const contacto = await criarContacto(tenantA);
        const conversa = await abrirConversa(tenantA, canalA, contacto);
        const quem = { tenant: tenantA, contacto, conversa, canal: canalA, pnid: pnidA };
        if (emPausa) await pausar(tenantA, conversa);
        const { gate, modos } = gateDe(tenantA);
        const texto: Entrada = { tipo: "texto", texto: "ola" };
        // Em pausa, um «Continuar» sem aviso recebe o aviso: repetido, nao pode reactivar com o aviso dele proprio.
        const entradas: readonly (readonly [Entrada, string])[] = [[emPausa ? { tipo: "botao", id: "continuar" } : texto, "R1"], [texto, "R2"]];
        for (const [entrada, marca] of entradas) {
          const recebida = mensagem(entrada, quem, marca);
          for (let vez = 1; vez <= 3; vez += 1) {
            const r = await gate.tratar(recebida, { emPausa });
            assert.equal(r.accao, "enviar_aviso", `${marca}, vez ${vez}`);
          }
        }
        const { rows } = await admin.query<{ n: string }>(
          "SELECT count(*)::text AS n FROM platform.outbound_messages WHERE conversation_id = $1",
          [conversa],
        );
        assert.equal(rows[0]?.n, "2", "um aviso por mensagem");
        assert.deepEqual(modos, [], "o aviso da propria mensagem nao a leva a uma pessoa");
        // E a terceira mensagem, essa, vai a uma pessoa: os dois de antes contam.
        assert.equal((await gate.tratar(mensagem(texto, quem, "R3"), { emPausa })).accao, "passar_a_humano");
      });
    }

    it("**um «PARAR» que se aplica tarde nao desfaz o que o cliente fez depois** (KAM-466)", async () => {
      const parar: Entrada = { tipo: "texto", texto: "PARAR" };
      const depois: readonly (readonly [string, (quem: { contacto: string; conversa: string }) => Promise<unknown>, boolean])[] = [
        ["nada", async () => {}, true],
        ["um «Continuar» de antes", async ({ contacto }) => admin.query("UPDATE platform.consent_event SET registado_em = registado_em - interval '1 hour' WHERE contact_id = $1 AND accepted", [contacto]), true],
        ["pediu uma pessoa", async ({ conversa }) => admin.query(
          "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, motivo, status) VALUES ($1, $2, $3, 'm', 'waiting')",
          [`hid-parar-${conversa}`, tenantA, conversa],
        ), false],
      ];
      for (const [nome, fazer, pausa] of depois) {
        const contacto = await criarContacto(tenantA);
        const conversa = await abrirConversa(tenantA, canalA, contacto);
        const quem = { tenant: tenantA, contacto, conversa, canal: canalA, pnid: pnidA };
        const { gate, modos } = gateDe(tenantA);
        await gate.tratar(mensagem({ tipo: "botao", id: "continuar" }, quem, "P0"));
        const dita = mensagem(parar, quem, "P1");
        assert.equal((await gate.tratar(dita)).pausaAConversa, true);
        await fazer({ contacto, conversa });
        modos.length = 0;
        const repetida = await gate.tratar(dita);
        assert.deepEqual([repetida.pausaAConversa, repetida.invocaAgr, modos.length], [pausa, false, pausa ? 1 : 0], nome);
      }
      // E o «Continuar» que veio a seguir ao «PARAR».
      const contacto = await criarContacto(tenantA);
      const quem = { tenant: tenantA, contacto, conversa: await abrirConversa(tenantA, canalA, contacto), canal: canalA, pnid: pnidA };
      const { gate } = gateDe(tenantA);
      const dita = mensagem(parar, quem, "P2");
      await gate.tratar(dita);
      await gate.tratar(mensagem({ tipo: "botao", id: "continuar" }, quem, "P3"));
      assert.equal((await gate.tratar(dita)).pausaAConversa, false);
    });

    it("**o tecto e o «Continuar» contam so os avisos da pausa corrente**", async () => {
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      const quem = { tenant: tenantA, contacto, conversa, canal: canalA, pnid: pnidA };
      const { gate } = gateDe(tenantA);
      const texto: Entrada = { tipo: "texto", texto: "ola" };
      const continuar: Entrada = { tipo: "botao", id: "continuar" };

      // Dois avisos antes da pausa: com o tecto a contar toda a vida da
      // conversa, a primeira mensagem em pausa ia a humano sem aviso nenhum.
      await gate.tratar(mensagem(texto, quem, "Q1"));
      await gate.tratar(mensagem(texto, quem, "Q2"));
      await pausar(tenantA, conversa);

      // Um «Continuar» do aviso de antes da pausa nao reactiva: recebe o aviso.
      const velho = await gate.tratar(mensagem(continuar, quem, "Q3"), { emPausa: true });
      assert.equal(velho.accao, "enviar_aviso");
      const aviso = await gate.tratar(mensagem(texto, quem, "Q4"), { emPausa: true });
      assert.equal(aviso.accao, "enviar_aviso", "o tecto conta so os avisos desta pausa");
      const chaves = await admin.query<{ k: string }>(
        "SELECT idempotency_key AS k FROM platform.outbound_messages " +
          "WHERE conversation_id = $1 ORDER BY created_at, idempotency_key",
        [conversa],
      );
      assert.deepEqual(
        chaves.rows.map((l) => l.k.replace(/[0-9a-f]{32}/, "#")),
        ["#", "#", "#:pausa", "#:pausa"].map((fim) => `aviso:${conversa}:${fim}`),
      );

      // Depois do aviso em pausa, o «Continuar» autoriza.
      const sim = await gate.tratar(mensagem(continuar, quem, "Q5"), { emPausa: true });
      assert.equal(sim.invocaAgr, true);

      // Uma pausa nova: o «Continuar» da pausa anterior ja nao serve.
      await pausar(tenantA, conversa);
      const outra = await gate.tratar(mensagem(continuar, quem, "Q6"), { emPausa: true });
      assert.equal(outra.accao, "enviar_aviso");
      assert.equal(outra.invocaAgr, false);
    });
  });

  // ---------------------------------------------- a versao vigente (criterio 7)

  describe("a versao vigente do texto (criterio 7)", () => {
    it("**uma versao com data futura nao vigora**", async () => {
      await publicarTexto("v9", `${MARCADOR} ainda nao vale`, "2099-01-01T00:00:00Z");
      const { gate } = gateDe(tenantA);
      const vigente = await gate.textoVigente();
      assert.equal(vigente?.version, "v1", "a futura nao e a vigente");
      await admin.query("DELETE FROM platform.consent_texts WHERE version = 'v9'");
    });

    it("**subir a versao obriga a re-avisar quem ja tinha consentido**", async () => {
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      const quem = { tenant: tenantA, contacto, conversa, canal: canalA, pnid: pnidA };
      await gateDe(tenantA).gate.tratar(
        mensagem({ tipo: "botao", id: "continuar" }, quem, "V1"),
      );

      // A versao nova entra com data **anterior** ao relogio do ensaio.
      await publicarTexto("v2", `${MARCADOR} tem texto novo`, "2026-10-01T00:00:00Z");
      const { gate } = gateDe(tenantA);
      const r = await gate.tratar(
        mensagem({ tipo: "texto", texto: "bom dia" }, quem, "V2"),
      );

      assert.equal(r.versao, "v2");
      assert.equal(r.estado, "desactualizado");
      assert.equal(r.accao, "enviar_aviso");
      assert.equal(r.invocaAgr, false);
      await admin.query("DELETE FROM platform.consent_texts WHERE version = 'v2'");
    });

    it("**os avisos de um texto anterior nao contam para o tecto do texto novo** (KAM-343, decisao 2A)", async () => {
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      const quem = { tenant: tenantA, contacto, conversa, canal: canalA, pnid: pnidA };
      const texto: Entrada = { tipo: "texto", texto: "ola" };
      await gateDe(tenantA).gate.tratar(mensagem(texto, quem, "T1"));
      await gateDe(tenantA).gate.tratar(mensagem(texto, quem, "T2"));
      // Os dois avisos sao do texto `v1`, de antes da `v2` entrar em vigor.
      await admin.query(
        "UPDATE platform.outbound_messages SET created_at = '2026-09-01T00:00:00Z' " +
          "WHERE tenant_id = $1 AND conversation_id = $2",
        [tenantA, conversa],
      );
      await publicarTexto("v2", `${MARCADOR} tem texto novo`, "2026-10-01T00:00:00Z");
      const r = await gateDe(tenantA).gate.tratar(mensagem(texto, quem, "T3"));
      assert.equal(r.versao, "v2");
      assert.equal(r.accao, "enviar_aviso", "com os da v1 a contar, passava a humano sem mostrar a v2");
      await admin.query("DELETE FROM platform.consent_texts WHERE version = 'v2'");
    });

    it("**duas provas do mesmo trio: o estado e o da ultima**", async () => {
      // **Esta e a asserção que prende a leitura pela vista, e nao havia
      // nenhuma.** A mutacao que trocou o `consent_actual` pela
      // `consent_event` no `SQL_ESTADO` **sobreviveu** a primeira passagem da
      // prova, e a razao e que com **uma** linha por trio as duas consultas
      // dao o mesmo: o `DISTINCT ON` da vista so se distingue de um `SELECT`
      // sobre a tabela quando ha duas.
      //
      // E duas ha, e no caminho mais normal que existe: o contacto aceita a
      // `v1`, o texto sobe para a `v2`, ele aceita outra vez. Sem a ordem da
      // vista, a tabela devolve as duas linhas **sem ordem garantida** e o
      // `rows[0]` pode ser a `v1` — o estado ficava `desactualizado` para
      // sempre e o aviso repetia-se para sempre.
      const contacto = await criarContacto(tenantA);
      const conversa = await abrirConversa(tenantA, canalA, contacto);
      const quem = { tenant: tenantA, contacto, conversa, canal: canalA, pnid: pnidA };

      await gateDe(tenantA).gate.tratar(
        mensagem({ tipo: "botao", id: "continuar" }, quem, "D1"),
      );
      await publicarTexto("v2", `${MARCADOR} tem texto novo`, "2026-10-01T00:00:00Z");
      const segunda = await gateDe(tenantA).gate.tratar(
        mensagem({ tipo: "botao", id: "continuar" }, quem, "D2"),
      );
      assert.equal(segunda.versao, "v2");
      assert.equal(segunda.registou, true, "a segunda prova e de outra versao");

      // **Duas linhas na tabela, uma na vista, e a da vista e a `v2`.**
      const cru = await admin.query<{ n: string; instantes: string }>(
        "SELECT count(*)::text AS n, count(DISTINCT ocorrido_em)::text AS instantes " +
          "FROM platform.consent_event " +
          "WHERE contact_id = $1 AND purpose = 'transacao'",
        [contacto],
      );
      assert.equal(cru.rows[0]?.n, "2");
      // **As duas partilham o `ocorrido_em`, e e isso que torna este teste uma
      // prova do desempate.** O relogio do ensaio e fixo, e na realidade a hora
      // que a Meta manda tem resolucao de **segundos**: dois cliques no mesmo
      // segundo empatam. Foi este empate que fez a primeira versao da vista
      // escolher pelo `uuid` — a `v2` na minha maquina e a `v1` no CI, com os
      // mesmos dados —, e e o `registado_em` que o resolve.
      assert.equal(cru.rows[0]?.instantes, "1", "o ensaio devia empatar no instante");
      const vista = await admin.query<{ text_version: string }>(
        "SELECT text_version FROM platform.consent_actual " +
          "WHERE contact_id = $1 AND purpose = 'transacao'",
        [contacto],
      );
      assert.equal(vista.rows.length, 1);
      assert.equal(vista.rows[0]?.text_version, "v2");

      // E o estado que o gate le e `valido`, pelo que a mensagem seguinte segue.
      const terceira = await gateDe(tenantA).gate.tratar(
        mensagem({ tipo: "texto", texto: "quanto custa?" }, quem, "D3"),
      );
      assert.equal(terceira.estado, "valido");
      assert.equal(terceira.invocaAgr, true);
      await admin.query("DELETE FROM platform.consent_texts WHERE version = 'v2'");
    });

    it("**sem versao vigente nao envia nada e nao autoriza**", async () => {
      // A `0015` cria a tabela **vazia**: o texto esta a confirmar por parecer.
      await admin.query("DELETE FROM platform.consent_texts");
      const { gate, enviadas, metricas } = gateDe(tenantA);
      const r = await gate.tratar(
        mensagem({ tipo: "botao", id: "continuar" }, de(true), "Z"),
      );

      assert.equal(r.invocaAgr, false);
      assert.equal(r.versao, null);
      assert.deepEqual(enviadas, []);
      assert.equal(metricas.ler()["consent_blocked_total:enviar_aviso"], 1);
      await publicarTexto("v1", TEXTO, "2026-01-01T00:00:00Z");
    });
  });

  // -------------- isolamento (Testes Requeridos: X-03 sobre consent_event)

  describe("isolamento (Testes Requeridos: X-03 sobre consent_event)", () => {
    it("**a vista nao mostra o estado de B com o contexto de A**", async () => {
      // **O que o `security_invoker = true` compra, medido pelo caminho do
      // modulo.** Sem a opcao, a vista corria como o dono e a RLS passava a
      // depender do `FORCE`.
      await gateDe(tenantB).gate.tratar(
        mensagem({ tipo: "botao", id: "continuar" }, de(false), "B1"),
      );
      const provasDeB = await provasDe(tenantB);
      assert.ok(provasDeB.length > 0, "B devia ter prova");

      // A `GestaoDeCanal` de A a perguntar pelo contacto de B: a vista nao
      // responde, e o estado sai `ausente`.
      const { gate } = gateDe(tenantA);
      assert.equal(await gate.estado(tenantA, contactoB, "v1"), "ausente");
      // E com o contexto de A, a consulta directa a vista tambem nao ve.
      await definirContexto(app, tenantA);
      const { rows } = await app.query(
        "SELECT contact_id FROM platform.consent_actual WHERE contact_id = $1",
        [contactoB],
      );
      assert.deepEqual(rows, []);
    });

    it("**uma prova de A nao pode apontar para um contacto de B** (FK composta)", async () => {
      // A RLS protege a leitura; a integridade e da FK, e esta leva o
      // `tenant_id` nos dois lados.
      await definirContexto(app, tenantA);
      await assert.rejects(
        () =>
          app.query(SQL_REGISTAR, [
            tenantA,
            contactoB,
            "transacao",
            "v1",
            true,
            "whatsapp",
            Buffer.from(resumoDoTexto("cruzado")),
            HORA,
          ]),
        (erro: { code?: string }) => erro.code === "23503",
      );
    });
  });

  // ------------------------------------- o append-only, pelo privilegio

  describe("o append-only: o privilegio nem existe (criterio 6)", () => {
    it("**o kamba_app nao tem UPDATE em consent_event**", async () => {
      // Isto e o oposto de um teste de politica: nao se afirma que o modulo nao
      // corrige uma prova — afirma-se que **nenhum codigo que corra como
      // `kamba_app` o pode fazer**. Uma prova que se possa corrigir nao e prova.
      await definirContexto(app, tenantA);
      await assert.rejects(
        () =>
          app.query("UPDATE platform.consent_event SET accepted = false WHERE tenant_id = $1", [
            tenantA,
          ]),
        (erro: { code?: string }) => erro.code === "42501",
      );
    });

    it("**nem DELETE**, e e a mesma razao", async () => {
      await definirContexto(app, tenantA);
      await assert.rejects(
        () =>
          app.query("DELETE FROM platform.consent_event WHERE tenant_id = $1", [tenantA]),
        (erro: { code?: string }) => erro.code === "42501",
      );
    });

    it("**nem escreve o texto do aviso**: quem publica uma versao e operacao", async () => {
      await definirContexto(app, tenantA);
      await assert.rejects(
        () =>
          app.query(
            "INSERT INTO platform.consent_texts " +
              "(version, purpose, texto, hash, vigente_desde) " +
              "VALUES ('vx', 'transacao', 'inventado', $1, now())",
            [Buffer.from(resumoDoTexto("x"))],
          ),
        (erro: { code?: string }) => erro.code === "42501",
      );
    });

    it("**o SELECT e o INSERT na prova, esses, existem**", async () => {
      // A metade positiva: sem ela, as tres negativas passavam por uma
      // concessao em falta por inteiro.
      const contacto = await criarContacto(tenantA);
      await definirContexto(app, tenantA);
      const escrita = await app.query(SQL_REGISTAR, [
        tenantA,
        contacto,
        "atendimento",
        "v1",
        true,
        "whatsapp",
        Buffer.from(resumoDoTexto("positiva")),
        HORA,
      ]);
      assert.equal(escrita.rows.length, 1, "o INSERT devia ter escrito");
      const leitura = await app.query(
        "SELECT count(*)::text AS n FROM platform.consent_event WHERE contact_id = $1",
        [contacto],
      );
      assert.equal((leitura.rows[0] as { n: string }).n, "1");
    });
  });
});
