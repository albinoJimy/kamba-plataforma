/**
 * O que o HND diz ao cliente de uma loja com o assistente parado por falta da mensalidade (KAM-605).
 *
 * Os textos de sempre acabam em «é só escrever» e em «o assistente volta a responder-lhe», e nessa loja o assistente
 * não responde (KAM-534). Troca-se o texto ao enviar, com a loja lida nesse momento: um aviso que ficou na fila antes
 * de a loja parar sai certo. Os botões caem todos, porque prometem uma resposta. *Proposta*, os cinco.
 */

import { paragemLigada } from "@kamba/core-ts/pagamentos";
import { SQL_ASSISTENTE_PARADO } from "@kamba/core-ts/chr";

interface Bd {
  query(sql: string, valores: readonly unknown[]): Promise<{ readonly rows: readonly Record<string, unknown>[] }>;
}

export const TEXTOS_DA_LOJA_PARADA = {
  fim: "O seu atendimento com o colega terminou.",
  alternativas: "Ainda não houve resposta de um colega. Pode ligar para a loja, escrever um e-mail, ou passar por lá.",
  semPassagem: "Não conseguimos passar a sua conversa a uma pessoa da loja. Pode ligar para a loja, ou passar por lá.",
  falhou: "Desculpe, não consegui responder à sua mensagem por uma falha técnica. Pode ligar para a loja, ou passar por lá.",
  abuso: "Vou fazer uma pausa nesta conversa.",
  porConfigurar: 
    "Não consigo passar a conversa a um colega agora, e não sei quando será possível. O seu pedido fica guardado. Pode também ligar para a loja, ou passar por lá.",
};

export async function lojaParada(bd: Bd, tenantId: string, ambiente: NodeJS.ProcessEnv = process.env): Promise<boolean> {
  if (!paragemLigada(ambiente)) return false;
  return (await bd.query(SQL_ASSISTENTE_PARADO, [tenantId])).rows[0]?.["parado"] === true;
}
