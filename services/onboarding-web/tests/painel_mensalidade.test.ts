/**
 * A página «Mensalidade» do painel (KAM-534), pela superfície HTTP. As consultas medem-se contra a base em
 * `packages/core-ts/tests_bd/regua.bd.test.ts`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import type { MensalidadeDaLoja, MesDaLoja } from "@kamba/core-ts/pagamentos";

import { CanalEmMemoria } from "../src/painel/canal.ts";
import type { MensalidadeDoPainel } from "../src/painel/mensalidade.ts";
import { MetricasDoPainel } from "../src/painel/metricas.ts";
import { rotasDoPainel, type OpcoesDoPainel } from "../src/painel/rotas.ts";
import { cunharSessao, NOME_DO_COOKIE_DO_PAINEL, novaSessao, RevogacoesEmMemoria } from "../src/painel/sessao.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const CHAVE = new Uint8Array(32).fill(7);
const AGORA = new Date("2027-01-30T09:00:00.000Z");
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(novaSessao(TENANT, "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a", AGORA), CHAVE)}`;

const base = { tipo: "base", modulo: null, valorMinor: 4_500_000n } as const;
const COBRANCA = "0a1b2c3d-0000-4000-8000-000000000001";
const MES: MesDaLoja = {
  id: COBRANCA, declarada: null, referencia: "0a1b2c3d", inicio: "2027-01-28", fim: "2027-02-27", valorMinor: 4_500_000n, paga: false,
  pagarPara: "Banco <X> · KAMBA Lda · conta de ensaio", parcelas: [base], vista: false, ate: "2027-02-07", avisadoDaParagem: false,
} as unknown as MesDaLoja;
const LOJA: MensalidadeDaLoja = {
  estado: "ativa", paradoEm: null, testeAte: "2027-01-28", emTeste: false, proximo: { inicio: "2027-02-28", parcelas: [base] }, meses: [MES],
} as unknown as MensalidadeDaLoja;

async function abrir(ler: MensalidadeDoPainel["ler"] | null, cookie = COOKIE) {
  const pedidos: string[] = [];
  const registado: string[] = [];
  const app = rotasDoPainel({
    comercio: {}, canal: new CanalEmMemoria(),
    ...(ler === null ? {} : { mensalidade: { ler: (t: string, a: Date) => (pedidos.push(`${t} ${a.toISOString()}`), ler(t, a)) } }),
    casos: { porId: async () => ({ tenantId: TENANT, fase: "activo" }) },
    log: { excepcao: (_: unknown, o: string) => registado.push(o), erro: () => {}, aviso: () => {}, info: () => {} },
    anelDaAssinatura: [CHAVE, null], revogacoes: new RevogacoesEmMemoria(), metricas: new MetricasDoPainel(), relogio: () => AGORA,
  } as unknown as OpcoesDoPainel);
  const r = await app.request("/painel/mensalidade", { headers: { cookie } });
  return { estado: r.status, texto: await r.text(), pedidos, registado };
}
const com = (muda: Partial<MensalidadeDaLoja>) => abrir(async () => ({ ...LOJA, ...muda }));

test("KAM-534: um mês por pagar diz quanto, para onde, o que escrever e até quando", async () => {
  const { estado, texto, pedidos } = await com({});
  assert.equal(estado, 200);
  assert.deepEqual(pedidos, [`${TENANT} ${AGORA.toISOString()}`], "a loja e a da sessao");
  for (const dito of [/Por pagar: 45 000 Kz/, /De 28\/01\/2027 a 27\/02\/2027/, /Banco &lt;X&gt; · KAMBA Lda/, /<strong>0a1b2c3d<\/strong>/, /Pague até <strong>07\/02\/2027<\/strong>/, /Começa a 28\/02\/2027/]) {
    assert.match(texto, dito);
  }
  // Sem o último aviso entregue, ninguém prometeu uma paragem.
  assert.doesNotMatch(texto, /Está no período grátis|assistente está parado|<ul>|deixa de responder/);
  assert.match((await com({ meses: [{ ...MES, avisadoDaParagem: true }] })).texto, /07\/02\/2027<\/strong>\. Depois desse dia, o assistente deixa de responder/);
});

test("KAM-534: com um acordo ou um módulo diz-se de que é feito o valor", async () => {
  const parcelas = [base, { tipo: "acordo", modulo: null, valorMinor: 500_000n }, { tipo: "modulo", modulo: "fotos", valorMinor: 1_000_050n }] as MesDaLoja["parcelas"];
  const { texto } = await com({ proximo: { inicio: "2027-02-28", parcelas }, meses: [] });
  assert.match(texto, /Começa a 28\/02\/2027: <strong>60 000,50 Kz<\/strong>, ao todo/);
  assert.match(texto, /<li>Acordo com a KAMBÁ: 5 000 Kz<\/li><li>Módulo fotos: 10 000,50 Kz<\/li>/);
  assert.match(texto, /Não tem nada por pagar/);
});

test("KAM-534: visto por uma pessoa, já não se mostra a conta, para ninguém pagar duas vezes", async () => {
  const { texto } = await com({ meses: [{ ...MES, vista: true }] });
  assert.match(texto, /Já vimos a sua transferência/);
  assert.doesNotMatch(texto, /KAMBA Lda/);
});

test("KAM-534: o assistente parado diz-se primeiro, com o que muda e como volta, e sem um prazo que já passou", async () => {
  const { texto } = await com({ estado: "em_atraso", paradoEm: new Date("2027-02-07T23:30:00Z"), meses: [{ ...MES, ate: null }] });
  assert.match(texto, /O assistente está parado<\/h2>\s*<p>Desde 08\/02\/2027/);
  assert.match(texto, /volta sozinho quando confirmarmos/);
  assert.match(texto, /Responda-lhes à mão/);
  const semTelemovel = (await com({ semTelemovel: true, paradoEm: new Date("2027-02-07T23:30:00Z") })).texto;
  assert.match(semTelemovel, /ninguém lhes responde/);
  assert.doesNotMatch(semTelemovel, /à mão/);
  assert.match(texto, /Por pagar: 45 000 Kz/);
  assert.doesNotMatch(texto, /Pague até|dez dias|O próximo mês/);
});

test("KAM-534: o período grátis, a loja suspensa, sem preço, sem conta e sem assinatura", async () => {
  assert.match((await com({ emTeste: true, meses: [] })).texto, /Está no período grátis\.<\/strong> Só se paga a partir de 28\/01\/2027/);
  const suspensa = (await com({ estado: "suspensa", meses: [] })).texto;
  assert.match(suspensa, /não se cobra nenhum mês novo/);
  assert.doesNotMatch(suspensa, /O próximo mês/);
  assert.match((await com({ proximo: { inicio: "2027-02-28", parcelas: [] } })).texto, /ainda não está decidido/);
  assert.match((await com({ meses: [{ ...MES, pagarPara: null }] })).texto, /Fale com a KAMBÁ antes de transferir/);
  assert.match((await abrir(async () => null)).texto, /Não tem nada a pagar/);
  assert.match((await com({ meses: [{ ...MES, paga: true }] })).texto, /<h2>Pagos<\/h2><ul><li>28\/01\/2027 a 27\/02\/2027: 45 000 Kz/);
});

test("KAM-605: quem já transferiu diz com que referência, e depois lê em que ponto está", async () => {
  const declarada = { referencia: "FT-2027/001", em: new Date("2027-02-05T09:00:00Z"), recusada: false, segura: true };
  const ver = async (muda: object, loja: Partial<MensalidadeDaLoja> = {}) => (await com({ ...loja, meses: [{ ...MES, avisadoDaParagem: true, ...muda }] })).texto;

  const formulario = await ver({});
  assert.match(formulario, new RegExp(`<form class="transferi" data-mes="${COBRANCA}">`));
  assert.match(formulario, /<script nonce="[^"]+">document\.querySelectorAll\('form\.transferi'\)/);

  const espera = await ver({ declarada });
  assert.match(espera, /Disse-nos a 05\/02\/2027 que já transferiu<\/strong>, com a referência FT-2027\/001/);
  assert.match(espera, /Até lhe respondermos nesta página, o assistente não pára/);
  assert.doesNotMatch(espera, /form class="transferi"|<script|Pague até|KAMBA Lda/);

  const semSegurar = await ver({ declarada: { ...declarada, segura: false } });
  assert.match(semSegurar, /desta vez o prazo continua a contar/i);
  assert.match(semSegurar, /Pague até <strong>07\/02\/2027/);
  assert.doesNotMatch(semSegurar, /o assistente não pára/);

  const recusada = await ver({ declarada: { ...declarada, recusada: true }, ate: null });
  assert.match(recusada, /não encontrámos a transferência/);
  assert.match(recusada, /avisamos por SMS antes de o assistente parar/);
  assert.match(recusada, /KAMBA Lda/);
  assert.doesNotMatch(recusada, /form class="transferi"|Pague até|Tem dez dias/);
  assert.match(await ver({ declarada: { ...declarada, recusada: true } }), /Pague até <strong>07\/02\/2027/, "depois do aviso novo a data volta");

  const parada = await ver({ declarada: { ...declarada, segura: false }, ate: null }, { paradoEm: new Date("2027-02-07T23:30:00Z") });
  assert.match(parada, /O assistente volta quando o mês por que parou estiver pago/);
  assert.doesNotMatch(parada, /o prazo continua|o assistente não pára/);
});

test("KAM-605: o «já transferi» grava na loja da sessão, e só com a flag, a sessão e uma referência que sirva", async () => {
  const gravados: string[][] = [];
  const mandar = async (corpo: unknown, muda: { cookie?: string; ligada?: boolean; desfecho?: string; tipo?: string } = {}) => {
    const app = rotasDoPainel({
      comercio: {}, canal: new CanalEmMemoria(),
      ...(muda.ligada === false ? {} : { mensalidade: { ler: async () => LOJA, transferi: async (...a: string[]) => (gravados.push(a), muda.desfecho ?? "declarada") } }),
      casos: { porId: async () => ({ tenantId: TENANT, fase: "activo" }) },
      log: { excepcao: () => {}, erro: () => {}, aviso: () => {}, info: () => {} },
      anelDaAssinatura: [CHAVE, null], revogacoes: new RevogacoesEmMemoria(), metricas: new MetricasDoPainel(), relogio: () => AGORA,
    } as unknown as OpcoesDoPainel);
    const r = await app.request("/painel/mensalidade/transferi", {
      method: "POST", headers: { cookie: muda.cookie ?? COOKIE, "content-type": muda.tipo ?? "application/json" }, body: JSON.stringify(corpo),
    });
    return [r.status, (await r.json() as { texto?: string }).texto ?? ""] as const;
  };
  const certo = { mes: COBRANCA, referencia: " FT-2027/001 " };
  assert.equal((await mandar({ ...certo, tenant_id: "outra" }))[0], 200);
  assert.deepEqual(gravados.splice(0), [[TENANT, COBRANCA, "FT-2027/001"]]);
  assert.equal((await mandar(certo, { desfecho: "ja_declarada" }))[0], 200, "dois toques sao o mesmo pedido");
  assert.match((await mandar(certo, { desfecho: "ja_pago" }))[1], /já está pago/);
  assert.equal((await mandar(certo, { desfecho: "sem_mes" }))[0], 409);
  gravados.length = 0;
  assert.equal((await mandar(certo, { cookie: "" }))[0], 401);
  assert.equal((await mandar(certo, { ligada: false }))[0], 404);
  for (const corpo of [{}, { ...certo, mes: "1" }, { mes: COBRANCA }]) assert.equal((await mandar(corpo))[0], 400);
  assert.notEqual((await mandar(certo, { tipo: "text/plain" }))[0], 200);
  for (const referencia of ["", "ab", "<b>1</b>", "x".repeat(41)]) assert.deepEqual((await mandar({ ...certo, referencia }))[0], 422);
  assert.deepEqual(gravados, []);
});

test("KAM-534: sem sessão 401, com a flag desligada 404, e uma leitura que falha não é «nada por pagar»", async () => {
  assert.equal((await abrir(async () => LOJA, "")).estado, 401);
  assert.equal((await abrir(null)).estado, 404);
  const falha = await abrir(() => Promise.reject(new Error("sem base")));
  assert.equal(falha.estado, 503);
  assert.deepEqual(falha.registado, ["mensalidade"]);
  assert.doesNotMatch(falha.texto, /nada por pagar/i);
});

test("KAM-534: o menu só mostra a página com a KAMBA_MENSALIDADE ligada", async (t) => {
  const antes = process.env["KAMBA_MENSALIDADE"];
  t.after(() => (antes === undefined ? delete process.env["KAMBA_MENSALIDADE"] : (process.env["KAMBA_MENSALIDADE"] = antes)));
  delete process.env["KAMBA_MENSALIDADE"];
  assert.doesNotMatch((await com({})).texto, /href="\/painel\/mensalidade"/);
  process.env["KAMBA_MENSALIDADE"] = "ligada";
  assert.match((await com({})).texto, /href="\/painel\/mensalidade"/);
});
