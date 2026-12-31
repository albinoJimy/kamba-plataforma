/**
 * O ciclo que faz de um caso aprovado uma loja (KAM-530), no processo de lote.
 *
 * ```text
 * uma volta   1. cada caso aprovado por acabar: a loja, a chave de LLM, o atendimento e os direitos do plano
 *             2. cada passo que falhou três vezes: um caso `saga` na fila de revisão
 *             3. cada caso fechado sem loja (cancelado, abandonado ou rejeitado) que deixou recursos: apaga-os
 *             4. cada loja por abrir sem conta para receber: ganha-a (KAM-595)
 * ```
 *
 * ## Lê a base, e não espera pelo evento
 *
 * O `tenant.approved` sai na transacção que escreve a fase `aprovado`: a fase é o mesmo facto, e está lá
 * para os casos aprovados antes de isto existir. Um evento repetido ou perdido não muda nada.
 *
 * ## Uma loja de cada vez, e só um processo
 *
 * Cada caso corre com uma tranca de sessão da base, na ligação que escreve os passos, e relê-se depois de
 * a ter: um segundo processo salta o caso. Um processo morto larga a tranca, e o passo que ficou a meio
 * acha o que já existe pelo nome da loja (`passos.ts`).
 *
 * ## Onde pára
 *
 * Nos quatro passos de antes do Embedded Signup. Com eles feitos o `varrerProvisionamentos` leva o caso a
 * `aguarda_es`. Dali em diante o canal e a rota são do KAM-443, que emite o `tenant.provisioned`, e o teste
 * e a activação do KAM-442. Os três passos seguintes da saga não se escrevem: a linha seria uma segunda
 * verdade sobre o canal.
 *
 * ## O que nunca toca
 *
 * Uma loja que já saiu de `onboarding`, e uma com canal ligado: dessas trata o encerramento.
 */

import { abrirEncadeado } from "../activacao/fila.ts";
import {
  LigacaoRecusadaError,
  desfazerAtendimento,
  ligarAtendimento,
} from "../hnd/ligacao.ts";
import { PRIORIDADES } from "../revisao/contrato.ts";
import type { ServicoDeRevisao } from "../revisao/servico.ts";
import type { ConjuntoSql } from "../revisao/sql.ts";
import type { CofreDaLigacao } from "../secrets/atendimento.ts";
import { comTenant } from "../tenant_guard/index.ts";
import { PASSOS_ANTES_DO_ES } from "./avanco.ts";
import type { Caso, ChaveDeLlm, ClienteSql, Passo } from "./contrato.ts";
import type { Metricas } from "./metricas.ts";
import { montarPassos, refDaChaveDoTenant } from "./passos.ts";
import { PLANO_INICIAL } from "./planos.ts";
import { Saga, TENTATIVAS, codigoDoErro, ordemInversa } from "./saga.ts";
import { ArmazemSql, EntitlementsSql } from "./sql.ts";

const PASSOS = PASSOS_ANTES_DO_ES as readonly Passo[];

/** Quanto se espera depois da primeira e da segunda falha. *Proposta*: cabe nela um serviço a reiniciar. */
export const ESPERA_DEPOIS_DA_FALHA_S = [120, 900] as const;

/** Quantos casos por volta. *Proposta*: um caso são dezenas de pedidos, e a volta é de um minuto. */
export const CASOS_POR_VOLTA = 10;

/** Há quanto tempo um caso está parado para se dizer atrasado. *Proposta*: as três tentativas cabem em 20 min. */
export const ATRASO_S = 1800;

/** A loja ainda não existe, ou existe e não abriu. */
const POR_ABRIR = "(t.id IS NULL OR (t.estado = 'onboarding' AND t.deleted_at IS NULL))";
const PASSO_DELE = "p.onboarding_id = c.id AND p.tenant_id = c.tenant_id AND p.step = ANY ($1::text[])";
const CASO = "c.id::text AS onboarding_id, c.tenant_id::text AS tenant_id, c.nome_negocio";
const DE = "FROM platform.onboarding_case c LEFT JOIN platform.tenants t ON t.id = c.tenant_id";

/** `$1` os passos, `$2` o limite, `$3` um caso só (ou nulo), `$4` e `$5` as duas esperas, em segundos. */
export const SQL_CASOS_POR_CRIAR = `
  SELECT ${CASO} ${DE}
   WHERE c.fase IN ('aprovado', 'provisionando') AND ${POR_ABRIR} AND ($3::uuid IS NULL OR c.id = $3::uuid)
     AND (SELECT count(*) FROM platform.provisioning_step p
           WHERE ${PASSO_DELE} AND p.status = 'concluido') < cardinality($1::text[])
     AND NOT EXISTS (SELECT 1 FROM platform.provisioning_step p
           WHERE ${PASSO_DELE} AND (p.status = 'escalado'
                 OR (p.status = 'falhado' AND p.attempt % ${TENTATIVAS} > 0
                     AND p.atualizado_at > now() - make_interval(secs => CASE p.attempt % ${TENTATIVAS} WHEN 1 THEN $4::int ELSE $5::int END))))
   ORDER BY c.fase_at, c.id LIMIT $2`;

/** Os passos escalados sem um caso de revisão por decidir. Relê-se em cada volta: abrir pode falhar. */
export const SQL_ESCALADOS_SEM_CASO = `
  SELECT ${CASO}, p.step, p.error_code
    FROM platform.onboarding_case c
    JOIN platform.provisioning_step p ON ${PASSO_DELE} AND p.status = 'escalado'
   WHERE c.fase IN ('aprovado', 'provisionando')
     AND NOT EXISTS (SELECT 1 FROM platform.review_case r
           WHERE r.onboarding_id = c.id AND r.tenant_id = c.tenant_id AND r.tipo = 'saga'
             AND starts_with(r.motivo_codigo, 'saga:') AND r.estado NOT IN ('decidido', 'decidido_final'))
   ORDER BY p.atualizado_at LIMIT $2`;

/** Um rejeitado pode ganhar o recurso e voltar a `aprovado`: os passos compensados correm outra vez. */
const FECHADOS = "('cancelado', 'abandonado', 'rejeitado')";
const SEM_CANAL = `NOT EXISTS (SELECT 1 FROM platform.tenant_channels ch
           WHERE ch.tenant_id = c.tenant_id AND ch.estado NOT IN ('desligado', 'encerrado'))`;

/** Os casos fechados sem loja que ainda têm passos por desfazer. Com um canal ligado, não. */
export const SQL_CASOS_POR_DESFAZER = `
  SELECT ${CASO} ${DE}
   WHERE c.fase IN ${FECHADOS} AND ${POR_ABRIR} AND ($3::uuid IS NULL OR c.id = $3::uuid)
     AND EXISTS (SELECT 1 FROM platform.provisioning_step p WHERE ${PASSO_DELE} AND p.status <> 'compensado')
     AND ${SEM_CANAL}
   ORDER BY c.fase_at, c.id LIMIT $2`;

export const SQL_TRANCAR_PROVISIONAMENTO = "SELECT pg_try_advisory_lock(hashtextextended('provisionamento:' || $1, 0)) AS tomado";
export const SQL_DESTRANCAR_PROVISIONAMENTO = "SELECT pg_advisory_unlock(hashtextextended('provisionamento:' || $1, 0))";

/** A loja desfeita deixa de apontar para a chave e para a conta que já não existem. */
export const SQL_LIMPAR_REFERENCIAS = "UPDATE platform.tenants SET litellm_key_id = NULL, chatwoot_account_id = NULL WHERE id = $1";

/**
 * A conta `manual` de cada loja que a saga criou e que ainda não abriu (KAM-595). É por ela que passam a
 * transferência e o dinheiro, e sem ela a loja não recebe. Nasce **vazia**: o IBAN só o escreve o dono (KAM-402).
 *
 * Não é um passo da saga, para que a ganhem também as lojas criadas antes disto. Só antes da primeira activação:
 * depois, a base conta uma conta nova como mudança de conta (`ts_mudanca_de_conta`). Duas voltas ao mesmo tempo
 * dão uma só, pelo `payment_accounts_um_ativo`. Uma loja que outro processo está a activar salta-se: a volta
 * seguinte vê como ela ficou, e a conta não nasce a meio da activação. A manual não tem webhook: o `webhook_token` ninguém o conhece.
 */
export const SQL_CRIAR_CONTAS_PARA_RECEBER = `
  INSERT INTO platform.payment_accounts (beneficiary_kind, tenant_id, provider, webhook_token, liquidacao_destino, estado)
  SELECT 'pme', t.id, 'manual', gen_random_uuid()::text, 'conta_pme_fora_plataforma', 'ativo'
    FROM platform.tenants t
    JOIN platform.onboarding_case c ON c.tenant_id = t.id AND c.fase NOT IN ${FECHADOS}
    JOIN platform.provisioning_step p
      ON p.onboarding_id = c.id AND p.tenant_id = t.id AND p.step = 'tenant_e_caso' AND p.status = 'concluido'
   WHERE t.estado = 'onboarding' AND t.deleted_at IS NULL AND t.primeira_activacao_at IS NULL
     AND NOT EXISTS (SELECT 1 FROM platform.payment_accounts a
           WHERE a.tenant_id = t.id AND a.provider = 'manual' AND a.estado <> 'revogado')
     FOR NO KEY UPDATE OF t SKIP LOCKED
  ON CONFLICT DO NOTHING`;

/** A loja desfeita deixa de ter por onde receber. A linha fica, como a da loja. */
export const SQL_REVOGAR_CONTA_PARA_RECEBER =
  "UPDATE platform.payment_accounts SET estado = 'revogado' WHERE tenant_id = $1 AND provider = 'manual' AND estado <> 'revogado'";

/**
 * As lojas que não nasceram, por motivo. `$2` o atraso em segundos. Serve o alerta com a *flag* desligada e
 * sem configuração: um caso aprovado à espera de um processo que não corre era o defeito deste ticket.
 */
export const SQL_LOJAS_PARADAS = `
  SELECT count(*) FILTER (WHERE x.escalada)::int AS escalada,
         count(*) FILTER (WHERE x.viva AND NOT x.escalada)::int AS por_criar,
         count(*) FILTER (WHERE x.viva AND NOT x.escalada AND x.fase_at < now() - make_interval(secs => $2))::int AS atrasada,
         count(*) FILTER (WHERE NOT x.viva AND x.fase_at < now() - make_interval(secs => $2))::int AS por_desfazer
    FROM (SELECT c.fase_at, c.fase IN ('aprovado', 'provisionando') AS viva,
                 c.fase IN ('aprovado', 'provisionando') AND EXISTS (
                   SELECT 1 FROM platform.provisioning_step p WHERE ${PASSO_DELE} AND p.status = 'escalado') AS escalada
            ${DE}
           WHERE ${POR_ABRIR}
             AND (c.fase IN ('aprovado', 'provisionando')
                  OR (c.fase IN ${FECHADOS} AND ${SEM_CANAL} AND EXISTS (
                        SELECT 1 FROM platform.provisioning_step p WHERE ${PASSO_DELE} AND p.status <> 'compensado')))) x`;

/** O mundo de fora, já configurado. Sem uma destas não se começa caso nenhum. */
export interface PortasDoProvisionamento {
  readonly chaveDeLlm: ChaveDeLlm & { revogarDoTenant(tenantId: string): Promise<unknown> };
  readonly cofreDeChaves: CofreDaLigacao;
  readonly cofreDoAtendimento: CofreDaLigacao;
  readonly provisionador: (tenantId: string) => Parameters<typeof ligarAtendimento>[0]["provisionador"];
  readonly arquivo: Parameters<typeof desfazerAtendimento>[0]["arquivo"];
  /** O tecto mensal de IA do plano, em USD. */
  readonly orcamento: number;
}

/** Porque é que uma loja aprovada não está a nascer, ou uma desfeita ainda tem recursos. */
export const MOTIVOS_DE_PARAGEM = ["escalada", "atrasada", "por_desfazer", "sem_configuracao", "desligado"] as const;
export type MotivoDeParagem = (typeof MOTIVOS_DE_PARAGEM)[number];

export interface OpcoesDoCicloDoProvisionamento {
  /** O conjunto de ligações do `kamba_batch`. */
  readonly lote: ConjuntoSql;
  /** O do `kamba_app`: é como ele que o atendimento se liga (KAM-448). */
  readonly app: ConjuntoSql;
  /** Sem elas o ciclo só conta quem espera, com o motivo. */
  readonly portas: PortasDoProvisionamento | "sem_configuracao" | "desligado";
  readonly servico: Pick<ServicoDeRevisao, "abrir">;
  /** Dá à loja o nível de confiança com que nasce. Sem ele, só o ganhava na volta diária. */
  readonly aoNascer: (tenantId: string) => Promise<void>;
  readonly metricas?: Metricas;
  readonly esperas?: readonly [number, number];
}

/** O que falhou, por loja: o registo aceita o `tenant_id`, e a operação tem de saber qual. */
export interface FalhaDoProvisionamento {
  readonly tenantId: string | null;
  readonly codigo: string;
}

export interface ResultadoDoProvisionamento {
  readonly criadas: number;
  readonly desfeitas: number;
  /** Os casos que ganharam um caso de revisão nesta volta. */
  readonly escaladas: readonly { readonly tenantId: string; readonly passo: string }[];
  readonly falhas: readonly FalhaDoProvisionamento[];
  /** `null` se a contagem falhou: um zero velho dizia que não há loja nenhuma parada. */
  readonly paradas: Readonly<Record<MotivoDeParagem, number>> | null;
}

interface LinhaDoCaso {
  readonly onboarding_id: string;
  readonly tenant_id: string;
  readonly nome_negocio: string;
}

const casoDa = (l: LinhaDoCaso): Caso => ({
  onboardingId: l.onboarding_id,
  tenantId: l.tenant_id,
  plano: PLANO_INICIAL,
  vertical: "vendedor",
  nomeDoNegocio: l.nome_negocio,
});

/** O código diz a causa a quem lê o registo ou o caso de revisão: a classe só dizia «recusada». */
const comMotivo = (erro: unknown): unknown => (erro instanceof LigacaoRecusadaError ? new Error(erro.motivo) : erro);

const depoisDoEs = async (): Promise<never> => {
  throw new Error("passo_de_depois_do_es");
};

export class CicloDoProvisionamento {
  readonly #o: OpcoesDoCicloDoProvisionamento;
  #aCorrer: Promise<ResultadoDoProvisionamento> | null = null;
  #parado = false;

  constructor(o: OpcoesDoCicloDoProvisionamento) {
    this.#o = o;
  }

  /** Uma volta. Duas pedidas ao mesmo tempo são uma. */
  correr(): Promise<ResultadoDoProvisionamento> {
    this.#aCorrer ??= this.#volta().finally(() => {
      this.#aCorrer = null;
    });
    return this.#aCorrer;
  }

  /**
   * Não começa mais nenhum caso, e espera pelo que está a meio. Sem isto, uma instalação fechava as ligações
   * debaixo de um passo, que gastava uma tentativa: três instalações escalavam a loja.
   */
  async parar(): Promise<void> {
    this.#parado = true;
    await this.#aCorrer;
  }

  agendar(intervaloMs: number, aoTerminar: (r: ResultadoDoProvisionamento) => void): () => void {
    if (!Number.isInteger(intervaloMs) || intervaloMs < 1_000) throw new RangeError("intervalo do ciclo abaixo de 1 s");
    const t = setInterval(() => void this.correr().then(aoTerminar), intervaloMs);
    t.unref();
    return () => clearInterval(t);
  }

  async #volta(): Promise<ResultadoDoProvisionamento> {
    const falhas: FalhaDoProvisionamento[] = [];
    const escaladas: { tenantId: string; passo: string }[] = [];
    let criadas = 0;
    let desfeitas = 0;
    const portas = this.#o.portas;
    const parte = async (tenantId: string | null, trabalho: () => Promise<void>): Promise<void> => {
      try {
        await trabalho();
      } catch (erro) {
        falhas.push({ tenantId, codigo: codigoDoErro(erro) });
      }
    };
    if (typeof portas !== "string") {
      const esperas = this.#o.esperas ?? ESPERA_DEPOIS_DA_FALHA_S;
      await this.#porCada(SQL_CASOS_POR_CRIAR, esperas, parte, async (bd, caso) => {
        const r = await this.#saga(bd, portas).correr(caso);
        // Antes de olhar para o desfecho: a loja já existe, mesmo com outro passo por fazer.
        await parte(caso.tenantId, () => this.#o.aoNascer(caso.tenantId));
        if (r.estado === "concluida") criadas += 1;
      });
      await this.#porCada(SQL_CASOS_POR_DESFAZER, [], parte, async (bd, caso) => {
        const { contaPorProcurar } = await this.#desfazer(bd, portas, caso);
        desfeitas += 1;
        // A loja desfez-se, e pode ter ficado uma conta vazia que ninguém vê: diz-se uma vez, a quem lê o registo.
        if (contaPorProcurar) falhas.push({ tenantId: caso.tenantId, codigo: "conta_por_procurar" });
      });
    }
    // Sem depender das portas: a loja já existe, e a conta não pede nada ao mundo de fora.
    await parte(null, async () => void (await this.#o.lote.query(SQL_CRIAR_CONTAS_PARA_RECEBER)));
    // Sem depender das portas: um passo já escalado precisa de uma pessoa mesmo com o ciclo desligado.
    await parte(null, async () => {
      const { rows } = await this.#o.lote.query<LinhaDoCaso & { step: string; error_code: string }>(
        SQL_ESCALADOS_SEM_CASO, [PASSOS, CASOS_POR_VOLTA],
      );
      for (const l of rows) {
        await parte(l.tenant_id, async () => {
          await abrirEncadeado(this.#o.servico, {
            tipo: "saga",
            tenantId: l.tenant_id,
            onboardingId: l.onboarding_id,
            motivoCodigo: `saga:${l.step}`,
            // O passo e o código do erro, que é uma classe ou um nome nosso: nem segredos nem dados da pessoa.
            motivoInterno: `a loja nao nasceu: o passo ${l.step} falhou tres vezes; causa=${l.error_code}`,
            motivoPublico: "nao_foi_possivel_validar",
            evidencias: [{ tipo: "onboarding_case", ref: l.onboarding_id }],
            recomendacao: "investigar",
            prioridade: PRIORIDADES.normal,
          });
          escaladas.push({ tenantId: l.tenant_id, passo: l.step });
        });
      }
    });
    let paradas: ResultadoDoProvisionamento["paradas"] = null;
    await parte(null, async () => {
      const { rows } = await this.#o.lote.query<Record<"escalada" | "por_criar" | "atrasada" | "por_desfazer", number>>(
        SQL_LOJAS_PARADAS, [PASSOS, ATRASO_S],
      );
      const l = rows[0]!;
      paradas = {
        escalada: l.escalada,
        atrasada: typeof portas === "string" ? 0 : l.atrasada,
        por_desfazer: l.por_desfazer,
        sem_configuracao: portas === "sem_configuracao" ? l.por_criar : 0,
        desligado: portas === "desligado" ? l.por_criar : 0,
      };
    });
    return { criadas, desfeitas, escaladas, falhas, paradas };
  }

  /** Lista os casos e corre cada um com a tranca dele, relido depois de a ter. Um que falha não pára os outros. */
  async #porCada(
    sql: string,
    mais: readonly unknown[],
    parte: (tenantId: string | null, trabalho: () => Promise<void>) => Promise<void>,
    trabalho: (bd: ClienteSql, caso: Caso) => Promise<void>,
  ): Promise<void> {
    let casos: readonly LinhaDoCaso[] = [];
    await parte(null, async () => {
      casos = (await this.#o.lote.query<LinhaDoCaso>(sql, [PASSOS, CASOS_POR_VOLTA, null, ...mais])).rows;
    });
    for (const { onboarding_id: id, tenant_id: tenantId } of casos) {
      if (this.#parado) return;
      await parte(tenantId, async () => {
        const bd = await this.#o.lote.connect();
        let estragada: Error | undefined;
        try {
          const { rows } = await bd.query<{ tomado: boolean }>(SQL_TRANCAR_PROVISIONAMENTO, [id]);
          if (rows[0]?.tomado !== true) return;
          const relido = (await bd.query<LinhaDoCaso>(sql, [PASSOS, 1, id, ...mais])).rows[0];
          if (relido !== undefined) await trabalho(bd, casoDa(relido));
          await bd.query(SQL_DESTRANCAR_PROVISIONAMENTO, [id]);
        } catch (erro) {
          // Fechar a ligação larga a tranca, e uma transacção a meio não volta ao conjunto.
          estragada = erro instanceof Error ? erro : new Error("provisionamento falhou");
          throw erro;
        } finally {
          bd.release(estragada);
        }
      });
    }
  }

  #saga(bd: ClienteSql, portas: PortasDoProvisionamento): Saga {
    const d = {
      sql: bd,
      armazem: new ArmazemSql(bd),
      chaveDeLlm: portas.chaveDeLlm,
      cofreDeChaves: {
        ler: async (ref: string) => (await portas.cofreDeChaves.ler([ref])).get(ref) ?? null,
        gravar: (ref: string, valor: string) => portas.cofreDeChaves.gravar(ref, valor),
      },
      handoff: { ensureAccount: (tenantId: string) => this.#ligar(portas, tenantId) },
      entitlements: new EntitlementsSql(bd),
      orcamentoDoPlano: () => portas.orcamento,
      // O que só os passos de depois do Embedded Signup, ou a compensação deles, chamariam.
      canalDoCliente: {
        numeroDoTenant: depoisDoEs, subscreverWebhooks: depoisDoEs, cancelarSubscricao: depoisDoEs,
        removerRota: depoisDoEs, apagarWaba: depoisDoEs, apagarNumero: depoisDoEs,
      },
      inbox: { procurar: depoisDoEs, criar: depoisDoEs, desligar: depoisDoEs },
      rota: { garantir: depoisDoEs, remover: depoisDoEs },
      teste: { resultado: depoisDoEs },
      wabaDoTenant: depoisDoEs,
      apagarContaDeAtendimento: depoisDoEs,
      registoDoCaso: { marcarCancelado: depoisDoEs },
    };
    return new Saga({
      ...d,
      passos: montarPassos(d),
      ordem: PASSOS,
      umaTentativaPorPassagem: true,
      ...(this.#o.metricas === undefined ? {} : { metricas: this.#o.metricas }),
    });
  }

  /** O `ligarAtendimento` do comando de operação (KAM-448), numa ligação do `kamba_app`. */
  async #ligar(portas: PortasDoProvisionamento, tenantId: string): Promise<{ readonly accountId: number }> {
    const bd = await this.#o.app.connect();
    let estragada: Error | undefined;
    try {
      return await ligarAtendimento({ bd, cofre: portas.cofreDoAtendimento, provisionador: portas.provisionador(tenantId), tenantId });
    } catch (erro) {
      estragada = erro instanceof Error ? erro : new Error("ligacao falhou");
      throw comMotivo(erro);
    } finally {
      bd.release(estragada);
    }
  }

  /**
   * Apaga o que os passos deixaram, pela ordem inversa, **também os que pararam a meio**: a tentativa
   * escreve-se antes de se falar com o mundo, e tudo se acha pelo nome da loja. Uma falha pára, e a volta
   * seguinte repete a partir dali. Não é o `Saga.compensar`, que só desfaz os passos concluídos e engole a
   * falha. O caso e a linha da loja ficam: são histórico.
   */
  async #desfazer(bd: ClienteSql, portas: PortasDoProvisionamento, caso: Caso): Promise<{ contaPorProcurar: boolean }> {
    let contaPorProcurar = false;
    const armazem = new ArmazemSql(bd);
    const { tenantId } = caso;
    const porDesfazer = (await armazem.passosDoCaso(caso.onboardingId)).filter(
      (l) => l.tenant_id === tenantId && l.status !== "compensado" && PASSOS.includes(l.step),
    );
    for (const { step } of ordemInversa(porDesfazer)) {
      if (step === "entitlements") await new EntitlementsSql(bd).desactivar(tenantId);
      if (step === "conta_atendimento") {
        ({ contaPorProcurar } = await desfazerAtendimento({
          bd, cofre: portas.cofreDoAtendimento, arquivo: portas.arquivo, tenantId,
        }).catch((erro: unknown) => {
          throw comMotivo(erro);
        }));
      }
      if (step === "chave_llm") {
        await portas.chaveDeLlm.revogarDoTenant(tenantId);
        await portas.cofreDeChaves.apagar(refDaChaveDoTenant(tenantId));
      }
      if (step === "tenant_e_caso") {
        await comTenant(bd, tenantId, async () => {
          await bd.query(SQL_LIMPAR_REFERENCIAS, [tenantId]);
          await bd.query(SQL_REVOGAR_CONTA_PARA_RECEBER, [tenantId]);
        });
      }
      await armazem.marcarCompensado(caso.onboardingId, step);
    }
    return { contaPorProcurar };
  }
}
