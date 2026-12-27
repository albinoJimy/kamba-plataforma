/**
 * As credenciais do cofre que nada na base aponta (KAM-514).
 *
 * O Embedded Signup grava o *token* e o PIN no cofre e só depois escreve a referência na base.
 * Entre um e outro pode falhar, e fica no projecto um segredo de que ninguém sabe. Esta volta
 * encontra-os, e **por omissão só os conta**: revoga apenas com o `revogar` que lhe derem.
 *
 * ## Na dúvida não se revoga
 *
 * - O cofre lê-se **antes** da base: um segredo cunhado entre as duas leituras não está na lista.
 * - A base lê-se numa só instrução, com um papel que atravessa a RLS. Com outro papel as tabelas
 *   lêem-se vazias sem erro, e tudo parecia sem dono.
 * - Se o cofre não mostra o *token* de um canal vivo, a lista não é a deste ambiente ou veio
 *   cortada, e a volta pára. Pára também sem *token* nenhum na base com canais vivos.
 * - O cofre não diz a data de criação de um segredo. A idade é a de o termos visto sem dono, na
 *   `platform.cofre_sem_dono`, e recomeça se entretanto alguém o apontou.
 * - Antes de cada revogação pergunta-se outra vez à base, e a auditoria escreve-se primeiro.
 *
 * Só conta um nome com a forma exacta que o `cunharRef` dá. O resto do projecto, incluindo um
 * nome posto à mão e uma versão `_ANTERIOR`, nunca se toca.
 *
 * shortcut: supõe que cada configuração do Doppler serve uma só base; rever se duas bases do mesmo
 * ambiente gravarem no mesmo projecto, porque cada uma veria sem dono os segredos da outra.
 */

import { createHash } from "node:crypto";

import { nomeDaVariavel } from "../secrets/env.ts";
import type { ClienteSql } from "./contrato.ts";
import { FAMILIA_DO_PIN, FAMILIA_DO_TOKEN } from "./segredos.ts";

/** Entre a primeira volta que o viu sem dono e a que o pode revogar. ***Proposta***. */
export const MARGEM_SEM_DONO_H = 24;

/** Quantos se revogam numa volta. Acima disto, nenhum: é a base ou o cofre que está errado. ***Proposta***. */
export const TECTO_SEM_DONO = 5;

/** O actor na auditoria, na forma do `kamba_batch:retencao` do KAM-071. */
export const ACTOR_DO_SEM_DONO = "kamba_batch:cofre_sem_dono";

/** A forma de uma referência cunhada (`OCTETOS_DO_SUFIXO`), e o nome dela no cofre. */
const CUNHADA = new RegExp(`^(${FAMILIA_DO_TOKEN}|${FAMILIA_DO_PIN})/[0-9a-f]{32}$`);
const NOME = new RegExp(`^KAMBA_SECRET_(${FAMILIA_DO_TOKEN}|${FAMILIA_DO_PIN})__([0-9A-F]{32})$`, "i");

/**
 * Tudo o que aponta para o cofre, numa instrução só: os canais e as tentativas em qualquer estado,
 * e o que a compensação deixou por desfazer. Um canal `desligado` não conta como vivo: uma religação
 * que falha no fim deixa-o a apontar um *token* já revogado, e a volta parava até alguém o religar.
 */
export const SQL_REFERENCIAS_DO_COFRE = `
  SELECT (SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user) AS atravessa,
         ARRAY(SELECT token_ref FROM platform.tenant_channels WHERE estado NOT IN ('encerrado','desligado')) AS vivos,
         ARRAY(SELECT token_ref FROM platform.tenant_channels
                UNION SELECT pin_ref FROM platform.channel_onboarding WHERE pin_ref IS NOT NULL
                UNION SELECT r ->> 'ref' FROM platform.channel_onboarding, jsonb_array_elements(recursos_criados) r
                       WHERE r ->> 'ref' IS NOT NULL) AS refs
`;

/**
 * Regista os que esta volta viu, `$1`, e esquece os que ganharam dono ou saíram do cofre. Um que já
 * tinha sido revogado e voltou, porque alguém o repôs, começa do princípio.
 */
export const SQL_REGISTAR_SEM_DONO = `
  WITH esquecidos AS (
    DELETE FROM platform.cofre_sem_dono WHERE revogado_at IS NULL AND nome <> ALL ($1::text[])
  )
  INSERT INTO platform.cofre_sem_dono AS c (nome)
  SELECT unnest($1::text[])
  ON CONFLICT (nome) DO UPDATE
     SET visto_at = now(),
         visto_desde = CASE WHEN c.revogado_at IS NULL THEN c.visto_desde ELSE now() END,
         revogado_at = NULL
  RETURNING nome, visto_desde <= now() - make_interval(hours => $2::int) AS maduro
`;

export const SQL_REVOGADO_SEM_DONO = `UPDATE platform.cofre_sem_dono SET revogado_at = now() WHERE nome = $1`;

/** A família e um resumo do nome: a referência não sai da base nem do cofre. */
export const SQL_AUDITAR_SEM_DONO = `SELECT platform.audit_append(NULL, 'system', $1, 'secret.revoke', $2, $3, NULL, $4)`;

/** Uma leitura em que não se pode confiar. O `motivo` é uma etiqueta fixa. */
export class LeituraIncompletaError extends Error {
  override readonly name = "LeituraIncompletaError";
  readonly motivo: "sem_papel_de_lote" | "base_sem_referencias" | "cofre_incompleto";

  constructor(motivo: LeituraIncompletaError["motivo"]) {
    super(`a volta das credenciais sem dono parou: ${motivo}`);
    this.motivo = motivo;
  }
}

export interface PortasDoSemDono {
  /** Uma ligação ou um conjunto do `kamba_batch`, sem transacção aberta. */
  readonly sql: ClienteSql;
  /** Os nomes que o projecto tem agora, sem os valores. */
  readonly nomes: () => Promise<readonly string[]>;
  /** Apaga uma referência do cofre. Sem ela, a volta só conta. */
  readonly revogar?: ((ref: string) => Promise<void>) | undefined;
}

/** Em números: nenhum nome sai daqui. */
export interface ResultadoDoSemDono {
  /** Vistos sem dono nesta volta. */
  readonly semDono: number;
  /** Destes, os que já passaram a margem e continuam no cofre. */
  readonly maduros: number;
  readonly revogados: number;
  /** Havia mais do que o tecto, e por isso não se revogou nenhum. */
  readonly acimaDoTecto: boolean;
}

/** Os nomes que alguma linha da base aponta, em maiúsculas, e os dos canais vivos que têm de estar no cofre. */
async function apontados(sql: ClienteSql): Promise<{ readonly todos: ReadonlySet<string>; readonly vivos: readonly string[] }> {
  const { rows } = await sql.query<{ atravessa: boolean; vivos: readonly string[]; refs: readonly string[] }>(SQL_REFERENCIAS_DO_COFRE);
  const lido = rows[0];
  if (lido?.atravessa !== true) throw new LeituraIncompletaError("sem_papel_de_lote");
  // Só as das duas famílias: a lista de recursos também leva a conta e o canal. Uma delas mal
  // formada faz falhar o `nomeDaVariavel`, e a volta com ele.
  const daFamilia = (familia: string) => lido.refs.filter((r) => r.startsWith(`${familia}/`));
  const tokens = daFamilia(FAMILIA_DO_TOKEN);
  if (tokens.length === 0 && lido.vivos.length > 0) throw new LeituraIncompletaError("base_sem_referencias");
  const nome = (ref: string) => nomeDaVariavel(ref).toUpperCase();
  return {
    todos: new Set([...tokens, ...daFamilia(FAMILIA_DO_PIN)].map(nome)),
    vivos: lido.vivos.filter((r) => CUNHADA.test(r)).map(nome),
  };
}

export async function voltaDoSemDono(o: PortasDoSemDono): Promise<ResultadoDoSemDono> {
  const noCofre = new Set((await o.nomes()).map((n) => n.toUpperCase()));
  const base = await apontados(o.sql);
  if (base.vivos.some((n) => !noCofre.has(n))) throw new LeituraIncompletaError("cofre_incompleto");
  const semDono = [...noCofre].filter((n) => NOME.test(n) && !base.todos.has(n));
  const { rows } = await o.sql.query<{ nome: string; maduro: boolean }>(SQL_REGISTAR_SEM_DONO, [semDono, MARGEM_SEM_DONO_H]);
  const maduros = rows.filter((r) => r.maduro).map((r) => r.nome);
  const acimaDoTecto = maduros.length > TECTO_SEM_DONO;
  let revogados = 0;
  let ganharamDono = 0;
  if (o.revogar !== undefined && !acimaDoTecto) {
    for (const nome of maduros) {
      if ((await apontados(o.sql)).todos.has(nome)) {
        ganharamDono += 1;
        continue;
      }
      const [, familia, sufixo] = NOME.exec(nome)!;
      const ref = `${familia!.toLowerCase()}/${sufixo!.toLowerCase()}`;
      const resumo = createHash("sha256").update(nome, "utf8").digest();
      await o.sql.query(SQL_AUDITAR_SEM_DONO, [ACTOR_DO_SEM_DONO, familia!.toLowerCase(), resumo.toString("hex").slice(0, 16), resumo]);
      await o.revogar(ref);
      await o.sql.query(SQL_REVOGADO_SEM_DONO, [nome]);
      revogados += 1;
    }
  }
  return { semDono: semDono.length, maduros: maduros.length - revogados - ganharamDono, revogados, acimaDoTecto };
}
