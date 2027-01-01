/**
 * Arranque do onboarding-web.
 *
 * Escuta em `127.0.0.1` por omissão. Dentro de um contentor é preciso escutar em
 * `0.0.0.0` para que a rede do compose chegue ao processo, e é por isso que o
 * `Dockerfile` define `HOST=0.0.0.0` — mas nunca o faz o código por si, para que
 * correr o serviço à mão na máquina de alguém não abra uma porta na rede local
 * (`specs/01` §6, princípio 7, e o DoD do KAM-001: nada além de localhost).
 *
 * ## Em `prod` corre sobre a base, e só sobre ela (KAM-236) — e ainda recusa pelo SMS
 *
 * Até ao KAM-236 este processo **recusava** `prod`: o caso, o desafio do OTP,
 * os contadores do anti-abuso e as sessões revogadas do painel viviam em
 * memória, e um reinício perdia-os — um dono que preencheu o formulário e
 * voltou dois minutos depois encontrava o caso desaparecido, e o `nif_hmac` que
 * devia bloquear o duplicado desaparecia com ele.
 *
 * Agora vivem na base (revisão `0084`), pela ligação **`kamba_app`**
 * (`ONBOARDING_APP_DB_URL`), e em `prod` essa ligação é **obrigatória**: sem
 * ela o arranque recusa (`BaseEmFaltaEmProducaoError`), em vez de servir o
 * registo sobre memória. As buscas do registo que atravessam tenants passam
 * pelas funções `SECURITY DEFINER` da `0084`, que só devolvem o caso e o tenant
 * (decisão do fundador de 2026-11-21, D1-A); o resto lê-se pela RLS do tenant
 * do caso. Os contadores e as revogações são tabelas (D3-A), e a
 * `Idempotency-Key` do `PATCH /painel/produtos/:id` também (KAM-240), num *pool*
 * só seu (`IdempotenciaNaBase`).
 *
 * **O guia do ES corre sobre a base e sobre o lote** (KAM-239). O estado dele
 * vive na `onboarding_guia` (revisão do guia na base), pela mesma ligação
 * `kamba_app`. A reserva da lista de espera, as quatro da lista, os dois *gates* e
 * a abertura na fila de revisão correm como `kamba_batch` **no processo de lote**,
 * que este processo chama pela rota interna dele (`ONBOARDING_LOTE_INTERNO_URL`,
 * com a credencial `onboarding_lote_token`; decisão do fundador de 2026-11-22,
 * A). Este processo continua sem ligação `kamba_batch` (D2-A do KAM-236). A volta
 * dos 30 minutos e a da lista também passaram ao lote. Em `prod`, com o guia
 * configurado e sem a rota interna, o arranque recusa (`LoteEmFaltaEmProducaoError`).
 *
 * **Em `prod` o SMS escolhe-se** na `KAMBA_SMS_ENVIO` (KAM-574): sem escolha o
 * arranque recusa; `desligado` arranca, e quem pede um código lê que agora não é
 * possível; `ligado` pede a chave e a autorização, e ligá-lo é ordem do fundador.
 * O falso nunca entra em `prod` (C1, no bloco do KAM-236).
 *
 * Em `dev` e `staging` sem a ligação, arranca sobre memória, e é o que torna o
 * fluxo exercitável ponta a ponta com o `FakeSmsProvider` (critério 8 do
 * KAM-116). Com a ligação, usa a base como em `prod`.
 *
 * ## O que ele lê do cofre, e o que faz se não estiver lá
 *
 * Os dois segredos do `inscricao/refs.ts`, com anel. São **obrigatórios**: sem
 * eles não há como assinar um convite nem cunhar um `nif_hmac`, e um serviço de
 * registo sem isso não serve pedidos — que é exactamente a regra 1 do
 * `Secrets.arrancar`.
 */

import { randomUUID } from "node:crypto";

import { serve } from "@hono/node-server";
import pg from "pg";
import { LIMITES_DA_CHAVE_DO_PEDIDO, LIMITES_DE_UM_PEDIDO, pararSemCortar, port, vigiarConjunto } from "@kamba/core-ts";
import type { GateDeGoLive } from "@kamba/core-ts/activacao";
import {
  avisosPorSmsLigados,
  cifraDoContacto,
  codigoPorEmailLigado,
  SemFornecedorDeEmailError,
  ContactoPorSms,
  correioDoCodigo,
  EmailDoDono,
  mensagemDaLigacao,
} from "@kamba/core-ts/avisos";
import { origemDasPaginas } from "@kamba/core-ts/resposta";
import type { OpcoesDaSaida } from "./painel/encerramento.ts";
import { definicoesLigadas } from "@kamba/core-ts/definicoes";
import {
  assistenteNoPainelLigado,
  ConversaDoDono,
  conversaPeloPool,
  FotoDoDono,
  invocadorPorHttp,
  recepcaoDoPainel,
  trocaPeloPool,
  RecuperacaoDoDono,
  type TrocaDeTelefone,
  recuperacoesNaBase,
  type DestinoDoAviso,
  type MomentoDoAviso,
  completarTroca,
} from "@kamba/core-ts/dono";
import { EnvKeyProvider, Identidade } from "@kamba/core-ts/identity";
import { AvisosDaListaEmMemoria, ListaDeEspera, ListaEmMemoria, MetricasDaLista } from "@kamba/core-ts/capacidade";
import {
  GatesEmMemoria,
  GuiaEmMemoria,
  PassoGuiado,
  RevisaoEmMemoria,
  guiaNaBase,
  type RepositorioDoGuia,
  quemConfirmaOCartao,
} from "@kamba/core-ts/guia";
import {
  Actividade,
  AntiAbuso,
  CasosEmMemoria,
  ContadoresEmMemoria,
  Otp,
  OtpEmMemoria,
  OtpPorSmsLocal,
  REFERENCIAS,
  REF_KEK_DO_TELEFONE,
  Registo,
  anelDaAssinatura,
  anelDoPepper,
  anelDosDados,
  avisoEnviadoNaBase,
  casosNaBase,
  cifraDoCaso,
  contadoresNaBase,
  lerAnelDoTelefone,
  otpNaBase,
  registoDaLoja,
  type Contadores,
  type Telefone,
  type RepositorioDeCasos,
  type RepositorioDeOtp,
} from "@kamba/core-ts/inscricao";
import { instalar } from "@kamba/core-ts/logger";
import { versaoDaGraph } from "@kamba/core-ts/onboarding";
import { mensalidadeLigada } from "@kamba/core-ts/pagamentos";
import { ArranqueAbortadoError, EnvSecretProvider, Secrets, isAmbiente } from "@kamba/core-ts/secrets";
import {
  criarStorageS3,
  lerConfig as lerConfigDoStorage,
  type StorageConfig,
  type StorageProvider,
} from "@kamba/core-ts/storage";
import {
  FakeSmsProvider,
  cunharDestino,
  envioEmProducao,
  fornecedorDeSms,
  REF_PEPPER as REF_PEPPER_DO_SMS,
  anelDoPepper as anelDoPepperDoSms,
} from "@kamba/core-ts/sms";

import { createApp } from "./app.ts";
import { exigirComunicacaoLimpa } from "./comunicacao.ts";
import type { OpcoesDoGuia } from "./guia.ts";
import { contratosLigados } from "./contratos/configuracao.ts";
import type { OpcoesDaRecuperacao } from "./recuperar/rotas.ts";
import type { OpcoesDosContratosDoDono } from "./contratos/rotas.ts";
import { ContratosDoDono } from "./contratos/servico.ts";
import { ClienteDosDocumentos } from "./documentos/cliente.ts";
import type { OpcoesDaCopia } from "./copia/rotas.ts";
import type { OpcoesDosDocumentosDoDono } from "./documentos/rotas.ts";
import { documentosLigados, entregaFechada } from "./lote/documentos/configuracao.ts";
import { ClienteDoLote, portasDoGuia } from "./guia_pelo_lote.ts";
import { REF_DA_CREDENCIAL_DO_LOTE } from "./lote/interno.ts";
import { comCausa } from "./causa.ts";
import { LigadorPorHttp, REF_DA_CREDENCIAL_DOS_CANAIS } from "./ligador.ts";
import { CanalPeloCom } from "./painel/canal.ts";
import { ComercioPorHttp } from "./painel/comercio.ts";
import type {
  EncerramentoDoPainel,
  OpcoesDaConversa,
  OpcoesDaFoto,
  OpcoesDaTroca,
  OpcoesDoPainel,
  TesteDoPainel,
} from "./painel/rotas.ts";
import { PortaSemAdaptadorError, ProvasNaBase, VALIDADE_DA_LIGACAO_MIN, VARIAVEL_DA_SAIDA, saidaDaLojaLigada } from "@kamba/core-ts/offboarding";
import { IdempotenciaNaBase } from "./painel/idempotencia_sql.ts";
import { AvisosAoDonoNaBase } from "./painel/avisos_ao_dono.ts";
import { LimitacaoNaBase } from "./painel/limitacao.ts";
import { MensalidadeNaBase } from "./painel/mensalidade.ts";
import type { OpcoesDosAvisosPorSms } from "./painel/avisos_sms.ts";
import type { OpcoesDoEmailDeEntrada } from "./painel/email_de_entrada.ts";
import { CancelamentosNaBase } from "./painel/cancelamento.ts";
import { RevogacoesNaBase } from "./painel/revogacoes_sql.ts";
import { indicadoresLigados } from "./painel/indicadores.ts";
import { fotografiaPeloAgr } from "./painel/fotografia.ts";
import { pagamentoPeloAgr } from "./painel/pagamento.ts";
import { socialPeloAgr } from "./painel/social.ts";
import { ComprovativosNaBase } from "./painel/comprovativos.ts";
import { contaBancariaPeloPool, type ContaBancariaDoPainel } from "./painel/conta_bancaria.ts";
import { comprovativosLigados } from "./lote/comprovativo.ts";
import { copiaLigada } from "./copia/contrato.ts";
import { segundaPessoaPeloPool, type SegundaPessoaDoPainel } from "./painel/segunda_pessoa.ts";
import { RevogacoesEmMemoria, type Revogacoes } from "./painel/sessao.ts";
import { goLiveDoPainel, testeDaActivacao } from "./painel/teste.ts";
import { precoMaximoKz } from "./painel/validacao.ts";
import { DEFAULT_PORT, SERVICE } from "./meta.ts";
import { paginaDeRegisto } from "./pagina.ts";

// Antes de tudo o resto: a partir daqui, um erro por tratar sai como uma linha
// sem conteúdo, e não como a pilha com a mensagem no `stderr` (KAM-068).
const log = instalar(SERVICE);

/** As chamadas aos outros serviços, com a causa de cada falha no registo (KAM-628). */
const aoCom = comCausa("com", log);
const aoAgr = comCausa("agr", log);
const aoLote = comCausa("lote", log);
const aoGwy = comCausa("gwy", log);

const VARIAVEL_DO_AMBIENTE = "KAMBA_AMBIENTE";

/**
 * A ligação à base do `kamba_identity` (KAM-217). **Opcional, como a do COM**:
 * sem ela, as duas rotas da troca de telefone respondem 503 e o resto do painel
 * serve igual. Com ela, a troca monta sobre os adaptadores do KAM-211, e as duas
 * chaves do contacto passam a obrigatórias no arranque (ver `obrigatorios`).
 */
const VARIAVEL_DA_IDENTIDADE = "ONBOARDING_IDENTITY_DB_URL";
const URL_DA_IDENTIDADE = (process.env[VARIAVEL_DA_IDENTIDADE] ?? "").trim();

/**
 * As chaves do contacto que o `resolveContact` usa: o *pepper* do HMAC e a KEK
 * das DEK. **Obrigatórias só com a troca ligada**, e verificadas no arranque:
 * o `Identidade.arrancar` confere o `KAMBA_ENV` e não lê chave nenhuma, pelo que
 * sem isto o processo subia e o primeiro dono a acertar o código gastava-o e
 * recebia um 500 (achado 5 da revisão adversarial do KAM-217).
 */
const CHAVES_DA_TROCA = ["pepper_contact_hmac", "kek_contact_dek"] as const;

/**
 * A conversa do dono com o Assistente (KAM-223): a ligação `kamba_app` e o AGR.
 * **Opcionais, e só as duas juntas a montam**: sem elas, as duas rotas da
 * conversa respondem 503 e o resto do painel serve igual. Com elas, a
 * credencial `agr_painel_token` é obrigatória no arranque.
 *
 * A ligação é a segunda deste processo, e é de outro papel: o `kamba_identity`
 * não lê `tenants` nem `tenant_channels` (invariante do KAM-008), e a conversa
 * precisa do `owner_contact_id` e do canal (decisão 1 do fundador, bloco do
 * KAM-217).
 */
const VARIAVEL_DA_APP = "ONBOARDING_APP_DB_URL";
const URL_DA_APP = (process.env[VARIAVEL_DA_APP] ?? "").trim();
const URL_DO_AGR = (process.env["KAMBA_AGR_URL"] ?? "").trim();

/**
 * O COM interno do painel (KAM-099). **Sem ele o painel não monta**, e com ele
 * nem a troca nem a conversa: as chaves que só elas usam não se exigem no
 * arranque. Até ao KAM-223 a troca exigia as chaves do contacto com a cadeia do
 * `kamba_identity` só, e em `dev` a cadeia está sempre definida — pelo que o
 * serviço do compose não subia sem uma KEK que nenhuma rota montada usava.
 */
const URL_DO_COM = (process.env["ONBOARDING_COM_INTERNO_URL"] ?? "").trim();
const TROCA_MONTA = URL_DO_COM !== "" && URL_DA_IDENTIDADE !== "";
const CONVERSA_MONTA = URL_DO_COM !== "" && URL_DA_APP !== "" && URL_DO_AGR !== "";

/**
 * A credencial **do painel** no AGR, e não a do *shim*: quem tem o
 * `agr_internal_token` corre o turno de qualquer contacto, e o AGR só aceita
 * esta num turno do dono com `message_id`. Uma credencial por chamador.
 */
const SEGREDO_DO_AGR = "agr_painel_token";
const VARIAVEL_DOS_PROXIES = "ONBOARDING_PROXIES_DE_CONFIANCA";

/**
 * As duas chaves **do painel** no STO, para a foto do dono (KAM-243, KAM-252).
 * Em `staging` e `prod` o processo **não arranca** sem elas nem sem a
 * configuração do STO (`KAMBA_STORAGE_*`); em `dev`, sem elas, a foto fica
 * desligada (503) e o arranque di-lo numa linha.
 *
 * **Não são o par do `StorageProvider`** (decisão do fundador de 2026-12-05,
 * opção A). O servidor só deixa esta identidade fazer `s3:PutObject` numa
 * chave com a forma `t/{tenant}/media_imagem/{aaaa}/{mm}/{uuid}` (os segmentos
 * e os comprimentos dela): ler, listar e apagar, em qualquer tenant e em
 * qualquer classe, recusa-o o servidor, e não só a porta
 * (`docs/evidencia/KAM-252.md`). O resto que o fundador aceitou está no registo
 * interno (L-45), com o credor KAM-304.
 */
const SEGREDOS_DO_STO = ["storage_painel_access_key_id", "storage_painel_secret_access_key"] as const;

/**
 * As quatro variáveis do passo guiado do ES (KAM-093). **Nenhuma é segredo**: o
 * `appId` e o `config_id` são identificadores públicos que a página entrega ao
 * SDK da Meta, a origem é o endereço público deste serviço, e o GWY interno é
 * um endereço da rede do compose.
 */
const VARIAVEIS_DO_GUIA = {
  appId: "KAMBA_META_APP_ID",
  configId: "KAMBA_META_ES_CONFIG_ID",
  origem: "ONBOARDING_ORIGEM",
  gwy: "ONBOARDING_GWY_INTERNO_URL",
} as const;

/** O guia monta-se? Só com as quatro, e com o interruptor que também liga o `gwy-canais` (KAM-592). */
const LIGAR_NUMERO = process.env["KAMBA_LIGAR_NUMERO"]?.trim() === "ligada";
const GUIA_MONTA = LIGAR_NUMERO && Object.values(VARIAVEIS_DO_GUIA).every((nome) => (process.env[nome] ?? "").trim() !== "");

/**
 * A rota interna do processo de lote (KAM-239): a lista, os *gates* e a fila do
 * guia, como `kamba_batch`. **Opcional fora de `prod`**: sem ela, o guia corre
 * sobre os duplos em memória, como antes. Com ela, o estado do guia vai para a
 * base, e a credencial do lote passa a obrigatória no arranque.
 */
const VARIAVEL_DO_LOTE = "ONBOARDING_LOTE_INTERNO_URL";
const URL_DO_LOTE = (process.env[VARIAVEL_DO_LOTE] ?? "").trim().replace(/\/+$/, "");
const GUIA_PELO_LOTE = URL_DO_LOTE !== "";

/**
 * A KEK do NIF e do e-mail do caso (`nif_enc`, `email_enc`). Ver o
 * `@kamba/core-ts/inscricao` (`dados_do_caso.ts`).
 */
const REF_KEK_DOS_DADOS = "kek_dados_do_caso";

/** As duas KEK do caso, obrigatórias quando o registo corre sobre a base. */
const CHAVES_DO_CASO = [REF_KEK_DO_TELEFONE, REF_KEK_DOS_DADOS] as const;

/**
 * Quantas ligações do `kamba_app` o registo, o OTP, os contadores e as
 * revogações abrem, no máximo. ***Proposta***: cada operação usa uma, por
 * pouco tempo, e o tráfego do Piloto é de dezenas de registos por dia.
 * Calibra-se com a carga real (KAM-084).
 */
const LIGACOES_DA_INSCRICAO = 6;

/**
 * Quantas ligações do `kamba_app` a idempotência do painel abre, no máximo
 * (KAM-240). **À parte da inscrição**: cada uma fica presa durante o PATCH ao
 * COM, que lê as revogações pelo *pool* da inscrição (ver `IdempotenciaNaBase`).
 * ***Proposta***: quatro PATCH em curso ao mesmo tempo; o quinto espera pela
 * ligação até ao `connectionTimeoutMillis`. Calibra-se com a carga real (KAM-084).
 */
const LIGACOES_DA_IDEMPOTENCIA = 4;

/** Levantado em `prod` sem a ligação da aplicação. Ver a nota do módulo. */
export class BaseEmFaltaEmProducaoError extends Error {
  override readonly name = "BaseEmFaltaEmProducaoError";

  constructor() {
    super(
      `o onboarding-web nao arranca em prod sem a ${VARIAVEL_DA_APP}: o registo, o OTP, os ` +
        "contadores e as revogacoes do painel vivem na base, e em memoria perdiam-se no reinicio",
    );
  }
}

function exigir(nome: string): string {
  const valor = process.env[nome];
  if (valor === undefined || valor.trim() === "") {
    throw new Error(`falta a variavel de ambiente ${nome}`);
  }
  return valor;
}

/** O ambiente do cofre. Sem omissão silenciosa para `dev`: ver `secrets/port.ts`. */
function ambiente(): "dev" | "staging" | "prod" {
  const bruto = exigir(VARIAVEL_DO_AMBIENTE).trim();
  if (!isAmbiente(bruto)) throw new Error(`${VARIAVEL_DO_AMBIENTE} invalida`);
  return bruto;
}

/**
 * Quantos *proxies* de confiança há à frente. **Zero por omissão.**
 *
 * Ver a nota do `./rotas.ts`: ler o `X-Forwarded-For` sem saber quantos saltos
 * de confiança existem é deixar o atacante escolher o seu próprio balde de
 * limite. A omissão é a leitura segura, e quem põe o serviço atrás de um
 * balanceador declara o número.
 */
function proxiesDeConfianca(): number {
  const bruto = (process.env[VARIAVEL_DOS_PROXIES] ?? "").trim();
  if (bruto === "") return 0;
  const valor = Number(bruto);
  if (!Number.isInteger(valor) || valor < 0 || valor > 8) {
    throw new Error(`${VARIAVEL_DOS_PROXIES} invalida`);
  }
  return valor;
}

const env = ambiente();
/** O registo corre sobre a base: sempre em `prod`, e em `dev` e `staging` com a ligação. */
const NA_BASE = URL_DA_APP !== "";
if (env === "prod" && !NA_BASE) throw new BaseEmFaltaEmProducaoError();
// O guia pelo lote tem o estado na base: sem a ligação da aplicação, não há onde.
if (GUIA_PELO_LOTE && !NA_BASE) {
  throw new Error(`a ${VARIAVEL_DO_LOTE} pede a ${VARIAVEL_DA_APP}: o estado do guia vive na base`);
}
// Em `prod`, o SMS escolhe-se por configuração; sem escolha não se arranca (KAM-574).
if (env === "prod") envioEmProducao(process.env);

/** O STO é obrigatório fora de `dev` (KAM-243). Ver `SEGREDOS_DO_STO`. */
const STO_OBRIGATORIO = env !== "dev";

const provider = new EnvSecretProvider({ ambiente: env });
const secrets = await Secrets.arrancar({
  servico: SERVICE,
  provider,
  // Os dois da inscricao **e** o *pepper* do destino do SMS: este processo e o
  // que liga a porta do KAM-116 ao `OtpProvider` (`sms_local`), e sem o *pepper*
  // nao ha como cunhar um `Destino` — isto e, nao ha OTP. O inventario declara-o
  // com `obrigatorio_em: []` porque nenhum **outro** servico o pede; a lista de
  // arranque de quem o usa e que o torna obrigatorio aqui.
  obrigatorios: [
    ...REFERENCIAS,
    REF_PEPPER_DO_SMS,
    ...(TROCA_MONTA ? CHAVES_DA_TROCA : []),
    ...(CONVERSA_MONTA ? [SEGREDO_DO_AGR] : []),
    ...(NA_BASE ? CHAVES_DO_CASO : []),
    ...(GUIA_PELO_LOTE ? [REF_DA_CREDENCIAL_DO_LOTE] : []),
    // A credencial da rota que liga o número (KAM-443): sem ela, o guia abria e nenhuma ligação passava.
    ...(GUIA_MONTA ? [REF_DA_CREDENCIAL_DOS_CANAIS] : []),
    ...(STO_OBRIGATORIO ? SEGREDOS_DO_STO : []),
  ],
});

/**
 * O STO da foto do dono (KAM-243), ou `undefined` em `dev` sem ele. Em `staging`
 * e `prod`, a configuração em falta **aborta** o arranque — as chaves já
 * abortaram no `Secrets.arrancar` acima. A mensagem do `lerConfig` nomeia as
 * variáveis e nunca os valores.
 */
async function montarArmazenamento(): Promise<StorageProvider | undefined> {
  let config: StorageConfig;
  try {
    config = lerConfigDoStorage({ ambiente: env, env: process.env });
  } catch (erro) {
    if (STO_OBRIGATORIO) {
      const motivo = erro instanceof Error ? erro.message : "configuracao ilegivel";
      throw new ArranqueAbortadoError(SERVICE, `armazenamento da foto do painel: ${motivo}`);
    }
    log.info({ outcome: "painel_foto_desligada" });
    return undefined;
  }
  if (!STO_OBRIGATORIO) {
    // Em `dev` nada disto é obrigatório no arranque, e por isso pergunta-se aqui:
    // um processo que montasse a foto sem as chaves falhava a primeira foto do
    // dono em vez de arrancar sem ela.
    // Os nomes em literal, e não pelo `SEGREDOS_DO_STO`: o inventário (gate 9)
    // lê os pedidos de segredo pelo nome escrito.
    const presentes = await Promise.all(
      [secrets.getRing("storage_painel_access_key_id"), secrets.getRing("storage_painel_secret_access_key")].map(
        (leitura) => leitura.then(() => true, () => false),
      ),
    );
    if (presentes.includes(false)) {
      log.info({ outcome: "painel_foto_desligada" });
      return undefined;
    }
  }
  // O par do painel, e nunca o do `StorageProvider` (KAM-252). Lido em cada
  // pedido, pela razão do `criarStorageS3`.
  return criarStorageS3({
    config,
    secrets,
    credenciais: async () => ({
      accessKeyId: await secrets.get("storage_painel_access_key_id"),
      secretAccessKey: await secrets.get("storage_painel_secret_access_key"),
    }),
  });
}

const armazenamento = await montarArmazenamento();

const [pepper, pepperAnterior] = await anelDoPepper(secrets);
const [assinatura, assinaturaAnterior] = await anelDaAssinatura(secrets);
// O *pepper* do destino do SMS é do KAM-116 e é **outro**: ele cunha o endereço
// dentro do agregador, e o da inscrição cunha a pessoa dentro do onboarding. O
// argumento está no cabeçalho do `sms/destino.ts`.
// **Pelo `provider` e não pelo `secrets`**, e a assimetria é do KAM-116 e não
// deste ficheiro: o `anelDoPepper` do módulo `sms/` recebe uma `SecretProvider`
// inteira, e o `Secrets` não é uma (tem `get` e `getRing`, não tem `nome` nem
// `health`). A leitura é a mesma fonte, e o `Secrets.arrancar` acima já provou
// que este segredo existe — está na lista de obrigatórios.
const [pepperDoDestino] = await anelDoPepperDoSms(provider);

/**
 * O *pool* do registo: o caso, o desafio do OTP, os contadores e as revogações,
 * como `kamba_app`. Só com a ligação; ver a nota do módulo.
 */
const poolDaInscricao = NA_BASE ? poolDe(URL_DA_APP, "inscricao", LIGACOES_DA_INSCRICAO) : null;

const cifra =
  poolDaInscricao === null
    ? null
    : cifraDoCaso(
        await lerAnelDoTelefone(secrets),
        anelDosDados(REF_KEK_DOS_DADOS, await secrets.getRing(REF_KEK_DOS_DADOS)), // kamba:secrets-inventory dinamico a constante REF_KEK_DOS_DADOS deste ficheiro e a dona do nome; alcanca kek_dados_do_caso
      );
const casos: RepositorioDeCasos =
  poolDaInscricao === null || cifra === null
    ? new CasosEmMemoria()
    : casosNaBase({ pool: poolDaInscricao, cifra, anelDoPepper: [pepper, pepperAnterior] });
const contadores: Contadores = poolDaInscricao === null ? new ContadoresEmMemoria() : contadoresNaBase(poolDaInscricao);
const repositorioDoOtp: RepositorioDeOtp = poolDaInscricao === null ? new OtpEmMemoria() : otpNaBase(poolDaInscricao);
const revogacoes: Revogacoes =
  poolDaInscricao === null ? new RevogacoesEmMemoria() : new RevogacoesNaBase(poolDaInscricao);
log.info({ outcome: NA_BASE ? "registo_na_base" : "registo_em_memoria" });
const antiabuso = new AntiAbuso({ contadores, chave: pepper });
const alertaDoOtp = (motivo: string): void => log.error({ outcome: motivo, error_code: motivo });
// O falso, a não ser para os números autorizados de `staging` com a chave do fornecedor escolhido (KAM-483, KAM-609).
// Uma configuração errada do SMS não derruba o painel: fica o falso. Em `prod` derruba, porque lá não há falso.
const sms = await fornecedorDeSms({
  ambiente: env,
  env: process.env,
  cofre: provider,
  pepper: pepperDoDestino,
  alerta: alertaDoOtp,
}).catch((erro: unknown) => {
  if (env === "prod") throw erro;
  alertaDoOtp("sms_so_o_falso");
  return new FakeSmsProvider();
});
const provedorDoOtp = new OtpPorSmsLocal({ sms, pepperDoDestino });
const otp = new Otp({
  repositorio: repositorioDoOtp,
  contadores,
  provedor: provedorDoOtp,
  chave: pepper,
  alerta: alertaDoOtp,
});
/**
 * O cliente dos documentos da loja nova (KAM-531), **só com a flag e a rota interna do lote**, e em produção só
 * com o parecer: este processo recebe o ficheiro e passa-o. Sem isso as rotas não existem, a página de registo
 * não as promete, e o arranque di-lo.
 */
const clienteDosDocumentos = ((): ClienteDosDocumentos | undefined => {
  if (!documentosLigados(process.env)) return undefined;
  const falta = entregaFechada(env, process.env);
  if (!GUIA_PELO_LOTE || falta !== null) {
    log.error({ outcome: "documentos_por_configurar", error_code: falta ?? VARIAVEL_DO_LOTE });
    return undefined;
  }
  return new ClienteDosDocumentos({
    base: URL_DO_LOTE,
    credencial: aoLote.credencial(() => secrets.get(REF_DA_CREDENCIAL_DO_LOTE)), // kamba:secrets-inventory dinamico a constante REF_DA_CREDENCIAL_DO_LOTE do lote/interno.ts e a dona do nome; alcanca onboarding_lote_token
    buscar: aoLote.buscar,
  });
})();
const registo = new Registo({
  repositorio: casos,
  // **Sem `contadores`**: o `Registo` nao os toca. As duas quotas que ele
  // consome — rede e dispositivo — passam pelo `AntiAbuso`, e as do OTP pelo
  // `Otp`; cada um deles ja recebeu os seus acima. Passar o mapa aqui era uma
  // terceira via para o mesmo estado, e o `OpcoesDeRegisto` recusa-a.
  antiabuso,
  otp,
  // O anel inteiro: a actual escreve, as duas procuram. Ver `hmacsDoAnel`.
  anelDoPepper: [pepper, pepperAnterior],
  anelDoToken: [assinatura, assinaturaAnterior],
  anelDaSessao: [assinatura, assinaturaAnterior],
  // Quem foi recusado volta ao mesmo registo, para ler porquê e recorrer.
  ...(clienteDosDocumentos === undefined ? {} : {
    recusado: (nif: readonly string[]) => clienteDosDocumentos.recusado(nif),
    // E quem se registou volta dias depois, para ver o estado.
    ultimo: (nif: readonly string[]) => clienteDosDocumentos.ultimo(nif),
  }),
});
const actividade = new Actividade({ repositorio: casos, contadores });

/**
 * O passo guiado do ES, **só se as quatro variáveis estiverem**.
 *
 * Sem uma app da Meta não há popup a abrir, e o `dev` da maioria das máquinas
 * não tem uma. Montar a página sem ela era servir um botão que falha no
 * navegador; não a montar é a página dar 404, e o arranque di-lo numa linha.
 * Com a rota interna do lote, o estado vive na base e a lista, os *gates* e a
 * fila correm no lote (KAM-239); sem ela, fora de `prod`, em memória. O aviso
 * ao dono é do lote, que o lê do estado do guia (KAM-550), e o detector de pagamento
 * responde `desconhecido`, que deixa o `meta_pagamento` vermelho: a Meta não diz
 * a uma aplicação como a nossa se o WABA tem cartão. Com a
 * `KAMBA_CARTAO_DA_META`, o dono confirma-o na página e o lote vigia-o (KAM-544).
 */
/** O número dos SMS da loja: a página e a passagem para o número novo do dono usam o mesmo. */
const avisosPorSms = await montarAvisosPorSms();

/**
 * O estado do guia, partilhado com a troca de telefone (KAM-216): o
 * `numeroConfirmado` é o que diz que o número da loja é o telefone do caso. **Na
 * base com o lote** (KAM-239), pela ligação do registo; em memória sem ele.
 */
const repositorioDoGuia: RepositorioDoGuia =
  GUIA_PELO_LOTE && poolDaInscricao !== null ? guiaNaBase({ pool: poolDaInscricao }) : new GuiaEmMemoria();

/** O cliente da rota interna do lote, só com ela. A credencial lê-se a cada pedido: roda. */
const clienteDoLote = GUIA_PELO_LOTE
  ? new ClienteDoLote({ base: URL_DO_LOTE, buscar: aoLote.buscar, credencial: aoLote.credencial(() => secrets.get(REF_DA_CREDENCIAL_DO_LOTE)) }) // kamba:secrets-inventory dinamico a constante REF_DA_CREDENCIAL_DO_LOTE do lote/interno.ts e a dona do nome; alcanca onboarding_lote_token
  : null;

function montarGuia(): OpcoesDoGuia | undefined {
  // Em `prod`, ligada e incompleta não se cala: recusa, e diz o nome (KAM-592).
  const falta = Object.values(VARIAVEIS_DO_GUIA).find((nome) => (process.env[nome] ?? "").trim() === "");
  if (env === "prod" && LIGAR_NUMERO && falta !== undefined) {
    log.error({ outcome: "variavel_em_falta", error_code: falta });
    throw new ArranqueAbortadoError(SERVICE, `KAMBA_LIGAR_NUMERO ligada, e falta ${falta}`);
  }
  const valores = Object.fromEntries(
    Object.entries(VARIAVEIS_DO_GUIA).map(([chave, nome]) => [chave, (process.env[nome] ?? "").trim()]),
  ) as Record<keyof typeof VARIAVEIS_DO_GUIA, string>;
  if (!GUIA_MONTA) {
    log.info({ outcome: "es_guia_desligado" });
    return undefined;
  }
  // **A lista (KAM-095), os dois *gates* e a fila** correm como `kamba_batch`
  // no processo de lote, pela rota interna dele (KAM-239). Sem a rota, em `dev`
  // e `staging`, em memória: o limite em memória é o 10 CONFIRMADO, e a origem
  // dele está na `onboarding_capacity` da base. Em `prod`, sem a rota, recusa.
  const portas = portasDoGuia({
    ambiente: env,
    lote: clienteDoLote,
    emMemoria: () => ({
      lista: new ListaDeEspera({
        repositorio: new ListaEmMemoria(casos),
        aviso: new AvisosDaListaEmMemoria(),
        origem: valores.origem,
        metricas: new MetricasDaLista(),
        log,
      }),
      gates: new GatesEmMemoria(),
      revisao: new RevisaoEmMemoria(),
    }),
  });
  const lista = portas.lista;
  const cartaoPeloDono = quemConfirmaOCartao(process.env) === "dono";
  log.info({ outcome: portas.voltaNoProcesso ? "es_guia_em_memoria" : "es_guia_pelo_lote" });
  const guia = new PassoGuiado({
    casos,
    repositorio: repositorioDoGuia,
    capacidade: lista,
    ligador: new LigadorPorHttp(valores.gwy, aoGwy.credencial(() => secrets.get(REF_DA_CREDENCIAL_DOS_CANAIS)), aoGwy.buscar, (erro) => log.excepcao(erro, "canais_sem_resposta")), // kamba:secrets-inventory dinamico a constante REF_DA_CREDENCIAL_DOS_CANAIS do ligador.ts e a dona do nome; alcanca gwy_canais_token
    gates: portas.gates,
    revisao: portas.revisao,
    pagamento: { verificar: async () => "desconhecido" },
    cartaoPeloDono,
    // Quem avisa o dono é o lote, a partir do estado do guia (KAM-550): este processo não guarda o que há a dizer.
    aviso: { avisar: async () => undefined },
    anelDoPepper: [pepper, pepperAnterior],
    chaveDaAssinatura: assinatura,
    origem: valores.origem,
    configId: valores.configId,
    log,
  });
  // O temporizador dos 30 min (critério 5), **só com as portas em memória**:
  // pelo lote, a volta corre no `onboarding-lote`, uma vez e não uma por réplica
  // (`CicloDoGuia`, KAM-239). Um por minuto basta: o prazo é de meia hora.
  const listaDaVolta = portas.lista instanceof ListaDeEspera ? portas.lista : undefined;
  if (portas.voltaNoProcesso && listaDaVolta !== undefined) {
    setInterval(() => {
      guia.abandonarVencidos().catch((erro: unknown) => log.excepcao(erro, "abandono_falhou"));
      // Os convites vencidos e a promocao (criterios 4 e 5). Um minuto de erro
      // num prazo de 48 h.
      listaDaVolta
        .expirarVencidos()
        .then(() => listaDaVolta.promover())
        .then(() => listaDaVolta.medir())
        .catch((erro: unknown) => log.excepcao(erro, "lista_espera_falhou"));
    }, 60_000).unref();
  }
  return {
    guia,
    lista,
    registo,
    otp,
    anelDaAssinatura: [assinatura, assinaturaAnterior],
    appIdDaMeta: valores.appId,
    cartaoPeloDono,
    versaoDaGraph: versaoDaGraph(),
  };
}

/**
 * Quantas ligações do `kamba_identity` o processo abre, no máximo. ***Proposta***:
 * uma troca usa duas, uma de cada vez (o contacto e a porta), e o painel é de
 * donos, que são poucos. Calibra-se com a carga real (KAM-084).
 */
const LIGACOES_DA_IDENTIDADE = 4;

/** As ligações do teste do painel (KAM-202): um clique por dono, e curto. *Proposta*. */
const LIGACOES_DO_TESTE = 2;

/**
 * O registo de um aviso da troca (ganchos `DESTINOS_DO_AVISO` do KAM-118). **Não
 * entrega nada**: o aviso ao número antigo e ao e-mail é do KAM-115, que ainda
 * não tem canal. Fica uma linha por destino, sem tenant nem número, para que um
 * aviso por entregar se veja, em vez de se perder em silêncio.
 */
const AVISO_POR_ENTREGAR: Record<DestinoDoAviso, string> = {
  numero_antigo: "painel_troca_aviso_numero_antigo_por_entregar",
  email: "painel_troca_aviso_email_por_entregar",
};

/**
 * O momento do aviso vai no `error_code`, que a *allowlist* aceita como
 * identificador: `pendente` (a espera das 72 h abriu), `feita` ou `cancelada`.
 */
const MOMENTO_DO_AVISO: Record<MomentoDoAviso, string> = {
  pendente: "troca_pendente",
  feita: "troca_feita",
  cancelada: "troca_cancelada",
};

/** Um *pool* `pg` com os dois ouvintes de `error` (ver o `montarTroca`). */
function poolDe(
  url: string,
  nome: string,
  ligacoes: number,
  limites: { readonly [L in keyof typeof LIMITES_DE_UM_PEDIDO]: number } = LIMITES_DE_UM_PEDIDO,
): pg.Pool {
  const pool = new pg.Pool({
    connectionString: url,
    max: ligacoes,
    // Uma base que não responde, ou uma tranca que não se solta, dá erro, e o
    // pedido recebe-o em vez de ficar pendurado com a ligação na mão (KAM-539).
    ...limites,
    application_name: `onboarding-web:${nome}`,
  });
  // Uma ligação que cai não pode derrubar o processo, e há dois sítios onde
  // ela cai. **Inactiva**: o `pg` emite `error` no *pool*. **Emprestada**: o
  // *pool* tira o seu ouvinte enquanto a empresta, e o `error` sai do cliente;
  // sem ouvinte, é uma excepção por tratar e o processo sai — e com ele os pedidos
  // em curso. O ouvinte de cada cliente põe-se quando ele nasce (achado 7 da
  // revisão adversarial do KAM-217); a instrução em curso falha na mesma.
  vigiarConjunto(pool, `${nome}_bd_falhou`, log);
  return pool;
}

/**
 * Os SMS da loja, se os havia, passam para o número novo do dono (KAM-552). Se falhar, param: o de antes já não recebe
 * nada. Tenta-se quando a troca se faz e, outra vez, sempre que o dono pede o código para entrar.
 */
async function passarOsAvisos(tenantId: string, telefone?: Telefone): Promise<void> {
  try {
    if (!avisosPorSmsLigados(process.env) || poolDaInscricao === null) return;
    const contacto = avisosPorSms?.contacto;
    if (contacto === undefined) return log.error({ outcome: "painel_sms_por_passar", error_code: "sem_chave" });
    let novo = telefone ?? null;
    if (novo === null) {
      const casoId = await registoDaLoja(poolDaInscricao)(tenantId);
      novo = casoId === null ? null : await registo.telefoneDoCaso(casoId);
    }
    if (novo === null) log.error({ outcome: "painel_sms_por_passar", error_code: "sem_numero" });
    else if (await contacto.passarPara(tenantId, novo)) log.info({ outcome: "painel_sms_passado" });
  } catch (erro) {
    log.excepcao(erro, "painel_sms_por_passar");
  }
}

/**
 * Diz ao dono, no número que ainda é o dele, que pediram para o mudar (KAM-545), e devolve se o SMS saiu. Um que não sai não
 * desfaz a troca; na que a KAMBÁ abriu (KAM-556), as 72 horas esperam por ele. A chave é nova de cada vez: um aviso a dobrar
 * não faz mal, e um que ficou por saber não pode calar o seguinte.
 */
async function avisarDaTroca(tenantId: string): Promise<boolean> {
  let saiu = false;
  try {
    const casoId = poolDaInscricao === null ? null : await registoDaLoja(poolDaInscricao)(tenantId);
    const telefone = casoId === null ? null : await registo.telefoneDoCaso(casoId);
    if (telefone === null) {
      log.error({ outcome: AVISO_POR_ENTREGAR.numero_antigo, error_code: MOMENTO_DO_AVISO.pendente });
    } else {
      await sms.send(cunharDestino(telefone.revelar(), pepperDoDestino), "numero_do_dono_a_mudar", {}, `troca-${randomUUID()}`);
      log.info({ outcome: "painel_troca_aviso_enviado" });
      saiu = true;
    }
  } catch (erro) {
    log.excepcao(erro, AVISO_POR_ENTREGAR.numero_antigo);
  }
  return saiu;
}

/**
 * A troca de telefone do dono (KAM-211), **só se a ligação do `kamba_identity`
 * estiver configurada**.
 *
 * O contacto do número novo resolve-se pelo `resolveContact` do KAM-008, e o
 * papel move-se pela `platform.definir_dono`, os dois como `kamba_identity` e
 * com uma ligação do *pool* por operação (`trocaPeloPool`): o servidor atende
 * pedidos concorrentes, e sobre uma ligação partilhada o `tenant_guard` recusava
 * a segunda troca enquanto a primeira corria. As chaves do contacto são as do
 * `EnvKeyProvider`, como no CHR,
 * e o `Identidade.arrancar` recusa-as se o `KAMBA_ENV` não for este ambiente.
 *
 * **O estado da troca vive na base** (KAM-223, revisão `0077`): a troca, o
 * prazo das 72 h e o desafio do OTP de cada número, na `owner_phone_changes`.
 * O `Otp` de cada operação é montado sobre o desafio dessa troca, com os
 * contadores, o fornecedor e a chave deste processo — os limites por destino e o
 * orçamento diário são os mesmos do registo. Com o registo na base (KAM-236),
 * os contadores também lá estão, e duas réplicas partilham o orçamento; sem a
 * ligação da aplicação, ficam em memória por processo.
 */
async function montarTroca(guiaMontado: boolean): Promise<{ troca?: OpcoesDaTroca; recuperacao?: OpcoesDaRecuperacao }> {
  // Sem a cifra, o número novo não tinha onde se guardar, e ninguém entrava depois da troca (KAM-545).
  if (URL_DA_IDENTIDADE === "" || cifra === null) {
    log.info({ outcome: "painel_troca_desligada" });
    return {};
  }
  const identidade = await Identidade.arrancar({ chaves: new EnvKeyProvider({ ambiente: env }) });
  const pool = poolDe(URL_DA_IDENTIDADE, "identidade", LIGACOES_DA_IDENTIDADE);
  const cifrar = cifra.telefone;
  const trocaQue = (avisarPendente: (tenantId: string) => Promise<unknown>, recuperacoes = false): TrocaDeTelefone =>
    trocaPeloPool({
      pool,
      identidade,
      cifrar,
      recuperacoes,
      otp: (repositorio) =>
        new Otp({ repositorio, contadores, provedor: provedorDoOtp, chave: pepper, alerta: alertaDoOtp }),
      // Só a troca pendente avisa, por SMS ao número que o dono ainda tem (KAM-545). O resto espera pelo canal do KAM-115.
      avisar: async ({ tenantId, destino, momento }) => {
        if (destino === "numero_antigo" && momento === "pendente") return void (await avisarPendente(tenantId));
        if (destino === "numero_antigo" && momento === "feita") await passarOsAvisos(tenantId);
        log.info({ outcome: AVISO_POR_ENTREGAR[destino], error_code: MOMENTO_DO_AVISO[momento] });
      },
    });
  // Sem o guia montado, nenhum número da loja foi confirmado: a troca guarda o
  // painel (KAM-216).
  const numeroDaLojaConfirmado = guiaMontado
    ? async (casoId: string) => (await repositorioDoGuia.ler(casoId))?.numeroConfirmado === true
    : undefined;
  const comuns = { anelDoPepper: [pepper, pepperAnterior] as const, contadores, proxiesDeConfianca: proxiesDeConfianca() };
  return {
    troca: { troca: trocaQue(avisarDaTroca), ...comuns, numeroDaLojaConfirmado },
    recuperacao: {
      ...comuns,
      recuperacao: new RecuperacaoDoDono({
        repositorio: recuperacoesNaBase(pool),
        // O aviso desta manda-o a `RecuperacaoDoDono`, que só conta as 72 horas depois de ele sair (KAM-556).
        troca: trocaQue(async () => undefined, true),
        avisar: ({ tenantId }) => avisarDaTroca(tenantId),
        hmacDaLoja: async (tenantId) => {
          const casoId = poolDaInscricao === null ? null : await registoDaLoja(poolDaInscricao)(tenantId);
          if (casoId === null || (await numeroDaLojaConfirmado?.(casoId)) !== true) return null;
          return (await casos.porId(casoId))?.telefoneHmac ?? null;
        },
      }),
    },
  };
}

/** O número com que o dono entra é o dele: se os SMS da loja ficaram no de antes, seguem-no agora (KAM-552). */
function aoCompletar(completar: ReturnType<typeof completarTroca>): (tenantId: string, telefone: Telefone) => Promise<void> {
  return async (tenantId, telefone) => {
    await completar(tenantId, telefone);
    await passarOsAvisos(tenantId, telefone);
  };
}

/** O *pool* das páginas da segunda pessoa e da conta bancária (*proposta*): são poucos donos e um clique cada. */
const LIGACOES_DAS_PAGINAS_DO_DONO = 2;
let poolDasPaginasDoDono: pg.Pool | undefined;
function paginasDoDono(): pg.Pool {
  return (poolDasPaginasDoDono ??= poolDe(URL_DA_IDENTIDADE, "paginas_do_dono", LIGACOES_DAS_PAGINAS_DO_DONO));
}

/**
 * A página da segunda pessoa (KAM-433), com a mesma flag do COM e a ligação do `kamba_identity`.
 * Só «1» a liga.
 */
function montarSegundaPessoa(): SegundaPessoaDoPainel | undefined {
  if (process.env["COM_SEGUNDA_PESSOA"]?.trim() !== "1" || URL_DA_IDENTIDADE === "") return undefined;
  return segundaPessoaPeloPool(paginasDoDono());
}

/** A página da conta bancária (KAM-402), pela ligação do `kamba_identity`. Só com a flag. */
function montarContaBancaria(): ContaBancariaDoPainel | undefined {
  if (!comprovativosLigados(process.env) || URL_DA_IDENTIDADE === "") return undefined;
  // KAM-616: quem tem o número da loja confirma por SMS. Com os SMS desligados, a página diz o caminho de antes.
  return contaBancariaPeloPool(
    paginasDoDono(),
    new OtpPorSmsLocal({ sms, pepperDoDestino }).disponivel
      ? {
          otp: (repositorio, contaQueAcabaEm) =>
            new Otp({ repositorio, contadores, provedor: new OtpPorSmsLocal({ sms, pepperDoDestino, contaQueAcabaEm }), chave: pepper, alerta: alertaDoOtp }),
          telefoneDoCaso: (id) => registo.telefoneDoCaso(id),
          chave: pepper,
        }
      : undefined,
  );
}

/** Quantas ligações do `kamba_app` a conversa abre. ***Proposta***, pela razão da identidade. */
const LIGACOES_DA_APP = 4;

/**
 * A conversa do dono com o Assistente (KAM-223), **só com a ligação `kamba_app`
 * e o endereço do AGR**. A credencial lê-se a cada pedido, porque roda.
 */
async function montarConversa(): Promise<{ conversa?: OpcoesDaConversa; foto?: OpcoesDaFoto }> {
  if (URL_DA_APP === "" || URL_DO_AGR === "") {
    log.info({ outcome: "painel_conversa_desligada" });
    return {};
  }
  const pool = poolDe(URL_DA_APP, "app", LIGACOES_DA_APP);
  const portas = conversaPeloPool(pool);
  const invocar = invocadorPorHttp({ agr: URL_DO_AGR, buscar: aoAgr.buscar, credencial: aoAgr.credencial(() => secrets.get("agr_painel_token")) });
  // KAM-243: a foto do dono vai pelo mesmo *pool*, o mesmo contexto do dono e a
  // mesma credencial do AGR, e precisa do STO. Sem ele (só em `dev`), a rota da
  // foto responde 503 e a conversa serve igual.
  const foto: OpcoesDaFoto | undefined =
    armazenamento === undefined
      ? undefined
      : {
          foto: new FotoDoDono({
            contexto: portas.contexto,
            receber: recepcaoDoPainel({ pool, armazenamento, log }),
            invocar,
          }),
        };
  return {
    conversa: { conversa: new ConversaDoDono({ ...portas, invocar }) },
    ...(foto === undefined ? {} : { foto }),
  };
}

/**
 * O painel do dono (KAM-099), **só se o COM interno estiver configurado**.
 *
 * Sem o endereço da API interna do COM não há onde ler nem gravar o catálogo, e
 * montar o painel era servir uma página que falha no primeiro pedido. Com ele,
 * a credencial `com_internal_token` é obrigatória: sem ela o arranque **falha**
 * (o `get` do cofre lança), em vez de subir um painel que responde 503 a tudo.
 *
 * O estado do canal vem do COM (`CanalPeloCom`, KAM-190), pela mesma credencial:
 * as ligações deste processo à base são duas, cada uma só para a sua rota: a do
 * `kamba_identity` para a troca de telefone (`montarTroca`, KAM-217) e a do
 * `kamba_app` para a conversa do dono (`montarConversa`, KAM-223). O canal do dono
 * que a troca guarda (KAM-216) volta pelo `channel-view`, na linha do canal. A reentrada por código usa o
 * mesmo `Otp`, os mesmos casos e os mesmos contadores do registo — um telefone
 * esgotado no registo está esgotado aqui.
 *
 * A religação de um caso activo (KAM-207) é a do guia montado: sem o guia, o
 * painel não a oferece e o caso activo tem o 409 de antes.
 */
async function montarPainel(guia: PassoGuiado | undefined, troca: OpcoesDaTroca | undefined): Promise<OpcoesDoPainel | undefined> {
  const com = URL_DO_COM;
  if (com === "") {
    log.info({ outcome: "painel_desligado" });
    return undefined;
  }
  const comercio = new ComercioPorHttp(com, await secrets.get("com_internal_token"), aoCom.buscar);
  const { conversa, foto } = await montarConversa();
  const emailDeEntrada = await montarEmailDeEntrada();
  const saidaDaLoja = montarSaida(emailDeEntrada?.contacto);
  return {
    comercio,
    // KAM-425: só com `KAMBA_DEFINICOES_DA_LOJA=ligada`, como no COM e no `worker-canal`.
    definicoes: definicoesLigadas(process.env) ? comercio : undefined,
    // KAM-396: a mesma do COM. Só «1» a liga.
    zonas: process.env["COM_ZONAS_DE_ENTREGA"]?.trim() === "1" ? comercio : undefined,
    entregaEmCasa: process.env["COM_MORADA_DE_ENTREGA"]?.trim() === "1",
    pontos: process.env["COM_PONTOS_DE_LEVANTAMENTO"]?.trim() === "1" ? comercio : undefined,
    // KAM-391: a mesma do COM. Só «1» a liga.
    stockPorPonto: process.env["COM_PONTOS_DE_STOCK"]?.trim() === "1" ? comercio : undefined,
    // KAM-389: a mesma do COM. Só «1» a liga.
    variantes: process.env["COM_VARIANTES"]?.trim() === "1" ? comercio : undefined,
    // KAM-404: a mesma do COM. Só «1» a liga.
    devolucoes: process.env["COM_REEMBOLSOS_DO_DONO"]?.trim() === "1" ? comercio : undefined,
    // KAM-406: a mesma do COM. Só «1» a liga.
    preparacao: process.env["COM_PREPARACAO"]?.trim() === "1" ? comercio : undefined,
    // KAM-399: a mesma do COM. Só «1» a liga.
    cancelamentos:
      process.env["COM_CANCELAMENTO"]?.trim() === "1" && poolDaInscricao !== null
        ? new CancelamentosNaBase(poolDaInscricao, comercio)
        : undefined,
    // KAM-432: sempre. A flag só decide se uma encomenda nasce à espera da loja, e a definição que se mostra.
    aprovacoes: comercio,
    // KAM-410: a mesma do COM. Só «1» a liga.
    dia: process.env["COM_PAINEL_DO_DIA"]?.trim() === "1" ? comercio : undefined,
    // KAM-411: a mesma do COM. Só «1» a liga.
    gestao: process.env["COM_PAINEL_DE_GESTAO"]?.trim() === "1" ? comercio : undefined,
    // KAM-412: a mesma do COM, do *job* e do AGR. Só «ligada» a liga.
    indicadores: indicadoresLigados(process.env) ? comercio : undefined,
    // KAM-410: a mesma do AGR. Só «ligada» a liga, e só com o AGR montado, como a página Social.
    pagamento:
      process.env["KAMBA_CONFIRMAR_NO_PAINEL"]?.trim() === "ligada" && CONVERSA_MONTA
        ? pagamentoPeloAgr({ agr: URL_DO_AGR, buscar: aoAgr.buscar, credencial: aoAgr.credencial(() => secrets.get("agr_painel_token")) })
        : undefined,
    // KAM-388: a mesma do COM. Só «1» a liga.
    ficha: process.env["COM_FICHA_DO_PRODUTO"]?.trim() === "1" ? comercio : undefined,
    fotografia: comercio,
    // KAM-643: sem flag, como tirar a fotografia.
    venda: comercio,
    // KAM-614: a mesma do AGR. Só «ligada» a liga, e só com o AGR montado, como a página do pagamento.
    fotografiaNova:
      process.env["KAMBA_FOTO_DO_PRODUTO"]?.trim() === "ligada" && CONVERSA_MONTA
        ? fotografiaPeloAgr({ agr: URL_DO_AGR, buscar: aoAgr.buscar, credencial: aoAgr.credencial(() => secrets.get("agr_painel_token")) })
        : undefined,
    // KAM-434: a mesma do AGR. Só «ligada» a liga.
    avisosAoDono:
      process.env["KAMBA_AVISOS_AO_DONO"]?.trim() === "ligada" && poolDaInscricao !== null
        ? new AvisosAoDonoNaBase(poolDaInscricao)
        : undefined,
    segundaPessoa: montarSegundaPessoa(),
    // KAM-402: a mesma do AGR, da entrada e do lote. Só «ligada» a liga. O ficheiro lê-o o lote.
    comprovativos:
      comprovativosLigados(process.env) && poolDaInscricao !== null && clienteDoLote !== null
        ? new ComprovativosNaBase(poolDaInscricao, clienteDoLote.lerComprovativo)
        : undefined,
    contaBancaria: montarContaBancaria(),
    avisosPorSms,
    emailDeEntrada,
    saida: saidaDaLoja,
    limitacao: poolDaInscricao === null ? undefined : new LimitacaoNaBase(poolDaInscricao),
    // KAM-534: a mesma do `pay` e do lote. Só «ligada» a liga.
    mensalidade: mensalidadeLigada(process.env) && poolDaInscricao !== null ? new MensalidadeNaBase(poolDaInscricao) : undefined,
    contratos: contratosDoDono?.contratos,
    canal: new CanalPeloCom(comercio),
    revogacoes,
    casos,
    anelDaAssinatura: [assinatura, assinaturaAnterior],
    // Sem base, a das rotas, em memória: só em `dev` e `staging` (em `prod` a
    // base é obrigatória). Ver a nota do módulo.
    idempotencia: NA_BASE ? new IdempotenciaNaBase(poolDe(URL_DA_APP, "idempotencia", LIGACOES_DA_IDEMPOTENCIA, LIMITES_DA_CHAVE_DO_PEDIDO)) : undefined,
    precoMaximoKz: precoMaximoKz(process.env["PAINEL_PRECO_MAXIMO_KZ"]),
    // KAM-390: a mesma do COM. Só «1» a liga.
    stockDoDono: process.env["COM_STOCK_DO_DONO"]?.trim() === "1",
    codigoDeBarras: process.env["COM_CODIGO_DE_BARRAS"]?.trim() === "1",
    reentrada: {
      otp,
      telefoneDoCaso: (id) => registo.telefoneDoCaso(id),
      casosPorTelefone: (hmac) => casos.casosDoDono(hmac),
      completar: URL_DA_IDENTIDADE === "" || cifra === null ? undefined : aoCompletar(completarTroca(paginasDoDono(), cifra.telefone)),
      anelDoPepper: [pepper, pepperAnterior],
      contadores,
      proxiesDeConfianca: proxiesDeConfianca(),
      religar: guia === undefined ? undefined : (id) => guia.religar(id),
    },
    troca,
    conversa,
    foto,
    // KAM-526: a mesma do AGR, que sem ela recusa os botões do painel. Só «ligada» a liga.
    assistente: assistenteNoPainelLigado(process.env),
    // KAM-246: a página Social pede a lista e a ligação ao AGR, com a credencial
    // do painel, nas mesmas condições da conversa (Q2 = A: este serviço não lê o STO).
    social: CONVERSA_MONTA
      ? socialPeloAgr({
          agr: URL_DO_AGR,
          buscar: aoAgr.buscar,
          credencial: aoAgr.credencial(() => secrets.get("agr_painel_token")),
          // Só `https` fora de `dev` (decisão do fundador de 2026-11-23, A).
          aceitarHttp: env === "dev",
        })
      : undefined,
    ...montarTeste(),
    encerramento: montarEncerramento(saidaDaLoja),
  };
}

/**
 * O número para SMS (KAM-483), só com a `KAMBA_AVISOS_POR_SMS` e a base. **Sem a chave que cifra o
 * número, a página fica desligada e o resto do painel serve**: é um extra, e não segura o arranque.
 */
async function montarAvisosPorSms(): Promise<(OpcoesDosAvisosPorSms & { readonly contacto: ContactoPorSms }) | undefined> {
  if (!avisosPorSmsLigados(process.env) || poolDaInscricao === null) return undefined;
  const cifra = cifraDoContacto(provider);
  try {
    await cifra.conferir();
  } catch {
    log.error({ outcome: "avisos_por_sms_sem_chave", error_code: "avisos_por_sms_sem_chave" });
    return undefined;
  }
  return {
    contacto: new ContactoPorSms({
      app: poolDaInscricao,
      cifra,
      contadores,
      provedor: provedorDoOtp,
      pepper,
      alerta: alertaDoOtp,
    }),
    anelDoPepper: [pepper, pepperAnterior],
    contadores,
    proxiesDeConfianca: proxiesDeConfianca(),
  };
}

/**
 * O email para o código de entrada (KAM-580), só com a `KAMBA_CODIGO_POR_EMAIL` e a base. Sem a chave que cifra o endereço, a
 * entrada fica só por SMS e o resto do painel serve. Em `prod` não arranca: ligá-lo lá é ordem do fundador.
 */
async function montarEmailDeEntrada(): Promise<(OpcoesDoEmailDeEntrada & { readonly contacto: EmailDoDono }) | undefined> {
  if (!codigoPorEmailLigado(process.env) || poolDaInscricao === null) return undefined;
  const cifra = cifraDoContacto(provider);
  try {
    await cifra.conferir();
    const alerta = (motivo: string): void => log.error({ outcome: motivo, error_code: motivo });
    const correio = await correioDoCodigo({ ambiente: env, env: process.env, cofre: provider, alerta });
    return {
      contacto: new EmailDoDono({ app: poolDaInscricao, cifra, contadores, correio, pepper, alerta: alertaDoOtp }),
      pepper,
      contadores,
      proxiesDeConfianca: proxiesDeConfianca(),
    };
  } catch (erro) {
    if (erro instanceof SemFornecedorDeEmailError) throw erro;
    log.excepcao(erro, "codigo_por_email_desligado");
    // O menu e o botão da entrada lêem a variável: sem isto, prometiam um código que nunca sai.
    delete process.env["KAMBA_CODIGO_POR_EMAIL"];
    return undefined;
  }
}

type SaidaMontada = OpcoesDaSaida & { readonly origem: string };

/**
 * Encerrar a loja no painel (KAM-098), só com a `KAMBA_SAIDA_DA_LOJA`, o email do KAM-580, o lote e o endereço público em
 * `https`. Faltando um, a página fica desligada e o menu não a mostra.
 */
function montarSaida(contacto: EmailDoDono | undefined): SaidaMontada | undefined {
  if (!saidaDaLojaLigada(process.env)) return undefined;
  const origem = origemDasPaginas(process.env);
  if (contacto === undefined || clienteDoLote === null || origem === null) {
    log.error({ outcome: "saida_da_loja_desligada", error_code: "saida_da_loja_desligada" });
    delete process.env[VARIAVEL_DA_SAIDA];
    return undefined;
  }
  return {
    saida: clienteDoLote.saida,
    contacto,
    contadores,
    origem,
    credencial: () => secrets.get(REF_DA_CREDENCIAL_DO_LOTE), // kamba:secrets-inventory dinamico a constante REF_DA_CREDENCIAL_DO_LOTE do lote/interno.ts e a dona do nome; alcanca onboarding_lote_token
  };
}

/** As ligações das provas do encerramento: uma por pedido, e os donos que encerram são poucos. *Proposta*. */
const LIGACOES_DAS_PROVAS = 2;

/**
 * O pedido de encerramento do titular (KAM-332, critério 1), **só com a ligação
 * `kamba_app` e a rota interna do lote**: as provas guardam-se na base, e o pedido
 * abre-o o lote, que tem o `kamba_batch`. Sem uma das duas, as duas rotas
 * respondem 503.
 *
 * **A ligação vai por email só com a `KAMBA_SAIDA_DA_LOJA`** (KAM-098). Sem ela, a
 * entrega levanta `PortaSemAdaptadorError`, e a rota das provas pára antes de
 * mandar o código. O código vai pelo mesmo `OtpProvider` do registo.
 */
function montarEncerramento(saida: SaidaMontada | undefined): EncerramentoDoPainel | undefined {
  if (URL_DA_APP === "" || clienteDoLote === null) {
    log.info({ outcome: "painel_encerramento_desligado" });
    return undefined;
  }
  const pool = poolDe(URL_DA_APP, "provas", LIGACOES_DAS_PROVAS);
  const lote = clienteDoLote;
  return {
    async comProvas(uso) {
      const cliente = await pool.connect();
      let estragada: Error | undefined;
      try {
        return await uso(
          new ProvasNaBase({
            bd: cliente,
            otp: { contadores, provedor: provedorDoOtp, chave: pepper, alerta: alertaDoOtp },
          }),
        );
      } catch (erro) {
        // Uma ligação com a transacção a meio não volta ao conjunto.
        estragada = erro instanceof Error ? erro : new Error("provas falharam");
        throw erro;
      } finally {
        cliente.release(estragada);
      }
    },
    entregarLigacao: async (tenantId, { token }) => {
      // Sem um email confirmado também não há por onde: nada sai, e a página já o pediu.
      const como = await saida?.contacto.mandar(tenantId, mensagemDaLigacao(saida.origem, token, VALIDADE_DA_LIGACAO_MIN));
      if (como !== "enviado") throw new PortaSemAdaptadorError("email");
    },
    abrir: (tenantId) => lote.abrirEncerramento(tenantId),
  };
}

/**
 * O teste ponta a ponta do painel (KAM-202, critério 2), **só com a ligação
 * `kamba_app`** (a `ONBOARDING_APP_DB_URL` da conversa do KAM-223), num conjunto
 * próprio e pequeno: a página do dono abre a tentativa por ela. Sem ela, o
 * `POST /painel/teste` responde 503 e o resto do painel serve igual. Em `prod` a
 * ligação é obrigatória (KAM-236), e o caso que a sessão do painel lê está na
 * base: um reinício não perde a tentativa aberta nem o caso. A rota fica provada
 * contra a base em `packages/core-ts/tests_bd/activacao.bd.test.ts`, e o
 * reinício em `packages/core-ts/tests_bd/inscricao.bd.test.ts`.
 */
function montarTeste(): { readonly teste?: TesteDoPainel; readonly goLive?: GateDeGoLive } {
  if (URL_DA_APP === "") {
    log.info({ outcome: "painel_teste_desligado" });
    return {};
  }
  const app = poolDe(URL_DA_APP, "teste", LIGACOES_DO_TESTE);
  // KAM-442: o que falta para a loja abrir, na página do canal, pelo mesmo conjunto.
  return { teste: testeDaActivacao(app), goLive: goLiveDoPainel(app, env) };
}

// **A política de comunicação verifica-se no arranque**, e não só por resposta:
// um serviço que suba com o texto errado mostra-o a um dono antes de alguém
// notar. Falha fechado — ver `./comunicacao.ts`.
exigirComunicacaoLimpa(
  paginaDeRegisto({ desafio: "x.1.1.y", dificuldade: 1, nonce: "0".repeat(24), chave: "0".repeat(24), token: "" }),
);

const hostname = process.env.HOST?.trim() || "127.0.0.1";
const listenPort = port(DEFAULT_PORT);

/** A cópia dos dados que um cliente pediu (KAM-576): só com a flag e com o lote, que é quem a escreve. */
function montarCopia(): OpcoesDaCopia | undefined {
  if (!copiaLigada(process.env) || clienteDoLote === null) return undefined;
  return { ler: clienteDoLote.lerCopia, pepper, contadores, proxiesDeConfianca: proxiesDeConfianca() };
}

/** As rotas dos documentos, com o `clienteDosDocumentos` de cima. */
function montarDocumentos(): OpcoesDosDocumentosDoDono | undefined {
  if (clienteDosDocumentos === undefined) return undefined;
  const credencial = (): Promise<string> => secrets.get(REF_DA_CREDENCIAL_DO_LOTE); // kamba:secrets-inventory dinamico a constante REF_DA_CREDENCIAL_DO_LOTE do lote/interno.ts e a dona do nome; alcanca onboarding_lote_token
  return {
    cliente: clienteDosDocumentos,
    anelDaAssinatura: [assinatura, assinaturaAnterior],
    contadores,
    aviso: {
      registo, sms, pepperDoDestino, credencial,
      // Sem base não há linha onde o escrever.
      enviado: poolDaInscricao === null ? async () => undefined : avisoEnviadoNaBase(poolDaInscricao),
    },
  };
}

/**
 * O ecrã dos contratos (KAM-444): com a flag, com a página dos documentos, que é por onde se lá chega, e com a
 * base, que é onde o aceite se guarda. Sem isso, a página do registo manda falar com o contacto da KAMBÁ, como antes.
 */
function montarContratos(): (OpcoesDosContratosDoDono & { readonly contratos: ContratosDoDono }) | undefined {
  if (!contratosLigados(process.env)) return undefined;
  if (clienteDosDocumentos === undefined || poolDaInscricao === null) {
    log.error({ outcome: "contratos_por_configurar", error_code: "contratos_por_configurar" });
    return undefined;
  }
  const anelDaAssinatura = [assinatura, assinaturaAnterior];
  return {
    contratos: new ContratosDoDono({
      pool: poolDaInscricao, registo, otp, anel: anelDaAssinatura, chaveDoIp: pepper, producao: env === "prod",
    }),
    registo,
    proxiesDeConfianca: proxiesDeConfianca(),
  };
}

const opcoesDoGuia = montarGuia();
const contratosDoDono = montarContratos();
// Sem o painel não há onde entrar com o número novo, e nenhuma das duas serve.
const doNumeroNovo = URL_DO_COM === "" ? {} : await montarTroca(opcoesDoGuia?.guia !== undefined);
const app = createApp(log, {
  registo,
  otp,
  actividade,
  antiabuso,
  anelDaAssinatura: [assinatura, assinaturaAnterior],
  anelDoToken: [assinatura, assinaturaAnterior],
  proxiesDeConfianca: proxiesDeConfianca(),
}, opcoesDoGuia, await montarPainel(opcoesDoGuia?.guia, doNumeroNovo.troca), montarDocumentos(), contratosDoDono, doNumeroNovo.recuperacao, montarCopia());

// KAM-521. A porta só abre depois de a base responder: numa instalação o servidor antigo pára quando este
// diz que está pronto, e o `/healthz` não consulta a base. Uma base que caia **depois** não tira o servidor
// de serviço, como até aqui.
if (poolDaInscricao !== null) {
  try {
    await poolDaInscricao.query("SELECT 1");
  } catch (erro) {
    log.excepcao(erro, "arranque_sem_base");
    throw new ArranqueAbortadoError(SERVICE, "a base não respondeu à ligação da inscrição");
  }
}

const servidor = serve({ fetch: app.fetch, hostname, port: listenPort }, () => {
  // O anfitrião e a porta não estão na *allowlist* de `docs/tecnica/08` §7.3,
  // e por isso não saem: quem os quer saber lê a configuração do contentor.
  log.info({ outcome: "service_started" });
});

// KAM-469. O Node é o processo 1 do contentor e, sem isto, ignora o `SIGTERM`: uma instalação
// esperava 30 s até o matar, com o painel em baixo. Desde o KAM-521 o novo já atende, e este continua uns
// segundos por quem ainda tem o endereço dele; os pedidos a meio acabam, e o processo sai.
process.once("SIGTERM", () => pararSemCortar(servidor, () => process.exit(0)));
