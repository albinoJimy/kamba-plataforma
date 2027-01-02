/**
 * As portas de entrada da fila (KAM-089): as que o KAM-087, o KAM-088 e o
 * KAM-093 deixaram com este ticket como credor, cada uma cumprida aqui sobre o
 * `ServicoDeRevisao`.
 *
 * ```text
 * kyc/contrato.ts       FilaDeRevisao.enviar(onboardingId, score, marcas, recomendacao)
 * kyc/contrato.ts       AprovacaoDoKyc.aprovar(onboardingId, tenantId) — o k1_ok pela base (KAM-092)
 * guia/contrato.ts      FilaDeRevisao.abrir(onboardingId, "es_falhado", motivo)
 * screening/motor.ts    EscritorDeDecisoes.gravar(linha) — uma `condicional` abre caso
 * screening (credor)    DecisaoHumanaDeScreening — a linha `origem = 'humano'`
 * ```
 *
 * **Uma chave por porta**, e é o que faz a reentrega idempotente (critério 9):
 * o KYC abre `kyc_k1` (um caso de K1 por onboarding — o motivo concreto vai no
 * motivo interno, e um segundo envio depois de um `pedir_info` cai no mesmo
 * caso, que continua aberto); o guia abre `es_falhado` com o motivo da falha
 * no interno (a chave do guia é `(onboardingId, tipo)`); o screening abre uma
 * chave por **conteúdo** decidido.
 */

import type {
  AprovacaoDoKyc,
  FilaDeRevisao as FilaDoKyc,
  Marca,
  Recomendacao as RecomendacaoDoKyc,
  RepositorioDeVerificacoes,
} from "../kyc/contrato.ts";
import { REGRAS_DURAS } from "../kyc/contrato.ts";
import type { FilaDeRevisao as FilaDoGuia, MotivoDeFalha } from "../guia/contrato.ts";
import type { EscritorDeDecisoes, LinhaDeDecisao } from "../screening/motor.ts";
import type {
  ChaveDeScreening,
  DecisaoHumanaDeScreening,
  OnboardingsDaRevisao,
  Recomendacao,
} from "./contrato.ts";
import { PRIORIDADES } from "./contrato.ts";
import { SQL_APROVAVEIS, type ClienteSql } from "./sql.ts";
import type { ResultadoDaAbertura, ServicoDeRevisao } from "./servico.ts";

/** O *score* a partir do qual um caso de KYC sem regra dura é risco alto. *Proposta*. */
export const SCORE_DE_RISCO_ALTO = 60;

/** A fila não aceitou o caso: o onboarding não está numa fase elegível. Falha fechada. */
export class CasoNaoElegivelError extends Error {
  override readonly name = "CasoNaoElegivelError";
  constructor(fase: string | null) {
    super(`caso nao elegivel para a fila (fase ${fase ?? "desconhecida"})`);
  }
}

/**
 * Um caso decidido não se reabre pela mesma chave, e uma porta que não o sabe
 * julgava ter um humano a olhar. O KYC não deve voltar a mandar depois de uma
 * decisão (a fase já não é `kyc_pendente`): se manda, falha fechado.
 */
export class CasoJaDecididoError extends Error {
  override readonly name = "CasoJaDecididoError";
  constructor() {
    super("ja existe um caso decidido com esta chave");
  }
}

function exigirAberto(r: ResultadoDaAbertura): void {
  if (r.estado === "nao_elegivel") throw new CasoNaoElegivelError(r.fase);
  if (r.estado === "ja_decidido") throw new CasoJaDecididoError();
}

const RECOMENDACAO_DO_KYC: Readonly<Record<RecomendacaoDoKyc, Recomendacao>> = {
  aprovar: "aprovar",
  pedir_documentos: "pedir_info",
  investigar: "investigar",
};

/** A prioridade de um caso de KYC: regra dura 1, *score* alto 2, o resto 5. A entidade dar outro nome vale uma regra dura (KAM-696). */
export function prioridadeDoKyc(marcas: readonly Marca[], score: number): number {
  if (marcas.some((m) => m === "fonte_divergente" || (REGRAS_DURAS as readonly string[]).includes(m))) return PRIORIDADES.regraDura;
  if (score >= SCORE_DE_RISCO_ALTO) return PRIORIDADES.scoreAlto;
  return PRIORIDADES.normal;
}

/** A porta do KYC (`../kyc/contrato.ts`), cumprida. */
export function filaDoKyc(
  servico: ServicoDeRevisao,
  onboardings: OnboardingsDaRevisao,
  verificacoes: Pick<RepositorioDeVerificacoes, "doCaso">,
): FilaDoKyc {
  return {
    async enviar(p) {
      const o = await onboardings.porId(p.onboardingId);
      if (o === null) throw new CasoNaoElegivelError(null);
      const evidencias = (await verificacoes.doCaso(p.onboardingId)).map((v) => ({ tipo: "kyc_check", ref: v.id }));
      exigirAberto(
        await servico.abrir({
          tipo: "kyc",
          tenantId: o.tenantId,
          onboardingId: p.onboardingId,
          motivoCodigo: "kyc_k1",
          motivoInterno: `marcas=${[...p.marcas].sort().join(",")};score=${p.score};recomendacao=${p.recomendacao}`,
          // O público é genérico para fraude e específico só para o
          // corrigível, como no KYC: o alvará expirado sozinho diz-se.
          motivoPublico:
            p.marcas.length > 0 && p.marcas.every((m) => m === "alvara_expirado")
              ? "documento_expirado"
              : "nao_foi_possivel_validar",
          evidencias,
          recomendacao: RECOMENDACAO_DO_KYC[p.recomendacao],
          prioridade: prioridadeDoKyc(p.marcas, p.score),
        }),
      );
    },
  };
}

/** O `actor` que a porta regista para uma aprovação do KYC automático. */
export const ACTOR_DO_KYC = "kyc:k1_ok";

/**
 * A porta da aprovação do KYC (`../kyc/contrato.ts`, `AprovacaoDoKyc`), cumprida
 * (KAM-092): o `k1_ok` aprova pela porta da base, e uma aprovação **sem
 * intervenção humana** — nenhum caso de revisão do onboarding que não seja de
 * `auditoria`, a mesma pergunta do `tenant.approved` — passa à amostragem do
 * KAM-089 pelo `amostrar` dado, que é o gancho
 * `CicloDaFila.aprovacaoAutomatica`.
 *
 * **A amostragem corre depois da aprovação confirmada**, e não dentro dela: o
 * caso `auditoria` é da fila, noutra transacção. Uma falha dela sobe a quem
 * chamou com a aprovação já feita, e o `decidir` seguinte já não chega aqui
 * (`fora_de_fase`) — essa aprovação fica fora da amostra. O custo, dito: a taxa
 * de falsos aprovados mede sobre uma amostra a que falta essa aprovação.
 *
 * Com o agregador por preencher, devolve o que falta e não escreve nada: quem
 * aprova quando a última condição chegar é o `varrerAprovacoes`.
 */
export function aprovacaoDoKyc(
  onboardings: Pick<OnboardingsDaRevisao, "aprovar">,
  amostrar: (onboardingId: string, tenantId: string) => Promise<ResultadoDaAbertura | null>,
): AprovacaoDoKyc {
  return {
    async aprovar(onboardingId, tenantId) {
      const r = await onboardings.aprovar(onboardingId, "aprovar", ACTOR_DO_KYC);
      if (r.estado === "em_falta") return r;
      const amostra = r.intervencaoHumana ? null : await amostrar(onboardingId, tenantId);
      return { estado: "aprovado", amostrado: amostra !== null && amostra.estado !== "nao_elegivel" };
    },
  };
}

/** O `actor` das aprovações do varrimento. */
export const ACTOR_DO_VARRIMENTO = "lote:varrimento";

/** Uma volta do varrimento acabou com aprovações por fazer. Só conta; os casos ficam para a seguinte. */
export class VarrimentoComFalhasError extends Error {
  override readonly name = "VarrimentoComFalhasError";
  readonly aprovados: number;
  readonly falhados: number;

  constructor(aprovados: number, falhados: number) {
    super(`varrimento de aprovacoes: ${aprovados} aprovado(s), ${falhados} por aprovar com erro`);
    this.aprovados = aprovados;
    this.falhados = falhados;
  }
}

/**
 * **O varrimento das aprovações** (KAM-201, achado 1 da revisão adversarial):
 * aprova os onboardings que já podem ser aprovados e não o foram, pela mesma
 * porta (`aprovar`), e passa ao `amostrar` os que saem sem intervenção humana.
 *
 * Existe porque a última condição do agregador nem sempre chega por quem chama
 * a porta: o aceite contratual vem depois do KYC e o escritor dele não a
 * chama; e um `k1_ok` ao lado de uma categoria condicional por decidir deixa a
 * fase em `kyc_pendente`, que a aprovação da categoria não desbloqueia. Sem
 * isto, esses onboardings ficavam parados para sempre.
 *
 * Os candidatos são os do `SQL_APROVAVEIS`; a porta volta a perguntar tudo
 * dentro da sua transacção, e um candidato que entretanto deixou de o ser
 * devolve `em_falta` e não conta. Um erro num não pára os outros: no fim, a
 * volta lança `VarrimentoComFalhasError`, e o ciclo di-lo pelo nome do passo.
 * Devolve quantos aprovou.
 */
export async function varrerAprovacoes(o: {
  readonly cliente: ClienteSql;
  readonly onboardings: Pick<OnboardingsDaRevisao, "aprovar">;
  readonly amostrar: (onboardingId: string, tenantId: string) => Promise<ResultadoDaAbertura | null>;
  readonly limite: number;
}): Promise<number> {
  const candidatos = (await o.cliente.query<{ id: string; tenant_id: string }>(SQL_APROVAVEIS, [o.limite])).rows;
  let aprovados = 0;
  let falhados = 0;
  for (const c of candidatos) {
    try {
      const r = await o.onboardings.aprovar(c.id, "aprovar", ACTOR_DO_VARRIMENTO);
      if (r.estado === "em_falta") continue;
      aprovados++;
      if (!r.intervencaoHumana) await o.amostrar(c.id, c.tenant_id);
    } catch {
      falhados++;
    }
  }
  if (falhados > 0) throw new VarrimentoComFalhasError(aprovados, falhados);
  return aprovados;
}

/** Quantas falhas de ES decididas se encadeiam antes de desistir. */
const FALHAS_DE_ES_MAXIMAS = 20;

/**
 * A porta do guia do Embedded Signup (`../guia/contrato.ts`), cumprida.
 *
 * O guia abre **um** caso pendente por onboarding. Depois de a revisão o
 * decidir, o guia desprende o número; uma falha nova é um caso novo, com a chave
 * `es_falhado:<oito primeiros do caso anterior>` — senão a segunda falha caía no
 * caso já decidido e ninguém a via.
 */
export function filaDoGuia(servico: ServicoDeRevisao, onboardings: OnboardingsDaRevisao): FilaDoGuia {
  return {
    async abrir(onboardingId: string, tipo: "es_falhado", motivo: MotivoDeFalha) {
      const o = await onboardings.porId(onboardingId);
      if (o === null) throw new CasoNaoElegivelError(null);
      let motivoCodigo = "es_falhado";
      for (let i = 0; i < FALHAS_DE_ES_MAXIMAS; i++) {
        const r = await servico.abrir({
          tipo,
          tenantId: o.tenantId,
          onboardingId,
          motivoCodigo,
          motivoInterno: `motivo=${motivo}`,
          motivoPublico: "nao_foi_possivel_validar",
          evidencias: [{ tipo: "onboarding_case", ref: onboardingId }],
          recomendacao: "investigar",
          prioridade: PRIORIDADES.normal,
        });
        if (r.estado !== "ja_decidido") return exigirAberto(r);
        motivoCodigo = `es_falhado:${r.caso.id.slice(0, 8)}`;
      }
      throw new CasoJaDecididoError();
    },
  };
}

function hex(bytes: Uint8Array): string {
  return Buffer.from(bytes).toString("hex");
}

/**
 * Um `EscritorDeDecisoes` que grava e, numa `condicional` que não seja humana,
 * abre o caso: `categoria` para a categoria declarada, `catalogo` para um
 * produto. A `bloqueada` não abre caso — rejeita com motivo (§4.1, passo 4) e o
 * dono tem o recurso.
 *
 * **As `condicoes` de um orçamento não abrem caso** (KAM-222): não há revisão
 * humana das condições, por decisão do fundador de 2026-11-19 (opção A) — uma
 * condição que não sai `permitida` recusa, e o dono envia o orçamento sem ela.
 * Um caso `catalogo` com o `quote_id` como `sku` era uma revisão de nada.
 *
 * **Grava primeiro e abre depois**: um caso aberto sem a decisão gravada era
 * uma revisão de nada. E se a abertura falhar, a `condicional` gravada continua
 * a impedir a publicação (`assertPublishable` dá `por_rever`), que é a falha
 * do lado seguro.
 */
export function escritorComFila(escritor: EscritorDeDecisoes, servico: ServicoDeRevisao): EscritorDeDecisoes {
  return {
    async gravar(linha: LinhaDeDecisao) {
      await escritor.gravar(linha);
      if (linha.decisao !== "condicional" || linha.origem === "humano") return;
      // O `conteudo` do social (KAM-121) também não abre caso: é um rascunho
      // do dono, e a `condicional` marca o item com «revisão reforçada», que
      // pede ao dono uma confirmação a mais na aprovação (KAM-122). Um caso de
      // `catalogo` com o `id` de um item era uma revisão de um produto que
      // não existe.
      if (linha.sujeitoTipo === "condicoes" || linha.sujeitoTipo === "conteudo") return;
      const chave: ChaveDeScreening = {
        sujeitoTipo: linha.sujeitoTipo,
        sujeitoRef: linha.sujeitoRef,
        versaoPolitica: linha.versaoPolitica,
        conteudoSha256: hex(linha.conteudoSha256),
      };
      const r = await servico.abrir({
        tipo: linha.sujeitoTipo === "categoria" ? "categoria" : "catalogo",
        tenantId: linha.tenantId,
        onboardingId: linha.onboardingId,
        motivoCodigo: `screening:${chave.conteudoSha256}`,
        motivoInterno: `regras=${[...linha.regras].sort().join(",")};origem=${linha.origem}`,
        motivoPublico: "categoria_nao_permitida",
        evidencias: [{ tipo: "screening_decision", ref: JSON.stringify(chave) }],
        recomendacao: null,
        prioridade: PRIORIDADES.normal,
      });
      // Um conteúdo já decidido por humano não volta à fila: a decisão humana
      // está gravada e é ela que o `assertPublishable` lê.
      if (r.estado !== "ja_decidido") exigirAberto(r);
    },
  };
}

/** A decisão humana de screening, sobre o mesmo escritor *append-only* do KAM-088. */
export function decisaoHumanaDeScreening(escritor: EscritorDeDecisoes): DecisaoHumanaDeScreening {
  return {
    async gravar(p) {
      await escritor.gravar({
        tenantId: p.tenantId,
        onboardingId: p.onboardingId,
        sujeitoTipo: p.chave.sujeitoTipo,
        sujeitoRef: p.chave.sujeitoRef,
        decisao: p.decisao,
        // Quem decidiu fica no `review_decision_log`, que é atribuível a uma
        // pessoa; aqui fica que a decisão veio da fila.
        regras: ["revisao_humana"],
        versaoPolitica: p.chave.versaoPolitica,
        origem: "humano",
        conteudoSha256: new Uint8Array(Buffer.from(p.chave.conteudoSha256, "hex")),
      });
    },
  };
}
