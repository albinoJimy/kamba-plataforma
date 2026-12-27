/**
 * O envio de uma resposta pelo `Saida` do KAM-015, numa ligação própria (KAM-224).
 *
 * É a porta `EnviarResposta` do `efeitoDoOutbound`, ligada. Por envio: toma uma
 * ligação, monta o `Saida` e o `PreSendGuard` do KAM-018 sobre ela, envia, e
 * devolve-a.
 *
 * ## Cada instrução do `Saida` é a sua transacção, com o tenant **local**
 *
 * O `Saida` corre as instruções em *autocommit*, uma a uma — é isso que grava a
 * linha da `outbound_messages` **antes** da rede e o torna idempotente —, e a
 * tabela tem RLS `FORCE`. Por isso o `ClienteSql` que ele recebe embrulha **cada**
 * instrução no `comTenant` do `tenant_guard` (`BEGIN`, `SET LOCAL app.tenant_id`,
 * a instrução, `COMMIT`): o efeito é o mesmo do *autocommit*, e o contexto
 * **nunca** sobrevive à instrução. A primeira versão punha o tenant **de sessão**
 * (`set_config(..., false)`) e limpava-o antes de devolver a ligação; o lint do
 * `SET LOCAL` do *gate* 6 recusou-a, e com razão: um contexto de sessão que
 * escapasse à limpeza ia com a ligação para o conjunto, e o envio seguinte — de
 * outro tenant — herdava-o.
 *
 * O `Limites` (o *token bucket* por número) e as métricas são **um** por
 * processo, e não um por envio: um `Saida` novo a cada mensagem com um `Limites`
 * novo esquecia o débito que o anterior tinha gasto.
 *
 * ## O cliente da Meta é do canal, e lê-se antes do `Saida`
 *
 * O `meta` não é um cliente: é o `ClienteDoCanal` (`./credencial.ts`, KAM-227),
 * que lê o *token* do canal **do pedido** na ligação do envio, sob a RLS do
 * tenant dele. Lê-se **antes** de montar o `Saida`: um canal sem *token* levanta
 * `CanalSemCredencialError` sem a linha da `outbound_messages` ter nascido, e a
 * chave do envio fica por gastar. Uma credencial em falta é do canal, e não da
 * ligação: a ligação volta **limpa** ao conjunto.
 *
 * ## O destinatário também se lê antes
 *
 * O de produção é o `destinatarioPelaIdentidade` (`./destinatario.ts`), noutra
 * ligação (`kamba_identity`). O `Saida` pergunta-o **depois** de gravar a linha,
 * e uma identidade em baixo nesse ponto deixava a linha `queued` e gastava o
 * único reenvio numa falha transitória. Lido antes, uma falha dele sobe sem
 * linha nenhuma, e a escada do KAM-006 repete o envio por inteiro; o `Saida`
 * recebe o que se leu.
 *
 * ## Quando a base recusa a marca do envio (KAM-462)
 *
 * Com `marcas`, o desfecho que a base não deixa gravar vai para lá (`./marcas.ts`), e uma
 * chave com a marca por gravar não envia: grava-a primeiro, ou o erro sobe. Sem `marcas`
 * (a entrada e o HND), o erro da base sobe como antes.
 *
 * O guarda toma a tranca da conversa, que o AGR segura durante o turno. Numa ligação com
 * limites, essa espera precisa de prazo próprio (`esperaPelaConversaMs`), ou uma resposta
 * que só estava à espera do turno seguinte falhava.
 */

import { estadoPelosAvisos } from "../avisos_meta/envio.ts";
import type { Logger } from "../logger/index.ts";
import { SQL_TRANCAR_CONVERSA } from "../modos/consultas.ts";
import { criarGuarda } from "../modos/guarda.ts";
import type { MetricasDosModos } from "../modos/metricas.ts";
import { Saida, type MarcaPorGravar } from "../outbound/adapter.ts";
import { PAYLOADS_DE_TEMPLATE } from "../entrada/contrato.ts";
import { SQL_JANELA } from "../outbound/consultas.ts";
import { WINDOW_CLOSED, type ClienteSql, type ObterDestinatario, type Pedido, type Resultado } from "../outbound/contrato.ts";
import { Limites } from "../outbound/limites.ts";
import { MetricasDaSaida } from "../outbound/metricas.ts";
import { comTenant } from "../tenant_guard/index.ts";
import { CanalSemCredencialError, type ClienteDoCanal } from "./credencial.ts";
import type { EnviarResposta } from "./efeito.ts";
import type { MarcasPorGravar } from "./marcas.ts";
import { comAMorada, type LerMoradaDoResumo } from "./morada.ts";
import { comONome, type LerNome } from "./nome.ts";

/** A ligação de um envio: o `ClienteSql` do Outbound. */
export type LigacaoDoEnvio = ClienteSql;

/**
 * O `ClienteSql` do `Saida` de um tenant: cada instrução numa transacção sua,
 * com o `app.tenant_id` local. Ver a nota do módulo.
 */
export function comTenantPorInstrucao(ligacao: LigacaoDoEnvio, tenantId: string): ClienteSql {
  return {
    query: <T = Record<string, unknown>>(texto: string, valores?: readonly unknown[]) =>
      comTenant(ligacao, tenantId, () => ligacao.query<T>(texto, valores)),
  };
}

/**
 * O maior `Retry-After` que um envio espera sem largar a fila, em segundos (KAM-462).
 * *Proposta*: a janela por minuto, a do `ESPERA_DO_REENVIO_S`. Acima dele, a resposta adia-se
 * pelo tempo que a Meta pediu (`ReenvioAdiadoError`).
 */
export const MAXIMO_DO_RETRY_AFTER_S = 60;

/** O prazo de uma instrução, só nesta transacção: o da tranca, e o da instrução com folga. */
export const SQL_PRAZO_DA_CONVERSA = `
  SELECT set_config('lock_timeout', $1::text, true), set_config('statement_timeout', $2::text, true)`;

/** Repõe os da ligação: o `DEFAULT` de um valor dado ao ligar é esse valor. */
export const SQL_REPOR_A_TRANCA = "SET LOCAL lock_timeout TO DEFAULT";
export const SQL_REPOR_A_INSTRUCAO = "SET LOCAL statement_timeout TO DEFAULT";

/** A ligação do guarda, com o prazo da conversa **só** na tranca da conversa. */
function comPrazoDaConversa(ligacao: LigacaoDoEnvio, esperaMs: number): ClienteSql {
  return {
    query: async <T = Record<string, unknown>>(texto: string, valores?: readonly unknown[]) => {
      if (texto !== SQL_TRANCAR_CONVERSA) return ligacao.query<T>(texto, valores);
      await ligacao.query(SQL_PRAZO_DA_CONVERSA, [String(esperaMs), String(esperaMs + 5_000)]);
      const tomada = await ligacao.query<T>(texto, valores);
      await ligacao.query(SQL_REPOR_A_TRANCA);
      await ligacao.query(SQL_REPOR_A_INSTRUCAO);
      return tomada;
    },
  };
}

/**
 * A flag do template da janela fechada (KAM-354): `<nome>:<idioma>`, por exemplo
 * `retomar_conversa:pt_PT`. Vazia ou ausente, desligada. Liga-se em cada ambiente só depois de a
 * Meta aprovar o template nesse ambiente; o `Saida` recusa-o ainda sem a linha `approved` da
 * `message_templates` do *tenant*.
 */
export const VARIAVEL_DO_TEMPLATE_DE_RETOMA = "KAMBA_TEMPLATE_RETOMAR";

/** A flag dos avisos da Meta (KAM-441). Em todos os processos que enviam, ou um deles enviava o que os outros recusam. */
export const VARIAVEL_DOS_AVISOS_DA_META = "KAMBA_AVISOS_DA_META";

/** O botão do template: o mesmo `continuar` do aviso da pausa, para a entrada o ler igual. */
export const BOTAO_DO_TEMPLATE_DE_RETOMA = PAYLOADS_DE_TEMPLATE[0];

/** O template da flag, ou `null` desligada. Uma flag sem o `:` ou com um lado vazio também desliga. */
export function templateDeRetoma(
  ambiente: Readonly<Record<string, string | undefined>>,
): { readonly nome: string; readonly idioma: string } | null {
  const [nome, idioma, ...resto] = (ambiente[VARIAVEL_DO_TEMPLATE_DE_RETOMA] ?? "").trim().split(":");
  return nome && idioma && resto.length === 0 ? { nome, idioma } : null;
}

/**
 * Envia o template da janela fechada. É um extra: uma falha regista-se e não sobe, para a
 * recusa de quem chama não virar erro (e repetição do *job*).
 */
async function retomar(
  saida: Saida,
  ligacao: LigacaoDoEnvio,
  pedido: Pedido,
  retoma: { readonly nome: string; readonly idioma: string },
  log: Logger | undefined,
): Promise<void> {
  try {
    const { rows } = await comTenantPorInstrucao(ligacao, pedido.tenantId).query<{
      window_expires_at: Date | null;
    }>(SQL_JANELA, [pedido.tenantId, pedido.conversationId]);
    const fim = rows[0]?.window_expires_at ?? null;
    const template = await saida.enviar({
      ...pedido,
      idempotencyKey: `retomar:${pedido.conversationId}:${fim === null ? "nunca" : new Date(fim).toISOString()}`,
      corpo: { tipo: "template", ...retoma, parametros: [], botoes: [BOTAO_DO_TEMPLATE_DE_RETOMA] },
    });
    // `repetido`: a chave desta janela já passou, saísse ou não; não houve envio agora.
    log?.info({
      outcome: !template.ok ? "retoma_recusada" : template.repetido ? "retoma_repetida" : "retoma_enviada",
      tenant_id: pedido.tenantId,
    });
  } catch {
    log?.warn({ outcome: "retoma_falhou", tenant_id: pedido.tenantId });
  }
}

export interface OpcoesDoEnvio {
  /** Toma uma ligação `kamba_app` exclusiva para este envio. */
  readonly tomar: () => Promise<LigacaoDoEnvio>;
  /** Devolve-a. Com `erro`, a ligação falhou e não deve voltar a servir. */
  readonly devolver: (ligacao: LigacaoDoEnvio, erro?: unknown) => Promise<void> | void;
  /** O cliente da Graph do canal do pedido (`clienteDaGraphPorCanal`, em produção). */
  readonly meta: ClienteDoCanal;
  readonly destinatario: ObterDestinatario;
  /** Quem troca a marca do nome (`./nome.ts`, KAM-398). Sem ele, o texto sai como veio. */
  readonly nome?: LerNome;
  /** Quem troca a marca da morada (`./morada.ts`, KAM-398). Sem ele, o texto sai como veio. */
  readonly morada?: LerMoradaDoResumo;
  readonly limites?: Limites;
  readonly metricas?: MetricasDaSaida;
  readonly metricasDosModos?: MetricasDosModos;
  readonly log?: Logger;
  readonly ambiente?: Readonly<Record<string, string | undefined>>;
  /** As marcas por gravar deste processo (KAM-462). Ver a nota do módulo. */
  readonly marcas?: MarcasPorGravar;
  /** O prazo da tranca da conversa, numa ligação com limites (`ESPERA_PELA_CONVERSA_MS`). */
  readonly esperaPelaConversaMs?: number;
}

export function envioPeloSaida(o: OpcoesDoEnvio): EnviarResposta {
  const limites = o.limites ?? new Limites();
  const metricas = o.metricas ?? new MetricasDaSaida();
  const retoma = templateDeRetoma(o.ambiente ?? process.env);
  const respeitarAvisos = (o.ambiente ?? process.env)[VARIAVEL_DOS_AVISOS_DA_META]?.trim() === "ligada";
  return async (pedido: Pedido): Promise<Resultado> => {
    const ligacao = await o.tomar();
    let falha: unknown;
    try {
      const bd = comTenantPorInstrucao(ligacao, pedido.tenantId);
      await o.marcas?.gravar(bd, pedido.tenantId, pedido.idempotencyKey);
      // Antes do `Saida`: sem *token* ou sem identidade, a linha do Outbound não nasce.
      const meta = await o.meta(ligacao, pedido);
      const para = await o.destinatario(pedido.tenantId, pedido.contactId);
      const lerNome = o.nome;
      const lerMorada = o.morada;
      let corpo = pedido.corpo;
      if (lerNome !== undefined) corpo = await comONome(corpo, () => lerNome(pedido.tenantId, pedido.contactId));
      if (lerMorada !== undefined) corpo = await comAMorada(corpo, () => lerMorada(pedido.tenantId, pedido.contactId));
      const guarda = criarGuarda({
        comTenant: (tenantId, trabalho) =>
          comTenant(ligacao, tenantId, () =>
            trabalho(
              o.esperaPelaConversaMs === undefined ? ligacao : comPrazoDaConversa(ligacao, o.esperaPelaConversaMs),
            ),
          ),
        ...(o.metricasDosModos === undefined ? {} : { metricas: o.metricasDosModos }),
        ...(o.log === undefined ? {} : { log: o.log }),
      });
      const saida = new Saida({
        bd,
        ...(o.marcas === undefined
          ? {}
          : {
              aoNaoGravar: (marca: MarcaPorGravar) => {
                o.marcas?.guardar(marca);
                // A ligação que recusou a marca não volta ao conjunto.
                falha = new Error("marca por gravar");
              },
            }),
        maximoDoRetryAfterS: MAXIMO_DO_RETRY_AFTER_S,
        meta,
        destinatario: async () => para,
        guarda,
        freeTier: null,
        // KAM-441: um número que a Meta desligou ou limitou não envia o que ela proíbe.
        ...(respeitarAvisos ? { estado: estadoPelosAvisos(bd) } : {}),
        limites,
        metricas,
        ...(o.log === undefined ? {} : { log: o.log }),
        ...(o.ambiente === undefined ? {} : { ambiente: o.ambiente }),
      });
      const resultado = await saida.enviar({ ...pedido, corpo });
      // KAM-354: a resposta **do bot** que a janela fechada recusa leva o template, uma vez por
      // janela fechada (a chave é a da conversa e do fim da janela), e pelo guarda do bot: em
      // `pausada`, `dono` ou `humano` não sai. Os textos da plataforma e do HND (`doBot: false`)
      // ficam de fora: o aviso de consentimento, o «humano a caminho» e a resposta do colega não
      // se trocam por um template pago. Quem chama recebe a recusa como antes.
      if (
        retoma !== null &&
        pedido.doBot &&
        !resultado.ok &&
        resultado.motivo === WINDOW_CLOSED &&
        pedido.corpo.tipo !== "template"
      ) {
        await retomar(saida, ligacao, pedido, retoma, o.log);
      }
      return resultado;
    } catch (erro) {
      // Um canal sem credencial não estraga a ligação: só os outros erros a
      // fazem sair do conjunto.
      if (!(erro instanceof CanalSemCredencialError)) falha = erro;
      throw erro;
    } finally {
      await o.devolver(ligacao, falha);
    }
  };
}
