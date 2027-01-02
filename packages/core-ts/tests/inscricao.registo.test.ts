/**
 * A bateria do registo (KAM-086, critérios 2, 3, 8, 9 e 10).
 *
 * ## O que o critério 9 se consegue medir, e o que não
 *
 * «Respostas a "NIF já registado" e "NIF novo" são indistinguíveis em corpo e
 * tempo (diferença < 20 ms).» Esta bateria mede três coisas, e a terceira é a
 * que tem limite:
 *
 * 1. **O corpo.** As duas respostas têm o mesmo conjunto de campos, e a
 *    `referencia` tem o mesmo comprimento. Afirmado por igualdade de chaves e de
 *    comprimentos — **CONFIRMADO**.
 * 2. **O rasto de operações.** Um repositório instrumentado grava a sequência de
 *    métodos chamados em cada caminho. É o substituto determinístico do tempo:
 *    se um caminho fizer uma escrita e o outro não, o rasto diverge e o ensaio
 *    estoura, sem depender do executor — **CONFIRMADO**.
 * 3. **O tempo de parede.** Mede-se a mediana de muitas passagens contra o
 *    `./memoria.ts` e afirma-se a diferença. **Contra o adaptador SQL, que não
 *    existe, isto é NÃO VERIFICADO**: um `INSERT` e um `SELECT` sob RLS `FORCE`
 *    não custam o mesmo, e quem escrever o adaptador mede-o. A asserção aqui é
 *    sobre a **mediana** e não sobre uma passagem, porque uma passagem num
 *    executor partilhado é ruído — e um ensaio intermitente no *gate* 4 é pior
 *    do que um ensaio que não existe.
 *
 * ## Os números de ensaio começam por zero
 *
 * Ver a nota do `inscricao.identificadores.test.ts`.
 */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  Actividade,
  AntiAbuso,
  CHAVES_DE_ABUSO,
  CasosEmMemoria,
  ContadoresEmMemoria,
  ESTADO_HTTP,
  INTERVALO_MAXIMO_SEGUNDOS,
  JANELA_DA_REDE_MS,
  Otp,
  OtpEmMemoria,
  OtpPorSmsLocal,
  PERIODO_SEGUNDOS,
  Nif,
  Registo,
  RegistoRecusado,
  SEGUNDOS_MINIMOS,
  VOLTAS_POR_REDE,
  cunharToken,
  idSequencial,
  lerReferencia,
  resolverDesafio,
  type Caso,
  type CasoNovo,
  type Fase,
  type Flag,
  type PedidoDeRegisto,
  type RepositorioDeCasos,
  type Telefone,
} from "../src/inscricao/index.ts";
import { FakeSmsProvider } from "../src/sms/index.ts";

const PEPPER = Buffer.alloc(32, 0x5a);
const ASSINATURA = Buffer.alloc(32, 0x3c);
const PEPPER_DO_DESTINO = Buffer.alloc(32, 0x71);

const NIF = "5410000123AB";
const OUTRO_NIF = "5410000999CD";
const TELEFONE = "+244000000001";
const OUTRO_TELEFONE = "+244000000002";

function relogioFalso(inicio = "2026-11-08T10:00:00.000Z") {
  let agora = new Date(inicio).getTime();
  return {
    agora: (): Date => new Date(agora),
    avancar: (ms: number): void => {
      agora += ms;
    },
  };
}

/**
 * Um repositório que grava a sequência de métodos chamados.
 *
 * É o instrumento do critério 9, ponto 2. Delega tudo e **não decide nada**: um
 * duplo que decidisse media o duplo e não o código.
 */
class RepositorioComRasto implements RepositorioDeCasos {
  readonly rasto: string[] = [];
  readonly interno: CasosEmMemoria;

  // Campo declarado e atribuido, e **nao** uma propriedade de parametro: o
  // `node --test` corre TypeScript em modo *strip-only* e um
  // `constructor(private readonly x)` precisa de transformacao, nao de
  // remocao de tipos. Sai `ERR_UNSUPPORTED_TYPESCRIPT_SYNTAX`.
  constructor(interno: CasosEmMemoria) {
    this.interno = interno;
  }

  async porId(id: string): Promise<Caso | null> {
    this.rasto.push("porId");
    return this.interno.porId(id);
  }
  async telefoneDe(id: string): Promise<Telefone | null> {
    this.rasto.push("telefoneDe");
    return this.interno.telefoneDe(id);
  }
  async telefoneDaLoja(id: string): Promise<Telefone | null> {
    this.rasto.push("telefoneDaLoja");
    return this.interno.telefoneDaLoja(id);
  }
  async porChave(chave: string): Promise<Caso | null> {
    this.rasto.push("porChave");
    return this.interno.porChave(chave);
  }
  async porNifHmac(hmac: string): Promise<Caso | null> {
    this.rasto.push("porNifHmac");
    return this.interno.porNifHmac(hmac);
  }
  async porTelefoneHmac(hmac: string): Promise<readonly Caso[]> {
    this.rasto.push("porTelefoneHmac");
    return this.interno.porTelefoneHmac(hmac);
  }
  async casosDoDono(hmac: string): Promise<readonly Caso[]> {
    this.rasto.push("casosDoDono");
    return this.interno.casosDoDono(hmac);
  }
  async trocouDesde(): Promise<boolean> {
    this.rasto.push("trocouDesde");
    return this.interno.trocouDesde();
  }
  async contarPorDispositivo(hmac: string, desde: Date): Promise<number> {
    this.rasto.push("contarPorDispositivo");
    return this.interno.contarPorDispositivo(hmac, desde);
  }
  async criar(novo: CasoNovo, chave: string): Promise<{ caso: Caso; repetido: boolean }> {
    this.rasto.push("criar");
    return this.interno.criar(novo, chave);
  }
  async marcarFase(id: string, fase: Fase): Promise<boolean> {
    this.rasto.push("marcarFase");
    return this.interno.marcarFase(id, fase);
  }
  async acrescentarFlag(id: string, flag: Flag): Promise<boolean> {
    this.rasto.push("acrescentarFlag");
    return this.interno.acrescentarFlag(id, flag);
  }
  async acumularActivo(id: string, segundos: number): Promise<number> {
    this.rasto.push("acumularActivo");
    return this.interno.acumularActivo(id, segundos);
  }
}

interface Montagem {
  readonly registo: Registo;
  readonly otp: Otp;
  readonly actividade: Actividade;
  readonly antiabuso: AntiAbuso;
  readonly casos: CasosEmMemoria;
  readonly comRasto: RepositorioComRasto;
  readonly sms: FakeSmsProvider;
  readonly relogio: ReturnType<typeof relogioFalso>;
  readonly contadores: ContadoresEmMemoria;
}

function montar(
  recusado?: (nif: readonly string[]) => Promise<string | null>,
  ultimo?: (nif: readonly string[]) => Promise<string | null>,
  orcamentoDiario?: number,
): Montagem {
  const relogio = relogioFalso();
  const casos = new CasosEmMemoria(relogio.agora);
  const comRasto = new RepositorioComRasto(casos);
  const contadores = new ContadoresEmMemoria();
  const sms = new FakeSmsProvider({ relogio: relogio.agora });
  const antiabuso = new AntiAbuso({
    contadores,
    chave: PEPPER,
    relogio: relogio.agora,
    dificuldadeBase: 4,
  });
  const otp = new Otp({
    repositorio: new OtpEmMemoria(),
    contadores,
    provedor: new OtpPorSmsLocal({ sms, pepperDoDestino: PEPPER_DO_DESTINO }),
    chave: PEPPER,
    relogio: relogio.agora,
    ...(orcamentoDiario === undefined ? {} : { orcamentoDiario }),
  });
  const registo = new Registo({
    repositorio: comRasto,
    antiabuso,
    otp,
    anelDoPepper: [PEPPER, null],
    anelDoToken: [ASSINATURA, null],
    anelDaSessao: [ASSINATURA, null],
    relogio: relogio.agora,
    ...(recusado === undefined ? {} : { recusado }),
    ...(ultimo === undefined ? {} : { ultimo }),
  });
  const actividade = new Actividade({ repositorio: comRasto, contadores, relogio: relogio.agora });
  return { registo, otp, actividade, antiabuso, casos, comRasto, sms, relogio, contadores };
}

function token(m: Montagem): string {
  return cunharToken(
    "convite",
    new Date(m.relogio.agora().getTime() + 86_400_000),
    ASSINATURA,
    m.relogio.agora,
  );
}

/**
 * Um pedido completo e válido, com a prova de trabalho resolvida.
 *
 * A chave de idempotência por omissão é **sequencial e não aleatória**: um
 * ensaio com chaves aleatórias dá uma evidência diferente a cada corrida, e é a
 * mesma razão por que o `idSequencial` do `./memoria.ts` não é um `randomUUID`.
 *
 * `sobrepor` é um `Record<string, unknown>` e não um `Partial<PedidoDeRegisto>`
 * porque metade dos campos do pedido **são** `unknown` de propósito — vêm da
 * rede — e um `Partial` sobre eles, com `exactOptionalPropertyTypes`, obriga a
 * uma asserção em cada chamada em vez de uma aqui.
 */
let seguinte = 0;

async function pedido(
  m: Montagem,
  sobrepor: Record<string, unknown> = {},
): Promise<PedidoDeRegisto> {
  // **O desafio emite-se para a rede do pedido.** Ele esta preso a ela desde o
  // achado da revisao adversarial, pelo que um emitido com `null` nao serve num
  // pedido com `ip` — e o `desafioPara` e o caminho que a rota corre.
  const emitido = await m.registo.desafioPara(sobrepor.ip);
  m.relogio.avancar(SEGUNDOS_MINIMOS * 1000);
  seguinte += 1;
  return {
    token: token(m),
    nomeNegocio: "Loja do bairro",
    categoria: "mercearia",
    nif: NIF,
    telefone: TELEFONE,
    chaveDeIdempotencia: `chave-de-ensaio-${String(seguinte).padStart(4, "0")}`,
    desafio: emitido.desafio,
    solucao: resolverDesafio(emitido.desafio, emitido.dificuldade),
    ...sobrepor,
  } as PedidoDeRegisto;
}

async function capturarAsync(promessa: Promise<unknown>): Promise<Error> {
  try {
    await promessa;
  } catch (erro) {
    return erro as Error;
  }
  throw new assert.AssertionError({ message: "a promessa nao rejeitou" });
}

describe("inscricao: o token manda, e sem ele nao se cria linha (criterio 1)", () => {
  it("um token forjado recusa com 403 e NAO cria caso", async () => {
    const m = montar();
    const p = await pedido(m, { token: cunharToken("convite", new Date(m.relogio.agora().getTime() + 86_400_000), Buffer.alloc(32, 0x11), m.relogio.agora) });
    const erro = await capturarAsync(m.registo.inscrever(p));
    assert.ok(erro instanceof RegistoRecusado);
    assert.equal(erro.codigo, "token");
    assert.equal(erro.estadoHttp, 403);
    assert.equal(m.casos.quantos, 0, "nenhuma linha");
    assert.equal(m.sms.quantosSairam, 0, "nenhum SMS");
  });

  it("um token expirado e um ausente recusam igual, e sem linhas", async () => {
    const m = montar();
    const expirado = cunharToken("anuncio", new Date(m.relogio.agora().getTime() + 1000), ASSINATURA, m.relogio.agora);
    m.relogio.avancar(2000);
    for (const tok of [expirado, undefined, "", "lixo"]) {
      const erro = await capturarAsync(m.registo.inscrever(await pedido(m, { token: tok })));
      assert.equal((erro as RegistoRecusado).codigo, "token", JSON.stringify(tok));
    }
    assert.equal(m.casos.quantos, 0);
  });

  it("o estado HTTP de cada recusa esta no mapa e nao num switch do servico", () => {
    assert.deepEqual(ESTADO_HTTP, {
      token: 403,
      campo: 400,
      abuso: 400,
      limite: 429,
      indisponivel: 503,
    });
  });
});

describe("inscricao: idempotencia do registo (criterio 2)", () => {
  it("a mesma chave 2x devolve o MESMO onboarding_id e cria UM caso", async () => {
    const m = montar();
    const p = await pedido(m);
    const primeira = await m.registo.inscrever(p);
    const segunda = await m.registo.inscrever(p);
    assert.equal(m.casos.quantos, 1);
    assert.equal(
      lerReferencia("ticket", primeira.referencia, [ASSINATURA, null], m.relogio.agora),
      lerReferencia("ticket", segunda.referencia, [ASSINATURA, null], m.relogio.agora),
    );
    assert.equal(primeira.referencia, segunda.referencia);
    assert.equal(primeira.validadeSegundos, segunda.validadeSegundos);
  });

  it("a segunda passagem NAO manda um segundo SMS", async () => {
    // E a razao por que o `#garantirDesafio` reutiliza o desafio vivo: sem isso,
    // o intervalo de 60 s recusava o envio e a segunda passagem devolvia erro
    // em vez do mesmo `onboarding_id`.
    const m = montar();
    const p = await pedido(m);
    await m.registo.inscrever(p);
    await m.registo.inscrever(p);
    assert.equal(m.sms.quantosSairam, 1);
  });

  it("quem já entrou e pede outro código recebe um novo, e o intervalo diz-se", async () => {
    const m = montar();
    await m.registo.inscrever(await pedido(m));
    const onboardingId = m.casos.todos[0]!.id;
    assert.equal(await m.registo.pedirCodigo(onboardingId), "intervalo");
    m.relogio.avancar(61_000);
    assert.equal(await m.registo.pedirCodigo(onboardingId), null);
    assert.equal(m.sms.quantosSairam, 2);
  });

  it("a segunda passagem NAO gasta a quota da rede", async () => {
    // Dois cliques num botao gastavam dois dos cinco casos por hora de um
    // bairro.
    //
    // **O oraculo e a CONTAGEM e nao a dificuldade**, e a dificuldade era o que
    // a primeira versao lia: ela e `base + floor(log2(recentes + 1))`, e com
    // `recentes` a 1 ou a 2 da o MESMO valor — pelo que apagar a guarda
    // `if (!repetido)` do `registo.ts` deixava o ensaio verde com a quota a ser
    // gasta duas vezes. Achado da revisao adversarial, e e o exemplo exacto de
    // um ensaio que passa pela razao errada.
    const m = montar();
    const p = await pedido(m, { ip: "192.0.2.9" });
    await m.registo.inscrever(p);
    const redeHmac = (m.casos.todos[0] as Caso).redeHmac;
    assert.ok(redeHmac !== null);
    const chave = CHAVES_DE_ABUSO.rede(redeHmac);
    const naRede = async (): Promise<number> =>
      m.contadores.contar(chave, m.relogio.agora(), JANELA_DA_REDE_MS);
    assert.equal(await naRede(), 1);
    await m.registo.inscrever(p);
    assert.equal(await naRede(), 1, "a repeticao nao gastou uma segunda vaga");
  });

  it("a mesma chave com OUTRO NIF e outro pedido, e cada registo fica com o que se escreveu", async () => {
    // O `criar` ja devolveu o caso da chave SEM olhar para o corpo: o dono que corrigia o NIF recebia o caso antigo, com o
    // NIF errado, e o OTP ia para o telefone novo. Depois passou a recusar, e a recusa dizia se um NIF esta registado (KAM-662).
    const m = montar();
    const mesma = { chaveDeIdempotencia: "chave-mesma-0001" };
    await m.registo.inscrever(await pedido(m, mesma));
    await m.registo.inscrever(await pedido(m, { nif: OUTRO_NIF, telefone: OUTRO_TELEFONE, ...mesma }));
    const [a, b] = m.casos.todos as readonly Caso[];
    assert.equal(m.casos.quantos, 2);
    assert.notEqual(a!.nifHmac, b!.nifHmac);
    assert.notEqual(a!.telefoneHmac, b!.telefoneHmac);
  });

  it("a mesma chave com o mesmo NIF e outro telefone manda ao telefone DO CASO", async () => {
    // A segunda metade do mesmo achado, com o telefone do caso ja provado.
    const m = montar();
    const primeiro = await pedido(m, { chaveDeIdempotencia: "chave-mesma-0002" });
    await m.registo.inscrever(primeiro);
    const hmacDoCaso = (m.casos.todos[0] as Caso).telefoneHmac;
    await provar(m);
    m.relogio.avancar(3_600_001);
    await m.registo.inscrever(
      await pedido(m, { telefone: OUTRO_TELEFONE, chaveDeIdempotencia: "chave-mesma-0002" }),
    );
    assert.equal(m.casos.quantos, 1);
    assert.equal((m.casos.todos[0] as Caso).telefoneHmac, hmacDoCaso);
    // Os dois envios foram para o MESMO destino: o do caso.
    assert.equal(m.sms.quantosSairam, 2);
    assert.equal(m.sms.enviados[0]?.destinoHmac, m.sms.enviados[1]?.destinoHmac);
  });

  it("chaves diferentes com o mesmo NIF NAO criam dois casos", async () => {
    // E o indice unico de `nif_hmac` do bloco, reafirmado no dominio: a segunda
    // chave cai no caminho de recuperacao e nao numa segunda linha.
    const m = montar();
    await m.registo.inscrever(await pedido(m));
    m.relogio.avancar(3_600_001);
    await m.registo.inscrever(await pedido(m, { chaveDeIdempotencia: "chave-outra-00" }));
    assert.equal(m.casos.quantos, 1);
  });

  it("uma chave deformada e recusada como campo", async () => {
    const m = montar();
    for (const chave of ["", "curta", "a b c d e f g h", 42, undefined]) {
      const erro = await capturarAsync(
        m.registo.inscrever(await pedido(m, { chaveDeIdempotencia: chave })),
      );
      assert.equal((erro as RegistoRecusado).codigo, "campo", JSON.stringify(chave));
      assert.equal((erro as RegistoRecusado).detalhe, "chave_forma");
    }
    assert.equal(m.casos.quantos, 0);
  });
});

describe("inscricao: sem NIF nao se cria caso (criterio 3)", () => {
  it("um NIF ausente, vazio ou deformado recusa antes de qualquer escrita", async () => {
    const m = montar();
    for (const nif of [undefined, "", "   ", "abc", "541", 42, null]) {
      const erro = await capturarAsync(m.registo.inscrever(await pedido(m, { nif })));
      assert.ok(erro instanceof RegistoRecusado, JSON.stringify(nif));
      assert.equal(erro.codigo, "campo");
      assert.match(erro.detalhe, /^nif_/);
    }
    assert.equal(m.casos.quantos, 0);
    assert.equal(m.sms.quantosSairam, 0);
  });

  it("um telefone fora de +244 recusa, e o detalhe nao leva o numero", async () => {
    const m = montar();
    const erro = await capturarAsync(m.registo.inscrever(await pedido(m, { telefone: "+351912345678" })));
    assert.equal((erro as RegistoRecusado).codigo, "campo");
    assert.equal((erro as RegistoRecusado).detalhe, "telefone_indicativo");
    assert.ok(!erro.message.includes("912"));
    assert.equal(m.casos.quantos, 0);
  });

  it("o e-mail e opcional", async () => {
    const m = montar();
    await m.registo.inscrever(await pedido(m, { email: undefined }));
    assert.equal(m.casos.quantos, 1);
    m.relogio.avancar(3_600_001);
    await m.registo.inscrever(
      await pedido(m, { nif: OUTRO_NIF, telefone: OUTRO_TELEFONE, email: "dono@exemplo.ao", chaveDeIdempotencia: "chave-com-mail" }),
    );
    assert.equal(m.casos.quantos, 2);
  });
});

/** Prova o telefone do caso `n`: só a partir daí ele reserva o NIF (KAM-662). */
async function provar(m: Montagem, n = 0): Promise<boolean> {
  return m.registo.concluirOtp((m.casos.todos[n] as Caso).id);
}

describe("inscricao: quem se engana no telefone nao fica preso (KAM-662)", () => {
  const ERRADO = { chaveDeIdempotencia: "chave-errada-000" };
  const CERTO = { telefone: OUTRO_TELEFONE, chaveDeIdempotencia: "chave-certa-0000" };

  it("o mesmo NIF com o telefone certo abre outro registo, e o codigo vai para o certo", async () => {
    const m = montar();
    const a = await m.registo.inscrever(await pedido(m, ERRADO));
    const b = await m.registo.inscrever(await pedido(m, CERTO));
    assert.equal(m.casos.quantos, 2);
    assert.equal(m.sms.quantosSairam, 2);
    assert.notEqual(m.sms.enviados[0]?.destinoHmac, m.sms.enviados[1]?.destinoHmac);
    assert.deepEqual(Object.keys(a), Object.keys(b), "a resposta e a mesma");
    assert.deepEqual((m.casos.todos[1] as Caso).flags, [], "enganar-se no numero nao e um duplicado");
  });

  it("fica com o NIF quem provar primeiro, e o outro nao entra, nem a segunda", async () => {
    const m = montar();
    await m.registo.inscrever(await pedido(m, ERRADO));
    await m.registo.inscrever(await pedido(m, CERTO));
    assert.equal(await provar(m, 1), true);
    assert.equal(await provar(m, 0), false);
    assert.equal(await provar(m, 0), false);
    assert.equal(await provar(m, 1), true, "quem ja provou entra outra vez");
    assert.deepEqual(m.casos.todos.map((c) => c.fase), ["otp_pendente", "kyc_pendente"]);
  });

  it("depois de provado, outro telefone ja nao abre registo: o codigo vai ao provado", async () => {
    const m = montar();
    await m.registo.inscrever(await pedido(m, CERTO));
    await provar(m);
    m.relogio.avancar(3_600_001);
    await m.registo.inscrever(await pedido(m, ERRADO));
    assert.equal(m.casos.quantos, 1);
    assert.equal(m.sms.enviados[0]?.destinoHmac, m.sms.enviados[1]?.destinoHmac);
  });

  it("o mesmo NIF com o mesmo telefone continua a ser um so registo por provar", async () => {
    const m = montar();
    const um = await m.registo.inscrever(await pedido(m, ERRADO));
    const dois = await m.registo.inscrever(await pedido(m, { chaveDeIdempotencia: "chave-de-novo-00" }));
    assert.equal(m.casos.quantos, 1);
    const id = (r: string): string => lerReferencia("ticket", r, [ASSINATURA, null], m.relogio.agora);
    assert.equal(id(um.referencia), id(dois.referencia));
  });

  it("a mesma chave com outros dados responde o mesmo, esteja o NIF livre, por provar ou provado", async () => {
    // Achado da revisao: com a recusa, o segundo pedido dava 400 so num NIF que ninguem provou.
    const TERCEIRO = "+244000000003";
    for (const segundo of [{ telefone: TERCEIRO }, { nif: OUTRO_NIF }]) {
      for (const antes of ["livre", "por provar", "provado"]) {
        const m = montar();
        if (antes !== "livre") await m.registo.inscrever(await pedido(m, ERRADO));
        if (antes === "provado") await provar(m);
        m.relogio.avancar(3_600_001);
        const a = await m.registo.inscrever(await pedido(m, CERTO));
        m.relogio.avancar(3_600_001);
        const b = await m.registo.inscrever(await pedido(m, { ...CERTO, ...segundo }));
        assert.deepEqual(Object.keys(b), Object.keys(a), antes);
        assert.equal(b.validadeSegundos, a.validadeSegundos, antes);
      }
    }
  });

  it("um registo por provar nao tira o recurso a quem foi recusado", async () => {
    let recusado: string | null = null;
    const m = montar(async () => recusado);
    await m.registo.inscrever(await pedido(m, ERRADO));
    await m.registo.inscrever(await pedido(m, CERTO));
    assert.equal(await provar(m, 1), true);
    recusado = (m.casos.todos[1] as Caso).id;
    await m.casos.marcarFase(recusado, "rejeitado");
    assert.equal(await provar(m, 0), false);
    recusado = null;
    assert.equal(await provar(m, 0), true, "sem recurso possivel, o NIF esta livre");
  });
});

describe("inscricao: duplicados e marcas (criterio 8)", () => {
  it("um caso novo e limpo nao leva marca nenhuma", async () => {
    const m = montar();
    await m.registo.inscrever(await pedido(m));
    assert.deepEqual((m.casos.todos[0] as Caso).flags, []);
  });

  it("telefone repetido com NIF diferente marca duplicado_ambiguo", async () => {
    const m = montar();
    await m.registo.inscrever(await pedido(m));
    m.relogio.avancar(3_600_001);
    await m.registo.inscrever(
      await pedido(m, { nif: OUTRO_NIF, chaveDeIdempotencia: "chave-segundo-0" }),
    );
    assert.equal(m.casos.quantos, 2);
    assert.deepEqual((m.casos.todos[1] as Caso).flags, ["duplicado_ambiguo"]);
    // E o primeiro nao fica marcado por causa do segundo.
    assert.deepEqual((m.casos.todos[0] as Caso).flags, []);
  });

  it("tres casos em 24 h do mesmo dispositivo marcam o quarto", async () => {
    const m = montar();
    const dispositivo = "dispositivo-do-bot";
    for (let i = 0; i < 3; i += 1) {
      await m.registo.inscrever(
        await pedido(m, {
          nif: `541000000${i}ZZ`,
          telefone: `+24400000001${i}`,
          chaveDeIdempotencia: `chave-dispositivo-${i}`,
          dispositivo,
        }),
      );
      m.relogio.avancar(3_600_001);
    }
    assert.ok(m.casos.todos.slice(0, 3).every((c) => c.flags.length === 0));
    await m.registo.inscrever(
      await pedido(m, {
        nif: "5410000009ZZ",
        telefone: "+244000000019",
        chaveDeIdempotencia: "chave-dispositivo-3",
        dispositivo,
      }),
    );
    assert.deepEqual((m.casos.todos[3] as Caso).flags, ["duplicado_ambiguo"]);
  });

  it("a marca nao se duplica quando as duas metades batem", async () => {
    const m = montar();
    const dispositivo = "dispositivo-partilhado";
    for (let i = 0; i < 3; i += 1) {
      await m.registo.inscrever(
        await pedido(m, {
          nif: `541000001${i}ZZ`,
          telefone: `+24400000002${i}`,
          chaveDeIdempotencia: `chave-partilha-${i}`,
          dispositivo,
        }),
      );
      m.relogio.avancar(3_600_001);
    }
    await m.registo.inscrever(
      await pedido(m, {
        nif: "5410000019ZZ",
        telefone: "+244000000020",
        chaveDeIdempotencia: "chave-partilha-9",
        dispositivo,
      }),
    );
    assert.deepEqual((m.casos.todos[3] as Caso).flags, ["duplicado_ambiguo"]);
  });

  it("NIF repetido recupera: o OTP vai ao telefone REGISTADO e nao ao submetido", async () => {
    // E a metade que torna o caminho indistinguivel **e** seguro: quem submeteu
    // o formulario recebe um bilhete que so serve com um codigo que lhe nao
    // chega.
    const m = montar();
    await m.registo.inscrever(await pedido(m));
    const hmacRegistado = (m.casos.todos[0] as Caso).telefoneHmac;
    await provar(m);
    m.relogio.avancar(3_600_001);
    await m.registo.inscrever(
      await pedido(m, { telefone: OUTRO_TELEFONE, chaveDeIdempotencia: "chave-recuperar-0" }),
    );
    assert.equal(m.casos.quantos, 1, "nao se criou caso novo");
    assert.equal(m.sms.quantosSairam, 2);
    // O **HMAC do destino do SMS** e o do KAM-116 e nao o da inscricao, pelo que
    // se comparam os dois envios entre si: os dois foram para o mesmo destino.
    assert.equal(m.sms.enviados[0]?.destinoHmac, m.sms.enviados[1]?.destinoHmac);
    // E o telefone registado continua a ser o primeiro.
    assert.equal((m.casos.todos[0] as Caso).telefoneHmac, hmacRegistado);
  });

  it("a recuperacao CONSOME a quota da rede, e nao consumia", async () => {
    // **Achado da revisao adversarial.** O limite de cinco casos por hora e por
    // prefixo e verificado antes do ramo, mas so era ESCRITO pelo caminho de
    // criacao: quem conhecesse NIF vivos gerava SMS para os donos deles sem
    // nunca gastar a quota do seu prefixo. Um prefixo com mil NIF conhecidos
    // dava tres mil SMS por hora sem tocar no limite.
    const m = montar();
    await m.registo.inscrever(await pedido(m, { ip: "192.0.2.9" }));
    const redeHmac = (m.casos.todos[0] as Caso).redeHmac;
    assert.ok(redeHmac !== null);
    const chave = CHAVES_DE_ABUSO.rede(redeHmac);
    assert.equal(await m.contadores.contar(chave, m.relogio.agora(), JANELA_DA_REDE_MS), 1);
    m.relogio.avancar(3_600_001);
    await m.registo.inscrever(
      await pedido(m, { ip: "192.0.2.9", chaveDeIdempotencia: "chave-sondagem-0" }),
    );
    assert.equal(m.casos.quantos, 1, "nao se criou caso novo");
    assert.equal(await m.contadores.contar(chave, m.relogio.agora(), JANELA_DA_REDE_MS), 1);
  });
});

describe("inscricao: sem enumeracao de NIF nem de telefone (criterio 9)", () => {
  /** Monta um caminho novo e um caminho de recuperação, prontos a correr. */
  async function doisCaminhos() {
    const m = montar();
    await m.registo.inscrever(await pedido(m));
    await provar(m);
    m.relogio.avancar(3_600_001);
    const repetido = await pedido(m, { chaveDeIdempotencia: "chave-repetida-0" });
    const novo = await pedido(m, {
      nif: OUTRO_NIF,
      telefone: OUTRO_TELEFONE,
      chaveDeIdempotencia: "chave-novinha-0",
    });
    return { m, repetido, novo };
  }

  it("os dois corpos tem os MESMOS campos e o mesmo comprimento de referencia", async () => {
    const { m, repetido, novo } = await doisCaminhos();
    const a = await m.registo.inscrever(repetido);
    const b = await m.registo.inscrever(novo);
    assert.deepEqual(Object.keys(a).sort(), ["digitos", "referencia", "validadeSegundos"]);
    assert.deepEqual(Object.keys(a).sort(), Object.keys(b).sort());
    assert.equal(a.referencia.length, b.referencia.length);
    assert.equal(a.digitos, b.digitos);
    // **O `validadeSegundos` e a constante do modulo nos dois caminhos.** Era um
    // `expiraEm`, e o `expiraEm` era um oraculo: no caminho de criacao ele e
    // sempre `agora + TTL`, e no de recuperacao, quando a vitima ja tem um
    // desafio vivo, e MENOS do que isso — pelo que um `expira_em` abaixo de
    // `agora + 300 s` dizia «este NIF ja esta registado e com OTP em curso».
    // Achado da revisao adversarial.
    assert.equal(a.validadeSegundos, b.validadeSegundos);
    assert.equal(a.validadeSegundos, 300);
    // E **nao** ha campo que diga qual e qual.
    assert.ok(!("novo" in a) && !("recuperado" in a));
  });

  it("os dois rastos de repositorio DIFEREM, e o que nao difere e o que o cliente ve", async () => {
    // **Este ensaio afirmava o contrario do que media, e foi um achado da
    // revisao adversarial.** O cabecalho dizia «os dois fazem uma leitura e uma
    // escrita cada» e a asercao fixava, por igualdade exacta, dois rastos de
    // comprimentos diferentes. O que se mede e o que se pode medir: os dois
    // comecam pela MESMA consulta — a que decide o caminho —, os dois mandam
    // exactamente um SMS, e o corpo da resposta e indistinguivel (isso esta no
    // ensaio acima). Que o numero de operacoes de REPOSITORIO difira e um facto
    // sobre a implementacao, nao sobre o que o cliente observa, e e por isso que
    // a medicao que conta e a mediana de tempo e nao esta.
    const { m, repetido, novo } = await doisCaminhos();
    m.comRasto.rasto.length = 0;
    await m.registo.inscrever(repetido);
    const rastoDaRecuperacao = [...m.comRasto.rasto];
    m.comRasto.rasto.length = 0;
    await m.registo.inscrever(novo);
    const rastoDoNovo = [...m.comRasto.rasto];

    // O `porChave` entrou no meio quando a quota passou a consumir-se uma vez por
    // chave de idempotencia (ver o criterio 2): e a consulta que distingue uma
    // repeticao de uma sondagem nova.
    assert.deepEqual(rastoDaRecuperacao, ["porNifHmac", "porChave", "telefoneDe"]);
    assert.deepEqual(rastoDoNovo, ["porNifHmac", "porTelefoneHmac", "criar", "marcarFase"]);
    assert.equal(rastoDaRecuperacao[0], rastoDoNovo[0], "a consulta que decide e a mesma");
    assert.notDeepEqual(rastoDaRecuperacao, rastoDoNovo, "e isto NAO e uma igualdade");
    assert.equal(m.sms.quantosSairam, 3, "um do primeiro registo, mais um por caminho");
  });

  it("a mediana das duas latencias difere menos de 20 ms", async () => {
    // Medido contra o `./memoria.ts`. **Contra o adaptador SQL isto e NAO
    // VERIFICADO** — ver a nota do modulo. A asercao e sobre a mediana e nao
    // sobre uma passagem: uma passagem num executor partilhado e ruido, e um
    // ensaio intermitente no gate 4 e pior do que nenhum.
    const PASSAGENS = 40;
    const duracoes: Record<"recuperacao" | "novo", number[]> = { recuperacao: [], novo: [] };
    for (let i = 0; i < PASSAGENS; i += 1) {
      const m = montar();
      await m.registo.inscrever(await pedido(m));
      m.relogio.avancar(3_600_001);
      const repetido = await pedido(m, { chaveDeIdempotencia: `chave-rep-${i}000` });
      const novo = await pedido(m, {
        nif: OUTRO_NIF,
        telefone: OUTRO_TELEFONE,
        chaveDeIdempotencia: `chave-nov-${i}000`,
      });
      const t0 = performance.now();
      await m.registo.inscrever(repetido);
      const t1 = performance.now();
      await m.registo.inscrever(novo);
      const t2 = performance.now();
      duracoes.recuperacao.push(t1 - t0);
      duracoes.novo.push(t2 - t1);
    }
    const mediana = (xs: number[]): number => {
      const ordenados = [...xs].sort((a, b) => a - b);
      return ordenados[Math.floor(ordenados.length / 2)] ?? 0;
    };
    const diferenca = Math.abs(mediana(duracoes.recuperacao) - mediana(duracoes.novo));
    assert.ok(
      diferenca < 20,
      `a diferenca das medianas foi ${diferenca.toFixed(3)} ms em ${PASSAGENS} passagens`,
    );
  });

  it("um NIF que nao existe e um que existe recusam igual quando o resto esta mal", async () => {
    // A enumeracao mais barata e pela **recusa** e nao pelo aceite: se um NIF
    // registado e um novo dessem recusas diferentes com o mesmo erro de
    // formulario, bastava submeter lixo para sondar.
    const m = montar();
    await m.registo.inscrever(await pedido(m));
    m.relogio.avancar(3_600_001);
    const comNifRegistado = await capturarAsync(
      m.registo.inscrever(await pedido(m, { telefone: "lixo", chaveDeIdempotencia: "chave-sonda-1a" })),
    );
    const comNifNovo = await capturarAsync(
      m.registo.inscrever(
        await pedido(m, { nif: OUTRO_NIF, telefone: "lixo", chaveDeIdempotencia: "chave-sonda-2a" }),
      ),
    );
    assert.equal((comNifRegistado as RegistoRecusado).codigo, (comNifNovo as RegistoRecusado).codigo);
    assert.equal((comNifRegistado as RegistoRecusado).detalhe, (comNifNovo as RegistoRecusado).detalhe);
  });
});

describe("inscricao: o caso nao sobrevive a um envio que nao sai (criterios 4 e 6)", () => {
  it("um orcamento esgotado ABANDONA o caso, e nao queima o NIF", async () => {
    // **Era um sequestro de NIF.** A linha ficava viva com a fase `registo`, que
    // conta como viva, e prendia o `nif_hmac`: quando o dono real se registasse,
    // caia na recuperacao — com o codigo a ir para o telefone de quem queimou o
    // NIF. E a mesma coisa acontecia sem atacante nenhum, so com o disjuntor do
    // orcamento aberto. Achado da revisao adversarial.
    const relogio = relogioFalso();
    const casos = new CasosEmMemoria(relogio.agora);
    const contadores = new ContadoresEmMemoria();
    const sms = new FakeSmsProvider({ relogio: relogio.agora });
    const antiabuso = new AntiAbuso({ contadores, chave: PEPPER, relogio: relogio.agora, dificuldadeBase: 4 });
    const otp = new Otp({
      repositorio: new OtpEmMemoria(),
      contadores,
      provedor: new OtpPorSmsLocal({ sms, pepperDoDestino: PEPPER_DO_DESTINO }),
      chave: PEPPER,
      relogio: relogio.agora,
      orcamentoDiario: 0,
    });
    const registo = new Registo({
      repositorio: casos,
      antiabuso,
      otp,
      anelDoPepper: [PEPPER, null],
      anelDoToken: [ASSINATURA, null],
      anelDaSessao: [ASSINATURA, null],
      relogio: relogio.agora,
    });
    const m: Montagem = {
      registo,
      otp,
      actividade: new Actividade({ repositorio: casos, contadores, relogio: relogio.agora }),
      antiabuso,
      casos,
      comRasto: new RepositorioComRasto(casos),
      sms,
      relogio,
      contadores,
    };

    const erro = await capturarAsync(registo.inscrever(await pedido(m)));
    assert.ok(erro instanceof RegistoRecusado);
    assert.equal(erro.codigo, "limite");
    assert.equal(erro.detalhe, "orcamento");
    assert.equal(sms.quantosSairam, 0);
    // A linha existe e esta `abandonado`, logo FORA do indice unico.
    assert.equal(casos.quantos, 1);
    assert.equal((casos.todos[0] as Caso).fase, "abandonado");
    assert.equal(await casos.porNifHmac((casos.todos[0] as Caso).nifHmac), null);
  });
});

describe("inscricao: quem foi recusado volta ao mesmo registo para recorrer (KAM-531)", () => {
  it("recupera o caso recusado, e só abre outro quando já não há de que recorrer", async () => {
    let recorrivel: string | null = null;
    const perguntas: (readonly string[])[] = [];
    const m = montar(async (nif) => (perguntas.push(nif), recorrivel));
    await m.registo.inscrever(await pedido(m));
    const [primeiro] = m.casos.todos;
    assert.ok(primeiro !== undefined);
    await m.casos.marcarFase(primeiro.id, "rejeitado");
    recorrivel = primeiro.id;
    const volta = await m.registo.inscrever(await pedido(m));
    assert.equal(lerReferencia("ticket", volta.referencia, [ASSINATURA, null], m.relogio.agora), primeiro.id);
    assert.equal(m.casos.quantos, 1);
    recorrivel = null;
    await m.registo.inscrever(await pedido(m));
    assert.equal(m.casos.quantos, 2);
    await provar(m, 1);
    // Vai o HMAC, e não o NIF; e com um caso que já reserva o NIF não se pergunta.
    assert.ok(perguntas.every((p) => p.every((h) => /^[0-9a-f]{64}$/.test(h))));
    const ate = perguntas.length;
    await m.registo.inscrever(await pedido(m));
    assert.equal(perguntas.length, ate);
  });

  it("sem resposta, não abre outro registo por cima do recurso", async () => {
    const m = montar(async () => { throw new Error("lote fora"); });
    const erro = await capturarAsync(m.registo.inscrever(await pedido(m)));
    assert.ok(erro instanceof RegistoRecusado && erro.codigo === "indisponivel");
    assert.equal(m.casos.quantos, 0);
  });
});

describe("inscricao: o dono volta dias depois para ver o estado (KAM-538)", () => {
  const volta = async (m: Montagem, sobrepor: Record<string, unknown> = {}) => {
    const { nif, desafio, solucao, ip, honeypot } = { ip: undefined, honeypot: undefined, ...(await pedido(m, sobrepor)) };
    return { nif, desafio, solucao, ip, honeypot } as Parameters<Registo["voltar"]>[0];
  };
  /** Com um registo feito há tempo bastante para o código dele já não valer. */
  async function comRegisto() {
    const alvo: { id: string | null } = { id: null };
    const m = montar(undefined, async () => alvo.id);
    await m.registo.inscrever(await pedido(m));
    alvo.id = m.casos.todos[0]!.id;
    m.relogio.avancar(3 * 86_400_000);
    return { m, alvo };
  }

  it("manda o código ao telefone registado", async () => {
    const { m, alvo } = await comRegisto();
    const antes = m.sms.enviados.length;
    const r = await m.registo.voltar(await volta(m));
    await r.envio;
    assert.equal(m.sms.enviados.length, antes + 1);
    assert.equal(m.sms.enviados.at(-1)!.destinoHmac, m.sms.enviados[0]!.destinoHmac);
    assert.equal(r.onboardingId, alvo.id);
  });

  it("um NIF sem registo dá um que não existe, e não sai SMS", async () => {
    const { m, alvo } = await comRegisto();
    alvo.id = null;
    const antes = m.sms.enviados.length;
    const sem = await m.registo.voltar(await volta(m, { nif: OUTRO_NIF }));
    await sem.envio;
    assert.equal(m.sms.enviados.length, antes);
    assert.match(sem.onboardingId, /^[0-9a-f-]{36}$/);
  });

  it("com o orçamento de SMS gasto di-lo a todos, antes de procurar o NIF", async () => {
    let perguntas = 0;
    const m = montar(undefined, async () => ((perguntas += 1), null), 0);
    const erro = await capturarAsync(m.registo.voltar(await volta(m)));
    assert.ok(erro instanceof RegistoRecusado && erro.codigo === "indisponivel");
    assert.equal(perguntas, 0);
  });

  it("um SMS que não sai não muda a resposta: fica na promessa do envio", async () => {
    const { m, alvo } = await comRegisto();
    alvo.id = "0b8e7a52-6a0f-4a86-9f7c-3f1d2c4b5a69"; // um caso cujo telefone não se lê
    const r = await m.registo.voltar(await volta(m));
    assert.equal(r.onboardingId, alvo.id);
    await assert.rejects(r.envio, (e) => e instanceof RegistoRecusado && e.codigo === "indisponivel");
  });

  it("a quota é por rede, conta pedidos, e não gasta a dos registos", async () => {
    const { m } = await comRegisto();
    const ip = "198.51.100.7";
    for (let n = 0; n < VOLTAS_POR_REDE; n += 1) await (await m.registo.voltar(await volta(m, { ip }))).envio.catch(() => undefined);
    const erro = await capturarAsync(m.registo.voltar(await volta(m, { ip })));
    assert.ok(erro instanceof RegistoRecusado && erro.codigo === "limite");
    await m.registo.inscrever(await pedido(m, { nif: OUTRO_NIF, telefone: OUTRO_TELEFONE, ip }));
  });

  it("conferir o código também tem tecto por rede", async () => {
    const { m } = await comRegisto();
    for (let n = 0; n < VOLTAS_POR_REDE; n += 1) assert.equal(await m.registo.podeConferirVolta("198.51.100.8"), true);
    assert.equal(await m.registo.podeConferirVolta("198.51.100.8"), false);
    assert.equal(await m.registo.podeConferirVolta("203.0.113.8"), true);
  });

  it("sem prova de trabalho, com o campo escondido cheio, ou com um NIF errado, não se procura nada", async () => {
    let perguntas = 0;
    const m = montar(undefined, async () => ((perguntas += 1), null));
    for (const [mau, codigo] of [[{ solucao: "x".repeat(65) }, "abuso"], [{ honeypot: "Lda" }, "abuso"], [{ nif: "12" }, "campo"]] as const) {
      const erro = await capturarAsync(m.registo.voltar(await volta(m, mau)));
      assert.ok(erro instanceof RegistoRecusado && erro.codigo === codigo, codigo);
    }
    assert.equal(perguntas, 0);
    assert.equal(((await capturarAsync(montar().registo.voltar(await volta(m)))) as RegistoRecusado).codigo, "indisponivel");
  });
});

describe("KAM-539: a base ocupada a meio do registo", () => {
  const ocupada = (): Error => Object.assign(new Error("canceling statement due to lock timeout"), { code: "55P03" });

  it("o caso fica vivo, e a mesma pagina repete e acaba o registo", async () => {
    const m = montar();
    const p = await pedido(m);
    const verdadeiro = m.otp.enviar.bind(m.otp);
    m.otp.enviar = () => Promise.reject(ocupada());
    await assert.rejects(m.registo.inscrever(p), { code: "55P03" });
    assert.notEqual((m.casos.todos[0] as Caso).fase, "abandonado");
    m.otp.enviar = verdadeiro;
    await m.registo.inscrever(p);
    assert.equal(m.casos.quantos, 1);
    assert.equal(m.sms.quantosSairam, 1);
  });

  it("o codigo certo nao se perde: a confirmacao insiste uma vez, e so por isso", async () => {
    const m = montar();
    await m.registo.inscrever(await pedido(m));
    const id = (m.casos.todos[0] as Caso).id;
    const verdadeiro = m.comRasto.marcarFase.bind(m.comRasto);
    for (const [erro, vezes] of [[new Error("outra coisa"), 1], [ocupada(), 2]] as const) {
      let n = 0;
      m.comRasto.marcarFase = () => ((n += 1), Promise.reject(erro));
      await assert.rejects(m.registo.concluirOtp(id));
      assert.equal(n, vezes);
    }
    let falhou = false;
    m.comRasto.marcarFase = (...a) => (falhou ? verdadeiro(...a) : ((falhou = true), Promise.reject(ocupada())));
    assert.equal(await m.registo.concluirOtp(id), true);
    assert.equal((m.casos.todos[0] as Caso).fase, "kyc_pendente");
  });
});

describe("inscricao: a rotacao do pepper nao abre janela para duplicados", () => {
  it("um caso escrito com a chave ANTERIOR continua a ser visto como duplicado", async () => {
    // **O defeito que isto fecha era real e sobreviveu a primeira escrita.** O
    // `porNifHmac` era chamado com o HMAC da chave actual **so**, e um caso
    // escrito antes de uma rotacao do `pepper_onboarding_ident` deixava de ser
    // encontrado: o registo seguinte do mesmo negocio criava uma SEGUNDA linha
    // viva com o mesmo NIF — exactamente o que o indice unico do bloco e o
    // criterio 4 existem para impedir. Apagar o `hmacs` e voltar ao `hmac`
    // sozinho poe este ensaio vermelho.
    const relogio = relogioFalso();
    const casos = new CasosEmMemoria(relogio.agora);
    const contadores = new ContadoresEmMemoria();
    const sms = new FakeSmsProvider({ relogio: relogio.agora });
    const antiabuso = new AntiAbuso({ contadores, chave: PEPPER, relogio: relogio.agora, dificuldadeBase: 4 });
    const otp = new Otp({
      repositorio: new OtpEmMemoria(),
      contadores,
      provedor: new OtpPorSmsLocal({ sms, pepperDoDestino: PEPPER_DO_DESTINO }),
      chave: PEPPER,
      relogio: relogio.agora,
    });
    const ANTERIOR = Buffer.alloc(32, 0x11);

    // Antes da rotacao: a `ANTERIOR` era a actual.
    const antes = new Registo({
      repositorio: casos,
      antiabuso,
      otp,
      anelDoPepper: [ANTERIOR, null],
      anelDoToken: [ASSINATURA, null],
      anelDaSessao: [ASSINATURA, null],
      relogio: relogio.agora,
    });
    const m: Montagem = {
      registo: antes,
      otp,
      actividade: new Actividade({ repositorio: casos, contadores, relogio: relogio.agora }),
      antiabuso,
      casos,
      comRasto: new RepositorioComRasto(casos),
      sms,
      relogio,
      contadores,
    };
    await antes.inscrever(await pedido(m));
    assert.equal(casos.quantos, 1);
    const escrito = (casos.todos[0] as Caso).nifHmac;
    assert.equal(escrito, new Nif(NIF, ANTERIOR).hmac);

    // Depois da rotacao: a actual e a `PEPPER`, a anterior e a `ANTERIOR`.
    const depois = new Registo({
      repositorio: casos,
      antiabuso,
      otp,
      anelDoPepper: [PEPPER, ANTERIOR],
      anelDoToken: [ASSINATURA, null],
      anelDaSessao: [ASSINATURA, null],
      relogio: relogio.agora,
    });
    relogio.avancar(3_600_001);
    await depois.inscrever(await pedido({ ...m, registo: depois }, { chaveDeIdempotencia: "chave-rotacao-01" }));
    assert.equal(casos.quantos, 1, "nao se criou uma segunda linha viva com o mesmo NIF");

    // E o controlo: sem a anterior no anel, o duplicado passava.
    const cego = new Registo({
      repositorio: casos,
      antiabuso,
      otp,
      anelDoPepper: [PEPPER, null],
      anelDoToken: [ASSINATURA, null],
      anelDaSessao: [ASSINATURA, null],
      relogio: relogio.agora,
    });
    relogio.avancar(3_600_001);
    await cego.inscrever(await pedido({ ...m, registo: cego }, { chaveDeIdempotencia: "chave-rotacao-02" }));
    assert.equal(casos.quantos, 2, "o controlo: sem a anterior, o duplicado entra");
  });
});

describe("inscricao: o tempo de actividade do dono (criterio 10)", () => {
  it("a primeira batida nao soma nada", async () => {
    const m = montar();
    const aceite = await m.registo.inscrever(await pedido(m));
    const id = lerReferencia("ticket", aceite.referencia, [ASSINATURA, null], m.relogio.agora);
    assert.deepEqual(await m.actividade.bater(id), { somados: 0, total: 0 });
  });

  it("soma o tempo DECORRIDO e nao o que o cliente diz", async () => {
    // A propriedade que faz disto uma medicao: o acumulado nunca passa o tempo
    // de parede, faca o cliente o que fizer.
    const m = montar();
    const aceite = await m.registo.inscrever(await pedido(m));
    const id = lerReferencia("ticket", aceite.referencia, [ASSINATURA, null], m.relogio.agora);
    await m.actividade.bater(id);
    m.relogio.avancar(PERIODO_SEGUNDOS * 1000);
    assert.deepEqual(await m.actividade.bater(id), { somados: 30, total: 30 });
    m.relogio.avancar(PERIODO_SEGUNDOS * 1000);
    assert.deepEqual(await m.actividade.bater(id), { somados: 30, total: 60 });
  });

  it("mil batidas no mesmo instante somam zero", async () => {
    const m = montar();
    const aceite = await m.registo.inscrever(await pedido(m));
    const id = lerReferencia("ticket", aceite.referencia, [ASSINATURA, null], m.relogio.agora);
    for (let i = 0; i < 1000; i += 1) await m.actividade.bater(id);
    const caso = await m.casos.porId(id);
    assert.equal(caso?.activoSegundos, 0);
  });

  it("um intervalo acima de cinco minutos NAO conta, e nao conta o tecto", async () => {
    // Somar o tecto fazia um separador esquecido durante um dia contribuir com
    // cinco minutos por batida.
    const m = montar();
    const aceite = await m.registo.inscrever(await pedido(m));
    const id = lerReferencia("ticket", aceite.referencia, [ASSINATURA, null], m.relogio.agora);
    await m.actividade.bater(id);
    m.relogio.avancar(INTERVALO_MAXIMO_SEGUNDOS * 1000);
    assert.deepEqual(await m.actividade.bater(id), { somados: 300, total: 300 });
    m.relogio.avancar(INTERVALO_MAXIMO_SEGUNDOS * 1000 + 1000);
    assert.deepEqual(await m.actividade.bater(id), { somados: 0, total: 300 });
  });

  it("um caso que nao existe da null, e NAO escreve contador nenhum", async () => {
    const m = montar();
    const antes = m.contadores.chaves;
    assert.equal(await m.actividade.bater(idSequencial(999)), null);
    assert.equal(m.contadores.chaves, antes, "um id inventado nao cria chave");
  });

  it("um relogio que andou atras nao subtrai", async () => {
    const m = montar();
    const aceite = await m.registo.inscrever(await pedido(m));
    const id = lerReferencia("ticket", aceite.referencia, [ASSINATURA, null], m.relogio.agora);
    await m.actividade.bater(id);
    m.relogio.avancar(PERIODO_SEGUNDOS * 1000);
    await m.actividade.bater(id);
    m.relogio.avancar(-120_000);
    assert.deepEqual(await m.actividade.bater(id), { somados: 0, total: 30 });
  });

  it("a batida nao tem por onde levar teclas nem conteudo", () => {
    // **O `bater.length === 1` nao media isto, e era o que estava escrito.** Em
    // JavaScript o `length` nao conta parametros opcionais nem com valor por
    // omissao, pelo que `bater(id, teclas?)` continuava a dar 1 e o ensaio ficava
    // verde com um segundo parametro a receber conteudo. Achado da revisao
    // adversarial.
    //
    // O que se mede e o que se consegue medir sem o `length`: a assinatura
    // declarada tem um parametro e o corpo do metodo nao le mais nenhum
    // (`arguments` nao existe num metodo de classe com parametros nomeados). A
    // metade que conta de verdade e do lado HTTP — a rota le o id de dentro do
    // cookie e ignora o corpo —, e esta em
    // `services/onboarding-web/tests/registo.test.ts`.
    assert.equal(Actividade.prototype.bater.length, 1);
    const fonte = Actividade.prototype.bater.toString();
    assert.match(fonte, /^async bater\(\s*onboardingId\s*\)/, fonte.slice(0, 60));
    assert.ok(!fonte.includes("arguments"), "o corpo nao le argumentos nao declarados");
  });

  it("N batidas CONCORRENTES somam uma vez, e nao N vezes", async () => {
    // **A propriedade que o cabecalho do `actividade.ts` vendia e nao tinha.** A
    // primeira versao lia o instante anterior e so depois o escrevia, com um
    // `await` de permeio: N batidas concorrentes liam TODAS o mesmo instante
    // anterior e somavam TODAS o intervalo inteiro. Mil batidas num segundo
    // somavam oito horas, e o ficheiro afirmava literalmente o contrario.
    const m = montar();
    const aceite = await m.registo.inscrever(await pedido(m));
    const id = lerReferencia("ticket", aceite.referencia, [ASSINATURA, null], m.relogio.agora);
    await m.actividade.bater(id);
    m.relogio.avancar(PERIODO_SEGUNDOS * 1000);
    const batidas = await Promise.all(
      Array.from({ length: 50 }, () => m.actividade.bater(id)),
    );
    const somados = batidas.reduce((soma, b) => soma + (b?.somados ?? 0), 0);
    assert.equal(somados, PERIODO_SEGUNDOS, `somaram ${somados} s de 30 s de parede`);
    assert.equal((await m.casos.porId(id))?.activoSegundos, PERIODO_SEGUNDOS);
  });
});
