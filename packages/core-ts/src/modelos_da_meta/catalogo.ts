/**
 * As mensagens-modelo que a KAMBÁ cria na conta da Meta de cada loja (KAM-550).
 *
 * **Só entra aqui um texto que o fundador aprovou como mensagem-modelo.** Hoje é um: o `retomar_conversa` do KAM-353. Os
 * avisos do pedido (`order_paid`, `order_expired` e os outros nomes do `handlers.py` do AGR) têm textos para dentro das
 * 24 horas, e nenhum está aprovado como mensagem-modelo. Fora das 24 horas continuam por sair até lá.
 *
 * O texto é o do registo (`canon/textos-ao-cliente.yaml`), e o `lint_cliente` compara os dois.
 *
 * **Mudar um texto é criar um nome novo.** Com o mesmo nome, as contas onde a mensagem já existe ficavam com o texto
 * velho, e a conferência bloqueia-a por não ser o aprovado.
 */

import { createHash } from "node:crypto";

export interface ModeloDaMeta {
  readonly nome: string;
  readonly idioma: string;
  readonly corpo: string;
  /** Botões de resposta rápida, pela ordem. */
  readonly botoes: readonly string[];
}

/** Aprovado pelo fundador a 2026-12-15 (KAM-353, D4). O botão responde com o *payload* `continuar`. */
export const TEXTO_DO_TEMPLATE_DE_RETOMA =
  "Recebemos a sua mensagem e ainda não lhe conseguimos responder. Toque em Continuar para retomarmos a conversa.";

/** Todas `utility`: é a única categoria que o Piloto envia. */
export const MODELOS_DA_META: readonly ModeloDaMeta[] = [
  { nome: "retomar_conversa", idioma: "pt_PT", corpo: TEXTO_DO_TEMPLATE_DE_RETOMA, botoes: ["Continuar"] },
];

/** Os `components` do pedido à Graph. */
export function componentesDe(m: ModeloDaMeta): readonly Readonly<Record<string, unknown>>[] {
  return [
    { type: "BODY", text: m.corpo },
    ...(m.botoes.length === 0 ? [] : [{ type: "BUTTONS", buttons: m.botoes.map((text) => ({ type: "QUICK_REPLY", text })) }]),
  ];
}

const texto = (v: unknown): string => (typeof v === "string" ? v.normalize("NFC").trim() : "");

/**
 * O resumo do que o cliente vê: cada parte, o texto dela e os botões. Um cabeçalho ou um rodapé que não pedimos muda-o.
 * `null` se não houver partes para resumir.
 */
export function resumoDosComponentes(componentes: unknown): string | null {
  if (!Array.isArray(componentes) || componentes.length === 0) return null;
  const partes = componentes.map((c: Readonly<Record<string, unknown>> | null) => [
    texto(c?.["type"]).toUpperCase(),
    texto(c?.["text"]),
    (Array.isArray(c?.["buttons"]) ? c["buttons"] : []).map((b: Readonly<Record<string, unknown>> | null) => [
      texto(b?.["type"]).toUpperCase(),
      texto(b?.["text"]),
    ]),
  ]);
  partes.sort((a, b) => (String(a[0]) < String(b[0]) ? -1 : 1));
  return createHash("sha256").update(JSON.stringify(partes)).digest("hex");
}

export function resumoDe(m: ModeloDaMeta): string {
  return resumoDosComponentes(componentesDe(m)) as string;
}
