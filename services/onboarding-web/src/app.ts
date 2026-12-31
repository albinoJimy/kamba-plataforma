/**
 * onboarding-web — aplicacao web do onboarding self-service
 *
 * Substitui a vitrine Next.js no Piloto (ADR-019). O registo, o OTP e o
 * anti-abuso são o KAM-086 e vivem em `./rotas.ts`; a página guiada do Embedded
 * Signup v4 é o KAM-093 e vive em `./guia.ts`; o painel do dono é o KAM-099 e
 * vive em `./painel/`. A troca do `code` é o KAM-016, no GWY, e não está aqui.
 * Quem decide um registo usa a consola por chave: a página da equipa (KAM-196)
 * foi retirada por decisão do fundador (KAM-538).
 *
 * Hono 4.13.x por decisão de `docs/tecnica/09` §3.1: o 5.0.0-rc.0 saiu a 2026-10-08 e
 * um *release candidate* não entra em produção (E4 §2.13).
 *
 * ## As rotas do registo são opcionais, e a razão não é conveniência
 *
 * O `createApp()` sem `inscricao` serve **só** a sonda. É o que permite ao
 * `/healthz` ser exercitado sem montar cofre, porta de SMS e repositório — e é
 * também o que mantém honesto o arranque: o `./server.ts` **falha** se as
 * chaves não existirem, em vez de subir um serviço que responde `200` no
 * `/healthz` e `503` em tudo o que é registo. Um serviço meio montado que
 * responde à sonda é um serviço que um balanceador manda tráfego para.
 *
 * ## O `/metrics` serve as séries do painel (KAM-190)
 *
 * Sempre montado, como o `/healthz`, e sem credencial: o *scraper* do Prometheus
 * não tem segredo nosso, e as duas séries são contagens por rota e motivo, de
 * domínios fechados e sem tenant (`./painel/metricas.ts`, `OBS-I`). Sem painel
 * montado, saem a zero — o que distingue «ninguém pediu» de «o processo não
 * arrancou» é a série existir. **Não é barreira de rede**: as duas bordas
 * (`infra/compose/caddy/Caddyfile` e `infra/compose/staging/Caddyfile`) só
 * encaminham para este serviço as rotas que nomeiam, e o `/metrics` fica na rede
 * `app`, onde o Prometheus o raspa na 3003. Os ensaios delas (`test_staging.py` e
 * `test_borda_prod.py`, em `tools/compose_prod/tests/`) leem as rotas deste
 * pacote e avermelham numa nova que não esteja na borda nem na lista do que fica
 * de fora.
 */

import { SmsError } from "@kamba/core-ts/sms";
import { Hono } from "hono";
import { eBaseOcupada, healthz } from "@kamba/core-ts";
import type { Logger } from "@kamba/core-ts/logger";

import { SERVICE, VERSION } from "./meta.ts";
import { rotasDaCopia, type OpcoesDaCopia } from "./copia/rotas.ts";
import { rotasDosDocumentosDoDono, type OpcoesDosDocumentosDoDono } from "./documentos/rotas.ts";
import { rotasDosContratos, type OpcoesDosContratosDoDono } from "./contratos/rotas.ts";
import { rotasDoGuia, type OpcoesDoGuia } from "./guia.ts";
import { MetricasDoPainel, TIPO_DE_CONTEUDO } from "./painel/metricas.ts";
import { rotasDoPainel, type OpcoesDoPainel } from "./painel/rotas.ts";
import { rotasDaRecuperacao, type OpcoesDaRecuperacao } from "./recuperar/rotas.ts";
import { rotasDoCertificado } from "./saida/rotas.ts";
import { rotasDeInscricao, type OpcoesDasRotas } from "./rotas.ts";

export function createApp(
  log?: Logger,
  inscricao?: OpcoesDasRotas,
  guia?: OpcoesDoGuia,
  painel?: OpcoesDoPainel,
  documentos?: OpcoesDosDocumentosDoDono,
  contratos?: OpcoesDosContratosDoDono,
  recuperacao?: OpcoesDaRecuperacao,
  copia?: OpcoesDaCopia,
): Hono {
  const app = new Hono();

  // Sem isto, o tratador de erro por omissão do Hono faz `console.error(err)`:
  // a mensagem e a pilha de qualquer erro de um tratador iam em claro para o
  // `stderr`, sem passar pelo *logger* (KAM-068, `docs/logs.md` §3.3). Sai o
  // código e a classe, e a resposta não diz o que falhou.
  app.onError((erro, c) => {
    // O fornecedor de SMS recusou, ou não respondeu: é tentar mais tarde, e não um defeito.
    if (erro instanceof SmsError) {
      log?.info({ outcome: "sms_indisponivel", error_code: erro.codigo.toLowerCase() });
      return c.json({ erro: "indisponivel" }, 503);
    }
    // A base não respondeu a tempo (KAM-539): nada se gravou nessa transacção, e é tentar outra vez.
    if (eBaseOcupada(erro)) {
      log?.excepcao(erro, "base_ocupada");
      return c.json({ erro: "indisponivel" }, 503);
    }
    log?.excepcao(erro, "tratador_falhou");
    return c.json({ error: "internal" }, 500);
  });

  app.get("/healthz", (c) => c.json(healthz(SERVICE, VERSION)));

  // As séries do painel, partilhadas com as rotas dele: a instância é uma só, e
  // é a que o `/metrics` lê. Ver a nota do módulo.
  const metricasDoPainel = painel?.metricas ?? new MetricasDoPainel();
  app.get(
    "/metrics",
    () => new Response(metricasDoPainel.exposicao(), { status: 200, headers: { "content-type": TIPO_DE_CONTEUDO } }),
  );

  if (inscricao !== undefined) {
    app.route("/", rotasDeInscricao({ ...inscricao, documentos: documentos !== undefined, log }));
  }
  // Os documentos da loja nova (KAM-531): só com a flag, e com a sessão que o OTP cunha.
  if (inscricao !== undefined && documentos !== undefined) {
    app.route("/", rotasDosDocumentosDoDono({ ...documentos, log }, {
      registo: inscricao.registo,
      otp: inscricao.otp,
      proxiesDeConfianca: inscricao.proxiesDeConfianca,
      ligar: guia !== undefined,
      painel: painel !== undefined,
      contratos: contratos !== undefined,
    }));
    // Os contratos (KAM-444): o passo a seguir aos documentos, com a mesma sessão.
    if (contratos !== undefined) app.route("/", rotasDosContratos({ ...contratos, log }));
  }
  // O passo guiado do ES (KAM-093) monta-se ao lado, e só com a inscrição: a
  // página exige a sessão que o OTP cunha.
  if (inscricao !== undefined && guia !== undefined) app.route("/", rotasDoGuia({ ...guia, log }));
  // O painel do dono (KAM-099) também só com a inscrição: entra-se nele com a
  // sessão que o OTP cunha.
  if (inscricao !== undefined && painel !== undefined) {
    app.route("/", rotasDoPainel({ ...painel, casoDoRegisto: (cookie) => inscricao.registo.casoDaSessao(cookie), metricas: metricasDoPainel, log }));
  }
  // KAM-098: o certificado de quem encerrou a loja, que o lote pede. Só com a flag.
  if (painel?.saida !== undefined) app.route("/", rotasDoCertificado({ ...painel.saida, log }));
  // O dono que perdeu o telemóvel (KAM-556): sem sessão, e só com a troca montada.
  if (recuperacao !== undefined) app.route("/", rotasDaRecuperacao({ ...recuperacao, log }));
  // KAM-576: a cópia dos dados que um cliente pediu na conversa. Só com a flag, e sem sessão: a chave é do pedido.
  if (copia !== undefined) app.route("/", rotasDaCopia({ ...copia, log }));

  return app;
}
