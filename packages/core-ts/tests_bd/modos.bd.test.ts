/**
 * Os modos da conversa contra um PostgreSQL real (KAM-018).
 *
 * **O que só aqui se prova, e não se simula contra uma base falsa:**
 *
 * 1. **O *lock* serializa de verdade.** O `pg_advisory_xact_lock(hash(tenant_id,
 *    contact_id))` do critério 2 só é exclusão mútua se houver duas sessões a
 *    disputá-lo: com uma, as duas chamadas saem em série pela mesma ligação e o
 *    teste prova que o JavaScript é sequencial. Aqui a guarda **bloqueia** à
 *    porta de uma transição em curso e, quando entra, vê o modo já mudado.
 * 2. **A corrida do §10.3, com o relógio nas nossas mãos.** Turno em t0, *echo*
 *    em t0+1 s, resposta pronta em t0+2 s → **0 mensagens enviadas e 1 registo
 *    suprimido**, que é a letra do critério 3.
 * 3. **As 100 intercalações, com semente fixa.** A ordem de cada uma sai de um
 *    PRNG com semente escrita neste ficheiro, e não de `Math.random()`: um teste
 *    de corrida que não se reproduz é um teste que falha uma vez por mês e que
 *    ninguém consegue investigar. O teste corre as 100 **duas vezes** e compara
 *    as sequências de desfecho — é assim que se prova que a semente está fixa.
 * 4. **O silenciamento é por conversa e não por canal** (critério 4). Duas
 *    conversas do **mesmo** canal, uma em `dono` e outra em `bot`: a primeira
 *    suprime, a segunda passa. Com uma base falsa isto não prova nada; aqui
 *    prova que nada no caminho do envio olha para o canal.
 * 5. **0 invocações do AGR em `dono`/`humano`/`pausada`** (critério 5), com o
 *    `Chr` do KAM-014 a ler o modo que **esta** bateria acabou de escrever. É o
 *    único sítio onde os dois módulos se encontram sobre a mesma linha.
 * 6. **O relógio das 24 h conta do `handoffs.opened_at` quando não houve
 *    actividade humana nenhuma** (critério 7). O `COALESCE` do
 *    `SQL_PAUSAR_POR_INACTIVIDADE` liga duas tabelas e um `max`, e nada disso se
 *    prova sem planeador.
 * 7. **O privilégio existe agora, e é por coluna** (revisão `0016`). O oposto de
 *    um teste de política: não se afirma que o código não escreve o modo por
 *    fora, afirma-se o que cada papel **consegue** — e que o `kamba_resolver`
 *    continua a não conseguir.
 * 8. **A RLS recusa o que o código deixaria passar** (X-03). Com o contexto de
 *    A, o modo de B não se lê nem se escreve — e com `FORCE`, nem como dono.
 *
 * O que **não** se mede aqui: a tabela de transições célula a célula, a
 * condição do silêncio, a ordem das instruções e o mapeamento do evento vivem em
 * `tests/modos.transicoes.test.ts` e `tests/modos.test.ts`, porque são funções
 * puras e ordem de chamadas, e uma base real não acrescenta nada à prova.
 *
 * E o que **não existe**: a transição `bot→dono` por *echo* real, que precisa de
 * `smb_message_echoes` (KAM-017), e a métrica `echo_latency_ms`, que pede ≥ 30
 * *echoes* de *staging* com números +244 (R6/L6, KAM-100). Nesta bateria o
 * gatilho `echo_do_dono` é **disparado** pelo ensaio, que é o que a máquina
 * expõe; quem o detecta é o ticket da coexistência.
 */

import assert from "node:assert/strict";
import { after, before, describe, it } from "node:test";

import type pg from "pg";

import {
  Chr,
  SQL_ESCOLHER_O_ASSISTENTE,
  type AgentInvocation,
  type ChannelContext,
  type ComTenant as ComTenantDoChr,
  type EntregaDoChr,
  MODO_POR_OMISSAO,
  MetricasDoChr,
  ResolvedorDeCanal,
  abrirConversa,
} from "../src/chr/index.ts";
import type { EventoDeEntrada } from "../src/entrada/index.ts";
import {
  EsperaPorConversa,
  MaquinaDeModos,
  MetricasDosModos,
  METRICA_SUPRIMIDAS,
  PRAZO_DA_ORFA_MS,
  PRAZO_DA_PASSAGEM_MS,
  SQL_ESCRITO_NA_PASSAGEM,
  SQL_AVISOS_PARADOS,
  PRAZO_DE_DESISTIR_MS,
  PRAZO_DO_AVISO_PARADO_MS,
  SQL_PASSAGENS_A_EXPIRAR,
  SQL_HUMANO_SEM_PASSAGEM,
  SQL_PAUSA_POR_DEGRADACAO,
  SQL_PAUSA_SEM_PARAR,
  SQL_CONVERSA_PARA_MODO,
  SQL_MUDAR_MODO,
  avaliar,
  emitirModoMudado,
  origensDe,
  silencioDaLoja,
  passagemPelaMaquina,
  tratadorDoEcho,
  voltaDaInactividade,
} from "../src/modos/index.ts";
import type { Pedido } from "../src/outbound/index.ts";
import { SQL_REGISTAR_DEGRADADA } from "../src/hnd/index.ts";
import { ESPERA_PELA_CONVERSA_MS, LIMITES_DA_ENTRADA, LIMITES_DO_HND, eLimiteDeEspera } from "../src/ligacoes_pg.ts";
import { comTenant as comTenantReal } from "../src/tenant_guard/index.ts";
import {
  BASE_DESCARTAVEL,
  activarTenant,
  apagarTenant,
  comALinhaTrancada,
  criarCanal,
  criarTenant,
  ligar,
} from "./apoio.ts";

/**
 * A semente das 100 intercalações. **Fixa, e escrita aqui.**
 *
 * É regra desta casa e não preferência: um `Math.random()` num teste de corrida
 * dá um teste que falha uma vez por mês e que nunca se reproduz. Com a semente
 * no ficheiro, a sequência de intercalações é a mesma em todas as máquinas e em
 * todas as execuções — e o teste `as 100 intercalacoes sao reproduziveis` é o
 * que impede alguém de a trocar por um relógio sem notar.
 */
const SEMENTE = 0x4b414d18; // "KAM" + 0x18, que é 24 — o número do ticket.

/** Quantas intercalações. O número está no critério 3. */
const INTERCALACOES = 100;

/** `mulberry32`: um PRNG de 32 bits, determinístico e de três linhas. */
function prng(semente: number): () => number {
  let estado = semente >>> 0;
  return () => {
    estado = (estado + 0x6d2b79f5) >>> 0;
    let t = estado;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** O `t0` de todos os ensaios de corrida. Fixo, para o relógio ser nosso. */
const T0 = new Date("2026-11-02T14:00:00.000Z");
/** O *echo* chega em t0+1 s (critério 3). */
const T_ECHO = new Date(T0.getTime() + 1_000);

describe("os modos da conversa contra a base", () => {
  let admin: pg.Client;
  let app: pg.Client;
  // **Uma segunda e uma terceira ligacao de `kamba_app`**, e nao e luxo: o
  // `comTenant` do `tenant_guard` recusa dois usos concorrentes da mesma
  // ligacao (`LigacaoEmUsoError`), e um *advisory lock* so e exclusao mutua
  // entre sessoes diferentes. Com uma, as duas transaccoes sairiam em serie
  // pela mesma conexao e o ensaio provava que o JavaScript e sequencial.
  let app2: pg.Client;
  let app3: pg.Client;
  let resolver: pg.Client;
  let lote: pg.Client;
  let tenantA = "";
  let tenantB = "";
  let canalA = "";
  let canalB = "";
  let pnidA = "";

  /** Um contacto novo do *tenant*, criado pelo administrador. */
  async function criarContacto(tenant: string): Promise<string> {
    const { rows } = await admin.query<{ contact_id: string }>(
      "INSERT INTO platform.contacts (tenant_id) VALUES ($1) RETURNING contact_id",
      [tenant],
    );
    return rows[0]?.contact_id ?? "";
  }

  /** Uma conversa com a janela aberta, criada pelo administrador. */
  async function abrir(
    tenant: string,
    canal: string,
    contactId?: string,
  ): Promise<{ readonly id: string; readonly contactId: string }> {
    const contacto = contactId ?? (await criarContacto(tenant));
    const { rows } = await admin.query<{ id: string }>(
      "INSERT INTO platform.conversations " +
        "(tenant_id, contact_id, channel_id, last_inbound_at, window_expires_at) " +
        "VALUES ($1, $2, $3, now(), now() + interval '24 hours') RETURNING id::text AS id",
      [tenant, contacto, canal],
    );
    return { id: rows[0]?.id ?? "", contactId: contacto };
  }

  /** O modo e a actividade humana de uma conversa, vistos pelo administrador. */
  async function estadoDe(
    id: string,
  ): Promise<{ readonly mode: string; readonly actividade: Date | null }> {
    const { rows } = await admin.query<{ mode: string; last_human_activity_at: Date | null }>(
      "SELECT mode, last_human_activity_at FROM platform.conversations WHERE id = $1",
      [id],
    );
    return { mode: rows[0]?.mode ?? "", actividade: rows[0]?.last_human_activity_at ?? null };
  }

  /** Põe o modo e a actividade humana directamente, como administrador. */
  async function forcar(id: string, mode: string, actividade: Date | null): Promise<void> {
    await admin.query(
      "UPDATE platform.conversations SET mode = $2, last_human_activity_at = $3 WHERE id = $1",
      [id, mode, actividade],
    );
  }

  /** As linhas de saída de uma conversa, por estado. */
  async function saidasDe(id: string): Promise<Record<string, number>> {
    const { rows } = await admin.query<{ state: string; n: string }>(
      "SELECT state, count(*)::text AS n FROM platform.outbound_messages " +
        "WHERE conversation_id = $1 GROUP BY state",
      [id],
    );
    return Object.fromEntries(rows.map((l) => [l.state, Number(l.n)]));
  }

  function comTenantDe(cliente: pg.Client): ComTenantDoChr {
    return (tenant, trabalho) => comTenantReal(cliente, tenant, () => trabalho(cliente));
  }

  function maquina(cliente: pg.Client, agora = () => T0): MaquinaDeModos {
    return new MaquinaDeModos({
      comTenant: comTenantDe(cliente) as never,
      emitir: emitirModoMudado,
      agora,
    });
  }

  function pedido(
    conversationId: string,
    contactId: string,
    canal: string,
    marca: string,
    turnoIniciadoEm: Date = T0,
  ): Pedido {
    return {
      tenantId: tenantA,
      channelId: canal,
      contactId,
      conversationId,
      phoneNumberId: pnidA,
      idempotencyKey: `kam018-${marca}`,
      corpo: { tipo: "texto", texto: "resposta do assistente" },
      doBot: true,
      turnoIniciadoEm,
    };
  }

  before(async () => {
    admin = await ligar("admin");
    app = await ligar("app");
    app2 = await ligar("app");
    app3 = await ligar("app");
    resolver = await ligar("resolver");
    lote = await ligar("batch");
    assert.equal(process.env.KAMBA_DB_NAME, BASE_DESCARTAVEL);
    tenantA = await criarTenant(admin, "modos-A");
    tenantB = await criarTenant(admin, "modos-B");
    // **Os dois `ativo`**, e não é detalhe de arranjo: a `0001` faz um tenant
    // nascer em `onboarding`, e a matriz de estados do §7.2 (KAM-009) recusa o
    // processamento nesse estado — o CHR responderia `estado_recusou` e o
    // critério 5 media a recusa da matriz em vez do modo da conversa. Medido: a
    // primeira execução desta bateria deu `estado_recusou` onde esperava
    // `encaminhado`, e o controlo positivo do critério 5 era o único teste que o
    // apanhava.
    for (const tenant of [tenantA, tenantB]) {
      await activarTenant(admin, tenant);
    }
    const a = await criarCanal(admin, tenantA);
    const b = await criarCanal(admin, tenantB);
    canalA = a.id;
    pnidA = a.phoneNumberId;
    canalB = b.id;
  });

  after(async () => {
    await apagarTenant(admin, tenantA);
    await apagarTenant(admin, tenantB);
    await Promise.all([admin.end(), app.end(), app2.end(), app3.end(), resolver.end(), lote.end()]);
  });

  // ---------------------------------------------------------------------------
  describe("critério 2 — o lock da conversa serializa a transição e a guarda", () => {
    it("a guarda bloqueia a porta de uma transicao em curso, e entra com o modo novo", async () => {
      const conversa = await abrir(tenantA, canalA);
      // A transição corre numa ligação e **pára antes de confirmar**: abre-se a
      // transacção à mão para o *lock* ficar retido enquanto se mede.
      await app.query("BEGIN");
      await app.query("SELECT set_config('app.tenant_id', $1, true)", [tenantA]);
      await app.query(
        "SELECT pg_advisory_xact_lock(hashtextextended($1::text || ':' || $2::text, 0))",
        [tenantA, conversa.contactId],
      );
      await app.query(SQL_MUDAR_MODO, [
        tenantA,
        conversa.id,
        "dono",
        origensDe("echo_do_dono", "dono"),
        T_ECHO,
      ]);

      // A guarda, noutra ligação, tem de **esperar**. Mede-se que ela não
      // resolveu enquanto a transacção de cima está aberta.
      let decidiu = false;
      const emCurso = avaliar(
        { comTenant: comTenantDe(app2) as never },
        pedido(conversa.id, conversa.contactId, canalA, "lock"),
      ).then((d) => {
        decidiu = true;
        return d;
      });
      // Duas voltas pelo *event loop* e 150 ms de relógio: se a guarda não
      // estivesse à espera do *lock*, já teria respondido.
      await new Promise((r) => setTimeout(r, 150));
      assert.equal(decidiu, false, "a guarda nao esperou pelo lock da conversa");

      await app.query("COMMIT");
      const decisao = await emCurso;
      // Entrou depois do `COMMIT` e viu o modo que a transição escreveu.
      assert.equal(decisao.passa, false);
      assert.equal(decisao.motivo, "modo");
      assert.equal((await estadoDe(conversa.id)).mode, "dono");
    });

    it("duas transicoes concorrentes deixam uma transicao e um evento", async () => {
      // A idempotência do DoD: «o mesmo *echo* repetido 2× produz 1 transição».
      // Aqui são duas sessões a disputá-la ao mesmo tempo, que é mais forte do
      // que duas chamadas em série.
      const conversa = await abrir(tenantA, canalA);
      const antes = await contarEventos(conversa.id);
      const [um, dois] = await Promise.all([
        maquina(app).disparar(
          { tenantId: tenantA, conversationId: conversa.id },
          "echo_do_dono",
        ),
        maquina(app2).disparar(
          { tenantId: tenantA, conversationId: conversa.id },
          "echo_do_dono",
        ),
      ]);
      const ganhou = [um, dois].filter((r) => r.mudou);
      assert.equal(ganhou.length, 1, "duas transicoes ganharam a mesma corrida");
      assert.equal((await estadoDe(conversa.id)).mode, "dono");
      assert.equal((await contarEventos(conversa.id)) - antes, 1);
    });

    it("o UPDATE ganha a corrida **sem** o lock: a atomicidade e da linha", async () => {
      // **Esta foi pedida pela prova por mutação.** Apagar o `FOR UPDATE` da
      // subconsulta do `SQL_MUDAR_MODO` não fazia nenhum teste falhar, porque
      // todos passam pela máquina e a máquina toma o *advisory lock* — que
      // serializa tudo e esconde a diferença. Aqui corre-se a consulta **crua**,
      // em duas ligações, **sem** *lock* nenhum: sem o `FOR UPDATE`, as duas
      // subconsultas lêem `bot` com o mesmo instantâneo e as duas escritas
      // passam (uma actualização perdida); com ele, a segunda espera, relê a
      // linha já em `dono` e o `antes.mode = ANY(['bot'])` deixa de casar.
      //
      // Vale por si e não como redundância do *lock*: quem corra o SQL deste
      // módulo fora da máquina — uma reparação, um *job* futuro — tem de obter
      // o mesmo desfecho.
      const conversa = await abrir(tenantA, canalA);
      const origens = origensDe("echo_do_dono", "dono");
      const correr = async (cliente: pg.Client) => {
        await cliente.query("BEGIN");
        try {
          await cliente.query("SELECT set_config('app.tenant_id', $1, true)", [tenantA]);
          const { rows } = await cliente.query(SQL_MUDAR_MODO, [
            tenantA,
            conversa.id,
            "dono",
            origens,
            T_ECHO,
          ]);
          await cliente.query("COMMIT");
          return rows.length;
        } catch (erro) {
          await cliente.query("ROLLBACK");
          throw erro;
        }
      };
      // Com a linha trancada à força: num `Promise.all` solto a segunda podia só
      // começar depois do `COMMIT` da primeira, e a mutação passava essa noite.
      const passaram = await comALinhaTrancada(
        admin,
        {
          sql: "SELECT 1 FROM platform.conversations WHERE id = $1 FOR UPDATE",
          valores: [conversa.id],
        },
        [app, app2].map((cliente) => ({ cliente, correr: () => correr(cliente) })),
      );
      assert.deepEqual([...passaram].sort(), [0, 1], "as duas escritas passaram: a transicao nao e atomica");
      assert.equal((await estadoDe(conversa.id)).mode, "dono");
    });

    it("um echo fora de ordem nao faz a actividade humana andar para tras", async () => {
      // **Também pedida pela prova por mutação**, e cobre as duas escritas da
      // coluna: trocar o `GREATEST` por uma atribuição directa, no
      // `SQL_MUDAR_MODO` e no `SQL_REGISTAR_ACTIVIDADE_HUMANA`, não fazia
      // nenhum teste falhar.
      //
      // O caso é real e não hipotético: a Meta **não garante ordem** nos
      // *webhooks* (`E1` §5, CONFIRMADO), pelo que um *echo* antigo chega depois
      // de um recente. Sem o `GREATEST`, esse *echo* fazia o relógio do silêncio
      // do dono andar para trás **e** o `PreSendGuard` deixar passar um envio
      // que devia suprimir.
      const tarde = new Date(T0.getTime() + 10_000);
      const cedo = new Date(T0.getTime() + 1_000);

      // (a) na transição: a conversa está em `bot`, o *echo* tardio passa-a a
      // `dono`; depois reposta a `bot` **com a actividade tardia guardada**, um
      // *echo* antigo transita outra vez e não pode recuar o instante.
      const naTransicao = await abrir(tenantA, canalA);
      await maquina(app, () => tarde).disparar(
        { tenantId: tenantA, conversationId: naTransicao.id },
        "echo_do_dono",
      );
      assert.deepEqual((await estadoDe(naTransicao.id)).actividade, tarde);
      await admin.query("UPDATE platform.conversations SET mode = 'bot' WHERE id = $1", [
        naTransicao.id,
      ]);
      await maquina(app, () => cedo).disparar(
        { tenantId: tenantA, conversationId: naTransicao.id },
        "echo_do_dono",
      );
      assert.deepEqual(
        (await estadoDe(naTransicao.id)).actividade,
        tarde,
        "o UPDATE do modo recuou a actividade humana",
      );

      // (b) no registo sem transição: a conversa já está em `dono`, e um *echo*
      // antigo é «sem efeito» — escreve só a actividade, que também não recua.
      const noRegisto = await abrir(tenantA, canalA);
      await forcar(noRegisto.id, "dono", tarde);
      const r = await maquina(app, () => cedo).disparar(
        { tenantId: tenantA, conversationId: noRegisto.id },
        "echo_do_dono",
      );
      assert.equal(r.resposta.tipo, "sem_efeito");
      assert.deepEqual(
        (await estadoDe(noRegisto.id)).actividade,
        tarde,
        "o registo de actividade recuou o instante",
      );
    });

    it("o mesmo gatilho repetido em serie produz uma transicao e um evento", async () => {
      const conversa = await abrir(tenantA, canalA);
      const antes = await contarEventos(conversa.id);
      const m = maquina(app);
      const primeira = await m.disparar(
        { tenantId: tenantA, conversationId: conversa.id },
        "echo_do_dono",
      );
      const segunda = await m.disparar(
        { tenantId: tenantA, conversationId: conversa.id },
        "echo_do_dono",
      );
      assert.equal(primeira.mudou, true);
      // A segunda é «sem efeito» — a célula `dono + echo_do_dono` — e escreve só
      // a actividade humana.
      assert.equal(segunda.mudou, false);
      assert.equal(segunda.resposta.tipo, "sem_efeito");
      assert.equal((await contarEventos(conversa.id)) - antes, 1);
    });
  });

  // ---------------------------------------------------------------------------
  describe("a tranca que ninguém solta (KAM-466)", () => {
    /** Uma sessão que fica com a tranca da conversa, como o assistente durante um turno, até se largar. */
    async function comTurno<T>(contactId: string, f: (largar: () => Promise<void>) => Promise<T>): Promise<T> {
      const dono = await ligar("admin");
      const largar = async (): Promise<void> => {
        await dono.query("SELECT pg_advisory_unlock_all()");
      };
      try {
        await dono.query("SELECT pg_advisory_lock(hashtextextended($1::text || ':' || $2::text, 0))", [tenantA, contactId]);
        return await f(largar);
      } finally {
        await dono.end();
      }
    }

    function comPrazo(cliente: pg.Client, esperaPelaConversaMs?: number | EsperaPorConversa): MaquinaDeModos {
      return new MaquinaDeModos({
        comTenant: comTenantDe(cliente) as never,
        ...(esperaPelaConversaMs === undefined ? {} : { esperaPelaConversaMs }),
      });
    }

    async function passagem(conversationId: string, status: string): Promise<string> {
      const handoffId = `hid-466-${status}-${conversationId}`;
      await admin.query(
        "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, motivo, status) VALUES ($1, $2, $3, 'pedido_do_cliente', $4)",
        [handoffId, tenantA, conversationId, status],
      );
      return handoffId;
    }

    it("a entrada desiste da conversa presa no prazo, e a seguinte anda na mesma ligação", async () => {
      const presa = await abrir(tenantA, canalA);
      const livre = await abrir(tenantA, canalA);
      const ligacao = await ligar("app", LIMITES_DA_ENTRADA);
      try {
        const modos = comPrazo(ligacao, new EsperaPorConversa(1_000, 50));
        await comTurno(presa.contactId, async (largar) => {
          // A primeira espera o prazo inteiro; as mensagens seguintes da mesma conversa, quase nada.
          for (const [minimo, maximo] of [[990, 3_000], [40, 700]] as const) {
            const inicio = Date.now();
            await assert.rejects(modos.disparar({ tenantId: tenantA, conversationId: presa.id }, "opt_out"), eLimiteDeEspera);
            const durou = Date.now() - inicio;
            assert.ok(durou >= minimo && durou < maximo, `${durou} ms`);
          }
          assert.equal((await modos.disparar({ tenantId: tenantA, conversationId: livre.id }, "opt_out")).modo, "pausada");
          assert.equal((await estadoDe(presa.id)).mode, "bot");
          await largar();
          assert.equal((await modos.disparar({ tenantId: tenantA, conversationId: presa.id }, "opt_out")).modo, "pausada");
        });
      } finally {
        await ligacao.end();
      }
    });

    for (const [nome, limites] of [["a entrada", LIMITES_DA_ENTRADA], ["o HND", LIMITES_DO_HND]] as const) {
      it(`${nome}: uma linha presa solta a instrução no prazo dela, e a ligação continua a servir`, async () => {
        const conversa = await abrir(tenantA, canalA);
        const ligacao = await ligar("app", limites);
        const dono = await ligar("admin");
        try {
          await dono.query("BEGIN");
          await dono.query("SELECT 1 FROM platform.conversations WHERE id = $1 FOR UPDATE", [conversa.id]);
          const inicio = Date.now();
          // Com o prazo da conversa longo: o da tranca não pode ficar para o `UPDATE` que vem a seguir.
          const presa = comPrazo(ligacao, ESPERA_PELA_CONVERSA_MS)
            .disparar({ tenantId: tenantA, conversationId: conversa.id }, "opt_out")
            .then(() => "passou", (erro: unknown) => (eLimiteDeEspera(erro) ? "desistiu" : "outro erro"));
          const parado = new Promise<string>((r) => setTimeout(() => r("parado"), limites.lock_timeout + 4_000).unref());
          assert.equal(await Promise.race([presa, parado]), "desistiu");
          assert.ok(Date.now() - inicio >= limites.lock_timeout - 50);
          await dono.query("ROLLBACK");
          const { rows } = await ligacao.query<{ t: string }>("SELECT current_setting('statement_timeout') AS t");
          assert.equal(rows[0]?.t, "15s");
        } finally {
          await dono.query("ROLLBACK").catch(() => {});
          await dono.end();
          await ligacao.end();
        }
      });
    }

    it("a passagem espera por um turno mais longo do que o prazo das outras trancas, e passa", async () => {
      const conversa = await abrir(tenantA, canalA);
      const ligacao = await ligar("app", { ...LIMITES_DO_HND, lock_timeout: 200, statement_timeout: 300 });
      try {
        await comTurno(conversa.contactId, async (largar) => {
          const pedida = comPrazo(ligacao, ESPERA_PELA_CONVERSA_MS).disparar({ tenantId: tenantA, conversationId: conversa.id }, "handoff_pedido");
          const cedo = await Promise.race([pedida.then(() => "passou", () => "desistiu"), new Promise((r) => setTimeout(() => r("espera"), 1_500))]);
          assert.equal(cedo, "espera");
          await largar();
          assert.equal((await pedida).modo, "humano");
        });
        // O controlo: sem o prazo próprio, o turno cortava a passagem.
        const outra = await abrir(tenantA, canalA);
        await comTurno(outra.contactId, () =>
          assert.rejects(comPrazo(ligacao).disparar({ tenantId: tenantA, conversationId: outra.id }, "handoff_pedido"), eLimiteDeEspera),
        );
      } finally {
        await ligacao.end();
      }
    });

    it("lê o que o cliente escreveu desde que a passagem abriu, por ordem, e só dessa conversa", async () => {
      const [conversa, outra] = [await abrir(tenantA, canalA), await abrir(tenantA, canalA)];
      const handoffId = await passagem(conversa.id, "waiting");
      const escrever = (c: typeof conversa, texto: string, minutos: number, canal = "whatsapp") =>
        admin.query(
          "INSERT INTO platform.agent_messages (tenant_id, contact_id, conversation_id, canal, texto, criado_at) " +
            "VALUES ($1, $2, $3, $4, $5, now() + make_interval(mins => $6))",
          [tenantA, c.contactId, c.id, canal, texto, minutos],
        );
      await escrever(conversa, "o pedido", -1);
      await escrever(conversa, "a segunda", 2);
      await escrever(conversa, "a primeira", 1);
      await escrever(outra, "de outra conversa", 1);
      const { rows } = await comTenantDe(app)(tenantA, (bd) => bd.query(SQL_ESCRITO_NA_PASSAGEM, [tenantA, handoffId]));
      assert.deepEqual(rows.map((r) => (r as { texto: string }).texto), ["a primeira", "a segunda"]);
    });

    it("a passagem que chega tarde só muda a conversa que ainda está em `bot`, com o colega ainda à espera", async () => {
      const casos: readonly (readonly [string, string, string, boolean])[] = [
        ["bot", "waiting", "humano", true],
        // Disse «PARAR» enquanto se esperava pela tranca.
        ["pausada", "waiting", "pausada", false],
        ["bot", "resumed", "bot", false],
        ["bot", "timeout", "bot", false],
      ];
      for (const [antes, status, depois, ganhou] of casos) {
        const conversa = await abrir(tenantA, canalA);
        const passagemAEspera = await passagem(conversa.id, status);
        if (antes !== "bot") await forcar(conversa.id, antes, null);
        const r = await maquina(app).disparar({ tenantId: tenantA, conversationId: conversa.id, passagemAEspera }, "handoff_pedido");
        assert.deepEqual([r.ganhou, (await estadoDe(conversa.id)).mode], [ganhou, depois], `${antes} ${status}`);
      }
      // Uma passagem mais nova já a representa, e é ela que muda o modo.
      const conversa = await abrir(tenantA, canalA);
      const antiga = await passagem(conversa.id, "waiting");
      await admin.query("UPDATE platform.handoffs SET opened_at = opened_at - interval '1 minute' WHERE handoff_id = $1", [antiga]);
      await passagem(conversa.id, "resumed");
      const r = await maquina(app).disparar({ tenantId: tenantA, conversationId: conversa.id, passagemAEspera: antiga }, "handoff_pedido");
      assert.equal(r.ganhou, false, "substituída");
    });
  });

  describe("critério 3 — a corrida echo vs resposta do bot", () => {
    it("turno em t0, echo em t0+1s, resposta em t0+2s: 0 enviadas e 1 suprimida", async () => {
      const conversa = await abrir(tenantA, canalA);
      // t0+1 s: o *echo* passa a conversa a `dono` e registra a actividade.
      const r = await maquina(app, () => T_ECHO).disparar(
        { tenantId: tenantA, conversationId: conversa.id },
        "echo_do_dono",
      );
      assert.equal(r.mudou, true);
      // t0+2 s: a resposta do bot fica pronta. O turno começou em t0.
      const metricas = new MetricasDosModos();
      const decisao = await avaliar(
        { comTenant: comTenantDe(app2) as never, metricas },
        pedido(conversa.id, conversa.contactId, canalA, `c3-${conversa.id}`, T0),
      );
      assert.equal(decisao.passa, false);
      const saidas = await saidasDe(conversa.id);
      assert.equal(saidas.queued ?? 0, 0, "0 mensagens enviadas");
      assert.equal(saidas.suppressed_by_human, 1, "1 registo suprimido");
      assert.equal(metricas.ler()[`${METRICA_SUPRIMIDAS}:modo`], 1);
    });

    it("em `bot`, so a actividade humana posterior ao turno suprime", async () => {
      // Separa as duas metades do critério 2: o modo e o tempo. Aqui o modo é
      // `bot` e o que suprime é o instante.
      const conversa = await abrir(tenantA, canalA);
      await forcar(conversa.id, "bot", T_ECHO);
      const metricas = new MetricasDosModos();
      const decisao = await avaliar(
        { comTenant: comTenantDe(app) as never, metricas },
        pedido(conversa.id, conversa.contactId, canalA, `c3b-${conversa.id}`, T0),
      );
      assert.equal(decisao.passa, false);
      assert.equal(decisao.motivo, "actividade_humana");
      assert.equal((await saidasDe(conversa.id)).suppressed_by_human, 1);

      // E com a actividade humana **antes** do turno, passa.
      const outra = await abrir(tenantA, canalA);
      await forcar(outra.id, "bot", new Date(T0.getTime() - 1));
      const passou = await avaliar(
        { comTenant: comTenantDe(app) as never },
        pedido(outra.id, outra.contactId, canalA, `c3c-${outra.id}`, T0),
      );
      assert.equal(passou.passa, true);
      assert.deepEqual(await saidasDe(outra.id), {});
    });

    it(`as ${INTERCALACOES} intercalacoes: 0 mensagens depois de o echo estar registado`, async (t) => {
      const resultado = await correrIntercalacoes(SEMENTE);
      // Cada intercalação acaba com **exactamente um** desfecho: ou a guarda
      // passou (e não há linha suprimida), ou suprimiu (e não há envio).
      assert.equal(resultado.desfechos.length, INTERCALACOES);
      assert.equal(
        resultado.passou + resultado.suprimiu,
        INTERCALACOES,
        "houve intercalacoes sem desfecho, ou com os dois",
      );
      // **A propriedade do critério**: em todas as intercalações em que o
      // *echo* foi ordenado **primeiro**, 0 mensagens do bot saíram. É a
      // formulação verificável de «0 mensagens enviadas depois de o *echo*
      // estar registado» — nas outras, o *echo* ainda não estava registado
      // quando a guarda leu, e aí o envio é correcto (é a janela residual que
      // o §10.3 declara).
      assert.equal(resultado.enviadasComEchoPrimeiro, 0);
      // E a sanidade do ensaio: as duas ordens aconteceram. Sem isto, uma
      // semente degenerada dava 100 intercalações iguais e o teste passava sem
      // ter exercitado nada.
      assert.ok(resultado.echoPrimeiro >= 20, `echo primeiro: ${resultado.echoPrimeiro}`);
      assert.ok(resultado.guardaPrimeiro >= 20, `guarda primeiro: ${resultado.guardaPrimeiro}`);
      // **`t.diagnostic` e nao `console.log`**, e a diferenca e um gate: o
      // `log_policy lint` (gate 2) proibe o `console` em TypeScript de servico
      // — escreve-se pelo logger —, e um ensaio nao tem logger. O
      // `t.diagnostic` do `node:test` escreve um comentario TAP, que e onde a
      // suite em Python ja le o resto, e passa o lint. Apanhado pelo CI.
      t.diagnostic(
        `[KAM-018] ${INTERCALACOES} intercalacoes (semente 0x${SEMENTE.toString(16)}): ` +
          `${resultado.passou} passaram, ${resultado.suprimiu} suprimidas; ` +
          `echo primeiro ${resultado.echoPrimeiro} (0 enviadas), ` +
          `guarda primeiro ${resultado.guardaPrimeiro}`,
      );
    });

    it("as 100 intercalacoes sao reproduziveis: a mesma semente da a mesma sequencia", async () => {
      // **É este teste que impede o `Math.random()` de voltar.** Duas execuções
      // com a mesma semente dão a mesma sequência de desfechos; com um relógio
      // ou um aleatório do sistema, davam sequências diferentes e este teste
      // falhava.
      const uma = await correrIntercalacoes(SEMENTE);
      const outra = await correrIntercalacoes(SEMENTE);
      assert.deepEqual(uma.ordens, outra.ordens);
      assert.deepEqual(uma.desfechos, outra.desfechos);
    });
  });

  // ---------------------------------------------------------------------------
  describe("critério 4 — o silenciamento é por conversa e não por canal", () => {
    it("duas conversas do mesmo canal, A em `dono` e B em `bot`, respondem independentemente", async () => {
      const a = await abrir(tenantA, canalA);
      const b = await abrir(tenantA, canalA);
      // O mesmo canal, e é isso que o teste mede.
      const { rows } = await admin.query<{ n: string }>(
        "SELECT count(DISTINCT channel_id)::text AS n FROM platform.conversations " +
          "WHERE id IN ($1, $2)",
        [a.id, b.id],
      );
      assert.equal(rows[0]?.n, "1", "as duas conversas tem de estar no mesmo canal");

      await maquina(app, () => T_ECHO).disparar(
        { tenantId: tenantA, conversationId: a.id },
        "echo_do_dono",
      );
      assert.equal((await estadoDe(a.id)).mode, "dono");
      // **O modo de B não se moveu**, e é a metade do critério que se esquece.
      assert.equal((await estadoDe(b.id)).mode, MODO_POR_OMISSAO);

      const emA = await avaliar(
        { comTenant: comTenantDe(app) as never },
        pedido(a.id, a.contactId, canalA, `c4a-${a.id}`),
      );
      const emB = await avaliar(
        { comTenant: comTenantDe(app2) as never },
        pedido(b.id, b.contactId, canalA, `c4b-${b.id}`),
      );
      assert.equal(emA.passa, false, "a conversa em `dono` tinha de suprimir");
      assert.equal(emB.passa, true, "a conversa em `bot` do mesmo canal tinha de passar");
      assert.equal((await saidasDe(a.id)).suppressed_by_human, 1);
      assert.deepEqual(await saidasDe(b.id), {});
    });

    it("o opt-out de um contacto pausa as conversas dele nos dois canais, e so dele", async () => {
      // O `onOptOut` é por **contacto**, e um contacto pode ter conversa em mais
      // do que um canal do mesmo tenant.
      const segundo = await criarCanal(admin, tenantA);
      const contacto = await criarContacto(tenantA);
      const em1 = await abrir(tenantA, canalA, contacto);
      const em2 = await abrir(tenantA, segundo.id, contacto);
      const outro = await abrir(tenantA, canalA);

      const resultados = await maquina(app).onOptOut({
        tenantId: tenantA,
        contactId: contacto,
      });
      assert.equal(resultados.length, 2);
      assert.equal((await estadoDe(em1.id)).mode, "pausada");
      assert.equal((await estadoDe(em2.id)).mode, "pausada");
      assert.equal((await estadoDe(outro.id)).mode, MODO_POR_OMISSAO);

      // Repetir não escreve nada: a célula `pausada + opt_out` é sem efeito.
      const antes = await contarEventos(em1.id);
      const repetido = await maquina(app).onOptOut({
        tenantId: tenantA,
        contactId: contacto,
      });
      assert.deepEqual(
        repetido.map((r) => r.mudou),
        [false, false],
      );
      assert.equal((await contarEventos(em1.id)) - antes, 0);
    });
  });

  // ---------------------------------------------------------------------------
  describe("critério 5 — 0 invocações do AGR fora do modo `bot`", () => {
    it("nos tres modos que nao sao `bot`, o CHR entrega ao dono e 0 jobs vao ao AGR", async () => {
      const conversa = await abrir(tenantA, canalA);
      // **O resolvedor e o contacto sao os verdadeiros**: o `ResolvedorDeCanal`
      // do KAM-014 sobre a ligacao de `kamba_resolver`, e o `contactId` da
      // conversa que este ensaio criou. O que e falso e a entrega, porque e ela
      // que se mede.
      const jobs: AgentInvocation[] = [];
      const aoDono: unknown[] = [];
      const entrega: EntregaDoChr = {
        agr: async (invocacao) => {
          jobs.push(invocacao);
        },
        dono: async (destino) => {
          aoDono.push(destino);
        },
      };
      const chr = new Chr({
        resolvedor: new ResolvedorDeCanal(resolver as never),
        contacto: async () => ({ contactId: conversa.contactId }),
        entrega,
        quarentena: async () => undefined,
        metricas: new MetricasDoChr(),
        comTenant: comTenantDe(app),
      });

      function evento(marca: string): EventoDeEntrada {
        return {
          kind: "message",
          eventKey: `wamid-${marca}-${conversa.id}`,
          wabaId: "waba-ensaio",
          phoneNumberId: pnidA,
          waType: "text",
          interlocutor: { bsuid: null, telefone: "999123456789" },
        };
      }

      // Em `bot`: um *job* para o AGR. É o controlo positivo — sem ele, o zero
      // dos outros três não dizia nada.
      const emBot = await chr.tratar(evento("bot"));
      assert.equal(emBot.desfecho, "encaminhado");
      assert.equal(jobs.length, 1);

      for (const modo of ["dono", "humano", "pausada"] as const) {
        await forcar(conversa.id, modo, null);
        const antes: number = jobs.length;
        const resultado = await chr.tratar(evento(modo));
        assert.equal(resultado.desfecho, "entregue_ao_dono", modo);
        assert.equal(jobs.length - antes, 0, `${modo}: o AGR foi invocado`);
      }
      assert.equal(aoDono.length, 3);
      assert.equal(jobs.length, 1, "o unico job e o do controlo positivo");
    });

    it("o `abrirConversa` do CHR devolve o modo que a maquina escreveu", async () => {
      // A costura entre os dois módulos: o CHR decide pelo `mode` que a conversa
      // devolve, e é esta máquina que o escreve. Se o `SET` do
      // `SQL_ABRIR_CONVERSA` tocasse no `mode` (não toca — `kamba_app` não tinha
      // o privilégio e agora tem), uma entrada que chegasse desfazia o
      // silenciamento.
      const conversa = await abrir(tenantA, canalA);
      await maquina(app, () => T_ECHO).disparar(
        { tenantId: tenantA, conversationId: conversa.id },
        "echo_do_dono",
      );
      const lida = await comTenantReal(app, tenantA, () =>
        abrirConversa(
          app as never,
          { tenantId: tenantA, contactId: conversa.contactId, channelId: canalA },
          new Date(),
        ),
      );
      assert.equal(lida.id, conversa.id);
      assert.equal(lida.mode, "dono", "uma entrada que chega nao pode desfazer o silenciamento");
    });
  });

  // ---------------------------------------------------------------------------
  describe("critério 7 — o opt-out e o job das 24 h", () => {
    it("pausa o que passou das 24 h, conta do `last_human_activity_at`", async () => {
      const velha = await abrir(tenantA, canalA);
      const recente = await abrir(tenantA, canalA);
      await forcar(velha.id, "humano", new Date(T0.getTime() - 25 * 3600_000));
      await forcar(recente.id, "humano", new Date(T0.getTime() - 23 * 3600_000));
      const r = await maquina(app).pausarPorInactividade(tenantA);
      assert.ok(r.ids.includes(velha.id));
      assert.ok(!r.ids.includes(recente.id));
      assert.equal((await estadoDe(velha.id)).mode, "pausada");
      assert.equal((await estadoDe(recente.id)).mode, "humano");
      assert.equal(r.eventos.length, r.pausadas);
    });

    it("sem actividade humana, conta do `handoffs.opened_at` mais recente", async () => {
      // **É o caso que o critério descreve**: «24 h sem humano após handoff» —
      // uma conversa que passou a `humano` e onde ninguém respondeu tem a
      // coluna a `NULL`, e o relógio tem de contar de outro sítio.
      const antiga = await abrir(tenantA, canalA);
      const nova = await abrir(tenantA, canalA);
      await forcar(antiga.id, "humano", null);
      await forcar(nova.id, "humano", null);
      await admin.query(
        "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, motivo, opened_at) " +
          "VALUES ($1, $2, $3, 'ensaio', $4)",
        [`h-antiga-${antiga.id}`, tenantA, antiga.id, new Date(T0.getTime() - 30 * 3600_000)],
      );
      // Dois *handoffs* na mesma conversa: conta-se do **mais recente**, e por
      // isso esta não é pausada.
      await admin.query(
        "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, motivo, opened_at) " +
          "VALUES ($1, $2, $3, 'ensaio', $4)",
        [`h-nova-1-${nova.id}`, tenantA, nova.id, new Date(T0.getTime() - 40 * 3600_000)],
      );
      await admin.query(
        "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, motivo, opened_at) " +
          "VALUES ($1, $2, $3, 'ensaio', $4)",
        [`h-nova-2-${nova.id}`, tenantA, nova.id, new Date(T0.getTime() - 2 * 3600_000)],
      );
      const r = await maquina(app).pausarPorInactividade(tenantA);
      assert.ok(r.ids.includes(antiga.id));
      assert.ok(!r.ids.includes(nova.id));
    });

    it("**uma passagem nova ganha a uma actividade humana antiga** (KAM-343): o relogio e o GREATEST dos dois", async () => {
      // Com o `COALESCE`, o dono que respondeu ha uma semana fazia pausar, 15 min depois do
      // «humano a caminho», a conversa de uma passagem aberta ha duas horas.
      const conversa = await abrir(tenantA, canalA);
      await forcar(conversa.id, "humano", new Date(T0.getTime() - 7 * 24 * 3600_000));
      await admin.query(
        "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, motivo, opened_at) " +
          "VALUES ($1, $2, $3, 'ensaio', $4)",
        [`h-greatest-${conversa.id}`, tenantA, conversa.id, new Date(T0.getTime() - 2 * 3600_000)],
      );
      const r = await maquina(app).pausarPorInactividade(tenantA);
      assert.ok(!r.ids.includes(conversa.id));
      assert.equal((await estadoDe(conversa.id)).mode, "humano");
    });

    it("**as passagens a expirar: a de uma conversa pausada com mais de 23 h, e a orfa em bot com mais de 15 min** (KAM-343)", async () => {
      const casos = {
        pausada: { modo: "pausada", aberta: 25 * 3600_000 },
        pausadaRecente: { modo: "pausada", aberta: 22 * 3600_000 },
        orfa: { modo: "bot", aberta: 20 * 60_000 },
        orfaRecente: { modo: "bot", aberta: 5 * 60_000 },
        humano: { modo: "humano", aberta: 30 * 3600_000 },
      } as const;
      const ids: Record<string, string> = {};
      for (const [nome, caso] of Object.entries(casos)) {
        const conversa = await abrir(tenantA, canalA);
        await forcar(conversa.id, caso.modo, null);
        ids[nome] = `h-expira-${nome}-${conversa.id}`;
        await admin.query(
          "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, motivo, opened_at) " +
            "VALUES ($1, $2, $3, 'ensaio', $4)",
          [ids[nome], tenantA, conversa.id, new Date(T0.getTime() - caso.aberta)],
        );
      }
      const { rows } = await comTenantReal(app, tenantA, () =>
        app.query<{ handoff_id: string; orfa: boolean }>(SQL_PASSAGENS_A_EXPIRAR, [
          tenantA,
          new Date(T0.getTime() - PRAZO_DA_PASSAGEM_MS),
          new Date(T0.getTime() - PRAZO_DA_ORFA_MS),
          1000,
        ]),
      );
      const achadas = new Map(rows.map((l) => [l.handoff_id, l.orfa]));
      assert.equal(achadas.get(ids.pausada ?? ""), false);
      assert.equal(achadas.get(ids.orfa ?? ""), true);
      for (const nome of ["pausadaRecente", "orfaRecente", "humano"]) assert.ok(!achadas.has(ids[nome] ?? ""), nome);
    });

    it("um aviso guardado e parado em `bot` acorda uma vez por volta, e só o do cliente (KAM-475)", async () => {
      const casos = {
        parado: { modo: "bot", minutos: 20, estado: "guardado", espera: false },
        recente: { modo: "bot", minutos: 5, estado: "guardado", espera: false },
        comColega: { modo: "humano", minutos: 20, estado: "guardado", espera: false, anotado: true },
        aEspera: { modo: "bot", minutos: 20, estado: "guardado", espera: true, anotado: true },
        porAvisar: { modo: "bot", minutos: 20, estado: "por_avisar", espera: false },
        // KAM-477: um pedido que expirou de noite so acorda depois das oito.
        deNoite: { modo: "bot", minutos: 20, estado: "guardado", espera: false, saiEm: "8 hours" },
        // E so a mensagem ao cliente espera: a nota ao colega torna-se a pedir.
        semNotaDeNoite: { modo: "humano", minutos: 20, estado: "guardado", espera: false, saiEm: "8 hours" },
        // A nota que esgotou a escada: torna-se a pedir.
        semNota: { modo: "humano", minutos: 20, estado: "guardado", espera: false },
        comODono: { modo: "dono", minutos: 20, estado: "guardado", espera: false },
        desistido: { modo: "bot", minutos: 20, estado: "guardado", espera: false, dias: 8 },
      } as const;
      const ids: Record<string, { readonly id: string; readonly contactId: string }> = {};
      for (const [nome, caso] of Object.entries(casos)) {
        const conversa = await abrir(tenantA, canalA);
        await forcar(conversa.id, caso.modo, null);
        ids[nome] = conversa;
        // Dois avisos da mesma conversa: acorda-se a conversa, e não cada aviso.
        for (let i = 0; i < 2; i += 1) {
          await admin.query(
            "INSERT INTO platform.held_notices (tenant_id, consumer, event_id, destinatario, tipo, contact_id, conversation_id, estado, motivo, mudado_at, nota_at, criado_at, sai_apos) " +
              "VALUES ($1, 'agr_vendedor', gen_random_uuid(), 'cliente', 'order.paid', $2, $3, $4, 'modo_humano', $5, $6, $7, now() + $8::interval)",
            [
              tenantA, conversa.contactId, conversa.id, caso.estado, new Date(T0.getTime() - caso.minutos * 60_000),
              "anotado" in caso ? T0 : null, new Date(T0.getTime() - ("dias" in caso ? caso.dias : 0) * 24 * 3600_000),
              "saiEm" in caso ? caso.saiEm : null,
            ],
          );
        }
        if (caso.espera) {
          await admin.query(
            "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, motivo) VALUES ($1, $2, $3, 'ensaio')",
            [`h-aviso-${conversa.id}`, tenantA, conversa.id],
          );
        }
      }
      const volta = async () =>
        (
          await comTenantReal(app, tenantA, () =>
            app.query<{ conversation_id: string }>(SQL_AVISOS_PARADOS, [
              tenantA,
              new Date(T0.getTime() - PRAZO_DO_AVISO_PARADO_MS),
              1000,
              new Date(T0.getTime() - PRAZO_DE_DESISTIR_MS),
            ]),
          )
        ).rows.map((l) => l.conversation_id);
      // Uma fusão de contactos muda o dono da conversa, e a linha guardada fica com o antigo.
      const outro = await abrir(tenantA, canalA);
      await admin.query("DELETE FROM platform.conversations WHERE id = $1", [outro.id]);
      await admin.query("UPDATE platform.conversations SET contact_id = $1 WHERE id = $2", [outro.contactId, ids.parado?.id]);
      assert.deepEqual((await volta()).sort(), [ids.parado?.id, ids.semNota?.id, ids.semNotaDeNoite?.id].sort());
      assert.deepEqual(await volta(), [], "o prazo volta a contar");
      // A hora chega, e acorda.
      await admin.query("UPDATE platform.held_notices SET sai_apos = now() - interval '1 second' WHERE conversation_id = $1", [
        ids.deNoite?.id,
      ]);
      assert.deepEqual(await volta(), [ids.deNoite?.id]);
      const { rows } = await admin.query<{ p: unknown }>(
        "SELECT envelope->'payload' AS p FROM platform.events_outbox WHERE tenant_id = $1 AND tipo = 'conversation.notice_held'",
        [tenantA],
      );
      const porConversa = (a: { conversation_id?: string | undefined }, b: { conversation_id?: string | undefined }) =>
        String(a.conversation_id) < String(b.conversation_id) ? -1 : 1;
      assert.deepEqual(
        rows.map((l) => l.p as { conversation_id?: string }).sort(porConversa),
        [
          [ids.parado?.id, outro.contactId],
          ...[ids.semNota, ids.semNotaDeNoite, ids.deNoite].map((c) => [c?.id, c?.contactId]),
        ].map(([id, dono]) => ({
          thread_id: `${tenantA}:${dono}`,
          conversation_id: id,
          contact_id: dono,
        })).sort(porConversa),
      );
    });

    it("**o `humano` sem passagem nem actividade, 23 h depois do cliente, volta a `bot`** (KAM-343, decisao 6A)", async () => {
      const casos = {
        presa: { modo: "humano", inbound: 24 * 3600_000, humana: null, passagem: false },
        recente: { modo: "humano", inbound: 22 * 3600_000, humana: null, passagem: false },
        comPassagem: { modo: "humano", inbound: 24 * 3600_000, humana: null, passagem: true },
        comActividade: { modo: "humano", inbound: 24 * 3600_000, humana: 30 * 3600_000, passagem: false },
        pausada: { modo: "pausada", inbound: 24 * 3600_000, humana: null, passagem: false },
      } as const;
      const ids: Record<string, string> = {};
      for (const [nome, caso] of Object.entries(casos)) {
        const conversa = await abrir(tenantA, canalA);
        ids[nome] = conversa.id;
        await forcar(conversa.id, caso.modo, caso.humana === null ? null : new Date(T0.getTime() - caso.humana));
        await admin.query("UPDATE platform.conversations SET last_inbound_at = $2 WHERE id = $1", [
          conversa.id,
          new Date(T0.getTime() - caso.inbound),
        ]);
        if (caso.passagem) {
          await admin.query(
            "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, motivo, opened_at) VALUES ($1, $2, $3, 'ensaio', $4)",
            [`h-sem-${conversa.id}`, tenantA, conversa.id, new Date(T0.getTime() - 30 * 3600_000)],
          );
        }
      }
      const { rows } = await comTenantReal(app, tenantA, () =>
        app.query<{ conversation_id: string }>(SQL_HUMANO_SEM_PASSAGEM, [
          tenantA,
          new Date(T0.getTime() - PRAZO_DA_PASSAGEM_MS),
          1000,
        ]),
      );
      const achadas = new Set(rows.map((l) => l.conversation_id));
      assert.ok(achadas.has(ids.presa ?? ""));
      for (const nome of ["recente", "comPassagem", "comActividade", "pausada"]) assert.ok(!achadas.has(ids[nome] ?? ""), nome);
    });

    it("**a passagem de quem disse «PARAR» fecha-se ja, sem as alternativas** (KAM-343, achado 1 da revisao da fase 4a)", async () => {
      /** Uma revogacao de `marketing` do contacto, registada no instante dado. */
      async function revogar(contactId: string, quando: Date, accepted = false, daMeta: Date = quando): Promise<void> {
        await admin.query(
          "INSERT INTO platform.consent_event " +
            "(tenant_id, contact_id, purpose, text_version, accepted, canal, evidence_hash, ocorrido_em, registado_em) " +
            "VALUES ($1, $2, 'marketing', 'v1', $3, 'whatsapp', $4, $5, $6)",
          [tenantA, contactId, accepted, Buffer.alloc(32, Math.floor(Math.random() * 256)), daMeta, quando],
        );
      }
      const casos = {
        // Pausada pelo «PARAR» uma hora depois de a passagem abrir: sai ja, como orfa.
        parou: { modo: "pausada", aberta: 2 * 3600_000, revogada: 3600_000, accepted: false },
        // A hora da Meta e anterior a abertura (segundos, relogio dela), mas registamo-la depois.
        metaAtrasada: { modo: "pausada", aberta: 10_000, revogada: 5_000, accepted: false, meta: 20_000 },
        // A revogacao e anterior a passagem: e de outra conversa da vida dele, e nao conta.
        parouAntes: { modo: "pausada", aberta: 2 * 3600_000, revogada: 3 * 3600_000, accepted: false },
        // Um consentimento dado (nao revogado) nao fecha nada.
        aceitou: { modo: "pausada", aberta: 2 * 3600_000, revogada: 3600_000, accepted: true },
        // Ainda em `humano` (o «PARAR» nao pausou): nao e deste ramo.
        humano: { modo: "humano", aberta: 2 * 3600_000, revogada: 3600_000, accepted: false },
      } as const;
      const ids: Record<string, string> = {};
      for (const [nome, caso] of Object.entries(casos)) {
        const conversa = await abrir(tenantA, canalA);
        await forcar(conversa.id, caso.modo, null);
        ids[nome] = `h-parar-${nome}-${conversa.id}`;
        await admin.query(
          "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, motivo, opened_at) " +
            "VALUES ($1, $2, $3, 'ensaio', $4)",
          [ids[nome], tenantA, conversa.id, new Date(T0.getTime() - caso.aberta)],
        );
        await revogar(
          conversa.contactId,
          new Date(T0.getTime() - caso.revogada),
          caso.accepted,
          new Date(T0.getTime() - ("meta" in caso ? caso.meta : caso.revogada)),
        );
      }
      const { rows } = await comTenantReal(app, tenantA, () =>
        app.query<{ handoff_id: string; orfa: boolean }>(SQL_PASSAGENS_A_EXPIRAR, [
          tenantA,
          new Date(T0.getTime() - PRAZO_DA_PASSAGEM_MS),
          new Date(T0.getTime() - PRAZO_DA_ORFA_MS),
          1000,
        ]),
      );
      const achadas = new Map(rows.map((l) => [l.handoff_id, l.orfa]));
      assert.equal(achadas.get(ids.parou ?? ""), true, "a de quem parou sai, e sem alternativas");
      assert.equal(achadas.get(ids.metaAtrasada ?? ""), true, "conta o nosso relogio, e nao o da Meta");
      for (const nome of ["parouAntes", "aceitou", "humano"]) assert.ok(!achadas.has(ids[nome] ?? ""), nome);
    });

    it("**so a pausa da passagem degradada sai quando o cliente escreve** (KAM-333, decisao 2A)", async () => {
      // A revisao adversarial: o «PARAR» e o abuso nao deixam passagem `degraded`, e em `bot`
      // o gate le a finalidade `transacao`, que o PARAR nao revoga — o AGR respondia.
      type Passagem = { readonly status: string; readonly ha: number; readonly externo?: string };
      const casos: Record<string, { readonly passagens: readonly Passagem[]; readonly parou?: number; readonly sai: boolean }> = {
        degradada: { passagens: [{ status: "degraded", ha: 3600_000 }], sai: true },
        // KAM-459: o turno repetido do AGR pausa com a passagem que o cliente ja cancelou.
        cancelada: { passagens: [{ status: "cancelled", ha: 3600_000 }], sai: true },
        canceladaEParou: { passagens: [{ status: "cancelled", ha: 3600_000 }], parou: 60_000, sai: false },
        // KAM-447: as 23 h acabaram, e a passagem nunca chegou a ninguem.
        expirouSemNinguem: { passagens: [{ status: "timeout", ha: 24 * 3600_000 }], sai: true },
        expirouComUmColega: { passagens: [{ status: "timeout", ha: 24 * 3600_000, externo: "cw-1" }], sai: false },
        semPassagem: { passagens: [], sai: false },
        parouDepois: { passagens: [{ status: "degraded", ha: 3600_000 }], parou: 60_000, sai: false },
        parouAntes: { passagens: [{ status: "degraded", ha: 3600_000 }], parou: 2 * 3600_000, sai: true },
        colegaChamado: { passagens: [{ status: "degraded", ha: 3600_000 }, { status: "waiting", ha: 60_000 }], sai: false },
        ultimaFechada: { passagens: [{ status: "degraded", ha: 3 * 3600_000 }, { status: "resumed", ha: 3600_000 }], sai: false },
      };
      for (const [nome, caso] of Object.entries(casos)) {
        const conversa = await abrir(tenantA, canalA);
        await forcar(conversa.id, "pausada", null);
        for (const [i, p] of caso.passagens.entries()) {
          await admin.query(
            "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, motivo, status, opened_at, external_id) " +
              "VALUES ($1, $2, $3, 'ensaio', $4, $5, $6)",
            [`h-2a-${nome}-${i}-${conversa.id}`, tenantA, conversa.id, p.status, new Date(T0.getTime() - p.ha), p.externo ?? null],
          );
        }
        if (caso.parou !== undefined) {
          const quando = new Date(T0.getTime() - caso.parou);
          await admin.query(
            "INSERT INTO platform.consent_event " +
              "(tenant_id, contact_id, purpose, text_version, accepted, canal, evidence_hash, ocorrido_em, registado_em) " +
              "VALUES ($1, $2, 'marketing', 'v1', false, 'whatsapp', $3, $4, $4)",
            [tenantA, conversa.contactId, Buffer.alloc(32, Math.floor(Math.random() * 256)), quando],
          );
        }
        const { rows } = await comTenantReal(app, tenantA, () =>
          app.query<{ sai: boolean }>(SQL_PAUSA_POR_DEGRADACAO, [tenantA, conversa.id]),
        );
        assert.equal(rows[0]?.sai, caso.sai, nome);
      }
    });

    it("**o cliente que volta ao assistente cancela so as degradadas da conversa dele** (KAM-459)", async () => {
      const conversa = await abrir(tenantA, canalA);
      const outra = await abrir(tenantA, canalA);
      const passagem = async (id: string, doTenant: string, daConversa: string, status: string) =>
        admin.query(
          "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, motivo, status, opened_at) " +
            "VALUES ($1, $2, $3, 'ensaio', $4, clock_timestamp())",
          [id, doTenant, daConversa, status],
        );
      const estado = async (id: string) =>
        (await admin.query<{ status: string }>("SELECT status FROM platform.handoffs WHERE handoff_id = $1", [id])).rows[0]?.status;
      const alvo = { tenantId: tenantA, conversationId: conversa.id };
      const [h0, h1, h2, vizinha] = [0, 1, 2, 3].map((n) => `h-459-${n}-${conversa.id}`) as [string, string, string, string];
      await passagem(h0, tenantA, conversa.id, "resumed");
      await passagem(h1, tenantA, conversa.id, "degraded");
      await passagem(vizinha, tenantA, outra.id, "degraded");
      await forcar(conversa.id, "pausada", null);

      assert.equal((await maquina(app).disparar(alvo, "cliente_escreveu")).modo, "bot");
      assert.deepEqual(
        [await estado(h0), await estado(h1), await estado(vizinha)],
        ["resumed", "cancelled", "degraded"],
      );

      // Ainda sem outra mais nova: a cancelada nao se reabre por estar cancelada.
      const cancelada = await maquina(app).disparar({ ...alvo, passagemPorReabrir: h1 }, "handoff_pedido");
      assert.deepEqual([cancelada.modo, cancelada.ganhou], ["bot", false]);

      // A segunda falha volta a pausar: so a passagem dela se reabre.
      await passagem(h2, tenantA, conversa.id, "degraded");
      await maquina(app).disparar(alvo, "pausa_do_assistente");
      const antiga = await maquina(app).disparar({ ...alvo, passagemPorReabrir: h1 }, "handoff_pedido");
      assert.deepEqual([antiga.modo, antiga.ganhou], ["pausada", false]);
      const nova = await maquina(app).disparar({ ...alvo, passagemPorReabrir: h2 }, "handoff_pedido");
      assert.deepEqual([nova.modo, nova.ganhou], ["humano", true]);
    });

    it("**de duas degradadas na mesma conversa so a mais nova se reabre** (KAM-459)", async () => {
      // O «Continuar» com a conversa ja em `bot` (a pausa nao entrou) nao cancela a primeira.
      const conversa = await abrir(tenantA, canalA);
      await forcar(conversa.id, "pausada", null);
      const ids = [1, 2, 3].map((n) => `h-459b-${n}-${conversa.id}`);
      for (const [i, id] of ids.entries()) {
        await admin.query(
          "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, motivo, status, opened_at) " +
            "VALUES ($1, $2, $3, 'ensaio', $4, clock_timestamp())",
          [id, tenantA, conversa.id, i === 2 ? "cancelled" : "degraded"],
        );
      }
      const alvo = { tenantId: tenantA, conversationId: conversa.id };
      assert.equal((await maquina(app).disparar({ ...alvo, passagemPorReabrir: ids[0] as string }, "handoff_pedido")).ganhou, false);
      // A terceira esta `cancelled`: ninguem ficou chamado por ela, e a segunda vale.
      assert.equal((await maquina(app).disparar({ ...alvo, passagemPorReabrir: ids[1] as string }, "handoff_pedido")).modo, "humano");
    });

    it("**em `bot`, so o «Continuar» depois do aviso desta passagem a dispensa** (KAM-620)", async () => {
      // Minutos a contar do pedido. O toque escreve-se como a entrada o escreve.
      const casos: Record<string, { readonly aviso?: number; readonly toque?: number; readonly estado?: string; readonly chave?: string; readonly modo?: "pausada"; readonly tarde?: true; readonly abre: boolean }> = {
        "tocou depois do aviso": { aviso: 1, toque: 2, abre: false },
        "tocou antes de a passagem estar na base": { aviso: 1, toque: 2, tarde: true, abre: false },
        "nao tocou": { aviso: 1, abre: true },
        "tocou antes do aviso": { aviso: 2, toque: 1, abre: true },
        "o aviso e de um pedido anterior": { aviso: -2, toque: 1, abre: true },
        "o aviso nao saiu": { aviso: 1, toque: 2, estado: "failed", abre: true },
        "outra mensagem, sem o botao da passagem": { aviso: 1, toque: 2, chave: "aviso", abre: true },
        "a conversa ja esta em pausa por outra razao": { aviso: 1, toque: 2, modo: "pausada", abre: true },
      };
      for (const [nome, caso] of Object.entries(casos)) {
        const conversa = await abrir(tenantA, canalA);
        const id = `h-620-${conversa.id}`;
        const em = (minutos: number) => new Date(Date.now() - 600_000 + minutos * 60_000);
        const pedida = () => admin.query(
          "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, motivo, status, opened_at) VALUES ($1, $2, $3, 'ensaio', 'degraded', $4)",
          [id, tenantA, conversa.id, em(0)],
        );
        if (caso.tarde !== true) await pedida();
        if (caso.aviso !== undefined) {
          await admin.query(
            "INSERT INTO platform.outbound_messages (tenant_id, channel_id, contact_id, conversation_id, idempotency_key, kind, state, created_at) " +
              "SELECT tenant_id, channel_id, contact_id, id, $2, 'service', $3, $4 FROM platform.conversations WHERE id = $1",
            [conversa.id, `${caso.chave ?? "hnd:degradado"}:${conversa.id}:1`, caso.estado ?? "sent", em(caso.aviso)],
          );
        }
        if (caso.toque !== undefined) {
          const tocar = (minutos: number) =>
            comTenantReal(app, tenantA, () => app.query(SQL_ESCOLHER_O_ASSISTENTE, [tenantA, conversa.id, em(minutos)]));
          await tocar(caso.toque);
          // Um toque mais antigo, que a fila só trata agora, não apaga este.
          await tocar(caso.toque - 5);
        }
        // KAM-579: o pedido que esperou na fila regista-se depois do toque, com a hora a que foi feito.
        if (caso.tarde === true) {
          const { rowCount } = await comTenantReal(app, tenantA, () =>
            app.query(SQL_REGISTAR_DEGRADADA, [id, tenantA, conversa.id, "ensaio", em(0)]));
          assert.equal(rowCount, 1, "o registo tardio nao entrou");
        }
        await forcar(conversa.id, caso.modo ?? "bot", null);
        const r = await maquina(app).disparar({ tenantId: tenantA, conversationId: conversa.id, passagemPorReabrir: id }, "handoff_pedido");
        assert.equal(r.ganhou, caso.abre, nome);
      }
    });

    it("**o resolvido tira da pausa, menos quem disse «PARAR» desde a ultima passagem** (KAM-343, decisao 10)", async () => {
      const casos: Record<string, { readonly passagens: readonly number[]; readonly parou?: number; readonly sai: boolean }> = {
        semParar: { passagens: [3600_000], sai: true },
        parouDepois: { passagens: [3600_000], parou: 60_000, sai: false },
        parouAntes: { passagens: [3600_000], parou: 2 * 3600_000, sai: true },
        // Duas passagens e o «PARAR» entre elas: conta a ultima, e a pausa sai.
        parouEntreAsDuas: { passagens: [5 * 3600_000, 3600_000], parou: 2 * 3600_000, sai: true },
      };
      for (const [nome, caso] of Object.entries(casos)) {
        const conversa = await abrir(tenantA, canalA);
        await forcar(conversa.id, "pausada", null);
        for (const [i, ha] of caso.passagens.entries()) {
          await admin.query(
            "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, motivo, status, opened_at) " +
              "VALUES ($1, $2, $3, 'ensaio', 'waiting', $4)",
            [`h-10-${nome}-${i}-${conversa.id}`, tenantA, conversa.id, new Date(T0.getTime() - ha)],
          );
        }
        if (caso.parou !== undefined) {
          const quando = new Date(T0.getTime() - caso.parou);
          await admin.query(
            "INSERT INTO platform.consent_event " +
              "(tenant_id, contact_id, purpose, text_version, accepted, canal, evidence_hash, ocorrido_em, registado_em) " +
              "VALUES ($1, $2, 'marketing', 'v1', false, 'whatsapp', $3, $4, $4)",
            [tenantA, conversa.contactId, Buffer.alloc(32, Math.floor(Math.random() * 256)), quando],
          );
        }
        const { rows } = await comTenantReal(app, tenantA, () =>
          app.query<{ sai: boolean }>(SQL_PAUSA_SEM_PARAR, [tenantA, conversa.id]),
        );
        assert.equal(rows[0]?.sai, caso.sai, nome);
      }
    });

    it("uma conversa em `humano` sem actividade e sem handoff NAO e pausada", async () => {
      // O lado seguro, declarado no `SQL_PAUSAR_POR_INACTIVIDADE`: ficar em
      // `humano` mantém o bot calado, e o invariante do §10.2 é que o bot não
      // interrompe uma pessoa. Pausar por omissão era deixar o assistente
      // retomar uma conversa cuja história não conhecemos.
      const orfa = await abrir(tenantA, canalA);
      await forcar(orfa.id, "humano", null);
      const r = await maquina(app).pausarPorInactividade(tenantA);
      assert.ok(!r.ids.includes(orfa.id));
      assert.equal((await estadoDe(orfa.id)).mode, "humano");
      // E depois de ser pausada à mão, deixa de aparecer: o *job* é idempotente.
      await forcar(orfa.id, "pausada", null);
      assert.ok(!(await maquina(app).pausarPorInactividade(tenantA)).ids.includes(orfa.id));
    });

    it("**o prazo da pausa (KAM-353, D1): volta a `bot` a pausa vencida, e fica a do «PARAR» e a com colega a espera**", async () => {
      const vencida = Date.now() - 25 * 3600_000;
      const casos: Record<string, { modo: string; inbound: number | null; parou?: boolean; esperando?: boolean; sai: boolean }> = {
        vencida: { modo: "pausada", inbound: vencida, sai: true },
        recente: { modo: "pausada", inbound: Date.now() - 3600_000, sai: false },
        semRelogio: { modo: "pausada", inbound: null, sai: false },
        doParar: { modo: "pausada", inbound: vencida, parou: true, sai: false },
        comColega: { modo: "pausada", inbound: vencida, esperando: true, sai: false },
        emHumano: { modo: "humano", inbound: vencida, sai: false },
      };
      const ids: Record<string, string> = {};
      for (const [nome, caso] of Object.entries(casos)) {
        const conversa = await abrir(tenantA, canalA);
        ids[nome] = conversa.id;
        await forcar(conversa.id, caso.modo, null);
        // A janela anda com a entrada (`conversations_janela_ck`): as duas a `NULL`, ou 24 h depois.
        await admin.query(
          "UPDATE platform.conversations SET last_inbound_at = $2::timestamptz, window_expires_at = $2::timestamptz + interval '24 hours' WHERE id = $1",
          [conversa.id, caso.inbound === null ? null : new Date(caso.inbound)],
        );
        if (caso.parou === true) {
          await admin.query(
            "INSERT INTO platform.consent_event " +
              "(tenant_id, contact_id, purpose, text_version, accepted, canal, evidence_hash, ocorrido_em, registado_em) " +
              "VALUES ($1, $2, 'marketing', 'v1', false, 'whatsapp', $3, now(), now())",
            [tenantA, conversa.contactId, Buffer.alloc(32, 7)],
          );
        }
        if (caso.esperando === true) {
          await admin.query(
            "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, motivo, opened_at) " +
              "VALUES ($1, $2, $3, 'ensaio', now())",
            [`h-prazo-${conversa.id}`, tenantA, conversa.id],
          );
        }
      }
      const m = maquina(app, () => new Date());
      const r = await m.reactivarPausasVencidas(tenantA);
      for (const [nome, caso] of Object.entries(casos)) {
        assert.equal(r.ids.includes(ids[nome] ?? ""), caso.sai, nome);
        assert.equal((await estadoDe(ids[nome] ?? "")).mode, caso.sai ? "bot" : caso.modo, nome);
      }
      assert.equal(r.eventos.length, r.pausadas);
      // Idempotente pelo predicado: a segunda volta ja nao a ve.
      assert.ok(!(await m.reactivarPausasVencidas(tenantA)).ids.includes(ids.vencida ?? ""));
    });

    it("correr o job duas vezes seguidas pausa N e depois 0", async () => {
      const velha = await abrir(tenantA, canalA);
      await forcar(velha.id, "humano", new Date(T0.getTime() - 25 * 3600_000));
      const m = maquina(app);
      const primeira = await m.pausarPorInactividade(tenantA);
      assert.ok(primeira.ids.includes(velha.id));
      const segunda = await m.pausarPorInactividade(tenantA);
      assert.ok(!segunda.ids.includes(velha.id));
    });
  });

  // ---------------------------------------------------------------------------
  describe("KAM-327 — os pontos de entrada disparam o gatilho e deixam a v3", () => {
    /** Os `conversation.mode_changed` de uma conversa, por ordem: versão e modo. */
    async function eventosDe(conversationId: string): Promise<readonly [number, string][]> {
      const { rows } = await admin.query<{ versao: number; modo: string }>(
        "SELECT versao, envelope->'payload'->>'modo' AS modo FROM platform.events_outbox " +
          "WHERE tipo = 'conversation.mode_changed' AND agregado_id = $1 ORDER BY id",
        [conversationId],
      );
      return rows.map((l) => [l.versao, l.modo]);
    }

    function contexto(): ChannelContext {
      return {
        tenant_id: tenantA,
        channel_id: canalA,
        vertical: "vendedor",
        plano: "free",
        estado_tenant: "ativo",
        estado_canal: "ativo",
        channel_mode: "coexistencia",
        origem: "pme",
      } as ChannelContext;
    }

    /** O *echo* do dono pelo tratador de produção, com a conversa do contacto dado. */
    function echo(contactId: string, marca: string, comandoBot = false) {
      const tratar = tratadorDoEcho({
        bd: app,
        // A resolução de identidade é do KAM-008 e prova-se lá; aqui é o contacto.
        contacto: async () => ({ contactId }),
        maquina: maquina(app, () => T_ECHO),
      });
      return tratar({
        contexto: contexto(),
        conversationId: null,
        contactId: null,
        wamid: `wamid-kam327-${marca}-${contactId}`,
        modo: null,
        interlocutor: { bsuid: null, telefone: "999123456789" },
        ...(comandoBot ? { comandoBot: true as const } : {}),
      });
    }

    it("o echo do dono leva a conversa de `bot` a `dono`, com um evento v3", async () => {
      const conversa = await abrir(tenantA, canalA);
      const r = await echo(conversa.contactId, "dono");
      assert.equal(r?.mudou, true);
      assert.equal((await estadoDe(conversa.id)).mode, "dono");
      assert.deepEqual(await eventosDe(conversa.id), [[3, "dono"]]);
    });

    it("o `/bot` do dono devolve a conversa a `bot`, com um evento v3", async () => {
      const conversa = await abrir(tenantA, canalA);
      await forcar(conversa.id, "dono", T0);
      await echo(conversa.contactId, "bot", true);
      assert.equal((await estadoDe(conversa.id)).mode, "bot");
      assert.deepEqual(await eventosDe(conversa.id), [[3, "bot"]]);
    });

    it("um destinatario sem conversa nao transita nem emite", async () => {
      const semConversa = await criarContacto(tenantA);
      assert.equal(await echo(semConversa, "sem"), null);
      const { rows } = await admin.query(
        "SELECT 1 FROM platform.conversations WHERE tenant_id = $1 AND contact_id = $2",
        [tenantA, semConversa],
      );
      assert.equal(rows.length, 0, "um echo nao abre conversa");
    });

    /** O CHR com a porta `modos` ligada à máquina, como o `worker-canal` a monta. */
    function chrLigado(contactId: string, jobs: AgentInvocation[], aoDono: unknown[], m = maquina(app)) {
      return new Chr({
        resolvedor: new ResolvedorDeCanal(resolver as never),
        contacto: async () => ({ contactId }),
        entrega: {
          agr: async (invocacao) => {
            jobs.push(invocacao);
          },
          dono: async (destino) => {
            aoDono.push(destino);
          },
        },
        quarentena: async () => undefined,
        metricas: new MetricasDoChr(),
        comTenant: comTenantDe(app),
        modos: async (alvo) => (await m.disparar(alvo, "cliente_escreveu")).modo,
      });
    }

    function mensagem(marca: string, conversationId: string): EventoDeEntrada {
      return {
        kind: "message",
        eventKey: `wamid-kam327-${marca}-${conversationId}`,
        wabaId: "waba-ensaio",
        phoneNumberId: pnidA,
        waType: "text",
        interlocutor: { bsuid: null, telefone: "999123456789" },
      };
    }

    it("em `dono` com o silencio expirado, o cliente devolve a conversa a `bot` e o AGR recebe", async () => {
      const conversa = await abrir(tenantA, canalA);
      await forcar(conversa.id, "dono", new Date(T0.getTime() - 31 * 60_000));
      const jobs: AgentInvocation[] = [];
      const r = await chrLigado(conversa.contactId, jobs, []).tratar(mensagem("silencio", conversa.id));
      assert.equal(r.desfecho, "encaminhado");
      assert.equal(jobs.length, 1);
      assert.equal((await estadoDe(conversa.id)).mode, "bot");
      assert.deepEqual(await eventosDe(conversa.id), [[3, "bot"]]);
    });

    it("em `dono` com o dono activo, o cliente nao transita nem emite", async () => {
      const conversa = await abrir(tenantA, canalA);
      await forcar(conversa.id, "dono", new Date(T0.getTime() - 5 * 60_000));
      const jobs: AgentInvocation[] = [];
      await chrLigado(conversa.contactId, jobs, []).tratar(mensagem("activo", conversa.id));
      assert.equal(jobs.length, 0);
      assert.equal((await estadoDe(conversa.id)).mode, "dono");
      assert.deepEqual(await eventosDe(conversa.id), []);
    });

    it("KAM-425: o silencio do dono e o que a loja escolheu, e o da outra loja fica na omissao", async () => {
      const chave = "atendimento.silencio_dono_min";
      // Pelo administrador, que nao se audita: uma linha de `audit_log` nao deixava apagar o tenant.
      const escolher = (versao: number, valor: number | null) =>
        admin.query(
          "INSERT INTO platform.tenant_settings (tenant_id, chave, versao, valor, actor_type, actor_id) " +
            "VALUES ($1, $2, $3, $4::jsonb, 'owner', 'dono-ensaio')",
          [tenantA, chave, versao, valor === null ? null : JSON.stringify(valor)],
        );
      const lojas = () =>
        new MaquinaDeModos({
          comTenant: comTenantDe(app) as never,
          emitir: emitirModoMudado,
          agora: () => T0,
          silencioDoDonoMs: silencioDaLoja(),
        });
      const ha = (minutos: number) => new Date(T0.getTime() - minutos * 60_000);
      const conversa = await abrir(tenantA, canalA);
      const jobs: AgentInvocation[] = [];
      const escreve = (marca: string) =>
        chrLigado(conversa.contactId, jobs, [], lojas()).tratar(mensagem(marca, conversa.id));

      await escolher(1, 60);
      await forcar(conversa.id, "dono", ha(31));
      await escreve("loja-60-31");
      assert.equal((await estadoDe(conversa.id)).mode, "dono", "aos 31 minutos a conversa ainda e do dono");
      assert.equal(jobs.length, 0);
      await forcar(conversa.id, "dono", ha(60));
      await escreve("loja-60-60");
      assert.equal((await estadoDe(conversa.id)).mode, "bot");
      assert.equal(jobs.length, 1);

      // A outra loja nao escolheu: a definicao de A nao a alcanca.
      const outra = await abrir(tenantB, canalB);
      await forcar(outra.id, "dono", ha(31));
      const r = await lojas().disparar({ tenantId: tenantB, conversationId: outra.id }, "cliente_escreveu");
      assert.equal(r.modo, "bot");

      // Reposta na omissao, volta aos 30 minutos no pedido seguinte.
      await escolher(2, null);
      await forcar(conversa.id, "dono", ha(31));
      await escreve("loja-omissao");
      assert.equal((await estadoDe(conversa.id)).mode, "bot");
    });

    it("em `pausada`, uma mensagem sem o aviso nao reactiva: fica, sem evento e sem AGR", async () => {
      const conversa = await abrir(tenantA, canalA);
      await forcar(conversa.id, "pausada", null);
      const jobs: AgentInvocation[] = [];
      const aoDono: unknown[] = [];
      await chrLigado(conversa.contactId, jobs, aoDono).tratar(mensagem("pausada", conversa.id));
      assert.equal(jobs.length, 0);
      assert.equal(aoDono.length, 1);
      assert.equal((await estadoDe(conversa.id)).mode, "pausada");
      assert.deepEqual(await eventosDe(conversa.id), []);
    });

    it("a volta das 24 h, como `kamba_batch` e `kamba_app`: duas voltas pausam uma vez e emitem um evento", async () => {
      const velha = await abrir(tenantA, canalA);
      await forcar(velha.id, "humano", new Date(T0.getTime() - 25 * 3600_000));
      const m = maquina(app);
      const primeira = await voltaDaInactividade(lote, m);
      const segunda = await voltaDaInactividade(lote, m);
      assert.equal(primeira.falhas, 0);
      assert.equal(segunda.falhas, 0);
      assert.ok(primeira.tenants >= 2, "os dois tenants `ativo` deste ensaio");
      assert.equal((await estadoDe(velha.id)).mode, "pausada");
      assert.deepEqual(await eventosDe(velha.id), [[3, "pausada"]]);
    });
  });

  // ---------------------------------------------------------------------------
  describe("KAM-329 — o HND dispara `handoff_pedido` e `handoff_resolvido` pela maquina", () => {
    async function modosEmitidos(conversationId: string): Promise<readonly [number, string][]> {
      const { rows } = await admin.query<{ versao: number; modo: string }>(
        "SELECT versao, envelope->'payload'->>'modo' AS modo FROM platform.events_outbox " +
          "WHERE tipo = 'conversation.mode_changed' AND agregado_id = $1 ORDER BY id",
        [conversationId],
      );
      return rows.map((l) => [l.versao, l.modo]);
    }

    /**
     * O HND com o provedor de fora substituido: a linha em `handoffs` é real
     * (escrita pelo administrador, como o `SQL_ABRIR_HANDOFF` a escreveria) e o
     * estado que o provedor deu é o do ensaio. O resto — a leitura da passagem
     * como `kamba_app`, a máquina e a `v3` — é o código de produção.
     */
    function hnd(estado: "waiting" | "degraded", externalId: string) {
      return {
        async openHandoff(p: { tenantId: string; conversationId: string; handoffId: string; motivo: string }) {
          await admin.query(
            "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, motivo, status, external_id) " +
              "VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT (handoff_id) DO NOTHING",
            [p.handoffId, p.tenantId, p.conversationId, p.motivo, estado, estado === "waiting" ? externalId : null],
          );
          return { externalId: estado === "waiting" ? externalId : "", repetido: false, estado };
        },
        async receber() {
          return { aceite: true as const };
        },
      };
    }

    function resolvido(handoffId: string, externalId: string) {
      return {
        event: "conversation_status_changed",
        conversation: { id: externalId, status: "resolved", custom_attributes: { handoffId } },
      };
    }

    it("o provedor aceitou: `bot -> humano` com a v3; o `resolved` devolve-a a `bot` com a v3", async () => {
      const conversa = await abrir(tenantA, canalA);
      const passagem = passagemPelaMaquina({ bd: app, handoff: hnd("waiting", "cw-42") as never, maquina: maquina(app) });
      const pedido = {
        tenantId: tenantA,
        contactId: conversa.contactId,
        conversationId: conversa.id,
        handoffId: `hid-329-${conversa.id}`,
        motivo: "pedido_do_cliente",
        resumo: "quer falar com a loja",
      };
      const { aberto, modo } = await passagem.abrir(pedido);
      assert.equal(aberto.estado, "waiting");
      assert.equal(modo?.modo, "humano");
      assert.equal((await estadoDe(conversa.id)).mode, "humano");
      // Repetir o pedido nao emite de novo: `humano + handoff_pedido` e sem efeito.
      await passagem.abrir(pedido);
      const v = await passagem.receber(tenantA, "segredo", resolvido(pedido.handoffId, "cw-42"));
      assert.equal(v.aceite, true);
      assert.equal((await estadoDe(conversa.id)).mode, "bot");
      assert.deepEqual(await modosEmitidos(conversa.id), [[3, "humano"], [3, "bot"]]);
    });

    it("o provedor nao aceitou (`degraded`): a conversa fica em `bot` e nada se emite", async () => {
      const conversa = await abrir(tenantA, canalA);
      const passagem = passagemPelaMaquina({ bd: app, handoff: hnd("degraded", "") as never, maquina: maquina(app) });
      const { modo } = await passagem.abrir({
        tenantId: tenantA,
        contactId: conversa.contactId,
        conversationId: conversa.id,
        handoffId: `hid-329-deg-${conversa.id}`,
        motivo: "pedido_do_cliente",
        resumo: "quer falar com a loja",
      });
      assert.equal(modo, null);
      assert.equal((await estadoDe(conversa.id)).mode, "bot");
      assert.deepEqual(await modosEmitidos(conversa.id), []);
    });

    it("um `resolved` de outra conversa do provedor, ou de outro tenant, nao transita", async () => {
      const conversa = await abrir(tenantA, canalA);
      const passagem = passagemPelaMaquina({ bd: app, handoff: hnd("waiting", "cw-7") as never, maquina: maquina(app) });
      const handoffId = `hid-329-outra-${conversa.id}`;
      await passagem.abrir({
        tenantId: tenantA,
        contactId: conversa.contactId,
        conversationId: conversa.id,
        handoffId,
        motivo: "pedido_do_cliente",
        resumo: "x",
      });
      await passagem.receber(tenantA, "segredo", resolvido(handoffId, "cw-8"));
      await passagem.receber(tenantB, "segredo", resolvido(handoffId, "cw-7"));
      assert.equal((await estadoDe(conversa.id)).mode, "humano");
      assert.deepEqual(await modosEmitidos(conversa.id), [[3, "humano"]]);
    });

    it("**um `resolved` com a conversa presa fica para depois, e entao cumpre-se** (KAM-466)", async () => {
      const conversa = await abrir(tenantA, canalA);
      const handoffId = `hid-466-res-${conversa.id}`;
      const ligacao = await ligar("app", LIMITES_DO_HND);
      const dono = await ligar("admin");
      const porResolver: { tenantId: string; handoffId: string; externalId: string }[] = [];
      const montar = (aoNaoResolver?: (alvo: (typeof porResolver)[number]) => Promise<void>) =>
        passagemPelaMaquina({
          bd: ligacao,
          handoff: hnd("waiting", "cw-5") as never,
          maquina: new MaquinaDeModos({ comTenant: comTenantDe(ligacao) as never, esperaPelaConversaMs: 300 }),
          ...(aoNaoResolver === undefined ? {} : { aoNaoResolver }),
        });
      const passagem = montar(async (alvo) => void porResolver.push(alvo));
      try {
        await passagem.abrir({ tenantId: tenantA, contactId: conversa.contactId, conversationId: conversa.id, handoffId, motivo: "m", resumo: "r" });
        await dono.query("SELECT pg_advisory_lock(hashtextextended($1::text || ':' || $2::text, 0))", [tenantA, conversa.contactId]);
        await assert.rejects(montar().receber(tenantA, "s", resolvido(handoffId, "cw-5")), eLimiteDeEspera);
        await passagem.receber(tenantA, "s", resolvido(handoffId, "cw-5"));
        assert.deepEqual(porResolver, [{ tenantId: tenantA, handoffId, externalId: "cw-5" }]);
        assert.equal((await estadoDe(conversa.id)).mode, "humano");
        await dono.query("SELECT pg_advisory_unlock_all()");
        await passagem.resolvido(tenantA, handoffId, "cw-5");
        assert.equal((await estadoDe(conversa.id)).mode, "bot");
      } finally {
        await dono.end();
        await ligacao.end();
      }
    });

    it("um `resolved` atrasado de uma passagem antiga nao devolve a `bot` a conversa da passagem actual", async () => {
      const conversa = await abrir(tenantA, canalA);
      const base = { tenantId: tenantA, contactId: conversa.contactId, conversationId: conversa.id, motivo: "m", resumo: "r" };
      const h1 = `hid-329-h1-${conversa.id}`;
      const h2 = `hid-329-h2-${conversa.id}`;
      await passagemPelaMaquina({ bd: app, handoff: hnd("waiting", "cw-1") as never, maquina: maquina(app) }).abrir({ ...base, handoffId: h1 });
      await passagemPelaMaquina({ bd: app, handoff: hnd("waiting", "cw-1") as never, maquina: maquina(app) }).receber(tenantA, "s", resolvido(h1, "cw-1"));
      // A segunda passagem abre-se depois: o `opened_at` dela e posterior.
      await admin.query("UPDATE platform.handoffs SET opened_at = now() - interval '1 hour' WHERE handoff_id = $1", [h1]);
      const segunda = passagemPelaMaquina({ bd: app, handoff: hnd("waiting", "cw-2") as never, maquina: maquina(app) });
      await segunda.abrir({ ...base, handoffId: h2 });
      assert.equal((await estadoDe(conversa.id)).mode, "humano");
      await segunda.receber(tenantA, "s", resolvido(h1, "cw-1"));
      assert.equal((await estadoDe(conversa.id)).mode, "humano");
      assert.deepEqual(await modosEmitidos(conversa.id), [[3, "humano"], [3, "bot"], [3, "humano"]]);
    });
  });

  // ---------------------------------------------------------------------------
  describe("critério 6 — o evento vai para o outbox, na mesma transacção", () => {
    it("uma transicao deixa um `conversation.mode_changed` no outbox", async () => {
      const conversa = await abrir(tenantA, canalA);
      const r = await maquina(app, () => T_ECHO).disparar(
        { tenantId: tenantA, conversationId: conversa.id },
        "echo_do_dono",
      );
      assert.ok(r.eventoId !== null);
      // **O `payload` vive dentro do `envelope`**, e não é uma coluna: a `0004`
      // dá à `events_outbox` um `envelope jsonb` que o `evt_emitir` constrói em
      // SQL (ADR-009), e é lá que o `classe_pii` e a carga estão. Medido — a
      // primeira versão desta asserção pediu uma coluna `payload` e levou um
      // `42703`.
      const { rows } = await admin.query<{
        tipo: string;
        versao: number;
        envelope: {
          payload: { thread_id: string; modo: string };
          classe_pii: string;
        };
      }>(
        "SELECT tipo, versao, envelope FROM platform.events_outbox WHERE event_id = $1",
        [r.eventoId],
      );
      assert.equal(rows.length, 1);
      assert.equal(rows[0]?.tipo, "conversation.mode_changed");
      assert.equal(rows[0]?.versao, 3);
      assert.equal(rows[0]?.envelope.classe_pii, "P0");
      // **`dono` sai como `dono`** desde a v3 (KAM-326): até à v2 saía como
      // `humano`, e um consumidor não o distinguia de um agente no Chatwoot.
      assert.equal(rows[0]?.envelope.payload.modo, "dono");
      assert.equal(rows[0]?.envelope.payload.thread_id, `${tenantA}:${conversa.contactId}`);
    });

    it("o payload nao leva telefone, conteudo nem o id da conversa", async () => {
      // O DoD «Privacidade». O `thread_id` leva `tenant_id` e `contact_id`, que
      // são UUID nossos (o `contact_id` é a referência opaca do KAM-008); o
      // `conversation_id` vai no `agregado_id` do envelope, que é onde se
      // audita, e não na carga.
      const conversa = await abrir(tenantA, canalA);
      const r = await maquina(app).disparar(
        { tenantId: tenantA, conversationId: conversa.id },
        "opt_out",
      );
      const { rows } = await admin.query<{
        envelope: { payload: Record<string, unknown> };
        agregado_id: string;
      }>(
        "SELECT envelope, agregado_id FROM platform.events_outbox WHERE event_id = $1",
        [r.eventoId],
      );
      const payload = rows[0]?.envelope.payload ?? {};
      assert.deepEqual(Object.keys(payload).sort(), ["modo", "thread_id"]);
      assert.equal(rows[0]?.agregado_id, conversa.id);
      const texto = JSON.stringify(payload);

      // **Os canários são valores inteiros, e não sequências de dígitos** — e é
      // um defeito medido (KAM-166). A primeira versão desta asserção procurava
      // `"999"` no texto do payload; o payload é `{modo, thread_id}` e o
      // `thread_id` é `tenant_id:contact_id`, ou seja **64 dígitos
      // hexadecimais** vindos de dois `gen_random_uuid()`. A probabilidade de
      // `999` nascer de um UUID em alguma das 62 posições é
      // `1 - (1 - 16^-3)^62` ≈ **1,5% por execução** — e foi isso que pintou o
      // gate 8 do PR #78 de vermelho com o `main` verde e a reexecução do mesmo
      // commit a passar. A lição já estava escrita por extenso nesta casa, em
      // `db/tests_agr/test_idempotencia.py` (`test_a_base_recusa_uma_chave_que_nao_seja_um_sha256`):
      // um `sha256` pode conter quatro dígitos de um telefone, pelo que a prova
      // tem de ser sobre **o valor** e não sobre dígitos soltos.
      //
      // O canário do telefone é o do intervalo fictício da casa (`999` + nove
      // algarismos — a forma do `telefoneDeEnsaio()` e do evento do critério 5),
      // **por inteiro**: doze dígitos não nascem por acaso de 64 hex. E **não
      // está semeado nos dados**, de propósito e com a razão medida: a
      // plataforma não guarda telefone em claro em sítio nenhum — a `contacts` só
      // tem `phone_hmac` (revisão `0003`) e o número vive cifrado em
      // `contact_endpoints.phone_enc` —, pelo que semear um aqui pedia o
      // arranque do KAM-008 inteiro e deixaria na base um HMAC, e não estes
      // dígitos. Fica como asserção de regressão: se alguém alargar a carga para
      // levar o interlocutor, ela apanha-o.
      const CANARIO_TELEFONE = "999123456789";
      assert.ok(
        !texto.includes(CANARIO_TELEFONE),
        `um telefone sintetico chegou ao payload: ${texto}`,
      );

      // **E o canário que está montado**: o `conversation_id`, o terceiro nome do
      // título deste caso e um valor que este ensaio possui de facto. Está no
      // `agregado_id` do envelope (asserido acima) e **não** pode estar na
      // carga — é esta asserção que faz a prova não ser vazia, porque procura um
      // valor que existe nos dados do ensaio.
      assert.ok(
        !texto.includes(conversa.id),
        `o id da conversa chegou ao payload: ${texto}`,
      );

      // E o `thread_id` compara-se **carácter a carácter** com o que lhe é
      // devido, em vez de se procurar nele: uma igualdade exacta fecha a carga
      // toda de uma vez — nada foi acrescentado, nada foi trocado — e não
      // depende de nenhuma sequência de dígitos.
      assert.equal(payload["thread_id"], `${tenantA}:${conversa.contactId}`);
    });

    it("se a emissao levantar, a transicao e desfeita", async () => {
      // A propriedade que a porta receber o cliente garante: as duas escritas
      // confirmam juntas ou não confirma nenhuma. É o contrário da janela que o
      // `chr/eventos.ts` tem de declarar para o `contact.merged`.
      const conversa = await abrir(tenantA, canalA);
      const m = new MaquinaDeModos({
        comTenant: comTenantDe(app) as never,
        emitir: async () => {
          throw new Error("falha de ensaio na emissao");
        },
        agora: () => T0,
      });
      await assert.rejects(
        () => m.disparar({ tenantId: tenantA, conversationId: conversa.id }, "opt_out"),
        /falha de ensaio na emissao/,
      );
      assert.equal((await estadoDe(conversa.id)).mode, MODO_POR_OMISSAO);
    });
  });

  // ---------------------------------------------------------------------------
  describe("DoD — o privilégio da revisão 0016, por coluna", () => {
    it("`kamba_app` consegue agora escrever `mode` e `last_human_activity_at`", async () => {
      // A `0009` recusava-o, e o KAM-014 escreveu-o no seu critério 7: «`kamba_app`
      // **nao consegue** alterá-lo — o privilégio não existe». Esta revisão dá-lho,
      // e é esta asserção que o afirma.
      const conversa = await abrir(tenantA, canalA);
      await comTenantReal(app, tenantA, async () => {
        await app.query(
          "UPDATE platform.conversations SET mode = 'dono', last_human_activity_at = now() " +
            "WHERE tenant_id = $1 AND id = $2",
          [tenantA, conversa.id],
        );
      });
      assert.equal((await estadoDe(conversa.id)).mode, "dono");
    });

    it("`kamba_app` continua sem poder reescrever a identidade da conversa", async () => {
      // As quatro colunas que a `0016` **não** concede. Mover uma conversa de
      // contacto e de canal é reescrever a sua identidade, e quem o faz numa
      // fusão é o `kamba_identity`.
      const conversa = await abrir(tenantA, canalA);
      for (const coluna of ["contact_id", "channel_id", "tenant_id", "id"]) {
        await assert.rejects(
          () =>
            comTenantReal(app, tenantA, async () => {
              await app.query(
                `UPDATE platform.conversations SET ${coluna} = $1 WHERE id = $2`,
                [conversa.contactId, conversa.id],
              );
            }),
          /permission denied|42501/,
          coluna,
        );
      }
    });

    it("`kamba_resolver` nao le nem escreve conversas", async () => {
      const conversa = await abrir(tenantA, canalA);
      await assert.rejects(
        () => resolver.query("SELECT mode FROM platform.conversations WHERE id = $1", [conversa.id]),
        /permission denied|42501/,
      );
      await assert.rejects(
        () =>
          resolver.query("UPDATE platform.conversations SET mode = 'bot' WHERE id = $1", [
            conversa.id,
          ]),
        /permission denied|42501/,
      );
    });
  });

  // ---------------------------------------------------------------------------
  describe("DoD — isolamento de tenant (X-03)", () => {
    it("com o contexto de A, o modo de B nao se le nem se muda", async () => {
      const deB = await abrir(tenantB, canalB);
      await forcar(deB.id, "humano", null);
      // Ler: zero linhas, não a conversa de B.
      const lido = await comTenantReal(app, tenantA, () =>
        app.query(SQL_CONVERSA_PARA_MODO, [tenantB, deB.id]),
      );
      assert.equal((lido as { rows: unknown[] }).rows.length, 0);
      // Mudar: a máquina não encontra a conversa, e **não escreve**.
      await assert.rejects(
        () => maquina(app).disparar({ tenantId: tenantA, conversationId: deB.id }, "opt_out"),
        /nao ha conversa com este id neste tenant/,
      );
      assert.equal((await estadoDe(deB.id)).mode, "humano");
    });

    it("a guarda de A sobre uma conversa de B recusa o envio, e nao o deixa passar", async () => {
      // O lado seguro: uma conversa que a RLS não vê é tratada como «não está em
      // `bot`». Deixar passar era o assistente de A a enviar sobre uma conversa
      // de B.
      const deB = await abrir(tenantB, canalB);
      const decisao = await avaliar(
        { comTenant: comTenantDe(app) as never },
        {
          ...pedido(deB.id, deB.contactId, canalA, `x03-${deB.id}`),
          tenantId: tenantA,
        },
      );
      assert.equal(decisao.passa, false);
      // **E não escreve linha nenhuma**, nem para A nem para B: a
      // `outbound_messages_conversation_fk` é composta com o `tenant_id`, e um
      // `INSERT` de A a apontar para a conversa de B morria com `23503` — um
      // `throw` no passo 3 de sete do adapter, que deixava o turno sem resposta
      // e sem registo. Foi este teste que o apanhou.
      assert.equal(decisao.suprimida, null);
      assert.deepEqual(await saidasDe(deB.id), {});
    });
  });

  // ---------------------------------------------------------------------------
  /** Quantos `conversation.mode_changed` existem no outbox para uma conversa. */
  async function contarEventos(conversationId: string): Promise<number> {
    const { rows } = await admin.query<{ n: string }>(
      "SELECT count(*)::text AS n FROM platform.events_outbox " +
        "WHERE tipo = 'conversation.mode_changed' AND agregado_id = $1",
      [conversationId],
    );
    return Number(rows[0]?.n ?? "0");
  }

  /** O desfecho de uma intercalação. */
  interface Intercalacao {
    readonly ordem: "echo_primeiro" | "guarda_primeiro";
    readonly desfecho: "passou" | "suprimiu";
  }

  /**
   * Corre as 100 intercalações com a semente dada, sobre **uma** conversa que se
   * reinicia a cada volta.
   *
   * Uma conversa só e não 100: criar 100 conversas e 100 contactos por execução
   * fazia o ensaio escrever 400 linhas e, com o `reproduziveis` a correr o ciclo
   * duas vezes, 1 200. A propriedade que se mede é por volta, e reiniciar a
   * conversa entre voltas dá-a com o mesmo rigor.
   *
   * A chave de idempotência do envio muda a cada volta (`i` no nome): sem isso, o
   * `ON CONFLICT` da segunda supressão devolvia vazio e as contagens de saída
   * ficavam presas na primeira volta.
   */
  async function correrIntercalacoes(semente: number): Promise<{
    readonly ordens: readonly string[];
    readonly desfechos: readonly string[];
    readonly passou: number;
    readonly suprimiu: number;
    readonly echoPrimeiro: number;
    readonly guardaPrimeiro: number;
    readonly enviadasComEchoPrimeiro: number;
  }> {
    const aleatorio = prng(semente);
    const conversa = await abrir(tenantA, canalA);
    const voltas: Intercalacao[] = [];
    for (let i = 0; i < INTERCALACOES; i += 1) {
      // Reinicia a volta: `bot`, sem actividade humana, sem linhas de saída.
      await admin.query("DELETE FROM platform.outbound_messages WHERE conversation_id = $1", [
        conversa.id,
      ]);
      await forcar(conversa.id, "bot", null);

      const echoPrimeiro = aleatorio() < 0.5;
      const transicao = () =>
        maquina(app, () => T_ECHO).disparar(
          { tenantId: tenantA, conversationId: conversa.id },
          "echo_do_dono",
        );
      const guarda = () =>
        avaliar(
          { comTenant: comTenantDe(app2) as never },
          pedido(conversa.id, conversa.contactId, canalA, `corrida-${semente}-${i}`, T0),
        );

      let passou: boolean;
      if (echoPrimeiro) {
        // O *echo* **confirma** antes de a guarda começar: é o caso que o
        // critério nomeia, e aqui 0 mensagens têm de sair.
        await transicao();
        passou = (await guarda()).passa;
      } else {
        // A guarda corre inteira primeiro. O envio é legítimo: o *echo* ainda
        // não estava registado quando ela leu.
        passou = (await guarda()).passa;
        await transicao();
      }
      voltas.push({
        ordem: echoPrimeiro ? "echo_primeiro" : "guarda_primeiro",
        desfecho: passou ? "passou" : "suprimiu",
      });
    }
    return {
      ordens: voltas.map((v) => v.ordem),
      desfechos: voltas.map((v) => v.desfecho),
      passou: voltas.filter((v) => v.desfecho === "passou").length,
      suprimiu: voltas.filter((v) => v.desfecho === "suprimiu").length,
      echoPrimeiro: voltas.filter((v) => v.ordem === "echo_primeiro").length,
      guardaPrimeiro: voltas.filter((v) => v.ordem === "guarda_primeiro").length,
      enviadasComEchoPrimeiro: voltas.filter(
        (v) => v.ordem === "echo_primeiro" && v.desfecho === "passou",
      ).length,
    };
  }
});
