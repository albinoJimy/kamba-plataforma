/**
 * A página «Conta bancária» do painel (KAM-402): para onde o cliente transfere.
 *
 *     GET   /painel/conta-bancaria            a conta que vale, e a mudança à espera
 *     POST  /painel/conta-bancaria            os dados novos; devolve um código
 *     POST  /painel/conta-bancaria/cancelar   a mudança à espera deixa de servir
 *
 * **Este processo não muda a conta.** Quem entrasse no painel com a sessão do dono punha o IBAN dele
 * na loja e recebia o dinheiro dos clientes. Por isso os dados novos ficam à espera, e só valem
 * quando o dono escreve o código à loja, do WhatsApp dele (`tls/dados_bancarios.py` do AGR e a
 * `conta_bancaria_confirmar` da revisão `0143`).
 *
 * O IBAN confere-se aqui e na base: a forma e os algarismos de controlo. Que a conta existe, e que é
 * da loja, ninguém o confere.
 *
 * Sem a `KAMBA_COMPROVATIVO_DE_TRANSFERENCIA`, 404 em todas e o menu não mostra a página.
 */

import type { Context, Hono } from "hono";

import { ibanValido } from "@kamba/core-ts/kyc";
import { comTenant, type ClienteSql } from "@kamba/core-ts/tenant_guard";

import type { MotivoDeErro, RotaDoPainel } from "./metricas.ts";
import { CONFIRMACOES_PARADAS, escapar, moldura, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";
import { corpoDaReentrada, html, json, nonce, type ContextoDoPainel, type Corpo } from "./rotas_comum.ts";
import { novoCodigo, resumoDoCodigo } from "./segunda_pessoa.ts";

export interface DadosDaConta {
  readonly banco: string;
  readonly titular: string;
  readonly iban: string;
}
export interface EstadoDaConta {
  /** `sem_conta`: a loja não tem a conta de transferências activa. `null`: tem, e faltam os dados. */
  readonly actual: DadosDaConta | "sem_conta" | null;
  readonly pedido: { readonly iban: string; readonly prazo: Date } | null;
}
export interface ContaBancariaDoPainel {
  ler(tenantId: string): Promise<EstadoDaConta>;
  pedir(tenantId: string, dados: DadosDaConta): Promise<{ readonly codigo: string } | "paradas" | "sem_conta">;
  cancelar(tenantId: string): Promise<boolean>;
}

export const SQL_CONTA_ACTUAL = `
  SELECT a.banco, a.titular, a.iban FROM platform.payment_accounts a
   WHERE a.tenant_id = $1 AND a.provider = 'manual' AND a.estado = 'ativo'
`;
export const SQL_CONTA_PEDIDA = `
  SELECT r.iban, r.prazo FROM platform.payment_account_changes r
   WHERE r.tenant_id = $1 AND r.aplicado_at IS NULL AND r.prazo > now()
`;
export const SQL_CONTA_PEDIR = "SELECT platform.conta_bancaria_pedir($1, $2, $3, $4) AS desfecho";
export const SQL_CONTA_CANCELAR = "SELECT platform.conta_bancaria_cancelar() AS feito";

interface Ligacao extends ClienteSql {
  query(sql: string, parametros?: readonly unknown[]): Promise<{ readonly rows: readonly Record<string, unknown>[] }>;
  release(erro?: Error): void;
}

/** Sobre um *pool* do `kamba_identity`: uma ligação por operação. */
export function contaBancariaPeloPool(pool: { connect(): Promise<Ligacao> }): ContaBancariaDoPainel {
  async function noTenant<T>(tenantId: string, uso: (c: Ligacao) => Promise<T>): Promise<T> {
    const c = await pool.connect();
    let estragada: Error | undefined;
    try {
      return await comTenant(c, tenantId, () => uso(c));
    } catch (erro) {
      estragada = erro instanceof Error ? erro : new Error("conta_bancaria");
      throw erro;
    } finally {
      c.release(estragada);
    }
  }
  return {
    ler: (tenantId) =>
      noTenant(tenantId, async (c) => {
        const [conta] = (await c.query(SQL_CONTA_ACTUAL, [tenantId])).rows;
        const [pedido] = (await c.query(SQL_CONTA_PEDIDA, [tenantId])).rows;
        return {
          actual:
            conta === undefined
              ? "sem_conta"
              : conta["iban"] === null
                ? null
                : { banco: String(conta["banco"]), titular: String(conta["titular"]), iban: String(conta["iban"]) },
          pedido: pedido === undefined ? null : { iban: String(pedido["iban"]), prazo: pedido["prazo"] as Date },
        };
      }),
    pedir: (tenantId, { banco, titular, iban }) =>
      noTenant(tenantId, async (c) => {
        const codigo = novoCodigo();
        const { rows } = await c.query(SQL_CONTA_PEDIR, [banco, titular, iban, resumoDoCodigo(codigo)]);
        const desfecho = rows[0]?.["desfecho"];
        return desfecho === "pedido" ? { codigo } : (desfecho as "paradas" | "sem_conta");
      }),
    cancelar: (tenantId) => noTenant(tenantId, async (c) => (await c.query(SQL_CONTA_CANCELAR)).rows[0]?.["feito"] === true),
  };
}

// *Proposta*, todos os textos: o Armando aprova-os antes de a flag se ligar em produção.
const TEXTOS = {
  banco: "Escreva o nome do banco, com 2 a 60 letras.",
  titular: "Escreva o nome do titular como está no banco, com 2 a 120 letras.",
  iban: "O IBAN não está certo. Copie-o da app do banco: começa por AO e tem mais 23 algarismos.",
  paradas: CONFIRMACOES_PARADAS,
  sem_conta: "A loja ainda não pode receber por transferência. Fale com a KAMBÁ para a activar.",
  sem_pedido: "Não há nenhuma mudança à espera. Recarregue a página.",
} as const;

/** Um nome que vai numa mensagem ao cliente: uma linha só, sem caracteres invisíveis. */
function nomeLimpo(valor: unknown, maximo: number): string | null {
  if (typeof valor !== "string") return null;
  const nome = valor.normalize("NFC").replace(/\s+/gu, " ").trim();
  const tamanho = [...nome].length;
  return tamanho >= 2 && tamanho <= maximo && /^[\p{L}\p{M}\p{N} .,&'’()/-]+$/u.test(nome) && /\p{L}/u.test(nome) ? nome : null;
}

/** Os três dados, ou o nome do que está errado. O dono pode escrever o IBAN com espaços. */
export function lerDados(corpo: Corpo): DadosDaConta | "banco" | "titular" | "iban" {
  const banco = nomeLimpo(corpo["banco"], 60);
  if (banco === null) return "banco";
  const titular = nomeLimpo(corpo["titular"], 120);
  if (titular === null) return "titular";
  const iban = typeof corpo["iban"] === "string" ? corpo["iban"].replace(/[\s.-]/gu, "").toUpperCase() : "";
  return /^AO[0-9]{23}$/.test(iban) && ibanValido(iban) ? { banco, titular, iban } : "iban";
}

const DATA = new Intl.DateTimeFormat("pt-PT", { timeZone: "Africa/Luanda", dateStyle: "short", timeStyle: "short" });
const porGrupos = (iban: string): string => iban.replace(/(.{4})(?=.)/g, "$1 ");

export const GUIAO_DA_CONTA = [
  "document.querySelectorAll('form.conta').forEach(function (f) {",
  "  var saida = f.querySelector('.saida');",
  "  var botao = f.querySelector('button[type=submit]');",
  "  f.addEventListener('submit', async function (ev) {",
  "    ev.preventDefault();",
  "    botao.disabled = true;",
  "    saida.textContent = 'A gravar...';",
  "    try {",
  "      var corpo = {};",
  "      ['banco', 'titular', 'iban'].forEach(function (k) { if (f.elements[k]) corpo[k] = f.elements[k].value; });",
  "      var r = await fetch(f.dataset.caminho, { method: 'POST', credentials: 'same-origin',",
  "        headers: { 'content-type': 'application/json' }, body: JSON.stringify(corpo) });",
  "      var j = await r.json().catch(function () { return {}; });",
  "      if (r.ok && j.codigo) {",
  "        document.getElementById('codigo').textContent = 'CONTA ' + j.codigo;",
  "        document.getElementById('novo').hidden = false;",
  "        f.hidden = true;",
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

export function paginaDaConta(n: string, { actual, pedido }: EstadoDaConta): string {
  if (actual === "sem_conta") return moldura(n, "Conta bancária", `<p class="aviso">${TEXTOS.sem_conta}</p>`);
  const vale =
    actual === null
      ? '<p class="aviso">Ainda não escreveu a conta para onde o cliente transfere.</p>'
      : `<div class="cartao"><p>É para aqui que o cliente transfere:</p><p>${escapar(actual.banco)}<br>${escapar(actual.titular)}<br><strong>${escapar(porGrupos(actual.iban))}</strong></p></div>`;
  const espera =
    pedido === null
      ? ""
      : `<div class="cartao"><p class="aviso">Há uma mudança à espera, para a conta que acaba em ${escapar(pedido.iban.slice(-4))}. O código serve até ${escapar(DATA.format(pedido.prazo))}. Se não a pediu, cancele-a e fale com a KAMBÁ.</p><form class="conta" data-caminho="/painel/conta-bancaria/cancelar"><button type="submit">Cancelar a mudança</button> <span class="saida" role="status"></span></form></div>`;
  return moldura(
    n,
    "Conta bancária",
    `${vale}
${espera}
<h2>${actual === null ? "Escrever a conta" : "Mudar a conta"}</h2>
<div id="novo" class="cartao" hidden><p>Falta um passo. Escreva à loja, do seu WhatsApp, dentro de uma hora:</p><p><strong id="codigo"></strong></p><p>Só depois disso é que a conta muda. O código não volta a aparecer.</p></div>
<form class="conta cartao" data-caminho="/painel/conta-bancaria">
<label>Banco <input name="banco" maxlength="60" autocomplete="off" required></label>
<label>Titular da conta <input name="titular" maxlength="120" autocomplete="off" required></label>
<label>IBAN <input name="iban" maxlength="40" autocomplete="off" autocapitalize="characters" placeholder="AO06 ..." required></label>
<p>Confira cada algarismo: não sabemos se a conta existe, nem de quem é.</p>
<button type="submit">Continuar</button> <span class="saida" role="status"></span></form>
<p>Quem já recebeu a conta antiga numa mensagem pode ainda transferir para ela.</p>`,
    `<script nonce="${escapar(n)}">${GUIAO_DA_CONTA}</script>`,
  );
}

/** Monta as três rotas. */
export function rotasDaContaBancaria(app: Hono, contexto: ContextoDoPainel): void {
  const { opcoes, metricas, falhou, sessaoDe } = contexto;
  const porta = opcoes.contaBancaria;

  app.get("/painel/conta-bancaria", async (c) => {
    metricas.pedido("conta_bancaria");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("conta_bancaria", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    if (porta === undefined) {
      falhou("conta_bancaria", "nao_encontrado");
      return html(paginaNaoEncontrada(n), 404, n, sessao.renovar);
    }
    return html(paginaDaConta(n, await porta.ler(sessao.s.tenantId)), 200, n, sessao.renovar);
  });

  app.post("/painel/conta-bancaria", (c) =>
    gravar(c, "conta_bancaria_pedir", async (p, tenantId, corpo) => {
      const dados = lerDados(corpo);
      return typeof dados === "string" ? dados : p.pedir(tenantId, dados);
    }),
  );
  app.post("/painel/conta-bancaria/cancelar", (c) =>
    gravar(c, "conta_bancaria_cancelar", async (p, tenantId) => ((await p.cancelar(tenantId)) ? {} : "sem_pedido")),
  );

  // No fim, para a enumeração do gate 6 nomear as rotas por esta função (ver `redeDoPedido`).
  // Só JSON, que outro sítio não envia com o *cookie*, e a revogação lida outra vez antes de gravar.
  async function gravar(
    c: Context,
    rota: RotaDoPainel,
    trabalho: (p: ContaBancariaDoPainel, tenantId: string, corpo: Corpo) => Promise<{ readonly codigo?: string } | keyof typeof TEXTOS>,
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
    const r = await trabalho(porta, s.tenantId, corpo);
    if (typeof r !== "string") return json(r, 200, renovar);
    const mal = r === "banco" || r === "titular" || r === "iban";
    return recusar(mal ? 400 : 409, mal ? "invalido" : "conflito", { erro: r, texto: TEXTOS[r] }, renovar);
  }
}
