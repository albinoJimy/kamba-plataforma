/**
 * O gate de go-live na activação automática (KAM-442).
 *
 * As três condições são as do KAM-069 e **não se decidem aqui**: a regra é a do
 * `libs/py-core/src/kamba_core/destinos/golive.py`, que os semeadores chamam
 * desde o KAM-371, e este módulo é a mesma regra na linguagem do processo que
 * activa as lojas. As duas correm os mesmos casos, `policy/golive.casos.json`
 * (`tests/golive.test.ts` e `libs/py-core/tests/test_golive_casos.py`), e as
 * consultas comparam-se letra a letra. Mudar uma condição é decisão do fundador.
 *
 * ```text
 * destino   cada destino registado do tenant está `autorizado` e tem `apd_ref`;
 *           sem nenhum registado, não há falta
 * dpa       o tenant aceitou um documento `dpa`, em qualquer versão
 * mapa      a versão aprovada do mapa de tratamentos, `<major>.<n>+<12 hex>`,
 *           e tem de ser a viva
 * ```
 *
 * ## Em `prod` recusa, fora dele avisa
 *
 * Um ambiente desconhecido é `prod`, como no `golive.py`.
 *
 * **Uma leitura que falha recusa em todos os ambientes**, e não só em `prod`:
 * é o que o KAM-371 faz (a `TransferenciaNegada` pára o semeador). Uma lista
 * vazia lia-se como «não transfere nada», e a base não disse isso.
 *
 * ## De onde vem a versão aprovada (KAM-513)
 *
 * Do `mapa.gerado.ts`, que o `python -m subprocessadores` escreve a partir de
 * `docs/seguranca/mapa_aprovacao.yaml`. Vai na imagem, e nenhuma variável de
 * ambiente a substitui. **Hoje é `null`**: ninguém aprovou o mapa, e em `prod`
 * nenhuma loja se activa.
 *
 * A versão é a do inventário. Mudar uma linha dele pede nova aprovação para
 * activar lojas; um destino que uma loja registe não, porque esse confere-se na
 * primeira condição.
 */

import type { ClienteSql } from "../screening/sql.ts";
import { MAPA_DE_TRATAMENTOS } from "./mapa.gerado.ts";

/** Os ambientes em que uma falta é aviso. Os outros, conhecidos ou não, recusam. */
const AMBIENTES_QUE_AVISAM: readonly string[] = ["dev", "staging"];

/** `dev` e `staging`. Um ambiente desconhecido, ou a falta dele, é `prod`. */
export function ambienteQueAvisa(ambiente: string): boolean {
  return AMBIENTES_QUE_AVISAM.includes(ambiente);
}

const FORMA_DO_MAPA = /^[0-9]+\.[0-9]+\+[0-9a-f]{12}$/;

export const CONDICOES_DO_GO_LIVE = ["destino", "dpa", "mapa"] as const;
export type CondicaoDoGoLive = (typeof CONDICOES_DO_GO_LIVE)[number];

/** Porque falta. Lista fechada: vai ao registo, e um estado escrito na base não vai. */
export type RazaoDaFalta = "nao_autorizado" | "sem_apd_ref" | "em_falta" | "sem_forma" | "desactualizado" | "ilegivel";

/** O que impede a activação. **Diz o que falta, nunca o valor que falta.** */
export interface FaltaDeGoLive {
  readonly condicao: CondicaoDoGoLive;
  readonly razao: RazaoDaFalta;
}

export interface AvaliacaoDeGoLive {
  readonly faltas: readonly FaltaDeGoLive[];
  /** `true`: a loja não se activa. `false` com faltas: activa-se, com aviso. */
  readonly recusa: boolean;
}

/** A porta que a `Activacao` consulta antes de activar. */
export interface GateDeGoLive {
  avaliar(tenantId: string): Promise<AvaliacaoDeGoLive>;
}

/** O nome de uma falta no registo: `mapa_em_falta`, `destino_sem_apd_ref`. */
export function codigoDaFalta(f: FaltaDeGoLive): string {
  return `${f.condicao}_${f.razao}`;
}

/** A mesma consulta do `SQL_DESTINOS_DO_TENANT` do `destinos/consultas.py`. */
export const SQL_DESTINOS_DO_TENANT = `
  SELECT d.provider              AS provider,
         d.purpose               AS purpose,
         d.status                AS status,
         d.apd_ref IS NOT NULL   AS tem_apd_ref
    FROM platform.tenant_destinations d
   WHERE d.tenant_id = $1::uuid
   ORDER BY d.provider, d.purpose
`;

/** A mesma consulta do `SQL_DPA_ACEITE` do `destinos/dbapi.py`, com nome na coluna. */
export const SQL_DPA_ACEITE = `
  SELECT EXISTS (
    SELECT 1
      FROM platform.contract_acceptance a
      JOIN platform.contract_document d ON d.document_id = a.document_id
     WHERE a.tenant_id = $1::uuid
       AND d.tipo = 'dpa') AS aceite
`;

/** O mapa de tratamentos: a versão que os quatro papéis aprovaram, ou `null`, e a do inventário de hoje. */
export interface MapaDeTratamentos {
  readonly aprovada: string | null;
  readonly viva: string;
}

/** O que se leu de cada condição; `"ilegivel"` quando a resposta não veio ou não se percebe. */
export interface SinaisDeGoLive {
  readonly destinos: readonly Readonly<Record<string, unknown>>[] | "ilegivel";
  readonly dpaAceite: unknown;
  readonly mapaRef: unknown;
  /** A versão viva, com que a `mapaRef` se compara. Sem ela não se compara, e recusa. */
  readonly mapaEsperado: unknown;
}

function faltasDosDestinos(linhas: SinaisDeGoLive["destinos"]): FaltaDeGoLive[] {
  if (linhas === "ilegivel") return [{ condicao: "destino", razao: "ilegivel" }];
  const faltas: FaltaDeGoLive[] = [];
  for (const l of linhas) {
    if (
      typeof l["provider"] !== "string" ||
      typeof l["purpose"] !== "string" ||
      typeof l["status"] !== "string" ||
      typeof l["tem_apd_ref"] !== "boolean"
    ) {
      return [{ condicao: "destino", razao: "ilegivel" }];
    }
    // «É `autorizado`?», e não «é um dos que bloqueiam?»: um estado que uma
    // revisão futura acrescente recusa até alguém o ensinar aqui.
    if (l["status"] !== "autorizado") faltas.push({ condicao: "destino", razao: "nao_autorizado" });
    else if (!l["tem_apd_ref"]) faltas.push({ condicao: "destino", razao: "sem_apd_ref" });
  }
  return faltas;
}

function faltasDoMapa(ref: unknown, esperado: unknown): FaltaDeGoLive[] {
  if (ref !== null && typeof ref !== "string") return [{ condicao: "mapa", razao: "ilegivel" }];
  const referencia = (ref ?? "").trim();
  if (referencia === "") return [{ condicao: "mapa", razao: "em_falta" }];
  if (!FORMA_DO_MAPA.test(referencia)) return [{ condicao: "mapa", razao: "sem_forma" }];
  if (typeof esperado !== "string" || !FORMA_DO_MAPA.test(esperado)) return [{ condicao: "mapa", razao: "ilegivel" }];
  return referencia === esperado ? [] : [{ condicao: "mapa", razao: "desactualizado" }];
}

/** As faltas e a decisão. Pura: não vai à base nem lê o ambiente do processo. */
export function avaliarGoLive(ambiente: string, s: SinaisDeGoLive): AvaliacaoDeGoLive {
  const faltas = faltasDosDestinos(s.destinos);
  if (typeof s.dpaAceite !== "boolean") faltas.push({ condicao: "dpa", razao: "ilegivel" });
  else if (!s.dpaAceite) faltas.push({ condicao: "dpa", razao: "em_falta" });
  faltas.push(...faltasDoMapa(s.mapaRef, s.mapaEsperado));
  const recusa = ambienteQueAvisa(ambiente) ? faltas.some((f) => f.razao === "ilegivel") : faltas.length > 0;
  return { faltas, recusa };
}

export interface OpcoesDoGoLiveSql {
  /**
   * A leitura sob o `app.tenant_id` do caso, como `kamba_app`. **Cada consulta na
   * sua transacção**: uma que falhe não pode estragar a do caso, onde está o
   * resultado do teste do dono.
   */
  readonly leitura: ClienteSql;
  readonly ambiente: string;
  /** Só para os ensaios. Nos processos é o da imagem, o `mapa.gerado.ts`. */
  readonly mapa?: MapaDeTratamentos | undefined;
}

/** O gate sobre a base. **Nunca levanta**: o que não se leu é uma falta `ilegivel`. */
export class GoLiveSql implements GateDeGoLive {
  readonly #o: OpcoesDoGoLiveSql;

  constructor(o: OpcoesDoGoLiveSql) {
    this.#o = o;
  }

  async avaliar(tenantId: string): Promise<AvaliacaoDeGoLive> {
    let destinos: SinaisDeGoLive["destinos"] = "ilegivel";
    let dpaAceite: unknown = "ilegivel";
    try {
      destinos = (await this.#o.leitura.query<Record<string, unknown>>(SQL_DESTINOS_DO_TENANT, [tenantId])).rows;
    } catch {
      // Fica `ilegivel`, sem o texto do erro.
    }
    try {
      dpaAceite = (await this.#o.leitura.query<{ aceite: unknown }>(SQL_DPA_ACEITE, [tenantId])).rows[0]?.aceite;
    } catch {
      // Idem.
    }
    const mapa = this.#o.mapa ?? MAPA_DE_TRATAMENTOS;
    return avaliarGoLive(this.#o.ambiente, { destinos, dpaAceite, mapaRef: mapa.aprovada, mapaEsperado: mapa.viva });
  }
}
