/**
 * Os contratos da loja, do lado público (KAM-444): quem entra, o que se recusa antes de chegar à base, e o que sai.
 * O caminho inteiro, com os processos e a base, mede-se em `db/tests_integracao/test_documentos_da_loja.py`.
 */

import assert from "node:assert/strict";
import { Buffer } from "node:buffer";
import { describe, it } from "node:test";

import { TIPOS, sha256DoConteudo } from "@kamba/core-ts/contratos";
import { RegistoRecusado, cunharReferencia, type PoolDaInscricao, type Registo } from "@kamba/core-ts/inscricao";

import { contratosLigados } from "../src/contratos/configuracao.ts";
import { paginaDosContratos } from "../src/contratos/pagina.ts";
import { rotasDosContratos } from "../src/contratos/rotas.ts";
import { ContratosDoDono, RegistoSemCasoError } from "../src/contratos/servico.ts";
import { paginaDosDocumentos } from "../src/documentos/pagina.ts";
import { registoDeEnsaio } from "./apoio/sessao_do_registo.ts";

const CHAVE = Buffer.alloc(32, 7);
const REGISTO = "0b8e7a52-6a0f-4a86-9f7c-3f1d2c4b5a69";
const COOKIE = { cookie: `kamba_onboarding=${cunharReferencia("sessao", REGISTO, CHAVE)}` };
const JSON_COM_SESSAO = { ...COOKIE, "content-type": "application/json" };

function montar(o: { codigo?: () => Promise<never>; semCaso?: boolean; registo?: Registo } = {}) {
  const visto: unknown[][] = [];
  const app = rotasDosContratos({
    contratos: {
      estado: async (id) => { visto.push(["estado", id]); if (o.semCaso === true) throw new RegistoSemCasoError(); return { fechado: false, contratos: [] }; },
      texto: async (id, tipo) => (visto.push(["texto", id, tipo]), null),
      codigo: o.codigo ?? (async (id) => (visto.push(["codigo", id]), "intervalo")),
      aceitar: async (id, pedido) => (visto.push(["aceitar", id, pedido]), { aceite: true }),
      aceite: async (id, documento) => (visto.push(["aceite", id, documento]), { tipo: "tos", versao: "1.0.0", conteudo: "Olá\n" }),
      prova: async (id) => (visto.push(["prova", id]), null),
    },
    registo: o.registo ?? registoDeEnsaio([CHAVE, null]),
  });
  return { app, visto };
}

const ROTAS = [
  ["GET", "/entrar/contratos"], ["GET", "/api/contratos"], ["GET", "/api/contratos/texto/tos"], ["POST", "/api/contratos/codigo"],
  ["POST", "/api/contratos/aceite"], ["GET", "/api/contratos/aceites/x"], ["GET", "/api/contratos/prova"],
] as const;

describe("KAM-444: as rotas dos contratos", () => {
  it("sem a sessão, com ela mexida ou com outra referência, nada chega à base", async () => {
    const { app, visto } = montar();
    for (const cookie of ["", `${COOKIE.cookie}x`, `kamba_onboarding=${cunharReferencia("ticket", REGISTO, CHAVE)}`]) {
      for (const [method, caminho] of ROTAS) {
        const headers = { cookie, "content-type": "application/json" };
        assert.equal((await app.request(caminho, { method, headers, ...(method === "POST" ? { body: "{}" } : {}) })).status, 403, caminho);
      }
    }
    assert.deepEqual(visto, []);
  });

  it("KAM-545: a sessão aberta antes de o dono trocar de número já não serve em nenhuma rota, e a de depois serve", async () => {
    const pedidos = async (trocouEm: Date): Promise<{ estados: number[]; visto: unknown[][] }> => {
      const { app, visto } = montar({ registo: registoDeEnsaio([CHAVE, null], { trocouEm }) });
      const estados: number[] = [];
      for (const [method, caminho] of ROTAS) {
        estados.push((await app.request(caminho, { method, headers: JSON_COM_SESSAO, ...(method === "POST" ? { body: "{}" } : {}) })).status);
      }
      return { estados, visto };
    };
    assert.deepEqual(await pedidos(new Date(Date.now() + 1000)), { estados: ROTAS.map(() => 403), visto: [] });
    assert.ok(!(await pedidos(new Date(Date.now() - 60_000))).estados.includes(403));
  });

  it("um formulário de outra página não pede código nem aceita", async () => {
    const { app, visto } = montar();
    for (const caminho of ["/api/contratos/codigo", "/api/contratos/aceite"]) {
      assert.equal((await app.request(caminho, { method: "POST", headers: { ...COOKIE, "content-type": "text/plain" }, body: "{}" })).status, 415);
    }
    assert.deepEqual(visto, []);
  });

  it("o registo é o da sessão, e o corpo só leva o código, a declaração e os recibos", async () => {
    const { app, visto } = montar();
    const corpo = { codigo: "123456", poderes: true, recibos: { tos: "r" }, onboarding_id: "outro", ip: "192.0.2.1" };
    const r = await app.request("/api/contratos/aceite?id=outro", { method: "POST", headers: JSON_COM_SESSAO, body: JSON.stringify(corpo) });
    assert.deepEqual(await r.json(), { aceite: true });
    assert.deepEqual(visto, [["aceitar", REGISTO, { codigo: "123456", poderes: true, recibos: { tos: "r" }, ip: null }]]);
  });

  it("um tipo que não existe não chega à base, e sem texto é 404", async () => {
    const { app, visto } = montar();
    assert.equal((await app.request("/api/contratos/texto/outro", { headers: COOKIE })).status, 404);
    assert.deepEqual(visto, []);
    assert.equal((await app.request("/api/contratos/texto/dpa", { headers: COOKIE })).status, 404);
    assert.equal((await app.request("/api/contratos/prova", { headers: COOKIE })).status, 404);
  });

  it("o que se descarrega é o texto tal como se aceitou, e nunca uma página", async () => {
    const r = await montar().app.request("/api/contratos/aceites/abc", { headers: COOKIE });
    assert.equal(await r.text(), "Olá\n");
    assert.equal(r.headers.get("content-disposition"), 'attachment; filename="kamba-tos-1.0.0.txt"');
    assert.equal(r.headers.get("x-content-type-options"), "nosniff");
    assert.match(r.headers.get("content-type") ?? "", /^text\/plain/);
  });

  it("sem conseguir mandar o código, diz porquê", async () => {
    const pedir = async (o?: Parameters<typeof montar>[0]) =>
      (await montar(o).app.request("/api/contratos/codigo", { method: "POST", headers: JSON_COM_SESSAO, body: "{}" })).json();
    assert.deepEqual(await pedir(), { enviado: false, motivo: "intervalo" });
    const semSms = async (): Promise<never> => { throw new RegistoRecusado("indisponivel", "provider_down"); };
    assert.deepEqual(await pedir({ codigo: semSms }), { enviado: false, motivo: "indisponivel" });
  });

  it("uma sessão de um registo que já não existe volta a pedir o telefone", async () => {
    assert.equal((await montar({ semCaso: true }).app.request("/api/contratos", { headers: COOKIE })).status, 403);
  });
});

describe("KAM-444: a página e a flag", () => {
  it("nada vem marcado, e o texto dos contratos nunca se escreve como HTML", () => {
    const html = paginaDosContratos("0".repeat(24));
    assert.doesNotMatch(html, /\bchecked(?!\s*(===|\)|;|,| \}))/);
    assert.doesNotMatch(html, /innerHTML|insertAdjacentHTML|document\.write/);
    assert.match(html, /Texto de ensaio/);
    assert.doesNotThrow(() => new Function(html.split(/<script[^>]*>/)[1]?.split("</script>")[0] ?? "("));
  });

  it("a página do registo só leva aos contratos quando a página deles existe", () => {
    const com = paginaDosDocumentos("0".repeat(24), { ligar: true, painel: true, contratos: true });
    const sem = paginaDosDocumentos("0".repeat(24), { ligar: true, painel: true, contratos: false });
    assert.match(com, /href="\/entrar\/contratos"/);
    assert.doesNotMatch(sem, /href="\/entrar\/contratos"/);
  });

  it("só «ligada» liga", () => {
    for (const valor of [undefined, "", "desligada", "true", "1", "Ligada"]) assert.equal(contratosLigados({ KAMBA_CONTRATOS_DA_LOJA: valor }), false);
    assert.equal(contratosLigados({ KAMBA_CONTRATOS_DA_LOJA: "ligada" }), true);
  });
});

const TENANT = "1b8e7a52-6a0f-4a86-9f7c-3f1d2c4b5a69";
const VALE_DESDE = new Date("2026-12-01T00:00:00Z");

/** O serviço verdadeiro sobre uma base que responde por comando: o que aqui se mede é o que ele decide antes e depois dela. */
function servico(o: { producao?: boolean; ensaio?: boolean; aoGravar?: object; aceites?: string[]; agora?: Date } = {}) {
  const visto = { codigos: 0, conferidos: 0, gravados: 0 };
  const documentos = TIPOS.map((tipo, i) => ({
    document_id: `0000000${i}-0000-4000-8000-000000000000`, tipo, versao: "1.0.0", sha256: sha256DoConteudo(tipo), vigente_desde: VALE_DESDE, ensaio: o.ensaio ?? false,
  }));
  const query = async (sql: string): Promise<{ rows: object[] }> => {
    if (sql.includes("registo_tenant_do_caso")) return { rows: [{ tenant_id: TENANT }] };
    if (sql.includes("FROM platform.onboarding_case")) return { rows: [{ fase: "em_revisao", agora: o.agora ?? new Date("2026-12-27T12:00:00Z") }] };
    if (sql.includes("AS ensaio")) return { rows: documentos };
    if (sql.startsWith("SELECT conteudo")) return { rows: [{ conteudo: "Texto\n" }] };
    if (sql.startsWith("INSERT")) {
      if (o.aoGravar !== undefined) throw Object.assign(new Error("recusado"), o.aoGravar);
      visto.gravados += 1;
    }
    if (sql.startsWith("SELECT a.document_id")) return { rows: (o.aceites ?? []).map((tipo) => ({ ...documentos.find((d) => d.tipo === tipo), aceite_em: VALE_DESDE })) };
    return { rows: [] };
  };
  const contratos = new ContratosDoDono({
    pool: { connect: async () => ({ query, release: () => {} }) } as unknown as PoolDaInscricao,
    registo: { pedirCodigo: async () => ((visto.codigos += 1), null) },
    otp: { conferir: async () => ((visto.conferidos += 1), { veredicto: "acertou", desafioId: REGISTO }) },
    anel: [CHAVE, null],
    chaveDoIp: CHAVE,
    producao: o.producao ?? false,
  });
  const aceitar = async () => {
    const recibos = Object.fromEntries(await Promise.all(TIPOS.map(async (t) => [t, (await contratos.texto(REGISTO, t))?.recibo])));
    return contratos.aceitar(REGISTO, { codigo: "123456", poderes: true, recibos, ip: null });
  };
  return { contratos, visto, aceitar };
}

describe("KAM-444: o serviço", () => {
  it("em produção um texto de ensaio é como se não existisse, e fora dela aceita-se marcado", async () => {
    const prod = servico({ producao: true, ensaio: true });
    assert.deepEqual((await prod.contratos.estado(REGISTO)).contratos.map((c) => c.estado), TIPOS.map(() => "sem_texto"));
    assert.equal(await prod.contratos.texto(REGISTO, "tos"), null);
    assert.equal(await prod.contratos.codigo(REGISTO), "nada_a_aceitar");
    assert.equal((await prod.aceitar() as { motivo?: string }).motivo, "sem_versao_vigente");
    assert.deepEqual(prod.visto, { codigos: 0, conferidos: 0, gravados: 0 });
    assert.deepEqual(await servico({ producao: true }).aceitar(), { aceite: true });
    const ensaio = servico({ ensaio: true });
    assert.equal((await ensaio.contratos.texto(REGISTO, "tos"))?.ensaio, true);
    assert.deepEqual(await ensaio.aceitar(), { aceite: true });
  });

  it("uma versão nova no último instante diz-se, e um defeito da base não se disfarça de versão nova", async () => {
    assert.deepEqual(await servico({ aoGravar: { code: "23514" } }).aceitar(), { aceite: false, motivo: "texto_mudou" });
    await assert.rejects(servico({ aoGravar: { code: "23514", constraint: "contract_acceptance_evidencia_ck" } }).aceitar());
  });

  it("quem decide o que vale é a hora da base, e não a do processo", async () => {
    // A base está antes da vigência: nada vale ainda, por mais tarde que seja no processo.
    const cedo = servico({ agora: new Date(VALE_DESDE.getTime() - 1) });
    assert.equal((await cedo.contratos.aceitar(REGISTO, { codigo: "123456", poderes: true, recibos: {}, ip: null }) as { motivo?: string }).motivo, "sem_versao_vigente");
  });

  it("o painel só fala de uma versão nova a quem já tinha aceitado outra", async () => {
    assert.equal(await servico().contratos.versaoNova(REGISTO), false);
    assert.equal(await servico({ aceites: [...TIPOS] }).contratos.versaoNova(REGISTO), false);
  });
});
