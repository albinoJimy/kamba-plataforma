/**
 * O atendimento de uma loja, do Chatwoot ao cofre (KAM-448): ligar, conferir e
 * retirar os segredos.
 *
 * ```text
 * ligarAtendimento       a conta e os três segredos ficam onde o worker-canal-hnd os lê
 * verificarAtendimento   o que falta a uma loja, sem valores
 * retirarSegredos        apaga os três desta loja, e só os dela
 * desfazerAtendimento    apaga a conta, os três segredos e a linha de uma loja que não chegou a abrir
 * ```
 *
 * Quem a chama é o comando de operação e o passo `conta_atendimento` da criação de
 * lojas (KAM-530): os dois ligam pela mesma função.
 * **Nenhum valor sai daqui**: nem no resultado, nem num erro.
 *
 * ## A ordem, e porque se pode repetir
 *
 * Os segredos antes da linha, como o `ensureAccount`: uma linha sem segredos
 * atrás fazia todas as passagens da loja falhar. Se parar a meio, a corrida
 * seguinte acha a conta no Chatwoot pelo nome e acaba o que falta. Com tudo no
 * sítio não escreve nada. Um segredo que já não é o do Chatwoot troca-se, porque
 * o que lá está não autentica ninguém.
 */

import { FAMILIAS_DO_ATENDIMENTO, type CofreDaLigacao, type FamiliaDoAtendimento } from "../secrets/atendimento.ts";
import { comTenant } from "../tenant_guard/index.ts";
import { tenantDaConta, type ContaRecolhida } from "./chatwoot.ts";
import { SQL_CONTA, SQL_GUARDAR_CONTA } from "./consultas.ts";
import { PROVEDORES, type ClienteSql, type ContaDeAtendimento } from "./contrato.ts";

export type FaltaDoAtendimento = "conta" | FamiliaDoAtendimento;

/** Porque não se ligou ou não se retirou. Etiqueta fixa, sem ids. */
export type RecusaDaLigacao = "loja_desconhecida" | "loja_encerrada" | "loja_em_uso" | "registo_fechado" | "outra_corrida" | "conta_de_outra";

export class LigacaoRecusadaError extends Error {
  override readonly name = "LigacaoRecusadaError";
  readonly motivo: RecusaDaLigacao;

  constructor(motivo: RecusaDaLigacao) {
    super(`ligacao do atendimento recusada: ${motivo}`);
    this.motivo = motivo;
  }
}

export interface ResultadoDaLigacao {
  readonly accountId: number;
  /** `existia`: com linha. `retomada`: estava no Chatwoot e faltava a linha. */
  readonly conta: "criada" | "retomada" | "existia";
  /** As famílias que se escreveram. Vazio: já estava tudo certo. */
  readonly gravados: readonly FamiliaDoAtendimento[];
}

const referencia = (familia: FamiliaDoAtendimento, tenantId: string): string => `${familia}/${tenantId}`;

const lerOsTres = (cofre: Pick<CofreDaLigacao, "ler">, tenantId: string) =>
  cofre.ler(FAMILIAS_DO_ATENDIMENTO.map((f) => referencia(f, tenantId)));

export const SQL_LOJA_DO_ATENDIMENTO = `
  SELECT estado, nome, deleted_at IS NOT NULL AS apagada FROM platform.tenants WHERE id = $1
`;

export const SQL_TRANCAR_ATENDIMENTO = `SELECT pg_try_advisory_lock(hashtextextended('atendimento:' || $1, 0)) AS tomado`;
export const SQL_DESTRANCAR_ATENDIMENTO = `SELECT pg_advisory_unlock(hashtextextended('atendimento:' || $1, 0))`;

/** **Uma** ligação do `kamba_app`, e não um conjunto: a tranca é da sessão. */
type Ligacao = ClienteSql;

async function noTenant<T>(bd: Ligacao, tenantId: string, sql: string, valores: readonly unknown[]): Promise<T[]> {
  return comTenant(bd, tenantId, async () => (await bd.query(sql, [...valores])).rows as unknown as T[]);
}

/** O registo da loja fechou sem ela abrir: o ciclo da criação (KAM-530) já não apagava o que aqui se ligasse. */
export const SQL_REGISTO_FECHADO = `
  SELECT 1 FROM platform.onboarding_case c JOIN platform.tenants t ON t.id = c.tenant_id
   WHERE c.tenant_id = $1 AND t.estado = 'onboarding' AND c.fase IN ('cancelado', 'abandonado', 'rejeitado')
`;

const estadoDaLoja = async (bd: Ligacao, tenantId: string): Promise<string> => (await lojaDo(bd, tenantId)).estado;

async function lojaDo(bd: Ligacao, tenantId: string): Promise<{ readonly estado: string; readonly nome: string }> {
  const [loja] = await noTenant<{ estado: string; nome: string; apagada: boolean }>(bd, tenantId, SQL_LOJA_DO_ATENDIMENTO, [tenantId]);
  if (loja === undefined) throw new LigacaoRecusadaError("loja_desconhecida");
  return { estado: loja.apagada ? "encerrado" : loja.estado, nome: loja.nome };
}

async function contaDaLoja(bd: Ligacao, tenantId: string): Promise<ContaDeAtendimento | null> {
  const [c] = await noTenant<Record<string, unknown>>(bd, tenantId, SQL_CONTA, [tenantId, PROVEDORES[0]]);
  if (c === undefined) return null;
  return {
    accountId: Number(c["account_id"]),
    inboxId: Number(c["inbox_id"]),
    botId: Number(c["bot_id"]),
    providerUserId: Number(c["provider_user_id"]),
  };
}

async function comTranca<T>(bd: Ligacao, tenantId: string, trabalho: () => Promise<T>): Promise<T> {
  const { rows } = await bd.query(SQL_TRANCAR_ATENDIMENTO, [tenantId]);
  if ((rows[0] as { tomado?: unknown } | undefined)?.tomado !== true) throw new LigacaoRecusadaError("outra_corrida");
  try {
    return await trabalho();
  } finally {
    await bd.query(SQL_DESTRANCAR_ATENDIMENTO, [tenantId]);
  }
}

export function ligarAtendimento(o: {
  readonly bd: Ligacao;
  readonly cofre: CofreDaLigacao;
  readonly provisionador: { recolherConta(tenantId: string, conhecida: ContaDeAtendimento | null, nomeDaLoja?: string): Promise<ContaRecolhida> };
  readonly tenantId: string;
}): Promise<ResultadoDaLigacao> {
  return comTranca(o.bd, o.tenantId, async () => {
    // Antes do Chatwoot: um identificador mal escrito criava lá uma conta de ninguém.
    const loja = await lojaDo(o.bd, o.tenantId);
    if (loja.estado === "encerrado") throw new LigacaoRecusadaError("loja_encerrada");
    if ((await noTenant(o.bd, o.tenantId, SQL_REGISTO_FECHADO, [o.tenantId])).length > 0) throw new LigacaoRecusadaError("registo_fechado");
    const conhecida = await contaDaLoja(o.bd, o.tenantId);
    const r = await o.provisionador.recolherConta(o.tenantId, conhecida, loja.nome);
    const certos: Record<FamiliaDoAtendimento, string> = {
      chatwoot_bot_token: r.tokenDoBot,
      chatwoot_user_token: r.tokenDoUtilizador,
      chatwoot_bot_secret: r.segredoDoBot,
    };
    const lidos = await lerOsTres(o.cofre, o.tenantId);
    const gravados: FamiliaDoAtendimento[] = [];
    for (const familia of FAMILIAS_DO_ATENDIMENTO) {
      const ref = referencia(familia, o.tenantId);
      if (lidos.get(ref) === certos[familia]) continue;
      await o.cofre.gravar(ref, certos[familia]);
      gravados.push(familia);
    }
    if (conhecida === null) {
      await noTenant(o.bd, o.tenantId, SQL_GUARDAR_CONTA, [
        o.tenantId, PROVEDORES[0], r.conta.accountId, r.conta.inboxId, r.conta.botId, r.conta.providerUserId,
        referencia("chatwoot_bot_token", o.tenantId), referencia("chatwoot_user_token", o.tenantId),
      ]);
    }
    const conta = conhecida !== null ? "existia" : r.criada ? "criada" : "retomada";
    return { accountId: r.conta.accountId, conta, gravados };
  });
}

/** O que falta à loja, pela ordem da conta e dos três segredos. Vazio: está completa. */
export async function verificarAtendimento(o: {
  readonly bd: Ligacao;
  readonly cofre: Pick<CofreDaLigacao, "ler">;
  readonly tenantId: string;
}): Promise<readonly FaltaDoAtendimento[]> {
  const faltas: FaltaDoAtendimento[] = [];
  if ((await contaDaLoja(o.bd, o.tenantId)) === null) faltas.push("conta");
  const lidos = await lerOsTres(o.cofre, o.tenantId);
  return [...faltas, ...FAMILIAS_DO_ATENDIMENTO.filter((f) => !lidos.has(referencia(f, o.tenantId)))];
}

/** Apaga os três segredos desta loja. Idempotente. Sem perguntar nada: quem chama já decidiu. */
export async function apagarSegredosDoAtendimento(cofre: Pick<CofreDaLigacao, "apagar">, tenantId: string): Promise<void> {
  for (const familia of FAMILIAS_DO_ATENDIMENTO) await cofre.apagar(referencia(familia, tenantId));
}

/**
 * O `retirar` do comando. **Só numa loja que ainda não abriu ou já se encerrou**:
 * sem os segredos, quem pede uma pessoa fica sem resposta, e uma loja suspensa volta
 * a `ativo` sem passar pelo gate. A conta e a linha
 * ficam, e o `ligar` repõe os segredos.
 */
export function retirarSegredos(o: {
  readonly bd: Ligacao;
  readonly cofre: Pick<CofreDaLigacao, "apagar">;
  readonly tenantId: string;
}): Promise<void> {
  return comTranca(o.bd, o.tenantId, async () => {
    const estado = await estadoDaLoja(o.bd, o.tenantId);
    if (estado !== "onboarding" && estado !== "encerrado") throw new LigacaoRecusadaError("loja_em_uso");
    await apagarSegredosDoAtendimento(o.cofre, o.tenantId);
  });
}

export const SQL_APAGAR_CONTA = `DELETE FROM platform.handoff_accounts WHERE tenant_id = $1 AND provedor = $2`;

/**
 * Desfaz o `ligarAtendimento` de uma loja que ficou pelo caminho (KAM-530), tenha
 * ele acabado ou parado a meio. **A conta acha-se pelo nome e pelo utilizador**, que derivam
 * do *tenant*, e é por isso que nunca apaga a de outra loja. Com a linha a apontar
 * para uma conta com outro nome, recusa. Repete-se sem efeito.
 *
 * `bd` é do `kamba_batch`: o `kamba_app` não apaga a linha. O utilizador da conta
 * fica no Chatwoot, sem conta nenhuma, como na purga.
 *
 * `contaPorProcurar`: não se achou conta nenhuma, e a lista do Chatwoot está partida. Pode ter ficado uma, vazia.
 */
export function desfazerAtendimento(o: {
  readonly bd: Ligacao;
  readonly cofre: Pick<CofreDaLigacao, "apagar">;
  readonly arquivo: {
    contasDaLoja(tenantId: string): Promise<{ readonly contas: readonly number[]; readonly listaPartida: boolean }>;
    nomeDe(accountId: number): Promise<string | null>;
    apagarConta(accountId: number): Promise<unknown>;
    esperarQueDesapareca(accountId: number): Promise<void>;
  };
  readonly tenantId: string;
}): Promise<{ readonly contaPorProcurar: boolean }> {
  return comTranca(o.bd, o.tenantId, async () => {
    if ((await estadoDaLoja(o.bd, o.tenantId)) !== "onboarding") throw new LigacaoRecusadaError("loja_em_uso");
    const registada = await contaDaLoja(o.bd, o.tenantId);
    const achadas = await o.arquivo.contasDaLoja(o.tenantId);
    const contas = new Set(achadas.contas);
    if (registada !== null) {
      const nome = await o.arquivo.nomeDe(registada.accountId);
      if (nome !== null && tenantDaConta(nome) !== o.tenantId) throw new LigacaoRecusadaError("conta_de_outra");
      if (nome !== null) contas.add(registada.accountId);
    }
    for (const conta of contas) await o.arquivo.apagarConta(conta);
    // Antes de apagar a linha e os segredos: se não desaparecer, a volta seguinte ainda sabe que há o que apagar.
    for (const conta of contas) await o.arquivo.esperarQueDesapareca(conta);
    await apagarSegredosDoAtendimento(o.cofre, o.tenantId);
    await noTenant(o.bd, o.tenantId, SQL_APAGAR_CONTA, [o.tenantId, PROVEDORES[0]]);
    return { contaPorProcurar: achadas.listaPartida && contas.size === 0 && registada === null };
  });
}
