/**
 * De um destino escrito para uma zona da loja, por regras e sem modelo (KAM-396).
 *
 * ```text
 * «Kilamba»                  -> a zona Kilamba, pelo nome
 * «Zango 3, Viana»           -> a zona que cobre o Zango 3
 * «Viana»                    -> duas zonas em Viana: devolve as duas
 * «perto do Kilamba»         -> nenhuma: perto não é lá
 * «Kilamba Kiaxi»            -> nunca o Kilamba: compara-se o nome inteiro
 * «na estrada para o Kilamba», «não é no Kilamba» -> nenhuma
 * ```
 *
 * **Na dúvida devolve «nenhuma» ou «várias», e nunca escolhe.** Um engano aqui
 * cobra a taxa errada; uma pergunta a mais custa um toque na lista.
 *
 * O texto é do cliente e pode ser uma morada: esta função não o guarda, não o
 * devolve e não o regista.
 */

import type { ZonaDeEntrega } from "./zonas.ts";

/** Por onde casou. O `municipio` sozinho é a prova mais fraca, e quem chama pode pedir o bairro. */
export type CasouPor = "nome" | "bairro" | "municipio";

export type ResultadoDoDestino =
  | { readonly resultado: "uma"; readonly zona: ZonaDeEntrega; readonly por: CasouPor }
  | { readonly resultado: "varias"; readonly zonas: readonly ZonaDeEntrega[] }
  | { readonly resultado: "nenhuma" };

/** O destino mais comprido que se lê. Uma morada com referência cabe. */
export const DESTINO_MAXIMO = 300;

/** Daqui para a frente fala-se de um sítio ao lado, e não do destino. */
const AO_LADO =
  /(?:^| )(?:perto|proximo|ao lado|ao pe|junto|em frente|na frente|atras|por tras|detras|a seguir|depois|antes|entre|caminho|direccao|direcao|sentido) .*$/;

/** O «para» que diz o caminho, e não a entrega: «estrada para Viana». Não «entregar para Viana». */
const A_CAMINHO = /(?<=[^ ] )(?<!(?:^| )(?:entrega|entregar|entreguem|enviar|envia|levar|leva|mandar|manda|quero|favor|e) )para .*$/;

/** Com uma destas, um nome escrito pode ser o que o cliente está a excluir. */
const NEGA = /(?:^| )(?:nao|nunca|excepto|exceto|menos)(?: |$)/;

/** Daqui até ao próximo lugar é a morada, que não diz a zona. */
const MORADA =
  /(?:^| )(?:rua|avenida|av|travessa|largo|estrada|casa|predio|edificio|bloco|quarteirao|apartamento|apto|andar|porta|lote|n|numero)(?: .*)?$/;

/** As palavras que apresentam um lugar, e que o separam do que vem antes. */
const APRESENTA = new Set(
  "bairro municipio provincia distrito comuna cidade zona em no na nos nas para".split(" "),
);

/** As que sobram à frente do nome: «do Kilamba», «moro Kilamba». */
const A_FRENTE = new Set([...APRESENTA, ..."o a os as de do da dos das ao fica moro vivo estou e aqui entrega entregar".split(" ")]);

/** Minúsculas, sem acentos, só letras, dígitos e espaços. */
export function dobrar(texto: string): string {
  return texto
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim();
}

/** O nome sem o que o apresenta: «Bairro do Kilamba» e «Kilamba» são o mesmo lugar. */
export function chaveDoLugar(texto: string): string {
  const palavras = dobrar(texto).split(" ");
  while (palavras.length > 1 && A_FRENTE.has(palavras[0] as string)) palavras.shift();
  return palavras.join(" ");
}

interface Lugar {
  /** As zonas que o lugar nomeia, e por onde. */
  readonly fortes: ReadonlyMap<string, CasouPor>;
  /** As zonas da província que ele nomeia. Só servem para confirmar. */
  readonly daProvincia: ReadonlySet<string>;
}

function lugar(chave: string, zonas: readonly ZonaDeEntrega[]): Lugar | null {
  const fortes = new Map<string, CasouPor>();
  const daProvincia = new Set<string>();
  for (const zona of zonas) {
    if (chaveDoLugar(zona.nome) === chave) fortes.set(zona.id, "nome");
    else if (zona.bairros.some((b) => chaveDoLugar(b) === chave)) fortes.set(zona.id, "bairro");
    else if (chaveDoLugar(zona.municipio) === chave) fortes.set(zona.id, "municipio");
    if (chaveDoLugar(zona.provincia) === chave) daProvincia.add(zona.id);
  }
  return fortes.size === 0 && daProvincia.size === 0 ? null : { fortes, daProvincia };
}

/** Os lugares que um pedaço nomeia, e se ficou algum por reconhecer. */
function lugaresDe(pedaco: string, zonas: readonly ZonaDeEntrega[]): { lugares: Lugar[]; desconhecido: boolean } {
  const texto = dobrar(pedaco).replace(AO_LADO, "").replace(A_CAMINHO, "").trim();
  // O pedaço inteiro primeiro: há zonas cujo nome leva uma das palavras que separam.
  const inteiro = texto === "" ? null : lugar(chaveDoLugar(texto), zonas);
  if (inteiro !== null) return { lugares: [inteiro], desconhecido: false };
  const partes: string[][] = [[]];
  for (const palavra of texto.split(" ")) {
    if (APRESENTA.has(palavra)) partes.push([]);
    else (partes.at(-1) as string[]).push(palavra);
  }
  const lugares: Lugar[] = [];
  let desconhecido = false;
  for (const parte of partes) {
    const chave = chaveDoLugar(parte.join(" ").replace(MORADA, ""));
    if (chave === "" || A_FRENTE.has(chave)) continue;
    const achado = lugar(chave, zonas);
    if (achado === null) desconhecido = true;
    else lugares.push(achado);
  }
  return { lugares, desconhecido };
}

const FORCA: Readonly<Record<CasouPor, number>> = { nome: 3, bairro: 2, municipio: 1 };

/** A zona que o destino nomeia, se for uma e só uma. */
export function casarDestino(destino: string, zonas: readonly ZonaDeEntrega[]): ResultadoDoDestino {
  if (NEGA.test(dobrar(destino))) return { resultado: "nenhuma" };
  const lugares: Lugar[] = [];
  let desconhecido = false;
  // O ponto só separa no fim de uma palavra: «Zango 8.000» é um nome.
  for (const pedaco of destino.slice(0, DESTINO_MAXIMO).split(/[,;:\n/|()]+|\.(?:\s|$)|\s[-–—]\s/u)) {
    const lido = lugaresDe(pedaco, zonas);
    lugares.push(...lido.lugares);
    desconhecido ||= lido.desconhecido;
  }

  const por = new Map<string, CasouPor>();
  for (const { fortes } of lugares) {
    for (const [id, casou] of fortes) {
      if (FORCA[casou] > FORCA[por.get(id) ?? "municipio"] || !por.has(id)) por.set(id, casou);
    }
  }
  // Com um lugar por reconhecer, o município só prova a zona que é o município inteiro:
  // «Benfica, Belas» não é a zona que em Belas só cobre o Kilamba. Uma zona com o nome do
  // município é o mesmo caso: «Estalagem, Viana» não prova a zona Viana que só cobre a vila.
  const soMunicipio = (z: ZonaDeEntrega): boolean =>
    por.get(z.id) === "municipio" || (por.get(z.id) === "nome" && chaveDoLugar(z.nome) === chaveDoLugar(z.municipio));
  const nomeadas = zonas.filter((z) => por.has(z.id) && !(desconhecido && z.bairros.length > 0 && soMunicipio(z)));
  // Cada lugar escrito tem de concordar com a zona: «Zango, Viana» fica com a que tem os dois.
  const concordam = nomeadas.filter((z) =>
    lugares.every(({ fortes, daProvincia }) => fortes.has(z.id) || daProvincia.has(z.id)),
  );
  const [unica, ...resto] = concordam;
  if (unica !== undefined && resto.length === 0) {
    return { resultado: "uma", zona: unica, por: por.get(unica.id) as CasouPor };
  }
  if (concordam.length > 1) return { resultado: "varias", zonas: concordam };
  return nomeadas.length > 1 ? { resultado: "varias", zonas: nomeadas } : { resultado: "nenhuma" };
}
