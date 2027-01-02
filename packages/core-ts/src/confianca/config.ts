/**
 * Confiança gradual — a configuração versionada (KAM-096).
 *
 * Os tectos de cada nível e os patamares de histórico que fazem um tenant
 * subir são **proposta**: nenhum foi medido, e o bloco do KAM-096 escreve-os
 * todos como «propostas a calibrar». Vivem aqui, num objecto com versão, e não
 * em constantes soltas nem num `CHECK` de coluna: calibrar é mudar este
 * ficheiro e subir a `versao`, e a versão vai em cada linha de `trust_level`
 * (`versao_config`) — um tecto que não diz de que configuração veio não se
 * audita. É o padrão do `VERSAO_DA_POLITICA` da retenção.
 *
 * Cada valor guarda a `origem` (`proposta` ou `calibrado`) e o `calibradoEm`
 * (critério 8): a `tabelaDeLimites` devolve-os em linhas, que é a forma que o
 * relatório do Piloto lê para comparar o previsto com o observado.
 */

/** Os três níveis do critério 1. Domínio de `trust_level.nivel`. */
export const NIVEIS_DE_CONFIANCA = [0, 1, 2] as const;
export type NivelDeConfianca = (typeof NIVEIS_DE_CONFIANCA)[number];

/** De onde vem um valor da configuração. */
export const ORIGENS_DO_VALOR = ["proposta", "calibrado"] as const;
export type OrigemDoValor = (typeof ORIGENS_DO_VALOR)[number];

export interface ValorConfigurado<T> {
  readonly valor: T;
  readonly origem: OrigemDoValor;
  /** Data ISO (`AAAA-MM-DD`) da calibração. `null` enquanto for `proposta`. */
  readonly calibradoEm: string | null;
  /** O sítio do canon de onde o número saiu. */
  readonly fonte: string;
}

export interface ConfiguracaoDoNivel {
  /** O tecto por pedido, em unidade menor (cêntimos de AOA). */
  readonly tectoPedidoMinor: ValorConfigurado<bigint>;
  /** Quanto os clientes podem ter pago e ainda não recebido, em unidade menor (KAM-676). */
  readonly porEntregarMinor: ValorConfigurado<bigint>;
  /** O recálculo pode pôr uma loja neste nível? Falso fecha o nível a todas, e quem lá está desce. */
  readonly atribuivel: boolean;
}

export interface PatamaresDeHistorico {
  /** Pedidos elegíveis para subir ao nível. */
  readonly pedidosParaSubir: ValorConfigurado<number>;
  /** Compradores distintos entre esses pedidos. */
  readonly compradoresDistintos: ValorConfigurado<number>;
  /** A janela móvel em que os pedidos contam, em dias. */
  readonly janelaMovelDias: ValorConfigurado<number>;
  /** A janela anti-fraude depois da entrega, em dias: só conta quem a passou sem disputa. */
  readonly janelaAntiFraudeDias: ValorConfigurado<number>;
  /** O valor mínimo de um pedido que conta, em unidade menor. */
  readonly valorMinimoMinor: ValorConfigurado<bigint>;
}

export interface ConfiguracaoDaConfianca {
  /** `AAAA-MM-DD.N`; a forma do `trust_level_versao_config_ck`. */
  readonly versao: string;
  readonly niveis: Readonly<Record<NivelDeConfianca, ConfiguracaoDoNivel>>;
  /** Do nível 0 ao 1. */
  readonly patamares: PatamaresDeHistorico;
  /** Do nível 1 ao 2, além da visita à loja (KAM-439). Próprios: calibrar uns não mexe nos outros. */
  readonly patamaresDoNivel2: PatamaresDeHistorico;
}

const BLOCO = "specs/EPIC-09 bloco KAM-096";
/** As 20 vendas são do fundador (2027-01-02); o resto é leitura nossa. Sem medição por trás: calibram-se no Piloto, e continuam `proposta`. */
const DECISAO_DO_NIVEL_2 = "specs/tickets/KAM-439.md, decisões do fundador de 2026-12-23 e 2027-01-02";

const DECISAO_DO_POR_ENTREGAR = "specs/tickets/KAM-676.md, decisão do fundador de 2027-01-02";
const PROPOSTA_DO_POR_ENTREGAR = "specs/tickets/KAM-676.md";

function proposta<T>(valor: T, fonte: string = BLOCO): ValorConfigurado<T> {
  return { valor, origem: "proposta", calibradoEm: null, fonte };
}

/**
 * A configuração em vigor. **Todos os valores são proposta.**
 *
 * O nível 0 é o «menor dos dois» do Contexto do bloco: o tecto K1 (150 000 Kz)
 * e o limite do `ManualProvider` (50 000 Kz, `../docs/tecnica/04` §4.2 M-2), e
 * é o mesmo valor do `valor_max_pedido_minor` do plano `free` em
 * `registry/plans.yaml`. Os 5 pedidos, os 30 dias e os 10 000 Kz são do
 * critério 3; os 3 compradores distintos são o endurecimento que o critério 4
 * propõe; os 14 dias são a janela anti-fraude do critério 3.
 *
 * O nível 2 pede uma visita registada à loja e 20 pedidos a 10 compradores em 60 dias. A janela anti-fraude e o valor
 * mínimo são os do nível 1, que é a leitura proposta no KAM-439. A visita regista-a uma pessoa da KAMBÁ e confirma-a
 * outra (KAM-677), e a base também a exige, no `trust_level_guardar`.
 */
export const CONFIGURACAO_DA_CONFIANCA: ConfiguracaoDaConfianca = {
  versao: "2027-01-02.3",
  niveis: {
    0: { tectoPedidoMinor: proposta(5_000_000n), porEntregarMinor: proposta(25_000_000n, DECISAO_DO_POR_ENTREGAR), atribuivel: true },
    1: { tectoPedidoMinor: proposta(15_000_000n), porEntregarMinor: proposta(50_000_000n, PROPOSTA_DO_POR_ENTREGAR), atribuivel: true },
    2: { tectoPedidoMinor: proposta(50_000_000n), porEntregarMinor: proposta(200_000_000n, PROPOSTA_DO_POR_ENTREGAR), atribuivel: true },
  },
  patamares: {
    pedidosParaSubir: proposta(5),
    compradoresDistintos: proposta(3),
    janelaMovelDias: proposta(30),
    janelaAntiFraudeDias: proposta(14),
    valorMinimoMinor: proposta(1_000_000n),
  },
  patamaresDoNivel2: {
    pedidosParaSubir: proposta(20, DECISAO_DO_NIVEL_2),
    compradoresDistintos: proposta(10, DECISAO_DO_NIVEL_2),
    // shortcut: 60 + 14 dias ficam a 16 dos 90 em que se apaga o recibo que dá a independência (`events_consumed`); revê-se ao alargar.
    janelaMovelDias: proposta(60, DECISAO_DO_NIVEL_2),
    janelaAntiFraudeDias: proposta(14),
    valorMinimoMinor: proposta(1_000_000n),
  },
};

export class ConfiguracaoInvalidaError extends Error {
  override readonly name = "ConfiguracaoInvalidaError";
}

const VERSAO = /^[0-9]{4}-[0-9]{2}-[0-9]{2}\.[0-9]+$/;
const DATA = /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/;

function origemCoerente(nome: string, v: ValorConfigurado<unknown>): void {
  if (v.origem === "proposta" && v.calibradoEm !== null) {
    throw new ConfiguracaoInvalidaError(`${nome}: uma proposta nao tem data de calibracao`);
  }
  if (v.origem === "calibrado" && (v.calibradoEm === null || !DATA.test(v.calibradoEm))) {
    throw new ConfiguracaoInvalidaError(`${nome}: um valor calibrado tem a data AAAA-MM-DD`);
  }
}

function inteiroPositivo(nome: string, v: ValorConfigurado<number>): void {
  origemCoerente(nome, v);
  if (!Number.isSafeInteger(v.valor) || v.valor <= 0) {
    throw new ConfiguracaoInvalidaError(`${nome}: tem de ser um inteiro positivo`);
  }
}

/**
 * Recusa uma configuração que a base recusaria, ou que subiria sem sentido.
 *
 * Os tectos são inteiros positivos e **crescem** com o nível — um nível acima
 * com tecto menor era uma subida que limitava mais —, e a janela móvel é
 * maior do que a anti-fraude: com as duas iguais, nenhum pedido maduro cabia na janela.
 */
export function validarConfiguracao(c: ConfiguracaoDaConfianca): ConfiguracaoDaConfianca {
  if (!VERSAO.test(c.versao)) {
    throw new ConfiguracaoInvalidaError(`versao '${c.versao}': a forma e AAAA-MM-DD.N`);
  }
  let anterior = 0n;
  let porEntregarAnterior = 0n;
  for (const n of NIVEIS_DE_CONFIANCA) {
    const t = c.niveis[n].tectoPedidoMinor;
    origemCoerente(`nivel ${n}`, t);
    if (typeof t.valor !== "bigint" || t.valor <= anterior) {
      throw new ConfiguracaoInvalidaError(`nivel ${n}: o tecto e positivo e maior do que o do nivel abaixo`);
    }
    anterior = t.valor;
    const p = c.niveis[n].porEntregarMinor;
    origemCoerente(`nivel ${n}, por entregar`, p);
    if (typeof p.valor !== "bigint" || p.valor < t.valor || p.valor <= porEntregarAnterior) {
      throw new ConfiguracaoInvalidaError(`nivel ${n}: o limite por entregar leva pelo menos uma encomenda, e cresce com o nível`);
    }
    porEntregarAnterior = p.valor;
  }
  patamaresValidos("patamares", c.patamares);
  patamaresValidos("patamaresDoNivel2", c.patamaresDoNivel2);
  return c;
}

function patamaresValidos(nome: string, p: PatamaresDeHistorico): void {
  inteiroPositivo(`${nome}.pedidosParaSubir`, p.pedidosParaSubir);
  inteiroPositivo(`${nome}.compradoresDistintos`, p.compradoresDistintos);
  inteiroPositivo(`${nome}.janelaMovelDias`, p.janelaMovelDias);
  inteiroPositivo(`${nome}.janelaAntiFraudeDias`, p.janelaAntiFraudeDias);
  origemCoerente(`${nome}.valorMinimoMinor`, p.valorMinimoMinor);
  if (p.valorMinimoMinor.valor <= 0n) {
    throw new ConfiguracaoInvalidaError(`${nome}.valorMinimoMinor: tem de ser positivo`);
  }
  if (p.compradoresDistintos.valor > p.pedidosParaSubir.valor) {
    throw new ConfiguracaoInvalidaError(`${nome}.compradoresDistintos: nao pode exceder os pedidos para subir`);
  }
  if (p.janelaMovelDias.valor <= p.janelaAntiFraudeDias.valor) {
    throw new ConfiguracaoInvalidaError(`${nome}.janelaMovelDias: tem de exceder a janela anti-fraude`);
  }
}

/** Uma linha da tabela de limites com origem (critério 8). */
export interface LinhaDeLimite {
  readonly chave: string;
  readonly valor: string;
  readonly origem: OrigemDoValor;
  readonly calibradoEm: string | null;
  readonly fonte: string;
}

/** A configuração em linhas, para o relatório do Piloto. Os montantes em unidade menor. */
export function tabelaDeLimites(c: ConfiguracaoDaConfianca = CONFIGURACAO_DA_CONFIANCA): readonly LinhaDeLimite[] {
  const linha = (chave: string, v: ValorConfigurado<bigint | number>): LinhaDeLimite => ({
    chave,
    valor: String(v.valor),
    origem: v.origem,
    calibradoEm: v.calibradoEm,
    fonte: v.fonte,
  });
  const patamares = (prefixo: string, p: PatamaresDeHistorico): readonly LinhaDeLimite[] => [
    linha(`${prefixo}pedidos_para_subir`, p.pedidosParaSubir),
    linha(`${prefixo}compradores_distintos`, p.compradoresDistintos),
    linha(`${prefixo}janela_movel_dias`, p.janelaMovelDias),
    linha(`${prefixo}janela_anti_fraude_dias`, p.janelaAntiFraudeDias),
    linha(`${prefixo}valor_minimo_minor`, p.valorMinimoMinor),
  ];
  return [
    ...NIVEIS_DE_CONFIANCA.map((n) => linha(`nivel_${n}.tecto_pedido_minor`, c.niveis[n].tectoPedidoMinor)),
    ...NIVEIS_DE_CONFIANCA.map((n) => linha(`nivel_${n}.por_entregar_minor`, c.niveis[n].porEntregarMinor)),
    ...patamares("", c.patamares),
    ...patamares("nivel_2.", c.patamaresDoNivel2),
  ];
}
