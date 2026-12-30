/**
 * Os ouvintes de `error` das ligações ao Postgres, e o seu inventário (KAM-322).
 *
 * **O veículo é o `pg` real**, sem base: um `pg.Client` ou um `pg.Pool` é um
 * `EventEmitter`, e o `emit("error")` sem ouvinte **lança** — que é o que, num
 * processo, vira `excepcao_nao_tratada` e sai com 1. O primeiro bloco prova
 * isso sobre o veículo, para que os outros não passem por ele não lançar.
 *
 * Um ensaio por forma, e cada um morre com a mutação de tirar o ouvinte dela:
 * o `Client` de arranque (`sairQuandoCair`), o `Client` da fábrica `ligar`
 * (`conjuntoDoConsumo`) e o `pg.Pool` (`vigiarConjunto`, os dois ouvintes). Que
 * cada sítio chame o seu ouvinte é do inventário, no fim.
 */

import assert from "node:assert/strict";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join, sep } from "node:path";
import { describe, it } from "node:test";

import pg from "pg";

import { conjuntoDoConsumo } from "../src/eventos/trabalhador_bullmq.ts";
import {
  eBaseOcupada,
  LIMITES_DA_CHAVE_DO_PEDIDO,
  LIMITES_DE_UM_PEDIDO,
  SAIDA_DA_LIGACAO_QUE_CAIU,
  sairQuandoCair,
  vigiarConjunto,
} from "../src/ligacoes_pg.ts";

/** Um *logger* que guarda os códigos que lhe chegam. */
function registo(): { codigos: string[]; excepcao(erro: unknown, codigo?: string): void } {
  const codigos: string[] = [];
  return { codigos, excepcao: (_erro, codigo) => void codigos.push(codigo ?? "") };
}

/** O erro que o `pg` emite quando o servidor fecha a ligação. */
const QUEDA = Object.assign(new Error("terminating connection due to administrator command"), { code: "57P01" });

describe("o veículo dos ensaios", () => {
  it("um pg.Client sem ouvinte lança no emit de error: é o que derruba o processo", () => {
    assert.throws(() => new pg.Client().emit("error", QUEDA), /terminating connection/);
  });

  it("e um pg.Pool também", () => {
    assert.throws(() => new pg.Pool().emit("error", QUEDA), /terminating connection/);
  });
});

describe("os limites de um pedido (KAM-539)", () => {
  /** O valor que outro ficheiro declara, lido de lá: se ele mudar, a conta refaz-se aqui. */
  const lido = (ficheiro: string, nome: string): number => {
    const achado = new RegExp(`${nome}(?:: Final)? = ([\\d_]+)`).exec(readFileSync(join(RAIZ, ficheiro), "utf8"));
    return Number(achado?.[1]?.replaceAll("_", ""));
  };

  it("cabem no prazo de quem faz o pedido", () => {
    const doAssistente = lido("services/agr/src/kamba_agr/tls/camada.py", "TIMEOUT_ESCRITA_POR_OMISSAO_MS");
    const doPainel = lido("services/onboarding-web/src/painel/comercio.ts", "TECTO_DO_COM_MS");
    const p = LIMITES_DE_UM_PEDIDO;
    assert.ok(p.lock_timeout > 1_000, "acima do deadlock_timeout");
    assert.ok(2 * p.lock_timeout < doAssistente, "as duas tentativas do createOrder");
    assert.ok(p.lock_timeout < doPainel);
    assert.ok(p.statement_timeout <= doAssistente);
    assert.ok(p.connectionTimeoutMillis > p.lock_timeout, "quem espera por uma ligação ainda é servido");
  });

  it("o segundo toque no painel espera mais do que o primeiro pode demorar", () => {
    const doPainel = (n: string) => lido("services/onboarding-web/src/painel/comercio.ts", n);
    const maior = Math.max(
      // Gravar um produto são até três chamadas seguidas.
      3 * doPainel("TECTO_DO_COM_MS"),
      doPainel("TECTO_DA_FICHA_MS"),
      doPainel("TECTO_DAS_VARIANTES_MS"),
      lido("services/onboarding-web/src/painel/pagamento.ts", "ESPERA_DA_CONFIRMACAO_MS"),
    );
    assert.ok(LIMITES_DA_CHAVE_DO_PEDIDO.lock_timeout > maior + LIMITES_DE_UM_PEDIDO.connectionTimeoutMillis + LIMITES_DE_UM_PEDIDO.lock_timeout);
    assert.ok(LIMITES_DA_CHAVE_DO_PEDIDO.idle_in_transaction_session_timeout > LIMITES_DA_CHAVE_DO_PEDIDO.lock_timeout);
  });

  it("só os limites contam como «a base está ocupada», e o pg ainda diz as duas frases que se lêem", () => {
    for (const code of ["55P03", "57014"]) assert.ok(eBaseOcupada(Object.assign(new Error("x"), { code })), code);
    for (const code of ["23505", "42501", "P0001"]) assert.ok(!eBaseOcupada(Object.assign(new Error("x"), { code })), code);
    assert.ok(!eBaseOcupada(new Error("outra coisa")) && !eBaseOcupada(null));
    const doPg = readFileSync(createRequire(createRequire(import.meta.url).resolve("pg")).resolve("pg-pool"), "utf8");
    for (const frase of ["timeout exceeded when trying to connect", "Connection terminated due to connection timeout"]) {
      assert.ok(doPg.includes(`'${frase}'`), frase);
      assert.ok(eBaseOcupada(new Error(frase)), frase);
    }
  });
});

describe("o Client de arranque: sairQuandoCair", () => {
  it("a queda regista o desfecho próprio e sai com 1, sem lançar", () => {
    const cliente = new pg.Client();
    const r = registo();
    const saidas: number[] = [];
    sairQuandoCair(cliente, "ligacao_da_base_caiu", r, (c) => saidas.push(c));

    assert.doesNotThrow(() => cliente.emit("error", QUEDA));
    assert.deepEqual(r.codigos, ["ligacao_da_base_caiu"]);
    assert.deepEqual(saidas, [SAIDA_DA_LIGACAO_QUE_CAIU]);
    assert.notEqual(SAIDA_DA_LIGACAO_QUE_CAIU, 0);
  });
});

describe("o pg.Pool: vigiarConjunto", () => {
  it("a queda de uma ligação parada sai do conjunto, e regista-se sem lançar", () => {
    const pool = new pg.Pool();
    const r = registo();
    vigiarConjunto(pool, "ligacao_perdida", r);

    assert.doesNotThrow(() => pool.emit("error", QUEDA));
    assert.deepEqual(r.codigos, ["ligacao_perdida"]);
  });

  it("a de uma emprestada sai do cliente, que leva o ouvinte quando nasce", () => {
    const pool = new pg.Pool();
    const r = registo();
    vigiarConjunto(pool, "ligacao_perdida", r);
    const cliente = new pg.Client();
    pool.emit("connect", cliente);

    assert.doesNotThrow(() => cliente.emit("error", QUEDA));
    assert.deepEqual(r.codigos, ["ligacao_perdida"]);
  });
});

describe("o Client da fábrica ligar: conjuntoDoConsumo", () => {
  /** Uma fábrica que abre `pg.Client` sem os ligar, e conta os abertos, os fechados e os que estão abertos. */
  function fabrica(): { abertos: pg.Client[]; fechados: pg.Client[]; ligar: () => Promise<pg.Client> } {
    const abertos: pg.Client[] = [];
    const fechados: pg.Client[] = [];
    return {
      abertos,
      fechados,
      ligar: async () => {
        const cliente = new pg.Client();
        const end = cliente.end.bind(cliente) as () => Promise<void>;
        (cliente as unknown as { end: () => Promise<void> }).end = () => {
          fechados.push(cliente);
          return end();
        };
        abertos.push(cliente);
        return cliente;
      },
    };
  }

  const assentar = (): Promise<void> => new Promise((pronto) => setImmediate(pronto));

  it("a queda de uma ligação parada não lança, e a entrega seguinte abre outra", async () => {
    const f = fabrica();
    const quedas: Error[] = [];
    const conjunto = conjuntoDoConsumo(f.ligar, (erro) => quedas.push(erro));

    const primeira = await conjunto.emprestar();
    primeira.devolver();
    const outraVez = await conjunto.emprestar();
    assert.equal(outraVez.bd, primeira.bd, "guardada entre entregas");
    outraVez.devolver();
    assert.doesNotThrow(() => primeira.bd.emit("error", QUEDA));
    assert.deepEqual(quedas, [QUEDA]);
    await assentar();
    assert.deepEqual(f.fechados, [primeira.bd], "a que caiu fecha-se");

    const segunda = await conjunto.emprestar();
    assert.notEqual(segunda.bd, primeira.bd);
  });

  it("a que cai emprestada não volta ao conjunto, e fecha-se uma vez", async () => {
    const f = fabrica();
    const conjunto = conjuntoDoConsumo(f.ligar);
    const uma = await conjunto.emprestar();
    assert.doesNotThrow(() => uma.bd.emit("error", QUEDA));
    uma.devolver();
    uma.devolver();
    await assentar();
    assert.deepEqual(f.fechados, [uma.bd]);
    assert.notEqual((await conjunto.emprestar()).bd, uma.bd);
  });

  it("a que se devolve estragada fecha-se, e dá a vaga a quem espera", async () => {
    const f = fabrica();
    const conjunto = conjuntoDoConsumo(f.ligar, undefined, { maximo: 1 });
    const uma = await conjunto.emprestar();
    const aEspera = conjunto.emprestar();
    uma.devolver(true);
    const outra = await aEspera;
    assert.notEqual(outra.bd, uma.bd);
    assert.deepEqual(f.fechados, [uma.bd]);
  });

  it("nunca passa do máximo nem empresta a mesma a dois, e serve por ordem de chegada", async () => {
    const f = fabrica();
    const conjunto = conjuntoDoConsumo(f.ligar, undefined, { maximo: 3 });
    const emUso = new Set<pg.Client>();
    const servidas: number[] = [];
    let pico = 0;
    await Promise.all(
      Array.from({ length: 16 }, async (_, i) => {
        const { bd, devolver } = await conjunto.emprestar();
        assert.ok(!emUso.has(bd), "duas entregas na mesma ligação");
        emUso.add(bd);
        servidas.push(i);
        pico = Math.max(pico, emUso.size);
        await assentar();
        emUso.delete(bd);
        devolver();
      }),
    );
    assert.equal(pico, 3);
    assert.equal(f.abertos.length, 3);
    assert.deepEqual(servidas, Array.from({ length: 16 }, (_, i) => i));
  });

  it("quem chega no instante em que abre um lugar não passa à frente de quem espera", async () => {
    const conjunto = conjuntoDoConsumo(fabrica().ligar, undefined, { maximo: 1 });
    const primeiro = await conjunto.emprestar();
    const servidos: string[] = [];
    const pedir = (nome: string): Promise<void> =>
      conjunto.emprestar().then(({ devolver }) => {
        servidos.push(nome);
        devolver();
      });
    const antigos = [pedir("A"), pedir("B")];
    primeiro.devolver();
    await Promise.all([...antigos, pedir("C")]);
    assert.deepEqual(servidos, ["A", "B", "C"]);
  });

  it("uma ligar() rejeitada não gasta a vaga, e quem espera tenta", async () => {
    let tentativas = 0;
    const conjunto = conjuntoDoConsumo(
      async () => {
        tentativas += 1;
        if (tentativas === 1) throw QUEDA;
        return new pg.Client();
      },
      undefined,
      { maximo: 1 },
    );
    const primeira = conjunto.emprestar();
    const segunda = conjunto.emprestar();
    await assert.rejects(primeira, /terminating connection/);
    assert.ok((await segunda).bd instanceof pg.Client);
    assert.equal(tentativas, 2);
  });

  it("uma parada fecha-se ao fim do prazo, e uma emprestada não", async (t) => {
    t.mock.timers.enable({ apis: ["setTimeout"] });
    const f = fabrica();
    const conjunto = conjuntoDoConsumo(f.ligar, undefined, { maximo: 2, paradaMs: 1_000 });
    const uma = await conjunto.emprestar();
    const outra = await conjunto.emprestar();
    uma.devolver();
    t.mock.timers.tick(999);
    assert.deepEqual(f.fechados, []);
    t.mock.timers.tick(1);
    assert.deepEqual(f.fechados, [uma.bd]);
    t.mock.timers.tick(10_000);
    assert.deepEqual(f.fechados, [uma.bd], "a emprestada fica");
    outra.devolver();
  });

  it("uma entrega que chega antes do fim do prazo fica com a ligação, e o prazo dela já não a fecha", async (t) => {
    t.mock.timers.enable({ apis: ["setTimeout"] });
    const f = fabrica();
    const conjunto = conjuntoDoConsumo(f.ligar, undefined, { paradaMs: 1_000 });
    const uma = await conjunto.emprestar();
    uma.devolver();
    t.mock.timers.tick(999);
    const seguinte = await conjunto.emprestar();
    assert.equal(seguinte.bd, uma.bd);
    t.mock.timers.tick(5_000);
    assert.deepEqual(f.fechados, []);
    // Devolvida outra vez, o prazo conta do princípio: um relógio esquecido fechava-a mais cedo.
    seguinte.devolver();
    t.mock.timers.tick(999);
    const terceira = await conjunto.emprestar();
    terceira.devolver();
    t.mock.timers.tick(1);
    assert.deepEqual(f.fechados, []);
  });

  it("o fechar fecha as paradas já, e as emprestadas quando voltam", async () => {
    const f = fabrica();
    const conjunto = conjuntoDoConsumo(f.ligar);
    const uma = await conjunto.emprestar();
    const outra = await conjunto.emprestar();
    uma.devolver();
    await conjunto.fechar();
    assert.deepEqual(f.fechados, [uma.bd]);
    outra.devolver();
    assert.deepEqual(f.fechados, [uma.bd, outra.bd]);
  });
});

describe("o criarTrabalhadores usa o conjuntoDoConsumo", () => {
  // Estático, porque o `criarTrabalhadores` quer um Redis: sem isto, um
  // trabalhador que voltasse a guardar a sua `ligar()` à mão passava os ensaios
  // de cima e ficava sem ouvinte e sem máximo.
  const texto = readFileSync(join(import.meta.dirname, "..", "src", "eventos", "trabalhador_bullmq.ts"), "utf8");
  const codigo = texto
    .split("\n")
    .filter((linha) => !/^\s*(?:\*|\/\/|\/\*)/.test(linha))
    .join("\n");

  it("a ligação de cada entrega vem de um só conjuntoDoConsumo", () => {
    assert.equal(codigo.match(/=\s*conjuntoDoConsumo\(ligar,/g)?.length, 1);
    assert.ok(codigo.indexOf("= conjuntoDoConsumo(ligar,") < codigo.indexOf("filas.map("), "um por consumidor, e não por fila");
  });

  it("e a ligar() só se chama dentro dele", () => {
    assert.equal(codigo.match(/\bligar\(\)/g)?.length, 1);
  });
});

// ---------------------------------------------------------------------------
// O inventário
// ---------------------------------------------------------------------------

const RAIZ = join(import.meta.dirname, "..", "..", "..");

/**
 * Onde se procura: o `src` de cada serviço e o do `core-ts`. Pasta a pasta, e
 * não `services/` recursivo, que descia aos `node_modules` e aos `.venv` e
 * levava minutos num volume montado.
 */
const PASTAS = [
  ...readdirSync(join(RAIZ, "services"), { withFileTypes: true })
    .filter((d) => d.isDirectory() && existsSync(join(RAIZ, "services", d.name, "src")))
    .map((d) => join("services", d.name, "src")),
  join("packages", "core-ts", "src"),
];

/**
 * As ligações que não levam ouvinte, cada uma com a razão. **Lista fechada**:
 * uma entrada que deixe de bater falha, como falha uma ligação nova sem ouvinte.
 *
 * - `ligar`: um `Client` da fábrica do `criarTrabalhadores`. O ouvinte está no
 *   `core-ts` (`conjuntoDoConsumo`), e o inventário confirma que o `new` está
 *   mesmo dentro de um `ligar: async () => {`.
 * - `uma_volta`: um `CronJob` ou um comando que vive uma volta; um erro faz o
 *   processo sair com 1, que é o que se quer.
 * - `finally`: uma ligação de arranque que se fecha no `finally`, antes de o
 *   processo levantar o resto.
 */
const EXCEPCOES: readonly { ficheiro: string; variavel: string; razao: "ligar" | "uma_volta" | "finally" }[] = [
  { ficheiro: "services/com/src/orders/varrer_prazo_do_dono.ts", variavel: "lote", razao: "uma_volta" },
  { ficheiro: "services/com/src/orders/varrer_prazo_do_dono.ts", variavel: "app", razao: "uma_volta" },
  { ficheiro: "services/com/src/orders/varrer_sem_referencia.ts", variavel: "lote", razao: "uma_volta" },
  { ficheiro: "services/com/src/orders/varrer_sem_referencia.ts", variavel: "app", razao: "uma_volta" },
  { ficheiro: "services/com/src/payments/consumidor.ts", variavel: "bd", razao: "finally" },
  { ficheiro: "services/com/src/payments/consumidor.ts", variavel: "operacao", razao: "finally" },
  { ficheiro: "services/com/src/payments/consumidor.ts", variavel: "cliente", razao: "ligar" },
  { ficheiro: "services/pay/src/sandbox_real.ts", variavel: "pool", razao: "uma_volta" },
  { ficheiro: "services/pay/src/server.ts", variavel: "cliente", razao: "ligar" },
  { ficheiro: "services/worker-canal/src/entrada.ts", variavel: "cliente", razao: "ligar" },
  { ficheiro: "services/worker-canal/src/entrada.ts", variavel: "deUmFicheiro", razao: "ligar" },
  { ficheiro: "services/worker-canal/src/entrada.ts", variavel: "deUmAviso", razao: "ligar" },
  { ficheiro: "services/worker-canal/src/consumidor.ts", variavel: "cliente", razao: "ligar" },
  { ficheiro: "services/onboarding-web/src/lote/processo.ts", variavel: "cliente", razao: "ligar" },
  { ficheiro: "services/onboarding-web/src/provisionamento/processo.ts", variavel: "cliente", razao: "ligar" },
];

type Excepcao = (typeof EXCEPCOES)[number];

/**
 * As ligações sem limite de espera por uma tranca, pela razão (KAM-466). **Lista fechada**: uma nova sem limite
 * falha, e uma que o ganhe também, para sair daqui. As dos serviços em Python estão em `docs/evidencia/KAM-466.md`.
 */
const SEM_LIMITE = {
  /** Um CronJob: o prazo da tarefa mata o Pod, e a volta seguinte recomeça. */
  "uma volta, com prazo da tarefa": [
    "services/com/src/indicadores/varrer.ts cliente",
    "services/com/src/lembretes/varrer.ts app",
    "services/com/src/lembretes/varrer.ts lote",
    "services/com/src/orders/varrer_prazo_do_dono.ts app",
    "services/com/src/orders/varrer_prazo_do_dono.ts lote",
    "services/com/src/orders/varrer_sem_referencia.ts app",
    "services/com/src/orders/varrer_sem_referencia.ts lote",
    "services/com/src/payments/verificar.ts cliente",
    "services/com/src/releitura/varrer.ts app",
    "services/com/src/releitura/varrer.ts batch",
  ],
  /** Lê uma vez as subscrições, ao arrancar, e fecha. */
  "leitura do arranque": ["services/com/src/payments/consumidor.ts operacao"],
  /** Lê as subscrições e repõe na fila eventos já publicados, à parte do consumo: parado, não prende mensagens. */
  "reconciliador": ["services/worker-canal/src/consumidor.ts operacao"],
  /** Reclama com `SKIP LOCKED`: não espera pela linha de outro. */
  "publicador do outbox": ["services/worker-canal/src/publicador.ts bd"],
  /** Criam a conta no Chatwoot e a ficha do dono; nenhuma mensagem de cliente passa por aqui. */
  "provisionamento de uma loja": [
    "services/onboarding-web/src/provisionamento.ts app",
    "services/onboarding-web/src/provisionamento.ts identidadeBd",
  ],
  "comando à mão": ["services/onboarding-web/src/atendimento.ts bd", "services/pay/src/sandbox_real.ts pool"],
} as const;

interface Ligacao {
  readonly ficheiro: string;
  readonly linha: number;
  readonly forma: "Client" | "Pool";
  /** `null` quando está conforme; senão, o que lhe falta. */
  readonly falta: string | null;
  readonly excepcao: Excepcao | null;
}

const NOVA = /new\s+(?:pg\.)?(Client|Pool)\(/g;
/** A variável de que o `new` é o valor: sem `;`, `{` nem `}` pelo meio. */
const DECLARACAO = /(?:const|let)\s+(\w+)\b[^;{}]*$/;
/** O `ligar: async () => {`, com comentários de linha até ao `const`. */
const ABRE_O_LIGAR = /ligar:\s*async\s*\(\)\s*=>\s*\{\s*(?:\/\/[^\n]*\n\s*)*$/;
/** Uma linha de comentário: o `new Client(` de uma *docstring* não é uma ligação. */
const COMENTARIO = /^\s*(?:\*|\/\/|\/\*)/;

/** As ligações de um ficheiro, e o que falta a cada uma. */
function inventariar(ficheiro: string, texto: string): Ligacao[] {
  const ligacoes = [...texto.matchAll(NOVA)].filter((m) => {
    const inicio = texto.lastIndexOf("\n", m.index) + 1;
    return !COMENTARIO.test(texto.slice(inicio, m.index));
  });
  return ligacoes.map((m) => {
    const forma = m[1] as "Client" | "Pool";
    const antes = texto.slice(0, m.index);
    const linha = antes.split("\n").length;
    const declaracao = DECLARACAO.exec(antes);
    if (declaracao === null) {
      return { ficheiro, linha, forma, falta: "sem variável onde pôr o ouvinte", excepcao: null };
    }
    const variavel = declaracao[1] ?? "";
    const excepcao = EXCEPCOES.find((e) => e.ficheiro === ficheiro && e.variavel === variavel) ?? null;
    if (excepcao !== null) {
      const dentro = excepcao.razao !== "ligar" || ABRE_O_LIGAR.test(antes.slice(0, declaracao.index));
      return { ficheiro, linha, forma, falta: dentro ? null : "excepção «ligar» fora de uma fábrica ligar", excepcao };
    }
    const ouvinte = forma === "Pool" ? "vigiarConjunto" : "sairQuandoCair";
    const chama = new RegExp(`\\b${ouvinte}\\(\\s*${variavel}\\s*,`).test(texto.slice(m.index));
    return { ficheiro, linha, forma, falta: chama ? null : `sem ${ouvinte}(${variavel}, …)`, excepcao: null };
  });
}

/** Os `.ts` de `services/*\/src` e do `core-ts/src`, com barras `/`. */
function fontes(): { ficheiro: string; texto: string }[] {
  const lidos: { ficheiro: string; texto: string }[] = [];
  for (const pasta of PASTAS) {
    for (const nome of readdirSync(join(RAIZ, pasta), { recursive: true, encoding: "utf8" })) {
      const ficheiro = join(pasta, nome).split(sep).join("/");
      if (!ficheiro.endsWith(".ts") || /\/(node_modules|dist)\//.test(ficheiro)) continue;
      lidos.push({ ficheiro, texto: readFileSync(join(RAIZ, ficheiro), "utf8") });
    }
  }
  return lidos;
}

describe("o inventário dos new Client( e new Pool(", () => {
  const ligacoes = fontes().flatMap(({ ficheiro, texto }) => inventariar(ficheiro, texto));

  it("leu a árvore, e não uma pasta vazia", () => {
    // 30 a 2026-12-08 (17 `Client` e 13 `Pool`). O piso fica abaixo, para não
    // avermelhar quando uma ligação sai; quase zero é ler a pasta errada.
    assert.ok(ligacoes.length >= 25, `só ${ligacoes.length} ligações`);
  });

  it("cada ligação tem o seu ouvinte, ou está na lista de excepções", () => {
    const sem = ligacoes.filter((l) => l.falta !== null).map((l) => `${l.ficheiro}:${l.linha} ${l.forma}: ${l.falta}`);
    assert.deepEqual(sem, []);
  });

  it("cada Pool diz o seu máximo, e não fica pela omissão do pg (KAM-494)", () => {
    const sem = fontes().flatMap(({ ficheiro, texto }) =>
      [...texto.matchAll(/^(?!\s*(?:\*|\/\/|\/\*)).*new (?:pg\.)?Pool\(([\s\S]*?)\);/gm)]
        .filter((m) => !/\bmax:|opcoesDoConjunto\(/.test(m[1] ?? ""))
        .map(() => ficheiro),
    );
    // Um comando que se corre à mão, uma volta de cada vez.
    assert.deepEqual(sem, ["services/pay/src/sandbox_real.ts"]);
  });

  it("cada ligação de um consumidor de eventos tem os limites de tempo (KAM-494)", () => {
    // As filas partilham poucas: uma consulta presa sem limite fica com o lugar das outras.
    const fabricas = fontes().flatMap(({ ficheiro, texto }) =>
      [...texto.matchAll(/\bligar: async \(\) => \{([\s\S]*?)return cliente;/g)].map((m) => ({ ficheiro, corpo: m[1] ?? "" })),
    );
    assert.equal(fabricas.length, 7, "uma por consumidor");
    assert.deepEqual(fabricas.filter((f) => !f.corpo.includes("...LIMITES_DO_CONSUMO")).map((f) => f.ficheiro), []);
  });

  it("cada ligação tem limite de espera, ou está na lista das que não o têm, com a razão (KAM-466)", () => {
    const sem = fontes().flatMap(({ ficheiro, texto }) =>
      [...texto.matchAll(/^(?!\s*(?:\*|\/\/|\/\*)).*?(\w+)\s*=[^=;\n]*\n?[^=;\n]*new (?:pg\.)?(?:Client|Pool)\(([\s\S]*?)\);/gm)]
        .filter((m) => !/\.\.\.(?:LIMITES_|limites\b)|\block_timeout:|opcoesDoConjunto\(/.test(m[2] ?? ""))
        .map((m) => `${ficheiro} ${m[1]}`),
    );
    assert.deepEqual(sem.sort(), Object.values(SEM_LIMITE).flat().sort());
  });

  it("cada excepção da lista ainda bate numa ligação", () => {
    const mortas = EXCEPCOES.filter((e) => !ligacoes.some((l) => l.excepcao === e)).map((e) => `${e.ficheiro} ${e.variavel}`);
    assert.deepEqual(mortas, []);
  });

  it("apanha um Pool só com o ouvinte do conjunto, um Client sem nenhum e um Pool com o de Client", () => {
    const texto = [
      "const pool = new pg.Pool({});",
      'pool.on("error", () => {});',
      "const bd = new Client({});",
      "await bd.connect();",
      "const outro = new Pool({});",
      'sairQuandoCair(outro, "x", log);',
    ].join("\n");
    assert.deepEqual(
      inventariar("services/x/src/y.ts", texto).map((l) => l.falta),
      ["sem vigiarConjunto(pool, …)", "sem sairQuandoCair(bd, …)", "sem vigiarConjunto(outro, …)"],
    );
  });

  it("e não conta o new Client( de um comentário", () => {
    const texto = "/**\n * Logo a seguir ao `new Client(`.\n */\n// e um new Pool( aqui\nconst x = 1;";
    assert.deepEqual(inventariar("services/x/src/y.ts", texto), []);
  });

  it("e uma excepção «ligar» fora de uma fábrica ligar", () => {
    const texto = "const cliente = new Client({});\nawait cliente.connect();";
    assert.deepEqual(
      inventariar("services/pay/src/server.ts", texto).map((l) => l.falta),
      ["excepção «ligar» fora de uma fábrica ligar"],
    );
  });
});
