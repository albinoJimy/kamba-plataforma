# Acontecimento → comportamento obrigatório

Para cada acontecimento: o que o cliente **tem de** receber (texto e botões) e como a conversa
volta ao bot, que é o que as invariantes I1–I4 exigem; e o que o código faz **hoje**. Os factos
foram lidos a 2026-12-15 na `publico/main` em `e8141ddb`, depois das correcções do vendedor
(KAM-333 #432, KAM-343 #433). Os caminhos contam a partir da raiz do repositório.

Onde o obrigatório e o actual divergem, está escrito **DIVERGE**. É um defeito conhecido, que
espera ticket: **não o copies para código novo**, e não o corrijas de passagem fora do ticket que
o trata. **FECHADO** marca um desvio de 2026-12-14 que as correcções resolveram. **PROPOSTA** marca um
desvio que o KAM-353 corrigiu atrás de uma flag desligada, à espera da decisão do fundador (D1–D4 no
bloco do ticket, `specs/EPIC-02_Canais_WhatsApp_Handoff.md`): até ela, o comportamento de hoje vale.
**DECIDIDO** marca um desvio cuja correcção o fundador decidiu (2026-12-15) e que está ligado no compose de
`staging`; em `prod` liga-se depois da medição lá. Código novo segue o decidido.

Os textos obrigatórios descrevem-se pelo que dizem. A redacção há-de vir do catálogo do P3,
quando ele existir; por agora são constantes, e o nome de cada uma está na coluna «Hoje».

## A tabela

| Acontecimento | Obrigatório: texto e botões | Obrigatório: como volta | Hoje |
|---|---|---|---|
| **A passagem a humano falhou** (o HND recusa, o provedor está em baixo, `degraded`) | Diz que a loja não pode atender agora e **o que o cliente pode fazer**. Leva os botões para voltar ao bot ou pedir a loja | Volta ao bot quando o cliente escreve ou toca num botão (I2) | O anfitrião envia `MSG_DEGRADADO` (`services/worker-canal/src/hnd_servidor.ts:118`) pelo `avisoDaDegradacao` (`:199-214`), com `BOTOES_DA_DEGRADACAO` = `continuar`, `falar_com_a_loja` (`:126`). A conversa vai a `pausada` e sai para `bot` quando o cliente escreve (`packages/core-ts/src/modos/transicoes.ts:188-193`, condição `pausa_por_degradacao`, KAM-333 2A). Com a pausa feita, o AGR não compõe texto (o `handoff_prepare`, em `services/agr/src/kamba_agr/verticais/vendedor/passagem.py`). **FECHADO** |
| **Pausa** (`pausada` por abuso, PARAR, `pausa_do_assistente` ou `sem_humano_24h`) | Diz que a conversa está em pausa e **como sair**. Cada mensagem seguinte recebe o aviso com os botões | Sai pelo «Continuar» (→ `bot`) ou por pedido de humano (→ `humano`). **Também é obrigatório um prazo** (P2) | Em pausa, o texto livre recebe `TEXTO_DO_AVISO_DE_PAUSA` (`packages/core-ts/src/consentimento/textos.ts:50`), que diz o que faz cada botão (`consentimento/consentimento.ts:470-482`). Ao 2.º aviso a conversa passa a humano (`consentimento/decisao.ts:173-176`). Saídas: `cliente_reactivou` e `handoff_pedido` (`transicoes.ts:212`, `:198`); `handoff_resolvido`, excepto na pausa do PARAR (`:202-207`, decisão 10); e a mensagem do cliente só na pausa por degradação. **O prazo** (KAM-353, D1): com `KAMBA_PAUSA_COM_PRAZO=ligada` a volta do lote devolve a `bot` a pausa vencida (24 h sem o cliente escrever; `SQL_REACTIVAR_PAUSAS_VENCIDAS`, `modos/consultas.ts`), excepto a do PARAR (decisão 10) e a com colega à espera; o gatilho é o `prazo_da_pausa` (emenda 1.184). Decisão D1, ligada em `staging`: **DECIDIDO** (I2). Além disso, `MSG_PAUSADA_POR_ABUSO` (`services/worker-canal/src/hnd_servidor.ts`) diz «é só escrever-me», quando escrever dá o aviso e não o bot; o texto aprovado (`TEXTOS_APROVADOS.pausaPorAbuso`, D2) sai com `KAMBA_TEXTOS_DA_PAUSA=ligada`, ligada em `staging`: **DECIDIDO** (P3, P10). O `MSG_PAUSADA` do AGR (`nos.py`) entra depois da pausa e o guarda cala-o sempre |
| **PARAR** | Confirma o que deixa de acontecer e **diz a verdade** sobre como voltar. Sem botões | Volta pelo aviso + «Continuar», e o texto di-lo | `TEXTO_DA_CONFIRMACAO_DO_PARAR` v2 (`consentimento/textos.ts:40`): «o assistente deixa de responder […] pode escolher continuar com o assistente ou falar com uma pessoa da loja». O código cumpre-o: `pausada` (`consentimento.ts:503-519`), e depois o aviso com os botões. `PALAVRAS_DE_PARAR` = `parar`, `stop` (`consentimento/parar.ts:50`): «cancelar» e «sair» saíram (decisão 4A). **FECHADO** |
| **Primeiro contacto** (consentimento `ausente`) | O aviso de consentimento, com os botões | **A pergunta que veio com o primeiro contacto é respondida** depois do «Continuar» (I1) | O texto grava-se antes do gate (`packages/core-ts/src/chr/chr.ts:523-527`). No «Continuar», a pergunta pendente retoma-se (`:545-557`, `SQL_PERGUNTA_PENDENTE` em `chr/consultas.ts:222`) e vai ao AGR como texto. **FECHADO**, com um `shortcut:` declarado: só se retoma a última pergunta pendente |
| **Janela de 24 h fechada** | A resposta do bot que não pode sair em sessão sai por *template* aprovado, ou fica registada como não entregue, **com rasto** | O cliente que volta a escrever reabre a janela | `WINDOW_CLOSED` sem chamada HTTP (`packages/core-ts/src/outbound/decisao.ts:170`), desfecho `recusada`. Só os orçamentos voltam a sair por *template* (`services/agr/src/kamba_agr/tls/orcamento.py:1082`). Ao agente humano vai a nota `notaDaJanelaFechada` (`hnd_servidor.ts:251`). Com a flag desligada, ao cliente não vai nada. Desde o KAM-353 o consumidor expõe o `outbound_window_closed_total{motivo="WINDOW_CLOSED"}` e o alerta `resposta_com_janela_fechada` lê-o (rasto e alerta). A saída útil fora da janela é o *template* `retomar_conversa` (KAM-354, `resposta/envio.ts`): com a flag `KAMBA_TEMPLATE_RETOMAR` e o *template* `approved` do *tenant*, a resposta recusada leva-o, uma vez por janela fechada, e o «Continuar» dele (`type: "button"`) chega ao CHR como o do aviso. A flag está desligada até a Meta o aprovar: **PROPOSTA** em `staging` e `prod` (I1) |
| **Erro definitivo da Graph** | O que não sai não fica mudo do nosso lado: o código decide a acção (`repetir`, `corrigir` ou `desistir`), e `desistir` deixa rasto e alerta | — | A tabela `ACCAO_DO_CODIGO` (`packages/core-ts/src/outbound/limites.ts`) tem `10` e `131030` em `corrigir`; repetem-se 130429, 1 e 2; um código fora dela é `desistir` (`accaoDoCodigo`). Uma falha definitiva não leva o reenvio dos 60 s (`packages/core-ts/src/resposta/efeito.ts`). Cada envio que o `Saida` larga deixa `envio_a_corrigir` ou `envio_recusado` no registo e sobe o `outbound_window_closed_total{motivo="SEND_FAILED"}` do processo que enviou (o consumidor, a entrada ou o HND), que o alerta `envio_desistido_pela_graph` lê (KAM-353). O contador conta tentativas largadas: uma resposta do AGR com o reenvio único (KAM-227) pode contar duas, e o `-1` (sem resposta da Graph) conta também. **FECHADO** (P6) |
| **Falha do AGR** | Com o LLM em baixo ou carga a mais, responde o modo determinístico. Numa falha de infraestrutura, o cliente é avisado quando as tentativas se esgotam | Volta sozinho quando o AGR responde | Modo determinístico: `MSG_MENU`, `MSG_LISTA`, `MSG_SEM_CATALOGO`, `MSG_PEDE_REFERENCIA` (`services/agr/src/kamba_agr/verticais/vendedor/degradado/textos.py:135-170`). Esgotadas as tentativas, o *shim* cria o job `assistente_falhou` (`packages/core-ts/src/agr/shim.ts:99-109`), e o HND envia `MSG_ASSISTENTE_FALHOU` (`hnd_servidor.ts:150`) se a conversa estiver em `bot`. **FECHADO**. O comentário de `chr/fila.ts:24-37` ficou desactualizado |
| **Passagem resolvida** | Diz que o atendimento com o colega terminou e que pode continuar a escrever | `handoff_resolvido` → `bot` | `MSG_FIM_DO_ATENDIMENTO` (`hnd_servidor.ts:154`), com a chave `hnd:{handoffId}:fim` (`:441`). Uma conversa em pausa por PARAR fica parada (decisão 10). Conforme |
| **Timeout da passagem** (23 h sem humano) | Diz que ninguém respondeu e as alternativas, e **o que acontece se escrever outra vez** | Volta pelo aviso + «Continuar», e o texto tem de bater com isso | `sem_humano_24h` põe a conversa em `pausada` (`packages/core-ts/src/modos/modos.ts:338`; `SEM_HUMANO_MS` = 23 h, `modos/contrato.ts:104`). O lote envia `MSG_ALTERNATIVAS` (`hnd_servidor.ts:136`), excepto em passagem órfã ou depois de um PARAR. O texto diz «ou escrever-me outra vez por aqui», mas quem escreve recebe o aviso de pausa; o texto aprovado (`TEXTOS_APROVADOS.alternativas`, D3) sai com `KAMBA_TEXTOS_DA_PAUSA=ligada`, ligada em `staging`: **DECIDIDO** (P10). O AGR também enfileira `MSG_ALTERNATIVAS` (`vendedor/passagem.py`), com outra chave. **Medido** (KAM-353, `modos.test.ts`): o guarda cala-a fora de `bot`; em `bot` passa, na passagem órfã (de propósito: o assistente responde, e a promessa é verdadeira) e na corrida do «Continuar» entre a retoma e o envio, em que o cliente recebe as duas |

## Supressão: o caso que atravessa todos

O guarda (`packages/core-ts/src/modos/guarda.ts:124`, `avaliar`) suprime uma resposta do bot em
quatro casos:

- o modo **actual** não é `bot`;
- falta o `turnoIniciadoEm`;
- o instante é ilegível;
- houve actividade humana depois do início do turno.

Em `pausada`, um PARAR depois do início do turno muda o motivo para `opt_out` (`:165-176`).
`suprimir` (`:235`) grava `suppressed_by_human` e devolve `false`, e o *adapter* converte-o em
`GUARD_REFUSED` (`packages/core-ts/src/outbound/adapter.ts:266-268`).

- **Substituta** (I3, medido no KAM-353): o `modo` (pausada, humano, dono), a `actividade_humana` e o `opt_out` têm-na por construção (o aviso da pausa, o colega, a confirmação do PARAR). O `sem_turno`, o instante ilegível e a conversa inexistente não: o `sem_turno` conta no `reply_suppressed_total`, exposto no `/metrics` do consumidor, e o alerta `resposta_suprimida_sem_turno` lê-o.
- O guarda compara com o modo de agora, não com o do momento em que a resposta foi composta (P4).
- Os textos do HND saem com `doBot:false` e não passam pelo guarda.
