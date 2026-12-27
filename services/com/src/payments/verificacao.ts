/**
 * As duas verificações dos pagamentos que correm com hora (KAM-533), e o que cada uma põe à frente de uma pessoa.
 *
 * ```text
 * registo    uma vez por dia. As cadeias e as projecções de todas as cobranças, com ou sem encomenda, e se o último elo
 *            visto na véspera ainda lá está
 * anomalias  de quinze em quinze minutos. O motor do KAM-060, uma loja de cada vez
 * ```
 *
 * **Encontrar uma anomalia não é falhar**: a volta correu bem, e a anomalia fica na `platform.payment_anomalies` até uma
 * pessoa a ver. Falhar é não ter conseguido ler ou guardar, e essa volta não conta para a hora da última que correu bem.
 *
 * Com `contar`, as duas só lêem: dizem quantas anomalias acendiam, e não gravam nada.
 */

import {
  SQL_ELOS_PARTIDOS,
  SQL_PROJECCOES_DIVERGENTES,
  verificarLedgerDiariamente,
} from "@kamba/core-ts/pagamentos";

import { abrirAnomalia, correrMotorDeAnomalias, type ClienteDeLeitura } from "./anomalias.ts";

export const VERIFICACOES = ["registo", "anomalias"] as const;
export type Verificacao = (typeof VERIFICACOES)[number];

/** Corre o trabalho numa transacção própria: uma consulta que falha não estraga as seguintes. */
export type NoLote = <T>(trabalho: (bd: ClienteDeLeitura) => Promise<T>) => Promise<T>;

export interface Volta {
  /** Quantas anomalias se viram, por tipo. */
  readonly vistas: ReadonlyMap<string, number>;
  /** Quantas leituras ou lojas falharam. */
  readonly falhas: number;
}

export interface OpcoesDaVolta {
  /** Só lê: não grava anomalias, provas, sinais nem a hora da volta. */
  readonly contar: boolean;
  /** O que falhou, para o registo de quem chama. Sem a loja: o registo não a leva. */
  falhou(erro: unknown): void;
}

/** O registo partido é o mais grave que há aqui: já não se sabe o que foi pago. */
export const GRAVIDADE_DO_REGISTO = 5;

/** O elo que a volta anterior viu no fim da cadeia, e que já não está lá ou já não é o mesmo. */
export const SQL_ELOS_DESAPARECIDOS = `
  SELECT p.tenant_id, p.charge_id, p.event_id || '.' || encode(p.row_hash, 'hex') AS elo
    FROM platform.payment_ledger_proofs p
   WHERE NOT EXISTS (SELECT 1 FROM platform.payment_events e
                      WHERE e.id = p.event_id AND e.charge_id = p.charge_id AND e.row_hash = p.row_hash)
   ORDER BY p.charge_id
`;

/**
 * O que está escrito hoje nos elos partidos, por cobrança. Um elo mexido outra vez, ou mais um, dá outra marca: quem viu a
 * primeira alteração não viu a segunda. A `verify_ledger_chain` compara cada elo com o anterior tal como está guardado, e
 * por isso só traz os que foram mexidos, e não os que vêm a seguir.
 */
export const SQL_MARCA_DOS_ELOS = `
  SELECT e.charge_id, encode(sha256(convert_to(string_agg(e::text, chr(31) ORDER BY e.id), 'UTF8')), 'hex') AS marca
    FROM platform.payment_events e
   WHERE e.id = ANY($1::bigint[])
   GROUP BY e.charge_id
`;

/**
 * Guarda o fim de cada cadeia. Uma prova que já não bate só avança com a anomalia dela aberta: antes disso, é a única coisa
 * que mostra o que desapareceu; depois, ficar parada deixava sem prova o que entrasse a seguir.
 */
export const SQL_GUARDAR_PROVAS = `
  INSERT INTO platform.payment_ledger_proofs AS p (charge_id, tenant_id, event_id, row_hash)
  SELECT h.charge_id, h.tenant_id, h.event_id, h.row_hash FROM platform.v_payment_ledger_heads h
  ON CONFLICT (charge_id) DO UPDATE SET event_id = EXCLUDED.event_id, row_hash = EXCLUDED.row_hash, provada_at = now()
   WHERE (p.event_id, p.row_hash) IS DISTINCT FROM (EXCLUDED.event_id, EXCLUDED.row_hash)
     AND (EXISTS (SELECT 1 FROM platform.payment_events e
                   WHERE e.id = p.event_id AND e.charge_id = p.charge_id AND e.row_hash = p.row_hash)
          OR EXISTS (SELECT 1 FROM platform.payment_anomalies a
                      WHERE a.tenant_id = p.tenant_id
                        AND a.chave = 'elo_desaparecido:' || p.charge_id || ':' || p.event_id || '.' || encode(p.row_hash, 'hex')))
`;

/** As do registo que alguém já viu e que esta volta não encontrou: se voltarem, é outra vez, e aparecem. */
export const SQL_PASSARAM = `
  UPDATE platform.payment_anomalies
     SET passou_at = now()
   WHERE tipo IN ('cadeia_partida', 'projeccao_divergente', 'elo_desaparecido')
     AND vista_at IS NOT NULL AND passou_at IS NULL AND chave <> ALL($1::text[])
`;

export const SQL_MARCAR_VOLTA = `
  UPDATE platform.payment_checks
     SET ultima_at = now(), ultima_ok_at = CASE WHEN $2 THEN now() ELSE ultima_ok_at END
   WHERE verificacao = $1
`;

/**
 * As lojas com cobranças: sem nenhuma, o motor não tem o que ler. Também não vê avisos falsos a uma conta que não cobrou
 * nada nos últimos trinta dias (R-02), porque é pela cobrança que sabe de que loja é a conta.
 */
export const SQL_LOJAS_COM_COBRANCAS = "SELECT DISTINCT tenant_id FROM platform.payment_charges ORDER BY tenant_id";

interface Achado {
  readonly tipo: string;
  readonly tenantId: string | null;
  readonly chargeId: string;
  readonly chave: string;
}

export async function verificarRegisto(noLote: NoLote, opcoes: OpcoesDaVolta): Promise<Volta> {
  let falhas = 0;
  // Conta-se aqui, com o erro inteiro: o relatório do *ledger* só guarda a frase dele.
  const naBase = async <T>(trabalho: (bd: ClienteDeLeitura) => Promise<T>): Promise<T> => {
    try {
      return await noLote(trabalho);
    } catch (erro) {
      falhas += 1;
      opcoes.falhou(erro);
      throw erro;
    }
  };
  const ler = async (sql: string, valores: readonly unknown[] = []) => (await naBase((bd) => bd.query(sql, valores))).rows;

  const desaparecidos = await ler(SQL_ELOS_DESAPARECIDOS).catch(() => []);
  const relatorio = await verificarLedgerDiariamente({
    leitura: {
      elosPartidos: async () =>
        (await ler(SQL_ELOS_PARTIDOS)).map((l) => ({
          chargeId: String(l["charge_id"]),
          eventId: BigInt(String(l["event_id"])),
          sequencia: Number(l["sequencia"]),
          falha: String(l["falha"]),
        })),
      projeccoes: async () =>
        (await ler(SQL_PROJECCOES_DIVERGENTES)).map((l) => ({
          chargeId: String(l["charge_id"]),
          projectado: String(l["projectado"]),
          reconstruido: String(l["reconstruido"]),
        })),
      // shortcut: a âncora não sai do servidor, e as cabeças guardam-se na base sem passar por aqui (`SQL_GUARDAR_PROVAS`):
      // todas em memória eram 500 MiB com 150 000 cobranças. Rever com o destino do KAM-079.
      cabecas: () => Promise.resolve([]),
    },
    armazenamento: { put: () => Promise.resolve() },
  });
  const partidas = relatorio.elosPartidos.map((e) => String(e.eventId));
  const marcas = partidas.length === 0 ? [] : await ler(SQL_MARCA_DOS_ELOS, [partidas]).catch(() => []);

  const achados = new Map<string, Achado>();
  const juntar = (tipo: string, chargeId: string, que: string, tenantId: string | null = null): void => {
    const chave = `${tipo}:${chargeId}:${que}`;
    achados.set(chave, { tipo, tenantId, chargeId, chave });
  };
  for (const m of marcas) juntar("cadeia_partida", String(m["charge_id"]), String(m["marca"]));
  for (const p of relatorio.projeccoesDivergentes) juntar("projeccao_divergente", p.chargeId, `${p.projectado}.${p.reconstruido}`);
  for (const l of desaparecidos) juntar("elo_desaparecido", String(l["charge_id"]), String(l["elo"]), String(l["tenant_id"]));

  const vistas = new Map<string, number>();
  for (const a of achados.values()) {
    vistas.set(a.tipo, (vistas.get(a.tipo) ?? 0) + 1);
    if (opcoes.contar) continue;
    // Sem janela: já vista, não volta enquanto cada volta a encontrar igual.
    // Uma que não se guardou já está contada nas falhas, e as outras continuam.
    await naBase((bd) => abrirAnomalia(bd, { ...a, gravidade: GRAVIDADE_DO_REGISTO, sinalId: null, janela: null })).catch(() => {});
  }
  if (!opcoes.contar) {
    // Só o que se leu bem é que se sabe que passou.
    if (falhas === 0) await naBase((bd) => bd.query(SQL_PASSARAM, [[...achados.keys()]])).catch(() => {});
    // No fim: uma prova só avança depois de aberta a anomalia que ela mostrou.
    await naBase((bd) => bd.query(SQL_GUARDAR_PROVAS)).catch(() => {});
  }
  return fechar("registo", noLote, { vistas, falhas }, opcoes);
}

export async function procurarAnomalias(noLote: NoLote, agora: Date, opcoes: OpcoesDaVolta): Promise<Volta> {
  const vistas = new Map<string, number>();
  let falhas = 0;
  const lojas = (await noLote((bd) => bd.query(SQL_LOJAS_COM_COBRANCAS))).rows;
  for (const { tenant_id: loja } of lojas) {
    const tenantId = String(loja);
    try {
      const { sinais } = await noLote((bd) =>
        correrMotorDeAnomalias({ bd, tenantId, agora, semEscrita: opcoes.contar }),
      );
      for (const s of sinais) vistas.set(s.regra, (vistas.get(s.regra) ?? 0) + 1);
    } catch (erro) {
      falhas += 1;
      opcoes.falhou(erro);
    }
  }
  return fechar("anomalias", noLote, { vistas, falhas }, opcoes);
}

async function fechar(qual: Verificacao, noLote: NoLote, volta: Volta, opcoes: OpcoesDaVolta): Promise<Volta> {
  if (!opcoes.contar) await noLote((bd) => bd.query(SQL_MARCAR_VOLTA, [qual, volta.falhas === 0]));
  return volta;
}
