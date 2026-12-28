/**
 * Onde procurar um SMS nosso que não se vê (KAM-559).
 *
 * A 2026-12-26 dois códigos verdadeiros chegaram ao telefone marcados como spam. Quem marca é a aplicação de
 * mensagens, e nem nós nem o fornecedor a desligamos: por isso diz-se junto de cada campo do código.
 *
 * O remetente é o da Kassala (`packages/core-ts/src/sms/kassala.ts`). «KAMBA» está CONFIRMADO num telefone; que na
 * Africell sai «SUDOMAKE» é o que diz a documentação dela (INDÍCIO). Se o fornecedor mudar, muda esta frase.
 */
export const PROCURAR_O_SMS =
  "<p>O nosso SMS vem de «KAMBA». Na rede Africell pode vir de «SUDOMAKE», e o texto diz «KAMBA». " +
  "Se não o vir, procure também na pasta de spam da aplicação de mensagens.</p>";
