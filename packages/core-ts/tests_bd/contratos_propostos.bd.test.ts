/** O lote propõe os textos dos contratos desta versão, e só propõe (KAM-546, revisão `0187`). */

import assert from "node:assert/strict";
import { cpSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { after, before, beforeEach, describe, it } from "node:test";

import pg from "pg";

import { lerPropostas, proporContratos } from "../../../services/onboarding-web/src/lote/contratos.ts";
import { ligar } from "./apoio.ts";

const RAIZ = resolve(import.meta.dirname, "..", "..", "..");

describe("os textos dos contratos que esta versão traz (KAM-546)", () => {
  let admin: pg.Client;
  let lote: pg.Client;
  const linhas: string[] = [];
  const log = {
    info: (c: Record<string, unknown>) => void linhas.push(String(c["outcome"])),
    error: (c: Record<string, unknown>) => void linhas.push(String(c["outcome"])),
  } as never;
  let copia: string;

  before(async () => {
    admin = await ligar("admin");
    lote = await ligar("batch");
    copia = mkdtempSync(join(tmpdir(), "contratos-"));
    cpSync(join(RAIZ, "gov", "contratos"), join(copia, "gov", "contratos"), { recursive: true });
  });
  beforeEach(async () => {
    linhas.length = 0;
    await admin.query("DELETE FROM platform.contract_proposal");
  });
  after(async () => {
    await admin.query("DELETE FROM platform.contract_proposal");
    rmSync(copia, { recursive: true });
    await Promise.all([admin.end(), lote.end()]);
  });

  const naBase = async (): Promise<string[]> =>
    (await admin.query("SELECT tipo || ' ' || versao || ' ' || encode(sha256, 'hex') AS l FROM platform.contract_proposal ORDER BY tipo")).rows.map((r) => r.l);

  it("propõe os quatro com o que está no repositório, e arrancar outra vez não faz nada", async () => {
    const publicadas = (await admin.query("SELECT count(*) AS n FROM platform.contract_document")).rows[0].n;
    assert.equal(await proporContratos(lote, log), true);
    const esperadas = lerPropostas().map((p) => `${p.tipo} ${p.versao} ${p.sha256.toString("hex")}`);
    assert.equal(esperadas.length, 4);
    assert.deepEqual(await naBase(), esperadas);
    await proporContratos(lote, log);
    assert.deepEqual(linhas, ["contratos_propostos"]);
    assert.equal((await admin.query("SELECT count(*) AS n FROM platform.contract_document")).rows[0].n, publicadas);
  });

  it("um texto que não bate com o manifesto não se propõe, nem os outros três", async () => {
    writeFileSync(join(copia, "gov", "contratos", "tos.md"), "Alguém mudou o texto.\n");
    assert.equal(await proporContratos(lote, log, copia), false, "o lote volta a tentar");
    assert.deepEqual([linhas, await naBase()], [["contratos_por_propor"], []]);
  });
});
