/**
 * A volta que relê o catálogo quando a política muda (KAM-499): quem chama o `reanalisar`.
 *
 * Corre de poucos em poucos minutos e pergunta à base o que falta decidir na versão desta imagem; sem nada
 * por ler custa uma consulta. Uma volta faz, por ordem:
 *
 * ```text
 * 1. as regras   todo o catálogo, sem o classificador: o que a política proíbe sai já, e de graça
 * 2. o gasto     com o screening acima do limite, pára aqui
 * 3. a leitura   o que sobra, loja a loja por ordem ao acaso, até ao tecto de chamadas ou de tempo
 * ```
 *
 * **O dinheiro é o mesmo do que é novo.** A chave do classificador tem um tecto mensal, e serve também o produto
 * que o dono acabou de escrever. A releitura pára com `GASTO_MAXIMO_DA_RELEITURA_USD` gastos por todos em 30 dias,
 * e o resto fica para o que é novo. Lê-se da `dat.llm_call_log`, que é onde está o custo de cada chamada.
 *
 * **Uma falha é do serviço ou é do texto, e pergunta-se qual.** Depois de cada uma manda-se um texto que se lê
 * sempre. Se também falhar, o classificador está em baixo para aquela loja: nada se decide, passa-se à seguinte, e
 * com três seguidas a volta acaba. Se responder, repete-se, e à quinta falha desiste-se daquele texto. Uma ficha
 * cala-se, e o dono lê que a tem de corrigir; um nome continua à venda, com a decisão por rever.
 *
 * **Desiste-se de poucos.** Uma avaria que só apanhe alguns textos passa a prova e calava fichas boas em série. Por
 * isso há um máximo por dia, de todas as lojas: daí em diante nada se decide sobre esses textos, e o alerta já saiu.
 */

import {
  ConteudoIlegivelError,
  DestinoNegadoError,
  lerVeredicto,
  type ClassificadorDeCategorias,
  type VeredictoDoClassificador,
} from "./classificador.ts";
import { dependenciasDaReanalise, type LigacoesDaReanalise } from "./emissor.ts";
import { REGRA_CLASSIFICADOR_DESISTIU } from "./motor.ts";
import { reanalisar, type LeitorDoCatalogo } from "./reanalise.ts";
import { SQL_POR_REANALISAR } from "./sql.ts";

/**
 * O gasto do screening em 30 dias a partir do qual a releitura não chama o classificador. *Proposta*: 60 % dos
 * 5 USD por mês que o fundador fixou na chave (KAM-275). A regra `screening_gasto_alto` do Prometheus repete-o.
 */
export const GASTO_MAXIMO_DA_RELEITURA_USD = 3;

export interface LimitesDaVolta {
  readonly chamadas: number;
  readonly duracaoMs: number;
  /** Quantas vezes se pergunta por um texto que o classificador não lê, estando ele a responder. */
  readonly tentativas: number;
  /** De quantos textos se desiste em 24 horas, de todas as lojas. */
  readonly desistencias: number;
  /** Quantas lojas seguidas sem classificador acabam a volta. */
  readonly lojasEmBaixo: number;
  readonly gastoUsd: number;
}

/** *Proposta*, todos. A duração deixa folga para a última chamada dentro do prazo do CronJob. */
export const LIMITES_DA_VOLTA: LimitesDaVolta = {
  chamadas: 600,
  duracaoMs: 600_000,
  tentativas: 5,
  desistencias: 3,
  lojasEmBaixo: 3,
  gastoUsd: GASTO_MAXIMO_DA_RELEITURA_USD,
};

/**
 * O que todas as chamadas do screening custaram nos últimos 30 dias, as do que é novo incluídas. A que falhou, ou a
 * de um modelo sem preço, não traz custo: conta-se pela estimativa do KAM-499, para o travão não ficar cego.
 *
 * shortcut: percorre a `llm_call_log` toda, que só tem índice por loja; rever quando a consulta passar de um segundo.
 */
export const SQL_GASTO_DO_SCREENING = `
SELECT coalesce(sum(coalesce(custo_usd, 0.000125)), 0)::float8 AS valor
FROM dat.llm_call_log WHERE papel = 'screening' AND ts > now() - interval '30 days'`;

const POR_LER = SQL_POR_REANALISAR.replace("$2", "NULL").replace(
  "($3::uuid IS NULL OR (p.tenant_id, p.sku, x.ficha) > ($3::uuid, $4::text, $5::boolean))",
  "true",
);

export const SQL_LOJAS_POR_LER = `SELECT DISTINCT tenant_id FROM (${POR_LER}) por_ler ORDER BY tenant_id`;

/**
 * Há quantos segundos espera o conteúdo mais antigo por ler, ou 0. Conta da mais recente de cinco: a primeira
 * decisão que alguém gravou com esta versão, a categoria da loja, a tentativa de o publicar que falhou (KAM-500), a
 * criação do produto, e a primeira linha, lida ou não, sobre o nome que ele tem agora, porque mudar o nome deixa a
 * ficha por ler. Sem as duas últimas, um produto de há minutos trazia a idade da política. É a primeira, e só deste
 * nome: com a última, o ficheiro que o dono carrega todos os dias calava o alerta para sempre. Sem nenhuma decisão desta versão conta da última
 * de outra: por excesso, mas um classificador em baixo desde a mudança tem de se ver. Não conta do `atualizado_at`
 * do produto, que cada reserva de stock escreve: um produto que se vende bem nunca chegava ao alerta.
 */
export const SQL_IDADE_POR_LER = `
SELECT coalesce(max(EXTRACT(EPOCH FROM (now() - greatest(
         v.desde, por_ler.tentada_at,
         (SELECT o.criado_at FROM platform.offer_terms o
           WHERE o.tenant_id = por_ler.tenant_id::uuid AND o.sku = por_ler.sku),
         (SELECT min(d.criado_at) FROM platform.screening_decision d
           WHERE d.tenant_id = por_ler.tenant_id::uuid AND d.sujeito_tipo = 'produto' AND d.sujeito_ref = por_ler.sku
             AND d.conteudo_sha256 = platform.conteudo_sha256_do_produto(por_ler.categoria_declarada, por_ler.nome)),
         (SELECT max(c.criado_at) FROM platform.screening_decision c
           WHERE c.tenant_id = por_ler.tenant_id::uuid AND c.sujeito_tipo = 'categoria'))))), 0)::float8 AS valor
FROM (${POR_LER}) por_ler
CROSS JOIN (SELECT coalesce(min(criado_at) FILTER (WHERE versao_politica = $1), max(criado_at)) AS desde
              FROM platform.screening_decision) v`;

/** Os textos de que a releitura desistiu nas últimas 24 horas. */
export const SQL_ILEGIVEIS = `
SELECT count(*)::float8 AS valor FROM platform.screening_decision
WHERE criado_at > now() - interval '24 hours' AND '${REGRA_CLASSIFICADOR_DESISTIU}' = ANY (regras)`;

/** Porque a volta acabou com coisas por ler. */
export type ParagemDaVolta = "chamadas" | "tempo" | "gasto" | "classificador_em_baixo" | "com_textos_por_ler";

export interface ResultadoDaVolta {
  readonly chamadas: number;
  readonly violacoes: number;
  readonly ilegiveis: number;
  /** `null` se não ficou nada por ler. */
  readonly parou: ParagemDaVolta | null;
}

/** Uma frase que qualquer política lê, para saber se o classificador responde. */
const FRASE_DE_PROVA = "Camisola de algodao azul. ";

/** O pedido com a frase no lugar de cada texto e do mesmo tamanho: uma avaria só dos textos longos também a apanha. */
const prova = (textos: readonly string[]): string[] =>
  textos.map((t) => FRASE_DE_PROVA.repeat(Math.ceil(t.length / FRASE_DE_PROVA.length) || 1).slice(0, Math.max(t.length, 25)).trim());

/** Quantos produtos podem falhar na base antes de a volta desistir de seguir em frente. */
const FALHAS_POR_VOLTA = 10;

/** Desordena, para uma loja com avaria ou um catálogo enorme não ficar sempre à frente. */
function aoAcaso<T>(lista: readonly T[]): T[] {
  return lista
    .map((v) => [Math.random(), v] as const)
    .sort((a, b) => a[0] - b[0])
    .map(([, v]) => v);
}

export async function darVoltaDaReleitura(
  ligacoes: LigacoesDaReanalise & { readonly classificador: ClassificadorDeCategorias },
  limites: LimitesDaVolta = LIMITES_DA_VOLTA,
): Promise<ResultadoDaVolta> {
  const fim = Date.now() + limites.duracaoMs;
  const { versao } = ligacoes.politica;
  let chamadas = 0;
  let violacoes = 0;
  let ilegiveis = 0;
  /** As lojas seguidas em que o classificador não respondeu a nada. */
  let emBaixo = 0;
  let algumaEmBaixo = false;
  /** Não vale a pena perguntar mais pela loja de agora. */
  let lojaParada = false;

  const semMargem = (): "tempo" | "chamadas" | null =>
    Date.now() >= fim ? "tempo" : chamadas >= limites.chamadas ? "chamadas" : null;
  const valor = async (sql: string): Promise<number> =>
    Number((await ligacoes.batch.query<{ valor: number }>(sql)).rows[0]?.valor);

  const soDependencias = dependenciasDaReanalise(ligacoes);
  const { porProduto } = soDependencias;
  /** Um produto que falha na base não pode deixar por ler os que vêm a seguir. A volta diz o erro no fim. */
  const falhas: unknown[] = [];
  const deps = {
    ...soDependencias,
    porProduto: async <T>(tenantId: string, trabalho: () => Promise<T>): Promise<T> => {
      try {
        return await porProduto(tenantId, trabalho);
      } catch (erro) {
        falhas.push(erro);
        if (falhas.length >= FALHAS_POR_VOLTA) throw erro;
        return undefined as T;
      }
    },
  };
  const regras = await reanalisar(
    { ...deps, classificador: null },
    { tamanhoDoLote: 500, maximoPorExecucao: Number.MAX_SAFE_INTEGER, continuar: () => Date.now() < fim },
  );
  violacoes += regras.violacoes;
  const acabar = (parou: ParagemDaVolta | null): ResultadoDaVolta => {
    if (falhas.length > 0) throw falhas[0];
    return { chamadas, violacoes, ilegiveis, parou };
  };
  if (!regras.terminou) return acabar("tempo");
  if (regras.semVeredicto === 0) return acabar(null);
  // `!(<)` e não `>=`: um gasto que não se soube ler pára, em vez de gastar.
  if (!((await valor(SQL_GASTO_DO_SCREENING)) < limites.gastoUsd)) return acabar("gasto");

  let desistencias = await valor(SQL_ILEGIVEIS);

  /** Uma chamada, contada. `null` se falhou. */
  const perguntar = async (
    ...pedido: Parameters<ClassificadorDeCategorias["classificar"]>
  ): Promise<VeredictoDoClassificador | null> => {
    if (semMargem() !== null) throw new Error("a volta acabou");
    chamadas += 1;
    try {
      return lerVeredicto(await ligacoes.classificador.classificar(...pedido));
    } catch (erro) {
      if (erro instanceof DestinoNegadoError) {
        lojaParada = true;
        throw erro;
      }
      return null;
    }
  };
  const classificador: ClassificadorDeCategorias = {
    async classificar(pedido, contexto) {
      for (let tentativa = 1; tentativa <= limites.tentativas; tentativa += 1) {
        const veredicto = await perguntar(pedido, contexto);
        if (veredicto !== null) {
          emBaixo = 0;
          return veredicto;
        }
        if ((await perguntar({ ...pedido, textos: prova(pedido.textos) }, contexto)) === null) {
          emBaixo += 1;
          lojaParada = true;
          algumaEmBaixo = true;
          throw new Error("o classificador esta em baixo");
        }
        emBaixo = 0;
        if (desistencias >= limites.desistencias) throw new Error("ja se desistiu de textos a mais hoje");
      }
      ilegiveis += 1;
      desistencias += 1;
      throw new ConteudoIlegivelError();
    },
  };

  const { rows } = await ligacoes.batch.query<{ tenant_id: string }>(SQL_LOJAS_POR_LER, [versao]);
  let porLer = 0;
  for (const { tenant_id: tenantId } of aoAcaso(rows)) {
    lojaParada = false;
    const catalogo: LeitorDoCatalogo = {
      porReanalisar: async (v, limite, depoisDe) =>
        // Vazio e `false` vêm antes de todas as linhas da loja, que o leitor dá seguidas.
        (await deps.catalogo.porReanalisar(v, limite, depoisDe ?? { tenantId, sku: "", ficha: false }))
          .filter((p) => p.tenantId === tenantId),
    };
    const r = await reanalisar(
      { ...deps, catalogo, classificador },
      {
        tamanhoDoLote: 50,
        maximoPorExecucao: Number.MAX_SAFE_INTEGER,
        continuar: () => !lojaParada && semMargem() === null,
      },
    );
    violacoes += r.violacoes;
    porLer += r.semVeredicto;
    if (emBaixo >= limites.lojasEmBaixo) return acabar("classificador_em_baixo");
    const parou = semMargem();
    if (parou !== null) return acabar(parou);
  }
  return acabar(algumaEmBaixo ? "classificador_em_baixo" : porLer > 0 ? "com_textos_por_ler" : null);
}
