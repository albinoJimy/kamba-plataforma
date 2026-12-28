/** O leitor verdadeiro da sessão do registo (`Registo.casoDaSessao`), sobre casos em memória, com ou sem uma troca de número. */

import { Buffer } from "node:buffer";

import {
  AntiAbuso,
  CasosEmMemoria,
  ContadoresEmMemoria,
  Otp,
  OtpEmMemoria,
  OtpPorSmsLocal,
  Registo,
} from "@kamba/core-ts/inscricao";
import { FakeSmsProvider } from "@kamba/core-ts/sms";

export function registoDeEnsaio(
  anelDaSessao: readonly (Uint8Array | null)[],
  o: { readonly relogio?: () => Date; readonly trocouEm?: Date } = {},
): Registo {
  const pepper = Buffer.alloc(32, 0x5a);
  const contadores = new ContadoresEmMemoria();
  const provedor = new OtpPorSmsLocal({ sms: new FakeSmsProvider({}), pepperDoDestino: pepper });
  class Casos extends CasosEmMemoria {
    override async trocouDesde(_id?: string, desde?: Date): Promise<boolean> {
      return o.trocouEm !== undefined && desde !== undefined && o.trocouEm.getTime() >= desde.getTime();
    }
  }
  return new Registo({
    repositorio: new Casos(),
    antiabuso: new AntiAbuso({ contadores, chave: pepper }),
    otp: new Otp({ repositorio: new OtpEmMemoria(), contadores, provedor, chave: pepper }),
    anelDoPepper: [pepper, null],
    anelDoToken: anelDaSessao,
    anelDaSessao,
    ...(o.relogio === undefined ? {} : { relogio: o.relogio }),
  });
}
