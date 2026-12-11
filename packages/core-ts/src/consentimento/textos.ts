/**
 * Os dois textos próprios do `ConsentGate` (KAM-333, critério 7): o do «Saber
 * mais» e a confirmação do «PARAR». Até aqui as duas mensagens reenviavam o
 * aviso vigente (dívida 78).
 *
 * **Aprovados pelo fundador a 2026-12-10 (KAM-333, decisão 2, opção A)**, como
 * estão. Ficam no código, versionados, e não em `consent_texts`: não são o
 * texto do consentimento, e a prova continua a guardar o aviso vigente que o
 * contacto aceitou ou recusou. A leitura jurídica do conteúdo fica
 * `(a confirmar por parecer)`. Uma alteração destes textos é uma alteração
 * aprovada pelo fundador, e muda a versão abaixo.
 *
 * O `{loja}` é o `MARCADOR_DA_LOJA` do `prova.ts`, preenchido pelo `preencher`.
 */

/** A versão dos dois textos. Sobe com qualquer alteração aprovada. */
export const VERSAO_DOS_TEXTOS_DO_GATE = "1";

/** O «Saber mais»: vai com os três botões do aviso. */
export const TEXTO_DO_SABER_MAIS = [
  "Mais sobre como tratamos os seus dados na {loja}:",
  "",
  "• Quem responde é um assistente automático, um programa de inteligência artificial da plataforma KAMBÁ, em nome da loja. Pode pedir para falar com uma pessoa da loja a qualquer momento.",
  "• Usamos o seu número ou identificador do WhatsApp, as mensagens que nos envia e os dados dos seus pedidos e pagamentos, só para lhe responder e tratar das suas encomendas.",
  "• Quem os vê: a {loja}, a KAMBÁ e os fornecedores técnicos do serviço, como o WhatsApp e o serviço de inteligência artificial, alguns fora de Angola.",
  "• Pode pedir para ver, corrigir ou apagar os seus dados, escrevendo-nos aqui. Para não receber promoções, escreva PARAR.",
  "",
  "Toque em Continuar para seguir com o assistente, ou em Falar com a loja para ser atendido por uma pessoa.",
].join("\n");

/** A confirmação do «PARAR»: sem botões, responde e não pergunta. */
export const TEXTO_DA_CONFIRMACAO_DO_PARAR =
  "Feito: a {loja} não lhe vai enviar promoções. Se voltar a escrever-nos, respondemos como antes.";
