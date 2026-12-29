/**
 * O registo dos apagamentos, guardado fora do servidor (KAM-576).
 *
 * Uma cópia da base tirada antes de um pedido não o tem: depois de a repor, a pessoa voltava e ninguém sabia que ela
 * se tinha apagado. Por isso cada pedido escreve-se noutro sítio **antes** de se apagar a primeira linha, e o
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
  /** Quando se começou a apagar. Uma cópia mais nova do que isto já tem o pedido. */
  readonly comecouEm: Date;
}

export interface RegistoFora {
  guardar(a: ApagamentoRegistado): Promise<void>;
  ler(): Promise<readonly ApagamentoRegistado[]>;
}

export class RegistoIlegivelError extends Error {
  override readonly name = "RegistoIlegivelError";
}

export function registoNoMotor(motor: Pick<Motor, "put" | "get" | "list">): RegistoFora {
  return {
    async guardar(a) {
      const corpo = Buffer.from(JSON.stringify({ formato: FORMATO, ...a }), "utf8");
      const meta = { contentType: "application/json", metadados: {} };
      await motor.put(`${PREFIXO_DO_REGISTO}${a.dsarId}.json`, (async function* () { yield corpo; })(), meta);
    },
    async ler() {
      const { itens, truncada } = await motor.list(PREFIXO_DO_REGISTO, MAXIMO_LISTADO);
      // Uma lista cortada ressuscitava alguém em silêncio.
      if (truncada) throw new RegistoIlegivelError("ha mais apagamentos registados do que os que se conseguem listar");
      const lidos: ApagamentoRegistado[] = [];
      for (const { chave } of itens) {
        const pedacos: Uint8Array[] = [];
        for await (const p of await motor.get(chave)) pedacos.push(p);
        lidos.push(interpretar(Buffer.concat(pedacos).toString("utf8")));
      }
      return lidos;
    },
  };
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
