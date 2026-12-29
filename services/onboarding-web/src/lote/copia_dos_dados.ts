/**
 * A cópia dos dados que um cliente pediu na conversa (KAM-576, critério 11).
 *
 * O endereço cunha-o o envio (`@kamba/core-ts/resposta`, `copia.ts`), com uma chave que só está na mensagem. Aqui a chave
 * dá a loja e a pessoa, dentro do prazo de cinco minutos, e a cópia **escreve-se nesse momento**: não fica guardada.
 *
 * ```text
 * a chave                          kamba_batch      só o SHA-256 dela está na base, e é o que dá a loja
 * o nome, os contactos, a morada   kamba_identity   os únicos dados cifrados
 * tudo o resto                     kamba_app        sob a RLS da loja, com as fichas da pessoa em cada consulta
 * ```
 *
 * **Só com os dados dela**: cada consulta leva o `DELA`, e a `copia_dos_dados` do `db/tests_lote` põe outro cliente na
 * mesma loja, e a mesma pessoa noutra, e procura-os na cópia. O que fica de fora diz-se na página, e não se cala.
 */

import { ContactoApagadoError, lerMoradas, type Abridor, type CampoCifrado, type ClienteDeIdentidade, type Identidade } from "@kamba/core-ts/identity";
import type { ConjuntoDoLote } from "@kamba/core-ts/qualidade";
import { FORMA_DA_CHAVE, MINUTOS_DA_COPIA, resumoDaChave } from "@kamba/core-ts/resposta";
import { comBatch, comTenant } from "@kamba/core-ts/tenant_guard";

import { SQL_FICHAS } from "./apagamentos.ts";

/** A mesma no AGR, que percebe o pedido, no `onboarding-web`, que serve a página, e aqui. */
export const VARIAVEL_DA_COPIA = "KAMBA_COPIA_DOS_DADOS";
export const copiaLigada = (env: Readonly<Record<string, string | undefined>>): boolean => env[VARIAVEL_DA_COPIA]?.trim() === "ligada";

/** O máximo de mensagens que saem, das mais novas. ***Proposta***: a conversa dura 90 dias. */
export const MAXIMO_DE_MENSAGENS = 5_000;

/** `$1` o resumo da chave, `$2` os minutos. Uma loja encerrada já não responde pelos dados aqui. */
export const SQL_DA_CHAVE = `
  SELECT d.tenant_id::text, d.contact_id::text, t.nome AS loja
    FROM platform.dsar_requests d JOIN platform.tenants t ON t.id = d.tenant_id
   WHERE d.copia_hash = $1 AND d.tipo = 'exportacao' AND t.estado <> 'encerrado'
     AND d.copia_em > now() - make_interval(mins => $2::int)
`;

/** `$1` a loja, `$2` as fichas da pessoa. */
const dela = (tabela: string): string => `${tabela}.tenant_id = $1::uuid AND ${tabela}.contact_id = ANY($2::text[]::uuid[])`;

/**
 * Tudo em `jsonb_agg` dentro da encomenda dela: estas tabelas só chegam à pessoa pela encomenda. O `motivo` de uma devolução
 * fica de fora: é texto livre de quem opera.
 */
const daEncomenda = (nome: string, tabela: string, campos: string, ordem: string): string => `
         (SELECT jsonb_agg(jsonb_build_object(${campos}) ORDER BY ${ordem}) FROM platform.${tabela} x
           WHERE x.tenant_id = o.tenant_id AND x.order_id = o.id) AS ${nome}`;

export const CONSULTAS = {
  encomendas: `
  SELECT o.numero_publico AS numero, o.estado, o.criado_at, o.lines_snapshot AS artigos, o.total_minor::text, o.currency,
         o.entrega_modo, o.entrega_zona_nome, o.entrega_minor::text, o.levantamento_ponto_nome, o.meio_pagamento,
         o.paga_at, o.paga_via, o.entregue_at, o.deleted_at AS anulada_at,${[
           daEncomenda("pagamentos", "payment_charges", "'metodo', x.metodo, 'referencia', x.referencia, 'estado', x.estado, 'valor_minor', x.amount_minor, 'criado_at', x.criado_at", "x.criado_at, x.id"),
           daEncomenda("devolucoes", "refund_cases", "'estado', x.estado, 'valor_minor', x.valor_minor, 'criado_at', x.criado_at, 'fechado_at', x.fechado_at", "x.criado_at, x.id"),
           daEncomenda("artigos_em_falta", "order_missing_items", "'linhas', x.linhas, 'valor_minor', x.valor_minor, 'escolha', x.escolha, 'escolhida_at', x.escolhida_at, 'resolucao', x.resolucao", "x.criada_at, x.id"),
           daEncomenda("pedidos_de_cancelamento", "order_cancel_requests", "'pedido_at', x.pedido_at, 'decisao', x.decisao, 'decidido_at', x.decidido_at", "x.pedido_at, x.id"),
           daEncomenda("entregas", "order_delivery_log", "'estado', x.para, 'motivo_falha', x.motivo_falha, 'recebido_por', x.recebido_por, 'nova_data', x.nova_data, 'novo_periodo', x.novo_periodo, 'criado_at', x.criado_at", "x.version"),
           daEncomenda("correccoes", "order_corrections", "'tipo', x.tipo, 'motivo', x.motivo, 'estado', x.estado, 'linhas', x.linhas, 'total_minor', x.total_minor, 'criado_at', x.criado_at, 'resolvida_at', x.resolvida_at", "x.criado_at, x.id"),
         ].join(",")}
    FROM platform.orders_mirror o WHERE ${dela("o")} ORDER BY o.criado_at DESC, o.id`,
  carrinhos: `SELECT c.linhas AS artigos, c.total_minor::text, c.estado, c.criado_at, c.expira_at FROM platform.saved_carts c WHERE ${dela("c")} ORDER BY c.criado_at DESC`,
  orcamentos: `
  SELECT q.sku AS artigo, q.quantidade, q.estado, q.valor_minor::text, q.currency, q.condicoes, q.criado_at, q.respondido_at
    FROM platform.quote_requests q WHERE ${dela("q")} ORDER BY q.criado_at DESC`,
  marcacoes: `
  SELECT s.nome AS servico, b.inicio_at, b.fim_at, b.estado, b.criado_at
    FROM servicos.bookings b JOIN servicos.services s ON s.tenant_id = b.tenant_id AND s.service_id = b.service_id
   WHERE ${dela("b")} ORDER BY b.inicio_at DESC`,
  autorizacoes: `SELECT a.purpose AS para, a.accepted AS aceite, a.text_version AS texto, a.ocorrido_em FROM platform.consent_actual a WHERE ${dela("a")} ORDER BY a.purpose`,
  ficheiros: `SELECT f.classe AS tipo, f.content_type, f.criado_at, f.retain_until AS guardado_ate FROM platform.media_assets f WHERE ${dela("f")} ORDER BY f.criado_at DESC`,
  mensagens: `
  SELECT * FROM (
    SELECT m.criado_at AS em, 'cliente' AS de, m.texto FROM platform.agent_messages m WHERE ${dela("m")}
    UNION ALL
    SELECT r.criado_at, 'loja', r.texto FROM platform.agent_replies r WHERE ${dela("r")}
  ) t ORDER BY em DESC LIMIT ${String(MAXIMO_DE_MENSAGENS)}`,
} as const;

/** O que a cópia não traz, dito na página e no ficheiro. Se se tem de dar é `(a confirmar por parecer)`. */
export const NAO_INCLUIDO = [
  "As imagens e os ficheiros que mandou, e o que falou directamente com um colega da loja. Para os ter, fale com a loja na conversa do WhatsApp.",
  "Os lembretes que a loja lhe mandou, os preços que pediu sem encomendar, as escolhas de autorização que já mudou, as verificações contra abusos e os registos técnicos do serviço.",
] as const;

/** O nome da cifra de cada campo que o cliente deu: os do `CIFRA_DO_CAMPO` do COM. */
const SQL_DETALHES = `
  SELECT campo, valor_enc, dek_id, criado_at FROM platform.contact_details
   WHERE tenant_id = $1 AND contact_id = $2 AND estado = 'dado' ORDER BY campo, criado_at
`;

type Linhas = readonly Readonly<Record<string, unknown>>[];
export interface CopiaDosDados {
  readonly formato: 1;
  readonly loja: string;
  readonly escrita_em: string;
  readonly contactos: { readonly telefones: readonly string[]; readonly dados: Linhas; readonly moradas: Linhas };
  readonly encomendas: Linhas;
  readonly carrinhos: Linhas;
  readonly orcamentos: Linhas;
  readonly marcacoes: Linhas;
  readonly autorizacoes: Linhas;
  readonly ficheiros: Linhas;
  readonly mensagens: Linhas;
  /** Havia mais mensagens do que as que aqui estão. */
  readonly mensagens_cortadas: boolean;
  readonly nao_incluido: readonly string[];
}

/** A cópia de quem tem esta chave, ou `null`: passou o prazo, houve outra depois, ou nunca existiu. */
export type LerCopia = (chave: string) => Promise<CopiaDosDados | null>;

interface Conjunto {
  connect(): Promise<ClienteDeIdentidade & { release(erro?: Error | boolean): void }>;
}

export function copiaDosDados(o: {
  readonly lote: ConjuntoDoLote;
  readonly app: ConjuntoDoLote;
  readonly identidades: Conjunto;
  readonly identidade: Pick<Identidade, "lerEndpoints" | "comAbertura">;
}): LerCopia {
  return async (chave) => {
    if (!FORMA_DA_CHAVE.test(chave)) return null;
    const quem = await numaLigacao(o.lote, (bd) =>
      comBatch(bd, "copia_dos_dados", async () => {
        const [d] = (await bd.query(SQL_DA_CHAVE, [resumoDaChave(chave), MINUTOS_DA_COPIA])).rows as Record<string, string>[];
        if (d === undefined) return null;
        const [f] = (await bd.query(SQL_FICHAS, [d["tenant_id"], d["contact_id"]])).rows as { fichas: string[] }[];
        return { tenantId: d["tenant_id"] as string, contactId: d["contact_id"] as string, loja: d["loja"] as string, fichas: f?.fichas ?? [] };
      }),
    );
    if (quem === null) return null;
    const contactos = await numaLigacao(o.identidades, (bd) => lerContactos(o.identidade, bd, quem.tenantId, quem.contactId));
    const resto = await numaLigacao(o.app, (bd) =>
      comTenant(bd, quem.tenantId, async () => {
        const lidas = {} as Record<keyof typeof CONSULTAS, Linhas>;
        for (const nome of Object.keys(CONSULTAS) as (keyof typeof CONSULTAS)[]) {
          lidas[nome] = (await bd.query(CONSULTAS[nome], [quem.tenantId, quem.fichas])).rows as Linhas;
        }
        return lidas;
      }),
    );
    return { formato: 1, loja: quem.loja, escrita_em: new Date().toISOString(), contactos, ...resto, mensagens_cortadas: resto.mensagens.length === MAXIMO_DE_MENSAGENS, nao_incluido: NAO_INCLUIDO };
  };
}

/** Quem já se apagou não tem contactos: sai o que a loja ainda guarda. */
async function lerContactos(
  identidade: Pick<Identidade, "lerEndpoints" | "comAbertura">,
  bd: ClienteDeIdentidade,
  tenantId: string,
  contactId: string,
): Promise<CopiaDosDados["contactos"]> {
  try {
    const { telefones } = await identidade.lerEndpoints(bd, tenantId, contactId, { soTelefones: true });
    const cifrados = await identidade.comAbertura(bd, tenantId, contactId, async (a: Abridor) => {
      const dados = [];
      for (const l of (await bd.query(SQL_DETALHES, [tenantId, a.contactId])).rows) {
        const valor = await a.abrir(`detalhe_${String(l["campo"])}` as CampoCifrado, { cifra: l["valor_enc"] as Buffer, dekId: String(l["dek_id"]) });
        dados.push({ campo: l["campo"], valor, dado_em: l["criado_at"] });
      }
      const moradas = (await lerMoradas(bd, tenantId, a)).map((m) => ({ bairro: m.bairro, referencia: m.referencia, localizacao: m.pin, dada_em: m.dadaEm }));
      return { dados, moradas };
    });
    return { telefones: [...new Set(telefones.map((t) => t.telefone))], ...cifrados };
  } catch (erro) {
    if (erro instanceof ContactoApagadoError) return { telefones: [], dados: [], moradas: [] };
    throw erro;
  }
}

/** Uma ligação que falhou não volta ao conjunto. */
async function numaLigacao<L extends { release(erro?: Error | boolean): void }, T>(conjunto: { connect(): Promise<L> }, uso: (bd: L) => Promise<T>): Promise<T> {
  const bd = await conjunto.connect();
  let estragada: Error | undefined;
  try {
    return await uso(bd);
  } catch (erro) {
    estragada = erro instanceof Error ? erro : new Error("copia");
    throw erro;
  } finally {
    bd.release(estragada);
  }
}
