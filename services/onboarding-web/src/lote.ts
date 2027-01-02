/**
 * Processo de lote do onboarding (KAM-198): `onboarding-lote` no compose.
 *
 *     node services/onboarding-web/src/lote.ts
 *
 * É um **segundo processo** da imagem do `onboarding-web`, como os quatro do
 * `worker-canal` (KAM-187), e não um serviço novo: partilha o pacote, o
 * `Dockerfile` e o `@kamba/core-ts/revisao`, e um serviço novo pagava manifesto,
 * imagem e entrada no `make smoke` para correr o mesmo módulo. Corre o ciclo da
 * fila de revisão com credenciais de lote, serve as métricas dela, e é onde o
 * KAM-092 liga o `amostrar` e a reconciliação da saga (KAM-091) vai correr.
 *
 * Esta é a casca: abre as duas ligações, verifica os papéis, serve a porta e
 * agenda o ciclo. Tudo o que pode errar em silêncio está em `./lote/processo.ts`,
 * com bateria própria.
 *
 * ## O que serve em HTTP
 *
 *     GET /healthz    a mesma carga útil dos outros processos
 *     GET /metrics    as quatro séries do dicionário §3.61
 *
 * Na porta `LOTE_PORT` (3014 por omissão) e em `127.0.0.1` por omissão: é o
 * `Dockerfile` que põe `HOST=0.0.0.0`, nunca o código.
 *
 * **E a rota interna do guia** (KAM-239), só com a `LOTE_INTERNO_PORT`: as oito
 * operações `POST /interno/guia/*` (`./lote/interno.ts`), noutra porta e no
 * anfitrião `LOTE_INTERNO_HOST` — nunca o `HOST` das métricas —, com a credencial
 * `onboarding_lote_token` obrigatória no arranque.
 *
 * ## Arranca em `prod`, e não arranca sem as credenciais
 *
 * Ao contrário do `server.ts`, que recusa `prod` por correr sobre repositórios em
 * memória, este processo corre sobre os adaptadores SQL e arranca em `prod`. Sem
 * a `KAMBA_LOTE_DB_URL` ou a `KAMBA_LOTE_APP_DB_URL`, ou com uma delas de outro
 * papel, **não arranca** — sai com código 1 antes de abrir a porta.
 */

import { serve } from "@hono/node-server";
import { vigiarConjunto } from "@kamba/core-ts";
import { MetricasDoSms } from "@kamba/core-ts/avisos";
import { INTERVALO_DA_CONFIANCA_POR_OMISSAO_MS, limitePorEntregarLigado } from "@kamba/core-ts/confianca";
import { EnvKeyProvider, Identidade } from "@kamba/core-ts/identity";
import { instalar } from "@kamba/core-ts/logger";
import { EnvSecretProvider, Secrets, cofreDeConferenciaDoAtendimento, cofreDeEscritaDoAtendimento, cofreDosTokensDoWaba } from "@kamba/core-ts/secrets";
import { saidaDaLojaLigada, type PortaDosTelefones, type ResultadoDoCicloDoOffboarding } from "@kamba/core-ts/offboarding";
import pg from "pg";

import { SERVICE } from "./meta.ts";
import { TECTO_DO_PACOTE_MS } from "./saida/contrato.ts";
import { REF_DA_CREDENCIAL_DO_LOTE, servirRotaInterna } from "./lote/interno.ts";
import {
  arrancar,
  registarVoltaDoGuia,
  consumidorDoPainel,
  consumidorDoTrust,
  lerConfiguracao,
  opcoesDoConjunto,
  portasDoOffboarding,
  registarVolta,
  armazenamentoDoLote,
  telefonesDoLote,
  VARIAVEL_DA_IDENTIDADE_DO_LOTE,
  registarVoltaDaActivacao,
  registarVoltaDaConfianca,
  voltaDaProjeccao,
  maquinaDoLote,
  INTERVALO_DAS_24H_MS,
  voltaDasPassagensDoLote,
  voltaDosModos,
  exigirEnvioDeSms,
  smsAoDono,
  voltaDoSms,
  registarVoltaDoOffboarding,
  registarVoltaDoTrust,
} from "./lote/processo.ts";
import { APAGAMENTOS, INTERVALO_DOS_APAGAMENTOS_MS, portasDosApagamentos } from "./lote/apagamentos.ts";
import { comprovativosLigados } from "./lote/comprovativo.ts";
import { copiaLigada } from "./copia/contrato.ts";
import { certificadoPeloWeb, entregarCertificados, VARIAVEL_DO_WEB } from "./lote/saida.ts";
import { copiaDosDados } from "./lote/copia_dos_dados.ts";
import { proporContratos } from "./lote/contratos.ts";
import { INTERVALO_DO_SEM_DONO_MS, SEM_DONO, semDonoDoCofre } from "./lote/cofre.ts";
import { CONVERSAS_DO_ATENDIMENTO, conversasDoAtendimento, INTERVALO_DA_PURGA_DO_CHATWOOT_MS } from "./lote/conversas.ts";
import { ENTREGA } from "./lote/documentos/ciclo.ts";
import { documentosLigados } from "./lote/documentos/configuracao.ts";
import { portasDosDocumentos } from "./lote/documentos/montagem.ts";
import { INTERVALO_DOS_ORCAMENTOS_MS, ORCAMENTOS, leitorDosOrcamentos } from "./lote/orcamentos.ts";
import { ligarRegua } from "./lote/mensalidade.ts";
import { apagarFotografias, FOTOGRAFIAS_POR_APAGAR, INTERVALO_DA_VOLTA_COMPLETA_MS, INTERVALO_DAS_FOTOGRAFIAS_MS } from "./lote/fotografias.ts";
import { encadearLeituras } from "./lote/gestao.ts";
import { PARTICOES } from "./lote/particoes.ts";
import { PAGAMENTOS } from "./lote/pagamentos.ts";
import { INTERVALO_DOS_ORFAOS_MS, ORFAOS } from "./lote/orfaos.ts";
import { portasDoProvisionamento, registarVoltaDoProvisionamento } from "./lote/provisionamento.ts";
import { INTERVALO_DA_RELEITURA_MS, RELEITURA } from "./lote/releitura.ts";
import { MODELOS_PARADOS, MODELO_POR_APROVAR, modelosDasLojas } from "./lote/modelos.ts";
import { conferenciaDosNumeros } from "./lote/numeros.ts";
import { sincronizacaoDasLojas } from "./lote/sincronizacao.ts";
import { vigiaDosPagamentos } from "./lote/cartao.ts";
import { ACTIVACAO_PARADA, DIVERGENCIAS_ABERTAS, NUMERO_POR_CONFIRMAR, NUMERO_POR_REGISTAR, PAGAMENTO_POR_FECHAR, RETIDOS, SINCRONIZACAO_POR_ACABAR, SINCRONIZACAO_POR_PEDIR, SUSPENSAS } from "./lote/retidos.ts";
import { voltaDoRegisto } from "./lote/segunda_pessoa.ts";

const log = instalar(SERVICE);

async function principal(): Promise<void> {
  const config = lerConfiguracao(process.env);
  await exigirEnvioDeSms(config.ambiente, process.env);
  const lote = new pg.Pool(opcoesDoConjunto(config.urlDoLote, "lote"));
  const app = new pg.Pool(opcoesDoConjunto(config.urlDaApp, "app"));
  // Uma ligação que a base corta (um reinício, o
  // `idle_in_transaction_session_timeout`) chega como um `error` do conjunto,
  // se estava ociosa, ou do cliente, se estava emprestada; sem ouvinte é uma
  // excepção não tratada que mata o processo (KAM-322).
  vigiarConjunto(lote, "ligacao_perdida", log);
  vigiarConjunto(app, "ligacao_perdida", log);
  // KAM-233: os telefones da exportação, pelo cofre de contactos. **Sem a
  // cadeia, ou com uma falha a montá-los, o processo arranca na mesma**: o fecho
  // dos `pendentes` pára na porta sem adaptador, com alerta, e o resto do lote
  // (a fila, o T&S, a confiança) não fica refém de um ticket.
  const urlDaIdentidade = process.env[VARIAVEL_DA_IDENTIDADE_DO_LOTE]?.trim() || null;
  const identidades =
    urlDaIdentidade === null ? null : new pg.Pool({ ...opcoesDoConjunto(urlDaIdentidade, "lote"), application_name: "onboarding-lote:identidade" });
  if (identidades !== null) vigiarConjunto(identidades, "ligacao_perdida", log);
  let telefones: PortaDosTelefones | null = null;
  if (identidades !== null) {
    try {
      telefones = await telefonesDoLote({ identidades: identidades as never, ambiente: config.ambiente, env: process.env });
    } catch (erro) {
      log.warn({ outcome: "telefones_sem_adaptador", error_code: erro instanceof Error ? erro.name : "desconhecido" });
    }
  }
  let arrancou = false;
  try {
    // KAM-239: a credencial da rota interna do guia, **obrigatória** com a porta
    // dela — o `Secrets.arrancar` sai antes de abrir porta nenhuma sem ela.
    const credencialDoGuia =
      config.interno === null
        ? null
        : await (
            await Secrets.arrancar({
              servico: SERVICE,
              provider: new EnvSecretProvider({ ambiente: config.ambiente }),
              obrigatorios: [REF_DA_CREDENCIAL_DO_LOTE],
            })
          ).get(REF_DA_CREDENCIAL_DO_LOTE);
    const metricasDoSms = new MetricasDoSms();
    // KAM-448: os segredos do atendimento de cada loja, para a purga (o de escrita) e para o gate da activação (o de leitura).
    const atendimento = await cofreDeEscritaDoAtendimento({
      base: new EnvSecretProvider({ ambiente: config.ambiente }),
      env: process.env,
    });
    if (atendimento === null) log.info({ outcome: "atendimento_sem_projecto" });
    const conferencia = await cofreDeConferenciaDoAtendimento({
      base: new EnvSecretProvider({ ambiente: config.ambiente }),
      env: process.env,
    });
    // KAM-531: os documentos das lojas novas. `null` sem a flag, ou com ela por configurar.
    ENTREGA.ligada = documentosLigados(process.env);
    const documentosDaLoja = await portasDosDocumentos({
      ambiente: config.ambiente,
      env: process.env,
      cofre: new EnvSecretProvider({ ambiente: config.ambiente }),
      armazenamento: () => armazenamentoDoLote({ ambiente: config.ambiente, env: process.env }),
      log,
    });
    // KAM-530: de um caso aprovado a uma loja. Sem a flag, ou com alguma coisa em falta, só conta quem espera.
    const provisionamento = await portasDoProvisionamento({
      base: new EnvSecretProvider({ ambiente: config.ambiente }),
      env: process.env,
      atendimento,
      log,
    });
    // KAM-332: o token de cada WABA pelo projecto Doppler dele (ADR-L002 §9); sem o token de leitura no
    // ambiente, o cofre do processo, como antes.
    const { cofre: cofreDosTokens } = await cofreDosTokensDoWaba({
      base: new EnvSecretProvider({ ambiente: config.ambiente }),
      env: process.env,
    });
    const { processo, app: http, interna, documentos } = await arrancar({
      // KAM-541: o número ligado a cada loja é o do dono?
      conferirNumeros: await conferenciaDosNumeros({
        lote,
        cofre: new EnvSecretProvider({ ambiente: config.ambiente }),
        cofreDosTokens,
        env: process.env,
        log,
      }),
      // KAM-550: e cada loja tem as mensagens-modelo na conta dela? `null` com o interruptor desligado.
      tratarModelos: modelosDasLojas({ lote, cofreDosTokens, env: process.env, log }),
      // KAM-543: os contactos e o histórico de quem ligou o número que já usa.
      sincronizarLojas: sincronizacaoDasLojas({ lote, cofreDosTokens, env: process.env, log }),
      // KAM-544: a loja tem como pagar à Meta? Desligado sem a `KAMBA_CARTAO_DA_META`.
      vigiarPagamentos: vigiaDosPagamentos({ lote, cofreDosTokens, env: process.env, log }),
      limitaPorEntregar: limitePorEntregarLigado(process.env),
      metricasDoSms,
      lote,
      app,
      log,
      inicioDaAmostragem: config.inicioDaAmostragem,
      ambiente: config.ambiente,
      atendimento: conferencia,
      provisionamento,
      // KAM-218: a Meta ligada, com o *token* de cada WABA lido do cofre.
      // KAM-233: o LiteLLM, o Chatwoot e os telefones da exportação.
      portasDoOffboarding: portasDoOffboarding({
        lote,
        app,
        ambiente: config.ambiente,
        env: process.env,
        atendimento,
        ...(typeof provisionamento === "string" ? {} : { chavesDoLlm: provisionamento.cofreDeChaves }),
        cofre: cofreDosTokens,
        ...(telefones === null ? {} : { telefones }),
      }),
      // KAM-098: o pacote dos dados de quem encerra a loja. Só com a flag, como a página.
      ...(saidaDaLojaLigada(process.env)
        ? { armazenamento: () => armazenamentoDoLote({ ambiente: config.ambiente, env: process.env, tempoLimiteMs: TECTO_DO_PACOTE_MS }) }
        : {}),
      // KAM-402: o painel vê os comprovativos por aqui. A flag é a do AGR, e só «ligada» a liga.
      ...(comprovativosLigados(process.env)
        ? { comprovativos: armazenamentoDoLote({ ambiente: config.ambiente, env: process.env }) }
        : {}),
      // KAM-576: a cópia dos dados que um cliente pede. A flag é a do AGR.
      ...(copiaLigada(process.env) && identidades !== null
        ? {
            copia: copiaDosDados({
              lote,
              app,
              identidades: identidades as never,
              identidade: await Identidade.arrancar({ chaves: new EnvKeyProvider({ ambiente: config.ambiente, env: process.env }), env: process.env, soLeEndpoints: true }),
            }),
          }
        : {}),
      ...(documentosDaLoja === null ? {} : { documentos: documentosDaLoja }),
      // KAM-208: a varredura da correlação entre tenants; em `prod`, trancada.
      correlacao: config.correlacao,
      ...(config.interno === null || credencialDoGuia === null
        ? {}
        : { guia: { origem: config.interno.origem, credencial: credencialDoGuia } }),
    });
    // **Espera-se pela porta aberta antes de dizer `service_started`.** O
    // `serve` devolve antes de o `listen` acabar, e uma porta ocupada chegava
    // depois como um `error` sem ouvinte — uma excepção não tratada com o
    // `service_started` já escrito (medido no gate 8 do runner). Assim é um
    // arranque recusado, com o código do sistema no registo.
    const servidor = await new Promise<ReturnType<typeof serve>>((aberto, falhou) => {
      const s = serve(
        { fetch: http.fetch, hostname: process.env.HOST?.trim() || "127.0.0.1", port: config.porta },
        () => aberto(s),
      );
      s.once("error", (erro: Error & { code?: string }) => {
        log.error({ outcome: "porta_falhou", error_code: erro.code ?? erro.name });
        falhou(erro);
      });
    });
    // KAM-239: a rota interna do guia, **noutra porta e noutro anfitrião** — o
    // do compose só a rede `app` o resolve —, e nunca na das métricas.
    const rotaInterna = config.interno;
    const servidorInterno =
      interna === null || rotaInterna === null
        ? null
        : await servirRotaInterna(interna, rotaInterna).catch((erro: Error & { code?: string }) => {
            log.error({ outcome: "porta_interna_falhou", error_code: erro.code ?? erro.name });
            throw erro;
          });
    log.info({ outcome: servidorInterno === null ? "guia_interno_desligado" : "guia_interno_ligado" });
    // E a volta do guia que saiu do `onboarding-web`: os 30 minutos e a lista.
    const pararGuia =
      processo.guia === null ? () => {} : processo.guia.ciclo.agendar(config.intervaloMs, (r) => registarVoltaDoGuia(log, r));
    const parar = processo.ciclo.agendar(config.intervaloMs, (r) => registarVolta(log, r));
    // A primeira volta já, e não daqui a um intervalo: as métricas sairiam a
    // zero durante um minuto inteiro depois de cada arranque.
    void processo.ciclo.correr().then((r) => registarVolta(log, r));
    // KAM-200: as varreduras de T&S, a primeira volta também já.
    const pararTrust = processo.cicloDoTrust.agendar(config.intervaloDoTrustMs, (r) => registarVoltaDoTrust(log, r));
    void processo.cicloDoTrust.correr().then((r) => registarVoltaDoTrust(log, r));
    // KAM-661: uma conta que muda sem prova não espera pela hora da volta grande.
    const pararContas = processo.cicloDoTrust.agendarContas(config.intervaloMs, (r) => registarVoltaDoTrust(log, r));
    // KAM-203: a volta diária da confiança — a primeira já, para que um tenant
    // aprovado durante uma paragem não espere um dia pelo nível 0 — e a
    // varredura das descidas, ao ritmo do ciclo da fila. Uma volta que nem
    // chegou a listar os tenants diz-se pelo nome, e a seguinte corre.
    const falhouAConfianca = (): void =>
      log.error({ outcome: "confianca_volta_falhou", error_code: "confianca_volta_falhou" });
    const pararDiaria = processo.cicloDaConfianca.agendar(
      "correr",
      INTERVALO_DA_CONFIANCA_POR_OMISSAO_MS,
      (r) => registarVoltaDaConfianca(log, "diaria", r),
      falhouAConfianca,
    );
    void processo.cicloDaConfianca.correr().then((r) => registarVoltaDaConfianca(log, "diaria", r), falhouAConfianca);
    const pararDescidas = processo.cicloDaConfianca.agendar(
      "descer",
      config.intervaloMs,
      (r) => registarVoltaDaConfianca(log, "descida", r),
      falhouAConfianca,
    );
    // KAM-210: as fases do off-boarding deste lado, e as métricas das sete.
    // KAM-098: a seguir a cada volta, os certificados por mandar. Só com a flag e o endereço de quem tem a caixa.
    const web = (process.env[VARIAVEL_DO_WEB] ?? "").trim();
    const certificados =
      saidaDaLojaLigada(process.env) && web !== "" && credencialDoGuia !== null
        ? { lote, app: app as never, mandar: certificadoPeloWeb({ base: web, credencial: credencialDoGuia }), log }
        : null;
    const depoisDoOffboarding = (r: ResultadoDoCicloDoOffboarding): void => {
      registarVoltaDoOffboarding(log, r);
      if (certificados !== null) void entregarCertificados(certificados);
    };
    const pararOffboarding = processo.cicloDoOffboarding.agendar(config.intervaloDoOffboardingMs, depoisDoOffboarding);
    void processo.cicloDoOffboarding.correr().then(depoisDoOffboarding);
    // KAM-202: a activação dos casos — o catálogo mínimo, o teste e o `activar` —,
    // ao ritmo do ciclo da fila, que é o da janela do teste.
    const pararActivacao = processo.cicloDaActivacao.agendar(config.intervaloMs, (r) =>
      registarVoltaDaActivacao(log, r),
    );
    void processo.cicloDaActivacao.correr().then((r) => registarVoltaDaActivacao(log, r));
    // KAM-530: uma volta por minuto. A primeira já, para apanhar os casos aprovados durante uma paragem.
    const pararProvisionamento = processo.cicloDoProvisionamento.agendar(config.intervaloMs, (r) =>
      registarVoltaDoProvisionamento(log, r),
    );
    void processo.cicloDoProvisionamento.correr().then((r) => registarVoltaDoProvisionamento(log, r));
    // KAM-325: o `restrito` dos canais projectado no tenant, ao ritmo da fila.
    // Uma volta de cada vez, como os outros ciclos: a seguinte não disputa o conjunto com ela.
    let projeccaoEmCurso: Promise<void> | null = null;
    const projectar = (): void => {
      projeccaoEmCurso ??= voltaDaProjeccao(lote, log).finally(() => (projeccaoEmCurso = null));
    };
    const pararProjeccao = setInterval(projectar, config.intervaloMs);
    pararProjeccao.unref();
    projectar();
    // KAM-433: o dono e a segunda pessoa que confirmam pagamentos. Uma volta de cada vez, e só com a
    // flag da página: sem ela, em produção, ninguém passa a confirmar.
    let registoEmCurso: Promise<void> | null = null;
    const registarSegundas = (): void => {
      if (process.env["COM_SEGUNDA_PESSOA"]?.trim() !== "1") return;
      registoEmCurso ??= voltaDoRegisto(lote, log).finally(() => (registoEmCurso = null));
    };
    const pararRegisto = setInterval(registarSegundas, config.intervaloMs);
    pararRegisto.unref();
    registarSegundas();
    // KAM-433: o pagamento retido mais antigo, para o alerta. Sem flag: os limites retêm em qualquer ambiente.
    // KAM-495: e a loja com as confirmações paradas há mais tempo, pela mesma volta.
    // KAM-546: e os textos dos contratos desta imagem, para uma pessoa os publicar, até conseguir uma vez.
    let contratosPropostos = false;
    const lerAEspera = (): void => {
      if (!contratosPropostos) void proporContratos(lote, log).then((feito) => (contratosPropostos = feito));
      void RETIDOS.ler(lote, log);
      void SUSPENSAS.ler(lote, log);
      void NUMERO_POR_CONFIRMAR.ler(lote, log);
      void NUMERO_POR_REGISTAR.ler(lote, log);
      void PAGAMENTO_POR_FECHAR.ler(lote, log);
      void SINCRONIZACAO_POR_PEDIR.ler(lote, log);
      void SINCRONIZACAO_POR_ACABAR.ler(lote, log);
      void ACTIVACAO_PARADA.ler(lote, log);
      void MODELO_POR_APROVAR.ler(lote, log);
      void MODELOS_PARADOS.ler(lote, log);
      // KAM-582: os meses seguintes das tabelas partidas, e a partição por omissão.
      void PARTICOES.ler(lote, log);
      // KAM-606: a fotografia que um dono tirou há mais tempo e cujo ficheiro ainda não se apagou.
      void FOTOGRAFIAS_POR_APAGAR.ler(lote, log);
      // KAM-533: as anomalias que ninguém viu, e se as tarefas que as procuram correm.
      for (const metrica of PAGAMENTOS) void metrica.ler(lote, log);
      // KAM-044: as encomendas que não batem com o stock, e que a reconciliação não conseguiu corrigir.
      void DIVERGENCIAS_ABERTAS.ler(lote, log);
      // KAM-651: as leituras da página dos gestores passam para a cadeia de auditoria.
      void encadearLeituras(lote, log);
    };
    const pararRetidos = setInterval(lerAEspera, config.intervaloMs);
    pararRetidos.unref();
    lerAEspera();
    const pararDocumentos = documentos === null ? () => {} : documentos.ciclo.agendar(config.intervaloMs);
    // KAM-499: os conteúdos por ler na política corrente. Uma leitura de cada vez: percorre o catálogo.
    let releituraEmCurso: Promise<void> | null = null;
    const lerAReleitura = (): void => {
      releituraEmCurso ??= (async () => {
        for (const metrica of RELEITURA) await metrica.ler(lote, log);
      })().finally(() => (releituraEmCurso = null));
    };
    const pararReleitura = setInterval(lerAReleitura, INTERVALO_DA_RELEITURA_MS);
    pararReleitura.unref();
    lerAReleitura();
    // KAM-571: as lojas que estão a acabar o tecto de gasto do modelo.
    const orcamentos = leitorDosOrcamentos({ cofre: new EnvSecretProvider({ ambiente: config.ambiente }), env: process.env });
    let orcamentosEmCurso: Promise<void> | null = null;
    const lerOrcamentos = (): void => {
      orcamentosEmCurso ??= ORCAMENTOS.ler(orcamentos, log).finally(() => (orcamentosEmCurso = null));
    };
    setInterval(lerOrcamentos, INTERVALO_DOS_ORCAMENTOS_MS).unref();
    lerOrcamentos();
    // KAM-514: as credenciais do cofre que nada na base aponta. Uma volta de cada vez; por omissão só conta.
    const semDono = await semDonoDoCofre({ lote, ambiente: config.ambiente, env: process.env, log });
    let semDonoEmCurso: Promise<void> | null = null;
    const procurarSemDono = (): void => {
      semDonoEmCurso ??= (semDono === null ? SEM_DONO.semLeitura(lote, log) : SEM_DONO.volta(semDono, log)).finally(
        () => (semDonoEmCurso = null),
      );
    };
    const pararSemDono = setInterval(procurarSemDono, INTERVALO_DO_SEM_DONO_MS);
    pararSemDono.unref();
    procurarSemDono();
    // KAM-537: as chaves, as contas e os segredos que não são de loja nenhuma. Uma vez por noite, e só conta.
    const fontesDosOrfaos = typeof provisionamento === "string" ? null : provisionamento.fontesDosOrfaos;
    let orfaosEmCurso: Promise<void> | null = null;
    const procurarOrfaosDaNoite = (): void => {
      if (provisionamento !== "desligado") orfaosEmCurso ??= ORFAOS.volta(lote, fontesDosOrfaos, log).finally(() => (orfaosEmCurso = null));
    };
    const pararOrfaos = setInterval(procurarOrfaosDaNoite, INTERVALO_DOS_ORFAOS_MS);
    pararOrfaos.unref();
    procurarOrfaosDaNoite();
    // KAM-564: as conversas do Chatwoot paradas há mais de 90 dias. Uma volta de cada vez; desligada por omissão.
    const conversas = await conversasDoAtendimento({
      lote,
      base: new EnvSecretProvider({ ambiente: config.ambiente }),
      env: process.env,
      log,
    });
    let conversasEmCurso: Promise<void> | null = null;
    const purgarConversas = (): void => {
      if (conversas !== null) conversasEmCurso ??= CONVERSAS_DO_ATENDIMENTO.voltaComEspera(conversas, log).finally(() => (conversasEmCurso = null));
    };
    const pararConversas = setInterval(purgarConversas, INTERVALO_DA_PURGA_DO_CHATWOOT_MS);
    pararConversas.unref();
    purgarConversas();
    // KAM-576: os pedidos de apagamento dos clientes. Uma volta de cada vez; desligada por omissão, e então só os conta.
    const apagamentos = await portasDosApagamentos({
      lote,
      app,
      identidades: identidades as never,
      base: new EnvSecretProvider({ ambiente: config.ambiente }),
      armazenamento: () => armazenamentoDoLote({ ambiente: config.ambiente, env: process.env }),
      ambiente: config.ambiente,
      env: process.env,
      log,
    });
    let apagamentosEmCurso: Promise<void> | null = null;
    const aplicarApagamentos = (): void => {
      apagamentosEmCurso ??= APAGAMENTOS.volta(apagamentos, lote, log).finally(() => (apagamentosEmCurso = null));
    };
    const pararApagamentos = setInterval(aplicarApagamentos, INTERVALO_DOS_APAGAMENTOS_MS);
    pararApagamentos.unref();
    aplicarApagamentos();
    // KAM-606: os ficheiros das fotografias que os donos tiraram. Uma volta de cada vez.
    let fotografiasEmCurso: Promise<void> | null = null;
    let ultimaCompleta = Number.NEGATIVE_INFINITY;
    const tirarFicheiros = (): void => {
      if (fotografiasEmCurso !== null) return;
      const todas = performance.now() - ultimaCompleta >= INTERVALO_DA_VOLTA_COMPLETA_MS;
      if (todas) ultimaCompleta = performance.now();
      const armazenamento = () => armazenamentoDoLote({ ambiente: config.ambiente, env: process.env });
      fotografiasEmCurso = apagarFotografias(lote, armazenamento, log, todas).finally(() => (fotografiasEmCurso = null));
    };
    const pararFotografias = setInterval(tirarFicheiros, INTERVALO_DAS_FOTOGRAFIAS_MS);
    pararFotografias.unref();
    tirarFicheiros();
    // KAM-327: o `sem_humano_24h` da máquina de modos, uma volta de cada vez.
    // Idempotente pelo predicado: uma volta a mais pausa zero. KAM-343: de 15 em
    // 15 min (decisão 4A do fundador), e cada conversa pausada vai ao HND pela
    // fila `hnd-espelho` (uma volta das passagens por concluir, logo a seguir), que
    // fecha a passagem e manda as alternativas.
    const maquina = maquinaDoLote(app);
    const { criarFilaDoEspelho } = await import("@kamba/core-ts/hnd");
    const filaDoEspelho = criarFilaDoEspelho(config.urlDaFila);
    const enfileirar = (jobId: string, carga: Readonly<Record<string, unknown>>) => filaDoEspelho.enfileirar(jobId, carga);
    let modosEmCurso: Promise<void> | null = null;
    const pausar = (): void => {
      modosEmCurso ??= voltaDosModos(lote, maquina, log)
        .then(() => voltaDasPassagensDoLote(lote, app, enfileirar, log))
        .finally(() => (modosEmCurso = null));
    };
    const pararModos = setInterval(pausar, INTERVALO_DAS_24H_MS);
    pararModos.unref();
    pausar();
    // KAM-483: o SMS ao dono com o que o WhatsApp não deixou entregar, ao ritmo da fila. Uma volta
    // de cada vez, como as outras.
    const sms = await smsAoDono({ lote, app, ambiente: config.ambiente, env: process.env, metricas: metricasDoSms, log });
    let smsEmCurso: Promise<void> | null = null;
    const avisarPorSms = (): void => {
      if (sms !== null) smsEmCurso ??= voltaDoSms(sms, log).finally(() => (smsEmCurso = null));
    };
    const pararSms = setInterval(avisarPorSms, config.intervaloMs);
    pararSms.unref();
    avisarPorSms();
    // KAM-534: a mensalidade. Desligada por omissão, e então nem as séries dela se servem.
    const pararMensalidade = ligarRegua({ lote, sms, env: process.env, log });
    // E o consumidor dos sete tipos de evento de T&S, como `kamba_app`. O
    // `bullmq` carrega-se aqui, com a porta já aberta (ver o `consumidorDoTrust`).
    const { criarTrabalhadores } = await import("@kamba/core-ts/eventos/trabalhador_bullmq");
    const consumo = consumidorDoTrust({
      urlDaApp: config.urlDaApp,
      urlDaFila: config.urlDaFila,
      metricasDoTrust: processo.metricasDoTrust,
      recalculo: processo.recalculo,
      log,
      criar: criarTrabalhadores,
    });
    // KAM-224: a resposta do AGR de canal `painel`, pelo mesmo barramento.
    const painel = consumidorDoPainel({
      urlDaApp: config.urlDaApp,
      urlDaFila: config.urlDaFila,
      log,
      criar: criarTrabalhadores,
    });
    arrancou = true;
    log.info({ outcome: "service_started" });
    await new Promise<void>((resolver) => {
      for (const sinal of ["SIGTERM", "SIGINT"] as const) process.once(sinal, () => resolver());
    });
    log.info({ outcome: "service_stopping" });
    parar();
    pararGuia();
    servidorInterno?.close();
    pararTrust();
    pararContas();
    pararDiaria();
    pararDescidas();
    pararOffboarding();
    pararActivacao();
    pararProvisionamento();
    clearInterval(pararProjeccao);
    clearInterval(pararRegisto);
    clearInterval(pararRetidos);
    pararDocumentos();
    clearInterval(pararModos);
    clearInterval(pararSms);
    clearInterval(pararSemDono);
    clearInterval(pararOrfaos);
    clearInterval(pararConversas);
    clearInterval(pararApagamentos);
    clearInterval(pararFotografias);
    // Os *workers* e as ligações deles — **com tecto**: com a fila
    // em baixo, fechar um *worker* espera por uma ligação que não vem, e um
    // `SIGTERM` que pendura é um contentor que o orquestrador mata à força.
    await Promise.race([
      Promise.all([
        consumo.fechar().catch(() => {}),
        painel.fechar().catch(() => {}),
        filaDoEspelho.fechar().catch(() => {}),
        processo.cicloDoProvisionamento.parar(),
        pararMensalidade?.(),
      ]),
      new Promise<void>((pronto) => setTimeout(pronto, 10_000).unref()),
    ]);
    servidor.close();
  } finally {
    await Promise.allSettled([lote.end(), app.end(), ...(identidades === null ? [] : [identidades.end()])]);
    // Só quem arrancou pára: um arranque recusado diz-se pelo `arranque_falhou`.
    if (arrancou) log.info({ outcome: "service_stopped" });
  }
}

// `import.meta.main` (Node 24): o módulo também é importado pelos testes, e
// então não arranca nada.
if (import.meta.main) {
  principal()
    .catch((erro: unknown) => {
      log.excepcao(erro, "arranque_falhou");
      process.exitCode = 1;
    })
    // **Sai, e não espera que o *event loop* esvazie** (KAM-200): com a fila em
    // baixo, as tentativas de religação do `ioredis` dos *workers* que não
    // fecharam a tempo mantinham o processo vivo depois do `service_stopped`, e
    // um `SIGTERM` que não termina é um contentor morto à força. O código de
    // saída é o que ficou no `exitCode`.
    .finally(() => process.exit());
}
