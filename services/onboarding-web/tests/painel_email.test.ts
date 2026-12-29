/** O email de entrada no painel (KAM-580), pela superfície HTTP. O que vai à base mede-se em `packages/core-ts/tests_bd/avisos_email.bd.test.ts`. */

import assert from "node:assert/strict";
import { test } from "node:test";
import vm from "node:vm";

import type { EstadoDoEmail } from "@kamba/core-ts/avisos";
import { ContadoresEmMemoria, type Email, NOME_DO_COOKIE, Telefone } from "@kamba/core-ts/inscricao";

import { CanalEmMemoria } from "../src/painel/canal.ts";
import { ComercioEmMemoria } from "../src/painel/comercio.ts";
import { GUIAO_DO_EMAIL, paginaDoEmail } from "../src/painel/email_de_entrada.ts";
import { moldura, paginaSemSessao } from "../src/painel/pagina.ts";
import { LIMITE_POR_REDE, rotasDoPainel } from "../src/painel/rotas.ts";
import { NOME_DO_COOKIE_DO_PAINEL, RevogacoesEmMemoria, cunharSessao, lerSessao, novaSessao } from "../src/painel/sessao.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const DONO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const SEGREDO = new Uint8Array(32).fill(7);
const INICIO = new Date("2026-12-24T09:00:00.000Z");
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(novaSessao(TENANT, DONO, INICIO), SEGREDO)}`;
const NUMERO = new Telefone("923 456 789", [SEGREDO, null]);
const SEM_PAINEL = "923 456 780";

function montar({ ligada = true, semEmail = false, sms = true } = {}) {
  const ditos: unknown[][] = [];
  const estado = { vista: { estado: "nenhum" } as EstadoDoEmail, recusa: false, falha: false, cheio: false };
  const contacto = {
    estado: async (t: string) => (ditos.push(["estado", t]), estado.vista),
    podePedir: async () => !estado.cheio,
    pedir: async (t: string, tel: Telefone, email: Email) => {
      ditos.push(["pedir", t, tel.revelar(), email.revelar()]);
      if (estado.falha) throw new Error("em baixo");
      return estado.recusa ? ({ enviado: false, recusa: "frequencia" } as const) : ({ enviado: true } as const);
    },
    confirmar: async (t: string, codigo: string, desde: Date) => {
      ditos.push(["confirmar", t, codigo, desde.getTime()]);
      return codigo === "123456" ? ("acertou" as const) : ("errou" as const);
    },
    retirar: async (t: string) => void ditos.push(["retirar", t]),
    mandarEntrada: async (t: string, tel: Telefone) => (ditos.push(["mandar", t, tel.revelar()]), semEmail ? ("sem_email" as const) : ("enviado" as const)),
    verificarEntrada: async (t: string, codigo: unknown) => {
      ditos.push(["entrar", t === TENANT ? t : "outra", codigo]);
      return t === TENANT && codigo === "654321";
    },
  };
  const app = rotasDoPainel({
    comercio: new ComercioEmMemoria(),
    ...(ligada ? { emailDeEntrada: { contacto, pepper: SEGREDO, contadores: new ContadoresEmMemoria() } } : {}),
    canal: new CanalEmMemoria(),
    revogacoes: new RevogacoesEmMemoria(),
    casos: { porId: async (id) => (id === DONO ? { tenantId: TENANT, fase: "activo" } : null) },
    reentrada: {
      otp: {
        disponivel: sms,
        enviar: async (id) => (ditos.push(["sms", id]), { enviado: true, expiraEm: INICIO }),
        verificar: async (id, codigo) => (ditos.push(["otp", id, codigo]), codigo === "111111" ? "acertou" : "errou"),
      },
      telefoneDoCaso: async () => NUMERO,
      casosPorTelefone: async (hmac) => (hmac === NUMERO.hmac ? [{ id: DONO, tenantId: TENANT, fase: "activo" }] : []),
      anelDoPepper: [SEGREDO, null],
      contadores: new ContadoresEmMemoria(),
    },
    anelDaAssinatura: [SEGREDO, null],
    relogio: () => INICIO,
  });
  const pedir = (caminho: string, corpo?: unknown, cabecalhos: Record<string, string> = { cookie: COOKIE }) =>
    app.fetch(
      new Request(`http://127.0.0.1/painel${caminho}`, {
        method: corpo === undefined ? "GET" : "POST",
        headers: corpo === undefined ? cabecalhos : { "content-type": "application/json", ...cabecalhos },
        ...(corpo === undefined ? {} : { body: JSON.stringify(corpo) }),
      }),
    );
  return { pedir, ditos, estado };
}

const ROTAS = [["/email", undefined], ["/email/codigo", {}], ["/email", {}], ["/email/confirmar", {}], ["/email/retirar", {}]] as const;

test("sem a flag as cinco rotas dão 404, e sem sessão 401, sem tocar em nada", async () => {
  const desligada = montar({ ligada: false });
  const ligada = montar();
  for (const [caminho, corpo] of ROTAS) {
    assert.equal((await desligada.pedir(caminho, corpo)).status, 404);
    assert.equal((await ligada.pedir(caminho, corpo, {})).status, 401);
    if (corpo !== undefined) assert.equal((await ligada.pedir(caminho, corpo, { cookie: COOKIE, "content-type": "text/plain" })).status, 400);
  }
  assert.deepEqual([ligada.ditos, desligada.ditos], [[], []]);
});

test("um cookie roubado não chega: sem o código do SMS o email não se grava", async () => {
  const { pedir, ditos } = montar();
  assert.equal((await pedir("/email/codigo", {})).status, 200);
  for (const codigo of ["000000", undefined, 111111, ""]) {
    const r = await pedir("/email", { email: "ladrao@loja.ao", codigo });
    assert.deepEqual([r.status, await r.json()], [422, { erro: "codigo" }]);
  }
  assert.equal(ditos.some(([o]) => o === "pedir"), false);
  assert.equal((await pedir("/email", { email: " Dona@Loja.ao ", codigo: "111111", tenant_id: "outro" })).status, 200);
  assert.deepEqual(ditos.at(-1)?.slice(0, 3), ["pedir", TENANT, NUMERO.revelar()]);
  assert.match(String(ditos.at(-1)?.[3]), /^dona@loja\.ao$/i);
});

test("um email mal escrito não gasta o código do SMS", async () => {
  const { pedir, ditos } = montar();
  for (const email of ["", "sem-arroba", null, 3]) assert.equal((await pedir("/email", { email, codigo: "111111" })).status, 400);
  assert.deepEqual(ditos, []);
});

test("o que falha diz-se: o limite, o envio e o código errado", async () => {
  const { pedir, estado, ditos } = montar();
  estado.recusa = true;
  assert.equal((await pedir("/email", { email: "a@b.ao", codigo: "111111" })).status, 429);
  estado.recusa = false;
  // Sem vaga para o email, o código do SMS fica por gastar.
  estado.cheio = true;
  ditos.length = 0;
  assert.equal((await pedir("/email", { email: "a@b.ao", codigo: "111111" })).status, 429);
  assert.deepEqual(ditos, []);
  estado.cheio = false;
  estado.falha = true;
  const r = await pedir("/email", { email: "a@b.ao", codigo: "111111" });
  assert.deepEqual([r.status, await r.json()], [503, { erro: "envio" }]);
  assert.equal((await pedir("/email/confirmar", { codigo: "000000" })).status, 422);
  assert.equal((await pedir("/email/confirmar", { codigo: "123456" })).status, 200);
  // A hora da sessão, e não a de agora: é ela que diz se ainda é o dono (KAM-552).
  assert.deepEqual(ditos.at(-1), ["confirmar", TENANT, "123456", INICIO.getTime()]);
  for (let i = 0; i <= LIMITE_POR_REDE; i += 1) await pedir("/email/confirmar", { codigo: "000000" });
  assert.equal((await pedir("/email/confirmar", { codigo: "123456" })).status, 429);
  for (let i = 0; i <= LIMITE_POR_REDE; i += 1) assert.equal((await pedir("/email/retirar", {})).status, 200);
});

test("entrar por email: o código vai para o email, e o certo abre o painel sem a sessão do registo", async () => {
  const { pedir, ditos } = montar();
  const { referencia } = (await (await pedir("/codigo", { telefone: "923 456 789", por: "email" }, {})).json()) as { referencia: string };
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(ditos, [["mandar", TENANT, NUMERO.revelar()]], "saiu também um SMS, ou saiu para outra loja");
  assert.equal((await pedir("/verificar", { referencia, codigo: "000000", por: "email" }, {})).status, 401);
  const r = await pedir("/verificar", { referencia, codigo: "654321", por: "email" }, {});
  assert.equal(r.status, 200);
  const cookies = r.headers.getSetCookie();
  assert.equal(cookies.some((c) => c.startsWith(`${NOME_DO_COOKIE}=`)), false);
  const s = lerSessao(cookies[0]?.slice(NOME_DO_COOKIE_DO_PAINEL.length + 1).split(";")[0], [SEGREDO, null], INICIO);
  assert.deepEqual([s?.tenantId, s?.dono], [TENANT, DONO]);
  // O código de um lado não serve no outro.
  assert.equal((await pedir("/verificar", { referencia, codigo: "654321" }, {})).status, 401);
  assert.equal((await pedir("/verificar", { referencia, codigo: "111111", por: "email" }, {})).status, 401);
});

test("o email não abre a ligação do número, que dá a sessão do registo", async () => {
  const { pedir, ditos } = montar();
  const { referencia } = (await (await pedir("/codigo", { telefone: "923 456 789", por: "email" }, {})).json()) as { referencia: string };
  const r = await pedir("/verificar", { referencia, codigo: "654321", por: "email", destino: "ligar" }, {});
  assert.deepEqual([r.status, r.headers.getSetCookie()], [401, []]);
  assert.equal(ditos.some(([o]) => o === "entrar" || o === "otp"), false);
});

test("a resposta é a mesma com email, sem email, sem painel e com a flag desligada", async () => {
  for (const [m, telefone] of [
    [montar(), "923 456 789"],
    [montar({ semEmail: true }), "923 456 789"],
    [montar(), SEM_PAINEL],
    [montar({ ligada: false }), "923 456 789"],
  ] as const) {
    const pedido = await m.pedir("/codigo", { telefone, por: "email" }, {});
    const corpo = (await pedido.json()) as { referencia: string };
    assert.deepEqual([pedido.status, Object.keys(corpo)], [200, ["referencia"]]);
    const r = await m.pedir("/verificar", { referencia: corpo.referencia, codigo: "000000", por: "email" }, {});
    assert.deepEqual([r.status, await r.json()], [401, { erro: "codigo" }]);
    assert.equal(m.ditos.some(([o]) => o === "sms" || o === "otp"), false);
  }
  // Um telefone sem painel pergunta à base na mesma.
  const m = montar();
  const { referencia } = (await (await m.pedir("/codigo", { telefone: SEM_PAINEL, por: "email" }, {})).json()) as { referencia: string };
  await m.pedir("/verificar", { referencia, codigo: "000000", por: "email" }, {});
  assert.deepEqual(m.ditos, [["entrar", "outra", "000000"]]);
});

test("com os SMS desligados, o código por email continua a sair, e o por SMS diz que não pode", async () => {
  const { pedir, ditos } = montar({ sms: false });
  assert.equal((await pedir("/codigo", { telefone: "923 456 789", por: "email" }, {})).status, 200);
  assert.deepEqual(ditos.map(([o]) => o), ["mandar"]);
  assert.equal((await pedir("/codigo", { telefone: "923 456 789" }, {})).status, 503);
  assert.equal(ditos.length, 1);
});

test("a página diz em que ponto está, com o email mascarado e o formulário que cabe", async () => {
  const { pedir, estado } = montar();
  const vazia = await (await pedir("/email")).text();
  assert.match(vazia, /Ainda não há nenhum email/);
  assert.doesNotMatch(vazia, /id="confirmar"|id="retirar"/);
  estado.vista = { estado: "por_provar", emailMascarado: "d•••@loja.ao" };
  const falta = await (await pedir("/email")).text();
  assert.match(falta, /d•••@loja\.ao/);
  assert.match(falta, /id="confirmar"/);
  const provado = paginaDoEmail("n", { estado: "provado", emailMascarado: "d•••@loja.ao" });
  assert.match(provado, /deixa de servir até confirmar o novo/);
  assert.doesNotMatch(provado, /id="confirmar"/);
  assert.match(paginaDoEmail("n", { estado: "do_anterior" }), /mudou de número/);
  assert.match(paginaDoEmail("n", { estado: "ilegivel" }), /não conseguimos ler/);
  assert.doesNotThrow(() => new vm.Script(GUIAO_DO_EMAIL));
});

test("o menu e o botão da entrada só aparecem com a flag, e o guião da entrada serve nos dois casos", () => {
  const antes = process.env["KAMBA_CODIGO_POR_EMAIL"];
  try {
    for (const [valor, ha] of [[undefined, false], ["ligada", true]] as const) {
      if (valor === undefined) delete process.env["KAMBA_CODIGO_POR_EMAIL"];
      else process.env["KAMBA_CODIGO_POR_EMAIL"] = valor;
      const entrada = paginaSemSessao("n");
      assert.equal(/href="\/painel\/email"/.test(moldura("n", "t", "")), ha);
      assert.equal(/<button type="button" id="por-email">/.test(entrada), ha);
      assert.doesNotThrow(() => new vm.Script(/<script[^>]*>([^]*)<\/script>/.exec(entrada)?.[1] ?? assert.fail("sem guião")));
    }
  } finally {
    if (antes === undefined) delete process.env["KAMBA_CODIGO_POR_EMAIL"];
    else process.env["KAMBA_CODIGO_POR_EMAIL"] = antes;
  }
});

test("o guião da entrada: depois de pedir por email, o código do SMS que apareceu entretanto ainda serve", async () => {
  const antes = process.env["KAMBA_CODIGO_POR_EMAIL"];
  process.env["KAMBA_CODIGO_POR_EMAIL"] = "ligada";
  const guiao = /<script[^>]*>([^]*)<\/script>/.exec(paginaSemSessao("n"))?.[1] ?? assert.fail("sem guião");
  if (antes === undefined) delete process.env["KAMBA_CODIGO_POR_EMAIL"];
  else process.env["KAMBA_CODIGO_POR_EMAIL"] = antes;
  const { pedir } = montar();
  const elementos = new Map<string, { ouvir?: (ev: unknown) => Promise<void>; textContent: string; hidden: boolean; elements: object }>();
  const elemento = (id: string) => {
    if (!elementos.has(id)) elementos.set(id, { textContent: "", hidden: true, elements: { telefone: { value: "923 456 789" }, codigo: { value: "" } } });
    const e = elementos.get(id) as NonNullable<ReturnType<typeof elementos.get>>;
    return Object.assign(e, { addEventListener: (_: string, f: (ev: unknown) => Promise<void>) => void (e.ouvir = f) });
  };
  const idas: string[] = [];
  vm.runInNewContext(guiao, {
    document: { getElementById: elemento },
    window: { location: { assign: (c: string) => void idas.push(c) } },
    fetch: (c: string, i: { body: string }) => pedir(c.replace("/painel", ""), JSON.parse(i.body), {}),
  });
  const escrever = async (codigo: string) =>
    elemento("conferir").ouvir?.({ preventDefault() {}, target: { elements: { codigo: { value: codigo } } } });
  await elemento("por-email").ouvir?.({});
  await escrever("000000");
  assert.match(elemento("saida").textContent, /não está certo/);
  assert.deepEqual(idas, []);
  await escrever("111111"); // o do SMS
  await escrever("654321"); // o do email
  assert.deepEqual(idas, ["/painel/produtos", "/painel/produtos"]);
});
