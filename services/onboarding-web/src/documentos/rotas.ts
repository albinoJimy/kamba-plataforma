/**
 * As rotas dos documentos de uma loja nova (KAM-531), no servidor público.
 *
 * ```text
 * GET  /entrar/documentos            a página do dono: o que falta, o que entrou, a resposta
 * GET  /api/documentos               o estado, em códigos
 * POST /api/documentos/:tipo         um ficheiro, no corpo
 * POST /api/recurso-do-registo       o recurso, uma vez
 * GET  /entrar/voltar                quem já se registou pede para ver o estado (KAM-538)
 * POST /api/voltar                   manda um código ao telefone do dono desse NIF, se houver
 * POST /api/voltar/codigo            confere-o, e só então dá a sessão
 * GET  /entrar/documento             a página onde uma pessoa da KAMBÁ abre um documento, com a chave da consola
 * POST /api/documento-aberto         gasta a chave e devolve as páginas em píxeis
 * POST /interno/aviso-do-registo     o SMS que o lote pede; não está na borda pública
 * ```
 *
 * **O registo sai da sessão**, que só se cunha com o código do SMS: quem não provou a posse do telefone
 * daquele registo não o lê nem lhe escreve, e o pedido não tem onde dizer outro.
 */

import { randomBytes, timingSafeEqual } from "node:crypto";

import { bodyLimit } from "hono/body-limit";
import { Hono, type Context } from "hono";

import {
  RegistoRecusado,
  cabecalhoDoCookie,
  cunharReferencia,
  type Contadores,
  type Otp,
  type Registo,
} from "@kamba/core-ts/inscricao";
import type { Logger } from "@kamba/core-ts/logger";
import { AVISOS, AvisoAoDonoPorVia, AvisoSemDestinoError, MOTIVOS_PUBLICOS, type Aviso, type MotivoPublico } from "@kamba/core-ts/revisao";
import type { SmsProvider } from "@kamba/core-ts/sms";

import { CAMINHO_DO_AVISO } from "../lote/documentos/avisos.ts";
import { CHAVE_DO_DOCUMENTO, OCTETOS_DO_FICHEIRO } from "../lote/documentos/rotas.ts";
import { eTipoDeDocumento } from "../lote/documentos/servico.ts";
import { CABECALHO_DO_LOTE } from "../lote/interno.ts";
import { cabecalhos } from "../pagina.ts";
import { DOMINIO_DO_BILHETE_DA_VOLTA, cunharBilhete, lerBilhete } from "../painel/sessao.ts";
import { enderecoDaLigacao } from "../rotas.ts";
import { DocumentosIndisponiveisError, type ClienteDosDocumentos } from "./cliente.ts";
import { paginaDeVolta, paginaDoDocumento, paginaDosDocumentos, paginaSemSessao } from "./pagina.ts";

/** Quantos ficheiros um registo pode tentar mandar numa hora, os recusados incluídos. *Proposta*. */
export const ENVIOS_POR_HORA = 60;
/** Quantos ficheiros este processo segura ao mesmo tempo, em memória. *Proposta*. */
export const ENVIOS_AO_MESMO_TEMPO = 4;

/** Quanto tempo se espera pelo ficheiro inteiro. 8 MB a 600 kbit/s chegam em menos. *Proposta*. */
export const PRAZO_DO_FICHEIRO_MS = 120_000;

const HORA_MS = 3_600_000;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export interface OpcoesDosDocumentosDoDono {
  readonly cliente: Pick<ClienteDosDocumentos, "estado" | "enviar" | "recorrer" | "abrir">;
  readonly anelDaAssinatura: readonly (Uint8Array | null)[];
  readonly contadores: Pick<Contadores, "anotar">;
  /** O aviso ao dono: o telefone registado, e por onde sai. */
  readonly aviso: {
    readonly registo: Pick<Registo, "telefoneDoCaso">;
    readonly sms: Pick<SmsProvider, "send">;
    readonly pepperDoDestino: Uint8Array;
    /** A credencial do lote, lida a cada pedido: roda. */
    readonly credencial: () => Promise<string>;
    /** Escreve na linha do aviso que o SMS saiu. */
    readonly enviado: (id: string, onboardingId: string) => Promise<void>;
  };
  readonly relogio?: () => Date;
  readonly prazoDoFicheiroMs?: number;
  readonly log?: Logger | undefined;
}

/** O que a app acrescenta: por onde o dono volta, e se há para onde o mandar a seguir. */
export interface ContextoDosDocumentos {
  readonly registo: Pick<Registo, "voltar" | "podeConferirVolta" | "concluirOtp" | "desafioPara" | "casoDaSessao">;
  readonly otp: Pick<Otp, "disponivel" | "verificar">;
  readonly proxiesDeConfianca?: number | undefined;
  /** O passo guiado do número está montado (KAM-093). */
  readonly ligar: boolean;
  readonly painel: boolean;
  /** A página dos contratos está montada (KAM-444). */
  readonly contratos: boolean;
}

function iguais(apresentada: string | undefined, nossa: string): boolean {
  const [a, b] = [Buffer.from(apresentada ?? "", "utf8"), Buffer.from(nossa, "utf8")];
  return b.length > 0 && a.length === b.length && timingSafeEqual(a, b);
}

/** Monta as rotas. **Escritas à mão, sem função nova entre elas**: ver a nota do `exigirLista` no `../guia.ts`. */
export function rotasDosDocumentosDoDono(o: OpcoesDosDocumentosDoDono, x: ContextoDosDocumentos): Hono {
  const app = new Hono();
  const relogio = o.relogio ?? ((): Date => new Date());
  const prazo = o.prazoDoFicheiroMs ?? PRAZO_DO_FICHEIRO_MS;
  // Um ficheiro de cada vez por registo: quem abrir quatro ligações e não mandar nada só ocupa um lugar.
  const comEnvio = new Set<string>();

  const registoDa = (c: Context): Promise<string | null> => x.registo.casoDaSessao(c.req.header("cookie"));

  app.onError((erro, c) => {
    if (!(erro instanceof DocumentosIndisponiveisError)) throw erro;
    o.log?.warn({ outcome: "documentos_indisponiveis" });
    return c.json({ erro: "indisponivel" }, 503);
  });

  app.get("/entrar/documentos", async (c) => {
    const nonce = randomBytes(12).toString("hex");
    if ((await registoDa(c)) === null) return c.html(paginaSemSessao(), 403, cabecalhos(nonce));
    return c.html(paginaDosDocumentos(nonce, x), 200, cabecalhos(nonce));
  });

  app.get("/api/documentos", async (c) => {
    const id = await registoDa(c);
    if (id === null) return c.json({ erro: "token" }, 403);
    return c.json(await o.cliente.estado(id), 200, { "cache-control": "no-store" });
  });

  app.post(
    "/api/documentos/:tipo",
    // A sessão vê-se antes de o corpo se ler: sem ela, ninguém ocupa memória.
    async (c, seguinte) => {
      if ((await registoDa(c)) === null) return c.json({ erro: "token" }, 403);
      // Sem o tamanho dito, o `bodyLimit` lê tudo antes de haver lugar marcado. O navegador diz sempre.
      if (!/^\d+$/.test(c.req.header("content-length") ?? "")) return c.json({ erro: "pedido" }, 411);
      return seguinte();
    },
    bodyLimit({ maxSize: OCTETOS_DO_FICHEIRO, onError: (c) => c.json({ aceite: false, motivo: "tamanho" }, 200) }),
    async (c) => {
      const id = await registoDa(c);
      const tipo = c.req.param("tipo");
      if (id === null) return c.json({ erro: "token" }, 403);
      if (!eTipoDeDocumento(tipo)) return c.json({ erro: "pedido" }, 404);
      // Um formulário de outra página não consegue mandar este tipo sem o navegador perguntar primeiro.
      if (c.req.header("content-type") !== "application/octet-stream") return c.json({ erro: "pedido" }, 415);
      if (comEnvio.has(id) || comEnvio.size >= ENVIOS_AO_MESMO_TEMPO) return c.json({ aceite: false, motivo: "ocupado" }, 200);
      comEnvio.add(id);
      let relogioDoPrazo: NodeJS.Timeout | undefined;
      try {
        if ((await o.contadores.anotar(`documentos:${id}`, relogio(), HORA_MS)) > ENVIOS_POR_HORA) {
          return c.json({ aceite: false, motivo: "limite" }, 200);
        }
        const chegada = c.req.arrayBuffer();
        chegada.catch(() => undefined); // passado o prazo ninguém espera por ela
        const ficheiro = await Promise.race([
          chegada,
          new Promise<null>((ok) => (relogioDoPrazo = setTimeout(() => ok(null), prazo))),
        ]);
        if (ficheiro === null) return c.json({ aceite: false, motivo: "demora" }, 200, { connection: "close" });
        const resposta = await o.cliente.enviar(id, tipo, new Uint8Array(ficheiro));
        // Só se entrou, e porque não: nem o registo nem o documento.
        if (resposta.aceite) o.log?.info({ outcome: "documento_recebido" });
        else o.log?.info({ outcome: "documento_recusado", error_code: resposta.motivo });
        return c.json(resposta, 200);
      } finally {
        clearTimeout(relogioDoPrazo);
        comEnvio.delete(id);
      }
    },
  );

  app.post("/api/recurso-do-registo", async (c) => {
    const id = await registoDa(c);
    if (id === null) return c.json({ erro: "token" }, 403);
    if (c.req.header("content-type") !== "application/json") return c.json({ erro: "pedido" }, 415);
    return c.json({ aberto: await o.cliente.recorrer(id) }, 200);
  });

  app.get("/entrar/voltar", async (c) => {
    const nonce = randomBytes(12).toString("hex");
    const { desafio, dificuldade } = await x.registo.desafioPara(enderecoDaLigacao(c, x.proxiesDeConfianca));
    return c.html(paginaDeVolta(nonce, desafio, dificuldade), 200, cabecalhos(nonce));
  });

  app.post("/api/voltar", bodyLimit({ maxSize: 2_048 }), async (c) => {
    if (c.req.header("content-type") !== "application/json") return c.json({ erro: "pedido" }, 415);
    const corpo = ((await c.req.json().catch(() => null)) ?? {}) as Record<string, unknown>;
    const chave = o.anelDaAssinatura[0];
    // Com o envio desligado, «enviámos um código» era mentira (KAM-574). Antes de procurar o NIF: a resposta é a mesma.
    if (!(chave instanceof Uint8Array) || !x.otp.disponivel) return c.json({ erro: "indisponivel" }, 503);
    try {
      const { onboardingId, envio } = await x.registo.voltar({
        nif: corpo["nif"],
        desafio: corpo["desafio"],
        solucao: corpo["solucao"],
        honeypot: corpo["honeypot"],
        ip: enderecoDaLigacao(c, x.proxiesDeConfianca),
      });
      // Só para o registo do processo: ao dono não se diz, porque diria se o NIF tem registo.
      envio.catch((erro: unknown) =>
        o.log?.warn({ outcome: "volta_sem_codigo", error_code: erro instanceof RegistoRecusado ? erro.codigo : erro instanceof Error ? erro.name : "desconhecido" }));
      return c.json({ referencia: cunharBilhete(onboardingId, chave, relogio(), DOMINIO_DO_BILHETE_DA_VOLTA) }, 200);
    } catch (erro) {
      if (!(erro instanceof RegistoRecusado)) throw erro;
      o.log?.info({ outcome: "volta_recusada", error_code: erro.codigo });
      return c.json({ erro: erro.codigo }, erro.estadoHttp);
    }
  });

  app.post("/api/voltar/codigo", bodyLimit({ maxSize: 1_024 }), async (c) => {
    if (c.req.header("content-type") !== "application/json") return c.json({ erro: "pedido" }, 415);
    const corpo = ((await c.req.json().catch(() => null)) ?? {}) as Record<string, unknown>;
    if (!(await x.registo.podeConferirVolta(enderecoDaLigacao(c, x.proxiesDeConfianca)))) return c.json({ erro: "limite" }, 429);
    const id = lerBilhete(corpo["referencia"], o.anelDaAssinatura, relogio(), DOMINIO_DO_BILHETE_DA_VOLTA);
    if (id === null) return c.json({ erro: "token" }, 403);
    // Antes de conferir: se o dono trocar de número entretanto, a sessão que daqui sair é mais velha do que a troca e cai (KAM-545).
    const antes = relogio();
    // **Uma só resposta para tudo o que não acerta**: «sem desafio» dizia que o NIF não tem registo.
    if ((await x.otp.verificar(id, corpo["codigo"])) !== "acertou") return c.json({ certo: false }, 200);
    if (!(await x.registo.concluirOtp(id))) return c.json({ certo: false }, 200);
    const chave = o.anelDaAssinatura[0];
    if (!(chave instanceof Uint8Array)) return c.json({ erro: "indisponivel" }, 503);
    c.header("Set-Cookie", cabecalhoDoCookie(cunharReferencia("sessao", id, chave, () => antes)));
    return c.json({ certo: true }, 200);
  });

  // Sem sessão: a página não mostra nada sem a chave, que vai no fragmento e por isso não chega cá.
  app.get("/entrar/documento", (c) => {
    const nonce = randomBytes(12).toString("hex");
    return c.html(paginaDoDocumento(nonce), 200, cabecalhos(nonce));
  });

  app.post("/api/documento-aberto", bodyLimit({ maxSize: 1_024 }), async (c) => {
    const chave = ((await c.req.json().catch(() => null)) as { chave?: unknown } | null)?.chave;
    if (typeof chave !== "string" || !CHAVE_DO_DOCUMENTO.test(chave)) return c.json({ erro: "token" }, 404);
    const aberto = await o.cliente.abrir(chave);
    if (aberto === null) return c.json({ erro: "token" }, 404);
    o.log?.info({ outcome: "documento_aberto" });
    return new Response(aberto.body, {
      status: 200,
      headers: { "content-type": "application/octet-stream", "cache-control": "no-store" },
    });
  });

  app.post(CAMINHO_DO_AVISO, bodyLimit({ maxSize: 1_024 }), async (c) => {
    if (!iguais(c.req.header(CABECALHO_DO_LOTE), await o.aviso.credencial())) return c.json({ erro: "credencial" }, 401);
    const corpo = (await c.req.json().catch(() => null)) as Record<string, unknown> | null;
    const [id, onboardingId, aviso, motivo] = [corpo?.["id"], corpo?.["onboarding_id"], corpo?.["aviso"], corpo?.["motivo"] ?? null];
    if (
      typeof id !== "string" || !UUID.test(id) || typeof onboardingId !== "string" || !UUID.test(onboardingId) ||
      !(AVISOS as readonly unknown[]).includes(aviso) ||
      (motivo !== null && !(MOTIVOS_PUBLICOS as readonly unknown[]).includes(motivo))
    ) {
      return c.json({ erro: "pedido" }, 400);
    }
    const via = new AvisoAoDonoPorVia({
      sms: o.aviso.sms,
      pepperDoDestino: o.aviso.pepperDoDestino,
      dados: {
        ler: async (caso, campo) =>
          campo === "telefone" ? ((await o.aviso.registo.telefoneDoCaso(caso))?.revelar() ?? null) : null,
      },
      // A linha do aviso: o mesmo pedido repetido não é um segundo SMS.
      chave: () => `registo:${id}`,
    });
    try {
      await via.avisar({ onboardingId, via: "sms", aviso: aviso as Aviso, motivoPublico: motivo as MotivoPublico | null });
    } catch (erro) {
      if (erro instanceof AvisoSemDestinoError) return c.json({ erro: "sem_destino" }, 409);
      throw erro;
    }
    // O SMS saiu. Se isto falhar, escreve-o o lote com a resposta.
    await o.aviso.enviado(id, onboardingId).catch((erro: unknown) =>
      o.log?.warn({ outcome: "aviso_por_escrever", error_code: erro instanceof Error ? erro.name : "desconhecido" }));
    o.log?.info({ outcome: "aviso_do_registo_enviado" });
    return c.json({ enviado: true }, 200);
  });

  return app;
}
