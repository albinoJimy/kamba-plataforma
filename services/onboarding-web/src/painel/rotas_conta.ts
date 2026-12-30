/**
 * A conta do dono: a troca de telefone, o teste ponta a ponta e o encerramento (KAM-430).
 *
 *     GET   /painel/telefone        a troca viva do tenant, se há (KAM-223); a um navegador, a página
 *                                   dela (KAM-551, `./telefone.ts`)
 *     POST  /painel/telefone        a troca de telefone do dono (KAM-211): um
 *                                   número e qual é (`numero`: `novo`, por
 *                                   omissão, ou `antigo`), e o código vai a ele
 *     POST  /painel/telefone/verificar
 *                                   o número outra vez e o código: o do novo põe
 *                                   a troca pendente 72 h, o do antigo fá-la já
 *     POST  /painel/telefone/concluir
 *                                   passadas as 72 h, a troca faz-se sem o antigo
 *     POST  /painel/telefone/cancelar
 *                                   a troca viva do tenant cancela-se
 *     POST  /painel/encerramento/provas
 *                                   as duas provas do encerramento (KAM-332): a
 *                                   ligação ao e-mail do dono e o código ao
 *                                   telefone do caso
 *     POST  /painel/encerramento    o código e o *token* da ligação: conferidas
 *                                   as duas aqui, o processo de lote abre o
 *                                   pedido (`abrirPedido`)
 *
 * ## A troca de telefone (KAM-211, com a regra C do KAM-223)
 *
 * As rotas ligam o OTP do KAM-086 à `TrocaDeTelefone` do KAM-118. **O papel só
 * muda depois de uma de duas provas**: o OTP do número antigo, ou 72 h
 * (*proposta*) com a troca pendente, avisada ao número antigo e ao e-mail, que
 * qualquer sessão do tenant cancela (decisão 3 do fundador de 2026-11-19, opção
 * C). Até lá o número novo é `cliente` como qualquer desconhecido, e o antigo
 * continua dono. A chave do pedido é a **sessão** — `troca:{sid}` —, e não um
 * campo do pedido: um dono não verifica o número novo pedido por outra sessão,
 * e o tenant é o da sessão como em todas as rotas. O código errado, expirado,
 * sem pedido, com tentativas a mais, de outro número ou de um número que não é o
 * do dono dá **401 {"erro":"codigo"}**, uma resposta só, pela razão do
 * `/painel/verificar`. **O estado vive na base** (`owner_phone_changes`, revisão
 * `0077`): um reinício a meio não perde a troca nem o código.
 */

import type { Hono } from "hono";

import { ActivacaoRecusadaError } from "@kamba/core-ts/activacao";
import type { NumeroDaTroca, TrocaDeTelefone } from "@kamba/core-ts/dono";
import { IdentificadorInvalidoError, Telefone, type Contadores } from "@kamba/core-ts/inscricao";
import { provasEmFalta, type ProvasNaBase, type RespostaDoPedido } from "@kamba/core-ts/offboarding";

import type { MotivoDeErro, RotaDoPainel } from "./metricas.ts";
import { paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";
import {
  corpoDaReentrada,
  html,
  JANELA_DO_LIMITE_MS,
  json,
  LIMITE_POR_REDE,
  nonce,
  redeDoPedido,
  type ContextoDoPainel,
  type Corpo,
} from "./rotas_comum.ts";
import type { SessaoDoPainel } from "./sessao.ts";
import { paginaDoTelefone } from "./telefone.ts";

/**
 * O que a troca de telefone precisa (KAM-211). Sem ela, as duas rotas
 * respondem 503 — como a reentrada sem as suas.
 */
export interface OpcoesDaTroca {
  /** A `TrocaDeTelefone` do KAM-118, com o OTP, o contacto, a porta, os avisos e o estado na base. */
  readonly troca: Pick<TrocaDeTelefone, "pedir" | "verificar" | "estado" | "concluir" | "cancelar">;
  /** O anel do `pepper_onboarding_ident`: cunha o `Telefone` do número novo e o da rede. */
  readonly anelDoPepper: readonly (Uint8Array | null)[];
  /** Os contadores do limite por rede, como os da reentrada. */
  readonly contadores: Pick<Contadores, "anotar">;
  /** Quantos *proxies* de confiança há à frente. Zero por omissão. */
  readonly proxiesDeConfianca?: number | undefined;
  /**
   * O guia confirmou que o número da loja é o telefone do caso? (KAM-216.)
   *
   * O `canalDoDono` usa o `phone_hmac` do caso como HMAC do número da loja, e
   * isso só vale depois de o `confirmarNumero` do KAM-093 o ter comparado com o
   * `display_phone_number` (o `numeroConfirmado` do guia). Sem a confirmação, ou
   * sem esta porta, a troca guarda o painel: comparar com um número da loja que
   * ninguém confirmou podia mandar o dono para o WhatsApp do próprio telefone.
   */
  readonly numeroDaLojaConfirmado?: ((casoId: string) => Promise<boolean>) | undefined;
}

/**
 * A fase do caso em que a troca abre: **só `activo`** (achado 4 da revisão
 * adversarial do KAM-211). Antes disso o `tenant.provisioned` ainda não saiu, e
 * uma troca sem dono anterior criava o primeiro dono por `troca_de_telefone` —
 * e o provisionamento seguinte recusava com `23505`, deixando o dono a ser o
 * número da troca e não o verificado no registo.
 */
export const FASE_DA_TROCA = "activo";

/** A chave do pedido de troca de uma sessão. O prefixo separa-a do caso do OTP. */
export function pedidoDaTroca(s: SessaoDoPainel): string {
  return `troca:${s.sid}`;
}

/** O `numero` de um pedido da troca: `novo` por omissão, `antigo`, ou `null` se é outra coisa. */
function numeroDaTroca(corpo: Corpo): NumeroDaTroca | null {
  const bruto = corpo["numero"];
  if (bruto === undefined) return "novo";
  return bruto === "novo" || bruto === "antigo" ? bruto : null;
}

/** A única fase em que o teste ponta a ponta se abre (KAM-094, passo 9). */
export const FASE_DO_TESTE = "aguarda_teste";

/**
 * O teste ponta a ponta pelo lado da página (KAM-202, critério 2): o `start` do
 * `SmokeOwnerAssisted`, com o caso e o tenant **da sessão**. Quem o fecha é o
 * processo de lote.
 */
export interface TesteDoPainel {
  iniciar(onboardingId: string, tenantId: string): Promise<{ readonly instrucoes: string; readonly expiraEm: Date }>;
}

/**
 * O pedido de encerramento do titular (KAM-332, critério 1). As provas
 * confere-as o painel, que tem o *pepper* do código; o pedido abre-o o processo
 * de lote, que tem o `kamba_batch` (`../../../../packages/core-ts/src/offboarding/provas.ts`).
 */
export interface EncerramentoDoPainel {
  /**
   * Corre `uso` com um `ProvasNaBase` sobre uma ligação **só deste pedido**, e
   * devolve-a no fim: o adaptador guarda um cliente, e dois pedidos não o
   * partilham (achado da revisão adversarial do KAM-248).
   */
  comProvas<T>(uso: (provas: ProvasDoPainel) => Promise<T>): Promise<T>;
  /**
   * Manda a ligação ao e-mail verificado do dono. **Sem fornecedor de e-mail
   * (KAM-115), levanta**, e a rota pára antes de mandar o código.
   */
  entregarLigacao(tenantId: string, ligacao: { readonly token: string; readonly expiraEm: Date }): Promise<void>;
  /** O pedido aberto pelo processo de lote. `EstadoDoEncerramentoError` se o tenant não se encerra. */
  abrir(tenantId: string): Promise<RespostaDoPedido>;
}

/** O que as rotas usam do `ProvasNaBase`: emitir as duas provas e conferi-las. */
export type ProvasDoPainel = Pick<
  ProvasNaBase,
  "emitirOtp" | "emitirLigacao" | "otpConfere" | "ligacaoDoEmailConfere" | "ligacaoDoEmailValida"
>;

/** O tenant não está num estado de onde se encerra: o lote respondeu 409. */
export class EstadoDoEncerramentoError extends Error {
  override readonly name = "EstadoDoEncerramentoError";
}

/**
 * As duas recusas comuns às rotas da troca de telefone (KAM-211), por esta
 * ordem: a **fase** do caso (só `activo`, ver `FASE_DA_TROCA`) e o **limite por
 * rede** — o mesmo número da reentrada, noutra chave. Sem limite, uma sessão do
 * painel mandava SMS a números diferentes até esgotar o orçamento diário do
 * `Otp`, e com ele os códigos de todos os registos (achado 3 da revisão
 * adversarial). O cancelar conta também por loja (KAM-551): os clientes de uma
 * operadora partilham o endereço, e outra loja gastava o limite a quem precisa de
 * cancelar já. Função do módulo, pela razão do `redeDoPedido`.
 */
async function recusaDaTroca(
  c: { req: { header(n: string): string | undefined }; env?: unknown },
  t: OpcoesDaTroca,
  sessao: { readonly renovar: Record<string, string>; readonly fase: string; readonly s: { readonly tenantId: string } },
  rota: "troca" | "troca_verificar" | "troca_concluir" | "troca_cancelar",
  agora: Date,
  falhou: (rota: RotaDoPainel, motivo: MotivoDeErro) => void,
): Promise<Response | null> {
  if (sessao.fase !== FASE_DA_TROCA) {
    falhou(rota, "conflito");
    return json({ erro: "fase" }, 409, sessao.renovar);
  }
  const pepper = t.anelDoPepper[0];
  const rede = pepper instanceof Uint8Array ? redeDoPedido(c, t, pepper) : "sem-pepper";
  if ((await t.contadores.anotar(`painel:${rota}:${rede}${rota === "troca_cancelar" ? `:${sessao.s.tenantId}` : ""}`, agora, JANELA_DO_LIMITE_MS)) > LIMITE_POR_REDE) {
    falhou(rota, "limite");
    return json({ erro: "limite" }, 429, sessao.renovar);
  }
  return null;
}

/** O número escrito, ou `null` se não for um telefone: quem o compara recusa `null`. */
function telefoneOuNada(escrito: unknown, t: OpcoesDaTroca): Telefone | null {
  try {
    return new Telefone(escrito, t.anelDoPepper);
  } catch (erro) {
    if (erro instanceof IdentificadorInvalidoError) return null;
    throw erro;
  }
}

/** Quantas vezes por hora uma loja pede as provas do encerramento. *Proposta*. */
export const LIMITE_DAS_PROVAS_POR_LOJA = 5;

export function rotasDaConta(app: Hono, { opcoes, log, relogio, metricas, falhou, sessaoDe }: ContextoDoPainel): void {
  // ------------------------------------------------- a troca de telefone (KAM-211)

  app.post("/painel/telefone", async (c) => {
    metricas.pedido("troca");
    const t = opcoes.troca;
    if (t === undefined) {
      falhou("troca", "indisponivel");
      return json({ erro: "indisponivel" }, 503);
    }
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("troca", "sem_sessao");
      return json({ erro: "sessao" }, 401);
    }
    const recusa = await recusaDaTroca(c, t, sessao, "troca", relogio(), falhou);
    if (recusa !== null) return recusa;
    const corpo = await corpoDaReentrada(c);
    const numero = corpo === null ? null : numeroDaTroca(corpo);
    if (corpo === null || numero === null) {
      falhou("troca", "invalido");
      return json({ erro: "corpo" }, 400, sessao.renovar);
    }
    let telefone: Telefone;
    try {
      telefone = new Telefone(corpo["telefone"], t.anelDoPepper);
    } catch (erro) {
      if (!(erro instanceof IdentificadorInvalidoError)) throw erro;
      falhou("troca", "invalido");
      return json({ erro: "campo", campo: "telefone" }, 400, sessao.renovar);
    }
    // O tenant e o da sessao, e so ele: um `tenant_id` no corpo, na consulta ou
    // num cabecalho nao e lido (a nota do `./rotas_comum.ts`).
    // O HMAC do número da loja é o do caso da sessão, e não um campo do pedido —
    // e só conta no número novo, que é o que a troca guarda —
    // e só depois de o guia o ter confirmado (KAM-216). Sem isso, `null`: painel.
    const confirmado =
      t.numeroDaLojaConfirmado !== undefined && (await t.numeroDaLojaConfirmado(sessao.s.dono));
    const hmacDaLoja = confirmado ? sessao.telefoneHmac : null;
    const envio = await t.troca.pedir(pedidoDaTroca(sessao.s), sessao.s.tenantId, telefone, hmacDaLoja, numero);
    if (!envio.enviado) {
      if (envio.recusa === "ocupado" || envio.recusa === "sem_troca") {
        // Ja ha uma troca viva (`novo`), ou nao ha nenhuma pendente (`antigo`).
        falhou("troca", "conflito");
        return json({ erro: envio.recusa }, 409, sessao.renovar);
      }
      if (envio.recusa === "numero") {
        falhou("troca", "invalido");
        return json({ erro: "campo", campo: "telefone" }, 400, sessao.renovar);
      }
      falhou("troca", "limite");
      return json({ erro: "limite" }, 429, sessao.renovar);
    }
    log?.info({ outcome: numero === "novo" ? "painel_troca_pedida" : "painel_troca_antigo_pedido" });
    return json({ ok: true }, 200, sessao.renovar);
  });

  app.get("/painel/telefone", async (c) => {
    metricas.pedido("troca_estado");
    const t = opcoes.troca;
    // Um navegador recebe a página, e o resto o estado em JSON.
    const n = c.req.header("accept")?.includes("text/html") === true ? nonce() : null;
    if (t === undefined) {
      falhou("troca_estado", "indisponivel");
      return n === null ? json({ erro: "indisponivel" }, 503) : html(paginaNaoEncontrada(n), 503, n);
    }
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("troca_estado", "sem_sessao");
      return n === null ? json({ erro: "sessao" }, 401) : html(paginaSemSessao(n), 401, n);
    }
    if (sessao.fase !== FASE_DA_TROCA) {
      falhou("troca_estado", "conflito");
      return n === null ? json({ erro: "fase" }, 409, sessao.renovar) : html(paginaDoTelefone(n, undefined, relogio()), 409, n, sessao.renovar);
    }
    // Sem numero nenhum: so o estado e o prazo da troca viva do tenant.
    const vista = await t.troca.estado(sessao.s.tenantId, pedidoDaTroca(sessao.s));
    if (n !== null) return html(paginaDoTelefone(n, vista, relogio()), 200, n, sessao.renovar);
    return json(
      { troca: vista === null ? null : { estado: vista.estado, prazo: vista.prazo.toISOString() } },
      200,
      sessao.renovar,
    );
  });

  app.post("/painel/telefone/verificar", async (c) => {
    metricas.pedido("troca_verificar");
    const t = opcoes.troca;
    if (t === undefined) {
      falhou("troca_verificar", "indisponivel");
      return json({ erro: "indisponivel" }, 503);
    }
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("troca_verificar", "sem_sessao");
      return json({ erro: "sessao" }, 401);
    }
    const recusa = await recusaDaTroca(c, t, sessao, "troca_verificar", relogio(), falhou);
    if (recusa !== null) return recusa;
    const corpo = await corpoDaReentrada(c);
    const codigo = corpo?.["codigo"];
    const numero = corpo === null ? null : numeroDaTroca(corpo);
    if (corpo === null || typeof codigo !== "string" || numero === null) {
      falhou("troca_verificar", "invalido");
      return json({ erro: "corpo" }, 400, sessao.renovar);
    }
    // O numero vem outra vez com o codigo: a base so guarda o HMAC dele.
    let telefone: Telefone;
    try {
      telefone = new Telefone(corpo["telefone"], t.anelDoPepper);
    } catch (erro) {
      if (!(erro instanceof IdentificadorInvalidoError)) throw erro;
      falhou("troca_verificar", "invalido");
      return json({ erro: "campo", campo: "telefone" }, 400, sessao.renovar);
    }
    // **O papel so se move com o codigo do numero antigo, ou pelo `concluir`
    // depois das 72 h.** O do novo so abre a espera. Um aviso que falhe depois
    // sobe (a `TrocaDeTelefone` nao desfaz o estado), e a resposta 500 nao o
    // esconde.
    const desfecho = await t.troca.verificar(pedidoDaTroca(sessao.s), sessao.s.tenantId, telefone, codigo, numero, telefoneOuNada(corpo["novo"], t));
    if (desfecho.estado === "recusada" && desfecho.veredicto === "novo_diferente") {
      falhou("troca_verificar", "conflito");
      return json({ erro: "novo" }, 409, sessao.renovar);
    }
    if (desfecho.estado === "recusada") {
      falhou("troca_verificar", "invalido");
      return json({ erro: "codigo" }, 401, sessao.renovar);
    }
    if (desfecho.estado === "pendente") {
      log?.info({ outcome: "painel_troca_pendente" });
      return json({ estado: "pendente", prazo: desfecho.prazo.toISOString() }, 200, sessao.renovar);
    }
    log?.info({ outcome: "painel_troca_feita" });
    return json({ estado: "feita" }, 200, sessao.renovar);
  });

  app.post("/painel/telefone/concluir", async (c) => {
    metricas.pedido("troca_concluir");
    const t = opcoes.troca;
    if (t === undefined) {
      falhou("troca_concluir", "indisponivel");
      return json({ erro: "indisponivel" }, 503);
    }
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("troca_concluir", "sem_sessao");
      return json({ erro: "sessao" }, 401);
    }
    const recusa = await recusaDaTroca(c, t, sessao, "troca_concluir", relogio(), falhou);
    if (recusa !== null) return recusa;
    const desfecho = await t.troca.concluir(sessao.s.tenantId, telefoneOuNada((await corpoDaReentrada(c))?.["telefone"], t));
    if (desfecho.estado !== "feita") {
      // `cedo`: as 72 h nao passaram. `novo`: o numero escrito nao e o da troca. Os outros: nao ha troca pendente.
      falhou("troca_concluir", "conflito");
      const veredicto = desfecho.estado === "recusada" ? desfecho.veredicto : null;
      const erro = veredicto === "cedo" ? "cedo" : veredicto === "novo_diferente" ? "novo" : "sem_troca";
      return json({ erro }, 409, sessao.renovar);
    }
    log?.info({ outcome: "painel_troca_feita" });
    return json({ estado: "feita" }, 200, sessao.renovar);
  });

  app.post("/painel/telefone/cancelar", async (c) => {
    metricas.pedido("troca_cancelar");
    const t = opcoes.troca;
    if (t === undefined) {
      falhou("troca_cancelar", "indisponivel");
      return json({ erro: "indisponivel" }, 503);
    }
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("troca_cancelar", "sem_sessao");
      return json({ erro: "sessao" }, 401);
    }
    const recusa = await recusaDaTroca(c, t, sessao, "troca_cancelar", relogio(), falhou);
    if (recusa !== null) return recusa;
    // **Qualquer sessao do tenant cancela**, e e o que a espera da: o dono
    // legitimo, na sessao dele, ve a troca que um *cookie* roubado abriu.
    if (!(await t.troca.cancelar(sessao.s.tenantId))) {
      falhou("troca_cancelar", "conflito");
      return json({ erro: "sem_troca" }, 409, sessao.renovar);
    }
    log?.info({ outcome: "painel_troca_cancelada" });
    return json({ ok: true }, 200, sessao.renovar);
  });

  /**
   * Abre a tentativa do teste ponta a ponta (KAM-202, critério 2). O caso e o
   * tenant são os da sessão, e só eles: um `onboarding_id` ou um `tenant_id` no
   * corpo, na consulta ou num cabeçalho não é lido. Só na fase do teste; um
   * segundo clique dentro da janela devolve a mesma janela (o `start`).
   */
  app.post("/painel/teste", async (c) => {
    metricas.pedido("teste");
    const t = opcoes.teste;
    if (t === undefined) {
      falhou("teste", "indisponivel");
      return json({ erro: "indisponivel" }, 503);
    }
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("teste", "sem_sessao");
      return json({ erro: "sessao" }, 401);
    }
    if (sessao.fase !== FASE_DO_TESTE) {
      falhou("teste", "conflito");
      return json({ erro: "fase" }, 409, sessao.renovar);
    }
    let aberta: { readonly instrucoes: string; readonly expiraEm: Date };
    try {
      aberta = await t.iniciar(sessao.s.dono, sessao.s.tenantId);
    } catch (erro) {
      // KAM-442: o teste já passou, e a página do canal diz o que falta à loja.
      if (erro instanceof ActivacaoRecusadaError && erro.motivo === "teste_feito") {
        falhou("teste", "conflito");
        return json({ erro: "teste_feito" }, 409, sessao.renovar);
      }
      // Sem a excepção no corpo nem no registo: o motivo de uma falha da base
      // não é do dono. A fase mudou entre a sessão e o `start` também cai aqui.
      falhou("teste", "indisponivel");
      return json({ erro: "indisponivel" }, 503, sessao.renovar);
    }
    log?.info({ outcome: "painel_teste_iniciado" });
    return json({ instrucoes: aberta.instrucoes, expira_em: aberta.expiraEm.toISOString() }, 200, sessao.renovar);
  });

  /**
   * As duas provas do encerramento (KAM-332, critério 1): a ligação ao e-mail
   * verificado do dono **primeiro**, e só depois o código ao telefone do caso —
   * sem fornecedor de e-mail, nada sai e a resposta é 503. O tenant e o caso são
   * os da sessão, e só eles. O código obedece às barreiras do `Otp`, que recusam
   * em silêncio, como na reentrada.
   */
  app.post("/painel/encerramento/provas", async (c) => {
    metricas.pedido("encerramento_provas");
    const e = opcoes.encerramento;
    const r = opcoes.reentrada;
    if (e === undefined || r === undefined) {
      falhou("encerramento_provas", "indisponivel");
      return json({ erro: "indisponivel" }, 503);
    }
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("encerramento_provas", "sem_sessao");
      return json({ erro: "sessao" }, 401);
    }
    // Um formulário de outro sítio leva o *cookie* `Lax` e reemitia as provas,
    // anulando um encerramento em curso (revisão de segurança): a mesma guarda
    // de origem do `contacto`, e o corpo em JSON do segundo passo.
    const sitio = c.req.header("sec-fetch-site");
    if ((sitio !== undefined && sitio !== "same-origin") || (await corpoDaReentrada(c)) === null) {
      falhou("encerramento_provas", "invalido");
      return json({ erro: "invalido" }, 403);
    }
    const tenantId = sessao.s.tenantId;
    // Cada pedido manda um email e um SMS (KAM-098). O SMS tem o tecto dele; o email só tem este.
    if ((await r.contadores.anotar(`painel:encerramento_provas:${tenantId}`, relogio(), JANELA_DO_LIMITE_MS)) > LIMITE_DAS_PROVAS_POR_LOJA) {
      falhou("encerramento_provas", "limite");
      return json({ erro: "limite" }, 429, sessao.renovar);
    }
    let enviado: boolean;
    try {
      const telefone = await r.telefoneDoCaso(sessao.s.dono);
      if (telefone === null) throw new Error("caso sem telefone");
      const envio = await e.comProvas(async (provas) => {
        await e.entregarLigacao(tenantId, await provas.emitirLigacao(tenantId));
        return provas.emitirOtp(tenantId, telefone);
      });
      enviado = envio.enviado;
      if (!envio.enviado) log?.info({ outcome: "painel_encerramento_codigo_nao_enviado", error_code: envio.recusa });
    } catch (erro) {
      // Só o nome: uma porta sem adaptador é o caso de hoje, e não é do dono.
      falhou("encerramento_provas", "indisponivel");
      log?.warn({ outcome: "painel_encerramento_provas_falhou", error_code: erro instanceof Error ? erro.name : "desconhecido" });
      return json({ erro: "indisponivel" }, 503, sessao.renovar);
    }
    log?.info({ outcome: "painel_encerramento_provas" });
    return json({ pedidas: true, sms: enviado }, 200, sessao.renovar);
  });

  /**
   * O pedido de encerramento: o código e o *token* da ligação. As duas provas
   * perguntam-se sempre, e a ligação só se gasta com o código certo
   * (`provasEmFalta`); uma que falte dá **401** com as que faltam, e nada se
   * abre. Conferidas, o processo de lote abre o pedido.
   */
  app.post("/painel/encerramento", async (c) => {
    metricas.pedido("encerramento");
    const e = opcoes.encerramento;
    if (e === undefined) {
      falhou("encerramento", "indisponivel");
      return json({ erro: "indisponivel" }, 503);
    }
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("encerramento", "sem_sessao");
      return json({ erro: "sessao" }, 401);
    }
    const corpo = await corpoDaReentrada(c);
    const otp = corpo?.["otp"];
    const token = corpo?.["token"];
    if (corpo === null || typeof otp !== "string" || typeof token !== "string") {
      falhou("encerramento", "invalido");
      return json({ erro: "corpo" }, 400, sessao.renovar);
    }
    const tenantId = sessao.s.tenantId;
    let resposta: RespostaDoPedido;
    try {
      const falta = await e.comProvas((provas) => provasEmFalta(provas, tenantId, otp, token));
      if (falta.length > 0) {
        falhou("encerramento", "confirmacao");
        return json({ erro: "confirmacao", falta }, 401, sessao.renovar);
      }
      resposta = await e.abrir(tenantId);
    } catch (erro) {
      if (erro instanceof EstadoDoEncerramentoError) {
        falhou("encerramento", "conflito");
        return json({ erro: "estado" }, 409, sessao.renovar);
      }
      falhou("encerramento", "indisponivel");
      log?.warn({ outcome: "painel_encerramento_falhou", error_code: erro instanceof Error ? erro.name : "desconhecido" });
      return json({ erro: "indisponivel" }, 503, sessao.renovar);
    }
    log?.info({ outcome: resposta.aberto ? "painel_encerramento_aberto" : "painel_encerramento_repetido" });
    return json({ aberto: resposta.aberto, d0: resposta.d0.toISOString(), aviso: resposta.aviso }, 200, sessao.renovar);
  });
}
