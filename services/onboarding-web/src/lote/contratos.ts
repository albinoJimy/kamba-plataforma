/**
 * Os textos dos contratos que esta versão traz, propostos à base (KAM-546).
 *
 * Até conseguir uma vez: um texto novo só chega com uma imagem nova. **Propor não é publicar**: quem põe um texto em vigor é
 * uma pessoa, com a chave dela (`contrato_publicar`, revisão `0187`; `docs/runbooks/publicar-contratos.md`).
 */

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { TIPOS, canonizar, sha256DoConteudo } from "@kamba/core-ts/contratos";
import type { Logger } from "@kamba/core-ts/logger";

/** A raiz do repositório, na imagem e fora dela. */
const RAIZ = resolve(import.meta.dirname, "..", "..", "..", "..");

export const SQL_PROPOR = `
  INSERT INTO platform.contract_proposal AS p (tipo, versao, sha256, conteudo) VALUES ($1, $2, $3, $4)
  ON CONFLICT (tipo) DO UPDATE SET versao = excluded.versao, sha256 = excluded.sha256, conteudo = excluded.conteudo, proposto_em = now()
   WHERE (p.versao, p.sha256) IS DISTINCT FROM (excluded.versao, excluded.sha256)
  RETURNING tipo`;

export interface Proposta {
  readonly tipo: string;
  readonly versao: string;
  readonly sha256: Buffer;
  readonly conteudo: string;
}

/** A última versão de cada tipo no manifesto, com o texto conferido. Um que não bata deita fora os quatro. */
export function lerPropostas(raiz: string = RAIZ): Proposta[] {
  const { documentos } = JSON.parse(readFileSync(resolve(raiz, "gov", "contratos", "versoes.json"), "utf8")) as {
    readonly documentos: readonly { readonly tipo: string; readonly versao: string; readonly ficheiro: string; readonly sha256: string }[];
  };
  return TIPOS.map((tipo) => {
    const ultima = documentos.filter((d) => d.tipo === tipo).at(-1);
    if (ultima === undefined) throw new Error(`o manifesto nao tem ${tipo}`);
    const conteudo = canonizar(readFileSync(resolve(raiz, ultima.ficheiro), "utf8"));
    const sha256 = sha256DoConteudo(conteudo);
    if (sha256.toString("hex") !== ultima.sha256) throw new Error(`o texto de ${tipo} nao e o do manifesto`);
    return { tipo, versao: ultima.versao, sha256, conteudo };
  });
}

interface Base {
  query(texto: string, valores: readonly unknown[]): Promise<{ readonly rows: readonly unknown[] }>;
}

/** `false` se falhou, e quem chama repete. Falhar não pára o lote. */
export async function proporContratos(lote: Base, log: Pick<Logger, "info" | "error">, raiz?: string): Promise<boolean> {
  try {
    let novas = 0;
    for (const p of lerPropostas(raiz)) novas += (await lote.query(SQL_PROPOR, [p.tipo, p.versao, p.sha256, p.conteudo])).rows.length;
    if (novas > 0) log.info({ outcome: "contratos_propostos" });
    return true;
  } catch (erro) {
    log.error({ outcome: "contratos_por_propor", error_code: erro instanceof Error ? erro.name : "desconhecido" });
    return false;
  }
}
