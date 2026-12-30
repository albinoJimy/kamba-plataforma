/**
 * O SMS ao dono quando o WhatsApp não deixa entregar (KAM-483).
 *
 * A Meta só deixa escrever ao dono nas 24 h a seguir à última mensagem dele, e a KAMBÁ não usa
 * *templates* com ele (KAM-118 e KAM-368). O que ele perde então são pedidos e pagamentos. Este
 * módulo manda **um** SMS com quantos esperam por ele, e o dono abre a janela ao responder no
 * WhatsApp, por onde saem os avisos inteiros (KAM-434).
 *
 * ## A regra
 *
 *     conta        os pedidos (`order.created`, `payment.confirmed`) guardados na `held_notices`, e
 *                  os pagamentos que o cliente declarou e o dono ainda não confirmou. O stock baixo não
 *     sai se       a janela do dono está fechada, e há algum mais novo do que o último SMS
 *     espera       `FOLGA_MS`, para juntar os que chegam seguidos
 *     cala-se      das 20 h às 8 h de Luanda, como os lembretes aos clientes: sai de manhã, junto
 *     tectos       um por hora e três em 24 h, por loja (*proposta*)
 *
 * ## O número da loja parou
 *
 * Quando a Meta o desliga, desactiva a conta ou não a deixa responder (KAM-441), nada chega ao dono pelo WhatsApp,
 * nem com a janela aberta. Sai um SMS por aviso da Meta, com as mesmas horas de silêncio, o mesmo intervalo e o mesmo
 * tecto, e antes do dos pedidos.
 *
 * ## Um envio de que não se sabe o fim não se repete
 *
 * A linha na `owner_notices` escreve-se **antes** do envio. Se o fornecedor recusou, fica `falhado`,
 * e a volta seguinte pode tentar outra vez. Se a ligação caiu a meio, fica `pendente`, e conta como
 * enviado: o SMS pode ter saído, e o segundo paga-se. `entregue` quer dizer que o fornecedor o
 * aceitou, e não que chegou ao telefone.
 *
 * ## Quem o corre
 *
 * O `onboarding-lote`. O `kamba_batch` só diz que lojas têm número confirmado; tudo o resto lê-se
 * e escreve-se como `kamba_app`, no contexto da loja.
 */

import { SmsError, type SmsProvider } from "../sms/contrato.ts";
import { cunharDestino } from "../sms/destino.ts";
import type { NomeDeModelo, Parametros, PorVer } from "../sms/modelos.ts";
import type { Carteiro } from "../pagamentos/regua.ts";
import { comTenant, type ClienteSql } from "../tenant_guard/index.ts";
import type { CifraDoContacto } from "./cifra.ts";
import { SQL_CONTACTO_POR_SMS, SQL_ENTREGUE, SQL_FALHOU, SQL_REGISTAR } from "./consultas.ts";
import { chaveDoEpisodio, GATILHO_DA_MENSALIDADE, GATILHO_POR_DAR } from "./decisao.ts";
import { emSilencio, SILENCIO } from "./silencio.ts";

export { emSilencio, SILENCIO };

export const CANAL_SMS = "sms";

/** A flag, a mesma no `onboarding-lote` e no `onboarding-web`. Só `ligada` a liga. */
export const VARIAVEL_DO_SMS = "KAMBA_AVISOS_POR_SMS";

export function avisosPorSmsLigados(env: Readonly<Record<string, string | undefined>>): boolean {
  return env[VARIAVEL_DO_SMS]?.trim() === "ligada";
}

/** Quanto se espera por um aviso antes de o contar. *Proposta*. O dobro do que o AGR espera (KAM-434). */
export const FOLGA_MS = 10 * 60_000;
/** *Proposta*, por calibrar com o preço do fornecedor. */
export const INTERVALO_MS = 60 * 60_000;
export const TECTO_POR_DIA = 3;
const DIA_MS = 24 * 60 * 60_000;

export interface Situacao extends PorVer {
  /** O mais novo dos que se contam. `null` sem nenhum. */
  readonly maisNovo: Date | null;
  readonly janelaAberta: boolean;
  /** O último SMS, falhado ou não, e o último com pedidos ou pagamentos que saiu ou pode ter saído. */
  readonly ultimo: Date | null;
  readonly ultimoSaido: Date | null;
  /** Os que saíram ou podem ter saído. */
  readonly nasUltimas24h: number;
}

export const RAZOES = ["nada_por_ver", "janela_aberta", "ja_avisado", "silencio", "intervalo", "tecto_diario"] as const;
export type Razao = (typeof RAZOES)[number];

/** `null` se o SMS sai agora, ou porque não sai. */
export function decidirSms(s: Situacao, agora: Date): Razao | null {
  if (s.maisNovo === null) return "nada_por_ver";
  if (s.janelaAberta) return "janela_aberta";
  // Os que o último SMS contou têm todos mais do que a folga na hora em que ele saiu.
  if (s.ultimoSaido !== null && s.maisNovo.getTime() <= s.ultimoSaido.getTime() - FOLGA_MS) return "ja_avisado";
  if (emSilencio(agora)) return "silencio";
  if (s.ultimo !== null && agora.getTime() - s.ultimo.getTime() < INTERVALO_MS) return "intervalo";
  return s.nasUltimas24h >= TECTO_POR_DIA ? "tecto_diario" : null;
}

/** As lojas com um número confirmado. Uma restrita pela Meta continua a vender. **Sem `tenant_id`**: só sob `BYPASSRLS` (`kamba_batch`). */
export const SQL_LOJAS_COM_SMS = `
  SELECT c.tenant_id::text AS tenant_id
    FROM platform.owner_contacts c
    JOIN platform.tenants t ON t.id = c.tenant_id AND t.estado IN ('ativo', 'restrito')
   WHERE c.canal = 'sms' AND c.verificado_at IS NOT NULL AND c.invalido_at IS NULL
   ORDER BY c.tenant_id`;

/** Quando o dono trocou de número. O que se avisou antes foi ao outro, e o de agora ainda não o sabe (KAM-552). */
const DESDE_A_TROCA = `coalesce((SELECT max(t.decidido_at) FROM platform.owner_phone_changes t
                                   WHERE t.tenant_id = $1 AND t.estado = 'feita'), '-infinity')`;

/**
 * O que espera pelo dono, há mais do que a folga. Um pedido que entretanto caiu não se conta, a não
 * ser que esteja pago: aí há dinheiro a devolver.
 *
 * O dono não é avisado do que já fez (as mesmas leituras do AGR): o pagamento que ele confirmou, e o
 * que ele confirmou e espera pela segunda pessoa (KAM-433). Um pagamento data-se pela última
 * declaração do cliente, porque a acção do dono é a mesma em todas; ou pelo dia em que um dono novo passa a
 * poder confirmar (KAM-497), se for depois: até lá não se conta, e então conta-se de novo.
 */
export const SQL_SITUACAO = `
  WITH por_ver AS (
    SELECT 'pedido' AS que, h.order_id::text AS ref, h.criado_at
      FROM platform.held_notices h
      JOIN platform.orders_mirror o ON o.tenant_id = h.tenant_id AND o.id = h.order_id
     WHERE h.tenant_id = $1 AND h.destinatario = 'dono' AND h.estado = 'guardado'
       AND (h.tipo = 'payment.confirmed'
            OR (h.tipo = 'payment.manual_confirmed' AND NOT EXISTS (
                  SELECT 1 FROM platform.payment_charges p
                    JOIN LATERAL (SELECT m.actor_contact_id FROM platform.manual_confirmations m
                                   WHERE m.tenant_id = p.tenant_id AND m.charge_id = p.id AND m.decisao = 'confirma'
                                   ORDER BY m.criado_at DESC, m.id DESC LIMIT 1) u ON true
                    JOIN platform.contacts k ON k.tenant_id = p.tenant_id AND k.contact_id = u.actor_contact_id
                   WHERE p.tenant_id = h.tenant_id AND p.order_id = h.order_id AND k.papel = 'dono'))
            OR (h.tipo = 'order.created'
                AND o.estado NOT IN ('cancelada', 'expirada', 'reembolso_pendente', 'reembolsada')))
    UNION ALL
    SELECT 'pagamento', c.id::text, greatest(coalesce(d.criado_at, a.criado_at), (
             SELECT max(k.papel_mudou_at) + interval '24 hours' FROM platform.contacts k
              WHERE k.tenant_id = a.tenant_id AND k.papel = 'dono'))
      FROM platform.owner_actions a
      JOIN platform.payment_charges c ON c.tenant_id = a.tenant_id AND c.id::text = a.ref
      LEFT JOIN LATERAL (SELECT max(m.criado_at) AS criado_at FROM platform.manual_confirmations m
                          WHERE m.tenant_id = c.tenant_id AND m.charge_id = c.id AND m.fase = 'declaracao_cliente') d ON true
     WHERE a.tenant_id = $1 AND a.tipo = 'confirmar_pagamento' AND a.estado = 'pendente'
       AND c.estado = 'pendente_confirmacao'
       AND NOT EXISTS (
             SELECT 1 FROM platform.manual_confirmations m
              WHERE m.tenant_id = c.tenant_id AND m.charge_id = c.id AND m.fase = 'confirmacao'
                AND m.decisao = 'exige_segunda' AND m.valor_bate
                AND EXISTS (SELECT 1 FROM platform.contacts k
                             WHERE k.tenant_id = m.tenant_id AND k.contact_id = m.actor_contact_id AND k.papel = 'dono')
                AND NOT EXISTS (SELECT 1 FROM platform.manual_confirmations r
                                 WHERE r.tenant_id = m.tenant_id AND r.charge_id = m.charge_id
                                   AND ((r.fase = 'declaracao_cliente' AND r.criado_at > m.criado_at)
                                        OR (r.motivo = 'silencio_do_dono' AND r.criado_at >= m.criado_at))))
  ), contados AS (
    SELECT * FROM por_ver WHERE criado_at <= $2::timestamptz - make_interval(secs => $3::int)
  )
  SELECT (SELECT count(DISTINCT ref) FROM contados WHERE que = 'pedido')::int AS pedidos,
         (SELECT count(DISTINCT ref) FROM contados WHERE que = 'pagamento')::int AS pagamentos,
         (SELECT max(criado_at) FROM contados) AS mais_novo,
         EXISTS (SELECT 1 FROM platform.conversations v
                   JOIN platform.contacts k ON k.tenant_id = v.tenant_id AND k.contact_id = v.contact_id
                  WHERE v.tenant_id = $1 AND k.papel = 'dono' AND k.erased_at IS NULL AND k.merged_into IS NULL
                    AND v.window_expires_at > $2::timestamptz) AS janela_aberta,
         max(n.criado_at) AS ultimo,
         max(n.criado_at) FILTER (WHERE n.estado <> 'falhado' AND n.gatilho = 'avisos_por_dar'
                                    AND n.criado_at > ${DESDE_A_TROCA}) AS ultimo_saido,
         (count(*) FILTER (WHERE n.estado <> 'falhado' AND n.criado_at > $2::timestamptz - interval '24 hours'))::int AS nas_24h
    FROM platform.owner_notices n
   WHERE n.tenant_id = $1 AND n.canal = 'sms'`;

/**
 * Desde quando está parado o número da loja, e se já se mandou um SMS por isso (KAM-441). Uma restrição que caducou não
 * conta, mesmo antes de a volta a tirar. Uma loja com vários números conta o último aviso.
 */
export const SQL_NUMERO_PARADO = `
  SELECT p.em, EXISTS (SELECT 1 FROM platform.owner_notices n
                        WHERE n.tenant_id = $1 AND n.canal = 'sms' AND n.gatilho = 'canal_desligado'
                          AND n.estado <> 'falhado' AND n.criado_at >= p.em
                          AND n.criado_at > ${DESDE_A_TROCA}) AS avisado
    FROM (SELECT max((a.value ->> 'em')::timestamptz) AS em
            FROM platform.tenant_channels c CROSS JOIN LATERAL jsonb_each(c.avisos_meta) a
           WHERE c.tenant_id = $1 AND c.estado IN ('ativo', 'restrito', 'desligado')
             AND a.key IN ('parceria', 'ligacao', 'conta', 'responder') AND a.value ->> 'activo' = 'true'
             AND coalesce(coalesce((a.value ->> 'ate')::timestamptz, CASE WHEN a.key = 'responder'
                                   THEN (a.value ->> 'em')::timestamptz + interval '7 days' END) > $2::timestamptz, true)) p
   WHERE p.em IS NOT NULL`;

export const DESFECHOS = ["enviado", "recusado", "indisponivel", "incerto", "falhou"] as const;
export type Desfecho = (typeof DESFECHOS)[number];

export const METRICA_SMS_AO_DONO = "owner_sms_total";

/** Quantos SMS ao dono, por desfecho. Os contadores aparecem a zero, e nenhum leva a loja. */
export class MetricasDoSms {
  readonly #contas = new Map<Desfecho, number>(DESFECHOS.map((d) => [d, 0]));

  contar(d: Desfecho): void {
    this.#contas.set(d, (this.#contas.get(d) ?? 0) + 1);
  }

  exposicao(): string {
    return [
      `# HELP ${METRICA_SMS_AO_DONO} SMS ao dono com o que o WhatsApp nao deixou entregar, por desfecho.`,
      `# TYPE ${METRICA_SMS_AO_DONO} counter`,
      ...DESFECHOS.map((d) => `${METRICA_SMS_AO_DONO}{desfecho="${d}"} ${this.#contas.get(d) ?? 0}`),
      "",
    ].join("\n");
  }
}

/** Só o número a que se mandou: o dono pode tê-lo trocado enquanto o fornecedor respondia. */
const SQL_RECUSADO = `
  UPDATE platform.owner_contacts
     SET invalido_at = $3, motivo_invalido = 'rejeitado', actualizado_at = $3
   WHERE tenant_id = $1 AND canal = 'sms' AND endereco_enc = $2`;

/** Um conjunto de ligações, pela forma do `pg.Pool`. */
export interface Conjunto {
  connect(): Promise<ClienteSql & { release(erro?: Error | boolean): void }>;
}

export interface OpcoesDaVolta {
  readonly lote: { query(sql: string): Promise<{ readonly rows: readonly Record<string, unknown>[] }> };
  readonly app: Conjunto;
  readonly sms: SmsProvider;
  readonly cifra: CifraDoContacto;
  /** O *pepper* do destino do SMS (KAM-116). */
  readonly pepper: Uint8Array;
  readonly metricas: MetricasDoSms;
  readonly agora?: () => Date;
}

export interface RelatorioDoSms {
  readonly lojas: number;
  readonly enviados: number;
  /** As lojas em que algo correu mal, o fornecedor incluído. */
  readonly falhas: number;
}

type Linha = Readonly<Record<string, unknown>>;

/** As linhas de uma consulta: o `ClienteSql` da guarda devolve `unknown`. */
export async function linhas(bd: ClienteSql, sql: string, valores: readonly unknown[]): Promise<readonly Linha[]> {
  return ((await bd.query(sql, valores)) as { readonly rows: readonly Linha[] }).rows;
}

const instante = (v: unknown): Date | null => (v === null || v === undefined ? null : new Date(v as string | Date));

/** Uma transacção como `kamba_app`, no contexto da loja, com uma ligação só dela. */
export async function naLoja<T>(app: Conjunto, tenantId: string, trabalho: (bd: ClienteSql) => Promise<T>): Promise<T> {
  const ligacao = await app.connect();
  let estragada: Error | undefined;
  try {
    return await comTenant(ligacao, tenantId, trabalho);
  } catch (erro) {
    estragada = erro instanceof Error ? erro : new Error("comTenant falhou");
    throw erro;
  } finally {
    ligacao.release(estragada);
  }
}

/** Uma loja: decide, regista, e só depois manda. `null` se não havia SMS a mandar. */
async function avisar(o: OpcoesDaVolta, tenantId: string): Promise<Desfecho | null> {
  const agora = (o.agora ?? ((): Date => new Date()))();
  const registado = await naLoja(o.app, tenantId, async (bd) => {
    const [l] = await linhas(bd, SQL_SITUACAO, [tenantId, agora, FOLGA_MS / 1000]);
    if (l === undefined) return null;
    const porVer = { pedidos: Number(l["pedidos"]), pagamentos: Number(l["pagamentos"]) };
    const situacao: Situacao = {
      ...porVer,
      maisNovo: instante(l["mais_novo"]),
      janelaAberta: l["janela_aberta"] === true,
      ultimo: instante(l["ultimo"]),
      ultimoSaido: instante(l["ultimo_saido"]),
      nasUltimas24h: Number(l["nas_24h"]),
    };
    const [parado] = await linhas(bd, SQL_NUMERO_PARADO, [tenantId, agora]);
    const paradoEm = instante(parado?.["em"]);
    // A folga dá tempo à Meta de repor, e até lá o número conta como a funcionar.
    const haTempo = paradoEm !== null && agora.getTime() - paradoEm.getTime() >= FOLGA_MS;
    const doNumero =
      haTempo &&
      parado?.["avisado"] !== true &&
      decidirSms({ ...situacao, maisNovo: paradoEm, janelaAberta: false, ultimoSaido: null }, agora) === null;
    if (!doNumero && decidirSms({ ...situacao, janelaAberta: situacao.janelaAberta && !haTempo }, agora) !== null) {
      return null;
    }
    const contacto = await numeroDoDono(bd, o.cifra, tenantId);
    if (contacto === null) return null;
    // O episódio é a hora: duas voltas ao mesmo tempo escrevem a mesma chave, e uma delas desiste.
    const episodio = agora.toISOString().slice(0, 13);
    const gatilho = doNumero ? "canal_desligado" : GATILHO_POR_DAR;
    const chave = chaveDoEpisodio(tenantId, gatilho, episodio);
    const [aviso] = await linhas(bd, SQL_REGISTAR, [tenantId, gatilho, episodio, chave, 0, CANAL_SMS, agora]);
    return aviso === undefined ? null : { id: String(aviso["id"]), contacto, porVer: doNumero ? null : porVer, parado: haTempo };
  });
  if (registado === null) return null;
  const { id, contacto, porVer, parado } = registado;
  // Com o número parado, mandar escrever no WhatsApp era mandar para uma porta fechada.
  return porVer === null
    ? mandar(o, tenantId, id, contacto, "numero_parado", {}, agora)
    : mandar(o, tenantId, id, contacto, parado ? "avisos_no_painel" : "avisos_por_dar", { por_ver: porVer }, agora);
}

type OpcoesDoEnvio = Pick<OpcoesDaVolta, "app" | "sms" | "cifra" | "pepper">;
type NumeroDoDono = { readonly endereco: Uint8Array; readonly numero: string };

/** O número confirmado do dono, decifrado, ou `null` se não há a quem mandar. */
async function numeroDoDono(bd: ClienteSql, cifra: CifraDoContacto, tenantId: string): Promise<NumeroDoDono | null> {
  const [contacto] = await linhas(bd, SQL_CONTACTO_POR_SMS, [tenantId]);
  // O dono pode tê-lo retirado, ou mudado, depois da lista. E um de antes de ele trocar de número já não é dele (KAM-552).
  if (contacto === undefined || contacto["do_anterior"] === true || contacto["verificado_at"] === null || contacto["invalido_at"] !== null) return null;
  // Decifra-se antes de registar: sem a chave, não fica um aviso que ninguém tentou mandar.
  const endereco = contacto["endereco_enc"] as Uint8Array;
  return { endereco, numero: await cifra.decifrar(tenantId, endereco) };
}

/** Manda um aviso já registado, e escreve o que lhe aconteceu. */
async function mandar(
  o: OpcoesDoEnvio, tenantId: string, id: string, { endereco, numero }: NumeroDoDono,
  modelo: NomeDeModelo, parametros: Parametros, agora: Date,
): Promise<Exclude<Desfecho, "falhou">> {
  try {
    await o.sms.send(cunharDestino(numero, o.pepper), modelo, parametros, `aviso-${id}`);
  } catch (erro) {
    const codigo = erro instanceof SmsError ? erro.codigo : null;
    if (codigo !== "INVALID_DESTINATION" && codigo !== "RATE_LIMITED") return "incerto";
    const recusado = codigo === "INVALID_DESTINATION";
    await naLoja(o.app, tenantId, async (bd) => {
      await bd.query(SQL_FALHOU, [tenantId, id, recusado ? "rejeitado" : "indisponivel", agora]);
      if (recusado) await bd.query(SQL_RECUSADO, [tenantId, endereco, agora]);
    });
    return recusado ? "recusado" : "indisponivel";
  }
  await naLoja(o.app, tenantId, (bd) => bd.query(SQL_ENTREGUE, [tenantId, id, agora]));
  return "enviado";
}

/** Um SMS da mensalidade que o fornecedor recusou volta a tentar-se de hora a hora, até este número de vezes. *Propostas*. */
const TENTATIVAS_DA_MENSALIDADE = 10;

/** O aviso de um episódio: o primeiro a chegar regista-o, e um que falhou há mais de uma hora volta a tentar-se. */
const SQL_REGISTAR_OU_REPETIR = `
  INSERT INTO platform.owner_notices AS n (tenant_id, gatilho, episodio, chave, lembrete, canal, criado_at, actualizado_at)
  VALUES ($1, $2, $3, $4, 0, 'sms', $5, $5)
  ON CONFLICT (tenant_id, chave, lembrete, canal) DO UPDATE
     SET estado = 'pendente', falha_motivo = NULL, actualizado_at = EXCLUDED.actualizado_at
   WHERE n.estado = 'falhado' AND n.actualizado_at <= $5::timestamptz - make_interval(secs => $6::int) AND n.tentativas < $7::int
  RETURNING n.id`;

const SQL_QUANDO_CHEGOU = `
  SELECT entregue_at FROM platform.owner_notices
   WHERE tenant_id = $1 AND chave = $2 AND canal = 'sms' AND estado = 'entregue'`;

/**
 * Os SMS da mensalidade (KAM-534), pela mesma via e com a mesma regra de cima: regista-se antes de mandar, e um envio
 * de que não se sabe o fim não se repete. Fica então por entregar, e é uma pessoa que diz ao dono.
 */
export function carteiroDaMensalidade(o: OpcoesDoEnvio): Carteiro {
  return {
    async mandar({ tenantId, episodio, aviso, valorMinor, data, agora }) {
      const chave = chaveDoEpisodio(tenantId, GATILHO_DA_MENSALIDADE, episodio);
      const passo = await naLoja(o.app, tenantId, async (bd) => {
        const [feito] = await linhas(bd, SQL_QUANDO_CHEGOU, [tenantId, chave]);
        if (feito !== undefined) return new Date(feito["entregue_at"] as string | Date);
        const contacto = await numeroDoDono(bd, o.cifra, tenantId);
        if (contacto === null) return null;
        const [linha] = await linhas(bd, SQL_REGISTAR_OU_REPETIR, [
          tenantId, GATILHO_DA_MENSALIDADE, episodio, chave, agora, INTERVALO_MS / 1000, TENTATIVAS_DA_MENSALIDADE,
        ]);
        return linha === undefined ? null : { id: String(linha["id"]), contacto };
      });
      if (passo === null || passo instanceof Date) return passo;
      const parametros = { valor_minor: valorMinor, ...(data === undefined ? {} : { data }) };
      return (await mandar(o, tenantId, passo.id, passo.contacto, aviso, parametros, agora)) === "enviado" ? agora : null;
    },
  };
}

/** Uma volta por todas as lojas com número. Uma loja que falha não pára as outras. */
export async function voltaDoSmsAoDono(o: OpcoesDaVolta): Promise<RelatorioDoSms> {
  const { rows } = await o.lote.query(SQL_LOJAS_COM_SMS);
  let enviados = 0;
  let falhas = 0;
  for (const linha of rows) {
    let desfecho: Desfecho | null;
    try {
      desfecho = await avisar(o, String(linha["tenant_id"]));
    } catch {
      desfecho = "falhou";
    }
    if (desfecho === null) continue;
    o.metricas.contar(desfecho);
    if (desfecho === "enviado") enviados += 1;
    else falhas += 1;
  }
  return { lojas: rows.length, enviados, falhas };
}
