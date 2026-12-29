/**
 * A morada de entrega, cifrada com a chave do contacto (KAM-395).
 *
 * ```text
 * iniciarMorada     a zona ficou escolhida: larga a que estava por usar e abre outra
 * juntarAMorada     o bairro, ou mais um bocado da referência, na morada em recolha
 * juntarPin         o pin, que chega pelo CHR numa mensagem própria
 * lerMorada         a de uma encomenda, em claro, para a mostrar ao dono
 * lerMoradaPorUsar  a que está em recolha, em claro, para o próprio cliente a rever (KAM-398)
 * ```
 *
 * Tudo corre como `kamba_identity`: é o único papel que lê as cifras. O COM vê só o que já
 * há (`EstadoDaMorada`), que chega para saber o que falta perguntar.
 *
 * ## O pin e o texto juntam-se na base
 *
 * Chegam em mensagens seguidas e por processos diferentes, e uma pode ser tratada antes de a
 * outra acabar. Cada uma muda a sua coluna da mesma linha, e nenhuma apaga a da outra.
 *
 * **Um pin sem morada em recolha não se guarda**: o cliente que manda onde está sem estar a
 * comprar não nos deu uma morada de entrega.
 *
 * Nenhuma função daqui regista nada, e nenhum erro leva o texto ou as coordenadas.
 */

import type { CampoCifrado } from "./cripto.ts";
import type { Abridor, ClienteDeIdentidade, Identidade, Linha } from "./contactos.ts";
import * as SQL from "./consultas.ts";

/** Quanto dura uma morada que nunca deu encomenda. ***Proposta***, (a confirmar por parecer). */
export const HORAS_DA_MORADA_POR_USAR = 24;
/**
 * Quanto dura a de uma encomenda, a contar da criação. ***Proposta***, (a confirmar por
 * parecer): o prazo das conversas, porque o cliente escreveu o mesmo texto na dele.
 */
export const DIAS_DA_MORADA_USADA = 90;

/** O texto mais comprido de um campo. Uma mensagem maior corta-se antes de cá chegar. */
export const MAXIMO_DA_REFERENCIA = 300;
/**
 * O máximo da referência inteira, escrita em várias mensagens: cabe no que o `cifrar` aceita.
 * Acima dele cai o mais antigo.
 */
export const MAXIMO_DA_REFERENCIA_JUNTA = 500;
const ENTRE_BOCADOS = " / ";

/**
 * A caixa à volta de Angola, com Cabinda e uma folga. Um pin de fora é um engano, e pede-se
 * outra vez. INDÍCIO: extremos do país arredondados para fora, e não um polígono.
 */
const ANGOLA = { sul: -18.1, norte: -4.3, oeste: 11.6, leste: 24.2 } as const;

export interface Pin {
  readonly latitude: number;
  readonly longitude: number;
}

/** O que já há de uma morada em recolha. Sem conteúdo nenhum. */
export interface EstadoDaMorada {
  readonly moradaId: string;
  readonly temBairro: boolean;
  readonly temReferencia: boolean;
  readonly temPin: boolean;
}

/** O que o cliente escreveu. Um campo ausente fica como está. */
export interface TextoDaMorada {
  readonly bairro?: string | undefined;
  readonly referencia?: string | undefined;
}

/** A morada em claro, para quem tem de a levar. */
export interface MoradaEmClaro {
  readonly bairro: string | null;
  readonly referencia: string | null;
  readonly pin: Pin | null;
}

/** O pin com seis casas (cerca de dez centímetros), ou `null` se não é um sítio em Angola. */
export function pinValido(latitude: unknown, longitude: unknown): Pin | null {
  if (typeof latitude !== "number" || typeof longitude !== "number") return null;
  if (!(latitude >= ANGOLA.sul && latitude <= ANGOLA.norte)) return null;
  if (!(longitude >= ANGOLA.oeste && longitude <= ANGOLA.leste)) return null;
  return { latitude: Number(latitude.toFixed(6)), longitude: Number(longitude.toFixed(6)) };
}

function estado(linha: Linha | undefined): EstadoDaMorada | null {
  return linha === undefined
    ? null
    : {
        moradaId: String(linha["address_id"]),
        temBairro: linha["tem_bairro"] === true,
        temReferencia: linha["tem_referencia"] === true,
        temPin: linha["tem_pin"] === true,
      };
}

function paraGuardar(pin: Pin): string {
  return `${pin.latitude},${pin.longitude}`;
}

function doGuardado(texto: string): Pin | null {
  const [latitude, longitude] = texto.split(",").map(Number);
  return pinValido(latitude, longitude);
}

/** Abre uma morada nova nesta zona. A que estava por usar larga-se: a de outra zona não serve. */
export async function iniciarMorada(
  identidade: Pick<Identidade, "comSelo">,
  cliente: ClienteDeIdentidade,
  pedido: { readonly tenantId: string; readonly contactId: string; readonly zonaId: string } & TextoDaMorada,
): Promise<EstadoDaMorada> {
  return await identidade.comSelo(cliente, pedido.tenantId, pedido.contactId, async ({ contactId, selar }) => {
    await cliente.query(SQL.LARGAR_MORADA_POR_USAR, [pedido.tenantId, contactId]);
    const bairro = pedido.bairro === undefined ? null : await selar("bairro_enc", pedido.bairro);
    const referencia = pedido.referencia === undefined ? null : await selar("referencia_enc", pedido.referencia);
    const { rows } = await cliente.query(SQL.ABRIR_MORADA, [
      pedido.tenantId,
      contactId,
      pedido.zonaId,
      bairro?.cifra ?? null,
      referencia?.cifra ?? null,
      bairro?.dekId ?? referencia?.dekId ?? null,
      HORAS_DA_MORADA_POR_USAR,
    ]);
    const aberta = estado(rows[0]);
    if (aberta === null) throw new Error("a morada nao se abriu");
    return aberta;
  });
}

/** O que já havia e o que chegou agora. A mesma mensagem outra vez não se repete. */
function juntos(antes: string | null, novo: string): string {
  if (antes === null || antes === novo) return novo;
  if (antes.endsWith(ENTRE_BOCADOS + novo)) return antes;
  // Sem deixar meio carácter no corte.
  return (antes + ENTRE_BOCADOS + novo).slice(-MAXIMO_DA_REFERENCIA_JUNTA).replace(/^[\uDC00-\uDFFF]/u, "");
}

/**
 * Junta o texto à morada em recolha, e devolve o que já há. Sem texto, só lê.
 *
 * **A referência acrescenta-se**: «portão azul» depois da rua completa-a, e uma correcção fica
 * no fim, à vista de quem entrega. O bairro é um só, e o novo substitui o velho.
 *
 * `null` se ela já não serve: passou o prazo, deu encomenda, é de outra zona, ou os
 * contactos fundiram-se e a chave é outra. Quem chama abre uma nova.
 */
export async function juntarAMorada(
  identidade: Pick<Identidade, "comSelo">,
  cliente: ClienteDeIdentidade,
  pedido: {
    readonly tenantId: string;
    readonly contactId: string;
    readonly moradaId: string;
    readonly zonaId: string;
  } & TextoDaMorada,
): Promise<EstadoDaMorada | null> {
  return await identidade.comSelo(cliente, pedido.tenantId, pedido.contactId, async ({ contactId, selar, abrir }) => {
    const bairro = pedido.bairro === undefined ? null : await selar("bairro_enc", pedido.bairro);
    let referencia = null;
    if (pedido.referencia !== undefined) {
      // O contacto está trancado: entre esta leitura e a escrita ninguém muda a morada dele.
      const [guardada] = (await cliente.query(SQL.REFERENCIA_EM_RECOLHA, [pedido.tenantId, contactId, pedido.moradaId])).rows;
      const cifra = guardada?.["referencia_enc"];
      const antes =
        cifra instanceof Uint8Array
          ? await abrir("referencia_enc", { cifra: Buffer.from(cifra), dekId: String(guardada?.["dek_id"]) })
          : null;
      referencia = await selar("referencia_enc", juntos(antes, pedido.referencia));
    }
    const { rows } = await cliente.query(SQL.JUNTAR_A_MORADA, [
      pedido.tenantId,
      contactId,
      pedido.moradaId,
      pedido.zonaId,
      bairro?.cifra ?? null,
      referencia?.cifra ?? null,
      bairro?.dekId ?? referencia?.dekId ?? null,
      HORAS_DA_MORADA_POR_USAR,
    ]);
    return estado(rows[0]);
  });
}

/** Junta o pin à morada em recolha do contacto. `false` se não há nenhuma: não se guarda. */
export async function juntarPin(
  identidade: Pick<Identidade, "comSelo">,
  cliente: ClienteDeIdentidade,
  pedido: { readonly tenantId: string; readonly contactId: string; readonly pin: Pin },
): Promise<boolean> {
  return await identidade.comSelo(cliente, pedido.tenantId, pedido.contactId, async ({ contactId, selar }) => {
    const { cifra, dekId } = await selar("pin_enc", paraGuardar(pedido.pin));
    const { rows } = await cliente.query(SQL.JUNTAR_PIN, [
      pedido.tenantId,
      contactId,
      cifra,
      dekId,
      HORAS_DA_MORADA_POR_USAR,
    ]);
    return rows.length > 0;
  });
}

/**
 * A morada de uma encomenda, em claro. `null` se ela não a tem, ou se já se apagou.
 *
 * O `antes` corre na mesma transacção, e só se houver o que mostrar: é lá que quem chama
 * escreve a linha de auditoria.
 */
export async function lerMorada(
  identidade: Pick<Identidade, "comAbertura">,
  cliente: ClienteDeIdentidade,
  pedido: { readonly tenantId: string; readonly contactId: string; readonly orderId: string },
  antes: (cliente: ClienteDeIdentidade) => Promise<void>,
): Promise<MoradaEmClaro | null> {
  return await identidade.comAbertura(cliente, pedido.tenantId, pedido.contactId, async ({ contactId, abrir }) => {
    const { rows } = await cliente.query(SQL.MORADA_DA_ENCOMENDA, [pedido.tenantId, contactId, pedido.orderId]);
    const linha = rows[0];
    if (linha === undefined) return null;
    await antes(cliente);
    return await emClaro(linha, abrir);
  });
}

/**
 * A morada em recolha do contacto, em claro, ou `null`. É a que segue na encomenda.
 *
 * Só para a mostrar a quem a escreveu, e por isso sem linha de auditoria.
 */
export async function lerMoradaPorUsar(
  identidade: Pick<Identidade, "comAbertura">,
  cliente: ClienteDeIdentidade,
  pedido: { readonly tenantId: string; readonly contactId: string },
): Promise<MoradaEmClaro | null> {
  return await identidade.comAbertura(cliente, pedido.tenantId, pedido.contactId, async ({ contactId, abrir }) => {
    const [linha] = (await cliente.query(SQL.MORADA_POR_USAR, [pedido.tenantId, contactId])).rows;
    return linha === undefined ? null : await emClaro(linha, abrir);
  });
}

/** As moradas de um contacto, para a cópia dos dados dele (KAM-576). Corre dentro de um `comAbertura`. */
export async function lerMoradas(
  cliente: ClienteDeIdentidade,
  tenantId: string,
  { contactId, abrir }: Abridor,
): Promise<readonly (MoradaEmClaro & { readonly encomenda: string | null; readonly dadaEm: Date })[]> {
  const { rows } = await cliente.query(SQL.MORADAS_DO_CONTACTO, [tenantId, contactId]);
  const moradas = [];
  for (const linha of rows) {
    moradas.push({ ...(await emClaro(linha, abrir)), encomenda: linha["order_id"] as string | null, dadaEm: linha["criado_at"] as Date });
  }
  return moradas;
}

async function emClaro(linha: Linha, abrir: Abridor["abrir"]): Promise<MoradaEmClaro> {
  const campo = async (nome: CampoCifrado): Promise<string | null> => {
    const cifra = linha[nome];
    return cifra instanceof Uint8Array ? await abrir(nome, { cifra: Buffer.from(cifra), dekId: String(linha["dek_id"]) }) : null;
  };
  const pin = await campo("pin_enc");
  return {
    bairro: await campo("bairro_enc"),
    referencia: await campo("referencia_enc"),
    pin: pin === null ? null : doGuardado(pin),
  };
}
