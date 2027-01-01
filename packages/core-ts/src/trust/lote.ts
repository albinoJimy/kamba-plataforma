/**
 * As varreduras de Trust & Safety agendadas no processo de lote (KAM-200,
 * critério 2).
 *
 * ```text
 * nao_entrega     varrerNaoEntregas    pedidos pagos sem entrega há mais de N dias
 * vendas_por_marcar                    o caso `trust` das lojas que só têm vendas dessas (KAM-529)
 * fotos           varrerFotos          o mesmo phash noutro tenant (informativo)
 * encerramentos   fecharEncerramentos  o encerrado de quem não recorreu no prazo
 * mudancas_de_conta                    o caso `trust` de cada mudança de conta ou NIF,
 *                                      e um por loja das que o dono confirmou (KAM-504)
 * compradores_do_dono  varrerCompradoresDoDono  o comprador noutro tenant do mesmo dono (KAM-208)
 * pseudonimos     purgarPseudonimos    a retenção do pseudónimo sem tenant (KAM-208)
 * precos          varrerPrecos         o `avaliarPreco` sobre cada oferta publicada (KAM-209)
 * ```
 *
 * ## O interruptor do KAM-208
 *
 * A `compradores_do_dono` só corre com `correlacao: "ligada"` — o
 * `estadoDaCorrelacao` de `../identity/correlacao.ts`, que em `prod` nunca a dá
 * (decisão do fundador de 2026-11-21, D1). Desligada, **não corre nem audita**:
 * não houve corrida. A `pseudonimos` corre sempre, porque apaga.
 *
 * ## Uma corrida, uma linha no `audit_log`
 *
 * Cada varredura corre como `kamba_batch` (o papel auditado que atravessa
 * tenants) e deixa **uma** linha `batch.run` na cadeia da plataforma: o
 * `tenant_id` é nulo (`docs/auditoria.md`: o `batch.run` não tem tenant), o
 * `entity` é `ts_varredura`, o `entity_id` é o nome da varredura, e o
 * `payload_hash` é o SHA-256 de `<nome>:<sinais ou tenants>` — o dos preços
 * leva ainda as ofertas que não avaliou, pelo motivo,
 * `precos:<sinais>:sem_categoria:<n>:poucas_lojas:<m>`. As duas primeiras e a dos preços correm
 * **na mesma transacção** que a linha de auditoria: uma
 * corrida que não ficou registada não gravou sinais, e vice-versa. O
 * `fecharEncerramentos` não pode: cada encerramento é uma transição pela porta
 * do KAM-092, numa transacção sob o tenant dele, e a linha de auditoria vem
 * depois, com quantos fechou.
 *
 * ## Uma que falha não pára as outras
 *
 * Como no `CicloDaFila` (`../revisao/ciclo.ts`): cada varredura tem o seu
 * `try`, e o resultado diz quais falharam, **pelo nome**, nunca pela mensagem.
 */

import { comBatch } from "../tenant_guard/index.ts";
import type { ConjuntoSql } from "../revisao/sql.ts";
import type { EstadoDaCorrelacao } from "../identity/correlacao.ts";
import { purgarPseudonimos, varrerCompradoresDoDono, varrerFotos, varrerNaoEntregas } from "./efeito.ts";
import { varrerPrecos } from "./precos.ts";
import type { ContadoresDoTrust, MetricasDoTrust, Varredura } from "./metricas.ts";
import type { Origem } from "./contrato.ts";
import type { Passo, TipoDeSinal } from "./regras.ts";
import { POLITICA_DE_RISCO, type PoliticaDeRisco } from "./regras.ts";
import type { SinalGravado } from "./contrato.ts";
import type { ServicoDeTrust } from "./servico.ts";
import {
  RepositorioDeTrustSql,
  SQL_CONTAS_CONFIRMADAS_DO_CASO,
  SQL_CONTAS_CONFIRMADAS_SEM_CASO,
  CHAVE_DAS_VENDAS,
  SQL_MUDANCAS_DE_CONTA_SEM_CASO,
  SQL_VENDAS_POR_MARCAR_SEM_CASO,
  type ClienteSql,
} from "./sql.ts";

/** O actor das linhas de auditoria das varreduras: o processo, e não uma pessoa. */
export const ACTOR_DAS_VARREDURAS = "onboarding-lote";

/** A corrida de uma varredura no `audit_log`, na cadeia da plataforma. */
export const SQL_AUDITAR_VARREDURA = `
  SELECT platform.audit_append(
           NULL, 'system', $1, 'batch.run', 'ts_varredura', $2, NULL,
           sha256(convert_to($3, 'UTF8')))
`;

/** O motivo interno e a justificação da proposta de uma mudança de conta. Só para T&S. */
export const MOTIVO_DA_MUDANCA_DE_CONTA = "mudanca de conta de pagamento ou de NIF depois da activacao";
export const JUSTIFICACAO_DA_MUDANCA_DE_CONTA =
  "o destino do dinheiro de uma loja activa mudou; suspender ate a mudanca se confirmar e decisao do revisor";

export const JUSTIFICACAO_DA_CONTA_CONFIRMADA =
  "o dono confirmou a conta nova no WhatsApp dele; suspender e decisao do revisor, se a conta nao for da loja";

/** Um caso por loja em cada tantos dias (*proposta*). Os sinais de entretanto vão todos no seguinte. */
export const DIAS_ENTRE_CASOS_DAS_VENDAS = 30;
export const JUSTIFICACAO_DAS_VENDAS =
  "vendas pagas ha mais de sete dias que a loja nao deu por entregues; limitar e decisao do revisor, se os clientes nao receberam";

/** Uma mudança de conta que o dono confirmou, como a varredura a lê. */
interface ContaConfirmada {
  readonly id: string;
  readonly em: Date;
  readonly primeira: boolean;
}

/** As datas que o motivo escreve. O caso leva todas como evidência; o texto tem tecto na base. */
const DATAS_NO_MOTIVO = 20;

/** O motivo interno: quantas foram, quando, e se a loja não tinha antes onde receber transferências. Nunca a conta. */
export function motivoDaContaConfirmada(mudancas: readonly { readonly em: Date; readonly primeira: boolean }[]): string {
  const datas = mudancas
    .slice(-DATAS_NO_MOTIVO)
    .map((m) => `${m.em.toISOString().slice(0, 16).replace("T", " ")}${m.primeira ? " (sem conta antes)" : ""}`);
  const antes = mudancas.length > DATAS_NO_MOTIVO ? ", as ultimas" : "";
  return `mudancas de conta confirmadas pelo dono no WhatsApp: ${mudancas.length}${antes} (UTC): ${datas.join("; ")}`;
}

/**
 * Uma volta a cada hora: o prazo mais curto que estas regras medem é de dias (*proposta*). As mudanças de conta têm a
 * regra de 1 hora do fundador, e por isso vêem-se também ao ritmo da fila (`agendarContas`, KAM-661).
 */
export const INTERVALO_DO_TRUST_POR_OMISSAO_MS = 3_600_000;

export interface ResultadoDoCicloDoTrust {
  /** Quantos sinais (ou encerramentos) cada varredura que correu produziu. */
  readonly feitas: Readonly<Partial<Record<Varredura, number>>>;
  /** As que falharam, pelo nome. */
  readonly falhas: readonly Varredura[];
  /**
   * As ofertas publicadas que a varredura dos preços contou e não avaliou
   * (KAM-209), e que o `ts_ofertas_nao_avaliadas{motivo}` expõe. Ausente se ela
   * falhou.
   */
  readonly naoAvaliadas?: { readonly semCategoria: number; readonly poucasLojas: number };
}

export interface OpcoesDoCicloDoTrust {
  /** O conjunto de ligações do `kamba_batch`. */
  readonly lote: ConjuntoSql;
  /** O serviço do lado do lote: com o estado dos tenants, para fechar encerramentos. */
  readonly servico: ServicoDeTrust;
  readonly metricas: MetricasDoTrust;
  readonly politica?: PoliticaDeRisco;
  readonly relogio?: () => Date;
  /**
   * O interruptor da correlação entre tenants (KAM-208, D1). **Por omissão,
   * `desligada`**: quem monta o ciclo lê-o do ambiente com o
   * `estadoDaCorrelacao`, que em `prod` nunca dá `ligada`.
   */
  readonly correlacao?: EstadoDaCorrelacao;
}

/** Contadores que guardam e só contam quando a transacção confirma. */
class ContadoresAdiados implements ContadoresDoTrust {
  readonly #sinais: TipoDeSinal[] = [];
  readonly #sancoes: (readonly [Passo, Origem])[] = [];

  sinal(tipo: TipoDeSinal): void {
    this.#sinais.push(tipo);
  }

  sancao(passo: Passo, origem: Origem): void {
    this.#sancoes.push([passo, origem]);
  }

  despejar(em: ContadoresDoTrust): void {
    for (const t of this.#sinais) em.sinal(t);
    for (const [p, o] of this.#sancoes) em.sancao(p, o);
  }
}

export class CicloDoTrust {
  readonly #o: OpcoesDoCicloDoTrust;
  #aCorrer: Promise<ResultadoDoCicloDoTrust> | null = null;
  #contasACorrer: Promise<number> | null = null;

  constructor(o: OpcoesDoCicloDoTrust) {
    this.#o = o;
  }

  /** Uma volta. Duas pedidas ao mesmo tempo são uma. */
  correr(): Promise<ResultadoDoCicloDoTrust> {
    if (this.#aCorrer !== null) return this.#aCorrer;
    this.#aCorrer = this.#volta().finally(() => {
      this.#aCorrer = null;
    });
    return this.#aCorrer;
  }

  /**
   * Só as mudanças de conta, para correr de minuto a minuto (KAM-661): até o caso existir, ninguém é avisado, e com a volta
   * de hora a hora o alerta «ligar já» chegava até uma hora depois. `null` se não havia nada a fazer: uma volta vazia não
   * escreve na auditoria, que com uma linha por minuto deixava de se ler.
   */
  async verContas(): Promise<ResultadoDoCicloDoTrust | null> {
    try {
      const n = await this.#contas(false);
      if (n === 0) return null;
      this.#o.metricas.varredura("mudancas_de_conta", "concluida");
      return { feitas: { mudancas_de_conta: n }, falhas: [] };
    } catch {
      this.#o.metricas.varredura("mudancas_de_conta", "falhou");
      return { feitas: {}, falhas: ["mudancas_de_conta"] };
    }
  }

  /** Uma de cada vez: a volta de hora a hora e a de cada minuto não correm a escada duas vezes sobre o mesmo sinal. */
  async #contas(auditarVazia: boolean): Promise<number> {
    while (this.#contasACorrer !== null) await this.#contasACorrer.catch(() => undefined);
    this.#contasACorrer = this.#mudancasDeConta(auditarVazia).finally(() => {
      this.#contasACorrer = null;
    });
    return this.#contasACorrer;
  }

  agendarContas(intervaloMs: number, aoTerminar: (r: ResultadoDoCicloDoTrust) => void): () => void {
    if (!Number.isInteger(intervaloMs) || intervaloMs < 1_000) throw new RangeError("intervalo do ciclo abaixo de 1 s");
    let emCurso = false;
    const t = setInterval(() => {
      // Uma volta lenta não faz fila atrás de si.
      if (emCurso) return;
      emCurso = true;
      void this.verContas().then((r) => {
        emCurso = false;
        if (r !== null) aoTerminar(r);
      });
    }, intervaloMs);
    t.unref();
    return () => clearInterval(t);
  }

  agendar(intervaloMs: number, aoTerminar: (r: ResultadoDoCicloDoTrust) => void): () => void {
    if (!Number.isInteger(intervaloMs) || intervaloMs < 1_000) throw new RangeError("intervalo do ciclo abaixo de 1 s");
    const t = setInterval(() => {
      void this.correr().then(aoTerminar);
    }, intervaloMs);
    t.unref();
    return () => clearInterval(t);
  }

  async #volta(): Promise<ResultadoDoCicloDoTrust> {
    const feitas: Partial<Record<Varredura, number>> = {};
    const falhas: Varredura[] = [];
    let naoAvaliadas: { readonly semCategoria: number; readonly poucasLojas: number } | undefined;
    const opcoes = (contadores: ContadoresDoTrust) => ({
      politica: this.#o.politica ?? POLITICA_DE_RISCO,
      contadores,
      ...(this.#o.relogio === undefined ? {} : { relogio: this.#o.relogio }),
    });
    const passos: readonly (readonly [Varredura, () => Promise<number>])[] = [
      ["nao_entrega", () => this.#numaTransaccao("nao_entrega", (bd, c) => varrerNaoEntregas(bd, opcoes(c)))],
      ["vendas_por_marcar", () => this.#vendasPorMarcar()],
      ["fotos", () => this.#numaTransaccao("fotos", (bd, c) => varrerFotos(bd, opcoes(c)))],
      ["encerramentos", () => this.#encerramentos()],
      ["mudancas_de_conta", () => this.#contas(true)],
      // KAM-208: a purga corre sempre; a comparação, só com o interruptor ligado.
      ["pseudonimos", () => this.#numaTransaccao("pseudonimos", (bd) => purgarPseudonimos(bd, opcoes(new ContadoresAdiados())))],
      ...(this.#o.correlacao === "ligada"
        ? [
            [
              "compradores_do_dono",
              () => this.#numaTransaccao("compradores_do_dono", (bd, c) => varrerCompradoresDoDono(bd, opcoes(c))),
            ] as const,
          ]
        : []),
      [
        "precos",
        () =>
          this.#numaTransaccao(
            "precos",
            async (bd, c) => {
              const r = await varrerPrecos(bd, opcoes(c));
              naoAvaliadas = { semCategoria: r.semCategoria, poucasLojas: r.poucasLojas };
              return r.sinais;
            },
            (n) =>
              `precos:${n}:sem_categoria:${naoAvaliadas?.semCategoria ?? 0}:poucas_lojas:${naoAvaliadas?.poucasLojas ?? 0}`,
          ),
      ],
    ];
    for (const [nome, passo] of passos) {
      try {
        feitas[nome] = await passo();
        this.#o.metricas.varredura(nome, "concluida");
      } catch {
        falhas.push(nome);
        this.#o.metricas.varredura(nome, "falhou");
      }
    }
    if (falhas.includes("precos") || naoAvaliadas === undefined) return { feitas, falhas };
    // Depois do `COMMIT` da varredura, como os contadores: uma volta desfeita
    // não muda o que o `/metrics` diz.
    this.#o.metricas.ofertasNaoAvaliadas("sem_categoria", naoAvaliadas.semCategoria);
    this.#o.metricas.ofertasNaoAvaliadas("poucas_lojas", naoAvaliadas.poucasLojas);
    return { feitas, falhas, naoAvaliadas };
  }

  /**
   * A varredura e a sua linha de auditoria, na mesma transacção, numa ligação
   * dedicada. **Os contadores só contam depois do `COMMIT`**: uma corrida
   * desfeita não grava os sinais, e contá-los era contá-los outra vez na volta
   * seguinte (achado 5 da revisão adversarial).
   */
  async #numaTransaccao(
    nome: Varredura,
    varrer: (bd: ClienteSql, contadores: ContadoresDoTrust) => Promise<number>,
    payload: (n: number) => string = (n) => `${nome}:${n}`,
  ): Promise<number> {
    const ligacao = await this.#o.lote.connect();
    const adiados = new ContadoresAdiados();
    let estragada: Error | undefined;
    try {
      const n = await comBatch(ligacao, `ts_varredura_${nome}`, async () => {
        const n = await varrer(ligacao, adiados);
        await ligacao.query(SQL_AUDITAR_VARREDURA, [ACTOR_DAS_VARREDURAS, nome, payload(n)]);
        return n;
      });
      adiados.despejar(this.#o.metricas);
      return n;
    } catch (erro) {
      estragada = erro instanceof Error ? erro : new Error("varredura de trust falhou");
      throw erro;
    } finally {
      ligacao.release(estragada);
    }
  }

  /**
   * As lojas que só têm vendas por dar por entregues, quando elas somam o que as limitava: um caso para uma pessoa ver,
   * que propõe a `limitacao` (decisão do fundador de 2026-12-27, KAM-529). A escada, sozinha, parou no `aviso`.
   */
  async #vendasPorMarcar(): Promise<number> {
    const p = this.#o.politica ?? POLITICA_DE_RISCO;
    const agora = (this.#o.relogio ?? (() => new Date()))();
    const valores = [agora, p.pesos.nao_entrega, p.meiaVidaDias, p.limiarDaLimitacao, DIAS_ENTRE_CASOS_DAS_VENDAS];
    let n = 0;
    let primeiraFalha: unknown;
    for (const l of (await this.#o.lote.query(SQL_VENDAS_POR_MARCAR_SEM_CASO, valores)).rows) {
      const sinais = (l["sinais"] as readonly unknown[]).map(String);
      try {
        const r = await this.#o.servico.proporSancao({
          tenantId: String(l["tenant_id"]),
          passo: "limitacao",
          motivoInterno: `vendas pagas que a loja nao deu por entregues: ${sinais.length}`,
          sinais,
          justificacaoDoSalto: JUSTIFICACAO_DAS_VENDAS,
          // A mais antiga por ver: duas voltas ao mesmo tempo pedem o mesmo caso.
          chave: `${CHAVE_DAS_VENDAS}${sinais[0]!}`,
          soParaVer: true,
        });
        if (r.estado !== "nao_elegivel" && r.estado !== "ja_decidido" && r.estado !== "ja_lido" && !r.repetido) n++;
      } catch (erro) {
        primeiraFalha ??= erro;
      }
    }
    await this.#o.lote.query(SQL_AUDITAR_VARREDURA, [ACTOR_DAS_VARREDURAS, "vendas_por_marcar", `vendas_por_marcar:${n}`]);
    if (primeiraFalha !== undefined) throw primeiraFalha;
    return n;
  }

  /**
   * Um caso `trust` para cada `mudanca_de_conta` sem caso, e a escada
   * automática sobre o sinal (o *trigger* grava-o sem a correr). A proposta é a
   * `suspensao`, com a justificação do salto escrita: o dinheiro de uma loja
   * activa passou a ir para outro sítio, e a **suspensão** é de um revisor
   * (*proposta*). A escada automática corre sobre este sinal como sobre
   * qualquer outro, com os pesos da `POLITICA_DE_RISCO` do KAM-097: sem outros
   * sinais, a segunda mudança no mesmo dia dá o `aviso` e a terceira a
   * `limitacao`, porque o risco decai logo e arredonda para baixo (uma dá 29, e
   * não 30). É a política, *proposta*, e calibra-se com ela.
   *
   * **As que o dono confirmou são outras** (KAM-504, decisão do fundador de
   * 2026-12-27): ver `#contasConfirmadas`.
   */
  async #mudancasDeConta(auditarVazia: boolean): Promise<number> {
    let n = 0;
    let primeiraFalha: unknown;
    for (const l of (await this.#o.lote.query(SQL_MUDANCAS_DE_CONTA_SEM_CASO)).rows) {
      // Um sinal que falha não tapa os seguintes (achado 6 da revisão
      // adversarial): a volta tenta-os todos, audita, e só depois se diz falhada.
      try {
        const sinal: SinalGravado = {
          id: String(l["id"]),
          tenantId: String(l["tenant_id"]),
          tipo: "mudanca_de_conta",
          severidade: "alta",
          refEvento: String(l["ref_evento"]),
          detalhe: {},
          ocorridoEm: l["ocorrido_em"] instanceof Date ? l["ocorrido_em"] : new Date(String(l["ocorrido_em"])),
        };
        await this.#o.servico.avaliarEscada(sinal.tenantId, sinal);
        const r = await this.#o.servico.proporSancao({
          tenantId: sinal.tenantId,
          passo: "suspensao",
          motivoInterno: MOTIVO_DA_MUDANCA_DE_CONTA,
          sinais: [sinal.id],
          justificacaoDoSalto: JUSTIFICACAO_DA_MUDANCA_DE_CONTA,
          chave: `conta.${sinal.id}`,
        });
        if (r.estado !== "nao_elegivel" && !r.repetido) {
          n++;
          // O sinal nasceu no *trigger*, fora do serviço: conta-se aqui, uma vez,
          // quando o caso dele abre (achado 6 da segunda revisão).
          this.#o.metricas.sinal("mudanca_de_conta");
        }
      } catch (erro) {
        primeiraFalha ??= erro;
      }
    }
    try {
      n += await this.#contasConfirmadas();
    } catch (erro) {
      primeiraFalha ??= erro;
    }
    if (n > 0 || auditarVazia) {
      await this.#o.lote.query(SQL_AUDITAR_VARREDURA, [ACTOR_DAS_VARREDURAS, "mudancas_de_conta", `mudancas_de_conta:${n}`]);
    }
    if (primeiraFalha !== undefined) throw primeiraFalha;
    return n;
  }

  /**
   * As mudanças que o dono confirmou no WhatsApp, com o mesmo dono há 30 dias:
   * um caso por loja, para uma pessoa ver, e **nenhum passo automático**. A
   * escada não corre, e o sinal pesa zero e é de severidade baixa: não soma ao
   * risco dos outros nem desce o nível de confiança. Quem decide se um sinal é
   * destes é a base (`ts_mudanca_de_conta`, revisão `0156`), e não este código.
   *
   * O caso continua a propor a `suspensao`: rejeitá-lo suspende a loja, como nas
   * outras. Devolve quantos casos novos abriu.
   */
  async #contasConfirmadas(): Promise<number> {
    const porLoja = new Map<string, { caso: string | null; novas: ContaConfirmada[] }>();
    for (const l of (await this.#o.lote.query(SQL_CONTAS_CONFIRMADAS_SEM_CASO)).rows) {
      const tenantId = String(l["tenant_id"]);
      const loja = porLoja.get(tenantId) ?? { caso: l["caso"] === null ? null : String(l["caso"]), novas: [] };
      loja.novas.push(contaDaLinha(l));
      porLoja.set(tenantId, loja);
    }
    let n = 0;
    let primeiraFalha: unknown;
    for (const [tenantId, { caso, novas }] of porLoja) {
      try {
        const juntas =
          caso === null ? [] : (await this.#o.lote.query(SQL_CONTAS_CONFIRMADAS_DO_CASO, [tenantId, caso])).rows.map(contaDaLinha);
        const todas = [...juntas, ...novas];
        const r = await this.#o.servico.proporSancao({
          tenantId,
          passo: "suspensao",
          motivoInterno: motivoDaContaConfirmada(todas),
          sinais: todas.map((m) => m.id),
          justificacaoDoSalto: JUSTIFICACAO_DA_CONTA_CONFIRMADA,
          // A mais antiga por ver: duas voltas ao mesmo tempo pedem o mesmo caso.
          chave: caso === null ? `conta_confirmada.${novas[0]!.id}` : caso.slice(caso.indexOf(":") + 1),
          soParaVer: true,
        });
        // Aberto ou decidido entretanto: ficam por ver, e a volta seguinte abre outro.
        if (r.estado === "nao_elegivel" || r.estado === "ja_decidido" || r.estado === "ja_lido") continue;
        if (!r.repetido) n++;
        for (const _ of novas) this.#o.metricas.sinal("mudanca_de_conta_confirmada");
      } catch (erro) {
        primeiraFalha ??= erro;
      }
    }
    if (primeiraFalha !== undefined) throw primeiraFalha;
    return n;
  }

  async #encerramentos(): Promise<number> {
    const repositorio = new RepositorioDeTrustSql(this.#o.lote, "lote");
    const n = await this.#o.servico.fecharEncerramentos((ate) => repositorio.encerramentosPorFechar(ate));
    await this.#o.lote.query(SQL_AUDITAR_VARREDURA, [ACTOR_DAS_VARREDURAS, "encerramentos", `encerramentos:${n}`]);
    return n;
  }
}

function contaDaLinha(l: Readonly<Record<string, unknown>>): ContaConfirmada {
  const em = l["ocorrido_em"];
  return { id: String(l["id"]), em: em instanceof Date ? em : new Date(String(em)), primeira: l["primeira"] === true };
}
