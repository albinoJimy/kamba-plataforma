/**
 * As rotas que o painel serve de facto, e o que cada uma exige (KAM-430).
 *
 * O painel tem um só papel, o do dono. O que muda de rota para rota é a sessão que ela
 * pede e, em algumas, a fase do caso. O ensaio lê o que o Hono registou e mede a
 * exigência a pedir: sem *cookie*, com uma sessão em cada fase, e com o caso fechado. A
 * revogação e o tenant da sessão medem-se no `painel.test.ts`.
 *
 * **A lista é literal de propósito**: tirá-la do código fazia uma rota nova, ou uma que
 * perdesse a sessão, nascer verde.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { cabecalhoDoCookie, cunharReferencia } from "@kamba/core-ts/inscricao";

import { MetricasDoPainel, type RotaDoPainel } from "../src/painel/metricas.ts";
import { rotasDoPainel, type OpcoesDoPainel } from "../src/painel/rotas.ts";
import { cunharSessao, NOME_DO_COOKIE_DO_PAINEL, novaSessao, RevogacoesEmMemoria } from "../src/painel/sessao.ts";
import { registoDeEnsaio } from "./apoio/sessao_do_registo.ts";

/**
 * O que a rota pede antes de fazer alguma coisa: `nada`, a sessão do `registo` (e a do
 * painel não serve), a do `painel`, ou a do painel com o caso numa só fase.
 */
type Exigencia = "nada" | "registo" | "painel" | "painel em activo" | "painel em aguarda_teste";

/** Cada rota, o nome com que se conta nas métricas (que diz que tratador correu) e a exigência. */
const ROTAS_ESPERADAS: readonly (readonly [string, RotaDoPainel, Exigencia])[] = [
  ["GET /painel", "entrar", "nada"],
  ["GET /painel/entrar", "entrar", "registo"],
  ["POST /painel/sair", "sair", "nada"],
  ["POST /painel/codigo", "codigo", "nada"],
  ["POST /painel/verificar", "verificar", "nada"],
  ["GET /painel/ligar", "ligar", "painel"],
  ["GET /painel/produtos", "produtos", "painel"],
  ["GET /painel/produtos/:id", "produto", "painel"],
  ["PATCH /painel/produtos/:id", "gravar", "painel"],
  ["POST /painel/produtos/:id/ficha", "ficha_gravar", "painel"],
  // KAM-534: o que a loja paga à KAMBÁ.
  ["GET /painel/mensalidade", "mensalidade", "painel"],
  ["POST /painel/mensalidade/transferi", "mensalidade_transferi", "painel"],
  ["POST /painel/produtos/:id/fotografia", "fotografia_tirar", "painel"],
  ["POST /painel/produtos/:id/fotografia/nova", "fotografia_por", "painel"],
  ["POST /painel/produtos/:id/venda", "venda_mudar", "painel"],
  ["GET /painel/importacao", "importacao", "painel"],
  ["GET /painel/importacao/modelo", "importacao_modelo", "painel"],
  ["POST /painel/importacao", "importar", "painel"],
  ["GET /painel/zonas", "zonas", "painel"],
  ["POST /painel/zonas", "zona_gravar", "painel"],
  ["GET /painel/pontos", "pontos", "painel"],
  ["POST /painel/pontos", "ponto_gravar", "painel"],
  ["POST /painel/pontos/dias", "ponto_dias", "painel"],
  ["GET /painel/pontos-de-stock", "pontos_de_stock", "painel"],
  ["POST /painel/pontos-de-stock", "ponto_de_stock_gravar", "painel"],
  ["POST /painel/produtos/:id/stock", "stock_gravar", "painel"],
  ["POST /painel/produtos/:id/variantes", "variantes_gravar", "painel"],
  ["GET /painel/devolucoes", "devolucoes", "painel"],
  ["GET /painel/devolucoes/modelo", "devolucoes_modelo", "painel"],
  ["POST /painel/devolucoes", "devolucao_gravar", "painel"],
  ["POST /painel/devolucoes/extracto", "extracto_carregar", "painel"],
  ["GET /painel/preparacao", "preparacao", "painel"],
  ["POST /painel/preparacao", "preparacao_gravar", "painel"],
  ["GET /painel/segunda-pessoa", "segunda_pessoa", "painel"],
  ["POST /painel/segunda-pessoa", "segunda_pessoa_pedir", "painel"],
  ["POST /painel/segunda-pessoa/cancelar", "segunda_pessoa_cancelar", "painel"],
  ["POST /painel/segunda-pessoa/retirar", "segunda_pessoa_retirar", "painel"],
  ["GET /painel/encomendas/:id/comprovativos/:asset", "comprovativo", "painel"],
  ["GET /painel/conta-bancaria", "conta_bancaria", "painel"],
  ["POST /painel/conta-bancaria", "conta_bancaria_pedir", "painel"],
  ["POST /painel/conta-bancaria/confirmar", "conta_bancaria_confirmar", "painel"],
  ["POST /painel/conta-bancaria/cancelar", "conta_bancaria_cancelar", "painel"],
  ["POST /painel/limitacao/recurso", "limitacao_recorrer", "painel"],
  ["GET /painel/avisos", "avisos_sms", "painel"],
  ["POST /painel/avisos", "avisos_sms_pedir", "painel"],
  ["POST /painel/avisos/confirmar", "avisos_sms_confirmar", "painel"],
  ["POST /painel/avisos/retirar", "avisos_sms_retirar", "painel"],
  ["GET /painel/email", "email", "painel"],
  ["POST /painel/email/codigo", "email_codigo", "painel"],
  ["POST /painel/email", "email_pedir", "painel"],
  ["POST /painel/email/confirmar", "email_confirmar", "painel"],
  ["POST /painel/email/retirar", "email_retirar", "painel"],
  ["GET /painel/encerramento", "saida", "painel"],
  ["POST /painel/encerramento/cancelar", "saida_cancelar", "painel"],
  ["POST /painel/encerramento/gerar", "saida_gerar", "painel"],
  ["POST /painel/encerramento/codigo", "saida_codigo", "painel"],
  ["POST /painel/encerramento/dados", "saida_dados", "painel"],
  ["GET /painel/encerramento/certificado", "saida_certificado", "painel"],
  ["POST /painel/encerramento/certificado", "saida_certificado", "painel"],
  ["GET /painel/dia", "dia", "painel"],
  ["GET /painel/indicadores", "indicadores", "painel"],
  ["GET /painel/gestao", "gestao", "painel"],
  ["POST /painel/gestao", "gestao_gravar", "painel"],
  ["GET /painel/encomendas/:id/correccao", "correccao", "painel"],
  ["POST /painel/encomendas/:id/cliente", "cliente", "painel"],
  ["GET /painel/encomendas", "encomendas", "painel"],
  ["GET /painel/encomendas/:id", "encomenda", "painel"],
  ["POST /painel/encomendas/:id/aprovacao", "aprovacao_responder", "painel"],
  ["POST /painel/encomendas/:id/cancelamento", "cancelamento_decidir", "painel"],
  ["POST /painel/encomendas/:id/contacto", "contacto", "painel"],
  ["POST /painel/encomendas/:id/morada", "morada", "painel"],
  ["GET /painel/encomendas/:id/pagamento", "pagamento", "painel"],
  ["POST /painel/encomendas/:id/pagamento", "pagamento_confirmar", "painel"],
  ["GET /painel/canal", "canal", "painel"],
  ["GET /painel/definicoes", "definicoes", "painel"],
  ["PATCH /painel/definicoes/:chave", "definicao_gravar", "painel"],
  ["GET /painel/social", "social", "painel"],
  ["GET /painel/social/descarga", "social_descarga", "painel"],
  ["GET /painel/telefone", "troca_estado", "painel em activo"],
  ["POST /painel/telefone", "troca", "painel em activo"],
  ["POST /painel/telefone/verificar", "troca_verificar", "painel em activo"],
  ["POST /painel/telefone/concluir", "troca_concluir", "painel em activo"],
  ["POST /painel/telefone/cancelar", "troca_cancelar", "painel em activo"],
  ["POST /painel/teste", "teste", "painel em aguarda_teste"],
  ["POST /painel/encerramento/provas", "encerramento_provas", "painel"],
  ["POST /painel/encerramento", "encerramento", "painel"],
  ["GET /painel/conversa", "conversa", "painel"],
  ["POST /painel/conversa", "conversa_enviar", "painel"],
  ["POST /painel/foto", "foto", "painel"],
  ["GET /painel/assistente", "assistente", "painel"],
  ["POST /painel/conversa/botao", "conversa_botao", "painel"],
];

const TENANT = "0000000a-0000-4000-8000-0000000000a1";
const CASO = "0000000a-0000-4000-8000-0000000000c1";
const AGORA = new Date("2026-12-24T10:00:00.000Z");
const CHAVE = Buffer.alloc(32, 7);
const DO_PAINEL = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(novaSessao(TENANT, CASO, AGORA), CHAVE)}`;
const DO_REGISTO = cabecalhoDoCookie(cunharReferencia("sessao", CASO, CHAVE, () => AGORA)).split(";")[0];
/** As fases em que o painel abre, e uma em que não abre. */
const FASES = ["aguarda_es", "lista_espera", "aguarda_catalogo", "aguarda_teste", "activo"] as const;
const FASE_SEM_PAINEL = "cancelado";

/** O painel com todas as portas ligadas, e duplos que contam as chamadas e não sabem responder. */
function montar(fase?: string) {
  const chamadas: string[] = [];
  const contadas: string[] = [];
  const recusas: string[] = [];
  const duplo = (nome: string): unknown =>
    new Proxy(
      {},
      {
        get: (_alvo, metodo) => async () => {
          chamadas.push(`${nome}.${String(metodo)}`);
          return { tipo: "erro", erro: "INTERNAL_ERROR" };
        },
      },
    );
  class Metricas extends MetricasDoPainel {
    override pedido(rota: RotaDoPainel): void {
      contadas.push(rota);
    }
    override erro(_rota: RotaDoPainel, motivo: Parameters<MetricasDoPainel["erro"]>[1]): void {
      recusas.push(motivo);
    }
  }
  const comum = { anelDoPepper: [CHAVE, null], contadores: { anotar: async () => 1 } };
  const opcoes = {
    comercio: duplo("comercio"),
    definicoes: duplo("definicoes"),
    limitacao: duplo("limitacao"),
    zonas: duplo("zonas"),
    pontos: duplo("pontos"),
    stockPorPonto: duplo("stockPorPonto"),
    devolucoes: duplo("devolucoes"),
    ficha: duplo("ficha"),
    dia: duplo("dia"),
    gestao: duplo("gestao"),
    pagamento: duplo("pagamento"),
    segundaPessoa: { ...(duplo("segundaPessoa") as object), ler: async () => ({ pessoas: [], pedido: null, parou: false }) },
    canal: duplo("canal"),
    social: duplo("social"),
    teste: duplo("teste"),
    encerramento: duplo("encerramento"),
    conversa: { conversa: duplo("conversa") },
    foto: { foto: duplo("foto") },
    assistente: true,
    troca: { ...comum, troca: duplo("troca") },
    reentrada: { ...comum, otp: duplo("otp"), casosPorTelefone: async () => [], telefoneDoCaso: async () => null },
    revogacoes: new RevogacoesEmMemoria(),
    casoDoRegisto: (cookie: string | undefined) => registoDeEnsaio([CHAVE, null], { relogio: () => AGORA }).casoDaSessao(cookie),
    casos: { porId: async () => (fase === undefined ? null : { tenantId: TENANT, fase }) },
    anelDaAssinatura: [CHAVE, null],
    metricas: new Metricas(),
    stockDoDono: true,
    relogio: () => AGORA,
  } as unknown as OpcoesDoPainel;
  return { app: rotasDoPainel(opcoes), chamadas, contadas, recusas };
}

/** Um pedido à rota, sem *cookie* ou com a sessão (a do painel, por omissão) de um caso nesta fase. */
async function pedir(rota: string, fase?: string, cookie = fase === undefined ? undefined : DO_PAINEL) {
  const { app, chamadas, contadas, recusas } = montar(fase);
  const [metodo = "", caminho = ""] = rota.split(" ");
  const r = await app.request(caminho.replace(/:\w+/, "x"), {
    method: metodo,
    headers: cookie === undefined ? {} : { cookie },
  });
  return { estado: r.status, corpo: await r.text(), chamadas, contadas, recusas };
}

async function exigencia(rota: string): Promise<string> {
  const sem = await pedir(rota);
  if (!sem.recusas.includes("sem_sessao")) return "nada";
  assert.equal(sem.estado, 401, `${rota} sem sessão`);
  assert.deepEqual(sem.chamadas, [], `${rota} fez trabalho sem sessão`);
  const fechado = await pedir(rota, FASE_SEM_PAINEL);
  assert.equal(fechado.estado, 401, `${rota} com o caso fechado`);
  assert.deepEqual(fechado.chamadas, [], `${rota} fez trabalho com o caso fechado`);
  const abertas: string[] = [];
  for (const fase of FASES) {
    const com = await pedir(rota, fase);
    if (com.recusas.includes("sem_sessao")) {
      assert.notEqual((await pedir(rota, fase, DO_REGISTO)).estado, 401, `${rota} com a sessão do registo`);
      assert.equal((await pedir(rota, FASE_SEM_PAINEL, DO_REGISTO)).estado, 401, `${rota} com o caso fechado`);
      return "registo";
    }
    if (com.corpo !== '{"erro":"fase"}') abertas.push(fase);
  }
  return abertas.length === FASES.length ? "painel" : `painel em ${abertas.join(", ")}`;
}

test("KAM-430: o painel serve exactamente estas rotas, com o tratador e a exigência de cada uma", async () => {
  // Um `use` ou um `all` novo aparece aqui como `ALL`, e tem de entrar na lista com a razão.
  const servidas = montar().app.routes.map((r) => `${r.method} ${r.path}`);
  assert.deepEqual([...servidas].sort(), ROTAS_ESPERADAS.map(([rota]) => rota).sort());

  for (const [rota, nome, esperada] of ROTAS_ESPERADAS) {
    assert.deepEqual((await pedir(rota)).contadas, [nome], rota);
    assert.equal(await exigencia(rota), esperada, rota);
  }
});
