/** O email do código de entrada (KAM-580): a conversa com o servidor de correio e a escolha de quem manda. Nada sai desta máquina. */

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import http from "node:http";
import net from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import tls from "node:tls";

import {
  codigoPorEmailLigado, correioDoCodigo, EmailNaoSaiuError, mascararEmail, mensagemDaLigacao, mensagemDoCertificado,
  OrigemDaSaidaEmFaltaError, SemFornecedorDeEmailError,
} from "../src/avisos/index.ts";
import { ASSUNTO, emailPelaCaixa, ligarAoCorreio, SERVIDOR, textoDoCodigo, type Ligar } from "../src/avisos/email.ts";
import { Email } from "../src/inscricao/index.ts";
import { EnvSecretProvider } from "../src/secrets/index.ts";
import { CodigoOtp } from "../src/sms/index.ts";

const CAIXA = "caixa@kamba.example";
const SENHA = "senha da caixa";
const ENV = { KAMBA_SECRET_EMAIL_CODIGO_CAIXA: CAIXA, KAMBA_SECRET_EMAIL_CODIGO_SENHA: SENHA };
const PARA = new Email("dona@loja.ao");
const CODIGO = new CodigoOtp("424242");
const CERTO = { ola: "220-ola\r\n220 pronto", EHLO: "250-kamba\r\n250-SIZE 1\r\n250 AUTH PLAIN", AUTH: "235 ok", MAIL: "250 ok", RCPT: "250 ok", DATA: "354 diga", corpo: "250 ok" };
type Guiao = Partial<Record<keyof typeof CERTO, string | null>>;

/** Um servidor de correio de ensaio. `null` cala-se; `""` desliga. */
function conversar(s: net.Socket | tls.TLSSocket, guiao: Guiao, ouvido: string[]): void {
  const g = { ...CERTO, ...guiao };
  let noCorpo = false;
  let resto = "";
  const responder = (r: string | null): void => {
    if (r === "") s.destroy();
    else if (r !== null) for (const pedaco of [`${r}\r`, "\n"]) s.write(pedaco);
  };
  s.on("error", () => {});
  s.on("data", (d) => {
    resto += d.toString();
    for (;;) {
      const fim = noCorpo ? "\r\n.\r\n" : "\r\n";
      const i = resto.indexOf(fim);
      if (i < 0) return;
      const dito = resto.slice(0, i);
      resto = resto.slice(i + fim.length);
      ouvido.push(dito);
      if (noCorpo) {
        noCorpo = false;
        responder(g.corpo);
      } else if (dito !== "QUIT") {
        const verbo = dito.slice(0, 4) as "EHLO";
        noCorpo = verbo === ("DATA" as string) && String(g.DATA).startsWith("354");
        responder(g[verbo]);
      }
    }
  });
  responder(g.ola);
}

async function comServidor(guiao: Guiao, usar: (ligar: Ligar, ouvido: string[]) => Promise<void>): Promise<void> {
  const ouvido: string[] = [];
  const servidor = net.createServer((s) => conversar(s, guiao, ouvido));
  await new Promise<void>((r) => servidor.listen(0, "127.0.0.1", r));
  const { port } = servidor.address() as net.AddressInfo;
  try {
    await usar(async () => {
      const s = net.connect(port, "127.0.0.1");
      await new Promise((r) => s.once("connect", r));
      return s;
    }, ouvido);
  } finally {
    servidor.close();
  }
}

async function montar(ligar: Ligar, env: Record<string, string> = ENV, ambiente: "staging" | "prod" = "staging") {
  const alertas: string[] = [];
  const correio = await correioDoCodigo({ ambiente, env, cofre: new EnvSecretProvider({ ambiente, env }), alerta: (m) => void alertas.push(m), ligar });
  return { correio, alertas };
}

test("manda o código pela nossa caixa, só com o que o servidor precisa de saber", async () => {
  await comServidor({}, async (ligar, ouvido) => {
    const { correio, alertas } = await montar(ligar);
    await correio.enviar(PARA, CODIGO, 5);
    assert.deepEqual(ouvido.slice(0, 5), [
      "EHLO kamba", `AUTH PLAIN ${Buffer.from(`\0${CAIXA}\0${SENHA}`).toString("base64")}`, `MAIL FROM:<${CAIXA}>`, "RCPT TO:<dona@loja.ao>", "DATA",
    ]);
    const [cabecalhos = "", corpo = ""] = (ouvido[5] ?? "").split("\r\n\r\n");
    assert.equal(Buffer.from(corpo, "base64").toString("utf8"), textoDoCodigo("424242", 5));
    assert.ok(cabecalhos.includes(`Subject: =?UTF-8?B?${Buffer.from(ASSUNTO).toString("base64")}?=`));
    assert.match(cabecalhos, /^Date: \w{3}, \d{2} \w{3} \d{4} [\d:]{8} \+0000$/m);
    assert.match(cabecalhos, /^Message-ID: <[0-9a-f-]{36}@kamba\.example>$/m);
    assert.ok(cabecalhos.split("\r\n").every((l) => l.length < 200 && !l.includes("424242")));
    assert.deepEqual(alertas, []);
  });
  assert.match(textoDoCodigo("424242", 5), /424242.*5 minutos[^]*Não o partilhe/);
  assert.doesNotMatch(ASSUNTO, /\d/, "o código não vai no assunto, que aparece no ecrã bloqueado");
});

test("o que falha diz-se por uma palavra, sem segredo, e só é incerto depois de a mensagem ter saído", async () => {
  const casos: [Guiao, string][] = [
    [{ ola: "554 nao" }, "email_recusado"],
    [{ AUTH: "535 5.7.8 senha da caixa" }, "email_senha_recusada"],
    [{ RCPT: "550 dona@loja.ao" }, "email_recusado"],
    [{ DATA: "451 limite" }, "email_recusado"],
    [{ corpo: "550 spam" }, "email_recusado"],
    [{ AUTH: "" }, "email_sem_ligacao"],
    [{ AUTH: null }, "email_sem_ligacao"],
    [{ corpo: "" }, "email_incerto"],
    [{ corpo: null }, "email_incerto"],
    [{ ola: `220-${"x".repeat(20_000)}` }, "email_sem_ligacao"],
  ];
  for (const [guiao, motivo] of casos) {
    await comServidor(guiao, async (ligar) => {
      const alertas: string[] = [];
      const correio = emailPelaCaixa({ caixa: CAIXA, senha: SENHA, ligar, alerta: (m) => void alertas.push(m), prazoMs: 300 });
      await assert.rejects(
        correio.enviar(PARA, CODIGO, 5),
        (e) => e instanceof EmailNaoSaiuError && e.message === motivo && e.cause === undefined,
        JSON.stringify(guiao).slice(0, 60),
      );
      assert.deepEqual(alertas, [motivo]);
    });
  }
});

test("um endereço que mudava o comando não chega a abrir a ligação", async () => {
  for (const mau of ["a>b@loja.ao", "a<b@loja.ao", '"a"@loja.ao']) {
    let para: Email;
    try {
      para = new Email(mau);
    } catch {
      continue;
    }
    const { correio } = await montar(async () => assert.fail("ligou"));
    await assert.rejects(correio.enviar(para, CODIGO, 5), /email_recusado/);
  }
});

test("pelo proxy: pede o túnel ao servidor certo, confere o certificado, e um túnel recusado não manda nada", async (t) => {
  assert.deepEqual(SERVIDOR, { nome: "smtp.gmail.com", porta: 465 });
  const pasta = mkdtempSync(join(tmpdir(), "correio-"));
  t.after(() => rmSync(pasta, { recursive: true }));
  const [chave, cert] = [join(pasta, "k"), join(pasta, "c")];
  execFileSync("openssl", ["req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "1", "-subj", "/CN=correio.test",
    "-addext", "subjectAltName=DNS:correio.test", "-keyout", chave, "-out", cert], { stdio: "ignore" });
  const ouvido: string[] = [];
  const servidor = tls.createServer({ key: readFileSync(chave), cert: readFileSync(cert) }, (s) => conversar(s, {}, ouvido));
  servidor.on("tlsClientError", () => {});
  await new Promise<void>((r) => servidor.listen(0, "127.0.0.1", r));
  const pedidos: string[] = [];
  let recusar = false;
  const proxy = http.createServer();
  proxy.on("connect", (req, socket: net.Socket) => {
    pedidos.push(String(req.url));
    socket.on("error", () => {});
    if (recusar) return void socket.end("HTTP/1.1 403 Forbidden\r\ncontent-length: 0\r\n\r\n");
    const la = net.connect((servidor.address() as net.AddressInfo).port, "127.0.0.1", () => {
      socket.write("HTTP/1.1 200 OK\r\n\r\n");
      la.pipe(socket).pipe(la);
    });
    la.on("error", () => socket.destroy());
  });
  await new Promise<void>((r) => proxy.listen(0, "127.0.0.1", r));
  t.after(() => (proxy.close(), servidor.close()));
  const env = { HTTPS_PROXY: `http://127.0.0.1:${(proxy.address() as net.AddressInfo).port}` };
  const alvo = { nome: "correio.test", porta: 465 };
  const mandar = async (o: Parameters<typeof ligarAoCorreio>[1]) => (await montar(ligarAoCorreio(env, o))).correio.enviar(PARA, CODIGO, 5);
  const ca = readFileSync(cert, "utf8");
  await mandar({ servidor: alvo, ca });
  assert.equal(ouvido.length > 5, true);
  while (ouvido.at(-1) !== "QUIT") await new Promise((r) => setTimeout(r, 5));
  assert.deepEqual(pedidos, ["correio.test:465"]);
  ouvido.length = 0;
  await assert.rejects(mandar({ servidor: alvo }), /email_sem_ligacao/, "um certificado que ninguém assinou");
  await assert.rejects(mandar({ servidor: { nome: "outro.test", porta: 465 }, ca }), /email_sem_ligacao/, "o certificado é de outro nome");
  recusar = true;
  await assert.rejects(mandar({ servidor: alvo, ca }), /email_sem_ligacao/);
  assert.deepEqual(ouvido, [], "a senha só se diz a quem provou quem é");
});

test("em produção recusa; sem caixa ou sem senha manda pelo falso e di-lo; um domínio reservado nunca sai", async () => {
  await assert.rejects(montar(async () => assert.fail("ligou"), ENV, "prod"), SemFornecedorDeEmailError);
  for (const falta of Object.keys(ENV)) {
    const m = await montar(async () => assert.fail("ligou"), { ...ENV, [falta]: "" });
    await m.correio.enviar(PARA, CODIGO, 5);
    assert.deepEqual(m.alertas, ["email_so_o_falso"], falta);
  }
  let ligou = 0;
  const m = await montar(async () => ((ligou += 1), Promise.reject(new Error(SENHA))));
  for (const para of ["a@example.com", "a@loja.example.org", "a@ensaio.invalid", "a@ensaio.test"]) await m.correio.enviar(new Email(para), CODIGO, 5);
  assert.equal(ligou, 0);
  await assert.rejects(m.correio.enviar(new Email("a@myexample.com"), CODIGO, 5), /email_sem_ligacao/);
  assert.equal(ligou, 1);
});

test("a flag só liga com «ligada», e o email mostra-se mascarado", () => {
  assert.equal(codigoPorEmailLigado({ KAMBA_CODIGO_POR_EMAIL: " ligada " }), true);
  for (const v of [undefined, "", "1", "Ligada"]) assert.equal(codigoPorEmailLigado({ KAMBA_CODIGO_POR_EMAIL: v }), false);
  assert.equal(mascararEmail("dona@loja.ao"), "d•••@loja.ao");
});

test("as mensagens de quem encerra a loja (KAM-098): a chave depois do cardinal, e o certificado inteiro em anexo", async () => {
  const chave = "k".repeat(43);
  const ligacao = mensagemDaLigacao("https://painel.example", chave, 30);
  assert.ok(ligacao.texto.includes(`https://painel.example/painel/encerramento#${chave}\n`));
  assert.ok(!ligacao.assunto.includes(chave) && ligacao.anexo === undefined);
  for (const ma of ["http://painel.example", "https://painel.example/x", ""]) {
    assert.throws(() => mensagemDaLigacao(ma, chave, 30), OrigemDaSaidaEmFaltaError);
  }
  const documento = { versao: "1.3.0", nota: "ção\r\n.\r\n", linhas: Array.from({ length: 400 }, (_, i) => `tabela ${i}`) };
  await comServidor({}, async (ligar, ouvido) => {
    const { correio } = await montar(ligar);
    await correio.mandar(PARA, mensagemDoCertificado(documento));
    const mensagem = ouvido[5] ?? "";
    const separador = /boundary="([^"]+)"/.exec(mensagem)?.[1] ?? assert.fail("sem separador");
    const partes = mensagem.split(`--${separador}`);
    assert.equal(partes.length, 4);
    assert.match(partes[2] ?? "", /filename="certificado-kamba\.json"/);
    const corpo = (i: number): string => Buffer.from((partes[i] ?? "").split("\r\n\r\n")[1] ?? "", "base64").toString("utf8");
    assert.match(corpo(1), /foram apagados/);
    assert.deepEqual(JSON.parse(corpo(2)), documento);
    assert.ok(mensagem.split("\r\n").every((l) => l.length < 200 && !l.startsWith(".")));
  });
});
