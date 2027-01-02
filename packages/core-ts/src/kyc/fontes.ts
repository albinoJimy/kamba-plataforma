/**
 * As fontes oficiais: confirmar um documento com a entidade que o emite (KAM-696).
 *
 * **Hoje não há nenhuma ligada**, e sem fonte nada muda. Que fontes existem em Angola, e em que condições, está em
 * `docs/evidencia/KAM-696.md`. Ligar uma é escrever uma `FonteOficial`, dá-la ao `ServicoKyc` na montagem do lote e
 * pôr o endereço dela em `infra/egress/onboarding-lote.yaml`.
 *
 * - **Uma fonte nunca recusa um dono, e nunca salva um documento.** Uma resposta má manda o caso a uma pessoa; uma
 *   boa não apaga marca nenhuma. Uma fonte que não responde conta como má: «não consegui ver» nunca é «está certo».
 * - **A fonte recebe só os campos do documento que confirma**, e devolve factos. Quem decide são as regras daqui.
 * - **Só se pergunta pelo que se leu bem**: um algarismo mal lido perguntava pelos dados de outra pessoa.
 *
 * shortcut: a resposta não se guarda, só as más, na fila; e pergunta-se dentro do `decidir`. Revê-se **antes de ligar a
 * primeira fonte**: sem uma tabela com a fonte, a hora e o resultado, duas decisões ao mesmo tempo podem ouvir
 * respostas diferentes e aprovar, e uma fonte em baixo atrasa os envios das outras lojas dez segundos de cada vez.
 */

import { CAMPOS_EXIGIDOS, TIPOS_DE_DOCUMENTO, type Campos, type Limiares, type MarcaDaFonte, type TipoDeDocumento } from "./contrato.ts";
import { similaridadeDeNomes, type DocumentoLido } from "./regras.ts";

/** O que a entidade tem escrito sobre aquele número. */
export type RespostaDaFonte =
  | { readonly encontrado: false }
  | {
      readonly encontrado: true;
      readonly nome: string;
      /** `false` com um NIF suspenso ou cessado, um alvará cancelado, um BI caducado ou uma conta fechada. */
      readonly activo: boolean;
    };

export interface FonteOficial {
  /** A entidade, para o registo: `agt`, … */
  readonly nome: string;
  readonly confirma: TipoDeDocumento;
  /** Lança quando não conseguiu saber. O `sinal` corta o pedido no fim do prazo. */
  consultar(campos: Campos, sinal: AbortSignal): Promise<RespostaDaFonte>;
}

/** Quanto se espera por uma fonte, em milésimos. *Proposta*. */
export const PRAZO_DA_FONTE_MS = 10_000;

/**
 * O que a resposta quer dizer, contra o que o documento diz. `null` é uma confirmação. Basta o nome do titular **ou** o
 * do negócio: um alvará traz os dois, e não se sabe qual deles cada entidade tem.
 */
export function marcaDaResposta(r: RespostaDaFonte, campos: Campos, similaridadeMinima: number): MarcaDaFonte | null {
  if (!r.encontrado) return "fonte_sem_registo";
  const nomes = [campos.nome_titular, campos.nome_negocio].filter((c) => c !== undefined);
  if (!nomes.some((c) => similaridadeDeNomes(c.valor, r.nome) >= similaridadeMinima)) return "fonte_divergente";
  return r.activo ? null : "fonte_inactivo";
}

async function perguntar(fonte: FonteOficial, campos: Campos, l: Limiares, prazoMs: number): Promise<MarcaDaFonte | null> {
  const corte = new AbortController();
  let relogio: NodeJS.Timeout | undefined;
  try {
    // A corrida, e não só o sinal: uma fonte que o ignore não pode prender o lote.
    const prazo = new Promise<never>((_, recusar) => {
      relogio = setTimeout(() => {
        corte.abort();
        recusar(new Error("prazo da fonte"));
      }, prazoMs);
    });
    return marcaDaResposta(await Promise.race([fonte.consultar(campos, corte.signal), prazo]), campos, l.similaridadeMinima);
  } catch {
    return "fonte_indisponivel";
  } finally {
    clearTimeout(relogio);
  }
}

/** Pergunta a todas as fontes ao mesmo tempo, e devolve só o que correu mal. */
export async function consultarFontes(
  fontes: readonly FonteOficial[],
  documentos: Readonly<Record<TipoDeDocumento, DocumentoLido>>,
  l: Limiares,
  prazoMs = PRAZO_DA_FONTE_MS,
): Promise<readonly MarcaDaFonte[]> {
  const bemLido = (t: TipoDeDocumento): boolean =>
    documentos[t].invalidos.length === 0 &&
    CAMPOS_EXIGIDOS[t].every((c) => (documentos[t].campos[c]?.conf ?? 0) >= l.confiancaMinima);
  const lidos = new Set(TIPOS_DE_DOCUMENTO.filter(bemLido));
  const marcas = await Promise.all(
    fontes.filter((f) => lidos.has(f.confirma)).map((f) => {
      const certos = Object.entries(documentos[f.confirma].campos).filter(([, c]) => c.conf >= l.confiancaMinima);
      return perguntar(f, Object.fromEntries(certos), l, prazoMs);
    }),
  );
  return [...new Set(marcas.filter((m) => m !== null))];
}
