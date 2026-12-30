/**
 * O envio por HTTP (KAM-483, KAM-609), contra um servidor local e nunca contra um fornecedor: a Kassala não tem ambiente
 * de teste, e cada pedido era um SMS pago. Os números não são atribuíveis (`900 000 00x`), e o segundo fornecedor
 * é inventado: prova que se troca só com dados.
 */

import assert from "node:assert/strict";
import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";
import type { Duplex } from "node:stream";
import { after, before, beforeEach, describe, it } from "node:test";
import { inspect } from "node:util";

import { EnvSecretProvider } from "../src/secrets/index.ts";
import { SmsError, cunharDestino, fornecedorDeSms, type SmsProvider } from "../src/sms/index.ts";
import { NOMES_DE_FORNECEDOR, chavesDoFornecedor, perfilDeSms, type PerfilDeSms } from "../src/sms/perfil.ts";
import { SemRespostaError, SmsPorHttp, comporPedido, lerResposta, transporteDeSms, type Pedido, type Resposta } from "../src/sms/por_http.ts";

const PEPPER = Buffer.alloc(32, 0x5a);
const NUMERO = "+244900000001";
const OUTRO = "+244900000002";
const CHAVE = "chave-da-kassala-nova";
const ANTIGA = "chave-da-kassala-velha";
const ACEITE = JSON.stringify({ status: 1, otp: "SMS enviado com sucesso.", remetente: "SUDOMAKE" });

type Recebido = { readonly url: string; readonly corpo: Record<string, unknown> };

const KASSALA = perfilDeSms("kassala") as PerfilDeSms;

/** Um fornecedor de papel: guarda o que recebeu e responde pela ordem dada. */
function dePapel(...respostas: (Resposta | Error)[]) {
  const recebidos: Record<string, unknown>[] = [];
  const alertas: string[] = [];
  const transporte = async ({ corpo }: Pedido): Promise<Resposta> => {
    recebidos.push(JSON.parse(corpo) as Record<string, unknown>);
    const r = respostas.shift() ?? { estado: 200, corpo: ACEITE };
    if (r instanceof Error) throw r;
    return r;
  };
  return { recebidos, alertas, transporte, alerta: (m: string): number => alertas.push(m) };
}

const mandar = (sms: SmsProvider, chave = "aviso-0001", numero = NUMERO) =>
  sms.send(cunharDestino(numero, PEPPER), "avisos_por_dar", { por_ver: { pedidos: 2, pagamentos: 1 } }, chave);

async function erroDe(promessa: Promise<unknown>): Promise<SmsError> {
  try {
    await promessa;
  } catch (erro) {
    assert.ok(erro instanceof SmsError);
    return erro;
  }
  throw new assert.AssertionError({ message: "nao rejeitou" });
}

describe("kassala: o pedido e a resposta", () => {
  it("manda os três campos, com os nove algarismos, e aceita o `status` 1", async () => {
    const f = dePapel();
    const sms = new SmsPorHttp({ perfil: KASSALA, chaves: [CHAVE], ...f });
    const r = await mandar(sms);
    assert.deepEqual(f.recebidos, [
      {
        api_key: CHAVE,
        destinatario: "900000001",
        mensagem:
          "KAMBA: a sua loja tem 2 pedidos por ver e 1 pagamento por confirmar. " +
          "Escreva ola ao assistente no WhatsApp, ou veja no painel.",
      },
    ]);
    assert.deepEqual(r, { id: "kassala-aviso-0001", estado: "em_curso", repetido: false });
    assert.equal(await sms.status(r.id), "em_curso");
    assert.deepEqual(f.alertas, []);
  });

  it("lê o `status`, e não só o HTTP", () => {
    const casos: [number, string, string | null][] = [
      [200, ACEITE, null],
      [200, '{"status":-1,"otp":"Numero invalido"}', "sms_recusado"],
      [200, '{"status":-1,"otp":"Sem créditos"}', "sms_sem_saldo"],
      [401, '{"status":-1}', "sms_chave_recusada"],
      [403, '{"status":-1,"otp":"Sem creditos suficientes"}', "sms_sem_saldo"],
      [403, '{"status":-1,"otp":"Mensagem bloqueada"}', "sms_recusado"],
      [422, "", "sms_recusado"],
      [429, "", "sms_recusado"],
      // Daqui para baixo pode ter saído.
      [200, "", "sms_incerto"],
      [200, "null", "sms_incerto"],
      [200, "<html>", "sms_incerto"],
      [200, '{"status":0}', "sms_incerto"],
      [200, '{"status":true}', "sms_incerto"],
      [302, "", "sms_incerto"],
      [408, "", "sms_incerto"],
      [409, "", "sms_incerto"],
      [500, '{"status":-1}', "sms_incerto"],
      [502, "", "sms_incerto"],
    ];
    for (const [estado, corpo, esperado] of casos) assert.equal(lerResposta(KASSALA, { estado, corpo }), esperado, `${estado} ${corpo}`);
  });

  it("uma recusa pode tentar-se outra vez, com a mesma chave, e nunca condena o número", async () => {
    const f = dePapel({ estado: 200, corpo: '{"status":-1,"otp":"numero nao angolano"}' });
    const sms = new SmsPorHttp({ perfil: KASSALA, chaves: [CHAVE], ...f });
    assert.equal((await erroDe(mandar(sms))).codigo, "RATE_LIMITED");
    assert.equal((await mandar(sms)).repetido, false);
    assert.equal(f.recebidos.length, 2);
    assert.deepEqual(f.alertas, ["sms_recusado"]);
  });

  it("o que pode ter saído não se repete", async () => {
    for (const incerto of [{ estado: 502, corpo: "" }, new SemRespostaError(true), new TypeError("rebentou")]) {
      const f = dePapel(incerto);
      const sms = new SmsPorHttp({ perfil: KASSALA, chaves: [CHAVE, ANTIGA], ...f });
      assert.equal((await erroDe(mandar(sms))).codigo, "PROVIDER_DOWN");
      assert.deepEqual(await mandar(sms), { id: "", estado: "indeterminado", repetido: true });
      assert.equal(f.recebidos.length, 1);
      assert.deepEqual(f.alertas, ["sms_incerto"]);
    }
  });

  it("sem ligação nada saiu, e pode tentar-se mais tarde", async () => {
    const f = dePapel(new SemRespostaError(false));
    assert.equal((await erroDe(mandar(new SmsPorHttp({ perfil: KASSALA, chaves: [CHAVE], ...f })))).codigo, "RATE_LIMITED");
    assert.deepEqual(f.alertas, ["sms_sem_ligacao"]);
  });

  it("só uma chave recusada passa à anterior", async () => {
    const f = dePapel({ estado: 401, corpo: "" });
    await mandar(new SmsPorHttp({ perfil: KASSALA, chaves: [CHAVE, ANTIGA], ...f }));
    assert.deepEqual(f.recebidos.map((p) => p["api_key"]), [CHAVE, ANTIGA]);
    const duas = dePapel({ estado: 401, corpo: "" }, { estado: 401, corpo: "" });
    assert.equal((await erroDe(mandar(new SmsPorHttp({ perfil: KASSALA, chaves: [CHAVE, ANTIGA], ...duas })))).codigo, "RATE_LIMITED");
    assert.deepEqual(duas.alertas, ["sms_chave_recusada"]);
    const outra = dePapel({ estado: 403, corpo: "" });
    await erroDe(mandar(new SmsPorHttp({ perfil: KASSALA, chaves: [CHAVE, ANTIGA], ...outra })));
    assert.equal(outra.recebidos.length, 1);
  });

  it("um número que não é de telemóvel nem chega a sair", async () => {
    const f = dePapel();
    const erro = await erroDe(mandar(new SmsPorHttp({ perfil: KASSALA, chaves: [CHAVE], ...f }), "aviso-0001", "+244222000001"));
    assert.equal(erro.codigo, "INVALID_DESTINATION");
    assert.equal(f.recebidos.length, 0);
  });

  it("a chave, o número e a frase do fornecedor não saem em nenhum erro nem na inspecção", async () => {
    const eco = JSON.stringify({ status: -1, otp: `recusado ${CHAVE} 900000001` });
    for (const r of [{ estado: 403, corpo: eco }, { estado: 500, corpo: eco }, new Error(`${CHAVE} 900000001`)]) {
      const f = dePapel(r);
      const sms = new SmsPorHttp({ perfil: KASSALA, chaves: [CHAVE], ...f });
      const erro = await erroDe(mandar(sms));
      const dito = inspect(erro, { depth: 9, showHidden: true }) + inspect(sms, { depth: 9, showHidden: true }) + f.alertas.join();
      assert.ok(!dito.includes(CHAVE) && !dito.includes("900000001"), dito);
      assert.equal(erro.cause, undefined);
    }
  });
});

const pedido = (corpo: string): Pedido => ({ cabecalhos: { "content-type": "application/json" }, corpo });

describe("o transporte", () => {
  let servidor: Server;
  let origem = "";
  let responder: (r: ServerResponse, p: IncomingMessage) => void;
  const pedidos: Recebido[] = [];

  before(async () => {
    servidor = createServer((p, r) => {
      const pedacos: Buffer[] = [];
      p.on("data", (d: Buffer) => pedacos.push(d));
      p.on("end", () => {
        pedidos.push({ url: p.url ?? "", corpo: JSON.parse(Buffer.concat(pedacos).toString()) as Record<string, unknown> });
        responder(r, p);
      });
    });
    await new Promise<void>((ok) => servidor.listen(0, "127.0.0.1", ok));
    origem = `http://127.0.0.1:${(servidor.address() as AddressInfo).port}`;
  });
  after(() => {
    servidor.closeAllConnections();
    servidor.close();
  });
  beforeEach(() => void pedidos.splice(0));

  const semResposta = async (promessa: Promise<unknown>): Promise<boolean> => {
    try {
      await promessa;
    } catch (erro) {
      assert.ok(erro instanceof SemRespostaError);
      return erro.podeTerSaido;
    }
    throw new assert.AssertionError({ message: "respondeu" });
  };

  it("o endereço é o do fornecedor, em https", () => {
    assert.equal(KASSALA.url, "https://smsapi.sudomakes.com/api/enviar-sms");
  });

  it("entrega o estado e o corpo", async () => {
    responder = (r) => r.writeHead(200, { "content-type": "application/json" }).end(ACEITE);
    assert.deepEqual(await transporteDeSms({ env: {}, url: origem })(pedido('{"a":1}')), { estado: 200, corpo: ACEITE });
    assert.deepEqual(pedidos, [{ url: "/", corpo: { a: 1 } }]);
  });

  it("não segue um redireccionamento: a chave ia atrás", async () => {
    responder = (r) => r.writeHead(307, { location: `${origem}/outro` }).end();
    assert.equal((await transporteDeSms({ env: {}, url: origem })(pedido("{}"))).estado, 307);
    assert.equal(pedidos.length, 1);
  });

  it("sem resposta a tempo, ou com a ligação cortada, pode ter saído", async () => {
    responder = (): void => undefined;
    assert.equal(await semResposta(transporteDeSms({ env: {}, url: origem, prazoMs: 100 })(pedido("{}"))), true);
    responder = (_r, p) => p.socket.destroy();
    assert.equal(await semResposta(transporteDeSms({ env: {}, url: origem })(pedido("{}"))), true);
    responder = (r, p) => {
      r.writeHead(200, { "content-length": "50" }).write("{");
      setTimeout(() => p.socket.destroy(), 20);
    };
    assert.equal(await semResposta(transporteDeSms({ env: {}, url: origem })(pedido("{}"))), true);
    responder = (r) => r.writeHead(200).end("x".repeat(70_000));
    assert.equal(await semResposta(transporteDeSms({ env: {}, url: origem })(pedido("{}"))), true);
  });

  it("uma chave que não cabe num cabeçalho não sai, e não deixa um prazo a rebentar depois", async () => {
    const mau = { cabecalhos: { Authorization: "App a\nb" }, corpo: "{}" };
    assert.equal(await semResposta(transporteDeSms({ env: {}, url: origem, prazoMs: 20 })(mau)), false);
    await new Promise((ok) => setTimeout(ok, 60));
    assert.equal(pedidos.length, 0);
  });

  it("um *proxy* calado também tem prazo, e nada saiu", async () => {
    const abertos: Duplex[] = [];
    servidor.once("connect", (_p: IncomingMessage, s: Duplex) => abertos.push(s));
    const env = { HTTPS_PROXY: origem };
    const inicio = Date.now();
    assert.equal(await semResposta(transporteDeSms({ env, url: "https://fornecedor.exemplo", prazoMs: 100 })(pedido("{}"))), false);
    assert.ok(Date.now() - inicio < 2_000);
    assert.equal(abertos.length, 1);
    abertos[0]?.destroy();
  });

  it("sem ligação, ou com o túnel do *proxy* recusado, não saiu", async () => {
    assert.equal(await semResposta(transporteDeSms({ env: {}, url: "http://127.0.0.1:9" })(pedido("{}"))), false);
    // O que o `proxy-saida` faz a um destino fora da lista.
    const tuneis: (string | undefined)[] = [];
    servidor.once("connect", (p: IncomingMessage, s: Duplex) => {
      tuneis.push(p.url);
      s.end("HTTP/1.1 403 Forbidden\r\n\r\n");
    });
    assert.equal(await semResposta(transporteDeSms({ env: { HTTPS_PROXY: origem }, url: "https://fornecedor.exemplo" })(pedido("{}"))), false);
    assert.deepEqual(tuneis, ["fornecedor.exemplo:443"]);
    assert.equal(pedidos.length, 0);
  });
});

describe("a escolha do fornecedor", () => {
  const ENV = {
    KAMBA_SMS_PROVIDER: "kassala",
    KAMBA_SECRET_SMS_AGREGADOR_CREDENCIAL: CHAVE,
    KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS: "900000001, +244900000003",
  };
  function escolher(env: Record<string, string>, f = dePapel(), ambiente: "dev" | "staging" | "prod" = "staging") {
    const cofre = new EnvSecretProvider({ ambiente, env });
    return fornecedorDeSms({ ambiente, env, cofre, pepper: PEPPER, alerta: f.alerta, transporte: f.transporte });
  }

  it("só os números da lista recebem um SMS a sério", async () => {
    const f = dePapel();
    const sms = await escolher(ENV, f);
    const verdadeiro = await mandar(sms);
    const falso = await mandar(sms, "aviso-0002", OUTRO);
    await mandar(sms, "aviso-0003", "+244900000003");
    assert.deepEqual(f.recebidos.map((p) => p["destinatario"]), ["900000001", "900000003"]);
    assert.match(falso.id, /^fake-/);
    assert.equal(await sms.status(verdadeiro.id), "em_curso");
    assert.equal(await sms.status(falso.id), "em_curso");
  });

  it("sem a escolha, sem a chave, sem a lista ou com a lista estragada, só o falso", async () => {
    const casos: [Record<string, string>, string[]][] = [
      [{ ...ENV, KAMBA_SMS_PROVIDER: "" }, []],
      [{ ...ENV, KAMBA_SECRET_SMS_AGREGADOR_CREDENCIAL: "" }, ["sms_so_o_falso"]],
      [{ ...ENV, KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS: "" }, ["sms_so_o_falso"]],
      [{ ...ENV, KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS: "900000001, 12" }, ["sms_lista_invalida"]],
      [{ ...ENV, KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS: ", ," }, ["sms_lista_invalida"]],
    ];
    for (const [env, alertas] of casos) {
      const f = dePapel();
      assert.match((await mandar(await escolher(env, f))).id, /^fake-/);
      assert.equal(f.recebidos.length, 0);
      assert.deepEqual(f.alertas, alertas);
    }
  });

  it("em `prod` sem escolha recusa, e `desligado` recusa cada envio sem dizer enviado", async () => {
    const tudo = { ...ENV, KAMBA_SMS_SUBPROCESSADOR_ESTADO: "autorizado" };
    for (const envio of ["", "sim", "LIGADO", "falso"]) {
      await assert.rejects(escolher({ ...tudo, KAMBA_SMS_ENVIO: envio }, dePapel(), "prod"), { name: "EnvioDeSmsPorEscolherError" });
    }
    const f = dePapel();
    const sms = await escolher({ ...tudo, KAMBA_SMS_ENVIO: "desligado" }, f, "prod");
    await assert.rejects(mandar(sms), { name: "SmsError" });
    assert.equal(f.recebidos.length, 0);
  });

  it("em `prod` ligado manda a todos pela Kassala, e sem a chave, a autorização ou o fornecedor recusa", async () => {
    const ligado = { ...ENV, KAMBA_SMS_ENVIO: "ligado", KAMBA_SMS_SUBPROCESSADOR_ESTADO: "autorizado", KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS: "900000001" };
    const f = dePapel();
    const sms = await escolher(ligado, f, "prod");
    // O segundo número não está na lista: em `prod` não há parte nenhuma que vá para o falso.
    for (const r of [await mandar(sms), await mandar(sms, "aviso-0002", OUTRO)]) assert.doesNotMatch(r.id, /^fake-/);
    assert.equal(f.recebidos.length, 2);
    await assert.rejects(escolher({ ...ligado, KAMBA_SECRET_SMS_AGREGADOR_CREDENCIAL: "" }, dePapel(), "prod"), { name: "EnvioDeSmsPorEscolherError" });
    await assert.rejects(escolher({ ...ligado, KAMBA_SMS_SUBPROCESSADOR_ESTADO: "" }, dePapel(), "prod"));
    await assert.rejects(escolher({ ...ligado, KAMBA_SMS_PROVIDER: "" }, dePapel(), "prod"));
  });

  it("um fornecedor desconhecido recusa", async () => {
    await assert.rejects(escolher({ ...ENV, KAMBA_SMS_PROVIDER: "outro" }), { name: "SemFornecedorDeSmsError" });
  });

  it("a chave guardada para outro fornecedor não sai: fica o falso, e em `prod` recusa", async () => {
    const env = { ...ENV, KAMBA_SECRET_SMS_AGREGADOR_CREDENCIAL: `outro::${CHAVE}` };
    const f = dePapel();
    assert.match((await mandar(await escolher(env, f))).id, /^fake-/);
    assert.deepEqual([f.recebidos.length, f.alertas], [0, ["sms_so_o_falso"]]);
    const prod = { ...env, KAMBA_SMS_ENVIO: "ligado", KAMBA_SMS_SUBPROCESSADOR_ESTADO: "autorizado" };
    await assert.rejects(escolher(prod, dePapel(), "prod"), { name: "EnvioDeSmsPorEscolherError" });
  });

  it("a meio da troca, com as duas chaves no cofre, só se manda a do escolhido", async () => {
    const f = dePapel({ estado: 401, corpo: "" });
    const env = { ...ENV, KAMBA_SECRET_SMS_AGREGADOR_CREDENCIAL: "outro::a-do-novo", KAMBA_SECRET_SMS_AGREGADOR_CREDENCIAL_ANTERIOR: CHAVE };
    assert.equal((await erroDe(mandar(await escolher(env, f)))).codigo, "RATE_LIMITED");
    assert.deepEqual(f.recebidos.map((p) => p["api_key"]), [CHAVE]);
  });
});

/** Um fornecedor inventado, o mais diferente da Kassala que cabe num perfil. */
const OUTRO_FORNECEDOR = {
  url: "https://sms.fornecedor.exemplo/v2/mensagens",
  formato: "json",
  cabecalhos: { Authorization: "App {chave}" },
  corpo: { messages: [{ from: "KAMBA", to: [{ numero: "{internacional}" }], text: "{texto}", flash: false }] },
  resposta: {
    aceite_http: [200, 202],
    campo: "messages.0.estado",
    aceite: ["PENDING", "SENT"],
    recusado: ["REJECTED"],
    chave_recusada_http: [401, 403],
  },
  remetente: "KAMBA",
  remetente_por_rede: {},
  chave_sem_nome: false,
};
const perfilDe = (muda: Record<string, unknown> = {}): PerfilDeSms =>
  perfilDeSms("outro", { outro: { ...OUTRO_FORNECEDOR, ...muda } }) as PerfilDeSms;

describe("outro fornecedor, só com dados", () => {
  it("o pedido leva a chave no cabeçalho e o número e o texto onde ele os quer", () => {
    const p = comporPedido(perfilDe(), "c", "900000001", 'ola "{chave}" {x}');
    assert.deepEqual(p.cabecalhos, { Authorization: "App c", "content-type": "application/json" });
    // Uma marca dentro do texto não se troca, e as aspas não partem o JSON.
    assert.deepEqual(JSON.parse(p.corpo), {
      messages: [{ from: "KAMBA", to: [{ numero: "244900000001" }], text: 'ola "{chave}" {x}', flash: false }],
    });
  });

  it("em formulário, com o número com `+` e os caracteres escapados", () => {
    const p = comporPedido(perfilDe({ formato: "formulario", cabecalhos: {}, corpo: { k: "{chave}", To: "{e164}", Body: "{texto}", n: 1 } }), "a&b", "900000001", "ola & adeus=1");
    assert.equal(p.cabecalhos["content-type"], "application/x-www-form-urlencoded");
    assert.deepEqual([...new URLSearchParams(p.corpo)], [["k", "a&b"], ["To", "+244900000001"], ["Body", "ola & adeus=1"], ["n", "1"]]);
  });

  it("lê a resposta pelo perfil dele, e o que não conhece é incerto", () => {
    const dito = (estado: number, valor: unknown): string | null =>
      lerResposta(perfilDe(), { estado, corpo: JSON.stringify({ messages: [{ estado: valor }] }) });
    assert.deepEqual([dito(202, "SENT"), dito(200, "PENDING")], [null, null]);
    assert.equal(dito(200, "REJECTED"), "sms_recusado");
    assert.equal(dito(403, "SENT"), "sms_chave_recusada");
    assert.equal(dito(400, "SENT"), "sms_recusado");
    for (const [estado, valor] of [[200, "OUTRO"], [201, "SENT"], [500, "REJECTED"], [408, "REJECTED"], [200, null]] as const) {
      assert.equal(dito(estado, valor), "sms_incerto", `${estado} ${valor}`);
    }
    const soHttp = perfilDe({ resposta: { aceite_http: [204], chave_recusada_http: [401] } });
    assert.equal(lerResposta(soHttp, { estado: 204, corpo: "" }), null);
    assert.equal(lerResposta(soHttp, { estado: 200, corpo: "" }), "sms_incerto");
  });

  it("manda do princípio ao fim, por um servidor", async () => {
    const vistos: unknown[] = [];
    const servidor = createServer((p, r) => {
      let corpo = "";
      p.on("data", (d: Buffer) => (corpo += d.toString()));
      p.on("end", () => {
        vistos.push([p.headers.authorization, p.headers["content-type"], corpo.includes('"244900000001"')]);
        r.writeHead(202).end('{"messages":[{"estado":"SENT"}]}');
      });
    });
    await new Promise<void>((ok) => servidor.listen(0, "127.0.0.1", ok));
    try {
      const url = `http://127.0.0.1:${(servidor.address() as AddressInfo).port}`;
      const sms = new SmsPorHttp({ perfil: perfilDe(), chaves: ["c"], transporte: transporteDeSms({ env: {}, url }) });
      assert.deepEqual(await mandar(sms), { id: "outro-aviso-0001", estado: "em_curso", repetido: false });
      assert.equal(sms.nome, "outro");
    } finally {
      servidor.closeAllConnections();
      servidor.close();
    }
    assert.deepEqual(vistos, [["App c", "application/json", true]]);
  });

  it("cada chave do cofre é de um só fornecedor", () => {
    const outro = perfilDe();
    assert.deepEqual(chavesDoFornecedor(["outro::nova", ANTIGA], outro), ["nova"]);
    assert.deepEqual(chavesDoFornecedor(["outro::nova", ANTIGA], KASSALA), [ANTIGA]);
    assert.deepEqual(chavesDoFornecedor(["kassala::nova", "kassala::velha"], KASSALA), ["nova", "velha"]);
    assert.deepEqual(chavesDoFornecedor(["sem-nome", null], outro), []);
    for (const mal of ["Outro::a", "outro ::a", "outro.ao::a", "::a", "outro::"]) {
      for (const p of [outro, KASSALA]) assert.deepEqual(chavesDoFornecedor([mal, null], p), [], mal);
    }
    // Só o primeiro `::` separa: uma chave pode tê-los.
    assert.deepEqual(chavesDoFornecedor(["outro::a::b", null], outro), ["a::b"]);
  });

  it("os fornecedores que vão na imagem servem todos", () => {
    assert.ok(NOMES_DE_FORNECEDOR.includes("kassala"));
    for (const nome of NOMES_DE_FORNECEDOR) assert.equal(perfilDeSms(nome)?.nome, nome);
    for (const nome of ["", "nenhum", "toString", "__proto__"]) assert.equal(perfilDeSms(nome), null);
  });

  it("uma entrada mal escrita recusa-se e diz o campo", () => {
    const resposta = OUTRO_FORNECEDOR.resposta;
    const casos: [Record<string, unknown>, RegExp][] = [
      [{ url: "http://sms.exemplo/x" }, /url/],
      [{ url: "https://sms.exemplo:8443/x" }, /url/],
      [{ url: "https://u:p@sms.exemplo/x" }, /url/],
      [{ url: "https://sms.exemplo/x?k={chave}" }, /url/],
      [{ url: undefined }, /url/],
      [{ formato: "xml" }, /formato/],
      [{ metodo: "GET" }, /campo desconhecido: metodo/],
      [{ cabecalhos: {} }, /\{chave\}/],
      [{ cabecalhos: { Authorization: "{chave}", "Content-Length": "1" } }, /cabecalhos/],
      [{ cabecalhos: { Authorization: "App – {chave}" } }, /cabecalhos/],
      [{ cabecalhos: { Authorization: "{chave}", Numero: "{nacional}" } }, /cabecalhos/],
      [{ corpo: { to: "{nacional}" } }, /\{texto\}/],
      [{ corpo: { text: "{texto}" } }, /numero/],
      [{ corpo: { text: "{texto}", to: "{telefone}" } }, /marca desconhecida: \{telefone\}/],
      [{ corpo: { text: "{texto}", to: "{nacional}", x: null } }, /corpo/],
      [{ formato: "formulario" }, /formulario/],
      [{ resposta: undefined }, /resposta/],
      [{ resposta: { ...resposta, aceite_http: [500] } }, /aceite_http/],
      [{ resposta: { ...resposta, chave_recusada_http: [500] } }, /chave_recusada_http/],
      [{ resposta: { ...resposta, aceite: undefined } }, /andam juntos/],
      [{ resposta: { ...resposta, recusado: ["SENT"] } }, /aceita e recusa/],
      [{ resposta: { ...resposta, recusa: ["X"] } }, /campo desconhecido: resposta.recusa/],
      [{ remetente: "<b>" }, /remetente/],
      [{ remetente_por_rede: { Africell: "<b>" } }, /remetente_por_rede/],
      [{ chave_sem_nome: "sim" }, /chave_sem_nome/],
    ];
    for (const [muda, diz] of casos) {
      assert.throws(() => perfilDe(muda), (erro: Error) => erro.name === "PerfilInvalidoError" && diz.test(erro.message), String(diz));
    }
    assert.throws(() => perfilDeSms("fake", { fake: OUTRO_FORNECEDOR }), /nome/);
    const dois = { a1: { ...OUTRO_FORNECEDOR, chave_sem_nome: true }, a2: { ...OUTRO_FORNECEDOR, chave_sem_nome: true } };
    assert.throws(() => perfilDeSms("a1", dois), /chave_sem_nome/);
  });
});
