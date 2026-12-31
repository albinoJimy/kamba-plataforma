/**
 * A saga de provisioning: execução, *backoff*, escalada e compensação inversa
 * (KAM-091).
 *
 * A saga é dirigida por eventos (`tenant.approved`, ADR-009) e o consumidor é
 * idempotente por `event_id` (`events_consumed`, KAM-006) — essa parte é do
 * KAM-092 e não daqui. O que está aqui é a máquina de estados, e é ela que se
 * pode provar inteira sem Chatwoot e sem LiteLLM a correr:
 *
 * - **idempotência por passo** (critérios 1 e 4),
 * - **ordem inversa da compensação** (critério 3),
 * - ***backoff* sem retry infinito** (critério 5),
 * - **esperas que não gastam tentativa** (critério 6),
 * - **o WABA e o número do cliente nunca se apagam** (critério 7).
 *
 * ## O `attempt` lê-se da base e não de uma variável
 *
 * O `abrir` incrementa e devolve a linha; o `correr` decide pelo número que
 * veio de lá. Um contador em memória reiniciava com o processo, e a saga corre
 * num consumidor de fila que reinicia — três tentativas tornavam-se infinitas
 * sem que nada no código mudasse. É a mesma razão pela qual o
 * `onboarding/metricas.ts` recusa um contador em memória para a janela de sete
 * dias.
 */

import {
  ESPERA_DO_PASSO,
  PASSOS,
  AguardaEntradaError,
  type AccaoDeCompensacao,
  type ArmazemDePassos,
  type CanalDoCliente,
  type Caso,
  type ChaveDeLlm,
  type Entitlements,
  type InboxDeAtendimento,
  type LinhaDePasso,
  type Passo,
  type RegistoDoCaso,
} from "./contrato.ts";
import { executarNoCanalDoCliente, verificar } from "./compensacao.ts";
import { montarPassos, type DefinicaoDePasso, type Dependencias as DependenciasDosPassos } from "./passos.ts";
import {
  METRICA_COMPENSADO,
  METRICA_DURACAO,
  METRICA_ESCALADO,
  METRICA_FALHAS,
  METRICA_PRIMEIRA_TENTATIVA,
  Metricas,
  METRICAS,
} from "./metricas.ts";
import type { Logger } from "../logger/index.ts";
import { codigoDaBase } from "../logger/politica.ts";

/** O tecto de tentativas do critério 5. **Três, e não há quarta.** */
export const TENTATIVAS = 3;

/** A base do *backoff* exponencial, em milissegundos. */
export const BACKOFF_BASE_MS = 1_000;

/**
 * O atraso antes da tentativa `n` (1-based). Exponencial, **sem tecto próprio**.
 *
 * O tecto é o das **tentativas** (`TENTATIVAS`), não o do atraso: a função
 * cresce para sempre e nunca é chamada acima de `n = 3`. A nota dizia «com
 * tecto» e não havia nenhum — `atrasoDaTentativa(10)` dá 256 s.
 *
 * `n = 1` dá zero: a primeira tentativa não espera. Depois é
 * `base * 2^(n-2)` — 1 s antes da 2.ª e 2 s antes da 3.ª.
 *
 * Função pura e exportada **de propósito**: o critério 5 tem duas metades («1–3
 * com *backoff* exponencial» e «sem retry infinito») e são provas diferentes. A
 * primeira mede-se aqui, com números, sem relógio nem fila; a segunda mede-se
 * no `correr`, contando chamadas. Juntá-las num só teste obrigava a esperar
 * segundos reais para medir uma multiplicação.
 */
export function atrasoDaTentativa(n: number): number {
  if (n <= 1) return 0;
  return BACKOFF_BASE_MS * 2 ** (n - 2);
}

/** O que a saga devolve ao fim de uma passagem. */
export interface Desfecho {
  /**
   * `concluida`, `aguarda` ou `escalada`. **Não há `falhou`**, e havia.
   *
   * O `#correrPasso` não sai do ciclo por falha: repete até ao tecto e escala,
   * pelo que nenhum caminho produzia `"falhou"` — e o exemplo de uso do
   * `index.ts` disparava a compensação com `estado === "falhou"`, isto é, a
   * forma documentada de compensar **nunca** disparava. Quem escrevesse o
   * consumidor (KAM-092) a partir daquele exemplo não compensava nada.
   * Encontrado pela revisão adversarial. Quem compensa olha para `escalada`.
   *
   * `adiada` só sai com `umaTentativaPorPassagem`: o passo falhou, ainda tem
   * tentativas, e a próxima é noutra passagem (KAM-530).
   */
  readonly estado: "concluida" | "aguarda" | "escalada" | "adiada";
  /** O passo onde parou, ou `null` se terminou. */
  readonly passo: Passo | null;
  /**
   * Em que tentativa o passo que parou (ou concluiu) está.
   *
   * No caminho de sucesso era **fixo em 1** mesmo quando o passo precisara de
   * duas — um campo que mentia e que ninguém lia. Agora leva o número real.
   */
  readonly tentativa: number;
  /** `true` quando os sete passos passaram **todos à primeira tentativa**. */
  readonly primeiraTentativa: boolean;
}

export interface Dependencias extends DependenciasDosPassos {
  readonly armazem: ArmazemDePassos;
  readonly registoDoCaso: RegistoDoCaso;
  readonly log?: Logger;
  readonly metricas?: Metricas;
  /** Injectável para os ensaios não esperarem segundos reais. */
  readonly dormir?: (ms: number) => Promise<void>;
  /** O relógio da `saga_step_duration_ms`. Injectável para a duração ser medível. */
  readonly agora?: () => number;
  /**
   * Os sete passos. Por omissão, `montarPassos(dependencias)`.
   *
   * **Existe para o guarda do critério 7 ser medível**, e isso é a correcção de
   * um achado: o `verificar` do `#executar` era um **mutante sobrevivente**.
   * Apagá-lo deixava as quatro *suites* verdes, porque o único ramo que podia
   * executar uma acção proibida (`waba`/`phone_number`) volta a verificar
   * dentro do `executarNoCanalDoCliente` — e nenhum ensaio injectava uma acção
   * proibida na `compensar` de um passo, que é por onde um ticket futuro a
   * escreveria.
   *
   * Com esta costura, o ensaio escreve o defeito onde ele nasceria e corre a
   * saga. Um ponto de injecção que só os ensaios usam paga-se quando o que ele
   * torna medível é uma propriedade de negócio sem segunda chance.
   */
  readonly passos?: ReadonlyMap<Passo, DefinicaoDePasso>;
  /**
   * Os passos que esta saga corre, pela ordem. Por omissão, os sete.
   *
   * O lote corre os quatro de antes do Embedded Signup (KAM-530): dali em diante
   * o canal e a rota são do KAM-443, e o teste e a activação do KAM-442.
   */
  readonly ordem?: readonly Passo[];
  /**
   * Uma tentativa por passagem, e a espera entre elas é de quem chama. Sem isto
   * as três cabem em três segundos, e um Chatwoot a reiniciar escalava a loja.
   */
  readonly umaTentativaPorPassagem?: boolean;
}

/** A saga. */
export class Saga {
  readonly #d: Dependencias;
  readonly #passos: ReadonlyMap<Passo, DefinicaoDePasso>;
  readonly #m: Metricas;
  readonly #dormir: (ms: number) => Promise<void>;
  readonly #agora: () => number;

  constructor(dependencias: Dependencias) {
    this.#d = dependencias;
    this.#passos = dependencias.passos ?? montarPassos(dependencias);
    this.#m = dependencias.metricas ?? METRICAS;
    this.#dormir = dependencias.dormir ?? ((ms) => new Promise((r) => setTimeout(r, ms)));
    this.#agora = dependencias.agora ?? Date.now;
  }

  get metricas(): Metricas {
    return this.#m;
  }

  /**
   * Corre a saga do princípio, saltando o que já está `concluido`.
   *
   * **Saltar o `concluido` é a idempotência do critério 1**: entregar o
   * `tenant.approved` duas vezes corre isto duas vezes, e na segunda passagem
   * os sete passos já estão `concluido` — nenhum *ensure* é chamado e não há
   * segunda conta, segunda chave nem segundo canal. A contagem está presa num
   * ensaio que afirma sobre os contadores dos inventários.
   *
   * Pára no primeiro passo que não concluir, e devolve porquê. **Não compensa
   * por si**: quem decide compensar é quem lê o desfecho (o consumidor do
   * KAM-092), porque uma espera não é uma falha e a saga não sabe se o dono
   * ainda vai agir.
   */
  async correr(caso: Caso): Promise<Desfecho> {
    let primeiraTentativa = true;
    for (const nome of this.#d.ordem ?? PASSOS) {
      const jaFeito = await this.#d.armazem.passo(caso.onboardingId, nome);
      if (jaFeito?.status === "concluido") {
        if (jaFeito.attempt > 1) primeiraTentativa = false;
        continue;
      }
      if (jaFeito?.status === "escalado") {
        // **Terminal.** Um passo escalado não se volta a tentar sem
        // intervenção: se se tentasse, o «sem retry infinito» do critério 5
        // valia só até à próxima entrega do evento — e o evento entrega-se
        // *at-least-once*.
        return {
          estado: "escalada",
          passo: nome,
          tentativa: jaFeito.attempt,
          primeiraTentativa: false,
        };
      }

      const desfecho = await this.#correrPasso(caso, nome);
      if (desfecho.tentativa > 1) primeiraTentativa = false;
      if (desfecho.estado !== "concluida") {
        return { ...desfecho, primeiraTentativa: false };
      }
    }
    this.#m.contar(METRICA_PRIMEIRA_TENTATIVA, primeiraTentativa ? "sim" : "nao");
    return { estado: "concluida", passo: null, tentativa: 1, primeiraTentativa };
  }

  /**
   * Corre um passo, com as três tentativas e o *backoff* entre elas.
   *
   * A ordem das três coisas dentro do `try` é a janela do critério 4, e é
   * deliberada: o `ensure` fala com o mundo e **depois** o `marcarConcluido`
   * grava. Se o processo cair no meio, o recurso existe lá fora e a linha ficou
   * em `em_curso`/`falhado` — e a repetição encontra-o pela chave natural em
   * vez de criar um segundo. É o que o `tests/provisioning.crash.test.ts` mede,
   * falhando **exactamente** nessa janela e não noutro ponto.
   */
  async #correrPasso(caso: Caso, nome: Passo): Promise<Desfecho> {
    const definicao = this.#passos.get(nome);
    if (definicao === undefined) throw new Error(`passo sem definicao: ${nome}`);

    for (;;) {
      const linha = await this.#d.armazem.abrir(caso, nome);
      if (this.#d.umaTentativaPorPassagem !== true) await this.#dormir(atrasoDaTentativa(linha.attempt));
      const comecou = this.#agora();
      try {
        const externalId = await definicao.ensure(caso);
        await this.#d.armazem.marcarConcluido(caso.onboardingId, nome, externalId);
        // **A duração por passo, que o critério 9 pede.** A série existia no
        // `metricas.ts` e **ninguém a escrevia** — o `Metricas.medir` não era
        // chamado em sítio nenhum, e a `exposicao()` de uma saga completa não
        // tinha linha nenhuma de `saga_step_duration_ms`. Encontrado pela
        // revisão adversarial. Mede o passo inteiro menos o `backoff`: o que
        // interessa é quanto demorou o trabalho, não quanto se esperou.
        this.#m.medir(METRICA_DURACAO, nome, this.#agora() - comecou);
        return {
          estado: "concluida",
          passo: nome,
          tentativa: linha.attempt,
          primeiraTentativa: linha.attempt === 1,
        };
      } catch (erro) {
        if (erro instanceof AguardaEntradaError) {
          // **A espera não gasta tentativa, e é o critério 6.** O `marcarEspera`
          // põe o passo no estado de espera e **repõe o `attempt`**.
          //
          // A razão escrita aqui era **falsa**, e a revisão adversarial mediu-o:
          // dizia que «sem isso, três noites com o dono por agir escalavam o
          // caso», e não escalavam — este `catch` do `AguardaEntradaError` corre
          // **antes** do ramo da escalada, pelo que um passo em espera nunca
          // chega ao `marcarEscalado`, com `attempt` 1 ou 30.
          //
          // A reposicao importa pelo caso misto, e nao pelo numero de esperas: um
          // passo que **espera** e depois falha a serio (o passo 8 a passar de
          // `null` para `false`) tem de ter as tres tentativas inteiras. Sem a
          // reposicao, as esperas anteriores gastavam-lhe o tecto.
          await this.#d.armazem.marcarEspera(caso.onboardingId, nome, erro.espera);
          return {
            estado: "aguarda",
            passo: nome,
            tentativa: linha.attempt,
            primeiraTentativa: linha.attempt === 1,
          };
        }
        const codigo = codigoDoErro(erro);
        this.#m.contar(METRICA_FALHAS, nome);
        // Aos múltiplos: uma pessoa que mande repetir (KAM-530) dá outras três sem apagar as que falharam.
        if (linha.attempt % TENTATIVAS === 0) {
          // **O 3.º falhanço escala e não levanta.** Levantar fazia a fila
          // repetir o *job* — e o critério diz «sem retry infinito». O
          // `review_case` do KAM-089 não existe (ver o `contrato.ts`): grava-se
          // o estado terminal e conta-se a métrica, que é o alerta.
          await this.#d.armazem.marcarEscalado(caso.onboardingId, nome, codigo);
          this.#m.contar(METRICA_ESCALADO, nome);
          // **Só os campos da lista branca** (`docs/tecnica/08` §7.3, imposta
          // pelo `SoCampos` do *logger*): o passo vai no `outcome`, que é um
          // domínio fechado de sete valores, e o `attempt` não vai a sítio
          // nenhum — a coluna `provisioning_step.attempt` já o tem, e é lá que
          // ele pertence. O `error_code` leva o código opaco do `codigoDoErro`.
          this.#d.log?.excepcao(erro, codigo, {
            tenant_id: caso.tenantId,
            outcome: `saga_escalada_${nome}`,
          });
          return {
            estado: "escalada",
            passo: nome,
            tentativa: linha.attempt,
            primeiraTentativa: false,
          };
        }
        await this.#d.armazem.marcarFalhado(caso.onboardingId, nome, codigo);
        if (this.#d.umaTentativaPorPassagem === true) {
          return { estado: "adiada", passo: nome, tentativa: linha.attempt, primeiraTentativa: false };
        }
      }
    }
  }

  /**
   * Desfaz os passos `concluido` **em ordem inversa**. O critério 3.
   *
   * ## A lista vem da base, não de memória
   *
   * `passosDoCaso` lê o `provisioning_step`. Um processo que caia a meio da
   * saga deixa a lista escrita, e quem retomar compensa o que ficou sem ter
   * estado presente — é o que faz desta compensação uma operação **retomável**
   * e não uma limpeza de variáveis locais. É a mesma escolha que o
   * `onboarding/onboarding.ts::compensar` fez, e pela mesma razão.
   *
   * ## Só os `concluido`, e o filtro é **aqui**
   *
   * Um passo `falhado` pode ter deixado recurso lá fora (é a janela do critério
   * 4), e compensar por aí era adivinhar. Quem apanha esse caso é a
   * reconciliação nocturna, que olha para o mundo em vez de olhar para a nossa
   * tabela — e é por isso que o critério 3 pede as duas coisas na mesma frase:
   * «a compensação dos passos 3, 2, 1 em ordem inversa (só os `done`) **e** a
   * reconciliação nocturna seguinte reporta 0 órfãos».
   *
   * O filtro corre **nesta função** e não na consulta, e isso é a correcção de
   * um defeito que um ensaio de mutação encontrou: com a porta a devolver só os
   * `concluido`, a propriedade vivia no armazém, e mutar o `saga.ts` deixava o
   * ensaio verde — ele media o filtro do duplo e não o nosso código. A porta
   * devolve tudo; quem decide é este `filter`.
   *
   * ## Cada acção é tolerante à ausência, e uma falha pára as seguintes
   *
   * Pára, e isto é deliberado: a compensação é retomável porque a lista não se
   * esvazia, e insistir depois de um erro podia desfazer um recurso de que o
   * seguinte ainda precisa. Quem voltar lê o que ficou.
   */
  async compensar(caso: Caso, motivo: string): Promise<readonly AccaoDeCompensacao[]> {
    const todas = await this.#d.armazem.passosDoCaso(caso.onboardingId);
    const concluidos = todas.filter((l) => l.status === "concluido");
    const executadas: AccaoDeCompensacao[] = [];
    for (const linha of ordemInversa(concluidos)) {
      const definicao = this.#passos.get(linha.step);
      if (definicao === undefined) continue;
      const accoes = await definicao.compensar(caso, linha.external_id);
      try {
        for (const accao of accoes) {
          await this.#executar(accao, linha.step);
          executadas.push(accao);
          this.#m.contar(METRICA_COMPENSADO, accao.recurso);
        }
        await this.#d.armazem.marcarCompensado(caso.onboardingId, linha.step);
      } catch (erro) {
        // O `error_code` leva a classe do erro e o passo, e mais nada: uma
        // `SecretRef` ou um `external_id` numa linha de log era um identificador
        // fora da lista branca do `docs/tecnica/08` §7.3.
        // A forma é a do `onboarding/onboarding.ts::compensar`: o que varia vai
        // no `error_code` e o `outcome` é fixo. O `motivo` **não** entra — não
        // está na lista branca, e vem de quem chama, pelo que podia trazer
        // texto livre para uma linha de *log*.
        this.#d.log?.excepcao(erro, `compensacao_falhou_${linha.step}`, {
          tenant_id: caso.tenantId,
          outcome: "compensacao_falhou",
        });
        return executadas;
      }
    }
    return executadas;
  }

  /**
   * Executa uma acção de compensação, **depois de a verificar**.
   *
   * O `verificar` corre para **todas** as acções e não só para as do canal do
   * cliente, e é esse o ponto: o critério 7 é uma propriedade do conjunto, não
   * de um passo. Um `{tipo: "apagar", recurso: "phone_number"}` escrito na
   * compensação de qualquer passo levanta aqui.
   */
  async #executar(accao: AccaoDeCompensacao, passo: Passo): Promise<void> {
    verificar(accao, passo);
    switch (accao.recurso) {
      case "tenant":
        // **`marcar_cancelado`, nunca `apagar`**: «sem apagar histórico»
        // (`docs/tecnica/10` §5.2, passo 1).
        await this.#d.registoDoCaso.marcarCancelado(accao.ref);
        return;
      case "chave_llm":
        await this.#d.chaveDeLlm.revogar(accao.ref);
        return;
      case "conta_atendimento":
        // A conta é **nossa** (criada pela nossa chave da Platform API), e por
        // isso `apagar` é legítimo — ao contrário do WABA. Ver a nota do
        // `apagarContaDeAtendimento` no `passos.ts`: a operação não está no
        // `HandoffProvider` e entra por porta própria.
        await this.#d.apagarContaDeAtendimento(accao.ref);
        return;
      case "entitlement":
        await this.#d.entitlements.desactivar(accao.ref);
        return;
      case "inbox":
        await this.#d.inbox.desligar(accao.ref);
        return;
      case "rota_chr":
        // Pela porta da rota, que é quem escreve a linha de
        // `platform.tenant_channels` — e não pelo canal do cliente, que fala
        // com a Meta. Eram duas portas a dizer «remover rota» e só uma delas
        // mexe na nossa tabela.
        await this.#d.rota.remover(accao.ref);
        return;
      case "waba":
      case "phone_number":
        // O único caminho até ao canal do cliente, e ele verifica outra vez.
        await executarNoCanalDoCliente(this.#d.canalDoCliente, accao, passo);
        return;
      default:
        throw new Error(`recurso sem compensacao: ${accao.recurso}`);
    }
  }
}

/**
 * A lista ordenada pela **ordem inversa de `PASSOS`**.
 *
 * Ordena pelo índice em `PASSOS` e inverte — **não** confia na ordem em que a
 * base devolveu as linhas. Um `SELECT` sem `ORDER BY` não garante ordem
 * nenhuma, e a consulta deste módulo ordena; mas a compensação é o critério 3 e
 * depender da cláusula de uma consulta que vive noutro ficheiro era pôr a
 * propriedade fora do alcance deste ensaio. Pura e exportada para poder ser
 * medida sozinha, com as linhas embaralhadas à entrada.
 */
export function ordemInversa(linhas: readonly LinhaDePasso[]): readonly LinhaDePasso[] {
  const indice = (p: Passo): number => PASSOS.indexOf(p);
  return [...linhas].sort((a, b) => indice(b.step) - indice(a.step));
}

/**
 * A forma fechada de um `error_code`: identificador, 3 a 64 caracteres.
 *
 * `[A-Za-z]` à cabeça para aceitar o nome de uma classe (`ProvedorIndisponivelError`)
 * e o `snake_case` dos nossos `throw` (`teste_ponta_a_ponta_falhou`), e **nada
 * mais**: sem espaços, sem pontuação, sem chaves, sem hífenes. Um valor com hifenes,
 * um JWT, um corpo JSON e um número de telefone não casam.
 */
const FORMA_DO_CODIGO = /^[A-Za-z][A-Za-z0-9_]{2,63}$/;

/**
 * Lê o `name` de um erro sem confiar nele.
 *
 * O `name` é uma propriedade de instância **escrevível**, e pode ser um
 * *getter* que levanta — um erro reempacotado por um SDK ou atrás de um
 * `Proxy`. Com a leitura nua, `codigoDoErro` levantava **dentro do `catch`** do
 * `#correrPasso`, antes do `marcarFalhado`: o passo ficava `em_curso` com o
 * `attempt` já incrementado e sem estado terminal, a excepção subia, e o
 * consumidor de fila repetia o *job* — isto é, a única saída do tecto de três
 * tentativas que o critério 5 fecha. É a mesma defesa que o
 * `logger/index.ts` põe em volta de cada leitura.
 */
function nomeDoErro(erro: Error): string {
  try {
    const nome: unknown = erro.name;
    return typeof nome === "string" ? nome : "";
  } catch {
    return "";
  }
}

function mensagemDoErro(erro: Error): string {
  try {
    const m: unknown = erro.message;
    return typeof m === "string" ? m : "";
  } catch {
    return "";
  }
}

/**
 * O código de erro que vai para o `provisioning_step.error_code`.
 *
 * **Nada sai daqui sem casar a `FORMA_DO_CODIGO`**, e isso é a correcção de um
 * defeito que a revisão adversarial mediu com valores concretos. A primeira
 * versão devolvia `erro.name` **verbatim** quando não era `"Error"`:
 *
 *     const e = new Error("x");
 *     e.name = "VALOR-HOSTIL-DE-ENSAIO-NAO-E-SEGREDO";
 *     codigoDoErro(e)  // → a chave inteira
 *
 * E o `name` é escolhido por quem lança: um erro de SDK que lhe meta o corpo da
 * resposta põe o corpo na coluna. O *logger* estava salvo — a sua política
 * recusa um `error_code` fora de forma e retira-o da linha —, mas a coluna
 * **não tem validador nenhum**, e a DoD deste ticket diz «nada de chaves em
 * logs, *traces* ou `provisioning_step`». Era a terceira superfície, e era a
 * que caía.
 *
 * Agora a classe e a mensagem passam as duas pelo mesmo filtro, e o que não
 * casar é `erro_opaco`. Perde-se o detalhe de um erro com nome exótico; o
 * detalhe de um erro não vale uma chave numa tabela.
 */
export function codigoDoErro(erro: unknown): string {
  if (!(erro instanceof Error)) return "erro_nao_error";
  // O `pg` chama «error» a todos os da base: o SQLSTATE é que diz qual foi, e só tem algarismos e letras. O
  // algarismo separa-o dos do sistema, como o `EPIPE`.
  const estado = (erro as { code?: unknown }).code;
  if (typeof estado === "string" && /^(?=.*[0-9])[0-9A-Z]{5}$/.test(estado)) return `sql_${codigoDaBase(estado)}`;
  const nome = nomeDoErro(erro);
  if (nome !== "" && nome !== "Error" && FORMA_DO_CODIGO.test(nome)) return nome;
  // A mensagem só passa na mesma forma fechada — é como os nossos próprios
  // `throw` a escrevem (`teste_ponta_a_ponta_falhou`).
  const mensagem = mensagemDoErro(erro);
  return FORMA_DO_CODIGO.test(mensagem) ? mensagem : "erro_opaco";
}

export { ESPERA_DO_PASSO };
