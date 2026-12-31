/**
 * A montagem dos documentos das lojas novas no processo de lote (KAM-531): as portas do KYC ligadas ao
 * que corre de verdade. É o que faltava desde o KAM-087: o serviço existia e nenhum processo o criava.
 *
 * **Uma configuração que não serve não pára o lote**: diz-se no registo e a entrega fica fechada, com
 * 503 ao dono. O mesmo processo decide pagamentos parados e encerramentos, e não fica refém disto.
 */

import { quemConfirmaOCartao } from "@kamba/core-ts/guia";
import {
  AntivirusClamd,
  ArmazemCifrado,
  CasosDoKycSql,
  CasosMortosSql,
  CifraComAnel,
  ConversorIsolado,
  LIMIARES_POR_OMISSAO,
  MotorTesseract,
  OcrLocal,
  ServicoKyc,
  VerificacoesSql,
  type AprovacaoDoKyc,
} from "@kamba/core-ts/kyc";
import { anelDoPepper, anelDosDados } from "@kamba/core-ts/inscricao";
import type { Logger } from "@kamba/core-ts/logger";
import { OnboardingsSql, filaDoKyc, type ConjuntoSql, type ServicoDeRevisao } from "@kamba/core-ts/revisao";
import type { EnvSecretProvider } from "@kamba/core-ts/secrets";
import type { StorageProvider } from "@kamba/core-ts/storage";

import { avisoPeloWeb } from "./avisos.ts";
import { CicloDosDocumentos } from "./ciclo.ts";
import { DocumentosPorConfigurarError, REF_KEK_DOS_DOCUMENTOS, lerDocumentos, type ConfiguracaoDosDocumentos } from "./configuracao.ts";
import { DocumentosDoRegisto } from "./servico.ts";

/** Fechar os registos parados (KAM-537, `./abandono.ts`). Aqui, e não lá: o `onboarding-web` também importa os avisos, e não a lê. */
export const VARIAVEL_DO_ABANDONO = "KAMBA_ABANDONO_DOS_REGISTOS";

export const abandonoLigado = (env: Readonly<Record<string, string | undefined>>): boolean => env[VARIAVEL_DO_ABANDONO]?.trim() === "ligado";

export interface MontagemDosDocumentos {
  readonly documentos: DocumentosDoRegisto;
  readonly ciclo: CicloDosDocumentos;
}

/** O que a montagem precisa de fora da base: a configuração, as chaves e o armazenamento. */
export interface PortasDosDocumentos {
  readonly config: ConfiguracaoDosDocumentos;
  readonly cifra: CifraComAnel;
  readonly anelDoNif: readonly (Uint8Array | null)[];
  readonly armazenamento: StorageProvider;
  /** KAM-544. */
  readonly cartaoPeloDono?: boolean;
  /** KAM-537. */
  readonly abandono?: boolean;
}

/** `null` com a flag desligada, ou ligada e por configurar: nesse caso diz-se porquê, com o nome da variável. */
export async function portasDosDocumentos(o: {
  readonly ambiente: "dev" | "staging" | "prod";
  readonly env: Readonly<Record<string, string | undefined>>;
  readonly cofre: Pick<EnvSecretProvider, "get" | "getRing">;
  readonly armazenamento: () => StorageProvider;
  readonly log: Pick<Logger, "error">;
}): Promise<PortasDosDocumentos | null> {
  try {
    const config = lerDocumentos(o.ambiente, o.env);
    if (config === null) return null;
    const anel = anelDosDados(REF_KEK_DOS_DOCUMENTOS, await o.cofre.getRing("kek_documentos_da_loja"));
    return {
      config,
      cifra: new CifraComAnel(anel),
      anelDoNif: await anelDoPepper(o.cofre),
      armazenamento: o.armazenamento(),
      cartaoPeloDono: quemConfirmaOCartao(o.env) === "dono",
      abandono: abandonoLigado(o.env),
    };
  } catch (erro) {
    const codigo = erro instanceof DocumentosPorConfigurarError ? erro.variavel : erro instanceof Error ? erro.name : "desconhecido";
    o.log.error({ outcome: "documentos_por_configurar", error_code: codigo });
    return null;
  }
}

export function montarDocumentos(o: {
  readonly portas: PortasDosDocumentos;
  readonly lote: ConjuntoSql;
  readonly app: ConjuntoSql;
  readonly revisao: ServicoDeRevisao;
  readonly aprovacao: AprovacaoDoKyc;
  readonly credencial: string;
  readonly log: Pick<Logger, "info" | "error">;
}): MontagemDosDocumentos {
  const { config, cifra, anelDoNif, armazenamento } = o.portas;
  const limiares = { ...LIMIARES_POR_OMISSAO, diasAtePurga: config.diasAtePurga };
  const conversor = new ConversorIsolado({ base: config.conversor, paginasMaximas: limiares.paginasMaximas });
  const verificacoes = new VerificacoesSql(o.lote);
  const armazem = new ArmazemCifrado(armazenamento, cifra);
  const fila = filaDoKyc(o.revisao, new OnboardingsSql(o.lote), verificacoes);
  const antivirus = new AntivirusClamd(config.antivirus);
  const kyc = new ServicoKyc({
    verificacoes,
    casos: new CasosDoKycSql(o.lote),
    armazem,
    antivirus,
    rasterizador: conversor,
    ocr: new OcrLocal(new MotorTesseract(conversor.tesseract)),
    cifra,
    fila,
    aprovacao: o.aprovacao,
    anelDoNif,
    limiares,
  });
  const documentos = new DocumentosDoRegisto({
    lote: o.lote,
    app: o.app,
    kyc,
    revisao: o.revisao,
    fila,
    armazem,
    rasterizador: conversor,
    cartaoPeloDono: o.portas.cartaoPeloDono,
    aoFalhar: (_passo, erro) =>
      o.log.error({ outcome: "documentos_avaliar_falhou", error_code: erro instanceof Error ? erro.name : "desconhecido" }),
    aoNaoReceber: (erro, demoraMs) =>
      o.log.error({ outcome: "documento_por_receber", error_code: erro instanceof Error ? erro.name : "desconhecido", latency_ms: demoraMs }),
  });
  const ciclo = new CicloDosDocumentos({
    lote: o.lote,
    documentos,
    kyc,
    mortos: new CasosMortosSql(o.lote),
    mandar: avisoPeloWeb({ base: config.web, credencial: o.credencial }),
    antivirus,
    log: o.log,
    abandono: o.portas.abandono === true,
  });
  return { documentos, ciclo };
}
