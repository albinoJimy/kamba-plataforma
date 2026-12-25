/**
 * Recolher a morada de uma entrega, e mostrá-la ao dono (KAM-395).
 *
 * ```text
 * guardar(ctx, pedido)      a zona, e o bairro ou a referência que o cliente escreveu;
 *                           responde o que ainda falta, uma coisa de cada vez
 * moradaDaEncomenda(...)    a morada em claro, só ao dono, com a leitura auditada
 * ```
 *
 * ## O texto do cliente entra e não volta
 *
 * O `guardar` devolve o que já há e o que falta, nunca o que está escrito. Nada daqui vai ao
 * registo do serviço, e nenhum erro leva o texto.
 *
 * ## O bairro não muda a zona sozinho
 *
 * A zona é que tem o preço. Se o bairro escrito é de outra zona da loja, guardá-lo cobrava a
 * taxa errada: responde-se com a zona certa, e quem fala com o cliente mostra o preço dela.
 */

import { MAXIMO_DA_REFERENCIA, type EstadoDaMorada, type Pin } from "@kamba/core-ts/identity";

import { casarDestino, SQL_ZONAS_ACTIVAS, type ZonaDeEntrega } from "../entregas/index.ts";
import { comoZona } from "../entregas/zonas.ts";
import { contactoNecessario, type MontagemDoContacto } from "../orders/contacto.ts";
import {
  erro,
  eUuid,
  exigirCtx,
  ok,
  type ComTenant,
  type Ctx,
  type Erro,
  type Resultado,
  type ResultadoFinal,
} from "../port/index.ts";
import type { CofreDasMoradas } from "./cofre.ts";

/** O que falta para a loja saber onde entregar, pela ordem em que se pergunta. Lista **fechada**. */
export const FALTAS_DA_MORADA = ["bairro", "referencia"] as const;
export type FaltaDaMorada = (typeof FALTAS_DA_MORADA)[number];

/** Porque é que a morada não serve. Lista **fechada** (dicionário §3.111). */
export const MOTIVOS_DA_MORADA = ["morada_em_falta", "bairro_de_outra_zona", "zona_indisponivel"] as const;
export type MotivoDaMorada = (typeof MOTIVOS_DA_MORADA)[number];

/** Um bairro escrito. Os da zona têm até 24 caracteres; aqui cabe «Bairro Azul, ao pé do…». */
export const LIMITE_DO_BAIRRO = 80;

export interface RecusaDaMorada {
  readonly motivo: MotivoDaMorada;
  /** A zona a que o bairro pertence, só no `bairro_de_outra_zona`. */
  readonly zona?: ZonaDeEntrega;
}

export interface PedidoDeMorada {
  readonly contactId: string;
  readonly zonaId: string;
  /** A que se está a recolher. `null` começa outra, e larga a que estava por usar. */
  readonly moradaId: string | null;
  readonly bairro: string | null;
  readonly referencia: string | null;
}

export interface MoradaEmRecolha extends EstadoDaMorada {
  readonly falta: FaltaDaMorada | null;
}

export interface OperacoesDasMoradas {
  guardar(
    ctx: Ctx,
    pedido: PedidoDeMorada,
  ): Promise<Resultado<MoradaEmRecolha> | { readonly tipo: "erro"; readonly erro: Erro; readonly morada: RecusaDaMorada }>;
}

/**
 * O texto numa linha só, sem caracteres de controlo e cortado. Vazio, ou só pontuação, é como
 * não ter vindo: «.» não diz a ninguém onde é.
 */
function limpo(texto: string | null, maximo: number): string | undefined {
  const linha = (texto ?? "").normalize("NFC").replace(/[\p{C}\s]+/gu, " ").trim();
  if (!/[\p{L}\p{N}]/u.test(linha)) return undefined;
  return linha.slice(0, maximo).replace(/[\uD800-\uDBFF]$/u, "");
}

function comFalta(estado: EstadoDaMorada, zona: ZonaDeEntrega): MoradaEmRecolha {
  const falta: FaltaDaMorada | null =
    zona.bairros.length > 1 && !estado.temBairro ? "bairro" : estado.temReferencia || estado.temPin ? null : "referencia";
  return { ...estado, falta };
}

export function operacoesDasMoradas(comTenant: ComTenant, cofre: CofreDasMoradas): OperacoesDasMoradas {
  return {
    async guardar(ctx, pedido) {
      const { tenantId } = exigirCtx(ctx);
      const { contactId, zonaId, moradaId } = pedido;
      if (!eUuid(contactId) || !eUuid(zonaId) || (moradaId !== null && !eUuid(moradaId))) return erro("VALIDATION_ERROR");
      const { rows } = await comTenant(tenantId, (cliente) => cliente.query(SQL_ZONAS_ACTIVAS, [tenantId]));
      const zonas = rows.map(comoZona);
      const zona = zonas.find((z) => z.id === zonaId.toLowerCase());
      if (zona === undefined) {
        return { tipo: "erro", erro: "VALIDATION_ERROR", morada: { motivo: "zona_indisponivel" } };
      }
      const bairro = limpo(pedido.bairro, LIMITE_DO_BAIRRO);
      if (bairro !== undefined) {
        const lido = casarDestino(bairro, zonas);
        if (lido.resultado === "uma" && lido.zona.id !== zona.id) {
          return {
            tipo: "erro",
            erro: "VALIDATION_ERROR",
            morada: { motivo: "bairro_de_outra_zona", zona: lido.zona },
          };
        }
      }
      const estado = await cofre.guardar({
        tenantId,
        contactId: contactId.toLowerCase(),
        zonaId: zona.id,
        moradaId: moradaId?.toLowerCase() ?? null,
        bairro,
        referencia: limpo(pedido.referencia, MAXIMO_DA_REFERENCIA),
      });
      return estado === null ? erro("NOT_FOUND") : ok(comFalta(estado, zona));
    },
  };
}

// ------------------------------------------------------------ a leitura do dono

/** A morada como o dono a vê, para a levar ou a dar a quem entrega. */
export interface MoradaDaEncomenda {
  readonly orderId: string;
  readonly bairro: string | null;
  readonly referencia: string | null;
  readonly pin: Pin | null;
}

/**
 * A linha de auditoria: `order.address_view`. **Sem a morada**, nem resumida. Os literais vão
 * por extenso, como no `../orders/contacto.ts`: a suite de base de dados lê o texto da constante.
 */
export const SQL_AUDITAR_MORADA = `
  SELECT platform.audit_append(
    $1::uuid, 'owner', $2, 'order.address_view', 'order', $3, NULL, sha256($4::bytea)
  )
`;

export function textoDaAuditoriaDaMorada(orderId: string, estado: string): string {
  return ["order.address_view", orderId, estado].join("\x1f");
}

export interface MontagemDaMorada {
  readonly lerEncomenda: MontagemDoContacto["lerEncomenda"];
  /** `null` sem a ligação do `kamba_identity`: a rota responde `UPSTREAM_DOWN`. */
  readonly cofre: CofreDasMoradas | null;
}

/**
 * A morada de **uma** encomenda, em claro, ao dono. A regra é a do contacto: só nos estados em
 * que ele ainda precisa dela, e fora deles o mesmo `NOT_FOUND` de uma que não existe.
 */
export async function moradaDaEncomenda(
  m: MontagemDaMorada,
  ctx: Ctx,
  orderId: string,
): Promise<ResultadoFinal<MoradaDaEncomenda>> {
  const { tenantId, actor } = exigirCtx(ctx);
  if (actor.kind !== "dono" || !eUuid(orderId)) return erro("NOT_FOUND");
  const lida = await m.lerEncomenda(ctx, orderId.toLowerCase());
  if (lida.tipo === "erro") {
    return lida.erro === "VALIDATION_ERROR" || lida.erro === "TENANT_MISMATCH" ? erro("NOT_FOUND") : lida;
  }
  const encomenda = lida.valor;
  if (!contactoNecessario(encomenda.estado)) return erro("NOT_FOUND");
  if (m.cofre === null) return erro("UPSTREAM_DOWN");
  const morada = await m.cofre.ler(
    { tenantId, contactId: encomenda.contactId, orderId: encomenda.orderId },
    async (cliente) => {
      await cliente.query(SQL_AUDITAR_MORADA, [
        tenantId,
        actor.id,
        encomenda.orderId,
        Buffer.from(textoDaAuditoriaDaMorada(encomenda.orderId, encomenda.estado), "utf8"),
      ]);
    },
  );
  return morada === null ? erro("NOT_FOUND") : ok({ orderId: encomenda.orderId, ...morada });
}
