/** Cada página que pede um código por SMS diz de quem ele vem e onde o procurar (KAM-559, KAM-573). */

import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { test } from "node:test";

import { MODELOS, perfilDeSms } from "@kamba/core-ts/sms";

import { paginaDosContratos } from "../src/contratos/pagina.ts";
import { paginaDeVolta } from "../src/documentos/pagina.ts";
import { paginaDeRegisto } from "../src/pagina.ts";
import { paginaDeRecusaDaLigacao } from "../src/pagina_guia.ts";
import { paginaDosAvisos } from "../src/painel/avisos_sms.ts";
import { paginaDaConta } from "../src/painel/conta_bancaria.ts";
import { paginaDaSaida } from "../src/painel/encerramento.ts";
import { paginaDoEmail } from "../src/painel/email_de_entrada.ts";
import { paginaDoCodigoDaLigacao, paginaSemSessao } from "../src/painel/pagina.ts";
import { paginaDoTelefone } from "../src/painel/telefone.ts";
import { PROCURAR_O_SMS, procurarOSms } from "../src/procurar_o_sms.ts";
import { paginaDaRecuperacao } from "../src/recuperar/pagina.ts";

const N = "0123456789abcdef0123456789abcdef";
const AGORA = new Date("2026-12-28T09:00:00.000Z");
const troca = { estado: "pendente", prazo: new Date("2026-12-31T09:00:00.000Z"), daqui: true, daKamba: false } as const;

const DEPOIS = new Date(AGORA.getTime() + 300_000);
const EMAIL = { estado: "provado", emailMascarado: "a••@loja.example" } as const;
const SAIDA = {
  origem: "titular", d0: AGORA, canceladoAt: null, cancelavelAte: null, fases: [], certificado: false,
  porFechar: { encomendas: 0, reservas: 0, reembolsos: 0 }, dados: { estado: "prontos", geradoAt: AGORA, podeRefazer: true },
} as const;

/** Por ficheiro, as páginas dele com um campo para o código. */
const PAGINAS: Readonly<Record<string, readonly string[]>> = {
  "pagina.ts": [paginaDeRegisto({ desafio: "d", dificuldade: 1, nonce: N, chave: "c", token: "" })],
  "pagina_guia.ts": [paginaDeRecusaDaLigacao(N)],
  "painel/pagina.ts": [paginaSemSessao(N), paginaDoCodigoDaLigacao(N, "bilhete")],
  "painel/avisos_sms.ts": [paginaDosAvisos(N, { estado: "por_provar", numeroMascarado: "••• 789" })],
  "painel/email_de_entrada.ts": [paginaDoEmail(N, { estado: "nenhum" })],
  "painel/conta_bancaria.ts": [
    paginaDaConta(N, { actual: null, pedido: { id: "p", iban: "AO06", prazo: DEPOIS, smsAte: DEPOIS }, porSms: true, foraDoNumeroDaLoja: false, esperaAte: null }, true, AGORA),
  ],
  "painel/encerramento.ts": [paginaDaSaida(N, null, EMAIL), paginaDaSaida(N, SAIDA, EMAIL)],
  "painel/telefone.ts": [paginaDoTelefone(N, null, AGORA), paginaDoTelefone(N, troca, AGORA)],
  "documentos/pagina.ts": [paginaDeVolta(N, "desafio", 1)],
  "recuperar/pagina.ts": [paginaDaRecuperacao(N)],
  "contratos/pagina.ts": [paginaDosContratos(N)],
};

test("cada campo de código diz de quem vem o SMS e onde o procurar", () => {
  for (const [ficheiro, paginas] of Object.entries(PAGINAS)) {
    for (const html of paginas) {
      const campos = html.split("one-time-code").length - 1;
      assert.ok(campos > 0, `${ficheiro}: a página do ensaio não pede código`);
      assert.equal(html.split(PROCURAR_O_SMS).length - 1, campos, ficheiro);
    }
  }
});

test("uma página nova que peça um código entra neste ensaio", () => {
  const src = new URL("../src/", import.meta.url);
  const pedem = readdirSync(src, { recursive: true, encoding: "utf8" })
    .map((f) => f.replaceAll("\\", "/"))
    .filter((f) => f.endsWith(".ts") && readFileSync(new URL(f, src), "utf8").includes('autocomplete="one-time-code"'));
  assert.deepEqual(pedem.sort(), Object.keys(PAGINAS).sort());
});

test("o SMS do código diz «KAMBA», como a página promete", () => {
  assert.match(MODELOS.otp_conta_bancaria.corpo, /^KAMBA: /);
  assert.match(MODELOS.otp_posse_telefone.corpo, /^KAMBA: /);
  // Sem fornecedor escolhido não se promete um remetente.
  assert.match(PROCURAR_O_SMS, /^<p>O texto do SMS diz «KAMBA»\. .*sem o telefone tocar.*marcado como spam.*pasta de spam/);
  assert.match(
    procurarOSms(perfilDeSms("kassala")),
    /O nosso SMS vem de «KAMBA»\. Na rede Africell pode vir de «SUDOMAKE»\. O texto do SMS diz «KAMBA»\. .*pasta de spam/,
  );
  assert.match(procurarOSms({ remetente: "OUTRO", remetente_por_rede: {} }), /^<p>O nosso SMS vem de «OUTRO»\. O texto/);
});
