/**
 * Os contratos de um registo (KAM-444): o que está em vigor, o que já aceitou, o que mudou, e o aceite.
 *
 * Corre pela ligação da aplicação, dentro do tenant do registo: a RLS separa as lojas, e as regras do aceite são do
 * `@kamba/core-ts/contratos` e da revisão `0040`. O código do SMS confere-se **fora** da transacção: gastá-lo é uma
 * escrita que tem de ficar mesmo quando o aceite não se grava.
 */

import {
  EscritorSql,
  LeitorSql,
  TIPOS,
  aceitar,
  emitirRecibo,
  exportarProva,
  hashDoPrefixoDeIp,
  lerAceites,
  lerProva,
  lerTextoAceite,
  lerTextoPublicado,
  mudancas,
  vigente,
  type AceiteDoCaso,
  type ClienteSql,
  type Documento,
  type Motivo,
  type Mudanca,
  type ProvaExportada,
  type Tipo,
} from "@kamba/core-ts/contratos";
import {
  SQL_TENANT_DO_CASO,
  linhasDaInscricao,
  numaLigacaoDaInscricao,
  type Otp,
  type PoolDaInscricao,
  type RecusaDeEnvio,
  type Registo,
} from "@kamba/core-ts/inscricao";
import { comTenant } from "@kamba/core-ts/tenant_guard";

/** `sem_texto` ninguém publicou o que vale agora; `versao_nova` aceitou uma anterior. */
export type EstadoDoContrato = "sem_texto" | "por_aceitar" | "versao_nova" | "aceite";

export interface Contrato {
  readonly tipo: Tipo;
  readonly estado: EstadoDoContrato;
  readonly versao: string | null;
  readonly ensaio: boolean;
  /** As versões que aceitou, da mais recente para a mais antiga. */
  readonly aceites: readonly { readonly documento: string; readonly versao: string; readonly em: string }[];
}

export interface EstadoDosContratos {
  /** O registo acabou sem loja: lê-se o que se aceitou, e já não se aceita nada. */
  readonly fechado: boolean;
  readonly contratos: readonly Contrato[];
}

export interface TextoDoContrato {
  readonly tipo: Tipo;
  readonly versao: string;
  readonly ensaio: boolean;
  readonly texto: string;
  /** Prova que este texto se mostrou a este registo. Sem ele, o aceite recusa. */
  readonly recibo: string;
  /** Só quando já aceitou outra versão. */
  readonly mudou: { readonly desde: string; readonly linhas: readonly Mudanca[] } | null;
}

/** `numero_mudou`: o código ia para o telefone do registo, que já não é o do dono. */
export type MotivoDoContrato = Motivo | "fechado" | "texto_mudou" | "numero_mudou";
export type RespostaDoAceite = { readonly aceite: true } | { readonly aceite: false; readonly motivo: MotivoDoContrato; readonly documento?: Tipo };
/** `null`: saiu um código novo. O orçamento do dia não chega aqui: é um `RegistoRecusado`. */
export type RespostaDoCodigo = RecusaDeEnvio | "nada_a_aceitar" | "numero_mudou" | null;

export interface PedidoDoDono {
  readonly codigo: unknown;
  readonly poderes: unknown;
  readonly recibos: unknown;
  readonly ip: string | null;
}

export interface OpcoesDosContratos {
  readonly pool: PoolDaInscricao;
  readonly registo: Pick<Registo, "pedirCodigo">;
  readonly otp: Pick<Otp, "conferir">;
  /** O anel da assinatura do serviço. O recibo tem o seu próprio domínio. */
  readonly anel: readonly (Uint8Array | null)[];
  readonly chaveDoIp: Uint8Array;
  /** O dono da loja mudou de número depois do registo? */
  readonly trocouDeNumero: (tenantId: string) => Promise<boolean>;
  /** Em produção um texto de ensaio é como se não existisse. */
  readonly producao: boolean;
}

/** As fases em que o registo acabou sem loja. */
const FECHADAS = new Set(["rejeitado", "cancelado", "abandonado"]);
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

interface Leitura {
  /** A hora da base, que é a que decide o que vale. */
  readonly agora: Date;
  readonly publicados: readonly Documento[];
  readonly fechado: boolean;
  readonly emVigor: ReadonlyMap<Tipo, Documento>;
  readonly aceites: readonly AceiteDoCaso[];
}

/** O registo da sessão deixou de existir. */
export class RegistoSemCasoError extends Error {
  override readonly name = "RegistoSemCasoError";
}

export class ContratosDoDono {
  readonly #o: OpcoesDosContratos;

  constructor(o: OpcoesDosContratos) {
    this.#o = o;
  }

  async #noRegisto<T>(id: string, trabalho: (tx: ClienteSql, tenant: string) => Promise<T>): Promise<T> {
    return numaLigacaoDaInscricao(this.#o.pool, async (bd) => {
      const [l] = await linhasDaInscricao(bd, SQL_TENANT_DO_CASO, [id]);
      const tenant = l?.["tenant_id"];
      if (typeof tenant !== "string") throw new RegistoSemCasoError();
      return comTenant(bd, tenant, (tx) => trabalho(tx as ClienteSql, tenant));
    });
  }

  async #ler(tx: ClienteSql, id: string): Promise<Leitura> {
    const [caso] = await linhasDaInscricao(tx, "SELECT fase, now() AS agora FROM platform.onboarding_case WHERE id = $1", [id]);
    if (caso === undefined) throw new RegistoSemCasoError();
    const publicados = await new LeitorSql(tx).publicados();
    const agora = new Date(caso["agora"] as Date);
    const emVigor = new Map<Tipo, Documento>();
    for (const tipo of TIPOS) {
      const d = vigente(publicados, tipo, agora);
      if (d !== null && !(this.#o.producao && d.ensaio)) emVigor.set(tipo, d);
    }
    return { agora, publicados, fechado: FECHADAS.has(String(caso["fase"])), emVigor, aceites: await lerAceites(tx, id) };
  }

  /** Há uma versão nova de um texto que esta loja já aceitou? É o que o painel lhe diz. */
  async versaoNova(id: string): Promise<boolean> {
    return (await this.estado(id)).contratos.some((c) => c.estado === "versao_nova");
  }

  async estado(id: string): Promise<EstadoDosContratos> {
    const { fechado, emVigor, aceites } = await this.#noRegisto(id, (tx) => this.#ler(tx, id));
    return {
      fechado,
      contratos: TIPOS.map((tipo) => {
        const d = emVigor.get(tipo);
        const deste = aceites.filter((a) => a.tipo === tipo);
        return {
          tipo,
          estado: d === undefined ? "sem_texto" : deste.some((a) => a.documentId === d.documentId) ? "aceite" : deste.length > 0 ? "versao_nova" : "por_aceitar",
          versao: d?.versao ?? null,
          ensaio: d?.ensaio ?? false,
          aceites: deste.map((a) => ({ documento: a.documentId, versao: a.versao, em: a.aceiteEm.toISOString() })),
        };
      }),
    };
  }

  /** O texto inteiro em vigor, e o recibo de que se mostrou. `null` sem texto em vigor. */
  async texto(id: string, tipo: Tipo): Promise<TextoDoContrato | null> {
    const chave = this.#o.anel[0];
    if (!(chave instanceof Uint8Array)) throw new Error("sem chave para o recibo");
    return this.#noRegisto(id, async (tx) => {
      const { emVigor, aceites } = await this.#ler(tx, id);
      const d = emVigor.get(tipo);
      const texto = d === undefined ? null : await lerTextoPublicado(tx, d.documentId);
      if (d === undefined || texto === null) return null;
      const anterior = aceites.find((a) => a.tipo === tipo && a.documentId !== d.documentId);
      const antes = anterior === undefined || aceites.some((a) => a.documentId === d.documentId) ? null : await lerTextoAceite(tx, id, anterior.documentId);
      return {
        tipo,
        versao: d.versao,
        ensaio: d.ensaio,
        texto,
        recibo: emitirRecibo(chave, { onboardingId: id, documentId: d.documentId, sha256: d.sha256 }),
        mudou: antes === null ? null : { desde: antes.versao, linhas: mudancas(antes.conteudo, texto) },
      };
    });
  }

  /** Um SMS custa dinheiro: só sai com alguma coisa por aceitar e com todos os textos publicados. */
  async codigo(id: string): Promise<RespostaDoCodigo> {
    const { fechado, contratos } = await this.estado(id);
    if (fechado || contratos.some((c) => c.estado === "sem_texto") || contratos.every((c) => c.estado === "aceite")) return "nada_a_aceitar";
    if (await this.#o.trocouDeNumero(await this.#noRegisto(id, async (_, tenant) => tenant))) return "numero_mudou";
    return this.#o.registo.pedirCodigo(id);
  }

  async aceitar(id: string, pedido: PedidoDoDono): Promise<RespostaDoAceite> {
    const { tenant, leitura } = await this.#noRegisto(id, async (tx, t) => ({ tenant: t, leitura: await this.#ler(tx, id) }));
    if (leitura.fechado) return { aceite: false, motivo: "fechado" };
    if (await this.#o.trocouDeNumero(tenant)) return { aceite: false, motivo: "numero_mudou" };
    try {
      const r = await aceitar(
        {
          onboardingId: id,
          tenantId: tenant,
          // O titular é quem este registo identifica, pelo NIF, pelo BI e pelo telefone: a referência dele é o registo.
          signatarioRef: id,
          codigoOtp: pedido.codigo,
          declaracaoDePoderes: pedido.poderes,
          recibos: typeof pedido.recibos === "object" && pedido.recibos !== null ? (pedido.recibos as Partial<Record<Tipo, unknown>>) : {},
          ipPrefixHash: pedido.ip === null ? null : hashDoPrefixoDeIp(pedido.ip, this.#o.chaveDoIp),
        },
        {
          documentos: { publicados: async () => leitura.publicados },
          aceites: async () => new Set(leitura.aceites.map((a) => a.documentId)),
          recusaEnsaio: this.#o.producao,
          otp: { verificar: (caso, codigo) => this.#o.otp.conferir(caso, codigo) },
          escritor: { gravar: (linhas) => this.#noRegisto(id, (tx) => new EscritorSql(tx).gravar(linhas)) },
          anel: this.#o.anel,
          relogio: () => leitura.agora,
        },
      );
      if (r.tipo === "aceite") return { aceite: true };
      return { aceite: false, motivo: r.motivo, ...(r.documento === undefined ? {} : { documento: r.documento }) };
    } catch (erro) {
      // Entrou uma versão nova entre a leitura e a escrita: a base só aceita a que vale. O
      // *trigger* que o diz não traz o nome de uma restrição; um `CHECK` da tabela traz, e esse é um defeito nosso.
      const { code, constraint } = (erro ?? {}) as { code?: unknown; constraint?: unknown };
      if (code === "23514" && constraint === undefined) return { aceite: false, motivo: "texto_mudou" };
      throw erro;
    }
  }

  /** O texto que **este** registo aceitou, tal como o aceitou. */
  async aceite(id: string, documento: string): Promise<{ readonly tipo: Tipo; readonly versao: string; readonly conteudo: string } | null> {
    if (!UUID.test(documento)) return null;
    return this.#noRegisto(id, (tx) => lerTextoAceite(tx, id, documento));
  }

  /** A prova de tudo o que aceitou, conferida antes de sair. `null` se ainda não aceitou nada. */
  async prova(id: string): Promise<ProvaExportada | null> {
    const linhas = await this.#noRegisto(id, (tx) => lerProva(tx, id));
    return linhas.length === 0 ? null : exportarProva(id, linhas);
  }
}
