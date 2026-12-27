/**
 * O que o cliente lê quando pede uma pessoa e a loja não tem o atendimento configurado (KAM-447).
 *
 * À parte do `MSG_DEGRADADO`, que promete uma resposta da loja «assim que puder»: sem a conta ou sem
 * os segredos dela, ninguém recebe o pedido até alguém o configurar. A passagem fica na fila e abre-se
 * quando isso acontecer; até lá a conversa está em `pausada`, e o cliente que escreve volta ao
 * assistente (KAM-333, decisão 2A), que cancela a passagem.
 *
 * Num ficheiro sem dependências porque a entrada e o anfitrião do HND são dois processos. Registado
 * em `canon/textos-ao-cliente.yaml`; não é uma constante `MSG_*`, que o *hook* da E8 recusa.
 */

import type { BotaoDoAviso } from "@kamba/core-ts/consentimento";

export const TEXTOS_POR_CONFIGURAR = {
  aoCliente:
    "Não consigo passar a conversa a um colega agora, e não sei quando será possível. O seu pedido fica guardado. Se preferir não esperar, escreva-me o que precisa e eu ajudo no que puder.",
  /**
   * O do «Falar com a loja» do aviso de consentimento. Quem ainda não aceitou não é atendido a escrever:
   * recebia este texto outra vez a cada mensagem. O caminho é o botão.
   */
  noConsentimento:
    "Não consigo passar a conversa a um colega agora, e não sei quando será possível. O seu pedido fica guardado. Se preferir não esperar, toque em «Continuar» e eu ajudo no que puder.",
};

/** Só o «Continuar»: «Falar com a loja» voltava a dar o mesmo aviso. */
export const BOTOES_POR_CONFIGURAR: readonly BotaoDoAviso[] = ["continuar"];
