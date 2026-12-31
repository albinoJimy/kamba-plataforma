/**
 * Passar para a chave actual o que está cifrado na base (KAM-577).
 *
 * ```text
 * passarContactosDoDono   owner_contacts.endereco_enc                      kek_contacto_dono      kamba_batch
 * passarTelefonesDoCaso   onboarding_case.phone_enc,                       kek_telefone_do_caso   kamba_identity, uma loja
 *                         owner_phone_changes.telefone_enc
 * passarDadosDoCaso       onboarding_case.nif_enc e email_enc              kek_dados_do_caso      kamba_identity, uma loja
 * passarPesquisaDoCaso    onboarding_case.nif_hmac e phone_hmac,           pepper_onboarding_ident  kamba_identity, uma loja
 *                         owner_phone_changes.telefone_hmac
 * ```
 *
 * O anel guarda duas versões. Sem isto, a segunda troca da `kek_telefone_do_caso` deixava os donos sem entrar no painel
 * (é a esse número que vai o código), e a da `kek_contacto_dono` deixava-os sem avisos. As DEK dos contactos passam-se
 * no `Identidade.reembrulharDeks`, e os *tokens* da Meta no `recifrarTokensGuardados`.
 *
 * Cada linha é uma escrita condicionada ao criptograma lido: corta-se a meio, repete-se, e uma escrita feita entretanto
 * ganha. **Abre tudo**, o que já está na actual incluído. Um criptograma que não abre conta-se e não se toca.
 *
 * As duas chaves do registo ficam onde o fundador as pôs, no `onboarding-web`, e nunca no processo de lote: por isso
 * correm como `kamba_identity`, uma loja de cada vez, e a lista das lojas vem de fora.
 */

import { Buffer } from "node:buffer";

import { cifraDoContacto, REF_KEK_DO_CONTACTO } from "../avisos/cifra.ts";
import { cifrarDadoDoCaso, DadosDoCasoError, decifrarDadoDoCaso, type AnelDosDados } from "../inscricao/dados_do_caso.ts";
import { IdentificadorInvalidoError, Nif, Telefone } from "../inscricao/identificadores.ts";
import type { Anel as AnelDoPepper } from "../inscricao/segredos.ts";
import {
  cifrarTelefoneDoCaso,
  decifrarTelefoneDoCaso,
  TelefoneCifradoInvalidoError,
  type AnelDoTelefone,
} from "../inscricao/telefone_do_caso.ts";
import { kidDoCriptograma, TokenCifradoInvalidoError } from "../onboarding/cifra.ts";
import type { SecretProvider } from "../secrets/port.ts";
import { comTenant } from "../tenant_guard/index.ts";
import { RecifraSemPapelDeLoteError, SQL_PAPEL_ATRAVESSA_TENANTS } from "./tokens.ts";

/** O que uma passagem fez, em contagens. `porPassar` lê-se da base no fim, e não do que se julga ter feito. */
export interface ResultadoDaPassagem {
  readonly vistas: number;
  readonly passadas: number;
  /** As que nenhuma versão do anel abre. */
  readonly ilegiveis: number;
  /** As que não estão sob a versão actual, ilegíveis incluídas. */
  readonly porPassar: number;
}

export const PASSAGEM_VAZIA: ResultadoDaPassagem = { vistas: 0, passadas: 0, ilegiveis: 0, porPassar: 0 };

export function somarPassagens(a: ResultadoDaPassagem, b: ResultadoDaPassagem): ResultadoDaPassagem {
  return {
    vistas: a.vistas + b.vistas,
    passadas: a.passadas + b.passadas,
    ilegiveis: a.ilegiveis + b.ilegiveis,
    porPassar: a.porPassar + b.porPassar,
  };
}

interface Sql {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  query(sql: string, parametros?: readonly unknown[]): Promise<{ readonly rows: readonly any[] }>;
}

interface Linha {
  readonly id: string;
  readonly tenant_id: string;
  readonly cifra: Uint8Array;
}

/** O `kid` do cabeçalho, ou `null` num valor que não é um criptograma. */
export function kidGuardado(cifra: Uint8Array): string | null {
  try {
    return kidDoCriptograma(Buffer.from(cifra).toString("base64"));
  } catch {
    return null;
  }
}

/** Passa um conjunto de linhas. `recifrar` levanta um dos erros de cifra se o criptograma não abre. */
async function passarLinhas(o: {
  readonly linhas: readonly Linha[];
  readonly kid: string;
  readonly recifrar: (linha: Linha) => Promise<Uint8Array> | Uint8Array;
  readonly trocar: (linha: Linha, nova: Uint8Array) => Promise<number>;
  readonly soContar: boolean;
}): Promise<Omit<ResultadoDaPassagem, "porPassar">> {
  let passadas = 0;
  let ilegiveis = 0;
  for (const linha of o.linhas) {
    let nova: Uint8Array;
    try {
      nova = await o.recifrar(linha);
    } catch (erro) {
      if (
        !(
          erro instanceof TokenCifradoInvalidoError ||
          erro instanceof TelefoneCifradoInvalidoError ||
          erro instanceof DadosDoCasoError
        )
      ) {
        throw erro;
      }
      ilegiveis += 1;
      continue;
    }
    if (!o.soContar && kidGuardado(linha.cifra) !== o.kid) passadas += await o.trocar(linha, nova);
  }
  return { vistas: o.linhas.length, passadas, ilegiveis };
}

export const LOTE_DA_PASSAGEM = 100;
const ANTES_DO_PRIMEIRO = "00000000-0000-0000-0000-000000000000";

export const SQL_CONTACTOS_DO_DONO = `
  SELECT id::text AS id, tenant_id::text AS tenant_id, endereco_enc AS cifra
    FROM platform.owner_contacts
   WHERE id > $1::uuid AND endereco_enc IS NOT NULL
   ORDER BY id
   LIMIT $2
`;

export const SQL_TROCAR_CONTACTO_DO_DONO = `
  UPDATE platform.owner_contacts SET endereco_enc = $3
   WHERE id = $1::uuid AND endereco_enc = $2
  RETURNING id
`;

/** Os endereços dos donos, de todas as lojas. Só com uma ligação que as atravesse: com outra lia zero e parecia acabado. */
export async function passarContactosDoDono(o: {
  readonly sql: Sql;
  readonly cofre: Pick<SecretProvider, "getRing" | "versions">;
  readonly soContar?: boolean;
  readonly lote?: number;
}): Promise<ResultadoDaPassagem> {
  const { rows: papel } = await o.sql.query(SQL_PAPEL_ATRAVESSA_TENANTS);
  if (papel[0]?.atravessa !== true) throw new RecifraSemPapelDeLoteError();
  const cifra = cifraDoContacto(o.cofre);
  await cifra.conferir();
  const [kid = ""] = await o.cofre.versions(REF_KEK_DO_CONTACTO); // kamba:secrets-inventory dinamico a constante REF_KEK_DO_CONTACTO do avisos/cifra.ts e a dona do nome; alcanca kek_contacto_dono
  const lote = o.lote ?? LOTE_DA_PASSAGEM;
  let total = PASSAGEM_VAZIA;
  for (let cursor = ANTES_DO_PRIMEIRO; ; ) {
    const linhas = (await o.sql.query(SQL_CONTACTOS_DO_DONO, [cursor, lote])).rows as readonly Linha[];
    const feito = await passarLinhas({
      linhas,
      kid,
      soContar: o.soContar === true,
      recifrar: async (l) => cifra.cifrar(l.tenant_id, await cifra.decifrar(l.tenant_id, l.cifra)),
      trocar: async (l, nova) => (await o.sql.query(SQL_TROCAR_CONTACTO_DO_DONO, [l.id, l.cifra, nova])).rows.length,
    });
    total = somarPassagens(total, { ...feito, porPassar: 0 });
    const ultima = linhas.at(-1);
    if (ultima === undefined || linhas.length < lote) break;
    cursor = ultima.id;
  }
  let porPassar = 0;
  for (let cursor = ANTES_DO_PRIMEIRO; ; ) {
    const linhas = (await o.sql.query(SQL_CONTACTOS_DO_DONO, [cursor, lote])).rows as readonly Linha[];
    porPassar += linhas.filter((l) => kidGuardado(l.cifra) !== kid).length;
    const ultima = linhas.at(-1);
    if (ultima === undefined || linhas.length < lote) break;
    cursor = ultima.id;
  }
  return { ...total, porPassar };
}

/** Uma coluna do registo: como se lê, e como se troca só se ainda for a que se leu. */
interface Coluna {
  readonly ler: string;
  readonly trocar: string;
}

function coluna(tabela: "onboarding_case" | "owner_phone_changes", id: "id" | "change_id", nome: string): Coluna {
  return {
    ler:
      `SELECT ${id}::text AS id, tenant_id::text AS tenant_id, ${nome} AS cifra FROM platform.${tabela} ` +
      `WHERE tenant_id = $1::uuid AND ${nome} IS NOT NULL ORDER BY ${id}`,
    trocar:
      `UPDATE platform.${tabela} SET ${nome} = $4 ` +
      `WHERE tenant_id = $1::uuid AND ${id} = $2::uuid AND ${nome} = $3 RETURNING ${id}`,
  };
}

const COLUNAS_DO_TELEFONE = [
  coluna("onboarding_case", "id", "phone_enc"),
  coluna("owner_phone_changes", "change_id", "telefone_enc"),
] as const;

const COLUNAS_DOS_DADOS = {
  nif_enc: coluna("onboarding_case", "id", "nif_enc"),
  email_enc: coluna("onboarding_case", "id", "email_enc"),
} as const;

async function passarColuna(
  sql: Sql,
  tenantId: string,
  c: Coluna,
  kid: string,
  recifrar: (linha: Linha) => Uint8Array,
  soContar: boolean,
): Promise<ResultadoDaPassagem> {
  return comTenant(sql as never, tenantId, async () => {
    const ler = async () => (await sql.query(c.ler, [tenantId])).rows as readonly Linha[];
    const feito = await passarLinhas({
      linhas: await ler(),
      kid,
      soContar,
      recifrar,
      trocar: async (l, nova) => (await sql.query(c.trocar, [tenantId, l.id, l.cifra, nova])).rows.length,
    });
    return { ...feito, porPassar: (await ler()).filter((l) => kidGuardado(l.cifra) !== kid).length };
  });
}

/** O telefone do registo de uma loja e o de cada troca de número: é para um deles que vai o código de entrada. */
export async function passarTelefonesDoCaso(o: {
  readonly sql: Sql;
  readonly tenantId: string;
  readonly anel: AnelDoTelefone;
  readonly soContar?: boolean;
}): Promise<ResultadoDaPassagem> {
  let total = PASSAGEM_VAZIA;
  for (const c of COLUNAS_DO_TELEFONE) {
    const recifrar = (l: Linha) => {
      const caso = { tenantId: l.tenant_id, onboardingId: l.id };
      return cifrarTelefoneDoCaso(o.anel, caso, decifrarTelefoneDoCaso(o.anel, caso, l.cifra));
    };
    total = somarPassagens(total, await passarColuna(o.sql, o.tenantId, c, o.anel.kid, recifrar, o.soContar === true));
  }
  return total;
}

/** O NIF e o e-mail do registo de uma loja. */
export async function passarDadosDoCaso(o: {
  readonly sql: Sql;
  readonly tenantId: string;
  readonly anel: AnelDosDados;
  readonly soContar?: boolean;
}): Promise<ResultadoDaPassagem> {
  let total = PASSAGEM_VAZIA;
  for (const campo of ["nif_enc", "email_enc"] as const) {
    const recifrar = (l: Linha) => {
      const caso = { tenantId: l.tenant_id, onboardingId: l.id };
      const claro = decifrarDadoDoCaso(o.anel, caso, campo, l.cifra);
      return cifrarDadoDoCaso(o.anel, caso, campo, { revelar: () => claro });
    };
    total = somarPassagens(total, await passarColuna(o.sql, o.tenantId, COLUNAS_DOS_DADOS[campo], o.anel.kid, recifrar, o.soContar === true));
  }
  return total;
}

/** Uma pesquisa guardada, ao lado do criptograma de onde se refaz. `cifra` nula: não há de onde. */
interface LinhaDaPesquisa {
  readonly id: string;
  readonly tenant_id: string;
  readonly cifra: Uint8Array | null;
  readonly hmac: string;
}

interface Pesquisa {
  readonly ler: string;
  readonly trocar: string;
  /** Os HMAC do valor em claro com cada chave do anel, a actual primeiro. Levanta se o criptograma não abre. */
  readonly refazer: (l: LinhaDaPesquisa & { readonly cifra: Uint8Array }) => readonly string[];
}

/** Os erros de um valor que não se consegue ler: contam-se. Os outros param a passagem. */
const POR_LER = [TelefoneCifradoInvalidoError, DadosDoCasoError, IdentificadorInvalidoError] as const;

/**
 * A pesquisa do dono e do NIF, refeita com a chave actual (KAM-618).
 *
 * Um HMAC não diz com que chave se fez: abre-se o valor cifrado e faz-se de novo. O que está guardado só muda se for o da
 * chave anterior. Um que não é de nenhuma das duas **não se corrige**: conta-se como ilegível, e a chave antiga fica.
 *
 * Das trocas de número passam as que têm o número cifrado, e conta-se a última feita que não o tem (as de antes da
 * `0186`): é por ela que o dono entra, e completa-se quando ele escrever o número. As anteriores já não servem a ninguém.
 * O `device_hash` e o `ip_prefix_hash` ficam como estão: servem um dia, e não se podem refazer.
 *
 * Tudo numa transacção por loja: o número da loja e o do dono comparam-se um com o outro na base (`0216`).
 */
export async function passarPesquisaDoCaso(o: {
  readonly sql: Sql;
  readonly tenantId: string;
  readonly pepper: AnelDoPepper;
  readonly telefone: AnelDoTelefone;
  readonly dados: AnelDosDados;
  readonly soContar?: boolean;
}): Promise<ResultadoDaPassagem> {
  const doTelefone: Pesquisa["refazer"] = (l) =>
    new Telefone(decifrarTelefoneDoCaso(o.telefone, { tenantId: l.tenant_id, onboardingId: l.id }, l.cifra).revelar(), o.pepper).hmacs;
  const doCaso = (nome: "phone" | "nif", refazer: Pesquisa["refazer"]): Pesquisa => ({
    ler:
      `SELECT id::text AS id, tenant_id::text AS tenant_id, ${nome}_enc AS cifra, encode(${nome}_hmac, 'hex') AS hmac ` +
      "FROM platform.onboarding_case WHERE tenant_id = $1::uuid ORDER BY id",
    trocar:
      `UPDATE platform.onboarding_case SET ${nome}_hmac = decode($4, 'hex') ` +
      `WHERE tenant_id = $1::uuid AND id = $2::uuid AND ${nome}_hmac = decode($3, 'hex') RETURNING id`,
    refazer,
  });
  const pesquisas: readonly Pesquisa[] = [
    doCaso("phone", doTelefone),
    doCaso("nif", (l) =>
      new Nif(decifrarDadoDoCaso(o.dados, { tenantId: l.tenant_id, onboardingId: l.id }, "nif_enc", l.cifra), o.pepper).hmacs),
    {
      ler: `SELECT change_id::text AS id, tenant_id::text AS tenant_id, telefone_enc AS cifra, telefone_hmac AS hmac
              FROM platform.owner_phone_changes t
             WHERE tenant_id = $1::uuid AND (telefone_enc IS NOT NULL OR change_id = (
                     SELECT u.change_id FROM platform.owner_phone_changes u WHERE u.tenant_id = $1::uuid AND u.estado = 'feita'
                      ORDER BY u.decidido_at DESC, u.change_id DESC LIMIT 1))
             ORDER BY change_id`,
      trocar:
        "UPDATE platform.owner_phone_changes SET telefone_hmac = $4 " +
        "WHERE tenant_id = $1::uuid AND change_id = $2::uuid AND telefone_hmac = $3 RETURNING change_id",
      refazer: doTelefone,
    },
  ];
  return comTenant(o.sql as never, o.tenantId, async () => {
    let total = PASSAGEM_VAZIA;
    for (const p of pesquisas) {
      const linhas = (await o.sql.query(p.ler, [o.tenantId])).rows as readonly LinhaDaPesquisa[];
      let [passadas, ilegiveis, porPassar] = [0, 0, 0];
      for (const l of linhas) {
        let hmacs: readonly string[] = [];
        try {
          if (l.cifra !== null) hmacs = p.refazer({ ...l, cifra: l.cifra });
        } catch (erro) {
          if (!POR_LER.some((classe) => erro instanceof classe)) throw erro;
        }
        const [actual, anterior] = hmacs;
        if (l.hmac === actual) continue;
        porPassar += 1;
        if (actual === undefined || l.hmac !== anterior) ilegiveis += 1;
        else if (o.soContar !== true && (await trocarPesquisa(o.sql, p.trocar, [o.tenantId, l.id, l.hmac, actual]))) {
          passadas += 1;
          porPassar -= 1;
        }
      }
      total = somarPassagens(total, { vistas: linhas.length, passadas, ilegiveis, porPassar });
    }
    return total;
  });
}

/** `false` se a linha mudou entretanto, ou se outro registo vivo já tem este NIF com a chave nova: essa fica por passar. */
async function trocarPesquisa(sql: Sql, trocar: string, valores: readonly unknown[]): Promise<boolean> {
  await sql.query("SAVEPOINT pesquisa");
  try {
    const mudou = (await sql.query(trocar, valores)).rows.length === 1;
    await sql.query("RELEASE SAVEPOINT pesquisa");
    return mudou;
  } catch (erro) {
    if ((erro as { code?: unknown }).code !== "23505") throw erro;
    await sql.query("ROLLBACK TO SAVEPOINT pesquisa");
    return false;
  }
}
