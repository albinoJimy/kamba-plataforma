/** Os dois passos da `infra/storage/prova_da_copia.py` (KAM-568). Não é um ensaio do `node --test`: precisa de servidores. */

import assert from "node:assert/strict";
import { createHash, randomBytes } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";

import { novaChave } from "../../src/storage/chave.ts";
import { copiarFicheiros, lerChaveDaCopia, restaurarFicheiros } from "../../src/storage/copia.ts";
import { MotorS3 } from "../../src/storage/s3.ts";

const env = (n: string): string => process.env[n] ?? assert.fail(`${n} em falta`);
const motor = (lado: "LOJA" | "COPIA") =>
  new MotorS3({
    endpoint: env(`PROVA_${lado}_ENDPOINT`), bucket: env("KAMBA_COPIA_BUCKET"), regiao: env("KAMBA_COPIA_REGIAO"),
    credenciais: async () => ({ accessKeyId: env(`PROVA_${lado}_ID`), secretAccessKey: env(`PROVA_${lado}_SEGREDO`) }),
    pedirCifra: lado === "LOJA",
  });
async function* um(b: Uint8Array): AsyncIterable<Uint8Array> {
  yield b;
}
const [loja, copia, chave] = [motor("LOJA"), motor("COPIA"), lerChaveDaCopia(env("PROVA_CHAVE"))];
const A = { tenantId: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa" };
const agora = new Date();
const ate = (dias: number) => new Date(agora.getTime() + dias * 86_400_000).toISOString();

/** O resumo dos bytes e dos metadados de cada objecto. */
async function resumos(): Promise<Record<string, string>> {
  const r: Record<string, string> = {};
  for (const { chave: k } of (await loja.list("t/", 1_000_000)).itens) {
    const soma = createHash("sha256");
    for await (const b of await loja.get(k)) soma.update(b);
    const { tamanho, contentType, metadados } = await loja.head(k);
    r[k] = `${soma.digest("hex")} ${tamanho} ${contentType} ${JSON.stringify(Object.entries(metadados).sort())}`;
  }
  return r;
}

if (process.argv[2] === "copiar") {
  const guardar = (bytes: Uint8Array, classe: string, dias: number) =>
    loja.put(novaChave(A, classe), um(bytes), { contentType: "image/jpeg", metadados: { classe, "retain-until": ate(dias) } });
  const marcado = Buffer.concat(Array.from({ length: 500 }, () => Buffer.concat([Buffer.from(env("PROVA_MARCA")), randomBytes(200)])));
  const guardarUm = async (bytes: Uint8Array) => {
    const k = novaChave(A, "media_imagem");
    await loja.put(k, um(bytes), { contentType: "image/jpeg", metadados: { classe: "media_imagem", "retain-until": ate(90) } });
    return k;
  };
  // 1200 passam de uma página da listagem; 20 MiB passam de uma parte.
  for (let i = 0; i < 1200; i += 40) await Promise.all(Array.from({ length: 40 }, () => guardar(randomBytes(500), "media_imagem", 90)));
  await guardar(Buffer.concat([marcado, randomBytes(20 * 1024 * 1024)]), "kyc_documento", 90);
  const lista = await resumos();
  await guardar(marcado, "media_audio", 1);
  // A primeira volta fica a meio: o destino deixa de responder ao fim de 600.
  const aMeio = motor("COPIA");
  const put = aMeio.put.bind(aMeio);
  let n = 0;
  aMeio.put = async (...x) => ((n += 1) > 600 ? Promise.reject(new Error("rede")) : put(...x));
  const t = performance.now();
  const primeira = await copiarFicheiros({ origem: loja, copia: aMeio, chave, agora });
  assert.deepEqual([primeira.copiados, primeira.deFora, primeira.falhados.length], [600, 1, 601]);
  const segunda = await copiarFicheiros({ origem: loja, copia, chave, agora });
  assert.deepEqual([segunda.copiados, segunda.presentes, segunda.falhados.length], [601, 600, 0]);
  console.log("copiar 1201, interrompido aos 600", `${Math.round(performance.now() - t)} ms`);
  // Um ficheiro novo entra na volta seguinte. Um apagado volta no restauro, e por isso fica na lista do que se espera.
  const novo = await guardarUm(randomBytes(500));
  const [apagado] = Object.keys(lista);
  await loja.delete(apagado ?? "");
  const terceira = await copiarFicheiros({ origem: loja, copia, chave, agora });
  assert.deepEqual([terceira.copiados, terceira.presentes], [1, 1200]);
  const antes = await resumos();
  lista[novo] = antes[novo] ?? assert.fail("o novo não está");
  await copia.put("controlo", um(Buffer.concat([Buffer.from(env("PROVA_CONTROLO")), randomBytes(5000)])), { contentType: "x/y", metadados: {} });
  writeFileSync(env("PROVA_LISTA"), JSON.stringify(lista));
} else {
  assert.deepEqual(await resumos(), {}, "o servidor novo está vazio");
  const t = performance.now();
  const r = await restaurarFicheiros({ copia, destino: loja, chave, agora });
  console.log("restaurar", r, `${Math.round(performance.now() - t)} ms`);
  assert.deepEqual(r, { restaurados: 1202, ilegiveis: [] });
  assert.deepEqual(await resumos(), JSON.parse(readFileSync(env("PROVA_LISTA"), "utf8")));
  console.log("os resumos e os metadados são iguais, um a um");
}
