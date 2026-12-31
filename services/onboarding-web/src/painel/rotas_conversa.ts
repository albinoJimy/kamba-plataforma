/**
 * A conversa do dono com o Assistente e as fotos dele (KAM-430).
 *
 *     GET   /painel/conversa        a conversa do dono com o Assistente (KAM-223),
 *                                   depois de uma entrada (`?depois={id}`)
 *     POST  /painel/conversa        uma mensagem do dono ao Assistente
 *     POST  /painel/foto            uma foto do dono para o catálogo (KAM-243): o
 *                                   corpo são os bytes (`image/jpeg` ou
 *                                   `image/png`), com o tecto do MED
 *
 * ## A conversa do dono (KAM-223)
 *
 * O texto grava-se na fonte persistida e o AGR lê-o pelo identificador; a
 * resposta volta pelo evento `agent.replied` do canal `painel` (decisões 1 e 2
 * do fundador). A conversa é a do dono no WhatsApp — o mesmo `thread_id` —, e
 * nenhuma rota recebe o identificador dela: é a do tenant da sessão. O cursor
 * da leitura é o `id` de uma entrada, e um `id` que não é desta conversa dá
 * **404**.
 *
 * ## A foto do dono (KAM-243)
 *
 * O mesmo caminho da foto do WhatsApp: o MED do KAM-020 guarda-a no STO e numa
 * linha `armazenado` da `platform.media_assets`, no tenant da sessão, e o AGR
 * recebe o turno `image` com o `asset_id` (`FotoDoDono`, no `@kamba/core-ts/dono`).
 * A resposta volta pela conversa, pelo canal `painel`. O corpo são os bytes, com
 * o `Content-Type` `image/jpeg` ou `image/png` — que um `<form>` de outra origem
 * não manda sem *preflight*, pela razão do JSON das outras rotas — e o tipo que
 * vale é o da assinatura dos bytes, e não o cabeçalho. O tecto é o do MED, e
 * lê-se o corpo aos pedaços: acima dele, a leitura pára e a resposta é **413**,
 * sem o corpo inteiro em memória.
 */

import type { Hono } from "hono";

import { BYTES_MAXIMOS_DA_FOTO, TIPOS_DA_FOTO_DO_PAINEL, type ConversaDoDono, type FotoDoDono } from "@kamba/core-ts/dono";

import { lerAte } from "@kamba/core-ts";
import { corpoDaReentrada, json, type ContextoDoPainel } from "./rotas_comum.ts";

/**
 * O que a conversa do dono precisa (KAM-223): a `ConversaDoDono`, com a ligação
 * `kamba_app` e a credencial do AGR. Sem ela, as duas rotas respondem 503.
 */
export interface OpcoesDaConversa {
  readonly conversa: Pick<ConversaDoDono, "enviar" | "ler" | "carregar">;
}

/**
 * O que a foto do dono precisa (KAM-243): a `FotoDoDono`, com a ligação
 * `kamba_app`, o STO e a credencial do AGR. Sem ela, a rota responde 503.
 */
export interface OpcoesDaFoto {
  readonly foto: Pick<FotoDoDono, "enviar">;
}

/** O tecto do corpo de uma foto, em octetos: o do MED (`BYTES_MAXIMOS_DA_FOTO`). */
export const CORPO_MAXIMO_DA_FOTO = BYTES_MAXIMOS_DA_FOTO;

/**
 * Os bytes de uma foto, ou porque não servem. Função do módulo, pela razão do
 * `redeDoPedido`. **O `Content-Type` só filtra a forma do pedido**: o tipo que
 * vale é o da assinatura, e quem o confere é a `FotoDoDono` e o MED. O
 * `Content-Length` recusa cedo; sem ele (ou a mentir), a leitura aos pedaços
 * pára no tecto.
 */
export async function corpoDaFoto(
  c: { req: { header(n: string): string | undefined; raw: Request } },
  maximo: number = CORPO_MAXIMO_DA_FOTO,
): Promise<Uint8Array | "tipo" | "tamanho"> {
  const tipo = (c.req.header("content-type") ?? "").split(";")[0]!.trim().toLowerCase();
  if (!(TIPOS_DA_FOTO_DO_PAINEL as readonly string[]).includes(tipo)) return "tipo";
  return (await lerAte(c.req.raw, maximo)) ?? "tamanho";
}

/**
 * O tecto do corpo de uma mensagem do dono, em octetos: 4096 caracteres de
 * texto, a quatro octetos no pior caso do UTF-8, e o JSON à volta.
 */
export const CORPO_MAXIMO_DA_CONVERSA = 4 * 4096 + 1024;

export function rotasDaConversa(app: Hono, { opcoes, log, metricas, falhou, sessaoDe }: ContextoDoPainel): void {
  app.get("/painel/conversa", async (c) => {
    metricas.pedido("conversa");
    const v = opcoes.conversa;
    if (v === undefined) {
      falhou("conversa", "indisponivel");
      return json({ erro: "indisponivel" }, 503);
    }
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("conversa", "sem_sessao");
      return json({ erro: "sessao" }, 401);
    }
    // O cursor e um `id` desta conversa; a conversa e a do tenant da sessao.
    const depois = c.req.query("depois") ?? null;
    const lidas = await v.conversa.ler(sessao.s.tenantId, depois);
    if (lidas === "nao_encontrado") {
      falhou("conversa", "nao_encontrado");
      return json({ erro: "nao_encontrado" }, 404, sessao.renovar);
    }
    if (typeof lidas === "string") {
      falhou("conversa", "conflito");
      return json({ erro: lidas }, 409, sessao.renovar);
    }
    return json(
      {
        entradas: lidas.map((e) => ({
          id: e.id,
          autor: e.autor,
          texto: e.texto,
          botoes: e.botoes,
          em: e.em.toISOString(),
        })),
      },
      200,
      sessao.renovar,
    );
  });

  app.post("/painel/conversa", async (c) => {
    metricas.pedido("conversa_enviar");
    const v = opcoes.conversa;
    if (v === undefined) {
      falhou("conversa_enviar", "indisponivel");
      return json({ erro: "indisponivel" }, 503);
    }
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("conversa_enviar", "sem_sessao");
      return json({ erro: "sessao" }, 401);
    }
    // **So JSON**, pela razao do `PATCH`: um `<form>` de outra origem nao manda
    // `application/json` sem *preflight*.
    const corpo = await corpoDaReentrada(c, CORPO_MAXIMO_DA_CONVERSA);
    if (corpo === null) {
      falhou("conversa_enviar", "invalido");
      return json({ erro: "corpo" }, 400, sessao.renovar);
    }
    // So o `texto` se le. Um `botao`, um `tenant_id` ou um `thread_id` no corpo
    // nao chegam a lado nenhum: o que imita um botao e texto (o botao e do `./assistente.ts`).
    const enviado = await v.conversa.enviar(sessao.s.tenantId, corpo["texto"]);
    if (!enviado.enviado) {
      if (enviado.motivo === "texto") {
        falhou("conversa_enviar", "invalido");
        return json({ erro: "campo", campo: "texto" }, 400, sessao.renovar);
      }
      if (enviado.motivo === "agr") {
        // A mensagem ficou gravada e o turno nao correu: o dono ve-a sem
        // resposta e pode repetir.
        falhou("conversa_enviar", "indisponivel");
        return json({ erro: "agr", mensagem: enviado.messageId ?? null }, 502, sessao.renovar);
      }
      falhou("conversa_enviar", "conflito");
      // `com_pessoa` e `ocupado` (KAM-526): a mensagem ficou gravada, e o turno não correu.
      return json({ erro: enviado.motivo }, enviado.motivo === "ocupado" ? 429 : 409, sessao.renovar);
    }
    log?.info({ outcome: "painel_conversa_enviada" });
    return json({ ok: true, mensagem: enviado.messageId }, 200, sessao.renovar);
  });

  /**
   * Uma foto do dono para o catálogo (KAM-243). O tenant é o da sessão, e só
   * ele: um `tenant_id` na consulta ou num cabeçalho não é lido, e o corpo são
   * só os bytes. A foto grava-se pelo MED antes de o AGR ser chamado; se o AGR
   * falhar, fica guardada e o dono pode repetir — a mesma foto é a mesma linha e
   * o mesmo turno.
   */
  app.post("/painel/foto", async (c) => {
    metricas.pedido("foto");
    const v = opcoes.foto;
    if (v === undefined) {
      falhou("foto", "indisponivel");
      return json({ erro: "indisponivel" }, 503);
    }
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("foto", "sem_sessao");
      return json({ erro: "sessao" }, 401);
    }
    const corpo = await corpoDaFoto(c);
    if (corpo === "tipo") {
      falhou("foto", "invalido");
      return json({ erro: "tipo" }, 415, sessao.renovar);
    }
    if (corpo === "tamanho") {
      falhou("foto", "invalido");
      return json({ erro: "tamanho" }, 413, sessao.renovar);
    }
    let enviada: Awaited<ReturnType<FotoDoDono["enviar"]>>;
    try {
      enviada = await v.foto.enviar(sessao.s.tenantId, corpo);
    } catch {
      // Sem a excepção no corpo nem no registo, pela razão do `/painel/teste`: a
      // base ou o STO em baixo não é do dono, e a mensagem podia levar a chave.
      falhou("foto", "indisponivel");
      return json({ erro: "indisponivel" }, 503, sessao.renovar);
    }
    if (!enviada.enviada) {
      switch (enviada.motivo) {
        case "tipo":
          falhou("foto", "invalido");
          return json({ erro: "tipo" }, 415, sessao.renovar);
        case "tamanho":
          falhou("foto", "invalido");
          return json({ erro: "tamanho" }, 413, sessao.renovar);
        case "agr":
          // A foto ficou guardada e o turno não correu: o dono pode repetir.
          falhou("foto", "indisponivel");
          return json({ erro: "agr", asset: enviada.assetId ?? null }, 502, sessao.renovar);
        case "falhou":
          falhou("foto", "indisponivel");
          return json({ erro: "indisponivel" }, 503, sessao.renovar);
        default:
          // `sem_dono`, `sem_canal`, a mesma foto ainda a ser guardada, ou o turno que não correu.
          falhou("foto", "conflito");
          return json({ erro: enviada.motivo }, enviada.motivo === "ocupado" ? 429 : 409, sessao.renovar);
      }
    }
    log?.info({ outcome: "painel_foto_enviada" });
    return json({ ok: true, asset: enviada.assetId, repetida: enviada.repetida }, 200, sessao.renovar);
  });
}
