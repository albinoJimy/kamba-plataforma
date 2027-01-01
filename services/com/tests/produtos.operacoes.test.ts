/**
 * O critério 6 e a idempotência do DoD do KAM-043, medidos sobre as operações.
 *
 * Duas coisas que nenhum dos outros ficheiros deste ticket mede:
 *
 *   critério 6   `price_quotes` só por actor `dono` autenticado, com
 *                `valida_ate`; cotação expirada não é aceite; o `getValidQuote`
 *                devolve a cotação válida **ou nada**
 *   DoD          «`publishProduct` e ajustes de stock repetidos não duplicam
 *                efeitos nem eventos»
 *
 * ## A base de ensaio **registra** o que lhe mandam, e é isso que a torna útil
 *
 * Uma base falsa que devolva linhas plausíveis prova que o código corre. O que
 * estes casos precisam de afirmar é o contrário: que em certas condições o
 * código **não escreve, não audita e não emite**. Por isso esta base guarda cada
 * chamada por categoria — escritas, auditorias, eventos — e as asserções são
 * sobre as contagens.
 *
 * O que ela **não** pode provar, e fica dito: que o `FOR UPDATE` serializa duas
 * transacções concorrentes. Isso é do motor, e um `Promise.all` em JavaScript
 * sobre um objecto em memória não tem transacções para serializar. A
 * idempotência que estes casos medem é a da **repetição** — a mesma chamada duas
 * vezes, em série —, que é a letra do DoD. A da concorrência é uma lacuna
 * nomeada na verificação do bloco: fecha-se com duas ligações a um PostgreSQL
 * real, como o `tests_servicos` faz para as mil paralelas, e este ticket não a
 * entrega.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  type ClienteSql,
  type Ctx,
} from "../src/port/index.ts";
import {
  ChamadaNaoPermitidaError,
  adaptadorRegisto,
  comRegisto,
  rascunhoDoDraft,
  type Dependencias,
} from "../src/adapters/registo_proprio/index.ts";
import {
  SQL_AUDITAR,
  SQL_EMITIR,
  TIPO_PRICE_CHANGED,
  TIPO_PRODUCT_CHANGED,
  TIPO_STOCK_ADJUSTED,
  TIPO_STOCK_LOW,
  aceitarCotacao,
  ajustarStock,
  emitirCotacao,
  getValidQuote,
  searchOffers,
} from "../src/produtos/index.ts";
import {
  SQL_ABRIR_CRIACAO,
  SQL_DESFAZER_CRIACAO,
  SQL_FECHAR_CRIACAO,
} from "../src/orders/consultas.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const CONTACTO = "0c0c0c0c-0c0c-4c0c-8c0c-0c0c0c0c0c0c";
/** O contacto Y, **do mesmo tenant**: é nele que o KAM-179 se mede. */
const OUTRO_CONTACTO = "0d0d0d0d-0d0d-4d0d-8d0d-0d0d0d0d0d0d";
const SKU = "arroz-5kg";
const AGORA = new Date("2026-11-02T12:00:00.000Z");

/** O que a base de ensaio viu, por categoria. */
interface Registo {
  readonly escritas: string[];
  readonly auditorias: unknown[][];
  readonly eventos: string[];
  /** Os parâmetros de cada consulta à `price_quotes` que não é `INSERT`. */
  readonly cotacoesPedidas: unknown[][];
}

interface Opcoes {
  /** A oferta existe? Se não, o `lerParaEscrita` devolve nada. */
  readonly oferta?: Partial<Record<string, unknown>> | null;
  /**
   * A linha de `price_quotes` que existe na base de ensaio, ou nada.
   *
   * **Leva `contact_id`**, e a base honra-o: ver a nota do `cliente`.
   */
  readonly cotacao?: Record<string, unknown> | null;
}

function base(opcoes: Opcoes = {}): {
  cliente: ClienteSql;
  visto: Registo;
} {
  const visto: Registo = {
    escritas: [],
    auditorias: [],
    eventos: [],
    cotacoesPedidas: [],
  };
  const oferta =
    opcoes.oferta === undefined
      ? {
          sku: SKU,
          nome: "Arroz 5 kg",
          preco_tipo: "fixo",
          preco_minor: "1250000",
          currency: "AOA",
          preco_atualizado_at: "2026-11-01T00:00:00.000Z",
          preco_valido_ate: null,
          stock_modo: "garantido",
          stock_verificado_at: "2026-11-02T11:00:00.000Z",
          estado: "publicado",
          categoria_restrita: null,
          categoria: "mercearia",
          atualizado_at: "2026-11-02T11:00:00.000Z",
        }
      : opcoes.oferta;

  const cliente: ClienteSql = {
    async query(sql: string, parametros: readonly unknown[] = []) {
      if (sql.includes("platform.tenants")) {
        return {
          rows: [{ existe: 1 }],
        };
      }
      if (sql.includes("audit_append")) {
        visto.auditorias.push([...parametros]);
        return { rows: [{}] };
      }
      if (sql.includes("evt_emitir")) {
        visto.eventos.push(String(parametros[0]));
        return { rows: [{ event_id: `evt-${visto.eventos.length}` }] };
      }
      if (sql.includes("platform.price_quotes")) {
        if (/^\s*INSERT/i.test(sql)) {
          visto.escritas.push("insert price_quotes");
          return {
            rows: [
              {
                id: "q1",
                sku: SKU,
                qty: 10,
                preco_total_minor: "12500000",
                currency: "AOA",
                valida_ate: "2026-11-03T12:00:00.000Z",
                estado: "emitida",
              },
            ],
          };
        }
        // **Esta base honra o `contact_id = $2`** (KAM-179), e é o que faz os
        // casos medirem a propriedade em vez da forma da assinatura. O `$1` é o
        // `tenant_id` que o repo-base injecta, pelo que o contacto é o `$2`.
        //
        // **E decide pelo texto do SQL, não pela posição do argumento.** A
        // primeira versão comparava `parametros[1]` com o `contact_id` da linha
        // e mais nada: ficava verde com o predicado **apagado** das duas
        // instruções, porque o SQL lhe era opaco — media a forma da chamada e
        // não o predicado, e o comentário aqui afirmava o contrário. Achado da
        // revisão adversarial, e é o mesmo defeito que esta casa já apanhou num
        // ensaio citado como prova de uma barreira. Sem o predicado no texto,
        // esta base faz o que o PostgreSQL faria: devolve a linha.
        visto.cotacoesPedidas.push([...parametros]);
        const linha = opcoes.cotacao;
        if (linha === null || linha === undefined) return { rows: [] };
        if (!/contact_id\s*=\s*\$2/.test(sql)) return { rows: [linha] };
        return {
          rows: parametros[1] === linha["contact_id"] ? [linha] : [],
        };
      }
      if (sql.includes("platform.offer_terms")) {
        if (/^\s*UPDATE/i.test(sql)) {
          visto.escritas.push("update offer_terms");
          return { rows: [{ sku: SKU, estado: "publicado", atualizado_at: "x" }] };
        }
        if (/^\s*INSERT/i.test(sql)) {
          visto.escritas.push("insert offer_terms");
          return { rows: [{ sku: SKU }] };
        }
        return { rows: oferta === null ? [] : [oferta] };
      }
      return { rows: [] };
    },
  };
  return { cliente, visto };
}

/** O anel do `segredo_intents`, que o adaptador exige desde o KAM-178. */
const ANEL: readonly [string, string | null] = [
  `v1:${Buffer.alloc(32, 7).toString("base64")}`,
  null,
];

function deps(cliente: ClienteSql): Dependencias {
  // O `anel` nao serve nenhum dos tres metodos do catalogo e e obrigatorio de
  // qualquer modo: sem ele o `listOrders` nao assina cursor e o `createOrder`
  // nao deriva chave, e um adaptador montado pela metade era um que falhava no
  // primeiro pedido em vez de no arranque.
  return { comTenant: async (_t, trabalho) => trabalho(cliente), anel: ANEL };
}

function ctx(kind: "agente" | "dono" | "sistema" | "ops" = "dono"): Ctx {
  return {
    tenantId: TENANT,
    actor: { kind, id: `actor-${kind}` },
    traceId: "trace-operacoes",
  };
}

// ----------------------------------------------- critério 6: as cotações

test("criterio 6: so um actor dono cria uma cotacao", async () => {
  for (const kind of ["agente", "sistema", "ops"] as const) {
    const { cliente, visto } = base();
    const resultado = await comRegisto(deps(cliente), ctx(kind), (r) =>
      emitirCotacao(
        r,
        {
          sku: SKU,
          qty: 10,
          contactId: CONTACTO,
          precoTotalMinor: 12_500_000n,
          validaAte: "2026-11-03T12:00:00.000Z",
        },
        AGORA,
      ),
    );
    assert.deepEqual(
      resultado,
      { tipo: "erro", erro: "VALIDATION_ERROR" },
      `o actor '${kind}' nao pode cotar`,
    );
    // **E não escreve nada.** Uma recusa que já tivesse inserido a linha era
    // uma recusa depois do facto.
    assert.deepEqual(visto.escritas, [], kind);
    assert.deepEqual(visto.auditorias, [], kind);
  }
});

test("criterio 6: o dono cria, e a cotacao fica auditada", async () => {
  const { cliente, visto } = base();
  const resultado = await comRegisto(deps(cliente), ctx("dono"), (r) =>
    emitirCotacao(
      r,
      {
        sku: SKU,
        qty: 10,
        contactId: CONTACTO,
        precoTotalMinor: 12_500_000n,
        validaAte: "2026-11-03T12:00:00.000Z",
      },
      AGORA,
    ),
  );
  assert.equal(resultado.tipo, "ok");
  assert.deepEqual(visto.escritas, ["insert price_quotes"]);
  // O `emitida_por` é o `actor.id` do `ctx` e **não** um argumento: com um
  // argumento, o chamador escrevia o id de outro dono na cotação.
  assert.equal(visto.auditorias.length, 1);
  assert.equal(visto.auditorias[0]?.[1], "owner");
  assert.equal(visto.auditorias[0]?.[2], "actor-dono");
  // **Uma cotação não emite evento de catálogo.** O preço dela não é o preço
  // publicado do produto, e um `catalog.price_changed` dizia ao DAT que o preço
  // da oferta mudou quando o que houve foi uma cotação para um cliente.
  assert.deepEqual(visto.eventos, []);
});

test("criterio 6: uma cotacao emitida ja vencida e recusada", async () => {
  // Aceitá-la deixava uma linha que o `getValidQuote` nunca devolve a ocupar a
  // tabela com a aparência de uma oferta feita ao cliente.
  for (const validaAte of [
    "2026-11-02T12:00:00.000Z", // === AGORA: a fronteira exacta
    "2026-11-01T00:00:00.000Z", // passado
    "nao-e-uma-hora",
  ]) {
    const { cliente, visto } = base();
    const resultado = await comRegisto(deps(cliente), ctx("dono"), (r) =>
      emitirCotacao(
        r,
        {
          sku: SKU,
          qty: 10,
          contactId: CONTACTO,
          precoTotalMinor: 12_500_000n,
          validaAte,
        },
        AGORA,
      ),
    );
    assert.deepEqual(
      resultado,
      { tipo: "erro", erro: "VALIDATION_ERROR" },
      validaAte,
    );
    assert.deepEqual(visto.escritas, [], validaAte);
  }
});

test("criterio 6: uma quantidade nula ou negativa e recusada", async () => {
  for (const qty of [0, -1, 1.5]) {
    const { cliente } = base();
    const resultado = await comRegisto(deps(cliente), ctx("dono"), (r) =>
      emitirCotacao(
        r,
        {
          sku: SKU,
          qty,
          contactId: CONTACTO,
          precoTotalMinor: 1n,
          validaAte: "2026-11-03T12:00:00.000Z",
        },
        AGORA,
      ),
    );
    assert.deepEqual(resultado, { tipo: "erro", erro: "VALIDATION_ERROR" }, String(qty));
  }
});

test("criterio 6: getValidQuote devolve nada quando nao ha, e nao um erro", async () => {
  // «Não há cotação» é uma **resposta** e não uma falha: o chamador que precisa
  // de uma recusa é o `createOrder` (KAM-046), que sabe o que fazer com a
  // ausência. Um erro obrigava-o a distinguir «não há» de «a ligação caiu».
  const { cliente } = base({ cotacao: null });
  const resultado = await comRegisto(deps(cliente), ctx(), (r) =>
    getValidQuote(r, CONTACTO, SKU, 10, AGORA),
  );
  assert.deepEqual(resultado, { tipo: "ok", valor: null });
});

test("criterio 6: getValidQuote devolve a cotacao viva, com o total em bigint", async () => {
  const { cliente } = base({
    cotacao: {
      id: "q1",
      contact_id: CONTACTO,
      sku: SKU,
      qty: 10,
      preco_total_minor: "12500000",
      currency: "AOA",
      valida_ate: "2026-11-03T12:00:00.000Z",
      estado: "emitida",
    },
  });
  const resultado = await comRegisto(deps(cliente), ctx(), (r) =>
    getValidQuote(r, CONTACTO, SKU, 10, AGORA),
  );
  assert.equal(resultado.tipo, "ok");
  if (resultado.tipo === "ok" && resultado.valor !== null) {
    // **`bigint` e não `number`.** O *driver* devolve o `bigint` do PostgreSQL
    // como `string` para não perder precisão, e é aqui que ele volta a ser
    // dinheiro.
    assert.equal(typeof resultado.valor.precoTotalMinor, "bigint");
    assert.equal(resultado.valor.precoTotalMinor, 12_500_000n);
    assert.equal(resultado.valor.qty, 10);
  }
});

test("criterio 6: getValidQuote recusa uma quantidade que nao e inteiro positivo", async () => {
  for (const qty of [0, -1, 2.5]) {
    const { cliente } = base();
    const resultado = await comRegisto(deps(cliente), ctx(), (r) =>
      getValidQuote(r, CONTACTO, SKU, qty, AGORA),
    );
    assert.deepEqual(resultado, { tipo: "erro", erro: "VALIDATION_ERROR" }, String(qty));
  }
});

// ------------------------- KAM-179: a cotação é do contacto a quem foi dada

test("KAM-179: X nao le a cotacao de Y, com o mesmo (sku, qty) e o mesmo tenant", async () => {
  // **O achado inteiro, num caso.** A cotação existe, está `emitida`, não
  // venceu, é do mesmo tenant e é do mesmo `(sku, qty)` — e é de **Y**. Antes do
  // predicado, X recebia-a, com o preço negociado para Y dentro dela; a RLS não
  // a escondia, porque os dois contactos são do mesmo tenant e a `tenant_iso`
  // deixa passar os dois.
  const { cliente, visto } = base({
    cotacao: {
      id: "q-de-y",
      contact_id: OUTRO_CONTACTO,
      sku: SKU,
      qty: 10,
      preco_total_minor: "9000000",
      currency: "AOA",
      valida_ate: "2026-11-03T12:00:00.000Z",
      estado: "emitida",
    },
  });
  const resultado = await comRegisto(deps(cliente), ctx(), (r) =>
    getValidQuote(r, CONTACTO, SKU, 10, AGORA),
  );
  assert.deepEqual(resultado, { tipo: "ok", valor: null });
  // E o contacto **chega à consulta** como `$2`, depois do `tenant_id` que o
  // repo-base injecta. Sem esta asserção, um dia em que o argumento se perdesse
  // a caminho da consulta dava o mesmo `null` por acaso.
  assert.deepEqual(visto.cotacoesPedidas, [
    [TENANT, CONTACTO, SKU, 10, AGORA.toISOString()],
  ]);
});

/**
 * Um `contactId` que o módulo não pode usar: vazio, só espaços, ou **malformado
 * sem ser vazio**.
 *
 * O terceiro grupo é o que importa, e entrou com a revisão adversarial: a
 * primeira versão deste ticket só recusava o vazio, pelo que um `uuid` truncado
 * ou com lixo **chegava à base** e o `22P02` do motor atravessava a porta como
 * excepção. A forma é a canónica do `eUuid`.
 */
const CONTACTOS_INUTILIZAVEIS = [
  "",
  "   ",
  "nao-e-um-uuid",
  "0c0c0c0c-0c0c-4c0c-8c0c",
  "0c0c0c0c0c0c4c0c8c0c0c0c0c0c0c0c",
  "0c0c0c0c-0c0c-4c0c-8c0c-0c0c0c0c0c0g",
  "' OR 1=1 --",
];

test("KAM-179: um contactId inutilizavel e VALIDATION_ERROR e nao ok(null)", async () => {
  // «Não há cotação para este cliente» e «o chamador não disse de que cliente se
  // trata» são coisas diferentes: responder `null` à segunda escondia o defeito
  // de quem chama por trás de uma resposta legítima. E recusa **antes** de falar
  // com a base.
  for (const contactId of CONTACTOS_INUTILIZAVEIS) {
    const { cliente, visto } = base();
    const resultado = await comRegisto(deps(cliente), ctx(), (r) =>
      getValidQuote(r, contactId, SKU, 10, AGORA),
    );
    assert.deepEqual(
      resultado,
      { tipo: "erro", erro: "VALIDATION_ERROR" },
      JSON.stringify(contactId),
    );
    assert.deepEqual(visto.cotacoesPedidas, [], JSON.stringify(contactId));
  }
});

test("KAM-179: X nao aceita a cotacao de Y, mesmo com o id dela na mao", async () => {
  // A escalada de leitura para escrita: o `getValidQuote` devolve o `id`, e sem
  // o predicado no `UPDATE` quem o tivesse punha a cotação de Y a `aceite`.
  // `NOT_FOUND` e não `TENANT_MISMATCH`, porque o tenant está certo e distinguir
  // os casos dava a quem chama um oráculo sobre cotações que não são suas.
  const { cliente } = base({
    cotacao: {
      id: "q-de-y",
      contact_id: OUTRO_CONTACTO,
      sku: SKU,
      qty: 10,
      preco_total_minor: "9000000",
      currency: "AOA",
      valida_ate: "2026-11-03T12:00:00.000Z",
      estado: "emitida",
    },
  });
  const resultado = await comRegisto(deps(cliente), ctx(), (r) =>
    aceitarCotacao(r, CONTACTO, "q-de-y", AGORA),
  );
  assert.deepEqual(resultado, { tipo: "erro", erro: "NOT_FOUND" });
});

test("KAM-179: um contactId inutilizavel nao aceita cotacao nenhuma, e nao chega a base", async () => {
  // A mesma propriedade do `getValidQuote`, na operação que **escreve** — e aqui
  // pesa mais: um `contact_id` que não casa por acaso em vez de por desenho é um
  // predicado cuja protecção muda com os dados.
  for (const contactId of CONTACTOS_INUTILIZAVEIS) {
    const { cliente, visto } = base({
      cotacao: {
        id: "q1",
        contact_id: CONTACTO,
        sku: SKU,
        qty: 10,
        preco_total_minor: "12500000",
        currency: "AOA",
        valida_ate: "2026-11-03T12:00:00.000Z",
        estado: "emitida",
      },
    });
    const resultado = await comRegisto(deps(cliente), ctx(), (r) =>
      aceitarCotacao(r, contactId, "q1", AGORA),
    );
    assert.deepEqual(
      resultado,
      { tipo: "erro", erro: "VALIDATION_ERROR" },
      JSON.stringify(contactId),
    );
    assert.deepEqual(visto.cotacoesPedidas, [], JSON.stringify(contactId));
  }
});

test("KAM-179: o dono dela aceita-a, e o predicado nao fecha o caminho legitimo", async () => {
  // A outra direcção, que é o que impede a correcção de ser «deixar de aceitar
  // cotações»: com o contacto certo, a mesma linha aceita-se.
  const { cliente } = base({
    cotacao: {
      id: "q1",
      contact_id: CONTACTO,
      sku: SKU,
      qty: 10,
      preco_total_minor: "12500000",
      currency: "AOA",
      valida_ate: "2026-11-03T12:00:00.000Z",
      estado: "emitida",
    },
  });
  const resultado = await comRegisto(deps(cliente), ctx(), (r) =>
    aceitarCotacao(r, CONTACTO, "q1", AGORA),
  );
  assert.deepEqual(resultado, { tipo: "ok", valor: undefined });
});

// ------------------------------------------------- DoD: a idempotência

test("DoD: publicar o que ja esta publicado nao escreve, nao audita e nao emite", async () => {
  // Sem isto, cada repetição emitia um `catalog.product_changed` e o IDX
  // reindexava por nada — e a linha de auditoria dizia que houve uma
  // publicação que não houve.
  const { cliente, visto } = base();
  const porta = adaptadorRegisto(deps(cliente), () => AGORA);
  const confirmacao = {
    actor: { kind: "dono", id: "msg-1" },
    em: "2026-11-01T10:00:00Z",
  } as const;

  const primeira = await porta.publishProduct(
    ctx(),
    { sku: SKU, registoId: null },
    confirmacao,
  );
  assert.deepEqual(primeira, { tipo: "ok", valor: undefined });
  assert.deepEqual(visto.escritas, []);
  assert.deepEqual(visto.auditorias, []);
  assert.deepEqual(visto.eventos, []);
});

test("DoD: publicar um rascunho escreve, audita e emite — uma vez de cada", async () => {
  const { cliente, visto } = base({
    oferta: {
      sku: SKU,
      nome: "Arroz 5 kg",
      preco_tipo: "fixo",
      preco_minor: "1250000",
      currency: "AOA",
      preco_atualizado_at: null,
      preco_valido_ate: null,
      stock_modo: "garantido",
      stock_verificado_at: null,
      estado: "rascunho",
      categoria_restrita: null,
      categoria: "mercearia",
      atualizado_at: "2026-11-02T11:00:00.000Z",
    },
  });
  const porta = adaptadorRegisto(deps(cliente), () => AGORA);
  const resultado = await porta.publishProduct(
    ctx(),
    { sku: SKU, registoId: null },
    { actor: { kind: "dono", id: "msg-1" }, em: "2026-11-01T10:00:00Z" },
  );
  assert.deepEqual(resultado, { tipo: "ok", valor: undefined });
  assert.deepEqual(visto.escritas, ["update offer_terms"]);
  assert.equal(visto.auditorias.length, 1);
  assert.deepEqual(visto.eventos, [TIPO_PRODUCT_CHANGED]);
  // **O actor auditado é quem chamou, e a confirmação vai no instantâneo.**
  //
  // A primeira versão gravava `confirmacao.actor.id` como `actor_id`, e a
  // revisão adversarial mostrou o custo: o `actor.id` de uma `OwnerConfirmation`
  // é o **id da mensagem** que confirmou, pelo que a linha ficava com um id de
  // mensagem no campo do actor e **quem chamou não era gravado em sítio nenhum**
  // — quem auditasse «as acções do actor X» não encontrava publicações.
  assert.equal(visto.auditorias[0]?.[1], "owner");
  assert.equal(visto.auditorias[0]?.[2], "actor-dono");
  // E o id da mensagem entra no texto resumido pelo `depois`, que é onde um id
  // de mensagem pertence.
  assert.equal(
    String(visto.auditorias[0]?.[7]).includes("msg-1"),
    true,
    "o id da confirmacao tem de entrar no instantaneo `depois`",
  );
});

test("criterio 4: um produto com categoria restrita nao publica", async () => {
  const { cliente, visto } = base({
    oferta: {
      sku: SKU,
      nome: "Produto restrito",
      preco_tipo: "fixo",
      preco_minor: "1000",
      currency: "AOA",
      preco_atualizado_at: null,
      preco_valido_ate: null,
      stock_modo: "garantido",
      stock_verificado_at: null,
      estado: "rascunho",
      categoria_restrita: "medicamentos",
      atualizado_at: "x",
    },
  });
  const porta = adaptadorRegisto(deps(cliente), () => AGORA);
  const resultado = await porta.publishProduct(
    ctx(),
    { sku: SKU, registoId: null },
    { actor: { kind: "dono", id: "msg-1" }, em: "2026-11-01T10:00:00Z" },
  );
  assert.deepEqual(resultado, { tipo: "erro", erro: "VALIDATION_ERROR" });
  assert.deepEqual(visto.escritas, []);
  assert.deepEqual(visto.eventos, []);
});

test("DoD: um upsert que nao muda nada nao escreve, nao audita e nao emite", async () => {
  // A repetição exacta do mesmo rascunho: o preço, o nome e o modo de stock são
  // os mesmos. **Nem o `UPDATE` corre.**
  //
  // A primeira versão corria-o — era uma instrução só — e a revisão adversarial
  // mostrou o que isso custava: o `atualizado_at` e o `preco_atualizado_at` eram
  // reescritos, pelo que o `OfferView.atualizadoAt` mudava sem nada ter mudado, e
  // a coluna que a `0028` documenta como «quando o preço foi posto» passava a
  // significar «quando alguém reescreveu o rascunho». A comparação passou a ser
  // **anterior** à escrita.
  const { cliente, visto } = base();
  const porta = adaptadorRegisto(deps(cliente), () => AGORA);
  const resultado = await porta.upsertProductDraft(ctx(), {
    sku: SKU,
    nome: "Arroz 5 kg",
    atributos: {
      preco_tipo: "fixo",
      preco_minor: 1_250_000,
      stock_modo: "garantido",
    },
  });
  assert.equal(resultado.tipo, "ok");
  assert.deepEqual(visto.escritas, [], "nada mudou: nao ha o que escrever");
  assert.deepEqual(visto.auditorias, [], "nada mudou: nao ha o que auditar");
  assert.deepEqual(visto.eventos, [], "nada mudou: nao ha o que anunciar");
});

test("DoD: um upsert que muda **so** o preco_valido_ate audita e emite", async () => {
  // **O caso que a revisão adversarial encontrou.** O `preco_valido_ate` não
  // entrava na comparação do preço: passá-lo de nulo para uma data mudava a
  // linha, fazia o `getOfferView` passar a ler `a_partir_de` com aviso (critério
  // 3) e **não** emitia `catalog.price_changed` nem escrevia `audit_log` — uma
  // alteração do preço citável sem rasto, contra o critério 5.
  const { cliente, visto } = base();
  const porta = adaptadorRegisto(deps(cliente), () => AGORA);
  const resultado = await porta.upsertProductDraft(ctx(), {
    sku: SKU,
    nome: "Arroz 5 kg",
    atributos: {
      preco_tipo: "fixo",
      preco_minor: 1_250_000, // o mesmo
      stock_modo: "garantido", // o mesmo
      preco_valido_ate: "2026-11-01T00:00:00.000Z", // era nulo
    },
  });
  assert.equal(resultado.tipo, "ok");
  assert.deepEqual(visto.escritas, ["update offer_terms"]);
  assert.equal(visto.auditorias.length, 1, "o preco mudou: audita");
  assert.equal(visto.auditorias[0]?.[3], "price.update");
  assert.deepEqual(
    [...visto.eventos].sort(),
    [TIPO_PRICE_CHANGED, TIPO_PRODUCT_CHANGED].sort(),
  );
});

test("DoD: um upsert que muda o preco audita e emite exactamente uma vez cada", async () => {
  const { cliente, visto } = base();
  const porta = adaptadorRegisto(deps(cliente), () => AGORA);
  const resultado = await porta.upsertProductDraft(ctx(), {
    sku: SKU,
    nome: "Arroz 5 kg",
    atributos: {
      preco_tipo: "fixo",
      preco_minor: 1_500_000, // era 1 250 000
      stock_modo: "garantido",
    },
  });
  assert.equal(resultado.tipo, "ok");
  assert.equal(visto.auditorias.length, 1, "uma linha de auditoria");
  assert.equal(visto.auditorias[0]?.[3], "price.update");
  // Dois eventos e não um, e são de tipos diferentes: o preço mudou
  // (`catalog.price_changed`, que vai para o DAT) e o produto mudou
  // (`catalog.product_changed`, que vai para o IDX). Um só não servia os dois
  // consumidores, e o do IDX **não leva preço**.
  assert.deepEqual(
    [...visto.eventos].sort(),
    [TIPO_PRICE_CHANGED, TIPO_PRODUCT_CHANGED].sort(),
  );
});

test("criterio 5: um ajuste de stock audita e emite, e o stock.low entra abaixo do limiar", async () => {
  const { cliente, visto } = base();
  const resultado = await comRegisto(deps(cliente), ctx(), (r) =>
    ajustarStock(r, { sku: SKU, qty: 3, motivo: "ajuste_do_dono" }),
  );
  assert.equal(resultado.tipo, "ok");
  assert.equal(visto.auditorias.length, 1);
  assert.equal(visto.auditorias[0]?.[3], "stock.adjust");
  // Três está abaixo do limiar de cinco (*proposta*), logo saem os dois.
  assert.deepEqual(visto.eventos, [TIPO_STOCK_ADJUSTED, TIPO_STOCK_LOW]);
});

test("sem a COM_STOCK_DO_DONO, um ajuste de stock repetido duplica: nao ha quantidade com que comparar", async () => {
  // Com a flag desligada a quantidade nao se escreve, e dois ajustes iguais nao se
  // distinguem. Cortar quando o `stock_modo` nao muda engolia o caso comum, o dono a
  // corrigir a quantidade. Com ela ligada a repeticao nao faz nada, e quem o prova
  // e o `db/tests_produtos/test_stock_do_dono.py` (KAM-390).
  const { cliente, visto } = base();
  for (const _tentativa of [1, 2]) {
    const resultado = await comRegisto(deps(cliente), ctx(), (r) =>
      ajustarStock(r, { sku: SKU, qty: 3, motivo: "ajuste_do_dono" }),
    );
    assert.equal(resultado.tipo, "ok");
  }
  assert.equal(visto.auditorias.length, 2, "duas linhas de auditoria, hoje");
  assert.deepEqual(visto.eventos, [
    TIPO_STOCK_ADJUSTED,
    TIPO_STOCK_LOW,
    TIPO_STOCK_ADJUSTED,
    TIPO_STOCK_LOW,
  ]);
});

test("criterio 5: acima do limiar o stock.low nao sai", async () => {
  const { cliente, visto } = base();
  const resultado = await comRegisto(deps(cliente), ctx(), (r) =>
    ajustarStock(r, { sku: SKU, qty: 50, motivo: "conferencia" }),
  );
  assert.equal(resultado.tipo, "ok");
  assert.deepEqual(visto.eventos, [TIPO_STOCK_ADJUSTED]);
});

test("KAM-434: com unidades reservadas, o limiar mede o que sobra para vender", async () => {
  const { cliente, visto } = base({
    oferta: {
      sku: SKU, nome: "Arroz 5 kg", preco_tipo: "fixo", preco_minor: "1250000", currency: "AOA",
      stock_modo: "garantido", stock_quantidade: "9", stock_reservada: "4", estado: "publicado",
    },
  });
  const comStock: ClienteSql = {
    query: async (sql, parametros) =>
      sql.includes("stock_declarar") ? { rows: [{ ok: true }] } : cliente.query(sql, parametros),
  };
  const resultado = await comRegisto({ ...deps(comStock), stockDoDono: true }, ctx(), (r) =>
    ajustarStock(r, { sku: SKU, qty: 6, motivo: "ajuste_do_dono" }),
  );
  assert.equal(resultado.tipo, "ok");
  assert.deepEqual(visto.eventos, [TIPO_STOCK_ADJUSTED, TIPO_STOCK_LOW]);
});

test("criterio 5: um ajuste sobre uma oferta que nao existe nao audita nem emite", async () => {
  const { cliente, visto } = base({ oferta: null });
  const resultado = await comRegisto(deps(cliente), ctx(), (r) =>
    ajustarStock(r, { sku: SKU, qty: 3, motivo: "ajuste_do_dono" }),
  );
  assert.deepEqual(resultado, { tipo: "erro", erro: "NOT_FOUND" });
  assert.deepEqual(visto.auditorias, []);
  assert.deepEqual(visto.eventos, []);
});

test("criterio 5: uma quantidade negativa ou fraccionada e recusada antes de escrever", async () => {
  for (const qty of [-1, 2.5]) {
    const { cliente, visto } = base();
    const resultado = await comRegisto(deps(cliente), ctx(), (r) =>
      ajustarStock(r, { sku: SKU, qty, motivo: "ajuste_do_dono" }),
    );
    assert.deepEqual(resultado, { tipo: "erro", erro: "VALIDATION_ERROR" }, String(qty));
    assert.deepEqual(visto.escritas, [], String(qty));
  }
});

// ------------------------------------- critério 2: a porta devolve onze campos

test("criterio 2: o getOfferView da porta devolve os onze campos do contrato", async () => {
  // Os `avisos` do critério 3 são o duodécimo e **não** saem pela porta: o §3.39
  // do dicionário fecha a `OfferView` em onze (seis até ao KAM-331, emenda
  // 1.172; nove até ao KAM-334, emenda 1.175). Quem os quer chama o módulo.
  const { cliente } = base();
  const porta = adaptadorRegisto(deps(cliente), () => AGORA);
  const resultado = await porta.getOfferView(ctx(), SKU);
  assert.equal(resultado.tipo, "ok");
  if (resultado.tipo === "ok") {
    assert.deepEqual(Object.keys(resultado.valor).sort(), [
      "atualizadoAt",
      "currency",
      "disponibilidade",
      "nome",
      "precoDisplay",
      "precoMinor",
      "precoTipo",
      "sku",
      "stockModo",
      "stockQuantidade",
      "stockReservada",
    ]);
  }
});

test("criterio 2: um rascunho nao se oferece a um cliente", async () => {
  // O `getOfferView` é a vista que o agente cita. Um rascunho citado era um
  // preço à frente de um cliente sem o dono o ter publicado — o critério 4 ao
  // contrário.
  const { cliente } = base({
    oferta: {
      sku: SKU,
      nome: "Arroz 5 kg",
      preco_tipo: "fixo",
      preco_minor: "1250000",
      currency: "AOA",
      preco_atualizado_at: null,
      preco_valido_ate: null,
      stock_modo: "garantido",
      stock_verificado_at: null,
      estado: "rascunho",
      categoria_restrita: null,
      atualizado_at: "x",
    },
  });
  const porta = adaptadorRegisto(deps(cliente), () => AGORA);
  const resultado = await porta.getOfferView(ctx(), SKU);
  assert.deepEqual(resultado, { tipo: "erro", erro: "NOT_FOUND" });
});

// ------------------------------------------- a barreira do `Registo.emitir`

test("o Registo.emitir recusa qualquer coisa que nao sejam as duas chamadas", async () => {
  // **O canário da barreira do achado 9 da revisão adversarial.** Sem este
  // caso, o embrulho era uma frase: a revisão mostrou que um ticket futuro
  // escrevia `r.emitir.query("SELECT * FROM product …")` e saía sem filtro de
  // tenant, sem o contador de recusas e — no Registo da opção B — **sem RLS
  // atrás**.
  const { cliente } = base();
  await comRegisto(deps(cliente), ctx(), async (r) => {
    for (const sql of [
      "SELECT * FROM product WHERE sku = $1",
      "SELECT * FROM platform.offer_terms",
      // E o contorno óbvio: o nome da função dentro de um comentário. É por
      // isto que a comparação é por igualdade com a constante e não por
      // `includes`.
      "SELECT * FROM product; -- platform.evt_emitir",
    ]) {
      await assert.rejects(
        () => r.emitir.query(sql, []),
        ChamadaNaoPermitidaError,
        sql,
      );
    }
  });
});

test("o Registo.emitir deixa passar as duas chamadas, e so as duas", async () => {
  // O caminho legítimo. **Sem ele, o caso de cima ficava verde sobre um embrulho
  // que recusava tudo** — e era o que os dois ficheiros que dependem dele
  // descobriam no primeiro evento real. É a terceira vez neste repositório que
  // um caso do uso correcto é que apanha a barreira demasiado estreita.
  const { cliente, visto } = base();
  await comRegisto(deps(cliente), ctx(), async (r) => {
    await r.emitir.query(SQL_EMITIR, [
      TIPO_PRODUCT_CHANGED,
      1,
      TENANT,
      "product",
      SKU,
      JSON.stringify({ sku: SKU, estado: "rascunho" }),
      "P0",
      ["transacao"],
    ]);
    await r.emitir.query(SQL_AUDITAR, [
      TENANT,
      "owner",
      "o-dono",
      "price.update",
      "offer_terms",
      SKU,
      null,
      "x",
    ]);
  });
  assert.deepEqual(visto.eventos, [TIPO_PRODUCT_CHANGED]);
  assert.equal(visto.auditorias.length, 1);
});

test("o Registo.emitir deixa passar o savepoint da criacao (KAM-279)", async () => {
  // **O defeito que o circuito com o servidor real apanhou.** A criação abre,
  // desfaz e fecha o *savepoint* `com_criacao` pelo `emitir`, e com a lista nas
  // quatro chamadas de função toda a criação pela API interna morria com 500 —
  // os ensaios da saga não o viam, porque o duplo do `emitir` não tem a barreira.
  // Mede-se pelas constantes do módulo das encomendas e não por cópias delas.
  const { cliente } = base();
  const passados: string[] = [];
  const espiao: ClienteSql = {
    async query(sql: string, parametros: readonly unknown[] = []) {
      passados.push(sql);
      return cliente.query(sql, parametros);
    },
  };
  await comRegisto(deps(espiao), ctx(), async (r) => {
    for (const sql of [SQL_ABRIR_CRIACAO, SQL_DESFAZER_CRIACAO, SQL_FECHAR_CRIACAO]) {
      await r.emitir.query(sql, []);
    }
  });
  assert.deepEqual(
    passados.filter((sql) => /SAVEPOINT/.test(sql)),
    [SQL_ABRIR_CRIACAO, SQL_DESFAZER_CRIACAO, SQL_FECHAR_CRIACAO],
  );
  assert.deepEqual(
    [SQL_ABRIR_CRIACAO, SQL_DESFAZER_CRIACAO, SQL_FECHAR_CRIACAO],
    [
      "SAVEPOINT com_criacao",
      "ROLLBACK TO SAVEPOINT com_criacao",
      "RELEASE SAVEPOINT com_criacao",
    ],
    "as tres cadeias sao estas, com o nome fixo",
  );
});

test("o Registo.emitir recusa o que so se parece com o savepoint da criacao", async () => {
  // **A lista compara por igualdade de texto, e não por prefixo.** Outro nome,
  // outro comando de transacção, uma segunda instrução colada a um savepoint
  // legítimo, espaços ou caixa diferentes: tudo recusado, e nada chega à base.
  const { cliente } = base();
  const passados: string[] = [];
  const espiao: ClienteSql = {
    async query(sql: string, parametros: readonly unknown[] = []) {
      passados.push(sql);
      return cliente.query(sql, parametros);
    },
  };
  await comRegisto(deps(espiao), ctx(), async (r) => {
    for (const sql of [
      "SAVEPOINT outro",
      "SAVEPOINT com_criacao2",
      "ROLLBACK TO SAVEPOINT com_rereserva",
      "RELEASE SAVEPOINT com_criacao; SELECT * FROM platform.offer_terms",
      `${SQL_ABRIR_CRIACAO} `,
      " SAVEPOINT com_criacao",
      "savepoint com_criacao",
      "ROLLBACK",
      "COMMIT",
      "SET LOCAL ROLE kamba_batch",
    ]) {
      await assert.rejects(() => r.emitir.query(sql, []), ChamadaNaoPermitidaError, sql);
    }
  });
  assert.deepEqual(
    passados.filter((sql) => /SAVEPOINT|ROLLBACK|COMMIT|ROLE/i.test(sql)),
    [],
  );
});

// --------------------------------- critério 6: a cotação vencida nao se aceita

test("criterio 6: aceitar uma cotacao vencida nao a aceita", async () => {
  // **O achado 2 da revisão adversarial.** O `SQL_ACEITAR_COTACAO` filtrava só
  // por `estado = 'emitida'`, e isso não bastava precisamente pela razão que o
  // módulo escreve em todo o lado: a expiração é por `valida_ate` e não pelo
  // estado, pelo que uma cotação de Janeiro com `estado='emitida'` passava a
  // `aceite` em Novembro.
  //
  // A base de ensaio devolve zero linhas, que é o que o predicado novo faz
  // contra uma vencida. O que este caso afirma é que a assinatura **leva o
  // instante**: sem ele não há terceiro parâmetro, e o teste nem compilava — que
  // é a forma de o tipo guardar a correcção.
  const { cliente } = base({ cotacao: null });
  const resultado = await comRegisto(deps(cliente), ctx(), (r) =>
    aceitarCotacao(r, CONTACTO, "q1", AGORA),
  );
  assert.deepEqual(resultado, { tipo: "erro", erro: "NOT_FOUND" });
});

// --------------------------------------------- critério 8: a pesquisa mínima

test("criterio 8: um termo vazio devolve nada, e nao o catalogo inteiro", async () => {
  // A mesma propriedade do ISO-10 noutra superfície: um filtro vazio não lista
  // o catálogo inteiro. E recusa **antes** de falar com a base.
  const { cliente } = base();
  for (const termo of ["", "   ", "\t"]) {
    const resultado = await comRegisto(deps(cliente), ctx(), (r) =>
      searchOffers(r, termo),
    );
    assert.deepEqual(
      resultado,
      { tipo: "ok", valor: [] },
      JSON.stringify(termo),
    );
  }
});

// ------------------------------------------ KAM-200: a limitação de T&S na base

/**
 * O *trigger* da revisão `0067` recusa com `23514` um produto novo e a primeira
 * publicação de uma loja com `limitacao` de T&S em vigor. O COM é um dos dois
 * escritores do catálogo, e tem de devolver uma **recusa de domínio** — e não
 * uma excepção, que o agente leria como avaria. A recusa da base mede-se no
 * `db/tests/test_trust_schema.py` (`TestLimitacaoDoCatalogo`).
 */
function comLimitacao(cliente: ClienteSql): ClienteSql {
  return {
    async query(sql: string, parametros: readonly unknown[] = []) {
      if (/INSERT INTO platform\.offer_terms/.test(sql) || /SET estado = 'publicado'/.test(sql)) {
        throw Object.assign(
          new Error("loja com limitacao de Trust & Safety em vigor: sem produtos nem listas novos"),
          { code: "23514" },
        );
      }
      return cliente.query(sql, parametros);
    },
  } as ClienteSql;
}

test("KAM-200: com limitação de T&S, um produto novo é recusa de domínio, sem evento", async () => {
  const { cliente, visto } = base({ oferta: null });
  const porta = adaptadorRegisto(deps(comLimitacao(cliente)), () => AGORA);
  const resultado = await porta.upsertProductDraft(ctx(), {
    sku: "novo-sob-limitacao",
    nome: "Produto novo",
    atributos: { preco_tipo: "fixo", preco_minor: 1000, stock_modo: "garantido" },
  });
  assert.deepEqual(resultado, { tipo: "erro", erro: "VALIDATION_ERROR" });
  assert.deepEqual(visto.eventos, []);
});

test("KAM-200: com limitação de T&S, a primeira publicação é recusa de domínio, sem evento", async () => {
  const { cliente, visto } = base({
    oferta: {
      sku: SKU,
      nome: "Rascunho",
      preco_tipo: "fixo",
      preco_minor: "1000",
      currency: "AOA",
      preco_atualizado_at: null,
      preco_valido_ate: null,
      stock_modo: "garantido",
      stock_verificado_at: null,
      estado: "rascunho",
      categoria_restrita: null,
      atualizado_at: "x",
    },
  });
  const porta = adaptadorRegisto(deps(comLimitacao(cliente)), () => AGORA);
  const resultado = await porta.publishProduct(
    ctx(),
    { sku: SKU, registoId: null },
    { actor: { kind: "dono", id: "msg-1" }, em: "2026-11-01T10:00:00Z" },
  );
  assert.deepEqual(resultado, { tipo: "erro", erro: "VALIDATION_ERROR" });
  assert.deepEqual(visto.eventos, []);
  assert.deepEqual(visto.auditorias, []);
});

// ------------------------------------------ KAM-209: a categoria da oferta

/** Uma base que regista o texto e os parâmetros de cada escrita na oferta. */
function baseQueGuarda(oferta: Record<string, unknown> | null) {
  const escritas: { sql: string; parametros: readonly unknown[] }[] = [];
  const cliente: ClienteSql = {
    async query(sql: string, parametros: readonly unknown[] = []) {
      if (sql.includes("platform.tenants")) return { rows: [{ existe: 1 }] };
      if (sql.includes("audit_append")) return { rows: [{}] };
      if (sql.includes("evt_emitir")) return { rows: [{ event_id: "evt" }] };
      if (sql.includes("platform.offer_terms")) {
        if (/^\s*(UPDATE|INSERT)/i.test(sql)) {
          escritas.push({ sql, parametros: [...parametros] });
          return { rows: [{ sku: SKU, estado: "rascunho", atualizado_at: "x" }] };
        }
        return { rows: oferta === null ? [] : [oferta] };
      }
      return { rows: [] };
    },
  };
  return { cliente, escritas };
}

const RASCUNHO_SEM_CATEGORIA = {
  sku: SKU,
  nome: "Arroz 5 kg",
  preco_tipo: "fixo",
  preco_minor: "1250000",
  currency: "AOA",
  preco_atualizado_at: null,
  preco_valido_ate: null,
  stock_modo: "garantido",
  stock_verificado_at: null,
  estado: "rascunho",
  categoria_restrita: null,
  categoria: null,
  atualizado_at: "2026-11-02T11:00:00.000Z",
};

/** O `upsertProductDraft` pela porta, com os termos fixos de um arroz e a categoria pedida. */
async function rascunhoPelaPorta(cliente: ClienteSql, extra: { readonly categoria?: string }, precoMinor = 1_250_000) {
  const porta = adaptadorRegisto(deps(cliente), () => AGORA);
  return porta.upsertProductDraft(ctx(), {
    sku: SKU,
    nome: "Arroz 5 kg",
    ...extra,
    atributos: { preco_tipo: "fixo", preco_minor: precoMinor, stock_modo: "garantido" },
  });
}

test("KAM-630: um rascunho com preco a zero e VALIDATION_ERROR, antes de escrever", async () => {
  const { cliente, escritas } = baseQueGuarda(null);
  assert.deepEqual(await rascunhoPelaPorta(cliente, { categoria: "moda" }, 0), { tipo: "erro", erro: "VALIDATION_ERROR" });
  assert.deepEqual(escritas, []);
});

test("KAM-209: sem categoria nao se publica, e nada se escreve", async () => {
  const { cliente, visto } = base({ oferta: RASCUNHO_SEM_CATEGORIA });
  const porta = adaptadorRegisto(deps(cliente), () => AGORA);
  const resultado = await porta.publishProduct(
    ctx(),
    { sku: SKU, registoId: null },
    { actor: { kind: "dono", id: "msg-1" }, em: "2026-11-01T10:00:00Z" },
  );
  assert.deepEqual(resultado, { tipo: "erro", erro: "VALIDATION_ERROR" });
  assert.deepEqual(visto.escritas, []);
  assert.deepEqual(visto.eventos, []);
});

test("KAM-209: o rascunho novo leva a categoria da lista para o INSERT", async () => {
  const { cliente, escritas } = baseQueGuarda(null);
  const r = await rascunhoPelaPorta(cliente, { categoria: "moda" });
  assert.equal(r.tipo, "ok");
  const insercao = escritas.find((e) => /^\s*INSERT/i.test(e.sql));
  assert.ok(insercao !== undefined);
  assert.match(insercao.sql, /categoria/);
  assert.ok(insercao.parametros.includes("moda"));
});

test("KAM-209: uma categoria fora da lista e VALIDATION_ERROR, antes de escrever", async () => {
  for (const categoria of ["vestuario", "Moda", "", "outras"]) {
    const { cliente, escritas } = baseQueGuarda(null);
    const r = await rascunhoPelaPorta(cliente, { categoria });
    assert.deepEqual(r, { tipo: "erro", erro: "VALIDATION_ERROR" }, categoria);
    assert.deepEqual(escritas, [], categoria);
  }
});

test("KAM-209: um rascunho sem categoria guarda a que a oferta tem, e mudar a categoria escreve", async () => {
  const { cliente, escritas } = baseQueGuarda({ ...RASCUNHO_SEM_CATEGORIA, categoria: "mercearia" });
  // O mesmo rascunho sem categoria: nada muda, nada se escreve.
  assert.equal((await rascunhoPelaPorta(cliente, {})).tipo, "ok");
  assert.equal(escritas.length, 0);
  // Outra categoria: escreve, e o último parâmetro (`$9`) é ela.
  assert.equal((await rascunhoPelaPorta(cliente, { categoria: "beleza" })).tipo, "ok");
  assert.equal(escritas.length, 1);
  assert.equal(escritas[0]?.parametros.at(-1), "beleza");
});

test("KAM-454: o nome e a categoria deixam uma linha, o modo do stock a dele, e o mesmo valor nenhuma", async () => {
  const casos: readonly [Record<string, unknown>, readonly string[]][] = [
    [{}, []],
    [{ nome: "Arroz agulha" }, ["product.update"]],
    [{ categoria: "beleza" }, ["product.update"]],
    [{ nome: "Arroz agulha", categoria: "beleza" }, ["product.update"]],
    [{ atributos: { preco_tipo: "fixo", preco_minor: 1_250_000, stock_modo: "indicativo" } }, ["stock.adjust"]],
    [
      { nome: "Arroz agulha", atributos: { preco_tipo: "fixo", preco_minor: 1_300_000, stock_modo: "indicativo" } },
      ["price.update", "product.update", "stock.adjust"],
    ],
  ];
  for (const [muda, esperadas] of casos) {
    const { cliente, visto } = base();
    const r = await adaptadorRegisto(deps(cliente), () => AGORA).upsertProductDraft(ctx(), {
      sku: SKU,
      nome: "Arroz 5 kg",
      atributos: { preco_tipo: "fixo", preco_minor: 1_250_000, stock_modo: "garantido" },
      ...muda,
    });
    assert.equal(r.tipo, "ok");
    assert.deepEqual(visto.auditorias.map((a) => a[3]), esperadas, JSON.stringify(muda));
  }
});

test("KAM-454: um nome nao consegue fingir outro campo nem outro separador no texto do resumo", async () => {
  const { cliente, visto } = base();
  const nome = 'A",categoria=beleza\u001fB';
  await adaptadorRegisto(deps(cliente), () => AGORA).upsertProductDraft(ctx(), {
    sku: SKU, nome, atributos: { preco_tipo: "fixo", preco_minor: 1_250_000, stock_modo: "garantido" },
  });
  const texto = String(visto.auditorias[0]?.at(-1));
  assert.equal(texto.split("\u001f").length, 5);
  assert.ok(texto.includes('nome="A\\",categoria=beleza\\u001fB"'), texto);
});

test("KAM-209: o rascunhoDoDraft le a categoria do ProductDraft", () => {
  const atributos = { preco_tipo: "fixo", preco_minor: "100" };
  assert.equal(rascunhoDoDraft({ sku: "a", nome: "b", categoria: "moda", atributos })?.categoria, "moda");
  assert.equal(rascunhoDoDraft({ sku: "a", nome: "b", categoria: "vestuario", atributos }), null);
  const semCategoria = rascunhoDoDraft({ sku: "a", nome: "b", categoria: null, atributos });
  assert.ok(semCategoria !== null && !("categoria" in semCategoria));
});
