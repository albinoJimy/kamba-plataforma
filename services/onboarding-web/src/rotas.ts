/**
 * As rotas do `onboarding-web` (KAM-086).
 *
 * Cinco, e são a superfície inteira do ticket:
 *
 *     GET  /entrar              o convite assinado abre o ecrã; 403 se não abrir
 *     POST /api/registo         cria o caso, ou recupera a sessão de quem já tem
 *     POST /api/otp/reenviar    pede outro código, dentro dos limites
 *     POST /api/otp/verificar   confere o código e, se acertar, dá a sessão
 *     POST /api/actividade      a batida de 30 s do critério 10
 *
 * ## É aqui que o anti-abuso e os limites **ficam ligados**, e é o que se mede
 *
 * As barreiras vivem no `@kamba/core-ts/inscricao` e são exercitadas lá. O que
 * **só** se pode medir aqui é que elas estão ligadas ao sítio certo: um limite
 * que um ensaio exercita chamando o contador que ele próprio incrementa não prova
 * nada sobre o pedido HTTP. A bateria deste serviço submete pedidos e conta
 * casos criados, pelo que apagar a chamada ao anti-abuso **nesta** camada põe-na
 * vermelha — e é essa a propriedade que se quer, porque é a ligação que se
 * desfaz num *refactor*, não a função.
 *
 * ## O IP não vem do `X-Forwarded-For` por omissão
 *
 * O limite do critério 7 é por prefixo de IP. Ler o `X-Forwarded-For` de um
 * pedido sem saber quantos *proxies* de confiança há à frente é deixar o
 * atacante escolher o seu próprio balde — isto é, desligar o limite com um
 * cabeçalho. Por omissão lê-se o endereço da ligação e **ignora-se** o
 * cabeçalho; quem põe o serviço atrás de um balanceador declara quantos saltos
 * de confiança existem, e aí lê-se a posição certa a contar **da direita**, que
 * é a única que o atacante não consegue empurrar.
 *
 * ## O corpo das respostas de recusa não diz o que falhou
 *
 * Um `{"erro":"nif_duplicado"}` era a enumeração que o critério 9 proíbe,
 * servida num campo. O que sai é o código fechado do `RegistoRecusado` —
 * `token`, `campo`, `abuso`, `limite`, `indisponivel` —, que diz a quem
 * preencheu o que fazer e não diz nada sobre o estado de um NIF.
 */

import { lerJsonAte } from "@kamba/core-ts";
import { Hono } from "hono";
import { randomBytes } from "node:crypto";

import {
  Actividade,
  AntiAbuso,
  Otp,
  Registo,
  RegistoRecusado,
  cabecalhoDoCookie,
  cunharReferencia,
  lerReferencia,
  ReferenciaInvalidaError,
  TokenInvalidoError,
  verificarToken,
  type Veredicto,
} from "@kamba/core-ts/inscricao";
import type { Logger } from "@kamba/core-ts/logger";

import { cabecalhos, paginaDeRecusa, paginaDeRegisto } from "./pagina.ts";

/** Octetos do `nonce` da CSP e da chave de idempotência da página. */
export const OCTETOS_DE_NONCE = 12;

/** O que as rotas precisam de ter montado. */
export interface OpcoesDasRotas {
  readonly registo: Registo;
  readonly otp: Otp;
  readonly actividade: Actividade;
  readonly antiabuso: AntiAbuso;
  /** O anel da chave de assinatura: actual primeiro. */
  readonly anelDaAssinatura: readonly (Uint8Array | null)[];
  /** A entrega dos documentos está montada (KAM-531): a página de registo segue para ela. */
  readonly documentos?: boolean;
  /** O anel do `segredo_onboarding_assinatura` para o *token* de `/entrar`. */
  readonly anelDoToken: readonly (Uint8Array | null)[];
  /**
   * Quantos *proxies* de confiança há à frente. **Zero por omissão** — ver a
   * nota do módulo.
   */
  readonly proxiesDeConfianca?: number | undefined;
  /**
   * O relógio. **Injectável, e tem de o ser desde que as referências têm
   * validade.**
   *
   * O `cunharReferencia` e o `lerReferencia` comparam instantes, e um serviço
   * que lesse o relógio do sistema enquanto o `Registo` usa outro cunhava
   * bilhetes que ele próprio recusava. Em produção é `new Date()`; numa
   * bateria é o mesmo relógio falso de todas as outras peças, o que é também a
   * única maneira de medir a validade sem esperar trinta minutos.
   */
  readonly relogio?: (() => Date) | undefined;
  readonly log?: Logger | undefined;
}

/** Um `nonce` em hexadecimais: serve de `nonce` de CSP e casa a forma de `CHAVE`. */
function nonce(): string {
  return randomBytes(OCTETOS_DE_NONCE).toString("hex");
}

/**
 * O endereço de quem pediu, ou `null`.
 *
 * Ver a nota do módulo: com `proxiesDeConfianca` a zero o cabeçalho é ignorado.
 */
export function enderecoDoPedido(
  xff: string | undefined,
  enderecoDaLigacao: string | undefined,
  proxiesDeConfianca: number,
): string | null {
  if (proxiesDeConfianca <= 0) return enderecoDaLigacao ?? null;
  const saltos = (xff ?? "")
    .split(",")
    .map((s) => s.trim())
    .filter((s) => s !== "");
  // A contar **da direita**: o salto mais à direita é o que o *proxy* mais
  // próximo escreveu, e esse não é forjável por quem pede. Os da esquerda são.
  const indice = saltos.length - proxiesDeConfianca;
  if (indice < 0 || indice >= saltos.length) return enderecoDaLigacao ?? null;
  return saltos[indice] ?? null;
}

/** O mesmo, de um pedido do Hono. */
export function enderecoDaLigacao(
  c: { req: { header: (nome: string) => string | undefined }; env?: unknown },
  proxiesDeConfianca = 0,
): string | null {
  const ligacao = (c.env as { incoming?: { socket?: { remoteAddress?: string } } } | undefined)?.incoming?.socket?.remoteAddress;
  return enderecoDoPedido(c.req.header("x-forwarded-for"), ligacao, proxiesDeConfianca);
}

/** Levantado nunca: o tipo do corpo JSON que se aceita. */
type Corpo = Record<string, unknown>;

/** O tecto do corpo do registo e do guia, em octetos (*proposta*): o maior, o do registo, não chega a 4 KiB. */
export const CORPO_MAXIMO = 16 * 1024;

async function corpoJson(pedido: Request): Promise<Corpo> {
  const bruto = await lerJsonAte(pedido, CORPO_MAXIMO);
  return typeof bruto === "object" && bruto !== null ? (bruto as Corpo) : {};
}

/** Monta as rotas do ticket numa aplicação Hono. */
export function rotasDeInscricao(opcoes: OpcoesDasRotas): Hono {
  const app = new Hono();
  const proxies = opcoes.proxiesDeConfianca ?? 0;
  const relogio = opcoes.relogio ?? ((): Date => new Date());
  const log = opcoes.log;

  const ipDe = (c: Parameters<typeof enderecoDaLigacao>[0]): string | null => enderecoDaLigacao(c, proxies);

  app.get("/entrar", async (c) => {
    const n = nonce();
    try {
      verificarToken(c.req.query("c"), opcoes.anelDoToken, relogio);
    } catch (erro) {
      if (!(erro instanceof TokenInvalidoError)) throw erro;
      // O `outcome` e o `error_code` são campos da *allowlist* do KAM-068; o
      // *token* **não** entra em nenhum deles, e a `recusa` é um valor de lista
      // fechada. Ver `../../../packages/core-ts/src/logger/politica.ts`.
      log?.info({ outcome: "entrar_recusado", error_code: erro.recusa });
      return c.html(paginaDeRecusa(opcoes.documentos === true), 403, cabecalhos(n));
    }
    // **Pelo `registo` e não pelo `antiabuso` directamente**, e a diferença era
    // o defeito mais grave deste ficheiro: o `emitir` quer um `redeHmac`, e esta
    // linha passava-lhe o **prefixo de IP em claro**. Os dois lados usavam
    // espaços de chave disjuntos — quem consome a quota é o `Registo`, que faz o
    // HMAC —, pelo que a dificuldade servida era **sempre** a base, por muitos
    // casos que a rede tivesse aberto: a «prova de trabalho adaptativa» do
    // critério 7 era constante. E punha um identificador em claro numa chave de
    // contador, contra a regra do módulo. O `desafioPara` do `Registo`, que faz
    // a coisa certa, era **código morto**. Achado da revisão adversarial.
    const desafio = await opcoes.registo.desafioPara(ipDe(c));
    return c.html(
      paginaDeRegisto({
        desafio: desafio.desafio,
        dificuldade: desafio.dificuldade,
        nonce: n,
        chave: nonce(),
        token: c.req.query("c") ?? "",
        documentos: opcoes.documentos === true,
      }),
      200,
      cabecalhos(n),
    );
  });

  app.post("/api/registo", async (c) => {
    // Com o envio de SMS desligado não se abre um caso que ninguém pode acabar (KAM-574).
    if (!opcoes.otp.disponivel) return c.json({ erro: "sem_codigos" }, 503);
    const corpo = await corpoJson(c.req.raw);
    try {
      const aceite = await opcoes.registo.inscrever({
        token: corpo.token,
        nomeNegocio: corpo.nome_negocio,
        categoria: corpo.categoria,
        nif: corpo.nif,
        telefone: corpo.telefone,
        email: corpo.email,
        // A chave vem do cabeçalho **e** do corpo, nesta ordem: o cabeçalho é a
        // convenção HTTP (ADR-009) e o corpo é o que um cliente sem controlo
        // sobre cabeçalhos consegue mandar. Um dos dois, nunca os dois somados.
        chaveDeIdempotencia: c.req.header("idempotency-key") ?? corpo.chave,
        desafio: corpo.desafio,
        solucao: corpo.solucao,
        honeypot: corpo.honeypot,
        ip: ipDe(c),
        dispositivo: corpo.dispositivo,
      });
      log?.info({ outcome: "registo_aceite" });
      // **Os três campos do `Aceite` e nem um a mais.** Acrescentar aqui um
      // `novo`, um `onboarding_id` nu ou uma mensagem por caminho é desfazer o
      // critério 9 — ver o cabeçalho do `registo.ts` do pacote.
      return c.json(
        {
          referencia: aceite.referencia,
          validade_segundos: aceite.validadeSegundos,
          digitos: aceite.digitos,
        },
        200,
      );
    } catch (erro) {
      if (!(erro instanceof RegistoRecusado)) throw erro;
      log?.info({ outcome: "registo_recusado", error_code: erro.codigo });
      return c.json({ erro: erro.codigo }, erro.estadoHttp);
    }
  });

  app.post("/api/otp/reenviar", async (c) => {
    const corpo = await corpoJson(c.req.raw);
    const id = idDaReferencia(corpo.referencia, opcoes.anelDaAssinatura, relogio);
    if (id === null) return c.json({ erro: "token" }, 403);
    if (!opcoes.otp.disponivel) return c.json({ erro: "sem_codigos" }, 503);
    const telefone = await opcoes.registo.telefoneDoCaso(id);
    if (telefone === null) return c.json({ erro: "indisponivel" }, 503);
    const resultado = await opcoes.otp.enviar(id, telefone);
    if (!resultado.enviado) {
      log?.info({ outcome: "otp_recusado", error_code: resultado.recusa });
      return c.json({ erro: "limite" }, 429);
    }
    // O instante não sai, pela razão do `validadeSegundos` do `Aceite`: aqui ele
    // não é oráculo nenhum (quem chama já tem bilhete), mas duas superfícies a
    // dizer a mesma coisa de duas maneiras divergem na primeira alteração.
    return c.json({ validade_segundos: opcoes.otp.ttlMinutos * 60 }, 200);
  });

  app.post("/api/otp/verificar", async (c) => {
    const corpo = await corpoJson(c.req.raw);
    const id = idDaReferencia(corpo.referencia, opcoes.anelDaAssinatura, relogio);
    if (id === null) return c.json({ erro: "token" }, 403);
    // Antes de conferir: se o dono trocar de número entretanto, a sessão que daqui sair é mais velha do que a troca e cai (KAM-545).
    const antes = relogio();
    const veredicto: Veredicto = await opcoes.otp.verificar(id, corpo.codigo);
    log?.info({ outcome: `otp_${veredicto}`, error_code: veredicto });
    if (veredicto !== "acertou") return c.json({ veredicto }, 200);
    let concluiu: boolean;
    try {
      concluiu = await opcoes.registo.concluirOtp(id);
    } catch (erro) {
      if (!(erro instanceof RegistoRecusado)) throw erro;
      log?.warn({ outcome: "registo_por_concluir", error_code: erro.codigo });
      return c.json({ erro: erro.codigo }, erro.estadoHttp);
    }
    // Outro registo deste NIF provou primeiro (KAM-662). Responde-se como a quem já não tem código válido: dizer a razão era
    // dizer que o NIF tem dono.
    if (!concluiu) {
      log?.info({ outcome: "registo_nif_ja_provado" });
      return c.json({ veredicto: "sem_desafio" satisfies Veredicto }, 200);
    }
    const chave = opcoes.anelDaAssinatura[0];
    if (!(chave instanceof Uint8Array)) return c.json({ erro: "indisponivel" }, 503);
    // **A sessão é cunhada aqui e só aqui.** O bilhete que o cliente trouxe tem
    // outro separador de domínio e não serve de cookie — ver o `sessao.ts` do
    // pacote. É esta linha que faz a posse do telefone ser condição de entrada.
    c.header("Set-Cookie", cabecalhoDoCookie(cunharReferencia("sessao", id, chave, () => antes)));
    return c.json({ veredicto }, 200);
  });

  app.post("/api/actividade", async (c) => {
    const corpo = await corpoJson(c.req.raw);
    // **Só a sessão, e aceitava também o bilhete.** O bilhete «não autentica
    // ninguém» por desenho, e no caminho de recuperação do critério 8 ele está
    // nas mãos de quem submeteu o formulário — que pode não ser o dono: com ele
    // aceite aqui, essa pessoa **escrevia** no `owner_active_seconds` do caso de
    // outra. Uma escrita autorizada por uma referência que não autentica é uma
    // contradição, e a resposta certa é recusá-la. Achado da revisão adversarial.
    //
    // O preço, dito: o tempo **antes** do OTP deixa de ser medido, porque antes
    // dele não há dono provado. É a parte do critério 10 que fica por medir, e
    // está nomeada na secção de verificação do bloco.
    const id = await opcoes.registo.casoDaSessao(c.req.header("cookie"));
    if (id === null) return c.json({ erro: "token" }, 403);
    void corpo;
    const batida = await opcoes.actividade.bater(id);
    if (batida === null) return c.json({ erro: "token" }, 404);
    return c.json({ somados: batida.somados, total: batida.total }, 200);
  });

  return app;
}

function idDaReferencia(
  bruto: unknown,
  anel: readonly (Uint8Array | null)[],
  relogio: () => Date,
): string | null {
  try {
    return lerReferencia("ticket", bruto, anel, relogio);
  } catch (erro) {
    if (erro instanceof ReferenciaInvalidaError) return null;
    throw erro;
  }
}
