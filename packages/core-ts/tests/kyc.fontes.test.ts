/** As fontes oficiais (KAM-696): uma resposta má manda a uma pessoa, e sem fonte nada muda. Nenhuma fonte verdadeira corre aqui. */

import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { it } from "node:test";

import { criarStorageFake } from "../src/storage/index.ts";
import {
  AprovacaoEmMemoria,
  CasosEmMemoria,
  CifraAesGcm,
  FilaEmMemoria,
  LIMIARES_POR_OMISSAO,
  OcrLocal,
  RasterizadorLocal,
  ServicoKyc,
  PRAZO_DA_FONTE_MS,
  VerificacoesEmMemoria,
  consultarFontes,
  motivoPublico,
  type Campos,
  type DocumentoLido,
  type FonteOficial,
  type RespostaDaFonte,
  type TipoDeDocumento,
} from "../src/kyc/index.ts";
import { prioridadeDoKyc } from "../src/revisao/index.ts";

import { HOJE, MotorDeGrelha, gerarConjunto, nifHmac, type CasoSintetico } from "./apoio/kyc-sintetico.ts";

const ANEL = [new Uint8Array(32).fill(7)];
const TIPOS: readonly TipoDeDocumento[] = ["nif", "alvara", "bi", "banco"];
const [GENUINO, OUTRO] = gerarConjunto().filter((c) => c.classe === "genuino") as [CasoSintetico, CasoSintetico];

const campos = (nome: string, conf = 0.95): Campos => ({ nif: { valor: "5999999999", conf }, nome_titular: { valor: nome, conf } });
const doc = (c: Campos, invalidos: DocumentoLido["invalidos"] = []): DocumentoLido => ({ campos: c, invalidos, marcas: [] });
const documentos = (nif: DocumentoLido) => ({ nif, alvara: doc({}), bi: doc({}), banco: doc({}) });
const fonte = (consultar: FonteOficial["consultar"]): FonteOficial => ({ nome: "ficticia", confirma: "nif", consultar });
const perguntar = (r: RespostaDaFonte, d = doc(campos("ANA GOMES LOPES"))) =>
  consultarFontes([fonte(async () => r)], documentos(d), LIMIARES_POR_OMISSAO);

/** O caso genuíno inteiro, com a fonte que confirma o nome que lá se leu, se `responder` não disser outra coisa. */
async function correr(c: CasoSintetico, responder?: (lidos: Campos, m: { servico: ServicoKyc }) => Promise<RespostaDaFonte> | RespostaDaFonte) {
  const relogio = () => HOJE;
  const verificacoes = new VerificacoesEmMemoria(relogio);
  const casos = new CasosEmMemoria(verificacoes, relogio);
  const fila = new FilaEmMemoria();
  const pedidos: Campos[] = [];
  const m = {} as { servico: ServicoKyc };
  m.servico = new ServicoKyc({
    verificacoes, casos, fila, relogio,
    armazem: criarStorageFake({ agora: relogio }).storage,
    antivirus: { verificar: async () => ({ limpo: true }) },
    rasterizador: new RasterizadorLocal(null),
    ocr: new OcrLocal(new MotorDeGrelha()),
    cifra: new CifraAesGcm(randomBytes(32)),
    aprovacao: new AprovacaoEmMemoria(casos),
    anelDoNif: ANEL,
    ...(responder && { fontes: [fonte(async (x) => (pedidos.push(x), responder(x, m)))] }),
  });
  casos.juntar({ id: c.id, tenantId: c.tenantId, fase: "kyc_pendente", nifHmac: nifHmac(c.nifDeclarado, ANEL), nomeNegocio: "negocio", categoriaDeclarada: c.categoria });
  for (const t of TIPOS) await m.servico.receber(c.id, t, c.documentos[t]);
  const d = await m.servico.decidir(c.id);
  assert.ok(d.estado === "decidido");
  return { d, pedidos, fila, verificacoes, casos, servico: m.servico };
}

it("o nome certo e activo confirma; outro nome, nenhum registo ou suspenso sao marcas diferentes", async () => {
  assert.deepEqual(await perguntar({ encontrado: true, nome: "Ana Gomes Lopes", activo: true }), []);
  assert.deepEqual(await perguntar({ encontrado: true, nome: "Severino Xavier", activo: true }), ["fonte_divergente"]);
  assert.deepEqual(await perguntar({ encontrado: false }), ["fonte_sem_registo"]);
  assert.deepEqual(await perguntar({ encontrado: true, nome: "Ana Gomes Lopes", activo: false }), ["fonte_inactivo"]);
  // Suspenso e de outra pessoa: o que conta e ser de outra pessoa.
  assert.deepEqual(await perguntar({ encontrado: true, nome: "Severino Xavier", activo: false }), ["fonte_divergente"]);
});

it("uma fonte que falha ou que nao responde a tempo conta como indisponivel, e corta-se o pedido", async () => {
  const d = documentos(doc(campos("ANA GOMES LOPES")));
  const avaria = fonte(async () => { throw new Error("fora"); });
  let sinal: AbortSignal | undefined;
  const muda = fonte((_, s) => ((sinal = s), new Promise(() => {})));
  assert.deepEqual(await consultarFontes([avaria], d, LIMIARES_POR_OMISSAO), ["fonte_indisponivel"]);
  assert.deepEqual(await consultarFontes([muda], d, LIMIARES_POR_OMISSAO, 20), ["fonte_indisponivel"]);
  assert.equal(sinal?.aborted, true);
  assert.equal(PRAZO_DA_FONTE_MS, 10_000);
});

it("so se pergunta pelo que se leu bem", async () => {
  const nunca = fonte(async () => assert.fail("nao se pergunta"));
  for (const d of [doc(campos("ANA GOMES LOPES", 0.89)), doc(campos("ANA GOMES LOPES"), ["nif"]), doc({})]) {
    assert.deepEqual(await consultarFontes([nunca], documentos(d), LIMIARES_POR_OMISSAO), []);
  }
  // Um campo que o documento nao exige, mal lido, tambem nao sai.
  const pedidos: Campos[] = [];
  const d = doc({ ...campos("ANA GOMES LOPES"), actividade: { valor: "MODA", conf: 0.3 } });
  await consultarFontes([fonte(async (x) => (pedidos.push(x), { encontrado: false }))], documentos(d), LIMIARES_POR_OMISSAO);
  assert.deepEqual(pedidos.map((x) => Object.keys(x).sort()), [["nif", "nome_titular"]]);
});

it("no caso inteiro: confirmado aprova como sem fonte, e a fonte so recebe os campos do documento dela", async () => {
  const sem = await correr(GENUINO);
  const com = await correr(GENUINO, (x) => ({ encontrado: true, nome: x.nome_titular!.valor, activo: true }));
  assert.equal(sem.d.avaliacao.resultado, "k1_ok");
  assert.deepEqual(com.d.avaliacao, sem.d.avaliacao);
  assert.deepEqual(com.pedidos.map((x) => Object.keys(x).sort()), [["nif", "nome_titular"]]);
});

it("no caso inteiro: uma resposta ma vai a fila, nunca recusa, e a marca fica no caso e nao no ficheiro", async () => {
  for (const [resposta, marca, recomendacao] of [
    [{ encontrado: true, nome: "SEVERINO XAVIER", activo: true }, "fonte_divergente", "investigar"],
    [{ encontrado: false }, "fonte_sem_registo", "investigar"],
    [null, "fonte_inactivo", "pedir_documentos"],
    [null, "fonte_indisponivel", "investigar"],
  ] as const) {
    const r = await correr(GENUINO, (x) => {
      if (marca === "fonte_indisponivel") throw new Error("fora");
      return resposta ?? { encontrado: true, nome: x.nome_titular!.valor, activo: false };
    });
    assert.deepEqual(r.fila.pedidos.map((p) => [p.marcas, p.recomendacao]), [[[marca], recomendacao]]);
    assert.equal((await r.casos.porId(GENUINO.id))!.fase, "em_revisao");
    // A base recusa estas marcas na `kyc_check.flags`.
    assert.ok(r.verificacoes.linhas.every((v) => v.flags.length === 0));
    assert.equal(motivoPublico([marca]), "nao_foi_possivel_validar");
  }
});

it("uma fonte que confirma nao salva um caso que ja ia a uma pessoa", async () => {
  const r = await correr({ ...GENUINO, nifDeclarado: OUTRO.nifDeclarado }, (x) => ({ encontrado: true, nome: x.nome_titular!.valor, activo: true }));
  assert.ok(r.d.avaliacao.marcas.includes("nif_divergente"));
  assert.equal(r.d.avaliacao.resultado, "fila");
});

it("um ficheiro que chega durante a pergunta entra na decisao", async () => {
  let primeira = true;
  const r = await correr(GENUINO, async (x, m) => {
    if (primeira) {
      primeira = false;
      await m.servico.receber(GENUINO.id, "nif", OUTRO.documentos.nif);
    }
    return { encontrado: true, nome: x.nome_titular!.valor, activo: true };
  });
  assert.equal(r.pedidos.length, 2);
  assert.ok(r.d.avaliacao.marcas.includes("nif_divergente"));
});

it("um caso aprovado a espera do aceite nao volta a perguntar", async () => {
  const r = await correr(GENUINO, (x) => ({ encontrado: true, nome: x.nome_titular!.valor, activo: true }));
  r.casos.juntar({ ...(await r.casos.porId(GENUINO.id))!, fase: "kyc_pendente" });
  assert.equal((await r.servico.decidir(GENUINO.id)).estado, "decidido");
  assert.equal(r.pedidos.length, 1);
  // Com um documento novo, pergunta-se.
  r.casos.juntar({ ...(await r.casos.porId(GENUINO.id))!, fase: "kyc_pendente" });
  await r.servico.receber(GENUINO.id, "nif", OUTRO.documentos.nif);
  await r.servico.decidir(GENUINO.id);
  assert.equal(r.pedidos.length, 2);
});

it("outro nome na entidade pede duas pessoas, como uma regra dura; as outras marcas nao", () => {
  assert.equal(prioridadeDoKyc(["fonte_divergente"], 0), prioridadeDoKyc(["nif_divergente"], 0));
  for (const m of ["fonte_sem_registo", "fonte_inactivo", "fonte_indisponivel"] as const) assert.equal(prioridadeDoKyc([m], 0), 5);
});
