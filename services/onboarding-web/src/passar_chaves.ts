/**
 * Depois de trocar uma chave de cifra: passa o que está guardado para a chave nova (KAM-577).
 *
 *     node services/onboarding-web/src/passar_chaves.ts --chave kek_contact_dek [--contar]
 *     node services/onboarding-web/src/passar_chaves.ts --lojas
 *
 * | Chave | Onde corre | Porque |
 * |---|---|---|
 * | `kek_contact_dek`, `kek_contacto_dono` | `onboarding-lote` | tem a chave, a lista das lojas e os dois papéis |
 * | `pepper_contact_hmac` | `onboarding-web` | o lote não a tem. É uma chave de pesquisa, não de cifra: refaz-se a pesquisa de cada contacto |
 * | `pepper_onboarding_ident` | `onboarding-web` | também é de pesquisa: refaz-se a partir do telefone e do NIF cifrados, com as duas chaves de baixo (KAM-618) |
 * | `kek_telefone_do_caso`, `kek_dados_do_caso` | `onboarding-web` | o lote não as recebe (decisão do fundador de 2026-11-20): a lista das lojas chega pela entrada, da saída do `--lojas` |
 *
 * Escreve as contagens no registo, uma por linha, e nunca um valor. Sai com 0 quando nada ficou por passar nem por abrir: **só então
 * se tira a chave antiga** (`docs/runbooks/RB-K07-rotacao-de-segredos.md`). Sai com 3 se ficou alguma coisa, e com 1 se
 * falhou. `--largar-telefones` só serve à `pepper_contact_hmac`: apaga a pesquisa por telefone dos contactos de que não
 * guardamos o número, que não se pode refazer; esses contactos continuam a reconhecer-se pelo identificador da Meta. Com `--contar` não escreve nada na base. Repetir não faz nada a mais.
 */

import { parseArgs } from "node:util";

import { sairQuandoCair } from "@kamba/core-ts";
import { Identidade, EnvKeyProvider } from "@kamba/core-ts/identity";
import { anelDoPepper, anelDosDados, lerAnelDoTelefone } from "@kamba/core-ts/inscricao";
import {
  PASSAGEM_VAZIA,
  passarContactosDoDono,
  passarDadosDoCaso,
  passarPesquisaDoCaso,
  passarTelefonesDoCaso,
  type ResultadoDaPassagem,
  somarPassagens,
} from "@kamba/core-ts/keyring";
import { instalar } from "@kamba/core-ts/logger";
import { EnvSecretProvider, isAmbiente } from "@kamba/core-ts/secrets";
import pg from "pg";

import { SERVICE } from "./meta.ts";

export const CHAVES = ["kek_contact_dek", "kek_contacto_dono", "kek_telefone_do_caso", "kek_dados_do_caso", "pepper_contact_hmac", "pepper_onboarding_ident"] as const;
export type Chave = (typeof CHAVES)[number];

/** Uma loja em registo já tem o telefone e o NIF cifrados, e só ganha linha na `tenants` depois de aprovada. */
export const SQL_LOJAS = "SELECT id::text AS id FROM (SELECT id FROM platform.tenants UNION SELECT tenant_id FROM platform.onboarding_case) t ORDER BY id";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** O que falta para correr, pelo código que sai no registo. */
export class FaltaError extends Error {
  readonly code: string;
  constructor(code: string) {
    super(code);
    this.code = code;
  }
}

type Registo = Pick<ReturnType<typeof instalar>, "info" | "excepcao">;

/** A lista que o outro processo lê, pelo registo. Acaba na contagem: cortada a meio, a passagem parecia completa sem o ser. */
export function escreverLojas(log: Registo, lojas: readonly string[]): void {
  for (const loja of lojas) log.info({ outcome: "loja_a_passar", tenant_id: loja });
  log.info({ outcome: `lojas_a_passar_${lojas.length}` });
}

/** O contrário do `escreverLojas`. As outras linhas do registo não contam. */
export function lerLojas(entrada: string): string[] {
  const lojas: string[] = [];
  let total: number | null = null;
  for (const texto of entrada.split("\n").filter((l) => l.trim() !== "")) {
    let linha: { outcome?: unknown; tenant_id?: unknown } | null;
    try {
      linha = JSON.parse(texto);
    } catch {
      throw new FaltaError("lista_de_lojas_estranha");
    }
    const outcome = String(linha?.outcome);
    if (outcome === "loja_a_passar") {
      if (typeof linha?.tenant_id !== "string" || !UUID.test(linha.tenant_id)) throw new FaltaError("lista_de_lojas_estranha");
      lojas.push(linha.tenant_id);
    }
    const fim = /^lojas_a_passar_(\d+)$/.exec(outcome);
    if (fim !== null) total = Number(fim[1]);
  }
  if (total !== lojas.length) throw new FaltaError("lista_de_lojas_cortada");
  if (lojas.length === 0) throw new FaltaError("sem_lojas");
  return lojas;
}

/** Uma linha por contagem: `vistas_4`, `passadas_1`, `ilegiveis_0`, `por_passar_0`. */
function escreverContagens(log: Registo, chave: Chave, r: ResultadoDaPassagem): void {
  for (const [nome, n] of [["vistas", r.vistas], ["passadas", r.passadas], ["ilegiveis", r.ilegiveis], ["por_passar", r.porPassar]] as const) {
    log.info({ outcome: `${nome}_${n}`, tool: chave });
  }
}

type Cliente = Pick<pg.Client, "query">;

/** As lojas pela ligação do lote, que as vê todas. Outra lia uma lista vazia, e a passagem parecia acabada. */
export async function lerLojasDaBase(lote: Cliente): Promise<string[]> {
  await exigirPapel(lote, "kamba_batch");
  const { rows } = await lote.query(SQL_LOJAS);
  return rows.map((l: { id: string }) => l.id);
}

async function exigirPapel(cliente: Cliente, papel: string): Promise<void> {
  const { rows } = await cliente.query("SELECT current_user::text AS papel");
  if (rows[0]?.papel !== papel) throw new FaltaError("papel_errado");
}

/** Uma ligação por papel, aberta só se a chave pedida a usa. */
export interface Portas {
  readonly env: Readonly<Record<string, string | undefined>>;
  ligar(variavel: string): Promise<Cliente>;
  entrada(): Promise<string>;
}

export const SQL_VERSOES_DA_PESQUISA = "SELECT kid, estado FROM platform.hmac_key_versions WHERE estado IN ('actual', 'anterior')";

/** A chave com que se procura um contacto: regista a nova, refaz a pesquisa de cada loja, e retira a antiga no fim. */
async function passarPesquisa(o: {
  readonly identidade: Identidade;
  readonly sql: Cliente;
  readonly lojas: readonly string[];
  readonly kid: string;
  readonly soContar: boolean;
  readonly largar: boolean;
}): Promise<ResultadoDaPassagem> {
  const { identidade, sql, kid } = o;
  if (!o.soContar) await identidade.iniciarRotacao(sql as never, kid);
  let total = PASSAGEM_VAZIA;
  for (const loja of o.lojas) {
    if (o.soContar) {
      const falta = await identidade.porRodar(sql as never, loja, kid);
      total = somarPassagens(total, { ...PASSAGEM_VAZIA, vistas: falta.bsuids + falta.telefones, porPassar: falta.bsuids + falta.telefones });
      continue;
    }
    const r = await identidade.rekeyLookup(sql as never, loja, kid, { telefonesSemCifra: o.largar ? "largar" : "manter" });
    const passadas = r.bsuidsRodados + r.telefonesRodados + r.telefonesLargados;
    const porPassar = r.porRodar.bsuids + r.porRodar.telefones;
    total = somarPassagens(total, { vistas: passadas + porPassar, passadas, ilegiveis: 0, porPassar });
  }
  if (!o.soContar && total.porPassar === 0) await identidade.concluirRotacao(sql as never);
  // A versão registada na base também conta: enquanto a anterior lá estiver, a pesquisa ainda a pede ao cofre.
  const { rows } = await sql.query(SQL_VERSOES_DA_PESQUISA);
  const porRegistar = rows.filter((v: { kid: string; estado: string }) => v.kid !== kid || v.estado !== "actual").length;
  return { ...total, porPassar: total.porPassar + porRegistar };
}

export async function passar(chave: Chave, p: Portas, soContar: boolean, largar = false): Promise<ResultadoDaPassagem> {
  const ambiente = p.env["KAMBA_ENV"];
  if (!isAmbiente(ambiente)) throw new FaltaError("sem_ambiente");
  const env = p.env as NodeJS.ProcessEnv;
  const cofre = new EnvSecretProvider({ ambiente, env });
  if (chave === "kek_contacto_dono") {
    return passarContactosDoDono({ sql: (await p.ligar("KAMBA_LOTE_DB_URL")) as never, cofre, soContar });
  }
  if (chave === "kek_contact_dek") {
    const identidade = await Identidade.arrancar({ chaves: new EnvKeyProvider({ ambiente, env }), env, soLeEndpoints: true });
    const lote = await p.ligar("KAMBA_LOTE_DB_URL");
    const identidades = await p.ligar("KAMBA_LOTE_IDENTITY_DB_URL");
    await exigirPapel(identidades, "kamba_identity");
    let total = PASSAGEM_VAZIA;
    for (const loja of await lerLojasDaBase(lote)) {
      const r = await identidade.reembrulharDeks(identidades as never, loja, { soContar });
      total = somarPassagens(total, { ...r, ilegiveis: r.ilegiveis.length });
    }
    return total;
  }
  const lojas = lerLojas(await p.entrada());
  if (chave === "pepper_contact_hmac") {
    const [kid = ""] = await cofre.versions("pepper_contact_hmac");
    const identidade = await Identidade.arrancar({ chaves: new EnvKeyProvider({ ambiente, env }), env, soLeEndpoints: true });
    const sql = await p.ligar("ONBOARDING_IDENTITY_DB_URL");
    await exigirPapel(sql, "kamba_identity");
    return passarPesquisa({ identidade, sql, lojas, kid, soContar, largar });
  }
  // O `kamba_app` é de vários serviços e não escreve o telefone do dono: passa-o o papel que já troca o número (0205).
  const sql = await p.ligar("ONBOARDING_IDENTITY_DB_URL");
  await exigirPapel(sql, "kamba_identity");
  const lerDados = async () => anelDosDados("kek_dados_do_caso", await cofre.getRing("kek_dados_do_caso"));
  let daLoja: (tenantId: string) => Promise<ResultadoDaPassagem>;
  if (chave === "kek_telefone_do_caso") {
    const anel = await lerAnelDoTelefone(cofre);
    daLoja = (tenantId) => passarTelefonesDoCaso({ sql: sql as never, tenantId, anel, soContar });
  } else if (chave === "kek_dados_do_caso") {
    const anel = await lerDados();
    daLoja = (tenantId) => passarDadosDoCaso({ sql: sql as never, tenantId, anel, soContar });
  } else {
    const [pepper, telefone, dados] = [await anelDoPepper(cofre), await lerAnelDoTelefone(cofre), await lerDados()];
    daLoja = (tenantId) => passarPesquisaDoCaso({ sql: sql as never, tenantId, pepper, telefone, dados, soContar });
  }
  let total = PASSAGEM_VAZIA;
  for (const loja of lojas) total = somarPassagens(total, await daLoja(loja));
  return total;
}

/** O código de saída: 0 só quando a chave antiga já não abre nada que faça falta. */
export function saida(r: ResultadoDaPassagem): number {
  return r.porPassar === 0 && r.ilegiveis === 0 ? 0 : 3;
}

async function principal(log: Registo): Promise<void> {
  const { values } = parseArgs({
    options: { chave: { type: "string" }, contar: { type: "boolean", default: false }, lojas: { type: "boolean", default: false },
      "largar-telefones": { type: "boolean", default: false },
    },
  });
  const abertas: pg.Client[] = [];
  const portas: Portas = {
    env: process.env,
    async ligar(variavel) {
      const url = process.env[variavel]?.trim();
      if (!url) throw new FaltaError("sem_ligacao");
      const cliente = new pg.Client({
        connectionString: url,
        connectionTimeoutMillis: 10_000,
        statement_timeout: 30_000,
        lock_timeout: 10_000,
        idle_in_transaction_session_timeout: 60_000,
        application_name: "passar-chaves",
      });
      sairQuandoCair(cliente, "ligacao_perdida", log);
      await cliente.connect();
      abertas.push(cliente);
      return cliente;
    },
    async entrada() {
      if (process.stdin.isTTY) throw new FaltaError("sem_lojas");
      let texto = "";
      for await (const pedaco of process.stdin.setEncoding("utf8")) texto += pedaco as string;
      return texto;
    },
  };
  try {
    if (values.lojas) {
      escreverLojas(log, await lerLojasDaBase(await portas.ligar("KAMBA_LOTE_DB_URL")));
      return;
    }
    const chave = CHAVES.find((c) => c === values.chave);
    if (chave === undefined) throw new FaltaError("chave_desconhecida");
    const r = await passar(chave, portas, values.contar, values["largar-telefones"]);
    escreverContagens(log, chave, r);
    process.exitCode = saida(r);
  } finally {
    await Promise.allSettled(abertas.map((c) => c.end()));
  }
}

if (import.meta.main) {
  const log = instalar(SERVICE);
  principal(log).catch((erro: unknown) => {
    log.error({ outcome: "passar_chaves_falhou", error_code: erro instanceof FaltaError ? erro.code : erro instanceof Error ? erro.name : "desconhecido" });
    process.exitCode = 1;
  });
}
