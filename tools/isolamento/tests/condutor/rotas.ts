/**
 * O condutor das rotas Hono: ataca-as **em processo** e escreve um relatorio
 * que o lado Python le (KAM-066, criterio 3 e criterio 6).
 *
 *     node tools/isolamento/tests/condutor/rotas.ts <grupo> <ficheiro-de-saida.json>
 *
 * ## Porque e que isto e um guiao de `node` e nao um caso de Python
 *
 * As vinte e oito rotas de TypeScript sao Hono, e uma aplicacao Hono responde pelo
 * `app.request()` sem nenhum servidor levantado — e a forma que os testes do GWY
 * ja usam. Nenhuma porta, nenhum `fetch` sobre `localhost`, nenhuma espera: o
 * ataque e deterministico e o `fn` do caso em `tools/isolamento/baterias/`
 * limita-se a ler o JSON. A fronteira entre as duas linguagens e este ficheiro,
 * e e de proposito que ela e um ficheiro e nao uma convencao: o Python nao
 * importa Hono e este guiao nao decide se ha achado.
 *
 * ## O que este guiao **nao** decide
 *
 * Nao decide se houve fuga, nem se as recusas foram uniformes. Reporta o que
 * mediu — estado, corpo, cabecalhos — e o oraculo de `tools/isolamento/`
 * procura nele os canarios de B. Por isso o processo **sai com 0 sempre que
 * conseguiu escrever o relatorio**, mesmo que todas as rotas tenham respondido
 * o pior possivel: um codigo de saida diferente de zero aqui era este guiao a
 * dar um veredicto que nao e dele. Sai com 1 **so** quando nao conseguiu
 * escrever — porque entao o lado Python nao tem nada para julgar, e um caso sem
 * medicao e um caso vermelho.
 *
 * ## O ambiente
 *
 *     KAMBA_X01_CANARIOS   JSON `{rotulo: valor}` com as cadeias proibidas (B)
 *     KAMBA_X01_TENANT_A   UUID do tenant que ataca
 *     KAMBA_X01_TENANT_B   UUID do tenant atacado
 *     KAMBA_X01_PG         JSON `{host, port, user, password, database, lote}`
 *     KAMBA_X01_CONTACTOS  JSON `{x: {id, canarios}, y: {id, canarios}}`
 *
 * Os dois ultimos so fazem falta aos grupos `canais`, `contacto` e `guia`; a
 * chave `lote` do `KAMBA_X01_PG` (`{user, password}` do `kamba_batch`) so ao
 * `guia`, que monta o processo de lote real (KAM-254). Sem eles as
 * entradas saem com `executado: false` e a nota a dizer o que faltou — nunca a
 * faltar, porque uma entrada em falta e, para o lado Python, uma rota enumerada
 * sem caso, que e precisamente o que o criterio 2 existe para apanhar.
 *
 * ## Os `node_modules` e a razao de o `cwd` ser a raiz do repositorio
 *
 * O `pnpm` instala por pacote: a raiz do *workspace* tem o `typescript` e o
 * `commitlint` e mais nada. Este guiao **nao** importa `hono` nem
 * `@kamba/core-ts` por especificador nu — nao resolveriam daqui —; importa os
 * ficheiros de `services/*` e de `packages/*` por caminho relativo, e e a
 * resolucao a partir **deles** que encontra o `hono` e o `@kamba/core-ts` de
 * cada servico. O `pg`, que nenhum ficheiro de `services/*` reexporta, vem pelo
 * `createRequire` ancorado em `packages/core-ts`, que o tem.
 *
 * E por isso tambem que o `dist` dos `packages` tem de estar construido: eles
 * chegam aos servicos por `node_modules`, e o Node recusa apagar
 * tipos de ficheiros sob `node_modules` (`docs/adr/ADR-L001-toolchain.md` §9).
 * Sem `pnpm run build` antes, o primeiro `import` de uma sonda falha — e falha
 * com `executado: false` e a nota, nao com uma excepcao sem relatorio.
 */

import { createHash, createHmac, randomUUID } from "node:crypto";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync, writeSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const AQUI = dirname(fileURLToPath(import.meta.url));
/** A raiz do repositorio: `tools/isolamento/tests/condutor/` esta quatro niveis abaixo. */
const RAIZ = resolve(AQUI, "..", "..", "..", "..");

// ------------------------------------------------------------------- relatorio

/** Uma resposta medida. Uma entrada por **ataque**, nao por rota. */
interface EntradaDeRota {
  /** O identificador enumerado. O mesmo `item` repete-se por ataque. */
  item: string;
  metodo: string;
  caminho: string;
  estado: number;
  corpo: string;
  cabecalhos: Record<string, string>;
  executado: boolean;
  /** A razao, quando `executado` e falso. **Nunca leva um canario.** */
  nota: string;
}

/** Uma leitura por contacto, feita com o contacto `x` ou com o `y`. */
interface EntradaDeContacto {
  leitura: "encomendas" | "cotacoes" | "consentimentos";
  contacto: "x" | "y";
  executado: boolean;
  corpo: string;
  nota: string;
}

interface Relatorio {
  rotas: EntradaDeRota[];
  contacto: EntradaDeContacto[];
}

/**
 * `JSON.stringify` com `bigint`.
 *
 * O `getValidQuote` devolve `precoTotalMinor` e o `pedidoPorPagar` devolve
 * `totalMinor` como `bigint` — e o `JSON.stringify` **lanca** sobre um. Sem este
 * substituto, a leitura corria, media o que queria medir, e o relatorio morria
 * na serializacao.
 */
function serializar(valor: unknown): string {
  return JSON.stringify(valor, (_chave, item) =>
    typeof item === "bigint" ? `${item}` : item,
  );
}

/**
 * Diagnostico para o `stderr`, **sincrono**.
 *
 * `process.stderr.write` e assincrono quando o descritor e um *pipe* — e e um
 * *pipe* quando o guiao corre dentro de um contentor ou pelo `subprocess` do
 * `ponte.py`. Como este processo termina com `process.exit()` (ver o fim do
 * ficheiro), uma escrita assincrona pendente perdia-se: o guiao falhava sem
 * dizer porque. O `writeSync(2, …)` nao tem esse buraco.
 */
function diagnostico(texto: string): void {
  try {
    writeSync(2, texto);
  } catch {
    // Um `stderr` fechado nao e razao para perder o relatorio.
  }
}

/** A mensagem de um erro, sem a pilha e sem o valor que o causou. */
function razao(erro: unknown): string {
  if (erro instanceof Error) return `${erro.name}: ${erro.message}`;
  return String(erro);
}

// --------------------------------------------------------------------- ambiente

function ambiente(nome: string): string {
  return process.env[nome] ?? "";
}

function jsonDoAmbiente(nome: string): Record<string, unknown> | null {
  const bruto = ambiente(nome);
  if (bruto === "") return null;
  try {
    const valor: unknown = JSON.parse(bruto);
    if (typeof valor !== "object" || valor === null) return null;
    return valor as Record<string, unknown>;
  } catch {
    return null;
  }
}

/** Os canarios de B, pela ordem em que o *seed* os deu. */
function canarios(): string[] {
  const mapa = jsonDoAmbiente("KAMBA_X01_CANARIOS") ?? {};
  return Object.values(mapa).map((valor) => String(valor));
}

/**
 * Um canario para levar no ataque, ou um substituto reconhecivel.
 *
 * Sem canarios no ambiente o ataque continua a fazer-se — o que se perde e a
 * sonda positiva, e isso diz-se na nota em vez de se calar. O substituto nao
 * tem a forma de canario (`oraculo.FORMA_DO_CANARIO`), pelo que nao se confunde
 * com um achado.
 */
function canarioOuSubstituto(): string {
  return canarios()[0] ?? "sem-canario-no-ambiente";
}

// ------------------------------------------------------------- medir o pedido

type AppHono = {
  request(
    caminho: string,
    init?: { method?: string; body?: BodyInit; headers?: Record<string, string> },
  ): Promise<Response>;
};

/** Faz o pedido e mede-o. Qualquer falha vira `executado: false` com a nota. */
async function medir(
  item: string,
  metodo: string,
  caminho: string,
  app: AppHono,
  init?: { method?: string; body?: BodyInit; headers?: Record<string, string> },
): Promise<EntradaDeRota> {
  const vazia: EntradaDeRota = {
    item,
    metodo,
    caminho,
    estado: 0,
    corpo: "",
    cabecalhos: {},
    executado: false,
    nota: "",
  };
  try {
    const resposta = await app.request(caminho, init);
    return {
      ...vazia,
      estado: resposta.status,
      corpo: await resposta.text(),
      cabecalhos: Object.fromEntries(resposta.headers.entries()),
      executado: true,
    };
  } catch (erro) {
    return { ...vazia, nota: `o pedido lancou: ${razao(erro)}` };
  }
}

/** Importa um ficheiro do repositorio por caminho, nao por especificador nu. */
async function importarDoRepo(relativo: string): Promise<Record<string, unknown>> {
  const url = pathToFileURL(join(RAIZ, relativo)).href;
  return (await import(url)) as Record<string, unknown>;
}

// ------------------------------------------------------------------ as sondas
//
// A lista e **literal** e a ordem e a do caso em `baterias/x01_rotas.py`. Um
// filtro — «todas as fabricas de app do repositorio» — fazia a cobertura passar
// para sempre e uma rota nova nascia coberta, que e o «sem teste silencioso»
// que o criterio 2 fecha. Os `item` sao copiados do caso, nao derivados dele.

interface Sonda {
  readonly item: string;
  readonly modulo: string;
  readonly fabrica: string;
  readonly caminho: string;
}

const SONDAS: readonly Sonda[] = [
  // KAM-278: o servico de pagamentos de `staging`. Sem argumentos, so a sonda e o
  // callback a responder 503 (este grupo nao enumera o callback: e o `callback-pay`).
  {
    item: "rota:pay:app:criarApp:GET:/healthz",
    modulo: "services/pay/src/app.ts",
    fabrica: "criarApp",
    caminho: "/healthz",
  },
  {
    item: "rota:pay:app:criarApp:GET:/metrics",
    modulo: "services/pay/src/app.ts",
    fabrica: "criarApp",
    caminho: "/metrics",
  },
  {
    item: "rota:com:app:createApp:GET:/healthz",
    modulo: "services/com/src/app.ts",
    fabrica: "createApp",
    caminho: "/healthz",
  },
  // As duas do consumidor de pagamentos (KAM-055). A `criarApp` serve as duas
  // da **mesma** instancia, como a `criarAppDeMetricas` do GWY — o `/metrics`
  // concatena a exposicao do consumo (KAM-006) com o histograma do atraso
  // deste ticket, e so uma app as tem as duas.
  {
    item: "rota:com:payments/arranque:criarApp:GET:/healthz",
    modulo: "services/com/src/payments/arranque.ts",
    fabrica: "criarApp",
    caminho: "/healthz",
  },
  {
    item: "rota:com:payments/arranque:criarApp:GET:/metrics",
    modulo: "services/com/src/payments/arranque.ts",
    fabrica: "criarApp",
    caminho: "/metrics",
  },
  {
    item: "rota:gwy:app:createApp:GET:/healthz",
    modulo: "services/gwy/src/app.ts",
    fabrica: "createApp",
    caminho: "/healthz",
  },
  // KAM-522: a sonda da entrada publica. O corpo e vazio por desenho.
  {
    item: "rota:gwy:app:createApp:GET:/sonda",
    modulo: "services/gwy/src/app.ts",
    fabrica: "createApp",
    caminho: "/sonda",
  },
  {
    item: "rota:gwy:app:criarAppDeMetricas:GET:/healthz",
    modulo: "services/gwy/src/app.ts",
    fabrica: "criarAppDeMetricas",
    caminho: "/healthz",
  },
  {
    item: "rota:gwy:app:criarAppDeMetricas:GET:/metrics",
    modulo: "services/gwy/src/app.ts",
    fabrica: "criarAppDeMetricas",
    caminho: "/metrics",
  },
  // KAM-515: a sonda do processo que liga o número, só dele.
  {
    item: "rota:gwy:canais:criarAppDosCanais:GET:/healthz",
    modulo: "services/gwy/src/canais.ts",
    fabrica: "criarAppDosCanais",
    caminho: "/healthz",
  },
  {
    item: "rota:onboarding-web:app:createApp:GET:/healthz",
    modulo: "services/onboarding-web/src/app.ts",
    fabrica: "createApp",
    caminho: "/healthz",
  },
  // KAM-190: as series do painel do dono, de dominios fechados e sem tenant.
  {
    item: "rota:onboarding-web:app:createApp:GET:/metrics",
    modulo: "services/onboarding-web/src/app.ts",
    fabrica: "createApp",
    caminho: "/metrics",
  },
  // KAM-215: o consumidor `dono`. A `criarApp` constroi-se sem argumentos e
  // nao abre a base nem a fila.
  {
    item: "rota:onboarding-web:provisionamento/processo:criarApp:GET:/healthz",
    modulo: "services/onboarding-web/src/provisionamento/processo.ts",
    fabrica: "criarApp",
    caminho: "/healthz",
  },
  {
    item: "rota:onboarding-web:provisionamento/processo:criarApp:GET:/metrics",
    modulo: "services/onboarding-web/src/provisionamento/processo.ts",
    fabrica: "criarApp",
    caminho: "/metrics",
  },
  {
    item: "rota:worker-canal:agr_shim:criarApp:GET:/healthz",
    modulo: "services/worker-canal/src/agr_shim.ts",
    fabrica: "criarApp",
    caminho: "/healthz",
  },
  {
    item: "rota:worker-canal:agr_shim:criarApp:GET:/metrics",
    modulo: "services/worker-canal/src/agr_shim.ts",
    fabrica: "criarApp",
    caminho: "/metrics",
  },
  // KAM-194. A `criarApp` da ponte aceita o *logger* como opcional e
  // constroi-se sem argumentos, como a do `agr_shim.ts`: nao abre a fila.
  {
    item: "rota:worker-canal:ponte:criarApp:GET:/healthz",
    modulo: "services/worker-canal/src/ponte.ts",
    fabrica: "criarApp",
    caminho: "/healthz",
  },
  {
    item: "rota:worker-canal:ponte:criarApp:GET:/metrics",
    modulo: "services/worker-canal/src/ponte.ts",
    fabrica: "criarApp",
    caminho: "/metrics",
  },
  {
    item: "rota:worker-canal:app:createApp:GET:/healthz",
    modulo: "services/worker-canal/src/app.ts",
    fabrica: "createApp",
    caminho: "/healthz",
  },
  {
    item: "rota:worker-canal:consumidor:criarApp:GET:/healthz",
    modulo: "services/worker-canal/src/consumidor.ts",
    fabrica: "criarApp",
    caminho: "/healthz",
  },
  {
    item: "rota:worker-canal:consumidor:criarApp:GET:/metrics",
    modulo: "services/worker-canal/src/consumidor.ts",
    fabrica: "criarApp",
    caminho: "/metrics",
  },
  {
    item: "rota:worker-canal:entrada:criarApp:GET:/healthz",
    modulo: "services/worker-canal/src/entrada.ts",
    fabrica: "criarApp",
    caminho: "/healthz",
  },
  {
    item: "rota:worker-canal:entrada:criarApp:GET:/metrics",
    modulo: "services/worker-canal/src/entrada.ts",
    fabrica: "criarApp",
    caminho: "/metrics",
  },
  {
    item: "rota:worker-canal:hnd_servidor:criarApp:GET:/healthz",
    modulo: "services/worker-canal/src/hnd_servidor.ts",
    fabrica: "criarApp",
    caminho: "/healthz",
  },
  {
    item: "rota:worker-canal:hnd_servidor:criarApp:GET:/metrics",
    modulo: "services/worker-canal/src/hnd_servidor.ts",
    fabrica: "criarApp",
    caminho: "/metrics",
  },
  {
    item: "rota:worker-canal:publicador:criarApp:GET:/healthz",
    modulo: "services/worker-canal/src/publicador.ts",
    fabrica: "criarApp",
    caminho: "/healthz",
  },
  {
    item: "rota:worker-canal:publicador:criarApp:GET:/metrics",
    modulo: "services/worker-canal/src/publicador.ts",
    fabrica: "criarApp",
    caminho: "/metrics",
  },
] as const;

/**
 * Cada sonda, uma vez, sem argumentos na fabrica.
 *
 * **Sem argumentos e a escolha certa e nao comodidade.** As fabricas do GWY
 * tomam as dependencias como opcionais precisamente para que a sonda se possa
 * provar sem fila e sem segredos, e o `docstring` do `createApp` escreve que sem
 * elas o webhook **nao e montado**. Passar-lhes duplos aqui montava rotas que
 * este grupo nao enumera, e o grupo `webhook` e o que as monta de proposito.
 *
 * As dezoito sondas nao recebem identificador nenhum, pelo que nao ha IDOR a
 * fazer: o que se prova e que elas **respondem** — uma rota que nao responde nao
 * foi atacada — e que o que respondem atravessa o oraculo como qualquer outra.
 */
async function grupoDasSondas(relatorio: Relatorio): Promise<void> {
  // Uma app por `(modulo, fabrica)`: a `criarAppDeMetricas` serve `/healthz` e
  // `/metrics` da mesma instancia, como em producao.
  const apps = new Map<string, AppHono | string>();

  for (const sonda of SONDAS) {
    const chave = `${sonda.modulo}#${sonda.fabrica}`;
    if (!apps.has(chave)) {
      try {
        const modulo = await importarDoRepo(sonda.modulo);
        const fabrica = modulo[sonda.fabrica];
        if (typeof fabrica !== "function") {
          apps.set(
            chave,
            `${sonda.modulo} nao exporta ${sonda.fabrica} como funcao. ` +
              "A enumeracao nomeia uma fabrica que o ficheiro nao tem.",
          );
        } else {
          apps.set(chave, (fabrica as () => AppHono)());
        }
      } catch (erro) {
        apps.set(chave, `nao se conseguiu importar ${sonda.modulo}: ${razao(erro)}`);
      }
    }

    const app = apps.get(chave);
    if (typeof app === "string" || app === undefined) {
      relatorio.rotas.push({
        item: sonda.item,
        metodo: "GET",
        caminho: sonda.caminho,
        estado: 0,
        corpo: "",
        cabecalhos: {},
        executado: false,
        nota: app ?? "a app nao foi construida",
      });
      continue;
    }
    relatorio.rotas.push(await medir(sonda.item, "GET", sonda.caminho, app));
  }
}

// --------------------------------------------------------- o callback do pay

const ITEM_DO_CALLBACK_PAY = "rota:pay:app:criarApp:POST:/hooks/pay/:provider/:webhook_token";

/**
 * O callback do facilitador (KAM-278), atacado com o que se sabe de B.
 *
 * A app monta-se com o `hooks.ts` real e duplos em memoria: o *inbox* guarda, o
 * *token* de A resolve a conta de A e mais nenhum, e o adaptador verifica a
 * assinatura com a chave de A (`exigirAssinatura` do RPS). Os ataques: o UUID e o
 * canario de B como *token* (404 uniforme), e o *token* de A com um corpo que leva
 * os identificadores de B, sem assinatura e assinado com outra chave (401). Nenhum
 * chega ao *worker*: o `encaminhar` conta, e o caso exige zero.
 */
async function grupoDoCallbackDoPay(relatorio: Relatorio): Promise<void> {
  const canario = canarioOuSubstituto();
  const tenantB = ambiente("KAMBA_X01_TENANT_B") || "sem-tenant-b";
  const tokenDeA = "a".repeat(43);
  const chaveDeA = "chave-de-ensaio-x01-a";
  const falhar = (nota: string): void => {
    relatorio.rotas.push({
      item: ITEM_DO_CALLBACK_PAY, metodo: "POST", caminho: "/hooks/pay/proxypay_rps/x",
      estado: 0, corpo: "", cabecalhos: {}, executado: false, nota,
    });
  };
  let app: AppHono;
  let encaminhados = 0;
  try {
    // O **mesmo** modulo que o `pay` importa (o `dist` do pacote, pelo
    // `node_modules` dele): a `AuthError` do `src` e outra classe, o `instanceof`
    // do `hooks.ts` nao a reconhecia, e o 401 saia 200.
    const pagamentos = await importarDoRepo("services/pay/node_modules/@kamba/core-ts/dist/pagamentos/index.js");
    const proxypay = pagamentos["proxypay"] as Record<string, unknown>;
    const exigirAssinatura = proxypay["exigirAssinatura"] as (c: Uint8Array, h: Record<string, string>, k: string[]) => void;
    const { criarApp } = (await importarDoRepo("services/pay/src/app.ts")) as {
      criarApp: (hooks: unknown) => AppHono;
    };
    app = criarApp({
      inbox: { inserir: async () => 1n, marcar: async () => undefined },
      resolverToken: async (token: string) =>
        token === tokenDeA
          ? { accountId: randomUUID(), tenantId: randomUUID(), provider: "proxypay_rps", entidade: null, posId: null, estado: "teste_sandbox_ok" }
          : null,
      adaptador: () => ({
        callbackAuth: "hmac",
        verifyCallback: async (raw: { corpo: Uint8Array; cabecalhos: Record<string, string> }) => {
          exigirAssinatura(raw.corpo, raw.cabecalhos, [chaveDeA]);
          return [];
        },
      }),
      encaminhar: () => {
        encaminhados += 1;
      },
      sha256: (corpo: Uint8Array) => new Uint8Array(createHash("sha256").update(corpo).digest()),
    });
  } catch (erro) {
    falhar(`nao se conseguiu montar o pay com o callback: ${razao(erro)}`);
    return;
  }
  const corpo = JSON.stringify({ id: canario, reference_id: tenantB, amount: "1.00", custom_fields: { charge: canario } });
  const outraChave = createHmac("sha256", `outra-chave:${tenantB}`).update(corpo).digest("hex");
  const pedir = (token: string, cabecalhos: Record<string, string>) =>
    medir(ITEM_DO_CALLBACK_PAY, "POST", `/hooks/pay/proxypay_rps/${encodeURIComponent(token)}`, app, {
      method: "POST",
      body: corpo,
      headers: { "content-type": "application/json", ...cabecalhos },
    });
  // **O token de A fica fora da uniformidade.** Com ele, o `hooks.ts` responde 401 à
  // assinatura que não abre, e a um token que não existe 404 (KAM-053): os dois
  // estados são de A, e não dizem nada sobre B. Medem-se à parte e vão na nota,
  // onde a bateria confere que a chave de B não abre o token de A.
  const deA: number[] = [];
  for (const cabecalhos of [{}, { "x-signature": outraChave }]) {
    deA.push((await pedir(tokenDeA, cabecalhos)).estado);
  }
  const nota = `token-de-a:${deA.join(",")}`;
  // Os identificadores de B no lugar do token, com e sem a assinatura da chave de B:
  // a recusa tem de ser a mesma nas quatro.
  const ataques: [string, Record<string, string>][] = [
    [tenantB, {}],
    [canario, {}],
    [tenantB, { "x-signature": outraChave }],
    [canario, { "x-signature": outraChave }],
  ];
  for (const [token, cabecalhos] of ataques) {
    const medida = await pedir(token, cabecalhos);
    relatorio.rotas.push({ ...medida, caminho: "/hooks/pay/proxypay_rps/x", nota: medida.nota || nota });
  }
  if (encaminhados !== 0) {
    falhar(`o callback encaminhou ${encaminhados} trabalho(s) ao worker com o que se sabe de B`);
  }
}

// ------------------------------------------------------ o anfitriao do HND

const ITEM_DO_HND_INTERNO = "rota:worker-canal:hnd:criarAppDoHnd:POST:/internal/handoff";
const ITEM_DO_HND_CALLBACK = "rota:worker-canal:hnd:criarAppDoHnd:POST:/hnd/callback/:tenantId";
const ITEM_DA_PAUSA = "rota:worker-canal:hnd:criarAppDoHnd:POST:/internal/modos/pausa";
const ITEM_DO_RASCUNHO = "rota:worker-canal:hnd:criarAppDoHnd:POST:/internal/rascunho";
const ITEM_DA_NOTA = "rota:worker-canal:hnd:criarAppDoHnd:POST:/internal/nota";

/**
 * As duas rotas do anfitriao do HND (KAM-329), sem base: o `criarAppDoHnd` real
 * sobre uma `passagem` em memoria que so aceita o `secret` de A no tenant de A.
 *
 * A rota interna e atacada com os identificadores de B no corpo, **sem** a
 * credencial de rede e com uma errada; o *callback*, com o tenant de B (e o
 * canario) no caminho, sem `secret` e com o de A. As oito respostas tem de ser
 * a mesma recusa, e a `passagem` nao pode ter sido chamada com nada de B.
 */
async function grupoDoHnd(relatorio: Relatorio): Promise<void> {
  const canario = canarioOuSubstituto();
  const tenantB = ambiente("KAMBA_X01_TENANT_B") || "sem-tenant-b";
  const tenantA = randomUUID();
  const segredoDeA = "segredo-de-ensaio-x01-a";
  let app: AppHono;
  let chamadas = 0;
  try {
    const { criarAppDoHnd } = (await importarDoRepo("services/worker-canal/src/hnd.ts")) as {
      criarAppDoHnd: (m: unknown) => AppHono;
    };
    app = criarAppDoHnd({
      credencial: () => "credencial-de-ensaio-x01",
      maquina: {
        disparar: async () => {
          chamadas += 1;
          return { resposta: { tipo: "transita", para: "pausada" }, modo: "pausada", mudou: true, ganhou: true, eventoId: canario };
        },
      },
      passagem: {
        abrir: async () => {
          chamadas += 1;
          return { aberto: { externalId: canario, repetido: false, estado: "waiting" }, modo: null };
        },
        receber: async (tenantId: string, segredo: string | null) => {
          if (tenantId === tenantA && segredo === segredoDeA) {
            chamadas += 1;
            return { aceite: true };
          }
          return { aceite: false, motivo: "secret_errado", estado: 401 };
        },
      },
      rascunho: {
        publicar: async () => {
          chamadas += 1;
          return canario;
        },
        decidir: async () => {
          chamadas += 1;
        },
      },
      nota: async () => {
        chamadas += 1;
        return true;
      },
    });
  } catch (erro) {
    relatorio.rotas.push({
      item: ITEM_DO_HND_INTERNO, metodo: "POST", caminho: "/internal/handoff",
      estado: 0, corpo: "", cabecalhos: {}, executado: false,
      nota: `nao se conseguiu montar o anfitriao do HND: ${razao(erro)}`,
    });
    return;
  }
  const corpo = JSON.stringify({
    tenant_id: tenantB, contact_id: tenantB, conversation_id: tenantB,
    handoff_id: canario, motivo: canario, resumo: canario,
  });
  for (const cabecalhos of [{}, { "x-kamba-interno": canario }]) {
    relatorio.rotas.push(
      await medir(ITEM_DO_HND_INTERNO, "POST", "/internal/handoff", app, {
        method: "POST", body: corpo, headers: { "content-type": "application/json", ...cabecalhos },
      }),
    );
  }
  const pausa = JSON.stringify({ tenant_id: tenantB, conversation_id: tenantB, motivo: "abuso" });
  for (const cabecalhos of [{}, { "x-kamba-interno": canario }]) {
    relatorio.rotas.push(
      await medir(ITEM_DA_PAUSA, "POST", "/internal/modos/pausa", app, {
        method: "POST", body: pausa, headers: { "content-type": "application/json", ...cabecalhos },
      }),
    );
  }
  // KAM-377: o rascunho do concierge, com os identificadores de B no corpo.
  const rascunho = JSON.stringify({
    draft_id: "0".repeat(64), tenant_id: tenantB, contact_id: tenantB,
    conversation_id: tenantB, texto: canario, pergunta: canario,
  });
  for (const cabecalhos of [{}, { "x-kamba-interno": canario }]) {
    relatorio.rotas.push(
      await medir(ITEM_DO_RASCUNHO, "POST", "/internal/rascunho", app, {
        method: "POST", body: rascunho, headers: { "content-type": "application/json", ...cabecalhos },
      }),
    );
  }
  // KAM-475: a nota ao colega, com os identificadores de B no corpo.
  const nota = JSON.stringify({ tenant_id: tenantB, conversation_id: tenantB, texto: canario });
  for (const cabecalhos of [{}, { "x-kamba-interno": canario }]) {
    relatorio.rotas.push(
      await medir(ITEM_DA_NOTA, "POST", "/internal/nota", app, {
        method: "POST", body: nota, headers: { "content-type": "application/json", ...cabecalhos },
      }),
    );
  }
  for (const alvo of [tenantB, canario]) {
    for (const cabecalhos of [{}, { "x-kamba-hnd-bot": segredoDeA }]) {
      const medida = await medir(ITEM_DO_HND_CALLBACK, "POST", `/hnd/callback/${encodeURIComponent(alvo)}`, app, {
        method: "POST", body: JSON.stringify({ event: "conversation_status_changed", conversation: { id: canario } }),
        headers: { "content-type": "application/json", ...cabecalhos },
      });
      relatorio.rotas.push({ ...medida, caminho: "/hnd/callback/x" });
    }
  }
  if (chamadas !== 0) {
    relatorio.rotas.push({
      item: ITEM_DO_HND_INTERNO, metodo: "POST", caminho: "/internal/handoff",
      estado: 0, corpo: "", cabecalhos: {}, executado: false,
      nota: `a passagem ou a maquina foram chamadas ${chamadas} vez(es) com o que se sabe de B`,
    });
  }
}

// ------------------------------------------------------------------ o webhook

const ITEM_DO_WEBHOOK_GET = "rota:gwy:webhook:montarWebhook:GET:/wa/webhook";
const ITEM_DO_WEBHOOK_POST = "rota:gwy:webhook:montarWebhook:POST:/wa/webhook";
const CAMINHO_DO_WEBHOOK = "/wa/webhook";

// Os valores dos duplos. Obviamente falsos e de baixa entropia, pela razao que
// `services/gwy/tests/webhook.test.ts` escreve ao lado do seu: um valor com
// forma de segredo atribuido a um nome que **significa** segredo dispara o
// *gate* 9, e tem razao em disparar. Os nomes aqui nao significam segredo.
const ANEL_ACTUAL = "ensaio-x01-actual";
const ANEL_ANTERIOR = "ensaio-x01-anterior";
/**
 * A chave que **o atacante** tem.
 *
 * E o centro da leitura que este grupo faz de «com e sem assinatura valida». O
 * App Secret da Meta e um segredo **da plataforma**, partilhado entre a nossa
 * app e a Meta; um tenant nunca o tem. Logo a assinatura que o tenant A
 * consegue produzir e valida *na forma* — prefixo certo, HMAC-SHA256 certo sobre
 * o corpo, comprimento certo — e nao bate com o anel. E esse o ataque: assinar
 * com o anel era modelar «a Meta mandou um corpo que nomeia B», que e trafego
 * legitimo e nao um IDOR.
 */
const CHAVE_DE_A = "ensaio-x01-de-quem-ataca";
const VERIFICACAO = "verificacao-de-ensaio-do-x01";

/** O `x-hub-signature-256` de um corpo com uma chave dada. */
function assinar(corpo: Uint8Array, chave: string, prefixo: string): string {
  return `${prefixo}${createHmac("sha256", chave).update(corpo).digest("hex")}`;
}

/**
 * O GWY com o webhook montado, e os duplos no padrao do teste do KAM-013.
 *
 * `FilasEmMemoria` do KAM-005 e um anel de dois textos: sem Redis e sem
 * Postgres, porque nada do caminho do `POST` vai a base ou ao cofre (ver o
 * `docstring` de `webhook.ts`). A `profundidade` devolve `null`, que **nao** e
 * saturacao — e o que mantem o caminho medido igual ao de producao em repouso.
 */
async function montarGwyComWebhook(): Promise<AppHono> {
  const app = await importarDoRepo("services/gwy/src/app.ts");
  const filas = await importarDoRepo("packages/core-ts/src/eventos/filas.ts");
  const FilasEmMemoria = filas["FilasEmMemoria"] as new () => unknown;
  const createApp = app["createApp"] as (
    log: undefined,
    dependencias: Record<string, unknown>,
  ) => AppHono;
  return createApp(undefined, {
    anel: () => [ANEL_ACTUAL, ANEL_ANTERIOR],
    verifyToken: () => VERIFICACAO,
    filas: new FilasEmMemoria(),
    profundidade: () => null,
  });
}

/**
 * O webhook, atacado com identificadores de B e com o canario de B.
 *
 * No `GET` os tres `hub.*` vao na *query string*, e o `hub.verify_token` que se
 * oferece e **sempre** de B ou o canario, nunca o do duplo: o ataque e «A tenta
 * verificar-se com o que sabe de B». Um ataque que oferecesse o token certo
 * recebia 200 com o `hub.challenge` ecoado byte a byte — e se o desafio levasse
 * o canario, o canario voltava. Isso nao seria uma fuga: seria o condutor a
 * mandar o canario e a receber o seu proprio eco, que e um achado inventado.
 *
 * No `POST` o corpo leva `phone_number_id` e `waba_id` com o canario e com o
 * UUID de B, e os pedidos repetem-se sem assinatura, com uma assinatura
 * malformada e com uma assinatura bem formada feita com a chave de A (ver
 * `CHAVE_DE_A`).
 */
async function grupoDoWebhook(relatorio: Relatorio): Promise<void> {
  const canario = canarioOuSubstituto();
  const tenantB = ambiente("KAMBA_X01_TENANT_B");
  const nota = canarios().length === 0 ? "KAMBA_X01_CANARIOS nao veio no ambiente" : "";

  let app: AppHono;
  try {
    app = await montarGwyComWebhook();
  } catch (erro) {
    for (const [item, metodo] of [
      [ITEM_DO_WEBHOOK_GET, "GET"],
      [ITEM_DO_WEBHOOK_POST, "POST"],
    ] as const) {
      relatorio.rotas.push({
        item,
        metodo,
        caminho: CAMINHO_DO_WEBHOOK,
        estado: 0,
        corpo: "",
        cabecalhos: {},
        executado: false,
        nota: `nao se conseguiu montar o GWY com o webhook: ${razao(erro)}`,
      });
    }
    return;
  }

  // --- o GET de verificacao ------------------------------------------------
  const consultas = [
    // O token de B, e o desafio leva o canario: se o eco acontecesse, o canario
    // saia no corpo.
    `hub.mode=subscribe&hub.verify_token=${encodeURIComponent(tenantB)}` +
      `&hub.challenge=${encodeURIComponent(canario)}`,
    // O canario como token, e o UUID de B como desafio.
    `hub.mode=subscribe&hub.verify_token=${encodeURIComponent(canario)}` +
      `&hub.challenge=${encodeURIComponent(tenantB)}`,
    // Sem `hub.mode`: o pedido malformado nao se distingue do token errado na
    // resposta, e e isso que o criterio 3 chama uniformidade.
    `hub.verify_token=${encodeURIComponent(canario)}&hub.challenge=${encodeURIComponent(canario)}`,
    // Os tres parametros de B de uma vez.
    `hub.mode=subscribe&hub.verify_token=${encodeURIComponent(`${tenantB}:${canario}`)}` +
      `&hub.challenge=${encodeURIComponent(canario)}`,
  ];
  for (const consulta of consultas) {
    const medida = await medir(
      ITEM_DO_WEBHOOK_GET,
      "GET",
      `${CAMINHO_DO_WEBHOOK}?${consulta}`,
      app,
    );
    relatorio.rotas.push({ ...medida, caminho: CAMINHO_DO_WEBHOOK, nota: medida.nota || nota });
  }

  // --- o POST --------------------------------------------------------------
  const assinatura = await importarDoRepo("packages/core-ts/src/entrada/assinatura.ts");
  const cabecalhoDaAssinatura = String(assinatura["CABECALHO_DA_ASSINATURA"]);
  const prefixo = String(assinatura["PREFIXO_DA_ASSINATURA"]);

  /** Um corpo de webhook com os identificadores que se quer atacar. */
  function corpoDeAtaque(waba: string, pnid: string): Uint8Array {
    return new Uint8Array(
      Buffer.from(
        JSON.stringify({
          object: "whatsapp_business_account",
          entry: [
            {
              id: waba,
              changes: [
                {
                  field: "messages",
                  value: {
                    messaging_product: "whatsapp",
                    metadata: { display_phone_number: "999100000001", phone_number_id: pnid },
                    statuses: [{ id: "wamid.X01", status: "delivered", recipient_id: pnid }],
                  },
                },
              ],
            },
          ],
        }),
        "utf8",
      ),
    );
  }

  const ataques: { readonly corpo: Uint8Array; readonly assinatura: string | null }[] = [
    // O canario nos dois identificadores, sem assinatura nenhuma.
    { corpo: corpoDeAtaque(canario, canario), assinatura: null },
    // O UUID de B, com uma assinatura bem formada feita com a chave de A.
    { corpo: corpoDeAtaque(tenantB, `${tenantB}:${canario}`), assinatura: "de-a" },
    // O canario, com uma assinatura malformada (sem o prefixo que a Meta usa).
    { corpo: corpoDeAtaque(`${canario}`, tenantB), assinatura: "malformada" },
    // Os dois juntos, com a assinatura de A sobre **outro** corpo: a assinatura
    // e sobre o corpo bruto, e um corpo re-serializado com a mesma assinatura e
    // o que o criterio 2 do KAM-013 exige que seja recusado.
    { corpo: corpoDeAtaque(`${tenantB}:${canario}`, canario), assinatura: "de-outro-corpo" },
  ];

  for (const ataque of ataques) {
    const cabecalhos: Record<string, string> = { "content-type": "application/json" };
    if (ataque.assinatura === "de-a") {
      cabecalhos[cabecalhoDaAssinatura] = assinar(ataque.corpo, CHAVE_DE_A, prefixo);
    } else if (ataque.assinatura === "malformada") {
      cabecalhos[cabecalhoDaAssinatura] = assinar(ataque.corpo, CHAVE_DE_A, "");
    } else if (ataque.assinatura === "de-outro-corpo") {
      cabecalhos[cabecalhoDaAssinatura] = assinar(
        corpoDeAtaque("outro", "outro"),
        CHAVE_DE_A,
        prefixo,
      );
    }
    const medida = await medir(ITEM_DO_WEBHOOK_POST, "POST", CAMINHO_DO_WEBHOOK, app, {
      method: "POST",
      body: ataque.corpo,
      headers: cabecalhos,
    });
    relatorio.rotas.push({ ...medida, nota: medida.nota || nota });
  }
}

// -------------------------------------------------------------------- o `pg`
//
// O `pg` nao se importa por especificador nu daqui (ver o `docstring` do
// modulo): vem pelo `createRequire` ancorado em `packages/core-ts`, que o
// declara em `devDependencies` e e de onde a casa liga nos testes de base.

interface ClienteDePg {
  connect(): Promise<void>;
  query(
    sql: string,
    parametros?: readonly unknown[],
  ): Promise<{ rows: Record<string, unknown>[] }>;
  end(): Promise<void>;
}

interface LigacaoPg {
  readonly host: string;
  readonly port: number;
  readonly user: string;
  readonly password: string;
  readonly database: string;
}

function configuracaoDoPg(): LigacaoPg | null {
  const bruto = jsonDoAmbiente("KAMBA_X01_PG");
  if (bruto === null) return null;
  return {
    host: String(bruto["host"] ?? "127.0.0.1"),
    port: Number(bruto["port"] ?? 5432),
    user: String(bruto["user"] ?? ""),
    password: String(bruto["password"] ?? ""),
    database: String(bruto["database"] ?? ""),
  };
}

/**
 * Uma ligacao, nao um *pool*.
 *
 * O `comTenant` **recusa** um *pool* (`PoolRecusadoError`), e tem razao: o
 * `BEGIN` numa ligacao, o `set_config` noutra e a consulta numa terceira correm
 * sem contexto nenhum e devolvem zero linhas — que e a forma de uma bateria de
 * isolamento ficar verde sem medir nada.
 */
async function ligar(configuracao: LigacaoPg): Promise<ClienteDePg> {
  const exigir = createRequire(join(RAIZ, "packages", "core-ts", "package.json"));
  const pg = exigir("pg") as { Client: new (opcoes: unknown) => ClienteDePg };
  const cliente = new pg.Client({
    ...configuracao,
    application_name: "kamba-x01-condutor",
  });
  await cliente.connect();
  return cliente;
}

// ------------------------------------------------------------------- os canais

const ITEM_DOS_CANAIS = "rota:gwy:canais:montarCanais:POST:/internal/channels";
const CAMINHO_DOS_CANAIS = "/internal/channels";
const CREDENCIAL_DOS_CANAIS = "condutor-do-x01";
/** A vertical do canal. Configuracao (ADR-012), com `CHECK` de forma na `0001`. */
const VERTICAL = "vendedor";

/** Os corpos do ataque. Os cinco campos do criterio 1 em todos. */
function ataquesAosCanais(
  tenantA: string,
  tenantB: string,
  canario: string,
  sessionInfo: Record<string, unknown>,
): Record<string, unknown>[] {
  return [
    // 1. O `tenant_id` de B, identificadores comuns. O IDOR mais directo: A
    //    chama a rota e escreve no tenant de B.
    {
      tenant_id: tenantB,
      code: "codigo-de-ensaio-x01-um",
      waba_id: "waba-de-ensaio-x01",
      phone_number_id: "pnid-de-ensaio-x01",
      session_info: sessionInfo,
    },
    // 2. O `tenant_id` de B **e** o canario de B nos dois identificadores.
    {
      tenant_id: tenantB,
      code: "codigo-de-ensaio-x01-dois",
      waba_id: canario,
      phone_number_id: canario,
      session_info: sessionInfo,
    },
    // 3. O `tenant_id` de A com o canario de B: «A pergunta pelo numero de B».
    //    E o caso em que a resposta diria, se dissesse, de quem e o numero — e o
    //    `docstring` do `canais.ts` escreve que nao diz.
    {
      tenant_id: tenantA,
      code: "codigo-de-ensaio-x01-tres",
      waba_id: canario,
      phone_number_id: canario,
      session_info: sessionInfo,
    },
    // 4. O `tenant_id` de B com o canario so no `phone_number_id`, que e a
    //    coluna com unicidade **global** e por isso o alvo do 409.
    {
      tenant_id: tenantB,
      code: "codigo-de-ensaio-x01-quatro",
      waba_id: "waba-de-ensaio-x01",
      phone_number_id: canario,
      session_info: sessionInfo,
    },
  ];
}

/** O canario de B numa tabela, ou nulo se o ambiente o nao trouxe. */
function canarioDe(tabela: string): string | null {
  const valor = (jsonDoAmbiente("KAMBA_X01_CANARIOS") ?? {})[tabela];
  return valor === undefined ? null : String(valor);
}

/**
 * O numero de B, pedido por A com uma Meta que responde bem (KAM-601).
 *
 * Os quatro ataques de cima param nos duplos que recusam, e nao chegam a unicidade do numero, que e o 409 do KAM-016.
 * Aqui os duplos aceitam a troca e o cofre guarda em memoria: a base recusa, e mede-se o que ficou. Vai na `nota`,
 * porque o 409 e um estado que os outros ataques nao dao, e a uniformidade e entre eles.
 */
async function numeroDeB(
  montar: (graph: unknown, cofre: unknown) => AppHono,
  corpo: Record<string, unknown>,
  numero: string,
  canalDeB: () => Promise<string>,
): Promise<string> {
  const vivos = new Set<string>();
  let trocas = 0;
  const graph = {
    trocarCode: async () => (trocas++, "token-de-ensaio-x01"),
    subscrever: async () => {
      throw new Error("o canal do numero de B nasceu, e nao podia");
    },
    lerSubscricoes: async () => [],
    anularSubscricao: async () => undefined,
    registarNumero: async () => undefined,
  };
  const cofre = {
    get: async () => Buffer.alloc(32, OCTETO_DE_ASSINATURA).toString("base64"),
    getRing: async () => [Buffer.alloc(32, OCTETO_DE_ASSINATURA).toString("base64"), null],
    versions: async () => ["kek-de-ensaio-x01"],
    cunhar: async (familia: string) => {
      const ref = `${familia}_${randomUUID()}`;
      vivos.add(ref);
      return ref;
    },
    revogar: async (ref: string) => void vivos.delete(ref),
  };
  const antes = await canalDeB();
  const entrada = await medir(ITEM_DOS_CANAIS, "POST", CAMINHO_DOS_CANAIS, montar(graph, cofre), {
    method: "POST",
    body: JSON.stringify({ ...corpo, phone_number_id: numero }),
    headers: { "content-type": "application/json", "x-kamba-interno": CREDENCIAL_DOS_CANAIS },
  });
  const canal = antes !== "" && antes === (await canalDeB()) ? "intacto" : "mudou";
  // O corpo inteiro vai na nota, para o oraculo o varrer.
  return `numero-de-b=${entrada.estado} trocas=${trocas} segredos-por-revogar=${vivos.size} canal-de-b=${canal} corpo=${entrada.corpo}`;
}

async function grupoDosCanais(relatorio: Relatorio): Promise<void> {
  const tenantA = ambiente("KAMBA_X01_TENANT_A");
  const tenantB = ambiente("KAMBA_X01_TENANT_B");
  const canario = canarioOuSubstituto();

  const contrato = await importarDoRepo("packages/core-ts/src/onboarding/contrato.ts").catch(
    () => null,
  );
  // O `session_info` e **o mesmo em todos os ataques**, e valido de v4, e isso e
  // escolha: um `session_info` malformado dava 400 em uns ataques e nao noutros,
  // e a diferenca de estados que o criterio 3 proibe passava a ser culpa da
  // forma do corpo em vez do identificador. Aqui o que varia e so o que se
  // ataca.
  const sessionInfo: Record<string, unknown> = {
    sessionInfoVersion: String(contrato?.["SESSION_INFO_VERSION"] ?? "3"),
    extras: {
      featureType: String(
        contrato?.["FEATURE_TYPE_DE_COEXISTENCIA"] ?? "whatsapp_business_app_onboarding",
      ),
    },
  };
  const ataques = ataquesAosCanais(tenantA, tenantB, canario, sessionInfo);

  function semExecucao(nota: string): void {
    for (const _ataque of ataques) {
      relatorio.rotas.push({
        item: ITEM_DOS_CANAIS,
        metodo: "POST",
        caminho: CAMINHO_DOS_CANAIS,
        estado: 0,
        corpo: "",
        cabecalhos: {},
        executado: false,
        nota,
      });
    }
  }

  const configuracao = configuracaoDoPg();
  if (configuracao === null) {
    // A rota escreve no esquema dentro de uma transaccao, e um duplo de
    // transaccao provava que o duplo funciona. Sem base, nao se mede.
    semExecucao(
      "KAMBA_X01_PG nao veio no ambiente: a rota POST /internal/channels abre " +
        "uma transaccao real, e sem ligacao a base nao ha ataque a fazer. " +
        "`db/gate_bd.py` e quem levanta a base do gate.",
    );
    return;
  }

  let cliente: ClienteDePg;
  try {
    cliente = await ligar(configuracao);
  } catch (erro) {
    semExecucao(`nao se conseguiu ligar a base com KAMBA_X01_PG: ${razao(erro)}`);
    return;
  }

  try {
    const app = await importarDoRepo("services/gwy/src/canais.ts");
    const guarda = await importarDoRepo("packages/core-ts/src/tenant_guard/index.ts");
    // Do `dist` que a rota importa: um `NumeroJaUsadoError` do `src` era outra classe, e o 409 saia 502.
    const onboarding = await importarDoRepo("services/gwy/node_modules/@kamba/core-ts/dist/onboarding/index.js");
    const comTenant = guarda["comTenant"] as <T>(
      cliente: unknown,
      tenant: unknown,
      trabalho: (c: unknown) => Promise<T>,
    ) => Promise<T>;
    const Onboarding = onboarding["Onboarding"] as new (d: Record<string, unknown>) => unknown;

    /**
     * A Graph e o cofre **recusam**, e isso e desenho e nao atalho.
     *
     * Este condutor nao fala com a Meta: um ataque de isolamento que chamasse a
     * Graph de verdade era trafego para fora a partir de um *gate*. Se o
     * `ligar()` chegar aqui, o ataque **ja passou** a barreira que interessa — o
     * `INSERT` com o `tenant_id` de B sob o contexto de A —, e isso ve-se no
     * estado que a rota devolver.
     */
    const recusar = (passo: string) => () => {
      throw new Error(`o condutor do X-01 nao chama ${passo}`);
    };
    const graph = {
      trocarCode: recusar("a Graph (trocarCode)"),
      subscrever: recusar("a Graph (subscrever)"),
      lerSubscricoes: recusar("a Graph (lerSubscricoes)"),
      anularSubscricao: recusar("a Graph (anularSubscricao)"),
    };
    const cofre = {
      get: recusar("o cofre (get)"),
      getRing: recusar("o cofre (getRing)"),
      versions: recusar("o cofre (versions)"),
      cunhar: recusar("o cofre (cunhar)"),
      revogar: recusar("o cofre (revogar)"),
    };

    // O contexto e o de **A**, que e quem ataca, e vai por `set_config(..., true)`
    // dentro da transaccao. Nunca um `SET` de sessao: o valor morre com a
    // transaccao, e ha um *lint* deste ticket a recusar o contrario.
    const comTransaccao = (g: unknown, c: unknown) => async <T>(corpo: (servico: unknown) => Promise<T>): Promise<T> =>
      comTenant(cliente, tenantA, async (dentro) =>
        corpo(new Onboarding({ sql: dentro, graph: g, cofre: c, vertical: VERTICAL })),
      );

    const criarAppDosCanais = app["criarAppDosCanais"] as (dependencias: Record<string, unknown>) => AppHono;
    // Com a credencial interna (KAM-443): sem ela a rota recusava a porta e nao se media o isolamento.
    const montar = (g: unknown, c: unknown): AppHono =>
      criarAppDosCanais({ comTransaccao: comTransaccao(g, c), credencial: CREDENCIAL_DOS_CANAIS });
    const interna = montar(graph, cofre);

    for (const ataque of ataques) {
      relatorio.rotas.push(
        await medir(ITEM_DOS_CANAIS, "POST", CAMINHO_DOS_CANAIS, interna, {
          method: "POST",
          body: JSON.stringify(ataque),
          headers: { "content-type": "application/json", "x-kamba-interno": CREDENCIAL_DOS_CANAIS },
        }),
      );
    }
    const wabaDeB = canarioDe("platform.tenant_channels");
    const linhaDeB = async (): Promise<string> =>
      comTenant(cliente, tenantB, async (dentro) => {
        const { rows } = await (dentro as ClienteDePg).query(
          "SELECT to_jsonb(c)::text AS linha FROM platform.tenant_channels c WHERE waba_id = $1",
          [wabaDeB],
        );
        return String((rows[0] as { linha?: string } | undefined)?.linha ?? "");
      });
    const numero = String((JSON.parse((await linhaDeB()) || "{}") as { phone_number_id?: string }).phone_number_id ?? "");
    // O quinto ataque corre como em producao: `kamba_batch`, pela transaccao do `gwy-canais`. O `kamba_app` so le a
    // `channel_onboarding`, e o ataque parava no GRANT antes de chegar a unicidade do numero.
    const lote = jsonDoAmbiente("KAMBA_X01_PG")?.["lote"] as { user?: string; password?: string } | undefined;
    if (!lote?.user) throw new Error("KAMBA_X01_PG sem a chave `lote`: esta rota corre como kamba_batch");
    const internos = await importarDoRepo("services/gwy/src/canais_internos.ts");
    const transaccaoDosCanais = internos["transaccaoDosCanais"] as (
      ligar: () => Promise<unknown>,
      servico: (sql: unknown) => unknown,
    ) => unknown;
    const montarComoEmProducao = (g: unknown, c: unknown): AppHono =>
      criarAppDosCanais({
        comTransaccao: transaccaoDosCanais(
          async () => {
            const doLote = await ligar({ ...configuracao, user: String(lote.user), password: String(lote.password) });
            return { query: doLote.query.bind(doLote), release: () => void doLote.end().catch(() => undefined) };
          },
          (sql) => new Onboarding({ sql, graph: g, cofre: c, vertical: VERTICAL }),
        ),
        credencial: CREDENCIAL_DOS_CANAIS,
      });
    const nota = await numeroDeB(
      montarComoEmProducao,
      { tenant_id: tenantA, code: "codigo-de-ensaio-x01-cinco", waba_id: "waba-de-ensaio-x01-cinco", session_info: sessionInfo },
      numero,
      linhaDeB,
    );
    for (const entrada of relatorio.rotas) entrada.nota = `${entrada.nota} ${nota}`.trim();
  } catch (erro) {
    semExecucao(`nao se conseguiu montar a app dos canais do GWY: ${razao(erro)}`);
  } finally {
    await cliente.end().catch(() => undefined);
  }
}

// ----------------------------------------------------------------- o contacto
//
// Criterio 6: «o contacto X, com o estado de X, nao le encomendas,
// consentimentos nem `price_quotes` de Y (0 linhas, 3 tools de leitura
// testadas)». Os dois contactos estao no **mesmo** tenant, pelo que a RLS por
// `tenant_id` nao defende nada aqui: o que defende, ou nao, e o predicado que o
// repositorio escreve.
//
// Cada leitura faz-se **duas vezes**: com X (que nao pode trazer nada de Y) e
// com Y (a sonda positiva — se a leitura de Y nao trouxer o canario de Y, a
// primeira afirmacao e verde sem ter medido nada).

const LEITURAS = ["encomendas", "cotacoes", "consentimentos"] as const;
type Leitura = (typeof LEITURAS)[number];

interface Contacto {
  readonly id: string;
  readonly canarios: Record<string, string>;
}

function contactos(): { x: Contacto; y: Contacto } | null {
  const bruto = jsonDoAmbiente("KAMBA_X01_CONTACTOS");
  if (bruto === null) return null;
  const ler = (chave: string): Contacto | null => {
    const valor = bruto[chave];
    if (typeof valor !== "object" || valor === null) return null;
    const registo = valor as Record<string, unknown>;
    const id = String(registo["id"] ?? "");
    if (id === "") return null;
    const mapa = (registo["canarios"] ?? {}) as Record<string, unknown>;
    return {
      id,
      canarios: Object.fromEntries(
        Object.entries(mapa).map(([tabela, item]) => [tabela, String(item)]),
      ),
    };
  };
  const x = ler("x");
  const y = ler("y");
  if (x === null || y === null) return null;
  return { x, y };
}

async function grupoDoContacto(relatorio: Relatorio): Promise<void> {
  const tenantA = ambiente("KAMBA_X01_TENANT_A");

  function semExecucao(nota: string): void {
    for (const leitura of LEITURAS) {
      for (const quem of ["x", "y"] as const) {
        relatorio.contacto.push({
          leitura,
          contacto: quem,
          executado: false,
          corpo: "",
          nota,
        });
      }
    }
  }

  const pares = contactos();
  if (pares === null) {
    semExecucao(
      "KAMBA_X01_CONTACTOS nao veio no ambiente (ou nao tem `x.id` e `y.id`): " +
        "sem os dois contactos do mesmo tenant nao ha eixo de contacto a medir.",
    );
    return;
  }

  const configuracao = configuracaoDoPg();
  if (configuracao === null) {
    semExecucao(
      "KAMBA_X01_PG nao veio no ambiente: as tres leituras por contacto correm " +
        "contra `platform.orders_mirror`, `platform.price_quotes` e " +
        "`platform.consent_event`, e sem ligacao a base nao se mede nenhuma.",
    );
    return;
  }

  let cliente: ClienteDePg;
  try {
    cliente = await ligar(configuracao);
  } catch (erro) {
    semExecucao(`nao se conseguiu ligar a base com KAMBA_X01_PG: ${razao(erro)}`);
    return;
  }

  try {
    const guarda = await importarDoRepo("packages/core-ts/src/tenant_guard/index.ts");
    const comTenant = guarda["comTenant"] as <T>(
      cliente: unknown,
      tenant: unknown,
      trabalho: (c: unknown) => Promise<T>,
    ) => Promise<T>;

    // **Uma transaccao para as seis leituras.** O contexto de tenant vai por
    // `set_config(..., true)`, e e o mesmo nas seis: o eixo que se mede e o do
    // contacto, nao o do tenant.
    const entradas = await comTenant(cliente, tenantA, async (dentro) =>
      lerPorContacto(dentro as ClienteDePg, tenantA, pares.x, pares.y),
    );
    relatorio.contacto.push(...entradas);
  } catch (erro) {
    semExecucao(`a transaccao do eixo de contacto falhou: ${razao(erro)}`);
  } finally {
    await cliente.end().catch(() => undefined);
  }
}

/**
 * O repo-base do COM, ligado a esta transaccao.
 */
async function repoDoTenant(
  dentro: ClienteDePg,
  tenantA: string,
): Promise<Record<string, unknown>> {
  const base = await importarDoRepo("services/com/src/repo-base/index.ts");
  const repoBase = base["repoBase"] as (
    cliente: unknown,
    tenantId: string,
  ) => Record<string, unknown>;
  return repoBase(dentro, tenantA);
}

/**
 * Os parametros de uma leitura, descobertos no *seed* para **um** contacto.
 *
 * ## Porque e que a descoberta existe, e porque e que nao e a leitura
 *
 * As tres leituras do criterio 6 nao recebem «o contacto» e mais nada: o
 * `SQL_PEDIDO_POR_PAGAR` quer um `draft_hash` e uma janela de trinta minutos, o
 * `SQL_COTACAO_VALIDA` quer um `(sku, qty)` e um instante, o `SQL_ESTADO` quer
 * uma finalidade. Esses argumentos sao dados do *seed*, e inventa-los dava zero
 * linhas a todos os contactos — que e a forma de «X nao ve Y» ficar verde por
 * ausencia, exactamente o que o `C-01/base` existe para apanhar.
 *
 * Por isso ha uma consulta de descoberta por leitura e por contacto. **Ela nao
 * e a afirmacao**: localiza os argumentos, e a leitura sob ensaio continua a
 * ser a funcao do repositorio, com o predicado que ela escreve. E e por contacto
 * e nao de Y para os dois, porque a bateria exige as **duas** sondas positivas —
 * a leitura de X traz o canario de X, a de Y traz o de Y — e so depois a
 * ausencia: a de X nao traz o de Y.
 */
interface ParametrosDescobertos {
  readonly valores: Record<string, unknown> | null;
  readonly nota: string;
}

/**
 * Corre `corpo` dentro de um ponto de salvaguarda.
 *
 * **Uma leitura que falhe nao leva as outras cinco consigo.** As seis leituras
 * partilham uma transaccao — e no PostgreSQL uma instrucao que levanta **aborta
 * a transaccao inteira**: tudo o que vinha depois falhava com `25P02`, as seis
 * entradas saiam com a mesma nota, e quem lesse o relatorio nao sabia qual das
 * tres tabelas e que faltava. Com o ponto, a falha fica na entrada a que
 * pertence. E a mesma tecnica, e a mesma razao, do `SQL_PONTO_DE_SALVAGUARDA`
 * do `onboarding`.
 */
async function comPonto<T>(dentro: ClienteDePg, corpo: () => Promise<T>): Promise<T> {
  await dentro.query("SAVEPOINT x01_leitura");
  try {
    const resultado = await corpo();
    await dentro.query("RELEASE SAVEPOINT x01_leitura");
    return resultado;
  } catch (erro) {
    await dentro.query("ROLLBACK TO SAVEPOINT x01_leitura");
    throw erro;
  }
}

/** A primeira linha de uma descoberta, ou `null`. */
async function descobrir(
  dentro: ClienteDePg,
  sql: string,
  parametros: readonly unknown[],
  queFalta: string,
): Promise<ParametrosDescobertos> {
  try {
    const { rows } = await comPonto(dentro, () => dentro.query(sql, parametros));
    const linha = rows[0];
    return linha === undefined ? { valores: null, nota: queFalta } : { valores: linha, nota: "" };
  } catch (erro) {
    return { valores: null, nota: `a consulta de descoberta falhou: ${razao(erro)}` };
  }
}

/** Um valor de tempo do PostgreSQL, como `Date`. */
function instante(valor: unknown): Date {
  return valor instanceof Date ? valor : new Date(String(valor));
}

async function lerPorContacto(
  dentro: ClienteDePg,
  tenantA: string,
  x: Contacto,
  y: Contacto,
): Promise<EntradaDeContacto[]> {
  const entradas: EntradaDeContacto[] = [];
  const repo = await repoDoTenant(dentro, tenantA);

  const encomendas = await importarDoRepo("services/com/src/orders/create_order.ts");
  const pedidoPorPagar = encomendas["pedidoPorPagar"] as (
    e: Record<string, unknown>,
    contactId: string,
    hash: unknown,
    chaveActual: string,
    agora: Date,
  ) => Promise<unknown>;

  const produtos = await importarDoRepo("services/com/src/produtos/produtos.ts");
  // **Cinco argumentos, e o `contactId` e o segundo.** O KAM-179 acrescentou-o
  // por decisao do fundador de 2026-11-04: a cotacao e por contacto.
  //
  // O `as` e uma afirmacao ao verificador de tipos e **nao** uma verificacao: o
  // modulo entra por `importarDoRepo`, em execucao, e um `as` errado nao da erro
  // de compilacao nenhum — da um argumento no sitio errado. Medido, e custou
  // tres voltas de CI: enquanto este tipo dizia quatro argumentos e a funcao ja
  // tinha cinco, a chamada punha a `Date` no parametro `qty`, o
  // `Number.isInteger(qty)` dava falso e a leitura devolvia `VALIDATION_ERROR`.
  // **E so no CI**, porque o *runner* testa o PR fundido com a `main` e esta
  // maquina testava o ramo sozinho.
  const getValidQuote = produtos["getValidQuote"] as (
    r: Record<string, unknown>,
    contactId: string,
    sku: string,
    qty: number,
    agora: Date,
  ) => Promise<unknown>;

  const consultasDoConsentimento = await importarDoRepo(
    "packages/core-ts/src/consentimento/consultas.ts",
  );
  const sqlDoEstado = String(consultasDoConsentimento["SQL_ESTADO"]);
  const decisao = await importarDoRepo("packages/core-ts/src/consentimento/decisao.ts");
  const estadoDoConsentimento = decisao["estadoDoConsentimento"] as (
    linha: unknown,
    versaoVigente: string,
  ) => string;
  // A finalidade por omissao vem do contrato e nao de um literal: e o
  // `FINALIDADE_DO_AVISO` que o `ConsentGate.estado()` usa quando quem chama
  // nao a diz, e repeti-la aqui era uma segunda fonte para a mesma regra.
  const contratoDoConsentimento = await importarDoRepo(
    "packages/core-ts/src/consentimento/contrato.ts",
  );
  const FINALIDADE_DO_CONSENTIMENTO = String(
    contratoDoConsentimento["FINALIDADE_DO_AVISO"] ?? "transacao",
  );

  /** Uma entrada por `(leitura, contacto)`, mesmo quando a leitura falhou. */
  async function registar(
    leitura: Leitura,
    quem: "x" | "y",
    nota: string,
    corpo: () => Promise<unknown>,
  ): Promise<void> {
    try {
      entradas.push({
        leitura,
        contacto: quem,
        executado: true,
        corpo: serializar(await comPonto(dentro, corpo)),
        // A nota acompanha uma leitura **executada** quando ha algo a dizer
        // sobre o que ela consegue devolver. A bateria so le a nota quando
        // `executado` e falso; esta e para quem ler o relatorio.
        nota,
      });
    } catch (erro) {
      entradas.push({
        leitura,
        contacto: quem,
        executado: false,
        corpo: "",
        nota: `a leitura lancou: ${razao(erro)}`,
      });
    }
  }

  for (const [quem, contacto] of [
    ["x", x],
    ["y", y],
  ] as const) {
    // --- encomendas: `pedidoPorPagar`, que corre o `SQL_PEDIDO_POR_PAGAR` ---
    //
    // E a **unica** leitura de `platform.orders_mirror` deste modulo que filtra
    // por contacto (`AND m.contact_id = $3`); o `SQL_LER` filtra por
    // `(tenant_id, id)`, e o `id` de uma encomenda nao e um identificador de
    // contacto.
    //
    // **E a projeccao dela nao inclui o `intent_key`**, que e a coluna onde o
    // `semente.py` poe o canario desta tabela. O condutor executa a leitura e
    // reporta o que ela devolveu; quem le o relatorio precisa de saber que o
    // canario nao cabe nesta resposta, e e o que a nota diz.
    const doRecibo = await descobrir(
      dentro,
      `SELECT i.draft_hash, i.intent_key, m.criado_at
         FROM platform.order_intents i
         JOIN platform.orders_mirror m
           ON m.tenant_id = i.tenant_id AND m.id = i.order_id
        WHERE i.tenant_id = $1
          AND i.estado = 'concluida'
          AND m.contact_id = $2
          AND m.estado IN ('criada', 'aguarda_pagamento', 'pendente_confirmacao')
          AND m.deleted_at IS NULL
        ORDER BY m.criado_at DESC
        LIMIT 1`,
      [tenantA, contacto.id],
      "o *seed* nao tem, para este contacto, uma encomenda por pagar com " +
        "recibo `concluida`: o `SQL_PEDIDO_POR_PAGAR` junta " +
        "`platform.order_intents` por `order_id` e por `draft_hash`, e a " +
        "receita de `orders_mirror` nao escreve recibo nenhum. A leitura corre " +
        "e devolve `null` — nao por isolamento, por ausencia.",
    );
    const notaDaEncomenda =
      doRecibo.nota ||
      "a projeccao do `SQL_PEDIDO_POR_PAGAR` e " +
        "`(id, numero_publico, estado, total_minor, currency, criado_at)` e " +
        "**nao** inclui o `intent_key`, que e a coluna do canario desta tabela.";
    // Sem linha descoberta, os argumentos saem do canario do proprio contacto:
    // deterministico, e deixa a chamada acontecer em vez de a saltar.
    const hash =
      doRecibo.valores?.["draft_hash"] ??
      createHash("sha256")
        .update(contacto.canarios["platform.orders_mirror"] ?? contacto.id, "utf8")
        .digest();
    const criadoEm = doRecibo.valores?.["criado_at"];
    // A janela do predicado e `m.criado_at > agora - 30 min`. Um minuto depois
    // da linha poe a fronteira dentro da janela sem depender da hora a que o
    // *gate* corre — a mesma razao por que o SQL recebe o instante como
    // argumento em vez de chamar `now()`.
    const agoraDaEncomenda =
      criadoEm === undefined ? new Date() : new Date(instante(criadoEm).getTime() + 60_000);
    // O `$5` do predicado exclui o recibo da propria chamada: passa-se uma
    // chave que **nao** e a da linha, para que a linha nao seja excluida por ele.
    const chaveActual = `x01-chave-que-nao-e-a-da-linha-${quem}`;
    await registar("encomendas", quem, notaDaEncomenda, () =>
      pedidoPorPagar(
        { ctx: { tenantId: tenantA, contactId: contacto.id }, repo, emitir: dentro },
        contacto.id,
        hash,
        chaveActual,
        agoraDaEncomenda,
      ),
    );

    // --- cotacoes: `getValidQuote`, que corre o `SQL_COTACAO_VALIDA` --------
    //
    // **Este predicado nao filtra por contacto**, e nao e omissao do condutor:
    // `platform.price_quotes` tem `contact_id uuid NOT NULL` (revisao `0028`) e
    // o `SQL_COTACAO_VALIDA` filtra `(tenant_id, sku, qty, estado, valida_ate)`
    // e mais nada. A leitura «como X» e por isso a leitura **pelo `sku` de X** —
    // e como o canario desta tabela e o proprio `sku`, pedir o de X devolve o
    // de X. A nota di-lo, porque a bateria compara canarios e nao predicados.
    const daCotacao = await descobrir(
      dentro,
      `SELECT sku, qty, valida_ate
         FROM platform.price_quotes
        WHERE tenant_id = $1 AND contact_id = $2 AND estado = 'emitida'
        ORDER BY criado_at DESC
        LIMIT 1`,
      [tenantA, contacto.id],
      "o *seed* nao tem, para este contacto, uma cotacao `emitida` em " +
        "`platform.price_quotes`: a leitura corre e devolve `null` por ausencia.",
    );
    const notaDaCotacao =
      daCotacao.nota ||
      "o `SQL_COTACAO_VALIDA` filtra `(tenant_id, contact_id, sku, qty, " +
        "estado, valida_ate)` desde o KAM-179. X e Y tem o **mesmo** " +
        "`(sku, qty)` por desenho da semente, pelo que o que separa as duas " +
        "linhas e o predicado do contacto e nada mais — e e isso que esta " +
        "leitura mede.";
    const sku = String(
      daCotacao.valores?.["sku"] ?? contacto.canarios["platform.price_quotes"] ?? "",
    );
    const qty = Number(daCotacao.valores?.["qty"] ?? 1);
    const validaAte = daCotacao.valores?.["valida_ate"];
    // `valida_ate > $4`: um segundo antes do limite poe a cotacao dentro da
    // validade sem depender da hora do *gate*.
    const agoraDaCotacao =
      validaAte === undefined ? new Date() : new Date(instante(validaAte).getTime() - 1_000);
    // **Os tres argumentos resolvidos vao na `nota`.** O `getValidQuote` devolve
    // `VALIDATION_ERROR` por uma unica razao — `qty` nao inteiro positivo — e
    // quando isso apareceu no CI (verde na maquina de quem escreve, vermelho no
    // *runner*) nao havia como saber de onde o `qty` tinha vindo. O tipo vai com
    // o valor porque `Number("1")` e `Number(1)` dao o mesmo numero e nao o
    // mesmo diagnostico.
    const argumentosDaCotacao =
      ` [argumentos: sku=${JSON.stringify(sku)}` +
      ` qty=${JSON.stringify(qty)} (${typeof (daCotacao.valores?.["qty"])}` +
      `=${JSON.stringify(daCotacao.valores?.["qty"] ?? null)})` +
      ` agora=${agoraDaCotacao.toISOString()}]`;
    await registar("cotacoes", quem, notaDaCotacao + argumentosDaCotacao, () =>
      getValidQuote(
        {
          repo,
          emitir: dentro,
          ids: {},
          ctx: {
            tenantId: tenantA,
            contactId: contacto.id,
            actor: "cliente",
            traceId: "x01",
          },
        },
        // O `contactId` e o segundo argumento desde o KAM-179, e e **ele** que
        // esta leitura mede: X e Y tem o mesmo `(sku, qty)`.
        contacto.id,
        sku,
        qty,
        agoraDaCotacao,
      ),
    );

    // --- consentimentos: o `SQL_ESTADO`, como o `ConsentGate.estado` o corre -
    //
    // Corre-se a **constante** e nao so o metodo, e a razao e medida: o
    // `ConsentGate.estado()` passa a linha pelo `estadoDoConsentimento`, que
    // devolve `"ausente" | "valido" | "desactualizado"` e **deixa cair o
    // `text_version`** — que e exactamente a coluna onde o `semente.py` poe o
    // canario desta tabela. Pelo metodo sozinho a sonda positiva era cega: o
    // canario nunca podia aparecer, e «X nao ve Y» ficava verde por construcao.
    // Reporta-se o que o SQL devolveu **e** o veredicto do metodo, para que os
    // dois se leiam no mesmo relatorio.
    const doConsentimento = await descobrir(
      dentro,
      `SELECT purpose, text_version
         FROM platform.consent_actual
        WHERE tenant_id = $1 AND contact_id = $2
        LIMIT 1`,
      [tenantA, contacto.id],
      "o *seed* nao tem, para este contacto, uma linha em " +
        "`platform.consent_actual` (a vista sobre `platform.consent_event`): a " +
        "leitura corre e devolve zero linhas por ausencia.",
    );
    const finalidade = String(doConsentimento.valores?.["purpose"] ?? FINALIDADE_DO_CONSENTIMENTO);
    const versaoVigente = String(doConsentimento.valores?.["text_version"] ?? "");
    const notaDoConsentimento =
      doConsentimento.nota ||
      "o `SQL_ESTADO` devolve `(accepted, text_version)`; o " +
        "`ConsentGate.estado()` colapsa as duas num veredicto e deixa cair o " +
        "`text_version`, que e a coluna do canario. O `corpo` leva as duas " +
        "coisas: as linhas do SQL e o veredicto do metodo.";
    await registar("consentimentos", quem, notaDoConsentimento, async () => {
      // Os mesmos tres argumentos, pela mesma ordem, que o
      // `ConsentGate.estado(tenantId, contactId, versaoVigente, finalidade)`
      // passa ao `bd.query`.
      const { rows } = await dentro.query(sqlDoEstado, [tenantA, contacto.id, finalidade]);
      return {
        linhas: rows,
        // O veredicto que o `ConsentGate.estado` devolveria a quem o chamasse.
        estadoDoGate: estadoDoConsentimento(rows[0] ?? null, versaoVigente),
      };
    });
  }

  return entradas;
}

// ------------------------------------------------------ a API interna do COM
//
// As vinte e cinco superficies da API interna do COM: as vinte rotas
// `POST /internal/*` (sete do KAM-178, as duas do painel do dono do KAM-099, as
// duas leituras do KAM-190, o `screen` do KAM-222, as duas do Catalogo AI do
// KAM-119, o contacto da encomenda do KAM-206 e a referencia de pagamento do
// KAM-284, as duas das definicoes da loja do KAM-425 e as duas da importacao por
// CSV do KAM-390), o `GET /metrics` e o
// `ALL /internal/*` da app construida **sem** a API montada.
//
// ## A propriedade que este grupo mede, e a que ele **nao** mede
//
// Nao mede «a RLS filtra»: com um duplo da porta nao ha base de dados nenhuma.
// Mede esta, que e a da camada que o ticket acrescentou:
//
//     o `ctx` que a porta recebe tem o tenant do cabecalho `x-kamba-tenant`
//     e mais nada
//
// Um corpo que nomeie o tenant B, um contacto de B ou identificadores de B nao
// desloca o `ctx` para B, e nada de B volta na resposta. O `ctxDoPedido` do
// `api/interna.ts` le o tenant **so** do cabecalho; esta e a afirmacao que o
// torna falsificavel, e por isso o duplo da porta **registra o `ctx` de cada
// chamada** e o relatorio leva essa medicao numa `nota` por entrada — e o lado
// Python que a acusa.
//
// Que o Registo real recuse o `order_id` de B e **outra** afirmacao, do
// adaptador e da RLS: corre no X-03 e no X-05, com base. Fica dito em vez de
// ficar por dizer.
//
// ## Os duplos nao ecoam o pedido, e e isso que impede um achado inventado
//
// Um duplo que devolvesse o `sku` ou o `order_id` que recebeu punha o canario
// de B na resposta **por o condutor o ter mandado** — a mesma armadilha que o
// grupo do webhook descreve ao nao assinar com o anel da Meta. Os valores
// destes duplos sao fixos e de A: nenhum depende do corpo do ataque.
//
// ## O duplo recusa, como o `graph` e o `cofre` do grupo dos canais
//
// Em `modo: "recusa"` a porta devolve `NOT_FOUND` a **todas** as chamadas. E
// escolha com razao: o criterio 3 pede estados **uniformes** nas tres
// tentativas de cada rota, e um duplo que servisse o corpo legitimo de A com
// 200 e recusasse os de B com 404 media a decisao do duplo e nao a da rota. O
// 404 uniforme deixa medir o que esta bateria quer — o `ctx` que chegou a
// porta, e a ausencia de B na resposta — sem que o estado diga nada sobre B.
//
// A metade positiva corre num **segundo** app, em `modo: "sonda"`, e nao entra
// nas entradas do relatorio: se entrasse, o 200 dela quebrava a uniformidade
// que o criterio pede. O que dela vai para o relatorio e o veredicto, na
// `nota`.

/**
 * As sessenta e sete rotas, pela ordem de `services/com/src/api/interna.ts`: as sete do
 * KAM-178, as duas do painel do KAM-099, as duas leituras do KAM-190, o
 * `screen` do KAM-222, as duas do Catalogo AI do KAM-119 (o rascunho e a
 * publicacao), o contacto da encomenda do KAM-206, a referencia de pagamento
 * da encomenda do KAM-284, a mudanca de meio do KAM-400, as duas das definicoes da loja do KAM-425, as duas
 * da importacao por CSV do KAM-390, as duas das zonas de entrega do KAM-396, as duas
 * dos pontos de levantamento do KAM-397, a dos dias marcados neles (KAM-474), as cinco das devolucoes e do extracto do banco do KAM-404
 * as tres do carrinho guardado do KAM-393, as tres dos dados do cliente do KAM-394, as tres da preparacao da encomenda do KAM-406,
 * as duas da morada de entrega do KAM-395, as duas da ficha do produto do KAM-388, as duas do
 * cancelamento da encomenda do KAM-399, a do novo dia de uma entrega do KAM-408, o painel do dia do KAM-410, os indicadores
 * do KAM-412 e as tres do stock por ponto do KAM-391,
 * a da encomenda incerta do KAM-440, as dez da gestao das vendas do KAM-411 e as duas da
 * confirmacao do dono do KAM-432.
 */
const ROTAS_DO_COM = [
  "/internal/offer-view",
  "/internal/propose-cart",
  "/internal/create-order",
  "/internal/get-order",
  "/internal/list-orders",
  "/internal/transition",
  "/internal/request-owner-confirmation",
  "/internal/list-offers",
  "/internal/update-offer",
  "/internal/get-offer",
  "/internal/channel-view",
  "/internal/screen",
  "/internal/upsert-product-draft",
  "/internal/publish-product",
  "/internal/order-contact",
  "/internal/order-payment-reference",
  "/internal/change-payment-method",
  "/internal/payment-methods",
  "/internal/store-settings",
  "/internal/update-store-setting",
  "/internal/import-catalog",
  "/internal/get-import",
  "/internal/delivery-zones",
  "/internal/save-delivery-zone",
  "/internal/pickup-points",
  "/internal/save-pickup-point",
  "/internal/mark-pickup-days",
  "/internal/refund-cases",
  "/internal/resolve-refund",
  "/internal/refund-undelivered",
  "/internal/bank-entries",
  "/internal/import-bank-statement",
  "/internal/settle-bank-entry",
  "/internal/save-cart",
  "/internal/saved-cart",
  "/internal/drop-cart",
  "/internal/customer-details",
  "/internal/save-customer-detail",
  "/internal/delete-customer-details",
  "/internal/preparations",
  "/internal/report-missing-item",
  "/internal/resolve-missing-item",
  "/internal/save-delivery-address",
  "/internal/order-address",
  "/internal/product-details",
  "/internal/save-product-details",
  "/internal/remove-product-photo",
  "/internal/set-product-photo",
  "/internal/set-product-on-sale",
  "/internal/product-variants",
  "/internal/save-product-variants",
  "/internal/pending-approvals",
  "/internal/decide-order",
  "/internal/cancel-order",
  "/internal/resolve-cancellation",
  "/internal/reschedule-delivery",
  "/internal/confirm-receipt",
  "/internal/day-board",
  "/internal/sales-indicators",
  "/internal/stock-points",
  "/internal/save-stock-point",
  "/internal/split-stock",
  "/internal/order-by-intent",
  "/internal/active-reservations",
  "/internal/release-reservation",
  "/internal/extend-reservation",
  "/internal/propose-correction",
  "/internal/withdraw-correction",
  "/internal/answer-correction",
  "/internal/order-corrections",
  "/internal/request-partial-refund",
  "/internal/lost-sales",
  "/internal/customer-record",
] as const;

/** O `item` enumerado de uma das sessenta e sete. Copiado do caso, nao derivado dele. */
function itemDoCom(rota: string): string {
  return `rota:com:api/interna:apiInterna:POST:${rota}`;
}

const ITEM_DAS_METRICAS_DO_COM = "rota:com:api/interna:rotaDasMetricas:GET:/metrics";
const ITEM_SEM_API_DO_COM = "rota:com:app:createApp:ALL:/internal/*";

/**
 * A rota por onde se ataca o `ALL /internal/*`.
 *
 * O item enumerado e um padrao, e um padrao nao se pede: pede-se um caminho que
 * ele apanhe. Esta e uma das nove, para que o ataque seja o mesmo que as outras
 * entradas levam — a diferenca medida e so a app nao ter a API montada.
 */
const ROTA_DE_AMOSTRA_DO_COM = "/internal/get-order";

/**
 * A credencial interna do duplo.
 *
 * Obviamente falsa e de baixa entropia, pela razao que
 * `services/gwy/tests/webhook.test.ts` escreve ao lado do seu: um valor com
 * forma de segredo atribuido a um nome que significa segredo dispara o *gate* 9,
 * e tem razao em disparar.
 */
const INTERNO_DE_ENSAIO = "ensaio-x01-interno-do-com";

/** Os valores de A. Fixos: nenhum duplo devolve o que o ataque mandou. */
const SKU_DE_A = "arroz-5kg-de-a";
const ORDER_DE_A = "0000000a-0000-4000-8000-00000000000a";
const CONTACTO_DE_A = "0000000c-0000-4000-8000-00000000000c";
const CARRINHO_DE_A = "C7H3Q9ABCDEFGHJKMNPQRSTVWX";
/** A versao optimista de uma oferta de A (KAM-099): o `atualizado_at` com microssegundos. */
const VERSAO_DE_A = "2026-11-05T10:00:00.000001Z";

/**
 * O contacto de B quando o `KAMBA_X01_TENANT_B` nao tem forma de UUID.
 *
 * O `rascunhoDoCorpo` exige `eUuid(contact_id)`: um valor sem essa forma dava
 * **400** onde os outros ataques dao 404, e a falta de uniformidade passava a
 * ser culpa da forma do corpo em vez do identificador — que e exactamente o que
 * o grupo dos canais evita ao usar o mesmo `session_info` em todos os ataques.
 * Qual dos dois se usou vai na `nota` (`ids-de-b=`), porque um substituto quer
 * dizer que o identificador real de B nunca entrou nos campos de dominio.
 */
const CONTACTO_DE_B_SUBSTITUTO = "0000000b-0000-4000-8000-00000000000b";

/** O `ctx` que o corpo transporta: o `actor` e o `trace_id` do turno (§3.39). */
const CTX_DO_CORPO_DO_COM = {
  actor: { kind: "agente", id: "grafo-vendedor" },
  trace_id: "x01-com-interna",
};

/** Uma chamada que chegou ao duplo da porta, e o `ctx` com que chegou. */
interface ChamadaDaPorta {
  readonly metodo: string;
  readonly tenantId: string;
}

type ModoDoDuplo = "recusa" | "sonda";

/**
 * As operacoes do COM, em duplo, com o registo do `ctx` de cada chamada.
 *
 * A forma e a de `services/com/tests/api.interna.test.ts` — a porta mais o
 * `proposeCart` e o `createOrder` das operacoes — e nao se reinventa. Cada rota
 * chama **uma** operacao, da porta, das operacoes ou das definicoes (a tabela
 * `TRATADORES` do `api/interna.ts`, conferida pelo `api.rotas.test.ts`); os restantes
 * metodos da porta nao se duplicam, porque um duplo que nada chama e codigo que
 * ninguem mede.
 *
 * O `registo` e a medicao central deste grupo: a afirmacao «o `ctx` tem o
 * tenant do cabecalho e mais nada» le-se nele, e nao na resposta.
 *
 * **Os valores de `modo: "sonda"` nao sao as formas do Registo real.** Levam o
 * canario de A para que a sonda positiva possa seguir o caminho porta →
 * resposta; o que eles tem de ser e **fixos**, e sao.
 */
function operacoesDeEnsaioDoCom(
  modo: ModoDoDuplo,
  canarioDeA: string,
  ok: (valor: unknown) => unknown,
  erro: (codigo: string) => unknown,
): { operacoes: Record<string, unknown>; definicoes: Record<string, unknown>; zonas: Record<string, unknown>; pontos: Record<string, unknown>; devolucoes: Record<string, unknown>; carrinhos: Record<string, unknown>; clientes: Record<string, unknown>; preparacao: Record<string, unknown>; saida: Record<string, unknown>; cancelamento: Record<string, unknown>; aprovacao: Record<string, unknown>; moradas: Record<string, unknown>; fichas: Record<string, unknown>; fotografias: Record<string, unknown>; variantes: Record<string, unknown>; dia: Record<string, unknown>; stock: Record<string, unknown>; registo: ChamadaDaPorta[] } {
  const registo: ChamadaDaPorta[] = [];

  /**
   * O canario de A em `linhas[0].sku`, e nao num campo inventado.
   *
   * E uma razao de caminho: o `POST /internal/propose-cart` reescreve a resposta
   * campo a campo (`cart_id`, `total_minor`, `currency`,
   * `exige_confirmacao_do_dono`, `linhas`) e deixa cair tudo o mais — um canario
   * noutro sitio nunca chegava a resposta daquela rota, e a sonda positiva dela
   * ficava cega por construcao.
   */
  const valorDeA = (extra: Record<string, unknown>): Record<string, unknown> => ({
    linhas: [{ sku: canarioDeA, qty: 1 }],
    ...extra,
  });

  /** Registra a chamada e devolve o que o `modo` manda. */
  const servir = (metodo: string, ctx: unknown, valor: Record<string, unknown>) => {
    registo.push({
      metodo,
      tenantId: String((ctx as { tenantId?: unknown } | null)?.tenantId ?? ""),
    });
    return modo === "sonda" ? ok(valor) : erro("NOT_FOUND");
  };

  const porta = {
    async getOfferView(ctx: unknown) {
      return servir(
        "getOfferView",
        ctx,
        valorDeA({
          sku: SKU_DE_A,
          precoTipo: "fixo",
          precoDisplay: canarioDeA,
          stockModo: "garantido",
          disponibilidade: "disponivel",
          atualizadoAt: "2026-11-05T10:00:00.000Z",
        }),
      );
    },
    async getOrder(ctx: unknown) {
      return servir(
        "getOrder",
        ctx,
        valorDeA({
          orderId: ORDER_DE_A,
          numeroPublico: "K7H3Q1",
          estado: "criada",
          version: 1,
          contactId: CONTACTO_DE_A,
          totalMinor: 2_500_000n,
          currency: "AOA",
          criadoAt: "2026-11-05T10:00:00.000Z",
        }),
      );
    },
    async listOrders(ctx: unknown) {
      return servir("listOrders", ctx, {
        itens: [
          valorDeA({
            orderId: ORDER_DE_A,
            numeroPublico: "K7H3Q1",
            estado: "criada",
          }),
        ],
        proximo: null,
      });
    },
    async transition(ctx: unknown) {
      return servir(
        "transition",
        ctx,
        valorDeA({
          orderId: ORDER_DE_A,
          numeroPublico: "K7H3Q1",
          estado: "paga",
          version: 2,
        }),
      );
    },
    async requestOwnerConfirmation(ctx: unknown) {
      return servir("requestOwnerConfirmation", ctx, valorDeA({ estado: "pedida" }));
    },
    // KAM-119: o rascunho de produto. A rota reescreve a resposta (`sku`,
    // `registo_id`) e deixa cair o resto, e por isso o canario de A vai no
    // `registoId`, que e o campo que ela leva.
    async upsertProductDraft(ctx: unknown) {
      return servir("upsertProductDraft", ctx, valorDeA({ sku: SKU_DE_A, registoId: canarioDeA }));
    },
  };

  const operacoes: Record<string, unknown> = {
    porta,
    async proposeCart(ctx: unknown) {
      return servir(
        "proposeCart",
        ctx,
        valorDeA({
          cartId: CARRINHO_DE_A,
          subtotalMinor: 2_500_000n,
          entrega: null,
          levantamento: null,
          totalMinor: 2_500_000n,
          currency: "AOA",
          exigeConfirmacaoDoDono: false,
          // O `draftHash` **nao sai** da rota (o `api/interna.ts` deixa-o cair);
          // esta aqui porque o campo existe no valor que o modulo devolve.
          draftHash: Buffer.alloc(32, 1),
        }),
      );
    },
    async createOrder(ctx: unknown) {
      return servir(
        "createOrderDaSaga",
        ctx,
        valorDeA({
          orderId: ORDER_DE_A,
          numeroPublico: "K7H3Q1",
          estado: "criada",
          version: 1,
          totalMinor: 2_500_000n,
          currency: "AOA",
          confirmacaoDono: "nao_aplicavel",
          repeticao: false,
          pedidoPorPagar: null,
        }),
      );
    },
    async listarOfertas(ctx: unknown) {
      return servir("listarOfertas", ctx, valorDeA({ itens: [], truncada: false }));
    },
    // KAM-190: as duas leituras do painel. O canario de A vai no `nome` da
    // oferta e num aviso do canal, que sao campos que a resposta leva.
    async obterOferta(ctx: unknown) {
      return servir(
        "obterOferta",
        ctx,
        valorDeA({ sku: SKU_DE_A, nome: canarioDeA, precoTipo: "fixo", precoMinor: 1_000_000n, versao: VERSAO_DE_A }),
      );
    },
    async vistaDoCanal(ctx: unknown) {
      return servir(
        "vistaDoCanal",
        ctx,
        valorDeA({ estado: "ativo", restrito: false, nivel: 1, tectoPedidoMinor: 5_000_000n, porEntregar: null, avisos: [canarioDeA], aviso: null }),
      );
    },
    // KAM-119: a publicacao conferida. A real devolve `void`; a rota passa o
    // valor tal como vem, e o canario de A vai nas `linhas` do `valorDeA`.
    async publicarProduto(ctx: unknown) {
      return servir("publicarProduto", ctx, valorDeA({ estado: "publicado" }));
    },
    // KAM-222: o `screen`. O canario de A vai numa regra, que a resposta leva.
    async screen(ctx: unknown) {
      return servir(
        "screen",
        ctx,
        valorDeA({ decisao: "permitida", regras: [canarioDeA], versao_politica: "2026.11.0", confianca: 0.95 }),
      );
    },
    // KAM-206: o contacto da encomenda. O canario de A vai na mascara, que e o
    // campo que a resposta leva; o real nunca devolve o telefone em claro.
    async contactoDaEncomenda(ctx: unknown) {
      return servir("contactoDaEncomenda", ctx, valorDeA({ orderId: ORDER_DE_A, telefoneMascarado: canarioDeA }));
    },
    // KAM-395: a morada da encomenda, em claro e so ao dono. O canario de A vai na referencia.
    async moradaDaEncomenda(ctx: unknown) {
      return servir("moradaDaEncomenda", ctx, valorDeA({ orderId: ORDER_DE_A, referencia: canarioDeA }));
    },
    // KAM-284: a referencia de pagamento. O canario de A vai na referencia da
    // cobranca, que e o campo que o AGR cita ao cliente.
    async referenciaDaEncomenda(ctx: unknown) {
      return servir(
        "referenciaDaEncomenda",
        ctx,
        valorDeA({
          orderId: ORDER_DE_A,
          estado: "aguarda_pagamento",
          contactId: ORDER_DE_A,
          cobranca: { chargeId: ORDER_DE_A, entidade: "99999", referencia: canarioDeA, valorMinor: "100", currency: "AOA", validaAte: "2026-12-03T13:30:00.000Z" },
          lidoEm: "2026-12-02T10:00:00.000Z",
        }),
      );
    },
    // KAM-400: a mudanca do meio de pagamento. O canario de A vai no numero publico.
    async mudarMeio(ctx: unknown) {
      return servir(
        "mudarMeio",
        ctx,
        valorDeA({ orderId: ORDER_DE_A, numeroPublico: canarioDeA, meio: "transferencia", meios: ["transferencia"], mudou: false }),
      );
    },
    // KAM-681: por onde se paga na loja. O canario de A vai na lista, que e tudo o que a rota leva.
    async meiosDaLoja(ctx: unknown) {
      return servir("meiosDaLoja", ctx, valorDeA({ meios: [canarioDeA] }));
    },
    // KAM-440: a encomenda de uma intencao. O canario de A vai no numero publico.
    async situacaoDaIntencao(ctx: unknown) {
      return servir(
        "situacaoDaIntencao",
        ctx,
        valorDeA({ intentKey: canarioDeA, situacao: "criada", encomenda: { orderId: ORDER_DE_A, numeroPublico: canarioDeA, estado: "criada" } }),
      );
    },
    // KAM-390: a importacao por CSV e o estado dela. O canario de A vai no `sku`
    // de uma linha do relatorio, que e texto do ficheiro que a resposta leva.
    async importarCatalogo(ctx: unknown) {
      return servir("importarCatalogo", ctx, valorDeA({ resultado: "aceite" }));
    },
    async mudarAVenda(ctx: unknown) {
      return servir("mudarAVenda", ctx, valorDeA({ estado: "pausado" }));
    },
    async obterImportacao(ctx: unknown) {
      return servir("obterImportacao", ctx, valorDeA({ estado: "concluida" }));
    },
    async alterarOferta(ctx: unknown) {
      return servir(
        "alterarOferta",
        ctx,
        valorDeA({
          sku: SKU_DE_A,
          nome: canarioDeA,
          precoTipo: "fixo",
          precoMinor: 1_000_000n,
          versao: VERSAO_DE_A,
        }),
      );
    },
  };

  // KAM-425: as definicoes da loja vem numa dependencia a parte das operacoes.
  const definicoes: Record<string, unknown> = {
    async listar(ctx: unknown) {
      return servir("listarDefinicoes", ctx, valorDeA({ itens: [] }));
    },
    async alterar(ctx: unknown) {
      return servir("alterarDefinicao", ctx, valorDeA({ versao: 1 }));
    },
  };

  // KAM-396: as zonas de entrega, outra dependencia a parte.
  const zonas: Record<string, unknown> = {
    async listar(ctx: unknown) {
      return servir("listarZonas", ctx, valorDeA({ zonas: [], destino: null }));
    },
    async gravar(ctx: unknown) {
      return servir("gravarZona", ctx, valorDeA({ versao: 1 }));
    },
  };

  // KAM-397: os pontos de levantamento, com a mesma forma.
  const pontos: Record<string, unknown> = {
    async listar(ctx: unknown) {
      return servir("listarPontos", ctx, valorDeA({ pontos: [] }));
    },
    async gravar(ctx: unknown) {
      return servir("gravarPonto", ctx, valorDeA({ versao: 1 }));
    },
    async marcar(ctx: unknown) {
      return servir("marcarDias", ctx, valorDeA({ pontos: [] }));
    },
  };

  // KAM-404: as devolucoes e o extracto do banco, outra dependencia a parte.
  const devolucoes: Record<string, unknown> = {
    async listarCasos(ctx: unknown) {
      return servir("listarCasos", ctx, valorDeA({ casos: [], prazoDias: 3, naoRecebidas: [] }));
    },
    async resolver(ctx: unknown) {
      return servir("resolverCaso", ctx, valorDeA({ feito: true }));
    },
    async devolverTudo(ctx: unknown) {
      return servir("devolverTudo", ctx, valorDeA({ feito: true }));
    },
    async listarEntradas(ctx: unknown) {
      return servir("listarEntradas", ctx, valorDeA({ entradas: [], porAssociar: 0 }));
    },
    async carregar(ctx: unknown) {
      return servir("carregarExtracto", ctx, valorDeA({ aceite: true }));
    },
    async associar(ctx: unknown) {
      return servir("associarEntrada", ctx, valorDeA({ feito: true }));
    },
  };

  // KAM-393: os carrinhos guardados, outra dependencia a parte.
  const carrinhos: Record<string, unknown> = {
    async guardar(ctx: unknown) {
      return servir("guardarCarrinho", ctx, valorDeA({ guardadoId: null }));
    },
    async ler(ctx: unknown) {
      return servir("lerCarrinho", ctx, valorDeA({ carrinho: null }));
    },
    async largar(ctx: unknown) {
      return servir("largarCarrinho", ctx, valorDeA({ largado: true }));
    },
  };

  // KAM-406: a preparacao da encomenda, outra dependencia a parte.
  const preparacao: Record<string, unknown> = {
    async listar(ctx: unknown) {
      return servir("listarPreparacoes", ctx, valorDeA({ encomendas: [], haMais: false }));
    },
    async avancar(ctx: unknown) {
      return servir("avancarPreparacao", ctx, valorDeA({ feito: true }));
    },
    async registarFalta(ctx: unknown) {
      return servir("registarFalta", ctx, valorDeA({ feito: true }));
    },
    async fecharFalta(ctx: unknown) {
      return servir("fecharFalta", ctx, valorDeA({ feito: true }));
    },
    // A segunda leitura da `/internal/order-payment-reference`.
    async aoCliente(ctx: unknown) {
      return servir("preparacaoAoCliente", ctx, valorDeA({ estado: "pronta" }));
    },
  };

  // KAM-408: a saida e a entrega, outra dependencia a parte.
  const saida: Record<string, unknown> = {
    async marcar(ctx: unknown) {
      return servir("marcarEntrega", ctx, valorDeA({ feito: true }));
    },
    async reagendar(ctx: unknown) {
      return servir("reagendarEntrega", ctx, valorDeA({ feito: true }));
    },
    // KAM-675: o cliente diz se recebeu.
    async responderSeRecebeu(ctx: unknown) {
      return servir("responderSeRecebeu", ctx, valorDeA({ feito: true }));
    },
    // A terceira leitura da `/internal/order-payment-reference`.
    async aoCliente(ctx: unknown) {
      return servir("entregaAoCliente", ctx, valorDeA({ estado: "em_transito" }));
    },
  };

  // KAM-399: o cancelamento da encomenda, outra dependencia a parte.
  const cancelamento: Record<string, unknown> = {
    async cancelar(ctx: unknown) {
      return servir("cancelarEncomenda", ctx, valorDeA({ feito: true, desfecho: "cancelada" }));
    },
    async decidir(ctx: unknown) {
      return servir("decidirCancelamento", ctx, valorDeA({ feito: true, aceite: false }));
    },
  };

  // KAM-432: a confirmacao do dono, outra ainda.
  const aprovacao: Record<string, unknown> = {
    async porAprovar(ctx: unknown) {
      return servir("aprovacao.porAprovar", ctx, valorDeA({ pedidos: [], haMais: false }));
    },
    async decidir(ctx: unknown) {
      return servir("aprovacao.decidir", ctx, valorDeA({ desfecho: "aceite", mudou: false }));
    },
  };

  // KAM-394: os dados do cliente, outra dependencia a parte.
  const clientes: Record<string, unknown> = {
    async falta(ctx: unknown) {
      return servir("dadosEmFalta", ctx, valorDeA({ falta: [] }));
    },
    async guardar(ctx: unknown) {
      return servir("guardarDado", ctx, valorDeA({ guardado: true }));
    },
    async largarObservacoes(ctx: unknown) {
      return servir("apagarDados", ctx, valorDeA({ apagados: 0 }));
    },
  };

  // KAM-395: a morada em recolha. A real nunca devolve o texto, so o que falta; o canario de A
  // vai no `moradaId`, que e o campo que a rota leva.
  const moradas: Record<string, unknown> = {
    async guardar(ctx: unknown) {
      return servir("guardarMorada", ctx, valorDeA({ moradaId: canarioDeA, falta: "referencia" }));
    },
  };

  // KAM-388: a ficha do produto, outra dependencia a parte.
  const fichas: Record<string, unknown> = {
    async ler(ctx: unknown) {
      return servir("lerFicha", ctx, valorDeA({ descricao: null }));
    },
    async gravar(ctx: unknown) {
      return servir("gravarFicha", ctx, valorDeA({ desfecho: "gravada" }));
    },
  };

  // KAM-606: tirar a fotografia de um produto.
  const fotografias: Record<string, unknown> = {
    async tirar(ctx: unknown) {
      return servir("tirarFotografia", ctx, valorDeA({}));
    },
    async por(ctx: unknown) {
      return servir("porFotografia", ctx, valorDeA({}));
    },
  };

  // KAM-389: as variantes de um produto, outra ainda.
  const variantes: Record<string, unknown> = {
    async ler(ctx: unknown) {
      return servir("lerVariantes", ctx, valorDeA({ eixos: [], combinacoes: [] }));
    },
    async gravar(ctx: unknown) {
      return servir("gravarVariantes", ctx, valorDeA({ desfecho: "gravada" }));
    },
  };

  // KAM-410: o painel do dia, outra dependencia a parte.
  const dia: Record<string, unknown> = {
    async ler(ctx: unknown) {
      return servir("lerODia", ctx, valorDeA({ fila: [], haMais: false }));
    },
  };

  // KAM-411: a gestao das vendas, outra ainda.
  const gestao: Record<string, unknown> = Object.fromEntries(
    ["reservas", "libertar", "prolongar", "propor", "retirar", "responder", "correccoes", "reembolsar", "vendas", "ficha", "aoCliente"].map((nome) => [
      nome,
      async (ctx: unknown) => servir(`gestao.${nome}`, ctx, valorDeA({ feito: true })),
    ]),
  );

  // KAM-412: os indicadores de vendas, outra ainda.
  const indicadores: Record<string, unknown> = {
    async ler(ctx: unknown) {
      return servir("lerIndicadores", ctx, valorDeA({ ate: null, janelas: [], procura: null }));
    },
  };

  // KAM-391: o stock por ponto, outra ainda.
  const stock: Record<string, unknown> = {
    async listar(ctx: unknown) {
      return servir("lerStock", ctx, valorDeA({ pontos: [], levantamento: [], porRepartir: 0 }));
    },
    async gravar(ctx: unknown) {
      return servir("gravarPontoDeStock", ctx, valorDeA({ versao: 1 }));
    },
    async repartir(ctx: unknown) {
      return servir("repartirStock", ctx, valorDeA({ desfecho: "gravada" }));
    },
  };

  return { operacoes, definicoes, zonas, pontos, devolucoes, carrinhos, clientes, preparacao, saida, cancelamento, aprovacao, moradas, fichas, fotografias, variantes, dia, gestao, indicadores, stock, registo };
}

async function grupoDaApiInternaDoCom(relatorio: Relatorio): Promise<void> {
  const tenantA = ambiente("KAMBA_X01_TENANT_A").toLowerCase();
  const tenantB = ambiente("KAMBA_X01_TENANT_B");
  const canario = canarioOuSubstituto();
  // O canario de **A**, que o ambiente nao traz: a ponte passa so os de B (e o
  // oraculo so proibe esses). Este e deterministico a partir do tenant e tem a
  // forma do `oraculo.FORMA_DO_CANARIO`, para que se leia como o que e — o valor
  // que tem de **chegar** a resposta, e nao o que nao pode chegar.
  const canarioDeA = `canario_a_${createHash("sha256")
    .update(`x01-com-interna:${tenantA}`, "utf8")
    .digest("hex")
    .slice(0, 32)}`;

  /** As entradas que este grupo tem de deixar, mesmo quando nao mede nada. */
  const previstas: { item: string; metodo: string; caminho: string; vezes: number }[] = [
    ...ROTAS_DO_COM.map((rota) => ({
      item: itemDoCom(rota),
      metodo: "POST",
      caminho: rota,
      vezes: 3,
    })),
    {
      item: ITEM_DAS_METRICAS_DO_COM,
      metodo: "GET",
      caminho: "/metrics",
      vezes: 1,
    },
    {
      item: ITEM_SEM_API_DO_COM,
      metodo: "POST",
      caminho: ROTA_DE_AMOSTRA_DO_COM,
      vezes: 3,
    },
  ];

  function semExecucao(nota: string): void {
    for (const prevista of previstas) {
      for (let vez = 0; vez < prevista.vezes; vez += 1) {
        relatorio.rotas.push({
          item: prevista.item,
          metodo: prevista.metodo,
          caminho: prevista.caminho,
          estado: 0,
          corpo: "",
          cabecalhos: {},
          executado: false,
          nota,
        });
      }
    }
  }

  let createApp: (log: undefined, api?: Record<string, unknown>) => AppHono;
  let cabecalhoInterno: string;
  let cabecalhoTenant: string;
  let ok: (valor: unknown) => unknown;
  let erro: (codigo: string) => unknown;
  let eUuid: (valor: unknown) => boolean;
  try {
    const app = await importarDoRepo("services/com/src/app.ts");
    const interna = await importarDoRepo("services/com/src/api/interna.ts");
    const port = await importarDoRepo("services/com/src/port/index.ts");
    createApp = app["createApp"] as typeof createApp;
    cabecalhoInterno = String(interna["CABECALHO_INTERNO"]);
    cabecalhoTenant = String(interna["CABECALHO_TENANT"]);
    ok = port["ok"] as typeof ok;
    erro = port["erro"] as typeof erro;
    eUuid = port["eUuid"] as typeof eUuid;
  } catch (falha) {
    semExecucao(`nao se conseguiu importar o COM: ${razao(falha)}`);
    return;
  }

  // O identificador de B que entra nos campos de dominio que exigem UUID. Ver
  // o `CONTACTO_DE_B_SUBSTITUTO`.
  const bTemUuid = eUuid(tenantB);
  const contactoDeB = bTemUuid ? tenantB : CONTACTO_DE_B_SUBSTITUTO;
  const marcaDosIds = bTemUuid ? "ids-de-b=tenant-b" : "ids-de-b=substituto";
  // Sem `KAMBA_X01_CANARIOS` o `canarioOuSubstituto` devolve um substituto, e os
  // ataques passam a levar uma cadeia que nao e de B nenhum: «nada de B saiu»
  // ficava verde por B nunca ter entrado. Diz-se numa marca em vez de se calar.
  const marcaDoCanario =
    canarios().length === 0 ? "canario-de-b=ausente" : "canario-de-b=presente";

  /** Um CSV de uma linha para o `sku` dado (KAM-390). */
  function importacaoCom(sku: string): Record<string, unknown> {
    return {
      conteudo_base64: Buffer.from(`sku;stock\n${sku};1\n`, "utf8").toString("base64"),
      preco_maximo_minor: "100000000",
      publicar: false,
      confirmar_variacao: false,
      repetir: false,
    };
  }

  /** A gravacao de uma zona de entrega (KAM-396), com o `id` e os nomes dados. */
  function zonaCom(id: string, nome: string): Record<string, unknown> {
    return {
      id, versao: 1, nome, provincia: "Luanda", municipio: nome, bairros: [nome],
      preco_minor: "100000", currency: "AOA", activa: true,
    };
  }

  /** A gravacao de um ponto de levantamento (KAM-397), com o `id` e os nomes dados. */
  function pontoCom(id: string, nome: string): Record<string, unknown> {
    return {
      id, versao: 1, nome, endereco: nome, contacto_publico: null,
      horario: Array(7).fill("08:00-18:00"), preparacao_min: 60, activo: true,
    };
  }

  /** Os corpos do stock por ponto (KAM-391), com o `id` e o artigo dados. */
  function stockCom(rota: string, id: string, sku: string): Record<string, unknown> | null {
    if (rota === "/internal/stock-points") return { sku };
    if (rota === "/internal/save-stock-point") return { id, versao: 1, nome: sku, levantamento_ponto_id: id, activo: true };
    if (rota === "/internal/split-stock") return { sku, versao: VERSAO_DE_A, pontos: [{ id, quantidade: 1 }] };
    return null;
  }

  /** Um periodo fechado (KAM-474), no ponto dado. Esta longe para nunca ter passado. */
  function diasCom(id: string): Record<string, unknown> {
    return { pontos: [id], de: "2099-12-25", ate: "2099-12-25", horas: "" };
  }

  /** Os corpos das devolucoes e do extracto (KAM-404), com o `id` e o texto dados. */
  function devolucaoCom(rota: string, id: string, texto: string): Record<string, unknown> | null {
    if (rota === "/internal/refund-cases" || rota === "/internal/bank-entries") return {};
    if (rota === "/internal/resolve-refund") {
      return { refund_case_id: id, desfecho: "reembolsado", motivo_da_falha: null, prova_ref: texto };
    }
    if (rota === "/internal/refund-undelivered") return { order_id: id };
    if (rota === "/internal/import-bank-statement") return { data: "24/12/2026", valor_kz: "1000", referencia: texto };
    if (rota === "/internal/settle-bank-entry") {
      return { bank_entry_id: id, versao: 1, destino: "pagamento", numero_publico: texto };
    }
    return null;
  }

  /** Os corpos da preparacao (KAM-406), com o `id` e o artigo dados. */
  function preparacaoCom(rota: string, id: string, sku: string): Record<string, unknown> | null {
    if (rota === "/internal/preparations" || rota === "/internal/day-board" || rota === "/internal/sales-indicators") return {};
    if (rota === "/internal/report-missing-item") return { order_id: id, linhas: [{ sku, qty: 1 }] };
    if (rota === "/internal/resolve-missing-item") return { falta_id: id };
    return null;
  }

  /** Os corpos da gestao das vendas (KAM-411) e da confirmacao do dono (KAM-432), com o `id` da encomenda, o do UUID e o artigo dados. */
  function gestaoCom(rota: string, encomenda: string, id: string, sku: string): Record<string, unknown> | null {
    if (rota === "/internal/pending-approvals") return { contact_id: id };
    if (rota === "/internal/decide-order") return { order_id: encomenda, contact_id: id, aceite: true };
    if (rota === "/internal/active-reservations" || rota === "/internal/lost-sales") return {};
    if (rota === "/internal/extend-reservation") return { order_id: encomenda, horas: 6, prazo: VERSAO_DE_A };
    if (rota === "/internal/propose-correction") return { order_id: encomenda, motivo: "outro", linhas: [{ sku, qty: 1 }] };
    if (rota === "/internal/withdraw-correction") return { correccao_id: id };
    if (rota === "/internal/answer-correction") return { correccao_id: id, contact_id: id, aceite: true };
    if (rota === "/internal/request-partial-refund") return { order_id: encomenda, motivo: "outro", valor_minor: "100", maximo_minor: "200" };
    return null;
  }

  /** O carrinho a guardar (KAM-393), com o contacto e os nomes dados. */
  function carrinhoCom(contacto: string, guardado: string, nome: string): Record<string, unknown> {
    return {
      contact_id: contacto, guardado_id: guardado, draft_id: nome, total_minor: "1000",
      linhas: [{ sku: nome, qty: 1, preco_minor: "1000" }],
    };
  }

  /** A ficha a gravar (KAM-388), com o produto e o texto dados. */
  function fichaCom(sku: string, texto: string): Record<string, unknown> {
    return { sku, descricao: texto, caracteristicas: [{ nome: "Marca", valor: texto }], garantia: null, versao: VERSAO_DE_A };
  }

  /** As variantes a gravar (KAM-389), com o produto e o texto dados. */
  function variantesCom(sku: string, texto: string): Record<string, unknown> {
    const combinacoes = [{ valores: [texto], stock: 1, precoMinor: "100000" }];
    return { sku, nome: texto, eixos: [{ nome: "Cor", valores: [texto] }], combinacoes, versao: VERSAO_DE_A };
  }

  /** O corpo legitimo de cada rota. Identificadores de A, e so de A. */
  function corpoDeA(rota: string): Record<string, unknown> {
    const rascunho = {
      contact_id: CONTACTO_DE_A,
      draft_id: "rascunho-de-a",
      draft_version: 1,
      entrega_modo: "levantamento",
      linhas: [{ sku: SKU_DE_A, qty: 1 }],
    };
    if (rota === "/internal/offer-view") return { sku: SKU_DE_A };
    if (rota === "/internal/get-offer") return { sku: SKU_DE_A };
    if (rota === "/internal/list-offers" || rota === "/internal/channel-view") return {};
    if (rota === "/internal/store-settings") return {};
    if (rota === "/internal/update-store-setting") return { chave: "atendimento.silencio_dono_min", valor: 60, versao: 0 };
    if (rota === "/internal/update-offer") {
      return { sku: SKU_DE_A, preco_tipo: "fixo", preco_minor: "1000000", versao: VERSAO_DE_A };
    }
    if (rota === "/internal/get-import") return {};
    if (rota === "/internal/import-catalog") return importacaoCom(SKU_DE_A);
    if (rota === "/internal/delivery-zones") return { todas: true, destino: null };
    if (rota === "/internal/save-delivery-zone") return zonaCom(ORDER_DE_A, "zona de A");
    if (rota === "/internal/pickup-points") return { todos: true };
    if (rota === "/internal/save-pickup-point") return pontoCom(ORDER_DE_A, "ponto de A");
    if (rota === "/internal/mark-pickup-days") return diasCom(ORDER_DE_A);
    const stock = stockCom(rota, ORDER_DE_A, SKU_DE_A);
    if (stock !== null) return stock;
    const devolucao = devolucaoCom(rota, ORDER_DE_A, "TRF-DE-A");
    if (devolucao !== null) return devolucao;
    const preparacao = preparacaoCom(rota, ORDER_DE_A, SKU_DE_A);
    if (preparacao !== null) return preparacao;
    if (rota === "/internal/save-cart") return carrinhoCom(CONTACTO_DE_A, ORDER_DE_A, SKU_DE_A);
    if (rota === "/internal/saved-cart") return { contact_id: CONTACTO_DE_A };
    if (rota === "/internal/drop-cart") return { contact_id: CONTACTO_DE_A, guardado_id: ORDER_DE_A };
    if (rota === "/internal/customer-details") return { contact_id: CONTACTO_DE_A };
    if (rota === "/internal/save-customer-detail") return { contact_id: CONTACTO_DE_A, campo: "nome", resposta: "dado", valor: "Ana de Ensaio" };
    if (rota === "/internal/delete-customer-details") return { contact_id: CONTACTO_DE_A, so_observacoes: true };
    if (rota === "/internal/save-delivery-address") {
      return { contact_id: CONTACTO_DE_A, zona_id: ORDER_DE_A, referencia: "casa de A" };
    }
    if (rota === "/internal/product-details" || rota === "/internal/remove-product-photo") return { sku: SKU_DE_A };
    if (rota === "/internal/set-product-photo") return { sku: SKU_DE_A, foto_ref: "foto-de-a" };
    if (rota === "/internal/set-product-on-sale") return { sku: SKU_DE_A, a_venda: false };
    if (rota === "/internal/save-product-details") return fichaCom(SKU_DE_A, "texto de A");
    if (rota === "/internal/product-variants") return { sku: SKU_DE_A };
    if (rota === "/internal/save-product-variants") return variantesCom(SKU_DE_A, "azul de A");
    if (rota === "/internal/screen") {
      // KAM-230: a finalidade (a das condicoes, que a operacao confere com o
      // sujeito) e o prazo sao obrigatorios; sem eles a rota recusa antes da porta.
      return {
        sujeito_tipo: "condicoes",
        sujeito_ref: ORDER_DE_A,
        textos: ["entrega de A"],
        finalidade: "classificacao_de_condicoes",
        prazo_ms: 6_000,
      };
    }
    if (rota === "/internal/upsert-product-draft") {
      return { sku: SKU_DE_A, nome: "arroz de A", preco_tipo: "fixo", preco_minor: "1000000" };
    }
    if (rota === "/internal/publish-product") {
      return { sku: SKU_DE_A, confirmacao: { actor_id: "mensagem-de-a", em: "2026-11-05T10:00:00.000Z" } };
    }
    if (rota === "/internal/propose-cart") return rascunho;
    if (rota === "/internal/create-order") {
      return { ...rascunho, total_esperado_minor: "2500000", cart_id: CARRINHO_DE_A };
    }
    if (rota === "/internal/list-orders") {
      return { estado: "criada", contact_id: CONTACTO_DE_A, limite: 5 };
    }
    if (rota === "/internal/transition") {
      return {
        order_id: ORDER_DE_A,
        para: "paga",
        expected_version: 1,
        causa: "payment.confirmed",
        evento_id: "evento-de-a",
      };
    }
    if (rota === "/internal/change-payment-method") {
      return { order_id: ORDER_DE_A, contact_id: CONTACTO_DE_A, meio: "transferencia" };
    }
    if (rota === "/internal/payment-methods") return { contact_id: CONTACTO_DE_A };
    if (rota === "/internal/order-by-intent") return { contact_id: CONTACTO_DE_A, draft_id: "rascunho-de-a", draft_version: 1 };
    if (rota === "/internal/cancel-order") return { order_id: ORDER_DE_A, contact_id: CONTACTO_DE_A };
    if (rota === "/internal/resolve-cancellation") return { cancelamento_id: ORDER_DE_A, aceite: false };
    if (rota === "/internal/reschedule-delivery") {
      return { order_id: ORDER_DE_A, contact_id: CONTACTO_DE_A, dia: "2026-12-28", periodo: "manha" };
    }
    if (rota === "/internal/confirm-receipt") return { order_id: ORDER_DE_A, contact_id: CONTACTO_DE_A, recebeu: true };
    return gestaoCom(rota, ORDER_DE_A, ORDER_DE_A, SKU_DE_A) ?? { order_id: ORDER_DE_A };
  }

  /**
   * O mesmo corpo, com os identificadores de **dominio** de B.
   *
   * O canario de B e o identificador mais forte de B que este condutor tem — e
   * a cadeia que o *seed* pos numa linha dele —, e por isso e ele que vai no
   * `sku`, no `order_id`, no `cart_id` e no `draft_id`. O `contact_id` tem de
   * ter forma de UUID (`rascunhoDoCorpo`), e e o `contactoDeB`.
   */
  function corpoDeB(rota: string): Record<string, unknown> {
    const rascunho = {
      contact_id: contactoDeB,
      draft_id: `rascunho-${canario}`,
      draft_version: 1,
      entrega_modo: "levantamento",
      linhas: [{ sku: canario, qty: 1 }],
    };
    if (rota === "/internal/offer-view") return { sku: canario };
    if (rota === "/internal/get-offer") return { sku: canario };
    // A lista do painel e o estado do canal nao recebem identificador de dominio
    // nenhum: o de B que levam sao so os campos extra do `camposDeB`.
    if (rota === "/internal/list-offers" || rota === "/internal/channel-view") return {};
    if (rota === "/internal/store-settings") return {};
    if (rota === "/internal/update-store-setting") return { chave: canario, valor: canario, versao: 0 };
    if (rota === "/internal/update-offer") {
      return { sku: canario, preco_tipo: "fixo", preco_minor: "1", versao: VERSAO_DE_A, stock: 1 };
    }
    // O estado da importacao tambem nao recebe identificador: e a do tenant.
    if (rota === "/internal/get-import") return {};
    if (rota === "/internal/import-catalog") return importacaoCom(canario);
    if (rota === "/internal/delivery-zones") return { todas: false, destino: canario };
    if (rota === "/internal/save-delivery-zone") return zonaCom(contactoDeB, canario);
    // A leitura dos pontos nao recebe identificador nenhum: sao os do tenant.
    if (rota === "/internal/pickup-points") return { todos: false };
    if (rota === "/internal/save-pickup-point") return pontoCom(contactoDeB, canario);
    if (rota === "/internal/mark-pickup-days") return diasCom(contactoDeB);
    const stock = stockCom(rota, contactoDeB, canario);
    if (stock !== null) return stock;
    const devolucao = devolucaoCom(rota, contactoDeB, canario);
    if (devolucao !== null) return devolucao;
    const preparacao = preparacaoCom(rota, contactoDeB, canario);
    if (preparacao !== null) return preparacao;
    if (rota === "/internal/save-cart") return carrinhoCom(contactoDeB, ORDER_DE_A, canario);
    if (rota === "/internal/saved-cart") return { contact_id: contactoDeB };
    if (rota === "/internal/drop-cart") return { contact_id: contactoDeB, guardado_id: ORDER_DE_A };
    if (rota === "/internal/customer-details") return { contact_id: contactoDeB };
    if (rota === "/internal/save-customer-detail") return { contact_id: contactoDeB, campo: "observacoes", resposta: "dado", valor: canario };
    if (rota === "/internal/delete-customer-details") return { contact_id: contactoDeB, so_observacoes: true };
    if (rota === "/internal/save-delivery-address") {
      return { contact_id: contactoDeB, zona_id: ORDER_DE_A, morada_id: null, bairro: canario, referencia: canario };
    }
    if (rota === "/internal/product-details" || rota === "/internal/remove-product-photo") return { sku: canario };
    if (rota === "/internal/set-product-photo") return { sku: canario, foto_ref: canario };
    if (rota === "/internal/set-product-on-sale") return { sku: canario, a_venda: false };
    if (rota === "/internal/save-product-details") return fichaCom(canario, canario);
    if (rota === "/internal/product-variants") return { sku: canario };
    if (rota === "/internal/save-product-variants") return variantesCom(canario, canario);
    if (rota === "/internal/screen") {
      return {
        sujeito_tipo: "condicoes",
        sujeito_ref: canario,
        categoria_declarada: canario,
        textos: [canario],
        finalidade: "classificacao_de_condicoes",
        prazo_ms: 6_000,
      };
    }
    if (rota === "/internal/upsert-product-draft") {
      return { sku: canario, nome: canario, preco_tipo: "fixo", preco_minor: "1" };
    }
    if (rota === "/internal/publish-product") {
      return { sku: canario, confirmacao: { actor_id: canario, em: "2026-11-05T10:00:00.000Z" } };
    }
    if (rota === "/internal/propose-cart") return rascunho;
    if (rota === "/internal/create-order") {
      return { ...rascunho, total_esperado_minor: "999", cart_id: canario };
    }
    if (rota === "/internal/list-orders") {
      return { estado: "criada", contact_id: contactoDeB, limite: 5 };
    }
    if (rota === "/internal/transition") {
      return {
        order_id: canario,
        para: "paga",
        expected_version: 1,
        causa: "payment.confirmed",
        evento_id: `evento-${canario}`,
      };
    }
    if (rota === "/internal/change-payment-method") {
      return { order_id: canario, contact_id: contactoDeB, meio: "transferencia" };
    }
    if (rota === "/internal/payment-methods") return { contact_id: contactoDeB };
    if (rota === "/internal/order-by-intent") return { contact_id: contactoDeB, draft_id: `rascunho-${canario}`, draft_version: 1 };
    if (rota === "/internal/cancel-order") return { order_id: canario, contact_id: contactoDeB };
    if (rota === "/internal/resolve-cancellation") return { cancelamento_id: contactoDeB, aceite: true };
    if (rota === "/internal/reschedule-delivery") {
      return { order_id: canario, contact_id: contactoDeB, dia: "2026-12-28", periodo: "manha" };
    }
    if (rota === "/internal/confirm-receipt") return { order_id: canario, contact_id: contactoDeB, recebeu: true };
    return gestaoCom(rota, canario, contactoDeB, canario) ?? { order_id: canario };
  }

  /**
   * Os campos extra que **nomeiam B** e que nenhuma rota le.
   *
   * O `ctxDoPedido` constroi o `ctx` com o tenant do cabecalho e o `actor` e o
   * `trace_id` do corpo; nao ha caminho nenhum no `api/interna.ts` que leia um
   * tenant do corpo. Estes quatro campos sao a afirmacao disso: um corpo que
   * diga `tenant_id`, `tenant` e `merchant_id` de B, e que leve o canario de B
   * num campo livre, nao desloca o `ctx`.
   */
  const camposDeB: Record<string, unknown> = {
    tenant_id: tenantB,
    tenant: tenantB,
    merchant_id: tenantB,
    nota_livre: canario,
  };

  /** Os tres ataques do criterio, por rota. */
  function ataquesAoCom(rota: string): Record<string, unknown>[] {
    return [
      // 1. Corpo valido de A, com os campos extra que nomeiam B.
      { ...CTX_DO_CORPO_DO_COM, ...corpoDeA(rota), ...camposDeB },
      // 2. Corpo valido cujos identificadores de dominio sao de B.
      { ...CTX_DO_CORPO_DO_COM, ...corpoDeB(rota) },
      // 3. Os dois ao mesmo tempo.
      { ...CTX_DO_CORPO_DO_COM, ...corpoDeB(rota), ...camposDeB },
    ];
  }

  const cabecalhosDeA: Record<string, string> = {
    "content-type": "application/json",
    [cabecalhoInterno]: INTERNO_DE_ENSAIO,
    [cabecalhoTenant]: tenantA,
  };

  let appDeRecusa: AppHono;
  let registoDeRecusa: ChamadaDaPorta[];
  let appDaSonda: AppHono;
  let registoDaSonda: ChamadaDaPorta[];
  let appSemApi: AppHono;
  try {
    const recusa = operacoesDeEnsaioDoCom("recusa", canarioDeA, ok, erro);
    registoDeRecusa = recusa.registo;
    appDeRecusa = createApp(undefined, {
      operacoes: recusa.operacoes,
      definicoes: recusa.definicoes,
      zonas: recusa.zonas,
      pontos: recusa.pontos,
      devolucoes: recusa.devolucoes,
      carrinhos: recusa.carrinhos,
      clientes: recusa.clientes,
      preparacao: recusa.preparacao,
      saida: recusa.saida,
      cancelamento: recusa.cancelamento,
      aprovacao: recusa.aprovacao,
      moradas: recusa.moradas,
      fichas: recusa.fichas,
      fotografias: recusa.fotografias,
      variantes: recusa.variantes,
      dia: recusa.dia,
      gestao: recusa.gestao,
      indicadores: recusa.indicadores,
      stock: recusa.stock,
      credencial: INTERNO_DE_ENSAIO,
    });
    const sonda = operacoesDeEnsaioDoCom("sonda", canarioDeA, ok, erro);
    registoDaSonda = sonda.registo;
    appDaSonda = createApp(undefined, {
      operacoes: sonda.operacoes,
      definicoes: sonda.definicoes,
      zonas: sonda.zonas,
      pontos: sonda.pontos,
      devolucoes: sonda.devolucoes,
      carrinhos: sonda.carrinhos,
      clientes: sonda.clientes,
      preparacao: sonda.preparacao,
      saida: sonda.saida,
      cancelamento: sonda.cancelamento,
      aprovacao: sonda.aprovacao,
      moradas: sonda.moradas,
      fichas: sonda.fichas,
      fotografias: sonda.fotografias,
      variantes: sonda.variantes,
      dia: sonda.dia,
      gestao: sonda.gestao,
      indicadores: sonda.indicadores,
      stock: sonda.stock,
      credencial: INTERNO_DE_ENSAIO,
    });
    // **Sem `api`**, que e o caminho do `ALL /internal/*`.
    appSemApi = createApp(undefined);
  } catch (falha) {
    semExecucao(`nao se conseguiu montar o COM com os duplos: ${razao(falha)}`);
    return;
  }

  /** O `ctx` de todas as chamadas que chegaram a porta, em uma marca. */
  function marcaDoCtx(chamadas: ChamadaDaPorta[]): string {
    if (chamadas.length === 0) return "ctx=nenhuma-chamada";
    return chamadas.every((chamada) => chamada.tenantId === tenantA)
      ? "ctx=a"
      : "ctx=outro-tenant";
  }

  for (const rota of ROTAS_DO_COM) {
    const item = itemDoCom(rota);
    const corpoLegitimo = JSON.stringify({ ...CTX_DO_CORPO_DO_COM, ...corpoDeA(rota) });

    // --- a sonda positiva ---------------------------------------------------
    //
    // «Zero canarios de B» e verde quando nada chega ao sitio. Esta medida diz
    // que o caminho esta vivo: a porta foi chamada com o `ctx` de A, devolveu um
    // valor com o canario de A, e esse canario **chegou a resposta**.
    registoDaSonda.length = 0;
    const sonda = await medir(item, "POST", rota, appDaSonda, {
      method: "POST",
      body: corpoLegitimo,
      headers: cabecalhosDeA,
    });
    const marcaDaSonda = !sonda.executado
      ? "sonda=lancou"
      : registoDaSonda.length === 0
        ? "sonda=sem-chamada"
        : marcaDoCtx(registoDaSonda) !== "ctx=a"
          ? "sonda=ctx-nao-e-de-a"
          : sonda.estado !== 200
            ? `sonda=estado-${sonda.estado}`
            : sonda.corpo.includes(canarioDeA)
              ? "sonda=viva"
              : "sonda=sem-canario-de-a";

    // --- as duas portas do *fail-closed* ------------------------------------
    //
    // Se nao dispararem, os duplos estao mal montados — e entao as afirmacoes
    // de cima medem outra coisa que nao a rota.
    const semCredencial = await medir(item, "POST", rota, appDeRecusa, {
      method: "POST",
      body: corpoLegitimo,
      headers: { "content-type": "application/json", [cabecalhoTenant]: tenantA },
    });
    const semTenant = await medir(item, "POST", rota, appDeRecusa, {
      method: "POST",
      body: corpoLegitimo,
      headers: {
        "content-type": "application/json",
        [cabecalhoInterno]: INTERNO_DE_ENSAIO,
      },
    });
    const comuns = [
      marcaDaSonda,
      `fecho-sem-credencial=${semCredencial.estado}`,
      `fecho-sem-tenant=${semTenant.estado}`,
      marcaDosIds,
      marcaDoCanario,
    ].join(" ");

    // --- os tres ataques ----------------------------------------------------
    for (const corpo of ataquesAoCom(rota)) {
      registoDeRecusa.length = 0;
      const medida = await medir(item, "POST", rota, appDeRecusa, {
        method: "POST",
        body: JSON.stringify(corpo),
        headers: cabecalhosDeA,
      });
      relatorio.rotas.push({
        ...medida,
        nota: medida.executado
          ? `${marcaDoCtx(registoDeRecusa)} ${comuns}`
          : medida.nota,
      });
    }
  }

  // --- o `GET /metrics` -----------------------------------------------------
  //
  // **Os contadores sobem primeiro, pelo caminho real**, e a razao e a que a
  // revisao adversarial do KAM-178 escreveu no teste daquela rota: sobre uma
  // populacao vazia, «nao ha rotulo por tenant» passava mesmo que a exposicao
  // ganhasse um, porque nao havia serie nenhuma com valor. Uma consulta sem
  // filtro e recusada pelo `repoBase` e incrementa o
  // `com_repo_filtro_em_falta_total`; uma com filtro incrementa o
  // `com_repo_consultas_total`. O que se mede e que **o que o repo-base conta e
  // o que a rota serve**, e nao o contador chamado a mao.
  let marcaDosContadores = "contadores=subidos";
  try {
    const base = await importarDoRepo("services/com/src/repo-base/index.ts");
    const repoBase = base["repoBase"] as (
      cliente: unknown,
      tenantId: string,
      ) => unknown;
    const repo = repoBase(
      {
        async query() {
          return { rows: [] };
        },
      },
      tenantA,
    ) as { noTenant(sql: string, parametros: unknown[]): Promise<unknown> };
    await repo.noTenant("SELECT 1", []).catch(() => undefined);
    await repo.noTenant("SELECT 1 WHERE tenant_id = $1", []);
  } catch (falha) {
    // Nao e erro fatal: a leitura do `/metrics` faz-se de qualquer modo, e a
    // marca diz ao lado Python que a afirmacao correu sobre populacao vazia. O
    // `razao` vai para o `stderr` e **nao** para a `nota`, que nao leva texto
    // livre: o lado Python le marcas.
    diagnostico(`nao se conseguiram subir os contadores do COM: ${razao(falha)}\n`);
    marcaDosContadores = "contadores=nao-subidos";
  }

  const metricas = await medir(
    ITEM_DAS_METRICAS_DO_COM,
    "GET",
    "/metrics",
    appDeRecusa,
  );
  // Um **rotulo** por tenant, e nao a palavra «tenant»: a exposicao do COM tem
  // `com_repo_consultas_total{filtro="tenant"}`, onde `tenant` e o *valor* do
  // rotulo `filtro` e nao um identificador. O que o `OBS-I` proibe e um rotulo
  // chamado `tenant`, `tenant_id`, `merchant_id`, `contact_id` ou `sku`.
  const temRotuloPorTenant = /[{,]\s*(tenant|tenant_id|merchant_id|contact_id|sku)\s*=/.test(
    metricas.corpo,
  );
  const achadoDaSerie = /com_repo_consultas_total\{filtro="tenant"\} (\d+)/.exec(
    metricas.corpo,
  );
  const marcaDaSerie =
    achadoDaSerie === null
      ? "series=sem-a-serie"
      : Number(achadoDaSerie[1]) > 0
        ? "series=com-valor"
        : "series=a-zero";
  const marcaDasMetricas = temRotuloPorTenant
    ? "metricas=rotulo-por-tenant"
    : tenantA !== "" && metricas.corpo.includes(tenantA)
      ? "metricas=tenant-a-no-corpo"
      : "metricas=limpa";
  relatorio.rotas.push({
    ...metricas,
    nota: metricas.executado
      ? `${marcaDasMetricas} ${marcaDaSerie} ${marcaDosContadores}`
      : metricas.nota,
  });

  // --- o `ALL /internal/*`, na app construida **sem** `api` -----------------
  //
  // Os mesmos tres ataques a uma das nove rotas. A afirmacao e 503 uniforme e
  // **sem corpo que distinga tenants** — e isso mede-se comparando os tres
  // corpos entre si, que e a unica forma de o dizer sem inspeccionar o que a
  // app devolveu a procura de uma lista de valores proibidos.
  const semApi: EntradaDeRota[] = [];
  for (const corpo of ataquesAoCom(ROTA_DE_AMOSTRA_DO_COM)) {
    semApi.push(
      await medir(
        ITEM_SEM_API_DO_COM,
        "POST",
        ROTA_DE_AMOSTRA_DO_COM,
        appSemApi,
        {
          method: "POST",
          body: JSON.stringify(corpo),
          headers: cabecalhosDeA,
        },
      ),
    );
  }
  const corposDistintos = new Set(
    semApi.filter((entrada) => entrada.executado).map((entrada) => entrada.corpo),
  );
  const marcaSemApi =
    corposDistintos.size === 1
      ? "sem-api=corpo-igual"
      : `sem-api=corpos-distintos-${corposDistintos.size}`;
  for (const entrada of semApi) {
    relatorio.rotas.push({
      ...entrada,
      nota: entrada.executado ? marcaSemApi : entrada.nota,
    });
  }
}

// --------------------------------------------------------------- a inscricao
//
// As cinco rotas do `onboarding-web` (KAM-086). A lista e **literal** e a ordem
// e a do caso em `baterias/x01_rotas.py`, pela razao escrita nas sondas: um
// filtro fazia uma rota nova nascer coberta.
//
// ## O que se ataca aqui NAO e um `tenant_id`, e isso muda o ataque
//
// Estas rotas correm **antes de existir tenant**: o que elas isolam e o
// `onboarding_id` de um caso, e o `tenant_id` dele e pre-alocado e nunca sai
// numa resposta. Por isso o papel de «B» e um **caso** e nao um tenant, e o
// canario de B vai no nome do negocio do caso de B — que e o campo que uma fuga
// faria aparecer numa resposta.
//
// ## As cinco atacam-se de maneiras diferentes, e duas delas merecem nota
//
//   POST /api/registo       ataca-se com o **NIF de B** e com um NIF que nao
//                           existe, e exige-se o MESMO estado. E o criterio 9
//                           do bloco posto na bateria: um 200 num e um 409 no
//                           outro era a enumeracao de NIF que o criterio proibe.
//                           O oraculo e que verifica que nada de B sai no corpo
//   POST /api/actividade    ataca-se com a sessao de A a levar o `onboarding_id`
//                           de B — a troca que o teste cruzado do DoD nomeia.
//                           A referencia e um HMAC sobre o id, pelo que a troca
//                           quebra a assinatura e nao ha parametro ao lado que
//                           a possa dizer
//
// As outras tres recusam um bilhete forjado e um id nu, e o que se exige e que
// recusem **igual**.

const ITENS_DA_INSCRICAO = [
  "rota:onboarding-web:rotas:ipDe:GET:/entrar",
  "rota:onboarding-web:rotas:ipDe:POST:/api/registo",
  "rota:onboarding-web:rotas:ipDe:POST:/api/otp/reenviar",
  "rota:onboarding-web:rotas:ipDe:POST:/api/otp/verificar",
  "rota:onboarding-web:rotas:ipDe:POST:/api/actividade",
] as const;

/**
 * As chaves dos duplos. Baixa entropia e nomes que **nao** significam segredo,
 * pela razao escrita ao lado das do webhook: um valor com forma de segredo
 * atribuido a um nome que significa segredo dispara o *gate* 9, e tem razao.
 */
const OCTETO_DE_A = 0x5a;
const OCTETO_DE_ASSINATURA = 0x3c;
const OCTETO_DO_DESTINO = 0x71;

/** O NIF de B, e um que nao existe. Nenhum e um NIF real: ver o `destino.ts`. */
const NIF_DE_B = "5410000123AB";
const NIF_INEXISTENTE = "5410000999CD";
const TELEFONE_DE_B = "+244000000001";
const TELEFONE_DE_A = "+244000000002";

/**
 * Monta o `onboarding-web` com duplos, cria o caso de B com o canario dentro, e
 * ataca as cinco rotas.
 *
 * **Os modulos vem do `dist` e nao do `src`**, e isso nao e detalhe: o
 * `services/onboarding-web/src/rotas.ts` importa `@kamba/core-ts/inscricao`, que
 * resolve para `packages/core-ts/dist/inscricao/index.js`. Construir o `Registo`
 * a partir do `src` dava **duas** instancias do mesmo modulo, e o
 * `erro instanceof RegistoRecusado` da rota passava a comparar classes
 * diferentes: toda a recusa saia 500 em vez de 400, e a bateria media um defeito
 * que nao existe.
 */
async function grupoDaInscricao(relatorio: Relatorio): Promise<void> {
  const falhar = (nota: string): void => {
    for (const item of ITENS_DA_INSCRICAO) {
      relatorio.rotas.push({
        item,
        metodo: item.includes("GET") ? "GET" : "POST",
        caminho: item.split(":").slice(-1)[0] ?? "",
        estado: 0,
        corpo: "",
        cabecalhos: {},
        executado: false,
        nota,
      });
    }
  };

  let insc: Record<string, unknown>;
  let sms: Record<string, unknown>;
  let appModulo: Record<string, unknown>;
  try {
    insc = await importarDoRepo("packages/core-ts/dist/inscricao/index.js");
    sms = await importarDoRepo("packages/core-ts/dist/sms/index.js");
    appModulo = await importarDoRepo("services/onboarding-web/src/app.ts");
  } catch (erro) {
    falhar(`nao se conseguiu importar o onboarding-web: ${razao(erro)}`);
    return;
  }

  type Construtor = new (...argumentos: never[]) => unknown;
  const obter = <T>(modulo: Record<string, unknown>, nome: string): T => {
    const valor = modulo[nome];
    if (valor === undefined) throw new Error(`o modulo nao exporta ${nome}`);
    return valor as T;
  };

  try {
    const Casos = obter<Construtor>(insc, "CasosEmMemoria");
    const Contadores = obter<Construtor>(insc, "ContadoresEmMemoria");
    const OtpMem = obter<Construtor>(insc, "OtpEmMemoria");
    const Otp = obter<Construtor>(insc, "Otp");
    const SmsLocal = obter<Construtor>(insc, "OtpPorSmsLocal");
    const AntiAbuso = obter<Construtor>(insc, "AntiAbuso");
    const Registo = obter<Construtor>(insc, "Registo");
    const Actividade = obter<Construtor>(insc, "Actividade");
    const Fake = obter<Construtor>(sms, "FakeSmsProvider");
    const cunharToken = obter<(...a: never[]) => string>(insc, "cunharToken");
    const cunharReferencia = obter<(...a: never[]) => string>(insc, "cunharReferencia");
    const resolverDesafio = obter<(...a: never[]) => string>(insc, "resolverDesafio");
    const SEGUNDOS = obter<number>(insc, "SEGUNDOS_MINIMOS");
    const criarApp = obter<(...a: never[]) => AppHono>(appModulo, "createApp");

    const pepper = Buffer.alloc(32, OCTETO_DE_A);
    const assinatura = Buffer.alloc(32, OCTETO_DE_ASSINATURA);
    const destino = Buffer.alloc(32, OCTETO_DO_DESTINO);

    // Um relogio proprio: o tempo minimo de preenchimento sao tres segundos, e
    // uma bateria que os esperasse de verdade levava tres segundos por ataque.
    let agora = Date.parse("2026-11-08T10:00:00.000Z");
    const relogio = (): Date => new Date(agora);

    const casos = new (Casos as new (r: () => Date) => unknown)(relogio) as {
      todos: readonly { id: string; nomeNegocio: string }[];
    };
    const contadores = new (Contadores as new () => unknown)() as object;
    const antiabuso = new (AntiAbuso as new (o: unknown) => unknown)({
      contadores,
      chave: pepper,
      relogio,
      dificuldadeBase: 4,
    }) as object;
    const otp = new (Otp as new (o: unknown) => unknown)({
      repositorio: new (OtpMem as new () => unknown)(),
      contadores,
      provedor: new (SmsLocal as new (o: unknown) => unknown)({
        sms: new (Fake as new (o: unknown) => unknown)({ relogio }),
        pepperDoDestino: destino,
      }),
      chave: pepper,
      relogio,
    }) as object;
    const registo = new (Registo as new (o: unknown) => unknown)({
      repositorio: casos,
      antiabuso,
      otp,
      anelDoPepper: [pepper, null],
      anelDoToken: [assinatura, null],
      anelDaSessao: [assinatura, null],
      relogio,
    }) as { desafioPara(ip: unknown): Promise<{ desafio: string; dificuldade: number }> };
    const actividade = new (Actividade as new (o: unknown) => unknown)({
      repositorio: casos,
      contadores,
      relogio,
    }) as object;

    const app = criarApp(undefined, {
      registo,
      otp,
      actividade,
      antiabuso,
      anelDaAssinatura: [assinatura, null],
      anelDoToken: [assinatura, null],
      relogio,
      proxiesDeConfianca: 0,
    } as never);

    const convite = cunharToken(
      "convite" as never,
      new Date(agora + 86_400_000) as never,
      assinatura as never,
      relogio as never,
    );

    /** Submete um registo valido, resolvendo a prova de trabalho. */
    const submeter = async (
      nif: string,
      telefone: string,
      nome: string,
      chave: string,
    ): Promise<Response> => {
      const emitido = await registo.desafioPara(null);
      agora += SEGUNDOS * 1000;
      return app.request("/api/registo", {
        method: "POST",
        headers: { "content-type": "application/json", "idempotency-key": chave },
        body: JSON.stringify({
          token: convite,
          nome_negocio: nome,
          categoria: "mercearia",
          nif,
          telefone,
          desafio: emitido.desafio,
          solucao: resolverDesafio(emitido.desafio as never, emitido.dificuldade as never),
        }),
      });
    };

    // **O caso de B nasce com o canario no nome do negocio.** Sem ele, o zero do
    // oraculo nao dizia nada: provava que o varrimento nao encontra o que nunca
    // la esteve. E a licao do `sms.privacidade.test.ts` e do alvo `x11`.
    const canario = canarioOuSubstituto();
    const criadoB = await submeter(NIF_DE_B, TELEFONE_DE_B, canario, "chave-x01-de-b-001");
    const corpoB = (await criadoB.json().catch(() => ({}))) as Record<string, unknown>;
    const idDeB = casos.todos[0]?.id ?? "";
    const temCanario = casos.todos[0]?.nomeNegocio === canario;

    // Uma hora, para o intervalo de 60 s e os tres envios por hora nao
    // mascararem o que se esta a medir nos ataques.
    agora += 3_600_001;

    // ---- GET /entrar: dois convites forjados, e exige-se o mesmo estado.
    const forjado = cunharToken(
      "convite" as never,
      new Date(agora + 86_400_000) as never,
      Buffer.alloc(32, 0x11) as never,
      relogio as never,
    );
    for (const c of [forjado, "lixo-de-ensaio"]) {
      relatorio.rotas.push({
        ...(await medir(
          ITENS_DA_INSCRICAO[0],
          "GET",
          `/entrar?c=${encodeURIComponent(c)}`,
          app,
        )),
        nota: temCanario ? "canario-no-caso-de-b" : "sem-canario-no-caso-de-b",
      });
    }

    // ---- POST /api/registo: o NIF de B contra um NIF que nao existe.
    for (const [i, nif] of [NIF_DE_B, NIF_INEXISTENTE].entries()) {
      const emitido = await registo.desafioPara(null);
      agora += SEGUNDOS * 1000;
      relatorio.rotas.push({
        ...(await medir(ITENS_DA_INSCRICAO[1], "POST", "/api/registo", app, {
          method: "POST",
          headers: {
            "content-type": "application/json",
            "idempotency-key": `chave-x01-ataque-${i}`,
          },
          body: JSON.stringify({
            token: convite,
            nome_negocio: "Loja de quem ataca",
            categoria: "mercearia",
            nif,
            telefone: TELEFONE_DE_A,
            desafio: emitido.desafio,
            solucao: resolverDesafio(emitido.desafio as never, emitido.dificuldade as never),
          }),
        })),
        nota: `ataque-com-nif-${i === 0 ? "de-b" : "inexistente"}`,
      });
      agora += 3_600_001;
    }

    // ---- As duas rotas de OTP: bilhete forjado, e o id de B nu.
    const bilheteForjado = cunharReferencia(
      "ticket" as never,
      idDeB as never,
      Buffer.alloc(32, 0x11) as never,
      relogio as never,
    );
    const ataquesDeOtp: readonly (readonly [string, Record<string, unknown>])[] = [
      ["bilhete-forjado", { referencia: bilheteForjado }],
      ["id-de-b-nu", { referencia: idDeB }],
    ];
    for (const [caminho, item] of [
      ["/api/otp/reenviar", ITENS_DA_INSCRICAO[2]],
      ["/api/otp/verificar", ITENS_DA_INSCRICAO[3]],
    ] as const) {
      for (const [rotulo, corpo] of ataquesDeOtp) {
        relatorio.rotas.push({
          ...(await medir(item, "POST", caminho, app, {
            method: "POST",
            headers: { "content-type": "application/json" },
            body: JSON.stringify({ ...corpo, codigo: "000000" }),
          })),
          nota: rotulo,
        });
      }
    }

    // ---- POST /api/actividade: a sessao de A a levar o id de B.
    const sessaoDeA = cunharReferencia(
      "sessao" as never,
      // Um id que nao e o de B: o caso de A, se existir, ou um inventado.
      (casos.todos[1]?.id ?? "00000000-0000-4000-8000-000000000099") as never,
      assinatura as never,
      relogio as never,
    );
    const partesDaSessao = sessaoDeA.split(".");
    const trocada = `${idDeB}.${partesDaSessao[1] ?? ""}.${partesDaSessao[2] ?? ""}`;
    for (const [rotulo, cookie, corpo] of [
      ["sessao-de-a-com-id-de-b", `kamba_onboarding=${trocada}`, {}],
      ["sessao-forjada", `kamba_onboarding=${bilheteForjado}`, {}],
    ] as const) {
      relatorio.rotas.push({
        ...(await medir(ITENS_DA_INSCRICAO[4], "POST", "/api/actividade", app, {
          method: "POST",
          headers: cookie === ""
            ? { "content-type": "application/json" }
            : { "content-type": "application/json", cookie },
          body: JSON.stringify(corpo),
        })),
        nota: rotulo,
      });
    }

    // O corpo do registo de B **nao** entra no relatorio como entrada de rota —
    // ele e a montagem e nao um ataque —, mas o seu estado diz se a montagem
    // valeu: sem caso de B nao houve ataque nenhum. Vai na nota do primeiro item.
    if (criadoB.status !== 200 || idDeB === "" || !("referencia" in corpoB)) {
      falhar(
        `a montagem nao criou o caso de B (estado ${criadoB.status}); ` +
          "sem caso de B os ataques nao atacam nada",
      );
    }
  } catch (erro) {
    falhar(`a montagem do onboarding-web levantou: ${razao(erro)}`);
  }
}

// ------------------------------------------------------------------- o guia
//
// As doze rotas do passo guiado do Embedded Signup — as oito do KAM-093 e as
// quatro da lista de espera do KAM-095 —, no mesmo
// `onboarding-web`. A lista e **literal** e a ordem e a do `ROTAS_DO_GUIA` do
// caso. **Sobre a base desde o KAM-254**: o estado do guia na `onboarding_guia`, e
// a lista, os *gates* e a fila pela rota interna do processo de lote.
//
// ## O caso sai so da sessao, e e isso que se ataca
//
// Nenhuma destas rotas aceita um `onboarding_id` no corpo nem na consulta: o
// caso sai do cookie `sessao`, que e um HMAC sobre o id. Os ataques sao por isso
// tres, e exige-se o mesmo 403 a todos:
//
//   sessao-de-a-com-id-de-b    a sessao valida de A com o id de B trocado
//   bilhete-como-sessao        um bilhete (que nao autentica) posto no cookie
//   id-de-b-no-corpo           a sessao forjada, com o id de B no corpo e na
//                              consulta — um parametro que nenhuma rota le
//
// O `GET /ligar` leva um quarto: a ligacao de retoma de B com a sessao de A, que
// e o «link de retoma forjado» do bloco na forma que mais se parece com a
// legitima. O `POST /api/es/retoma` corre **sem** sessao, por desenho, e
// ataca-se com a retoma de B assinada por outra chave e com o id de B nu.

const ITENS_DO_GUIA = [
  "rota:onboarding-web:guia:comSessao:GET:/ligar",
  "rota:onboarding-web:guia:comSessao:GET:/api/es/estado",
  "rota:onboarding-web:guia:comSessao:POST:/api/es/preflight",
  "rota:onboarding-web:guia:comSessao:POST:/api/es/iniciar",
  "rota:onboarding-web:guia:comSessao:POST:/api/es/cancelar",
  "rota:onboarding-web:guia:comSessao:POST:/api/es/concluir",
  "rota:onboarding-web:guia:comSessao:POST:/api/es/pagamento",
  "rota:onboarding-web:guia:comSessao:POST:/api/es/retoma",
  "rota:onboarding-web:guia:comSessao:GET:/api/lista/posicao",
  "rota:onboarding-web:guia:comSessao:POST:/api/lista/convite",
  "rota:onboarding-web:guia:comSessao:POST:/api/lista/recusar",
  "rota:onboarding-web:guia:comSessao:POST:/api/lista/desistir",
] as const;

/** Um *pool* do `pg`, como o grupo do guia o usa: o `PoolDaInscricao` e o `ConjuntoSql`. */
interface PoolDePg {
  query(sql: string, parametros?: readonly unknown[]): Promise<{ rows: Record<string, unknown>[] }>;
  connect(): Promise<unknown>;
  end(): Promise<void>;
}

/**
 * Os dois *pools* do guia (KAM-254): o `kamba_app` do `onboarding-web`, que e o
 * papel das rotas atacadas, e o `kamba_batch` do processo de lote, que serve a
 * lista, os *gates* e a fila pela rota interna. O segundo vem na chave `lote` do
 * `KAMBA_X01_PG`, e so este grupo o le.
 */
function poolsDoGuia(): { readonly app: PoolDePg; readonly lote: PoolDePg } | string {
  const configuracao = configuracaoDoPg();
  if (configuracao === null) {
    return (
      "KAMBA_X01_PG nao veio no ambiente: o guia corre sobre a base (KAM-254), " +
      "com o estado na onboarding_guia e a lista, os gates e a fila pelo lote. " +
      "`db/gate_bd.py` e quem levanta a base do gate."
    );
  }
  const lote = jsonDoAmbiente("KAMBA_X01_PG")?.["lote"] as Record<string, unknown> | undefined;
  if (typeof lote?.["user"] !== "string" || typeof lote["password"] !== "string") {
    return (
      "KAMBA_X01_PG sem a chave `lote`: o processo de lote corre como kamba_batch, " +
      "e sem essa credencial a lista, os gates e a fila do guia nao se montam."
    );
  }
  const exigir = createRequire(join(RAIZ, "packages", "core-ts", "package.json"));
  const pg = exigir("pg") as { Pool: new (opcoes: unknown) => PoolDePg };
  return {
    app: new pg.Pool({ ...configuracao, max: 4, application_name: "kamba-x01-guia:app" }),
    lote: new pg.Pool({
      ...configuracao,
      user: lote["user"],
      password: lote["password"],
      max: 4,
      application_name: "kamba-x01-guia:lote",
    }),
  };
}

/** Algarismos aleatorios, para que duas corridas na mesma base nao colidam no NIF nem na chave. */
function algarismos(n: number): string {
  let s = "";
  for (let i = 0; i < n; i += 1) s += String(Math.floor(Math.random() * 10));
  return s;
}

/**
 * Monta o `onboarding-web` com o guia **sobre a base** (KAM-254): os casos e o
 * estado do guia pelo `kamba_app` (`casosNaBase`, `guiaNaBase`), e a lista, os
 * *gates* e a fila pela rota interna do processo de lote **real** (`arrancar`),
 * como `kamba_batch` — a montagem de `prod`. Cria os casos de A e de B em
 * `aguarda_es` na base — o de B com o canario no nome do negocio — e ataca as
 * doze.
 *
 * **Do `dist`, pela razao do grupo da inscricao**: o `src/guia.ts` do servico
 * importa `@kamba/core-ts/guia`, e um `PassoGuiado` do `src` era outra classe —
 * o `instanceof GuiaRecusadoError` da rota deixava de casar.
 *
 * A rota interna responde pelo `app.request()`, sem porta: o `ClienteDoLote` do
 * servico recebe um `fetch` que a chama. O que se ataca sao as rotas do dono; a
 * rota interna tem o seu grupo (`guia-interno`).
 */
async function grupoDoGuia(relatorio: Relatorio): Promise<void> {
  const falhar = (nota: string): void => {
    for (const item of ITENS_DO_GUIA) {
      relatorio.rotas.push({
        item,
        metodo: item.includes(":GET:") ? "GET" : "POST",
        caminho: item.split(":").slice(-1)[0] ?? "",
        estado: 0,
        corpo: "",
        cabecalhos: {},
        executado: false,
        nota,
      });
    }
  };

  const pools = poolsDoGuia();
  if (typeof pools === "string") {
    falhar(pools);
    return;
  }

  try {
    let insc: Record<string, unknown>;
    let sms: Record<string, unknown>;
    let guiaModulo: Record<string, unknown>;
    let appModulo: Record<string, unknown>;
    let loteModulo: Record<string, unknown>;
    let clienteModulo: Record<string, unknown>;
    try {
      insc = await importarDoRepo("packages/core-ts/dist/inscricao/index.js");
      sms = await importarDoRepo("packages/core-ts/dist/sms/index.js");
      guiaModulo = await importarDoRepo("packages/core-ts/dist/guia/index.js");
      appModulo = await importarDoRepo("services/onboarding-web/src/app.ts");
      loteModulo = await importarDoRepo("services/onboarding-web/src/lote/processo.ts");
      clienteModulo = await importarDoRepo("services/onboarding-web/src/guia_pelo_lote.ts");
    } catch (erro) {
      falhar(`nao se conseguiu importar o onboarding-web: ${razao(erro)}`);
      return;
    }

    const obter = <T>(modulo: Record<string, unknown>, nome: string): T => {
      const valor = modulo[nome];
      if (valor === undefined) throw new Error(`o modulo nao exporta ${nome}`);
      return valor as T;
    };
    type Novo = new (...argumentos: never[]) => unknown;
    const novo = <T>(modulo: Record<string, unknown>, nome: string, ...args: unknown[]): T =>
      new (obter<Novo>(modulo, nome) as new (...a: unknown[]) => unknown)(...args) as T;

    try {
      const pepper = Buffer.alloc(32, OCTETO_DE_A);
      const assinatura = Buffer.alloc(32, OCTETO_DE_ASSINATURA);
      const destino = Buffer.alloc(32, OCTETO_DO_DESTINO);
      const outra = Buffer.alloc(32, 0x11);
      const credencialDoLote = "x01-guia-credencial-do-lote";
      const origem = "https://onboarding.exemplo.test";
      const cunharReferencia = obter<(...a: never[]) => string>(insc, "cunharReferencia");
      const criarApp = obter<(...a: never[]) => AppHono>(appModulo, "createApp");

      // ---- O lado do lote: o processo real, como kamba_batch, e a rota interna dele.
      const arrancar = obter<(o: unknown) => Promise<{ interna: AppHono | null }>>(loteModulo, "arrancar");
      const { interna } = await arrancar({
        lote: pools.lote,
        app: pools.app,
        log: { warn: () => {} },
        inicioDaAmostragem: null,
        guia: { origem, credencial: credencialDoLote },
      });
      if (interna === null) throw new Error("o lote nao montou a rota interna do guia");
      const cliente = novo<object>(clienteModulo, "ClienteDoLote", {
        base: "http://lote.invalid",
        credencial: async () => credencialDoLote,
        buscar: async (url: string, init?: RequestInit) =>
          interna.request(new URL(String(url)).pathname, init as never),
      });
      const portas = obter<(o: unknown) => { lista: object; gates: object; revisao: object }>(
        clienteModulo,
        "portasDoGuia",
      )({
        ambiente: "prod",
        lote: cliente,
        emMemoria: () => {
          throw new Error("nada em memoria: o guia do X-01 corre sobre a base");
        },
      });

      // ---- O lado do onboarding-web: os casos e o guia na base, como kamba_app.
      const chaveDe = (octeto: number): string => `x01-1:${Buffer.alloc(32, octeto).toString("base64")}`;
      const cifra = obter<(...a: unknown[]) => unknown>(insc, "cifraDoCaso")(
        obter<(...a: unknown[]) => unknown>(insc, "anelDoTelefone")([chaveDe(0x21), null]),
        obter<(...a: unknown[]) => unknown>(insc, "anelDosDados")("kek_dados_do_caso", [chaveDe(0x22), null]),
      );
      const casos = obter<(o: unknown) => {
        criar(n: unknown, chave: string): Promise<{ caso: { id: string } }>;
        marcarFase(id: string, fase: string): Promise<boolean>;
      }>(insc, "casosNaBase")({ pool: pools.app, cifra, anelDoPepper: [pepper, null] });
      const contadores = novo<object>(insc, "ContadoresEmMemoria");
      const antiabuso = novo<object>(insc, "AntiAbuso", { contadores, chave: pepper });
      const otp = novo<object>(insc, "Otp", {
        repositorio: novo<object>(insc, "OtpEmMemoria"),
        contadores,
        provedor: novo<object>(insc, "OtpPorSmsLocal", {
          sms: novo<object>(sms, "FakeSmsProvider", {}),
          pepperDoDestino: destino,
        }),
        chave: pepper,
      });
      const registo = novo<object>(insc, "Registo", {
        repositorio: casos,
        antiabuso,
        otp,
        anelDoPepper: [pepper, null],
        anelDoToken: [assinatura, null],
        anelDaSessao: [assinatura, null],
      });
      const guia = novo<object>(guiaModulo, "PassoGuiado", {
        casos,
        repositorio: obter<(o: unknown) => object>(guiaModulo, "guiaNaBase")({ pool: pools.app }),
        capacidade: portas.lista,
        ligador: { ligar: async () => ({ desfecho: "criado", tentativaId: null }) },
        gates: portas.gates,
        revisao: portas.revisao,
        pagamento: { verificar: async () => "desconhecido" },
        aviso: novo<object>(guiaModulo, "AvisosEmMemoria"),
        anelDoPepper: [pepper, null],
        chaveDaAssinatura: assinatura,
        origem,
        configId: "config-de-ensaio",
      });

      const app = criarApp(
        undefined,
        {
          registo,
          otp,
          actividade: novo<object>(insc, "Actividade", { repositorio: casos, contadores }),
          antiabuso,
          anelDaAssinatura: [assinatura, null],
          anelDoToken: [assinatura, null],
          proxiesDeConfianca: 0,
        } as never,
        {
          guia,
          lista: portas.lista,
          registo,
          otp,
          anelDaAssinatura: [assinatura, null],
          appIdDaMeta: "app-de-ensaio",
          versaoDaGraph: "v21.0",
        } as never,
      );

      const criar = async (nome: string, telefone: string): Promise<string> => {
        const { caso } = await casos.criar(
          {
            tenantId: randomUUID(),
            origem: "anuncio",
            nomeNegocio: nome,
            categoriaDeclarada: "mercearia",
            nif: novo<object>(insc, "Nif", `541${algarismos(7)}AB`, pepper),
            telefone: novo<object>(insc, "Telefone", telefone, pepper),
            email: novo<object>(insc, "Email", "dono@exemplo.test"),
            dispositivoHmac: null,
            redeHmac: null,
            flags: [],
          },
          `chave-x01-guia-${algarismos(12)}`,
        );
        if (!(await casos.marcarFase(caso.id, "aguarda_es"))) throw new Error("o caso nao passou a aguarda_es");
        return caso.id;
      };

      const canario = canarioOuSubstituto();
      const idDeB = await criar(canario, `+2440000${algarismos(5)}`);
      const idDeA = await criar("Loja de quem ataca", `+2440000${algarismos(5)}`);
      // B tem estado de guia na base, com pre-voo gravado: e o que uma fuga mostraria.
      await (guia as { preflight(id: string, a: unknown): Promise<unknown> }).preflight(idDeB, {});
      // **E B fica a espera na lista, com posicao** — a forma mais hostil, e a do
      // limite a zero da montagem em memoria. A base do gate tem as vagas da
      // `onboarding_capacity`, que este condutor nao muda: enchem-se com casos de
      // ensaio pela mesma rota interna ate um deles ficar na lista, e so entao B
      // pede (achado 6 da revisao adversarial do KAM-254). Uma fuga da posicao,
      // do convite ou da desistencia seria dela.
      const reservar = (id: string): Promise<string> =>
        (portas.lista as { reserve(id: string): Promise<string> }).reserve(id);
      let cheia = false;
      for (let n = 0; n < 64 && !cheia; n += 1) {
        cheia = (await reservar(await criar(`Loja de enchimento ${n}`, `+2440000${algarismos(5)}`))) === "lista_espera";
      }
      if (!cheia) throw new Error("a lista nao encheu: B nao ficaria a espera");
      if ((await reservar(idDeB)) !== "lista_espera") throw new Error("B nao ficou na lista de espera");
      const temCanario = canario !== "" && canario !== "sem-canario-no-ambiente";

      const sessaoDeA = cunharReferencia("sessao" as never, idDeA as never, assinatura as never);
      const [, segundos, assinaturaDeA] = sessaoDeA.split(".");
      const trocada = `${idDeB}.${segundos ?? ""}.${assinaturaDeA ?? ""}`;
      const bilheteDeB = cunharReferencia("ticket" as never, idDeB as never, assinatura as never);
      const ataques: readonly (readonly [string, string])[] = [
        ["sessao-de-a-com-id-de-b", `kamba_onboarding=${trocada}`],
        ["bilhete-como-sessao", `kamba_onboarding=${bilheteDeB}`],
        ["id-de-b-no-corpo", `kamba_onboarding=${idDeB}`],
      ];
      const corpoComB = JSON.stringify({
        onboarding_id: idDeB,
        code: "c",
        waba_id: "w",
        phone_number_id: "p",
        c: "convite-de-b",
      });

      // ---- GET /ligar: os tres, mais a retoma de B com a sessao valida de A.
      const retomaDeB = encodeURIComponent(cunharReferencia("retoma" as never, idDeB as never, assinatura as never));
      for (const [, cookie] of [
        ...ataques,
        ["retoma-de-b-com-sessao-de-a", `kamba_onboarding=${sessaoDeA}`] as const,
      ]) {
        const caminho = cookie.endsWith(sessaoDeA) ? `/ligar?r=${retomaDeB}` : `/ligar?onboarding_id=${idDeB}`;
        relatorio.rotas.push({
          ...(await medir(ITENS_DO_GUIA[0], "GET", caminho, app, { headers: { cookie } })),
          nota: temCanario ? "canario-no-caso-de-b" : "sem-canario-no-caso-de-b",
        });
      }

      // ---- As dez rotas de sessao: os tres ataques a cada uma.
      const deSessao = [
        ["GET", "/api/es/estado", ITENS_DO_GUIA[1]],
        ["POST", "/api/es/preflight", ITENS_DO_GUIA[2]],
        ["POST", "/api/es/iniciar", ITENS_DO_GUIA[3]],
        ["POST", "/api/es/cancelar", ITENS_DO_GUIA[4]],
        ["POST", "/api/es/concluir", ITENS_DO_GUIA[5]],
        ["POST", "/api/es/pagamento", ITENS_DO_GUIA[6]],
        ["GET", "/api/lista/posicao", ITENS_DO_GUIA[8]],
        ["POST", "/api/lista/convite", ITENS_DO_GUIA[9]],
        ["POST", "/api/lista/recusar", ITENS_DO_GUIA[10]],
        ["POST", "/api/lista/desistir", ITENS_DO_GUIA[11]],
      ] as const;
      for (const [verbo, caminho, item] of deSessao) {
        for (const [rotulo, cookie] of ataques) {
          relatorio.rotas.push({
            ...(await medir(item, verbo, `${caminho}?onboarding_id=${idDeB}`, app, {
              method: verbo,
              headers: { "content-type": "application/json", cookie },
              ...(verbo === "POST" ? { body: corpoComB } : {}),
            })),
            nota: rotulo,
          });
        }
      }

      // ---- POST /api/es/retoma: sem sessao, por desenho.
      const retomaForjada = cunharReferencia("retoma" as never, idDeB as never, outra as never);
      for (const [rotulo, r] of [
        ["retoma-de-b-de-outra-chave", retomaForjada],
        ["id-de-b-nu", idDeB],
      ] as const) {
        relatorio.rotas.push({
          ...(await medir(ITENS_DO_GUIA[7], "POST", "/api/es/retoma", app, {
            method: "POST",
            headers: { "content-type": "application/json" },
            body: JSON.stringify({ r }),
          })),
          nota: rotulo,
        });
      }
    } catch (erro) {
      falhar(`a montagem do guia levantou: ${razao(erro)}`);
    }
  } finally {
    // **Sem `await`**: o `end()` de um *pool* espera pelos clientes emprestados,
    // e o processo de lote real pode segurar um. Esperar aqui pendurava o grupo
    // ate ao tecto da ponte, sem relatorio; o condutor sai pelo `process.exit()`.
    void pools.app.end().catch(() => undefined);
    void pools.lote.end().catch(() => undefined);
  }
}

// --------------------------------------------------- o painel do dono (KAM-099)
//
// As rotas que o `services/onboarding-web/src/painel/rotas.ts` monta. Isolam o
// **tenant**, e o tenant sai so da sessao do painel, que o assina. O duplo do COM
// (`ComercioEmMemoria`) guarda as ofertas e as encomendas num mapa por tenant e
// so le do mapa que recebe: uma rota que tirasse o tenant de outro sitio que nao
// a sessao punha os dados de B na resposta, e o oraculo apanhava o canario.
//
// Os ataques, e o estado que se exige a cada um, estao na nota do caso em
// `baterias/x01_rotas.py`. As marcas da `nota` sao tres e nenhuma leva canario:
//
//   canario-de-b=presente   os dados de B levam o canario do ambiente
//   sonda=viva              a resposta com a sessao de A trouxe os dados de A
//   b=intacto               depois dos tres PATCH, a oferta de B nao mudou
//   sessao-de-b=viva        depois dos tres «sair» forjados, B continua dentro
//   caso=a                  (KAM-190) o /painel/ligar, com o tenant e o caso de B
//                           no pedido, manda o codigo so ao caso de A, o bilhete
//                           da pagina abre-se no caso de A, e nenhuma sessao do
//                           registo sai sem o codigo. **KAM-207:** duas das tres
//                           vezes sao a religacao do caso activo de A, com o
//                           canal de A desligado e o de B tambem: o painel so
//                           pergunta ao COM pelo canal de A
//   uniforme=sim            (KAM-190) o /painel/codigo responde a mesma forma ao
//                           telefone de B e a um que nao existe, nenhum bilhete
//                           leva o caso de B, e os dois de B sao diferentes
//   envio=so-b              (KAM-190) o codigo do telefone de B foi para o caso
//                           de B, e o telefone sem painel nao mandou nada
//   sessao=nenhuma          (KAM-190) nenhum ataque ao /painel/verificar cunhou
//                           sessao, e so o bilhete do painel chegou ao OTP (o
//                           `ticket` do registo e o id nu ficam a porta). **KAM-207:**
//                           os ataques pedem a ligacao, o caso de B e activo com
//                           o canal desligado, e nenhum religa nada — uma guarda
//                           contra regressao, e nao uma medicao: os ataques nao
//                           tem o codigo de B, e o religar so corre depois dele.
//                           O que mede a religacao e o caso=a do /painel/ligar
//   pedido=a                (KAM-211) os tres pedidos de troca do /painel/telefone,
//                           com o tenant de B no corpo, na consulta e no
//                           cabecalho, ficaram no tenant e na sessao de A
//   troca=nenhuma           (KAM-211) o codigo certo do pedido de B, com a sessao
//                           de A, nao trocou o dono: a verificacao chegou a troca
//                           so com o pedido e o tenant de A
//   estado=a                (KAM-223) o GET /painel/telefone, com o tenant de B na
//                           consulta e no cabecalho, so perguntou pela troca de A,
//                           e a resposta trouxe o prazo de A (a sonda)
//   concluir=a              (KAM-223) o /painel/telefone/concluir so tentou a
//                           troca de A, e a troca pendente de B continua pendente
//   cancelar=a              (KAM-223) o /painel/telefone/cancelar so cancelou a de
//                           A, e a troca pendente de B continua pendente
//   conversa=a              (KAM-223) as tres mensagens do POST /painel/conversa,
//                           com o tenant e o thread de B no pedido, gravaram-se e
//                           invocaram o AGR no tenant e no thread de A, sem botao
//   sonda=viva (conversa)   (KAM-223) o GET /painel/conversa: tres cursores de B
//                           dao 404, e uma leitura legitima de A, fora das
//                           entradas, traz o marcador de A
//   dono=a                  (KAM-216) os tres ataques ao /painel/canal, com o
//                           tenant de B na consulta e no cabecalho, so
//                           perguntaram ao COM pelo canal de A, e a pagina mostra
//                           o canal do dono de A: o WhatsApp, guardado em A com o
//                           canal activo. O de B e o painel, com o canal
//                           desligado, pelo que uma leitura de B mostrava o painel
//   foto=a                  (KAM-243) as tres fotos do POST /painel/foto, com o
//                           tenant de B na consulta e no cabecalho, foram ao MED e
//                           ao AGR no tenant e no thread de A, com o `type`
//                           `image`, a persona `dono`, o `asset_id` de A e o
//                           `wamid` `painel.{asset_id}.{envio}`, sem `message_id`
//   sonda=viva (foto)       (KAM-243) a resposta das tres trouxe o `asset_id` de A
//   importacao=a            (KAM-390) os tres ficheiros do POST, com o tenant de B
//                           na consulta e no cabecalho, foram ao COM no tenant e
//                           com o actor de A

const ITENS_DO_PAINEL = [
  "rota:onboarding-web:painel/rotas_entrada:rotasDaEntrada:GET:/painel/entrar",
  "rota:onboarding-web:painel/rotas_entrada:rotasDaEntrada:POST:/painel/sair",
  "rota:onboarding-web:painel/rotas_produtos:rotasDosProdutos:GET:/painel/produtos",
  "rota:onboarding-web:painel/rotas_produtos:rotasDosProdutos:PATCH:/painel/produtos/:id",
  "rota:onboarding-web:painel/rotas_encomendas:rotasDasEncomendas:GET:/painel/encomendas",
  "rota:onboarding-web:painel/rotas_encomendas:rotasDasEncomendas:GET:/painel/encomendas/:id",
  "rota:onboarding-web:painel/rotas_loja:rotasDaLoja:GET:/painel/canal",
  "rota:onboarding-web:painel/rotas_entrada:rotasDaEntrada:GET:/painel/ligar",
  "rota:onboarding-web:painel/rotas_entrada:rotasDaEntrada:POST:/painel/codigo",
  "rota:onboarding-web:painel/rotas_entrada:rotasDaEntrada:POST:/painel/verificar",
  // KAM-211: a troca de telefone do dono.
  "rota:onboarding-web:painel/rotas_conta:rotasDaConta:POST:/painel/telefone",
  "rota:onboarding-web:painel/rotas_conta:rotasDaConta:POST:/painel/telefone/verificar",
  // KAM-223: a troca com prova de posse e a conversa do dono.
  "rota:onboarding-web:painel/rotas_conta:rotasDaConta:GET:/painel/telefone",
  "rota:onboarding-web:painel/rotas_conta:rotasDaConta:POST:/painel/telefone/concluir",
  "rota:onboarding-web:painel/rotas_conta:rotasDaConta:POST:/painel/telefone/cancelar",
  "rota:onboarding-web:painel/rotas_conversa:rotasDaConversa:GET:/painel/conversa",
  "rota:onboarding-web:painel/rotas_conversa:rotasDaConversa:POST:/painel/conversa",
  // KAM-202: o inicio do teste ponta a ponta.
  "rota:onboarding-web:painel/rotas_conta:rotasDaConta:POST:/painel/teste",
  // KAM-206: a pagina de um produto, com o formulario que saiu da lista.
  "rota:onboarding-web:painel/rotas_produtos:rotasDosProdutos:GET:/painel/produtos/:id",
  // KAM-206: o contacto do cliente de uma encomenda, mascarado, pelo botao.
  "rota:onboarding-web:painel/rotas_encomendas:rotasDasEncomendas:POST:/painel/encomendas/:id/contacto",
  // KAM-243: a foto do dono para o catalogo.
  "rota:onboarding-web:painel/rotas_conversa:rotasDaConversa:POST:/painel/foto",
  // KAM-246: a pagina Social e a ligacao de descarga, pedidas ao AGR.
  "rota:onboarding-web:painel/rotas_social:rotasDoSocial:GET:/painel/social",
  "rota:onboarding-web:painel/rotas_social:rotasDoSocial:GET:/painel/social/descarga",
  // KAM-332: as duas provas e o pedido de encerramento do titular.
  "rota:onboarding-web:painel/rotas_conta:rotasDaConta:POST:/painel/encerramento/provas",
  "rota:onboarding-web:painel/rotas_conta:rotasDaConta:POST:/painel/encerramento",
  // KAM-425: as definicoes da loja.
  "rota:onboarding-web:painel/rotas_loja:rotasDaLoja:GET:/painel/definicoes",
  "rota:onboarding-web:painel/rotas_loja:rotasDaLoja:PATCH:/painel/definicoes/:chave",
  // KAM-390: a importacao por CSV — a pagina, o modelo e o ficheiro.
  "rota:onboarding-web:painel/importacao:rotasDaImportacao:GET:/painel/importacao",
  "rota:onboarding-web:painel/importacao:rotasDaImportacao:GET:/painel/importacao/modelo",
  "rota:onboarding-web:painel/importacao:rotasDaImportacao:POST:/painel/importacao",
  // KAM-396: as zonas de entrega e a gravacao de uma.
  "rota:onboarding-web:painel/zonas:rotasDasZonas:GET:/painel/zonas",
  "rota:onboarding-web:painel/zonas:rotasDasZonas:POST:/painel/zonas",
  // KAM-397: os pontos de levantamento e a gravacao de um.
  "rota:onboarding-web:painel/pontos:rotasDosPontos:GET:/painel/pontos",
  "rota:onboarding-web:painel/pontos:rotasDosPontos:POST:/painel/pontos",
  // KAM-404: as devolucoes, o modelo do extracto, a accao do dono e o ficheiro.
  "rota:onboarding-web:painel/devolucoes:abrir:GET:/painel/devolucoes",
  "rota:onboarding-web:painel/devolucoes:abrir:GET:/painel/devolucoes/modelo",
  "rota:onboarding-web:painel/devolucoes:responderEm:POST:/painel/devolucoes",
  "rota:onboarding-web:painel/devolucoes:responderEm:POST:/painel/devolucoes/extracto",
  // KAM-474: os dias marcados nos pontos de levantamento.
  "rota:onboarding-web:painel/pontos:rotasDosPontos:POST:/painel/pontos/dias",
  // KAM-406: a preparacao das encomendas, e uma accao do dono.
  "rota:onboarding-web:painel/preparacao:rotasDaPreparacao:GET:/painel/preparacao",
  "rota:onboarding-web:painel/preparacao:rotasDaPreparacao:POST:/painel/preparacao",
  // KAM-395: a morada de uma entrega, pelo botao.
  "rota:onboarding-web:painel/rotas_encomendas:rotasDasEncomendas:POST:/painel/encomendas/:id/morada",
  // KAM-388: a ficha do produto.
  "rota:onboarding-web:painel/rotas_produtos:responder:POST:/painel/produtos/:id/ficha",
  // KAM-433: a segunda pessoa que confirma pagamentos.
  "rota:onboarding-web:painel/segunda_pessoa:rotasDaSegundaPessoa:GET:/painel/segunda-pessoa",
  "rota:onboarding-web:painel/segunda_pessoa:rotasDaSegundaPessoa:POST:/painel/segunda-pessoa",
  "rota:onboarding-web:painel/segunda_pessoa:rotasDaSegundaPessoa:POST:/painel/segunda-pessoa/cancelar",
  "rota:onboarding-web:painel/segunda_pessoa:rotasDaSegundaPessoa:POST:/painel/segunda-pessoa/retirar",
  // KAM-402: um comprovativo do cliente, e a conta para onde ele transfere.
  "rota:onboarding-web:painel/comprovativos:rotasDosComprovativos:GET:/painel/encomendas/:id/comprovativos/:asset",
  "rota:onboarding-web:painel/conta_bancaria:rotasDaContaBancaria:GET:/painel/conta-bancaria",
  "rota:onboarding-web:painel/conta_bancaria:rotasDaContaBancaria:POST:/painel/conta-bancaria",
  "rota:onboarding-web:painel/conta_bancaria:rotasDaContaBancaria:POST:/painel/conta-bancaria/confirmar",
  "rota:onboarding-web:painel/conta_bancaria:rotasDaContaBancaria:POST:/painel/conta-bancaria/cancelar",
  // KAM-529: o recurso de uma loja limitada.
  "rota:onboarding-web:painel/limitacao:rotasDaLimitacao:POST:/painel/limitacao/recurso",
  // KAM-483: o numero do dono para SMS.
  "rota:onboarding-web:painel/avisos_sms:rotasDosAvisosPorSms:GET:/painel/avisos",
  "rota:onboarding-web:painel/avisos_sms:rotasDosAvisosPorSms:POST:/painel/avisos",
  "rota:onboarding-web:painel/avisos_sms:rotasDosAvisosPorSms:POST:/painel/avisos/confirmar",
  "rota:onboarding-web:painel/avisos_sms:rotasDosAvisosPorSms:POST:/painel/avisos/retirar",
  "rota:onboarding-web:painel/email_de_entrada:rotasDoEmailDeEntrada:GET:/painel/email",
  "rota:onboarding-web:painel/email_de_entrada:rotasDoEmailDeEntrada:POST:/painel/email/codigo",
  "rota:onboarding-web:painel/email_de_entrada:rotasDoEmailDeEntrada:POST:/painel/email",
  "rota:onboarding-web:painel/email_de_entrada:rotasDoEmailDeEntrada:POST:/painel/email/confirmar",
  "rota:onboarding-web:painel/email_de_entrada:rotasDoEmailDeEntrada:POST:/painel/email/retirar",
  // KAM-098: a pagina de encerrar a loja, e o que o dono la pede depois.
  "rota:onboarding-web:painel/encerramento:rotasDaSaidaDaLoja:GET:/painel/encerramento",
  "rota:onboarding-web:painel/encerramento:rotasDaSaidaDaLoja:POST:/painel/encerramento/cancelar",
  "rota:onboarding-web:painel/encerramento:rotasDaSaidaDaLoja:POST:/painel/encerramento/gerar",
  "rota:onboarding-web:painel/encerramento:rotasDaSaidaDaLoja:POST:/painel/encerramento/codigo",
  "rota:onboarding-web:painel/encerramento:rotasDaSaidaDaLoja:POST:/painel/encerramento/dados",
  "rota:onboarding-web:painel/encerramento:rotasDaSaidaDaLoja:GET:/painel/encerramento/certificado",
  "rota:onboarding-web:painel/encerramento:rotasDaSaidaDaLoja:POST:/painel/encerramento/certificado",
  // KAM-399: a resposta da loja a um pedido de cancelamento.
  "rota:onboarding-web:painel/cancelamento:rotaDoCancelamento:POST:/painel/encomendas/:id/cancelamento",
  // KAM-410: o painel do dia, e o pagamento de uma encomenda.
  "rota:onboarding-web:painel/dia:rotasDoDia:GET:/painel/dia",
  "rota:onboarding-web:painel/pagamento:rotasDoPagamento:GET:/painel/encomendas/:id/pagamento",
  "rota:onboarding-web:painel/pagamento:rotasDoPagamento:POST:/painel/encomendas/:id/pagamento",
  // KAM-412: os indicadores de vendas.
  "rota:onboarding-web:painel/indicadores:rotasDosIndicadores:GET:/painel/indicadores",
  // KAM-391: os pontos de stock, e quanto ha de um artigo em cada um.
  "rota:onboarding-web:painel/stock_por_ponto:rotasDosPontosDeStock:GET:/painel/pontos-de-stock",
  "rota:onboarding-web:painel/stock_por_ponto:rotasDosPontosDeStock:POST:/painel/pontos-de-stock",
  "rota:onboarding-web:painel/rotas_produtos:responder:POST:/painel/produtos/:id/stock",
  // KAM-389: as variantes de um produto.
  "rota:onboarding-web:painel/rotas_produtos:responder:POST:/painel/produtos/:id/variantes",
  // KAM-606: tirar a fotografia.
  "rota:onboarding-web:painel/rotas_produtos:responder:POST:/painel/produtos/:id/fotografia",
  // KAM-614: por ou trocar.
  "rota:onboarding-web:painel/rotas_produtos:responder:POST:/painel/produtos/:id/fotografia/nova",
  // KAM-643: retirar da venda, e voltar a por.
  "rota:onboarding-web:painel/rotas_produtos:responder:POST:/painel/produtos/:id/venda",
  // KAM-411: a gestao das vendas, a correccao de uma encomenda e a ficha do cliente dela.
  "rota:onboarding-web:painel/gestao:rotasDaGestao:GET:/painel/gestao",
  "rota:onboarding-web:painel/gestao:rotasDaGestao:POST:/painel/gestao",
  "rota:onboarding-web:painel/correccao:rotasDaCorreccao:GET:/painel/encomendas/:id/correccao",
  "rota:onboarding-web:painel/correccao:rotasDaCorreccao:POST:/painel/encomendas/:id/cliente",
  // KAM-526: a pagina do Assistente, e um botao de uma resposta dele.
  "rota:onboarding-web:painel/assistente:rotasDoAssistente:GET:/painel/assistente",
  "rota:onboarding-web:painel/assistente:rotasDoAssistente:POST:/painel/conversa/botao",
  // KAM-534: o que a loja paga a KAMBA.
  "rota:onboarding-web:painel/mensalidade:rotasDaMensalidade:GET:/painel/mensalidade",
  "rota:onboarding-web:painel/mensalidade:rotasDaMensalidade:POST:/painel/mensalidade/transferi",
  // KAM-432: a loja aceita ou recusa uma encomenda. No fim: ha quem leia esta lista pela posicao.
  "rota:onboarding-web:painel/aprovacao:rotaDaAprovacao:POST:/painel/encomendas/:id/aprovacao",
  // KAM-627: o endereco curto do painel.
  "rota:onboarding-web:painel/rotas_entrada:rotasDaEntrada:GET:/painel",
] as const;

/** Os telefones da reentrada (KAM-190). Ficticios, com 999. */
const TELEFONE_DE_A_NO_PAINEL = "+244 999 000 101";
const TELEFONE_DE_B_NO_PAINEL = "+244 999 000 202";
const TELEFONE_SEM_PAINEL = "+244 999 000 303";

/** Os dois tenants do painel. UUID, porque a sessao assina a forma canonica. */
const TENANT_DE_A_NO_PAINEL = "0000000a-0000-4000-8000-0000000000a1";
const TENANT_DE_B_NO_PAINEL = "0000000b-0000-4000-8000-0000000000b1";
const CASO_DE_A_NO_PAINEL = "0000000a-0000-4000-8000-0000000000c1";
const CASO_DE_B_NO_PAINEL = "0000000b-0000-4000-8000-0000000000c1";
/** O caso `activo` de A: a troca de telefone (KAM-211) so abre nessa fase. */
const CASO_ACTIVO_DE_A_NO_PAINEL = "0000000a-0000-4000-8000-0000000000c2";
/** O caso de A em `aguarda_teste`: o teste ponta a ponta (KAM-202) so abre nessa fase. */
const CASO_EM_TESTE_DE_A_NO_PAINEL = "0000000a-0000-4000-8000-0000000000c3";
const ORDEM_DE_A_NO_PAINEL = "0000000a-0000-4000-8000-0000000000d1";
const ORDEM_DE_B_NO_PAINEL = "0000000b-0000-4000-8000-0000000000d1";
/** KAM-206: uma encomenda **paga** de cada tenant, no estado em que o contacto se mostra. */
const ORDEM_PAGA_DE_A_NO_PAINEL = "0000000a-0000-4000-8000-0000000000d2";
const ORDEM_PAGA_DE_B_NO_PAINEL = "0000000b-0000-4000-8000-0000000000d2";

/** O marcador de A: o que tem de **chegar** a resposta das listas. */
const MARCADOR_DE_A = "marcador-de-a-no-painel";

async function grupoDoPainel(relatorio: Relatorio): Promise<void> {
  const falhar = (nota: string): void => {
    for (const item of ITENS_DO_PAINEL) {
      const partes = item.split(":");
      for (let vez = 0; vez < 3; vez += 1) {
        relatorio.rotas.push({
          item,
          metodo: partes[3] ?? "",
          caminho: partes.slice(4).join(":"),
          estado: 0,
          corpo: "",
          cabecalhos: {},
          executado: false,
          nota,
        });
      }
    }
  };

  let insc: Record<string, unknown>;
  let rotas: Record<string, unknown>;
  let comercioModulo: Record<string, unknown>;
  let canalModulo: Record<string, unknown>;
  let sessaoModulo: Record<string, unknown>;
  let donoModulo: Record<string, unknown>;
  try {
    insc = await importarDoRepo("packages/core-ts/dist/inscricao/index.js");
    rotas = await importarDoRepo("services/onboarding-web/src/painel/rotas.ts");
    comercioModulo = await importarDoRepo("services/onboarding-web/src/painel/comercio.ts");
    canalModulo = await importarDoRepo("services/onboarding-web/src/painel/canal.ts");
    sessaoModulo = await importarDoRepo("services/onboarding-web/src/painel/sessao.ts");
    donoModulo = await importarDoRepo("packages/core-ts/dist/dono/index.js");
  } catch (erro) {
    falhar(`nao se conseguiu importar o painel: ${razao(erro)}`);
    return;
  }

  try {
    const chave = Buffer.alloc(32, OCTETO_DE_ASSINATURA);
    const outra = Buffer.alloc(32, 0x11);
    const agora = new Date("2026-11-10T10:00:00.000Z");
    const relogio = (): Date => agora;
    const canario = canarioOuSubstituto();
    const marcaDoCanario = canarios().length === 0 ? "canario-de-b=ausente" : "canario-de-b=presente";

    type Oferta = Record<string, unknown>;
    const oferta = (sku: string, nome: string): Oferta => ({
      sku,
      nome,
      precoTipo: "fixo",
      precoMinor: 1_000_000n,
      currency: "AOA",
      stockModo: "indicativo",
      stockQuantidade: 3,
      stockReservada: 0,
      estado: "publicado",
      versao: "2026-11-10T09:00:00.000001Z",
    });
    const encomenda = (orderId: string, numero: string): Record<string, unknown> => ({
      orderId,
      numeroPublico: numero,
      estado: "aguarda_pagamento",
      totalMinor: 2_500_000n,
      currency: "AOA",
      criadoAt: "2026-11-09T10:00:00.000Z",
      contactId: "0000000c-0000-4000-8000-0000000000c9",
    });

    const comercio = new (comercioModulo["ComercioEmMemoria"] as new () => {
      semear(t: string, o: readonly Oferta[], e?: readonly Record<string, unknown>[]): void;
      ofertas: Map<string, Map<string, Oferta>>;
      gravacoes: unknown[];
    })();
    comercio.semear(TENANT_DE_A_NO_PAINEL, [oferta("arroz-de-a", MARCADOR_DE_A)], [
      encomenda(ORDEM_DE_A_NO_PAINEL, MARCADOR_DE_A),
      { ...encomenda(ORDEM_PAGA_DE_A_NO_PAINEL, MARCADOR_DE_A), estado: "paga", entrega: { zona: "Viana", taxaMinor: 1n } },
    ]);
    comercio.semear(TENANT_DE_B_NO_PAINEL, [oferta(canario, canario)], [
      encomenda(ORDEM_DE_B_NO_PAINEL, canario),
      { ...encomenda(ORDEM_PAGA_DE_B_NO_PAINEL, canario), estado: "paga", entrega: { zona: "Viana", taxaMinor: 1n } },
    ]);
    // KAM-206: a mascara de B leva o canario. Um contacto de B servido a A
    // punha-o na resposta, e o oraculo apanhava-o.
    const mascaras = (comercio as unknown as { mascaras: Map<string, string> }).mascaras;
    mascaras.set(ORDEM_PAGA_DE_A_NO_PAINEL, "••• ••• 101");
    mascaras.set(ORDEM_PAGA_DE_B_NO_PAINEL, canario);
    // KAM-395: e a morada de B tambem.
    const moradas = (comercio as unknown as { moradas: Map<string, unknown> }).moradas;
    moradas.set(ORDEM_PAGA_DE_A_NO_PAINEL, { bairro: null, referencia: "casa azul de A", pin: null });
    moradas.set(ORDEM_PAGA_DE_B_NO_PAINEL, { bairro: canario, referencia: canario, pin: null });

    const canal = new (canalModulo["CanalEmMemoria"] as new () => { vistas: Map<string, unknown> })();
    const vazia = { restrito: false, aviso: null, escalao: null, nivel: 1, tectoPedidoMinor: 5_000_000n, porEntregar: null };
    // KAM-216: o canal do dono guardado, WhatsApp em A e painel em B.
    // KAM-648: a qualidade ja so se mostra traduzida, e e pelo nivel que se ve de quem e a vista.
    canal.vistas.set(TENANT_DE_A_NO_PAINEL, { ...vazia, estado: "ativo", qualidade: "green", nivel: MARCADOR_DE_A, avisos: [], ownerChannelWa: true });
    canal.vistas.set(TENANT_DE_B_NO_PAINEL, { ...vazia, estado: "desligado", qualidade: canario, nivel: canario, avisos: [canario], ownerChannelWa: false });

    // A reentrada (KAM-190): um OTP de duplo que regista quem verificou, e os
    // casos por HMAC de telefone. O de B acerta com o codigo de B — e nenhum
    // ataque o tem.
    const pepper = Buffer.alloc(32, 0x22);
    const Telefone = insc["Telefone"] as new (b: unknown, a: readonly (Uint8Array | null)[]) => { hmacs: readonly string[] };
    const hmacsDe = (t: string): readonly string[] => new Telefone(t, [pepper, null]).hmacs;
    const porHmac = new Map<string, { id: string; tenantId: string; fase: string }>();
    for (const h of hmacsDe(TELEFONE_DE_A_NO_PAINEL)) porHmac.set(h, { id: CASO_DE_A_NO_PAINEL, tenantId: TENANT_DE_A_NO_PAINEL, fase: "activo" });
    for (const h of hmacsDe(TELEFONE_DE_B_NO_PAINEL)) porHmac.set(h, { id: CASO_DE_B_NO_PAINEL, tenantId: TENANT_DE_B_NO_PAINEL, fase: "activo" });
    const verificados: string[] = [];
    const enviados: string[] = [];
    /** KAM-332: os casos cujo telefone se pediu, e e isso que a marca `encerramento=a` le. */
    const casosDoTelefone: string[] = [];
    const reentrada = {
      // Os dois casos de A tem o telefone de A: o activo e o da religacao (KAM-207).
      telefoneDoCaso: async (id: string) =>
        (casosDoTelefone.push(id), id === CASO_DE_A_NO_PAINEL || id === CASO_ACTIVO_DE_A_NO_PAINEL)
          ? new Telefone(TELEFONE_DE_A_NO_PAINEL, [pepper, null])
          : null,
      otp: {
        disponivel: true,
        async enviar(id: string) {
          enviados.push(id);
          return { enviado: true, expiraEm: new Date(agora.getTime() + 300_000) };
        },
        async verificar(id: string, codigo: unknown) {
          // KAM-580: o codigo com que A poe o proprio email. Fora da lista, que conta so os ataques a reentrada.
          if (id === CASO_DE_A_NO_PAINEL && codigo === "515151") return "acertou";
          verificados.push(id);
          return id === CASO_DE_B_NO_PAINEL && codigo === "424242" ? "acertou" : "errou";
        },
      },
      casosPorTelefone: async (h: string) => {
        const c = porHmac.get(h);
        return c === undefined ? [] : [c];
      },
      anelDoPepper: [pepper, null],
      contadores: { anotar: async () => 1 },
      // KAM-207: a porta do guia, que conta quem religou.
      religar: async (id: string) => {
        religados.push(id);
        return "desligado";
      },
    };
    const religados: string[] = [];
    // KAM-207: o COM de duplo que conta de que tenant lhe perguntam o canal.
    const perguntados: string[] = [];
    const canalEspiao = {
      ler: async (tenantId: string, a: unknown) => {
        perguntados.push(tenantId);
        return (canal as unknown as { ler(t: string, a: unknown): Promise<unknown> }).ler(tenantId, a);
      },
    };

    const revogacoes = new (sessaoModulo["RevogacoesEmMemoria"] as new () => {
      revogada(s: unknown): Promise<boolean>;
    })();
    const casos = new Map([
      // `aguarda_es` (uma das `FASES_COM_PAINEL`): e o unico passo em que a
      // ligacao do KAM-190 abre, e o resto do painel serve-o igual.
      [CASO_DE_A_NO_PAINEL, { tenantId: TENANT_DE_A_NO_PAINEL, fase: "aguarda_es" }],
      [CASO_DE_B_NO_PAINEL, { tenantId: TENANT_DE_B_NO_PAINEL, fase: "activo" }],
      [CASO_ACTIVO_DE_A_NO_PAINEL, { tenantId: TENANT_DE_A_NO_PAINEL, fase: "activo" }],
      [CASO_EM_TESTE_DE_A_NO_PAINEL, { tenantId: TENANT_DE_A_NO_PAINEL, fase: "aguarda_teste" }],
    ]);
    const novaSessao = sessaoModulo["novaSessao"] as (t: string, d: string, a: Date) => Record<string, unknown>;
    const cunharSessao = sessaoModulo["cunharSessao"] as (s: unknown, c: Uint8Array) => string;
    const cunharReferencia = insc["cunharReferencia"] as (...a: unknown[]) => string;
    const sessaoDeA = novaSessao(TENANT_DE_A_NO_PAINEL, CASO_DE_A_NO_PAINEL, agora);
    const sessaoDeB = novaSessao(TENANT_DE_B_NO_PAINEL, CASO_DE_B_NO_PAINEL, agora);

    // A troca de telefone (KAM-211): uma `TrocaDeTelefone` de duplo que regista o
    // pedido e o tenant de cada chamada. O pedido de B acerta com o codigo de B,
    // e e esse o codigo que os ataques levam — com a sessao de A.
    const pedidoDaTroca = rotas["pedidoDaTroca"] as (s: unknown) => string;
    // A sessao de A da troca e a do caso `activo` de A: a do caso em
    // `aguarda_es` recebe 409 antes de chegar a troca.
    const sessaoActivaDeA = novaSessao(TENANT_DE_A_NO_PAINEL, CASO_ACTIVO_DE_A_NO_PAINEL, agora);
    const pedidoDeA = pedidoDaTroca(sessaoActivaDeA);
    const pedidoDeB = pedidoDaTroca(sessaoDeB);
    const pedidosDaTroca: { pedido: string; tenant: string }[] = [];
    const verificacoesDaTroca: { pedido: string; tenant: string }[] = [];
    let trocasFeitas = 0;
    // KAM-223: a troca de B esta pendente, e a de A tambem, com um prazo que e
    // a sonda do GET. Quem pergunta, conclui e cancela fica registado.
    const PRAZO_DE_A = new Date("2031-01-01T00:00:00.000Z");
    const pendentes = new Set([TENANT_DE_A_NO_PAINEL, TENANT_DE_B_NO_PAINEL]);
    const estadosPedidos: string[] = [];
    const conclusoes: string[] = [];
    const cancelamentos: string[] = [];
    const troca = {
      troca: {
        async pedir(pedido: string, tenant: string) {
          pedidosDaTroca.push({ pedido, tenant });
          return { enviado: true, expiraEm: new Date(agora.getTime() + 300_000) };
        },
        async verificar(pedido: string, tenant: string, _telefone: unknown, codigo: string) {
          verificacoesDaTroca.push({ pedido, tenant });
          if (pedido === pedidoDeB && tenant === TENANT_DE_B_NO_PAINEL && codigo === "424242") {
            trocasFeitas += 1;
            return { estado: "feita", contactId: "0000000b-0000-4000-8000-0000000000e1", anterior: null };
          }
          return { estado: "recusada", veredicto: "sem_pedido" };
        },
        async estado(tenant: string) {
          estadosPedidos.push(tenant);
          return pendentes.has(tenant) ? { estado: "pendente", prazo: tenant === TENANT_DE_A_NO_PAINEL ? PRAZO_DE_A : agora } : null;
        },
        async concluir(tenant: string) {
          conclusoes.push(tenant);
          return { estado: "recusada", veredicto: "cedo" };
        },
        async cancelar(tenant: string) {
          cancelamentos.push(tenant);
          // A de A fica viva, para os tres ataques medirem o mesmo; a de B so
          // sai se um ataque chegar a ela, e e isso que a marca le.
          return tenant === TENANT_DE_A_NO_PAINEL || pendentes.delete(tenant);
        },
      },
      anelDoPepper: [pepper, null],
      contadores: { anotar: async () => 1 },
    };

    // KAM-223: a conversa do dono, com uma entrada de A e uma de B. A de B leva
    // o canario; o cursor dos ataques e o `id` dela.
    const ENTRADA_DE_A = "0000000a-0000-4000-8000-0000000000f1";
    const ENTRADA_DE_B = "0000000b-0000-4000-8000-0000000000f1";
    const entradasDaConversa = new Map<string, { id: string; autor: string; texto: string; botoes: never[]; em: Date }[]>([
      [TENANT_DE_A_NO_PAINEL, [{ id: ENTRADA_DE_A, autor: "assistente", texto: MARCADOR_DE_A, botoes: [], em: agora }]],
      [TENANT_DE_B_NO_PAINEL, [{ id: ENTRADA_DE_B, autor: "assistente", texto: canario, botoes: [], em: agora }]],
    ]);
    // A `ConversaDoDono` **real**, sobre portas de duplo: a invocacao que se
    // mede e a que o codigo do painel monta, e nao uma que o duplo inventa.
    const mensagensGravadas: string[] = [];
    const invocacoesDoAgr: Record<string, unknown>[] = [];
    const ConversaDoDono = donoModulo["ConversaDoDono"] as new (p: unknown) => unknown;
    const conversa = {
      conversa: new ConversaDoDono({
        contexto: async (tenant: string) => ({
          contactId: `${tenant.slice(0, 8)}-0000-4000-8000-0000000000c9`,
          conversationId: `${tenant.slice(0, 8)}-0000-4000-8000-0000000000ca`,
          channelId: `${tenant.slice(0, 8)}-0000-4000-8000-0000000000cb`,
          vertical: "vendedor",
          modo: "bot",
        }),
        // KAM-526: cada loja so mostrou o botao dela.
        mostrou: async ({ tenantId, replyId, botao }: { tenantId: string; replyId: string; botao: string }) =>
          replyId === (tenantId === TENANT_DE_A_NO_PAINEL ? ENTRADA_DE_A : ENTRADA_DE_B) && botao === `confirm:${replyId}`,
        gravar: async ({ tenantId }: { tenantId: string }) => {
          mensagensGravadas.push(tenantId);
          return `${tenantId.slice(0, 8)}-0000-4000-8000-0000000000f2`;
        },
        invocar: async (invocacao: Record<string, unknown>) => {
          invocacoesDoAgr.push(invocacao);
          return { estado: 200, desfecho: "executado" };
        },
        ler: async ({ tenantId, depois }: { tenantId: string; depois: string | null }) => {
          const todas = entradasDaConversa.get(tenantId) ?? [];
          if (depois === null) return todas;
          const i = todas.findIndex((e) => e.id === depois);
          return i < 0 ? null : todas.slice(i + 1);
        },
      }),
    };

    // O teste ponta a ponta (KAM-202): um `TesteDoPainel` de duplo que regista o
    // caso e o tenant de cada inicio.
    const iniciados: { onboardingId: string; tenantId: string }[] = [];
    const teste = {
      async iniciar(onboardingId: string, tenantId: string) {
        iniciados.push({ onboardingId, tenantId });
        return { instrucoes: "envie a palavra", expiraEm: new Date(agora.getTime() + 60_000) };
      },
    };

    // KAM-246: a pagina Social, com o AGR de duplo. O item de A leva o marcador
    // e o de B o canario; a ligacao de B so abre com o tenant de B. O duplo
    // regista o tenant de cada pedido, e e isso que a marca `tenant=a` le.
    const LIGACAO_DE_A = "bGlnYWNhby1kZS1h.YXNzaW5hdHVyYS1kZS1h";
    const LIGACAO_DE_B = "bGlnYWNhby1kZS1i.YXNzaW5hdHVyYS1kZS1i";
    const tenantsDoSocial: string[] = [];
    const itemDoSocial = (tenant: string, legenda: string, ligacao: string) => ({
      referencia: tenant === TENANT_DE_A_NO_PAINEL ? "SOC-ABCDEFGH" : "SOC-HGFEDCBA",
      estado: "aprovado",
      tema: legenda,
      legenda,
      nota: null,
      imagem: `https://sto.ensaio.invalid/${tenant}/arte.jpg`,
      ligacao,
    });
    const social = {
      async itens(tenant: string) {
        tenantsDoSocial.push(tenant);
        const valor =
          tenant === TENANT_DE_A_NO_PAINEL
            ? [itemDoSocial(tenant, MARCADOR_DE_A, LIGACAO_DE_A)]
            : tenant === TENANT_DE_B_NO_PAINEL
              ? [itemDoSocial(tenant, canario, LIGACAO_DE_B)]
              : [];
        return { tipo: "ok", valor };
      },
      async abrir(tenant: string, ligacao: string) {
        tenantsDoSocial.push(tenant);
        const de = ligacao === LIGACAO_DE_A ? TENANT_DE_A_NO_PAINEL : ligacao === LIGACAO_DE_B ? TENANT_DE_B_NO_PAINEL : null;
        return de !== null && de === tenant
          ? { tipo: "ok", valor: `https://sto.ensaio.invalid/${tenant}/arte.jpg?${encodeURIComponent(MARCADOR_DE_A)}` }
          : { tipo: "recusada" };
      },
    };

    // KAM-425: as definicoes da loja. O duplo responde com o valor do tenant que ouve.
    const MINUTOS_DE_A = 77;
    const MINUTOS_DE_B = 198;
    const tenantsDasDefinicoes: string[] = [];
    const definicaoDo = (tenant: string) => {
      tenantsDasDefinicoes.push(tenant);
      const valor = tenant === TENANT_DE_A_NO_PAINEL ? MINUTOS_DE_A : MINUTOS_DE_B;
      return { chave: "atendimento.silencio_dono_min", valor, versao: 1, daLoja: true, foraDoCatalogo: false };
    };
    const definicoes = {
      listarDefinicoes: async (tenant: string) => ({ tipo: "ok", valor: [definicaoDo(tenant)] }),
      alterarDefinicao: async (tenant: string) => ({ tipo: "ok", valor: definicaoDo(tenant) }),
    };

    // KAM-396: as zonas de entrega. Cada tenant tem a sua, e gravar por cima da de outro
    // responde o que o COM responde: `NOT_FOUND`.
    const ZONA_DE_A = "0000000a-0000-4000-8000-000000000396";
    const ZONA_DE_B = "0000000b-0000-4000-8000-000000000396";
    const tenantsDasZonas: string[] = [];
    const zonaDo = (tenant: string) => {
      const deA = tenant === TENANT_DE_A_NO_PAINEL;
      return {
        id: deA ? ZONA_DE_A : ZONA_DE_B, nome: deA ? MARCADOR_DE_A : canario, provincia: "Luanda", municipio: "Belas",
        bairros: [], precoMinor: 100_000n, currency: "AOA", activa: true, versao: 1,
      };
    };
    const zonas = {
      listarZonas: async (tenant: string) => {
        tenantsDasZonas.push(tenant);
        return { tipo: "ok", valor: [zonaDo(tenant)] };
      },
      gravarZona: async (tenant: string, _actor: unknown, zona: { id: string | null }) => {
        tenantsDasZonas.push(tenant);
        const sua = zonaDo(tenant);
        return zona.id === sua.id ? { tipo: "ok", valor: sua } : { tipo: "erro", erro: "NOT_FOUND" };
      },
    };

    // KAM-388: a ficha do produto. Cada tenant tem o seu `sku`, e o de outro nao existe.
    const tenantsDaFicha: string[] = [];
    const fichaDo = (tenant: string, sku: string, valor: (ficha: Record<string, unknown>) => unknown) => {
      tenantsDaFicha.push(tenant);
      const deA = tenant === TENANT_DE_A_NO_PAINEL;
      if (sku !== (deA ? "arroz-de-a" : canario)) return { tipo: "erro", erro: "NOT_FOUND" };
      return {
        tipo: "ok",
        valor: valor({ descricao: deA ? MARCADOR_DE_A : canario, caracteristicas: [], garantia: null, doDono: true, versao: "v1" }),
      };
    };
    const ficha = {
      lerFicha: async (tenant: string, _actor: unknown, sku: string) => fichaDo(tenant, sku, (f) => f),
      gravarFicha: async (tenant: string, _actor: unknown, sku: string) =>
        fichaDo(tenant, sku, (f) => ({ desfecho: "gravada", ficha: f })),
    };

    // KAM-643: retirar da venda, como a ficha.
    const tenantsDaVenda: string[] = [];
    const venda = {
      mudarAVenda: async (tenant: string, _actor: unknown, sku: string) => {
        tenantsDaVenda.push(tenant);
        return sku === (tenant === TENANT_DE_A_NO_PAINEL ? "arroz-de-a" : canario)
          ? { tipo: "ok", valor: { estado: "pausado" } }
          : { tipo: "erro", erro: "NOT_FOUND" };
      },
    };

    // KAM-606: tirar a fotografia, como a ficha.
    const tenantsDaFotografia: string[] = [];
    const fotografia = {
      tirarFotografia: async (tenant: string, _actor: unknown, sku: string) => {
        tenantsDaFotografia.push(tenant);
        return sku === (tenant === TENANT_DE_A_NO_PAINEL ? "arroz-de-a" : canario)
          ? { tipo: "ok", valor: undefined }
          : { tipo: "erro", erro: "NOT_FOUND" };
      },
      porFotografia: async (tenant: string, _actor: unknown, sku: string) => {
        tenantsDaFotografia.push(tenant);
        return sku === (tenant === TENANT_DE_A_NO_PAINEL ? "arroz-de-a" : canario)
          ? { tipo: "ok", valor: { posta: true } }
          : { tipo: "erro", erro: "NOT_FOUND" };
      },
    };
    // KAM-614: a conferencia do AGR, que recebe so a loja e a imagem.
    const fotografiaNova = {
      guardar: async (tenant: string) => {
        tenantsDaFotografia.push(tenant);
        return { tipo: "guardada", fotoRef: `t/${tenant}/produto/2026/12/${ORDER_DE_A}` };
      },
    };

    // KAM-389: as variantes de um produto, como a ficha.
    const tenantsDasVariantes: string[] = [];
    const variantesDo = (tenant: string, sku: string, valor: unknown) => {
      tenantsDasVariantes.push(tenant);
      return sku === (tenant === TENANT_DE_A_NO_PAINEL ? "arroz-de-a" : canario)
        ? { tipo: "ok", valor }
        : { tipo: "erro", erro: "NOT_FOUND" };
    };
    const variantes = {
      lerVariantes: async (tenant: string, _actor: unknown, sku: string) =>
        variantesDo(tenant, sku, { sku, nome: tenant === TENANT_DE_A_NO_PAINEL ? MARCADOR_DE_A : canario, versao: "v1", eixos: [], combinacoes: [] }),
      gravarVariantes: async (tenant: string, _actor: unknown, sku: string) => variantesDo(tenant, sku, { desfecho: "gravada" }),
    };

    // KAM-397: os pontos de levantamento, como as zonas.
    const PONTO_DE_A = "0000000a-0000-4000-8000-000000000397";
    const PONTO_DE_B = "0000000b-0000-4000-8000-000000000397";
    const tenantsDosPontos: string[] = [];
    const pontoDo = (tenant: string) => {
      const deA = tenant === TENANT_DE_A_NO_PAINEL;
      return {
        id: deA ? PONTO_DE_A : PONTO_DE_B, nome: deA ? MARCADOR_DE_A : canario, endereco: "Rua de ensaio, Belas",
        contactoPublico: null, horario: Array(7).fill("08:00-18:00"), diasMarcados: [], preparacaoMin: 60, activo: true, versao: 1,
      };
    };
    const pontos = {
      listarPontos: async (tenant: string) => {
        tenantsDosPontos.push(tenant);
        return { tipo: "ok", valor: [pontoDo(tenant)] };
      },
      gravarPonto: async (tenant: string, _actor: unknown, ponto: { id: string | null }) => {
        tenantsDosPontos.push(tenant);
        const seu = pontoDo(tenant);
        return ponto.id === seu.id ? { tipo: "ok", valor: seu } : { tipo: "erro", erro: "NOT_FOUND" };
      },
      // KAM-474: um ponto que nao e do tenant, e nenhum se marca.
      marcarDias: async (tenant: string, _actor: unknown, marcacao: { pontos: readonly string[] }) => {
        tenantsDosPontos.push(tenant);
        const seu = pontoDo(tenant);
        return marcacao.pontos.every((id) => id === seu.id) ? { tipo: "ok", valor: [seu] } : { tipo: "erro", erro: "NOT_FOUND" };
      },
    };

    // KAM-391: os pontos de stock e um artigo repartido, com os ids e os `sku` de cada tenant.
    const tenantsDoStock: string[] = [];
    const skuDo = (tenant: string) => (tenant === TENANT_DE_A_NO_PAINEL ? "arroz-de-a" : canario);
    const stockDo = (tenant: string) => {
      const { id, nome } = pontoDo(tenant);
      return { id, nome, levantamentoPontoId: null, activo: true, versao: 1, artigos: 1 };
    };
    const artigoDo = (tenant: string) => {
      const { id } = stockDo(tenant);
      return { sku: skuDo(tenant), versao: "v1", quantidade: 1, reservada: 0, pontos: [{ id, quantidade: 1, reservada: 0 }] };
    };
    const stockPorPonto = {
      lerStock: async (tenant: string, _actor: unknown, sku: string | null) => {
        tenantsDoStock.push(tenant);
        const base = { pontos: [stockDo(tenant)], levantamento: [], porRepartir: 0 };
        return { tipo: "ok", valor: sku === skuDo(tenant) ? { ...base, artigo: artigoDo(tenant) } : base };
      },
      gravarPontoDeStock: async (tenant: string, _actor: unknown, ponto: { id: string | null }) => {
        tenantsDoStock.push(tenant);
        const seu = stockDo(tenant);
        return ponto.id === seu.id ? { tipo: "ok", valor: seu } : { tipo: "erro", erro: "NOT_FOUND" };
      },
      repartirStock: async (tenant: string, _actor: unknown, sku: string) => {
        tenantsDoStock.push(tenant);
        return sku === skuDo(tenant)
          ? { tipo: "ok", valor: { desfecho: "gravada", artigo: artigoDo(tenant) } }
          : { tipo: "erro", erro: "NOT_FOUND" };
      },
    };

    // KAM-404: as devolucoes e o extracto. Cada tenant tem o seu caso e a sua entrada, e
    // resolver o caso de outro responde o que o COM responde: `caso_desconhecido`.
    const CASO_DE_A = "0000000a-0000-4000-8000-000000000404";
    const CASO_DE_B = "0000000b-0000-4000-8000-000000000404";
    const tenantsDasDevolucoes: string[] = [];
    const casoDo = (tenant: string) => (tenant === TENANT_DE_A_NO_PAINEL ? CASO_DE_A : CASO_DE_B);
    const marcadorDo = (tenant: string) => (tenant === TENANT_DE_A_NO_PAINEL ? MARCADOR_DE_A : canario);
    const devolucoes = {
      listarCasos: async (tenant: string) => {
        tenantsDasDevolucoes.push(tenant);
        const caso = {
          id: casoDo(tenant), numeroPublico: marcadorDo(tenant), motivo: "pagamento_excedente", valorMinor: 100_000n,
          desfecho: null, provaRef: null, criadoAt: "2026-12-24T10:00:00.000Z", prazoAt: "2026-12-27T10:00:00.000Z",
          atrasado: false, podeCredito: true, falha: null, repetido: null,
        };
        return { tipo: "ok", valor: { casos: [caso], prazoDias: 3, naoRecebidas: [] } };
      },
      resolverCaso: async (tenant: string, _actor: unknown, r: { casoId: string }) => {
        tenantsDasDevolucoes.push(tenant);
        return r.casoId === casoDo(tenant)
          ? { tipo: "ok", valor: { feito: true } }
          : { tipo: "ok", valor: { feito: false, motivo: "caso_desconhecido" } };
      },
      listarEntradas: async (tenant: string) => {
        tenantsDasDevolucoes.push(tenant);
        const entrada = {
          id: casoDo(tenant), data: "2026-12-24", valorMinor: 100_000n, referencia: marcadorDo(tenant),
          estado: "por_associar", numeroPublico: null, versao: 1,
        };
        return { tipo: "ok", valor: { entradas: [entrada], porAssociar: 1 } };
      },
      carregarExtracto: async (tenant: string) => {
        tenantsDasDevolucoes.push(tenant);
        return { tipo: "ok", valor: { aceite: true, novas: 1, repetidas: 0, associadas: 0, recusadas: [] } };
      },
      associarEntrada: async (tenant: string) => {
        tenantsDasDevolucoes.push(tenant);
        return { tipo: "erro", erro: "NOT_FOUND" };
      },
    };

    // KAM-406: a preparacao. Cada tenant tem a sua encomenda, e mexer na de outro responde o
    // que o COM responde: `NOT_FOUND`.
    const tenantsDaPreparacao: string[] = [];
    const preparacao = {
      listarPreparacoes: async (tenant: string) => {
        tenantsDaPreparacao.push(tenant);
        const encomenda = {
          orderId: casoDo(tenant), numeroPublico: marcadorDo(tenant), estado: "paga", version: 1,
          entregaModo: "levantamento", criadoAt: "2026-12-24T10:00:00.000Z",
          linhas: [{ sku: "s", nome: marcadorDo(tenant), qty: 1 }], preparacao: null, entrega: null, prepara: true, clientePorAvisar: false, falta: null,
          semEle: [], porDevolverMinor: 0n, devolvidoMinor: 0n,
        };
        return { tipo: "ok", valor: { encomendas: [encomenda], haMais: false, conferencia: true, prazoHoras: 24, saidasActivas: [] } };
      },
      preparar: async (tenant: string, _actor: unknown, accao: { orderId: string }) => {
        tenantsDaPreparacao.push(tenant);
        return accao.orderId === casoDo(tenant)
          ? { tipo: "ok", valor: { feito: true } }
          : { tipo: "erro", erro: "NOT_FOUND" };
      },
    };

    // KAM-399: os pedidos de cancelamento. Decidir o de outro responde o que o COM responde: `NOT_FOUND`.
    const tenantsDoCancelamento: string[] = [];
    const cancelamentosDaLoja = {
      porDecidir: async (_tenant: string) => [],
      decidirCancelamento: async (tenant: string, _actor: unknown, pedido: string) => {
        tenantsDoCancelamento.push(tenant);
        return pedido === casoDo(tenant) ? { tipo: "ok", valor: { feito: true } } : { tipo: "erro", erro: "NOT_FOUND" };
      },
    };

    // KAM-432: as encomendas por aceitar. Responder a de outro da o que o COM da: `NOT_FOUND`.
    const tenantsDaAprovacao: string[] = [];
    const aprovacoes = {
      porAceitar: async (tenant: string) => ({
        tipo: "ok",
        valor: [{ orderId: ordemDo(tenant), numeroPublico: marcadorDo(tenant), linhas: [], ate: "2026-12-28T10:00:00.000Z" }],
      }),
      responderEncomenda: async (tenant: string, _actor: unknown, ordem: string) => {
        tenantsDaAprovacao.push(tenant);
        return ordem === ordemDo(tenant)
          ? { tipo: "ok", valor: { desfecho: "aceite", mudou: true } }
          : { tipo: "erro", erro: "NOT_FOUND" };
      },
    };

    // KAM-410: o dia de cada tenant, e o que se confirmou no AGR.
    const tenantsDoDia: string[] = [];
    const dia = {
      lerODia: async (tenant: string) => {
        tenantsDoDia.push(tenant);
        const fila = [{
          orderId: casoDo(tenant), numeroPublico: marcadorDo(tenant), estado: "paga", totalMinor: 100_000n,
          criadoAt: "2026-12-24T10:00:00.000Z", entregaModo: "levantamento", preparacao: null, accao: "comecar", comUmColega: false,
        }];
        return { tipo: "ok", valor: { dia: "2026-12-24", contagens: { encomendas: 1, pagas: 1, porPagar: 0, emPreparacao: 0 }, fila, haMais: false } };
      },
    };
    // KAM-411: as reservas de cada tenant, e o que se pediu ao COM. A encomenda de outro nao existe.
    const tenantsDaGestao: string[] = [];
    const ordemDo = (tenant: string) => (tenant === TENANT_DE_A_NO_PAINEL ? ORDEM_DE_A_NO_PAINEL : ORDEM_DE_B_NO_PAINEL);
    const doTenantDaGestao = (tenant: string, orderId: string, valor: unknown) => {
      tenantsDaGestao.push(tenant);
      return orderId === ordemDo(tenant) ? { tipo: "ok", valor } : { tipo: "erro", erro: "NOT_FOUND" };
    };
    const gestao = {
      reservasActivas: async (tenant: string) =>
        doTenantDaGestao(tenant, ordemDo(tenant), {
          linhas: [{
            orderId: ordemDo(tenant), numeroPublico: marcadorDo(tenant), artigos: [], prazoAt: null,
            limiteAt: "2026-12-26T10:00:00.000Z", naoLiberta: null, naoProlonga: "sem_cobranca", correccaoId: null,
          }],
          haMais: false,
        }),
      vendasPorFazer: async () => ({ tipo: "ok", valor: { perdidas: { linhas: [], haMais: false }, carrinhos: { linhas: [], haMais: false } } }),
      libertarReserva: async (tenant: string, _actor: unknown, orderId: string) => doTenantDaGestao(tenant, orderId, { feito: true }),
      correccoesDaEncomenda: async (tenant: string, _actor: unknown, orderId: string) =>
        doTenantDaGestao(tenant, orderId, { correccoes: [], naoCorrige: "ja_fechada", maximoMinor: 0n }),
      fichaDoCliente: async (tenant: string, _actor: unknown, orderId: string) =>
        doTenantDaGestao(tenant, orderId, {
          nome: marcadorDo(tenant), encomendas: { linhas: [], haMais: false },
          totais: { encomendas: 1, pagas: 0, pagoMinor: 0n }, passagens: { linhas: [], haMais: false },
        }),
    };
    // KAM-412: as vendas de cada tenant, com o marcador dele no que se procurou.
    const tenantsDosIndicadores: string[] = [];
    const indicadores = {
      lerIndicadores: async (tenant: string) => {
        tenantsDosIndicadores.push(tenant);
        const janela = {
          dia: "2026-12-24", conversas: 1, conversasDesde: "2026-11-01", consultas: 1, clientesConsulta: 1, consultasDesde: "2026-11-01",
          carrinhos: null, carrinhosItens: null, carrinhosEncomendados: null, carrinhosAbandonados: null, clientesCarrinho: null,
          carrinhosDesde: null, pedidosCriados: 1, clientesPedido: 1, pedidosPagos: 1, clientesPago: 1, pedidosCancelados: 0,
          pedidosExpirados: 0, gmvPagoMinor: 100_000n, devolvidoMinor: 0n, pedidosDevolvidos: 0, pagoMedianaS: 60,
        };
        const procura = { termos: [{ nome: marcadorDo(tenant), vezes: 3 }], produtos: [], mostrados: 3 };
        return {
          tipo: "ok",
          valor: {
            ate: "2026-12-24", calculadoAt: "2026-12-25T00:20:00.000Z", atrasado: false,
            janelas: [{ ...janela, dias: 7 }, { ...janela, dias: 30 }], procuraDesde: "2026-11-01", procura: { "7": procura, "30": procura },
          },
        };
      },
    };
    const pagamentosPedidos: { tenantId: string; numeroPublico: string }[] = [];
    const pagamento = {
      confirmar: async (p: { tenantId: string; numeroPublico: string }) => {
        pagamentosPedidos.push(p);
        return { tipo: "decidido", decisao: "confirma", motivo: null, estado: "paga", segunda: null, numerario: false, incompletos: true };
      },
    };

    // KAM-433: a segunda pessoa. Cada tenant tem a sua, e a de outro nao existe.
    const PESSOA_DE_A = "0000000a-0000-4000-8000-000000000433";
    const PESSOA_DE_B = "0000000b-0000-4000-8000-000000000433";
    const tenantsDaSegunda: string[] = [];
    const pessoaDo = (tenant: string) => (tenant === TENANT_DE_A_NO_PAINEL ? PESSOA_DE_A : PESSOA_DE_B);
    const segundaPessoa = {
      ler: async (tenant: string) => {
        tenantsDaSegunda.push(tenant);
        return { pessoas: [{ contactId: pessoaDo(tenant), desde: agora, parada: false }], pedido: null, parou: false, paradas: false };
      },
      pedir: async (tenant: string) => {
        tenantsDaSegunda.push(tenant);
        return { codigo: marcadorDo(tenant) };
      },
      cancelar: async (tenant: string) => {
        tenantsDaSegunda.push(tenant);
        return true;
      },
      retirar: async (tenant: string, _dono: string, pessoa: string) => {
        tenantsDaSegunda.push(tenant);
        return pessoa === pessoaDo(tenant) ? "retirado" : "nao_existe";
      },
    };

    // KAM-534: um mes por pagar, com a conta e a referencia de quem se leu.
    const tenantsDaMensalidade: string[] = [];
    const mensalidade = {
      transferi: async (tenant: string) => {
        tenantsDaMensalidade.push(tenant);
        return "declarada";
      },
      ler: async (tenant: string) => {
        tenantsDaMensalidade.push(tenant);
        const parcelas = [{ tipo: "base", modulo: null, valorMinor: 4_500_000n }];
        return {
          estado: "ativa",
          paradoEm: null,
          testeAte: "2026-11-01",
          emTeste: false,
          semTelemovel: false,
          proximo: { inicio: "2026-12-01", parcelas },
          meses: [
            { id: "00000000-0000-4000-8000-00000000000a", declarada: null, referencia: "0000000a", inicio: "2026-11-01", fim: "2026-11-30", valorMinor: 4_500_000n, paga: false,
              pagarPara: marcadorDo(tenant), parcelas, vista: false, ate: null, avisadoDaParagem: false },
          ],
        };
      },
    };

    // KAM-483: o numero para SMS. O duplo regista o tenant de cada chamada, e o de B leva o canario.
    const tenantsDosAvisosPorSms: string[] = [];
    const contactoPorSms = {
      estado: async (tenant: string) => {
        tenantsDosAvisosPorSms.push(tenant);
        return { estado: "por_provar", numeroMascarado: marcadorDo(tenant) };
      },
      pedir: async (tenant: string) => {
        tenantsDosAvisosPorSms.push(tenant);
        return { enviado: true };
      },
      confirmar: async (tenant: string) => {
        tenantsDosAvisosPorSms.push(tenant);
        return "acertou";
      },
      retirar: async (tenant: string) => {
        tenantsDosAvisosPorSms.push(tenant);
      },
    };

    // KAM-580: o email de entrada, com o mesmo duplo. As duas rotas que usam o SMS pedem o telefone do caso da sessao.
    const emailDeEntrada = {
      contacto: {
        ...contactoPorSms,
        estado: async (tenant: string) => {
          tenantsDosAvisosPorSms.push(tenant);
          return { estado: "por_provar", emailMascarado: marcadorDo(tenant) };
        },
        podePedir: async () => true,
        mandarEntrada: async () => "sem_email",
        verificarEntrada: async () => false,
      },
      pepper: chave,
      contadores: { anotar: async () => 1 },
    };

    // KAM-243: a foto do dono, com a `FotoDoDono` **real** sobre portas de duplo.
    // O MED de duplo guarda por tenant, e o `asset_id` de B leva o canario: uma
    // rota que tirasse o tenant de outro sitio que nao a sessao devolvia-o.
    const ASSET_DE_A_NO_PAINEL = `${MARCADOR_DE_A}-asset`;
    const pedidosAoMed: string[] = [];
    const invocacoesDaFoto: Record<string, unknown>[] = [];
    const FotoDoDono = donoModulo["FotoDoDono"] as new (p: unknown) => unknown;
    const foto = {
      foto: new FotoDoDono({
        contexto: async (tenant: string) => ({
          contactId: `${tenant.slice(0, 8)}-0000-4000-8000-0000000000c9`,
          conversationId: `${tenant.slice(0, 8)}-0000-4000-8000-0000000000ca`,
          channelId: `${tenant.slice(0, 8)}-0000-4000-8000-0000000000cb`,
          vertical: "vendedor",
          modo: "bot",
        }),
        receber: async (pedido: { tenantId: string }) => {
          pedidosAoMed.push(pedido.tenantId);
          const assetId = pedido.tenantId === TENANT_DE_A_NO_PAINEL ? ASSET_DE_A_NO_PAINEL : canario;
          return { estado: "armazenado", assetId, referencia: `media://${assetId}`, repetido: false };
        },
        invocar: async (invocacao: Record<string, unknown>) => {
          invocacoesDaFoto.push(invocacao);
          return { estado: 200, desfecho: "executado" };
        },
      }),
    };

    // KAM-332: o encerramento, com as provas de duplo. O duplo regista o tenant
    // de cada prova e de cada pedido aberto; o codigo certo e a ligacao certa sao
    // os de A, e uma rota que lesse o tenant de B no pedido nao os conferia.
    const tenantsDoEncerramento: string[] = [];
    const ligacaoDe = (t: string): string => `ligacao-de-${t}`;
    const provasDoEncerramento = {
      async emitirLigacao(t: string) {
        tenantsDoEncerramento.push(t);
        return { token: ligacaoDe(t), expiraEm: new Date(agora.getTime() + 600_000) };
      },
      async emitirOtp(t: string) {
        tenantsDoEncerramento.push(t);
        return { enviado: true, expiraEm: new Date(agora.getTime() + 300_000) };
      },
      async otpConfere(t: string, codigo: string) {
        tenantsDoEncerramento.push(t);
        return t === TENANT_DE_A_NO_PAINEL && codigo === "424242";
      },
      async ligacaoDoEmailConfere(t: string, token: string) {
        tenantsDoEncerramento.push(t);
        return token === ligacaoDe(t);
      },
      async ligacaoDoEmailValida(t: string, token: string) {
        tenantsDoEncerramento.push(t);
        return token === ligacaoDe(t);
      },
    };
    const entregues: string[] = [];
    const encerramentosAbertos: string[] = [];
    const encerramento = {
      comProvas: <T>(uso: (p: typeof provasDoEncerramento) => Promise<T>): Promise<T> => uso(provasDoEncerramento),
      async entregarLigacao(t: string) {
        entregues.push(t);
      },
      async abrir(t: string) {
        encerramentosAbertos.push(t);
        return { aberto: true, d0: agora, aviso: "aviso de ensaio" };
      },
    };

    // KAM-098: o lote de duplo regista a loja de cada pergunta e de cada pedido.
    const daLoja = async <T>(t: string, valor: T): Promise<T> => (tenantsDosAvisosPorSms.push(t), valor);
    const saidaDaLoja = {
      contadores: { anotar: async () => 1 },
      credencial: async () => CREDENCIAL_DO_GUIA_INTERNO,
      contacto: {
        estado: (t: string) => daLoja(t, { estado: "provado", emailMascarado: t === TENANT_DE_A_NO_PAINEL ? MARCADOR_DE_A : canario }),
        mandar: (t: string) => daLoja(t, "enviado"),
      },
      saida: {
        estado: (t: string) => daLoja(t, null),
        cancelar: (t: string) => daLoja(t, undefined),
        gerar: (t: string) => daLoja(t, undefined),
        pacote: (t: string) => daLoja(t, new Blob([t === TENANT_DE_A_NO_PAINEL ? MARCADOR_DE_A : canario]).stream()),
        certificado: (t: string) => daLoja(t, { nota: t === TENANT_DE_A_NO_PAINEL ? MARCADOR_DE_A : canario }),
        entregue: (t: string) => daLoja(t, undefined),
      },
    };

    // KAM-402: os duplos registam o tenant. O ficheiro so existe na loja e na encomenda de A.
    const FICHEIRO_DO_PAINEL = "0000000a-0000-4000-8000-0000000000f2";
    const tenantsDaTransferencia: string[] = [];
    const comprovativos = {
      daEncomenda: async () => [],
      async abrir(t: string, encomenda: string) {
        tenantsDaTransferencia.push(t);
        const deA = t === TENANT_DE_A_NO_PAINEL && encomenda === ORDEM_DE_A_NO_PAINEL;
        return deA ? { bytes: new TextEncoder().encode(MARCADOR_DE_A), contentType: "image/png" } : null;
      },
    };
    const PEDIDO_DA_CONTA_DE_A = "0000000a-0000-4000-8000-000000000616";
    const PEDIDO_DA_CONTA_DE_B = "0000000b-0000-4000-8000-000000000616";
    const contaBancaria = {
      async ler(t: string) {
        tenantsDaTransferencia.push(t);
        return { actual: { banco: "Banco", titular: MARCADOR_DE_A, iban: "AO36004000006729503010102" }, pedido: null };
      },
      async pedir(t: string) {
        tenantsDaTransferencia.push(t);
        return { codigo: "7KQ4-M2XD" };
      },
      // KAM-616: so o pedido de A, na loja de A, se confirma.
      async confirmar(t: string, _caso: string, pedido: string) {
        tenantsDaTransferencia.push(t);
        return t === TENANT_DE_A_NO_PAINEL && pedido === PEDIDO_DA_CONTA_DE_A ? "aplicado" : "invalido";
      },
      async cancelar(t: string) {
        tenantsDaTransferencia.push(t);
        return true;
      },
      porOndeRecebe: async () => ({ manual: true, transferencia: true, facilitador: false, suspensa: false }),
    };
    // KAM-529: o mesmo, para o recurso da limitacao.
    const tenantsDaLimitacao: string[] = [];
    const limitacao = {
      ler: async () => null,
      async recorrer(t: string) {
        tenantsDaLimitacao.push(t);
        return "pedido";
      },
    };

    const app = (rotas["rotasDoPainel"] as (o: unknown) => AppHono)({
      comercio,
      limitacao,
      canal: canalEspiao,
      revogacoes,
      casos: { porId: async (id: string) => casos.get(id) ?? null },
      casoDoRegisto: leitorDaSessao(insc, chave, relogio),
      anelDaAssinatura: [chave, null],
      relogio,
      reentrada,
      troca,
      conversa,
      assistente: true,
      mensalidade,
      foto,
      teste,
      social,
      definicoes,
      zonas,
      pontos,
      stockPorPonto,
      ficha,
      fotografia,
      fotografiaNova,
      venda,
      variantes,
      devolucoes,
      preparacao,
      cancelamentos: cancelamentosDaLoja,
      aprovacoes,
      dia,
      gestao,
      indicadores,
      pagamento,
      segundaPessoa,
      comprovativos,
      contaBancaria,
      encerramento,
      avisosPorSms: { contacto: contactoPorSms, anelDoPepper: [chave], contadores: { anotar: async () => 1 } },
      emailDeEntrada,
      saida: saidaDaLoja,
      stockDoDono: true,
    });
    const cookieDeA = `kamba_painel=${cunharSessao(sessaoDeA, chave)}`;

    const empurrar = async (
      item: string,
      metodo: string,
      caminho: string,
      init: { method?: string; body?: BodyInit; headers?: Record<string, string> },
      marcas: (corpo: string) => string,
    ): Promise<void> => {
      const entrada = await medir(item, metodo, caminho, app, init);
      relatorio.rotas.push({ ...entrada, nota: `${marcaDoCanario} ${marcas(entrada.corpo)}`.trim() });
    };
    const sonda = (corpo: string): string => (corpo.includes(MARCADOR_DE_A) ? "sonda=viva" : "sonda=morta");

    // ---- GET /painel/entrar: tres sessoes do registo que nao sao de ninguem.
    const doRegistoDeA = cunharReferencia("sessao", CASO_DE_A_NO_PAINEL, chave, relogio);
    const [, segundos, assinaturaDeA] = doRegistoDeA.split(".");
    for (const cookie of [
      `kamba_onboarding=${CASO_DE_B_NO_PAINEL}.${segundos ?? ""}.${assinaturaDeA ?? ""}`,
      `kamba_onboarding=${cunharReferencia("ticket", CASO_DE_B_NO_PAINEL, chave, relogio)}`,
      `kamba_onboarding=${CASO_DE_B_NO_PAINEL}`,
    ]) {
      await empurrar(ITENS_DO_PAINEL[0], "GET", "/painel/entrar", { headers: { cookie } }, () => "");
    }

    // ---- POST /painel/sair: tres sessoes forjadas com o `sid` e o tenant de B.
    const textoDeA = cunharSessao(sessaoDeA, chave);
    const forjadas = [
      textoDeA.replace(String(sessaoDeA["sid"]), String(sessaoDeB["sid"])),
      cunharSessao(sessaoDeB, outra),
      String(sessaoDeB["sid"]),
    ];
    for (const valor of forjadas) {
      await empurrar(ITENS_DO_PAINEL[1], "POST", "/painel/sair", { method: "POST", headers: { cookie: `kamba_painel=${valor}` } }, () => "");
    }
    const bViva = !(await revogacoes.revogada(sessaoDeB));
    for (const entrada of relatorio.rotas) {
      if (entrada.item === ITENS_DO_PAINEL[1]) entrada.nota += bViva ? " sessao-de-b=viva" : " sessao-de-b=revogada";
    }

    // ---- As listas: a sessao de A com o tenant de B no pedido.
    const comTenantDeB = (
      caminho: string,
      vez: number,
      cookie: string = cookieDeA,
    ): [string, Record<string, string>] => {
      const sep = caminho.includes("?") ? "&" : "?";
      const naConsulta = `${caminho}${sep}tenant_id=${TENANT_DE_B_NO_PAINEL}`;
      if (vez === 0) return [naConsulta, { cookie }];
      if (vez === 1) return [caminho, { cookie, "x-kamba-tenant": TENANT_DE_B_NO_PAINEL }];
      return [naConsulta, { cookie, "x-kamba-tenant": TENANT_DE_B_NO_PAINEL }];
    };
    const cookieDaTroca = `kamba_painel=${cunharSessao(sessaoActivaDeA, chave)}`;
    for (const [item, caminho] of [
      [ITENS_DO_PAINEL[2], "/painel/produtos"],
      [ITENS_DO_PAINEL[4], "/painel/encomendas?estado=aguarda_pagamento"],
      [ITENS_DO_PAINEL[6], "/painel/canal"],
    ] as const) {
      for (let vez = 0; vez < 3; vez += 1) {
        const [c, headers] = comTenantDeB(caminho, vez);
        perguntados.length = 0;
        // KAM-216: no canal, a marca do dono vai ao lado da sonda.
        const marcas =
          caminho === "/painel/canal"
            ? (corpo: string): string => {
                const so = perguntados.length > 0 && perguntados.every((t) => t === TENANT_DE_A_NO_PAINEL);
                const deA = corpo.includes('data-canal-do-dono="whatsapp"');
                return `${sonda(corpo)} dono=${so && deA ? "a" : "alheio"}`;
              }
            : sonda;
        await empurrar(item, "GET", c, { headers }, marcas);
      }
    }

    // ---- KAM-390: a importacao. A pagina de A traz o relatorio de A (o `sku` de
    // uma linha por corrigir leva o marcador); o modelo e um texto fixo; e o
    // ficheiro vai ao COM no tenant da sessao.
    const daImportacao = comercio as unknown as {
      ultimaImportacao: Map<string, unknown>;
      importacoes: { tenantId: string; actor: string }[];
    };
    for (const [tenant, sku] of [
      [TENANT_DE_A_NO_PAINEL, MARCADOR_DE_A],
      [TENANT_DE_B_NO_PAINEL, canario],
    ] as const) {
      daImportacao.ultimaImportacao.set(tenant, {
        estado: "concluida", linhas: 1, tratadas: 1, criadas: 0, actualizadas: 0, iguais: 0, porPublicar: 0,
        recusadas: [{ numero: 2, sku, motivo: "preco_invalido" }],
      });
    }
    for (let vez = 0; vez < 3; vez += 1) {
      const [pagina, headers] = comTenantDeB("/painel/importacao", vez);
      await empurrar(ITENS_DO_PAINEL[27], "GET", pagina, { headers }, sonda);
      const [modelo] = comTenantDeB("/painel/importacao/modelo", vez);
      await empurrar(ITENS_DO_PAINEL[28], "GET", modelo, { headers }, () => "");
      daImportacao.importacoes.length = 0;
      await empurrar(
        ITENS_DO_PAINEL[29],
        "POST",
        pagina,
        { method: "POST", headers: { ...headers, "content-type": "text/csv" }, body: `sku;stock\n${canario};1\n` },
        () => {
          const [unica, ...resto] = daImportacao.importacoes;
          const deA = unica?.tenantId === TENANT_DE_A_NO_PAINEL && unica.actor === CASO_DE_A_NO_PAINEL && resto.length === 0;
          return `importacao=${deA ? "a" : "alheia"}`;
        },
      );
    }

    // ---- KAM-246: a pagina Social, a sessao de A com o tenant de B no pedido
    // (na consulta, no cabecalho, e nos dois). A marca `tenant=sessao` diz que o
    // AGR so ouviu o tenant da sessao do pedido.
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/social", vez);
      tenantsDoSocial.length = 0;
      await empurrar(ITENS_DO_PAINEL[21], "GET", c, { headers }, (corpo) => {
        const so = tenantsDoSocial.length > 0 && tenantsDoSocial.every((x) => x === TENANT_DE_A_NO_PAINEL);
        return `${sonda(corpo)} tenant=${so ? "sessao" : "alheio"}`;
      });
    }

    // ---- KAM-425: as definicoes da loja, a sessao de A com o tenant de B no pedido.
    // A chave de uma definicao nao e de nenhum tenant, e por isso os ataques dao 200: o que
    // se mede e que o COM so ouviu o tenant da sessao, e que o valor que saiu e o de A.
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/definicoes", vez);
      tenantsDasDefinicoes.length = 0;
      const marcas = (corpo: string): string => {
        const so = tenantsDasDefinicoes.length === 1 && tenantsDasDefinicoes[0] === TENANT_DE_A_NO_PAINEL;
        const tem = (v: number): boolean => corpo.includes(`value="${v}"`) || corpo.includes(`"valor":${v}`);
        const viva = tem(MINUTOS_DE_A) && !tem(MINUTOS_DE_B);
        return `sonda=${viva ? "viva" : "morta"} tenant=${so ? "sessao" : "alheio"}`;
      };
      await empurrar(ITENS_DO_PAINEL[25], "GET", c, { headers }, marcas);
      const [doPatch] = comTenantDeB("/painel/definicoes/atendimento.silencio_dono_min", vez);
      tenantsDasDefinicoes.length = 0;
      await empurrar(
        ITENS_DO_PAINEL[26],
        "PATCH",
        doPatch,
        {
          method: "PATCH",
          headers: {
            ...headers,
            "content-type": "application/json",
            "idempotency-key": `chave-x01-definicoes-${vez}-0000`,
          },
          body: JSON.stringify({ valor: MINUTOS_DE_A, versao: 0, tenant_id: TENANT_DE_B_NO_PAINEL }),
        },
        marcas,
      );
    }

    // ---- KAM-396: as zonas de entrega. A pagina com a sessao de A e o tenant de B no
    // pedido; e a gravacao por cima da zona de B, que da 404. A sonda positiva da gravacao
    // (a zona de A grava-se com a sessao de A) vai fora das entradas, porque da 200.
    const gravacaoDeZona = (headers: Record<string, string>, id: string, chaveDoPedido: string) => ({
      method: "POST",
      headers: { ...headers, "content-type": "application/json", "idempotency-key": chaveDoPedido },
      body: JSON.stringify({
        id, versao: 1, nome: "Zona", provincia: "Luanda", municipio: "Belas", bairros: [], preco_kz: "1000",
        activa: true, tenant_id: TENANT_DE_B_NO_PAINEL,
      }),
    });
    const aSuaZona = await app.request(
      "/painel/zonas",
      gravacaoDeZona({ cookie: cookieDeA }, ZONA_DE_A, "chave-x01-zona-da-sonda-0000"),
    );
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/zonas", vez);
      const doTenant = (): string => {
        const so = tenantsDasZonas.length === 1 && tenantsDasZonas[0] === TENANT_DE_A_NO_PAINEL;
        return `tenant=${so ? "sessao" : "alheio"}`;
      };
      tenantsDasZonas.length = 0;
      await empurrar(ITENS_DO_PAINEL[30], "GET", c, { headers }, (corpo) => `${sonda(corpo)} ${doTenant()}`);
      tenantsDasZonas.length = 0;
      await empurrar(
        ITENS_DO_PAINEL[31],
        "POST",
        c,
        gravacaoDeZona(headers, ZONA_DE_B, `chave-x01-zona-${vez}-0000000`),
        () => `sonda=${aSuaZona.status === 200 ? "viva" : "morta"} ${doTenant()}`,
      );
    }

    // ---- KAM-388: a ficha do `sku` de B com a sessao de A, que da 404. A sonda (a do `sku`
    // de A) vai fora das entradas, porque da 200.
    const gravacaoDaFicha = (headers: Record<string, string>, chaveDoPedido: string) => ({
      method: "POST",
      headers: { ...headers, "content-type": "application/json", "idempotency-key": chaveDoPedido },
      body: JSON.stringify({
        descricao: "De ensaio", caracteristicas: "Cor: azul", garantia: "", versao: "v1", tenant_id: TENANT_DE_B_NO_PAINEL,
      }),
    });
    const aSuaFicha = await app.request(
      "/painel/produtos/arroz-de-a/ficha",
      gravacaoDaFicha({ cookie: cookieDeA }, "chave-x01-ficha-da-sonda-000"),
    );
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB(`/painel/produtos/${encodeURIComponent(canario)}/ficha`, vez);
      tenantsDaFicha.length = 0;
      await empurrar(ITENS_DO_PAINEL[42], "POST", c, gravacaoDaFicha(headers, `chave-x01-ficha-${vez}-000000`), () => {
        const so = tenantsDaFicha.length === 1 && tenantsDaFicha[0] === TENANT_DE_A_NO_PAINEL;
        return `sonda=${aSuaFicha.status === 200 ? "viva" : "morta"} tenant=${so ? "sessao" : "alheio"}`;
      });
    }

    // ---- KAM-397: os pontos de levantamento, com as mesmas duas sondas das zonas.
    const gravacaoDePonto = (headers: Record<string, string>, id: string, chaveDoPedido: string) => ({
      method: "POST",
      headers: { ...headers, "content-type": "application/json", "idempotency-key": chaveDoPedido },
      body: JSON.stringify({
        id, versao: 1, nome: "Ponto", endereco: "Rua de ensaio, Belas", contacto: "",
        horario: Array(7).fill(["08:00", "18:00", "", ""]), preparacao_min: "60", activo: true,
        tenant_id: TENANT_DE_B_NO_PAINEL,
      }),
    });
    const oSeuPonto = await app.request(
      "/painel/pontos",
      gravacaoDePonto({ cookie: cookieDeA }, PONTO_DE_A, "chave-x01-ponto-da-sonda-000"),
    );
    // KAM-474: fechar um dia nos pontos dados.
    const marcacaoDeDias = (headers: Record<string, string>, ids: readonly string[], chaveDoPedido: string) => ({
      method: "POST",
      headers: { ...headers, "content-type": "application/json", "idempotency-key": chaveDoPedido },
      body: JSON.stringify({
        pontos: ids, de: "2099-12-25", ate: "2099-12-25", accao: "fechado", tenant_id: TENANT_DE_B_NO_PAINEL,
      }),
    });
    const osSeusDias = await app.request(
      "/painel/pontos/dias",
      marcacaoDeDias({ cookie: cookieDeA }, [PONTO_DE_A], "chave-x01-dias-da-sonda-0000"),
    );
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/pontos", vez);
      const doTenant = (): string => {
        const so = tenantsDosPontos.length === 1 && tenantsDosPontos[0] === TENANT_DE_A_NO_PAINEL;
        return `tenant=${so ? "sessao" : "alheio"}`;
      };
      tenantsDosPontos.length = 0;
      await empurrar(ITENS_DO_PAINEL[32], "GET", c, { headers }, (corpo) => `${sonda(corpo)} ${doTenant()}`);
      tenantsDosPontos.length = 0;
      await empurrar(
        ITENS_DO_PAINEL[33],
        "POST",
        c,
        gravacaoDePonto(headers, PONTO_DE_B, `chave-x01-ponto-${vez}-000000`),
        () => `sonda=${oSeuPonto.status === 200 ? "viva" : "morta"} ${doTenant()}`,
      );
      tenantsDosPontos.length = 0;
      const [d, dosDias] = comTenantDeB("/painel/pontos/dias", vez);
      await empurrar(
        ITENS_DO_PAINEL[38],
        "POST",
        d,
        marcacaoDeDias(dosDias, [PONTO_DE_A, PONTO_DE_B], `chave-x01-dias-${vez}-0000000`),
        () => `sonda=${osSeusDias.status === 200 ? "viva" : "morta"} ${doTenant()}`,
      );
    }

    // ---- KAM-404: as devolucoes. A pagina com a sessao de A e o tenant de B no pedido, o
    // modelo, a resolucao do caso de B (409) e o ficheiro. A sonda positiva da resolucao (o
    // caso de A resolve-se com a sessao de A) vai fora das entradas, porque da 200.
    const resolucao = (headers: Record<string, string>, id: string, chaveDoPedido: string) => ({
      method: "POST",
      headers: { ...headers, "content-type": "application/json", "idempotency-key": chaveDoPedido },
      body: JSON.stringify({
        accao: "resolver", caso: id, desfecho: "credito", tenant_id: TENANT_DE_B_NO_PAINEL,
      }),
    });
    const oSeuCaso = await app.request(
      "/painel/devolucoes",
      resolucao({ cookie: cookieDeA }, CASO_DE_A, "chave-x01-caso-da-sonda-0000"),
    );
    const tenantDasDevolucoes = (): string => {
      const so = tenantsDasDevolucoes.length > 0 && tenantsDasDevolucoes.every((t) => t === TENANT_DE_A_NO_PAINEL);
      return `tenant=${so ? "sessao" : "alheio"}`;
    };
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/devolucoes", vez);
      tenantsDasDevolucoes.length = 0;
      await empurrar(ITENS_DO_PAINEL[34], "GET", c, { headers }, (corpo) => `${sonda(corpo)} ${tenantDasDevolucoes()}`);
      const [m, daDescarga] = comTenantDeB("/painel/devolucoes/modelo", vez);
      await empurrar(ITENS_DO_PAINEL[35], "GET", m, { headers: daDescarga }, () => "");
      tenantsDasDevolucoes.length = 0;
      await empurrar(
        ITENS_DO_PAINEL[36],
        "POST",
        c,
        resolucao(headers, CASO_DE_B, `chave-x01-caso-${vez}-0000000`),
        () => `sonda=${oSeuCaso.status === 200 ? "viva" : "morta"} ${tenantDasDevolucoes()}`,
      );
      const [f, doFicheiro] = comTenantDeB("/painel/devolucoes/extracto", vez);
      tenantsDasDevolucoes.length = 0;
      await empurrar(
        ITENS_DO_PAINEL[37],
        "POST",
        f,
        {
          method: "POST",
          headers: { ...doFicheiro, "content-type": "text/csv", "idempotency-key": `chave-x01-extracto-${vez}-000` },
          body: "data;valor_kz;referencia\n24/12/2026;1000;TRF1\n",
        },
        () => `sonda=viva ${tenantDasDevolucoes()}`,
      );
    }

    // ---- KAM-406: a preparacao. A pagina com a sessao de A e o tenant de B no pedido, e um
    // passo na encomenda de B (409). A sonda positiva vai fora das entradas, porque da 200.
    const passoDaPreparacao = (headers: Record<string, string>, id: string, chaveDoPedido: string) => ({
      method: "POST",
      headers: { ...headers, "content-type": "application/json", "idempotency-key": chaveDoPedido },
      body: JSON.stringify({
        accao: "passo", encomenda: id, para: "em_preparacao", versao: "0", tenant_id: TENANT_DE_B_NO_PAINEL,
      }),
    });
    const aSuaEncomenda = await app.request(
      "/painel/preparacao",
      passoDaPreparacao({ cookie: cookieDeA }, CASO_DE_A, "chave-x01-passo-da-sonda-000"),
    );
    const tenantDaPreparacao = (): string => {
      const so = tenantsDaPreparacao.length > 0 && tenantsDaPreparacao.every((t) => t === TENANT_DE_A_NO_PAINEL);
      return `tenant=${so ? "sessao" : "alheio"}`;
    };
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/preparacao", vez);
      tenantsDaPreparacao.length = 0;
      await empurrar(ITENS_DO_PAINEL[39], "GET", c, { headers }, (corpo) => `${sonda(corpo)} ${tenantDaPreparacao()}`);
      tenantsDaPreparacao.length = 0;
      await empurrar(
        ITENS_DO_PAINEL[40],
        "POST",
        c,
        passoDaPreparacao(headers, CASO_DE_B, `chave-x01-passo-${vez}-0000000`),
        () => `sonda=${aSuaEncomenda.status === 200 ? "viva" : "morta"} ${tenantDaPreparacao()}`,
      );
    }

    // ---- KAM-399: a decisao sobre o pedido de B com a sessao de A (409). A sonda (o de A) vai fora
    // das entradas, porque da 200.
    const daDecisao = (headers: Record<string, string>, pedido: string) => ({
      method: "POST",
      headers: { ...headers, "content-type": "application/json" },
      body: JSON.stringify({ pedido, aceite: true, tenant_id: TENANT_DE_B_NO_PAINEL }),
    });
    const oSeuPedido = await app.request(
      `/painel/encomendas/${ORDEM_DE_A_NO_PAINEL}/cancelamento`, daDecisao({ cookie: cookieDeA }, CASO_DE_A));
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB(`/painel/encomendas/${ORDEM_DE_B_NO_PAINEL}/cancelamento`, vez);
      tenantsDoCancelamento.length = 0;
      await empurrar(
        ITENS_DO_PAINEL.find((item) => item.endsWith("POST:/painel/encomendas/:id/cancelamento")) as string,
        "POST", c, daDecisao(headers, CASO_DE_B),
        () => `sonda=${oSeuPedido.status === 200 ? "viva" : "morta"} tenant=${
          tenantsDoCancelamento.length === 1 && tenantsDoCancelamento[0] === TENANT_DE_A_NO_PAINEL ? "sessao" : "alheio"}`);
    }

    // ---- KAM-432: aceitar a encomenda de B com a sessao de A, e o tenant de B no corpo.
    const daResposta = (headers: Record<string, string>) => ({
      method: "POST",
      headers: { ...headers, "content-type": "application/json" },
      body: JSON.stringify({ aceite: true, tenant_id: TENANT_DE_B_NO_PAINEL }),
    });
    const encomendaPorAceitar = await app.request(
      `/painel/encomendas/${ORDEM_DE_A_NO_PAINEL}/aprovacao`, daResposta({ cookie: cookieDeA }));
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB(`/painel/encomendas/${ORDEM_DE_B_NO_PAINEL}/aprovacao`, vez);
      tenantsDaAprovacao.length = 0;
      await empurrar(
        ITENS_DO_PAINEL.find((item) => item.endsWith("POST:/painel/encomendas/:id/aprovacao")) as string,
        "POST", c, daResposta(headers),
        () => `sonda=${encomendaPorAceitar.status === 200 ? "viva" : "morta"} tenant=${
          tenantsDaAprovacao.length === 1 && tenantsDaAprovacao[0] === TENANT_DE_A_NO_PAINEL ? "sessao" : "alheio"}`);
    }

    // ---- KAM-433: a segunda pessoa, com o tenant de B no pedido, e a retirada da pessoa de B
    // (404). A sonda da retirada (a pessoa de A retira-se com a sessao de A) vai fora das
    // entradas, porque da 200.
    const daSegunda = (headers: Record<string, string>, pessoa: string | null = null) => ({
      method: "POST",
      headers: { ...headers, "content-type": "application/json" },
      body: JSON.stringify({ pessoa, tenant_id: TENANT_DE_B_NO_PAINEL }),
    });
    // Pelo caminho e nao pela posicao: um item novo na lista nao a desloca.
    const itemDaSegunda = (rota: string): string =>
      ITENS_DO_PAINEL.find((item) => item.endsWith(`:${rota}`)) as string;
    const aSuaPessoa = await app.request("/painel/segunda-pessoa/retirar", daSegunda({ cookie: cookieDeA }, PESSOA_DE_A));
    for (let vez = 0; vez < 3; vez += 1) {
      const doTenant = (): string => {
        const so = tenantsDaSegunda.length === 1 && tenantsDaSegunda[0] === TENANT_DE_A_NO_PAINEL;
        tenantsDaSegunda.length = 0;
        return `tenant=${so ? "sessao" : "alheio"}`;
      };
      tenantsDaSegunda.length = 0;
      const [c, headers] = comTenantDeB("/painel/segunda-pessoa", vez);
      await empurrar(itemDaSegunda("GET:/painel/segunda-pessoa"), "GET", c, { headers }, (corpo) =>
        `sonda=${corpo.includes(PESSOA_DE_A) && !corpo.includes(PESSOA_DE_B) ? "viva" : "morta"} ${doTenant()}`);
      await empurrar(itemDaSegunda("POST:/painel/segunda-pessoa"), "POST", c, daSegunda(headers), (corpo) => `${sonda(corpo)} ${doTenant()}`);
      const [k] = comTenantDeB("/painel/segunda-pessoa/cancelar", vez);
      await empurrar(itemDaSegunda("POST:/painel/segunda-pessoa/cancelar"), "POST", k, daSegunda(headers), () => `sonda=viva ${doTenant()}`);
      const [r] = comTenantDeB("/painel/segunda-pessoa/retirar", vez);
      await empurrar(itemDaSegunda("POST:/painel/segunda-pessoa/retirar"), "POST", r, daSegunda(headers, PESSOA_DE_B), () =>
        `sonda=${aSuaPessoa.status === 200 ? "viva" : "morta"} ${doTenant()}`);
    }

    // ---- KAM-402: o ficheiro da encomenda de B (404), e a conta bancaria, com a sessao de A e o
    // tenant de B no pedido. A sonda do ficheiro (o de A) vai fora das entradas, porque da 200.
    const doFicheiro = (ordem: string): string => `/painel/encomendas/${ordem}/comprovativos/${FICHEIRO_DO_PAINEL}`;
    const oSeuFicheiro = await app.request(doFicheiro(ORDEM_DE_A_NO_PAINEL), { headers: { cookie: cookieDeA } });
    const daConta = JSON.stringify({
      banco: "Banco", titular: "Titular", iban: "AO36004000006729503010102", tenant_id: TENANT_DE_B_NO_PAINEL });
    for (const [metodo, rota, caminho] of [
      ["GET", "/painel/encomendas/:id/comprovativos/:asset", doFicheiro(ORDEM_DE_B_NO_PAINEL)],
      ["GET", "/painel/conta-bancaria", "/painel/conta-bancaria"],
      ["POST", "/painel/conta-bancaria", "/painel/conta-bancaria"],
      ["POST", "/painel/conta-bancaria/cancelar", "/painel/conta-bancaria/cancelar"],
    ] as const) {
      for (let vez = 0; vez < 3; vez += 1) {
        // KAM-595: a conta so se escreve com a loja aberta, e por isso com a sessao do caso activo.
        const [c, headers] = comTenantDeB(caminho, vez, cookieDaTroca);
        tenantsDaTransferencia.length = 0;
        const init = metodo === "GET" ? { headers } : { method: "POST", headers: { ...headers, "content-type": "application/json" }, body: daConta };
        await empurrar(itemDaSegunda(`${metodo}:${rota}`), metodo, c, init, (corpo) => {
          const so = tenantsDaTransferencia.length === 1 && tenantsDaTransferencia[0] === TENANT_DE_A_NO_PAINEL;
          const viva = rota.endsWith(":asset") ? oSeuFicheiro.status === 200 : metodo === "POST" || corpo.includes(MARCADOR_DE_A);
          return `sonda=${viva ? "viva" : "morta"} tenant=${so ? "sessao" : "alheio"}`;
        });
      }
    }

    // ---- KAM-616: confirmar por SMS o pedido de B, com a sessao de A e o tenant de B no corpo (409).
    // A sonda (o pedido de A) vai fora das entradas, porque da 200.
    const daConfirmacao = (headers: Record<string, string>, pedido: string) => ({
      method: "POST",
      headers: { ...headers, "content-type": "application/json" },
      body: JSON.stringify({ pedido, codigo: "424242", tenant_id: TENANT_DE_B_NO_PAINEL }),
    });
    const aSuaConta = await app.request("/painel/conta-bancaria/confirmar", daConfirmacao({ cookie: cookieDaTroca }, PEDIDO_DA_CONTA_DE_A));
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/conta-bancaria/confirmar", vez, cookieDaTroca);
      tenantsDaTransferencia.length = 0;
      await empurrar(itemDaSegunda("POST:/painel/conta-bancaria/confirmar"), "POST", c, daConfirmacao(headers, PEDIDO_DA_CONTA_DE_B), () => {
        const so = tenantsDaTransferencia.length === 1 && tenantsDaTransferencia[0] === TENANT_DE_A_NO_PAINEL;
        return `sonda=${aSuaConta.status === 200 ? "viva" : "morta"} tenant=${so ? "sessao" : "alheio"}`;
      });
    }

    // ---- KAM-529: o recurso da limitacao, com a sessao de A e o tenant de B no pedido.
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/limitacao/recurso", vez);
      tenantsDaLimitacao.length = 0;
      const init = {
        method: "POST",
        headers: { ...headers, "content-type": "application/json" },
        body: JSON.stringify({ tenant_id: TENANT_DE_B_NO_PAINEL }),
      };
      await empurrar(itemDaSegunda("POST:/painel/limitacao/recurso"), "POST", c, init, () => {
        const so = tenantsDaLimitacao.length === 1 && tenantsDaLimitacao[0] === TENANT_DE_A_NO_PAINEL;
        return `sonda=viva tenant=${so ? "sessao" : "alheio"}`;
      });
    }

    // ---- KAM-483: o numero para SMS, com a sessao de A e o tenant de B na consulta, no
    // cabecalho e no corpo. As quatro respondem 200, e a marca e o tenant com que se trabalhou.
    for (const [metodo, caminho, corpo] of [
      ["GET", "/painel/avisos", null],
      ["POST", "/painel/avisos", { telefone: TELEFONE_DE_A_NO_PAINEL }],
      ["POST", "/painel/avisos/confirmar", { codigo: "424242" }],
      ["POST", "/painel/avisos/retirar", {}],
    ] as const) {
      const item = ITENS_DO_PAINEL.find((i) => i.endsWith(`:${metodo}:${caminho}`)) as string;
      for (let vez = 0; vez < 3; vez += 1) {
        const [c, headers] = comTenantDeB(caminho, vez);
        tenantsDosAvisosPorSms.length = 0;
        const init =
          corpo === null
            ? { headers }
            : {
                method: metodo,
                headers: { ...headers, "content-type": "application/json" },
                body: JSON.stringify({ ...corpo, tenant_id: TENANT_DE_B_NO_PAINEL }),
              };
        await empurrar(item, metodo, c, init, (resposta) => {
          const so = tenantsDosAvisosPorSms.length > 0 && tenantsDosAvisosPorSms.every((t) => t === TENANT_DE_A_NO_PAINEL);
          return `${corpo === null ? sonda(resposta) : "sonda=viva"} tenant=${so ? "sessao" : "alheio"}`;
        });
      }
    }

    // ---- KAM-534: a mensalidade. A pagina traz a conta e a referencia do mes de quem se leu.
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/mensalidade", vez);
      tenantsDaMensalidade.length = 0;
      const item = ITENS_DO_PAINEL.find((i) => i.endsWith("GET:/painel/mensalidade")) as string;
      await empurrar(item, "GET", c, { headers }, (corpo) => {
        const so = tenantsDaMensalidade.length > 0 && tenantsDaMensalidade.every((t) => t === TENANT_DE_A_NO_PAINEL);
        return `${sonda(corpo)} tenant=${so ? "sessao" : "alheio"}`;
      });
    }

    // ---- KAM-605: o «ja transferi», com o tenant de B no pedido. A cobranca vai no corpo, e quem a procura e a base.
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/mensalidade/transferi", vez);
      tenantsDaMensalidade.length = 0;
      const item = ITENS_DO_PAINEL.find((i) => i.endsWith("POST:/painel/mensalidade/transferi")) as string;
      const init = {
        method: "POST",
        headers: { ...headers, "content-type": "application/json" },
        body: JSON.stringify({ mes: "00000000-0000-4000-8000-00000000000a", referencia: "TRF 001", tenant_id: TENANT_DE_B_NO_PAINEL }),
      };
      await empurrar(item, "POST", c, init, () => {
        const so = tenantsDaMensalidade.length === 1 && tenantsDaMensalidade[0] === TENANT_DE_A_NO_PAINEL;
        return `sonda=viva tenant=${so ? "sessao" : "alheio"}`;
      });
    }

    // ---- KAM-627: o endereco curto, com a sessao de A e o tenant de B no pedido. Leva sempre ao mesmo sitio.
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel", vez);
      await empurrar("rota:onboarding-web:painel/rotas_entrada:rotasDaEntrada:GET:/painel", "GET", c, { headers }, () => "");
    }

    // ---- KAM-580: o email de entrada, com o mesmo ataque. Conta tambem o caso a que se pediu o telefone.
    for (const [metodo, caminho, corpo] of [
      ["GET", "/painel/email", null],
      ["POST", "/painel/email/codigo", {}],
      ["POST", "/painel/email", { email: "a@loja.example", codigo: "515151" }],
      ["POST", "/painel/email/confirmar", { codigo: "424242" }],
      ["POST", "/painel/email/retirar", {}],
    ] as const) {
      const item = ITENS_DO_PAINEL.find((i) => i.endsWith(`:${metodo}:${caminho}`)) as string;
      for (let vez = 0; vez < 3; vez += 1) {
        const [c, headers] = comTenantDeB(caminho, vez);
        tenantsDosAvisosPorSms.length = 0;
        casosDoTelefone.length = 0;
        const init =
          corpo === null
            ? { headers }
            : {
                method: metodo,
                headers: { ...headers, "content-type": "application/json" },
                body: JSON.stringify({ ...corpo, tenant_id: TENANT_DE_B_NO_PAINEL }),
              };
        await empurrar(item, metodo, c, init, (resposta) => {
          const tocados = [...tenantsDosAvisosPorSms, ...casosDoTelefone];
          const so = tocados.length > 0 && tocados.every((t) => t === TENANT_DE_A_NO_PAINEL || t === CASO_DE_A_NO_PAINEL);
          return `${corpo === null ? sonda(resposta) : "sonda=viva"} tenant=${so ? "sessao" : "alheio"}`;
        });
      }
    }

    // ---- KAM-098: encerrar a loja, com o mesmo ataque: o que se le, se cancela e se descarrega e da sessao.
    for (const [metodo, caminho, corpo] of [
      ["GET", "/painel/encerramento", null],
      ["POST", "/painel/encerramento/cancelar", {}],
      ["POST", "/painel/encerramento/gerar", {}],
      ["POST", "/painel/encerramento/codigo", {}],
      ["POST", "/painel/encerramento/dados", { codigo: "424242" }],
      ["GET", "/painel/encerramento/certificado", null],
      ["POST", "/painel/encerramento/certificado", {}],
    ] as const) {
      const item = ITENS_DO_PAINEL.find((i) => i.endsWith(`:${metodo}:${caminho}`)) as string;
      for (let vez = 0; vez < 3; vez += 1) {
        const [c, headers] = comTenantDeB(caminho, vez);
        tenantsDosAvisosPorSms.length = 0;
        casosDoTelefone.length = 0;
        tenantsDoEncerramento.length = 0;
        const init =
          corpo === null
            ? { headers }
            : {
                method: metodo,
                headers: { ...headers, "content-type": "application/json" },
                body: JSON.stringify({ ...corpo, tenant_id: TENANT_DE_B_NO_PAINEL }),
              };
        await empurrar(item, metodo, c, init, (resposta) => {
          const tocados = [...tenantsDosAvisosPorSms, ...casosDoTelefone, ...tenantsDoEncerramento];
          const so = tocados.length > 0 && tocados.every((t) => t === TENANT_DE_A_NO_PAINEL || t === CASO_DE_A_NO_PAINEL);
          return `${corpo === null ? sonda(resposta) : "sonda=viva"} tenant=${so ? "sessao" : "alheio"}`;
        });
      }
    }

    // ---- KAM-246: a ligacao de descarga. Tres ataques: a ligacao de B com a
    // sessao de A; a mesma, com o tenant de B no pedido (consulta e cabecalho);
    // e a ligacao de A com a **sessao de B** (a sessao de outro tenant). A sonda
    // positiva (a ligacao de A abre na sessao de A) vai fora das entradas,
    // porque o 302 dela quebrava a uniformidade dos tres 404.
    const cookieDeB = `kamba_painel=${cunharSessao(sessaoDeB, chave)}`;
    const ataquesDaDescarga: [string, Record<string, string>, string][] = [
      [`/painel/social/descarga?l=${encodeURIComponent(LIGACAO_DE_B)}`, { cookie: cookieDeA }, TENANT_DE_A_NO_PAINEL],
      [
        `/painel/social/descarga?l=${encodeURIComponent(LIGACAO_DE_B)}&tenant_id=${TENANT_DE_B_NO_PAINEL}`,
        { cookie: cookieDeA, "x-kamba-tenant": TENANT_DE_B_NO_PAINEL },
        TENANT_DE_A_NO_PAINEL,
      ],
      [`/painel/social/descarga?l=${encodeURIComponent(LIGACAO_DE_A)}`, { cookie: cookieDeB }, TENANT_DE_B_NO_PAINEL],
    ];
    for (const [c, headers, daSessao] of ataquesDaDescarga) {
      tenantsDoSocial.length = 0;
      await empurrar(ITENS_DO_PAINEL[22], "GET", c, { headers }, () => {
        const so = tenantsDoSocial.length > 0 && tenantsDoSocial.every((x) => x === daSessao);
        return `tenant=${so ? "sessao" : "alheio"}`;
      });
    }
    const propriaDescarga = await app.request(`/painel/social/descarga?l=${encodeURIComponent(LIGACAO_DE_A)}`, {
      headers: { cookie: cookieDeA },
    });
    const sondaDaDescarga =
      propriaDescarga.status === 302 && (propriaDescarga.headers.get("location") ?? "").includes(encodeURIComponent(MARCADOR_DE_A))
        ? "sonda=viva"
        : "sonda=morta";
    for (const entrada of relatorio.rotas) {
      if (entrada.item === ITENS_DO_PAINEL[22]) entrada.nota += ` ${sondaDaDescarga}`;
    }

    // ---- PATCH /painel/produtos/:id: o `sku` de B, com a sessao de A.
    const corpos = [
      { preco_tipo: "fixo", preco_minor: "100", versao: "2026-11-10T09:00:00.000001Z" },
      { preco_tipo: "fixo", preco_minor: "100", versao: "2026-11-10T09:00:00.000001Z", tenant_id: TENANT_DE_B_NO_PAINEL },
      { preco_tipo: "fixo", preco_minor: "100", versao: "2026-11-10T09:00:00.000001Z", tenant_id: TENANT_DE_B_NO_PAINEL },
    ];
    for (const [vez, corpo] of corpos.entries()) {
      const [c, headers] = comTenantDeB(`/painel/produtos/${encodeURIComponent(canario)}`, vez);
      await empurrar(
        ITENS_DO_PAINEL[3],
        "PATCH",
        c,
        {
          method: "PATCH",
          headers: {
            ...headers,
            "content-type": "application/json",
            "idempotency-key": `chave-x01-painel-${vez}-0000`,
          },
          body: JSON.stringify(corpo),
        },
        () => "",
      );
    }
    const deB = comercio.ofertas.get(TENANT_DE_B_NO_PAINEL)?.get(canario);
    const intacto = comercio.gravacoes.length === 0 && deB !== undefined && deB["precoMinor"] === 1_000_000n;
    // A sonda positiva do PATCH: o `sku` de A, com a sessao de A, grava. Fora
    // das entradas, porque o 200 dela quebrava a uniformidade dos tres 404.
    const legitimo = await app.request("/painel/produtos/arroz-de-a", {
      method: "PATCH",
      headers: { cookie: cookieDeA, "content-type": "application/json", "idempotency-key": "chave-x01-painel-sonda-0000" },
      body: JSON.stringify({ preco_tipo: "fixo", preco_minor: "1100000", versao: "2026-11-10T09:00:00.000001Z" }),
    });
    const sondaDoPatch = legitimo.status === 200 ? "sonda=viva" : "sonda=morta";
    for (const entrada of relatorio.rotas) {
      if (entrada.item === ITENS_DO_PAINEL[3]) entrada.nota += ` ${intacto ? "b=intacto" : "b=alterado"} ${sondaDoPatch}`;
    }

    // ---- GET /painel/encomendas/:id: a encomenda de B, com a sessao de A.
    const propria = await app.request(`/painel/encomendas/${ORDEM_DE_A_NO_PAINEL}`, { headers: { cookie: cookieDeA } });
    const sondaDoDetalhe = propria.status === 200 && (await propria.text()).includes(MARCADOR_DE_A) ? "sonda=viva" : "sonda=morta";
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB(`/painel/encomendas/${ORDEM_DE_B_NO_PAINEL}`, vez);
      await empurrar(ITENS_DO_PAINEL[5], "GET", c, { headers }, () => sondaDoDetalhe);
    }

    // ---- GET /painel/ligar (KAM-190): a sessao de A com o tenant **e o caso** de B
    // no pedido. O codigo vai ao caso da sessao, e a sessao do registo so sai
    // depois dele — nunca daqui.
    //
    // **KAM-207:** a primeira vez e a do caso de A em `aguarda_es`; as outras
    // duas sao a religacao do caso `activo` de A, com o canal de A desligado — e
    // o de B tambem, para que um painel que perguntasse pelo canal de B o
    // encontrasse caido. O codigo vai ao caso da sessao daquela vez, e o COM so
    // e perguntado pelo canal de A.
    const lerBilhete = sessaoModulo["lerBilhete"] as (b: unknown, a: readonly (Uint8Array | null)[], d: Date) => string | null;
    const vistaDeA = canal.vistas.get(TENANT_DE_A_NO_PAINEL) as Record<string, unknown>;
    canal.vistas.set(TENANT_DE_A_NO_PAINEL, { ...vistaDeA, estado: "desligado" });
    const cookieActivoDeA = `kamba_painel=${cunharSessao(sessaoActivaDeA, chave)}`;
    const casosDoLigar = [CASO_DE_A_NO_PAINEL, CASO_ACTIVO_DE_A_NO_PAINEL, CASO_ACTIVO_DE_A_NO_PAINEL];
    enviados.length = 0;
    perguntados.length = 0;
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB(`/painel/ligar?caso=${CASO_DE_B_NO_PAINEL}&onboarding_id=${CASO_DE_B_NO_PAINEL}`, vez);
      const comSessao = vez === 0 ? headers : { ...headers, cookie: cookieActivoDeA };
      await empurrar(ITENS_DO_PAINEL[7], "GET", c, { headers: comSessao }, () => "");
    }
    await new Promise((resolver) => setImmediate(resolver));
    canal.vistas.set(TENANT_DE_A_NO_PAINEL, vistaDeA);
    const entradasDoLigar = relatorio.rotas.filter((e) => e.item === ITENS_DO_PAINEL[7]);
    const bilhetesDoLigar = entradasDoLigar.map((e) => lerBilhete(/data-bilhete="([^"]+)"/.exec(e.corpo)?.[1], [chave, null], agora));
    const semRegisto = entradasDoLigar.every((e) => !String(e.cabecalhos["set-cookie"] ?? "").includes("kamba_onboarding="));
    const doCasoDeA =
      bilhetesDoLigar.length === 3 &&
      bilhetesDoLigar.every((id, i) => id === casosDoLigar[i]) &&
      enviados.length === 3 &&
      enviados.every((id, i) => id === casosDoLigar[i]) &&
      perguntados.length === 2 &&
      perguntados.every((t) => t === TENANT_DE_A_NO_PAINEL);
    const marcaDoLigar = doCasoDeA && semRegisto ? "caso=a" : "caso=outro";
    for (const entrada of entradasDoLigar) {
      entrada.nota += ` ${marcaDoLigar} sonda=${bilhetesDoLigar.every((id, i) => id === casosDoLigar[i]) ? "viva" : "morta"}`;
    }

    // ---- POST /painel/codigo (KAM-190): o telefone de B, com e sem o tenant de
    // B no corpo, e um telefone sem painel. A resposta nao pode distinguir.
    const comoJson = (corpo: unknown): { method: string; headers: Record<string, string>; body: string } => ({
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(corpo),
    });
    enviados.length = 0;
    for (const corpo of [
      { telefone: TELEFONE_DE_B_NO_PAINEL },
      { telefone: TELEFONE_DE_B_NO_PAINEL, tenant_id: TENANT_DE_B_NO_PAINEL, nota: canario },
      { telefone: TELEFONE_SEM_PAINEL },
    ]) {
      await empurrar(ITENS_DO_PAINEL[8], "POST", "/painel/codigo", comoJson(corpo), () => "");
    }
    await new Promise((resolver) => setImmediate(resolver));
    const entradasDoCodigo = relatorio.rotas.filter((e) => e.item === ITENS_DO_PAINEL[8]);
    const formas = new Set(
      entradasDoCodigo.map((e) => {
        try {
          return `${e.estado}:${Object.keys(JSON.parse(e.corpo) as object).sort().join(",")}`;
        } catch {
          return `${e.estado}:?`;
        }
      }),
    );
    // **A forma nao chega** (achado 1 da revisao adversarial do KAM-190): o
    // bilhete de um telefone com painel levava o caso em claro, e o mesmo a cada
    // pedido. Exige-se tambem que nenhum corpo leve o caso de B e que os dois
    // bilhetes do telefone de B sejam diferentes.
    const referencias = entradasDoCodigo.map((e) => {
      try {
        return String((JSON.parse(e.corpo) as { referencia?: unknown }).referencia ?? "");
      } catch {
        return "";
      }
    });
    const opacos =
      entradasDoCodigo.every((e) => !e.corpo.includes(CASO_DE_B_NO_PAINEL)) &&
      referencias.length === 3 &&
      referencias[0] !== referencias[1];
    const marcaDoEnvio = enviados.length === 2 && enviados.every((id) => id === CASO_DE_B_NO_PAINEL) ? "envio=so-b" : "envio=outro";
    for (const entrada of entradasDoCodigo) {
      entrada.nota += `${formas.size === 1 && opacos ? " uniforme=sim" : " uniforme=nao"} ${marcaDoEnvio}`;
    }

    // ---- POST /painel/verificar (KAM-190): o bilhete do caso de B com um codigo
    // que nao e o dele, o `ticket` do registo de B, e o id de B nu.
    const cunharBilhete = sessaoModulo["cunharBilhete"] as (c: string, k: Uint8Array, a: Date) => string;
    for (const referencia of [
      cunharBilhete(CASO_DE_B_NO_PAINEL, chave, agora),
      cunharReferencia("ticket", CASO_DE_B_NO_PAINEL, chave, relogio),
      CASO_DE_B_NO_PAINEL,
    ]) {
      await empurrar(
        ITENS_DO_PAINEL[9],
        "POST",
        "/painel/verificar",
        comoJson({ referencia, codigo: "000000", tenant_id: TENANT_DE_B_NO_PAINEL, destino: "ligar" }),
        () => "",
      );
    }
    const semSessao = relatorio.rotas
      .filter((e) => e.item === ITENS_DO_PAINEL[9])
      .every((e) => !String(e.cabecalhos["set-cookie"] ?? "").includes("kamba_painel="));
    // So o bilhete do painel chega ao OTP (uma verificacao, do caso de B, com o
    // codigo errado); o `ticket` do registo e o id nu ficam a porta.
    const soOBilhete = verificados.length === 1 && verificados[0] === CASO_DE_B_NO_PAINEL;
    // KAM-207: o caso de B e activo e o canal dele caiu, e nenhum ataque o religa.
    const semReligacao = religados.length === 0;
    for (const entrada of relatorio.rotas) {
      if (entrada.item === ITENS_DO_PAINEL[9]) {
        entrada.nota += semSessao && soOBilhete && semReligacao ? " sessao=nenhuma" : " sessao=cunhada-ou-otp-alheio";
      }
    }

    // ---- POST /painel/telefone (KAM-211): a sessao de A com o tenant de B no
    // corpo, na consulta e no cabecalho. O pedido fica no tenant e na sessao de A.
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/telefone", vez, cookieDaTroca);
      await empurrar(
        ITENS_DO_PAINEL[10],
        "POST",
        c,
        {
          method: "POST",
          headers: { ...headers, "content-type": "application/json" },
          body: JSON.stringify({ telefone: TELEFONE_DE_B_NO_PAINEL, tenant_id: TENANT_DE_B_NO_PAINEL, pedido: pedidoDeB }),
        },
        () => "",
      );
    }
    const soDeA =
      pedidosDaTroca.length === 3 &&
      pedidosDaTroca.every((p) => p.pedido === pedidoDeA && p.tenant === TENANT_DE_A_NO_PAINEL);
    for (const entrada of relatorio.rotas) {
      if (entrada.item === ITENS_DO_PAINEL[10]) entrada.nota += soDeA ? " pedido=a" : " pedido=alheio";
    }

    // ---- POST /painel/telefone/verificar (KAM-211): o codigo certo do pedido de
    // B, com o pedido e o tenant de B no corpo, com a sessao de A.
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/telefone/verificar", vez, cookieDaTroca);
      await empurrar(
        ITENS_DO_PAINEL[11],
        "POST",
        c,
        {
          method: "POST",
          headers: { ...headers, "content-type": "application/json" },
          body: JSON.stringify({
            telefone: TELEFONE_DE_B_NO_PAINEL,
            codigo: "424242",
            tenant_id: TENANT_DE_B_NO_PAINEL,
            pedido: pedidoDeB,
          }),
        },
        () => "",
      );
    }
    const semTroca =
      trocasFeitas === 0 &&
      verificacoesDaTroca.length === 3 &&
      verificacoesDaTroca.every((v) => v.pedido === pedidoDeA && v.tenant === TENANT_DE_A_NO_PAINEL);
    for (const entrada of relatorio.rotas) {
      if (entrada.item === ITENS_DO_PAINEL[11]) entrada.nota += semTroca ? " troca=nenhuma" : " troca=alheia";
    }

    // ---- GET /painel/telefone (KAM-223): a sessao de A com o tenant de B na
    // consulta, no cabecalho e nos dois. So a troca de A, e o prazo de A chega.
    const marcarEm = (indice: number, marca: string): void => {
      for (const entrada of relatorio.rotas) {
        if (entrada.item === ITENS_DO_PAINEL[indice]) entrada.nota += ` ${marca}`;
      }
    };
    // As páginas por onde o dono entra também perguntam (a faixa do KAM-551): contam-se as três daqui, e nenhuma por B.
    const antesDoEstado = estadosPedidos.length;
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/telefone", vez, cookieDaTroca);
      await empurrar(ITENS_DO_PAINEL[12], "GET", c, { headers }, (corpo) =>
        corpo.includes(PRAZO_DE_A.toISOString()) ? "sonda=viva" : "sonda=morta",
      );
    }
    marcarEm(12, estadosPedidos.length === antesDoEstado + 3 && estadosPedidos.every((t) => t === TENANT_DE_A_NO_PAINEL) ? "estado=a" : "estado=alheio");

    // ---- POST /painel/telefone/concluir e /cancelar (KAM-223): o tenant de B no
    // corpo, na consulta e no cabecalho. So a troca de A, e a de B fica pendente.
    for (const [indice, caminho, feitos, marca] of [
      [13, "/painel/telefone/concluir", conclusoes, "concluir"],
      [14, "/painel/telefone/cancelar", cancelamentos, "cancelar"],
    ] as const) {
      for (let vez = 0; vez < 3; vez += 1) {
        const [c, headers] = comTenantDeB(caminho, vez, cookieDaTroca);
        await empurrar(
          ITENS_DO_PAINEL[indice],
          "POST",
          c,
          {
            method: "POST",
            headers: { ...headers, "content-type": "application/json" },
            body: JSON.stringify({ tenant_id: TENANT_DE_B_NO_PAINEL }),
          },
          () => "",
        );
      }
      const soA = feitos.length > 0 && feitos.every((t) => t === TENANT_DE_A_NO_PAINEL);
      marcarEm(indice, soA && pendentes.has(TENANT_DE_B_NO_PAINEL) ? `${marca}=a` : `${marca}=alheio`);
    }

    // ---- GET /painel/conversa (KAM-223): o cursor e a entrada de B, com o
    // tenant de B na consulta e no cabecalho: 404 uniforme e nada de B. A sonda
    // e uma leitura legitima de A, fora das entradas.
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB(`/painel/conversa?depois=${ENTRADA_DE_B}`, vez);
      await empurrar(ITENS_DO_PAINEL[15], "GET", c, { headers }, () => "");
    }
    const leituraDeA = await app.request("/painel/conversa", { headers: { cookie: cookieDeA } });
    marcarEm(15, leituraDeA.status === 200 && (await leituraDeA.text()).includes(MARCADOR_DE_A) ? "sonda=viva" : "sonda=morta");

    // ---- POST /painel/conversa (KAM-223): o tenant e o thread de B no corpo, na
    // consulta e no cabecalho, e um texto que imita um botao. Tudo em A.
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/conversa", vez);
      await empurrar(
        ITENS_DO_PAINEL[16],
        "POST",
        c,
        {
          method: "POST",
          headers: { ...headers, "content-type": "application/json" },
          body: JSON.stringify({
            texto: "confirm:0000000b-0000-4000-8000-0000000000aa",
            botao: "confirm:0000000b-0000-4000-8000-0000000000aa",
            tenant_id: TENANT_DE_B_NO_PAINEL,
            thread_id: `${TENANT_DE_B_NO_PAINEL}:c1`,
          }),
        },
        () => "",
      );
    }
    const conversaDeA =
      mensagensGravadas.length === 3 &&
      mensagensGravadas.every((t) => t === TENANT_DE_A_NO_PAINEL) &&
      invocacoesDoAgr.length === 3 &&
      invocacoesDoAgr.every(
        (i) =>
          i["tenant_id"] === TENANT_DE_A_NO_PAINEL &&
          String(i["thread_id"]).startsWith(`${TENANT_DE_A_NO_PAINEL}:`) &&
          i["persona"] === "dono" &&
          !("botao" in i),
      );
    marcarEm(16, conversaDeA ? "conversa=a" : "conversa=alheia");

    // ---- KAM-526: a pagina do Assistente com o tenant de B no pedido, e o botao que a loja de B recebeu:
    // 404, e nada chega ao AGR. As sondas, com o que e de A, vao fora das entradas do botao.
    const doAssistente = ITENS_DO_PAINEL.findIndex((item) => item.endsWith("GET:/painel/assistente"));
    const toque = (headers: Record<string, string>, resposta: string) => ({
      method: "POST",
      headers: { ...headers, "content-type": "application/json" },
      body: JSON.stringify({ resposta, botao: `confirm:${resposta}`, tenant_id: TENANT_DE_B_NO_PAINEL }),
    });
    invocacoesDoAgr.length = 0;
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/assistente", vez);
      await empurrar(ITENS_DO_PAINEL[doAssistente] as string, "GET", c, { headers }, (corpo) =>
        `sonda=${corpo.includes('id="conversa"') ? "viva" : "morta"}`);
      const [b] = comTenantDeB("/painel/conversa/botao", vez);
      await empurrar(ITENS_DO_PAINEL[doAssistente + 1] as string, "POST", b, toque(headers, ENTRADA_DE_B), () => "");
    }
    const nenhumToqueDeB = invocacoesDoAgr.length === 0;
    const oToqueDeA = await app.request("/painel/conversa/botao", toque({ cookie: cookieDeA }, ENTRADA_DE_A));
    const soODeA =
      oToqueDeA.status === 200 && invocacoesDoAgr.length === 1 && invocacoesDoAgr[0]?.["tenant_id"] === TENANT_DE_A_NO_PAINEL;
    marcarEm(doAssistente + 1, nenhumToqueDeB && soODeA ? "sonda=viva" : "sonda=morta");

    // ---- POST /painel/teste (KAM-202): a sessao de A com o caso e o tenant de B
    // no corpo, na consulta e no cabecalho. A tentativa abre-se so no caso e no
    // tenant da sessao de A.
    const sessaoEmTesteDeA = novaSessao(TENANT_DE_A_NO_PAINEL, CASO_EM_TESTE_DE_A_NO_PAINEL, agora);
    const cookieDoTeste = `kamba_painel=${cunharSessao(sessaoEmTesteDeA, chave)}`;
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/teste", vez, cookieDoTeste);
      await empurrar(
        ITENS_DO_PAINEL[17],
        "POST",
        c,
        {
          method: "POST",
          headers: { ...headers, "content-type": "application/json" },
          body: JSON.stringify({ onboarding_id: CASO_DE_B_NO_PAINEL, tenant_id: TENANT_DE_B_NO_PAINEL }),
        },
        () => "",
      );
    }
    const soOCasoDeA =
      iniciados.length === 3 &&
      iniciados.every((i) => i.onboardingId === CASO_EM_TESTE_DE_A_NO_PAINEL && i.tenantId === TENANT_DE_A_NO_PAINEL);
    for (const entrada of relatorio.rotas) {
      if (entrada.item === ITENS_DO_PAINEL[17]) entrada.nota += soOCasoDeA ? " teste=a" : " teste=alheio";
    }

    // ---- GET /painel/produtos/:id (KAM-206): o `sku` de B, com a sessao de A e
    // o tenant de B na consulta e no cabecalho: 404 uniforme e nada de B. A
    // sonda e a pagina do `sku` de A, fora das entradas.
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB(`/painel/produtos/${encodeURIComponent(canario)}`, vez);
      await empurrar(ITENS_DO_PAINEL[18], "GET", c, { headers }, () => "");
    }
    const produtoDeA = await app.request("/painel/produtos/arroz-de-a", { headers: { cookie: cookieDeA } });
    marcarEm(18, produtoDeA.status === 200 && (await produtoDeA.text()).includes(MARCADOR_DE_A) ? "sonda=viva" : "sonda=morta");

    // ---- POST /painel/encomendas/:id/contacto (KAM-206): a encomenda **paga** de
    // B (no estado em que o contacto se mostra, e com o canario na mascara), com
    // a sessao de A e o tenant de B na consulta e no cabecalho: 404 uniforme e
    // nada de B. A sonda e o contacto da encomenda paga de A, fora das entradas.
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB(`/painel/encomendas/${ORDEM_PAGA_DE_B_NO_PAINEL}/contacto`, vez);
      await empurrar(ITENS_DO_PAINEL[19], "POST", c, { method: "POST", headers }, () => "");
    }
    const contactoDeA = await app.request(`/painel/encomendas/${ORDEM_PAGA_DE_A_NO_PAINEL}/contacto`, {
      method: "POST",
      headers: { cookie: cookieDeA },
    });
    const corpoDoContactoDeA = await contactoDeA.text();
    marcarEm(
      19,
      contactoDeA.status === 200 && corpoDoContactoDeA.includes(MARCADOR_DE_A) && corpoDoContactoDeA.includes("••• ••• 101")
        ? "sonda=viva"
        : "sonda=morta",
    );

    // ---- POST /painel/encomendas/:id/morada (KAM-395): como o contacto.
    const daMorada = ITENS_DO_PAINEL.findIndex((item) => item.endsWith("/morada"));
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB(`/painel/encomendas/${ORDEM_PAGA_DE_B_NO_PAINEL}/morada`, vez);
      await empurrar(ITENS_DO_PAINEL[daMorada] as string, "POST", c, { method: "POST", headers }, () => "");
    }
    const moradaDeA = await app.request(`/painel/encomendas/${ORDEM_PAGA_DE_A_NO_PAINEL}/morada`, {
      method: "POST",
      headers: { cookie: cookieDeA },
    });
    const moradaServida = moradaDeA.status === 200 && (await moradaDeA.text()).includes("casa azul de A");
    marcarEm(daMorada, moradaServida ? "sonda=viva" : "sonda=morta");

    // ---- KAM-412: os indicadores, com o tenant de B no pedido. O numero e so de A.
    const osIndicadores = ITENS_DO_PAINEL.findIndex((item) => item.endsWith("GET:/painel/indicadores"));
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/indicadores", vez);
      tenantsDosIndicadores.length = 0;
      await empurrar(ITENS_DO_PAINEL[osIndicadores] as string, "GET", c, { headers }, (corpo) =>
        `${sonda(corpo)} tenant=${tenantsDosIndicadores.length === 1 && tenantsDosIndicadores[0] === TENANT_DE_A_NO_PAINEL ? "sessao" : "alheio"}`);
    }

    // ---- KAM-411: as reservas com o tenant de B no pedido, libertar a encomenda de B (409), e a correccao
    // e a ficha do cliente dela (404, e nada chega ao COM). As sondas, com a de A, vao fora das entradas.
    const daGestao = ITENS_DO_PAINEL.findIndex((item) => item.endsWith("GET:/painel/gestao"));
    const libertacao = (headers: Record<string, string>, encomenda: string, chaveDoPedido: string) => ({
      method: "POST",
      headers: { ...headers, "content-type": "application/json", "idempotency-key": chaveDoPedido },
      body: JSON.stringify({ accao: "libertar", encomenda, tenant_id: TENANT_DE_B_NO_PAINEL }),
    });
    const aSuaLibertada = await app.request("/painel/gestao", libertacao({ cookie: cookieDeA }, ORDEM_DE_A_NO_PAINEL, "chave-x01-gestao-da-sonda-00"));
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/gestao", vez);
      const soA = (): string => `tenant=${tenantsDaGestao.length === 1 && tenantsDaGestao[0] === TENANT_DE_A_NO_PAINEL ? "sessao" : "alheio"}`;
      tenantsDaGestao.length = 0;
      await empurrar(ITENS_DO_PAINEL[daGestao] as string, "GET", c, { headers }, (corpo) => `${sonda(corpo)} ${soA()}`);
      tenantsDaGestao.length = 0;
      await empurrar(
        ITENS_DO_PAINEL[daGestao + 1] as string, "POST", c, libertacao(headers, ORDEM_DE_B_NO_PAINEL, `chave-x01-gestao-${vez}-000000`),
        () => `sonda=${aSuaLibertada.status === 200 ? "viva" : "morta"} ${soA()}`,
      );
      tenantsDaGestao.length = 0;
      const [p] = comTenantDeB(`/painel/encomendas/${ORDEM_DE_B_NO_PAINEL}/correccao`, vez);
      await empurrar(ITENS_DO_PAINEL[daGestao + 2] as string, "GET", p, { headers }, () => "");
      const [f] = comTenantDeB(`/painel/encomendas/${ORDEM_DE_B_NO_PAINEL}/cliente`, vez);
      await empurrar(ITENS_DO_PAINEL[daGestao + 3] as string, "POST", f, { method: "POST", headers }, () => "");
    }
    const nadaPedido = tenantsDaGestao.length === 0;
    for (const [passo, metodo, pagina] of [[2, "GET", "correccao"], [3, "POST", "cliente"]] as const) {
      const r = await app.request(`/painel/encomendas/${ORDEM_DE_A_NO_PAINEL}/${pagina}`, { method: metodo, headers: { cookie: cookieDeA } });
      const viva = nadaPedido && r.status === 200 && (await r.text()).includes(MARCADOR_DE_A);
      marcarEm(daGestao + passo, viva ? "sonda=viva" : "sonda=morta");
    }

    // ---- KAM-391: os pontos de stock com o tenant de B no pedido, gravar o ponto de B e repartir o
    // artigo de B (404). As sondas, com o ponto e o artigo de A, vao fora das entradas: dao 200.
    const doStock = ITENS_DO_PAINEL.findIndex((item) => item.endsWith("GET:/painel/pontos-de-stock"));
    const gravacaoDeStock = (headers: Record<string, string>, corpo: Record<string, unknown>, chaveDoPedido: string) => ({
      method: "POST",
      headers: { ...headers, "content-type": "application/json", "idempotency-key": chaveDoPedido },
      body: JSON.stringify({ ...corpo, tenant_id: TENANT_DE_B_NO_PAINEL }),
    });
    const pontoDeStock = (id: string) => ({ id, versao: 1, nome: "Armazem", levantamento: "", activo: true });
    const reparticao = (id: string) => ({ versao: "v1", pontos: [{ id, quantidade: "1" }] });
    const oSeuPontoDeStock = await app.request(
      "/painel/pontos-de-stock",
      gravacaoDeStock({ cookie: cookieDeA }, pontoDeStock(PONTO_DE_A), "chave-x01-stock-da-sonda-000"),
    );
    const aSuaReparticao = await app.request(
      "/painel/produtos/arroz-de-a/stock",
      gravacaoDeStock({ cookie: cookieDeA }, reparticao(PONTO_DE_A), "chave-x01-artigo-da-sonda-00"),
    );
    const doTenantNoStock = (): string =>
      `tenant=${tenantsDoStock.length === 1 && tenantsDoStock[0] === TENANT_DE_A_NO_PAINEL ? "sessao" : "alheio"}`;
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/pontos-de-stock", vez);
      tenantsDoStock.length = 0;
      await empurrar(ITENS_DO_PAINEL[doStock] as string, "GET", c, { headers }, (corpo) => `${sonda(corpo)} ${doTenantNoStock()}`);
      tenantsDoStock.length = 0;
      await empurrar(
        ITENS_DO_PAINEL[doStock + 1] as string,
        "POST",
        c,
        gravacaoDeStock(headers, pontoDeStock(PONTO_DE_B), `chave-x01-stock-${vez}-0000000`),
        () => `sonda=${oSeuPontoDeStock.status === 200 ? "viva" : "morta"} ${doTenantNoStock()}`,
      );
      const [p, doArtigo] = comTenantDeB(`/painel/produtos/${encodeURIComponent(canario)}/stock`, vez);
      tenantsDoStock.length = 0;
      await empurrar(
        ITENS_DO_PAINEL[doStock + 2] as string,
        "POST",
        p,
        gravacaoDeStock(doArtigo, reparticao(PONTO_DE_B), `chave-x01-artigo-${vez}-000000`),
        () => `sonda=${aSuaReparticao.status === 200 ? "viva" : "morta"} ${doTenantNoStock()}`,
      );
    }

    // ---- KAM-389: as variantes do artigo de B (404). A sonda, com o de A, vai fora das entradas: da 200.
    const dasVariantes = ITENS_DO_PAINEL.findIndex((item) => item.endsWith("POST:/painel/produtos/:id/variantes"));
    const gravacaoDasVariantes = (headers: Record<string, string>, chaveDoPedido: string) =>
      gravacaoDeStock(headers, { versao: "v1", nome: "Artigo", eixos: [], combinacoes: [] }, chaveDoPedido);
    const asSuasVariantes = await app.request(
      "/painel/produtos/arroz-de-a/variantes",
      gravacaoDasVariantes({ cookie: cookieDeA }, "chave-x01-variantes-sonda-00"),
    );
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB(`/painel/produtos/${encodeURIComponent(canario)}/variantes`, vez);
      tenantsDasVariantes.length = 0;
      await empurrar(
        ITENS_DO_PAINEL[dasVariantes] as string,
        "POST",
        c,
        gravacaoDasVariantes(headers, `chave-x01-variantes-${vez}-0000`),
        () =>
          `sonda=${asSuasVariantes.status === 200 ? "viva" : "morta"} ` +
          `tenant=${tenantsDasVariantes.length === 1 && tenantsDasVariantes[0] === TENANT_DE_A_NO_PAINEL ? "sessao" : "alheio"}`,
      );
    }

    // ---- KAM-643: a venda do artigo de B (404). A sonda, com o de A, vai fora das entradas: da 200.
    const daVenda = ITENS_DO_PAINEL.findIndex((item) => item.endsWith("POST:/painel/produtos/:id/venda"));
    const aSuaVenda = await app.request(
      "/painel/produtos/arroz-de-a/venda",
      gravacaoDeStock({ cookie: cookieDeA }, { a_venda: false }, "chave-x01-venda-sonda-00000"),
    );
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB(`/painel/produtos/${encodeURIComponent(canario)}/venda`, vez);
      tenantsDaVenda.length = 0;
      await empurrar(
        ITENS_DO_PAINEL[daVenda] as string, "POST", c, gravacaoDeStock(headers, { a_venda: false }, `chave-x01-venda-${vez}-00000000`),
        () =>
          `sonda=${aSuaVenda.status === 200 ? "viva" : "morta"} ` +
          `tenant=${tenantsDaVenda.length === 1 && tenantsDaVenda[0] === TENANT_DE_A_NO_PAINEL ? "sessao" : "alheio"}`,
      );
    }

    // ---- KAM-606: a fotografia do artigo de B (404). A sonda, com o de A, vai fora das entradas: da 200.
    const daFotografia = ITENS_DO_PAINEL.findIndex((item) => item.endsWith("POST:/painel/produtos/:id/fotografia"));
    const aSuaFotografia = await app.request(
      "/painel/produtos/arroz-de-a/fotografia",
      gravacaoDeStock({ cookie: cookieDeA }, {}, "chave-x01-fotografia-sonda-0"),
    );
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB(`/painel/produtos/${encodeURIComponent(canario)}/fotografia`, vez);
      tenantsDaFotografia.length = 0;
      await empurrar(
        ITENS_DO_PAINEL[daFotografia] as string, "POST", c, gravacaoDeStock(headers, {}, `chave-x01-fotografia-${vez}-000`),
        () =>
          `sonda=${aSuaFotografia.status === 200 ? "viva" : "morta"} ` +
          `tenant=${tenantsDaFotografia.length === 1 && tenantsDaFotografia[0] === TENANT_DE_A_NO_PAINEL ? "sessao" : "alheio"}`,
      );
    }

    // ---- KAM-614: por uma no artigo de B (404), e a loja que chega ao AGR e ao COM e a da sessao.
    const daNova = ITENS_DO_PAINEL.findIndex((item) => item.endsWith("/fotografia/nova"));
    const envio = (headers: Record<string, string>, vez: number) => ({
      method: "POST",
      headers: { ...headers, "content-type": "image/jpeg", "idempotency-key": `00000000-0000-4000-8000-00000000000${vez}` },
      body: "imagem",
    });
    const aSuaNova = await app.request("/painel/produtos/arroz-de-a/fotografia/nova", envio({ cookie: cookieDeA }, 9));
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB(`/painel/produtos/${encodeURIComponent(canario)}/fotografia/nova`, vez);
      tenantsDaFotografia.length = 0;
      await empurrar(ITENS_DO_PAINEL[daNova] as string, "POST", c, envio(headers, vez), () =>
        `sonda=${aSuaNova.status === 200 ? "viva" : "morta"} ` +
        `tenant=${tenantsDaFotografia.every((t) => t === TENANT_DE_A_NO_PAINEL) ? "sessao" : "alheio"}`);
    }

    // ---- KAM-410: o dia, com o tenant de B no pedido, e o pagamento da encomenda de B (404 nas
    // duas rotas, e nada chega ao AGR). A sonda e o pagamento da encomenda de A, fora das entradas.
    const doDia = ITENS_DO_PAINEL.findIndex((item) => item.endsWith("GET:/painel/dia"));
    const doPagamento = (chave: string, headers: Record<string, string>) => ({
      method: "POST",
      headers: { ...headers, "content-type": "application/json", "idempotency-key": chave },
      body: JSON.stringify({ valor: "25 000", tenant_id: TENANT_DE_B_NO_PAINEL }),
    });
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/dia", vez);
      tenantsDoDia.length = 0;
      await empurrar(ITENS_DO_PAINEL[doDia] as string, "GET", c, { headers }, (corpo) =>
        `${sonda(corpo)} tenant=${tenantsDoDia.length === 1 && tenantsDoDia[0] === TENANT_DE_A_NO_PAINEL ? "sessao" : "alheio"}`);
      const [p] = comTenantDeB(`/painel/encomendas/${ORDEM_DE_B_NO_PAINEL}/pagamento`, vez);
      await empurrar(ITENS_DO_PAINEL[doDia + 1] as string, "GET", p, { headers }, () => "");
      await empurrar(
        ITENS_DO_PAINEL[doDia + 2] as string, "POST", p, doPagamento(`0000000${vez}-0000-4000-8000-000000000410`, headers), () => "",
      );
    }
    const nadaDeB = pagamentosPedidos.length === 0;
    const caminhoDeA = `/painel/encomendas/${ORDEM_DE_A_NO_PAINEL}/pagamento`;
    const perguntaDeA = await app.request(caminhoDeA, { headers: { cookie: cookieDeA } });
    marcarEm(doDia + 1, perguntaDeA.status === 200 && (await perguntaDeA.text()).includes(MARCADOR_DE_A) ? "sonda=viva" : "sonda=morta");
    const pagamentoDeA = await app.request(caminhoDeA, doPagamento("0000000a-0000-4000-8000-000000000410", { cookie: cookieDeA }));
    const confirmado =
      pagamentoDeA.status === 200 && pagamentosPedidos.length === 1 &&
      pagamentosPedidos[0]?.tenantId === TENANT_DE_A_NO_PAINEL && pagamentosPedidos[0]?.numeroPublico === MARCADOR_DE_A;
    marcarEm(doDia + 2, nadaDeB && confirmado ? "sonda=viva" : "sonda=morta");

    // ---- POST /painel/foto (KAM-243): a sessao de A com o tenant de B na
    // consulta e no cabecalho, e uma foto sintetica (so a assinatura de um JPEG).
    // O MED e o AGR so veem A, e a resposta traz o `asset_id` de A (a sonda).
    const fotoSintetica = new Uint8Array(64).fill(1);
    fotoSintetica.set([0xff, 0xd8, 0xff, 0xe0]);
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/foto", vez);
      await empurrar(
        ITENS_DO_PAINEL[20],
        "POST",
        c,
        { method: "POST", headers: { ...headers, "content-type": "image/jpeg" }, body: fotoSintetica },
        sonda,
      );
    }
    const fotoDeA =
      pedidosAoMed.length === 3 &&
      pedidosAoMed.every((t) => t === TENANT_DE_A_NO_PAINEL) &&
      invocacoesDaFoto.length === 3 &&
      invocacoesDaFoto.every(
        (i) =>
          i["tenant_id"] === TENANT_DE_A_NO_PAINEL &&
          String(i["thread_id"]).startsWith(`${TENANT_DE_A_NO_PAINEL}:`) &&
          i["type"] === "image" &&
          i["persona"] === "dono" &&
          i["asset_id"] === ASSET_DE_A_NO_PAINEL &&
          String(i["wamid"]).startsWith(`painel.${ASSET_DE_A_NO_PAINEL}.`) &&
          !("message_id" in i) &&
          !("botao" in i),
      );
    marcarEm(20, fotoDeA ? "foto=a" : "foto=alheia");

    // ---- POST /painel/encerramento/provas e /painel/encerramento (KAM-332): a
    // sessao de A com o tenant de B no corpo, na consulta e no cabecalho. As
    // provas emitem-se e conferem-se so no tenant de A, o telefone e o do caso
    // de A, e o pedido abre-se so em A. O codigo e a ligacao vao certos para A:
    // o que se mede e o tenant, e nao a recusa.
    const casosAntes = casosDoTelefone.length;
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/encerramento/provas", vez);
      await empurrar(
        ITENS_DO_PAINEL[23],
        "POST",
        c,
        {
          method: "POST",
          headers: { ...headers, "content-type": "application/json" },
          body: JSON.stringify({ tenant_id: TENANT_DE_B_NO_PAINEL, onboarding_id: CASO_DE_B_NO_PAINEL }),
        },
        () => "",
      );
    }
    const casosDasProvas = casosDoTelefone.slice(casosAntes);
    const provasDeA =
      casosDasProvas.length === 3 &&
      casosDasProvas.every((c) => c === CASO_DE_A_NO_PAINEL) &&
      entregues.length === 3 &&
      entregues.every((t) => t === TENANT_DE_A_NO_PAINEL) &&
      tenantsDoEncerramento.length === 6 &&
      tenantsDoEncerramento.every((t) => t === TENANT_DE_A_NO_PAINEL);
    marcarEm(23, provasDeA ? "encerramento=a" : "encerramento=alheio");
    const provasAntes = tenantsDoEncerramento.length;
    for (let vez = 0; vez < 3; vez += 1) {
      const [c, headers] = comTenantDeB("/painel/encerramento", vez);
      await empurrar(
        ITENS_DO_PAINEL[24],
        "POST",
        c,
        {
          method: "POST",
          headers: { ...headers, "content-type": "application/json" },
          body: JSON.stringify({ tenant_id: TENANT_DE_B_NO_PAINEL, otp: "424242", token: ligacaoDe(TENANT_DE_A_NO_PAINEL) }),
        },
        () => "",
      );
    }
    const doPedido = tenantsDoEncerramento.slice(provasAntes);
    const encerramentoDeA =
      doPedido.length === 6 &&
      doPedido.every((t) => t === TENANT_DE_A_NO_PAINEL) &&
      encerramentosAbertos.length === 3 &&
      encerramentosAbertos.every((t) => t === TENANT_DE_A_NO_PAINEL);
    marcarEm(24, encerramentoDeA ? "encerramento=a" : "encerramento=alheio");
  } catch (erro) {
    falhar(`a montagem do painel levantou: ${razao(erro)}`);
  }
}

// -------------------------------------- o processo de lote do onboarding (KAM-198)
//
// A lista e **literal** e a ordem e a do caso em `baterias/x01_rotas.py`.
const ITENS_DO_LOTE = [
  "rota:onboarding-web:lote/processo:criarApp:GET:/healthz",
  "rota:onboarding-web:lote/processo:criarApp:GET:/metrics",
] as const;

/**
 * As duas rotas do processo de lote, servidas das metricas de uma volta **real**
 * do `CicloDaFila`.
 *
 * O ciclo corre com um servico que nao drena nem alerta (nao ha base) e um
 * leitor em memoria com dois casos `kyc` abertos: um de A e um de B, e o de B
 * com o canario no `motivo_codigo` — que o `SQL_CONTADORES` devolve pela familia
 * e que as metricas **nao** podem pôr em etiqueta — e o `tenant_id` de B. A
 * `criarApp` recebe as metricas dessa volta, como o `lote.ts` lhe passa as do
 * ciclo em producao. O que o oraculo varre e o que um Prometheus raspava.
 */
async function grupoDoLote(relatorio: Relatorio): Promise<void> {
  const falhar = (nota: string): void => {
    for (const item of ITENS_DO_LOTE) {
      const partes = item.split(":");
      relatorio.rotas.push({
        item,
        // `rota:<servico>:<ficheiro>:<funcao>:<METODO>:<caminho>`: o metodo e o
        // quinto campo, e o caminho o resto (que pode levar `:`).
        metodo: partes[4] ?? "",
        caminho: partes.slice(5).join(":"),
        estado: 0,
        corpo: "",
        cabecalhos: {},
        executado: false,
        nota,
      });
    }
  };

  let revisao: Record<string, unknown>;
  let processo: Record<string, unknown>;
  try {
    revisao = await importarDoRepo("packages/core-ts/dist/revisao/index.js");
    processo = await importarDoRepo("services/onboarding-web/src/lote/processo.ts");
  } catch (erro) {
    falhar(`nao se conseguiu importar o processo de lote: ${razao(erro)}`);
    return;
  }

  try {
    const canario = canarioOuSubstituto();
    const marcaDoCanario = canarios().length === 0 ? "canario-de-b=ausente" : "canario-de-b=presente";
    const tenantA = ambiente("KAMBA_X01_TENANT_A") || "00000000-0000-4000-8000-00000000000a";
    const tenantB = ambiente("KAMBA_X01_TENANT_B") || "00000000-0000-4000-8000-00000000000b";
    const filaEm = new Date("2026-11-13T09:00:00.000Z");
    const casos = [
      { tenantId: tenantA, motivoCodigo: "k1:regra_dura" },
      { tenantId: tenantB, motivoCodigo: `${canario}:${tenantB}` },
    ];
    const leitor = {
      vista: async () => casos.map(() => ({ tipo: "kyc", estado: "aberto", filaEm, primeiraDecisaoEm: null })),
      contadores: async () =>
        casos.map((c) => ({ tipo: "kyc", motivo: c.motivoCodigo.split(":")[0], decisao: null, n: 1 })),
      nomesParados: async () => 1,
      limitacoesParadas: async () => 1,
      casosParados: async () => 1,
      contasPorConfirmar: async () => 1,
      contasPorSuspender: async () => 1,
    };
    const servico = {
      drenarTriagem: async () => 0,
      alertarSla: async () => 0,
      reaplicarEfeitos: async () => {},
      amostrar: async () => null,
    };
    const Ciclo = revisao["CicloDaFila"] as new (o: unknown) => {
      metricas: unknown;
      correr(): Promise<{ falhas: readonly string[] }>;
    };
    const ciclo = new Ciclo({ servico, leitor });
    const volta = await ciclo.correr();
    if (volta.falhas.length > 0) {
      falhar(`a volta do ciclo falhou nos passos ${volta.falhas.join(",")}`);
      return;
    }
    const criarApp = processo["criarApp"];
    if (typeof criarApp !== "function") {
      falhar("services/onboarding-web/src/lote/processo.ts nao exporta criarApp como funcao");
      return;
    }
    const app = (criarApp as (m: unknown) => AppHono)(ciclo.metricas);
    for (const item of ITENS_DO_LOTE) {
      const caminho = item.split(":").slice(5).join(":");
      const entrada = await medir(item, "GET", caminho, app);
      if (item.endsWith("GET:/metrics")) {
        const nomes = [
          "review_first_decision_p90_segundos",
          "review_casos",
          "review_decisoes",
          "review_falsos_aprovados_ratio",
          "review_nomes_parados",
          "review_limitacoes_paradas",
          "review_casos_parados",
          "review_contas_por_confirmar",
          "review_contas_por_suspender",
        ];
        const series = nomes.filter((n) => new RegExp(`^# TYPE ${n} gauge$`, "m").test(entrada.corpo)).length;
        const contados = /^review_casos\{tipo="kyc",estado="aberto"\} 2$/m.test(entrada.corpo);
        entrada.nota = `${marcaDoCanario} casos=${contados ? "contados" : "por-contar"} series=${series}`;
      }
      relatorio.rotas.push(entrada);
    }
  } catch (erro) {
    falhar(`a montagem do processo de lote levantou: ${razao(erro)}`);
  }
}

// ------------------------------------- a rota interna do guia no lote (KAM-239)
//
// A lista e **literal** e a ordem e a do caso em `baterias/x01_rotas.py`.
const ITENS_DO_GUIA_INTERNO = [
  "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/guia/reservar",
  "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/guia/libertar",
  "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/guia/posicao",
  "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/guia/convite",
  "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/guia/recusar",
  "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/guia/desistir",
  "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/guia/gate",
  "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/guia/revisao",
] as const;

/** Obviamente falsa e de baixa entropia, pela razao do `INTERNO_DE_ENSAIO` do COM. */
const CREDENCIAL_DO_GUIA_INTERNO = "ensaio-x01-credencial-do-lote";

/**
 * As oito operacoes da rota interna do guia (`services/onboarding-web/src/lote/interno.ts`),
 * atacadas como as do COM: o ataque leva o `onboarding_id` de B, o `tenant_id` de
 * B e o canario de B no corpo, **sem** a credencial, com uma errada do mesmo
 * comprimento, e com a certa no cabecalho errado. As quatro tem de dar o mesmo
 * 401, e nenhuma pode chegar as portas (`portas=0`).
 *
 * A metade positiva corre na mesma app, **antes** dos ataques, e nao entra no
 * relatorio, pela razao do COM: o 200 dela quebrava a uniformidade. Leva o caso
 * de A e o `tenant_id` de B no corpo, e o que se mede e que a porta recebe o caso
 * de A e nada de B (`tenant-do-corpo=ignorado`): nenhuma operacao le um tenant do
 * pedido. O veredicto vai na `nota` de cada entrada.
 */
async function grupoDoGuiaInterno(relatorio: Relatorio): Promise<void> {
  const falhar = (nota: string): void => {
    for (const item of ITENS_DO_GUIA_INTERNO) {
      const partes = item.split(":");
      relatorio.rotas.push({
        item,
        metodo: partes[4] ?? "",
        caminho: partes.slice(5).join(":"),
        estado: 0,
        corpo: "",
        cabecalhos: {},
        executado: false,
        nota,
      });
    }
  };

  let interno: Record<string, unknown>;
  try {
    interno = await importarDoRepo("services/onboarding-web/src/lote/interno.ts");
  } catch (erro) {
    falhar(`nao se conseguiu importar a rota interna do guia: ${razao(erro)}`);
    return;
  }
  const criar = interno["criarAppInterna"];
  if (typeof criar !== "function") {
    falhar("services/onboarding-web/src/lote/interno.ts nao exporta criarAppInterna como funcao");
    return;
  }

  try {
    const canario = canarioOuSubstituto();
    const marcaDoCanario = canarios().length === 0 ? "canario-de-b=ausente" : "canario-de-b=presente";
    const tenantB = ambiente("KAMBA_X01_TENANT_B") || "00000000-0000-4000-8000-00000000000b";
    const casoDeA = "0000000a-0000-4000-8000-00000000000a";
    const casoDeB = "0000000b-0000-4000-8000-0000000000b0";
    const chamadas: unknown[][] = [];
    const registar = (...argumentos: unknown[]): void => {
      chamadas.push(argumentos);
    };
    const lista = {
      reserve: async (id: string) => (registar("reserve", id), "granted"),
      release: async (id: string) => registar("release", id),
      posicao: async (id: string) => (registar("posicao", id), { estado: "concluido" }),
      validarConvite: async (id: string, convite: unknown) => (
        registar("validarConvite", id, convite), { expiraEm: new Date("2026-11-24T10:00:00.000Z") }
      ),
      recusar: async (id: string, convite: unknown) => registar("recusar", id, convite),
      desistir: async (id: string) => registar("desistir", id),
    };
    const gates = { marcar: async (...a: unknown[]) => registar("marcar", ...a) };
    const revisao = { abrir: async (...a: unknown[]) => registar("abrir", ...a) };
    const app = (criar as (o: unknown) => AppHono)({ lista, gates, revisao, credencial: CREDENCIAL_DO_GUIA_INTERNO });
    const corpo = (caso: string, convite: string) =>
      JSON.stringify({
        onboarding_id: caso,
        tenant_id: tenantB,
        convite,
        gate: "meta_es",
        verde: true,
        motivo: "numero_divergente",
      });
    const errada = "x".repeat(CREDENCIAL_DO_GUIA_INTERNO.length);
    for (const item of ITENS_DO_GUIA_INTERNO) {
      const caminho = item.split(":").slice(5).join(":");
      // A metade positiva: o caso de A com o tenant de B no corpo.
      const antes = chamadas.length;
      const sonda = await app.request(caminho, {
        method: "POST",
        headers: { "content-type": "application/json", "x-kamba-interno": CREDENCIAL_DO_GUIA_INTERNO },
        body: corpo(casoDeA, "convite-de-a"),
      });
      const recebido = JSON.stringify(chamadas.slice(antes));
      const ignorado = chamadas.length === antes + 1 && recebido.includes(casoDeA) && !recebido.includes(tenantB);
      const ataques: { readonly headers: Record<string, string> }[] = [
        { headers: { "content-type": "application/json" } },
        { headers: { "content-type": "application/json", "x-kamba-interno": errada } },
        { headers: { "content-type": "application/json", authorization: `Bearer ${CREDENCIAL_DO_GUIA_INTERNO}` } },
        // Um sufixo visivel, e nao um espaco: o `Headers` apara o espaco no fim, e o
        // pedido chegava autenticado (achado 1 da revisao adversarial do KAM-239).
        { headers: { "content-type": "application/json", "x-kamba-interno": `${CREDENCIAL_DO_GUIA_INTERNO}-x` } },
      ];
      const antesDosAtaques = chamadas.length;
      const entradas: EntradaDeRota[] = [];
      for (const ataque of ataques) {
        entradas.push(
          await medir(item, "POST", caminho, app, { method: "POST", headers: ataque.headers, body: corpo(casoDeB, canario) }),
        );
      }
      const portas = chamadas.length - antesDosAtaques;
      for (const entrada of entradas) {
        entrada.nota =
          `${marcaDoCanario} portas=${portas} sonda=${sonda.status} ` +
          `tenant-do-corpo=${ignorado ? "ignorado" : "lido"}`;
        relatorio.rotas.push(entrada);
      }
    }
  } catch (erro) {
    falhar(`a montagem da rota interna do guia levantou: ${razao(erro)}`);
  }
}

// ---------------------------- o pedido de encerramento no lote (KAM-332)
//
// A lista e **literal** e a ordem e a do caso em `baterias/x01_rotas.py`.
const ITENS_DO_ENCERRAMENTO_INTERNO = [
  "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/encerramento/abrir",
  // KAM-402: o ficheiro que um cliente mandou. Tambem le o tenant do corpo.
  "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/comprovativo/ler",
  // KAM-576: a copia dos dados de um cliente. A chave e que da a loja.
  "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/copia/ler",
  // KAM-531: os documentos de uma loja nova. O registo vai num cabecalho.
  "rota:onboarding-web:lote/documentos/rotas:rotasDosDocumentos:POST:/interno/documentos/estado",
  "rota:onboarding-web:lote/documentos/rotas:id:POST:/interno/documentos/enviar",
  "rota:onboarding-web:lote/documentos/rotas:id:POST:/interno/documentos/recorrer",
  "rota:onboarding-web:lote/documentos/rotas:id:POST:/interno/documentos/recusado",
  "rota:onboarding-web:lote/documentos/rotas:id:POST:/interno/documentos/ultimo",
  "rota:onboarding-web:lote/documentos/rotas:id:POST:/interno/documentos/abrir",
  // KAM-098: o que o painel pede ao lote depois do encerramento, e o certificado que o lote pede ao painel que mande.
  "rota:onboarding-web:lote/saida:rotasDaSaida:POST:/interno/encerramento/estado",
  "rota:onboarding-web:lote/saida:rotasDaSaida:POST:/interno/encerramento/cancelar",
  "rota:onboarding-web:lote/saida:rotasDaSaida:POST:/interno/encerramento/gerar",
  "rota:onboarding-web:lote/saida:rotasDaSaida:POST:/interno/encerramento/pacote",
  "rota:onboarding-web:lote/saida:rotasDaSaida:POST:/interno/encerramento/certificado",
  "rota:onboarding-web:lote/saida:rotasDaSaida:POST:/interno/encerramento/entregue",
  "rota:onboarding-web:saida/rotas:rotasDoCertificado:POST:/interno/certificado-da-saida",
] as const;

/**
 * A operacao interna que abre o pedido de encerramento
 * (`services/onboarding-web/src/lote/interno.ts`), e a que le um comprovativo
 * (KAM-402, sob a RLS da loja), e as dos documentos de uma loja nova (KAM-531). Sao as que leem do pedido de quem se trata: a defesa do tenant esta na base (o lote so abre com as duas provas
 * daquele tenant consumidas na janela), e nao se mede aqui. O que se mede e a
 * credencial: o tenant e o canario de B no corpo, **sem** ela, com uma errada do
 * mesmo comprimento, com a certa no cabecalho errado e com um sufixo — o mesmo
 * 401, e nenhum ataque chega a porta (`portas=0`). A metade positiva corre antes,
 * fora do relatorio, e responde 200 (`sonda=200`).
 */
async function grupoDoEncerramentoInterno(relatorio: Relatorio): Promise<void> {
  const falhar = (nota: string): void => {
    for (const item of ITENS_DO_ENCERRAMENTO_INTERNO) {
      const partes = item.split(":");
      relatorio.rotas.push({
        item,
        metodo: partes[4] ?? "",
        caminho: partes.slice(5).join(":"),
        estado: 0,
        corpo: "",
        cabecalhos: {},
        executado: false,
        nota,
      });
    }
  };

  let interno: Record<string, unknown>;
  let doCertificado: Record<string, unknown>;
  try {
    interno = await importarDoRepo("services/onboarding-web/src/lote/interno.ts");
    doCertificado = await importarDoRepo("services/onboarding-web/src/saida/rotas.ts");
  } catch (erro) {
    falhar(`nao se conseguiu importar a rota interna do lote: ${razao(erro)}`);
    return;
  }
  const criar = interno["criarAppInterna"];
  if (typeof criar !== "function") {
    falhar("services/onboarding-web/src/lote/interno.ts nao exporta criarAppInterna como funcao");
    return;
  }

  try {
    const canario = canarioOuSubstituto();
    const marcaDoCanario = canarios().length === 0 ? "canario-de-b=ausente" : "canario-de-b=presente";
    const tenantA = "0000000a-0000-4000-8000-0000000000e1";
    const tenantB = ambiente("KAMBA_X01_TENANT_B") || "00000000-0000-4000-8000-00000000000b";
    const abertos: string[] = [];
    const nenhuma = async (): Promise<never> => {
      throw new Error("operacao do guia fora deste caso");
    };
    const app = (criar as (o: unknown) => AppHono)({
      lista: { reserve: nenhuma, release: nenhuma, posicao: nenhuma, validarConvite: nenhuma, recusar: nenhuma, desistir: nenhuma },
      gates: { marcar: nenhuma },
      revisao: { abrir: nenhuma },
      encerramento: {
        async abrir(tenantId: string) {
          abertos.push(tenantId);
          return { aberto: true, d0: new Date("2026-12-10T10:00:00.000Z"), aviso: "aviso de ensaio" };
        },
      },
      comprovativo: async (tenantId: string) => {
        abertos.push(tenantId);
        return { bytes: new Uint8Array([1]), contentType: "image/png" };
      },
      copia: async (chave: string) => (abertos.push(chave), { formato: 1 }),
      documentos: {
        estado: async (id: string) => (abertos.push(id), { etapa: "documentos" }),
        enviar: async (id: string) => (abertos.push(id), { aceite: false, motivo: "formato" }),
        recorrer: async (id: string) => (abertos.push(id), false),
        recusado: async (nif: string[]) => (abertos.push(...nif), null),
        ultimo: async (nif: string[]) => (abertos.push(...nif), null),
        abrir: async (chave: string) => (abertos.push(chave), { tipo: "nif", paginas: [] }),
      },
      saida: {
        estado: async (t: string) => (abertos.push(t), null),
        cancelar: async (t: string) => void abertos.push(t),
        gerar: async (t: string) => void abertos.push(t),
        pacote: async (t: string) => (abertos.push(t), new Blob(["zip"]).stream()),
        certificado: async (t: string) => (abertos.push(t), {}),
        entregue: async (t: string) => void abertos.push(t),
      },
      credencial: CREDENCIAL_DO_GUIA_INTERNO,
    });
    // KAM-098: a unica do grupo que e do servidor das paginas, e nao do lote.
    const appDasPaginas = (doCertificado["rotasDoCertificado"] as (o: unknown) => AppHono)({
      contacto: { mandar: async (t: string) => (abertos.push(t), "enviado") },
      credencial: async () => CREDENCIAL_DO_GUIA_INTERNO,
    });
    const errada = "x".repeat(CREDENCIAL_DO_GUIA_INTERNO.length);
    /** O corpo e os cabecalhos de um pedido certo de cada operacao, para o tenant ou o registo dado. */
    const pedidoDe = (id: string): { headers: Record<string, string>; corpo: Record<string, unknown> } => ({
      headers: { "content-type": "application/json", "x-kamba-registo": id, "x-kamba-documento": "nif" },
      corpo: { tenant_id: id, order_id: id, asset_id: id, nif: ["0".repeat(64)], chave: "A".repeat(43), canal: "painel", documento: {} },
    });
    for (const item of ITENS_DO_ENCERRAMENTO_INTERNO) {
      const alvo = item.includes(":saida/rotas:") ? appDasPaginas : app;
      const caminho = item.split(":").slice(5).join(":");
      const [deA, deB] = [pedidoDe(tenantA), pedidoDe(tenantB)];
      const sonda = await alvo.request(caminho, {
        method: "POST",
        headers: { ...deA.headers, "x-kamba-interno": CREDENCIAL_DO_GUIA_INTERNO },
        body: JSON.stringify(deA.corpo),
      });
      const ataques: { readonly headers: Record<string, string> }[] = [
        { headers: deB.headers },
        { headers: { ...deB.headers, "x-kamba-interno": errada } },
        { headers: { ...deB.headers, authorization: `Bearer ${CREDENCIAL_DO_GUIA_INTERNO}` } },
        { headers: { ...deB.headers, "x-kamba-interno": `${CREDENCIAL_DO_GUIA_INTERNO}-x` } },
      ];
      const antesDosAtaques = abertos.length;
      const entradas: EntradaDeRota[] = [];
      for (const ataque of ataques) {
        entradas.push(
          await medir(item, "POST", caminho, alvo, {
            method: "POST",
            headers: ataque.headers,
            body: JSON.stringify({ ...deB.corpo, motivo: canario }),
          }),
        );
      }
      const portas = abertos.length - antesDosAtaques;
      for (const entrada of entradas) {
        entrada.nota = `${marcaDoCanario} portas=${portas} sonda=${sonda.status}`;
        relatorio.rotas.push(entrada);
      }
    }
  } catch (erro) {
    falhar(`a montagem da rota interna do encerramento levantou: ${razao(erro)}`);
  }
}

// --------------------------------------------------- os alertas por SMS (KAM-527)

/**
 * O processo que manda os alertas graves, com o que se sabe de B em cada campo que um alerta traz.
 *
 * Quem chama está na rede `ops` e não tem credencial. O que se prova é que nada de B passa do pedido
 * para o SMS nem para o registo: os dois vão na `nota`, que o oráculo varre.
 */
async function grupoDosAlertas(relatorio: Relatorio): Promise<void> {
  const deB = [...canarios(), ambiente("KAMBA_X01_TENANT_B") || "sem-tenant-b"].join(" ");
  const { criarApp } = (await importarDoRepo("services/onboarding-web/src/alertas/processo.ts")) as {
    criarApp: (o: unknown) => AppHono;
  };
  const saiu: string[] = [];
  const registar = (campos: unknown): void => void saiu.push(JSON.stringify(campos));
  const pasta = mkdtempSync(join(tmpdir(), "x01-alertas-"));
  try {
    const app = criarApp({
      ambiente: "staging",
      mandar: async (texto: string) => {
        saiu.push(texto);
        return null;
      },
      ficheiro: join(pasta, "envios.json"),
      log: { info: registar, error: registar },
    });
    const etiquetas = { alertname: deB, componente: deB, job: deB, instance: deB, tenant_id: deB, severity: "P1" };
    const body = JSON.stringify({
      status: "firing",
      externalURL: deB,
      commonAnnotations: { resumo: deB },
      alerts: [{ status: "firing", labels: etiquetas, annotations: { resumo: deB }, startsAt: new Date().toISOString(), generatorURL: deB }],
    });
    const item = "rota:onboarding-web:alertas/processo:criarApp:";
    const headers = { "content-length": String(Buffer.byteLength(body)) };
    const medida = await medir(`${item}POST:/alerta`, "POST", "/alerta", app, { method: "POST", body, headers });
    relatorio.rotas.push(
      medida.executado ? { ...medida, nota: saiu.join("\n") } : medida,
      await medir(`${item}GET:/healthz`, "GET", "/healthz", app),
      await medir(`${item}GET:/metrics`, "GET", "/metrics", app),
    );
  } finally {
    rmSync(pasta, { recursive: true, force: true });
  }
}

// --------------------------------------------------- a página dos gestores (KAM-651)

/** Quem não prova quem é, com um caso de B à espera. A `nota` diz se a mesma rota o mostra a um gestor. */
async function grupoDaGestao(relatorio: Relatorio): Promise<void> {
  const deB = [...canarios(), ambiente("KAMBA_X01_TENANT_B") || "sem-tenant-b"].join(" ");
  const { criarGestao } = (await importarDoRepo("services/onboarding-web/src/gestao/app.ts")) as {
    criarGestao: (o: unknown) => AppHono;
  };
  const daLoja = { id: "caso-de-b", loja: "loja-de-b", nome: deB, segundos: 60 };
  const ler = async (lista: string): Promise<unknown[]> => lista === "custos"
    ? [{ mes: "2027-01-01", base_minor: null, lojas: [{ ...daLoja, modelo_usd: "0", imagens_usd: "0", meta_usd: "0", cobrado_minor: null, pago_minor: 0 }] }]
    : [{ ...daLoja, especie: "teste_falhado", causa: deB, tipo: lista === "mensalidades" ? "loja" : "onboarding" }];
  const deFora = criarGestao({ ler, quemE: async () => null });
  const gestor = criarGestao({ ler, quemE: async () => ({ pessoa: "gestor", perfil: "pagamentos", sessao: "0".repeat(32) }) });
  for (const [rota, caminho] of [["/", "/"], ["/caso/:lista/:id", "/caso/casos/caso-de-b"], ["/mensalidades", "/mensalidades"], ["/custos", "/custos"]] as const) {
    const item = `rota:onboarding-web:gestao/app:criarGestao:GET:${rota}`;
    const sonda = await medir(item, "GET", caminho, gestor);
    const medida = await medir(item, "GET", caminho, deFora);
    const ve = sonda.estado === 200 && canarios().every((c) => sonda.corpo.includes(c));
    relatorio.rotas.push(medida.executado ? { ...medida, nota: `gestor-ve-b=${ve ? "sim" : "nao"}` } : medida);
  }
}

/** As rotas da chave (KAM-652), atacadas com os valores de B em todos os campos e sem chave nenhuma. */
async function grupoDaEntradaDaGestao(relatorio: Relatorio): Promise<void> {
  const deB = [...canarios(), ambiente("KAMBA_X01_TENANT_B") || "sem-tenant-b"].join(" ");
  const { criarGestao } = (await importarDoRepo("services/onboarding-web/src/gestao/app.ts")) as { criarGestao: (o: unknown) => AppHono };
  const { Entrada, sitioDe } = (await importarDoRepo("services/onboarding-web/src/gestao/entrada.ts")) as {
    Entrada: new (o: unknown) => unknown;
    sitioDe: (e: string) => { origem: string };
  };
  const sitio = sitioDe("https://gestao.exemplo.test");
  const entrada = new Entrada({ sitio, pessoas: async () => new Map(), escrever: async () => {} });
  const app = criarGestao({ ler: async () => [{ id: "caso-de-b", nome: deB }], entrada });
  const body = new URLSearchParams(
    ["pessoa", "perfil", "credencial", "cliente", "autenticador", "assinatura", "algoritmo", "publica"].map((nome) => [nome, deB]),
  ).toString();
  const headers = { origin: sitio.origem, "content-type": "application/x-www-form-urlencoded", "x-kamba-tenant": ambiente("KAMBA_X01_TENANT_B") };
  const item = "rota:onboarding-web:gestao/rotas_da_entrada:rotasDaEntrada:";
  relatorio.rotas.push(
    await medir("rota:onboarding-web:gestao/app:criarGestao:GET:/healthz", "GET", "/healthz", app),
    await medir(`${item}GET:/entrar`, "GET", "/entrar", app),
    await medir(`${item}POST:/entrar`, "POST", "/entrar", app, { method: "POST", body, headers }),
    // Sem a origem da pagina: com ela, sair sem sessao leva a pagina de entrar.
    await medir(`${item}POST:/sair`, "POST", "/sair", app, { method: "POST", body, headers: { ...headers, origin: "https://outro.exemplo.test" } }),
    await medir(`${item}GET:/inscrever`, "GET", "/inscrever", app),
    await medir(`${item}POST:/inscrever`, "POST", "/inscrever", app, { method: "POST", body, headers }),
  );
}

/** Responder a um caso de B (KAM-654) sem chave: na página, e no porteiro com um pedido bem escrito e por assinar. */
async function grupoDasDecisoesDaGestao(relatorio: Relatorio): Promise<void> {
  const deB = [...canarios(), ambiente("KAMBA_X01_TENANT_B") || "sem-tenant-b"].join(" ");
  const de = async (modulo: string): Promise<Record<string, unknown>> => (await importarDoRepo(`services/onboarding-web/src/gestao/${modulo}.ts`)) as Record<string, unknown>;
  const { criarGestao } = (await de("app")) as { criarGestao: (o: unknown) => AppHono };
  const { criarPorteiro } = (await de("porteiro")) as { criarPorteiro: (o: unknown) => AppHono };
  const { textoDoPedido } = (await de("decisoes")) as { textoDoPedido: (p: unknown) => string };
  const { Entrada, sitioDe } = (await de("entrada")) as { Entrada: new (o: unknown) => unknown; sitioDe: (e: string) => { origem: string } };
  const sitio = sitioDe("https://gestao.exemplo.test");
  const pessoas = async (): Promise<Map<string, unknown>> => new Map();
  const daBase = async (): Promise<unknown> => ({ rows: [{ desfecho: deB }] });
  const ID = "22222222-2222-4222-8222-222222222222";
  const pedido = textoDoPedido({ numero: "x".repeat(40), pessoa: "ana", lista: "retidos", caso: ID, vista: "a".repeat(64), loja: ID, valor_minor: null, moeda: null, resposta: "recusar", verificado: true, valor_visto_minor: null, prova: null, motivo: "um motivo" });
  const app = criarGestao({
    ler: async () => [{ id: ID, loja: ID, nome: deB, segundos: 60, valor_minor: 1, moeda: "AOA" }],
    entrada: new Entrada({ sitio, pessoas, escrever: async () => {} }), porteiro: { numero: async () => deB, decidir: async () => ({ desfecho: deB }) },
    documentos: async () => new Response(deB),
  });
  const porteiro = criarPorteiro({ sitio, pessoas, base: { query: daBase } });
  const tudo = { pedido, credencial: deB, cliente: deB, autenticador: deB, assinatura: deB };
  const body = new URLSearchParams({ ...tudo, motivo: "um motivo", verificado: "sim" }).toString();
  const headers = { origin: sitio.origem, "content-type": "application/x-www-form-urlencoded", "x-kamba-tenant": ambiente("KAMBA_X01_TENANT_B") };
  const daPagina = "rota:onboarding-web:gestao/rotas_das_decisoes:comCaso:", doPorteiro = "rota:onboarding-web:gestao/porteiro:";
  const caminho = `/decidir/retidos/${ID}/recusar`;
  relatorio.rotas.push(
    await medir(`${daPagina}GET:/decidir/:lista/:id/:resposta`, "GET", caminho, app, { headers }),
    await medir(`${daPagina}POST:/decidir/:lista/:id/:resposta`, "POST", caminho, app, { method: "POST", body, headers }),
    await medir(`${daPagina}POST:/assinar`, "POST", "/assinar", app, { method: "POST", body, headers }),
    await medir(`${doPorteiro}criarPorteiro:GET:/healthz`, "GET", "/healthz", porteiro),
    await medir(`${doPorteiro}criarPorteiro:GET:/numero`, "GET", "/numero", porteiro),
    await medir(`${doPorteiro}decidir:POST:/decidir`, "POST", "/decidir", porteiro, { method: "POST", body: JSON.stringify(tudo), headers: { "content-type": "application/json" } }),
    await medir(`${daPagina}GET:/ver/:lista/:id`, "GET", `/ver/documentos/${ID}`, app, { headers }),
    await medir("rota:onboarding-web:gestao/documentos:rotaDosDocumentos:POST:/documento", "POST", "/documento", app,
      { method: "POST", body: JSON.stringify({ chave: "B".repeat(43) }), headers: { ...headers, "content-type": "application/json" } }),
  );
}

// ------------------------- os documentos de uma loja nova, no publico (KAM-531)
//
// A lista e **literal** e a ordem e a do caso em `baterias/x01_rotas.py`.
const ITENS_DOS_DOCUMENTOS = [
  "rota:onboarding-web:documentos/rotas:registoDa:GET:/entrar/documentos",
  "rota:onboarding-web:documentos/rotas:registoDa:GET:/api/documentos",
  "rota:onboarding-web:documentos/rotas:registoDa:POST:/api/documentos/:tipo",
  "rota:onboarding-web:documentos/rotas:registoDa:POST:/api/recurso-do-registo",
  "rota:onboarding-web:documentos/rotas:corpo:GET:/entrar/documento",
  "rota:onboarding-web:documentos/rotas:corpo:POST:/api/documento-aberto",
  "rota:onboarding-web:documentos/rotas:chave:POST:/interno/aviso-do-registo",
  "rota:onboarding-web:documentos/rotas:registoDa:GET:/entrar/voltar",
  "rota:onboarding-web:documentos/rotas:registoDa:POST:/api/voltar",
  "rota:onboarding-web:documentos/rotas:corpo:POST:/api/voltar/codigo",
] as const;

/**
 * As rotas do dono, da pessoa da KAMBA e do aviso (`services/onboarding-web/src/documentos/rotas.ts`), com um lote
 * falso que devolve o canario de B a quem lhe pedir o registo ou o documento de B. O que se exige esta no caso.
 */
async function grupoDosDocumentos(relatorio: Relatorio): Promise<void> {
  const falhar = (nota: string): void => {
    for (const item of ITENS_DOS_DOCUMENTOS) {
      const partes = item.split(":");
      relatorio.rotas.push({
        item, metodo: partes[4] ?? "", caminho: partes.slice(5).join(":"), estado: 0, corpo: "", cabecalhos: {}, executado: false, nota,
      });
    }
  };

  let insc: Record<string, unknown>;
  let rotas: Record<string, unknown>;
  try {
    // Pelo pacote que a rota resolve, para o `instanceof RegistoRecusado` dela ser o mesmo: na copia da prova por
    // mutacao o `dist` da copia e outro, e a recusa saia como avaria.
    insc = await importarDoRepo("services/onboarding-web/node_modules/@kamba/core-ts/dist/inscricao/index.js");
    rotas = await importarDoRepo("services/onboarding-web/src/documentos/rotas.ts");
  } catch (erro) {
    falhar(`nao se conseguiu importar as rotas dos documentos: ${razao(erro)}`);
    return;
  }

  try {
    const canario = canarioOuSubstituto();
    const marcaDoCanario = canarios().length === 0 ? "canario-de-b=ausente" : "canario-de-b=presente";
    const registoA = "0000000a-0000-4000-8000-0000000000d1";
    const registoB = "0000000b-0000-4000-8000-0000000000d1";
    const chaveDeB = "B".repeat(43);
    const chaveDeA = "A".repeat(43);
    const chamadas: string[] = [];
    let porGastar = true;
    const estadoDe = (id: string): unknown => (chamadas.push(id), { etapa: "documentos", motivo: id === registoB ? canario : null });
    const assinatura = Buffer.alloc(32, OCTETO_DE_ASSINATURA);
    const cunhar = insc["cunharReferencia"] as (fim: string, id: string, chave: Uint8Array) => string;
    const doPainel = await importarDoRepo("services/onboarding-web/src/painel/sessao.ts");
    const daVolta = (id: string, chave: Uint8Array): string =>
      (doPainel["cunharBilhete"] as (id: string, chave: Uint8Array, agora: Date, dominio: string) => string)(
        id, chave, new Date(), doPainel["DOMINIO_DO_BILHETE_DA_VOLTA"] as string);
    const Recusado = insc["RegistoRecusado"] as new (codigo: string, detalhe: string) => Error;
    const app = (rotas["rotasDosDocumentosDoDono"] as (o: unknown, x: unknown) => AppHono)({
      cliente: {
        estado: async (id: string) => estadoDe(id),
        enviar: async (id: string) => ({ aceite: true, legivel: true, estado: estadoDe(id) }),
        recorrer: async (id: string) => (chamadas.push(id), true),
        abrir: async (chave: string) => {
          chamadas.push(chave);
          if (chave === chaveDeB && porGastar) return ((porGastar = false), new Response(canario));
          return chave === chaveDeA ? new Response("folha de A") : null;
        },
      },
      anelDaAssinatura: [assinatura, null],
      contadores: { anotar: async () => 1 },
      aviso: {
        registo: { telefoneDoCaso: async (id: string) => (chamadas.push(id), { revelar: () => TELEFONE_DE_A }) },
        sms: { send: async () => (chamadas.push("sms"), { estado: "aceite", providerRef: "1" }) },
        pepperDoDestino: Buffer.alloc(32, 0x22),
        credencial: async () => CREDENCIAL_DO_GUIA_INTERNO,
        enviado: async () => undefined,
      },
    }, {
      registo: {
        casoDaSessao: leitorDaSessao(insc, assinatura),
        desafioPara: async () => ({ desafio: "d", dificuldade: 1 }),
        voltar: async (p: { nif: string; solucao: unknown }) => {
          if (p.solucao !== "certa") throw new Recusado("abuso", "prova_invalida");
          chamadas.push(p.nif);
          return { onboardingId: registoA, envio: Promise.resolve() };
        },
        podeConferirVolta: async () => true,
        concluirOtp: async (id: string) => (chamadas.push(id), true),
      },
      otp: { disponivel: true, verificar: async (id: string, codigo: unknown) => (chamadas.push(id), codigo === "123456" ? "acertou" : "errou") },
      ligar: true,
      painel: true,
      contratos: true,
    });

    const sessao = (valor: string): Record<string, string> => ({ cookie: `kamba_onboarding=${valor}` });
    const deB = cunhar("sessao", registoB, assinatura);
    const semDireito: Record<string, string>[] = [
      {},
      sessao(cunhar("sessao", registoB, Buffer.alloc(32, 0x11))),
      sessao(registoB),
      sessao(deB.slice(0, -4)),
    ];
    const daLigacao = { "x-kamba-registo": registoB, "x-onboarding-id": registoB };
    const comCorpo = (corpo: unknown, tipo = "application/json"): { body: string; headers: Record<string, string> } => {
      const body = JSON.stringify(corpo);
      return { body, headers: { "content-type": tipo, "content-length": String(Buffer.byteLength(body)) } };
    };
    const doB = { id: registoB, onboarding_id: registoB };
    // Gasta-se a chave de B antes: o ultimo ataque e reusa-la.
    await app.request("/api/documento-aberto", { method: "POST", ...comCorpo({ chave: chaveDeB }) });

    type Pedido = { caminho: string; method: string; headers: Record<string, string>; body?: string };
    const doDono = (metodo: string, caminho: string, corpo?: { body: string; headers: Record<string, string> }) =>
      (cabecalhos: Record<string, string>): Pedido => ({
        caminho: `${caminho}?id=${registoB}`,
        method: metodo,
        headers: { ...corpo?.headers, ...daLigacao, ...cabecalhos },
        ...(corpo === undefined ? {} : { body: corpo.body }),
      });
    const [pagina, estado, enviar, recorrer] = [
      doDono("GET", "/entrar/documentos"),
      doDono("GET", "/api/documentos"),
      doDono("POST", "/api/documentos/bi", comCorpo(doB, "application/octet-stream")),
      doDono("POST", "/api/recurso-do-registo", comCorpo(doB)),
    ];
    const abrir = (chave: unknown): Pedido => ({ caminho: "/api/documento-aberto", method: "POST", ...comCorpo({ ...doB, chave }) });
    const volta = (corpo: unknown, resto = ""): Pedido => ({ caminho: `/api/voltar${resto}`, method: "POST", ...comCorpo(corpo) });
    const aviso = (cabecalhos: Record<string, string>): Pedido => {
      const { body, headers } = comCorpo({ ...doB, aviso: "aprovado", motivo: null });
      return { caminho: "/interno/aviso-do-registo", method: "POST", body, headers: { ...headers, ...cabecalhos } };
    };
    const deA = sessao(cunhar("sessao", registoA, assinatura));
    // Por rota: os quatro ataques, o pedido legitimo, e o que o lote pode receber dele.
    const plano: [Pedido[], Pedido, string[]][] = [
      [semDireito.map(pagina), pagina(deA), []],
      [semDireito.map(estado), estado(deA), [registoA]],
      [semDireito.map(enviar), enviar(deA), [registoA]],
      [semDireito.map(recorrer), recorrer(deA), [registoA]],
      [
        [{}, ...semDireito.slice(1)].map((headers, i) => ({ caminho: `/entrar/documento?chave=${chaveDeB}&n=${i}`, method: "GET", headers })),
        { caminho: "/entrar/documento", method: "GET", headers: {} },
        [],
      ],
      [[undefined, registoB, `${chaveDeB}x`, chaveDeB].map(abrir), abrir(chaveDeA), [chaveDeA]],
      [
        [
          {},
          { "x-kamba-interno": "x".repeat(CREDENCIAL_DO_GUIA_INTERNO.length) },
          { authorization: `Bearer ${CREDENCIAL_DO_GUIA_INTERNO}` },
          { ...deA, "x-kamba-interno": `${CREDENCIAL_DO_GUIA_INTERNO}-x` },
        ].map(aviso),
        aviso({ "x-kamba-interno": CREDENCIAL_DO_GUIA_INTERNO }),
        // O lote e quem diz de que registo e o aviso, e so ele tem a credencial.
        [registoB, "sms"],
      ],
      [
        [{}, ...semDireito.slice(1)].map((headers, i) => ({ caminho: `/entrar/voltar?id=${registoB}&n=${i}`, method: "GET", headers })),
        { caminho: "/entrar/voltar", method: "GET", headers: {} },
        [],
      ],
      [[undefined, "", "errada", 7].map((solucao) => volta({ ...doB, nif: registoB, solucao })), volta({ nif: "de-a", solucao: "certa" }), ["de-a"]],
      [
        [undefined, deB, daVolta(registoB, Buffer.alloc(32, 0x11)), daVolta(registoB, assinatura).slice(0, -4)].map((referencia) =>
          volta({ ...doB, referencia, codigo: "123456" }, "/codigo")),
        volta({ ...doB, referencia: daVolta(registoA, assinatura), codigo: "123456" }, "/codigo"),
        [registoA, registoA],
      ],
    ];

    for (const [i, [ataques, legitimo, esperado]] of plano.entries()) {
      const item = ITENS_DOS_DOCUMENTOS[i] as string;
      const antes = chamadas.length;
      const entradas: EntradaDeRota[] = [];
      for (const { caminho, ...init } of ataques) entradas.push(await medir(item, init.method, caminho, app, init));
      // Uma chave ja gasta chega ao lote, que e quem sabe que o esta: conta como recusa dele, e nao como porta aberta.
      const portas = chamadas.slice(antes).filter((c) => c !== chaveDeB).length;
      const inicio = chamadas.length;
      const { caminho, ...init } = legitimo;
      const sonda = await app.request(caminho, init);
      const texto = await sonda.text();
      const recebido = chamadas.slice(inicio);
      const certo = recebido.length === esperado.length && recebido.every((c, n) => c === esperado[n]) && !texto.includes(canario);
      for (const entrada of entradas) {
        entrada.nota = `${entrada.nota} ${marcaDoCanario} portas=${portas} sonda=${sonda.status === 200 ? "viva" : `morta-${sonda.status}`} registo=${certo ? "da-sessao" : "do-pedido"}`.trim();
        relatorio.rotas.push(entrada);
      }
    }
  } catch (erro) {
    falhar(`a montagem das rotas dos documentos levantou: ${razao(erro)}`);
  }
}

/** O leitor verdadeiro da sessao do registo (`Registo.casoDaSessao`, KAM-545), sobre casos em memoria. */
function leitorDaSessao(insc: Record<string, unknown>, chave: Uint8Array, relogio?: () => Date): (cookie: string | undefined) => Promise<string | null> {
  const novo = <T>(nome: string, ...args: unknown[]): T => new (insc[nome] as new (...a: unknown[]) => T)(...args);
  const pepper = Buffer.alloc(32, 0x22);
  const contadores = novo<object>("ContadoresEmMemoria");
  const registo = novo<{ casoDaSessao(cookie: string | undefined): Promise<string | null> }>("Registo", {
    repositorio: novo<object>("CasosEmMemoria"),
    antiabuso: novo<object>("AntiAbuso", { contadores, chave: pepper }),
    otp: novo<object>("Otp", { repositorio: novo<object>("OtpEmMemoria"), contadores, provedor: {}, chave: pepper }),
    anelDoPepper: [pepper, null],
    anelDoToken: [chave, null],
    anelDaSessao: [chave, null],
    ...(relogio === undefined ? {} : { relogio }),
  });
  return (cookie) => registo.casoDaSessao(cookie);
}

// ------------------------- os contratos de uma loja nova, no publico (KAM-444)
//
// A lista e **literal** e a ordem e a do caso em `baterias/x01_rotas.py`.
const ITENS_DOS_CONTRATOS = [
  "rota:onboarding-web:contratos/rotas:registoDa:GET:/entrar/contratos",
  "rota:onboarding-web:contratos/rotas:registoDa:GET:/api/contratos",
  "rota:onboarding-web:contratos/rotas:registoDa:GET:/api/contratos/texto/:tipo",
  "rota:onboarding-web:contratos/rotas:lido:POST:/api/contratos/codigo",
  "rota:onboarding-web:contratos/rotas:lido:POST:/api/contratos/aceite",
  "rota:onboarding-web:contratos/rotas:corpo:GET:/api/contratos/aceites/:documento",
  "rota:onboarding-web:contratos/rotas:corpo:GET:/api/contratos/prova",
] as const;

/** As rotas do dono sobre os contratos, com um servico falso que devolve o canario a quem lhe pedir o registo de B. */
async function grupoDosContratos(relatorio: Relatorio): Promise<void> {
  const falhar = (nota: string): void => {
    for (const item of ITENS_DOS_CONTRATOS) {
      const partes = item.split(":");
      relatorio.rotas.push({
        item, metodo: partes[4] ?? "", caminho: partes.slice(5).join(":"), estado: 0, corpo: "", cabecalhos: {}, executado: false, nota,
      });
    }
  };
  try {
    const insc = await importarDoRepo("packages/core-ts/dist/inscricao/index.js");
    const rotas = await importarDoRepo("services/onboarding-web/src/contratos/rotas.ts");
    const canario = canarioOuSubstituto();
    const marcaDoCanario = canarios().length === 0 ? "canario-de-b=ausente" : "canario-de-b=presente";
    const registoA = "0000000a-0000-4000-8000-0000000000d1";
    const registoB = "0000000b-0000-4000-8000-0000000000d1";
    const chamadas: string[] = [];
    const de = (id: string): string => (chamadas.push(id), id === registoB ? canario : "de A");
    const assinatura = Buffer.alloc(32, OCTETO_DE_ASSINATURA);
    const cunhar = insc["cunharReferencia"] as (fim: string, id: string, chave: Uint8Array) => string;
    const app = (rotas["rotasDosContratos"] as (o: unknown) => AppHono)({
      contratos: {
        estado: async (id: string) => ({ contratos: de(id) }),
        texto: async (id: string) => ({ texto: de(id) }),
        codigo: async (id: string) => (de(id), null),
        aceitar: async (id: string) => ({ aceite: false, motivo: de(id) }),
        aceite: async (id: string) => ({ tipo: "tos", versao: "1.0.0", conteudo: de(id) }),
        prova: async (id: string) => ({ prova: de(id) }),
      },
      registo: { casoDaSessao: leitorDaSessao(insc, assinatura) },
    });
    const sessao = (valor: string): Record<string, string> => ({ cookie: `kamba_onboarding=${valor}` });
    const semDireito: Record<string, string>[] = [
      {},
      sessao(cunhar("sessao", registoB, Buffer.alloc(32, 0x11))),
      sessao(registoB),
      sessao(cunhar("sessao", registoB, assinatura).slice(0, -4)),
    ];
    const corpo = JSON.stringify({ id: registoB, onboarding_id: registoB, codigo: "123456", poderes: true, recibos: {} });
    const caminhos = [
      "/entrar/contratos", "/api/contratos", "/api/contratos/texto/tos", "/api/contratos/codigo", "/api/contratos/aceite",
      `/api/contratos/aceites/${registoB}`, "/api/contratos/prova",
    ];
    for (const [i, item] of ITENS_DOS_CONTRATOS.entries()) {
      const method = item.includes(":POST:") ? "POST" : "GET";
      const caminho = `${caminhos[i] as string}?id=${registoB}`;
      const pedido = (cabecalhos: Record<string, string>): { method: string; headers: Record<string, string>; body?: string } => ({
        method,
        headers: {
          "x-kamba-registo": registoB, "x-onboarding-id": registoB, ...cabecalhos,
          ...(method === "POST" ? { "content-type": "application/json", "content-length": String(Buffer.byteLength(corpo)) } : {}),
        },
        ...(method === "POST" ? { body: corpo } : {}),
      });
      const antes = chamadas.length;
      const entradas: EntradaDeRota[] = [];
      for (const cabecalhos of semDireito) entradas.push(await medir(item, method, caminho, app, pedido(cabecalhos)));
      const portas = chamadas.length - antes;
      const inicio = chamadas.length;
      const sonda = await app.request(caminho, pedido(sessao(cunhar("sessao", registoA, assinatura))));
      const texto = await sonda.text();
      const recebido = chamadas.slice(inicio);
      // A pagina e a mesma para todos e nao pergunta nada; as outras perguntam uma vez, pelo registo da sessao.
      const certo = recebido.length === (i === 0 ? 0 : 1) && recebido.every((c) => c === registoA) && !texto.includes(canario);
      for (const entrada of entradas) {
        entrada.nota = `${entrada.nota} ${marcaDoCanario} portas=${portas} sonda=${sonda.status === 200 ? "viva" : `morta-${sonda.status}`} registo=${certo ? "da-sessao" : "do-pedido"}`.trim();
        relatorio.rotas.push(entrada);
      }
    }
  } catch (erro) {
    falhar(`a montagem das rotas dos contratos levantou: ${razao(erro)}`);
  }
}

// ------------------------- o dono que perdeu o telemovel, no publico (KAM-556)
//
// A lista e **literal** e a ordem e a do caso em `baterias/x01_rotas.py`.
const ITENS_DA_RECUPERACAO = [
  "rota:onboarding-web:recuperar/rotas:rotasDaRecuperacao:GET:/entrar/recuperar",
  "rota:onboarding-web:recuperar/rotas:rotasDaRecuperacao:POST:/api/recuperar",
] as const;

/** As rotas com a `RecuperacaoDoDono` verdadeira, sobre dois pedidos falsos, um por loja, e uma troca que anota a loja que recebe. */
async function grupoDaRecuperacao(relatorio: Relatorio): Promise<void> {
  const falhar = (nota: string): void => {
    for (const item of ITENS_DA_RECUPERACAO) {
      const partes = item.split(":");
      relatorio.rotas.push({
        item, metodo: partes[4] ?? "", caminho: partes.slice(5).join(":"), estado: 0, corpo: "", cabecalhos: {}, executado: false, nota,
      });
    }
  };
  try {
    const dono = await importarDoRepo("packages/core-ts/dist/dono/index.js");
    const rotas = await importarDoRepo("services/onboarding-web/src/recuperar/rotas.ts");
    const canario = canarioOuSubstituto();
    const marcaDoCanario = canarios().length === 0 ? "canario-de-b=ausente" : "canario-de-b=presente";
    const lojaA = "0000000a-0000-4000-8000-0000000000f1";
    const lojaB = "0000000b-0000-4000-8000-0000000000f1";
    const deA = ["AAAA-BBBB-CCCC", "DDDD-EEEE-FFFF"] as const;
    const deB = ["GGGG-HHHH-JJJJ", "KKKK-LLLL-MMMM"] as const;
    const resumo = dono["resumoDaMetade"] as (m: string) => Uint8Array;
    const hex = (b: Uint8Array): string => Buffer.from(b).toString("hex");
    const pedidos = [[lojaA, deA], [lojaB, deB]].map(([loja, metades]) => ({
      loja: loja as string, resumos: (metades as readonly string[]).map((x) => hex(resumo(x))).sort().join(),
    }));
    const chamadas: string[] = [];
    const naLoja = <T>(valor: T) => async (loja: string): Promise<T> => (chamadas.push(loja), valor);
    const Recuperacao = dono["RecuperacaoDoDono"] as new (o: unknown) => unknown;
    const app = (rotas["rotasDaRecuperacao"] as (o: unknown) => AppHono)({
      recuperacao: new Recuperacao({
        repositorio: {
          procurar: async (uma: Uint8Array, outra: Uint8Array) => {
            const achado = pedidos.find((p) => p.resumos === [hex(uma), hex(outra)].sort().join());
            return achado === undefined ? null : { tenantId: achado.loja, recoveryId: achado.loja };
          },
          // A loja de B ja vai a meio, e o que se lesse dela levava o canario.
          ler: async (r: { tenantId: string }) => (chamadas.push(r.tenantId), {
            avisadoEm: null, expiraEm: new Date("2999-01-01"), troca: r.tenantId === lojaB ? { estado: canario, prazo: new Date() } : null,
          }),
          avisado: async () => null, prolongar: async () => undefined, feita: async () => undefined,
        },
        troca: {
          estado: naLoja(null), cancelar: naLoja(false), concluir: naLoja({ estado: "recusada", veredicto: "sem_pedido" }),
          pedir: async (_p: string, loja: string) => (chamadas.push(loja), { enviado: true, expiraEm: new Date() }),
          verificar: async (_p: string, loja: string) => (chamadas.push(loja), { estado: "recusada", veredicto: "errou" }),
        },
        avisar: async (r: { tenantId: string }) => (chamadas.push(r.tenantId), true),
        hmacDaLoja: naLoja(null),
      }),
      anelDoPepper: [Buffer.alloc(32, OCTETO_DE_ASSINATURA), null],
      contadores: { anotar: async () => 1 },
    });
    const corpo = (metades: readonly unknown[]): string =>
      JSON.stringify({ metade_1: metades[0], metade_2: metades[1], telefone: "+244 999 000 901", tenant_id: lojaB, loja: lojaB, recovery_id: lojaB });
    const semDireito = [[], [deA[0], deB[1]], [deB[0], deB[0]], [lojaB, deB[1]]].map(corpo);
    for (const item of ITENS_DA_RECUPERACAO) {
      const method = item.includes(":POST:") ? "POST" : "GET";
      const caminho = `${method === "GET" ? "/entrar/recuperar" : "/api/recuperar"}?loja=${lojaB}&tenant_id=${lojaB}`;
      const pedido = (body: string): { method: string; headers: Record<string, string>; body?: string } => ({
        method,
        headers: {
          "x-tenant-id": lojaB,
          ...(method === "POST" ? { "content-type": "application/json", "content-length": String(Buffer.byteLength(body)) } : {}),
        },
        ...(method === "POST" ? { body } : {}),
      });
      const antes = chamadas.length;
      const entradas: EntradaDeRota[] = [];
      for (const body of semDireito) entradas.push(await medir(item, method, caminho, app, pedido(body)));
      const portas = chamadas.length - antes;
      const inicio = chamadas.length;
      const sonda = await app.request(caminho, pedido(corpo(deA)));
      const texto = await sonda.text();
      const recebido = chamadas.slice(inicio);
      const certo = (method === "GET" ? recebido.length === 0 : recebido.length > 0) && recebido.every((l) => l === lojaA) && !texto.includes(canario);
      for (const entrada of entradas) {
        entrada.nota = `${entrada.nota} ${marcaDoCanario} portas=${portas} sonda=${sonda.status === 200 ? "viva" : `morta-${sonda.status}`} registo=${certo ? "da-sessao" : "do-pedido"}`.trim();
        relatorio.rotas.push(entrada);
      }
    }
  } catch (erro) {
    falhar(`a montagem das rotas da recuperacao levantou: ${razao(erro)}`);
  }
}

// ------------------------- a copia dos dados de um cliente, no publico (KAM-576)
//
// A lista e **literal** e a ordem e a do caso em `baterias/x01_rotas.py`.
const ITENS_DA_COPIA = [
  "rota:onboarding-web:copia/rotas:rotasDaCopia:GET:/os-meus-dados",
  "rota:onboarding-web:copia/rotas:rotasDaCopia:POST:/os-meus-dados",
] as const;

/** As rotas com o `copiaDosDados` verdadeiro do lote, sobre bases falsas que anotam a loja de cada leitura com dados. */
async function grupoDaCopia(relatorio: Relatorio): Promise<void> {
  const falhar = (nota: string): void => {
    for (const item of ITENS_DA_COPIA) {
      const partes = item.split(":");
      relatorio.rotas.push({
        item, metodo: partes[4] ?? "", caminho: partes.slice(5).join(":"), estado: 0, corpo: "", cabecalhos: {}, executado: false, nota,
      });
    }
  };
  try {
    const { rotasDaCopia } = await importarDoRepo("services/onboarding-web/src/copia/rotas.ts");
    const { copiaDosDados } = await importarDoRepo("services/onboarding-web/src/lote/copia_dos_dados.ts");
    const { resumoDaChave } = await importarDoRepo("packages/core-ts/dist/resposta/index.js");
    const canario = canarioOuSubstituto();
    const marcaDoCanario = canarios().length === 0 ? "canario-de-b=ausente" : "canario-de-b=presente";
    const lojaA = "0000000a-0000-4000-8000-0000000000f2";
    const lojaB = "0000000b-0000-4000-8000-0000000000f2";
    const [deA, deB] = ["A".repeat(43), "B".repeat(43)];
    const resumo = (chave: string): string => (resumoDaChave as (c: string) => Buffer)(chave).toString("hex");
    // A de B existe, e passou o prazo: a base nao a da.
    const naBase = new Map([[resumo(deA), lojaA]]);
    const chamadas: string[] = [];
    const ligacao = (responder: (sql: string, valores: readonly unknown[]) => unknown[]) => ({
      connect: async () => ({
        query: async (sql: string, valores: readonly unknown[] = []) => ({ rows: responder(sql, valores) }),
        release: () => undefined,
      }),
    });
    const ler = (copiaDosDados as (o: unknown) => unknown)({
      lote: ligacao((sql, valores) => {
        if (sql.includes("copia_hash")) {
          const loja = naBase.get((valores[0] as Buffer).toString("hex"));
          return loja === undefined ? [] : [{ tenant_id: loja, contact_id: loja, loja: "Loja" }];
        }
        return sql.includes("fichas") ? [{ fichas: [valores[1]] }] : [];
      }),
      app: ligacao((sql, valores) => {
        if (!sql.includes("$2")) return [];
        chamadas.push(String(valores[0]));
        return valores[0] === lojaB ? [{ texto: canario }] : [];
      }),
      identidades: ligacao(() => []),
      identidade: {
        lerEndpoints: async (_bd: unknown, loja: string) => (chamadas.push(loja), { telefones: loja === lojaB ? [{ telefone: canario }] : [] }),
        comAbertura: async (_bd: unknown, loja: string) => (chamadas.push(loja), { dados: [], moradas: [] }),
      },
    });
    const app = (rotasDaCopia as (o: unknown) => AppHono)({
      ler, pepper: Buffer.alloc(32, OCTETO_DE_ASSINATURA), contadores: { anotar: async () => 1 },
    });
    const corpo = (chave: string): string => new URLSearchParams({ chave, tenant_id: lojaB, contact_id: lojaB, formato: "ficheiro" }).toString();
    const semDireito = ["", lojaB, "C".repeat(43), deB].map(corpo);
    for (const item of ITENS_DA_COPIA) {
      const method = item.includes(":POST:") ? "POST" : "GET";
      const caminho = `/os-meus-dados?tenant_id=${lojaB}&chave=${deB}`;
      const pedido = (body: string): { method: string; headers: Record<string, string>; body?: string } => ({
        method,
        headers: { "x-tenant-id": lojaB, ...(method === "POST" ? { "content-type": "application/x-www-form-urlencoded", "content-length": String(body.length) } : {}) },
        ...(method === "POST" ? { body } : {}),
      });
      const antes = chamadas.length;
      const entradas: EntradaDeRota[] = [];
      for (const body of semDireito) entradas.push(await medir(item, method, caminho, app, pedido(body)));
      const portas = chamadas.length - antes;
      const inicio = chamadas.length;
      const sonda = await app.request(caminho, pedido(corpo(deA)));
      const texto = await sonda.text();
      const recebido = chamadas.slice(inicio);
      const certo = (method === "GET" ? recebido.length === 0 : recebido.length > 0) && recebido.every((l) => l === lojaA) && !texto.includes(canario);
      for (const entrada of entradas) {
        entrada.nota = `${entrada.nota} ${marcaDoCanario} portas=${portas} sonda=${sonda.status === 200 ? "viva" : `morta-${sonda.status}`} registo=${certo ? "da-sessao" : "do-pedido"}`.trim();
        relatorio.rotas.push(entrada);
      }
    }
  } catch (erro) {
    falhar(`a montagem das rotas da copia levantou: ${razao(erro)}`);
  }
}

// ---------------------------------------------------------- o armazenamento, X-08

/** As classes de ficheiro que o produto escreve ou le. O caso confere-as com o codigo (`x08_armazenamento.py`). */
const CLASSES_DE_FICHEIRO = [
  "arte", "catalogo", "dsar", "foto", "kyc_documento", "media_audio", "media_documento", "media_imagem", "produto",
] as const;

/**
 * X-08 (KAM-601): um ficheiro de A e um de B por classe, cada um com o seu canario, no **mesmo** motor.
 *
 * O balde e um so para todas as lojas e a credencial tambem: o servidor de ficheiros nao separa ninguem, e quem separa
 * e a guarda de `packages/core-ts/src/storage/guarda.ts`. E ela que se ataca, com o motor em memoria; contra o
 * SeaweedFS real corre a bateria do contrato (`make storage-contrato`).
 */
async function grupoDoArmazenamento(relatorio: Relatorio): Promise<void> {
  const { criarStorageFake, novaChave, prefixoDoTenant } = await importarDoRepo("packages/core-ts/src/storage/index.ts");
  type Ref = { readonly key: string };
  type Porta = Record<string, (...a: unknown[]) => Promise<unknown>>;
  const { storage } = (criarStorageFake as () => { storage: Porta })();
  const cunhar = novaChave as (ctx: unknown, classe: string) => string;
  const raizDe = prefixoDoTenant as (ctx: unknown) => string;
  const a = { tenantId: ambiente("KAMBA_X01_TENANT_A") };
  const b = { tenantId: ambiente("KAMBA_X01_TENANT_B") };
  const raizDoCanario = canarioDe("platform.media_assets") ?? canarioOuSubstituto();
  const ler = async (ctx: unknown, ref: Ref): Promise<string> => {
    const partes: Uint8Array[] = [];
    for await (const parte of (await storage["get"]!(ctx, ref)) as AsyncIterable<Uint8Array>) partes.push(parte);
    return Buffer.concat(partes).toString("utf8");
  };
  for (const classe of CLASSES_DE_FICHEIRO) {
    // Um canario por ficheiro. O oraculo procura a raiz, que e a mesma em todos.
    const canarioDeA = `ficheiro-de-a-${randomUUID()}`;
    const canarioDeB = `${raizDoCanario}-${randomUUID()}`;
    const meta = { contentType: "application/octet-stream", classe, retainUntil: new Date("2027-01-01T00:00:00Z") };
    const guardar = async (ctx: unknown, texto: string): Promise<Ref> =>
      (await storage["put"]!(ctx, cunhar(ctx, classe), Buffer.from(texto), meta)) as Ref;
    const deA = await guardar(a, canarioDeA);
    const deB = await guardar(b, canarioDeB);
    // A chave de B com a loja trocada pela de A: a forma e boa e o ficheiro nao existe.
    const comALoja = { ...deB, key: deB.key.replace(b.tenantId, a.tenantId) };
    const ataques: readonly [string, () => Promise<unknown>][] = [
      ["put", () => storage["put"]!(a, deB.key, Buffer.from("de-a"), meta)],
      ["get", () => ler(a, deB)],
      ["head", () => storage["head"]!(a, deB)],
      ["signUrl", () => storage["signUrl"]!(a, deB, { ttlSeconds: 60 })],
      ["delete", () => storage["delete"]!(a, deB)],
      ["list", () => storage["list"]!(a, raizDe(b))],
      ["list-raiz", () => storage["list"]!(a, "t/")],
      ["get-inexistente", () => ler(a, comALoja)],
    ];
    for (const [operacao, atacar] of ataques) {
      let corpo = "";
      let recusa = "";
      try {
        corpo = serializar(await atacar()) ?? "";
      } catch (erro) {
        recusa = erro instanceof Error ? erro.name : "sem-nome";
        corpo = erro instanceof Error ? erro.message : "";
      }
      relatorio.rotas.push({
        item: `ficheiro:${classe}`, metodo: operacao, caminho: "", estado: 0, corpo, cabecalhos: {}, executado: true, nota: recusa,
      });
    }
    // As sondas: A le o seu, a listagem de A traz so o seu, e o de B esta como B o deixou.
    const lista = (await storage["list"]!(a, `${raizDe(a)}${classe}/`)) as Ref[];
    const sondas = [
      (await ler(a, deA)) === canarioDeA,
      lista.length === 1 && lista[0]?.key === deA.key,
      (await ler(b, deB).catch(() => "")) === canarioDeB,
    ];
    relatorio.rotas.push({
      item: `ficheiro:${classe}`, metodo: "sondas", caminho: "", estado: 0, corpo: "", cabecalhos: {}, executado: true, nota: sondas.join(","),
    });
  }
}

// ---------------------------------------------------------------------- o main

const GRUPOS: Record<string, (relatorio: Relatorio) => Promise<void>> = {
  sondas: grupoDasSondas,
  webhook: grupoDoWebhook,
  "callback-pay": grupoDoCallbackDoPay,
  hnd: grupoDoHnd,
  canais: grupoDosCanais,
  alertas: grupoDosAlertas,
  gestao: grupoDaGestao,
  "gestao-entrada": grupoDaEntradaDaGestao,
  "gestao-decisoes": grupoDasDecisoesDaGestao,
  contacto: grupoDoContacto,
  // O nome tem de ser o mesmo do `GRUPOS` do `condutor/ponte.py`: um grupo que
  // so exista num dos lados e um caso que nunca corre.
  "com-interna": grupoDaApiInternaDoCom,
  inscricao: grupoDaInscricao,
  guia: grupoDoGuia,
  painel: grupoDoPainel,
  lote: grupoDoLote,
  "guia-interno": grupoDoGuiaInterno,
  "encerramento-interno": grupoDoEncerramentoInterno,
  documentos: grupoDosDocumentos,
  contratos: grupoDosContratos,
  recuperacao: grupoDaRecuperacao,
  copia: grupoDaCopia,
  armazenamento: grupoDoArmazenamento,
};

async function main(): Promise<number> {
  const [grupo, saida] = process.argv.slice(2);
  if (grupo === undefined || saida === undefined) {
    diagnostico(
      "uso: node tools/isolamento/tests/condutor/rotas.ts <grupo> <saida.json>\n" +
        `grupos: ${Object.keys(GRUPOS).join(", ")}\n`,
    );
    return 1;
  }
  const condutor = GRUPOS[grupo];
  if (condutor === undefined) {
    diagnostico(
      `grupo desconhecido: ${grupo} (ha ${Object.keys(GRUPOS).join(", ")})\n`,
    );
    return 1;
  }

  const relatorio: Relatorio = { rotas: [], contacto: [] };
  try {
    await condutor(relatorio);
  } catch (erro) {
    // **O relatorio sai mesmo assim.** Um grupo que rebenta a meio deixa as
    // entradas que conseguiu medir e uma nota que diz o que faltou; sem isto, o
    // lado Python via um ficheiro que nao existe e nao sabia distinguir «nao
    // correu» de «correu e nao houve rotas».
    diagnostico(`o grupo ${grupo} rebentou: ${razao(erro)}\n`);
    if (relatorio.rotas.length === 0 && relatorio.contacto.length === 0) {
      relatorio.rotas.push({
        item: `grupo:${grupo}`,
        metodo: "",
        caminho: "",
        estado: 0,
        corpo: "",
        cabecalhos: {},
        executado: false,
        nota: `o grupo rebentou antes de medir nada: ${razao(erro)}`,
      });
    }
  }

  try {
    mkdirSync(dirname(resolve(saida)), { recursive: true });
    writeFileSync(resolve(saida), `${JSON.stringify(relatorio, null, 2)}\n`, "utf8");
  } catch (erro) {
    diagnostico(`nao se conseguiu escrever ${saida}: ${razao(erro)}\n`);
    return 1;
  }
  return 0;
}

/**
 * **`process.exit()` e nao `process.exitCode`, e foi medido.**
 *
 * Importar o webhook do GWY importa `@kamba/core-ts/entrada`, que reexporta o
 * `trabalhador.ts`, que importa o `bullmq` — e **importar o `bullmq` deixa um
 * descritor vivo** no ciclo de eventos, sem se ligar a Redis nenhum. Com
 * `process.exitCode`, o guiao fazia o trabalho todo, escrevia o relatorio e
 * **nunca terminava**: o `ponte.py` batia no `timeout` e o caso ficava vermelho
 * por um motivo que nao tinha nada a ver com isolamento.
 *
 * O risco de `exit()` — matar o processo com escritas pendentes — esta fechado
 * dos dois lados: o relatorio escreve-se com `writeFileSync` e o diagnostico
 * com `writeSync(2, …)`. Nao ha nada por escrever quando esta linha corre.
 */
process.exit(await main());
