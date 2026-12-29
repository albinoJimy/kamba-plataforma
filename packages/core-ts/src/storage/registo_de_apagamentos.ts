/**
 * O registo dos apagamentos, guardado fora do servidor (KAM-576).
 *
 * Uma cópia da base tirada antes de um pedido não o tem: depois de a repor, a pessoa voltava e ninguém sabia que ela
 * se tinha apagado. Por isso cada pedido escreve-se noutro sítio mal se vê, e outra vez **antes** de se apagar a primeira linha, e o
 * `reaplicar_apagamentos.ts` lê-o de lá.
 *
 * ```text
 * apagamentos/{dsar_id}.json   só identificadores aleatórios e datas: nenhum nome, número nem texto
 * ```
 *
 * O destino é o da cópia dos ficheiros e da base, e as variáveis são as do armazenamento com o prefixo `KAMBA_COPIA_`.
 * **Ainda não há fornecedor** (KAM-575): sem elas não se guarda nada, e a métrica di-lo.
 */

import { lerConfig, VARIAVEIS, type CofreLeitor, type ProcessEnv } from "./config.ts";
import type { Motor } from "./motor.ts";
import { ObjectoInexistenteError } from "./port.ts";
import { MotorS3 } from "./s3.ts";

export const PREFIXO_DO_REGISTO = "apagamentos/";
const FORMATO = 1;
/** shortcut: uma listagem em memória; revê-se quando houver cinquenta mil pedidos em 35 dias. */
const MAXIMO_LISTADO = 100_000;

export interface ApagamentoRegistado {
  readonly dsarId: string;
  readonly tenantId: string;
  readonly contactId: string;
  /** Todas as fichas da pessoa: numa cópia anterior a juntarem-se, cada uma está inteira. */
  readonly fichas: readonly string[];
  readonly recebidoEm: Date;
  readonly prazoDias: number;
  readonly prazoEm: Date;
  readonly papel: string;
  /** Quando se escreveu: à chegada do pedido, e outra vez antes de se apagar. */
  readonly comecouEm: Date;
}

export interface RegistoFora {
  guardar(a: ApagamentoRegistado): Promise<void>;
  ler(): Promise<readonly ApagamentoRegistado[]>;
}

export class RegistoIlegivelError extends Error {
  override readonly name = "RegistoIlegivelError";
}

/** O destino de fora não respondeu ou recusou. Tem nome próprio para o registo não o confundir com o armazém da pilha. */
export class RegistoDeForaIndisponivelError extends Error {
  override readonly name = "RegistoDeForaIndisponivelError";
}

/** O mesmo motor, com as falhas do destino pelo nome. */
function deFora(motor: Pick<Motor, "put" | "get" | "list">): Pick<Motor, "put" | "get" | "list"> {
  const nomear = async <T>(pedido: Promise<T>): Promise<T> => {
    try {
      return await pedido;
    } catch (erro) {
      if (erro instanceof ObjectoInexistenteError) throw erro;
      throw new RegistoDeForaIndisponivelError("o registo dos apagamentos, fora do servidor, nao respondeu", { cause: erro });
    }
  };
  return { put: (...a) => nomear(motor.put(...a)), get: (...a) => nomear(motor.get(...a)), list: (...a) => nomear(motor.list(...a)) };
}

export function registoNoMotor(dado: Pick<Motor, "put" | "get" | "list">): RegistoFora {
  const motor = deFora(dado);
  return {
    async guardar(a) {
      // Junta às fichas que já lá estão: uma base reposta pode não ter uma delas, e uma cópia mais nova trazia-a de volta.
      const antes = await lerUm(motor, a.dsarId);
      const fichas = [...new Set([...a.fichas, ...(antes?.fichas ?? [])])];
      const corpo = Buffer.from(JSON.stringify({ formato: FORMATO, ...a, fichas }), "utf8");
      const meta = { contentType: "application/json", metadados: {} };
      await motor.put(`${PREFIXO_DO_REGISTO}${a.dsarId}.json`, (async function* () { yield corpo; })(), meta);
    },
    async ler() {
      const { itens, truncada } = await motor.list(PREFIXO_DO_REGISTO, MAXIMO_LISTADO);
      // Uma lista cortada ressuscitava alguém em silêncio.
      if (truncada) throw new RegistoIlegivelError("ha mais apagamentos registados do que os que se conseguem listar");
      const lidos: ApagamentoRegistado[] = [];
      for (const { chave } of itens) lidos.push(await lerChave(motor, chave));
      return lidos;
    },
  };
}

async function lerChave(motor: Pick<Motor, "get">, chave: string): Promise<ApagamentoRegistado> {
  const pedacos: Uint8Array[] = [];
  for await (const p of await motor.get(chave)) pedacos.push(p);
  return interpretar(Buffer.concat(pedacos).toString("utf8"));
}

async function lerUm(motor: Pick<Motor, "get">, dsarId: string): Promise<ApagamentoRegistado | null> {
  try {
    return await lerChave(motor, `${PREFIXO_DO_REGISTO}${dsarId}.json`);
  } catch (erro) {
    if (erro instanceof ObjectoInexistenteError) return null;
    throw erro;
  }
}

function interpretar(texto: string): ApagamentoRegistado {
  let l: Record<string, unknown>;
  try {
    l = JSON.parse(texto) as Record<string, unknown>;
  } catch {
    throw new RegistoIlegivelError("um registo de apagamento nao e JSON");
  }
  const cadeia = (nome: string): string => {
    const v = l[nome];
    if (typeof v !== "string" || v === "") throw new RegistoIlegivelError(`um registo de apagamento nao traz ${nome}`);
    return v;
  };
  const instante = (nome: string): Date => {
    const d = new Date(cadeia(nome));
    if (Number.isNaN(d.getTime())) throw new RegistoIlegivelError(`um registo de apagamento traz ${nome} ilegivel`);
    return d;
  };
  const fichas = l["fichas"];
  if (!Array.isArray(fichas) || fichas.length === 0 || !fichas.every((f) => typeof f === "string" && f !== "")) {
    throw new RegistoIlegivelError("um registo de apagamento nao traz as fichas");
  }
  if (l["formato"] !== FORMATO || !Number.isInteger(l["prazoDias"])) throw new RegistoIlegivelError("um registo de apagamento com outro formato");
  return {
    dsarId: cadeia("dsarId"), tenantId: cadeia("tenantId"), contactId: cadeia("contactId"), fichas, papel: cadeia("papel"),
    recebidoEm: instante("recebidoEm"), prazoEm: instante("prazoEm"), comecouEm: instante("comecouEm"), prazoDias: l["prazoDias"] as number,
  };
}

/** As variáveis do armazenamento, com o prefixo da cópia. `null` sem o endereço; com ele e o resto em falta, levanta. */
export function registoForaDoServidor(o: {
  readonly ambiente: "dev" | "staging" | "prod";
  readonly env: Readonly<ProcessEnv>;
  readonly secrets: CofreLeitor;
}): RegistoFora | null {
  const daCopia = Object.fromEntries(
    Object.values(VARIAVEIS).map((nome) => [nome, o.env[nome.replace(/^KAMBA_/, "KAMBA_COPIA_")]]),
  );
  if (!daCopia[VARIAVEIS.endpoint]?.trim()) return null;
  const config = lerConfig({ ambiente: o.ambiente, env: daCopia });
  const secrets = o.secrets;
  return registoNoMotor(
    new MotorS3({
      endpoint: config.endpoint,
      bucket: config.bucket,
      regiao: config.regiao,
      credenciais: async () => ({
        accessKeyId: await secrets.get("copia_storage_access_key_id"),
        secretAccessKey: await secrets.get("copia_storage_secret_access_key"),
      }),
    }),
  );
}
