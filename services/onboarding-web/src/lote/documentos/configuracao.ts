/**
 * O interruptor da entrega dos documentos da loja nova, e o que ele pede (KAM-531).
 *
 * Fora de `prod`, `KAMBA_DOCUMENTOS_DA_LOJA=ligada` chega. **Em `prod` recusa sem o parecer**: são
 * documentos de identidade, e onde e durante quanto tempo se guardam depende da resposta do advogado
 * (KAM-104, a confirmar por parecer). Pede-se a referência do parecer e o prazo escritos na
 * configuração, e o prazo de `prod` não tem valor por omissão.
 */

import { LIMIARES_POR_OMISSAO } from "@kamba/core-ts/kyc";

export const VARIAVEIS_DOS_DOCUMENTOS = {
  flag: "KAMBA_DOCUMENTOS_DA_LOJA",
  /** A referência do parecer que autoriza guardar os documentos. Só `prod` a pede. */
  parecer: "KAMBA_DOCUMENTOS_PARECER",
  /** Os dias até apagar os documentos de um registo recusado, abandonado ou cancelado. */
  dias: "KAMBA_DOCUMENTOS_DIAS_DE_GUARDA",
  conversor: "KAMBA_CONVERSOR_URL",
  antivirus: "KAMBA_ANTIVIRUS",
  /** O endereço interno do `onboarding-web`, que manda os SMS ao dono. */
  web: "KAMBA_ONBOARDING_WEB_URL",
} as const;

/** A chave que cifra os ficheiros e o que se leu deles. */
export const REF_KEK_DOS_DOCUMENTOS = "kek_documentos_da_loja";

type Ambiente = Readonly<Record<string, string | undefined>>;

/** A flag, e mais nada. O `onboarding-web` lê a mesma. */
export function documentosLigados(env: Ambiente): boolean {
  return env[VARIAVEIS_DOS_DOCUMENTOS.flag]?.trim() === "ligada";
}

/**
 * O que o `onboarding-web` pergunta: a entrega abre-se? Em produção pede também o parecer, como o lote: sem
 * isso o registo levava o dono a uma página que não o podia servir. Devolve a variável que falta, ou `null`.
 */
export function entregaFechada(ambiente: "dev" | "staging" | "prod", env: Ambiente): string | null {
  const parecer = env[VARIAVEIS_DOS_DOCUMENTOS.parecer] ?? "";
  return ambiente === "prod" && parecer.trim().length < 5 ? VARIAVEIS_DOS_DOCUMENTOS.parecer : null;
}

/** A flag está ligada e falta o que ela pede. Diz a variável, e nunca o valor. */
export class DocumentosPorConfigurarError extends Error {
  override readonly name = "DocumentosPorConfigurarError";
  readonly variavel: string;
  constructor(variavel: string) {
    super(`a ${VARIAVEIS_DOS_DOCUMENTOS.flag} esta ligada e falta ou nao serve ${variavel}`);
    this.variavel = variavel;
  }
}

export interface ConfiguracaoDosDocumentos {
  readonly diasAtePurga: number;
  readonly conversor: string;
  readonly antivirus: { readonly host: string; readonly porta: number };
  readonly web: string;
}

function lerVariavel(env: Ambiente, nome: string): string {
  return (env[nome] ?? "").trim();
}

function endereco(nome: string, valor: string): string {
  if (!/^http:\/\/[a-z0-9.-]+(:\d{1,5})?$/.test(valor)) throw new DocumentosPorConfigurarError(nome);
  return valor;
}

/** `null` com a flag desligada. Ligada e mal configurada, levanta. */
export function lerDocumentos(ambiente: "dev" | "staging" | "prod", env: Ambiente): ConfiguracaoDosDocumentos | null {
  if (!documentosLigados(env)) return null;
  const falta = entregaFechada(ambiente, env);
  if (falta !== null) throw new DocumentosPorConfigurarError(falta);
  const v = VARIAVEIS_DOS_DOCUMENTOS;
  const prazo = lerVariavel(env, VARIAVEIS_DOS_DOCUMENTOS.dias);
  const dias = prazo === "" && ambiente !== "prod" ? LIMIARES_POR_OMISSAO.diasAtePurga : Number(prazo || "0");
  if (!Number.isInteger(dias) || dias < 1 || dias > 3_650) throw new DocumentosPorConfigurarError(v.dias);
  const conversor = endereco(v.conversor, lerVariavel(env, VARIAVEIS_DOS_DOCUMENTOS.conversor));
  const web = endereco(v.web, lerVariavel(env, VARIAVEIS_DOS_DOCUMENTOS.web));
  const [, host, porta] = /^([a-z0-9.-]+):(\d{1,5})$/.exec(lerVariavel(env, VARIAVEIS_DOS_DOCUMENTOS.antivirus)) ?? [];
  if (host === undefined || porta === undefined) throw new DocumentosPorConfigurarError(v.antivirus);
  return { diasAtePurga: dias, conversor, antivirus: { host, porta: Number(porta) }, web };
}
