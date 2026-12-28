/**
 * O ciclo da activação no processo de lote (KAM-202, critério 2).
 *
 * ```text
 * uma volta   lê os casos em `aguarda_catalogo` e em `aguarda_teste` com uma
 *             tentativa por fechar ou fechada `ok`, e corre cada um:
 *
 *               aguarda_catalogo   Activacao.fecharCatalogo: conta, grava o
 *                                  gate `catalogo_minimo` e, cumprido, avança
 *               aguarda_teste      SmokeOwnerAssisted.verify e, com o teste
 *                                  `ok`, Activacao.activar
 * ```
 *
 * ## Dois papéis, como o `./sql.ts` pede
 *
 * As leituras do catálogo, da categoria e das decisões de screening correm pela
 * ligação da aplicação, sob o `app.tenant_id` do caso: o `kamba_batch` não lê a
 * `catalog_ingestions`. Cada leitura é uma transacção curta, porque não escreve
 * nada e não precisa de ver as escritas do lote.
 *
 * Os gates, a máquina, o fecho da tentativa e a marca `is_test` correm como
 * `kamba_batch`, **numa transacção por caso** e sob o `app.tenant_id` dele (o
 * `advance_case` recusa fora do contexto do tenant do caso). Uma só, e não uma
 * por instrução, pela razão do `verify`: fechar a tentativa e gravar o gate
 * `e2e` são um facto. Fechada sem o gate, a tentativa já não estava pendente na
 * volta seguinte, o `verify` respondia `ok` sem o gravar, e o `activar` recusava
 * para sempre com `teste_por_fazer`.
 *
 * **A fila é a excepção, e é dita.** O `review_case` abre-o o serviço da fila do
 * KAM-089 (`filaDoTeste`), com as ligações dele. Se a transacção do caso falhar
 * depois de o caso estar aberto, a volta seguinte repete o `verify` e a
 * abertura: o `review_case_abertura_uq` desempata, e o `filaDoTeste` encadeia
 * sobre um caso já decidido.
 *
 * ## Um caso que falha não pára os outros
 *
 * Como no `CicloDoOffboarding`: cada caso tem o seu `try`, e o resultado diz o
 * que falhou **pelo passo**, nunca pelo caso nem pelo tenant (`OBS-I`). Um erro ao
 * activar desfaz só a activação (`SAVEPOINT`): o teste passado confirma-se, e por isso a
 * medição da activação parada conta a loja, e o registo di-la (`erro_ao_activar`). Uma
 * recusa da activação (`ActivacaoRecusadaError`: um gate de outro ticket ainda
 * vermelho) não é falha: conta-se à parte, e a volta seguinte tenta outra vez.
 *
 * **O gate de go-live é a excepção ao «nunca pelo tenant»** (KAM-442): a operação
 * tem de saber a que loja falta o quê. O `goLive` do resultado leva o tenant, que
 * o registo aceita, e nunca vai para uma métrica. Diz-se quando muda, e de hora a
 * hora enquanto as faltas forem as mesmas, e não de minuto a minuto.
 *
 * ## O que este ciclo não faz
 *
 * Não escreve na oferta: publicar, retirar e renomear são do COM. O
 * `CatalogoMinimo` monta-se com um catálogo que só lê e um escritor de decisões
 * que recusa — a contagem não faz `screen` (ver o `contar`).
 */

import { politicaCorrente, LeitorSql, type PoliticaCompilada } from "../screening/index.ts";
import type { ConjuntoSql } from "../revisao/sql.ts";
import { comTenant } from "../tenant_guard/index.ts";
import { CatalogoMinimo } from "./catalogo_minimo.ts";
import {
  ActivacaoRecusadaError,
  type CatalogoDoTenant,
  type FilaDoTeste,
  type MaquinaDoCaso,
  type ObservadorDoTeste,
} from "./contrato.ts";
import { Activacao } from "./gates.ts";
import { gateDoAtendimento, type AvaliacaoDoAtendimento } from "./atendimento.ts";
import { codigoDaFalta, GoLiveSql, type AvaliacaoDeGoLive, type MapaDeTratamentos } from "./golive.ts";
import { ObservadorSql } from "./observador_sql.ts";
import { SmokeOwnerAssisted } from "./smoke.ts";
import {
  CatalogoSql,
  CategoriaSql,
  GatesSql,
  MaquinaSql,
  MarcadorSql,
  RegistoDoTesteSql,
  TESTE_DO_NUMERO_DE_AGORA,
} from "./sql.ts";
import { CanaisSql, SinaisSql, SQL_LIGAR_CANAIS_ESQUECIDOS } from "./sinais.ts";
import type { ClienteSql } from "../screening/sql.ts";
import type { CofreDaLigacao } from "../secrets/atendimento.ts";

/** Uma volta por minuto: a janela do teste é de cinco minutos (*proposta*), e o dono espera pela resposta. */
export const INTERVALO_DA_ACTIVACAO_POR_OMISSAO_MS = 60_000;

/** De quanto em quanto tempo se repete o que falta a uma loja parada: quem vem do alerta lê o último dia. *Proposta*. */
const REPETIR_AS_FALTAS_MS = 3_600_000;

/**
 * Os casos que esta volta corre. Em `aguarda_teste`, só os que têm uma tentativa
 * e cuja última não falhou: uma falhada espera que o dono recomece, e sem
 * tentativa não há nada a verificar. A última `ok` fica na lista até o caso sair
 * de `aguarda_teste`: é a que activa quando o último gate de outro ticket ficar
 * verde.
 *
 * **Como `kamba_batch`, sem contexto de tenant** (`comBatch`), que é a leitura
 * transversal que a política do lote dá. *shortcut:* sem `LIMIT`, como a
 * listagem do off-boarding — os casos nestas duas fases são os que estão a ser
 * activados agora, e uma volta corre-os todos; revê-se quando um piloto medir
 * mais de umas dezenas ao mesmo tempo.
 */
export const SQL_CASOS_DA_ACTIVACAO = `
SELECT c.id::text AS onboarding_id, c.tenant_id::text AS tenant_id, c.fase
  FROM platform.onboarding_case c
 WHERE c.fase = 'aguarda_catalogo'
    OR (c.fase = 'aguarda_teste'
        AND (SELECT s.resultado FROM platform.onboarding_smoke s
              WHERE s.onboarding_id = c.id AND ${TESTE_DO_NUMERO_DE_AGORA}
              ORDER BY s.iniciada_em DESC, s.id DESC LIMIT 1) IN ('pendente', 'ok'))
 ORDER BY c.id`;

/** Os passos de uma volta, pelo nome. São os valores do `falhas` do resultado. */
export const PASSOS_DA_ACTIVACAO = ["listagem", "catalogo", "teste", "activacao", "canais"] as const;
export type PassoDaActivacao = (typeof PASSOS_DA_ACTIVACAO)[number];

export interface OpcoesDoCicloDaActivacao {
  /** O conjunto de ligações do `kamba_batch`. */
  readonly lote: ConjuntoSql;
  /** O conjunto de ligações do `kamba_app`. */
  readonly app: ConjuntoSql;
  /**
   * O observador do teste, sobre uma leitura da aplicação com o `app.tenant_id`
   * do caso. Por omissão o `ObservadorSql` (`./observador_sql.ts`).
   */
  readonly observador?: (leitura: ClienteSql) => ObservadorDoTeste;
  /** A fila do teste falhado, com a máquina do caso: o `filaDoTeste` sobre o serviço da fila. */
  readonly fila: (maquina: MaquinaDoCaso) => FilaDoTeste;
  readonly politica?: PoliticaCompilada;
  readonly relogio?: () => Date;
  /**
   * O ambiente do gate de go-live (KAM-442). Só `dev` e `staging` avisam;
   * **qualquer outro valor, e a falta dele, é `prod`**.
   */
  readonly ambiente?: string | undefined;
  /** Só para os ensaios: nos processos, o mapa é o da imagem (KAM-513). */
  readonly mapa?: MapaDeTratamentos | undefined;
  /** O cofre dos segredos do atendimento (KAM-448). Sem ele, em `prod` nenhuma loja se activa. */
  readonly atendimento?: Pick<CofreDaLigacao, "ler"> | null | undefined;
  /** O catálogo mínimo. `CATALOGO_MINIMO` por omissão. */
  readonly minimo?: number;
}

/** O que falta a uma loja com o teste passado, nos seis gates ou nos dois do go-live, e se isso a impediu de se activar. */
export interface GoLiveDoCaso {
  readonly tenantId: string;
  readonly recusada: boolean;
  /** Os códigos do `codigoDaFalta`, os do atendimento (`atendimento_conta`), os dos gates (`gate_dpa`) e o `erro_ao_activar`, sem repetição. */
  readonly faltas: readonly string[];
}

export interface ResultadoDoCicloDaActivacao {
  /** Casos que saíram de `aguarda_catalogo` nesta volta. */
  readonly catalogos: number;
  /** Testes que fecharam `ok` nesta volta, ou que já estavam `ok`. */
  readonly testes: number;
  /** Casos activados nesta volta. */
  readonly activados: number;
  /** Activações recusadas por um gate em falta: não são falhas, e repetem-se. */
  readonly recusadas: number;
  /** Canais `pendente` de lojas que já vendem, ligados nesta volta (KAM-547). */
  readonly canaisLigados: number;
  /** As faltas do go-live que ainda não se tinham dito. */
  readonly goLive: readonly GoLiveDoCaso[];
  /** Os passos que falharam, pelo nome, sem repetição. */
  readonly falhas: readonly PassoDaActivacao[];
}

/** O catálogo do lote: lê pela aplicação, e não escreve (as escritas são do COM). */
class CatalogoQueSoLe implements CatalogoDoTenant {
  readonly #sql: CatalogoSql;

  constructor(cliente: ClienteSql) {
    this.#sql = new CatalogoSql(cliente);
  }

  produtos(tenantId: string) {
    return this.#sql.produtos(tenantId);
  }

  async publicar(): Promise<boolean> {
    throw new Error("o lote nao publica ofertas: e do COM");
  }

  async retirar(): Promise<boolean> {
    throw new Error("o lote nao retira ofertas: e do COM");
  }

  async renomear(): Promise<boolean> {
    throw new Error("o lote nao renomeia ofertas: e do COM");
  }
}

/**
 * Um cliente que corre cada consulta numa transacção curta da aplicação, sob o
 * `app.tenant_id` dado. Só para leituras: duas consultas não se vêem uma à outra
 * dentro de uma transacção.
 */
export function leituraDaApp(app: ConjuntoSql, tenantId: string): ClienteSql {
  return {
    async query<T = Record<string, unknown>>(texto: string, valores?: readonly unknown[]) {
      const ligacao = await app.connect();
      let estragada: Error | undefined;
      try {
        return await comTenant(ligacao, tenantId, () => ligacao.query<T>(texto, valores));
      } catch (erro) {
        estragada = erro instanceof Error ? erro : new Error("leitura da activacao falhou");
        throw erro;
      } finally {
        ligacao.release(estragada);
      }
    },
  };
}

export class CicloDaActivacao {
  readonly #o: OpcoesDoCicloDaActivacao;
  readonly #politica: PoliticaCompilada;
  #aCorrer: Promise<ResultadoDoCicloDaActivacao> | null = null;
  /** O que já se disse de cada caso, e quando. Vive no processo: um arranque volta a dizê-lo. */
  #ditas = new Map<string, { faltas: string; em: number }>();

  constructor(o: OpcoesDoCicloDaActivacao) {
    this.#o = o;
    this.#politica = o.politica ?? politicaCorrente();
  }

  /** Uma volta. Duas pedidas ao mesmo tempo são uma. */
  correr(): Promise<ResultadoDoCicloDaActivacao> {
    if (this.#aCorrer !== null) return this.#aCorrer;
    this.#aCorrer = this.#volta().finally(() => {
      this.#aCorrer = null;
    });
    return this.#aCorrer;
  }

  agendar(intervaloMs: number, aoTerminar: (r: ResultadoDoCicloDaActivacao) => void): () => void {
    if (!Number.isInteger(intervaloMs) || intervaloMs < 1_000) throw new RangeError("intervalo do ciclo abaixo de 1 s");
    const t = setInterval(() => {
      void this.correr().then(aoTerminar);
    }, intervaloMs);
    t.unref();
    return () => clearInterval(t);
  }

  async #volta(): Promise<ResultadoDoCicloDaActivacao> {
    const falhas = new Set<PassoDaActivacao>();
    const r = { catalogos: 0, testes: 0, activados: 0, recusadas: 0 };
    let canaisLigados = 0;
    const goLive: GoLiveDoCaso[] = [];
    const ditas = new Map<string, { faltas: string; em: number }>();
    const instante = (this.#o.relogio?.() ?? new Date()).getTime();
    let casos: { onboardingId: string; tenantId: string; fase: string }[] = [];
    try {
      const { rows } = await this.#o.lote.query<{ onboarding_id: string; tenant_id: string; fase: string }>(
        SQL_CASOS_DA_ACTIVACAO,
      );
      casos = rows.map((l) => ({ onboardingId: l.onboarding_id, tenantId: l.tenant_id, fase: l.fase }));
    } catch {
      falhas.add("listagem");
    }
    for (const caso of casos) {
      let passo: PassoDaActivacao = caso.fase === "aguarda_catalogo" ? "catalogo" : "teste";
      // Os contadores só sobem depois de a transacção do caso confirmar.
      const doCaso = { catalogos: 0, testes: 0, activados: 0, recusadas: 0 };
      let faltou: AvaliacaoDeGoLive | null = null;
      let semGates: readonly string[] = [];
      let semAtendimento: AvaliacaoDoAtendimento | null = null;
      let rebentou = false;
      try {
        await this.#noCaso(caso.tenantId, async (lote) => {
          const activacao = this.#activacao(
            lote,
            caso.tenantId,
            (a) => {
              faltou = a;
            },
            (a) => {
              semAtendimento = a;
            },
          );
          if (caso.fase === "aguarda_catalogo") {
            const { fase } = await activacao.fecharCatalogo(caso.onboardingId);
            if (fase !== "aguarda_catalogo") doCaso.catalogos = 1;
            return;
          }
          const teste = await this.#teste(lote, caso.tenantId).verify(caso.onboardingId);
          if (!teste.ok) return;
          doCaso.testes = 1;
          passo = "activacao";
          await lote.query("SAVEPOINT activar");
          try {
            if ((await activacao.activar(caso.onboardingId)) === "activo") doCaso.activados = 1;
          } catch (erro) {
            // Uma recusa não desfaz o teste: não se relança, para que a
            // transacção do caso confirme o que o `verify` gravou.
            if (!(erro instanceof ActivacaoRecusadaError)) {
              // Sem ligação este levanta, e a transacção inteira desfaz-se.
              await lote.query("ROLLBACK TO SAVEPOINT activar");
              rebentou = true;
              return;
            }
            doCaso.recusadas = 1;
            if (erro.motivo === "gates_em_falta") semGates = erro.emFalta;
          }
        });
        r.catalogos += doCaso.catalogos;
        r.testes += doCaso.testes;
        r.activados += doCaso.activados;
        r.recusadas += doCaso.recusadas;
        if (rebentou as boolean) falhas.add("activacao");
        const visto = faltou as AvaliacaoDeGoLive | null;
        const atendimento = semAtendimento as AvaliacaoDoAtendimento | null;
        const faltas = [
          ...new Set([
            ...semGates.map((g) => `gate_${g}`),
            ...(visto?.faltas.map(codigoDaFalta) ?? []),
            ...(atendimento?.faltas.map((f) => `atendimento_${f}`) ?? []),
            ...((rebentou as boolean) ? ["erro_ao_activar"] : []),
          ]),
        ];
        if (faltas.length > 0) {
          const recusada = (rebentou as boolean) || semGates.length > 0 || visto?.recusa === true || atendimento?.recusa === true;
          const agora = { faltas: faltas.join("."), em: instante };
          const antes = this.#ditas.get(caso.onboardingId);
          const repetir = antes?.faltas !== agora.faltas || instante - antes.em >= REPETIR_AS_FALTAS_MS;
          ditas.set(caso.onboardingId, repetir ? agora : antes);
          if (repetir) goLive.push({ tenantId: caso.tenantId, recusada, faltas });
        }
      } catch {
        falhas.add(passo);
      }
    }
    this.#ditas = ditas;
    try {
      canaisLigados = (await this.#o.lote.query(SQL_LIGAR_CANAIS_ESQUECIDOS)).rows.length;
    } catch {
      falhas.add("canais");
    }
    return { ...r, canaisLigados, goLive, falhas: [...falhas] };
  }

  #activacao(
    lote: ClienteSql,
    tenantId: string,
    aoFaltarGoLive: (a: AvaliacaoDeGoLive) => void,
    aoFaltarAtendimento: (a: AvaliacaoDoAtendimento) => void,
  ): Activacao {
    const leitura = leituraDaApp(this.#o.app, tenantId);
    const catalogo = new CatalogoMinimo({
      catalogo: new CatalogoQueSoLe(leitura),
      categoria: new CategoriaSql(leitura),
      politica: this.#politica,
      classificador: null,
      // A contagem não grava decisões; publicar e renomear não correm aqui.
      escritor: {
        gravar: async () => {
          throw new Error("o lote nao grava decisoes de screening de produto");
        },
      },
      leitor: new LeitorSql(leitura),
      ...(this.#o.minimo === undefined ? {} : { minimo: this.#o.minimo }),
    });
    return new Activacao({
      catalogo,
      gates: new GatesSql(lote),
      maquina: new MaquinaSql(lote),
      sinais: new SinaisSql(lote, this.#o.ambiente ?? "prod"),
      canais: new CanaisSql(lote),
      goLive: new GoLiveSql({ leitura, ambiente: this.#o.ambiente ?? "prod", mapa: this.#o.mapa }),
      aoFaltarGoLive,
      atendimento: gateDoAtendimento({
        naApp: (trabalho) => this.#naApp(trabalho),
        cofre: this.#o.atendimento ?? null,
        ambiente: this.#o.ambiente ?? "prod",
      }),
      aoFaltarAtendimento,
    });
  }

  #teste(lote: ClienteSql, tenantId: string): SmokeOwnerAssisted {
    const maquina = new MaquinaSql(lote);
    const leitura = leituraDaApp(this.#o.app, tenantId);
    return new SmokeOwnerAssisted({
      maquina,
      registo: new RegistoDoTesteSql(lote),
      observador: (this.#o.observador ?? ((l: ClienteSql) => new ObservadorSql(l)))(leitura),
      marcador: new MarcadorSql(lote),
      fila: this.#o.fila(maquina),
      gates: new GatesSql(lote),
      ...(this.#o.relogio === undefined ? {} : { relogio: this.#o.relogio }),
    });
  }

  /** Uma ligação da aplicação, só para este trabalho. */
  async #naApp<T>(trabalho: (bd: ClienteSql) => Promise<T>): Promise<T> {
    const ligacao = await this.#o.app.connect();
    let estragada: Error | undefined;
    try {
      return await trabalho(ligacao);
    } catch (erro) {
      estragada = erro instanceof Error ? erro : new Error("leitura do atendimento falhou");
      throw erro;
    } finally {
      ligacao.release(estragada);
    }
  }

  /** Uma transacção do `kamba_batch` sob o `app.tenant_id` do caso, numa ligação dedicada. */
  async #noCaso<T>(tenantId: string, trabalho: (lote: ClienteSql) => Promise<T>): Promise<T> {
    const ligacao = await this.#o.lote.connect();
    let estragada: Error | undefined;
    try {
      return await comTenant(ligacao, tenantId, () => trabalho(ligacao));
    } catch (erro) {
      estragada = erro instanceof Error ? erro : new Error("caso da activacao falhou");
      throw erro;
    } finally {
      ligacao.release(estragada);
    }
  }
}
