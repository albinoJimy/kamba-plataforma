/**
 * A rota interna do guia no processo de lote (KAM-239), e a volta do guia.
 *
 * ```text
 * POST /interno/guia/reservar   a vaga do popup (CapacityGate.reserve): granted | lista_espera
 * POST /interno/guia/libertar   a vaga de volta (CapacityGate.release)
 * POST /interno/guia/posicao    a posição na lista de espera
 * POST /interno/guia/convite    o convite ainda vale? Só lê
 * POST /interno/guia/recusar    recusa o convite
 * POST /interno/guia/desistir   sai da lista
 * POST /interno/guia/gate       um dos dois gates do guia (meta_es, meta_pagamento)
 * POST /interno/guia/revisao    abre o caso es_falhado na fila de revisão
 * POST /interno/encerramento/abrir
 *                               o pedido de encerramento do titular (KAM-332)
 * POST /interno/encerramento/*  o que o dono vê e pede depois de encerrar (KAM-098, `saida.ts`)
 * POST /interno/comprovativo/ler
 *                               o ficheiro que um cliente mandou, para o painel (KAM-402)
 * POST /interno/copia/ler      a cópia dos dados que um cliente pediu, pela chave do endereço (KAM-576)
 * POST /interno/documentos/*    os documentos de uma loja nova (KAM-531, `documentos/rotas.ts`)
 * ```
 *
 * **A `abrir` do encerramento lê o `tenant_id` do corpo**: o pedido é do
 * tenant, e não de um caso. Não confia nele às cegas: abre com o
 * `provasConferidasNaBase`, que só diz sim se as duas provas **desse** tenant têm
 * a marca de acerto há minutos (KAM-339). Com a credencial e sem as provas, nada
 * abre (401). As barreiras são duas: a credencial, e a marca, que o `kamba_app`
 * não escreve; mas o `kamba_app` emite as provas, e quem o tenha reemite-as e
 * consome-as pela função (ver o `provasConferidasNaBase`).
 *
 * **A do comprovativo também lê o `tenant_id`**, que o painel tira da sessão. Corre como `kamba_app`,
 * sob a RLS dele, e só responde com um ficheiro que um cliente juntou a uma cobrança daquela
 * encomenda (`comprovativo.ts`): com a credencial sozinha é preciso acertar em três identificadores.
 *
 * ## Porque existe (decisão do fundador de 2026-11-22, A)
 *
 * O `onboarding-web` não tem ligação `kamba_batch` (D2-A do KAM-236), e a lista de
 * espera, os *gates* do guia e a fila de revisão só correm com ele. A reserva e as
 * quatro da lista respondem **dentro do pedido do dono** — o popup do `FB.login`
 * só abre perto do clique —, pelo que uma tabela de pedidos (B) ou um evento (C),
 * que o fundador recusou, deixavam-nas assíncronas. O custo aceite é este: uma
 * superfície HTTP num processo que passa a RLS. Para que seja pequeno:
 *
 * * **só as operações acima**, cada uma com o corpo que ela lê e mais nada.
 *   O identificador é o `onboarding_id` com forma de UUID; **nenhuma lê um
 *   tenant** do pedido — o tenant de um *gate* ou de um caso de revisão sai do
 *   caso, na base. Qualquer outro caminho é 404;
 * * **recusa sem a credencial** (`onboarding_lote_token`), antes de ler o corpo,
 *   com comparação em tempo constante, e 401 igual para ausente e errada;
 * * **não escuta fora da rede `app`**: a casca liga esta app ao anfitrião
 *   `LOTE_INTERNO_HOST`, que no compose de `prod` é um nome que só a rede `app`
 *   resolve, e nunca à porta das métricas;
 * * tem o seu caso no X-01 do *gate* 6.
 *
 * O dono nunca chega aqui. Quem prova que o caso é da sessão é o `onboarding-web`
 * (`comSessao`); esta rota confia no chamador que tem a credencial, como a API
 * interna do COM confia no `x-kamba-tenant` de quem tem a `com_internal_token`.
 */

import { timingSafeEqual } from "node:crypto";

import { serve } from "@hono/node-server";
import { Hono } from "hono";

import type { Logger } from "@kamba/core-ts/logger";
import {
  ListaRecusadaError,
  type ListaDeEspera,
  type Posicao,
} from "@kamba/core-ts/capacidade";
import {
  MOTIVOS_DE_FALHA,
  PRAZO_DE_ABANDONO_MIN,
  abandonarVencidosNaBase,
  abrirRevisoesEmFaltaNaBase,
  reconciliarMetaEsNaBase,
  type FilaDeRevisao,
  type GatesDoOnboarding,
  type MotivoDeFalha,
  type Conferencia,
  type VoltaDaSincronizacao,
  type VoltaDoPagamento,
} from "@kamba/core-ts/guia";
import type { VoltaDosModelos } from "@kamba/core-ts/modelos_da_meta";
import {
  ConfirmacaoIncompletaError,
  EstadoDoTenantError,
  type RespostaDoPedido,
} from "@kamba/core-ts/offboarding";
import type { ClienteSql } from "@kamba/core-ts/tenant_guard";

import type { LerComprovativo } from "./comprovativo.ts";
import type { LerCopia } from "../copia/contrato.ts";
import { rotasDosDocumentos } from "./documentos/rotas.ts";
import type { DocumentosDoRegisto } from "./documentos/servico.ts";
import { rotasDaSaida } from "./saida.ts";
import type { Saida } from "../saida/contrato.ts";

/** O cabeçalho da credencial. O nome é o da API interna do COM. */
export const CABECALHO_DO_LOTE = "x-kamba-interno";

/** O segredo da credencial, no cofre e no inventário. */
export const REF_DA_CREDENCIAL_DO_LOTE = "onboarding_lote_token";

/** O prefixo das oito operações. */
export const PREFIXO_DO_GUIA = "/interno/guia";

/** A operação do encerramento do titular (KAM-332). */
export const CAMINHO_DO_ENCERRAMENTO = "/interno/encerramento/abrir";

/** A leitura de um comprovativo (KAM-402). */
export const CAMINHO_DO_COMPROVATIVO = "/interno/comprovativo/ler";

/** A cópia dos dados de um cliente (KAM-576). */
export const CAMINHO_DA_COPIA_INTERNA = "/interno/copia/ler";

/** As oito operações, pelo nome do caminho. Lista fechada. */
export const OPERACOES_DO_GUIA = [
  "reservar",
  "libertar",
  "posicao",
  "convite",
  "recusar",
  "desistir",
  "gate",
  "revisao",
] as const;
export type OperacaoDoGuia = (typeof OPERACOES_DO_GUIA)[number];

/** Os dois gates que o guia escreve. Iguais ao `GateDoEs`. */
export const GATES_DO_GUIA = ["meta_es", "meta_pagamento"] as const;

/** A forma de um motivo de gate: um identificador curto, nunca texto do dono. */
const MOTIVO_DO_GATE = /^[a-z][a-z0-9_]{0,63}$/;

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** O que a rota interna serve: a lista sobre a base, os gates e a fila, todos como `kamba_batch`. */
export interface OpcoesDaRotaInterna {
  readonly lista: Pick<ListaDeEspera, "reserve" | "release" | "posicao" | "validarConvite" | "recusar" | "desistir">;
  readonly gates: GatesDoOnboarding;
  readonly revisao: FilaDeRevisao;
  /**
   * A credencial, já lida do cofre. **Um valor e não um anel**, pela razão que a
   * API interna do COM escreve para a `com_internal_token`.
   */
  readonly credencial: string;
  /** O pedido de encerramento (KAM-332). Sem ele, a operação responde 503. */
  readonly encerramento?: { abrir(tenantId: string): Promise<RespostaDoPedido> };
  /** O que o dono vê e pede depois de encerrar (KAM-098). Sem ela, as operações respondem 503. */
  readonly saida?: Saida;
  /** O ficheiro de um cliente (KAM-402). Sem a flag não há, e a operação responde 503. */
  readonly comprovativo?: LerComprovativo;
  /** A cópia dos dados de um cliente (KAM-576). Sem a flag não há, e a operação responde 503. */
  readonly copia?: LerCopia;
  /** Os documentos de uma loja nova (KAM-531). Sem a flag não há, e as operações respondem 503. */
  readonly documentos?: DocumentosDoRegisto;
  readonly log?: Pick<Logger, "warn">;
}

/** A credencial apresentada é a nossa? Em tempo constante; o comprimento sai cedo, e só ele. */
export function credencialValida(apresentada: string | undefined, nossa: string): boolean {
  if (typeof apresentada !== "string" || apresentada.length === 0 || nossa.length === 0) return false;
  const a = Buffer.from(apresentada, "utf8");
  const b = Buffer.from(nossa, "utf8");
  if (a.length !== b.length) return false;
  return timingSafeEqual(a, b);
}

type Corpo = Record<string, unknown>;

async function corpoDe(pedido: Request): Promise<Corpo | null> {
  try {
    const bruto: unknown = await pedido.json();
    return typeof bruto === "object" && bruto !== null && !Array.isArray(bruto) ? (bruto as Corpo) : null;
  } catch {
    return null;
  }
}

/** O `onboarding_id` do corpo, minúsculo, ou `null`. */
function casoDe(corpo: Corpo | null): string | null {
  const id = corpo?.["onboarding_id"];
  return typeof id === "string" && UUID.test(id.toLowerCase()) ? id.toLowerCase() : null;
}

/** A posição em JSON: datas em ISO, e o «sem estimativa» (infinito) a `null`. A forma do `guia.ts`. */
export function posicaoEmJson(p: Posicao | null): unknown {
  if (p === null) return null;
  if (p.estado === "aguardando") {
    const finito = (n: number): number | null => (Number.isFinite(n) ? n : null);
    return {
      estado: p.estado,
      posicao: p.posicao,
      estimativa: {
        rotulo: p.estimativa.rotulo,
        minimo_dias: finito(p.estimativa.minimoDias),
        maximo_dias: finito(p.estimativa.maximoDias),
      },
    };
  }
  if (p.estado === "convidado") return { estado: p.estado, expira_em: p.expiraEm.toISOString() };
  return { estado: p.estado };
}

/**
 * A app da rota interna. **Uma rota por operação, escritas à mão**, e nenhuma
 * função declarada entre elas: a enumeração do X-01 dá a cada rota, como actor,
 * a última função declarada antes dela.
 */
export function criarAppInterna(o: OpcoesDaRotaInterna): Hono {
  const app = new Hono();
  const { lista, gates, revisao, log } = o;

  app.onError((erro, c) => {
    // A recusa da lista é resposta, não erro: o `onboarding-web` traduz o
    // motivo como traduzia com a lista no seu processo.
    if (erro instanceof ListaRecusadaError) return c.json({ recusa: erro.motivo }, 409);
    // Só o nome do erro: a mensagem pode levar o que a base disse.
    log?.warn({ outcome: "guia_interno_falhou", error_code: erro.name });
    return c.json({ erro: "interno" }, 500);
  });

  // A credencial **antes** de tudo, incluindo o 404: sem ela, nenhum caminho
  // diz se existe.
  app.use("*", async (c, seguinte) => {
    if (!credencialValida(c.req.header(CABECALHO_DO_LOTE), o.credencial)) {
      log?.warn({ outcome: "guia_interno_recusado" });
      return c.json({ erro: "credencial" }, 401);
    }
    await seguinte();
  });

  app.route("/", rotasDosDocumentos(o.documentos ?? null));
  app.route("/", rotasDaSaida(o.saida ?? null));

  app.post("/interno/guia/reservar", async (c) => {
    const id = casoDe(await corpoDe(c.req.raw));
    if (id === null) return c.json({ erro: "pedido" }, 400);
    return c.json({ resultado: await lista.reserve(id) }, 200);
  });

  app.post("/interno/guia/libertar", async (c) => {
    const id = casoDe(await corpoDe(c.req.raw));
    if (id === null) return c.json({ erro: "pedido" }, 400);
    await lista.release(id);
    return c.json({ libertado: true }, 200);
  });

  app.post("/interno/guia/posicao", async (c) => {
    const id = casoDe(await corpoDe(c.req.raw));
    if (id === null) return c.json({ erro: "pedido" }, 400);
    return c.json({ posicao: posicaoEmJson(await lista.posicao(id)) }, 200);
  });

  app.post("/interno/guia/convite", async (c) => {
    const corpo = await corpoDe(c.req.raw);
    const id = casoDe(corpo);
    if (id === null) return c.json({ erro: "pedido" }, 400);
    const { expiraEm } = await lista.validarConvite(id, corpo?.["convite"]);
    return c.json({ expira_em: expiraEm.toISOString() }, 200);
  });

  app.post("/interno/guia/recusar", async (c) => {
    const corpo = await corpoDe(c.req.raw);
    const id = casoDe(corpo);
    if (id === null) return c.json({ erro: "pedido" }, 400);
    await lista.recusar(id, corpo?.["convite"]);
    return c.json({ recusado: true }, 200);
  });

  app.post("/interno/guia/desistir", async (c) => {
    const id = casoDe(await corpoDe(c.req.raw));
    if (id === null) return c.json({ erro: "pedido" }, 400);
    await lista.desistir(id);
    return c.json({ desistiu: true }, 200);
  });

  app.post("/interno/guia/gate", async (c) => {
    const corpo = await corpoDe(c.req.raw);
    const id = casoDe(corpo);
    const gate = corpo?.["gate"];
    const verde = corpo?.["verde"];
    const motivo = corpo?.["motivo"];
    if (
      id === null ||
      typeof gate !== "string" ||
      !(GATES_DO_GUIA as readonly string[]).includes(gate) ||
      typeof verde !== "boolean" ||
      typeof motivo !== "string" ||
      !MOTIVO_DO_GATE.test(motivo)
    ) {
      return c.json({ erro: "pedido" }, 400);
    }
    await gates.marcar(id, gate as (typeof GATES_DO_GUIA)[number], verde, motivo);
    return c.json({ marcado: true }, 200);
  });

  app.post("/interno/guia/revisao", async (c) => {
    const corpo = await corpoDe(c.req.raw);
    const id = casoDe(corpo);
    const motivo = corpo?.["motivo"];
    if (id === null || typeof motivo !== "string" || !(MOTIVOS_DE_FALHA as readonly string[]).includes(motivo)) {
      return c.json({ erro: "pedido" }, 400);
    }
    await revisao.abrir(id, "es_falhado", motivo as MotivoDeFalha);
    return c.json({ aberto: true }, 200);
  });

  app.post(CAMINHO_DA_COPIA_INTERNA, async (c) => {
    const corpo = await corpoDe(c.req.raw);
    const chave = corpo?.["chave"];
    if (typeof chave !== "string") return c.json({ erro: "pedido" }, 400);
    if (o.copia === undefined) return c.json({ erro: "indisponivel" }, 503);
    const copia = await o.copia(chave);
    return copia === null ? c.json({ erro: "nao_encontrado" }, 404) : c.json(copia, 200, { "cache-control": "no-store" });
  });
  app.post(CAMINHO_DO_COMPROVATIVO, async (c) => {
    const corpo = await corpoDe(c.req.raw);
    const [tenantId, orderId, assetId] = ["tenant_id", "order_id", "asset_id"].map((k) => String(corpo?.[k] ?? "").toLowerCase());
    if (!UUID.test(tenantId ?? "") || !UUID.test(orderId ?? "") || !UUID.test(assetId ?? "")) return c.json({ erro: "pedido" }, 400);
    if (o.comprovativo === undefined) return c.json({ erro: "indisponivel" }, 503);
    const ficheiro = await o.comprovativo(tenantId ?? "", orderId ?? "", assetId ?? "");
    if (ficheiro === null) return c.json({ erro: "nao_encontrado" }, 404);
    return c.body(new Uint8Array(ficheiro.bytes), 200, { "content-type": ficheiro.contentType, "cache-control": "no-store" });
  });

  app.post(CAMINHO_DO_ENCERRAMENTO, async (c) => {
    const bruto = (await corpoDe(c.req.raw))?.["tenant_id"];
    const tenantId = typeof bruto === "string" ? bruto.toLowerCase() : "";
    if (!UUID.test(tenantId)) return c.json({ erro: "pedido" }, 400);
    if (o.encerramento === undefined) return c.json({ erro: "indisponivel" }, 503);
    try {
      const r = await o.encerramento.abrir(tenantId);
      return c.json({ aberto: r.aberto, d0: r.d0.toISOString(), aviso: r.aviso }, 200);
    } catch (erro) {
      if (erro instanceof ConfirmacaoIncompletaError) return c.json({ erro: "confirmacao" }, 401);
      if (erro instanceof EstadoDoTenantError) return c.json({ erro: "estado" }, 409);
      throw erro;
    }
  });

  return app;
}

/** Os passos de uma volta do guia, pelo nome com que a falha se regista. */
export type PassoDaVoltaDoGuia = "abandono" | "lista" | "numero" | "sincronizacao" | "pagamento" | "reconciliacao" | "modelos";

/** O que uma volta do guia fez. */
export interface ResultadoDoCicloDoGuia {
  /** Os popups abertos há mais de 30 minutos, passados a `abandonado`. */
  readonly abandonados: number;
  /** Os `meta_es` que a reconciliação mudou (KAM-254). */
  readonly gatesReconciliados: number;
  /** Os `es_falhado` que a reconciliação abriu (KAM-254). */
  readonly revisoesAbertas: number;
  /** Os números ligados que se confirmaram, e os que não são o do dono (KAM-541). */
  readonly numerosConfirmados: number;
  readonly numerosDivergentes: number;
  /** Porque é que cada número ficou por ler, sem repetir. */
  readonly numerosPorLer: readonly string[];
  /** O que a sincronização das lojas fez (KAM-543), ou `null` se não correu. */
  readonly sincronizacao: VoltaDaSincronizacao | null;
  /** O que a volta do pagamento à Meta fez (KAM-544), ou `null` se não correu. */
  readonly pagamento: VoltaDoPagamento | null;
  /** As mensagens-modelo das lojas (KAM-550). */
  readonly modelos: VoltaDosModelos;
  /** O passo que falhou, se algum: os outros correm na mesma. */
  readonly falhou: readonly PassoDaVoltaDoGuia[];
}

/** A lista na volta: as três operações que o temporizador do `server.ts` corria. */
export type ListaDaVolta = Pick<ListaDeEspera, "expirarVencidos" | "promover" | "medir">;

/**
 * **A volta do guia**, que saiu do `onboarding-web` para aqui (decisão de
 * 2026-11-22): o abandono dos popups vencidos (o `iniciadosAntesDe`, como
 * `kamba_batch`, sobre todos os tenants) e a volta da lista de espera (os
 * convites vencidos, a promoção e a medição). Uma por processo de lote, e não
 * uma por réplica do `onboarding-web`.
 *
 * ## A reconciliação (KAM-254, critério 1)
 *
 * O `PassoGuiado` grava a transição na base e só depois pede ao lote, por esta
 * rota, o `meta_es` e a abertura do `es_falhado`. Os dois pedidos não são
 * atómicos com a transição: com o lote em baixo nesse instante, a transição fica
 * e o efeito perde-se, e os sinais da Meta não se repetem. Por isso cada volta
 * **reconcilia a partir do estado do guia**, que é a fonte: põe o `meta_es` igual
 * ao que o estado manda, e abre o `es_falhado` a um guia preso que não o tenha.
 * Um efeito que falhou chega à base na volta seguinte em que o lote esteja de pé.
 * O `meta_pagamento` fica fora: escreve-se **antes** de qualquer transição, e o
 * dono que vê o erro repete o pedido.
 */
export class CicloDoGuia {
  readonly #lote: ClienteSql;
  readonly #lista: ListaDaVolta;
  readonly #revisao: FilaDeRevisao;
  readonly #conferir: (() => Promise<Conferencia>) | null;
  readonly #modelos: (() => Promise<VoltaDosModelos>) | null;
  readonly #sincronizar: (() => Promise<VoltaDaSincronizacao>) | null;
  readonly #pagar: (() => Promise<VoltaDoPagamento>) | null;
  readonly #agora: () => Date;
  readonly #prazoMin: number;

  constructor(o: {
    readonly lote: ClienteSql;
    readonly lista: ListaDaVolta;
    /** A fila de revisão do lote: a mesma porta que a rota interna serve. */
    readonly revisao: FilaDeRevisao;
    /** Confere os números ligados (KAM-541). Sem ela, nenhum se confirma, e o alerta toca. */
    readonly conferir?: (() => Promise<Conferencia>) | undefined;
    /** Pede e relê as mensagens-modelo das lojas (KAM-550). Sem ela, nenhuma loja nova as tem, e o alerta toca. */
    readonly modelos?: (() => Promise<VoltaDosModelos>) | undefined;
    /** Pede a sincronização à Meta, e acaba-a no guia (KAM-543). Sem ela, uma loja em coexistência fica à espera, e o alerta toca. */
    readonly sincronizar?: (() => Promise<VoltaDaSincronizacao>) | undefined;
    /** Vigia o pagamento da loja à Meta (KAM-544). Sem ela o passo fica vermelho, e o alerta toca. */
    readonly pagar?: (() => Promise<VoltaDoPagamento>) | undefined;
    readonly relogio?: () => Date;
    /** O prazo do popup, em minutos. Por omissão, o `PRAZO_DE_ABANDONO_MIN` do KAM-016. */
    readonly prazoMin?: number;
  }) {
    this.#lote = o.lote;
    this.#lista = o.lista;
    this.#revisao = o.revisao;
    this.#conferir = o.conferir ?? null;
    this.#modelos = o.modelos ?? null;
    this.#sincronizar = o.sincronizar ?? null;
    this.#pagar = o.pagar ?? null;
    this.#agora = o.relogio ?? ((): Date => new Date());
    this.#prazoMin = o.prazoMin ?? PRAZO_DE_ABANDONO_MIN;
  }

  async correr(): Promise<ResultadoDoCicloDoGuia> {
    const falhou: PassoDaVoltaDoGuia[] = [];
    let abandonados = 0;
    let gatesReconciliados = 0;
    let revisoesAbertas = 0;
    let numerosConfirmados = 0;
    let numerosDivergentes = 0;
    let numerosPorLer: readonly string[] = [];
    try {
      const antes = new Date(this.#agora().getTime() - this.#prazoMin * 60_000);
      abandonados = (await abandonarVencidosNaBase(this.#lote, antes)).length;
    } catch {
      falhou.push("abandono");
    }
    try {
      await this.#lista.expirarVencidos();
      await this.#lista.promover();
      await this.#lista.medir();
    } catch {
      falhou.push("lista");
    }
    // Antes da reconciliação, que na mesma volta escreve o `meta_es` e abre o `es_falhado` do que aqui mudou.
    if (this.#conferir !== null) {
      try {
        const c = await this.#conferir();
        numerosConfirmados = c.confirmados;
        numerosDivergentes = c.divergentes;
        numerosPorLer = [...new Set(c.falhas)];
        if (c.falhas.length > 0) falhou.push("numero");
      } catch {
        falhou.push("numero");
      }
    }
    // Depois do número, que é a condição para pedir; e antes da reconciliação, pela mesma razão dele.
    let sincronizacao: VoltaDaSincronizacao | null = null;
    if (this.#sincronizar !== null) {
      try {
        sincronizacao = await this.#sincronizar();
        if (sincronizacao.falhas.length > 0) falhou.push("sincronizacao");
      } catch {
        falhou.push("sincronizacao");
      }
    }
    // Depois da sincronização: um guia que ela acabou de pôr em `verificado` pode já passar a `pronto`.
    let pagamento: VoltaDoPagamento | null = null;
    if (this.#pagar !== null) {
      try {
        pagamento = await this.#pagar();
        if (pagamento.falhas.length > 0) falhou.push("pagamento");
      } catch {
        falhou.push("pagamento");
      }
    }
    // Depois do abandono: um guia que acabou de passar a `abandonado` não escreve
    // o `meta_es`, e a reconciliação não lhe toca.
    // Dois passos, cada um no seu `try`: uma falha do gate não salta a fila.
    let reconciliacaoFalhou = false;
    try {
      gatesReconciliados = (await reconciliarMetaEsNaBase(this.#lote)).length;
    } catch {
      reconciliacaoFalhou = true;
    }
    try {
      const r = await abrirRevisoesEmFaltaNaBase(this.#lote, this.#revisao);
      revisoesAbertas = r.abertos.length;
      if (r.falhados > 0) reconciliacaoFalhou = true;
    } catch {
      reconciliacaoFalhou = true;
    }
    if (reconciliacaoFalhou) falhou.push("reconciliacao");
    // Depois do número, porque só uma loja com ele confirmado as recebe. No fim, para a espera pela Meta não atrasar o resto.
    let modelos: VoltaDosModelos = { pedidos: 0, parados: 0, falhas: [] };
    if (this.#modelos !== null) {
      try {
        modelos = await this.#modelos();
        if (modelos.falhas.length > 0) falhou.push("modelos");
      } catch {
        falhou.push("modelos");
      }
    }
    return { abandonados, gatesReconciliados, revisoesAbertas, numerosConfirmados, numerosDivergentes, numerosPorLer, sincronizacao, pagamento, modelos, falhou };
  }

  /** Agenda a volta; devolve como a parar. Uma volta não começa sem a anterior acabar. */
  agendar(intervaloMs: number, depois: (r: ResultadoDoCicloDoGuia) => void): () => void {
    let emCurso = false;
    const temporizador = setInterval(() => {
      if (emCurso) return;
      emCurso = true;
      void this.correr()
        .then(depois)
        .finally(() => {
          emCurso = false;
        });
    }, intervaloMs);
    temporizador.unref();
    return () => clearInterval(temporizador);
  }
}

/** O servidor da rota interna, como o `serve` o devolve. */
export type ServidorDaRotaInterna = ReturnType<typeof serve>;

/**
 * **Abre a porta da rota interna**, e só devolve com ela aberta: uma porta ocupada
 * ou um anfitrião que não resolve rejeitam, em vez de chegarem depois como um
 * `error` sem ouvinte. O anfitrião é o `LOTE_INTERNO_HOST`, e é ele que faz a rota
 * não escutar fora da rede `app`: no compose de `prod` é um nome que só essa rede
 * resolve, e o `listen` liga-se ao endereço dele nessa rede e a mais nenhum. A
 * mesma função serve o `../lote.ts` e o ensaio de rede do gate 8
 * (`db/tests_lote/test_rota_interna_rede.py`), para que meçam o mesmo `listen`.
 */
export function servirRotaInterna(
  app: Hono,
  o: { readonly anfitriao: string; readonly porta: number },
): Promise<ServidorDaRotaInterna> {
  return new Promise<ServidorDaRotaInterna>((aberto, falhou) => {
    const s = serve({ fetch: app.fetch, hostname: o.anfitriao, port: o.porta }, () => aberto(s));
    s.once("error", falhou);
  });
}
