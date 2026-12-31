/**
 * O módulo `orders` sem base de dados: o grafo, os payloads e a `transition`.
 *
 * «Unit: grafo de estados, derivação de `numero_publico`, regras de
 * reconciliação» — os Testes Requeridos do bloco. Dois dos três estão aqui; a
 * derivação do `numero_publico` **não**, e a razão é que ela não existe em
 * TypeScript: é `platform.order_numero_publico()`, e mede-se contra o motor em
 * `db/tests_encomendas/test_invariantes.py` (dez mil gerações, o alfabeto de
 * Crockford e os trinta e dois símbolos). Reimplementá-la aqui para a poder
 * medir aqui era criar uma segunda fonte para o número que o PAY mostra ao
 * cliente.
 *
 * O que está aqui é o que não precisa de PostgreSQL: o predicado do grafo sobre
 * uma lista de transições, a forma dos cinco payloads contra os contratos
 * publicados, e as decisões que a `transition` toma **antes** de chegar à base.
 * O que precisa — os três *triggers*, o CAS sob concorrência, a RLS, o registo
 * *append-only* — está em `db/tests_encomendas/`, contra um PostgreSQL real.
 *
 * **O cliente falso não é uma base falsa.** Ele devolve as linhas que o teste
 * lhe der e grava o SQL que recebeu: serve para medir *que decisão* o módulo
 * toma e *que texto* envia, nunca para afirmar que o texto funciona. Essa
 * afirmação é do gate 8, que corre as mesmas constantes contra o motor.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { validarPayload } from "@kamba/core-ts/eventos";

import { CAUSA_DA_RECONCILIACAO } from "../src/orders/contrato.ts";
import {
  CorreccaoRecusada,
  EMISSOES,
  SQL_TRANSITAR,
  darVolta,
  pagamentoAutenticado,
  payloadDeCancelada,
  payloadDeCriada,
  payloadDeEntregue,
  payloadDeExpirada,
  payloadDePaga,
  payloadDeExcepcao,
  payloadDeReembolsoPedido,
  reconciliar,
  transicaoPermitida,
  transition,
  type Aberta,
  type Correccao,
  type EncomendaFotografada,
  type Encomendas,
  type Fotografia,
  type LinhaDaEncomenda,
  type Transicao,
} from "../src/orders/index.ts";

/** As doze do núcleo, como a revisão `0030` as semeia. */
const NUCLEO: readonly Transicao[] = [
  { de: "criada", para: "aguarda_pagamento", flag: null },
  { de: "criada", para: "cancelada", flag: null },
  { de: "aguarda_pagamento", para: "paga", flag: null },
  { de: "aguarda_pagamento", para: "pendente_confirmacao", flag: null },
  { de: "aguarda_pagamento", para: "expirada", flag: null },
  { de: "pendente_confirmacao", para: "paga", flag: null },
  { de: "pendente_confirmacao", para: "aguarda_pagamento", flag: null },
  { de: "expirada", para: "aguarda_pagamento", flag: null },
  { de: "expirada", para: "cancelada", flag: null },
  { de: "paga", para: "entregue", flag: null },
  { de: "paga", para: "em_entrega", flag: "COM_DELIVERY_ENABLED" },
  { de: "em_entrega", para: "entregue", flag: "COM_DELIVERY_ENABLED" },
];

const LINHAS: readonly LinhaDaEncomenda[] = [
  {
    sku: "arroz-5kg",
    nome: "Arroz 5 kg",
    qty: 1,
    precoMinor: 1_250_000n,
    precoTipo: "fixo",
    origemPreco: "offer_terms",
  },
];

const TENANT = "3f1c2a9e-0d4b-4e55-9a7c-1b2c3d4e5f60";
const ENCOMENDA = "9b2f6c1a-7e3d-4c80-b5a1-2d9e8f7a6b50";
const CONTACTO = "7c1d5e3a-2b4f-4a6c-8d0e-1f2a3b4c5d6e";

/** O cliente falso: devolve o que se lhe der e guarda o que recebeu. */
function clienteFalso(respostas: Record<string, unknown>[][] = []) {
  const vistas: { sql: string; valores: readonly unknown[] }[] = [];
  let n = 0;
  return {
    vistas,
    cliente: {
      async query(sql: string, valores: readonly unknown[] = []) {
        vistas.push({ sql, valores });
        const rows = respostas[n++] ?? [];
        // O `rowCount` vai porque o `ClienteSql` o declara — e declara-o porque
        // o `checkCeiling` do `ten` o exige. Ver a nota do `contrato.ts`.
        return { rows, rowCount: rows.length };
      },
    },
  };
}

/** O `Encomendas` falso, com o `repo` e a porta estreita separados. */
function encomendas(
  respostasDoRepo: Record<string, unknown>[][],
  respostasDaPorta: Record<string, unknown>[][] = [[{ de: "criada", para: "aguarda_pagamento", flag: null }]],
  actorKind: "agente" | "dono" | "sistema" | "ops" = "ops",
): { e: Encomendas; repo: ReturnType<typeof clienteFalso>; porta: ReturnType<typeof clienteFalso> } {
  const repo = clienteFalso(respostasDoRepo);
  const porta = clienteFalso(respostasDaPorta);
  const inseridos: Record<string, unknown>[] = [];
  return {
    repo,
    porta,
    e: {
      ctx: { tenantId: TENANT, actor: { kind: actorKind, id: "a-1" }, traceId: "t-1" },
      repo: {
        tenantId: TENANT,
        async noTenant(sql: string, valores: readonly unknown[] = []) {
          const { rows } = await repo.cliente.query(sql, valores);
          return rows;
        },
        async inserirNoTenant(insercao) {
          inseridos.push({ ...insercao.valores });
          return [];
        },
      },
      emitir: porta.cliente,
      agora: () => new Date("2026-11-03T10:00:00.000Z"),
    },
  };
}

// ------------------------------------------------------------------- o grafo

test("o predicado do grafo aceita as doze do núcleo", () => {
  for (const t of NUCLEO) {
    const ligadas = t.flag === null ? [] : [t.flag];
    assert.equal(
      transicaoPermitida(NUCLEO, t.de, t.para, ligadas),
      true,
      `${t.de} -> ${t.para}`,
    );
  }
});

test("as duas da bandeira não passam com ela desligada", () => {
  assert.equal(transicaoPermitida(NUCLEO, "paga", "em_entrega", []), false);
  assert.equal(transicaoPermitida(NUCLEO, "em_entrega", "entregue", []), false);
});

test("um par que não está no grafo não passa, com bandeira ou sem ela", () => {
  // Os quatro estados do KAM-050 não são destino de nada no núcleo.
  for (const para of ["em_disputa", "entrega_falhada", "reembolsada"] as const) {
    assert.equal(transicaoPermitida(NUCLEO, "paga", para, []), false);
    assert.equal(
      transicaoPermitida(NUCLEO, "paga", para, ["COM_DELIVERY_ENABLED"]),
      false,
      "a bandeira liga as linhas que existem, não cria linhas",
    );
  }
});

test("o pagamento tardio e a disputa não estão no núcleo (são KAM-050)", () => {
  assert.equal(transicaoPermitida(NUCLEO, "expirada", "paga", []), false);
  assert.equal(transicaoPermitida(NUCLEO, "paga", "reembolso_pendente", []), false);
  assert.equal(transicaoPermitida(NUCLEO, "entregue", "reembolso_pendente", []), false);
});

// ----------------------------------------------------------------- payloads

test("os sete payloads passam o `validarPayload` dos contratos publicados", () => {
  const casos: [string, number, Record<string, unknown>][] = [
    [
      EMISSOES.criada.tipo,
      EMISSOES.criada.versao,
      payloadDeCriada(
        ENCOMENDA,
        CONTACTO,
        "K7H3Q9",
        "pme",
        1_250_000n,
        "AOA",
        "levantamento",
        LINHAS,
        null,
      ),
    ],
    [
      EMISSOES.paga.tipo,
      EMISSOES.paga.versao,
      payloadDePaga(ENCOMENDA, 1_250_000n, "AOA", "provider_autenticado"),
    ],
    [
      EMISSOES.expirada.tipo,
      EMISSOES.expirada.versao,
      payloadDeExpirada(ENCOMENDA, "2026-11-04T14:03:11.482Z"),
    ],
    [EMISSOES.cancelada.tipo, EMISSOES.cancelada.versao, payloadDeCancelada(ENCOMENDA, "ttl")],
    [
      EMISSOES.entregue.tipo,
      EMISSOES.entregue.versao,
      payloadDeEntregue(ENCOMENDA, "cliente"),
    ],
    // Os dois do KAM-050, contra os contratos que ele publica.
    [
      EMISSOES.excepcao.tipo,
      EMISSOES.excepcao.versao,
      payloadDeExcepcao(
        ENCOMENDA,
        "pagamento_tardio_sem_stock",
        "0192f3a4-9c2d-7e3f-8a41-5b6c7d8e9fa0",
      ),
    ],
    [
      EMISSOES.reembolso.tipo,
      EMISSOES.reembolso.versao,
      payloadDeReembolsoPedido(ENCOMENDA, "pagamento_duplicado", 1_250_000n, "AOA"),
    ],
  ];
  for (const [tipo, versao, payload] of casos) {
    validarPayload(tipo, versao, payload);
  }
});

test("o `order.created` projecta as linhas e não despeja o snapshot", () => {
  const payload = payloadDeCriada(
    ENCOMENDA,
    CONTACTO,
    "K7H3Q9",
    "pme",
    1_250_000n,
    "AOA",
    "levantamento",
    LINHAS,
    null,
  );
  assert.deepEqual(payload["linhas"], [
    { sku: "arroz-5kg", qty: 1, preco_minor: 1_250_000 },
  ]);
  // O `nome` fica de fora: é texto que o dono escreveu, e o contrato tem
  // `additionalProperties: false` — despejar o snapshot era um envelope
  // recusado.
  assert.equal(JSON.stringify(payload).includes("Arroz"), false);
});

test("o `expira_at` vai ausente e não nulo quando não há reserva", () => {
  const payload = payloadDeCriada(
    ENCOMENDA,
    CONTACTO,
    "K7H3Q9",
    "pme",
    1n,
    "AOA",
    "levantamento",
    LINHAS,
    null,
  );
  assert.equal("expira_at" in payload, false);
});

test("um valor acima do inteiro seguro lança em vez de perder precisão", () => {
  assert.throws(
    () => payloadDePaga(ENCOMENDA, 2n ** 60n, "AOA", "provider_autenticado"),
    RangeError,
  );
});

// -------------------------------------------------------------- a transição

test("`paga` exige actor `sistema`, causa do PAY e `evento_id`", () => {
  const ctx = { tenantId: TENANT, actor: { kind: "sistema" as const, id: "s" }, traceId: "t" };
  assert.equal(
    pagamentoAutenticado(ctx, { causa: "payment.confirmed", eventoId: "ev-1" }),
    true,
  );
  assert.equal(
    pagamentoAutenticado(ctx, { causa: "payment.confirmed", eventoId: null }),
    false,
    "sem evento é recusado — é o critério 3 à letra",
  );
  assert.equal(
    pagamentoAutenticado(ctx, { causa: "reconciliacao", eventoId: "ev-1" }),
    false,
    "nem a reconciliação: o espelho não se auto-autoriza",
  );
  assert.equal(
    pagamentoAutenticado(
      { ...ctx, actor: { kind: "dono", id: "d" } },
      { causa: "payment.confirmed", eventoId: "ev-1" },
    ),
    false,
    "actor `dono`, mesmo com evento: quem fala pelo PAY é o sistema",
  );
});

test("uma transição para `paga` por `dono` é recusada antes de chegar à base", async () => {
  const { e, repo } = encomendas([], [], "dono");
  const r = await transition(e, {
    orderId: ENCOMENDA,
    para: "paga",
    expectedVersion: 1,
    causa: { causa: "dono_declara" },
  });
  assert.deepEqual(r, { tipo: "erro", erro: "VALIDATION_ERROR" });
  assert.deepEqual(repo.vistas, [], "nem a leitura chegou a sair");
});

test("uma versão antiga devolve `conflito` com o estado relido, e não erro", async () => {
  // **O actor é `sistema`**, e não é detalhe: o destino é `paga`, e com um actor
  // `ops` a recusa vinha do critério 3 — `VALIDATION_ERROR` antes de a leitura
  // sair — e o ensaio media a guarda do pagamento em vez do conflito de versão.
  // Medido no *gate* 4, que o apanhou vermelho.
  const { e } = encomendas(
    [
      [
        {
          id: ENCOMENDA,
          numero_publico: "K7H3Q9",
          estado: "aguarda_pagamento",
          version: 5,
          total_minor: "1250000",
          currency: "AOA",
          expira_at: null,
          paga_via: null,
          entrega_confirmada_por: null,
        },
      ],
    ],
    [],
    "sistema",
  );
  const r = await transition(e, {
    orderId: ENCOMENDA,
    para: "paga",
    expectedVersion: 1,
    causa: { causa: "payment.confirmed", eventoId: "ev-1" },
  });
  assert.equal(r.tipo, "conflito");
  if (r.tipo !== "conflito") return;
  assert.equal(r.estado.version, 5);
  assert.equal(r.estado.estado, "aguarda_pagamento");
});

test("o CAS sem linhas relê e devolve `conflito` (nunca força)", async () => {
  const linha = {
    id: ENCOMENDA,
    numero_publico: "K7H3Q9",
    estado: "criada",
    version: 1,
    total_minor: "1250000",
    currency: "AOA",
    expira_at: null,
    paga_via: null,
    entrega_confirmada_por: null,
  };
  const { e, repo } = encomendas([
    [linha], // SQL_LER
    [], // SQL_TRANSITAR: zero linhas, outra ganhou
    [{ ...linha, estado: "aguarda_pagamento", version: 2 }], // a releitura
  ]);
  const r = await transition(e, {
    orderId: ENCOMENDA,
    para: "aguarda_pagamento",
    expectedVersion: 1,
    causa: { causa: "charge.issued" },
  });
  assert.equal(r.tipo, "conflito");
  if (r.tipo !== "conflito") return;
  assert.equal(r.estado.version, 2);
  // Três idas ao repo e **não** quatro: ler, tentar, reler. Uma quarta era
  // uma segunda tentativa, que é o que o §6.2 chama «forçar».
  assert.equal(repo.vistas.length, 3);
  assert.equal(repo.vistas[1]?.sql, SQL_TRANSITAR);
});

// ---------------------------------------- KAM-204: o papel vem do `ctx`

const PAGA = {
  id: ENCOMENDA,
  numero_publico: "K7H3Q9",
  estado: "paga",
  version: 4,
  total_minor: "1250000",
  currency: "AOA",
  entregue_at: null,
  expira_at: null,
  paga_via: "provider_autenticado",
  entrega_confirmada_por: null,
};

test("`entregue` por `ops` é recusado antes do CAS: o ops não declara entregas", async () => {
  const { e, repo } = encomendas([[PAGA]]);
  const r = await transition(e, {
    orderId: ENCOMENDA,
    para: "entregue",
    expectedVersion: 4,
    causa: { causa: "levantamento" },
  });
  assert.deepEqual(r, { tipo: "erro", erro: "VALIDATION_ERROR" });
  assert.ok(!repo.vistas.some((v) => v.sql === SQL_TRANSITAR), "nao chegou ao CAS");
});

for (const [kind, papel] of [
  ["dono", "dono"],
  ["agente", "cliente"],
  ["sistema", "estafeta"],
] as const) {
  test(`\`entregue\` por ${kind} grava o papel ${papel}, e o instante não vai`, async () => {
    const { e, repo } = encomendas(
      [[PAGA], [{ ...PAGA, estado: "entregue", version: 5, entrega_confirmada_por: papel }]],
      [[{ de: "paga", para: "entregue", flag: null }], [{ event_id: "ev-entregue" }]],
      kind,
    );
    const r = await transition(e, {
      orderId: ENCOMENDA,
      para: "entregue",
      expectedVersion: 4,
      causa: { causa: "levantamento" },
    });
    assert.equal(r.tipo, "ok");
    const cas = repo.vistas.find((v) => v.sql === SQL_TRANSITAR);
    assert.ok(cas, "chegou ao CAS");
    // `$8` é o papel; não há parâmetro do instante, que é da base (`0071`). O
    // repo falso não acrescenta o tenant (`$1`), pelo que o `$8` é o índice 6.
    assert.equal(cas.valores[6], papel);
    assert.equal(cas.valores.length, 8);
    assert.ok(!SQL_TRANSITAR.includes("entregue_at"));
  });
}

test("`pendente_confirmacao` lê o tecto manual do entitlement, e recusa sem ele", async () => {
  const linha = {
    id: ENCOMENDA,
    numero_publico: "K7H3Q9",
    estado: "aguarda_pagamento",
    version: 2,
    total_minor: "1250000",
    currency: "AOA",
    expira_at: null,
    paga_via: null,
    entrega_confirmada_por: null,
  };
  // A porta estreita responde ao `SQL_TECTO` do `ten`: `tecto` nulo é «nenhum
  // módulo activo declara a chave», e isso **recusa** — «sem tecto» não quer
  // dizer «sem limite» (critério 2 do KAM-009).
  const semTecto = encomendas([[linha]], [[{ tecto: null }]], "dono");
  assert.deepEqual(
    await transition(semTecto.e, {
      orderId: ENCOMENDA,
      para: "pendente_confirmacao",
      expectedVersion: 2,
      causa: { causa: "dono_declara" },
    }),
    { tipo: "erro", erro: "VALIDATION_ERROR" },
  );

  // Com tecto acima do total, passa — e o grafo é consultado depois do tecto.
  const comTecto = encomendas(
    [[linha], [{ ...linha, estado: "pendente_confirmacao", version: 3 }]],
    [
      [{ tecto: "5000000" }],
      [{ de: "aguarda_pagamento", para: "pendente_confirmacao", flag: null }],
    ],
    "dono",
  );
  const r = await transition(comTecto.e, {
    orderId: ENCOMENDA,
    para: "pendente_confirmacao",
    expectedVersion: 2,
    causa: { causa: "dono_declara" },
  });
  assert.equal(r.tipo, "ok");

  // E com o total acima do tecto, recusa.
  const acima = encomendas(
    [[{ ...linha, total_minor: "9000000" }]],
    [[{ tecto: "5000000" }]],
    "dono",
  );
  assert.deepEqual(
    await transition(acima.e, {
      orderId: ENCOMENDA,
      para: "pendente_confirmacao",
      expectedVersion: 2,
      causa: { causa: "dono_declara" },
    }),
    { tipo: "erro", erro: "VALIDATION_ERROR" },
  );
});

test("uma encomenda que não existe dá `NOT_FOUND`", async () => {
  const { e } = encomendas([[]]);
  const r = await transition(e, {
    orderId: ENCOMENDA,
    para: "cancelada",
    expectedVersion: 1,
    causa: { causa: "cliente_cancela" },
  });
  assert.deepEqual(r, { tipo: "erro", erro: "NOT_FOUND" });
});

test("um `orderId` que não é UUID não chega à base", async () => {
  const { e, repo } = encomendas([]);
  const r = await transition(e, {
    orderId: "nao-e-uuid",
    para: "cancelada",
    expectedVersion: 1,
    causa: { causa: "cliente_cancela" },
  });
  assert.deepEqual(r, { tipo: "erro", erro: "VALIDATION_ERROR" });
  assert.deepEqual(repo.vistas, []);
});

// ---------------------------------------------------------- a reconciliação
//
// O que a base decide (a fotografia, as trancas, as correcções a sério) está em
// `db/tests_encomendas/test_reconciliacao.py`, com o `Job` de produção a correr.

function fotografada(mudancas: Partial<EncomendaFotografada> = {}): EncomendaFotografada {
  return {
    orderId: ENCOMENDA,
    estado: "aguarda_pagamento",
    totalMinor: 1_250_000n,
    entregaMinor: 0n,
    linhas: [{ sku: "arroz-5kg", qty: 1, precoMinor: 1_250_000n, origemPreco: "offer_terms" }],
    activas: [{ lineNo: 0, sku: "arroz-5kg", qty: 1 }],
    ultimoEstado: "aguarda_pagamento",
    ...mudancas,
  };
}

const vistas = (mudancas: Partial<EncomendaFotografada>, contadores: Fotografia["contadores"] = []) =>
  reconciliar({ encomendas: [fotografada(mudancas)], contadores }).map((d) => [d.tipo, d.detalhe.sentido, d.detalhe.correccao]);

test("reconciliação: o que está certo não dá divergência, em todos os estados", () => {
  const semReservas = { activas: [] };
  const certas: Partial<EncomendaFotografada>[] = [
    {},
    { estado: "pendente_confirmacao", ultimoEstado: "pendente_confirmacao" },
    // Uma `criada` tem o stock guardado (KAM-279), menos a que espera pela loja.
    { estado: "criada", ultimoEstado: null },
    { estado: "criada", ultimoEstado: null, ...semReservas },
    ...(["paga", "expirada", "cancelada", "entregue", "reembolsada"] as const).map((estado) => ({
      estado,
      ultimoEstado: estado,
      ...semReservas,
    })),
    // Uma linha que saiu de dois pontos de stock (KAM-391), e o preço de uma cotação, que é o da linha toda.
    {
      linhas: [{ sku: "arroz-5kg", qty: 3, precoMinor: 1_000_000n, origemPreco: "cotacao_dono" }],
      activas: [
        { lineNo: 0, sku: "arroz-5kg", qty: 2 },
        { lineNo: 0, sku: "arroz-5kg", qty: 1 },
      ],
      entregaMinor: 250_000n,
    },
  ];
  for (const certa of certas) assert.deepEqual(vistas(certa), [], JSON.stringify(certa.estado));
});

test("regra 3: o total que não é a soma só alerta; as reservas que não são as linhas refazem-se", () => {
  assert.deepEqual(vistas({ totalMinor: 1n }), [["divergencia_de_linhas", "total", null]]);
  assert.deepEqual(vistas({ entregaMinor: 1n }), [["divergencia_de_linhas", "total", null]]);
  // Só se resolve cancelando-a, e aí deixa de contar: o total é imutável.
  assert.deepEqual(vistas({ totalMinor: 1n, estado: "cancelada", ultimoEstado: "cancelada", activas: [] }), []);
  const refazer = [["divergencia_de_linhas", "reservas", "refazer"]];
  assert.deepEqual(vistas({ activas: [{ lineNo: 0, sku: "arroz-5kg", qty: 2 }] }), refazer);
  assert.deepEqual(vistas({ activas: [{ lineNo: 0, sku: "outro", qty: 1 }] }), refazer);
  assert.deepEqual(vistas({ activas: [{ lineNo: 1, sku: "arroz-5kg", qty: 1 }] }), refazer);
});

test("regra 4: liberta-se a que morreu, consome-se a que se pagou, e refaz-se a que falta", () => {
  for (const estado of ["cancelada", "expirada"] as const) {
    assert.deepEqual(vistas({ estado, ultimoEstado: estado }), [["reserva_sem_encomenda", "reserva_sem_estado", "libertar"]]);
  }
  // Tudo o que vem depois do pagamento: libertar punha à venda o que o cliente já pagou.
  for (const estado of ["paga", "em_entrega", "entregue", "em_disputa", "reembolso_pendente", "reembolsada"] as const) {
    assert.deepEqual(vistas({ estado, ultimoEstado: estado }), [["reserva_sem_encomenda", "reserva_sem_estado", "consumir"]]);
  }
  for (const estado of ["aguarda_pagamento", "pendente_confirmacao"] as const) {
    assert.deepEqual(vistas({ estado, ultimoEstado: estado, activas: [] }), [["reserva_sem_encomenda", "estado_sem_reserva", "refazer"]]);
  }
});

test("regra 4: o contador do artigo vem antes das encomendas", () => {
  assert.deepEqual(vistas({ activas: [] }, [{ sku: "arroz-5kg", contador: 1, reservas: 4 }]), [
    ["reserva_sem_encomenda", "contador", "acertar_contador"],
    ["reserva_sem_encomenda", "estado_sem_reserva", "refazer"],
  ]);
  // Descê-lo punha à venda: antes da `0094`, o que está a mais são unidades já pagas.
  assert.deepEqual(vistas({}, [{ sku: "arroz-5kg", contador: 4, reservas: 1 }]), [["reserva_sem_encomenda", "contador", null]]);
});

test("uma encomenda com linhas que não se lêem só alerta, e ainda larga o stock se morreu", () => {
  assert.deepEqual(vistas({ linhas: null }), [["divergencia_de_linhas", "linhas_ilegiveis", null]]);
  assert.deepEqual(vistas({ linhas: null, activas: [] }), [
    ["divergencia_de_linhas", "linhas_ilegiveis", null],
    ["reserva_sem_encomenda", "estado_sem_reserva", null],
  ]);
  assert.deepEqual(vistas({ linhas: null, estado: "cancelada", ultimoEstado: "cancelada" }), [["reserva_sem_encomenda", "reserva_sem_estado", "libertar"]]);
});

test("regra 5: o estado que não é o do último registo só alerta: vence o `orders_mirror`", () => {
  assert.deepEqual(vistas({ ultimoEstado: "criada" }), [["estado_divergente", "registo", null]]);
  assert.deepEqual(vistas({ ultimoEstado: null }), [["estado_divergente", "registo", null]]);
});

test("todo o `detalhe` leva a causa `reconciliacao`, serializa-se e não leva dado pessoal", () => {
  const foto = {
    encomendas: [fotografada({ totalMinor: 1n, activas: [], ultimoEstado: null })],
    contadores: [{ sku: "arroz-5kg", contador: 2, reservas: 0 }],
  };
  const chaves = new Set<string>();
  for (const d of reconciliar(foto)) {
    assert.equal(d.detalhe["causa"], CAUSA_DA_RECONCILIACAO);
    for (const chave of Object.keys(JSON.parse(JSON.stringify(d.detalhe)))) chaves.add(chave);
  }
  assert.deepEqual(
    [...chaves].sort(),
    ["causa", "contador", "correccao", "estado", "registo", "reservas", "sentido", "sku", "soma", "total"],
  );
});

test("a volta: uma loja que falha não pára as outras, e uma recusa esperada não é uma falha", async () => {
  const falhas: string[] = [];
  const vistasNaVolta: string[] = [];
  let transaccoes = 0;
  const divergente = (id: string, correccao: Correccao): Aberta => ({
    issueId: id,
    tipo: "reserva_sem_encomenda",
    orderId: ENCOMENDA,
    detalhe: { sentido: id, correccao },
  });
  const r = await darVolta(["sem-base", "boa"], {
    // Um duplo da transacção, e não da base: a primeira de cada loja é a que regista.
    noTenant: async <T>(loja: string): Promise<T> => {
      if (loja === "sem-base") throw new Error("base");
      transaccoes += 1;
      if (transaccoes === 1) {
        return [divergente("a", null), divergente("b", "libertar"), divergente("c", "refazer"), divergente("d", "consumir")] as T;
      }
      if (transaccoes === 2) return "so_alerta" as T;
      if (transaccoes === 3) return "corrigida" as T;
      if (transaccoes === 4) throw new CorreccaoRecusada("reservar: OUT_OF_STOCK");
      throw new Error("rebentou");
    },
    observar: (_loja, d, desfecho) => vistasNaVolta.push(`${d.issueId} ${desfecho}`),
    falhou: (loja, erro) => falhas.push(`${loja} ${(erro as Error).message}`),
  });
  assert.deepEqual(r, { corrigidas: 1, porCorrigir: 2, falhadas: 2 });
  assert.deepEqual(vistasNaVolta, ["a por_corrigir", "b corrigida", "c por_corrigir"]);
  assert.deepEqual(falhas, ["sem-base base", "boa rebentou"]);
});
