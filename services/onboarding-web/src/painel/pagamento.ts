/**
 * Confirmar um pagamento no painel (KAM-410), com a regra e a auditoria do WhatsApp.
 *
 *     GET   /painel/encomendas/:id/pagamento   a pergunta pelo valor
 *     POST  /painel/encomendas/:id/pagamento   `{"valor": "..."}`, o que o dono viu na app do banco
 *
 * O painel não lê o valor nem o compara: manda-o ao AGR, que o confirma pela porta do turno do dono
 * (`tls/pagamento_no_painel.py` de lá), e quem decide é a base.
 *
 * **A página não diz o total nem o que falta** (KAM-403): o valor escrito é a prova de que o dono o viu.
 *
 * A chave faz de mensagem do WhatsApp. Escrever o mesmo valor outra vez depois de uma resposta é
 * insistir nele, e leva chave nova; repetir por falta de rede leva a mesma, também depois de recarregar a
 * página.
 *
 * Sem a `KAMBA_CONFIRMAR_NO_PAINEL`, as rotas respondem 404 e a fila manda ao WhatsApp.
 */

import type { Hono } from "hono";

import type { Encomenda, Resposta } from "./comercio.ts";
import { parteDosComprovativos } from "./comprovativos.ts";
import type { Guardada } from "./idempotencia.ts";
import type { MotivoDeErro } from "./metricas.ts";
import { CONFIRMACOES_PARADAS, escapar, jaRecebido, moldura, paginaIndisponivel, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";
import { actor, corpoDaReentrada, html, json, nonce, type ContextoDoPainel } from "./rotas_comum.ts";
import { CABECALHO_DA_CREDENCIAL } from "./social.ts";

/** A rota do AGR. Igual à `ROTA` de `services/agr/src/kamba_agr/tls/pagamento_no_painel.py`. */
export const ROTA_NO_AGR = "/internal/painel/confirmar-pagamento";

/** O *timeout* da chamada, em ms. *Proposta*: a base confirma e escreve o aviso à segunda pessoa. */
export const ESPERA_DA_CONFIRMACAO_MS = 10_000;

/** O AGR só aceita chaves com esta forma. */
const FORMA_DO_UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** O que a base decidiu, em códigos. */
export interface Decisao {
  readonly decisao: string;
  readonly motivo: string | null;
  readonly estado: string | null;
  readonly segunda: string | null;
  readonly numerario: boolean;
  readonly incompletos: boolean;
}

export type Desfecho =
  | ({ readonly tipo: "decidido" } & Decisao)
  | { readonly tipo: "nao_encontrado" | "ja_pago" | "fechado" | "valor_ilegivel" | "por_ligar" | "indisponivel" };

export interface PedidoDeConfirmacao {
  readonly tenantId: string;
  readonly numeroPublico: string;
  readonly valor: string;
  readonly chave: string;
}

/** A porta da página. Em produção, `pagamentoPeloAgr`. */
export interface PagamentoDoPainel {
  confirmar(p: PedidoDeConfirmacao): Promise<Desfecho>;
}

export interface OpcoesDoPagamento {
  /** A URL base do AGR na rede interna, sem barra final (`KAMBA_AGR_URL`). */
  readonly agr: string;
  /** O `agr_painel_token`. Lido a cada pedido, porque o segredo roda. */
  readonly credencial: () => Promise<string> | string;
  readonly buscar?: typeof fetch;
}

function desfechoDe(estado: number, corpo: unknown): Desfecho {
  const c = (typeof corpo === "object" && corpo !== null ? corpo : {}) as Record<string, unknown>;
  if (estado === 400 && c["error_code"] === "valor") return { tipo: "valor_ilegivel" };
  if (c["outcome"] === "painel_por_ligar") return { tipo: "por_ligar" };
  if (estado !== 200) return { tipo: "indisponivel" };
  const texto = (nome: string): string | null => (typeof c[nome] === "string" ? c[nome] : null);
  switch (c["outcome"]) {
    case "nao_encontrado":
    case "ja_pago":
    case "fechado":
      return { tipo: c["outcome"] };
    case "decidido": {
      const decisao = texto("decisao");
      if (decisao === null) return { tipo: "indisponivel" };
      return {
        tipo: "decidido", decisao, motivo: texto("motivo"), estado: texto("estado"), segunda: texto("segunda"),
        numerario: c["numerario"] === true, incompletos: c["incompletos"] === true,
      };
    }
    default:
      return { tipo: "indisponivel" };
  }
}

export function pagamentoPeloAgr({ agr, credencial, buscar = fetch }: OpcoesDoPagamento): PagamentoDoPainel {
  return {
    async confirmar({ tenantId, numeroPublico, valor, chave }) {
      try {
        const r = await buscar(`${agr}${ROTA_NO_AGR}`, {
          method: "POST",
          headers: { "content-type": "application/json", [CABECALHO_DA_CREDENCIAL]: await credencial() },
          body: JSON.stringify({ tenant_id: tenantId, numero_publico: numeroPublico, valor, chave }),
          signal: AbortSignal.timeout(ESPERA_DA_CONFIRMACAO_MS),
        });
        return desfechoDe(r.status, await r.json());
      } catch {
        return { tipo: "indisponivel" };
      }
    },
  };
}

// ----------------------------------------------------------------- os textos
//
// *Proposta*, todos. Dizem o mesmo que os do WhatsApp, sem mandar escrever o número do pedido.

const CONFIRMADO = "O pagamento ficou confirmado.";
const PARTE =
  "Registámos essa parte do pagamento, e a encomenda ainda não está paga. Quando receber o resto, abra a encomenda, carregue em «Confirmar o pagamento» e escreva o valor do resto.";
const RETIDO = "O pagamento ficou retido para verificação da KAMBÁ. Não tem de fazer nada.";
const RETIDO_EM_NUMERARIO =
  "O pagamento ainda não ficou confirmado: passou o limite de confirmações da loja. Guarde o dinheiro e confirme outra vez amanhã.";
const NAO_CONFIRMADO = "O pagamento não foi confirmado.";
const SEM_CONFIRMADOR = "O pagamento não foi confirmado: o dono da loja não está registado para confirmar pagamentos. Fale com a KAMBÁ.";
const OUTRO_CONFIRMADOR = "O pagamento não foi confirmado: precisa de outra pessoa da loja.";

/** Um `exige_segunda`, pelo que aconteceu ao pedido à segunda pessoa (KAM-433). As chaves são as do AGR. */
export const TEXTOS_DA_SEGUNDA: Readonly<Record<string, string>> = {
  avisada: "Já temos a sua confirmação, e pedimos à outra pessoa da loja que confirme também. Até lá, a encomenda ainda não está paga.",
  por_avisar:
    "Já temos a sua confirmação, e falta a da outra pessoa da loja. Peça-lhe que escreva «olá» ao número da loja, para receber o pedido de confirmação. Até lá, a encomenda ainda não está paga.",
  fora_do_bot:
    "Já temos a sua confirmação, e falta a da outra pessoa da loja. A conversa dela está entregue a um colega. Quando esse atendimento acabar, peça-lhe que escreva «olá» ao número da loja. Até lá, a encomenda ainda não está paga.",
  sem_ninguem:
    "Já temos a sua confirmação, mas este valor precisa de uma segunda pessoa e a loja não tem nenhuma registada. Fale com a KAMBÁ. A encomenda ainda não está paga.",
  segunda_parada:
    "Já temos a sua confirmação, e falta a da outra pessoa da loja. A KAMBÁ parou as confirmações dessa pessoa: fale com a KAMBÁ. A encomenda ainda não está paga.",
};
const SEGUNDA = "Este pagamento precisa também da confirmação de outra pessoa da loja. A encomenda ainda não está paga.";

/** Os motivos de um `rejeita` que não dependem de mais nada. */
const TEXTOS_DA_REJEICAO: Readonly<Record<string, string>> = {
  fora_do_prazo:
    "A encomenda já fechou por prazo, e um valor destes precisava de duas pessoas antes de fechar. Se recebeu o dinheiro, devolva-o ao cliente ou combine com ele uma encomenda nova.",
  valor_acima_do_dobro:
    "O valor está muito acima do da encomenda, e nada mudou. Se o cliente pagou mais do que uma encomenda junta, confirme cada uma com o valor dela.",
  sem_confirmador: SEM_CONFIRMADOR,
  cliente_nao_confirma: SEM_CONFIRMADOR,
  mesmo_confirmador: OUTRO_CONFIRMADOR,
  sem_segunda_aprovacao: OUTRO_CONFIRMADOR,
  dono_em_espera:
    "O pagamento não foi confirmado, e nada mudou na encomenda. Por segurança, depois de mudar o número do dono a loja espera um dia antes de confirmar pagamentos.",
  confirmacoes_suspensas: `O pagamento não foi confirmado, e nada mudou na encomenda. ${CONFIRMACOES_PARADAS}`,
};

function textoDoValorErrado(d: Decisao): string {
  if (d.incompletos && d.estado === "expirada") {
    return "A encomenda já fechou por prazo, e só se confirma pelo valor inteiro. O que escreveu não bate. Se recebeu outro valor, devolva-o ao cliente ou combine com ele uma encomenda nova.";
  }
  if (d.incompletos) {
    return "O valor não bate com o que falta pagar, e nada mudou. Veja outra vez quanto recebeu. Se foi mesmo esse valor, carregue outra vez em «Confirmar».";
  }
  return d.numerario
    ? "O valor não bate com o da encomenda, e o pagamento não foi confirmado. Conte o dinheiro e escreva outra vez o valor que recebeu."
    : "O valor não bate com o da encomenda, e o pagamento não foi confirmado. Veja a app do banco. O cliente tem de dizer outra vez que pagou.";
}

export function textoDaDecisao(d: Decisao): string {
  switch (d.decisao) {
    case "confirma":
      return CONFIRMADO;
    case "parcial":
      return PARTE;
    case "exige_segunda":
      return TEXTOS_DA_SEGUNDA[d.segunda ?? ""] ?? SEGUNDA;
    case "retem":
      return d.numerario ? RETIDO_EM_NUMERARIO : RETIDO;
    default:
      return d.motivo === "valor_nao_bate" ? textoDoValorErrado(d) : (TEXTOS_DA_REJEICAO[d.motivo ?? ""] ?? NAO_CONFIRMADO);
  }
}

const ERROS = {
  nao_encontrado: "Esta encomenda não tem um pagamento à espera da sua confirmação.",
  ja_pago: "Esta encomenda já está paga.",
  fechado: "Esta encomenda já não espera pagamento: o prazo passou, ou foi cancelada.",
  valor_ilegivel: "Escreva só o valor que recebeu, em kwanzas. Por exemplo: 25 000.",
  por_ligar: "Ainda não é possível confirmar pagamentos aqui. Confirme pelo WhatsApp: escreva ao número da loja o número do pedido e o valor que recebeu.",
  indisponivel: "Não foi possível confirmar agora. Tente outra vez daqui a pouco.",
} as const;

/** O guião da página. **Literal**, pela razão do `GUIAO_DOS_PRODUTOS`. */
export const GUIAO_DO_PAGAMENTO = [
  "document.querySelectorAll('form.pagamento').forEach(function (f) {",
  "  var saida = f.querySelector('.saida'), botao = f.querySelector('button');",
  "  var gaveta = 'pagamento:' + window.location.pathname;",
  "  f.addEventListener('submit', async function (ev) {",
  "    ev.preventDefault();",
  "    var valor = f.elements.valor.value.trim();",
  "    botao.disabled = true;",
  "    saida.textContent = 'A confirmar...';",
  "    try {",
  "      var ultimo = JSON.parse(sessionStorage.getItem(gaveta) || '{}');",
  "      if (ultimo.valor !== valor) sessionStorage.setItem(gaveta, JSON.stringify(ultimo = { valor: valor, chave: crypto.randomUUID() }));",
  "      var r = await fetch(window.location.pathname, { method: 'POST', credentials: 'same-origin',",
  "        headers: { 'content-type': 'application/json', 'idempotency-key': ultimo.chave }, body: JSON.stringify({ valor: valor }) });",
  "      var j = await r.json().catch(function () { return {}; });",
  // Só uma resposta que o dono leu fecha a chave: o mesmo valor outra vez é então outra resposta dele.
  "      if (r.status < 500 && j.texto) sessionStorage.removeItem(gaveta);",
  "      saida.textContent = r.status === 401 ? 'A sessão terminou. Entre outra vez.' : (j.texto || 'Não foi possível confirmar agora. Tente outra vez.');",
  "      if (j.fim) { f.elements.valor.disabled = true; return; }",
  "    } catch (x) { saida.textContent = 'Sem ligação. Tente outra vez.'; }",
  "    botao.disabled = false;",
  "  });",
  "});",
].join("\n");

/** `comprovativos` é a parte do KAM-402, já em HTML. */
export function paginaDoPagamento(n: string, e: Encomenda, comprovativos = ""): string {
  return moldura(
    n,
    "Confirmar o pagamento",
    `<p>Encomenda <a href="/painel/encomendas/${escapar(encodeURIComponent(e.orderId))}">${escapar(e.numeroPublico)}</a></p>
${comprovativos}${e.recebidoMinor === undefined ? "" : `<p>${jaRecebido(e.recebidoMinor)} Escreva só o que recebeu depois disso.</p>`}
<form class="pagamento cartao"><p>Veja primeiro na sua app do banco se o dinheiro entrou. Um comprovativo enviado pelo cliente não é prova. Se recebeu em dinheiro, conte-o.</p>
<label>Valor que recebeu, em kwanzas <input name="valor" inputmode="decimal" autocomplete="off" maxlength="40" required></label>
<button type="submit">Confirmar</button><div class="saida" role="status"></div></form>
<p>Se não recebeu nada, não confirme. Diga-o ao assistente pelo WhatsApp.</p>`,
    `<script nonce="${escapar(n)}">${GUIAO_DO_PAGAMENTO}</script>`,
  );
}

/** Uma decisão guarda-se com a chave. O que ainda pode mudar, não: o mesmo pedido tem de poder entrar depois. */
function guardada(d: Desfecho): Guardada {
  if (d.tipo === "decidido") {
    // Com `fim`, o dono já não tem mais nada a escrever aqui.
    const fim = d.decisao === "confirma" || d.decisao === "exige_segunda" || d.decisao === "retem";
    return { estado: 200, corpo: { decisao: d.decisao, texto: textoDaDecisao(d), fim } };
  }
  const estado = d.tipo === "indisponivel" || d.tipo === "por_ligar" ? 503 : d.tipo === "valor_ilegivel" ? 400 : 409;
  return { estado, corpo: { erro: d.tipo, texto: ERROS[d.tipo] }, guardar: false };
}

const MOTIVO_POR_ESTADO: Readonly<Record<number, MotivoDeErro>> = {
  401: "sem_sessao",
  404: "nao_encontrado",
  409: "conflito",
  503: "indisponivel",
};

export function rotasDoPagamento(app: Hono, contexto: ContextoDoPainel): void {
  const { opcoes, comercio, log, idempotencia, metricas, falhou, sessaoDe } = contexto;
  const NAO_EXISTE = { tipo: "erro", erro: "NOT_FOUND" } as const;

  app.get("/painel/encomendas/:id/pagamento", async (c) => {
    metricas.pedido("pagamento");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("pagamento", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    const id = c.req.param("id").toLowerCase();
    const r: Resposta<Encomenda> =
      opcoes.pagamento !== undefined && FORMA_DO_UUID.test(id)
        ? await comercio.obterEncomenda(sessao.s.tenantId, actor(sessao.s), id)
        : NAO_EXISTE;
    if (r.tipo === "ok") {
      // Sem se lerem, a página serve na mesma: não são prova, e o valor é que conta.
      const lidos = await opcoes.comprovativos?.daEncomenda(sessao.s.tenantId, id).catch((erro: unknown) => {
        log?.warn({ outcome: "painel_comprovativos_por_ler", error_code: erro instanceof Error ? erro.name : "desconhecido" });
        return null;
      });
      const parte = lidos === undefined ? "" : parteDosComprovativos(id, lidos);
      return html(paginaDoPagamento(n, r.valor, parte), 200, n, sessao.renovar);
    }
    const indisponivel = r.tipo === "erro" && r.erro !== "NOT_FOUND" && r.erro !== "VALIDATION_ERROR";
    falhou("pagamento", indisponivel ? "indisponivel" : "nao_encontrado");
    return html(indisponivel ? paginaIndisponivel(n) : paginaNaoEncontrada(n), indisponivel ? 503 : 404, n, sessao.renovar);
  });

  // As mesmas barreiras do `POST /painel/preparacao`: só JSON, `Idempotency-Key`, corpo com tecto e a
  // segunda leitura da revogação. A encomenda lê-se primeiro, no tenant da sessão: a de outra loja é 404.
  app.post("/painel/encomendas/:id/pagamento", async (c) => {
    metricas.pedido("pagamento_confirmar");
    const responder = (estado: number, corpo: unknown, extra: Record<string, string> = {}): Response => {
      if (estado !== 200) falhou("pagamento_confirmar", MOTIVO_POR_ESTADO[estado] ?? "invalido");
      return json(corpo, estado, extra);
    };
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) return responder(401, { erro: "sessao" });
    const { s, renovar } = sessao;
    const { pagamento } = opcoes;
    const id = c.req.param("id").toLowerCase();
    if (pagamento === undefined || !FORMA_DO_UUID.test(id)) return responder(404, { erro: "nao_encontrado" }, renovar);
    const chave = c.req.header("idempotency-key") ?? "";
    if (!FORMA_DO_UUID.test(chave)) return responder(400, { erro: "idempotency_key" }, renovar);
    const valor = (await corpoDaReentrada(c))?.["valor"];
    if (typeof valor !== "string" || valor.length > 40) {
      return responder(400, { erro: "valor_ilegivel", texto: ERROS.valor_ilegivel }, renovar);
    }
    const lida = await comercio.obterEncomenda(s.tenantId, actor(s), id);
    if (lida.tipo !== "ok") {
      const indisponivel = lida.tipo === "erro" && lida.erro !== "NOT_FOUND" && lida.erro !== "VALIDATION_ERROR";
      return indisponivel
        ? responder(503, { erro: "indisponivel", texto: ERROS.indisponivel }, renovar)
        : responder(404, { erro: "nao_encontrado", texto: ERROS.nao_encontrado }, renovar);
    }
    const { numeroPublico } = lida.valor;
    const desfecho = await idempotencia.uma(s.tenantId, chave, `pagamento\u0000${id}\u0000${valor}`, async (): Promise<Guardada> => {
      if (await opcoes.revogacoes.revogada(s)) return { estado: 401, corpo: { erro: "sessao" }, guardar: false };
      const feito = await pagamento.confirmar({ tenantId: s.tenantId, numeroPublico, valor, chave });
      // Só a decisão, sem o número nem o valor (`OBS-I`).
      log?.info({ outcome: "painel_pagamento", error_code: feito.tipo === "decidido" ? feito.decisao : feito.tipo });
      return guardada(feito);
    });
    if (desfecho.tipo === "reutilizada") return responder(422, { erro: "idempotency_key_reutilizada" }, renovar);
    const extra = desfecho.tipo === "repetida" ? { ...renovar, "idempotent-replayed": "true" } : renovar;
    return responder(desfecho.resposta.estado, desfecho.resposta.corpo, extra);
  });
}
