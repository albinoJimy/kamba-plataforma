/**
 * O tratador dos avisos da Meta sobre o número da loja (KAM-441): o braço `gestao_de_canal` da entrada.
 *
 * Não tem regras novas sobre a qualidade nem sobre o desligamento: chama as do KAM-021 (`GestaoDeCanal`) e do KAM-017
 * (`Coexistente`), que estavam escritas e ninguém chamava. O que acrescenta é o que lhes faltava para trabalharem
 * juntas: achar o canal pelo `waba_id`, a data de cada assunto (`./estado.ts`), e as restrições da conta.
 *
 * **Uma transacção por canal**, com tudo: o registo do aviso, o que fica guardado, o estado do canal e o evento que
 * avisa o dono. Um processo que caia a meio não deixa nada, e a fila repete; depois do `COMMIT`, o evento está no
 * *outbox*, e o aviso ao dono retoma-se de lá. O registo é único por aviso e canal, e a repetição pára aí.
 */

import { Coexistente } from "../coexistencia/coexistencia.ts";
import type { ModoDoCanal, MotivoDeDesligamento } from "../coexistencia/contrato.ts";
import { emitirAvisoDeInactividade, emitirCanalActualizado } from "../coexistencia/eventos.ts";
import type { MetricasDaCoexistencia } from "../coexistencia/metricas.ts";
import type { Logger } from "../logger/index.ts";
import { SQL_BLOQUEAR_TEMPLATE, SQL_ESTADO_DO_TEMPLATE } from "../outbound/consultas.ts";
import { SQL_REGISTAR_TRANSICAO } from "../qualidade/consultas.ts";
import type { ClienteSql, EventoDeCanal } from "../qualidade/contrato.ts";
import { GestaoDeCanal } from "../qualidade/qualidade.ts";
import {
  SQL_CANAIS_COM_AVISO,
  SQL_CANAIS_DO_WABA,
  SQL_CANAIS_VIVOS,
  SQL_CANAL_TRANCADO,
  SQL_GUARDAR_AVISOS,
  SQL_LIMITAR_CANAL,
  SQL_RESPOSTAS_POR_SAIR,
  SQL_SOLTAR_CANAL,
  SQL_TEMPLATE_MAIS_RECENTE,
} from "./consultas.ts";
import {
  type Assunto,
  type Aviso,
  type Avisos,
  DESLIGAM,
  avisosDaBase,
  desligadoPor,
  emVigor,
  juntar,
  limitado,
  mudancasDe,
  semAsCaducadas,
} from "./estado.ts";
import type { Gestao, KindDeGestao } from "./leitura.ts";
import { type DesfechoDoAviso, METRICAS_DOS_AVISOS_DA_META, type MetricasDosAvisosDaMeta } from "./metricas.ts";

/** Um aviso como vai na fila: identificadores nossos e da Meta, e nada de um cliente. */
export interface AvisoDaMeta {
  readonly kind: KindDeGestao;
  readonly eventKey: string;
  /** Quando chegou, em ISO-8601: a data do aviso, se a Meta não a disser. */
  readonly recebidoEm: string;
  readonly gestao: Gestao;
}

/** Um canal nosso, achado sem saber a loja. */
export interface CanalDaMeta {
  readonly tenantId: string;
  readonly channelId: string;
  readonly phoneNumberId: string;
}

export interface DependenciasDosAvisos {
  /** Como `kamba_resolver`: acha os canais. */
  readonly resolvedor: ClienteSql;
  /** Uma transacção como `kamba_app`, no contexto da loja. */
  readonly naLoja: <T>(tenantId: string, trabalho: (bd: ClienteSql) => Promise<T>) => Promise<T>;
  /** Esquece o canal na *cache* do CHR deste processo. */
  readonly invalidar?: (channelId: string) => void;
  readonly log?: Logger;
  readonly metricas?: MetricasDosAvisosDaMeta;
  readonly metricasDaCoexistencia?: MetricasDaCoexistencia;
  readonly agora?: () => Date;
}

/** O `event` do `message_template_status_update`, nos cinco estados da `0010`. Um que falte só se regista. */
export const ESTADO_DO_TEMPLATE: Readonly<Record<string, string>> = {
  APPROVED: "approved",
  REINSTATED: "approved",
  UNARCHIVED: "approved",
  REJECTED: "rejected",
  PENDING: "pending",
  IN_APPEAL: "pending",
  PAUSED: "paused",
  DISABLED: "disabled",
  LOCKED: "disabled",
  ARCHIVED: "disabled",
  PENDING_DELETION: "disabled",
  DELETED: "disabled",
};

const SQL_TEMPLATE_DE_OUTRA_CONTA = `
  SELECT 1 FROM platform.message_templates WHERE tenant_id = $1 AND name = $2 AND lang = $3 AND waba_id <> $4`;

/** O motivo de uma recusa como se guarda (KAM-550): em minúsculas, e nulo se a Meta não o disse. */
export function motivoDaMeta(v: unknown): string | null {
  return typeof v === "string" && /^[A-Za-z_]{1,64}$/.test(v) && v.toUpperCase() !== "NONE" ? v.toLowerCase() : null;
}

/** O `motivo` que o `SQL_RELIGAR_CANAL` do onboarding escreve. A volta seguinte di-lo ao dono, uma vez. */
const RELIGADO = "religado";

interface Linha {
  readonly estado: string;
  readonly channel_mode: string;
  readonly avisos_meta: unknown;
}

export class AvisosDaMeta {
  readonly #d: DependenciasDosAvisos;
  readonly #metricas: MetricasDosAvisosDaMeta;
  readonly #agora: () => Date;

  constructor(d: DependenciasDosAvisos) {
    this.#d = d;
    this.#metricas = d.metricas ?? METRICAS_DOS_AVISOS_DA_META;
    this.#agora = d.agora ?? (() => new Date());
  }

  /** Os canais de um aviso: o do número que ele nomeia, ou todos os da conta. */
  async #canais(g: Gestao): Promise<readonly CanalDaMeta[]> {
    const { rows } = await this.#d.resolvedor.query(SQL_CANAIS_DO_WABA, [g.wabaId]);
    const canais = rows.map(canalDaLinha);
    const numero = g.conteudo.de === "alerta" ? g.conteudo.phoneNumberId : null;
    return numero === null ? canais : canais.filter((c) => c.phoneNumberId === numero);
  }

  /** Trata um aviso em cada canal dele. Levanta se a base falhar, e a fila repete: o que já se fez não se refaz. */
  async tratar(aviso: AvisoDaMeta): Promise<readonly DesfechoDoAviso[]> {
    const canais = await this.#canais(aviso.gestao);
    if (canais.length === 0) {
      this.#contar(aviso.kind, "sem_canal");
      this.#d.log?.warn({ outcome: "aviso_da_meta_sem_canal" });
      return ["sem_canal"];
    }
    const desfechos: DesfechoDoAviso[] = [];
    const lojas = new Set<string>();
    for (const canal of canais) {
      // Um *template* é da loja e não do número (chave primária da `0010`): trata-se uma vez.
      if (aviso.gestao.conteudo.de === "template" && lojas.has(canal.tenantId)) continue;
      lojas.add(canal.tenantId);
      const desfecho = await this.#d.naLoja(canal.tenantId, (bd) => this.#numCanal(bd, canal, aviso));
      // Depois do `COMMIT`: antes dele, uma mensagem a chegar voltava a guardar o estado velho.
      if (desfecho === "aplicado") this.#d.invalidar?.(canal.channelId);
      this.#contar(aviso.kind, desfecho);
      desfechos.push(desfecho);
    }
    return desfechos;
  }

  #contar(kind: KindDeGestao, desfecho: DesfechoDoAviso): void {
    this.#metricas.contarAviso(kind, desfecho);
  }

  async #numCanal(bd: ClienteSql, canal: CanalDaMeta, aviso: AvisoDaMeta): Promise<DesfechoDoAviso> {
    const c = aviso.gestao.conteudo;
    // Uma data adiantada fazia de tudo o que viesse depois um aviso atrasado.
    const dito = aviso.gestao.ocorridoEm;
    const em = new Date(dito !== null && Date.parse(dito) < Date.parse(aviso.recebidoEm) ? dito : aviso.recebidoEm);
    // A mesma chave em dois canais da mesma loja: o registo é único por loja.
    const chave = `${aviso.eventKey}:${canal.channelId}`;
    const [linha] = (await bd.query<Linha>(SQL_CANAL_TRANCADO, [canal.tenantId, canal.channelId])).rows;
    if (linha === undefined) return "sem_canal";
    // Também com o canal trancado: dois avisos do mesmo *template* ao mesmo tempo, e o mais velho podia ficar.
    if (c.de === "template") return this.#template(bd, canal, aviso.gestao.wabaId, aviso.kind, c, em, chave);
    const antes = avisosDaBase(linha.avisos_meta);
    const { depois, mudou } = juntar(antes, mudancasDe(c), em);
    const gestao = this.#gestaoDeCanal(bd, em);

    if (c.de === "alerta") {
      return (await gestao.alertaDaConta(canal.tenantId, canal.phoneNumberId, c.texto, chave)) ? "registado" : "repetido";
    }
    if (c.de === "limites") {
      if (mudou.length === 0) return "atrasado";
      if (!(await gestao.capacidade(canal.tenantId, canal.phoneNumberId, c.escalao, c.maxNumeros, chave))) return "repetido";
      await this.#guardar(bd, canal, depois);
      return "aplicado";
    }
    if (!(await registar(bd, canal, aviso.kind, valorDaConta(c), chave, em))) return "repetido";
    if (c.de === "ilegivel") this.#d.log?.warn({ outcome: "aviso_da_meta_ilegivel", tenant_id: canal.tenantId });
    if (mudou.length === 0) return c.de === "conta" && Object.keys(mudancasDe(c)).length > 0 ? "atrasado" : "registado";
    await this.#passarA(bd, canal, linha, antes, depois, mudou, em, c.de === "conta" ? c.motivo : null);
    return "aplicado";
  }

  /** Guarda os avisos e põe o canal no estado que eles mandam. Um canal `suspenso` ou `encerrado` não muda de estado. */
  async #passarA(
    bd: ClienteSql,
    canal: CanalDaMeta,
    linha: Linha,
    antes: Avisos,
    depois: Avisos,
    mudou: readonly Assunto[],
    em: Date,
    motivo: string | null,
  ): Promise<void> {
    const agora = this.#agora();
    const eraPendente = linha.estado === "pendente" || DESLIGAM.some((a) => antes[a]?.antes === "pendente");
    const guardar: Avisos = { ...depois };
    for (const a of mudou) {
      const novo = guardar[a];
      if (novo?.activo === true && eraPendente && (DESLIGAM as readonly Assunto[]).includes(a)) {
        guardar[a] = { ...novo, antes: "pendente" };
      }
    }
    await this.#guardar(bd, canal, guardar);

    const resolvido = {
      channelId: canal.channelId,
      channelMode: linha.channel_mode as ModoDoCanal,
      estado: linha.estado,
    };
    const coexistente = this.#coexistente(em);
    const porque = desligadoPor(guardar, agora);
    if (porque !== null) {
      if (porque === "parceria" && guardar.parceria?.motivo === "partner_removed") {
        await coexistente.tratarAccountUpdate(bd, canal.tenantId, resolvido, { evento: "PARTNER_REMOVED", motivo });
      } else {
        await coexistente.desligar(bd, canal.tenantId, resolvido, (guardar[porque] as Aviso).motivo as MotivoDeDesligamento);
      }
      return;
    }
    // Só religa o que **este** aviso soltou: um canal desligado antes de haver registo espera pelo dono.
    const soltou = mudou.some((a) => (DESLIGAM as readonly Assunto[]).includes(a) && antes[a]?.activo === true);
    if (linha.estado === "desligado") {
      if (!soltou) return;
      const estado = eraPendente ? "pendente" : "ativo";
      if (!(await coexistente.religar(bd, canal.tenantId, resolvido, estado, "account_reconnected"))) return;
      if (estado === "ativo" && !emVigor(guardar, "responder", agora)) await this.#respostasPorSair(bd, canal);
    }
    const mexeu = await this.#conciliar(bd, canal, guardar);
    // O dono sabe também do que não muda o estado: a conta em risco, e uma restrição com outro prazo.
    if (!mexeu && !soltou && mudou.some((a) => emVigor(guardar, a, agora))) {
      await emitirCanalActualizado(bd, canal.tenantId, canal.channelId, canal.phoneNumberId, motivoDoAviso(guardar, mudou));
    }
  }

  /** O `restrito` de `policy` acompanha o que está em vigor. Devolve se mudou, e nesse caso emite. */
  async #conciliar(bd: ClienteSql, canal: CanalDaMeta, avisos: Avisos): Promise<boolean> {
    const limita = limitado(avisos, this.#agora());
    const { rows } = await bd.query(limita ? SQL_LIMITAR_CANAL : SQL_SOLTAR_CANAL, [canal.tenantId, canal.channelId]);
    if (rows.length === 0) return false;
    this.#d.log?.warn({ outcome: limita ? "canal_restrito_policy" : "canal_reposto_policy", tenant_id: canal.tenantId });
    await emitirCanalActualizado(bd, canal.tenantId, canal.channelId, canal.phoneNumberId, "policy");
    return true;
  }

  /** O cliente que escreveu com o número parado ficou sem a resposta: a última de cada conversa sai agora. */
  async #respostasPorSair(bd: ClienteSql, canal: CanalDaMeta): Promise<void> {
    const { rows } = await bd.query(SQL_RESPOSTAS_POR_SAIR, [canal.tenantId, canal.channelId]);
    if (rows.length > 0) this.#d.log?.info({ outcome: "respostas_por_sair", tenant_id: canal.tenantId });
  }

  async #guardar(bd: ClienteSql, canal: CanalDaMeta, avisos: Avisos): Promise<void> {
    await bd.query(SQL_GUARDAR_AVISOS, [canal.tenantId, canal.channelId, JSON.stringify(avisos)]);
  }

  async #template(
    bd: ClienteSql,
    canal: CanalDaMeta,
    wabaId: string,
    kind: KindDeGestao,
    c: Extract<Gestao["conteudo"], { de: "template" }>,
    em: Date,
    chave: string,
  ): Promise<DesfechoDoAviso> {
    const prefixo = `${c.nome}:${c.idioma}:`;
    const m = c.mudanca;
    // KAM-550: a loja mudou de conta e o canal da antiga ficou. O que se passa lá não é da mensagem que ela usa agora.
    if ((await bd.query(SQL_TEMPLATE_DE_OUTRA_CONTA, [canal.tenantId, c.nome, c.idioma, wabaId])).rows.length > 0) return "sem_canal";
    const recentes = await bd.query(SQL_TEMPLATE_MAIS_RECENTE, [canal.tenantId, kind, prefixo, em]);
    const atrasado = recentes.rows.length > 0;
    if (m.que === "qualidade" && !atrasado) {
      return (await this.#gestaoDeCanal(bd, em).qualidadeDoTemplate(
        canal.tenantId, canal.phoneNumberId, c.nome, c.idioma, m.valor, chave,
      ))
        ? "aplicado"
        : "registado";
    }
    const dito = m.que === "categoria" && !m.feita ? `prevista ${m.valor}` : m.valor;
    if (!(await registar(bd, canal, kind, `${prefixo}${dito}`, chave, em))) return "repetido";
    if (atrasado) return "atrasado";
    const alvo = [canal.tenantId, c.nome, c.idioma];
    if (m.que === "estado") {
      const estado = ESTADO_DO_TEMPLATE[m.valor];
      if (estado === undefined) return "registado";
      // KAM-550: só uma recusa leva motivo. Fora dela a Meta manda `NONE`.
      const motivo = estado === "rejected" ? motivoDaMeta(m.motivo) : null;
      return (await bd.query(SQL_ESTADO_DO_TEMPLATE, [...alvo, estado, motivo])).rows.length > 0 ? "aplicado" : "registado";
    }
    if (m.que !== "categoria" || !m.feita) return "registado";
    // A regra do KAM-015 (critério 9): só a passagem a `marketing` bloqueia.
    if (m.valor !== "MARKETING") return "registado";
    const bloqueou = (await bd.query(SQL_BLOQUEAR_TEMPLATE, [...alvo, "marketing"])).rows.length > 0;
    if (bloqueou) this.#d.log?.warn({ outcome: "template_bloqueado", tenant_id: canal.tenantId });
    return bloqueou ? "aplicado" : "registado";
  }

  // ------------------------------------------------------------------ a volta

  /**
   * De hora a hora (*proposta*): solta as restrições que caducaram, e pergunta à Graph a qualidade de cada número. Uma
   * loja que falha não pára as outras.
   *
   * shortcut: uma loja de cada vez, com até 10 s cada; a rever quando houver mais de 300 números.
   */
  async volta(lerQualidade: (canal: CanalDaMeta) => Promise<string | null>): Promise<void> {
    const { rows } = await this.#d.resolvedor.query(SQL_CANAIS_VIVOS);
    for (const canal of rows.map(canalDaLinha)) {
      try {
        if (await this.caducar(canal)) this.#d.invalidar?.(canal.channelId);
      } catch (erro) {
        this.#d.log?.excepcao(erro, "aviso_da_meta_por_caducar");
      }
      try {
        // Fora de uma transacção nossa: a Meta pode demorar, e o canal ficava trancado.
        await this.qualidadeLida(canal, await lerQualidade(canal));
      } catch {
        // Sem o erro: o endereço da Graph leva o número.
        this.#metricas.contarLeitura("falhou");
        this.#d.log?.warn({ outcome: "qualidade_por_ler", tenant_id: canal.tenantId });
      }
    }
  }

  /**
   * Solta o que passou do prazo. O envio já não o contava; isto põe o canal, o painel e o dono a par. Concilia sempre:
   * um número religado noutra conta fica com a restrição da antiga na coluna, e sem aviso nenhum que a segure.
   *
   * E acerta o que se mudou por fora dos avisos: um número que o dono religou, para os avisos guardados saírem, e um
   * que voltou a `ativo` por um encerramento cancelado com a Meta a dizer que está desligado.
   */
  async caducar(canal: CanalDaMeta): Promise<boolean> {
    return this.#d.naLoja(canal.tenantId, async (bd) => {
      const [linha] = (await bd.query<Linha>(SQL_CANAL_TRANCADO, [canal.tenantId, canal.channelId])).rows;
      if (linha === undefined) return false;
      const antes = avisosDaBase(linha.avisos_meta);
      const agora = this.#agora();
      const semCaducadas = semAsCaducadas(antes, agora);
      const religados = DESLIGAM.filter((a) => antes[a]?.motivo === RELIGADO);
      const depois: Avisos = { ...(semCaducadas ?? antes) };
      for (const a of religados) depois[a] = { ...(antes[a] as Aviso), motivo: `${RELIGADO}_dito` };
      if (semCaducadas !== null || religados.length > 0) await this.#guardar(bd, canal, depois);

      const porque = desligadoPor(depois, agora);
      if (porque !== null) {
        const aviso = depois[porque] as Aviso;
        const resolvido = { channelId: canal.channelId, channelMode: linha.channel_mode as ModoDoCanal, estado: linha.estado };
        await this.#coexistente(new Date(aviso.em)).desligar(bd, canal.tenantId, resolvido, aviso.motivo as MotivoDeDesligamento);
        return true;
      }
      const mexeu = await this.#conciliar(bd, canal, depois);
      if (religados.length > 0 && !mexeu) {
        await emitirCanalActualizado(bd, canal.tenantId, canal.channelId, canal.phoneNumberId, RELIGADO);
      }
      const podeResponder = !emVigor(depois, "responder", agora);
      if (podeResponder && (religados.length > 0 || antes.responder?.activo === true)) await this.#respostasPorSair(bd, canal);
      return mexeu || religados.length > 0;
    });
  }

  /** A qualidade que a Graph disse. Só uma mudança se regista; `NA` e `UNKNOWN` são «ainda não há», e não mexem. */
  async qualidadeLida(canal: CanalDaMeta, bruto: string | null): Promise<void> {
    if (bruto === null || bruto === "NA" || bruto === "UNKNOWN") return this.#metricas.contarLeitura("sem_valor");
    const agora = this.#agora();
    const mudou = await this.#d.naLoja(canal.tenantId, async (bd) => {
      const [linha] = (await bd.query<Linha & { quality_rating: string | null }>(SQL_CANAL_TRANCADO, [
        canal.tenantId, canal.channelId,
      ])).rows;
      // Pode ter-se desligado ou encerrado enquanto a Graph respondia.
      if (linha === undefined || (linha.estado !== "ativo" && linha.estado !== "restrito")) return false;
      if (linha.quality_rating === bruto.toLowerCase()) return false;
      const chave = `leitura:${canal.channelId}:${agora.toISOString()}`;
      await this.#gestaoDeCanal(bd, agora).qualidadeDoNumero(canal.tenantId, canal.phoneNumberId, bruto, chave);
      // A regra da qualidade repõe o canal sem saber de uma restrição da conta.
      await this.#conciliar(bd, canal, avisosDaBase(linha.avisos_meta));
      return true;
    });
    if (mudou) this.#d.invalidar?.(canal.channelId);
    this.#metricas.contarLeitura(mudou ? "mudou" : "igual");
  }

  /** Quantos números têm cada aviso em vigor. Uma leitura falhada tira a série. */
  async medir(): Promise<void> {
    try {
      const { rows } = await this.#d.resolvedor.query<{ tipo: string; canais: number }>(SQL_CANAIS_COM_AVISO);
      this.#metricas.observarEmVigor(new Map(rows.map((l) => [l.tipo, Number(l.canais)])));
    } catch (erro) {
      this.#metricas.observarEmVigor(null);
      this.#d.log?.excepcao(erro, "avisos_da_meta_por_medir");
    }
  }

  // --------------------------------------------------------------- as regras dos outros tickets

  #gestaoDeCanal(bd: ClienteSql, em: Date): GestaoDeCanal {
    return new GestaoDeCanal({
      bd,
      emitir: async (tenantId, channelId, phoneNumberId, motivo) => {
        await emitirCanalActualizado(bd, tenantId, channelId, phoneNumberId, motivo);
      },
      agora: () => em,
      ...(this.#d.log === undefined ? {} : { log: this.#d.log }),
    });
  }

  #coexistente(em: Date): Coexistente {
    const semUso = async (): Promise<never> => {
      throw new Error("um aviso da Meta nao resolve contactos nem conversas");
    };
    return new Coexistente({
      emitirCanalActualizado,
      emitirAviso: emitirAvisoDeInactividade,
      contacto: semUso,
      conversa: semUso,
      transitar: semUso,
      agora: () => em,
      ...(this.#d.log === undefined ? {} : { log: this.#d.log }),
      ...(this.#d.metricasDaCoexistencia === undefined ? {} : { metricas: this.#d.metricasDaCoexistencia }),
    });
  }
}

function canalDaLinha(l: Record<string, unknown>): CanalDaMeta {
  return { tenantId: String(l["tenant_id"]), channelId: String(l["channel_id"]), phoneNumberId: String(l["phone_number_id"]) };
}

/** O que a Meta disse, para o registo: o evento e as razões dele. */
function valorDaConta(c: Gestao["conteudo"]): string {
  if (c.de !== "conta") return "ilegivel";
  return [c.evento, c.motivo, c.banimento, ...c.restricoes.map((r) => `${r.tipo} ate ${r.ate ?? "sem prazo"}`)]
    .filter((p) => p !== null)
    .join(" ");
}

function motivoDoAviso(avisos: Avisos, mudou: readonly Assunto[]): string {
  return mudou.map((a) => avisos[a]).find((a) => a?.activo === true)?.motivo ?? "policy";
}

async function registar(
  bd: ClienteSql,
  canal: CanalDaMeta,
  evento: EventoDeCanal,
  valor: string,
  chave: string,
  em: Date,
): Promise<boolean> {
  const { rows } = await bd.query(SQL_REGISTAR_TRANSICAO, [
    canal.tenantId, canal.channelId, evento, null, valor, chave, em.toISOString(),
  ]);
  return rows.length > 0;
}
