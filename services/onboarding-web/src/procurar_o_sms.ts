import { TTL_MINUTOS } from "@kamba/core-ts/inscricao";

/** Quanto dura um código de entrada, lido da constante que o faz expirar (KAM-511). */
export const VALIDADE_DO_CODIGO = `O código vale ${String(TTL_MINUTOS)} minutos.`;

/**
 * Onde procurar um SMS nosso que não se vê, ou que chega sem sinal (KAM-559, KAM-573).
 *
 * A 2026-12-26 dois códigos verdadeiros chegaram ao telefone marcados como spam. Quem marca é a aplicação de
 * mensagens, e nem nós nem o fornecedor a desligamos: por isso diz-se junto de cada campo do código.
 *
 * O remetente é o da Kassala (`packages/core-ts/src/sms/kassala.ts`). «KAMBA» está CONFIRMADO num telefone; que na
 * Africell sai «SUDOMAKE» é o que diz a documentação dela (INDÍCIO). Se o fornecedor mudar, muda esta frase.
 */
export const PROCURAR_O_SMS =
  "<p>O nosso SMS vem de «KAMBA». Na rede Africell pode vir de «SUDOMAKE», e o texto diz «KAMBA». " +
  "O SMS pode chegar sem o telefone tocar, e pode vir marcado como spam. " +
  "Se não o vir, abra a aplicação de mensagens e procure-o, também na pasta de spam.</p>";
