import { TTL_MINUTOS } from "@kamba/core-ts/inscricao";
import { fornecedorEscolhido, type PerfilDeSms } from "@kamba/core-ts/sms";

/** Quanto dura um código de entrada, lido da constante que o faz expirar (KAM-511). */
export const VALIDADE_DO_CODIGO = `O código vale ${String(TTL_MINUTOS)} minutos.`;

/**
 * Onde procurar um SMS nosso que não se vê, ou que chega sem sinal (KAM-559, KAM-573).
 *
 * A 2026-12-26 dois códigos verdadeiros chegaram ao telefone marcados como spam. Quem marca é a aplicação de
 * mensagens, e nem nós nem o fornecedor a desligamos: por isso diz-se junto de cada campo do código.
 *
 * De quem o telefone diz que vem o SMS está no `fornecedores.json`, no fornecedor da `KAMBA_SMS_PROVIDER` (KAM-609): trocar de
 * fornecedor muda esta frase. Sem fornecedor escolhido só se diz o que é sempre verdade, que o texto diz «KAMBA».
 * Na Kassala, «KAMBA» está CONFIRMADO num telefone; que na Africell sai «SUDOMAKE» é o que diz a documentação dela (INDÍCIO).
 */
export function procurarOSms(fornecedor: Pick<PerfilDeSms, "remetente" | "remetente_por_rede"> | null): string {
  // O `perfilDeSms` só deixa passar letras, algarismos e `. _ -`: nada aqui precisa de se escapar.
  const redes = Object.entries(fornecedor?.remetente_por_rede ?? {}).map(([rede, quem]) => `Na rede ${rede} pode vir de «${quem}».`);
  const vem = fornecedor === null ? [] : [`O nosso SMS vem de «${fornecedor.remetente}».`, ...redes];
  return (
    `<p>${[...vem, "O texto do SMS diz «KAMBA»."].join(" ")} ` +
    "O SMS pode chegar sem o telefone tocar, e pode vir marcado como spam. " +
    "Se não o vir, abra a aplicação de mensagens e procure-o, também na pasta de spam.</p>"
  );
}

/** Um nome errado na variável não derruba as páginas: quem o diz é o arranque do envio. */
function escolhido(): PerfilDeSms | null {
  try {
    return fornecedorEscolhido(process.env);
  } catch {
    return null;
  }
}

export const PROCURAR_O_SMS = procurarOSms(escolhido());
