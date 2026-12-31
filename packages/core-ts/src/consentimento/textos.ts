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

/** A versão dos textos. Sobe com qualquer alteração aprovada. */
export const VERSAO_DOS_TEXTOS_DO_GATE = "4";

/**
 * O «Saber mais»: vai com os três botões do aviso.
 *
 * **Versão 3 (KAM-471, aprovada pelo fundador a 2026-12-24)**: «tratar dos seus pedidos», e não
 * «das suas encomendas». Só a palavra muda; a finalidade é a mesma.
 *
 * **Versão 4 (KAM-585), aprovada pelo fundador a 2026-12-31**, `(a confirmar por parecer)`: o
 * PARAR também cala os avisos dos pedidos, e só o lembrete do carrinho o dizia.
 */
export const TEXTO_DO_SABER_MAIS = [
  "Mais sobre como tratamos os seus dados na {loja}:",
  "",
  "• Quem responde é um assistente automático, um programa de inteligência artificial da plataforma KAMBÁ, em nome da loja. Pode pedir para falar com uma pessoa da loja a qualquer momento.",
  "• Usamos o seu número ou identificador do WhatsApp, as mensagens que nos envia e os dados dos seus pedidos e pagamentos, só para lhe responder e tratar dos seus pedidos.",
  "• Quem os vê: a {loja}, a KAMBÁ e os fornecedores técnicos do serviço, como o WhatsApp e o serviço de inteligência artificial, alguns fora de Angola.",
  "• Pode pedir para ver, corrigir ou apagar os seus dados, escrevendo-nos aqui. Para deixar de receber promoções e todas as mensagens do assistente, incluindo as dos seus pedidos, escreva PARAR.",
  "",
  "Toque em Continuar para seguir com o assistente, ou em Falar com a loja para ser atendido por uma pessoa.",
].join("\n");

/**
 * A confirmação do «PARAR»: sem botões, responde e não pergunta.
 *
 * **Versão 2 (KAM-343, decisão 4A do fundador de 2026-12-14)**, `(a confirmar por
 * parecer)`. A versão 1 prometia «respondemos como antes», e não era o que
 * acontece: o «PARAR» pausa a conversa, o assistente deixa de responder, e quem
 * volta a escrever recebe o aviso de pausa com «Continuar» e «Falar com a loja».
 * O texto diz isso.
 *
 * **Versão 4 (KAM-585), aprovada pelo fundador a 2026-12-31**, `(a confirmar por parecer)`: diz também que os avisos dos
 * pedidos deixam de chegar.
 */
export const TEXTO_DA_CONFIRMACAO_DO_PARAR =
  "Feito: a {loja} não lhe vai enviar promoções, e o assistente deixa de responder nesta conversa e de lhe enviar os avisos dos seus pedidos. Se voltar a escrever-nos, pode escolher continuar com o assistente ou falar com uma pessoa da loja.";

/** A mesma, com o assistente da loja parado por falta da mensalidade (KAM-605): escrever outra vez não teria resposta. */
export const TEXTO_DA_CONFIRMACAO_DO_PARAR_PARADA =
  "Feito: a {loja} não lhe vai enviar promoções, nem os avisos dos seus pedidos, e o assistente deixa de responder nesta conversa.";

/**
 * O aviso de pausa (KAM-343, decisão 6A do fundador de 2026-12-14), `(a confirmar por
 * parecer)`. Até aqui, quem escrevia numa conversa em `pausada` recebia o aviso de
 * consentimento sem uma palavra sobre a pausa. Vai com os três botões do aviso; com o
 * consentimento por dar (ou de um texto anterior), o texto do aviso vai a seguir, porque
 * o «Continuar» grava a prova desse texto.
 */
export const TEXTO_DO_AVISO_DE_PAUSA =
  "Esta conversa está em pausa: o assistente da {loja} não está a responder. Toque em Continuar para voltar a falar com o assistente, ou em Falar com a loja para ser atendido por uma pessoa.";
