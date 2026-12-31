/**
 * O que existe lá fora e não é de loja nenhuma (KAM-537, ponto a; critério 7 do KAM-091).
 *
 * ```text
 * chave_llm             as chaves do LiteLLM
 * conta_atendimento     as contas que a nossa aplicação criou no Chatwoot
 * segredo_llm           os segredos por loja do projecto das chaves
 * segredo_atendimento   os do projecto do atendimento
 * ```
 *
 * **Só conta, e nada se apaga.** Não é o `reconciliar`, que compensa: aquele classifica pelos passos da saga e apaga
 * o que a saga criou; este parte do que está lá fora, também do que ninguém registou, e uma pessoa decide.
 *
 * ## Na dúvida não se conta
 *
 * - Lá fora lê-se **antes** da base. A linha da loja nasce antes dos recursos dela, e por isso um recurso acabado de
 *   criar tem sempre loja na leitura que vem a seguir.
 * - A base lê-se com um papel que atravessa a RLS. Com outro as lojas liam-se vazias, e tudo parecia órfão.
 * - Uma fonte que não responde inteira não dá contagem nenhuma. Nem uma que não mostre recurso nenhum das lojas que os
 *   deviam ter: é a lista de outro sítio.
 *
 * ## De quem já não é
 *
 * O registo fechado sem loja aberta há mais de um dia, que é o tempo de o ciclo o desfazer, e a loja encerrada depois da
 * fase que apaga o recurso: a `revogacao` para a chave, a `purga` para o atendimento. Uma fase que não acaba já tem alerta.
 */

import type { ClienteSql } from "./contrato.ts";

export const RECURSOS_DE_UMA_LOJA = ["chave_llm", "conta_atendimento", "segredo_llm", "segredo_atendimento"] as const;
export type RecursoDeUmaLoja = (typeof RECURSOS_DE_UMA_LOJA)[number];

/** Um recurso visto lá fora. O `tenantId` é o do nome dele, ou `null` se o nome não é de loja nenhuma. */
export interface RecursoVisto {
  readonly tenantId: string | null;
  /** O id da conta no Chatwoot. As outras não o têm, e não fazem falta: o nome de cada uma é único. */
  readonly conta?: number;
}

/** As leituras de fora. Cada uma devolve tudo, ou levanta. */
export type FontesDosOrfaos = Readonly<Record<RecursoDeUmaLoja, (contasConhecidas: readonly number[]) => Promise<readonly RecursoVisto[]>>>;

/** Há quanto tempo um registo tem de estar fechado para o que sobrou ser órfão. *Proposta*. */
export const MARGEM_DO_FECHO_H = 24;

/** `$1` a margem em horas. Uma linha por loja, e uma sem loja se não houver nenhuma. */
export const SQL_LOJAS_DOS_RECURSOS = `
  SELECT r.rolbypassrls AS atravessa, t.id::text AS tenant_id,
         a.account_id::text AS conta,
         x.aberta OR x.revogacao_por_acabar AS tem_chave,
         x.aberta OR x.purga_por_acabar AS tem_atendimento,
         EXISTS (SELECT 1 FROM platform.provisioning_step p WHERE p.tenant_id = t.id AND p.step = 'chave_llm' AND p.status = 'concluido') AS criou_chave,
         EXISTS (SELECT 1 FROM platform.provisioning_step p WHERE p.tenant_id = t.id AND p.step = 'conta_atendimento' AND p.status = 'concluido') AS criou_conta
    FROM pg_roles r
    LEFT JOIN platform.tenants t ON true
    LEFT JOIN platform.handoff_accounts a ON a.tenant_id = t.id AND a.provedor = 'chatwoot'
    LEFT JOIN LATERAL (SELECT
           t.deleted_at IS NULL AND t.estado <> 'encerrado' AND NOT (
             t.estado = 'onboarding'
             AND EXISTS (SELECT 1 FROM platform.onboarding_case c WHERE c.tenant_id = t.id
                            AND c.fase IN ('cancelado', 'abandonado', 'rejeitado') AND c.fase_at <= now() - make_interval(hours => $1::int))
             AND NOT EXISTS (SELECT 1 FROM platform.tenant_channels ch
                              WHERE ch.tenant_id = t.id AND ch.estado NOT IN ('desligado', 'encerrado'))) AS aberta,
           EXISTS (SELECT 1 FROM platform.offboarding_run f WHERE f.tenant_id = t.id AND f.fase = 'revogacao'
                      AND f.estado NOT IN ('concluida', 'cancelada')) AS revogacao_por_acabar,
           EXISTS (SELECT 1 FROM platform.offboarding_run f WHERE f.tenant_id = t.id AND f.fase = 'purga'
                      AND f.estado NOT IN ('concluida', 'cancelada')) AS purga_por_acabar) x ON true
   WHERE r.rolname = current_user`;

interface LinhaDaLoja {
  readonly atravessa: boolean;
  readonly tenant_id: string | null;
  readonly conta: string | null;
  readonly tem_chave: boolean;
  readonly tem_atendimento: boolean;
  readonly criou_chave: boolean;
  readonly criou_conta: boolean;
}

/** Uma leitura que não serve para contar. O `motivo` é uma etiqueta fixa. */
export class ListaIncompletaError extends Error {
  override readonly name = "ListaIncompletaError";
  readonly motivo: "sem_papel_de_lote" | "nenhum_dos_esperados";

  constructor(motivo: ListaIncompletaError["motivo"]) {
    super(`a comparacao dos recursos parou: ${motivo}`);
    this.motivo = motivo;
  }
}

/** Os que não têm loja, pelo id dela, ou o código de porque não se sabe. Nenhum nome nem segredo sai daqui. */
export type LeituraDosOrfaos = { readonly orfaos: readonly RecursoVisto[] } | { readonly falha: string };

export const SQL_CONTAS_CONHECIDAS = "SELECT account_id::text AS conta FROM platform.handoff_accounts WHERE provedor = 'chatwoot'";

const codigo = (erro: unknown): string =>
  erro instanceof ListaIncompletaError ? erro.motivo : erro instanceof Error ? erro.name : "desconhecido";

/** Uma comparação. Uma fonte que falha não tira a contagem às outras. */
export async function procurarOrfaos(o: {
  readonly sql: ClienteSql;
  readonly fontes: FontesDosOrfaos;
}): Promise<Readonly<Record<RecursoDeUmaLoja, LeituraDosOrfaos>>> {
  const conhecidas = (await o.sql.query<{ conta: string }>(SQL_CONTAS_CONHECIDAS)).rows.map((l) => Number(l.conta));
  const vistos = new Map<RecursoDeUmaLoja, readonly RecursoVisto[] | { readonly falha: string }>();
  for (const recurso of RECURSOS_DE_UMA_LOJA) {
    vistos.set(recurso, await o.fontes[recurso](conhecidas).catch((erro: unknown) => ({ falha: codigo(erro) })));
  }
  const { rows } = await o.sql.query<LinhaDaLoja>(SQL_LOJAS_DOS_RECURSOS, [MARGEM_DO_FECHO_H]);
  if (rows[0]?.atravessa !== true) throw new ListaIncompletaError("sem_papel_de_lote");
  const lojas = new Map(rows.flatMap((l) => (l.tenant_id === null ? [] : [[l.tenant_id, l] as const])));
  const contas = new Map(rows.flatMap((l) => (l.conta === null ? [] : [[Number(l.conta), l] as const])));

  const contar = (recurso: RecursoDeUmaLoja): LeituraDosOrfaos => {
    const lidos = vistos.get(recurso)!;
    if ("falha" in lidos) return lidos;
    const daChave = recurso === "chave_llm" || recurso === "segredo_llm";
    const temDono = ({ tenantId, conta }: RecursoVisto): boolean => {
      // Pela conta primeiro: uma ligada à mão pode ter outro nome, e uma segunda conta da mesma loja não é dela.
      const registada = conta === undefined ? undefined : contas.get(conta);
      const loja = registada ?? (tenantId === null ? undefined : lojas.get(tenantId.toLowerCase()));
      if (loja === undefined) return false;
      if (conta !== undefined && loja.conta !== null && Number(loja.conta) !== conta) return false;
      return daChave ? loja.tem_chave : loja.tem_atendimento;
    };
    const orfaos = lidos.filter((visto) => !temDono(visto));
    const esperados = [...lojas.values()].some((l) => (daChave ? l.tem_chave && l.criou_chave : l.tem_atendimento && l.criou_conta));
    return esperados && orfaos.length === lidos.length ? { falha: codigo(new ListaIncompletaError("nenhum_dos_esperados")) } : { orfaos };
  };
  return Object.fromEntries(RECURSOS_DE_UMA_LOJA.map((r) => [r, contar(r)])) as Record<RecursoDeUmaLoja, LeituraDosOrfaos>;
}

/** As lojas dos nomes de um projecto do cofre, das `familias` pedidas. O resto do projecto não conta. */
export function segredosDasLojas(nomes: readonly string[], familias: readonly string[]): readonly RecursoVisto[] {
  const forma = new RegExp(`^KAMBA_SECRET_(?:${familias.join("|")})__(.+?)(?:_ANTERIOR)?$`, "i");
  return nomes.flatMap((nome) => {
    const loja = forma.exec(nome)?.[1];
    if (loja === undefined) return [];
    const id = loja.toLowerCase().replaceAll("_", "-");
    return [{ tenantId: /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(id) ? id : null }];
  });
}
