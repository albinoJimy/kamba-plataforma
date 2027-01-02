/**
 * As rotas do painel do dono (KAM-099), por assunto (KAM-430).
 *
 *     rotas_comum.ts        a sessão, o corpo, os cabeçalhos e as opções
 *     rotas_entrada.ts      entrar, sair, a reentrada por código e a reconexão
 *     rotas_produtos.ts     os produtos
 *     rotas_encomendas.ts   as encomendas e o contacto do cliente
 *     rotas_loja.ts         o canal e as definições
 *     rotas_social.ts       a página Social
 *     rotas_conversa.ts     a conversa do dono e as fotos
 *     rotas_conta.ts        a troca de telefone, o teste e o encerramento
 *
 * As páginas que vivem inteiras num ficheiro trazem as rotas delas:
 *
 *           /painel/importacao      a importação por CSV (KAM-390): ver o
 *                                   `./importacao.ts`
 *     GET   /painel/zonas           as zonas de entrega e o preço de cada uma
 *                                   (KAM-396); 404 com a flag desligada
 *     POST  /painel/zonas           grava uma zona — ver `./zonas.ts`
 *     POST  /painel/produtos/:id/ficha  grava a ficha dele (KAM-388) — ver `./ficha.ts`
 *     POST  /painel/produtos/:id/fotografia  tira a fotografia dele (KAM-606) — ver `./fotografia.ts`
 *     POST  /painel/produtos/:id/fotografia/nova  põe ou troca a fotografia (KAM-614)
 *     POST  /painel/produtos/:id/venda  retira-o da venda ou volta a pô-lo (KAM-643) — ver `./venda.ts`
 *     GET   /painel/pontos          os pontos de levantamento, com o horário (KAM-397);
 *                                   404 com a flag desligada
 *     POST  /painel/pontos          grava um ponto — ver `./pontos.ts`
 *     POST  /painel/pontos/dias     marca dias em que fecha ou muda de horas (KAM-474)
 *     GET   /painel/pontos-de-stock os sítios onde a loja tem stock (KAM-391);
 *     POST  /painel/pontos-de-stock grava um — ver `./stock_por_ponto.ts`
 *     POST  /painel/produtos/:id/stock  quanto há de um produto em cada um (KAM-391)
 *     GET   /painel/devolucoes      o dinheiro a devolver e as entradas do extracto do
 *                                   banco (KAM-404); 404 com a flag desligada. O
 *                                   modelo e as gravações: ver `./devolucoes.ts`
 *     GET   /painel/preparacao      as encomendas a preparar (KAM-406); 404 com a flag
 *                                   desligada
 *     POST  /painel/preparacao      um passo da preparação — ver `./preparacao.ts`
 *     GET   /painel/dia             as contagens do dia e o que espera pela loja (KAM-410);
 *                                   404 com a flag desligada — ver `./dia.ts`
 *     GET   /painel/indicadores     os indicadores de vendas de 7 e 30 dias (KAM-412); 404 com a
 *                                   flag desligada — ver `./indicadores.ts`
 *     GET   /painel/mensalidade     o que a loja paga à KAMBÁ (KAM-534); 404 com a flag desligada — ver `./mensalidade.ts`
 *     POST  /painel/mensalidade/transferi   o dono diz que já transferiu um mês (KAM-605)
 *           /painel/gestao          as reservas activas, as vendas perdidas e os carrinhos parados
 *                                   (KAM-411); 404 com a flag desligada — ver `./gestao.ts`
 *     GET   /painel/encomendas/:id/correccao  corrigir uma encomenda (KAM-411)
 *     POST  /painel/encomendas/:id/cliente    a ficha do cliente dela — ver `./correccao.ts`
 *           /painel/encomendas/:id/pagamento  confirmar um pagamento com a regra do
 *                                   WhatsApp (KAM-410) — ver `./pagamento.ts`
 *           /painel/segunda-pessoa  quem dá a segunda confirmação dos pagamentos (KAM-433);
 *                                   404 com a flag desligada — ver `./segunda_pessoa.ts`
 *     GET   /painel/encomendas/:id/comprovativos/:asset  o ficheiro que o cliente mandou (KAM-402);
 *                                   404 com a flag desligada — ver `./comprovativos.ts`
 *           /painel/conta-bancaria  para onde o cliente transfere (KAM-402); 404 com a flag
 *                                   desligada — ver `./conta_bancaria.ts`
 *     GET   /painel/assistente      a conversa com o Assistente, as fotografias e os botões (KAM-526);
 *     POST  /painel/conversa/botao  404 com a flag desligada — ver `./assistente.ts`
 *     GET   /painel/avisos          o número por onde o dono recebe SMS (KAM-483); 404
 *                                   com a flag desligada. As gravações: ver `./avisos_sms.ts`
 *     GET   /painel/email           o email por onde o dono recebe o código de entrada
 *                                   (KAM-580); 404 com a flag desligada. Ver `./email_de_entrada.ts`
 *     GET   /painel/encerramento    encerrar a loja, e o que vem depois (KAM-098); 404 com
 *                                   a flag desligada. Ver `./encerramento.ts`
 */

import { Hono } from "hono";

import { rotasDoAssistente } from "./assistente.ts";
import { rotasDosAvisosPorSms } from "./avisos_sms.ts";
import { rotasDoEmailDeEntrada } from "./email_de_entrada.ts";
import { rotasDosComprovativos } from "./comprovativos.ts";
import { rotasDaContaBancaria } from "./conta_bancaria.ts";
import { rotasDaLimitacao } from "./limitacao.ts";
import { rotasDaCorreccao } from "./correccao.ts";
import { rotasDasDevolucoes } from "./devolucoes.ts";
import { rotasDoDia } from "./dia.ts";
import { rotasDaGestao } from "./gestao.ts";
import { rotasDaImportacao } from "./importacao.ts";
import { rotasDosIndicadores } from "./indicadores.ts";
import { rotasDaMensalidade } from "./mensalidade.ts";
import type { RotaDoPainel } from "./metricas.ts";
import { rotasDoPagamento } from "./pagamento.ts";
import { rotasDosPontos } from "./pontos.ts";
import { rotasDosPontosDeStock } from "./stock_por_ponto.ts";
import { rotasDaPreparacao } from "./preparacao.ts";
import { actor, contextoDoPainel, type OpcoesDoPainel } from "./rotas_comum.ts";
import { rotasDaConta } from "./rotas_conta.ts";
import { rotasDaConversa } from "./rotas_conversa.ts";
import { rotasDasEncomendas } from "./rotas_encomendas.ts";
import { rotasDaEntrada } from "./rotas_entrada.ts";
import { rotasDaLoja } from "./rotas_loja.ts";
import { rotasDosProdutos } from "./rotas_produtos.ts";
import { rotasDoSocial } from "./rotas_social.ts";
import { rotasDaSaidaDaLoja } from "./encerramento.ts";
import { rotasDaSegundaPessoa } from "./segunda_pessoa.ts";
import { rotasDasZonas } from "./zonas.ts";

// O que o `server.ts`, o processo de lote e os ensaios importam daqui.
export { LIMITE_POR_REDE, type OpcoesDoPainel } from "./rotas_comum.ts";
export {
  EstadoDoEncerramentoError,
  FASE_DA_TROCA,
  FASE_DO_TESTE,
  pedidoDaTroca,
  type EncerramentoDoPainel,
  type OpcoesDaTroca,
  type ProvasDoPainel,
  type TesteDoPainel,
} from "./rotas_conta.ts";
export type { OpcoesDaConversa, OpcoesDaFoto } from "./rotas_conversa.ts";
export { inicioDoDiaEmLuanda } from "./rotas_encomendas.ts";
export type { OpcoesDaReentrada } from "./rotas_entrada.ts";

/** Monta as rotas do painel. */
export function rotasDoPainel(opcoes: OpcoesDoPainel): Hono {
  const app = new Hono();
  const contexto = contextoDoPainel(opcoes);
  const { comercio, relogio, idempotencia, metricas, maximoKz, stockDoDono, codigoDeBarras, falhou, sessaoDe } = contexto;

  rotasDaEntrada(app, contexto);
  rotasDosProdutos(app, contexto);
  rotasDasEncomendas(app, contexto);
  rotasDaLoja(app, contexto);
  rotasDoSocial(app, contexto);
  rotasDaConta(app, contexto);
  rotasDaConversa(app, contexto);
  rotasDoAssistente(app, contexto);
  rotasDaSegundaPessoa(app, contexto);
  rotasDosAvisosPorSms(app, contexto);
  rotasDoEmailDeEntrada(app, contexto);
  rotasDaSaidaDaLoja(app, contexto);
  rotasDoDia(app, contexto);
  rotasDosIndicadores(app, contexto);
  rotasDaMensalidade(app, contexto);
  rotasDaGestao(app, contexto);
  rotasDaCorreccao(app, contexto);
  rotasDoPagamento(app, contexto);
  rotasDosComprovativos(app, contexto);
  rotasDaContaBancaria(app, contexto);
  rotasDaLimitacao(app, contexto);

  /** O que as rotas de outro ficheiro recebem daqui: a sessão já verificada, e as contagens. */
  const partilhadas = {
    maximoKz,
    falhou,
    pedido: (rota: RotaDoPainel) => metricas.pedido(rota),
    sessaoDe: async (cookie: string | undefined) => {
      const aberta = await sessaoDe(cookie);
      if (aberta === null) return null;
      const { s, renovar } = aberta;
      return { tenantId: s.tenantId, actor: actor(s), renovar, revogada: () => opcoes.revogacoes.revogada(s) };
    },
  };
  rotasDaImportacao(app, { ...partilhadas, ligada: stockDoDono, codigoDeBarras, comTipo: opcoes.ficha !== undefined, comercio });
  rotasDasZonas(app, { ...partilhadas, zonas: opcoes.zonas, idempotencia });
  rotasDosPontos(app, { ...partilhadas, pontos: opcoes.pontos, idempotencia, relogio });
  rotasDosPontosDeStock(app, { ...partilhadas, stockPorPonto: opcoes.stockPorPonto, idempotencia });
  rotasDasDevolucoes(app, { ...partilhadas, devolucoes: opcoes.devolucoes, idempotencia });
  rotasDaPreparacao(app, { ...partilhadas, preparacao: opcoes.preparacao, idempotencia });

  return app;
}
