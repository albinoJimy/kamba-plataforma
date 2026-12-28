/**
 * Os adaptadores de base do canal do dono (KAM-211): a troca de telefone e o
 * contacto do número verificado.
 *
 * ## O papel é o `kamba_identity`, e só ele
 *
 * A `platform.definir_dono` é `SECURITY DEFINER` e o `EXECUTE` é só do
 * `kamba_identity` (revisão `0070`). Por isso o cliente que estes adaptadores
 * recebem é **uma ligação** desse papel — nunca um *pool* (o `comTenant`
 * recusa-o) e nunca o `kamba_app`, que recebe `42501`. O tenant vai para o
 * `app.tenant_id` da transacção e **não** para a função: ela lê-o só do
 * contexto, e um contacto de outro tenant não se encontra (`23503`).
 *
 * ## O contacto do número novo
 *
 * É o `resolveContact` do KAM-008 só com o telefone — o que o OTP acabou de
 * provar que pertence a quem o pediu. **Só com o telefone não há fusão** (uma
 * fusão precisa de dois identificadores a apontar para contactos diferentes), e
 * por isso um `contact.merged` aqui é uma incoerência: o adaptador recusa em vez
 * de o deixar cair sem ninguém o emitir.
 */

import type { ClienteDeIdentidade, Identidade } from "../identity/contactos.ts";
import type { DesafioGuardado, RepositorioDeOtp } from "../inscricao/contrato.ts";
import type { Telefone } from "../inscricao/identificadores.ts";
import type { ResultadoDeEnvio, Veredicto } from "../inscricao/otp.ts";
import { comTenant, type ClienteSql } from "../tenant_guard/index.ts";
import type { Efeito } from "../eventos/consumo.ts";
import { lerTelefoneDoCaso, type AnelDoTelefone, type CasoDoTelefone } from "../inscricao/telefone_do_caso.ts";
import {
  ORIGEM_DO_PROVISIONAMENTO,
  efeitoDoProvisionamento,
  type ContactoDoTelefone,
  type DefinirDono,
  type TelefoneRevelavel,
} from "./provisionamento.ts";
import {
  AnteriorDiferenteError,
  TrocaDeTelefone,
  chaveDoDesafio,
  type AlvoDoDesafio,
  type AvisoDaTroca,
  type EstadoDaTroca,
  type OtpDaTroca,
  type RepositorioDaTroca,
  type TrocaGuardada,
  type TrocaNaBase,
} from "./troca.ts";

/** A origem com que a troca chama a porta. O `CHECK` da `definir_dono`. */
export const ORIGEM_DA_TROCA = "troca_de_telefone";

/**
 * A única escrita do papel. Os *casts* são explícitos: os parâmetros chegam como
 * texto, e a função tem a assinatura `(uuid, text, boolean)` desde a `0075`.
 *
 * O terceiro é o canal do dono novo, que a função escreve em
 * `tenants.owner_channel_wa` quando o dono muda (KAM-216). O provisionamento
 * manda `NULL`: o dono do provisionamento é o telefone do caso, que é o número da
 * loja, e `NULL` dá painel (`canalNoPainel`).
 */
export const SQL_DEFINIR_DONO = "SELECT platform.definir_dono($1::uuid, $2, $3::boolean) AS anterior";

/** O resolver devolveu uma fusão onde não pode haver nenhuma. */
export class FusaoNaTrocaError extends Error {
  override readonly name = "FusaoNaTrocaError";

  constructor() {
    // Nem o tenant nem os contactos entram na mensagem.
    super("o contacto do numero verificado resolveu-se por fusao; a troca nao continua");
  }
}

async function definir(
  cliente: ClienteSql,
  tenantId: string,
  contactId: string,
  origem: string,
  ownerChannelWa: boolean | null,
): Promise<string | null> {
  return comTenant(cliente, tenantId, async (bd) => {
    // O `ClienteSql` do `tenant_guard` devolve `unknown`: a forma e a do `pg`,
    // e le-se sem confiar nela.
    const resposta = (await bd.query(SQL_DEFINIR_DONO, [contactId, origem, ownerChannelWa])) as {
      readonly rows?: readonly { readonly anterior?: unknown }[];
    };
    const anterior = resposta.rows?.[0]?.anterior;
    return anterior === null || anterior === undefined ? null : String(anterior);
  });
}

/**
 * A `TrocaNaBase` da `TrocaDeTelefone`: `definir_dono(contacto,
 * 'troca_de_telefone')` como `kamba_identity`. Devolve o dono que deixou de o
 * ser, ou `null` se não havia nenhum (ou se o contacto já era o dono).
 */
export function trocaNaBase(identidade: ClienteSql): TrocaNaBase {
  return async ({ tenantId, contactId, ownerChannelWa }) => ({
    anterior: await definir(identidade, tenantId, contactId, ORIGEM_DA_TROCA, ownerChannelWa),
  });
}

/**
 * O `DefinirDono` do `efeitoDoProvisionamento`: a mesma porta com a origem
 * `provisionamento`, idempotente e sem trocar um dono vivo (`23505`). Fica aqui
 * ao lado da troca porque é a mesma instrução; quem o liga ao consumidor é o
 * credor do critério «Provisionamento».
 */
export function definirDonoNaBase(identidade: ClienteSql): DefinirDono {
  return async ({ tenantId, contactId }) => {
    await definir(identidade, tenantId, contactId, ORIGEM_DO_PROVISIONAMENTO, null);
  };
}

/**
 * Uma ligação de um *pool* do `kamba_identity`, pela forma do `pg.PoolClient`.
 * O `release(true)` destrói-a em vez de a devolver. Serve também de
 * `ClienteSql`: o `query` dela devolve um `ResultadoSql`, que é um `unknown`.
 */
export interface LigacaoDoPool extends ClienteDeIdentidade {
  release(destruir?: boolean | Error): void;
}

/** O *pool* do `kamba_identity`, pela forma do `pg.Pool`. */
export interface PoolDeIdentidade {
  connect(): Promise<LigacaoDoPool>;
}

/**
 * Corre `trabalho` numa ligação **só sua**, tirada do *pool* e devolvida no fim.
 *
 * É a razão de este módulo ter uma montagem de processo (KAM-217). Um servidor
 * HTTP atende pedidos concorrentes, e o `comTenant` é uma transacção
 * (`BEGIN`, `app.tenant_id`, a instrução, `COMMIT`). Sobre **uma** ligação
 * partilhada, o `tenant_guard` recusa a segunda transacção enquanto a primeira
 * corre (`LigacaoEmUsoError`): não cruza tenants, mas o dono que chega em
 * segundo recebe um erro. Uma ligação por operação deixa as duas trocas correr
 * ao mesmo tempo, cada uma no seu tenant. Uma ligação que falhou é destruída, e
 * não devolvida, para nenhuma transacção a meio passar ao pedido seguinte.
 */
export async function numaLigacao<T>(
  pool: PoolDeIdentidade,
  trabalho: (ligacao: LigacaoDoPool) => Promise<T>,
): Promise<T> {
  const ligacao = await pool.connect();
  let destruir = false;
  try {
    return await trabalho(ligacao);
  } catch (erro) {
    destruir = true;
    throw erro;
  } finally {
    ligacao.release(destruir);
  }
}

// ----------------------------------------------------- a troca persistida (KAM-223)

/** A tabela da troca (revisão `0077`). */
const TROCAS = "platform.owner_phone_changes";

/** As `pedida` vencidas do tenant, e a da mesma sessão que já se pode repetir, deixam de contar. */
export const SQL_EXPIRAR_PEDIDAS = `
  UPDATE ${TROCAS} SET estado = 'expirada', decidido_at = $3
   WHERE tenant_id = $1 AND estado = 'pedida' AND (prazo <= $3 OR (pedido = $2 AND (telefone_hmac <> $4 OR prazo <= $5)))`;

/**
 * Uma troca viva por tenant: o índice único parcial `owner_phone_changes_viva_uq`
 * faz a segunda réplica não inserir, e o `RETURNING` vazio diz-lho.
 */
export const SQL_ABRIR_TROCA = `
  INSERT INTO ${TROCAS} (tenant_id, pedido, telefone_hmac, owner_channel_wa, prazo)
  VALUES ($1, $2, $3, $4, $5)
  ON CONFLICT (tenant_id) WHERE estado IN ('pedida', 'pendente') DO NOTHING
  RETURNING change_id::text AS change_id`;

export const SQL_TROCA_VIVA = `
  SELECT change_id::text AS change_id, pedido, telefone_hmac, estado, prazo,
         contact_id::text AS contact_id, antigo_hmac, owner_channel_wa
    FROM ${TROCAS}
   WHERE tenant_id = $1 AND (estado = 'pendente' OR (estado = 'pedida' AND prazo > $2))`;

export const SQL_DESISTIR_DA_TROCA = `
  UPDATE ${TROCAS} SET estado = 'expirada', decidido_at = now()
   WHERE tenant_id = $1 AND change_id = $2 AND estado = 'pedida'`;

/** `pedida` → `pendente`: o contacto novo, o número provado e cifrado, o prazo das 72 h, e o desafio gasto. */
export const SQL_PENDER_TROCA = `
  UPDATE ${TROCAS}
     SET estado = 'pendente', contact_id = $3, prazo = $4, telefone_enc = $5,
         desafio_chave = NULL, desafio_hmac = NULL, desafio_expira_em = NULL, desafio_tentativas = NULL
   WHERE tenant_id = $1 AND change_id = $2 AND estado = 'pedida'
  RETURNING change_id`;

export const SQL_ANOTAR_ANTIGO = `
  UPDATE ${TROCAS} SET antigo_hmac = $3
   WHERE tenant_id = $1 AND change_id = $2 AND estado = 'pendente'
  RETURNING change_id`;

/**
 * `pendente` → `feita`, condicional: com a prova do antigo (`$4` verdadeiro) a
 * qualquer momento, sem ela só depois do prazo. A `definir_dono` corre a seguir
 * na **mesma** transacção, e uma recusa desfaz as duas.
 */
export const SQL_CONCLUIR_TROCA = `
  UPDATE ${TROCAS} SET estado = 'feita', decidido_at = $3
   WHERE tenant_id = $1 AND change_id = $2 AND estado = 'pendente'
     AND ($4::boolean OR prazo <= $3)
  RETURNING contact_id::text AS contact_id, owner_channel_wa`;

/** A outra metade do `SQL_ESPERAR_PELA_TROCA` da inscrição: ninguém lê quem é o dono enquanto ele muda (KAM-545). */
export const SQL_TRANCAR_A_ENTRADA =
  "SELECT pg_advisory_xact_lock(hashtextextended('platform.owner_phone_changes:' || $1::text, 0))";

/** O número cifrado de uma troca anterior deixa de servir: só se guarda o de quem é dono (KAM-545). */
export const SQL_ESQUECER_ANTERIORES = `
  UPDATE ${TROCAS} SET telefone_enc = NULL
   WHERE tenant_id = $1 AND change_id <> $2 AND estado = 'feita' AND telefone_enc IS NOT NULL`;

export const SQL_CANCELAR_TROCA = `
  UPDATE ${TROCAS} SET estado = 'cancelada', decidido_at = $2, telefone_enc = NULL
   WHERE tenant_id = $1 AND (estado = 'pendente' OR (estado = 'pedida' AND prazo > $2))
  RETURNING change_id`;

/** O desafio do OTP de um número, guardado na troca. A chave leva o número e o HMAC do telefone. */
export const SQL_GUARDAR_DESAFIO = `
  UPDATE ${TROCAS}
     SET desafio_chave = $3, desafio_hmac = $4, desafio_expira_em = $5, desafio_tentativas = $6
   WHERE tenant_id = $1 AND change_id = $2 AND estado IN ('pedida', 'pendente')`;

export const SQL_DESAFIO_ACTUAL = `
  SELECT desafio_hmac, desafio_expira_em, desafio_tentativas FROM ${TROCAS}
   WHERE tenant_id = $1 AND change_id = $2 AND desafio_chave = $3`;

export const SQL_SOMAR_TENTATIVA = `
  UPDATE ${TROCAS} SET desafio_tentativas = desafio_tentativas + 1
   WHERE tenant_id = $1 AND change_id = $2 AND desafio_chave = $3
  RETURNING desafio_tentativas`;

export const SQL_APAGAR_DESAFIO = `
  UPDATE ${TROCAS}
     SET desafio_chave = NULL, desafio_hmac = NULL, desafio_expira_em = NULL, desafio_tentativas = NULL
   WHERE tenant_id = $1 AND change_id = $2 AND desafio_chave = $3`;

type Linha = Readonly<Record<string, unknown>>;

async function linhas(bd: ClienteSql, sql: string, parametros: readonly unknown[]): Promise<readonly Linha[]> {
  const resposta = (await bd.query(sql, parametros)) as { readonly rows?: readonly Linha[] };
  return resposta.rows ?? [];
}

function opcional(valor: unknown): string | null {
  return valor === null || valor === undefined ? null : String(valor);
}

function instante(valor: unknown): Date {
  return valor instanceof Date ? valor : new Date(String(valor));
}

/** Uma operação da troca: uma ligação do *pool*, uma transacção, o tenant no contexto. */
function naTroca<T>(pool: PoolDeIdentidade, tenantId: string, trabalho: (tx: ClienteSql) => Promise<T>): Promise<T> {
  return numaLigacao(pool, (ligacao) => comTenant(ligacao, tenantId, trabalho));
}

/** A última troca feita, se ficou sem o número cifrado: é de antes da revisão `0186`. */
const SQL_FEITA_POR_COMPLETAR = `
  SELECT change_id::text AS change_id FROM (
    SELECT change_id, telefone_hmac, telefone_enc FROM ${TROCAS}
     WHERE tenant_id = $1 AND estado = 'feita' ORDER BY decidido_at DESC, change_id DESC LIMIT 1) t
   WHERE telefone_enc IS NULL AND telefone_hmac = ANY($2::text[])`;

const SQL_COMPLETAR_TROCA = `
  UPDATE ${TROCAS} SET telefone_enc = $3, decidido_at = $4
   WHERE tenant_id = $1 AND change_id = $2 AND estado = 'feita' AND telefone_enc IS NULL`;

/**
 * Guarda cifrado o número de uma troca feita pelo código anterior (KAM-545), quando o dono o escreve para entrar.
 * Sem prova nova: o HMAC é o do número que já a deu. Um número que não é esse não muda nada.
 *
 * **A hora da troca passa a ser esta.** Até aqui o número antigo ainda entrava, e o que ele abriu depois da troca
 * verdadeira só cai com uma hora posterior. Quando o papel mudou fica no `contacts.papel_mudou_at`.
 */
export function completarTroca(pool: PoolDeIdentidade, cifrar: CifrarTelefone, relogio: () => Date = () => new Date()) {
  return (tenantId: string, telefone: Telefone): Promise<void> =>
    naTroca(pool, tenantId, async (tx) => {
      await tx.query(SQL_TRANCAR_A_ENTRADA, [tenantId]);
      const changeId = opcional((await linhas(tx, SQL_FEITA_POR_COMPLETAR, [tenantId, telefone.hmacs]))[0]?.["change_id"]);
      if (changeId === null) return;
      await tx.query(SQL_COMPLETAR_TROCA, [tenantId, changeId, cifrar({ tenantId, onboardingId: changeId }, telefone), relogio()]);
    });
}

/** Cifra o número novo de uma troca. O segundo identificador do contexto é o da troca (KAM-545). */
export type CifrarTelefone = (caso: CasoDoTelefone, telefone: Telefone) => Uint8Array;

/** O `RepositorioDaTroca` sobre a `owner_phone_changes`, como `kamba_identity`. */
export function trocasNaBase(pool: PoolDeIdentidade, cifrar: CifrarTelefone): RepositorioDaTroca {
  return {
    abrir: ({ tenantId, pedido, telefoneHmac, ownerChannelWa, prazo, repetirAte, agora }) =>
      naTroca(pool, tenantId, async (tx) => {
        await tx.query(SQL_EXPIRAR_PEDIDAS, [tenantId, pedido, agora, telefoneHmac, repetirAte]);
        const [linha] = await linhas(tx, SQL_ABRIR_TROCA, [tenantId, pedido, telefoneHmac, ownerChannelWa, prazo]);
        return opcional(linha?.["change_id"]);
      }),
    viva: (tenantId, agora) =>
      naTroca(pool, tenantId, async (tx) => {
        const [l] = await linhas(tx, SQL_TROCA_VIVA, [tenantId, agora]);
        if (l === undefined) return null;
        const troca: TrocaGuardada = {
          changeId: String(l["change_id"]),
          tenantId,
          pedido: String(l["pedido"]),
          telefoneHmac: String(l["telefone_hmac"]),
          estado: String(l["estado"]) as EstadoDaTroca,
          prazo: instante(l["prazo"]),
          contactId: opcional(l["contact_id"]),
          antigoHmac: opcional(l["antigo_hmac"]),
          ownerChannelWa: l["owner_channel_wa"] === true,
        };
        return troca;
      }),
    desistir: (tenantId, changeId) =>
      naTroca(pool, tenantId, async (tx) => {
        await tx.query(SQL_DESISTIR_DA_TROCA, [tenantId, changeId]);
      }),
    pender: ({ tenantId, changeId, telefone, contactId, prazo }) =>
      naTroca(pool, tenantId, async (tx) => {
        const cifra = cifrar({ tenantId, onboardingId: changeId }, telefone);
        return (await linhas(tx, SQL_PENDER_TROCA, [tenantId, changeId, contactId, prazo, cifra])).length === 1;
      }),
    anotarAntigo: (tenantId, changeId, antigoHmac) =>
      naTroca(pool, tenantId, async (tx) => (await linhas(tx, SQL_ANOTAR_ANTIGO, [tenantId, changeId, antigoHmac])).length === 1),
    concluir: ({ tenantId, changeId, relogio, exigirAnterior }) =>
      naTroca(pool, tenantId, async (tx) => {
        await tx.query(SQL_TRANCAR_A_ENTRADA, [tenantId]);
        const [feita] = await linhas(tx, SQL_CONCLUIR_TROCA, [tenantId, changeId, relogio(), exigirAnterior !== undefined]);
        const contactId = opcional(feita?.["contact_id"]);
        if (contactId === null) return null;
        const [porta] = await linhas(tx, SQL_DEFINIR_DONO, [contactId, ORIGEM_DA_TROCA, feita?.["owner_channel_wa"] === true]);
        const anterior = opcional(porta?.["anterior"]);
        // Lançar dentro do `comTenant` desfaz a troca de estado e a porta: o
        // número provado não era o do dono, e nada mudou.
        if (exigirAnterior !== undefined && anterior !== exigirAnterior) throw new AnteriorDiferenteError();
        await tx.query(SQL_ESQUECER_ANTERIORES, [tenantId, changeId]);
        return { contactId, anterior };
      }),
    cancelar: (tenantId, agora) =>
      naTroca(pool, tenantId, async (tx) => (await linhas(tx, SQL_CANCELAR_TROCA, [tenantId, agora])).length === 1),
  };
}

/**
 * O desafio do OTP de um número, **na troca** e não em memória: um reinício a
 * meio não perde o código, e o código de uma troca não verifica outra, nem o de
 * um telefone outro (a chave leva o `changeId`, o número e o HMAC do telefone, e
 * uma chave que não é a guardada não se lê).
 */
export function desafioNaTroca(pool: PoolDeIdentidade, alvo: AlvoDoDesafio): RepositorioDeOtp {
  const { tenantId, changeId } = alvo;
  return {
    guardar: (d: DesafioGuardado) =>
      naTroca(pool, tenantId, async (tx) => {
        await tx.query(SQL_GUARDAR_DESAFIO, [tenantId, changeId, d.onboardingId, d.codigoHmac, d.expiraEm, d.tentativas]);
      }),
    actual: (chave) =>
      naTroca(pool, tenantId, async (tx) => {
        const [l] = await linhas(tx, SQL_DESAFIO_ACTUAL, [tenantId, changeId, chave]);
        if (l === undefined || l["desafio_hmac"] === null) return null;
        return {
          onboardingId: chave,
          codigoHmac: String(l["desafio_hmac"]),
          expiraEm: instante(l["desafio_expira_em"]),
          tentativas: Number(l["desafio_tentativas"]),
        };
      }),
    somarTentativa: (chave) =>
      naTroca(pool, tenantId, async (tx) => {
        const [l] = await linhas(tx, SQL_SOMAR_TENTATIVA, [tenantId, changeId, chave]);
        return l === undefined ? null : Number(l["desafio_tentativas"]);
      }),
    apagar: (chave) =>
      naTroca(pool, tenantId, async (tx) => {
        await tx.query(SQL_APAGAR_DESAFIO, [tenantId, changeId, chave]);
      }),
  };
}

/** O `Otp` do KAM-086 sobre um repositório de desafios: a forma que a fábrica devolve. */
export interface OtpSobreRepositorio {
  enviar(chave: string, telefone: Telefone): Promise<ResultadoDeEnvio>;
  verificar(chave: string, codigo: unknown): Promise<Veredicto>;
}

/**
 * O `OtpDaTroca` com o desafio na troca. A `fabrica` monta um `Otp` sobre um
 * repositório — o processo passa os contadores, o fornecedor e a chave dele —,
 * e cada operação monta o seu, ligado à troca e ao número.
 */
export function otpDaTrocaNaBase(
  pool: PoolDeIdentidade,
  fabrica: (repositorio: RepositorioDeOtp) => OtpSobreRepositorio,
): OtpDaTroca {
  return {
    enviar: (alvo, telefone) => fabrica(desafioNaTroca(pool, alvo)).enviar(chaveDoDesafio(alvo), telefone),
    verificar: (alvo, codigo) => fabrica(desafioNaTroca(pool, alvo)).verificar(chaveDoDesafio(alvo), codigo),
  };
}

/**
 * A `TrocaDeTelefone` de um processo que atende pedidos concorrentes (KAM-217),
 * com o estado na base (KAM-223): a troca, o prazo e os desafios na
 * `owner_phone_changes`, e o contacto e a porta com uma ligação do *pool* do
 * `kamba_identity` por operação. É a montagem que o `server.ts` do
 * `onboarding-web` usa, e a que o ensaio contra a base corre.
 */
export function trocaPeloPool(portas: {
  readonly pool: PoolDeIdentidade;
  readonly identidade: Pick<Identidade, "resolveContact">;
  readonly otp: (repositorio: RepositorioDeOtp) => OtpSobreRepositorio;
  readonly cifrar: CifrarTelefone;
  readonly avisar: AvisoDaTroca;
  readonly relogio?: () => Date;
  readonly esperaMs?: number;
  readonly recuperacoes?: boolean;
}): TrocaDeTelefone {
  const { pool, identidade } = portas;
  return new TrocaDeTelefone({
    otp: otpDaTrocaNaBase(pool, portas.otp),
    avisar: portas.avisar,
    repositorio: trocasNaBase(pool, portas.cifrar),
    contacto: (pedido) => numaLigacao(pool, (ligacao) => contactoDoNumero(identidade, ligacao)(pedido)),
    ...(portas.relogio === undefined ? {} : { relogio: portas.relogio }),
    ...(portas.esperaMs === undefined ? {} : { esperaMs: portas.esperaMs }),
    recuperacoes: portas.recuperacoes ?? false,
  });
}

/**
 * O contacto de um telefone: o `resolveContact` do KAM-008, só com o telefone.
 * Serve a troca (`ContactoDoNumero`, com o `Telefone` da inscrição) e o
 * provisionamento (`ContactoDoTelefone`, com o telefone decifrado do caso, que
 * não tem HMAC): os dois só precisam do `revelar()`.
 */
export function contactoDoNumero(
  modulo: Pick<Identidade, "resolveContact">,
  identidade: ClienteDeIdentidade,
): ContactoDoTelefone {
  return async ({ tenantId, telefone }: { tenantId: string; telefone: TelefoneRevelavel }) => {
    // **Um sitio de chamada do `revelar()`, e fica dito** (a nota do `ComHmac`
    // de `inscricao/identificadores.ts` conta-os): o `resolveContact` cunha o
    // HMAC do contacto com a chave **dele**, noutro espaco que o da inscricao,
    // e por isso precisa do numero em claro. Nao sai daqui para mais lado
    // nenhum, e nao entra em mensagem nem em registo.
    const resolvido = await modulo.resolveContact(identidade, {
      tenantId,
      telefone: telefone.revelar(),
    });
    if (resolvido.evento !== null) throw new FusaoNaTrocaError();
    return { contactId: resolvido.contactId };
  };
}

/**
 * O efeito do consumidor `dono` **como o processo o monta** (KAM-215): o
 * telefone pela ligação do consumo (`kamba_app`, sob a RLS do tenant do
 * envelope), e o contacto e a porta com uma ligação do *pool* do
 * `kamba_identity` por operação. Está aqui, e não no processo, para que o
 * ensaio contra a base corra esta montagem e não uma cópia dela.
 *
 * As duas operações do `kamba_identity` confirmam cada uma na sua transacção, e
 * fora da do consumo: uma reentrega depois de a marca falhar volta a resolver o
 * mesmo contacto e a chamar a porta, que devolve sem mudar nada.
 */
export function provisionamentoPelaBase(o: {
  readonly anel: AnelDoTelefone;
  readonly identidade: Pick<Identidade, "resolveContact">;
  readonly pool: PoolDeIdentidade;
}): Efeito {
  return efeitoDoProvisionamento({
    telefoneDoCaso: lerTelefoneDoCaso(o.anel),
    contacto: (pedido) => numaLigacao(o.pool, (ligacao) => contactoDoNumero(o.identidade, ligacao)(pedido)),
    definirDono: (pedido) => numaLigacao(o.pool, (ligacao) => definirDonoNaBase(ligacao)(pedido)),
  });
}
