/**
 * As mensagens-modelo que a KAMBÁ cria na conta da Meta de cada loja (KAM-550).
 *
 * **Só entra aqui um texto que o fundador aprovou como mensagem-modelo.** São o `retomar_conversa` do KAM-353 e os treze
 * avisos do pedido fora das 24 horas (KAM-553). **Aprovar o texto não é pedi-lo à Meta**: os treze têm o interruptor
 * deles, a `KAMBA_TEMPLATES_DOS_AVISOS`, à parte da `KAMBA_TEMPLATES_DA_LOJA`.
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
  /** Um exemplo de cada valor do corpo, pela ordem. A Meta exige-os, e o cliente nunca os vê. */
  readonly exemplos?: readonly string[];
}

/** Aprovado pelo fundador a 2026-12-15 (KAM-353, D4). O botão responde com o *payload* `continuar`. */
export const TEXTO_DO_TEMPLATE_DE_RETOMA =
  "Recebemos a sua mensagem e ainda não lhe conseguimos responder. Toque em Continuar para retomarmos a conversa.";

/** Todas `utility`: é a única categoria que o Piloto envia. */
export const MODELOS_DA_META: readonly ModeloDaMeta[] = [
  { nome: "retomar_conversa", idioma: "pt_PT", corpo: TEXTO_DO_TEMPLATE_DE_RETOMA, botoes: ["Continuar"] },
];

/**
 * Os avisos do pedido fora das 24 horas, aprovados pelo fundador a 2026-12-28 (KAM-553). O AGR escolhe a mensagem e lê os
 * valores no COM (`eventos/fora_da_janela.py`). O primeiro valor é sempre o número do pedido.
 */
export const TEXTOS_DOS_AVISOS = {
  order_paid:
    "O pagamento do pedido {{1}} está confirmado, e não tem mais nada a pagar.",
  payment_reference_issued:
    "Já pode pagar o pedido {{1}}. O valor é {{2}}, e o prazo termina em {{3}}. Toque no botão para ver como se paga.",
  payment_not_completed:
    "O pagamento do pedido {{1}} ainda não ficou concluído. Toque no botão até {{2}} para ver o que falta fazer. Se já pagou tudo, não pague outra vez: fale com um colega da loja.",
  order_prazo_prolongado:
    "A loja deu-lhe mais tempo para pagar o pedido {{1}}. O novo prazo termina em {{2}}, e não precisa de fazer outro pedido.",
  order_expired:
    "O prazo para pagar terminou, e os artigos deixaram de estar reservados. Pedido: {{1}}. Se já pagou, mesmo só uma parte, não pague outra vez: fale com um colega da loja.",
  order_cancelled:
    "A loja não avançou com o pedido {{1}}, e ele ficou cancelado. Se já o pagou, fale com um colega da loja.",
  order_cancelamento_aceite:
    "A loja aceitou cancelar o pedido {{1}}. Se ainda não recebeu o dinheiro de volta, fale com um colega da loja.",
  order_cancelamento_recusado:
    "A loja não aceitou cancelar o pedido {{1}}, e o pedido mantém-se. Se não concorda, fale com um colega da loja.",
  order_artigo_em_falta:
    "Ao preparar o pedido {{1}}, a loja viu que falta uma parte do que pediu. Toque no botão para ver o que falta.",
  order_correccao_proposta:
    "A loja propõe uma mudança no pedido {{1}}, e a mudança só se faz se a aceitar. O prazo para pagar continua a contar. Toque no botão para a ver.",
  order_pronta_para_levantar:
    "O pedido {{1}} está pronto para levantar. Se ainda falta pagar em numerário, leve o dinheiro. Toque no botão para ver os detalhes.",
  order_em_transito:
    "O pedido {{1}} saiu para entrega. Se ainda falta pagar em numerário, tenha o dinheiro pronto.",
  order_entrega_falhada:
    "A loja não conseguiu entregar o pedido {{1}}. Toque no botão para ver o que pode fazer.",
} as const;

export type NomeDoAviso = keyof typeof TEXTOS_DOS_AVISOS;

/** A mensagem de um aviso: um só botão, e o que ele responde quando o cliente toca. */
export interface ModeloDeAviso extends ModeloDaMeta {
  readonly nome: NomeDoAviso;
  readonly exemplos: readonly string[];
  readonly payload: (numero: string) => string;
}

/** O que o cliente lê no botão, e o toque que o assistente já conhece. A entrada só aceita estes (`PAYLOAD_DE_UM_AVISO`). */
const VER = { titulo: "Ver o pedido", payload: (numero: string) => `enc:${numero}` };
const PAGAR = { titulo: "Pagar o pedido", payload: (numero: string) => `pagar:${numero}` };
/**
 * O do colega não leva número: a mensagem dos expirados pode dizer vários. A nota da passagem mostra os pedidos abertos do
 * cliente, ou o último fechado, e por isso pode não dizer o do aviso.
 */
const COLEGA = { titulo: "Falar com um colega", payload: () => "falar_com_humano" };

const aviso = (nome: NomeDoAviso, botao: typeof VER, exemplos: readonly string[]): ModeloDeAviso => ({
  nome, idioma: "pt_PT", corpo: TEXTOS_DOS_AVISOS[nome], botoes: [botao.titulo], exemplos, payload: botao.payload,
});

export const MODELOS_DOS_AVISOS: readonly ModeloDeAviso[] = [
  aviso("order_paid", VER, ["7K2M9QXR"]),
  aviso("payment_reference_issued", PAGAR, ["7K2M9QXR", "12 500 Kz", "30/12/2026 às 18h00"]),
  aviso("payment_not_completed", VER, ["7K2M9QXR", "30/12/2026 às 18h00"]),
  aviso("order_prazo_prolongado", PAGAR, ["7K2M9QXR", "30/12/2026 às 18h00"]),
  aviso("order_expired", COLEGA, ["7K2M9QXR"]),
  aviso("order_cancelled", COLEGA, ["7K2M9QXR"]),
  aviso("order_cancelamento_aceite", COLEGA, ["7K2M9QXR"]),
  aviso("order_cancelamento_recusado", COLEGA, ["7K2M9QXR"]),
  aviso("order_artigo_em_falta", VER, ["7K2M9QXR"]),
  aviso("order_correccao_proposta", VER, ["7K2M9QXR"]),
  aviso("order_pronta_para_levantar", VER, ["7K2M9QXR"]),
  aviso("order_em_transito", VER, ["7K2M9QXR"]),
  aviso("order_entrega_falhada", VER, ["7K2M9QXR"]),
];

export function modeloDoAviso(nome: string): ModeloDeAviso | undefined {
  return MODELOS_DOS_AVISOS.find((m) => m.nome === nome);
}

/** O que se pede e se confere em cada loja. Os treze só com o interruptor deles, que o `onboarding-lote` lê. */
export function modelosDaLoja(comAvisos: boolean): readonly ModeloDaMeta[] {
  return comAvisos ? [...MODELOS_DA_META, ...MODELOS_DOS_AVISOS] : MODELOS_DA_META;
}

/** Os `components` do pedido à Graph. */
export function componentesDe(m: ModeloDaMeta): readonly Readonly<Record<string, unknown>>[] {
  return [
    // A forma do exemplo é a da documentação da Meta: uma lista com uma linha de valores.
    { type: "BODY", text: m.corpo, ...(m.exemplos === undefined ? {} : { example: { body_text: [m.exemplos] } }) },
    ...(m.botoes.length === 0 ? [] : [{ type: "BUTTONS", buttons: m.botoes.map((text) => ({ type: "QUICK_REPLY", text })) }]),
  ];
}

const texto = (v: unknown): string => (typeof v === "string" ? v.normalize("NFC").trim() : "");

/**
 * O resumo do que o cliente vê: cada parte, o texto dela e os botões. O exemplo dos valores fica de fora, que ele não vê.
 * Um cabeçalho ou um rodapé que não pedimos muda-o.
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
