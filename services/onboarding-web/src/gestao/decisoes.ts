/**
 * O que se pode decidir na página dos gestores, o texto que a pessoa assina, e o que ela lê depois (KAM-654).
 *
 * Aqui não há base nem rede: usam-no a página, que prepara o texto, e o porteiro (`./porteiro.ts`), que o confere outra vez
 * sem confiar nela. A lista fechada que manda é a da `platform.gestao_decidir`.
 */

import { createHash } from "node:crypto";

import type { Lista } from "./textos.ts";

interface Regra {
  readonly listas: readonly Lista[];
  /** O máximo de letras do motivo, o da consola. */
  readonly maximo: number;
  /** O que acautela não espera por verificações: suspende-se também quem não atende. */
  readonly semVerificar?: true;
}

/** As respostas que se dão aqui. As outras levam duas pessoas ou não se desfazem, e ficam na consola. */
export const DECIDE_SE_AQUI = {
  "soltar-numero": { listas: ["casos"], maximo: 120 },
  "manter-numero": { listas: ["casos"], maximo: 120 },
  visto: { listas: ["casos"], maximo: 120 },
  "suspender-loja": { listas: ["casos"], maximo: 120, semVerificar: true },
  "nao-suspender": { listas: ["casos"], maximo: 120 },
  recusar: { listas: ["retidos"], maximo: 300 },
  "anomalia-vista": { listas: ["anomalias"], maximo: 300 },
  "nao-limitar": { listas: ["limitacoes"], maximo: 120 },
  limitar: { listas: ["limitacoes"], maximo: 120 },
  "aprovar-nome": { listas: ["nomes"], maximo: 120 },
  "recusar-nome": { listas: ["nomes"], maximo: 120 },
  "repetir-loja": { listas: ["por-nascer"], maximo: 120 },
  parar: { listas: ["casos", "retidos", "anomalias"], maximo: 300, semVerificar: true },
} as const satisfies Record<string, Regra>;

export const regraDe = (resposta: string): Regra | undefined =>
  Object.hasOwn(DECIDE_SE_AQUI, resposta) ? DECIDE_SE_AQUI[resposta as keyof typeof DECIDE_SE_AQUI] : undefined;

/** O que a pessoa assina. `vista` é o resumo do que ela leu no caso: se ele mudar, a base recusa. */
export interface Pedido {
  readonly numero: string;
  readonly pessoa: string;
  readonly lista: string;
  readonly caso: string;
  readonly vista: string;
  readonly loja: string;
  readonly valor_minor: number | null;
  readonly moeda: string | null;
  readonly resposta: string;
  readonly verificado: boolean;
  readonly motivo: string;
}

/** Uma só maneira de o escrever: o que se assina é este texto, letra por letra. */
export const textoDoPedido = (p: Pedido): string =>
  JSON.stringify({
    v: 1, numero: p.numero, pessoa: p.pessoa, lista: p.lista, caso: p.caso, vista: p.vista, loja: p.loja,
    valor_minor: p.valor_minor, moeda: p.moeda, resposta: p.resposta, verificado: p.verificado, motivo: p.motivo,
  });

/** O desafio que a chave assina. */
export const desafioDo = (texto: string): string => createHash("sha256").update(texto).digest("base64url");

const ID = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;

/** O pedido de um texto, ou `null` se não for um que esta página escreva: chave a mais, outra ordem ou uma resposta da consola. */
export function lerPedido(texto: string): Pedido | null {
  let p: Pedido;
  try {
    p = JSON.parse(texto) as Pedido;
    if (textoDoPedido(p) !== texto) return null;
  } catch {
    return null;
  }
  const regra = regraDe(String(p.resposta));
  const serve =
    regra !== undefined && regra.listas.includes(p.lista as Lista) && [p.numero, p.pessoa, p.motivo].every((x) => typeof x === "string")
    && [p.caso, p.loja].every((x) => ID.test(x)) && /^[0-9a-f]{64}$/.test(p.vista)
    && (p.valor_minor === null || Number.isSafeInteger(p.valor_minor)) && (p.moeda === null || /^[A-Z]{3}$/.test(p.moeda))
    && typeof p.verificado === "boolean" && (p.verificado || regra.semVerificar === true) && motivoServe(p.resposta, p.motivo);
  return serve ? p : null;
}

/** As regras da consola: nem curto, nem comprido, nem com nove algarismos seguidos. E nada que não se veja. */
export function motivoServe(resposta: string, motivo: string): boolean {
  const letras = [...motivo].length;
  return motivo === motivo.trim() && letras >= 5 && letras <= (regraDe(resposta)?.maximo ?? 0)
    && !/(?:[0-9][ .-]*){9}/.test(motivo) && !/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}\p{Cs}]/u.test(motivo);
}

/** O que deu: `feito` já vale, `a_aplicar` chega à loja dentro de minutos, `nada` não mudou nada, `repetida` pode ter ficado da primeira vez. */
export interface Desfecho {
  readonly como: "feito" | "a_aplicar" | "nada" | "repetida";
  readonly texto: string;
}

const AVISE_O_DONO = "O aviso ao dono pode não sair: diga-lho também.";
const nada = (texto: string): Desfecho => ({ como: "nada", texto });

/** As chaves são as que a base devolve. O `test_uma_pessoa_assina_na_pagina.py` falha se faltar aqui uma. */
export const DESFECHOS: Readonly<Record<string, Desfecho>> = {
  numero_solto: { como: "feito", texto: "O número errado ficou desligado, e o dono pode ligar o certo. Diga-lho. Um teste já feito com o número errado repete-se com o certo." },
  numero_mantido_preso: { como: "feito", texto: "O número continua preso, e o caso fica na lista para se soltar quando se resolver. Ninguém avisa o dono: diga-lho." },
  numero_fora_do_passo: nada("Este registo não está num passo em que se ligue um número. Passe o caso a quem trata do servidor."),
  caso_visto: { como: "feito", texto: "O caso saiu da lista. A loja fica como estava, e o dono pode repetir o teste." },
  loja_a_suspender: { como: "a_aplicar", texto: `Dentro de minutos os clientes deixam de poder comprar. Só outra pessoa levanta a suspensão. ${AVISE_O_DONO}` },
  conta_aceite: { como: "feito", texto: "A loja fica como está. Outra mudança da conta ou do NIF abre outro caso." },
  caso_ja_respondido: nada("Alguém já respondeu a este caso."),
  caso_de_outra_especie: nada("Este caso já não se responde assim. Abra-o outra vez."),
  caso_da_mesma_pessoa: nada("Foi você que suspendeu esta loja. Quem decide isto é outra pessoa."),
  caso_desconhecido: nada("Este caso já não existe."),
  caso_fora_da_lista: nada("Este caso já não está à espera. Alguém pode ter-lhe respondido."),
  caso_mudou: nada("O caso mudou depois de o ver. Abra-o outra vez e leia o que mudou antes de responder."),
  assinatura_repetida: { como: "repetida", texto: "Não conta duas vezes, e valeu o que deu da primeira. Veja como ficou o caso." },
  recusado: { como: "feito", texto: "O pedido volta a esperar pagamento. O dono só sabe quando escrever à loja, e o cliente só se a conversa dele ainda estiver aberta." },
  recusado_expirada: { como: "feito", texto: "O pedido já tinha fechado por prazo, e fica fechado. Ninguém avisa o cliente." },
  nao_retido: nada("Este pagamento já não está retido. Alguém já o decidiu."),
  loja_suspensa: { como: "feito", texto: "Ninguém confirma pagamentos nesta loja até duas pessoas retomarem. Os que estão abertos ficam por confirmar, e não expiram. Se alguém estava a registar a segunda pessoa da loja, esse registo cancelou-se." },
  ja_suspensa: nada("As confirmações desta loja já estavam paradas. Veja em «Confirmações paradas» quem as parou."),
  aprovacao_anulada: { como: "feito", texto: "As confirmações já estavam paradas, e continuam. A primeira aprovação para as retomar deixou de contar: voltam a ser precisas duas pessoas." },
  loja_desconhecida: nada("Esta loja já não existe."),
  nome_aprovado: { como: "a_aplicar", texto: `Dentro de minutos o dono já pode pôr o produto à venda. Não vai sozinho. ${AVISE_O_DONO}` },
  nome_recusado: { como: "a_aplicar", texto: `O produto continua fora da venda. ${AVISE_O_DONO}` },
  nome_ja_decidido: nada("Este nome já foi decidido."),
  nome_mudou: nada("O dono mudou o nome ou o produto entretanto. Se o nome novo também levantar dúvidas, aparece na lista."),
  nome_desconhecido: nada("Este nome já não está à espera."),
  limitacao_levantada: { como: "a_aplicar", texto: `Dentro de minutos a loja volta a poder pôr produtos à venda, e recomeça do zero. ${AVISE_O_DONO}` },
  limitacao_mantida: { como: "feito", texto: `A loja continua limitada, e não tem outro recurso. ${AVISE_O_DONO}` },
  limitacao_dispensada: { como: "feito", texto: "A loja fica como está. Estas vendas não voltam a abrir caso." },
  limitacao_decidida: { como: "a_aplicar", texto: `Dentro de minutos a loja deixa de poder pôr produtos novos à venda. ${AVISE_O_DONO}` },
  limitacao_ja_decidida: nada("Isto já foi decidido, ou passou a outra pessoa."),
  limitacao_da_mesma_pessoa: nada("Foi você que limitou esta loja. O recurso decide-o outra pessoa."),
  limitacao_desconhecida: nada("Isto já não está à espera."),
  anomalia_vista: { como: "feito", texto: "Ficou registado que a viu. O pagamento e a loja ficam como estavam." },
  anomalia_ja_vista: nada("Outra pessoa já disse que a viu."),
  anomalia_desconhecida: nada("Isto já não está à espera."),
  loja_a_repetir: { como: "a_aplicar", texto: "Dentro de minutos o passo que parou volta a tentar-se três vezes. Se parar outra vez, volta a esta lista." },
  loja_por_nascer_ja_decidida: nada("Isto já foi decidido, ou a loja já seguiu."),
  loja_por_nascer_desconhecida: nada("Esta loja já não está parada."),
};
/** Um desfecho que esta página não conhece não se disfarça de sucesso. */
export const desfechoDe = (codigo: string): Desfecho =>
  Object.hasOwn(DESFECHOS, codigo) ? (DESFECHOS[codigo] as Desfecho) : nada(`Esta página não conhece a resposta do sistema (${codigo}). Veja na lista como ficou o caso, e avise quem trata do servidor.`);
