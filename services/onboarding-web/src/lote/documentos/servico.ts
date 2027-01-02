/**
 * A entrega e a avaliação dos documentos de uma loja nova, no processo de lote (KAM-531).
 *
 * ```text
 * estado     o que o dono vê: o que falta, o que entrou, o que tem de repetir, e a resposta
 * enviar     um ficheiro: antivírus, conversor isolado, leitura, cifra — e, com os quatro, a decisão
 * recorrer   o recurso do dono, uma vez por decisão
 * abrir      as páginas de um documento, para a pessoa da KAMBÁ que gastou a chave de uma vez só
 * avaliar    a categoria e o K1 de um registo; repetir não muda nada
 * ```
 *
 * **Quem chama já provou o que tinha a provar**: a rota interna exige a credencial do lote, e o
 * `onboarding-web` tira o registo da sessão do dono. Aqui o identificador é o do registo, e o tenant
 * sai dele, na base.
 *
 * **Um ficheiro de cada vez.** O processo é o que decide os pagamentos parados e os encerramentos de
 * todas as lojas: dois PDF grandes ao mesmo tempo não podem gastar-lhe a memória. Três esperam; ao
 * quarto diz-se que está ocupado, e a página volta a tentar sozinha. **E um só por registo**: quem mandar
 * vários ao mesmo tempo não enche a fila dos outros.
 */

import { createHash } from "node:crypto";

import {
  AntivirusIndisponivelError,
  ConversorIndisponivelError,
  TIPOS_DE_DOCUMENTO,
  detectarFormato,
  type FilaDeRevisao as FilaDoKyc,
  type MotivoDaRecusa,
  type Pagina,
  type Rasterizador,
  type Recebido,
  type ServicoKyc,
  type TipoDeDocumento,
} from "@kamba/core-ts/kyc";
import { RevisaoRecusadaError, escritorComFila, type ConjuntoSql, type ServicoDeRevisao } from "@kamba/core-ts/revisao";
import {
  EscritorSql,
  politicaCorrente,
  screen,
  type EscritorDeDecisoes,
  type LinhaDeDecisao,
} from "@kamba/core-ts/screening";
import { ArmazenamentoIndisponivelError, type StorageProvider } from "@kamba/core-ts/storage";
import { comTenant } from "@kamba/core-ts/tenant_guard";

import { classificadorPelaLista } from "./categoria.ts";
import { SQL_RECUSA_AUTOMATICA, aceita, estadoDoRegisto, lerRegisto, type EstadoDoRegisto } from "./estado.ts";

/** Quantos ficheiros um registo pode mandar, contando os que não se leram. *Proposta*. */
export const FICHEIROS_POR_REGISTO = 24;

/**
 * Quantos ficheiros do mesmo documento se aceitam sem se lerem, fora do que uma pessoa pediu (KAM-692). *Proposta*.
 * Três já bastam para ir a uma pessoa; sem este limite, as tentativas a mais gastavam o lugar dos outros documentos,
 * e o registo ficava por entregar sem ninguém o ver.
 */
export const ILEGIVEIS_POR_DOCUMENTO = FICHEIROS_POR_REGISTO / TIPOS_DE_DOCUMENTO.length;

/** Quantos ficheiros esperam pela vez, além do que se está a ler. *Proposta*. */
export const FICHEIROS_A_ESPERA = 3;

/**
 * Porque um ficheiro não entrou. `ocupado` e `mais_tarde` não são culpa dele. `limite` são tentativas a mais
 * numa hora; `esgotado`, ficheiros a mais neste registo, e isso não passa com o tempo. `chega`, a mais
 * deste documento, que uma pessoa vai ver. `demora`: a resposta não chegou a tempo, e o ficheiro pode ter entrado.
 */
export type RecusaDoFicheiro =
  | MotivoDaRecusa | "ja_recebido" | "limite" | "esgotado" | "chega" | "ocupado" | "mais_tarde" | "demora";

export type RespostaAoEnvio =
  | { readonly aceite: false; readonly motivo: RecusaDoFicheiro }
  | { readonly aceite: true; readonly legivel: boolean; readonly estado: EstadoDoRegisto };

export const SQL_GASTAR_CHAVE = `
  UPDATE platform.kyc_acesso a SET usado_at = clock_timestamp()
    FROM platform.kyc_check k
   WHERE a.token_sha256 = $1 AND a.usado_at IS NULL AND a.expira_at > clock_timestamp()
     AND k.id = a.verificacao_id AND k.tenant_id = a.tenant_id AND k.extraido_enc IS NOT NULL
  RETURNING k.tenant_id::text AS tenant_id, k.doc_ref, k.doc_tipo
`;

/** O que falta à categoria de um registo: a decisão, o caso que ela pede, ou a recusa. */
export const SQL_CATEGORIA_DO_REGISTO = `
  SELECT c.tenant_id::text AS tenant_id, c.fase, c.categoria_declarada AS categoria,
         d.decisao, d.origem, d.regras, d.versao_politica, d.conteudo_sha256, d.sujeito_ref,
         EXISTS (SELECT 1 FROM platform.review_case r
                  WHERE r.onboarding_id = c.id AND r.tipo = 'categoria') AS com_caso
    FROM platform.onboarding_case c
    LEFT JOIN LATERAL (SELECT s.* FROM platform.screening_decision s
                        WHERE s.onboarding_id = c.id AND s.sujeito_tipo = 'categoria'
                        ORDER BY (s.decisao = 'bloqueada') DESC, s.criado_at DESC, s.id DESC LIMIT 1) d ON true
   WHERE c.id = $1
`;

export const SQL_RECUSAR_PELA_CATEGORIA = `
  UPDATE platform.onboarding_case c SET fase = 'rejeitado' WHERE c.id = $1 AND c.fase = 'kyc_pendente'
     AND NOT EXISTS (SELECT 1 FROM platform.review_case r WHERE r.onboarding_id = c.id AND r.tipo = 'categoria') RETURNING c.id
`;

/**
 * O registo recusado mais recente com este NIF, sem outro vivo. O índice único do NIF só conhece os vivos;
 * o dono de um recusado precisa de lá voltar para ler porquê e recorrer. Um por provar não conta (KAM-662): o código
 * ia para o telefone dele, que pode estar errado ou ser de outra pessoa.
 */
export const SQL_RECUSADO_COM_O_NIF = `
  SELECT c.id::text AS id, c.fase FROM platform.onboarding_case c
   WHERE c.nif_hmac = ANY($1::bytea[]) AND c.fase NOT IN ('registo', 'otp_pendente', 'abandonado', 'cancelado')
   ORDER BY (c.fase = 'rejeitado'), c.fase_at DESC LIMIT 1
`;

/**
 * O registo que o dono deste NIF quer ver (KAM-538): o vivo, ou o último que acabou. Um que não confirmou o
 * telefone não conta, vivo ou abandonado: quem o abriu pode ter posto o NIF de outro, e escondia o do dono.
 */
export const SQL_ULTIMO_COM_O_NIF = `
  SELECT c.id::text AS id FROM platform.onboarding_case c
   WHERE c.nif_hmac = ANY($1::bytea[])
     AND c.fase NOT IN ('registo', 'otp_pendente') AND (c.fase <> 'abandonado' OR EXISTS (SELECT 1 FROM platform.kyc_check k WHERE k.onboarding_id = c.id))
   ORDER BY (c.fase IN ('rejeitado', 'cancelado', 'abandonado')), c.fase_at DESC LIMIT 1
`;

/** Só de um registo recusado sem que ninguém o visse. */
export const SQL_REABRIR = `
  UPDATE platform.onboarding_case c SET fase = 'kyc_pendente'
   WHERE c.id = $1 AND c.fase = 'rejeitado' AND ${SQL_RECUSA_AUTOMATICA}
  RETURNING c.id
`;
export const SQL_PARA_REVISAO = `
  UPDATE platform.onboarding_case SET fase = 'em_revisao' WHERE id = $1 AND fase = 'kyc_pendente'
`;

/** Um documento aberto para uma pessoa da KAMBÁ: só píxeis. */
export interface DocumentoAberto {
  readonly tipo: TipoDeDocumento;
  readonly paginas: readonly Pagina[];
}

export interface OpcoesDosDocumentos {
  readonly lote: ConjuntoSql;
  /** Como `kamba_app`: a decisão automática da categoria só essa ligação a escreve, sob a RLS da loja. */
  readonly app: ConjuntoSql;
  readonly kyc: Pick<ServicoKyc, "receber" | "decidir">;
  readonly revisao: ServicoDeRevisao;
  /** A fila do KYC: a mesma do `kyc`. */
  readonly fila: FilaDoKyc;
  readonly armazem: Pick<StorageProvider, "get">;
  readonly rasterizador: Rasterizador;
  /** O dono confirma na página que juntou o cartão na Meta (KAM-544): só então se lhe diz que falta. */
  readonly cartaoPeloDono?: boolean | undefined;
  /** O que falhou a avaliar depois de o ficheiro entrar. A volta seguinte repete. */
  readonly aoFalhar: (passo: "avaliar", erro: unknown) => void;
  /** O ficheiro não entrou por nossa causa: a classe do erro diz qual dos três falhou, e a demora se foi por tempo. */
  readonly aoNaoReceber: (erro: unknown, demoraMs: number) => void;
}

/** O antivírus, o conversor ou o armazenamento não responderam: o ficheiro não entrou, e não é culpa dele. */
function eDaCasa(erro: unknown): boolean {
  return (
    erro instanceof AntivirusIndisponivelError ||
    erro instanceof ConversorIndisponivelError ||
    erro instanceof ArmazenamentoIndisponivelError
  );
}

export class DocumentosDoRegisto {
  readonly #o: OpcoesDosDocumentos;
  #vez: Promise<unknown> = Promise.resolve();
  #aEspera = 0;
  readonly #comEnvio = new Set<string>();

  constructor(opcoes: OpcoesDosDocumentos) {
    this.#o = opcoes;
  }

  /** `null` se o registo não existe. Também avalia a categoria: uma proibida recusa-se antes de haver documentos. */
  async estado(onboardingId: string): Promise<EstadoDoRegisto | null> {
    const antes = await lerRegisto(this.#o.lote, onboardingId, this.#o.cartaoPeloDono);
    if (antes === null) return null;
    if (antes.fase === "kyc_pendente") {
      await this.categoria(onboardingId).catch((erro: unknown) => this.#o.aoFalhar("avaliar", erro));
    }
    return estadoDoRegisto((await lerRegisto(this.#o.lote, onboardingId, this.#o.cartaoPeloDono)) ?? antes);
  }

  async enviar(onboardingId: string, tipo: TipoDeDocumento, bytes: Uint8Array): Promise<RespostaAoEnvio> {
    // O formato vê-se antes de esperar: quem mandou o ficheiro errado sabe-o já.
    if (detectarFormato(bytes) === null) return { aceite: false, motivo: "formato" };
    return this.#porSuaVez(onboardingId, async () => {
      const r = await lerRegisto(this.#o.lote, onboardingId, this.#o.cartaoPeloDono);
      if (r === null) return { aceite: false, motivo: "caso" };
      const antes = estadoDoRegisto(r);
      if (antes.etapa !== "documentos") return { aceite: false, motivo: "caso" };
      if (!aceita(antes, tipo)) return { aceite: false, motivo: "ja_recebido" };
      if (!r.pedidos.includes(tipo) && (r.ilegiveis[tipo] ?? 0) >= ILEGIVEIS_POR_DOCUMENTO) return { aceite: false, motivo: "chega" };
      if (r.ficheiros >= FICHEIROS_POR_REGISTO) return { aceite: false, motivo: "esgotado" };
      let recebido: Recebido;
      const inicio = performance.now();
      try {
        recebido = await this.#o.kyc.receber(onboardingId, tipo, bytes, {
          aindaServe: async () => {
            const agora = await lerRegisto(this.#o.lote, onboardingId, this.#o.cartaoPeloDono);
            return agora !== null && aceita(estadoDoRegisto(agora), tipo);
          },
        });
      } catch (erro) {
        if (eDaCasa(erro)) {
          this.#o.aoNaoReceber(erro, Math.round(performance.now() - inicio));
          return { aceite: false, motivo: "mais_tarde" };
        }
        throw erro;
      }
      if (recebido.estado === "recusado") return { aceite: false, motivo: recebido.motivo };
      // O mesmo ficheiro para outro documento: entrou uma vez, no lugar onde primeiro o puseram.
      if (recebido.estado === "lido" && recebido.repetido) return { aceite: false, motivo: "ja_recebido" };
      // O que não se leu as vezes todas também pode ser o que faltava: o pedido segue para uma pessoa (KAM-692).
      if (recebido.estado === "lido" || recebido.restantes === 0) {
        await this.avaliar(onboardingId).catch((erro: unknown) => this.#o.aoFalhar("avaliar", erro));
      }
      return {
        aceite: true,
        legivel: recebido.estado === "lido",
        estado: estadoDoRegisto((await lerRegisto(this.#o.lote, onboardingId, this.#o.cartaoPeloDono)) ?? r),
      };
    });
  }

  /**
   * `true` se há agora uma pessoa a ver. `false` se não há de que recorrer, ou se já se recorreu.
   *
   * Uma recusa **sem pessoa** — a categoria proibida, e o terceiro ilegível até ao KAM-692 — não tem caso de que recorrer,
   * e o aviso promete o recurso na mesma. Abre-se então o primeiro caso: o registo volta à fase em que a
   * fila o aceita, e uma pessoa vê os documentos ou a categoria. Um processo que morra a meio deixa o
   * registo a ser avaliado outra vez, e o dono pode voltar a recorrer.
   */
  async recorrer(onboardingId: string): Promise<boolean> {
    const r = await lerRegisto(this.#o.lote, onboardingId, this.#o.cartaoPeloDono);
    if (r === null || !estadoDoRegisto(r).podeRecorrer) return false;
    if (r.recorrivel !== null) {
      try {
        await this.#o.revisao.abrirRecurso(r.recorrivel);
        return true;
      } catch (erro) {
        if (erro instanceof RevisaoRecusadaError) return false;
        throw erro;
      }
    }
    if ((await this.#o.lote.query(SQL_REABRIR, [onboardingId])).rows.length === 0) return false;
    const categoria = (await this.#o.lote.query<Record<string, unknown>>(SQL_CATEGORIA_DO_REGISTO, [onboardingId])).rows[0];
    if (categoria?.["decisao"] === "bloqueada" && categoria["com_caso"] !== true) {
      await this.#abrirCategoria(onboardingId, categoria, "condicional");
      // Entre reabrir e abrir o caso, uma volta do lote pode tê-lo recusado outra vez. Com o caso aberto já não o faz.
      await this.#o.lote.query(SQL_REABRIR, [onboardingId]);
      return true;
    }
    await this.#o.fila.enviar({ onboardingId, score: 0, marcas: ["ilegivel"], recomendacao: "investigar" });
    await this.#o.lote.query(SQL_PARA_REVISAO, [onboardingId]);
    return true;
  }

  /**
   * Gasta a chave e devolve as páginas. `null` para uma chave errada, gasta ou fora de prazo, tudo igual.
   * A chave gasta-se **antes** de o ficheiro se ler: uma falha a seguir custa pedir outra, e nunca abre duas vezes.
   */
  async abrir(chave: string): Promise<DocumentoAberto | null> {
    const l = (
      await this.#o.lote.query<{ tenant_id: string; doc_ref: string; doc_tipo: TipoDeDocumento }>(SQL_GASTAR_CHAVE, [
        createHash("sha256").update(chave, "utf8").digest(),
      ])
    ).rows[0];
    if (l === undefined) return null;
    const partes: Uint8Array[] = [];
    for await (const p of await this.#o.armazem.get({ tenantId: l.tenant_id }, { key: l.doc_ref, tamanho: 0, sha256: null })) {
      partes.push(p);
    }
    const bytes = Buffer.concat(partes);
    const formato = detectarFormato(bytes);
    if (formato === null) throw new Error("documento guardado sem formato");
    return { tipo: l.doc_tipo, paginas: (await this.#o.rasterizador.rasterizar(bytes, formato)).paginas };
  }

  /** O registo a que este NIF pertence, vivo ou não, ou `null`. */
  async ultimo(nifHmacs: readonly string[]): Promise<string | null> {
    const l = (await this.#o.lote.query<{ id: string }>(SQL_ULTIMO_COM_O_NIF, [nifHmacs.map((h) => Buffer.from(h, "hex"))])).rows[0];
    return l?.id ?? null;
  }

  /** O registo recusado de que o dono deste NIF ainda pode recorrer, ou `null`. */
  async recusado(nifHmacs: readonly string[]): Promise<string | null> {
    const l = (
      await this.#o.lote.query<{ id: string; fase: string }>(SQL_RECUSADO_COM_O_NIF, [nifHmacs.map((h) => Buffer.from(h, "hex"))])
    ).rows[0];
    if (l?.fase !== "rejeitado") return null;
    const r = await lerRegisto(this.#o.lote, l.id);
    if (r === null) return null;
    const e = estadoDoRegisto(r);
    return e.podeRecorrer || e.etapa === "recurso" ? l.id : null;
  }

  /**
   * A categoria e, com os quatro documentos lidos, o K1. Com o KYC já resolvido, ou com um documento pedido
   * ainda por chegar, não há K1 a fazer.
   */
  async avaliar(onboardingId: string): Promise<void> {
    await this.categoria(onboardingId);
    const r = await lerRegisto(this.#o.lote, onboardingId, this.#o.cartaoPeloDono);
    if (r === null || !r.emFalta.includes("kyc") || r.pedidos.length > 0) return;
    await this.#o.kyc.decidir(onboardingId);
  }

  /**
   * A categoria declarada, avaliada sozinha: permitida segue, proibida recusa, e o que as regras não
   * conhecem vai a uma pessoa. Cada passo lê o que já está feito, porque o processo pode morrer entre dois.
   */
  async categoria(onboardingId: string): Promise<void> {
    const l = (await this.#o.lote.query<Record<string, unknown>>(SQL_CATEGORIA_DO_REGISTO, [onboardingId])).rows[0];
    if (l === undefined || !["kyc_pendente", "em_revisao"].includes(String(l["fase"]))) return;
    const tenantId = String(l["tenant_id"]);
    let decisao = l["decisao"] as LinhaDeDecisao["decisao"] | null;
    if (decisao === null) {
      const categoria = String(l["categoria"]);
      const r = await screen(
        { tenantId, onboardingId, sujeitoTipo: "categoria", sujeitoRef: categoria },
        { categoria_declarada: categoria, textos: [] },
        { politica: politicaCorrente(), classificador: classificadorPelaLista(politicaCorrente()), escritor: escritorComFila(this.#escritor(), this.#o.revisao) },
      );
      decisao = r.decisao;
    } else if (decisao === "condicional" && l["com_caso"] !== true) {
      // A decisão ficou escrita e o caso não abriu: só falta o caso.
      await this.#abrirCategoria(onboardingId, l, decisao);
    }
    // Uma pessoa que aprovou a categoria num recurso vence a decisão automática, e então há caso.
    if (decisao === "bloqueada" && l["com_caso"] !== true) {
      await this.#o.lote.query(SQL_RECUSAR_PELA_CATEGORIA, [onboardingId]);
    }
  }

  /** Só o caso: a decisão já está escrita. Uma `bloqueada` abre-o como `condicional`, que é o que a porta aceita. */
  async #abrirCategoria(onboardingId: string, l: Record<string, unknown>, decisao: "condicional"): Promise<void> {
    await escritorComFila({ gravar: async () => {} }, this.#o.revisao).gravar({
      tenantId: String(l["tenant_id"]),
      onboardingId,
      sujeitoTipo: "categoria",
      sujeitoRef: String(l["sujeito_ref"]),
      decisao,
      regras: l["regras"] as string[],
      versaoPolitica: String(l["versao_politica"]),
      origem: "regra",
      conteudoSha256: new Uint8Array(l["conteudo_sha256"] as Uint8Array),
    });
  }

  #escritor(): EscritorDeDecisoes {
    return {
      gravar: async (linha) => {
        const ligacao = await this.#o.app.connect();
        let estragada: Error | undefined;
        try {
          await comTenant(ligacao, linha.tenantId, () => new EscritorSql(ligacao).gravar(linha));
        } catch (erro) {
          estragada = erro instanceof Error ? erro : new Error("escrita da categoria falhou");
          throw erro;
        } finally {
          ligacao.release(estragada);
        }
      },
    };
  }

  async #porSuaVez(onboardingId: string, fazer: () => Promise<RespostaAoEnvio>): Promise<RespostaAoEnvio> {
    if (this.#aEspera > FICHEIROS_A_ESPERA || this.#comEnvio.has(onboardingId)) return { aceite: false, motivo: "ocupado" };
    this.#aEspera++;
    this.#comEnvio.add(onboardingId);
    const minha = this.#vez.then(fazer);
    this.#vez = minha.catch(() => {});
    try {
      return await minha;
    } finally {
      this.#aEspera--;
      this.#comEnvio.delete(onboardingId);
    }
  }
}

export function eTipoDeDocumento(v: unknown): v is TipoDeDocumento {
  return (TIPOS_DE_DOCUMENTO as readonly unknown[]).includes(v);
}
