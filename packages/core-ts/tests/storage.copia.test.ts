/** A cópia cifrada dos ficheiros e o restauro (KAM-568). O servidor verdadeiro corre em `infra/storage/prova_da_copia.py`. */

import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { describe, it } from "node:test";

import { novaChave } from "../src/storage/chave.ts";
import {
  CICLO_DA_COPIA_DIAS,
  RETENCAO_DA_COPIA_DIAS,
  copiarFicheiros,
  lerChaveDaCopia,
  restaurarFicheiros,
} from "../src/storage/copia.ts";
import { MotorEmMemoria } from "../src/storage/fake.ts";
import { MotorS3 } from "../src/storage/s3.ts";

const A = { tenantId: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa" };
const B = { tenantId: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb" };
const CHAVE = lerChaveDaCopia("ab".repeat(32));
const AGORA = new Date("2026-12-29T10:00:00Z");
const dias = (n: number) => new Date(AGORA.getTime() + n * 86_400_000);

async function* um(b: Uint8Array): AsyncIterable<Uint8Array> {
  yield b;
}
async function ler(m: MotorEmMemoria, chave: string): Promise<Buffer> {
  const b: Uint8Array[] = [];
  for await (const x of await m.get(chave)) b.push(x);
  return Buffer.concat(b);
}
async function guardar(m: MotorEmMemoria, ctx: typeof A, classe: string, bytes: Uint8Array, ate: Date): Promise<string> {
  const chave = novaChave(ctx, classe);
  await m.put(chave, um(bytes), { contentType: "image/jpeg", metadados: { classe, "retain-until": ate.toISOString() } });
  return chave;
}
const nomes = async (m: MotorEmMemoria) => (await m.list("", 1000)).itens.map((i) => i.chave);

describe("KAM-568 — a cópia dos ficheiros", () => {
  it("copia, não repete no mesmo ciclo, e o restauro devolve bytes e metadados iguais", async () => {
    const [origem, copia, novo] = [new MotorEmMemoria(), new MotorEmMemoria(), new MotorEmMemoria()];
    const foto = randomBytes(300_000);
    const k1 = await guardar(origem, A, "media_imagem", foto, dias(90));
    const k2 = await guardar(origem, B, "kyc_documento", Buffer.alloc(0), dias(90));
    const o = { origem, copia, chave: CHAVE, agora: AGORA };
    assert.deepEqual(await copiarFicheiros(o), { listados: 2, copiados: 2, presentes: 0, deFora: 0, falhados: 0 });
    assert.deepEqual(await copiarFicheiros(o), { listados: 2, copiados: 0, presentes: 2, deFora: 0, falhados: 0 });
    assert.deepEqual(await restaurarFicheiros({ copia, destino: novo, chave: CHAVE, agora: AGORA }), { restaurados: 2, vencidos: 0, ilegiveis: [] });
    assert.deepEqual(await nomes(novo), await nomes(origem));
    assert.ok((await ler(novo, k1)).equals(foto));
    assert.equal((await ler(novo, k2)).length, 0);
    assert.deepEqual(await novo.head(k1), await origem.head(k1));
  });

  it("quem só tem a cópia não lê o conteúdo, a loja nem a classe", async () => {
    const [origem, copia] = [new MotorEmMemoria(), new MotorEmMemoria()];
    await guardar(origem, A, "kyc_documento", Buffer.from("o bilhete de identidade"), dias(90));
    await copiarFicheiros({ origem, copia, chave: CHAVE, agora: AGORA });
    const [nome] = await nomes(copia);
    const tudo = `${nome} ${(await ler(copia, nome ?? "")).toString("latin1")} ${JSON.stringify(await copia.head(nome ?? ""))}`;
    for (const x of ["bilhete", A.tenantId, "kyc", "image/jpeg"]) assert.ok(!tudo.includes(x), x);
    const outra = await restaurarFicheiros({ copia, destino: new MotorEmMemoria(), chave: lerChaveDaCopia("cd".repeat(32)), agora: AGORA });
    assert.deepEqual([outra.restaurados, outra.ilegiveis.length], [0, 1]);
  });

  it("a voz e o que se apaga em 72 horas não se copia, e o vencido não se repõe", async () => {
    const [origem, copia, novo] = [new MotorEmMemoria(), new MotorEmMemoria(), new MotorEmMemoria()];
    await guardar(origem, A, "media_audio", randomBytes(9), dias(3));
    await guardar(origem, A, "media_imagem", randomBytes(9), dias(5));
    const v = await copiarFicheiros({ origem, copia, chave: CHAVE, agora: AGORA });
    assert.deepEqual([v.copiados, v.deFora], [1, 1]);
    assert.deepEqual(await restaurarFicheiros({ copia, destino: novo, chave: CHAVE, agora: dias(6) }), { restaurados: 0, vencidos: 1, ilegiveis: [] });
  });

  it("com o destino a apagar aos 35 dias, o vivo tem sempre cópia e o apagado desaparece", async () => {
    const [origem, copia] = [new MotorEmMemoria(), new MotorEmMemoria()];
    const vivo = await guardar(origem, A, "media_imagem", randomBytes(9), dias(400));
    const apagado = await guardar(origem, A, "media_imagem", randomBytes(9), dias(400));
    const escrito = new Map<string, number>();
    for (let d = 0; d <= 120; d += 1) {
      if (d === 50) await origem.delete(apagado);
      await copiarFicheiros({ origem, copia, chave: CHAVE, agora: dias(d) });
      for (const n of await nomes(copia)) {
        if (!escrito.has(n)) escrito.set(n, d);
        if (d - (escrito.get(n) as number) >= RETENCAO_DA_COPIA_DIAS) await copia.delete(n);
      }
      const novo = new MotorEmMemoria();
      await restaurarFicheiros({ copia, destino: novo, chave: CHAVE, agora: dias(d) });
      const voltou = await nomes(novo);
      assert.ok(voltou.includes(vivo), `dia ${d}`);
      if (d >= 50 + RETENCAO_DA_COPIA_DIAS) assert.ok(!voltou.includes(apagado), `dia ${d}`);
    }
    assert.ok(CICLO_DA_COPIA_DIAS * 2 < RETENCAO_DA_COPIA_DIAS, "um ciclo inteiro falhado não perde nada");
  });

  it("um ficheiro alterado na cópia não se repõe: vale o ciclo anterior, ou diz-se que falta", async () => {
    const [origem, copia, novo] = [new MotorEmMemoria(), new MotorEmMemoria(), new MotorEmMemoria()];
    const bytes = randomBytes(99);
    const k = await guardar(origem, A, "media_imagem", bytes, dias(90));
    await copiarFicheiros({ origem, copia, chave: CHAVE, agora: AGORA });
    await copiarFicheiros({ origem, copia, chave: CHAVE, agora: dias(CICLO_DA_COPIA_DIAS) });
    const [velho, recente] = (await nomes(copia)) as [string, string];
    const estragar = async (n: string) => {
      const b = await ler(copia, n);
      b[b.length - 1] = (b.at(-1) as number) ^ 1;
      await copia.put(n, um(b), { contentType: "x/y", metadados: {} });
    };
    await estragar(recente);
    const r = () => restaurarFicheiros({ copia, destino: novo, chave: CHAVE, agora: AGORA });
    assert.deepEqual(await r(), { restaurados: 1, vencidos: 0, ilegiveis: [] });
    assert.ok((await ler(novo, k)).equals(bytes));
    // Um ciclo no lugar do outro também não abre: o nome entra na conta da cifra.
    await copia.put(recente, um(await ler(copia, velho)), { contentType: "x/y", metadados: {} });
    await estragar(velho);
    assert.deepEqual((await r()).ilegiveis, [velho]);
  });

  it("uma falha a meio conta-se, as outras seguem, e a volta seguinte acaba", async () => {
    const [origem, copia] = [new MotorEmMemoria(), new MotorEmMemoria()];
    for (let i = 0; i < 3; i += 1) await guardar(origem, A, "media_imagem", randomBytes(9), dias(90));
    const put = copia.put.bind(copia);
    let n = 0;
    copia.put = async (...a) => ((n += 1) === 2 ? Promise.reject(new Error("rede")) : put(...a));
    const o = { origem, copia, chave: CHAVE, agora: AGORA };
    assert.deepEqual(await copiarFicheiros(o), { listados: 3, copiados: 2, presentes: 0, deFora: 0, falhados: 1 });
    assert.deepEqual(await copiarFicheiros(o), { listados: 3, copiados: 1, presentes: 2, deFora: 0, falhados: 0 });
  });

  it("a cópia nunca apaga, e um destino que falha pára o restauro em vez de o dar por feito", async () => {
    const [origem, copia] = [new MotorEmMemoria(), new MotorEmMemoria()];
    await guardar(origem, A, "media_imagem", randomBytes(9), dias(90));
    copia.delete = async () => assert.fail("apagou");
    await copiarFicheiros({ origem, copia, chave: CHAVE, agora: AGORA });
    copia.get = async () => Promise.reject(new Error("rede"));
    await assert.rejects(restaurarFicheiros({ copia, destino: new MotorEmMemoria(), chave: CHAVE, agora: AGORA }), /rede/);
  });

  it("sem pedir cifra, o motor não manda o cabeçalho nem o exige; por omissão continua a exigi-lo", async () => {
    const vistos: (string | undefined)[] = [];
    const motor = (extra: object) => new MotorS3({
      endpoint: "http://h", bucket: "copia", regiao: "x", credenciais: async () => ({ accessKeyId: "a", secretAccessKey: "b" }),
      transporte: async (p) => {
        vistos.push(p.cabecalhos["x-amz-server-side-encryption"]);
        return { estado: 200, cabecalhos: {}, corpo: um(new Uint8Array()) };
      },
      ...extra,
    });
    await motor({ pedirCifra: false }).put("k", um(randomBytes(3)), { contentType: "x/y", metadados: {} });
    assert.deepEqual(vistos, [undefined]);
    await assert.rejects(motor({}).put("k", um(randomBytes(3)), { contentType: "x/y", metadados: {} }), /SemCifraEmRepouso/);
    assert.equal(vistos[1], "AES256");
  });

  it("a chave tem de ter 32 octetos", () => assert.throws(() => lerChaveDaCopia("ab"), RangeError));
});
