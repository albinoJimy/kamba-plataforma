/**
 * As métricas do painel do dono (KAM-099, DoD: «métricas de uso do painel e
 * erros nascem com o código», ADR-018).
 *
 * ```text
 * painel_pedidos_total{rota}         counter  pedidos que chegaram a uma rota
 * painel_erros_total{rota,motivo}    counter  pedidos que não acabaram em 2xx/3xx
 * ```
 *
 * **Duas etiquetas, os dois domínios fechados**, e nenhuma leva tenant, `sku`,
 * `orderId`, telefone ou contacto (`OBS-I`): `rota` é o `ROTAS_DO_PAINEL` e `motivo` o
 * `MOTIVOS_DE_ERRO`, pelo que o tecto é o produto dos dois mais as rotas. As séries aparecem sempre, mesmo a
 * zero — um painel que mostre «sem dados» não distingue «ninguém errou» de «o
 * processo não arrancou».
 *
 * **Servidas pelo `GET /metrics` do `onboarding-web`** desde o KAM-190 (ver o
 * `../app.ts`), que o Prometheus raspa na 3003. As três rotas da reentrada e da
 * reconexão (`codigo`, `verificar`, `ligar`) e o motivo `limite` entram com elas.
 */

export const METRICA_PEDIDOS = "painel_pedidos_total";
export const METRICA_ERROS = "painel_erros_total";

/** As rotas do painel, como etiqueta. Lista fechada. */
export const ROTAS_DO_PAINEL = [
  "entrar",
  "produtos",
  "gravar",
  "encomendas",
  "encomenda",
  "canal",
  "sair",
  "codigo",
  "verificar",
  "ligar",
  // KAM-211: a troca de telefone do dono.
  "troca",
  "troca_verificar",
  // KAM-207: a ponte do `/painel/ligar` pedida por um caso activo cujo canal
  // caiu. Os pedidos dessa rota repartem-se entre `ligar` e `religar`.
  "religar",
  // KAM-223: a troca com prova de posse (o estado, a conclusão depois das
  // 72 h e o cancelamento) e a conversa do dono com o Assistente.
  "troca_estado",
  "troca_concluir",
  "troca_cancelar",
  "conversa",
  "conversa_enviar",
  // KAM-526: a página do Assistente, e um botão de uma resposta dele.
  "assistente",
  "conversa_botao",
  // KAM-202: o início do teste ponta a ponta.
  "teste",
  // KAM-206: a página de um produto, com o formulário que saiu da lista, e o
  // pedido do contacto de uma encomenda.
  "produto",
  "contacto",
  "morada",
  // KAM-243: a foto do dono para o catálogo.
  "foto",
  // KAM-246: a página Social e a ligação de descarga.
  "social",
  "social_descarga",
  // KAM-332: o pedido de encerramento do titular — as provas e o pedido.
  "encerramento_provas",
  "encerramento",
  // KAM-425: a página das definições da loja, e a gravação de uma.
  "definicoes",
  "definicao_gravar",
  // KAM-390: a importação por CSV — a página, o modelo e o ficheiro.
  "importacao",
  "importacao_modelo",
  "importar",
  // KAM-396: a página das zonas de entrega, e a gravação de uma.
  "zonas",
  "zona_gravar",
  // KAM-397: o mesmo, com os pontos de levantamento. O último marca dias (KAM-474).
  "pontos",
  "ponto_gravar",
  "ponto_dias",
  // KAM-391: a página dos pontos de stock, a gravação de um, e a de um artigo repartido por eles.
  "pontos_de_stock",
  "ponto_de_stock_gravar",
  "stock_gravar",
  // KAM-389: a gravação das variantes de um produto.
  "variantes_gravar",
  // KAM-404: a página das devoluções, o modelo do extracto, uma acção e o ficheiro.
  "devolucoes",
  "devolucoes_modelo",
  "devolucao_gravar",
  "extracto_carregar",
  // KAM-406: a página da preparação das encomendas, e uma acção dela.
  "preparacao",
  "preparacao_gravar",
  // KAM-399: a resposta da loja a um pedido de cancelamento.
  "cancelamento_decidir",
  // KAM-432: a loja aceita ou recusa uma encomenda.
  "aprovacao_responder",
  // KAM-410: a página do dia, a do pagamento de uma encomenda, e a confirmação dele.
  "dia",
  "pagamento",
  "pagamento_confirmar",
  // KAM-412: a página dos indicadores de vendas.
  "indicadores",
  // KAM-411: as reservas e as vendas perdidas, uma acção, a correcção de uma encomenda, e a ficha do cliente.
  "gestao",
  "gestao_gravar",
  "correccao",
  "cliente",
  // KAM-388: a gravação da ficha de um produto.
  "ficha_gravar",
  // KAM-606: tirar a fotografia de um produto.
  "fotografia_tirar",
  // KAM-614: pôr ou trocar.
  "fotografia_por",
  // KAM-643: retirar um produto da venda, ou voltar a pô-lo.
  "venda_mudar",
  // KAM-433: a página da segunda pessoa, o código, o cancelamento e a retirada.
  "segunda_pessoa",
  "segunda_pessoa_pedir",
  "segunda_pessoa_cancelar",
  "segunda_pessoa_retirar",
  // KAM-483: o número por onde o dono recebe SMS — a página, o pedido do código, a prova e a retirada.
  "avisos_sms",
  "avisos_sms_pedir",
  "avisos_sms_confirmar",
  "avisos_sms_retirar",
  "email",
  "email_codigo",
  "email_pedir",
  "email_confirmar",
  "email_retirar",
  // KAM-098: a página do encerramento, e o que o dono lá pede depois.
  "saida",
  "saida_cancelar",
  "saida_gerar",
  "saida_codigo",
  "saida_dados",
  "saida_certificado",
  // KAM-402: um comprovativo do cliente, e a conta para onde ele transfere.
  "comprovativo",
  "conta_bancaria",
  "conta_bancaria_pedir",
  "conta_bancaria_confirmar",
  "conta_bancaria_cancelar",
  "limitacao_recorrer",
  // KAM-534: a página da mensalidade. KAM-605: o dono diz que já transferiu.
  "mensalidade",
  "mensalidade_transferi",
] as const;
export type RotaDoPainel = (typeof ROTAS_DO_PAINEL)[number];

/** Os motivos de erro, como etiqueta. Lista fechada. */
export const MOTIVOS_DE_ERRO = [
  "sem_sessao",
  "nao_encontrado",
  "invalido",
  "conflito",
  "confirmacao",
  "indisponivel",
  "limite",
] as const;
export type MotivoDeErro = (typeof MOTIVOS_DE_ERRO)[number];

/** O `Content-Type` do formato de exposição. */
export const TIPO_DE_CONTEUDO = "text/plain; version=0.0.4; charset=utf-8";

const AJUDA: Readonly<Record<string, readonly [string, string]>> = {
  painel_pedidos_total: ["counter", "Pedidos que chegaram a uma rota do painel do dono."],
  painel_erros_total: ["counter", "Pedidos do painel do dono que nao acabaram em sucesso, por motivo."],
};

export class MetricasDoPainel {
  readonly #pedidos = new Map<RotaDoPainel, number>(ROTAS_DO_PAINEL.map((r) => [r, 0]));
  readonly #erros = new Map<string, number>();

  constructor() {
    for (const r of ROTAS_DO_PAINEL) for (const m of MOTIVOS_DE_ERRO) this.#erros.set(`${r}|${m}`, 0);
  }

  pedido(rota: RotaDoPainel): void {
    this.#pedidos.set(rota, (this.#pedidos.get(rota) ?? 0) + 1);
  }

  erro(rota: RotaDoPainel, motivo: MotivoDeErro): void {
    const chave = `${rota}|${motivo}`;
    this.#erros.set(chave, (this.#erros.get(chave) ?? 0) + 1);
  }

  /** O valor de uma série. Para as baterias. */
  valor(rota: RotaDoPainel, motivo?: MotivoDeErro): number {
    return motivo === undefined ? (this.#pedidos.get(rota) ?? 0) : (this.#erros.get(`${rota}|${motivo}`) ?? 0);
  }

  /** O formato de exposição do Prometheus. */
  exposicao(): string {
    const linhas: string[] = [];
    for (const [nome, [tipo, ajuda]] of Object.entries(AJUDA)) {
      linhas.push(`# HELP ${nome} ${ajuda}`, `# TYPE ${nome} ${tipo}`);
      if (nome === METRICA_PEDIDOS) {
        for (const [rota, n] of this.#pedidos) linhas.push(`${nome}{rota="${rota}"} ${n}`);
      } else {
        for (const [chave, n] of this.#erros) {
          const [rota, motivo] = chave.split("|");
          linhas.push(`${nome}{rota="${rota}",motivo="${motivo}"} ${n}`);
        }
      }
    }
    return `${linhas.join("\n")}\n`;
  }
}
