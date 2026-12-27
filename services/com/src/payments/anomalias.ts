/**
 * A ligação do motor de anomalias do KAM-060 à base e às métricas deste serviço.
 *
 * O motor vive em `@kamba/core-ts/pagamentos` e é puro: recebe uma fotografia e
 * devolve sinais. Este ficheiro é a **raiz de composição** — o único sítio onde
 * o SQL do motor encontra uma ligação, onde os sinais encontram o contador do
 * `/metrics`, e onde um alerta encontra o `logger`.
 *
 * ## Porque é que isto é um ficheiro e não três linhas no consumidor
 *
 * O `./consumidor.ts` está nos `excluidos` do `ci/thresholds.yaml` por ser casca
 * sobre BullMQ, `pg` e Hono — e o estrato `critico` do padrão de `payments`
 * (escrito com asteriscos no `ci/thresholds.yaml`, que não se repetem aqui à
 * letra porque fechariam este comentário) exige 90% por ficheiro. Uma composição
 * escondida lá dentro era lógica não medida num caminho de dinheiro. É a mesma
 * separação que o KAM-055 fez entre o `./arranque.ts` (medido) e o
 * `./consumidor.ts` (excluído), e pela mesma razão.
 *
 * ## O que este ficheiro **não** faz
 *
 * Não abre ligações, não lê variáveis de ambiente e não tem relógio: recebe a
 * ligação, a janela e o instante por argumento. Sem isso o ensaio precisava de
 * um PostgreSQL para medir um mapeamento de colunas, que é a parte onde um
 * `contact_id` aterra na coluna do `charge_id` sem ninguém ver.
 */

import {
  ALERTA_DE_ESCRITA,
  ALERTA_DE_ORFAO,
  ALERTA_DE_SINAL,
  JANELAS_PROPOSTAS,
  LIMIARES_PROPOSTOS,
  REGRAS,
  REGRA_POR_ID,
  SQL_ANOMALIAS_AJUSTES_FEITOS,
  SQL_ANOMALIAS_CASA,
  SQL_ANOMALIAS_COBRANCAS,
  SQL_ANOMALIAS_CONFIRMACOES,
  SQL_ANOMALIAS_EVENTOS,
  SQL_ANOMALIAS_RECUSAS,
  SQL_ANOMALIAS_REEMBOLSOS,
  SQL_REGISTAR_SINAL,
  detectarAnomalias,
  lerExtracto,
  reconciliar,
  sinaisDaReconciliacao,
} from "@kamba/core-ts/pagamentos";
import type {
  AjusteProposto,
  CasoDeReembolsoObservado,
  CobrancaObservada,
  EscritaDeSinais,
  ConfirmacaoObservada,
  ContactoDaCasa,
  EventoObservado,
  Fotografia,
  LeituraDeAnomalias,
  RecusaDeCallback,
  RelatorioDeAnomalias,
  Sinal,
  TipoDeEventoDoLedger,
} from "@kamba/core-ts/pagamentos";

import { SINAIS } from "./metricas.ts";

/** O mínimo que uma ligação precisa de saber fazer. O padrão do `./arranque.ts`. */
export interface ClienteDeLeitura {
  query(
    sql: string,
    parametros?: readonly unknown[],
  ): Promise<{ rows: Record<string, unknown>[] }>;
}

/**
 * Os tipos de evento que a fotografia lê.
 *
 * **Lista fechada e não «todos»**, e a razão é custo e não pureza: a
 * `payment_events` é o *ledger* inteiro e cresce para sempre, e uma leitura sem
 * filtro de tipo trazia os `cobranca_criada` e os `referencia_emitida` de todas
 * as cobranças da janela para o motor não olhar para nenhum deles.
 */
export const TIPOS_QUE_O_MOTOR_LE: readonly TipoDeEventoDoLedger[] = [
  "pagamento_divergente",
  "pagamento_orfao",
  "pagamento_duplicado",
];

/** A loja da transacção. `true` é `SET LOCAL`: morre com ela, e a loja seguinte não o herda. */
export const SQL_CONTEXTO = "SELECT set_config('app.tenant_id', $1, true)";

/** Quantas horas para trás a fotografia lê. A janela mais larga das regras. */
export const HORAS_DA_FOTOGRAFIA = 720;

/**
 * Horas para trás a partir de um instante, em ISO.
 *
 * Exportada para ter ensaio próprio: um erro de sinal aqui fazia a fotografia
 * ler o futuro, e o motor devolvia zero sinais com toda a convicção.
 */
export function desde(agora: Date, horas: number): string {
  return new Date(agora.getTime() - horas * 3_600_000).toISOString();
}

/**
 * `null` em `undefined` ou `null`, e a cadeia em todo o resto.
 *
 * O condutor de `pg` devolve `uuid` como cadeia e `NULL` como `null`; um
 * `String(null)` dava a cadeia `"null"`, que passa por um `Uuid` sem reclamar e
 * casa com nada. É o defeito que esta função existe para não ter em dez sítios.
 */
function _ouNulo(valor: unknown): string | null {
  return valor === null || valor === undefined ? null : String(valor);
}

/**
 * A fotografia de **uma** loja, lida numa ligação e uma consulta de cada vez.
 *
 * Quem a corre é o `kamba_batch`, que vê todas as lojas: cada consulta leva a loja. A
 * `confirmadores_das_anomalias` lê-a do contexto, e por isso o contexto se define antes.
 */
export function leituraSobre(
  bd: ClienteDeLeitura,
  tenantId: string,
  agora: Date,
  horas: number = HORAS_DA_FOTOGRAFIA,
): LeituraDeAnomalias {
  return {
    async fotografar(): Promise<Fotografia> {
      const limite = desde(agora, horas);
      await bd.query(SQL_CONTEXTO, [tenantId]);
      const eventos = await bd.query(SQL_ANOMALIAS_EVENTOS, [[...TIPOS_QUE_O_MOTOR_LE], limite, tenantId]);
      const cobrancas = await bd.query(SQL_ANOMALIAS_COBRANCAS, [limite, tenantId]);
      const confirmacoes = await bd.query(SQL_ANOMALIAS_CONFIRMACOES, [limite, tenantId]);
      const recusas = await bd.query(SQL_ANOMALIAS_RECUSAS, [limite, tenantId]);
      const casa = await bd.query(SQL_ANOMALIAS_CASA, [limite]);
      const reembolsos = await bd.query(SQL_ANOMALIAS_REEMBOLSOS, [limite, tenantId]);
      return {
        eventos: eventos.rows.map(_evento),
        cobrancas: cobrancas.rows.map(_cobranca),
        confirmacoes: confirmacoes.rows.map(_confirmacao),
        recusas: recusas.rows.map(_recusa),
        casa: casa.rows.map(_contacto),
        reembolsos: reembolsos.rows.map(_reembolso),
        agora: agora.toISOString(),
      };
    },
  };
}

function _evento(linha: Record<string, unknown>): EventoObservado {
  return {
    eventId: BigInt(String(linha["id"])),
    tenantId: String(linha["tenant_id"]),
    chargeId: String(linha["charge_id"]),
    accountId: String(linha["account_id"]),
    tipoEvento: String(linha["tipo_evento"]) as TipoDeEventoDoLedger,
    sequencia: Number(linha["sequencia"]),
    // **`BigInt(String(...))` e não `BigInt(...)`**, pela razão do `./efeito.ts`:
    // a coluna é `bigint` e o condutor devolve-a como cadeia, e um `Number` pelo
    // meio arredondava em silêncio num caminho de dinheiro.
    valorMinor: BigInt(String(linha["valor_minor"])),
    instante: _instante(linha["instante"]),
  };
}

function _cobranca(linha: Record<string, unknown>): CobrancaObservada {
  return {
    chargeId: String(linha["id"]),
    tenantId: String(linha["tenant_id"]),
    accountId: String(linha["account_id"]),
    orderId: _ouNulo(linha["order_id"]),
    estado: String(linha["estado"]),
    metodo: String(linha["metodo"]),
    amountMinor: BigInt(String(linha["amount_minor"])),
    payerHmac: _ouNulo(linha["payer_hmac"]),
    contactId: _ouNulo(linha["contact_id"]),
    // **A `referencia` era lida e descartada**, e isso tornava a reconciliação
    // impossível de ligar: o `SQL_ANOMALIAS_COBRANCAS` selecciona-a desde o
    // início e este mapeamento não a punha no objecto, pelo que o
    // `referenciaPorCobranca` do `reconciliar` não tinha produtor nenhum. Achado
    // da revisão adversarial, e é a classe de defeito que só se vê a cruzar o
    // SQL com o mapeamento — nenhum ensaio do motor o podia ver.
    referencia: _ouNulo(linha["referencia"]),
    criadoEm: _instante(linha["criado_at"]),
  };
}

function _confirmacao(linha: Record<string, unknown>): ConfirmacaoObservada {
  return {
    chargeId: String(linha["charge_id"]),
    tenantId: String(linha["tenant_id"]),
    contactId: String(linha["actor_contact_id"]),
    decisao: String(linha["decisao"]),
    instante: _instante(linha["criado_at"]),
  };
}

function _recusa(linha: Record<string, unknown>): RecusaDeCallback {
  return {
    accountId: String(linha["account_id"]),
    instante: _instante(linha["recebido_at"]),
  };
}

/**
 * Um caso de reembolso de duplicado (KAM-197), por cobranca.
 *
 * O `id` do caso vai para o `casoId` e o `charge_id` da juncao para o
 * `chargeId`: os dois sao UUID, e trocados davam um `refund_case` com o
 * identificador de uma cobranca — e o ensaio da composicao que o prende.
 */
function _reembolso(linha: Record<string, unknown>): CasoDeReembolsoObservado {
  return {
    casoId: String(linha["id"]),
    tenantId: String(linha["tenant_id"]),
    chargeId: String(linha["charge_id"]),
    valorMinor: BigInt(String(linha["valor_minor"])),
  };
}

function _contacto(linha: Record<string, unknown>): ContactoDaCasa {
  return {
    contactId: String(linha["contact_id"]),
    phoneHmac: _ouNulo(linha["phone_hmac"]),
  };
}

/**
 * Um `timestamptz` em ISO, venha ele como `Date` ou como cadeia.
 *
 * O condutor de `pg` devolve `Date` por omissão e cadeia quando quem configurou
 * o `pg-types` o pediu; as duas formas aparecem nesta árvore. Um `String(date)`
 * dava `"Mon Nov 08 2026 ..."`, que o `Date.parse` do motor lê — **mas sem
 * fuso**, pelo que uma janela de uma hora passava a depender do fuso do
 * processo. O ISO não tem esse problema.
 */
function _instante(valor: unknown): string {
  if (valor instanceof Date) return valor.toISOString();
  const texto = String(valor);
  const t = Date.parse(texto);
  // Uma data ilegível passa como está: o `_naJanela` do motor trata-a como fora
  // da janela, e inventar aqui um instante era dar à regra um dado que a base
  // não deu.
  return Number.isNaN(t) ? texto : new Date(t).toISOString();
}

/** Os alertas que esta raiz encaminha, para o ensaio não os escrever à mão. */
export const ALERTAS_DO_MOTOR = [
  ALERTA_DE_SINAL,
  ALERTA_DE_ORFAO,
  ALERTA_DE_ESCRITA,
] as const;

export type DependenciasDaCorrida = {
  readonly bd: ClienteDeLeitura;
  readonly tenantId: string;
  readonly agora: Date;
  readonly horas?: number | undefined;
  /**
   * Para onde vai um alerta. O `log` da biblioteca tem *allowlist* de campos
   * (`docs/tecnica/08` §7.3), pelo que o detalhe do alerta **não** vai para o
   * `logger`: quem chama decide, e o consumidor passa-lhe só o `outcome`.
   */
  alertar?(alerta: string, detalhe: Record<string, unknown>): void;
  /**
   * `true` corre o motor **sem** persistir, e e para quem so quer medir.
   *
   * A omissao e persistir: um *job* que calcula sinais e nao os escreve e o
   * estado que o `ALERTA_DE_ESCRITA` existe para denunciar, e nao se faz dele a
   * omissao de ninguem.
   */
  readonly semEscrita?: boolean | undefined;
};

/**
 * Corre o motor para um tenant, com o contador deste serviço ligado.
 *
 * **O `contar` é a ligação, e é o que um ensaio tem de matar.** Sem ele o
 * `detectarAnomalias` corre igual, devolve os mesmos sinais e passa todos os
 * ensaios do motor — e o `/metrics` deste processo fica a servir oito séries a
 * zero para sempre, que é o defeito que o `ops/metricas/catalogo.yaml` nomeia
 * («um painel que cita uma métrica que ninguém expõe mostra um gráfico vazio
 * para sempre»).
 */
export async function correrMotorDeAnomalias(
  deps: DependenciasDaCorrida,
): Promise<RelatorioDeAnomalias> {
  return detectarAnomalias({
    leitura: leituraSobre(deps.bd, deps.tenantId, deps.agora, deps.horas),
    // **A escrita e a segunda ligacao desta raiz**, e e a que fecha o caminho:
    // sem ela o motor calculava sinais e levantava o `ALERTA_DE_ESCRITA` a dizer
    // que nao tinha onde os por. Passa-se `undefined` quando quem chama nao a
    // quer — e o que o ensaio da corrida sem escrita mede.
    ...(deps.semEscrita === true
      ? {}
      : { escrita: escritaSobre(deps.bd, deps.tenantId) }),
    contar: (regra) => SINAIS.contar(regra),
    ...(deps.alertar === undefined ? {} : { alertar: deps.alertar }),
  });
}

/** A regra de cada sinal, pelo nome que a base guarda. */
const REGRA_PELO_NOME = new Map(REGRAS.map((r) => [r.regra, r]));

/**
 * Durante quanto tempo a mesma anomalia é a mesma: a janela da **regra**.
 *
 * Um órfão vê-se em todas as corridas durante trinta dias. Com uma hora fixa, dava uma linha por
 * hora, e uma pessoa que já o tivesse visto voltava a tê-lo à frente na hora seguinte.
 */
export function janelaDoSinal(sinal: Sinal): string {
  const regra = REGRA_PELO_NOME.get(sinal.regra);
  if (regra === undefined) throw new Error(`a regra ${sinal.regra} não é do motor`);
  return `${JANELAS_PROPOSTAS[regra.id]} hours`;
}

/**
 * O que faz de dois sinais a mesma anomalia: o evento, senão a cobrança, senão a pessoa, senão a conta.
 *
 * A R-01 é por conta: a cobrança que traz é a da divergência mais recente, e muda a cada uma.
 */
export function chaveDoSinal(sinal: Sinal): string {
  const { event_id: evento, account_id: conta } = sinal.detalhe;
  const quem =
    evento ?? (sinal.regra === REGRA_POR_ID["R-01"].regra ? conta : (sinal.chargeId ?? sinal.contactId ?? conta));
  return `${sinal.regra}:${String(quem)}`;
}

/** Uma regra que conta numa conta: quantas vezes chegam, para contar outra vez o que veio depois de alguém ver. */
export function rajadaDoSinal(sinal: Sinal): Rajada | null {
  const id = REGRA_PELO_NOME.get(sinal.regra)?.id;
  if (id !== "R-01" && id !== "R-02") return null;
  return { conta: String(sinal.detalhe["account_id"]), limiar: LIMIARES_PROPOSTOS[id] };
}

/** Uma corrida de cada vez por loja, até ao fim da transacção. */
export const SQL_UMA_DE_CADA_VEZ = "SELECT pg_advisory_xact_lock(hashtextextended('payment_anomalies:' || $1::text, 0))";

/**
 * O motor trouxe um sinal de um tenant que não é o desta corrida.
 *
 * Não é defensividade solta: o `correrMotorDeAnomalias` corre **por tenant**, e
 * cada leitura da fotografia leva a loja, porque o `kamba_batch` as vê todas. Um
 * sinal de outro tenant aqui significa que uma leitura deixou de a levar, e nesse
 * caso escrever era pior do que recusar.
 */
export class SinalDeOutroTenant extends Error {
  override readonly name = "SinalDeOutroTenant";

  constructor(daCorrida: string, doSinal: string) {
    super(
      `a corrida é do tenant ${daCorrida} e o sinal é do ${doSinal}: a ` +
        "platform.fraud_signals tem FORCE ROW LEVEL SECURITY e a política " +
        "recusaria com 42501, porque o SECURITY DEFINER da porta dá privilégio " +
        "e não dá isolamento (revisão 0032)",
    );
  }
}

/**
 * A implementação da `EscritaDeSinais`, sobre a `platform.registar_sinal_de_anomalia`.
 *
 * **Uma chamada por sinal e não um `INSERT` em lote**, e a razão é a porta: ela é
 * `SECURITY DEFINER` e valida cada sinal — a regra contra a lista fechada, o
 * `detalhe` sem PII, e a janela — e um lote passava-lhe um conjunto que ela teria
 * de validar linha a linha de qualquer forma. O que se perde em ida e volta
 * ganha-se em a recusa dizer **qual** sinal foi recusado.
 *
 * Conta os sinais que ficaram em linha nova. Um `id` que já existia não conta:
 * ver o `persistidos` do `RelatorioDeAnomalias`.
 */
export function escritaSobre(bd: ClienteDeLeitura, tenantId: string): EscritaDeSinais {
  return {
    async persistir(sinais: readonly Sinal[]): Promise<number> {
      // **Sem sinais nao se fala com a base.** O `detectarAnomalias` chama esta
      // porta sempre que ela existe, e o caso comum de um *job* periodico e
      // «zero anomalias»: sem esta saida, cada corrida limpa gastava uma ida e
      // volta a definir um contexto que ninguem ia usar.
      if (sinais.length === 0) return 0;
      // **O contexto do tenant define-se aqui, e sem ele a porta leva `42501`.**
      //
      // A `0032` põe `FORCE ROW LEVEL SECURITY` na `fraud_signals` e escreve
      // porquê: o `SECURITY DEFINER` «dá privilégio e não dá isolamento» —
      // a função corre como o dono, que é `NOBYPASSRLS`, e o `FORCE` vincula
      // também o dono. O `app.tenant_id` de quem chama é o que a política
      // avalia, e o `BYPASSRLS` do `kamba_batch` não ajuda porque a função não
      // corre como ele.
      //
      // `true` no terceiro argumento é `SET LOCAL`: morre com a transacção, que
      // é a disciplina desta casa — um contexto que sobrevivesse ao `COMMIT`
      // deixava a ligação seguinte a escrever no tenant anterior.
      await bd.query(SQL_CONTEXTO, [tenantId]);
      // Uma volta à mão ao lado da do `CronJob`: a segunda espera, e encontra os sinais da primeira.
      await bd.query(SQL_UMA_DE_CADA_VEZ, [tenantId]);
      const vistos = new Set<string>();
      for (const sinal of sinais) {
        // **Fail-closed antes da base.** A RLS recusaria igual, e com `42501`;
        // recusar aqui dá a quem lê o registo a razão em vez do SQLSTATE, e
        // impede que uma fotografia de outro tenant entre por engano num `job`
        // que corre tenant a tenant.
        if (sinal.tenantId !== tenantId) {
          throw new SinalDeOutroTenant(tenantId, sinal.tenantId);
        }
        const { rows } = await bd.query(SQL_REGISTAR_SINAL, [
          sinal.tenantId,
          sinal.regra,
          sinal.severidade,
          sinal.accao,
          sinal.contactId,
          sinal.chargeId,
          JSON.stringify(sinal.detalhe),
          janelaDoSinal(sinal),
        ]);
        const id = rows[0]?.["id"];
        if (id !== undefined && id !== null) vistos.add(String(id));
        await abrirAnomalia(bd, {
          tenantId,
          tipo: sinal.regra,
          gravidade: sinal.severidade,
          chave: chaveDoSinal(sinal),
          chargeId: sinal.chargeId,
          sinalId: _ouNulo(id),
          janela: janelaDoSinal(sinal),
          rajada: rajadaDoSinal(sinal),
        });
      }
      return vistos.size;
    },
  };
}

// --------------------------------------------- o que fica à frente de uma pessoa

export interface Rajada {
  readonly conta: string;
  readonly limiar: number;
}

/** Uma anomalia por ver. `janela` nula: depois de vista, a mesma só volta se entretanto tiver passado. */
export interface AnomaliaAAbrir {
  /** Nulo: é o da cobrança. */
  readonly tenantId: string | null;
  readonly tipo: string;
  readonly gravidade: number;
  readonly chave: string;
  readonly chargeId: string | null;
  readonly sinalId: string | null;
  readonly janela: string | null;
  readonly rajada?: Rajada | null;
}

/**
 * Uma linha por anomalia enquanto ninguém a vir, e nenhuma se alguém já a viu dentro da janela.
 *
 * O índice único parcial resolve duas corridas ao mesmo tempo: a segunda só lhe acerta a hora.
 *
 * A R-01 e a R-02 olham para uma hora, e calá-las outra hora depois de vistas perdia uma segunda rajada. Voltam se o que
 * veio depois de alguém ver chega, sozinho, ao limiar da regra.
 */
export const SQL_ABRIR_ANOMALIA = `
  WITH loja AS (
    SELECT coalesce($1::uuid, (SELECT c.tenant_id FROM platform.payment_charges c WHERE c.id = $5::uuid)) AS tenant_id
  )
  INSERT INTO platform.payment_anomalies AS a (tenant_id, tipo, gravidade, chave, charge_id, signal_id)
  SELECT l.tenant_id, $2, $3::smallint, $4, $5::uuid, $6::bigint
    FROM loja l
   WHERE NOT EXISTS (
     SELECT 1 FROM platform.payment_anomalies v
      WHERE v.tenant_id = l.tenant_id AND v.chave = $4 AND v.vista_at IS NOT NULL
        AND CASE WHEN $7::interval IS NULL THEN v.passou_at IS NULL ELSE v.ultima_at > now() - $7::interval END
        AND ($8::uuid IS NULL OR $9::int > CASE $2
              WHEN 'hmac_invalido_em_massa' THEN (
                SELECT count(*) FROM platform.payment_callbacks_inbox i
                 WHERE i.account_id = $8::uuid AND i.estado = 'hmac_invalido' AND i.recebido_at > v.vista_at)
              ELSE (
                SELECT count(*) FROM platform.payment_events e
                 WHERE e.tenant_id = l.tenant_id AND e.account_id = $8::uuid AND e.tipo_evento = 'pagamento_divergente'
                   AND coalesce(e.ocorrido_at, e.recebido_at) > v.vista_at) END))
  ON CONFLICT (tenant_id, chave) WHERE vista_at IS NULL DO UPDATE SET ultima_at = now()
  RETURNING (xmax = 0) AS nova
`;

/** `true` se é nova: nem estava à espera, nem foi vista há pouco. */
export async function abrirAnomalia(bd: ClienteDeLeitura, a: AnomaliaAAbrir): Promise<boolean> {
  const { rows } = await bd.query(SQL_ABRIR_ANOMALIA, [
    a.tenantId, a.tipo, a.gravidade, a.chave, a.chargeId, a.sinalId, a.janela, a.rajada?.conta ?? null, a.rajada?.limiar ?? null,
  ]);
  return rows[0]?.["nova"] === true;
}

// --------------------------------------------- a reconciliação diária (R-08)

/** O que a reconciliação devolve: os ajustes a escrever e os sinais da R-08. */
export type ResultadoDaReconciliacao = {
  readonly ajustes: readonly AjusteProposto[];
  readonly sinais: readonly Sinal[];
};

/**
 * Compara o CSV do dono com as cobranças `paga` e devolve o que há a escrever.
 *
 * **Lê os ajustes já no *ledger* antes de propor**, e é isso que faz o «um CSV
 * repetido não duplica ajustes» do critério 7. Não é a base que o garante: o
 * índice único de `provider_event_id` da revisão `0029` é **parcial** e só cobre
 * o `pagamento_recebido` — está medido no `AjusteProposto.providerEventId`, com
 * o credor do índice que o tornaria estrutural.
 *
 * **Nenhum processo a chama, de propósito** (KAM-533): quem lê o extracto do banco é o dono, no
 * painel, com as entradas do KAM-404.
 *
 * **Não escreve nada.** Devolver o que há a escrever e escrevê-lo são dois actos
 * e este módulo só faz o primeiro: o `ajuste_reconciliacao` entra no *ledger*
 * pela `platform.append_payment_event`, que é uma transacção do PAY e não uma
 * leitura, e misturar os dois num só passo fazia uma reconciliação meio escrita
 * ser indistinguível de uma que não correu.
 */
export async function reconciliarExtracto(deps: {
  readonly bd: ClienteDeLeitura;
  readonly csv: string;
  readonly cobrancas: readonly CobrancaObservada[];
  readonly referenciaPorCobranca: Readonly<Record<string, string>>;
}): Promise<ResultadoDaReconciliacao> {
  const { rows } = await deps.bd.query(SQL_ANOMALIAS_AJUSTES_FEITOS);
  const ajustes = reconciliar({
    linhas: lerExtracto(deps.csv),
    cobrancas: deps.cobrancas,
    referenciaPorCobranca: deps.referenciaPorCobranca,
    jaAjustados: rows.map((linha) => String(linha["provider_event_id"])),
  });
  const sinais = sinaisDaReconciliacao(ajustes);
  for (const sinal of sinais) SINAIS.contar(sinal.regra);
  return { ajustes, sinais };
}
