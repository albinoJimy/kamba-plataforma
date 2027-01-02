/**
 * O que se pode decidir na página dos gestores, o texto que a pessoa assina, e o que ela lê depois (KAM-654 a KAM-656).
 *
 * Aqui não há base nem rede: usam-no a página, que prepara o texto, e o porteiro (`./porteiro.ts`), que o confere outra vez
 * sem confiar nela. A lista fechada que manda é a da `platform.gestao_decidir`.
 */

import { createHash } from "node:crypto";

import { DOCUMENTOS, type Documento, type Lista, PROVAS, type Prova } from "./textos.ts";

interface Regra {
  readonly listas: readonly Lista[];
  /** O máximo de letras do motivo, o da consola. */
  readonly maximo: number;
  /** O que acautela não espera por verificações: suspende-se também quem não atende. */
  readonly semVerificar?: true;
}

/** As respostas que se dão aqui. As duas pessoas impõe-nas a base. O que não está aqui fica na consola. */
export const DECIDE_SE_AQUI = {
  "soltar-numero": { listas: ["casos"], maximo: 120 },
  "manter-numero": { listas: ["casos"], maximo: 120 },
  visto: { listas: ["casos"], maximo: 120 },
  "suspender-loja": { listas: ["casos"], maximo: 120, semVerificar: true },
  "nao-suspender": { listas: ["casos"], maximo: 120 },
  "levantar-suspensao": { listas: ["casos"], maximo: 120 },
  "loja-entregou": { listas: ["casos"], maximo: 120 },
  "nao-entregou": { listas: ["casos"], maximo: 120 },
  libertar: { listas: ["retidos"], maximo: 300 },
  retomar: { listas: ["paradas"], maximo: 300 },
  recusar: { listas: ["retidos"], maximo: 300 },
  "anomalia-vista": { listas: ["anomalias"], maximo: 300 },
  "nao-limitar": { listas: ["limitacoes"], maximo: 120 },
  limitar: { listas: ["limitacoes"], maximo: 120 },
  "aprovar-nome": { listas: ["nomes"], maximo: 120 },
  "recusar-nome": { listas: ["nomes"], maximo: 120 },
  "repetir-loja": { listas: ["por-nascer"], maximo: 120 },
  "aprovar-mes": { listas: ["mensalidades"], maximo: 300 },
  "nao-encontrada": { listas: ["mensalidades"], maximo: 300 },
  avisado: { listas: ["mensalidades"], maximo: 300, semVerificar: true },
  "aprovar-caso": { listas: ["documentos"], maximo: 100 },
  "recusar-caso": { listas: ["documentos"], maximo: 100 },
  "pedir-documento": { listas: ["documentos"], maximo: 100 },
  /** Não decide nada: abre os documentos de um registo, uma vez, e fica escrito quem os viu (KAM-656). */
  "ver-documentos": { listas: ["documentos"], maximo: 100, semVerificar: true },
  parar: { listas: ["casos", "retidos", "anomalias"], maximo: 300, semVerificar: true },
} as const satisfies Record<string, Regra>;

/** As que pedem a cada pessoa o valor que viu, sem lho mostrar. */
export const PEDE_VALOR: readonly string[] = ["libertar", "aprovar-mes"];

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
  /** O valor que a pessoa viu entrar, e só nas de `PEDE_VALOR`. A base compara-o com o que a loja disse ter recebido, ou com o do mês. */
  readonly valor_visto_minor: number | null;
  /** Como provou de quem é o número, e só ao retomar. */
  readonly prova: string | null;
  /** O documento que se pede ao dono, e só ao pedir. */
  readonly documento: string | null;
  readonly motivo: string;
}

/** Uma só maneira de o escrever: o que se assina é este texto, letra por letra. */
export const textoDoPedido = (p: Pedido): string =>
  JSON.stringify({
    v: 3, numero: p.numero, pessoa: p.pessoa, lista: p.lista, caso: p.caso, vista: p.vista, loja: p.loja,
    valor_minor: p.valor_minor, moeda: p.moeda, resposta: p.resposta, verificado: p.verificado, valor_visto_minor: p.valor_visto_minor,
    prova: p.prova, documento: p.documento, motivo: p.motivo,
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
    && typeof p.verificado === "boolean" && (p.verificado || regra.semVerificar === true)
    && (PEDE_VALOR.includes(p.resposta) ? Number.isSafeInteger(p.valor_visto_minor) && Number(p.valor_visto_minor) > 0 : p.valor_visto_minor === null)
    && (p.resposta === "retomar" ? provaDe(String(p.prova)) !== undefined : p.prova === null)
    && (p.resposta === "pedir-documento" ? documentoDe(String(p.documento)) !== undefined : p.documento === null) && motivoServe(p.resposta, p.motivo);
  return serve ? p : null;
}

export const provaDe = (prova: string): Prova | undefined => (Object.hasOwn(PROVAS, prova) ? (prova as Prova) : undefined);
export const documentoDe = (tipo: string): Documento | undefined => (Object.hasOwn(DOCUMENTOS, tipo) ? (tipo as Documento) : undefined);

/** A chave de um documento que se abriu: sai da assinatura, e a base fez a mesma conta. Serve uma vez, em cinco minutos. */
export const chaveDoDocumento = (assinatura: string, documento: string): string =>
  createHash("sha256").update(Buffer.from(assinatura, "base64url")).update(documento).digest("base64url");

/** O valor que a pessoa escreveu, em cêntimos: «24 000», «24.000,50 Kz». O que se possa ler de duas maneiras não serve. */
export function valorEscrito(escrito: string): number | null {
  const limpo = escrito.replace(/[\s\u00a0\u202f]+/gu, " ").trim().replace(/ ?(?:kz|aoa)$/i, "");
  const lido = /^(\d{1,3}(?:[ .]\d{3})+|\d+)(?:,(\d{1,2}))?$/.exec(limpo);
  if (lido === null) return null;
  const minor = Number((lido[1] as string).replace(/[ .]/g, "") + (lido[2] ?? "").padEnd(2, "0"));
  return Number.isSafeInteger(minor) && minor > 0 ? minor : null;
}

/** As regras da consola: nem curto, nem comprido, nem com nove algarismos seguidos. E nada que não se veja. */
export function motivoServe(resposta: string, motivo: string): boolean {
  const letras = [...motivo].length;
  return motivo === motivo.trim() && letras >= 5 && letras <= (regraDe(resposta)?.maximo ?? 0)
    && !/(?:[0-9][ .-]*){9}/.test(motivo) && !/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}\p{Cs}]/u.test(motivo);
}

/** O que deu: `feito` já vale, `a_aplicar` chega à loja dentro de minutos, `nada` não mudou nada, `falta_outra` guardou a sua aprovação e
 * espera por outra pessoa, `repetida` pode ter ficado da primeira vez. */
export interface Desfecho {
  readonly como: "feito" | "a_aplicar" | "nada" | "falta_outra" | "repetida";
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
  pago: { como: "feito", texto: "O pedido ficou pago, e não se desfaz. O cliente e a loja são avisados." },
  falta_a_segunda_pessoa: { como: "feito", texto: "A KAMBÁ já libertou, e falta a segunda pessoa da loja. Diga ao dono que escreva à loja, para o pedido de confirmação sair. Não diga ao cliente que está pago." },
  falta_outra_pessoa: { como: "falta_outra", texto: "Ainda nada mudou: falta outra pessoa, com a chave dela, e a verificar por si. A sua aprovação não conta duas vezes." },
  valor_diferente: nada("O valor que escreveu não é o que a loja disse ter recebido. Confira outra vez. Se o cliente pagou em partes, conta só a entrada que falta confirmar, e não a soma. Se não for isso, fale com a loja antes de responder."),
  sem_confirmador: nada("Este pagamento já não se pode libertar, só recusar: quem o confirmou já não o pode fazer, ou o valor já não chega para o pedido."),
  suspenso: nada("As confirmações desta loja, ou de quem confirmou, estão paradas. Enquanto estiverem, só se pode recusar. Veja em «Confirmações paradas» porquê."),
  fora_do_prazo: nada("O pedido já fechou por prazo, e um valor destes pede duas pessoas da loja. Só se pode recusar. Se o dinheiro entrou, a loja devolve-o ou combina um pedido novo."),
  levantada: { como: "feito", texto: "Volta a poder confirmar-se, se nada mais estiver parado: veja em «Confirmações paradas». Diga ao dono que escreva «olá» à loja, para receber os pagamentos que esperam por ele." },
  nao_suspensa: nada("Estas confirmações já não estão paradas. Alguém já as retomou."),
  suspensao_a_levantar: { como: "a_aplicar", texto: `Dentro de minutos a loja volta a vender, se nada mais a parar. ${AVISE_O_DONO}` },
  entrega_aceite: { como: "feito", texto: "O valor deixou de contar no limite da loja. Ninguém avisa o cliente." },
  entrega_por_provar: { como: "feito", texto: "O valor conta até a loja devolver o dinheiro. Ninguém avisa o dono: diga-lhe que o devolva no painel, nessa encomenda." },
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
  documento_aberto: { como: "feito", texto: "Os documentos abriram-se." },
  documento_desconhecido: nada("Este registo já não tem documentos para abrir."),
  registo_aprovado: { como: "a_aplicar", texto: "Se não faltar mais nada no registo, o dono sabe-o por SMS dentro de minutos. A loja só segue com os contratos aceites." },
  registo_recusado: { como: "a_aplicar", texto: "Dentro de minutos o dono sabe-o por SMS e na página do registo, com um texto fixo." },
  registo_documento_pedido: { como: "a_aplicar", texto: "Dentro de minutos o dono recebe o pedido por SMS, e manda o documento na página do registo." },
  registo_ja_decidido: nada("Alguém já decidiu este registo."),
  registo_desconhecido: nada("Este registo já não está à espera."),
  registo_pede_outra_pessoa: nada("O dono recorreu de uma decisão em que participou. O recurso decide-o outra pessoa."),
  registo_sem_documento_a_pedir: nada("Neste registo não se pede um documento: ou é um recurso, ou a dúvida não é dos documentos."),
  registo_incompleto: nada("Falta pelo menos um dos quatro documentos. Peça-o, ou recuse."),
  mensalidade_paga: { como: "a_aplicar", texto: "Duas pessoas viram o dinheiro. Dentro de um minuto o mês fica pago. Se o assistente parou por causa deste mês, volta sozinho." },
  mensalidade_falta_outra: { como: "falta_outra", texto: "Ficou escrito que viu o dinheiro. Falta outra pessoa, com a chave dela, ver o mesmo no extracto. Se o assistente ainda não parou, não pára enquanto se espera." },
  mensalidade_mesma_pessoa: nada("Já tinha confirmado este mês, e não conta duas vezes. Falta outra pessoa."),
  mensalidade_ja_paga: nada("Este mês já está pago."),
  mensalidade_valor_nao_bate: nada("O valor que escreveu não é o deste mês. Confira outra vez o extracto. Se a loja transferiu outro valor, fale com ela: não se confirma uma parte."),
  mensalidade_desconhecida: nada("Este mês já não está por pagar."),
  mensalidade_nao_encontrada: { como: "feito", texto: "O dono lê-o na página da mensalidade. Se o assistente ainda não parou, o prazo volta a contar, e ele recebe o último aviso outra vez. Se já parou, continua parado." },
  mensalidade_sem_declaracao: nada("O dono não disse que transferiu este mês, ou alguém já lhe respondeu."),
  mensalidade_ja_vista: nada("Já houve quem visse este dinheiro no extracto. Falem um com o outro antes de responder ao dono."),
  mensalidade_avisado: { como: "feito", texto: "Ficou escrito que o dono sabe. Se era sobre um mês por pagar, os dias até ao passo seguinte contam-se de agora." },
  mensalidade_aviso_desconhecido: nada("Já não há nenhum aviso por dar a este dono."),
  loja_a_repetir: { como: "a_aplicar", texto: "Dentro de minutos o passo que parou volta a tentar-se três vezes. Se parar outra vez, volta a esta lista." },
  loja_por_nascer_ja_decidida: nada("Isto já foi decidido, ou a loja já seguiu."),
  loja_por_nascer_desconhecida: nada("Esta loja já não está parada."),
};
/** Um desfecho que esta página não conhece não se disfarça de sucesso. */
export const desfechoDe = (codigo: string): Desfecho =>
  Object.hasOwn(DESFECHOS, codigo) ? (DESFECHOS[codigo] as Desfecho) : nada(`Esta página não conhece a resposta do sistema (${codigo}). Veja na lista como ficou o caso, e avise quem trata do servidor.`);
