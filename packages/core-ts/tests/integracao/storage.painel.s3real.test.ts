/**
 * A credencial do painel contra um SeaweedFS **real** (KAM-252).
 *
 * Decisão do fundador de 2026-12-05, opção A: o `onboarding-web` assina com um
 * par próprio, a que o servidor só deixa `s3:PutObject` em chaves da forma
 * canónica da `media_imagem`. Este ficheiro mede essa recusa **no
 * servidor**: os pedidos vão pelo `MotorS3`, ou assinados à mão, e nunca pela
 * porta (`ArmazenamentoPorTenant`), que recusava antes de chegar à rede e
 * provava a guarda e não o servidor.
 *
 * Como o `storage.s3real.test.ts`, não corre no *gate* 4: corre-o o
 * `infra/storage/contrato.py`, que levanta o SeaweedFS fixado por *digest* com
 * o **mesmo** `infra/compose/seaweedfs/identidades.sh` da produção. Sem as
 * variáveis de ambiente falha, e não salta.
 *
 * O que se prova, por esta ordem: o caminho do painel escreve (o controlo, sem
 * o qual tudo o resto passava contra um servidor que recusasse tudo); e a
 * leitura, o `HEAD`, a URL assinada, a listagem, o apagamento (simples e em
 * lote), a cópia e a escrita fora da classe, de outro tenant ou do próprio,
 * recusados pelo servidor, com os objectos intactos. O resto aceite pelo
 * fundador está no registo interno (L-45; credor KAM-304), e não aqui.
 */

import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { test } from "node:test";

import { EnvSecretProvider } from "../../src/secrets/env.ts";
import { isAmbiente } from "../../src/secrets/port.ts";
import { novaChave } from "../../src/storage/chave.ts";
import { type StorageConfig, criarStorageS3, lerConfig } from "../../src/storage/config.ts";
import { ArmazenamentoIndisponivelError, type Ctx } from "../../src/storage/port.ts";
import { MotorS3, transportePorFetch } from "../../src/storage/s3.ts";
import { type Credenciais, assinarPedido } from "../../src/storage/sigv4.ts";

const ambiente = process.env.KAMBA_ENV ?? "dev";
assert.ok(isAmbiente(ambiente), "KAMBA_ENV tem de ser dev, staging ou prod");

const config: StorageConfig = lerConfig({ ambiente });
const secrets = new EnvSecretProvider({ ambiente });
const rede = transportePorFetch(60_000);

async function doAdministrador(): Promise<Credenciais> {
  return {
    accessKeyId: await secrets.get("storage_access_key_id"),
    secretAccessKey: await secrets.get("storage_secret_access_key"),
  };
}

async function doPainel(): Promise<Credenciais> {
  return {
    accessKeyId: await secrets.get("storage_painel_access_key_id"),
    secretAccessKey: await secrets.get("storage_painel_secret_access_key"),
  };
}

function motor(credenciais: () => Promise<Credenciais>): MotorS3 {
  return new MotorS3({
    endpoint: config.endpoint,
    bucket: config.bucket,
    regiao: config.regiao,
    credenciais,
    transporte: rede,
  });
}

const administrador = motor(doAdministrador);
const painel = motor(doPainel);

async function* fluxo(bytes: Uint8Array): AsyncIterable<Uint8Array> {
  yield bytes;
}

async function ler(corpo: AsyncIterable<Uint8Array>): Promise<Buffer> {
  const blocos: Uint8Array[] = [];
  for await (const bloco of corpo) blocos.push(bloco);
  return Buffer.concat(blocos);
}

/** Um pedido assinado fora do motor: o que ele não faz (lote, cópia, lista de buckets). */
async function bruto(
  credenciais: () => Promise<Credenciais>,
  metodo: string,
  caminho: string,
  o: { query?: Record<string, string>; cabecalhos?: Record<string, string>; corpo?: Uint8Array } = {},
): Promise<{ estado: number; texto: string }> {
  const url = new URL(`${config.endpoint}${caminho}`);
  for (const [nome, valor] of Object.entries(o.query ?? {})) url.searchParams.set(nome, valor);
  const cabecalhos = assinarPedido({
    metodo,
    url,
    cabecalhos: o.cabecalhos ?? {},
    ...(o.corpo === undefined ? {} : { corpo: o.corpo }),
    credenciais: await credenciais(),
    regiao: config.regiao,
    agora: new Date(),
  });
  delete cabecalhos["host"];
  const resposta = await rede({
    metodo,
    url: url.toString(),
    cabecalhos,
    ...(o.corpo === undefined ? {} : { corpo: o.corpo }),
  });
  return { estado: resposta.estado, texto: (await ler(resposta.corpo)).toString("utf8") };
}

/** O servidor recusou com 403: a recusa é dele, porque o motor não tem guarda. */
async function recusado(promessa: Promise<unknown>, oque: string): Promise<void> {
  await assert.rejects(
    promessa,
    (erro: unknown) => erro instanceof ArmazenamentoIndisponivelError && erro.estado === 403,
    `${oque}: o servidor devia recusar com 403`,
  );
}

const META = { contentType: "image/jpeg", metadados: {} };
const A: Ctx = { tenantId: randomUUID() };
const B: Ctx = { tenantId: randomUUID() };
const bytes = (texto: string): Uint8Array => new TextEncoder().encode(texto);

/** Os objectos que o administrador escreve antes: um de cada tenant e de cada classe. */
const objectos = {
  fotoDeA: novaChave(A, "media_imagem"),
  fotoDeB: novaChave(B, "media_imagem"),
  arteDeB: novaChave(B, "arte"),
  audioDeB: novaChave(B, "media_audio"),
  dsarDeA: novaChave(A, "dsar"),
};

async function preparar(): Promise<void> {
  const criado = await bruto(doAdministrador, "PUT", `/${config.bucket}`);
  assert.ok([200, 409].includes(criado.estado), `criar o bucket devolveu HTTP ${criado.estado}`);
  for (const [nome, chave] of Object.entries(objectos)) {
    await administrador.put(chave, fluxo(bytes(`original ${nome}`)), META);
  }
}

/**
 * Nada ficou escrito nesta chave. Uma chave que acaba em `/` é uma «pasta» do
 * *filer*, e o `HEAD` dela dá 200 se houver objectos por baixo: confere-se pela
 * listagem do administrador, que mostraria o objecto com a chave exacta.
 */
async function ausente(chave: string): Promise<void> {
  if (chave.endsWith("/")) {
    const { itens } = await administrador.list(chave, 1000);
    assert.ok(!itens.some((item) => item.chave === chave), `${chave} ficou escrito`);
    return;
  }
  const visto = await bruto(doAdministrador, "HEAD", `/${config.bucket}/${chave}`);
  assert.equal(visto.estado, 404, `${chave} ficou escrito`);
}

async function intacto(chave: string, nome: string): Promise<void> {
  const corpo = await ler(await administrador.get(chave));
  assert.equal(corpo.toString("utf8"), `original ${nome}`, `${nome} mudou`);
}

test("KAM-252 — a credencial do painel no servidor", async (t) => {
  await preparar();

  await t.test("o controlo: o caminho do painel escreve a foto na media_imagem do tenant", async () => {
    // O mesmo `criarStorageS3` que o `onboarding-web` monta, com o par do painel.
    const storage = criarStorageS3({ config, secrets, credenciais: doPainel });
    const foto = bytes("foto do dono");
    const ref = await storage.put(A, novaChave(A, "media_imagem"), foto, {
      contentType: "image/jpeg",
      classe: "media_imagem",
      retainUntil: new Date(Date.now() + 86_400_000),
    });
    const guardado = await ler(await administrador.get(ref.key));
    assert.equal(createHash("sha256").update(guardado).digest("hex"), ref.sha256);
  });

  await t.test("ler e HEAD: recusados no proprio tenant, noutro e noutra classe", async () => {
    for (const chave of [objectos.fotoDeA, objectos.fotoDeB, objectos.arteDeB, objectos.dsarDeA]) {
      await recusado(painel.get(chave), `GET ${chave}`);
      await recusado(painel.head(chave), `HEAD ${chave}`);
    }
  });

  await t.test("a URL assinada pelo painel: recusada", async () => {
    const url = await painel.signUrl(objectos.fotoDeB, 300);
    const resposta = await fetch(url);
    await resposta.arrayBuffer();
    assert.equal(resposta.status, 403);
  });

  await t.test("listar: recusado no bucket, no tenant e na classe", async () => {
    for (const prefixo of ["t/", `t/${B.tenantId}/`, `t/${B.tenantId}/media_imagem/`, `t/${A.tenantId}/media_imagem/`]) {
      await recusado(painel.list(prefixo, 10), `listar ${prefixo}`);
    }
    // A lista de buckets responde, mas vazia: nem o nome do bucket o painel aprende.
    const buckets = await bruto(doPainel, "GET", "/");
    assert.equal(buckets.estado, 200);
    assert.ok(!buckets.texto.includes(`<Name>${config.bucket}</Name>`), "o painel viu o bucket");
  });

  await t.test("apagar: recusado em qualquer objecto, e os objectos ficam", async () => {
    await recusado(painel.delete(objectos.fotoDeB), "apagar a foto de outro tenant");
    await recusado(painel.delete(objectos.arteDeB), "apagar a arte de outro tenant");
    await recusado(painel.delete(objectos.fotoDeA), "apagar a foto do proprio tenant");
    await intacto(objectos.fotoDeB, "fotoDeB");
    await intacto(objectos.arteDeB, "arteDeB");
    await intacto(objectos.fotoDeA, "fotoDeA");
  });

  await t.test("apagar em lote: cada objecto recusado, e todos ficam", async () => {
    const corpo = bytes(
      `<Delete><Object><Key>${objectos.fotoDeB}</Key></Object>` +
        `<Object><Key>${objectos.audioDeB}</Key></Object></Delete>`,
    );
    const md5 = createHash("md5").update(corpo).digest("base64");
    const resposta = await bruto(doPainel, "POST", `/${config.bucket}`, {
      query: { delete: "" },
      cabecalhos: { "content-md5": md5 },
      corpo,
    });
    assert.ok(!resposta.texto.includes("<Deleted>"), "o lote apagou alguma coisa");
    // O controlo do lote: a recusa e por objecto, e nao um pedido que nem chegou.
    assert.equal(resposta.estado, 200, resposta.texto);
    assert.equal(resposta.texto.split("<Error>").length - 1, 2, "esperava uma recusa por objecto");
    await intacto(objectos.fotoDeB, "fotoDeB");
    await intacto(objectos.audioDeB, "audioDeB");
  });

  await t.test("escrever fora da forma da chave da media_imagem: recusado, e nada fica escrito", async () => {
    const canonica = novaChave(A, "media_imagem");
    // 36 caracteres, como um tenant, com a classe `media_audio` dentro.
    const segmentoComBarras = "abc/media_audio/2026/12/".padEnd(36, "x");
    const outro = randomUUID();
    const uuidComBarra = `${outro.slice(0, 8)}/${outro.slice(9)}`;
    const fora = [
      novaChave(A, "media_audio"),
      novaChave(A, "arte"),
      novaChave(A, "dsar"),
      // O curinga `*` atravessava a barra.
      `t/${A.tenantId}/media_audio/media_imagem/2026/12/${randomUUID()}`,
      `fora/${A.tenantId}/media_imagem/2026/12/${randomUUID()}`,
      // Sem `*` no fim, so a forma canonica: nem «pastas», nem chaves mais compridas.
      `t/${A.tenantId}/media_imagem/`,
      `t/${A.tenantId}/media_imagem/2026/12/`,
      `${canonica}x`,
      `${canonica}/x`,
      // O `?` tambem casa a barra: com o mesmo comprimento, outros segmentos.
      // Recusa-os o `Deny` de mais de cinco barras (segunda revisao adversarial).
      `t/${segmentoComBarras}/media_imagem/2026/12/${randomUUID()}`,
      `t/${A.tenantId.slice(0, 17)}/${A.tenantId.slice(18)}/media_imagem/2026/12/${randomUUID()}`,
      `t/${A.tenantId}/media_imagem/20/6/12/${randomUUID()}`,
      `t/${A.tenantId}/media_imagem/2026/12/${uuidComBarra}`,
    ];
    for (const chave of fora) {
      await recusado(painel.put(chave, fluxo(bytes("intruso")), META), `PUT ${chave}`);
      await ausente(chave);
    }
  });

  await t.test("copiar de outro tenant para a media_imagem: recusado", async () => {
    const destino = novaChave(A, "media_imagem");
    const resposta = await bruto(doPainel, "PUT", `/${config.bucket}/${destino}`, {
      cabecalhos: { "x-amz-copy-source": `/${config.bucket}/${objectos.arteDeB}` },
    });
    assert.equal(resposta.estado, 403);
    await ausente(destino);
  });
});
