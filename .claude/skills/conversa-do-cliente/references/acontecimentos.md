# Acontecimento → comportamento obrigatório

Para cada acontecimento: o que o cliente **tem de** receber (texto, botões) e como a conversa
volta ao bot, que é o que as invariantes I1–I4 exigem; e o que o código faz **hoje**, lido a
2026-12-14 (caminhos a partir da raiz do repositório). Onde os dois divergem, está escrito
**DIVERGE**: é defeito conhecido, à espera das correcções do vendedor que o fundador ainda não
decidiu. **Não o copies para código novo**, e não o «corrijas» de passagem fora do ticket dele.

Os textos obrigatórios descrevem-se pelo que dizem; a redacção é do catálogo do P3 quando
existir. Hoje são constantes, e o nome delas está na coluna «Hoje».

## A tabela

| Acontecimento | Obrigatório: texto e botões | Obrigatório: como volta | Hoje |
|---|---|---|---|
| **Passagem a humano falhou** (HND recusa, provedor em baixo, `degraded`) | Diz que a loja não pode atender agora e **o que o cliente pode fazer** (esperar até quando, ou outro canal). Botões: os do aviso, para voltar ao bot | Prazo: volta ao bot por aviso + «Continuar», ou por outro pedido de humano (I2) | `MSG_DEGRADADO` sai pelo anfitrião com `doBot:false` (`services/worker-canal/src/hnd_servidor.ts:115`, `:497-506`), sem botões; no «Falar com a loja», `MSG_LOJA_RESPONDE_QUANDO_PUDER` (`services/worker-canal/src/entrada.ts:565`). O AGR também envia `MSG_DEGRADADO` (`services/agr/src/kamba_agr/verticais/vendedor/nos.py:188`); que o guarda a cala, por a pausa entrar antes, é **NÃO VERIFICADO**. Fica em `pausada` |
| **Pausa** (`pausada`: abuso, opt-out, `pausa_do_assistente`, `sem_humano_24h`) | Diz porquê e **como sair**. Cada mensagem seguinte recebe o aviso com os botões `continuar`, `falar_com_a_loja`, `saber_mais` | Saída por «Continuar» (→ `bot`) ou por pedido de humano (→ `humano`). **Obrigatório também um prazo** (P2) | Sem prazo: só `cliente_reactivou` e `handoff_pedido` saem (`packages/core-ts/src/modos/transicoes.ts:165-180`); uma mensagem qualquer não desfaz a pausa. Aviso com botões em `packages/core-ts/src/consentimento/consentimento.ts:455`; tecto de 2 avisos e depois passa a humano (`packages/core-ts/src/consentimento/decisao.ts:172-177`). **DIVERGE** no prazo (I2). E no texto: `MSG_PAUSADA_POR_ABUSO` (`services/worker-canal/src/hnd_servidor.ts:122`) e `MSG_PAUSADA` (`nos.py:233`) dizem «é só escrever-me», quando escrever dá o aviso e não o bot. **DIVERGE** (P3, P10), a mesma classe do PARAR |
| **PARAR** | Confirma o que deixa de acontecer e **diz a verdade** sobre como voltar. Sem botões | Volta por aviso + «Continuar» — e o texto tem de o dizer | `TEXTO_DA_CONFIRMACAO_DO_PARAR` (`packages/core-ts/src/consentimento/textos.ts:32`) diz «Se voltar a escrever-nos, respondemos como antes», mas o código só reactiva com aviso + «Continuar» (`transicoes.ts:165-168`; `decisao.ts:158-167`). **DIVERGE** (P3, P10). A lista `PALAVRAS_DE_PARAR` tem «cancelar» (`packages/core-ts/src/consentimento/parar.ts:45`), que é também intenção do Vendedor. **DIVERGE** (P6) |
| **Primeiro contacto** (consentimento `ausente`) | O aviso de consentimento, com os botões | **A pergunta que veio com o primeiro contacto é respondida** depois do «Continuar» (I1) | O AGR não corre (`packages/core-ts/src/chr/chr.ts:518-523`); ao «Continuar», o Vendedor responde `MSG_DIGA_O_QUE_PROCURA` (`nos.py:176`) e a pergunta inicial perde-se: não há mecanismo que a reprocesse. **DIVERGE** (I1; P2, destino da mensagem) |
| **Janela de 24 h fechada** | Uma resposta do bot que não pode sair em sessão sai por *template* aprovado, ou fica registada como não entregue **com rasto** | O cliente que volta a escrever reabre a janela | `WINDOW_CLOSED` sem chamada HTTP (`packages/core-ts/src/outbound/decisao.ts:170`), desfecho `recusada`; só os orçamentos voltam a sair por *template* (`services/agr/src/kamba_agr/tls/orcamento.py:1082`). Ao agente humano vai a nota `notaDaJanelaFechada` (`hnd_servidor.ts:216`). Nada ao cliente: **DIVERGE** em parte (I1) |
| **Erro definitivo da Graph** | O que não sai não fica mudo do nosso lado: a acção do código decide (`repetir`, `corrigir`, `desistir`), e `desistir` deixa rasto e alerta | — | `SEND_FAILED` e `failed` na base (`packages/core-ts/src/outbound/adapter.ts:357-368`); um reenvio 60 s depois (`packages/core-ts/src/resposta/efeito.ts:168-216`). Só 130429, 1 e 2 se repetem (`packages/core-ts/src/outbound/limites.ts:383-389`); o **131030 não aparece no código** e o `Retry-After` serve de base ao atraso (`limites.ts:372-375`). Falta a tabela código → acção (P6) |
| **Falha do AGR** | LLM ou carga: o modo determinístico responde (menu, lista, referência). Infra: o cliente recebe um aviso se as tentativas se esgotarem | Volta sozinho quando o AGR responde | Determinístico: `MSG_MENU`, `MSG_LISTA`, `MSG_SEM_CATALOGO`, `MSG_PEDE_REFERENCIA` (`services/agr/src/kamba_agr/verticais/vendedor/degradado/textos.py:135-168`); detector em `services/agr/src/kamba_agr/degradacao.py:267`. Infra: 503 e o job volta à fila; esgotado, fica `failed` **sem nada ao cliente** (`packages/core-ts/src/chr/fila.ts:24-37`). **DIVERGE** (I1) |
| **Passagem resolvida** | Diz que o atendimento com o colega terminou e que pode continuar a escrever | `handoff_resolvido` → `bot` | `MSG_FIM_DO_ATENDIMENTO` (`hnd_servidor.ts:130`, `:401-411`), chave `hnd:{handoffId}:fim`; o bot volta a responder. Conforme |
| **Timeout da passagem** (23 h sem humano) | Diz que ninguém respondeu, as alternativas, e **o que acontece se escrever outra vez** | Volta por aviso + «Continuar»; o texto tem de bater com isso | `sem_humano_24h` põe em `pausada` (`packages/core-ts/src/modos/modos.ts:329`; `SEM_HUMANO_MS` = 23 h em `modos/contrato.ts:104`); o lote envia `MSG_ALTERNATIVAS` (`hnd_servidor.ts:126`), que diz «ou escrever-me outra vez por aqui», quando o que vem a seguir é o aviso e não o bot. **DIVERGE** (P10, a confirmar com ensaio). O AGR também enfileira `MSG_ALTERNATIVAS` (`nos.py:3070-3073`), com outra chave; que o guarda a cala sempre é **NÃO VERIFICADO** |

## Supressão: o caso que atravessa todos

O guarda (`packages/core-ts/src/modos/guarda.ts:119`, `avaliar`) suprime uma resposta do bot quando
o modo **actual** não é `bot`, quando falta `turnoIniciadoEm`, quando o instante é ilegível, ou
quando houve actividade humana depois do início do turno. `suprimir` (`:216`) grava
`suppressed_by_human` e devolve `false`, que o *adapter* converte em `GUARD_REFUSED`
(`packages/core-ts/src/outbound/adapter.ts:266-268`). **Não há substituta** (I3), e compara com o
modo de agora, não com o do momento em que a resposta foi composta (P4). Os textos do HND saem com
`doBot:false` e não passam pelo guarda.
