/**
 * Corrige o telefone de um cliente que o pediu (KAM-576). Corre-o quem opera, no ambiente do `worker-canal-entrada`:
 *
 *     node services/worker-canal/src/corrigir_telefone.ts --loja <tenant_id> --conversa <número no Chatwoot> --por <quem opera>
 *
 * e escreve o número certo duas vezes, uma por linha. O número entra pelo teclado, e não nos argumentos, que ficam no
 * histórico e na lista dos processos. O que conferir antes: o §5 de `docs/runbooks/apagamento-de-um-cliente.md`.
 *
 * Quem se corrige é quem escreveu nessa conversa, e não quem tem um número que alguém diz ser o seu: o Chatwoot não mostra o
 * telefone, e quem opera não via que o pedido vinha de outra pessoa.
 *
 * São dois passos em duas ligações, porque nenhum papel tem os dois privilégios: o cofre primeiro, o registo e o fecho do
 * pedido depois, juntos. Se parar entre um e outro, repetir o mesmo comando acaba o que faltava.
 *
 * O `rectificar_telefone` e o `auditar_rectificacao` do `kamba_core` são estes passos em Python, que não tem a cifra nem o
 * HMAC: por isso se escrevem aqui. A acção de auditoria e a entidade são as mesmas.
 *
 * Sai com 0 se ficou feito e 1 se não, com o porquê no registo. Nunca escreve um número.
 */

import { createInterface } from "node:readline";
import { parseArgs } from "node:util";

import { LIMITES_DA_ENTRADA, sairQuandoCair } from "@kamba/core-ts";
import { ContactoApagadoError, IdentificadorInvalidoError, TelefoneDeOutroContactoError, type ClienteDeIdentidade, type Identidade } from "@kamba/core-ts/identity";
import { type Logger, instalar } from "@kamba/core-ts/logger";
import { comTenant } from "@kamba/core-ts/tenant_guard";
import pg from "pg";

import { identidadeDaEntrada } from "./entrada.ts";
import { SERVICE } from "./meta.ts";

/** As fichas de quem escreve na conversa, com a viva à cabeça: as fusões deixam para trás o dono da loja e os pedidos. */
const SQL_FICHAS = `
  WITH RECURSIVE sobe(contacto, passos) AS (
      SELECT v.contact_id, 0 FROM platform.handoffs h
        JOIN platform.conversations v ON v.tenant_id = h.tenant_id AND v.id = h.conversation_id
       WHERE h.tenant_id = $1::uuid AND h.external_id = $2
      UNION
      SELECT c.merged_into, s.passos + 1 FROM sobe s
        JOIN platform.contacts c ON c.tenant_id = $1::uuid AND c.contact_id = s.contacto
       WHERE c.merged_into IS NOT NULL AND s.passos < 8
    ), fichas(contacto) AS (
      SELECT contacto FROM sobe
      UNION
      SELECT c.contact_id FROM fichas f JOIN platform.contacts c ON c.tenant_id = $1::uuid AND c.merged_into = f.contacto
    )
  SELECT c.contact_id::text, c.erased_at IS NOT NULL AS apagada, c.merged_into IS NULL AS viva
    FROM fichas f JOIN platform.contacts c ON c.tenant_id = $1::uuid AND c.contact_id = f.contacto
   ORDER BY viva DESC
`;
/** Quem manda na loja, ou confirma pagamentos: o número deles muda pelo painel, com a espera de lá (KAM-217, KAM-497). */
const SQL_DA_LOJA = `
  SELECT EXISTS (SELECT 1 FROM platform.tenants WHERE id = $1::uuid AND owner_contact_id = ANY($2::text[]::uuid[]))
      OR EXISTS (SELECT 1 FROM platform.payment_confirmers WHERE tenant_id = $1::uuid AND contact_id = ANY($2::text[]::uuid[]) AND ativo) AS da_loja
`;
const SQL_ABERTO = `
  SELECT dsar_id::text FROM platform.dsar_requests
   WHERE tenant_id = $1::uuid AND contact_id = ANY($2::text[]::uuid[]) AND tipo = 'rectificacao' AND estado <> 'concluido'
   ORDER BY recebido_at LIMIT 1
`;
/** O prazo é o dos outros pedidos (`PRAZO_INTERNO_DIAS`). O papel da KAMBÁ também (*proposta*, D9). */
const SQL_ABRIR = `
  INSERT INTO platform.dsar_requests (tenant_id, contact_id, tipo, estado, papel_kamba, prazo_dias, prazo_interno_at)
  VALUES ($1::uuid, $2::uuid, 'rectificacao', 'recebido', 'subcontratada', 30, now() + interval '30 days')
  RETURNING dsar_id::text
`;
const SQL_FECHAR = `
  UPDATE platform.dsar_requests SET estado = 'concluido', concluido_at = greatest(now(), recebido_at)
   WHERE tenant_id = $1::uuid AND dsar_id = $2::uuid AND estado <> 'concluido'
  RETURNING dsar_id
`;
const SQL_AUDITAR = `
  SELECT platform.audit_append($1::uuid, 'staff', $2, 'privacy.dsar_rectificado', 'dsar', $3, NULL, sha256($4::bytea))
`;

/** Porque não se corrigiu, pelo código que sai no registo. */
export class NaoSeCorrigeError extends Error {
  readonly code: string;
  constructor(code: string) {
    super(code);
    this.code = code;
  }
}

export interface Correccao {
  readonly app: ClienteDeIdentidade;
  readonly cofre: ClienteDeIdentidade;
  readonly identidade: Pick<Identidade, "contactoDoTelefone" | "corrigirTelefone">;
  readonly tenantId: string;
  readonly por: string;
  /** A conversa do Chatwoot em que a pessoa pediu: é ela que diz de quem é a ficha. */
  readonly conversa: string;
  readonly certo: string;
}

export async function corrigir(c: Correccao): Promise<{ readonly dsarId: string; readonly linhas: number }> {
  const { app, cofre, identidade, tenantId } = c;
  const daApp = async (sql: string, valores: readonly unknown[]) =>
    (await comTenant(app, tenantId, async () => await app.query(sql, valores))).rows as Record<string, unknown>[];

  const linhas = await daApp(SQL_FICHAS, [tenantId, c.conversa]);
  const viva = linhas[0];
  if (viva?.["viva"] !== true || linhas[1]?.["viva"] === true) throw new NaoSeCorrigeError("conversa_desconhecida");
  if (viva["apagada"] !== false) throw new NaoSeCorrigeError("cliente_apagado");
  const contactId = viva["contact_id"] as string;
  const fichas = linhas.map((l) => l["contact_id"] as string);
  if ((await daApp(SQL_DA_LOJA, [tenantId, fichas]))[0]?.["da_loja"] !== false) throw new NaoSeCorrigeError("pessoa_da_loja");
  // Antes de abrir o pedido, para uma recusa não deixar um aberto. O cofre volta a conferi-lo, trancado.
  const dono = await identidade.contactoDoTelefone(cofre, tenantId, c.certo);
  if (dono !== null && !fichas.includes(dono)) throw new TelefoneDeOutroContactoError();
  const dsarId = ((await daApp(SQL_ABERTO, [tenantId, fichas]))[0] ?? (await daApp(SQL_ABRIR, [tenantId, contactId]))[0])?.["dsar_id"] as string;

  let feito: Awaited<ReturnType<Identidade["corrigirTelefone"]>>;
  try {
    feito = await identidade.corrigirTelefone(cofre, tenantId, contactId, c.certo);
  } catch (erro) {
    // Apagada entretanto: já não há telefone que corrigir, e o pedido não pode ficar aberto para sempre.
    if (erro instanceof ContactoApagadoError) {
      await daApp(SQL_FECHAR, [tenantId, dsarId]);
      throw new NaoSeCorrigeError("cliente_apagado");
    }
    throw erro;
  }
  await comTenant(app, tenantId, async () => {
    // Quem o fecha é que audita: dois ao mesmo tempo não escrevem duas linhas.
    if ((await app.query(SQL_FECHAR, [tenantId, dsarId])).rows.length === 0) return;
    const texto = ["privacy.dsar_rectificado", feito.contactId, JSON.stringify({ dsar_id: dsarId, ja_era: feito.jaEra, linhas: feito.linhas })].join("\x1f");
    await app.query(SQL_AUDITAR, [tenantId, c.por, feito.contactId, Buffer.from(texto, "utf8")]);
  });
  return { dsarId, linhas: feito.linhas };
}

/** O número certo, escrito duas vezes e com o indicativo: um algarismo trocado dava a ficha a quem o tiver. */
export function numeroCerto(escritos: readonly string[]): string {
  const [um, outro] = escritos.map((l) => l.replace(/[\s-]/g, ""));
  if (um === undefined || !/^\+[1-9]\d{7,14}$/.test(um) || (um.startsWith("+244") && um.length !== 13)) throw new NaoSeCorrigeError("numero_mal_escrito");
  if (um !== outro) throw new NaoSeCorrigeError("numeros_diferentes");
  return um;
}

async function lerLinhas(quantas: number): Promise<string[]> {
  const linhas: string[] = [];
  for await (const linha of createInterface({ input: process.stdin })) {
    if (linha.trim() !== "") linhas.push(linha.trim());
    if (linhas.length === quantas) break;
  }
  if (linhas.length < quantas) throw new NaoSeCorrigeError("faltam_os_numeros");
  return linhas;
}

const UUID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;

async function principal(log: Logger): Promise<void> {
  const { values } = parseArgs({ options: { loja: { type: "string" }, por: { type: "string" }, conversa: { type: "string" } } });
  const { loja = "", por = "", conversa = "" } = values;
  if (!UUID.test(loja) || !/^\d{1,12}$/.test(conversa) || !/^[a-z0-9._-]{2,40}$/.test(por)) throw new NaoSeCorrigeError("argumentos");
  const certo = numeroCerto(await lerLinhas(2));
  const identidade = await identidadeDaEntrada(process.env);
  const ligar = async (variavel: string) => {
    const url = process.env[variavel]?.trim();
    if (!url) throw new NaoSeCorrigeError("falta_a_base");
    const bd = new pg.Client({ connectionString: url, ...LIMITES_DA_ENTRADA, application_name: "worker-canal:corrigir-telefone" });
    sairQuandoCair(bd, "ligacao_da_base_caiu", log);
    await bd.connect();
    return bd;
  };
  const app = await ligar("KAMBA_ENTRADA_DB_URL");
  const cofre = await ligar("KAMBA_CHR_IDENTITY_DB_URL");
  await corrigir({ app: app as never, cofre: cofre as never, identidade, tenantId: loja, por, conversa, certo });
  log.info({ outcome: "telefone_corrigido", tenant_id: loja });
}

if (import.meta.main) {
  const log = instalar(SERVICE);
  principal(log)
    .catch((erro: unknown) => {
      const codigo =
        erro instanceof NaoSeCorrigeError
          ? erro.code
          : erro instanceof TelefoneDeOutroContactoError
            ? "telefone_de_outro_contacto"
            : erro instanceof IdentificadorInvalidoError
              ? "numero_mal_escrito"
              : erro instanceof Error
                ? erro.name
                : "desconhecido";
      log.error({ outcome: "correccao_recusada", error_code: codigo });
      process.exitCode = 1;
    })
    .finally(() => process.exit());
}
