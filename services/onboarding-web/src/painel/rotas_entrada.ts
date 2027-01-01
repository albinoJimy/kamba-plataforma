/**
 * A entrada e a saída do painel, a reentrada por código e a reconexão do canal (KAM-430).
 *
 *     GET   /painel                 o endereço curto, que leva às páginas do painel
 *     GET   /painel/entrar          a sessão do registo (KAM-086) troca-se pela
 *                                   sessão do painel; 401 sem ela
 *     POST  /painel/sair            revoga a sessão do painel
 *     POST  /painel/codigo          a reentrada (KAM-190): o telefone, e o código
 *                                   vai por SMS ao telefone do dono, que depois
 *                                   de uma troca é o novo
 *                                   (KAM-545); com `por: "email"`, vai antes para o
 *                                   email confirmado do dono (KAM-580)
 *     POST  /painel/verificar       o código: acertou, e a sessão do painel é
 *                                   cunhada sem passar pela do registo
 *     GET   /painel/ligar           a reconexão (KAM-190): manda o código ao
 *                                   telefone do dono e pede-o; o código certo
 *                                   abre o `/ligar` do KAM-093 — ao caso em
 *                                   `aguarda_es` e, desde o KAM-207, ao caso
 *                                   `activo` cujo canal caiu
 *
 * ## A reentrada não depende da sessão de 24 h do registo (KAM-190)
 *
 * O dono que só tem a sessão do painel — ou nenhuma, num telemóvel novo — entra
 * outra vez pelo telefone: `POST /painel/codigo` procura o caso **pelo HMAC do
 * telefone** e manda o código ao número do dono (que é o submetido, por
 * construção do HMAC); `POST /painel/verificar` confere-o e cunha a sessão do
 * painel. As duas respostas não dizem se o telefone tem painel:
 *
 * ```text
 * /painel/codigo     200 com um bilhete, sempre — o de um telefone sem painel
 *                    aponta para um caso que não existe; o envio corre fora do
 *                    pedido, para o tempo de resposta não o denunciar
 * /painel/verificar  401 {"erro":"codigo"} a qualquer falha — errado, expirado,
 *                    sem desafio, tentativas a mais, ou caso sem painel
 * ```
 *
 * O bilhete tem separador próprio (`./sessao.ts`), e não serve no
 * `/api/otp/verificar` do registo, que distingue `sem_desafio` de `errou`. O que
 * **não** fecha, e é o mesmo do critério 8 do KAM-086: o SMS chega ou não chega
 * ao telefone, e isso vive fora da resposta. O limite por rede (`LIMITE_POR_REDE`)
 * é o que torna a sonda de telefones cara; os limites por destino e o orçamento
 * diário são os do `Otp`.
 *
 * ## A religação de um caso activo (KAM-207)
 *
 * A ponte do KAM-190 servia só o caso em `aguarda_es`. Um caso `activo` passa
 * por ela quando o COM diz que o canal está `desligado` **e não restrito** — o
 * `suspenso` e o `encerrado` chegam como `desligado` com `restrito`, e não
 * reabrem: são decisões nossas, que o dono não desfaz ligando o número outra
 * vez. A pergunta faz-se **duas vezes**, no `GET /painel/ligar` (antes de mandar
 * o SMS) e no `POST /painel/verificar` (antes de cunhar a sessão do registo),
 * porque entre as duas cabem dez minutos e uma suspensão. Só depois da segunda
 * o guia passa a `desligado` (`PassoGuiado.religar`), e é isso que abre o
 * `/ligar` a um caso activo. **O caso não muda de fase**, e o tenant é o do
 * caso. Sem a porta `religar` (o guia não está montado), o caso activo tem o
 * 409 de antes.
 */

import { randomUUID } from "node:crypto";

import type { Hono } from "hono";

import { FASE_DA_RELIGACAO, FASES_POR_ABRIR, GuiaRecusadoError } from "@kamba/core-ts/guia";
import {
  cabecalhoDoCookie,
  cabecalhoQueApaga,
  cunharReferencia,
  IdentificadorInvalidoError,
  Telefone,
  type Contadores,
  type Otp,
} from "@kamba/core-ts/inscricao";

import type { LeitorDoCanal } from "./canal.ts";
import type { RotaDoPainel } from "./metricas.ts";
import { paginaDaLigacaoFechada, paginaDoCodigoDaLigacao, paginaNaoEncontrada, paginaSemCodigos, paginaSemSessao } from "./pagina.ts";
import {
  corpoDaReentrada,
  FASES_COM_PAINEL,
  html,
  JANELA_DO_LIMITE_MS,
  json,
  LIMITE_POR_REDE,
  nonce,
  redeDoPedido,
  type ContextoDoPainel,
} from "./rotas_comum.ts";
import { cabecalhoDaSessao, cabecalhoQueApagaASessao, cunharBilhete, cunharSessao, lerBilhete, novaSessao } from "./sessao.ts";

/** O que a reentrada por código precisa (KAM-190). Sem ela, as duas rotas respondem 503. */
export interface OpcoesDaReentrada {
  readonly otp: Pick<Otp, "disponivel" | "enviar" | "verificar">;
  /** O telefone do dono de um caso (`Registo.telefoneDoCaso`), para o código da ligação. */
  readonly telefoneDoCaso: (id: string) => Promise<Telefone | null>;
  /** Os casos vivos cujo dono tem hoje este telefone (`RepositorioDeCasos.casosDoDono`, KAM-545). */
  readonly casosPorTelefone: (
    hmac: string,
  ) => Promise<readonly { readonly id: string; readonly tenantId: string; readonly fase: string }[]>;
  /** Guarda cifrado o número de uma troca feita antes de ele se guardar (`completarTroca`, KAM-545). */
  readonly completar?: ((tenantId: string, telefone: Telefone) => Promise<void>) | undefined;
  /** O anel do `pepper_onboarding_ident`: cunha o HMAC do telefone e o da rede. */
  readonly anelDoPepper: readonly (Uint8Array | null)[];
  readonly contadores: Pick<Contadores, "anotar">;
  /** Quantos *proxies* de confiança há à frente. Zero por omissão (ver `../rotas.ts`). */
  readonly proxiesDeConfianca?: number | undefined;
  /**
   * Reabre o passo do ES a um caso `activo` cujo canal caiu
   * (`PassoGuiado.religar`, KAM-207). Sem ela, o caso activo tem o 409.
   */
  readonly religar?: ((id: string) => Promise<unknown>) | undefined;
}

/** A loja ainda não abriu, e o `/ligar` abre sem passar pelo `religar` (KAM-093 e KAM-543). */
const porAbrir = (fase: string): boolean => fase === "aguarda_es" || FASES_POR_ABRIR.includes(fase);

/**
 * O canal do tenant caiu, e pode voltar? **KAM-207.** `true` só para `desligado`
 * **sem** `restrito`; `null` quando o COM não respondeu — e «não se sabe» não é
 * «caiu», pela razão do `./canal.ts`. Função do módulo, pela razão do
 * `redeDoPedido`.
 */
async function canalReligavel(canal: LeitorDoCanal, tenantId: string, casoId: string): Promise<boolean | null> {
  const vista = await canal.ler(tenantId, { id: casoId, traceId: randomUUID() });
  return vista === null ? null : vista.estado === "desligado" && !vista.restrito;
}

export function rotasDaEntrada(app: Hono, { opcoes, log, relogio, metricas, falhou, sessaoDe }: ContextoDoPainel): void {
  // KAM-627: o que um dono escreve de cabeça. Não lê a sessão: quem a tem vê os produtos, e quem não a tem vê lá o pedido do telefone.
  // Conta como uma entrada.
  app.get("/painel", (c) => {
    metricas.pedido("entrar");
    return c.redirect("/painel/produtos", 303);
  });

  app.get("/painel/entrar", async (c) => {
    metricas.pedido("entrar");
    const n = nonce();
    // Antes de conferir: se o dono trocar de número entretanto, a sessão que daqui sair é mais velha do que a troca e cai (KAM-545).
    const antes = relogio();
    const casoId = await opcoes.casoDoRegisto?.(c.req.header("cookie"));
    const caso = typeof casoId === "string" ? await opcoes.casos.porId(casoId) : null;
    const chave = opcoes.anelDaAssinatura[0];
    if (caso === null || typeof casoId !== "string" || !(FASES_COM_PAINEL as readonly string[]).includes(caso.fase) || !(chave instanceof Uint8Array)) {
      falhou("entrar", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    const s = novaSessao(caso.tenantId, casoId, antes);
    log?.info({ outcome: "painel_sessao_aberta" });
    return new Response(null, {
      status: 303,
      headers: { location: "/painel/produtos", "set-cookie": cabecalhoDaSessao(cunharSessao(s, chave)) },
    });
  });

  app.post("/painel/sair", async (c) => {
    metricas.pedido("sair");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao !== null) await opcoes.revogacoes.revogar(sessao.s);
    log?.info({ outcome: "painel_sessao_revogada" });
    // **Apaga as duas sessões, e não só a do painel.** A do registo (24 h) ficava
    // no navegador, e um `GET /painel/entrar` a seguir cunhava logo outra de 30
    // dias: num telemóvel partilhado, quem pegasse a seguir entrava. O valor da
    // do registo não se revoga (não tem lista), pelo que uma cópia dele vale até
    // às 24 h — e é esse o limite que fica. Achado da revisão adversarial.
    const r = html(paginaSemSessao(n), 200, n);
    r.headers.append("set-cookie", cabecalhoQueApagaASessao());
    r.headers.append("set-cookie", cabecalhoQueApaga());
    return r;
  });

  // ------------------------------------------- a reconexão e a reentrada (KAM-190)

  app.get("/painel/ligar", async (c) => {
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    const r = opcoes.reentrada;
    const chave = opcoes.anelDaAssinatura[0];
    if (sessao === null) {
      metricas.pedido("ligar");
      falhou("ligar", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    // **A religação conta à parte** (KAM-207): `religar` é a ponte pedida por
    // um caso activo, `ligar` a de um caso que ainda não ligou o número. As
    // duas somam os pedidos desta rota; a de sem sessão conta em `ligar`,
    // porque sem sessão não há caso.
    const rota: RotaDoPainel = sessao.fase === FASE_DA_RELIGACAO ? "religar" : "ligar";
    metricas.pedido(rota);
    if (r === undefined || !(chave instanceof Uint8Array)) {
      falhou(rota, "indisponivel");
      return html(paginaNaoEncontrada(n), 503, n, sessao.renovar);
    }
    // **A sessão do painel não cunha a do registo.** A primeira versão desta
    // rota fazia-o, e a revisão adversarial mediu o ciclo que isso abria: painel
    // → `sessao` do registo → `/painel/entrar` → painel novo, com `sid` novo e
    // `emitida` de agora — o tecto de 90 dias e as duas revogações deixavam de
    // valer, e um cookie roubado vivia para sempre. Agora a ponte pede o código:
    // a sessão do painel diz **de que caso** é, e o OTP ao telefone do dono
    // prova a posse, como na entrada.
    //
    // **E só para um caso no passo do ES** (`aguarda_es`, e até a loja abrir, KAM-543), ou activo com o canal
    // caído e não restrito (KAM-207): são os dois em que o `/ligar` do KAM-093
    // vai abrir. Mandar um SMS para uma página que recusa era gastar o código do
    // dono.
    const caso = await opcoes.casos.porId(sessao.s.dono);
    let abre = caso !== null && porAbrir(caso.fase);
    if (caso !== null && caso.fase === FASE_DA_RELIGACAO && r.religar !== undefined) {
      const religavel = await canalReligavel(opcoes.canal, sessao.s.tenantId, sessao.s.dono);
      if (religavel === null) {
        falhou(rota, "indisponivel");
        return html(paginaNaoEncontrada(n), 503, n, sessao.renovar);
      }
      abre = religavel;
    }
    if (!abre) {
      falhou(rota, "conflito");
      return html(paginaDaLigacaoFechada(n), 409, n, sessao.renovar);
    }
    const telefone = await r.telefoneDoCaso(sessao.s.dono);
    if (telefone === null) {
      falhou(rota, "indisponivel");
      return html(paginaNaoEncontrada(n), 503, n, sessao.renovar);
    }
    if (!r.otp.disponivel) {
      falhou(rota, "indisponivel");
      return html(paginaSemCodigos(n), 503, n, sessao.renovar);
    }
    void r.otp
      .enviar(sessao.s.dono, telefone)
      .then((e) => {
        if (!e.enviado) log?.info({ outcome: "painel_codigo_nao_enviado", error_code: e.recusa });
      })
      .catch((erro: unknown) => log?.excepcao(erro, "painel_codigo_falhou"));
    log?.info({ outcome: rota === "religar" ? "painel_religar" : "painel_ligar" });
    return html(paginaDoCodigoDaLigacao(n, cunharBilhete(sessao.s.dono, chave, relogio())), 200, n, sessao.renovar);
  });

  app.post("/painel/codigo", async (c) => {
    metricas.pedido("codigo");
    const r = opcoes.reentrada;
    const chave = opcoes.anelDaAssinatura[0];
    const pepper = r?.anelDoPepper[0];
    if (r === undefined || !(chave instanceof Uint8Array) || !(pepper instanceof Uint8Array)) {
      falhou("codigo", "indisponivel");
      return json({ erro: "indisponivel" }, 503);
    }
    const corpo = await corpoDaReentrada(c);
    if (corpo === null) {
      falhou("codigo", "invalido");
      return json({ erro: "corpo" }, 400);
    }
    // **O limite por rede vem antes de tudo**, e é o mesmo para um telefone que
    // existe e para um que não existe: um 429 que dependesse do telefone era o
    // oráculo que o resto desta rota fecha.
    if ((await r.contadores.anotar(`painel:codigo:${redeDoPedido(c, r, pepper)}`, relogio(), JANELA_DO_LIMITE_MS)) > LIMITE_POR_REDE) {
      falhou("codigo", "limite");
      return json({ erro: "limite" }, 429);
    }
    let telefone: Telefone;
    try {
      telefone = new Telefone(corpo["telefone"], r.anelDoPepper);
    } catch (erro) {
      if (!(erro instanceof IdentificadorInvalidoError)) throw erro;
      falhou("codigo", "invalido");
      return json({ erro: "campo", campo: "telefone" }, 400);
    }
    // Antes de procurar o telefone, para a resposta ser a mesma exista ele ou não. O email não passa pelo SMS (KAM-580).
    if (corpo["por"] !== "email" && !r.otp.disponivel) {
      falhou("codigo", "indisponivel");
      return json({ erro: "indisponivel" }, 503);
    }
    const achados: { readonly id: string; readonly tenantId: string }[] = [];
    for (const hmac of telefone.hmacs) {
      for (const caso of await r.casosPorTelefone(hmac)) {
        if ((FASES_COM_PAINEL as readonly string[]).includes(caso.fase)) achados.push(caso);
      }
    }
    // Um dono com mais do que uma loja entra na mais antiga. Para as outras há o `/entrar/voltar`, com o NIF.
    const casoId = achados[0]?.id ?? null;
    const email = corpo["por"] === "email" ? opcoes.emailDeEntrada : undefined;
    if (corpo["por"] === "email") {
      // KAM-580. Também fora do pedido, e a resposta é a mesma com email, sem email ou com a flag desligada.
      const loja = achados[0]?.tenantId;
      if (loja !== undefined && email !== undefined) {
        void email.contacto
          .mandarEntrada(loja, telefone)
          .then((r) => {
            if (r === "enviado") log?.info({ outcome: "painel_codigo_por_email" });
            else log?.warn({ outcome: "painel_codigo_por_email_nao_enviado", error_code: r });
          })
          .catch((erro: unknown) => log?.excepcao(erro, "painel_codigo_por_email_falhou"));
      }
    } else if (casoId !== null) {
      // **Fora do pedido**: o envio é o único trabalho que só um telefone com
      // painel faz, e esperar por ele punha a diferença no tempo de resposta. Os
      // limites por destino do `Otp` recusam em silêncio, como no registo.
      // Primeiro guarda-se o número, se faltar: sem ele, a sessão que o código abrisse nascia revogada.
      void Promise.all(achados.map((caso) => r.completar?.(caso.tenantId, telefone)))
        .then(() => r.otp.enviar(casoId, telefone))
        .then((e) => {
          if (!e.enviado) log?.info({ outcome: "painel_codigo_nao_enviado", error_code: e.recusa });
        })
        .catch((erro: unknown) => log?.excepcao(erro, "painel_codigo_falhou"));
    }
    log?.info({ outcome: "painel_codigo_pedido" });
    return json({ referencia: cunharBilhete(casoId ?? randomUUID(), chave, relogio()) }, 200);
  });

  app.post("/painel/verificar", async (c) => {
    metricas.pedido("verificar");
    const r = opcoes.reentrada;
    const chave = opcoes.anelDaAssinatura[0];
    if (r === undefined || !(chave instanceof Uint8Array)) {
      falhou("verificar", "indisponivel");
      return json({ erro: "indisponivel" }, 503);
    }
    const corpo = await corpoDaReentrada(c);
    if (corpo === null) {
      falhou("verificar", "invalido");
      return json({ erro: "corpo" }, 400);
    }
    // **Também com limite por rede.** Com um bilhete na mão, quem não tem o
    // telefone gastava as tentativas do desafio vivo do dono (`TENTATIVAS_MAXIMAS`
    // do `Otp`) sem tecto nenhum. O limite é o mesmo número, noutra chave.
    const pepper = r.anelDoPepper[0];
    const rede = pepper instanceof Uint8Array ? redeDoPedido(c, r, pepper) : "sem-pepper";
    if ((await r.contadores.anotar(`painel:verificar:${rede}`, relogio(), JANELA_DO_LIMITE_MS)) > LIMITE_POR_REDE) {
      falhou("verificar", "limite");
      return json({ erro: "limite" }, 429);
    }
    const ligar = corpo["destino"] === "ligar";
    const porEmail = corpo["por"] === "email";
    // Antes de conferir: se o dono trocar de número entretanto, a sessão que daqui sair é mais velha do que a troca e cai (KAM-545).
    const antes = relogio();
    const casoId = lerBilhete(corpo["referencia"], opcoes.anelDaAssinatura, relogio());
    let acertou = false;
    if (casoId !== null && !porEmail) acertou = (await r.otp.verificar(casoId, corpo["codigo"])) === "acertou";
    // KAM-580: o email abre o painel, e não a ligação do número, que dá a sessão do registo. Um bilhete sem caso pergunta na
    // mesma, por uma loja que não existe. Não iguala a demora ao milissegundo: um código vivo custa mais umas consultas.
    if (casoId !== null && porEmail && !ligar && opcoes.emailDeEntrada !== undefined) {
      const loja = (await opcoes.casos.porId(casoId))?.tenantId ?? randomUUID();
      acertou = await opcoes.emailDeEntrada.contacto.verificarEntrada(loja, corpo["codigo"]);
    }
    const caso = casoId === null || !acertou ? null : await opcoes.casos.porId(casoId);
    // A religação de um caso activo (KAM-207) pergunta **outra vez** ao COM, e
    // só aqui: entre o `GET /painel/ligar` e este pedido cabem dez minutos e
    // uma suspensão. Um COM que não responde é 503 — quem chegou aqui acertou
    // no código, e o 503 não lhe diz nada que ele não saiba.
    let religa = false;
    if (ligar && casoId !== null && caso !== null && caso.fase === FASE_DA_RELIGACAO && r.religar !== undefined) {
      const religavel = await canalReligavel(opcoes.canal, caso.tenantId.toLowerCase(), casoId);
      if (religavel === null) {
        falhou("verificar", "indisponivel");
        return json({ erro: "indisponivel" }, 503);
      }
      religa = religavel;
    }
    // Uma falha, uma resposta: bilhete que não serve, código errado, expirado,
    // sem desafio, tentativas a mais, ou caso que já não tem painel (ou, para a
    // ligação, que já não está no passo do ES nem é um activo com o canal
    // caído). Ver a nota do módulo.
    if (
      casoId === null ||
      caso === null ||
      !(FASES_COM_PAINEL as readonly string[]).includes(caso.fase) ||
      (ligar && !porAbrir(caso.fase) && !religa)
    ) {
      falhou("verificar", "sem_sessao");
      return json({ erro: "codigo" }, 401);
    }
    if (religa && r.religar !== undefined) {
      // O guia passa a `desligado` **antes** de se cunhar a sessão do registo:
      // é ele que abre o `/ligar` a um caso activo. Um guia que não volta (sem
      // guia, ou num estado de onde a matriz não leva ao `desligado`) é a mesma
      // falha das outras.
      try {
        await r.religar(casoId);
      } catch (erro) {
        if (!(erro instanceof GuiaRecusadoError)) throw erro;
        falhou("verificar", "sem_sessao");
        return json({ erro: "codigo" }, 401);
      }
    }
    const s = novaSessao(caso.tenantId, casoId, antes);
    log?.info({ outcome: "painel_sessao_aberta" });
    const resposta = json(ligar ? { ok: true, seguinte: "/ligar" } : { ok: true }, 200);
    resposta.headers.append("set-cookie", cabecalhoDaSessao(cunharSessao(s, chave)));
    // A ligação (KAM-093) exige a `sessao` do registo, e cunha-se **aqui**, depois
    // de o código acertar — nunca a partir da sessão do painel.
    if (ligar) resposta.headers.append("set-cookie", cabecalhoDoCookie(cunharReferencia("sessao", casoId, chave, () => antes)));
    return resposta;
  });
}
