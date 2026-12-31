/**
 * A rotação da KEK dos *tokens* de cliente (KAM-072, critério 4).
 *
 * O critério pede: «rodar a KEK re-cifra os criptogramas sem mudar os *tokens*,
 * e a leitura mantém-se» — a letra que o fundador reescreveu a 2026-11-18. A
 * anterior falava em re-cifrar as DEK, e o KAM-016 entregou a cifra
 * (`onboarding/cifra.ts`) com uma decisão que a tornava impossível: **a DEK por
 * tenant é derivada** da KEK por HKDF e não guardada. Não há DEK embrulhada
 * para re-cifrar — rodar a KEK muda a DEK, e o que se re-cifra é o criptograma.
 *
 * O que se mantém **quando o `kid` é um identificador de versão estável** —
 * os inteiros do OpenBao KV v2, ou os `kid` deste módulo —, e é o que este
 * ficheiro prova:
 *
 * * **a leitura mantém-se durante a janela** sem fazer nada: o `kid` vai dentro
 *   do criptograma e o `decifrarToken` escolhe a versão da KEK pelo anel;
 * * **o *token* não muda**: a re-cifra abre com a versão antiga e fecha com a
 *   actual, e o texto que sai é o mesmo que entrou. O que muda é o
 *   **criptograma**, que é o que a letra do critério diz;
 * * **depois de a anterior ser revogada a leitura continua**, desde que a
 *   re-cifra tenha corrido sobre todos os criptogramas antes.
 *
 * ## O `kid` estável, e os criptogramas de antes dele (KAM-205)
 *
 * A revisão adversarial do KAM-072 mediu que, no Piloto, o `kid` **não era
 * estável**: o `EnvSecretProvider` dava os rótulos posicionais `actual` e
 * `anterior`, e rodar a `kek_token_cliente` partia todos os *tokens* guardados.
 * O KAM-205 fecha-o em três sítios:
 *
 * * o provedor lê o `kid` do valor, `<kid>:<base64>` (`secrets/kid.ts`), e esse
 *   `kid` vai com a versão quando ela passa a anterior;
 * * o `onboarding` recusa cifrar com um rótulo posicional (`kekParaCifrar`);
 * * os criptogramas gravados antes, com `kid` `actual`, abrem pela versão **sem**
 *   `kid` no valor (`KID_LEGADO`, no `onboarding/cifra.ts`), em qualquer
 *   posição — é essa regra que deixa rodar uma vez para um `kid` estável e
 *   re-cifrar o que ficou para trás.
 *
 * O `recifrarTokensGuardados`, no fim deste ficheiro, é o *job* que faz a
 * re-cifra sobre o que está guardado, e corre-o o `services/gwy/src/passar_tokens.ts` (KAM-619). A ordem está no RB-K07 §3.7: rodar,
 * re-cifrar, revogar.
 *
 * A re-cifra é **idempotente**: um criptograma que já está na versão actual
 * devolve-se tal como veio, pelo que repetir o *job* não cifra outra vez.
 */

import {
  KID_LEGADO,
  KekSemKidEstavelError,
  TokenCifradoInvalidoError,
  anelDaKek,
  cifrarToken,
  decifrarToken,
  kekParaCifrar,
  kidDoCriptograma,
} from "../onboarding/cifra.ts";
import type { ClienteSql, Cofre } from "../onboarding/contrato.ts";
// Os `id` de segredo vêm do ficheiro estreito que o *gate* 9 dispensa.
import { REF_DA_KEK } from "../onboarding/segredos.ts";
import { nomeDaVariavel } from "../secrets/env.ts";
import { rotuloPosicional } from "../secrets/kid.ts";
import { SecretAusenteError, SecretRefInvalidaError, type SecretRef } from "../secrets/port.ts";

import type { Anel, ChaveDoAnel } from "./anel.ts";
import type { ResultadoDaPassagem } from "./guardados.ts";

/** O anel na forma `{kid: valor}` que o `decifrarToken` recebe. */
export function anelPorKid(anel: Anel): Readonly<Record<string, string>> {
  const mapa: Record<string, string> = { [anel.actual.kid]: anel.actual.valor };
  if (anel.anterior !== null) mapa[anel.anterior.kid] = anel.anterior.valor;
  return mapa;
}

/** O resultado de uma re-cifra: o criptograma e se mudou. */
export interface Recifra {
  readonly criptograma: string;
  readonly mudou: boolean;
}

/**
 * Re-cifra um criptograma com a versão actual da KEK, sem mudar o *token*.
 *
 * Levanta `TokenCifradoInvalidoError` (do `cifra.ts`) se a versão que o cifrou
 * já não estiver no anel — é o sinal de que a anterior foi revogada antes de a
 * re-cifra acabar, e o *token* só volta com o dono a repetir o Embedded Signup.
 */
export function recifrarToken(anel: Anel, tenantId: string, criptograma: string): Recifra {
  if (kidDoCriptograma(criptograma) === anel.actual.kid) {
    // Abre-se na mesma: um criptograma com o `kid` certo e o conteúdo errado
    // não pode passar por re-cifrado só porque o cabeçalho diz a versão certa.
    decifrarToken(anelPorKid(anel), tenantId, criptograma);
    return { criptograma, mudou: false };
  }
  const token = decifrarToken(anelPorKid(anel), tenantId, criptograma);
  return {
    criptograma: cifrarToken(anel.actual.valor, anel.actual.kid, tenantId, token),
    mudou: true,
  };
}

// --- A re-cifra dos tokens guardados (KAM-205) ----------------------------------

/**
 * O anel da `kek_token_cliente` tal como o cofre o dá, na forma do `keyring`.
 *
 * A actual tem de trazer `kid` estável — re-cifrar para um rótulo posicional era
 * recriar o defeito, e o `kekParaCifrar` recusa-o. A anterior pode ser a versão
 * sem `kid` de antes do KAM-205, e então responde por `KID_LEGADO`.
 */
export async function anelDaKekNoCofre(cofre: Pick<Cofre, "getRing" | "versions">): Promise<Anel> {
  const valores = await cofre.getRing(REF_DA_KEK); // kamba:secrets-inventory dinamico a constante REF_DA_KEK e a dona do nome; alcanca kek_token_cliente
  const kids = await cofre.versions(REF_DA_KEK); // kamba:secrets-inventory dinamico a constante REF_DA_KEK e a dona do nome; alcanca kek_token_cliente
  const [kidActual, kidAnterior] = kids;
  if (kidActual === undefined) throw new KekSemKidEstavelError();
  const actual = kekParaCifrar(kidActual, valores[0]);
  const porKid = anelDaKek(valores, kids);
  let anterior: ChaveDoAnel | null = null;
  if (valores[1] !== null && kidAnterior !== undefined) {
    const kid = rotuloPosicional(kidAnterior) ? KID_LEGADO : kidAnterior;
    const valor = porKid[kid];
    if (valor !== undefined) anterior = { kid, valor };
  }
  return { actual: { kid: actual.kid, valor: actual.chave }, anterior, anteriorAte: null };
}

/**
 * Pergunta se o papel da ligação atravessa a RLS.
 *
 * A `tenant_channels` tem RLS por *tenant*. Com o `kamba_app` e sem tenant na
 * sessão a leitura devolve **zero linhas sem erro**, e a re-cifra acabava com
 * «0 por re-cifrar» — o sinal exacto que o RB-K07 §3.7 manda esperar antes de
 * revogar a anterior. Revogar a seguir perdia todos os *tokens*. Só o
 * `kamba_batch` tem `BYPASSRLS` (`db/rls.py`).
 */
export const SQL_PAPEL_ATRAVESSA_TENANTS = `
  SELECT rolbypassrls AS atravessa
    FROM pg_roles
   WHERE rolname = current_user
`;

/**
 * Todos os *tokens* que a base aponta: os dos canais, e os que uma ligação falhada deixou por desfazer, que a
 * compensação ainda tem de abrir para anular a subscrição.
 *
 * `vivo` diz se tem de estar no cofre e de abrir. Um canal `encerrado` ou `desligado` pode apontar um *token* já revogado.
 */
export const SQL_TOKENS_GUARDADOS = `
  SELECT tenant_id::text AS tenant_id, ref, bool_or(vivo) AS vivo
    FROM (SELECT tenant_id, token_ref AS ref, estado NOT IN ('encerrado','desligado') AS vivo
            FROM platform.tenant_channels
          UNION ALL
          SELECT o.tenant_id, r ->> 'ref', false
            FROM platform.channel_onboarding o, jsonb_array_elements(o.recursos_criados) r
           WHERE r ->> 'recurso' = 'token') t
   WHERE ref IS NOT NULL
   GROUP BY tenant_id, ref
   ORDER BY tenant_id, ref
`;

/** A ligação não atravessa a RLS: a re-cifra veria zero canais e diria que acabou. */
export class RecifraSemPapelDeLoteError extends Error {
  override readonly name = "RecifraSemPapelDeLoteError";

  constructor() {
    super(
      "a re-cifra dos tokens de cliente corre como kamba_batch (BYPASSRLS); " +
        "com outro papel a tenant_channels lê-se vazia e a re-cifra parecia acabada",
    );
  }
}

/** O que uma passagem fez, e as lojas do que não abriu. Nunca um valor nem uma referência. */
export interface ResultadoDosTokens extends ResultadoDaPassagem {
  readonly lojasIlegiveis: readonly string[];
}

/** O cofre dos *tokens*, com a escrita numa referência que já existe. */
export type CofreDaRecifra = Pick<Cofre, "get" | "getRing" | "versions" | "revogar"> & {
  /** Põe outro valor em `ref`, num pedido só, e levanta se o que lá ficou não for esse. */
  regravar(ref: SecretRef, valor: string): Promise<void>;
};

export interface DependenciasDaRecifra {
  readonly cofre: CofreDaRecifra;
  /** Uma ligação `kamba_batch`, sem transacção aberta. */
  readonly sql: ClienteSql;
  /** Não escreve nada. */
  readonly soContar?: boolean;
  /** Os nomes que vivem no servidor e não no cofre, já conferidos por quem chama. Um deles ausente do cofre não falta. */
  readonly noServidor?: ReadonlySet<string>;
}

/**
 * Passa todos os *tokens* de cliente guardados para a versão actual da KEK (KAM-205, KAM-619).
 *
 * Para cada um: abre o criptograma, cifra-o com a actual e põe-no **na mesma referência**. Até ao KAM-619 cunhava-se
 * outra e trocava-se a `token_ref`, e isso perdia *tokens*: com a ligação à base cortada entre o `COMMIT` e a
 * resposta, revogava-se a referência que o canal já apontava. Assim há uma escrita só, que ou ficou ou não ficou, e
 * nos dois casos o que lá está abre com o anel.
 *
 * * **Idempotente e retomável**: o que já está no `kid` actual abre-se, e não se toca.
 * * **Não pára num *token* que não abre**: o de uma loja ligada conta-se em `ilegiveis`, e a antiga não se retira
 *   enquanto houver um. O de uma loja encerrada ou desligada não se conta: nenhuma das duas chaves o abre, e guardar a
 *   antiga não o trazia de volta.
 * * **Um cofre em baixo propaga**: não é um *token* perdido, é uma passagem por repetir.
 * * **Uma loja que se liga a meio** tem outra referência, já cifrada com a nova. A antiga dela pode ter sido apagada
 *   entre a leitura e a escrita: por isso pergunta-se à base depois de escrever, e o que ninguém aponta apaga-se. Se a
 *   ligação dela ainda não fechou a transacção, fica um a mais. A volta do KAM-514 conta-o, salvo se a loja se religou noutra conta do
 *   WhatsApp: a tentativa antiga ainda o aponta.
 */
export async function recifrarTokensGuardados(d: DependenciasDaRecifra): Promise<ResultadoDosTokens> {
  const { rows: papel } = await d.sql.query<{ atravessa: boolean }>(SQL_PAPEL_ATRAVESSA_TENANTS);
  if (papel[0]?.atravessa !== true) throw new RecifraSemPapelDeLoteError();
  const anel = await anelDaKekNoCofre(d.cofre);
  const ler = async () => (await d.sql.query<{ tenant_id: string; ref: string; vivo: boolean }>(SQL_TOKENS_GUARDADOS)).rows;
  let [vistas, passadas, porPassar] = [0, 0, 0];
  const lojasIlegiveis: string[] = [];
  for (const { tenant_id: tenant, ref } of await ler()) {
    let recifra: Recifra;
    try {
      recifra = recifrarToken(anel, tenant, await d.cofre.get(ref)); // kamba:secrets-inventory dinamico a referencia do token, lida da base; alcanca meta_client_token, instancia do tenant
    } catch (erro) {
      const ausente = erro instanceof SecretAusenteError;
      if (ausente || erro instanceof TokenCifradoInvalidoError || erro instanceof SecretRefInvalidaError) {
        if (ausente && d.noServidor?.has(nomeDaVariavel(ref).toUpperCase()) === true) continue;
        // Só falta a uma loja ligada, e que ainda o aponte: a lista é do princípio da passagem.
        if (!(await ler()).some((l) => l.ref === ref && l.vivo)) continue;
        vistas += 1;
        porPassar += 1;
        lojasIlegiveis.push(tenant);
        continue;
      }
      throw erro;
    }
    vistas += 1;
    if (!recifra.mudou) continue;
    if (d.soContar === true) {
      porPassar += 1;
      continue;
    }
    await d.cofre.regravar(ref, recifra.criptograma);
    if (!(await ler()).some((l) => l.ref === ref)) await d.cofre.revogar(ref);
    passadas += 1;
  }
  return { vistas, passadas, ilegiveis: lojasIlegiveis.length, porPassar, lojasIlegiveis };
}
