/**
 * O número ligado confere-se com o do dono, perguntando-o à Meta (KAM-541).
 *
 * O critério 4 do KAM-093 compara o `display_phone_number` com o telefone provado por código. A comparação existia
 * (`./numero.ts`) e ninguém a chamava. Corre na volta do guia do `onboarding-lote`, como `kamba_batch`, sobre todas as
 * lojas:
 *
 * ```text
 * reclamar   os guias com número ligado e por confirmar, e a hora da tentativa
 * ler        GET /{phone_number_id}?fields=display_phone_number, com o token da própria loja
 * decidir    o mesmo número confirma; outro prende; sem resposta nada muda, e repete-se
 * ```
 *
 * **Só uma resposta com número decide.** Uma leitura recusada, um corpo sem o campo ou uma conta sem *token* deixam o
 * guia como está: prender por uma avaria era parar uma loja certa. Pela mesma razão, uma volta em que **vários** números
 * diferem e nenhum coincide não prende ninguém: é o sinal de uma chave do telefone errada, e não de várias lojas erradas.
 *
 * O `meta_es` e o `es_falhado` não se escrevem aqui. São da reconciliação da mesma volta (KAM-254), que os deriva do
 * estado do guia.
 *
 * O `display_phone_number` neste caminho está CONFIRMADO na documentação da Meta (2026-12-27) e NÃO VERIFICADO com o
 * número de uma loja, que espera pela aprovação da aplicação (KAM-102).
 */

import { linhas } from "../inscricao/sql.ts";
import { codigoDaBase } from "../logger/politica.ts";
import { ANFITRIAO_DA_GRAPH, ESPERA_MAXIMA_MS, VERSAO_DA_GRAPH } from "../outbound/cliente.ts";
import type { ClienteSql } from "../tenant_guard/index.ts";
import { numeroCoincide } from "./numero.ts";

/** Quantos números uma volta lê, no máximo. Lêem-se ao mesmo tempo, e a volta espera uma só leitura. *Proposta*. */
export const NUMEROS_POR_VOLTA = 10;

/** Quanto espera um número por confirmar até à leitura seguinte. *Proposta*. */
export const MINUTOS_ENTRE_LEITURAS = 10;

/** Os estados em que há um número ligado à espera de ser conferido. */
const POR_CONFERIR = "('es_concluido', 'subscrito', 'a_sincronizar')";

/** Um guia vivo, de uma loja que não encerrou. Partilhado com a métrica: o que não se lê também não conta. */
const VIVO = `g.estado IN ${POR_CONFERIR} AND g.phone_number_id IS NOT NULL
   AND c.fase NOT IN ('rejeitado', 'abandonado', 'cancelado')
   AND NOT EXISTS (SELECT 1 FROM platform.tenants t WHERE t.id = c.tenant_id AND t.estado = 'encerrado')`;

/**
 * Reclama os que estão por ler e escreve a hora **antes** de falar com a Meta: uma volta que morra a meio não repete
 * o mesmo sem parar, e quem falhou vai para o fim da fila. O canal tem de ser da loja do guia: o número e a conta vêm
 * do navegador do dono, e só a ligação feita pelo `gwy` prova que são dele.
 */
export const SQL_RECLAMAR_POR_CONFERIR = `
UPDATE platform.onboarding_guia x SET numero_tentado_at = now()
  FROM (SELECT g.onboarding_id, encode(c.phone_hmac, 'hex') AS telefone_hmac
          FROM platform.onboarding_guia g JOIN platform.onboarding_case c ON c.id = g.onboarding_id
         WHERE ${VIVO} AND NOT g.numero_confirmado
           AND (g.numero_tentado_at IS NULL OR g.numero_tentado_at < g.iniciado_at
                OR g.numero_tentado_at <= now() - make_interval(mins => $2))
           AND EXISTS (SELECT 1 FROM platform.tenant_channels k
                        WHERE k.tenant_id = g.tenant_id AND k.phone_number_id = g.phone_number_id
                          AND k.waba_id = g.waba_id AND k.estado <> 'encerrado')
         ORDER BY g.numero_tentado_at NULLS FIRST, g.onboarding_id
         LIMIT $1
           FOR UPDATE OF g SKIP LOCKED) p
 WHERE x.onboarding_id = p.onboarding_id
RETURNING x.onboarding_id::text AS onboarding_id, x.tenant_id::text AS tenant_id, x.phone_number_id, x.waba_id, x.iniciado_at::text AS iniciado_at, p.telefone_hmac`;

/** A ligação ainda é a que se leu: o mesmo número, da mesma tentativa, num estado por conferir. */
const A_MESMA_LIGACAO = `onboarding_id = $1 AND phone_number_id = $2 AND iniciado_at IS NOT DISTINCT FROM $3::timestamptz
   AND NOT numero_confirmado AND estado IN ${POR_CONFERIR}`;

/** Confirma e, com a sincronização acabada, passa a `verificado`: a mesma regra do `#talvezVerificar`. */
export const SQL_CONFIRMAR_NUMERO = `UPDATE platform.onboarding_guia
   SET numero_confirmado = true, actualizado_at = now(),
       estado = CASE WHEN sincronizado AND estado IN ('subscrito', 'a_sincronizar') THEN 'verificado' ELSE estado END
 WHERE ${A_MESMA_LIGACAO}`;

export const SQL_PRENDER_NUMERO = `UPDATE platform.onboarding_guia
   SET estado = 'falhado', motivo = 'numero_divergente', actualizado_at = now()
 WHERE ${A_MESMA_LIGACAO}`;

/**
 * Há quanto tempo espera o número ligado há mais tempo e ainda por confirmar; 0 sem nenhum. Conta também o confirmado
 * que ficou em `es_concluido`: o registo parou a meio da ligação, e ninguém o leva ao passo seguinte.
 */
export const SQL_NUMERO_POR_CONFIRMAR = `
  SELECT coalesce(max(extract(epoch FROM now() - greatest(g.numero_ligado_at, g.iniciado_at))), 0)::float8 AS valor
    FROM platform.onboarding_guia g JOIN platform.onboarding_case c ON c.id = g.onboarding_id
   WHERE ${VIVO} AND (NOT g.numero_confirmado OR g.estado = 'es_concluido')`;

export interface LeituraDoNumero {
  readonly token: string;
  readonly phoneNumberId: string;
  readonly base?: string;
  readonly versao?: string;
  readonly buscar?: typeof fetch;
}

/** Porque é que uma leitura não deu número: um código, nunca o corpo nem o endereço, que levam o número. */
export class LeituraDoNumeroError extends Error {
  override readonly name = "LeituraDoNumeroError";
  readonly motivo: string;

  constructor(motivo: string) {
    super(`a Meta nao disse o numero: ${motivo}`);
    this.motivo = motivo;
  }
}

/** O código de uma falha, para o registo. O `motivo` do token e da leitura, o da base, ou o nome do erro. */
export function codigoDe(erro: unknown): string {
  const e = erro as { motivo?: unknown; code?: unknown; name?: unknown } | null;
  for (const v of [e?.motivo, e?.code, e?.name]) if (typeof v === "string" && /^[\w-]{1,64}$/.test(v)) return codigoDaBase(v);
  return "desconhecido";
}

/** Um número escrito por extenso, de qualquer país: algarismos, espaços e a pontuação do costume. */
const FORMA_DE_UM_NUMERO = /^\+?[\d\s().-]*\d[\d\s().-]*$/;

/** O `display_phone_number` tal e qual. Levanta se a Graph recusar ou não o disser. */
export async function lerNumeroNaMeta(o: LeituraDoNumero): Promise<string> {
  const url = `${o.base ?? ANFITRIAO_DA_GRAPH}/${o.versao ?? VERSAO_DA_GRAPH}/${encodeURIComponent(o.phoneNumberId)}?fields=display_phone_number`;
  const resposta = await (o.buscar ?? fetch)(url, {
    headers: { authorization: `Bearer ${o.token}` },
    signal: AbortSignal.timeout(ESPERA_MAXIMA_MS),
  });
  if (!resposta.ok) throw new LeituraDoNumeroError(`recusada_${resposta.status}`);
  const corpo = (await resposta.json()) as { id?: unknown; display_phone_number?: unknown } | null;
  const numero = corpo?.display_phone_number;
  // Outro `id` é a resposta de outra pergunta, e um texto que não tem a forma de um número não é divergência.
  if (corpo?.id !== undefined && String(corpo.id) !== o.phoneNumberId) throw new LeituraDoNumeroError("outro_numero");
  if (typeof numero !== "string" || !FORMA_DE_UM_NUMERO.test(numero)) throw new LeituraDoNumeroError("sem_numero");
  return numero;
}

export interface OpcoesDaConferencia {
  readonly lote: ClienteSql;
  /** O *token* que **aquela loja** tem para o WABA, pelo cofre (`tokenDoWabaPeloCofre`). Levanta sem ele. */
  readonly tokenDoWaba: (wabaId: string, tenantId: string) => Promise<string>;
  /** O anel do *pepper* da inscrição, com que o `phone_hmac` do caso foi feito. */
  readonly anelDoPepper: readonly (Uint8Array | null)[];
  readonly versao?: string;
  readonly buscar?: typeof fetch;
  readonly limite?: number;
}

export interface Conferencia {
  readonly confirmados: number;
  readonly divergentes: number;
  /** Uma por leitura que não deu número, ou decisão que a base recusou: o código dela. */
  readonly falhas: readonly string[];
}

/** Uma volta. Só levanta se a base recusar a reclamação; o resto diz-se em `falhas`. */
export async function conferirNumeros(o: OpcoesDaConferencia): Promise<Conferencia> {
  const reclamados = await linhas(o.lote, SQL_RECLAMAR_POR_CONFERIR, [o.limite ?? NUMEROS_POR_VOLTA, MINUTOS_ENTRE_LEITURAS]);
  const lidos = await Promise.allSettled(
    reclamados.map(async (l) => {
      const numero = await lerNumeroNaMeta({
        token: await o.tokenDoWaba(String(l["waba_id"]), String(l["tenant_id"])),
        phoneNumberId: String(l["phone_number_id"]),
        ...(o.versao === undefined ? {} : { versao: o.versao }),
        ...(o.buscar === undefined ? {} : { buscar: o.buscar }),
      });
      return numeroCoincide(numero, String(l["telefone_hmac"]), o.anelDoPepper);
    }),
  );
  const chaveSuspeita =
    lidos.filter((r) => r.status === "fulfilled" && !r.value).length > 1 && !lidos.some((r) => r.status === "fulfilled" && r.value);
  const feitos = await Promise.allSettled(
    reclamados.map(async (l, i) => {
      const lido = lidos[i]!;
      if (lido.status === "rejected") throw lido.reason;
      if (chaveSuspeita) throw new LeituraDoNumeroError("chave_suspeita");
      const coincide = lido.value;
      const r = await o.lote.query(coincide ? SQL_CONFIRMAR_NUMERO : SQL_PRENDER_NUMERO, [
        l["onboarding_id"],
        l["phone_number_id"],
        l["iniciado_at"],
      ]);
      // Zero linhas: o dono recomeçou, ou o canal caiu, enquanto a Meta respondia. A resposta já não é desta ligação.
      if (Number((r as { rowCount?: number | null }).rowCount ?? 0) !== 1) return null;
      return coincide;
    }),
  );
  const contar = (quando: (r: PromiseSettledResult<boolean | null>) => boolean): number => feitos.filter(quando).length;
  return {
    confirmados: contar((r) => r.status === "fulfilled" && r.value === true),
    divergentes: contar((r) => r.status === "fulfilled" && r.value === false),
    falhas: feitos.flatMap((r) => (r.status === "rejected" ? [codigoDe(r.reason)] : [])),
  };
}
