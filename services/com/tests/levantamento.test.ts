/**
 * Os pontos de levantamento da loja (KAM-397): o horário, gravar, escolher, e as duas rotas.
 *
 * A base é um duplo que guarda pontos. O ponto na encomenda mede-se no `orders.saga.test.ts`,
 * e o que só a base real prova corre nos ensaios de `db/`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { Logger } from "@kamba/core-ts/logger";

import type { OperacoesDoCom } from "../src/adapters/registo_proprio/index.ts";
import { CABECALHO_INTERNO, CABECALHO_TENANT } from "../src/api/interna.ts";
import { createApp } from "../src/app.ts";
import {
  comPeriodo,
  horarioValido,
  operacoesDosPontos,
  periodoValido,
  pontoDoRascunho,
  prontoDesde,
  SQL_ALTERAR_PONTO,
  SQL_CRIAR_PONTO,
  SQL_MARCAR_DIAS,
  SQL_POR_LEVANTAR,
  SQL_PONTOS_A_MARCAR,
  SQL_PONTOS_ACTIVOS,
  SQL_PONTOS_DA_LOJA,
  type GravacaoDePonto,
  type MarcacaoDeDias,
  type PontoDeLevantamento,
} from "../src/levantamento/index.ts";
import type { ClienteSql, ComTenant, Ctx } from "../src/port/index.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const DONO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const CREDENCIAL = "ensaio-pontos";

const ctx = (kind: Ctx["actor"]["kind"] = "dono"): Ctx => ({
  tenantId: TENANT,
  actor: { kind, id: DONO },
  traceId: "trace-1",
});

/** Segunda a sexta das 8 às 18, sábado de manhã, domingo fechado. */
const SEMANA = [...Array.from({ length: 5 }, () => "08:00-18:00"), "08:00-13:00", ""];

let serie = 0;
function ponto(nome: string, campos: Partial<PontoDeLevantamento> = {}): PontoDeLevantamento {
  return {
    id: `11111111-0000-4000-8000-${String(++serie).padStart(12, "0")}`,
    nome,
    endereco: "Rua da Samba, 12, Maianga",
    contactoPublico: null,
    horario: SEMANA,
    diasMarcados: [],
    preparacaoMin: 60,
    activo: true,
    versao: 1,
    ...campos,
  };
}

// ------------------------------------------------------------- o horário

/** O instante de Luanda (`UTC+1`), escrito como se lê na parede. */
const luanda = (parede: string): Date => new Date(`${parede}:00+01:00`);
const parede = (d: Date | null): string | null =>
  d === null ? null : new Date(d.getTime() + 60 * 60_000).toISOString().slice(0, 16);

for (const [caso, horario, minutos, agora, esperado] of [
  // 2026-12-21 é uma segunda-feira.
  ["dentro do horário", SEMANA, 60, "2026-12-21T10:00", "2026-12-21T11:00"],
  ["arredonda para cima, de cinco em cinco", SEMANA, 60, "2026-12-21T10:01", "2026-12-21T11:05"],
  ["antes de abrir conta da abertura", SEMANA, 60, "2026-12-21T06:00", "2026-12-21T09:00"],
  ["depois de fechar conta da abertura seguinte", SEMANA, 60, "2026-12-21T20:00", "2026-12-22T09:00"],
  ["o que falta ao fechar passa para o dia seguinte", SEMANA, 120, "2026-12-21T17:00", "2026-12-22T09:00"],
  ["pronta à hora de fechar levanta-se ao abrir", SEMANA, 60, "2026-12-21T17:00", "2026-12-22T08:00"],
  ["sábado à tarde salta o domingo", SEMANA, 30, "2026-12-26T15:00", "2026-12-28T08:30"],
  ["o intervalo do almoço não conta", SEMANA.map(() => "08:00-12:00,14:00-18:00"), 60, "2026-12-21T11:30", "2026-12-21T14:30"],
  ["sem preparação é já", SEMANA, 0, "2026-12-21T10:00", "2026-12-21T10:00"],
  ["aberto dia e noite passa a meia-noite", SEMANA.map(() => "00:00-24:00"), 120, "2026-12-21T23:00", "2026-12-22T01:00"],
  ["só abre um dia por semana", ["", "", "09:00-10:00", "", "", "", ""], 90, "2026-12-21T10:00", "2026-12-30T09:30"],
  ["um horário que nunca chega não se promete", ["09:00-09:01", "", "", "", "", "", ""], 2_880, "2026-12-21T10:00", null],
] as readonly [string, readonly string[], number, string, string | null][]) {
  test(`KAM-397: a hora de levantar, ${caso}`, () => {
    assert.equal(parede(prontoDesde({ horario, diasMarcados: [], preparacaoMin: minutos }, luanda(agora))), esperado);
  });
}

/** O Natal de 2026 é uma sexta-feira, e o domingo seguinte é 27. */
const NATAL = "2026-12-25/2026-12-25=";
for (const [caso, marcados, minutos, agora, esperado] of [
  ["a véspera à noite não promete o Natal", [NATAL], 45, "2026-12-24T19:43", "2026-12-26T08:45"],
  ["dois dias fechados pegados ao domingo", ["2026-12-25/2026-12-26="], 45, "2026-12-24T19:43", "2026-12-28T08:45"],
  ["a preparação que não cabe na véspera de manhã continua depois", ["2026-12-24/2026-12-24=08:00-12:00", NATAL], 120, "2026-12-24T11:00", "2026-12-26T09:00"],
  ["a véspera de manhã chega", ["2026-12-24/2026-12-24=08:00-12:00"], 60, "2026-12-24T10:00", "2026-12-24T11:00"],
  ["abre num domingo", ["2026-12-27/2026-12-27=10:00-14:00"], 30, "2026-12-26T15:00", "2026-12-27T10:30"],
  // 23h30 em UTC do dia 24 já é o dia 25 em Luanda.
  ["o dia é o de Luanda e não o de UTC", [NATAL], 0, "2026-12-25T00:30", "2026-12-26T08:00"],
  ["fechada todos os dias em que se procura", ["2026-12-21/2027-02-18="], 0, "2026-12-21T07:00", null],
  ["um período passado não conta", ["2026-12-01/2026-12-20="], 60, "2026-12-21T10:00", "2026-12-21T11:00"],
] as readonly [string, readonly string[], number, string, string | null][]) {
  test(`KAM-474: a hora de levantar, ${caso}`, () => {
    const ponto = { horario: SEMANA, diasMarcados: marcados, preparacaoMin: minutos };
    assert.equal(parede(prontoDesde(ponto, luanda(agora))), esperado);
  });
}

test("KAM-474: marcar por cima fica com o último, e desmarcar tira só esses dias", () => {
  const ferias = ["2026-12-20/2026-12-31="];
  const vespera = { de: "2026-12-24", ate: "2026-12-24", horas: "08:00-12:00" };
  assert.deepEqual(comPeriodo([], vespera), ["2026-12-24/2026-12-24=08:00-12:00"]);
  assert.deepEqual(comPeriodo(ferias, vespera), [
    "2026-12-20/2026-12-23=", "2026-12-24/2026-12-24=08:00-12:00", "2026-12-25/2026-12-31=",
  ]);
  assert.deepEqual(comPeriodo(ferias, { de: "2026-12-30", ate: "2027-01-02", horas: null }), ["2026-12-20/2026-12-29="]);
  assert.deepEqual(comPeriodo(ferias, { de: "2026-12-20", ate: "2026-12-31", horas: null }), []);
  assert.deepEqual(comPeriodo(ferias, { de: "2027-01-01", ate: "2027-01-01", horas: "" }), [...ferias, "2027-01-01/2027-01-01="]);
});

test("KAM-474: um período são duas datas que existem, por ordem, e até 60 dias", () => {
  assert.equal(periodoValido("2028-02-29", "2028-02-29"), true);
  assert.equal(periodoValido("2026-12-01", "2027-01-29"), true);
  for (const [de, ate] of [
    ["2026-12-01", "2027-01-30"], ["2026-12-25", "2026-12-24"], ["2027-02-29", "2027-02-29"], ["2027-02-30", "2027-03-01"],
    ["25/12/2026", "25/12/2026"], ["", ""], ["2026-13-01", "2026-13-01"],
  ] as const) {
    assert.equal(periodoValido(de, ate), false, `${de} ${ate}`);
  }
});

test("um horário são sete dias com intervalos que não se cruzam, e algum aberto", () => {
  const com = (dia: string) => [dia, ...SEMANA.slice(1)];
  for (const dia of ["", "00:00-24:00", "08:00-12:30,14:00-18:00"]) assert.equal(horarioValido(com(dia)), true, dia);
  for (const dia of [
    "8:00-18:00", "08:00-08:00", "18:00-08:00", "08:00-25:00", "08:00", "fechado", "08:00-12:00, 14:00-18:00",
    "08:00-14:00,13:00-18:00", "08:00-12:00,12:00-18:00", "08:00-10:00,11:00-12:00,13:00-14:00", "24:00-24:00",
  ]) {
    assert.equal(horarioValido(com(dia)), false, dia);
  }
  assert.equal(horarioValido(SEMANA.slice(1)), false);
  assert.equal(horarioValido(SEMANA.map(() => "")), false);
});

// ------------------------------------------------------------- gravar e ler

/** Véspera de Natal, às 10h de Luanda. */
const AGORA = luanda("2026-12-24T10:00");

/** Uma base com pontos. `corrida` corre antes da escrita, e `falha` é a restrição que ela viola. */
function base(pontos: PontoDeLevantamento[] = [], { corrida = () => {}, falha = [] as string[] } = {}) {
  const autores: unknown[] = [];
  const linha = (p: PontoDeLevantamento) => ({
    ...p, contacto_publico: p.contactoPublico, preparacao_min: p.preparacaoMin, dias_marcados: p.diasMarcados,
  });
  const cliente: ClienteSql = {
    async query(sql, parametros = []) {
      assert.equal(parametros[0], TENANT);
      if (sql === SQL_PONTOS_ACTIVOS) return { rows: pontos.filter((p) => p.activo).map(linha) };
      if (sql === SQL_PONTOS_DA_LOJA) return { rows: pontos.map(linha) };
      if (sql === SQL_POR_LEVANTAR) return { rows: [{ id: pontos[0]?.id, quantas: 2 }] };
      if (sql === SQL_PONTOS_A_MARCAR) {
        return { rows: pontos.filter((p) => (parametros[1] as string[]).includes(p.id)).map(linha) };
      }
      corrida();
      const restricao = falha.shift();
      if (restricao !== undefined) throw Object.assign(new Error("23514"), { constraint: restricao });
      if (sql === SQL_MARCAR_DIAS) {
        const i = pontos.findIndex((p) => p.id === parametros[1]);
        const antes = pontos[i] as PontoDeLevantamento;
        pontos[i] = { ...antes, diasMarcados: parametros[2] as string[], versao: antes.versao + 1 };
        autores.push(parametros[3]);
        return { rows: [linha(pontos[i] as PontoDeLevantamento)] };
      }
      const criar = sql === SQL_CRIAR_PONTO;
      if (!criar) assert.equal(sql, SQL_ALTERAR_PONTO);
      const [nome, endereco, contacto, horario, preparacao, activo, autor] = parametros.slice(criar ? 1 : 3);
      const campos = {
        nome: String(nome), endereco: String(endereco), contactoPublico: contacto as string | null,
        horario: horario as string[], preparacaoMin: Number(preparacao), activo: activo === true,
      };
      autores.push(autor);
      if (criar) {
        if (pontos.some((p) => p.activo && p.nome.toLowerCase() === campos.nome.toLowerCase())) return { rows: [] };
        pontos.push(ponto(campos.nome, campos));
        return { rows: [linha(pontos.at(-1) as PontoDeLevantamento)] };
      }
      const indice = pontos.findIndex((p) => p.id === parametros[1] && p.versao === parametros[2]);
      if (indice < 0) return { rows: [] };
      const antes = pontos[indice] as PontoDeLevantamento;
      pontos[indice] = { ...antes, ...campos, versao: antes.versao + 1 };
      return { rows: [linha(pontos[indice] as PontoDeLevantamento)] };
    },
  };
  const comTenant: ComTenant = async (tenantId, trabalho) => {
    assert.equal(tenantId, TENANT);
    return trabalho(cliente);
  };
  return { pontos, autores, operacoes: operacoesDosPontos(comTenant, () => AGORA) };
}

const NOVO: GravacaoDePonto = {
  id: null, versao: 0, nome: "Maianga", endereco: "Rua da Samba, 12, Maianga",
  contactoPublico: "999 000 397", horario: SEMANA, preparacaoMin: 60, activo: true,
};

test("o dono cria um ponto, arrumado, e repetir o pedido devolve o mesmo", async () => {
  const b = base();
  const pedido = { ...NOVO, nome: "  Maianga ", endereco: " Rua  da Samba, 12, Maianga" };
  const criado = await b.operacoes.gravar(ctx(), pedido);
  assert.ok(criado.tipo === "ok");
  assert.deepEqual(
    [criado.valor.nome, criado.valor.endereco, criado.valor.contactoPublico, criado.valor.versao],
    ["Maianga", "Rua da Samba, 12, Maianga", "+244999000397", 1],
  );
  assert.deepEqual(await b.operacoes.gravar(ctx(), pedido), criado);
  assert.equal(b.pontos.length, 1);
  assert.deepEqual(b.autores, [DONO]);
});

test("alterar pede a versão lida, e a mesma alteração outra vez não é um conflito", async () => {
  const b = base([ponto("Maianga")]);
  const nova = { ...NOVO, id: b.pontos[0]?.id ?? "", versao: 1, preparacaoMin: 90 };
  const mudado = await b.operacoes.gravar(ctx(), nova);
  assert.ok(mudado.tipo === "ok" && mudado.valor.versao === 2);
  assert.deepEqual(await b.operacoes.gravar(ctx(), nova), mudado);
  const velha = await b.operacoes.gravar(ctx(), { ...nova, preparacaoMin: 5 });
  assert.ok(velha.tipo === "conflito");
  assert.equal((velha.valor as PontoDeLevantamento).preparacaoMin, 90);
});

test("outra gravação a meio dá conflito com o que ela deixou", async () => {
  const pontos = [ponto("Maianga")];
  const b = base(pontos, {
    corrida: () => { pontos[0] = { ...(pontos[0] as PontoDeLevantamento), preparacaoMin: 9, versao: 2 }; },
  });
  const r = await b.operacoes.gravar(ctx(), { ...NOVO, id: pontos[0]?.id ?? "", versao: 1 });
  assert.ok(r.tipo === "conflito");
  assert.equal((r.valor as PontoDeLevantamento).preparacaoMin, 9);
});

test("dois nomes que o cliente lê como o mesmo não ficam activos, e um desligado não conta", async () => {
  const b = base([ponto("Sapú"), ponto("Zango", { activo: false })]);
  assert.equal((await b.operacoes.gravar(ctx(), { ...NOVO, nome: "SAPU" })).tipo, "conflito");
  assert.equal((await b.operacoes.gravar(ctx(), { ...NOVO, nome: "Zango" })).tipo, "ok");
});

test("o décimo primeiro ponto activo é LIMIT_EXCEEDED, e um nome que chegou primeiro relê-se", async () => {
  const cheia = base([], { falha: ["pickup_points_dez_activos"] });
  assert.deepEqual(await cheia.operacoes.gravar(ctx(), NOVO), { tipo: "erro", erro: "LIMIT_EXCEEDED" });
  const corrida = base([], { falha: ["pickup_points_nome_uq"] });
  assert.equal((await corrida.operacoes.gravar(ctx(), NOVO)).tipo, "ok");
  const avaria = base([], { falha: ["outra_ck"] });
  await assert.rejects(() => avaria.operacoes.gravar(ctx(), NOVO));
});

test("só o dono grava, e o que a base recusaria não chega lá", async () => {
  const b = base();
  const recusados: readonly [string, Ctx, Partial<GravacaoDePonto>][] = [
    ["o Assistente", ctx("agente"), {}],
    ["nome vazio", ctx(), { nome: " " }],
    ["nome comprido", ctx(), { nome: "a".repeat(25) }],
    ["um telefone no nome", ctx(), { nome: "999 000 397" }],
    ["endereço curto", ctx(), { endereco: "Rua" }],
    ["um telefone no endereço", ctx(), { endereco: "Rua 1, ligar 999 000 397" }],
    ["uma ligação no endereço", ctx(), { endereco: "ver mapa loja.ao/x" }],
    ["um preço no endereço", ctx(), { endereco: "Rua da Samba 500 Kz" }],
    ["contacto que não é angolano", ctx(), { contactoPublico: "+351912345678" }],
    ["contacto curto", ctx(), { contactoPublico: "923" }],
    ["horário sem um dia", ctx(), { horario: SEMANA.slice(1) }],
    ["preparação negativa", ctx(), { preparacaoMin: -1 }],
    ["preparação de três dias", ctx(), { preparacaoMin: 4_320 }],
    ["preparação com fracção", ctx(), { preparacaoMin: 1.5 }],
    ["versão num ponto novo", ctx(), { versao: 1 }],
    ["identificador que não é um", ctx(), { id: "x", versao: 1 }],
  ];
  for (const [nome, quem, campos] of recusados) {
    assert.deepEqual(await b.operacoes.gravar(quem, { ...NOVO, ...campos }), { tipo: "erro", erro: "VALIDATION_ERROR" }, nome);
  }
  assert.deepEqual(b.pontos, []);
  assert.deepEqual(await b.operacoes.gravar(ctx(), { ...NOVO, id: DONO, versao: 1 }), { tipo: "erro", erro: "NOT_FOUND" });
  for (const endereco of ["Av. 21 de Janeiro, n.º 1234, 3º andar", "Largo 1.º de Maio (ao lado do BFA)"]) {
    assert.equal((await b.operacoes.gravar(ctx(), { ...NOVO, nome: `P${b.pontos.length}`, endereco })).tipo, "ok", endereco);
  }
});

test("o Assistente lê só os activos, e o dono também os desligados", async () => {
  const b = base([ponto("Maianga"), ponto("Zango", { activo: false })]);
  const nomes = async (quem: Ctx, todos: boolean) => {
    const r = await b.operacoes.listar(quem, { todos });
    return r.tipo === "ok" ? r.valor.pontos.map((p) => p.nome) : r;
  };
  assert.deepEqual(await nomes(ctx("agente"), false), ["Maianga"]);
  assert.deepEqual(await nomes(ctx(), true), ["Maianga", "Zango"]);
  assert.deepEqual(await nomes(ctx("agente"), true), { tipo: "erro", erro: "VALIDATION_ERROR" });
});

// ------------------------------------------------------------- os dias marcados

const FECHAR: Omit<MarcacaoDeDias, "pontos"> = { de: "2026-12-25", ate: "2026-12-25", horas: "" };

test("KAM-474: o dono marca o mesmo dia em vários pontos, e repetir não escreve outra vez", async () => {
  const b = base([ponto("Maianga", { diasMarcados: ["2026-01-01/2026-01-01="] }), ponto("Zango")]);
  const pontos = b.pontos.map((p) => p.id);
  const feito = await b.operacoes.marcar(ctx(), { ...FECHAR, pontos });
  assert.ok(feito.tipo === "ok");
  assert.deepEqual(b.pontos.map((p) => [p.diasMarcados, p.versao]), [[[NATAL], 2], [[NATAL], 2]], "o passado saiu");
  assert.deepEqual(await b.operacoes.marcar(ctx(), { ...FECHAR, pontos: pontos.map((p) => p.toUpperCase()) }), feito);
  assert.deepEqual(b.autores, [DONO, DONO]);
  await b.operacoes.marcar(ctx(), { ...FECHAR, pontos, horas: null });
  assert.deepEqual(b.pontos.map((p) => p.diasMarcados), [[], []]);
});

test("KAM-474: um ponto que não se acha, ou cheio, deixa todos como estavam", async () => {
  const cheio = Array.from({ length: 40 }, (_, i) => `2027-${String(1 + Math.floor(i / 20)).padStart(2, "0")}-${String(1 + (i % 20)).padStart(2, "0")}`)
    .map((dia) => `${dia}/${dia}=`);
  const b = base([ponto("Maianga"), ponto("Zango", { diasMarcados: cheio })]);
  const [livre, outro] = b.pontos.map((p) => p.id) as [string, string];
  assert.deepEqual(await b.operacoes.marcar(ctx(), { ...FECHAR, pontos: [livre, DONO] }), { tipo: "erro", erro: "NOT_FOUND" });
  assert.deepEqual(await b.operacoes.marcar(ctx(), { ...FECHAR, pontos: [livre, outro] }), { tipo: "erro", erro: "LIMIT_EXCEEDED" });
  assert.deepEqual(b.autores, []);
});

test("KAM-474: só o dono marca, e só dias que ainda não passaram", async () => {
  const b = base([ponto("Maianga", { diasMarcados: ["2026-12-20/2026-12-26="] })]);
  const pontos = [b.pontos[0]?.id ?? ""];
  for (const [caso, quem, campos] of [
    ["o Assistente", ctx("agente"), {}],
    ["nenhum ponto", ctx(), { pontos: [] }],
    ["um ponto que não é um", ctx(), { pontos: ["x"] }],
    ["ao contrário", ctx(), { ate: "2026-12-24" }],
    ["começa ontem", ctx(), { de: "2026-12-23" }],
    ["horas sem forma", ctx(), { horas: "8-12" }],
    ["horas trocadas", ctx(), { horas: "12:00-08:00" }],
    ["desmarcar o que já passou", ctx(), { de: "2026-12-20", ate: "2026-12-23", horas: null }],
  ] as readonly [string, Ctx, Partial<MarcacaoDeDias>][]) {
    assert.deepEqual(await b.operacoes.marcar(quem, { ...FECHAR, pontos, ...campos }), { tipo: "erro", erro: "VALIDATION_ERROR" }, caso);
  }
  assert.deepEqual(b.autores, []);
  assert.equal((await b.operacoes.marcar(ctx(), { pontos, de: "2026-12-20", ate: "2026-12-26", horas: null })).tipo, "ok");
  assert.deepEqual(b.pontos[0]?.diasMarcados, []);
});

test("KAM-474: a lista não leva o que já passou, e diz ao dono quantas encomendas há por levantar", async () => {
  const b = base([ponto("Maianga", { diasMarcados: ["2026-12-23/2026-12-23=", NATAL] })]);
  const doDono = await b.operacoes.listar(ctx(), { todos: true });
  assert.ok(doDono.tipo === "ok");
  assert.deepEqual(doDono.valor.pontos[0]?.diasMarcados, [NATAL]);
  assert.deepEqual(doDono.valor.porLevantar, { [b.pontos[0]?.id ?? ""]: 2 });
  const doAssistente = await b.operacoes.listar(ctx("agente"), { todos: false });
  assert.ok(doAssistente.tipo === "ok");
  assert.equal("porLevantar" in doAssistente.valor, false);
});

// ------------------------------------------------------------- a escolha

const MAIANGA = ponto("Maianga");
const TALATONA = ponto("Talatona");
const VAZIO = ponto("Viana");
const LINHAS = [{ sku: "A", qty: 1 }, { sku: "B", qty: 2 }];

for (const [caso, lidos, pedido, esperado] of [
  ["um só ponto não se pergunta", [MAIANGA], undefined, "Maianga"],
  ["com dois, falta escolher", [MAIANGA, TALATONA], undefined, "ponto_em_falta:2"],
  ["o escolhido", [MAIANGA, TALATONA], TALATONA.id, "Talatona"],
  ["um desligado volta com os activos, mesmo que só haja um", [MAIANGA], TALATONA.id, "ponto_indisponivel:1"],
  ["loja sem pontos", [], undefined, "loja_sem_pontos:0"],
  ["a leitura passa o prazo", "57014", undefined, "prazo:0"],
  ["só um tem o carrinho todo: vem escolhido", [MAIANGA, VAZIO], undefined, "Maianga"],
  ["o escolhido já não tem tudo, e volta com os que têm", [MAIANGA, VAZIO], VAZIO.id, "ponto_sem_stock:1"],
  ["nenhum tem tudo", [VAZIO], undefined, "ponto_sem_stock:0"],
  ["um desligado sem outro que sirva", [VAZIO], TALATONA.id, "ponto_indisponivel:0"],
] as readonly [string, readonly PontoDeLevantamento[] | string, string | undefined, string][]) {
  test(`KAM-397 e KAM-391: ${caso}`, async () => {
    const leitura = {
      repo: {
        async noTenant(_sql: string, valores?: readonly unknown[]) {
          if (typeof lidos === "string") throw Object.assign(new Error(), { code: lidos });
          assert.deepEqual(valores, [["A", "B"], [1, 2]]);
          return lidos.map((p) => ({ ...p, contacto_publico: null, preparacao_min: 60, dias_marcados: [], tem_tudo: p !== VAZIO }));
        },
      },
      emitir: { query: async () => undefined },
    };
    const r = await pontoDoRascunho(leitura, { levantamentoPontoId: pedido, linhas: LINHAS }, luanda("2026-12-21T10:00"));
    assert.equal("motivo" in r ? `${r.motivo}:${r.pontos.length}` : r.nome, esperado);
  });
}

// ------------------------------------------------------------- as rotas

function montar(pontos: PontoDeLevantamento[] | undefined, operacoes: Partial<OperacoesDoCom> = {}) {
  const registo: string[] = [];
  const log = new Logger("com", { destino: { write: (l: string) => { registo.push(l); return true; } } });
  const app = createApp(log, {
    log,
    credencial: CREDENCIAL,
    operacoes: operacoes as OperacoesDoCom,
    pontos: pontos === undefined ? undefined : base(pontos).operacoes,
  });
  const pedir = async (rota: string, corpo: Record<string, unknown>, kind = "dono") => {
    const r = await app.request(rota, {
      method: "POST",
      headers: { [CABECALHO_INTERNO]: CREDENCIAL, [CABECALHO_TENANT]: TENANT },
      body: JSON.stringify({ ...corpo, actor: { kind, id: DONO }, trace_id: "t" }),
    });
    return [r.status, await r.json()] as [number, any];
  };
  return { pedir, registo };
}

const CORPO = {
  id: null, versao: 0, nome: "Maianga", endereco: "Rua da Samba, 12", contacto_publico: null,
  horario: SEMANA, preparacao_min: 60, activo: true,
};

test("com a flag desligada as três rotas dão 501", async () => {
  const { pedir } = montar(undefined);
  assert.equal((await pedir("/internal/pickup-points", {}))[0], 501);
  assert.equal((await pedir("/internal/save-pickup-point", CORPO))[0], 501);
  assert.equal((await pedir("/internal/mark-pickup-days", { ...FECHAR, pontos: [DONO] }))[0], 501);
});

test("KAM-474: a rota marca, e sem `horas` não adivinha se é para desmarcar", async () => {
  const { pedir } = montar([MAIANGA]);
  const corpo = { ...FECHAR, pontos: [MAIANGA.id] };
  const [estado, marcado] = await pedir("/internal/mark-pickup-days", corpo);
  assert.deepEqual([estado, marcado.valor.pontos[0].diasMarcados], [200, [NATAL]]);
  for (const campos of [{ horas: undefined }, { pontos: MAIANGA.id }, { pontos: [1] }, { de: 20261225 }, { ate: null }]) {
    assert.equal((await pedir("/internal/mark-pickup-days", { ...corpo, ...campos }))[0], 400, JSON.stringify(campos));
  }
});

test("as rotas gravam e listam, e um corpo sem forma é 400", async () => {
  const { pedir } = montar([]);
  assert.equal((await pedir("/internal/save-pickup-point", CORPO))[0], 200);
  const [, lista] = await pedir("/internal/pickup-points", {}, "agente");
  assert.deepEqual([lista.valor.pontos[0].nome, lista.valor.pontos[0].horario], ["Maianga", SEMANA]);
  for (const campos of [
    { horario: "08:00" }, { horario: [1] }, { preparacao_min: "60" }, { activo: "sim" }, { versao: "0" }, { id: 3 },
    { contacto_publico: 923 }, { endereco: null },
  ]) {
    assert.equal((await pedir("/internal/save-pickup-point", { ...CORPO, ...campos }))[0], 400, JSON.stringify(campos));
  }
  assert.equal((await pedir("/internal/pickup-points", { todos: "sim" }))[0], 400);
});

const CARRINHO = {
  contact_id: DONO, draft_id: "d1", draft_version: 1, entrega_modo: "levantamento", levantamento_ponto_id: MAIANGA.id,
  linhas: [{ sku: "s", qty: 1 }], cart_id: "c", total_esperado_minor: "1",
};

test("a recusa do levantamento leva o motivo e os pontos ao lado do código", async () => {
  const { pedir } = montar([], {
    createOrder: async () => ({
      tipo: "erro", erro: "VALIDATION_ERROR", levantamento: { motivo: "ponto_indisponivel", pontos: [MAIANGA] },
    }),
  });
  const [estado, corpo] = await pedir("/internal/create-order", CARRINHO, "agente");
  assert.deepEqual([estado, corpo.erro, corpo.motivo, corpo.pontos[0].id],
    [400, "VALIDATION_ERROR", "ponto_indisponivel", MAIANGA.id]);
});

test("a proposta leva o levantamento a quem o pede, e o que falta fica no registo", async () => {
  const pedidos: unknown[] = [];
  const { pedir, registo } = montar([], {
    async proposeCart(_ctx, rascunho, _porLinha, comPonto) {
      pedidos.push([rascunho.levantamentoPontoId, comPonto]);
      return {
        tipo: "ok",
        valor: {
          cartId: "c", subtotalMinor: 1n, entrega: null, totalMinor: 1n, currency: "AOA", linhas: [], recusadas: [],
          exigeConfirmacaoDoDono: false, draftHash: Buffer.alloc(32),
          levantamento: comPonto === true ? { motivo: "loja_sem_pontos", pontos: [] } : null,
        },
      };
    },
  });
  const [, sem] = await pedir("/internal/propose-cart", CARRINHO, "agente");
  assert.equal("levantamento" in sem.valor, false);
  const [estado, com] = await pedir("/internal/propose-cart", { ...CARRINHO, com_ponto: true }, "agente");
  assert.deepEqual([estado, com.valor.levantamento], [200, { motivo: "loja_sem_pontos", pontos: [] }]);
  assert.deepEqual(pedidos, [[MAIANGA.id, false], [MAIANGA.id, true]]);
  assert.match(registo.join(""), /levantamento_por_escolher.*loja_sem_pontos/);
});

test("um ponto só vem num levantamento, e com a forma de um identificador", async () => {
  const { pedir } = montar([], { createOrder: async () => ({ tipo: "erro", erro: "NOT_FOUND" }) });
  for (const campos of [{ entrega_modo: "entrega" }, { levantamento_ponto_id: "maianga" }]) {
    assert.equal((await pedir("/internal/create-order", { ...CARRINHO, ...campos }))[0], 400, JSON.stringify(campos));
  }
  assert.equal((await pedir("/internal/create-order", CARRINHO))[0], 404);
});
