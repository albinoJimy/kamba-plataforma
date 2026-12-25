/**
 * A página «Segunda pessoa» do painel (KAM-433): quem dá a segunda confirmação dos pagamentos.
 *
 *     GET   /painel/segunda-pessoa            quem confirma, e o pedido em curso
 *     POST  /painel/segunda-pessoa            um código novo; o anterior deixa de servir
 *     POST  /painel/segunda-pessoa/cancelar   o pedido em curso pára, também durante a espera
 *     POST  /painel/segunda-pessoa/retirar    uma pessoa deixa de confirmar
 *
 * O dono pede o código aqui, a pessoa escreve-o à loja do telefone dela, e só conta 72 h depois de
 * o dono ser avisado no WhatsApp (decisão do fundador de 2026-12-24). **Este processo não regista
 * ninguém**: a `kamba_identity` abre e cancela pedidos e chama a `confirmador_retirar`; quem escreve
 * a `payment_confirmers` é o lote (revisão `0127`).
 *
 * O código mostra-se uma vez, na resposta ao `POST`, e a base guarda só o resumo. A página não
 * mostra o telefone da pessoa: o WhatsApp nem sempre o dá, e o dono sabe a quem deu o código.
 *
 * Sem a `COM_SEGUNDA_PESSOA`, 404 em todas e o menu não mostra a página.
 */

import { createHash, randomBytes, randomInt } from "node:crypto";

import type { Context, Hono } from "hono";

import { comTenant, type ClienteSql } from "@kamba/core-ts/tenant_guard";

import type { MotivoDeErro, RotaDoPainel } from "./metricas.ts";
import { CONFIRMACOES_PARADAS, escapar, moldura, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";
import { corpoDaReentrada, html, json, type ContextoDoPainel } from "./rotas_comum.ts";

/** Sem 0, 1, I, L e O. Oito caracteres são 39 bits, e vale uma hora: não se adivinha. */
const ALFABETO = "23456789ABCDEFGHJKMNPQRSTUVWXYZ";
const FORMA_DO_CONTACTO = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;

export interface PessoaQueConfirma {
  readonly contactId: string;
  readonly desde: Date;
  /** A KAMBÁ parou as confirmações desta pessoa (KAM-495). */
  readonly parada: boolean;
}
export interface PedidoEmCurso {
  readonly estado: "pedido" | "provado" | "em_espera";
  /** Em `pedido`, quando o código deixa de servir; em `em_espera`, quando a pessoa passa a contar. */
  readonly prazo: Date;
}
export interface EstadoDaSegundaPessoa {
  readonly pessoas: readonly PessoaQueConfirma[];
  readonly pedido: PedidoEmCurso | null;
  /** O último registo não chegou ao fim, e não foi o dono que o cancelou. */
  readonly parou: boolean;
  /** A KAMBÁ parou as confirmações da loja: ninguém confirma, e ninguém se regista. */
  readonly paradas: boolean;
}

/** `com_retidos`: o que falta fechar está à espera da KAMBÁ, e não do dono. */
export type DesfechoDaRetirada = "retirado" | "nao_existe" | "com_pagamentos" | "com_retidos";

export interface SegundaPessoaDoPainel {
  ler(tenantId: string): Promise<EstadoDaSegundaPessoa>;
  /** O código novo, ou porque não há: já há uma pessoa à espera, ou as confirmações da loja estão paradas. */
  pedir(tenantId: string): Promise<{ readonly codigo: string } | "em_curso" | "paradas">;
  cancelar(tenantId: string): Promise<boolean>;
  retirar(tenantId: string, dono: string, contactId: string): Promise<DesfechoDaRetirada>;
}

/** Um código em `XXXX-XXXX`, sempre com um algarismo: sem ele, «equipa bermudas» lia-se como um código. */
export function novoCodigo(): string {
  const letras = Array.from({ length: 8 }, () => ALFABETO[randomInt(ALFABETO.length)]).join("");
  if (!/[2-9]/.test(letras)) return novoCodigo();
  return `${letras.slice(0, 4)}-${letras.slice(4)}`;
}

/** O que a base guarda. O AGR calcula o mesmo (`tls/registo_da_segunda.py`). */
export function resumoDoCodigo(codigo: string): string {
  return createHash("sha256").update(codigo.replace("-", ""), "utf8").digest("hex");
}

export const SQL_SEGUNDA_PESSOAS = `
  SELECT p.contact_id::text AS contact_id,
         coalesce((SELECT max(r.decidido_at) FROM platform.payment_confirmer_requests r
                    WHERE r.tenant_id = p.tenant_id AND r.contact_id = p.contact_id
                      AND r.estado = 'activo'), p.criado_at) AS desde,
         platform.confirmacoes_suspensas(p.contact_id) AS parada
    FROM platform.payment_confirmers p
    JOIN platform.contacts k ON k.tenant_id = p.tenant_id AND k.contact_id = p.contact_id
   WHERE p.ativo AND p.pode_segunda_aprovacao AND k.papel <> 'dono' AND k.erased_at IS NULL AND k.merged_into IS NULL
   ORDER BY desde, p.contact_id
`;
export const SQL_SEGUNDA_PEDIDO = `
  SELECT r.estado, r.prazo FROM platform.payment_confirmer_requests r
   WHERE r.estado IN ('provado', 'em_espera') OR (r.estado = 'pedido' AND r.prazo > now())
`;
/** `$1` o resumo do código. Uma hora, e o anterior deixa de servir; `false` se já há uma pessoa à espera, ou com as confirmações paradas. */
export const SQL_SEGUNDA_PEDIR = "SELECT platform.confirmador_pedir($1) AS feito";
export const SQL_SEGUNDA_PARADAS = "SELECT platform.confirmacoes_suspensas(NULL) AS paradas";
export const SQL_SEGUNDA_CANCELAR = "SELECT platform.confirmador_cancelar() AS feito";
/** O último pedido parou sozinho, no fim da espera: a pessoa mudou de número ou apagou os dados. */
export const SQL_SEGUNDA_PAROU = `
  SELECT u.estado = 'cancelado' AND u.contact_id IS NOT NULL AND u.decidido_at >= u.prazo AS parou
    FROM platform.payment_confirmer_requests u ORDER BY u.criado_at DESC, u.id DESC LIMIT 1
`;
/** `$1` o contacto, `$2` o dono do caso da sessão, para a auditoria. */
export const SQL_SEGUNDA_RETIRAR = `
  SELECT platform.confirmador_retirar($1::uuid, $2) AS desfecho
`;

interface Ligacao extends ClienteSql {
  query(sql: string, parametros?: readonly unknown[]): Promise<{ readonly rows: readonly Record<string, unknown>[] }>;
  release(erro?: Error): void;
}

/** Sobre um *pool* do `kamba_identity`: uma ligação por operação. */
export function segundaPessoaPeloPool(pool: { connect(): Promise<Ligacao> }): SegundaPessoaDoPainel {
  async function noTenant<T>(tenantId: string, uso: (c: Ligacao) => Promise<T>): Promise<T> {
    const c = await pool.connect();
    let estragada: Error | undefined;
    try {
      return await comTenant(c, tenantId, () => uso(c));
    } catch (erro) {
      estragada = erro instanceof Error ? erro : new Error("segunda_pessoa");
      throw erro;
    } finally {
      c.release(estragada);
    }
  }
  const estaoParadas = async (c: Ligacao): Promise<boolean> => (await c.query(SQL_SEGUNDA_PARADAS)).rows[0]?.["paradas"] === true;
  return {
    ler: (tenantId) =>
      noTenant(tenantId, async (c) => {
        const pessoas = (await c.query(SQL_SEGUNDA_PESSOAS)).rows;
        const [pedido] = (await c.query(SQL_SEGUNDA_PEDIDO)).rows;
        const parou = (await c.query(SQL_SEGUNDA_PAROU)).rows[0]?.["parou"] === true;
        return {
          paradas: await estaoParadas(c),
          pessoas: pessoas.map((p) => ({ contactId: String(p["contact_id"]), desde: p["desde"] as Date, parada: p["parada"] === true })),
          pedido:
            pedido === undefined
              ? null
              : { estado: pedido["estado"] as PedidoEmCurso["estado"], prazo: pedido["prazo"] as Date },
          parou,
        };
      }),
    pedir: (tenantId) =>
      noTenant(tenantId, async (c) => {
        const codigo = novoCodigo();
        const { rows } = await c.query(SQL_SEGUNDA_PEDIR, [resumoDoCodigo(codigo)]);
        if (rows[0]?.["feito"] === true) return { codigo };
        return (await estaoParadas(c)) ? "paradas" : "em_curso";
      }),
    cancelar: (tenantId) => noTenant(tenantId, async (c) => (await c.query(SQL_SEGUNDA_CANCELAR)).rows[0]?.["feito"] === true),
    retirar: (tenantId, dono, contactId) =>
      noTenant(tenantId, async (c) => {
        const { rows } = await c.query(SQL_SEGUNDA_RETIRAR, [contactId, dono]);
        return rows[0]?.["desfecho"] as DesfechoDaRetirada;
      }),
  };
}

// *Proposta*, todos os textos: o Armando aprova-os antes de a flag se ligar em produção.
const TEXTOS = {
  em_curso: "Já há uma pessoa à espera. Cancele esse pedido para pedir outro código.",
  paradas: CONFIRMACOES_PARADAS,
  sem_pedido: "Não há nenhum pedido em curso. Recarregue a página.",
  nao_existe: "Esta pessoa já não confirma pagamentos. Recarregue a página.",
  com_pagamentos:
    "Há pagamentos por confirmar que precisam desta pessoa. Feche-os primeiro, ou registe outra pessoa antes de retirar esta.",
  com_retidos:
    "Há pagamentos que a KAMBÁ está a verificar e que ainda podem precisar desta pessoa. Pode retirá-la quando a verificação acabar, ou registar outra antes.",
} as const;

const DATA = new Intl.DateTimeFormat("pt-PT", { timeZone: "Africa/Luanda", dateStyle: "short", timeStyle: "short" });

export const GUIAO_DA_SEGUNDA_PESSOA = [
  "document.querySelectorAll('form.segunda').forEach(function (f) {",
  "  var saida = f.querySelector('.saida');",
  "  var botao = f.querySelector('button[type=submit]');",
  "  f.addEventListener('submit', async function (ev) {",
  "    ev.preventDefault();",
  "    botao.disabled = true;",
  "    saida.textContent = 'A gravar...';",
  "    try {",
  "      var r = await fetch(f.dataset.caminho, { method: 'POST', credentials: 'same-origin',",
  "        headers: { 'content-type': 'application/json' }, body: JSON.stringify({ pessoa: f.dataset.pessoa || null }) });",
  "      var j = await r.json().catch(function () { return {}; });",
  "      if (r.ok && j.codigo) {",
  "        document.getElementById('codigo').textContent = 'EQUIPA ' + j.codigo;",
  "        document.getElementById('novo').hidden = false;",
  "        saida.textContent = '';",
  "        return;",
  "      }",
  "      if (r.ok) { window.location.reload(); return; }",
  "      saida.textContent = r.status === 401 ? 'A sessão terminou. Entre outra vez.' : j.texto || 'Não foi possível gravar. Tente outra vez daqui a pouco.';",
  "    } catch (x) {",
  "      saida.textContent = 'Sem ligação. Tente outra vez.';",
  "    } finally { botao.disabled = false; }",
  "  });",
  "});",
].join("\n");

function botao(caminho: string, rotulo: string, pessoa = ""): string {
  return `<form class="segunda" data-caminho="/painel/segunda-pessoa${caminho}" data-pessoa="${escapar(pessoa)}"><button type="submit">${rotulo}</button> <span class="saida" role="status"></span></form>`;
}

function emCurso({ pedido: p, parou }: EstadoDaSegundaPessoa): string {
  if (p?.estado === "em_espera") {
    return `<p>Uma pessoa já escreveu o código. Começa a confirmar em ${escapar(DATA.format(p.prazo))}. Se não foi a loja que a escolheu, cancele.</p>${botao("/cancelar", "Cancelar")}`;
  }
  if (p?.estado === "provado") {
    return `<p>Uma pessoa já escreveu o código. As 72 horas de espera começam quando receber o aviso: escreva «olá» à loja, no WhatsApp, do seu telefone. Se tiver uma conversa aberta com um colega, ela tem de acabar primeiro. Se não foi a loja que a escolheu, cancele.</p>${botao("/cancelar", "Cancelar")}`;
  }
  const porUsar =
    p === null
      ? parou
        ? '<p class="aviso">O último registo não chegou ao fim: a pessoa mudou de número ou apagou os dados dela. Peça outro código.</p>'
        : ""
      : `<p>Há um código por usar, que serve até ${escapar(DATA.format(p.prazo))}. Se pedir outro, esse deixa de servir.</p>`;
  return `${porUsar}<p>Peça um código e dê-o à pessoa. Ela escreve-o à loja no WhatsApp, do telefone dela. A loja avisa-o a si, e a pessoa começa a confirmar 72 horas depois.</p>
<div id="novo" hidden><p>A pessoa escreve à loja, dentro de uma hora:</p><p><strong id="codigo"></strong></p><p>O código não volta a aparecer. Se ela estiver a falar com um colega da loja, o código só serve depois de essa conversa acabar.</p></div>
${botao("", "Pedir um código")}`;
}

export function paginaDaSegundaPessoa(nonce: string, e: EstadoDaSegundaPessoa): string {
  const pessoas =
    e.pessoas.length === 0
      ? '<p class="aviso">Falta registar uma segunda pessoa. Enquanto for assim, a loja não vende por transferência nem em dinheiro acima do valor que pede duas confirmações.</p>'
      : e.pessoas
          .map(
            (p) =>
              `<div class="cartao"><p>Uma pessoa confirma desde ${escapar(DATA.format(p.desde))}.</p>${p.parada && !e.paradas ? '<p class="aviso">A KAMBÁ parou as confirmações desta pessoa. Fale com a KAMBÁ.</p>' : ""}${botao("/retirar", "Retirar", p.contactId)}</div>`,
          )
          .join("\n");
  return moldura(
    nonce,
    "Segunda pessoa",
    `${e.paradas ? `<p class="aviso">${CONFIRMACOES_PARADAS}</p>` : ""}<p>Os pagamentos maiores por transferência ou em dinheiro pedem duas confirmações: a sua e a de outra pessoa da loja.</p>
${pessoas}
${e.paradas ? "" : `<h2>Registar uma pessoa</h2>\n${emCurso(e)}`}`,
    `<script nonce="${escapar(nonce)}">${GUIAO_DA_SEGUNDA_PESSOA}</script>`,
  );
}

/** Monta as quatro rotas. */
export function rotasDaSegundaPessoa(app: Hono, contexto: ContextoDoPainel): void {
  const { opcoes, metricas, falhou, sessaoDe } = contexto;
  const porta = opcoes.segundaPessoa;

  app.get("/painel/segunda-pessoa", async (c) => {
    metricas.pedido("segunda_pessoa");
    const n = randomBytes(12).toString("hex");
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("segunda_pessoa", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    if (porta === undefined) {
      falhou("segunda_pessoa", "nao_encontrado");
      return html(paginaNaoEncontrada(n), 404, n, sessao.renovar);
    }
    return html(paginaDaSegundaPessoa(n, await porta.ler(sessao.s.tenantId)), 200, n, sessao.renovar);
  });

  app.post("/painel/segunda-pessoa", (c) =>
    gravar(c, "segunda_pessoa_pedir", (p, tenantId) => p.pedir(tenantId)),
  );
  app.post("/painel/segunda-pessoa/cancelar", (c) =>
    gravar(c, "segunda_pessoa_cancelar", async (p, tenantId) => ((await p.cancelar(tenantId)) ? {} : "sem_pedido")),
  );
  app.post("/painel/segunda-pessoa/retirar", (c) =>
    gravar(c, "segunda_pessoa_retirar", async (p, tenantId, dono, pessoa) => {
      const desfecho = pessoa === null ? "nao_existe" : await p.retirar(tenantId, dono, pessoa);
      return desfecho === "retirado" ? {} : desfecho;
    }),
  );

  // No fim, para a enumeração do gate 6 nomear as rotas por esta função (ver `redeDoPedido`).
  // Só JSON, que outro sítio não envia com o *cookie*, e a revogação lida outra vez antes de gravar.
  async function gravar(
    c: Context,
    rota: RotaDoPainel,
    trabalho: (
      p: SegundaPessoaDoPainel,
      tenantId: string,
      dono: string,
      pessoa: string | null,
    ) => Promise<{ readonly codigo?: string } | keyof typeof TEXTOS>,
  ): Promise<Response> {
    metricas.pedido(rota);
    const recusar = (estado: number, motivo: MotivoDeErro, corpo: object, extra: Record<string, string> = {}): Response => {
      falhou(rota, motivo);
      return json(corpo, estado, extra);
    };
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) return recusar(401, "sem_sessao", { erro: "sessao" });
    const { s, renovar } = sessao;
    if (porta === undefined) return recusar(404, "nao_encontrado", { erro: "nao_encontrado" }, renovar);
    const corpo = await corpoDaReentrada(c);
    if (corpo === null) return recusar(400, "invalido", { erro: "corpo" }, renovar);
    if (await opcoes.revogacoes.revogada(s)) return recusar(401, "sem_sessao", { erro: "sessao" });
    const pessoa = corpo["pessoa"];
    const r = await trabalho(porta, s.tenantId, s.dono, typeof pessoa === "string" && FORMA_DO_CONTACTO.test(pessoa) ? pessoa : null);
    if (typeof r !== "string") return json(r, 200, renovar);
    return recusar(r === "nao_existe" ? 404 : 409, r === "nao_existe" ? "nao_encontrado" : "conflito", { erro: r, texto: TEXTOS[r] }, renovar);
  }
}
