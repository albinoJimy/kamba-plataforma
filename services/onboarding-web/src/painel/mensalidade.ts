/**
 * A página «Mensalidade» do painel (KAM-534): o que a loja paga à KAMBÁ, para onde, até quando, e se o assistente parou.
 *
 *     GET   /painel/mensalidade
 *
 * Só lê, como `kamba_app` e no tenant da sessão. Sem a `KAMBA_MENSALIDADE`, a rota responde 404 e o menu não a mostra.
 * Continua a abrir com a loja limitada ou suspensa: é aqui que se vê como pagar.
 *
 * O dono não muda nada aqui: o preço, o acordo e os módulos muda-os uma pessoa da KAMBÁ.
 */

import type { Hono } from "hono";

import type { ClienteSql } from "@kamba/core-ts/eventos";
import { numaLigacaoDaInscricao, type PoolDaInscricao } from "@kamba/core-ts/inscricao";
import { mensalidadeDaLoja, type MensalidadeDaLoja, type MesDaLoja, type ParcelaDoMes } from "@kamba/core-ts/pagamentos";
import { comTenant } from "@kamba/core-ts/tenant_guard";

import { dataEmLuanda, escapar, kz, moldura, paginaIndisponivel, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";
import { html, nonce, type ContextoDoPainel } from "./rotas_comum.ts";

export interface MensalidadeDoPainel {
  /** `null`: a loja ainda não tem assinatura. */
  ler(tenantId: string, agora: Date): Promise<MensalidadeDaLoja | null>;
}

/** Como `kamba_app`, no tenant da sessão. */
export class MensalidadeNaBase implements MensalidadeDoPainel {
  readonly #pool: PoolDaInscricao;

  constructor(pool: PoolDaInscricao) {
    this.#pool = pool;
  }

  ler(tenantId: string, agora: Date): Promise<MensalidadeDaLoja | null> {
    return numaLigacaoDaInscricao(this.#pool, (bd) => comTenant(bd, tenantId, (tx) => mensalidadeDaLoja(tx as ClienteSql, tenantId, agora)));
  }
}

// *Proposta*, todos os textos: o Armando vê-os antes de produção.

/** `2027-01-28` como `28/01/2027`. */
const dia = (d: string): string => d.split("-").reverse().join("/");
const nomeDaParcela = (p: ParcelaDoMes): string =>
  p.tipo === "base" ? "Base: o assistente e a venda toda" : p.tipo === "acordo" ? "Acordo com a KAMBÁ" : `Módulo ${escapar(p.modulo ?? "")}`;
const total = (parcelas: readonly ParcelaDoMes[]): bigint => parcelas.reduce((soma, p) => soma + p.valorMinor, 0n);

/** Com uma parcela só, o total já diz tudo. */
const composicao = (parcelas: readonly ParcelaDoMes[]): string =>
  parcelas.length < 2 ? "" : `<ul>${parcelas.map((p) => `<li>${nomeDaParcela(p)}: ${escapar(kz(p.valorMinor))}</li>`).join("")}</ul>`;

function porPagar(m: MesDaLoja, parado: boolean): string {
  const prazo = parado
    ? ""
    : m.ate === null
      ? "<p>Tem dez dias para pagar, a contar do nosso aviso.</p>"
      : `<p>Pague até <strong>${dia(m.ate)}</strong>.${m.avisadoDaParagem ? " Depois desse dia, o assistente deixa de responder aos clientes." : ""}</p>`;
  const onde =
    m.pagarPara === null
      ? '<p class="aviso">Não conseguimos mostrar a conta. Fale com a KAMBÁ antes de transferir.</p>'
      : `<p>Transfira o valor certo para:<br><strong>${escapar(m.pagarPara)}</strong></p>
<p>Na descrição da transferência escreva <strong>${escapar(m.referencia)}</strong>, para sabermos que é da sua loja.</p>`;
  const visto = m.vista
    ? "<p><strong>Já vimos a sua transferência.</strong> Falta uma segunda pessoa confirmar. Não transfira outra vez.</p>"
    : `${onde}<p>Depois de transferir não precisa de fazer mais nada. São duas pessoas da KAMBÁ que confirmam o dinheiro na conta, e por isso pode demorar. Se já transferiu, não transfira outra vez; se o prazo estiver a acabar, fale com a KAMBÁ.</p>`;
  return `<div class="cartao" data-mes="por_pagar"><h2>Por pagar: ${escapar(kz(m.valorMinor))}</h2>
<p>De ${dia(m.inicio)} a ${dia(m.fim)}.</p>${composicao(m.parcelas)}${prazo}${visto}</div>
`;
}

function cabeca(v: MensalidadeDaLoja): string {
  if (v.paradoEm !== null) {
    return `<div class="cartao aviso" data-assistente="parado"><h2>O assistente está parado</h2>
<p>Desde ${escapar(dataEmLuanda(v.paradoEm.toISOString()))}, por falta da mensalidade. Quem escreve à loja não recebe resposta automática, e não lhe dizemos porquê. ${v.semTelemovel ? "O número da loja não está em nenhum telemóvel, e por isso ninguém lhes responde." : "Responda-lhes à mão."}</p>
<p>As encomendas já pagas seguem até ao fim. O assistente volta sozinho quando confirmarmos o pagamento, e os dias em que esteve parado não se pagam.</p></div>
`;
  }
  if (v.estado === "suspensa") return "<p>A loja está suspensa. Enquanto estiver, não se cobra nenhum mês novo.</p>";
  if (v.emTeste && v.testeAte !== null) return `<p data-teste="sim"><strong>Está no período grátis.</strong> Só se paga a partir de ${dia(v.testeAte)}.</p>`;
  return "";
}

function proximo(v: MensalidadeDaLoja): string {
  if (v.paradoEm !== null || v.estado === "suspensa") return "";
  const { inicio, parcelas } = v.proximo;
  if (parcelas.length === 0) return "<h2>O próximo mês</h2><p>O preço do próximo mês ainda não está decidido. Avisamos por SMS antes de cobrar.</p>";
  return `<h2>O próximo mês</h2><p>Começa a ${dia(inicio)}: <strong>${escapar(kz(total(parcelas)))}</strong>, ao todo.</p>${composicao(parcelas)}`;
}

export function paginaDaMensalidade(n: string, v: MensalidadeDaLoja | null): string {
  if (v === null) return moldura(n, "Mensalidade", "<p>A mensalidade da sua loja ainda não começou a contar. Não tem nada a pagar.</p>");
  const devidos = v.meses.filter((m) => !m.paga);
  const pagos = v.meses.filter((m) => m.paga);
  const historia =
    pagos.length === 0
      ? ""
      : `<h2>Pagos</h2><ul>${pagos.map((m) => `<li>${dia(m.inicio)} a ${dia(m.fim)}: ${escapar(kz(m.valorMinor))}</li>`).join("")}</ul>`;
  return moldura(
    n,
    "Mensalidade",
    `${cabeca(v)}${devidos.length === 0 ? "<p>Não tem nada por pagar.</p>" : devidos.map((m) => porPagar(m, v.paradoEm !== null)).join("")}${proximo(v)}${historia}
<p><small>A KAMBÁ nunca lhe manda uma conta por SMS nem por WhatsApp. A conta certa é sempre a desta página.</small></p>`,
  );
}

export function rotasDaMensalidade(app: Hono, { opcoes, metricas, falhou, log, relogio, sessaoDe }: ContextoDoPainel): void {
  app.get("/painel/mensalidade", async (c) => {
    metricas.pedido("mensalidade");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("mensalidade", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    if (opcoes.mensalidade === undefined) {
      falhou("mensalidade", "nao_encontrado");
      return html(paginaNaoEncontrada(n), 404, n, sessao.renovar);
    }
    let v: MensalidadeDaLoja | null;
    try {
      v = await opcoes.mensalidade.ler(sessao.s.tenantId, relogio());
    } catch (erro) {
      // Uma leitura que falha não é «nada por pagar».
      log?.excepcao(erro, "mensalidade");
      falhou("mensalidade", "indisponivel");
      return html(paginaIndisponivel(n), 503, n, sessao.renovar);
    }
    return html(paginaDaMensalidade(n, v), 200, n, sessao.renovar);
  });
}
