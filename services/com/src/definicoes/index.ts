/**
 * As definições da loja no COM (KAM-425): a leitura e a escrita que o painel usa.
 *
 * ```text
 * listar(ctx)              todas as do catálogo, com o que vale agora
 * alterar(ctx, alteracao)  uma nova versão, ou `conflito` com a que está em vigor
 * ```
 *
 * **O COM é o único que escreve**, e só pelo dono: o `actor` que não é `dono` é
 * recusado aqui, para que uma tool do Assistente não mude as regras da loja. A
 * base volta a recusar o que tem forma errada, mas não conhece o catálogo: os
 * limites são os de `@kamba/core-ts/definicoes`, e é este ficheiro que os aplica.
 *
 * ## A concorrência
 *
 * Quem altera diz a versão que leu. Se a loja já tem outra, a resposta é
 * `conflito` com o valor em vigor, e nada se escreve. Duas gravações ao mesmo
 * tempo com a mesma versão resolvem-se na base: a chave primária deixa entrar uma,
 * e a segunda relê e responde `conflito`.
 *
 * ## Os meios de pagamento (KAM-400)
 *
 * Uma definição `pagamento.*` só aparece se a plataforma oferece esse meio: sem isso
 * ninguém a lia. E só se liga com a conta dele a poder cobrar — a recusa é `NOT_FOUND`, a
 * da conta que não existe. Desligar é sempre possível.
 *
 * O registo de quem mudou é a própria tabela, só de acrescentar, e o *trigger* dela
 * escreve a linha `settings.update` do `audit_log` na mesma transacção.
 */

import {
  CATALOGO,
  definicaoDe,
  type Definicao,
  type DefinicaoDaLoja,
  lerDefinicoes,
  valorAceite,
  type ValorDaDefinicao,
} from "@kamba/core-ts/definicoes";

import { type MeioDePagamento, meioDaDefinicao, meiosComConta } from "../meios/index.ts";
import { meioDoPrazo } from "../meios/prazos.ts";
import {
  type ClienteSql,
  type ComTenant,
  conflito,
  type Ctx,
  erro,
  exigirCtx,
  ok,
  type Resultado,
} from "../port/index.ts";

/** O pedido de alteração. `valor: null` repõe a omissão. */
export interface AlteracaoDeDefinicao {
  readonly chave: string;
  readonly valor: ValorDaDefinicao | null;
  /** A versão que quem altera leu; 0 se a loja nunca escolheu. */
  readonly versao: number;
}

export interface OperacoesDasDefinicoes {
  listar(ctx: Ctx): Promise<Resultado<{ readonly itens: readonly DefinicaoDaLoja[] }>>;
  alterar(ctx: Ctx, alteracao: AlteracaoDeDefinicao): Promise<Resultado<DefinicaoDaLoja>>;
}

/** Uma versão nova. Zero linhas: outra gravação chegou primeiro. */
export const SQL_GRAVAR_DEFINICAO = `
  INSERT INTO platform.tenant_settings (tenant_id, chave, versao, valor, actor_type, actor_id)
  VALUES ($1, $2, $3, $4::jsonb, 'owner', $5)
  ON CONFLICT (tenant_id, chave, versao) DO NOTHING
  RETURNING versao
`;

async function lerUma(cliente: ClienteSql, tenantId: string, definicao: Definicao): Promise<DefinicaoDaLoja> {
  const [lida] = await lerDefinicoes(cliente, tenantId, [definicao]);
  if (lida === undefined) throw new Error("a leitura de uma definicao devolve sempre uma");
  return lida;
}

/** As operações, sobre a transacção de tenant de quem as monta. */
export function operacoesDasDefinicoes(
  comTenant: ComTenant,
  meiosOferecidos: readonly MeioDePagamento[] = [],
  prazoDaLoja = false,
): OperacoesDasDefinicoes {
  const temLeitor = (chave: string): boolean => {
    // KAM-398. O numerário só tem prazo se se puder escolher; os outros dois também cobram a
    // encomenda em que ninguém perguntou pelo meio.
    const doPrazo = meioDoPrazo(chave);
    if (doPrazo !== undefined) {
      return prazoDaLoja && (!doPrazo.startsWith("numerario") || meiosOferecidos.includes(doPrazo));
    }
    const meio = meioDaDefinicao(chave);
    return meio === undefined || meiosOferecidos.includes(meio);
  };
  const servidas = CATALOGO.filter((d) => temLeitor(d.chave));
  return {
    async listar(ctx) {
      const { tenantId } = exigirCtx(ctx);
      return ok({ itens: await comTenant(tenantId, (cliente) => lerDefinicoes(cliente, tenantId, servidas)) });
    },

    async alterar(ctx, { chave, valor, versao }) {
      const { tenantId, actor } = exigirCtx(ctx);
      const definicao = definicaoDe(chave);
      if (actor.kind !== "dono" || definicao === undefined || !temLeitor(chave)) return erro("VALIDATION_ERROR");
      if (valor !== null && !valorAceite(definicao, valor)) return erro("VALIDATION_ERROR");
      return comTenant(tenantId, async (cliente) => {
        const antes = await lerUma(cliente, tenantId, definicao);
        if (antes.versao !== versao) return conflito(antes);
        // Gravar o que já lá está não é uma alteração, e não deixa uma linha no registo.
        const mesma = valor === null ? !antes.daLoja && !antes.foraDoCatalogo : antes.daLoja && antes.valor === valor;
        if (mesma) return ok(antes);
        // `null` repõe a omissão, que também pode ser «sim»: mas essa já valia sem conta, e não activa nada.
        const meio = meioDaDefinicao(chave);
        if (meio !== undefined && valor === true && !(await meiosComConta(cliente, tenantId)).includes(meio)) {
          return erro("NOT_FOUND");
        }
        const { rows } = await cliente.query(SQL_GRAVAR_DEFINICAO, [
          tenantId,
          chave,
          versao + 1,
          valor === null ? null : JSON.stringify(valor),
          actor.id,
        ]);
        const agora = await lerUma(cliente, tenantId, definicao);
        return rows.length === 0 ? conflito(agora) : ok(agora);
      });
    },
  };
}
