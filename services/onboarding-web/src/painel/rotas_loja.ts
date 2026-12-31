/**
 * A loja no painel: o estado do canal e as definições (KAM-430).
 *
 *     GET   /painel/canal           o estado do canal (critério 7) e o canal do
 *                                   dono, o `owner_channel_wa` (KAM-216)
 *     GET   /painel/definicoes      as definições da loja (KAM-425); 503 com a flag
 *                                   desligada
 *     PATCH /painel/definicoes/:chave
 *                                   uma definição, com `Idempotency-Key` e a versão
 *                                   lida; 409 com o valor em vigor se outra
 *                                   gravação chegou primeiro
 */

import type { Hono } from "hono";

import { definicaoDe, valorAceite } from "@kamba/core-ts/definicoes";
import { canalNoPainel } from "@kamba/core-ts/dono";

import { FORMA_DA_CHAVE, type Guardada } from "./idempotencia.ts";
import { parteDaLimitacao } from "./limitacao.ts";
import type { MotivoDeErro } from "./metricas.ts";
import { paginaDasDefinicoes, paginaDoCanal, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";
import { faixaDeReceber } from "./conta_bancaria.ts";
import { faixaDoLevantamento } from "./pontos.ts";
import { FASE_DO_TESTE } from "./rotas_conta.ts";
import { actor, canonico, corpoDaReentrada, html, json, nonce, type ContextoDoPainel, type Corpo } from "./rotas_comum.ts";

export function rotasDaLoja(app: Hono, { opcoes, log, idempotencia, metricas, falhou, sessaoDe }: ContextoDoPainel): void {
  app.get("/painel/canal", async (c) => {
    metricas.pedido("canal");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("canal", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    const vista = await opcoes.canal.ler(sessao.s.tenantId, actor(sessao.s));
    if (vista === null) {
      // Não se sabe: e «não se sabe» não é «desligado» (ver o `./canal.ts`).
      falhou("canal", "indisponivel");
      return html(paginaNaoEncontrada(n), 503, n, sessao.renovar);
    }
    // O canal do dono (KAM-216): o que a troca guardou, que o COM lê na mesma
    // linha do canal e com o mesmo tenant da sessão.
    // KAM-442: só na fase em que o lote activa, e só o que impede mesmo a loja de
    // abrir. Fora de `prod` uma falta é aviso para a operação, e não para o dono.
    const goLive = sessao.fase === FASE_DO_TESTE ? await opcoes.goLive?.avaliar(sessao.s.tenantId) : undefined;
    const porAbrir = goLive?.recusa === true ? goLive.faltas : [];
    // KAM-529. Uma falha aqui não tira a página ao dono: di-lo no lugar.
    const [limitacao, receber, levantar] = await Promise.all([
      parteDaLimitacao(opcoes.limitacao, sessao.s.tenantId, (erro) => log?.excepcao(erro, "limitacao")),
      faixaDeReceber(opcoes, sessao.s, sessao.fase, (erro) => log?.excepcao(erro, "por_onde_recebe")),
      faixaDoLevantamento(opcoes, sessao.s, (erro) => log?.excepcao(erro, "onde_se_levanta")),
    ]);
    // KAM-444: a página dos contratos pede o telefone do registo, porque é um acto e não uma consulta.
    const contratos = await opcoes.contratos?.versaoNova(sessao.s.dono).catch((erro: unknown) => (log?.excepcao(erro, "contratos"), false));
    return html(
      paginaDoCanal(n, vista, canalNoPainel(vista.ownerChannelWa, vista.estado), porAbrir, `${receber}${levantar}${limitacao}`, contratos === true),
      200,
      n,
      sessao.renovar,
    );
  });

  // --------------------------------------------- as definições da loja (KAM-425)

  app.get("/painel/definicoes", async (c) => {
    metricas.pedido("definicoes");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("definicoes", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    const r = await opcoes.definicoes?.listarDefinicoes(sessao.s.tenantId, actor(sessao.s));
    if (r?.tipo !== "ok") {
      falhou("definicoes", "indisponivel");
      return html(paginaNaoEncontrada(n), 503, n, sessao.renovar);
    }
    return html(paginaDasDefinicoes(n, r.valor), 200, n, sessao.renovar);
  });

  // As mesmas barreiras do `PATCH /painel/produtos/:id`, pelas razões de lá: só JSON,
  // `Idempotency-Key`, corpo com tecto e a segunda leitura da revogação.
  app.patch("/painel/definicoes/:chave", async (c) => {
    metricas.pedido("definicao_gravar");
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) return recusarDefinicao("sem_sessao", "sessao", 401);
    const { s, renovar } = sessao;
    const definicoes = opcoes.definicoes;
    if (definicoes === undefined) return recusarDefinicao("indisponivel", "indisponivel", 503, renovar);
    if (!(c.req.header("content-type") ?? "").toLowerCase().startsWith("application/json")) {
      return recusarDefinicao("invalido", "tipo_de_conteudo", 415, renovar);
    }
    const idem = c.req.header("idempotency-key") ?? "";
    if (!FORMA_DA_CHAVE.test(idem)) return recusarDefinicao("invalido", "idempotency_key", 400, renovar);
    const corpo = await corpoDaReentrada(c);
    if (corpo === null) {
      return recusarDefinicao("invalido", "corpo", 400, renovar);
    }
    const chave = c.req.param("chave");
    const definicao = definicaoDe(chave);
    if (definicao === undefined) return recusarDefinicao("nao_encontrado", "nao_encontrado", 404, renovar);
    const { valor, versao } = corpo;
    if (typeof versao !== "number" || !Number.isInteger(versao) || versao < 0) {
      return recusarDefinicao("invalido", "versao", 400, renovar);
    }
    // O COM volta a conferir: isto poupa a chamada e dá o erro ao campo.
    if (valor !== null && !valorAceite(definicao, valor)) return recusarDefinicao("invalido", "valor", 400, renovar);

    const desfecho = await idempotencia.uma(
      s.tenantId,
      idem,
      `definicao\u0000${chave}\u0000${canonico(corpo)}`,
      async (): Promise<Guardada> => {
        if (await opcoes.revogacoes.revogada(s)) return { estado: 401, corpo: { erro: "sessao" }, guardar: false };
        const r = await definicoes.alterarDefinicao(s.tenantId, actor(s), { chave, valor, versao });
        if (r.tipo === "ok") return { estado: 200, corpo: { definicao: r.valor } };
        if (r.tipo === "conflito") return { estado: 409, corpo: { erro: "conflito", definicao: r.valor } };
        if (r.erro === "VALIDATION_ERROR") return { estado: 400, corpo: { erro: "valor" } };
        // KAM-400: um meio de pagamento sem a conta dele. Não se guarda: ligada a conta, o mesmo toque passa.
        if (r.erro === "NOT_FOUND") return { estado: 404, corpo: { erro: "nao_encontrado" }, guardar: false };
        return { estado: 503, corpo: { erro: "indisponivel" } };
      },
    );
    if (desfecho.tipo === "reutilizada") return recusarDefinicao("invalido", "idempotency_key_reutilizada", 422, renovar);
    const { estado, corpo: resposta } = desfecho.resposta;
    if (estado !== 200) {
      falhou(
        "definicao_gravar",
        estado === 409
          ? "conflito"
          : estado === 401
            ? "sem_sessao"
            : estado === 404
              ? "nao_encontrado"
              : estado >= 500
                ? "indisponivel"
                : "invalido",
      );
    } else if (desfecho.tipo === "nova") {
      log?.info({ outcome: "painel_definicao_gravada" });
    }
    return json(resposta, estado, desfecho.tipo === "repetida" ? { ...renovar, "idempotent-replayed": "true" } : renovar);
  });

  // No fim: a enumeração do *gate* 6 nomeia cada rota pela última função antes dela.
  function recusarDefinicao(motivo: MotivoDeErro, erro: string, estado: number, renovar: Record<string, string> = {}) {
    falhou("definicao_gravar", motivo);
    return json({ erro }, estado, renovar);
  }
}
