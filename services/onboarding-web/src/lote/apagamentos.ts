/**
 * O pedido de apagamento de um cliente, aplicado aos seis sítios (KAM-576), no `onboarding-lote`.
 *
 * ```text
 * cofre      o `eraseContact` do KAM-008: contacto cifrado, ficha, morada, chave
 * dat        carrinhos, orçamentos, lembretes e marcações que já passaram
 * sto        os ficheiros que mandou, menos os comprovativos de pagamento
 * agr        mensagens, respostas, passagens, avisos, memória do assistente e a própria conversa
 * idx        o índice só tem o catálogo: não há nada de um cliente
 * chatwoot   o contacto e as conversas dele
 * ```
 *
 * A volta parte dos **pedidos por fechar** (`dsar_requests`) e não dos eventos: um pedido anterior a isto também se
 * aplica. Cada sítio escreve a sua linha no `erasure_ledger`, depois anuncia, e o pedido fecha só com os seis.
 *
 * ```text
 * retencao_legal        um *hold* da loja ou de qualquer das fichas da pessoa: não se toca em nada
 * pessoa_da_loja        o dono e quem confirma pagamentos não se apagam como clientes
 * em_conversa           espera que a conversa pare, até 25 dias, para a resposta ao pedido chegar e nenhuma ficar sem saída
 * encomenda_por_acabar  o cofre espera por ela, com um prazo; o resto sai já
 * falha                 um sítio falhou; os outros seguiram, e a volta seguinte repete-o
 * ```
 *
 * **O cofre vai primeiro**, com a tranca do assistente tomada: quem escreve depois é um contacto novo, e o que se
 * apaga já não cresce. O pedido fecha numa volta posterior, que repete os seis, para apanhar o que estava a caminho.
 *
 * **Desligada por omissão**: apagar não se desfaz, e em produção liga-se por ordem do fundador.
 */

import { PurgaDoChatwoot } from "@kamba/core-ts/hnd";
import { EnvKeyProvider, FichaInesperadaError, Identidade, type ClienteDeIdentidade } from "@kamba/core-ts/identity";
import type { Logger } from "@kamba/core-ts/logger";
import { chaveDoContactoNoProvedor } from "@kamba/core-ts/modos";
import type { ConjuntoDoLote } from "@kamba/core-ts/qualidade";
import { cofreDoAtendimento, SecretAusenteError, type SecretProvider } from "@kamba/core-ts/secrets";
import type { StorageProvider } from "@kamba/core-ts/storage";
import { registoForaDoServidor, type ApagamentoRegistado, type RegistoFora } from "@kamba/core-ts/storage/registo_de_apagamentos";
import { comBatch, comTenant } from "@kamba/core-ts/tenant_guard";

export const VARIAVEL_DO_APAGAMENTO = "KAMBA_APAGAR_A_PEDIDO";

/** De cinco em cinco minutos. ***Proposta***. */
export const INTERVALO_DOS_APAGAMENTOS_MS = 5 * 60_000;

const MINUTO_MS = 60_000;
const HORA_MS = 60 * MINUTO_MS;
const DIA_MS = 24 * HORA_MS;

/** Quanto tempo tem a conversa de estar parada, e quanto se espera entre apagar o cofre e fechar. ***Proposta***. */
export const SOSSEGO_MS = 10 * MINUTO_MS;
/** O mesmo, com uma pessoa a tratar da conversa: a janela da Meta. ***Proposta***. */
export const SOSSEGO_COM_PESSOA_MS = 24 * HORA_MS;
/** O máximo que uma encomenda por acabar, ou uma conversa que não pára, segura o pedido: o cliente leu trinta dias. ***Proposta***. */
export const ESPERA_MAXIMA_MS = 25 * DIA_MS;
/** O `ALERTA_AOS_DIAS` do `direitos/contrato.py`; o `db/tests_lote/test_apagamentos.py` confronta-os. */
export const VALIDADE_DA_CONTA_MS = 15 * 60_000;
export const DIAS_DO_ALERTA = 20;

/** Os do `direitos/contrato.py`, na mesma ordem. */
export const ESCOPOS = ["cofre", "agr", "sto", "dat", "idx", "chatwoot"] as const;
export type Escopo = (typeof ESCOPOS)[number];

export const MOTIVOS = ["retencao_legal", "pessoa_da_loja", "em_conversa", "encomenda_por_acabar", "falha"] as const;
type Motivo = (typeof MOTIVOS)[number];

const JOB = "apagar_a_pedido";

/** Uma loja encerrada fica de fora: sai inteira pela purga do encerramento (KAM-098). */
export const SQL_POR_FECHAR = `
  SELECT d.dsar_id::text, d.tenant_id::text, d.contact_id::text, d.recebido_at, d.prazo_dias, d.prazo_interno_at,
         d.papel_kamba, d.espera_motivo,
         (SELECT c.aplicado_at FROM platform.erasure_ledger c WHERE c.dsar_id = d.dsar_id AND c.escopo = 'cofre') AS cofre_at,
         ARRAY(SELECT e.escopo FROM platform.erasure_ledger e WHERE e.dsar_id = d.dsar_id) AS aplicados
    FROM platform.dsar_requests d
    JOIN platform.tenants t ON t.id = d.tenant_id
   WHERE d.tipo = 'eliminacao' AND d.estado <> 'concluido' AND t.estado <> 'encerrado'
   ORDER BY d.recebido_at, d.dsar_id
`;

export const SQL_FICHAS = "SELECT platform.fichas_do_mesmo_cliente($1::uuid, ARRAY[$2::uuid])::text[] AS fichas";

/** O *hold* da loja ou de uma das fichas (a pergunta do `retencao/hold.py`). `$1` tenant, `$2` fichas. */
const SQL_RETIDO = `
  EXISTS (SELECT 1 FROM (SELECT DISTINCT ON (entity, entity_id) entity, entity_id, action
                           FROM platform.audit_log
                          WHERE tenant_id = $1::uuid
                            AND action IN ('retention.hold_aplicado', 'retention.hold_levantado')
                          ORDER BY entity, entity_id, id DESC) h
           WHERE h.action = 'retention.hold_aplicado'
             AND (h.entity = 'retention_hold_tenant' OR h.entity_id = ANY($2::text[])))`;

export const SQL_SITUACAO = `
  SELECT ${SQL_RETIDO} AS retido,
         EXISTS (SELECT 1 FROM platform.tenants t WHERE t.id = $1::uuid AND t.owner_contact_id = ANY($2::text[]::uuid[]))
           OR EXISTS (SELECT 1 FROM platform.payment_confirmers p
                       WHERE p.tenant_id = $1::uuid AND p.contact_id = ANY($2::text[]::uuid[]) AND p.ativo) AS da_loja,
         EXISTS (SELECT 1 FROM platform.conversations c
                  WHERE c.tenant_id = $1::uuid AND c.contact_id = ANY($2::text[]::uuid[])
                    AND greatest(c.last_inbound_at, c.last_human_activity_at)
                        > CASE WHEN c.mode = 'bot' THEN $3::timestamptz ELSE $4::timestamptz END)
           OR EXISTS (SELECT 1 FROM platform.agent_replies r
                       WHERE r.tenant_id = $1::uuid AND r.contact_id = ANY($2::text[]::uuid[]) AND r.criado_at > $3::timestamptz) AS em_conversa,
         EXISTS (SELECT 1 FROM platform.conversations c
                  WHERE c.tenant_id = $1::uuid AND c.contact_id = ANY($2::text[]::uuid[]) AND c.mode <> 'bot') AS com_pessoa,
         EXISTS (SELECT 1 FROM platform.orders_mirror o
                  WHERE o.tenant_id = $1::uuid AND o.contact_id = ANY($2::text[]::uuid[]) AND o.deleted_at IS NULL
                    AND (o.estado NOT IN ('entregue', 'cancelada', 'expirada', 'reembolsada')
                      -- Acabou agora mesmo: o aviso ao cliente ainda vai a caminho.
                      OR EXISTS (SELECT 1 FROM platform.order_state_log l
                                  WHERE l.tenant_id = o.tenant_id AND l.order_id = o.id AND l.em > $3::timestamptz)))
           OR EXISTS (SELECT 1 FROM platform.refund_cases r
                        JOIN platform.orders_mirror o ON o.tenant_id = r.tenant_id AND o.id = r.order_id
                       WHERE r.tenant_id = $1::uuid AND o.contact_id = ANY($2::text[]::uuid[]) AND r.fechado_at IS NULL)
           OR EXISTS (SELECT 1 FROM servicos.bookings b
                       WHERE b.tenant_id = $1::uuid AND b.contact_id = ANY($2::text[]::uuid[])
                         AND b.estado IN ('hold', 'confirmada') AND b.fim_at > $5::timestamptz) AS encomenda
`;

const SQL_TRANCAR = `
  SELECT bool_and(pg_try_advisory_lock(hashtextextended(t, 0))) AS minha
    FROM unnest($1::text[]) AS t
`;

/** Um comprovativo é prova de um pagamento, e fica (o ticket; a confirmar por parecer). */
const NAO_E_COMPROVATIVO = `
  NOT EXISTS (SELECT 1 FROM platform.manual_confirmations m
               WHERE m.tenant_id = a.tenant_id AND m.fase = 'comprovativo_cliente'
                 AND m.canal_msg_id = 'comprovativo:' || a.asset_id::text)`;

/** Sem prazo é uma foto do catálogo, e é da loja; uma nota de voz ou um ficheiro que não entrou também não têm. */
export const SQL_FICHEIROS = `
  SELECT a.asset_id::text, a.storage_ref
    FROM platform.media_assets a
   WHERE a.tenant_id = $1::uuid AND a.contact_id = ANY($2::text[]::uuid[])
     AND (a.retain_until IS NOT NULL OR a.classe = 'media_audio' OR a.estado IN ('rejeitado', 'falhou'))
     AND ${NAO_E_COMPROVATIVO}
   ORDER BY a.asset_id
`;
export const SQL_APAGAR_FICHEIRO = "DELETE FROM platform.media_assets WHERE tenant_id = $1::uuid AND asset_id = $2::uuid";

const DO_CLIENTE = "tenant_id = $1::uuid AND contact_id = ANY($2::text[]::uuid[])";
const DAS_CONVERSAS =
  "tenant_id = $1::uuid AND conversation_id IN (SELECT id FROM platform.conversations WHERE " + DO_CLIENTE + ")";

/** Com a encomenda por acabar: as marcações e os orçamentos ficam para o fim. */
const DAT_JA = [`DELETE FROM platform.saved_carts WHERE ${DO_CLIENTE}`, `DELETE FROM platform.reminders WHERE ${DO_CLIENTE} AND tipo = 'carrinho'`];
const DAT_TUDO = [
  `DELETE FROM platform.saved_carts WHERE ${DO_CLIENTE}`,
  `DELETE FROM platform.reminders WHERE ${DO_CLIENTE}`,
  `DELETE FROM platform.quote_requests WHERE ${DO_CLIENTE}`,
  // Uma marcação confirmada que ainda não passou fica na agenda, sem contacto nenhum por trás.
  `DELETE FROM servicos.bookings WHERE ${DO_CLIENTE} AND (estado IN ('cancelada', 'expirada') OR fim_at < now())`,
];

const DAS_THREADS = "thread_id IN (SELECT $1::text || ':' || f FROM unnest($2::text[]) f)";
const AGR_JA = [
  `DELETE FROM platform.agent_messages WHERE ${DO_CLIENTE}`,
  `DELETE FROM platform.agent_replies WHERE ${DO_CLIENTE}`,
  `DELETE FROM platform.draft_decisions WHERE tenant_id = $1::uuid AND ${DAS_THREADS}`,
  `DELETE FROM lg.checkpoint_writes WHERE ${DAS_THREADS}`,
  `DELETE FROM lg.checkpoints WHERE ${DAS_THREADS}`,
];
const AGR_TUDO = [
  ...AGR_JA,
  `DELETE FROM platform.held_notices WHERE ${DO_CLIENTE}`,
  `DELETE FROM platform.handoffs WHERE ${DAS_CONVERSAS}`,
  `DELETE FROM platform.outbound_messages WHERE ${DO_CLIENTE}`,
  // Um comprovativo que fica aponta para a conversa: ela fica também, só com os identificadores.
  `DELETE FROM platform.conversations c WHERE c.tenant_id = $1::uuid AND c.contact_id = ANY($2::text[]::uuid[])
      AND NOT EXISTS (SELECT 1 FROM platform.media_assets a WHERE a.tenant_id = c.tenant_id AND a.conversation_id = c.id)
      AND NOT EXISTS (SELECT 1 FROM platform.quote_requests q WHERE q.tenant_id = c.tenant_id AND q.conversation_id = c.id)`,
  `UPDATE platform.conversations SET mode = 'bot', last_inbound_at = NULL, window_expires_at = NULL,
          last_human_activity_at = NULL, estado_da_venda = NULL, venda_order_id = NULL, assistente_escolhido_at = NULL WHERE ${DO_CLIENTE}`,
];

export const SQL_REGISTAR = `
  INSERT INTO platform.erasure_ledger (tenant_id, dsar_id, contact_id, escopo, aplicado_at)
  VALUES ($1::uuid, $2::uuid, $3::uuid, $4, $5) ON CONFLICT (tenant_id, dsar_id, escopo) DO NOTHING RETURNING escopo
`;
export const SQL_EM_CURSO = `
  UPDATE platform.dsar_requests SET estado = 'em_curso' WHERE dsar_id = $1::uuid AND estado = 'recebido'
`;
export const SQL_ESPERA = `
  UPDATE platform.dsar_requests SET espera_motivo = $2
   WHERE dsar_id = $1::uuid AND estado <> 'concluido' AND espera_motivo IS DISTINCT FROM $2
`;
/** Os pedidos de cópia que ninguém respondeu e os de correcção que pararam a meio (KAM-576). `$1` o limite. */
const SQL_OUTROS_ATRASADOS = `
  SELECT count(*)::int AS n FROM platform.dsar_requests d JOIN platform.tenants t ON t.id = d.tenant_id
   WHERE d.tipo IN ('exportacao', 'rectificacao') AND d.estado <> 'concluido' AND t.estado <> 'encerrado' AND d.recebido_at <= $1::timestamptz
`;

/** O anúncio, com o envelope do `eliminacao.py`. Só o `kamba_app` o pode pôr no *outbox*. */
export const SQL_ANUNCIAR = `
  SELECT platform.evt_emitir('privacy.erasure_applied', 2::smallint, $1::uuid, 'contact', $2::text,
           jsonb_build_object('contact_id', $2::text), 'P0', ARRAY['transacao'], $3::uuid)
`;
/** Quantos anúncios já saíram: um processo que morra entre a linha e o anúncio deixa-o por dar. */
export const SQL_ANUNCIADOS = `
  SELECT count(*)::int AS anunciados FROM (
    SELECT event_id FROM platform.events_outbox
     WHERE tenant_id = $1::uuid AND tipo = 'privacy.erasure_applied' AND envelope->>'correlacao_id' = $2::text
    UNION
    SELECT event_id FROM platform.events_log
     WHERE tenant_id = $1::uuid AND tipo = 'privacy.erasure_applied' AND envelope->>'correlacao_id' = $2::text
       AND ocorrido_em >= $3) e
`;
/** O fecho **exige os seis na própria escrita** (KAM-070, critério 3), e que não haja um *hold* entretanto. */
export const SQL_FECHAR = `
  UPDATE platform.dsar_requests SET estado = 'concluido', concluido_at = greatest($3::timestamptz, recebido_at), espera_motivo = NULL
   WHERE dsar_id = $4::uuid AND tenant_id = $1::uuid AND estado <> 'concluido' AND NOT ${SQL_RETIDO}
     AND (SELECT count(DISTINCT escopo) FROM platform.erasure_ledger WHERE dsar_id = $4::uuid) = ${ESCOPOS.length}
  RETURNING dsar_id
`;

type Registo = Pick<Logger, "info" | "warn" | "error">;
type Linha = Readonly<Record<string, unknown>>;
type Ligacao = Awaited<ReturnType<ConjuntoDoLote["connect"]>>;
interface Conjunto {
  connect(): Promise<ClienteDeIdentidade & { release(erro?: Error | boolean): void }>;
}

export interface PortasDosApagamentos {
  readonly lote: ConjuntoDoLote;
  readonly app: ConjuntoDoLote;
  readonly identidades: Conjunto;
  readonly identidade: Pick<Identidade, "eraseContact">;
  readonly armazenamento: Pick<StorageProvider, "delete">;
  readonly cofre: Pick<SecretProvider, "get">;
  readonly chatwoot: Pick<PurgaDoChatwoot, "apagarContacto">;
  /** O registo guardado fora do servidor. `null` enquanto não houver onde (KAM-575). */
  readonly fora: RegistoFora | null;
  readonly agora?: () => Date;
  /** Só para repetir depois de um restauro, com os serviços parados. */
  readonly semEsperar?: boolean;
}

/** As portas da volta, ou `null` com o interruptor desligado ou com alguma coisa em falta. */
export async function portasDosApagamentos(o: {
  readonly lote: ConjuntoDoLote;
  readonly app: ConjuntoDoLote;
  readonly identidades: Conjunto | null;
  readonly base: SecretProvider;
  readonly armazenamento: () => StorageProvider;
  readonly ambiente: "dev" | "staging" | "prod";
  readonly env: Readonly<Record<string, string | undefined>>;
  readonly log: Registo;
}): Promise<PortasDosApagamentos | null> {
  if (o.env[VARIAVEL_DO_APAGAMENTO]?.trim() !== "ligada") {
    o.log.info({ outcome: "apagamento_desligado" });
    return null;
  }
  const endereco = o.env["KAMBA_CHATWOOT_URL"]?.trim();
  if (!endereco || o.identidades === null) {
    o.log.error({ outcome: "apagamento_por_configurar", error_code: endereco ? "sem_identidade" : "sem_chatwoot" });
    return null;
  }
  const env = o.env as NodeJS.ProcessEnv;
  const identidade = await Identidade.arrancar({ chaves: new EnvKeyProvider({ ambiente: o.ambiente, env }), env, soLeEndpoints: true });
  const { cofre } = await cofreDoAtendimento({ base: o.base, env: o.env });
  const fora = registoForaDoServidor({ ambiente: o.ambiente, env: o.env, secrets: o.base });
  // Sem ele, repor uma cópia trazia de volta quem se apagou, e ninguém sabia quem era.
  if (o.ambiente === "prod" && fora === null) {
    o.log.error({ outcome: "apagamento_por_configurar", error_code: "sem_registo_fora" });
    return null;
  }
  return {
    lote: o.lote,
    app: o.app,
    identidades: o.identidades,
    identidade,
    armazenamento: o.armazenamento(),
    cofre,
    chatwoot: new PurgaDoChatwoot({ base: endereco }),
    fora,
  };
}

interface Pedido {
  readonly dsarId: string;
  readonly tenantId: string;
  readonly contactId: string;
  readonly recebidoEm: Date;
  readonly aplicados: ReadonlySet<Escopo>;
  readonly cofreEm: Date | null;
  /** O que se guarda fora do servidor, menos a hora e as fichas. */
  readonly registo: Omit<ApagamentoRegistado, "comecouEm" | "fichas">;
}
interface Situacao {
  readonly motivo: Motivo | null;
  readonly encomenda: boolean;
  readonly comPessoa: boolean;
}

/** Um *hold* ou outra ficha apareceram a meio: pára ali, e o que falta é da volta seguinte. */
class ParouAMeio extends Error {
  override readonly name = "ParouAMeio";
  readonly motivo: "retencao_legal" | null;
  constructor(motivo: "retencao_legal" | null) {
    super("parou a meio");
    this.motivo = motivo;
  }
}

export class MetricaDosApagamentos {
  #ligada = false;
  #fora = false;
  #porFechar: ReadonlyMap<string, number> | null = null;
  #atrasados: number | null = null;
  #acabouEm = 0;
  #falhas: ReadonlyMap<Escopo, number> | null = null;
  /** Os pedidos já escritos fora por este processo: um arranque escreve-os outra vez, e fica o mesmo. */
  readonly #escritosFora = new Set<string>();

  /** Uma volta por todos os pedidos por fechar. Nunca levanta. `null` com o interruptor desligado: só conta. */
  async volta(p: PortasDosApagamentos | null, lote: ConjuntoDoLote, log: Registo): Promise<void> {
    this.#ligada = p !== null;
    this.#fora = p?.fora != null;
    const agora = p?.agora?.() ?? new Date();
    try {
      const falhas = new Map<Escopo, number>(ESCOPOS.map((e) => [e, 0]));
      if (p !== null) {
        for (const linha of await consultar(lote, SQL_POR_FECHAR, [])) {
          await this.#pedido(p, lerPedido(linha), agora, falhas, log);
        }
        this.#falhas = falhas;
      }
      const porFechar = new Map<string, number>([["por_aplicar", 0], ...MOTIVOS.map((m) => [m, 0] as const)]);
      let atrasados = 0;
      for (const linha of await consultar(lote, SQL_POR_FECHAR, [])) {
        const motivo = typeof linha["espera_motivo"] === "string" ? linha["espera_motivo"] : "por_aplicar";
        porFechar.set(motivo, (porFechar.get(motivo) ?? 0) + 1);
        if (agora.getTime() - data(linha, "recebido_at").getTime() >= DIAS_DO_ALERTA * DIA_MS) atrasados += 1;
      }
      atrasados += Number((await consultar(lote, SQL_OUTROS_ATRASADOS, [new Date(agora.getTime() - DIAS_DO_ALERTA * DIA_MS)]))[0]?.["n"] ?? 0);
      this.#porFechar = porFechar;
      this.#atrasados = atrasados;
      this.#acabouEm = Date.now();
    } catch (erro) {
      log.error({ outcome: "apagamento_volta_falhou", error_code: nomeDo(erro) });
    }
  }

  /** Um pedido não pára os outros. */
  async #pedido(p: PortasDosApagamentos, d: Pedido, agora: Date, falhas: Map<Escopo, number>, log: Registo): Promise<void> {
    const falhou = (escopo: Escopo, erro: unknown): void => {
      falhas.set(escopo, (falhas.get(escopo) ?? 0) + 1);
      log.error({ outcome: `apagamento_${escopo}_falhou`, tenant_id: d.tenantId, error_code: nomeDo(erro) });
    };
    let motivo: Motivo | null;
    try {
      const desfecho = await this.#aplicar(p, d, agora, falhou);
      if (desfecho === "fechado") {
        log.info({ outcome: "apagamento_concluido", tenant_id: d.tenantId });
        return;
      }
      motivo = desfecho;
    } catch (erro) {
      motivo = erro instanceof ParouAMeio ? erro.motivo : "falha";
      if (motivo === "falha") log.error({ outcome: "apagamento_pedido_falhou", tenant_id: d.tenantId, error_code: nomeDo(erro) });
    }
    try {
      await consultar(p.lote, SQL_ESPERA, [d.dsarId, motivo]);
    } catch (erro) {
      log.error({ outcome: "apagamento_motivo_por_escrever", tenant_id: d.tenantId, error_code: nomeDo(erro) });
    }
  }

  async #aplicar(p: PortasDosApagamentos, d: Pedido, agora: Date, falhou: (e: Escopo, erro: unknown) => void): Promise<Motivo | null | "fechado"> {
    const lerFichas = async () => (await consultar(p.lote, SQL_FICHAS, [d.tenantId, d.contactId]))[0]?.["fichas"] as string[];
    const fichas = await lerFichas();
    // À chegada: com o pedido só na base, perder o servidor antes de se apagar perdia-o calado.
    if (p.fora !== null && d.aplicados.size === 0 && !this.#escritosFora.has(d.dsarId)) {
      await p.fora.guardar({ ...d.registo, fichas, comecouEm: agora });
      this.#escritosFora.add(d.dsarId);
    }
    const situacao = async (): Promise<Situacao> => await lerSituacao(p, d, fichas, agora);
    const antes = await situacao();
    if (antes.motivo !== null) return antes.motivo;

    const alvo = [d.tenantId, fichas] as const;
    let falhas = 0;
    let porAcabar = false;
    /** O *hold* e as fichas conferem-se antes de cada sítio. `false`: o sítio ainda não acabou, e a volta seguinte repete-o. */
    const escopo = async (nome: Escopo, apagar: () => Promise<boolean | void>, acaba = true): Promise<void> => {
      if ((await lerSituacao(p, d, fichas, agora)).motivo === "retencao_legal") throw new ParouAMeio("retencao_legal");
      // Uma ficha que se juntou entretanto pode estar retida, e não tem a tranca.
      if ((await lerFichas()).sort().join() !== [...fichas].sort().join()) throw new ParouAMeio(null);
      try {
        if ((await apagar()) === false) {
          porAcabar = true;
          return;
        }
        if (acaba) await this.#registar(p, d, nome, agora);
      } catch (erro) {
        if (erro instanceof FichaInesperadaError) throw new ParouAMeio(null);
        falhas += 1;
        falhou(nome, erro);
      }
    };

    let encomenda = false;
    const ligacao = await p.lote.connect();
    let estragada: Error | undefined;
    let tudo = false;
    let comPessoa = false;
    try {
      const threads = fichas.map((f) => `${d.tenantId}:${f}`);
      if ((await ligacao.query(SQL_TRANCAR, [threads])).rows[0]?.["minha"] !== true) return "em_conversa";
      // Outra vez, com a tranca: a mensagem que chegou entretanto já se vê.
      const agoraMesmo = await situacao();
      if (agoraMesmo.motivo !== null) return agoraMesmo.motivo;
      comPessoa = agoraMesmo.comPessoa;
      encomenda = agoraMesmo.encomenda && d.cofreEm === null && agora.getTime() - d.recebidoEm.getTime() < ESPERA_MAXIMA_MS;
      // O registo de fora escreve-se antes de apagar, com todas as fichas: uma cópia pode ainda tê-las separadas.
      if (d.aplicados.size === 0 || (!encomenda && d.cofreEm === null)) await p.fora?.guardar({ ...d.registo, fichas, comecouEm: agora });
      if (!encomenda) {
        await escopo("cofre", async () => {
          const cofre = await p.identidades.connect();
          try {
            await p.identidade.eraseContact(cofre, d.tenantId, d.contactId, fichas);
          } finally {
            cofre.release();
          }
        });
        // Com o contacto por apagar, a conversa dele não se deita fora: a pessoa ainda pode escrever nela.
        tudo = falhas === 0;
      }
      // Com a encomenda a andar cada sítio corre uma vez: a conversa sobre ela é para ficar até ao fim.
      // O `sto` escreve-se no fim e diz que essa vez já foi. O `dat` e o `agr` só se escrevem quando sair tudo o que é deles.
      // Com uma pessoa a tratar da conversa, a passagem é o que a traz de volta ao assistente.
      if (tudo || (!comPessoa && !d.aplicados.has("sto"))) {
        const dantes = falhas;
        await escopo("dat", () => apagarNaBase(p.lote, tudo ? DAT_TUDO : DAT_JA, alvo), tudo);
        if (tudo) await escopo("sto", () => apagarFicheiros(p, d.tenantId, fichas));
        await escopo("agr", () => apagarNaBase(p.lote, tudo ? AGR_TUDO : AGR_JA, alvo), tudo);
        if (!tudo && falhas === dantes) await escopo("sto", () => apagarFicheiros(p, d.tenantId, fichas));
      }
    } catch (erro) {
      if (!(erro instanceof ParouAMeio)) estragada = erro instanceof Error ? erro : new Error("apagamento");
      throw erro;
    } finally {
      await ligacao.query("SELECT pg_advisory_unlock_all()").catch((erro: unknown) => {
        estragada = erro instanceof Error ? erro : new Error("tranca");
      });
      ligacao.release(estragada);
    }
    if (tudo || !d.aplicados.has("idx")) await escopo("idx", async () => {});
    if (tudo || (!d.aplicados.has("chatwoot") && !comPessoa)) await escopo("chatwoot", () => apagarNoChatwoot(p, d.tenantId, fichas));

    if (falhas > 0) return "falha";
    if (!tudo) return "encomenda_por_acabar";
    // O fecho é de outra volta: a de agora pode ter-se cruzado com uma mensagem a caminho.
    const maduro = p.semEsperar === true || (d.cofreEm !== null && agora.getTime() - d.cofreEm.getTime() >= SOSSEGO_MS);
    if (!maduro || porAcabar) return null;
    await this.#anunciarOQueFalta(p, d);
    return (await consultar(p.lote, SQL_FECHAR, [d.tenantId, fichas, agora, d.dsarId])).length === 1 ? "fechado" : "falha";
  }

  /** A linha é o facto, e o anúncio a notícia: por esta ordem, e cada um no seu papel (KAM-070, achado 3). */
  async #registar(p: PortasDosApagamentos, d: Pedido, nome: Escopo, agora: Date): Promise<void> {
    const novas = await consultar(p.lote, SQL_REGISTAR, [d.tenantId, d.dsarId, d.contactId, nome, agora]);
    if (novas.length === 0) return;
    await consultar(p.lote, SQL_EM_CURSO, [d.dsarId]);
    await this.#anunciar(p, d);
  }

  async #anunciar(p: PortasDosApagamentos, d: Pedido): Promise<void> {
    const ligacao = await p.app.connect();
    try {
      await comTenant(ligacao, d.tenantId, () => ligacao.query(SQL_ANUNCIAR, [d.tenantId, d.contactId, d.dsarId]));
    } finally {
      ligacao.release();
    }
  }

  async #anunciarOQueFalta(p: PortasDosApagamentos, d: Pedido): Promise<void> {
    const lidos = await consultar(p.lote, SQL_ANUNCIADOS, [d.tenantId, d.dsarId, d.recebidoEm]);
    for (let n = Number(lidos[0]?.["anunciados"] ?? 0); n < ESCOPOS.length; n += 1) await this.#anunciar(p, d);
  }

  exposicao(): string {
    // Um número velho parecia bom: sem volta acabada há pouco não há conta, e o alerta de quem não mede é que fala.
    if (Date.now() - this.#acabouEm > VALIDADE_DA_CONTA_MS) this.#porFechar = this.#atrasados = null;
    const porFechar = [...(this.#porFechar ?? [])].map(([m, n]) => `apagamento_pedidos_por_fechar{motivo="${m}"} ${n}\n`).join("");
    const falhas = [...(this.#falhas ?? [])].map(([e, n]) => `apagamento_falhas{escopo="${e}"} ${n}\n`).join("");
    return (
      "# HELP apagamento_pedidos_por_fechar Pedidos de apagamento de clientes por fechar, pelo que os segura.\n# TYPE apagamento_pedidos_por_fechar gauge\n" +
      porFechar +
      "# HELP apagamento_pedidos_atrasados Pedidos de apagamento, ou de copia dos dados, por fechar ha 20 dias ou mais.\n# TYPE apagamento_pedidos_atrasados gauge\n" +
      (this.#atrasados === null ? "" : `apagamento_pedidos_atrasados ${this.#atrasados}\n`) +
      "# HELP apagamento_falhas Pedidos de apagamento em que um sitio falhou na ultima volta.\n# TYPE apagamento_falhas gauge\n" +
      falhas +
      "# HELP apagamento_ligado 1 se este ambiente aplica os pedidos de apagamento.\n# TYPE apagamento_ligado gauge\n" +
      `apagamento_ligado ${this.#ligada ? 1 : 0}\n` +
      "# HELP apagamento_registo_fora 1 se o registo do que se apagou se guarda tambem fora do servidor.\n# TYPE apagamento_registo_fora gauge\n" +
      `apagamento_registo_fora ${this.#fora ? 1 : 0}\n`
    );
  }
}

async function lerSituacao(p: PortasDosApagamentos, d: Pedido, fichas: readonly string[], agora: Date): Promise<Situacao> {
  const antes = (ms: number): Date => new Date(agora.getTime() - ms);
  const [l] = await consultar(p.lote, SQL_SITUACAO, [d.tenantId, fichas, antes(SOSSEGO_MS), antes(SOSSEGO_COM_PESSOA_MS), agora]);
  if (l === undefined) throw new TypeError("a situacao veio vazia");
  const idade = agora.getTime() - d.recebidoEm.getTime();
  const cedo = idade < SOSSEGO_MS || (l["em_conversa"] === true && idade < ESPERA_MAXIMA_MS);
  return {
    motivo: l["retido"] === true ? "retencao_legal" : l["da_loja"] === true ? "pessoa_da_loja" : cedo && p.semEsperar !== true ? "em_conversa" : null,
    encomenda: l["encomenda"] === true,
    comPessoa: l["com_pessoa"] === true,
  };
}

async function apagarFicheiros(p: PortasDosApagamentos, tenantId: string, fichas: readonly string[]): Promise<void> {
  for (const ficheiro of await consultar(p.lote, SQL_FICHEIROS, [tenantId, fichas])) {
    const chave = ficheiro["storage_ref"];
    // Primeiro o objecto: a linha é o que diz onde ele está.
    if (typeof chave === "string") await p.armazenamento.delete({ tenantId }, { key: chave } as never);
    await consultar(p.lote, SQL_APAGAR_FICHEIRO, [tenantId, ficheiro["asset_id"]]);
  }
}

async function apagarNoChatwoot(p: PortasDosApagamentos, tenantId: string, fichas: readonly string[]): Promise<boolean> {
  const [conta] = await consultar(p.lote, "SELECT account_id FROM platform.handoff_accounts WHERE tenant_id = $1::uuid AND provedor = 'chatwoot'", [tenantId]);
  if (conta === undefined) return true;
  const token = await p.cofre.get(`chatwoot_user_token/${tenantId}`); // kamba:secrets-inventory dinamico a familia e do atendimento.ts; alcanca chatwoot_user_token
  let acabou = true;
  for (const ficha of fichas) {
    if (!(await p.chatwoot.apagarContacto(Number(conta["account_id"]), token, chaveDoContactoNoProvedor(tenantId, ficha)))) acabou = false;
  }
  return acabou;
}

/** Tudo ou nada: metade de uma conversa apagada era um sítio por acabar com cara de feito. */
async function apagarNaBase(lote: ConjuntoDoLote, passos: readonly string[], alvo: readonly unknown[]): Promise<void> {
  await emLote(lote, async (bd) => {
    for (const sql of passos) await bd.query(sql, [...alvo]);
  });
}

async function emLote<T>(lote: ConjuntoDoLote, trabalho: (bd: Ligacao) => Promise<T>): Promise<T> {
  const bd = await lote.connect();
  try {
    return await comBatch(bd, JOB, () => trabalho(bd));
  } finally {
    bd.release();
  }
}

async function consultar(lote: ConjuntoDoLote, sql: string, valores: readonly unknown[]): Promise<readonly Linha[]> {
  return await emLote(lote, async (bd) => (await bd.query(sql, [...valores])).rows as Linha[]);
}

function data(linha: Linha, coluna: string): Date {
  const valor = linha[coluna];
  if (!(valor instanceof Date)) throw new TypeError(`${coluna} nao e um instante`);
  return valor;
}

function lerPedido(l: Linha): Pedido {
  const quem = {
    dsarId: String(l["dsar_id"]),
    tenantId: String(l["tenant_id"]),
    contactId: String(l["contact_id"]),
    recebidoEm: data(l, "recebido_at"),
  };
  return {
    ...quem,
    registo: { ...quem, prazoDias: Number(l["prazo_dias"]), prazoEm: data(l, "prazo_interno_at"), papel: String(l["papel_kamba"]) },
    aplicados: new Set(l["aplicados"] as Escopo[]),
    cofreEm: l["cofre_at"] === null ? null : data(l, "cofre_at"),
  };
}

/** O nome do erro e nunca a mensagem: a do Chatwoot leva a chave do contacto. */
const nomeDo = (erro: unknown): string =>
  erro instanceof SecretAusenteError ? "sem_token_do_atendimento" : erro instanceof Error ? erro.name : "desconhecido";

/** A do processo: a volta escreve-a e o `/metrics` serve-a. */
export const APAGAMENTOS = new MetricaDosApagamentos();
