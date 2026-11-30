/**
 * O Graph falso como serviço do *compose* de dev (KAM-265).
 *
 * Três coisas, e as três por cima de TCP, que é como o consumidor e quem lê o
 * registo lhe falam: onde escuta, o que o registo mostra, e o que ele não mostra.
 */

import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { describe, it } from "node:test";
import { fileURLToPath } from "node:url";

import {
  CAMINHO_DA_SAUDE,
  CAMINHO_DO_REGISTO,
  CREDENCIAL_OMITIDA,
  GraphFalso,
  type EntradaDoRegisto,
} from "../src/graph.ts";
import { Gerador } from "../src/semente.ts";
import { arrancar } from "../src/servidor.ts";

const VERSAO = "v23.0";
const NUMERO = "123456789012345";
// Por partes: o `scan_secrets` lê uma credencial escrita por extenso.
const TOKEN = ["ensaio", "token", "do", "kam", "265"].join("-");
const NO_CORPO = ["ensaio", "no", "corpo"].join("-");

async function registoDe(base: string): Promise<readonly EntradaDoRegisto[]> {
  const resposta = await fetch(`${base}${CAMINHO_DO_REGISTO}`);
  assert.equal(resposta.status, 200);
  return ((await resposta.json()) as { pedidos: EntradaDoRegisto[] }).pedidos;
}

function enviar(base: string, corpo: unknown, cabecalhos: Record<string, string> = {}): Promise<Response> {
  return fetch(`${base}/${VERSAO}/${NUMERO}/messages`, {
    method: "POST",
    headers: { "content-type": "application/json", authorization: `Bearer ${TOKEN}`, ...cabecalhos },
    body: JSON.stringify(corpo),
  });
}

/** Se o servidor responde em `127.0.0.2`: com a escuta em `127.0.0.1` a ligação é recusada. */
async function respondeFora(porta: number): Promise<boolean> {
  try {
    return (await fetch(`http://127.0.0.2:${porta}${CAMINHO_DA_SAUDE}`)).ok;
  } catch {
    return false;
  }
}

// O macOS não encaminha o resto do 127/8, e lá a medição não distinguia os dois.
describe("onde escuta", { skip: process.platform === "darwin" }, () => {
  it("**sem a opção, o `ouvir()` fica em 127.0.0.1**", async () => {
    const s = await new GraphFalso(new Gerador("omissao")).ouvir();
    try {
      assert.equal(s.base, `http://127.0.0.1:${s.porta}`);
      assert.equal((await fetch(`${s.base}${CAMINHO_DA_SAUDE}`)).status, 200);
      assert.equal(await respondeFora(s.porta), false);
    } finally {
      await s.fechar();
    }
  });

  it("o comando sem `--endereco` também", async () => {
    const s = await arrancar([]);
    try {
      assert.equal(await respondeFora(s.porta), false);
    } finally {
      await s.fechar();
    }
  });

  it("com `--endereco 0.0.0.0` escuta em todos, e a base continua a ser um destino", async () => {
    const s = await arrancar(["--porta", "0", "--endereco", "0.0.0.0"]);
    try {
      assert.equal(await respondeFora(s.porta), true);
      assert.equal(s.base, `http://127.0.0.1:${s.porta}`);
    } finally {
      await s.fechar();
    }
  });

  it("uma porta ocupada é um erro, e não um processo à espera", async () => {
    const s = await arrancar([]);
    try {
      await assert.rejects(arrancar(["--porta", String(s.porta)]), /EADDRINUSE/);
    } finally {
      await s.fechar();
    }
  });
});

describe("as opções do comando", () => {
  it("recusa uma porta, um endereço ou uma opção que não servem", async () => {
    for (const argv of [
      ["--porta", "x"], ["--porta", ""], ["--porta", "65536"], ["--porta", "-1"],
      ["--endereco", "graph-falso"], ["--endereco", ""], ["--endereco"], ["--publico"],
    ]) {
      await assert.rejects(arrancar(argv), Error, argv.join(" "));
    }
  });

  it("dois arranques não repetem um wamid: a `outbound_messages` tem UNIQUE (wamid)", async () => {
    const wamids = new Set<string | null>();
    for (let i = 0; i < 2; i += 1) {
      const s = await arrancar([]);
      try {
        await enviar(s.base, { recipient: "AO.ENSAIO" });
        wamids.add((await registoDe(s.base))[0]?.mensagem ?? null);
      } finally {
        await s.fechar();
      }
    }
    assert.equal(wamids.size, 2);
    assert.ok(!wamids.has(null));
  });

  it("como processo: diz onde está, responde à sonda e pára com SIGTERM", async () => {
    const processo = spawn(process.execPath, [fileURLToPath(new URL("../src/servidor.ts", import.meta.url))], {
      stdio: ["ignore", "pipe", "inherit"],
    });
    const saiu = new Promise<number | null>((resolver) => processo.once("exit", resolver));
    const linha = await new Promise<string>((resolver) => processo.stdout.once("data", (d) => resolver(String(d))));
    const base = /http:\/\/127\.0\.0\.1:\d+/.exec(linha)?.[0];
    assert.ok(base !== undefined, linha);
    assert.equal((await fetch(`${base}${CAMINHO_DA_SAUDE}`)).status, 200);
    processo.kill("SIGTERM");
    // No Windows o `kill` termina o processo sem passar pelo tratador.
    assert.equal(await saiu, process.platform === "win32" ? null : 0);
  });
});

describe("o registo por HTTP", () => {
  it("cada entrada tem o método, o caminho, a versão, o identificador e o corpo", async () => {
    const s = await arrancar([]);
    try {
      const corpo = {
        messaging_product: "whatsapp",
        to: "999100000001",
        type: "template",
        // O `code` de um template é o idioma, e não uma credencial.
        template: { name: "confirmacao", language: { code: "pt_PT" }, components: [] },
      };
      const resposta = (await (await enviar(s.base, corpo)).json()) as { messages: { id: string }[] };
      assert.deepEqual(await registoDe(s.base), [
        {
          metodo: "POST",
          caminho: `/${VERSAO}/${NUMERO}/messages`,
          versao: VERSAO,
          mensagem: resposta.messages[0]?.id,
          estado: 200,
          corpo,
        },
      ]);
    } finally {
      await s.fechar();
    }
  });

  it("**não tem o `Authorization` nem o token**, em nenhuma entrada e em nenhum sítio dela", async () => {
    const s = await arrancar([]);
    try {
      // Antes do pedido que o leva no cabeçalho: a entrada que já lá está também conta.
      await enviar(s.base, { texto: `eco de ${TOKEN}`, [TOKEN]: [{ dentro: TOKEN }] }, { authorization: "Bearer outro" });
      await enviar(s.base, { text: { body: "ola" } });
      await fetch(`${s.base}/${VERSAO}/${TOKEN}/subscribed_apps?access_token=${TOKEN}`);
      await fetch(`${s.base}/${VERSAO}/oauth/access_token?code=ensaio-codigo&client_secret=ensaio-segredo`);
      await enviar(s.base, { access_token: NO_CORPO, client_secret: `${NO_CORPO}-tambem` });

      const texto = await (await fetch(`${s.base}${CAMINHO_DO_REGISTO}`)).text();
      assert.doesNotMatch(texto, /authorization|bearer/i);
      for (const credencial of [TOKEN, "outro", "ensaio-codigo", "ensaio-segredo", NO_CORPO, "ensaio-token-"]) {
        assert.ok(!texto.includes(credencial), credencial);
      }
      const entradas = (JSON.parse(texto) as { pedidos: EntradaDoRegisto[] }).pedidos;
      // O canário: o que se omitiu esteve lá, e o resto ficou.
      assert.deepEqual(entradas[0]?.corpo, {
        texto: `eco de ${CREDENCIAL_OMITIDA}`,
        [CREDENCIAL_OMITIDA]: [{ dentro: CREDENCIAL_OMITIDA }],
      });
      assert.deepEqual(entradas[1]?.corpo, { text: { body: "ola" } });
      assert.equal(entradas.length, 5);
    } finally {
      await s.fechar();
    }
  });

  it("um cabeçalho sem esquema e uma credencial que contém outra também se omitem por inteiro", () => {
    const g = new GraphFalso(new Gerador("esquema"));
    const pedir = (autorizacao: string, corpo: Record<string, unknown>) =>
      g.responder({
        metodo: "POST", caminho: `/${VERSAO}/${NUMERO}/messages`, consulta: {}, corpo,
        cabecalhos: { Authorization: autorizacao },
      });
    pedir("curto", { n: 1, nulo: null });
    pedir("curto-e-comprido", { a: "curto-e-comprido", b: "curto" });
    assert.deepEqual(g.registoParaLer().map((e) => e.corpo), [
      { n: 1, nulo: null },
      { a: CREDENCIAL_OMITIDA, b: CREDENCIAL_OMITIDA },
    ]);
  });

  it("nem aninhada, nem com outra caixa, nem codificada no caminho, nem dentro do wamid", async () => {
    const s = await arrancar([]);
    const valores = ["um", "dois", "tres", "quatro", "a|b+c/d"].map((v) => `ensaio-${v}`);
    const [um, dois, tres, quatro, especial] = valores as [string, string, string, string, string];
    try {
      await enviar(s.base, { dados: { access_token: um }, Access_Token: dois, access_tokens: 1, client_secret: [tres] });
      await fetch(`${s.base}/${VERSAO}/oauth/access_token`, {
        method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ code: quatro }),
      });
      for (const alvo of [TOKEN, especial]) {
        await fetch(`${s.base}/${VERSAO}/${encodeURIComponent(alvo)}/messages`, {
          method: "POST", headers: { authorization: `Bearer ${alvo}` }, body: "{}",
        });
      }
      const texto = await (await fetch(`${s.base}${CAMINHO_DO_REGISTO}`)).text();
      const entradas = (JSON.parse(texto) as { pedidos: EntradaDoRegisto[] }).pedidos;
      for (const valor of [...valores, TOKEN]) {
        assert.ok(!texto.includes(valor), valor);
        assert.ok(!texto.includes(encodeURIComponent(valor)), valor);
      }
      for (const e of entradas) {
        const aberto = Buffer.from((e.mensagem ?? "").replace(/^wamid\./, ""), "base64url").toString("utf8");
        assert.ok(!aberto.includes("ensaio-"), aberto);
      }
      assert.deepEqual(entradas.slice(2).map((e) => [e.caminho, e.mensagem, e.estado]), [
        [`/${VERSAO}/${CREDENCIAL_OMITIDA}/messages`, CREDENCIAL_OMITIDA, 200],
        [`/${VERSAO}/${CREDENCIAL_OMITIDA}/messages`, CREDENCIAL_OMITIDA, 200],
      ]);
    } finally {
      await s.fechar();
    }
  });

  it("um caminho `//` é um 404, e não a morte do processo", async () => {
    const s = await arrancar([]);
    try {
      assert.equal((await fetch(`${s.base}//`)).status, 404);
      assert.equal((await fetch(`${s.base}${CAMINHO_DA_SAUDE}`)).status, 200);
    } finally {
      await s.fechar();
    }
  });

  it("um envio recusado e um corpo que não é JSON também ficam, sem identificador", async () => {
    const g = new GraphFalso(new Gerador("recusa"), { envio: { cenario: "debito_excedido", vezes: 1 } });
    const s = await g.ouvir();
    try {
      await enviar(s.base, { to: "999100000001" });
      await fetch(`${s.base}/${VERSAO}/${NUMERO}/media`, {
        method: "POST", headers: { "content-type": "multipart/form-data; boundary=x" }, body: "--x--",
      });
      const entradas = await registoDe(s.base);
      assert.deepEqual(entradas.map((e) => [e.estado, e.mensagem]), [[429, null], [200, null]]);
      assert.deepEqual(entradas[1]?.corpo, { tipo: "multipart/form-data", octetos: 5 });
    } finally {
      await s.fechar();
    }
  });

  it("ler o registo e a sonda não entram no registo, e só o GET os lê", async () => {
    const s = await arrancar([]);
    try {
      await registoDe(s.base);
      await fetch(`${s.base}${CAMINHO_DA_SAUDE}`);
      assert.deepEqual(await registoDe(s.base), []);
      assert.equal((await fetch(`${s.base}${CAMINHO_DO_REGISTO}`, { method: "POST" })).status, 404);
      assert.equal((await registoDe(s.base)).length, 1);
    } finally {
      await s.fechar();
    }
  });
});
