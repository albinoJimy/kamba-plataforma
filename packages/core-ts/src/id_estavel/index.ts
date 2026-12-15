/**
 * `idEstavel(dominio, semente)` — o padrão P1 do ADR-L015, a gémea TypeScript de
 * `libs/py-core/src/kamba_core/id_estavel.py` (KAM-352).
 *
 * Um id derivado de um contador do *checkpoint* repete-se quando o contador reinicia,
 * e o id repetido cai na idempotência de um acto antigo (o 503 do HND em *staging* a
 * 2026-12-14). A semente é **imutável** — o id da mensagem que causou o acto —, nunca
 * um contador. O mesmo vector fixa as duas linguagens (`tests/id_estavel.test.ts` e
 * `libs/py-core/tests/test_id_estavel.py`).
 *
 * Com este ficheiro presente, o hook `.claude/hooks/padroes_e8.py` recusa, em TS, um
 * hash que derive um id de um `*Seq` (ADR-L015 §P8).
 */
import { createHash } from "node:crypto";

export function idEstavel(dominio: string, semente: string): string {
  // Só texto não vazio: um número na semente é quase sempre um contador, e um vazio
  // daria o mesmo id a todos os actos do domínio.
  if (typeof dominio !== "string" || dominio === "" || dominio.includes(":")) {
    throw new Error("dominio_invalido");
  }
  if (typeof semente !== "string" || semente === "") throw new Error("semente_invalida");
  return createHash("sha256").update(`${dominio}:${semente}`, "utf8").digest("hex");
}
