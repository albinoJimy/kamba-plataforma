/** O email do código de entrada (KAM-580): o pedido à Kassala, a leitura da resposta e a escolha de quem manda. Nada sai daqui. */

import assert from "node:assert/strict";
import { test } from "node:test";

import { codigoPorEmailLigado, correioDoCodigo, EmailNaoSaiuError, mascararEmail, SemFornecedorDeEmailError } from "../src/avisos/index.ts";
import { corpoMultipart, lerRespostaDoEmail, textoDoCodigo, URL_DO_EMAIL } from "../src/avisos/email.ts";
import { Email } from "../src/inscricao/index.ts";
import { EnvSecretProvider } from "../src/secrets/index.ts";
import { CodigoOtp } from "../src/sms/index.ts";
import { SemRespostaError, type Resposta } from "../src/sms/kassala.ts";

const ENV = {
  KAMBA_SECRET_SMS_AGREGADOR_CREDENCIAL: "chave-nova",
  KAMBA_SECRET_SMS_AGREGADOR_CREDENCIAL_ANTERIOR: "chave-velha",
  KAMBA_SECRET_EMAIL_CODIGO_CAIXA: "caixa@kamba.example",
  KAMBA_SECRET_EMAIL_CODIGO_SENHA: "senha da caixa",
};
const PARA = new Email("dona@loja.ao");
const CODIGO = new CodigoOtp("424242");
const ACEITE = { estado: 200, corpo: '{"status":true,"log":"Email enviado com sucesso.","metodo":"proprio"}' };

async function montar(respostas: (Resposta | Error)[], env: Record<string, string> = ENV, ambiente: "staging" | "prod" = "staging") {
  const pedidos: { corpo: string; tipo: string | undefined }[] = [];
  const alertas: string[] = [];
  const correio = await correioDoCodigo({
    ambiente,
    env,
    cofre: new EnvSecretProvider({ ambiente, env }),
    alerta: (m) => void alertas.push(m),
    transporte: async (corpo, tipo) => {
      pedidos.push({ corpo, tipo });
      const r = respostas.shift() ?? ACEITE;
      if (r instanceof Error) throw r;
      return r;
    },
  });
  return { correio, pedidos, alertas };
}

const campo = (corpo: string, nome: string): string | undefined => new RegExp(`name="${nome}"\\r\\n[^\\r]*\\r\\n\\r\\n([^]*?)\\r\\n--`).exec(corpo)?.[1];

test("manda os campos que a Kassala pede, com o código e o prazo, em multipart", async () => {
  const { correio, pedidos, alertas } = await montar([]);
  await correio.enviar(PARA, CODIGO, 5);
  assert.equal(pedidos.length, 1);
  const { corpo, tipo } = pedidos[0] as { corpo: string; tipo: string };
  const separador = /^multipart\/form-data; boundary=(kamba-[0-9a-f]{36})$/.exec(tipo)?.[1] ?? assert.fail(tipo);
  assert.ok(corpo.endsWith(`--${separador}--\r\n`));
  assert.equal(campo(corpo, "api_key"), "chave-nova");
  assert.equal(campo(corpo, "email"), "caixa@kamba.example");
  assert.equal(campo(corpo, "password"), "senha da caixa");
  assert.equal(campo(corpo, "destinatario"), "dona@loja.ao");
  assert.equal(campo(corpo, "mensagem"), textoDoCodigo("424242", 5));
  assert.match(textoDoCodigo("424242", 5), /424242.*5 minutos[^]*Não o partilhe/);
  assert.doesNotMatch(campo(corpo, "assunto") ?? "", /\d/, "o código não vai no assunto, que aparece no ecrã bloqueado");
  assert.deepEqual(alertas, []);
  assert.equal(URL_DO_EMAIL, "https://smsapi.sudomakes.com/api/enviar-email");
});

test("cada corpo tem um separador seu", () => {
  assert.notEqual(corpoMultipart({ a: "1" }).tipo, corpoMultipart({ a: "1" }).tipo);
});

test("lê a resposta pelo `status` verdadeiro, e diz quando saiu por outro remetente", () => {
  const casos: [number, string, string][] = [
    [200, ACEITE.corpo, "aceite"],
    [200, '{"status":true,"metodo":"fallback"}', "outro_remetente"],
    [200, '{"status":true}', "outro_remetente"],
    [200, '{"status":1}', "email_incerto"],
    [200, '{"status":false}', "email_recusado"],
    [200, "<html>", "email_incerto"],
    [401, "", "email_chave_recusada"],
    [422, "", "email_recusado"],
    [408, "", "email_incerto"],
    [502, '{"status":false}', "email_recusado"],
    [502, "", "email_incerto"],
  ];
  for (const [estado, corpo, esperado] of casos) assert.equal(lerRespostaDoEmail({ estado, corpo }), esperado, `${estado} ${corpo}`);
});

test("só uma chave recusada passa à anterior, e o que falha não leva segredo nenhum no erro", async () => {
  const roda = await montar([{ estado: 401, corpo: "" }, ACEITE]);
  await roda.correio.enviar(PARA, CODIGO, 5);
  assert.deepEqual(roda.pedidos.map((p) => campo(p.corpo, "api_key")), ["chave-nova", "chave-velha"]);
  for (const [resposta, motivo] of [
    [{ estado: 502, corpo: "" }, "email_incerto"],
    [new SemRespostaError(false), "email_sem_ligacao"],
    [new SemRespostaError(true), "email_incerto"],
    [new TypeError("senha da caixa"), "email_incerto"],
  ] as const) {
    const m = await montar([resposta]);
    await assert.rejects(m.correio.enviar(PARA, CODIGO, 5), (e) => e instanceof EmailNaoSaiuError && e.message === motivo && e.cause === undefined);
    assert.equal(m.pedidos.length, 1);
    assert.deepEqual(m.alertas, [motivo]);
  }
  const outro = await montar([{ estado: 200, corpo: '{"status":true,"metodo":"fallback"}' }]);
  await outro.correio.enviar(PARA, CODIGO, 5);
  assert.deepEqual(outro.alertas, ["email_outro_remetente"]);
});

test("em produção recusa; sem caixa ou sem chave manda pelo falso e di-lo; um domínio reservado nunca sai", async () => {
  await assert.rejects(montar([], ENV, "prod"), SemFornecedorDeEmailError);
  for (const falta of ["KAMBA_SECRET_SMS_AGREGADOR_CREDENCIAL", "KAMBA_SECRET_EMAIL_CODIGO_CAIXA", "KAMBA_SECRET_EMAIL_CODIGO_SENHA"]) {
    const m = await montar([], { ...ENV, [falta]: "" });
    await m.correio.enviar(PARA, CODIGO, 5);
    assert.deepEqual([m.pedidos.length, m.alertas], [0, ["email_so_o_falso"]], falta);
  }
  const m = await montar([]);
  for (const para of ["a@example.com", "a@loja.example.org", "a@ensaio.invalid", "a@ensaio.test"]) await m.correio.enviar(new Email(para), CODIGO, 5);
  assert.equal(m.pedidos.length, 0);
  await m.correio.enviar(new Email("a@myexample.com"), CODIGO, 5);
  assert.equal(m.pedidos.length, 1);
});

test("a flag só liga com «ligada», e o email mostra-se mascarado", () => {
  assert.equal(codigoPorEmailLigado({ KAMBA_CODIGO_POR_EMAIL: " ligada " }), true);
  for (const v of [undefined, "", "1", "Ligada"]) assert.equal(codigoPorEmailLigado({ KAMBA_CODIGO_POR_EMAIL: v }), false);
  assert.equal(mascararEmail("dona@loja.ao"), "d•••@loja.ao");
});
