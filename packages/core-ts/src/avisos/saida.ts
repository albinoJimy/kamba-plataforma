/** As duas mensagens a quem encerra a loja (KAM-098): a ligação que confirma o pedido, e o certificado no fim. *Propostas*. */

import type { Mensagem } from "./email.ts";

/** A página do painel. A chave vai depois do `#`, que o navegador não manda ao servidor e não fica em nenhum registo. */
export const PAGINA_DA_SAIDA = "/painel/encerramento";

/** Uma origem `https`, sem caminho. Uma ligação em claro dava a chave a quem estivesse na mesma rede. */
const ORIGEM = /^https:\/\/[^\s/?#]+$/;

export class OrigemDaSaidaEmFaltaError extends Error {
  override readonly name = "OrigemDaSaidaEmFaltaError";
}

export function mensagemDaLigacao(origem: string, token: string, validadeMin: number): Mensagem {
  if (!ORIGEM.test(origem)) throw new OrigemDaSaidaEmFaltaError("a ligacao do encerramento precisa da origem publica em https");
  return {
    assunto: "Confirme que quer encerrar a sua loja",
    texto: `Pediram para encerrar a sua loja na KAMBÁ.

Se foi o dono, abra este endereço no navegador onde tem o painel aberto. Lá, escreva também o código que recebeu por SMS:

${origem}${PAGINA_DA_SAIDA}#${token}

É válido durante ${validadeMin} minutos e serve uma vez. Nada se encerra sem os dois.

Se não pediu isto, alguém pode ter entrado no seu painel. Não abra o endereço, não dê o código a ninguém e fale com a KAMBÁ.`,
  };
}

export function mensagemDoCertificado(documento: Readonly<Record<string, unknown>>): Mensagem {
  return {
    assunto: "A sua loja na KAMBÁ foi encerrada",
    texto: `Os dados da sua loja foram apagados, menos os que temos de guardar.

O ficheiro em anexo é o certificado. Diz o que se apagou, o que ficou e porquê, e até quando uma cópia de segurança ainda pode ter os dados.

Guarde-o. Este é o último email que recebe sobre esta loja: a seguir apagamos também o seu endereço.`,
    anexo: { nome: "certificado-kamba.json", corpo: JSON.stringify(documento, null, 2) },
  };
}
