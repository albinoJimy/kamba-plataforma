/**
 * A página «Mensalidade» do painel (KAM-534): o que a loja paga à KAMBÁ, para onde, até quando, e se o assistente parou.
 *
 *     GET   /painel/mensalidade
 *     POST  /painel/mensalidade/transferi   o dono diz que já transferiu um mês, com a referência do banco (KAM-605)
 *
 * Como `kamba_app` e no tenant da sessão. Sem a `KAMBA_MENSALIDADE`, as rotas respondem 404 e o menu não a mostra.
 * Continua a abrir com a loja limitada ou suspensa: é aqui que se vê como pagar.
 *
 * O preço, o acordo e os módulos muda-os uma pessoa da KAMBÁ. O «já transferi» não dá nada por pago: segura a paragem até
 * uma pessoa procurar o dinheiro, uma vez por mês, e quem decide se a segura é a base (`mensalidade_declarar`).
 */

import type { Hono } from "hono";

import type { ClienteSql } from "@kamba/core-ts/eventos";
import { numaLigacaoDaInscricao, type PoolDaInscricao } from "@kamba/core-ts/inscricao";
import {
  declararTransferencia,
  mensalidadeDaLoja,
  type DesfechoDaDeclaracao,
  type MensalidadeDaLoja,
  type MesDaLoja,
  type ParcelaDoMes,
} from "@kamba/core-ts/pagamentos";
import { comTenant } from "@kamba/core-ts/tenant_guard";

import { GUIAO_DA_TRANSFERENCIA, dataEmLuanda, escapar, kz, moldura, paginaIndisponivel, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";
import type { MotivoDeErro } from "./metricas.ts";
import { corpoDaReentrada, html, json, nonce, type ContextoDoPainel } from "./rotas_comum.ts";

export interface MensalidadeDoPainel {
  /** `null`: a loja ainda não tem assinatura. */
  ler(tenantId: string, agora: Date): Promise<MensalidadeDaLoja | null>;
  transferi(tenantId: string, cobranca: string, referencia: string): Promise<DesfechoDaDeclaracao>;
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

  transferi(tenantId: string, cobranca: string, referencia: string): Promise<DesfechoDaDeclaracao> {
    return numaLigacaoDaInscricao(this.#pool, (bd) => comTenant(bd, tenantId, (tx) => declararTransferencia(tx as ClienteSql, cobranca, referencia)));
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

/** A forma do número da operação. A mesma da `billing_payment_claims`, que é quem recusa. */
const REFERENCIA = /^[A-Za-z0-9][A-Za-z0-9 ./_-]{2,39}$/;

/** O que se diz a quem já transferiu, ou o formulário para o dizer. */
function jaTransferi(m: MesDaLoja, parado: boolean): string {
  const d = m.declarada;
  if (d !== null) {
    const dito = `<p><strong>Disse-nos a ${escapar(dataEmLuanda(d.em.toISOString()))} que já transferiu</strong>, com a referência ${escapar(d.referencia)}.</p>`;
    if (d.recusada) return `${dito}<p class="aviso">Procurámos no extracto e não encontrámos a transferência. Fale com a KAMBÁ, com o comprovativo à mão. ${parado ? "" : "O prazo volta a contar, e avisamos por SMS antes de o assistente parar."}</p>`;
    if (parado) return `${dito}<p>Uma pessoa da KAMBÁ vai procurá-la no extracto. O assistente volta quando o mês por que parou estiver pago. Não transfira outra vez.</p>`;
    return d.segura
      ? `${dito}<p>Uma pessoa da KAMBÁ vai procurá-la no extracto. Até lhe respondermos nesta página, o assistente não pára. Não transfira outra vez.</p>`
      : `${dito}<p>Uma pessoa da KAMBÁ vai procurá-la no extracto. Desta vez o prazo continua a contar, e o assistente pode parar antes de lhe respondermos. Fale com a KAMBÁ, com o comprovativo à mão.</p>`;
  }
  return `<form class="transferi" data-mes="${escapar(m.id)}"><p>Já transferiu? Diga-nos, e uma pessoa da KAMBÁ procura o dinheiro no extracto. Só o pode dizer uma vez por mês.</p>
<label>Referência ou número da operação, como está no comprovativo do banco <input name="referencia" required minlength="3" maxlength="40" autocomplete="off"></label>
<button type="submit">Já transferi</button> <span class="saida" role="status"></span></form>`;
}

function porPagar(m: MesDaLoja, parado: boolean): string {
  // Com o «já transferi» à espera de nós, o prazo não corre.
  const espera = m.declarada?.segura === true && !m.declarada.recusada;
  const prazo =
    parado || espera || m.vista
      ? ""
      : m.ate === null
        ? m.declarada?.recusada === true
          ? ""
          : "<p>Tem dez dias para pagar, a contar do nosso aviso.</p>"
        : `<p>Pague até <strong>${dia(m.ate)}</strong>.${m.avisadoDaParagem ? " Depois desse dia, o assistente deixa de responder aos clientes." : ""}</p>`;
  const onde =
    m.pagarPara === null
      ? '<p class="aviso">Não conseguimos mostrar a conta. Fale com a KAMBÁ antes de transferir.</p>'
      : `<p>Transfira o valor certo para:<br><strong>${escapar(m.pagarPara)}</strong></p>
<p>Na descrição da transferência escreva <strong>${escapar(m.referencia)}</strong>, para sabermos que é da sua loja.</p>`;
  const visto = m.vista
    ? "<p><strong>Já vimos a sua transferência.</strong> Falta uma segunda pessoa confirmar. Não transfira outra vez.</p>"
    : `${m.declarada !== null && !m.declarada.recusada ? "" : `${onde}<p>São duas pessoas da KAMBÁ que confirmam o dinheiro na conta, e por isso pode demorar. Se já transferiu, não transfira outra vez.</p>`}${jaTransferi(m, parado)}`;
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
    devidos.some((m) => !m.vista && m.declarada === null) ? `<script nonce="${escapar(n)}">${GUIAO_DA_TRANSFERENCIA}</script>` : "",
  );
}

const TEXTOS_DA_RECUSA: Readonly<Record<Exclude<DesfechoDaDeclaracao, "declarada" | "ja_declarada">, string>> = {
  referencia_invalida: "Escreva a referência como está no comprovativo: 3 a 40 letras e algarismos. Um IBAN não serve.",
  ja_pago: "Este mês já está pago. Recarregue a página.",
  sem_mes: "Não encontrámos este mês. Recarregue a página.",
};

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
  // Só JSON, que outro sítio não envia com o *cookie*, e a revogação lida outra vez antes de gravar.
  app.post("/painel/mensalidade/transferi", async (c) => {
    metricas.pedido("mensalidade_transferi");
    const recusar = (estado: number, motivo: MotivoDeErro, corpo: object, extra: Record<string, string> = {}): Response => {
      falhou("mensalidade_transferi", motivo);
      return json(corpo, estado, extra);
    };
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) return recusar(401, "sem_sessao", { erro: "sessao" });
    const { s, renovar } = sessao;
    if (opcoes.mensalidade === undefined) return recusar(404, "nao_encontrado", { erro: "nao_encontrado" }, renovar);
    const corpo = await corpoDaReentrada(c);
    const mes = corpo?.["mes"];
    const referencia = corpo?.["referencia"];
    if (typeof mes !== "string" || !/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(mes) || typeof referencia !== "string") {
      return recusar(400, "invalido", { erro: "corpo" }, renovar);
    }
    if (!REFERENCIA.test(referencia.trim())) {
      return recusar(422, "invalido", { erro: "referencia_invalida", texto: TEXTOS_DA_RECUSA.referencia_invalida }, renovar);
    }
    if (await opcoes.revogacoes.revogada(s)) return recusar(401, "sem_sessao", { erro: "sessao" });
    const r = await opcoes.mensalidade.transferi(s.tenantId, mes, referencia.trim());
    // Dois toques no botão são a mesma declaração.
    if (r === "declarada" || r === "ja_declarada") return json({ declarada: true }, 200, renovar);
    return recusar(r === "referencia_invalida" ? 422 : 409, r === "referencia_invalida" ? "invalido" : "conflito", { erro: r, texto: TEXTOS_DA_RECUSA[r] }, renovar);
  });
}
