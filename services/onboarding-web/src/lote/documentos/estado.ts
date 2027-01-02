/**
 * Em que ponto está um registo, para o dono dele (KAM-531): o que falta, o que entrou, o que tem de
 * repetir, e a resposta. Só códigos de listas fechadas; o texto é da página.
 *
 * O que uma pessoa da KAMBÁ escreveu como razão, e as marcas que as regras deram, não saem daqui.
 */

import { LIMIARES_POR_OMISSAO, TIPOS_DE_DOCUMENTO, type TipoDeDocumento } from "@kamba/core-ts/kyc";
import type { ConjuntoSql, MotivoPublico } from "@kamba/core-ts/revisao";

/** `em_falta` nunca veio; `repetir` não se leu; `pedido` pediu-o uma pessoa da KAMBÁ; `recebido` já cá está. */
export type EstadoDoDocumento = "em_falta" | "repetir" | "pedido" | "recebido";

/**
 * `documentos` falta o dono mandar; `avaliacao` lê-se sozinho; `pessoa` uma pessoa da KAMBÁ vai ver;
 * `contratos` está tudo certo e falta aceitar os contratos; `recurso` outra pessoa vai ver.
 *
 * Depois da aprovação (KAM-538): `aprovado` a loja está a ser criada; `ligar` falta o dono ligar o número;
 * `vaga` a Meta só deixa ligar um certo número por semana, e a loja espera; `cartao` falta juntar o cartão à conta da Meta (KAM-544); `preparar` falta o catálogo ou o
 * teste; `aberta` já vende; `suspensa` está parada ou encerrada. `cancelado` acabou sem loja, e `parado` ninguém mandou nada durante o prazo.
 */
export const ETAPAS_DO_REGISTO = [
  "documentos", "avaliacao", "pessoa", "contratos", "recusado", "recurso",
  "aprovado", "ligar", "vaga", "cartao", "preparar", "aberta", "suspensa", "cancelado", "parado",
] as const;
export type EtapaDoRegisto = (typeof ETAPAS_DO_REGISTO)[number];

export interface EstadoDoRegisto {
  readonly etapa: EtapaDoRegisto;
  readonly documentos: Readonly<Record<TipoDeDocumento, EstadoDoDocumento>>;
  /** Quantas vezes ainda se pede um documento em `repetir`. Com zero, quem o vê é uma pessoa, e conta como entregue (KAM-690 e 692). */
  readonly tentativas: Readonly<Partial<Record<TipoDeDocumento, number>>>;
  /** Só em `recusado`. */
  readonly motivo: MotivoPublico | null;
  readonly podeRecorrer: boolean;
  /**
   * O que deu o recurso, enquanto ainda explica a etapa: `aceite` até a loja estar criada, `mantido` só numa
   * recusa de que já não se pode recorrer. `aceite` numa recusa diz que a razão dela é outra.
   */
  readonly recurso: "aceite" | "mantido" | null;
}

/** O que a base diz de um registo. */
export interface LeituraDoRegisto {
  readonly tenantId: string;
  readonly fase: string;
  readonly documentos: Partial<Record<TipoDeDocumento, "ilegivel" | "lido">>;
  /** Quantos ficheiros de cada documento não se leram: é a conta do KYC (`kyc/servico.ts`). */
  readonly ilegiveis: Partial<Record<TipoDeDocumento, number>>;
  /** Quantos ficheiros este registo já mandou, os ilegíveis incluídos. */
  readonly ficheiros: number;
  /** Os documentos que uma pessoa pediu e que ainda não chegaram legíveis. */
  readonly pedidos: readonly TipoDeDocumento[];
  readonly comPessoa: boolean;
  /** As condições da aprovação por cumprir, da `platform.aprovacao_em_falta`: `kyc`, `screening`, `aceite`. */
  readonly emFalta: readonly string[];
  readonly emRecurso: boolean;
  /** Como acabou o último recurso, já aplicado. */
  readonly recursoDecidido: "aceite" | "mantido" | null;
  /** O caso recusado de que ainda se pode recorrer, uma vez. */
  readonly recorrivel: string | null;
  /** Nenhuma pessoa o recusou, nem viu os documentos: se está recusado, foi sozinho. */
  readonly recusaAutomatica: boolean;
  /** Os documentos já se apagaram: não há o que uma pessoa pudesse ver num recurso. */
  readonly apagado: boolean;
  readonly motivo: MotivoPublico | null;
}

/**
 * O que se diz em cada fase depois da decisão. As de antes dependem do que falta, e vêem-se abaixo. Três não
 * são fases do registo: a `lista_espera` lê-se da fila, porque nada põe lá o registo, o `cartao` do guia, e o `suspenso` da loja.
 */
const ETAPA_DA_FASE: Readonly<Record<string, EtapaDoRegisto>> = {
  rejeitado: "recusado",
  aprovado: "aprovado",
  provisionando: "aprovado",
  aguarda_es: "ligar",
  lista_espera: "vaga",
  cartao: "cartao",
  aguarda_catalogo: "preparar",
  aguarda_teste: "preparar",
  activo: "aberta",
  suspenso: "suspensa",
  cancelado: "cancelado",
  abandonado: "parado",
};

/** Nenhuma pessoa recusou o registo `c`, e nenhuma viu os documentos dele: o recurso abre o primeiro caso. */
export const SQL_RECUSA_AUTOMATICA = `NOT EXISTS (SELECT 1 FROM platform.review_case r
    WHERE r.onboarding_id = c.id AND r.tipo IN ('kyc', 'categoria', 'duplicado')
      AND (r.tipo = 'kyc' OR (SELECT l.decisao FROM platform.review_decision_log l
             WHERE l.case_id = r.id AND l.decisao IN ('aprovar', 'rejeitar')
             ORDER BY l.em DESC, l.id DESC LIMIT 1) = 'rejeitar'))`;

/**
 * O registo `c` tem os quatro documentos entregues e algum por decidir. Entregue é o que se leu, ou o que se pediu as
 * vezes todas sem se ler (KAM-692): esse só uma pessoa o decide, e com o caso dela aberto já não há o que avaliar.
 */
export const SQL_POR_DECIDIR = `(SELECT count(*) = 4 AND (bool_or(t.pendente) OR (bool_or(t.esgotado) AND NOT EXISTS (
    SELECT 1 FROM platform.review_case r WHERE r.onboarding_id = c.id AND r.tipo = 'kyc')))
  FROM (SELECT bool_or(k.resultado = 'pendente') AS pendente, bool_and(k.resultado = 'ilegivel') AS esgotado
          FROM platform.kyc_check k WHERE k.onboarding_id = c.id GROUP BY k.doc_tipo
        HAVING bool_or(k.resultado <> 'ilegivel') OR count(*) > ${LIMIARES_POR_OMISSAO.pedidosDeNovoCarregamento}) t)`;

export const SQL_ESTADO_DO_REGISTO = `
  SELECT c.tenant_id::text AS tenant_id,
         CASE WHEN c.fase IN ('aguarda_es', 'aguarda_catalogo', 'aguarda_teste', 'activo')
                   AND EXISTS (SELECT 1 FROM platform.tenants t WHERE t.id = c.tenant_id AND t.estado IN ('suspenso', 'encerrado'))
              THEN 'suspenso'
              WHEN c.fase = 'aguarda_es' AND EXISTS (SELECT 1 FROM platform.waitlist_entry w
                                                      WHERE w.onboarding_id = c.id AND w.estado = 'aguardando')
              THEN 'lista_espera'
              -- KAM-543: a loja ja nasceu, e a ligacao do numero falhou, caiu ou ficou a meio.
              WHEN c.fase IN ('aguarda_catalogo', 'aguarda_teste') AND EXISTS (SELECT 1 FROM platform.onboarding_guia g
                    WHERE g.onboarding_id = c.id AND (g.estado IN ('desligado', 'iniciado', 'abandonado')
                       OR (g.estado = 'falhado' AND g.motivo IS DISTINCT FROM 'numero_divergente')))
              THEN 'aguarda_es'
              -- KAM-544, so com a variavel ligada: o dono ainda nao disse que juntou o cartao, ou a Meta mostra um erro.
              WHEN $2::boolean AND c.fase IN ('aguarda_catalogo', 'aguarda_teste') AND EXISTS (SELECT 1 FROM platform.onboarding_guia g
                    WHERE g.onboarding_id = c.id AND g.estado IN ('subscrito', 'a_sincronizar', 'verificado')
                      AND (g.pagamento_waba_id IS DISTINCT FROM g.waba_id
                           OR (g.pagamento_lido = 'com_erro' AND g.pagamento_lido_waba_id = g.waba_id AND g.pagamento_lido_em >= g.pagamento_declarado_em)))
              THEN 'cartao' ELSE c.fase END AS fase,
         coalesce((SELECT jsonb_object_agg(u.doc_tipo, u.estado) FROM (
            SELECT DISTINCT ON (k.doc_tipo) k.doc_tipo,
                   CASE k.resultado WHEN 'ilegivel' THEN 'ilegivel' ELSE 'lido' END AS estado
              FROM platform.kyc_check k WHERE k.onboarding_id = c.id
             ORDER BY k.doc_tipo, (k.resultado <> 'ilegivel') DESC, k.criado_at DESC) u), '{}'::jsonb) AS documentos,
         coalesce((SELECT jsonb_object_agg(i.doc_tipo, i.n) FROM (
            SELECT k.doc_tipo, count(*) AS n FROM platform.kyc_check k
             WHERE k.onboarding_id = c.id AND k.resultado = 'ilegivel' GROUP BY k.doc_tipo) i), '{}'::jsonb) AS ilegiveis,
         (SELECT count(*) FROM platform.kyc_check k WHERE k.onboarding_id = c.id)::int AS ficheiros,
         -- Todos os que se pediram, e nao so o ultimo: uma pessoa pode pedir dois.
         coalesce((SELECT jsonb_agg(DISTINCT substring(l.regra FROM '^pedir_([a-z]+): '))
             FROM platform.review_case r JOIN platform.review_decision_log l ON l.case_id = r.id
            WHERE r.onboarding_id = c.id AND r.tipo = 'kyc' AND r.estado IN ('aberto', 'em_analise')
              AND l.decisao = 'pedir_info' AND NOT EXISTS (
                SELECT 1 FROM platform.kyc_check k
                 WHERE k.onboarding_id = c.id AND k.criado_at > l.em AND k.resultado <> 'ilegivel'
                   AND k.doc_tipo = substring(l.regra FROM '^pedir_([a-z]+): '))), '[]'::jsonb) AS pedidos,
         EXISTS (SELECT 1 FROM platform.review_case r WHERE r.onboarding_id = c.id
                    AND r.tipo IN ('kyc', 'categoria', 'duplicado')
                    AND r.estado IN ('em_triagem_automatica', 'aberto', 'em_analise', 'escalado')) AS com_pessoa,
         -- Um recurso decidido e por aplicar ainda espera: a fase so muda na volta do lote.
         EXISTS (SELECT 1 FROM platform.review_case r WHERE r.onboarding_id = c.id
                    AND (r.estado = 'recurso_aberto'
                      OR (r.estado = 'decidido_final' AND r.efeito_pendente_at IS NOT NULL))) AS em_recurso,
         (SELECT CASE l.decisao WHEN 'aprovar' THEN 'aceite' ELSE 'mantido' END
            FROM platform.review_case r JOIN platform.review_decision_log l ON l.case_id = r.id
           WHERE r.onboarding_id = c.id AND r.estado = 'decidido_final' AND l.instancia = 'recurso'
             AND l.decisao IN ('aprovar', 'rejeitar')
           ORDER BY l.em DESC, l.id DESC LIMIT 1) AS recurso_decidido,
         ${SQL_RECUSA_AUTOMATICA} AS recusa_automatica,
         EXISTS (SELECT 1 FROM platform.kyc_check k WHERE k.onboarding_id = c.id)
           AND NOT EXISTS (SELECT 1 FROM platform.kyc_check k
                            WHERE k.onboarding_id = c.id AND k.extraido_enc IS NOT NULL) AS apagado,
         (SELECT r.id::text FROM platform.review_case r WHERE r.onboarding_id = c.id AND r.estado = 'decidido'
             AND r.tipo IN ('kyc', 'categoria', 'duplicado')
             AND (SELECT l.decisao FROM platform.review_decision_log l WHERE l.case_id = r.id
                   ORDER BY l.em DESC LIMIT 1) = 'rejeitar'
           ORDER BY r.fila_at DESC, r.id LIMIT 1) AS recorrivel,
         platform.aprovacao_em_falta(c.id) AS em_falta,
         -- O da recusa automatica da categoria nao espera pelo aviso, que a volta seguinte escreve.
         coalesce((SELECT a.motivo_publico FROM platform.onboarding_aviso a WHERE a.onboarding_id = c.id
             AND a.motivo_publico IS NOT NULL AND a.aviso IN ('rejeitado', 'recurso_decidido')
           ORDER BY a.criado_at DESC LIMIT 1),
           (SELECT 'categoria_nao_permitida' FROM platform.screening_decision s WHERE s.onboarding_id = c.id
               AND s.sujeito_tipo = 'categoria' AND s.decisao = 'bloqueada' LIMIT 1)) AS motivo
    FROM platform.onboarding_case c WHERE c.id = $1
`;

const eTipo = (v: unknown): v is TipoDeDocumento => (TIPOS_DE_DOCUMENTO as readonly unknown[]).includes(v);

export async function lerRegisto(lote: ConjuntoSql, onboardingId: string, cartaoPeloDono = false): Promise<LeituraDoRegisto | null> {
  const l = (await lote.query<Record<string, unknown>>(SQL_ESTADO_DO_REGISTO, [onboardingId, cartaoPeloDono])).rows[0];
  if (l === undefined) return null;
  return {
    tenantId: String(l["tenant_id"]),
    fase: String(l["fase"]),
    documentos: l["documentos"] as LeituraDoRegisto["documentos"],
    ilegiveis: l["ilegiveis"] as LeituraDoRegisto["ilegiveis"],
    ficheiros: Number(l["ficheiros"]),
    pedidos: (l["pedidos"] as unknown[]).filter(eTipo),
    comPessoa: l["com_pessoa"] === true,
    emFalta: l["em_falta"] as string[],
    emRecurso: l["em_recurso"] === true,
    recursoDecidido: (l["recurso_decidido"] as LeituraDoRegisto["recursoDecidido"] | undefined) ?? null,
    recorrivel: (l["recorrivel"] as string | null) ?? null,
    recusaAutomatica: l["recusa_automatica"] === true,
    apagado: l["apagado"] === true,
    motivo: (l["motivo"] as MotivoPublico | null) ?? null,
  };
}

/** O estado que o dono vê. */
export function estadoDoRegisto(r: LeituraDoRegisto): EstadoDoRegisto {
  const documentos = Object.fromEntries(
    TIPOS_DE_DOCUMENTO.map((t): [TipoDeDocumento, EstadoDoDocumento] => {
      const ja = r.documentos[t];
      if (r.pedidos.includes(t) && r.fase === "kyc_pendente") return [t, "pedido"];
      return [t, ja === undefined ? "em_falta" : ja === "ilegivel" ? "repetir" : "recebido"];
    }),
  ) as Record<TipoDeDocumento, EstadoDoDocumento>;
  const tentativas: Partial<Record<TipoDeDocumento, number>> = Object.fromEntries(
    TIPOS_DE_DOCUMENTO.filter((t) => documentos[t] === "repetir")
      .map((t) => [t, Math.max(0, LIMIARES_POR_OMISSAO.pedidosDeNovoCarregamento + 1 - (r.ilegiveis[t] ?? 0))]),
  );
  const falta = TIPOS_DE_DOCUMENTO.some((t) => documentos[t] !== "recebido" && tentativas[t] !== 0);
  const daFase = ETAPA_DA_FASE[r.fase];
  const etapa: EtapaDoRegisto =
    // Só quem está por decidir ou recusado espera por um recurso: um cancelado já não tem por que esperar.
    r.emRecurso && (daFase === undefined || daFase === "recusado")
      ? "recurso"
      : daFase !== undefined
        ? daFase
        // Sem `kyc` em falta, os documentos já passaram: ou sozinhos, ou porque uma pessoa os viu e aprovou,
        // o que a máquina não leu incluído. Pedi-los outra vez desfazia a decisão dela.
        : r.fase === "kyc_pendente" && falta && r.emFalta.includes("kyc")
          ? "documentos"
          : r.comPessoa
            ? "pessoa"
            : r.emFalta.length > 0 && r.emFalta.every((f) => f === "aceite")
              ? "contratos"
              : "avaliacao";
  const podeRecorrer = etapa === "recusado" && !r.apagado && (r.recorrivel !== null || r.recusaAutomatica);
  const recurso =
    r.recursoDecidido === "mantido"
      // Com outra recusa de que ainda se recorre, «é final» era mentira.
      ? (etapa === "recusado" && !podeRecorrer ? "mantido" : null)
      : r.recursoDecidido === "aceite" && ["documentos", "avaliacao", "pessoa", "contratos", "aprovado", "recusado"].includes(etapa)
        ? "aceite"
        : null;
  return {
    etapa,
    documentos,
    tentativas,
    motivo: etapa === "recusado" ? (r.motivo ?? "nao_foi_possivel_validar") : null,
    podeRecorrer,
    recurso,
  };
}

/** O documento pode entrar agora? Só o que falta, o que não se leu e o que uma pessoa pediu. */
export function aceita(e: EstadoDoRegisto, tipo: TipoDeDocumento): boolean {
  return e.etapa === "documentos" && e.documentos[tipo] !== "recebido";
}
