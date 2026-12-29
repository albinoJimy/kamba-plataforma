/**
 * As conversas do Chatwoot sem actividade há mais de 90 dias, apagadas (KAM-564), no `onboarding-lote`.
 *
 * ```text
 * atendimento_purga_ligada           gauge   1 com a `KAMBA_PURGA_DO_CHATWOOT` em `ligada`
 * atendimento_purga_lojas_em_falta   gauge   lojas cuja última volta falhou, ou deixou conversas fora do prazo
 * ```
 *
 * O resto do conteúdo sai pelo `kamba_core.retencao.jobs`. Isto vive aqui porque é este processo que tem o papel do
 * lote, o endereço do Chatwoot e o cofre do atendimento.
 *
 * **Desligada por omissão**: apagar não se desfaz, e em produção liga-se por ordem do fundador.
 *
 * ```text
 * a hora          a da última mensagem, mais as 24 h da janela, como no Postgres: uma conversa parada há 91 dias
 * um *hold*       da loja ou de um cliente dela retém a loja inteira: a conversa do Chatwoot não diz de quem é
 * o `purge_log`   uma linha por loja com alguma coisa a apagar, na `chatwoot.conversas`
 * uma loja        que falha não pára as outras, e a volta seguinte repete-a
 * o Chatwoot      que não responde (numa instalação arranca depois deste processo) repete-se daí a minutos, com limite
 * ```
 *
 * shortcut: uma conversa que nunca pára 91 dias guarda no Chatwoot as mensagens antigas dela. Uma passagem nova abre
 * outra conversa, mas o concierge reutiliza a do cliente enquanto ninguém a resolver; revê-se antes de uma loja usar o
 * concierge em produção.
 */

import { randomUUID } from "node:crypto";
import { setTimeout as dormir } from "node:timers/promises";

import { ProvedorIndisponivelError, PurgaDoChatwoot } from "@kamba/core-ts/hnd";
import type { Logger } from "@kamba/core-ts/logger";
import { VERSAO_DA_POLITICA_DA_PURGA } from "@kamba/core-ts/offboarding";
import type { ConjuntoDoLote } from "@kamba/core-ts/qualidade";
import { cofreDoAtendimento, SecretAusenteError, type SecretProvider } from "@kamba/core-ts/secrets";
import { comBatch } from "@kamba/core-ts/tenant_guard";

export const VARIAVEL_DA_PURGA_DO_CHATWOOT = "KAMBA_PURGA_DO_CHATWOOT";

/** Quatro voltas por dia. ***Proposta***. */
export const INTERVALO_DA_PURGA_DO_CHATWOOT_MS = 6 * 3_600_000;

/**
 * Com o Chatwoot sem responder, a volta repete-se de 5 em 5 minutos, seis vezes no máximo; depois espera pelas 6 horas. A
 * 2026-12-29 ele ficou pronto em `staging` 110 s depois da primeira volta. ***Proposta***.
 */
export const ESPERA_PELO_CHATWOOT_MS = 5 * 60_000;
export const REPETICOES_SEM_CHATWOOT = 6;

const DIA_MS = 86_400_000;

/** O prazo da classe `chatwoot` do `politica.py`; o `db/tests_lote/test_conversas_do_chatwoot.py` confronta-os. */
export const DIAS_DAS_CONVERSAS = 90;
/** As 24 h da janela da última mensagem: o prazo conta do fecho dela, como no `jobs.py`. */
export const HORAS_DO_FECHO = 24;

/**
 * As contas de atendimento, com o *hold* activo de cada loja (a pergunta do `hold.py`). `$1`: uma só loja, ou `NULL`.
 *
 * Uma loja encerrada fica de fora: a conta dela está suspensa, recusa a API com 401, e sai inteira no D30 do
 * encerramento (`purga_externa.ts`).
 */
export const SQL_CONTAS_A_PURGAR = `
  WITH activos AS (
    SELECT tenant_id, entity
      FROM (SELECT DISTINCT ON (tenant_id, entity, entity_id) tenant_id, entity, action
              FROM platform.audit_log
             WHERE action IN ('retention.hold_aplicado', 'retention.hold_levantado')
             ORDER BY tenant_id, entity, entity_id, id DESC) u
     WHERE action = 'retention.hold_aplicado')
  SELECT a.tenant_id::text AS tenant_id, a.account_id,
         CASE WHEN EXISTS (SELECT 1 FROM activos h WHERE h.tenant_id = a.tenant_id AND h.entity = 'retention_hold_tenant') THEN 'hold_tenant'
              WHEN EXISTS (SELECT 1 FROM activos h WHERE h.tenant_id = a.tenant_id) THEN 'hold_contacto'
         END AS retida
    FROM platform.handoff_accounts a
    JOIN platform.tenants t ON t.id = a.tenant_id
   WHERE a.provedor = 'chatwoot' AND t.estado <> 'encerrado' AND ($1::uuid IS NULL OR a.tenant_id = $1::uuid)
   ORDER BY a.tenant_id
`;

export const SQL_REGISTAR_A_PURGA = `
  INSERT INTO platform.purge_log
         (execucao_id, classe, tabela, tenant_id, modo, resultado, motivo, linhas, janela_ate, politica_versao, iniciado_at)
  VALUES ($1::uuid, 'chatwoot', 'chatwoot.conversas', $2::uuid, 'efectiva', $3, $4, $5, $6, $7, $8)
`;

type Registo = Pick<Logger, "info" | "warn" | "error">;

export interface PortasDasConversas {
  readonly lote: ConjuntoDoLote;
  readonly cofre: Pick<SecretProvider, "get">;
  readonly chatwoot: Pick<PurgaDoChatwoot, "paradas" | "apagarConversa">;
  readonly agora?: () => Date;
}

/** As portas da volta, ou `null` com a purga desligada. */
export async function conversasDoAtendimento(o: {
  readonly lote: ConjuntoDoLote;
  readonly base: SecretProvider;
  readonly env: Readonly<Record<string, string | undefined>>;
  readonly log: Registo;
}): Promise<PortasDasConversas | null> {
  const endereco = o.env["KAMBA_CHATWOOT_URL"]?.trim();
  if (o.env[VARIAVEL_DA_PURGA_DO_CHATWOOT]?.trim() !== "ligada" || !endereco) {
    o.log.info({ outcome: "atendimento_purga_desligada" });
    return null;
  }
  const { cofre } = await cofreDoAtendimento({ base: o.base, env: o.env });
  return { lote: o.lote, cofre, chatwoot: new PurgaDoChatwoot({ base: endereco }) };
}

export class MetricaDasConversas {
  #ligada = false;
  #emFalta: number | null = null;

  /** Uma volta, repetida enquanto o Chatwoot não responder, até ao limite. As outras falhas não passam com minutos. */
  async voltaComEspera(p: PortasDasConversas, log: Registo, esperar: (ms: number) => Promise<unknown> = semPrender): Promise<void> {
    for (let repetidas = 0; !(await this.volta(p, log)) && repetidas < REPETICOES_SEM_CHATWOOT; repetidas += 1) {
      await esperar(ESPERA_PELO_CHATWOOT_MS);
    }
  }

  /** Uma volta por todas as lojas. Nunca levanta; os números estão na métrica e no `purge_log`. `false`: o Chatwoot não respondeu. */
  async volta(p: PortasDasConversas, log: Registo): Promise<boolean> {
    this.#ligada = true;
    const agora = p.agora?.() ?? new Date();
    const limite = new Date(agora.getTime() - DIAS_DAS_CONVERSAS * DIA_MS - HORAS_DO_FECHO * 3_600_000);
    const execucao = randomUUID();
    let emFalta = 0;
    let respondeu = true;
    try {
      const contas = await this.#consultar(p, SQL_CONTAS_A_PURGAR, [null]);
      for (const conta of contas) {
        try {
          if (!(await this.#loja(p, conta, { agora, limite, execucao }))) emFalta += 1;
        } catch (erro) {
          emFalta += 1;
          if (erro instanceof ProvedorIndisponivelError) respondeu = false;
          const codigo = erro instanceof SecretAusenteError ? "sem_token_do_atendimento" : erro instanceof Error ? erro.name : "desconhecido";
          log.error({ outcome: "atendimento_purga_loja_falhou", tenant_id: String(conta["tenant_id"]), error_code: codigo });
          await this.#escrever(p, conta, { agora, limite, execucao }, "falhou", "erro", 0);
        }
      }
      this.#emFalta = emFalta;
      log.info({ outcome: emFalta === 0 ? "atendimento_purga_em_dia" : "atendimento_purga_em_falta" });
    } catch (erro) {
      this.#emFalta = null;
      log.error({ outcome: "atendimento_purga_falhou", error_code: erro instanceof Error ? erro.name : "desconhecido" });
    }
    return respondeu;
  }

  /** `false` se a loja ainda tinha conversas que a volta de ontem já devia ter levado. */
  async #loja(p: PortasDasConversas, conta: Linha, v: Volta): Promise<boolean> {
    const accountId = Number(conta["account_id"]);
    const token = await p.cofre.get(`chatwoot_user_token/${String(conta["tenant_id"])}`); // kamba:secrets-inventory dinamico a familia e do atendimento.ts; alcanca chatwoot_user_token
    const paradas = await p.chatwoot.paradas(accountId, token, v.limite);
    if (paradas.length === 0) return true;
    // A pergunta repete-se aqui: um *hold* posto depois de a volta começar também conta, e uma loja que se
    // encerrou entretanto já não vem.
    const agora = (await this.#consultar(p, SQL_CONTAS_A_PURGAR, [conta["tenant_id"]]))[0];
    if (agora === undefined) return true;
    const retida = agora["retida"];
    if (typeof retida === "string") {
      await this.#escrever(p, conta, v, "retida", retida, 0);
      return true;
    }
    // O registo escreve-se também quando uma falha a meio deixa as outras por apagar: as que saíram, saíram.
    let apagadas = 0;
    try {
      for (const { id } of paradas) {
        if (await p.chatwoot.apagarConversa(accountId, token, id, v.limite)) apagadas += 1;
      }
    } finally {
      if (apagadas > 0) await this.#escrever(p, conta, v, "ok", null, apagadas);
    }
    return paradas.every(({ parada }) => parada.getTime() >= v.limite.getTime() - DIA_MS);
  }

  #escrever(p: PortasDasConversas, conta: Linha, v: Volta, resultado: string, motivo: string | null, linhas: number): Promise<unknown> {
    const valores = [v.execucao, conta["tenant_id"], resultado, motivo, linhas, v.limite, VERSAO_DA_POLITICA_DA_PURGA, v.agora];
    return this.#consultar(p, SQL_REGISTAR_A_PURGA, valores);
  }

  async #consultar(p: PortasDasConversas, sql: string, valores: unknown[]): Promise<readonly Linha[]> {
    const bd = await p.lote.connect();
    try {
      return await comBatch(bd, "atendimento_purga", async () => (await bd.query(sql, valores)).rows as Linha[]);
    } finally {
      bd.release();
    }
  }

  exposicao(): string {
    const contagem = this.#emFalta === null ? "" : `atendimento_purga_lojas_em_falta ${this.#emFalta}\n`;
    return (
      "# HELP atendimento_purga_lojas_em_falta Lojas com conversas do Chatwoot fora do prazo de retencao.\n# TYPE atendimento_purga_lojas_em_falta gauge\n" +
      contagem +
      "# HELP atendimento_purga_ligada 1 se este ambiente apaga as conversas paradas do Chatwoot.\n# TYPE atendimento_purga_ligada gauge\n" +
      `atendimento_purga_ligada ${this.#ligada ? 1 : 0}\n`
    );
  }
}

/** O relógio não segura o processo: um `SIGTERM` a meio da espera sai logo. */
const semPrender = (ms: number): Promise<unknown> => dormir(ms, undefined, { ref: false });

type Linha = Readonly<Record<string, unknown>>;
interface Volta {
  readonly agora: Date;
  readonly limite: Date;
  readonly execucao: string;
}

/** A do processo: a volta escreve-a e o `/metrics` serve-a. */
export const CONVERSAS_DO_ATENDIMENTO = new MetricaDasConversas();
