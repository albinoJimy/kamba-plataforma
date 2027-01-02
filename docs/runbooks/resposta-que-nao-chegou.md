# Uma resposta do bot que não chegou ao cliente

| Campo | Valor |
|---|---|
| Ticket | **KAM-353** — os desvios do cliente (`specs/EPIC-02_Canais_WhatsApp_Handoff.md`) |
| Alertas | `resposta_com_janela_fechada` (P3), `envio_desistido_pela_graph` (P2), `resposta_suprimida_sem_turno` (P2), `mensagem_ao_cliente_perdida` (P2, KAM-488), em [`../../infra/compose/prometheus/regras/kamba.yml`](../../infra/compose/prometheus/regras/kamba.yml) |
| Estado | **Proposta.** As severidades e as janelas são *proposta*; nenhum ensaio do procedimento |

Os quatro alertas dizem a mesma coisa de quatro sítios: uma mensagem ao cliente não saiu, e
ele pode ter ficado sem saída útil (invariante I1) ou sem substituta (I3). As métricas
vêm do `/metrics` dos processos do `worker-canal` que enviam: o consumidor `outbound` (as
respostas do AGR, `job` `consumidor`), a entrada (os avisos do gate, `job` `entrada`) e o
anfitrião do HND (os avisos da passagem e as respostas de um colega, `job` `hnd`). A etiqueta `job`
diz de qual. Nenhuma leva o *tenant* nem o contacto (OBS-I): o *tenant* lê-se do campo
`tenant_id` do registo, e o resto da base.

## 1. `resposta_com_janela_fechada`

A Meta só aceita *template* depois de 24 h sem mensagem do cliente, e o `Saida` recusou
a resposta de texto sem chamada HTTP (`WINDOW_CLOSED`, registo `janela_fechada`). A linha
da `platform.agent_replies` fica com `entregue_at` a `NULL`. Com o `job` `hnd` a mensagem não é do AGR e não tem
linha ali: é um aviso da passagem ou a resposta de um colega no Chatwoot, que já recebeu
uma nota privada a dizê-lo. O registo `janela_fechada` do HND é o ponto de partida.

1. Os orçamentos voltam a sair por *template* sozinhos (`reemitir_pela_janela`, a
   varredura do AGR). Se a recusa é de uma proposta de orçamento, não há nada a fazer.
2. As outras respostas não saem até o cliente voltar a escrever, que reabre a janela.
   Sair por *template* exige um *template* aprovado pela Meta e é decisão do fundador
   (KAM-353, decisão D4).
3. Um ritmo alto destes alertas quer dizer respostas tardias: um turno do AGR ou uma
   passagem a humano que demoram horas. Procura a causa nesse caminho.

## 2. `envio_desistido_pela_graph`

O `Saida` largou um envio (registo `envio_a_corrigir` ou `envio_recusado`, com o
`error_code`). A linha da `platform.outbound_messages` fica `failed` com o código. Conta
**cada tentativa largada**: uma resposta do AGR com um código que não é `corrigir` tem o
reenvio único do efeito 60 s depois (3 s, se a Meta recusou o que a mensagem leva: KAM-680), ou no tempo que a Meta pediu (KAM-227, KAM-462), e se ele também falhar conta duas vezes. A acção
de cada código está na tabela `ACCAO_DO_CODIGO` de `packages/core-ts/src/outbound/limites.ts`.

- **`envio_a_corrigir`** (o `10` e o `131030`): o pedido volta a ser recusado até alguém
  corrigir a configuração. O `10` é a permissão da aplicação; o `131030`, um destinatário
  fora da lista de números permitidos de um número de teste. Corrige do lado da Meta, e
  não reenvies à mão: o cliente já pode ter escrito outra vez.
- **`envio_recusado`**: um código fora da tabela (a acção dele é `desistir`, P6), ou um
  `130429` que esgotou as tentativas. Se o código se repete e tem significado conhecido,
  acrescenta-o à tabela com a fonte, ou com `NÃO VERIFICADO`.
- **`error_code` `-1`**: a Graph não deu resposta legível (*timeout*, rede). É ambíguo: a
  mensagem pode ter saído, e por isso não se reenvia. O nome do alerta diz «pela graph»,
  mas aqui é a ligação a ela; vê a saída de rede do nó antes da Meta.

**A verificação de `staging` não acende este alerta** (KAM-622). Ela envia, pela Graph
verdadeira, a um destino que a Meta nunca atribui, e a recusa `100` que recebe conta em
`outbound_refused_total{destino="ensaio"}`. O alerta lê `destino="cliente"`. Por isso, um
alerta durante uma instalação ou uma medição é para ver: ou foi um cliente, ou foi outro
código (*token*, permissão, rede) a caminho do destino fictício, que é avaria nossa.
O registo `envio_recusado` com `100` aparece nos dois casos e não os distingue, e uma medição
pode deixar linhas `failed` na `outbound_messages`: quem os distingue é a métrica.
Se o papel de dono da loja de teste ficou desviado por uma medição que morreu a meio, os
avisos ao dono vão para o destino fictício e não acendem nada até a medição seguinte o repor.

## 3. `resposta_suprimida_sem_turno`

O guarda (`packages/core-ts/src/modos/guarda.ts`) calou uma resposta do bot porque ela
chegou sem o instante do início do turno, e nada vai no lugar dela. O contador deve ficar
a zero: um só é um defeito de ligação de quem compôs a resposta (a linha da
`agent_replies` sem `turno_iniciado_em`). Procura o produtor no registo
(`suprimido_sem_turno`) e corrige-o; a resposta perdida não se recupera.

## 4. `marca_por_gravar` e `marca_presa` no registo (sem alerta)

A Meta respondeu, e a base não deixou gravar o desfecho: alguém tranca a linha da
`platform.outbound_messages` (KAM-462). **A mensagem pode já ter chegado ao cliente: não a
reenvies à mão**, mesmo que a linha diga `queued` sem `wamid`.

1. `marca_por_gravar` sozinho resolve-se: o consumidor repete ao fim de 1, 5, 30, 120 e
   600 s. `marca_presa` quer dizer que isso já passou e que continua de 10 em 10 min.
2. Procura quem tranca (`pg_blocking_pids`, em `pg_stat_activity`) e acaba com essa
   transacção.
3. **Não reinicies o consumidor antes disso.** A marca vive na memória dele, e sem ela uma
   reentrega envia a mensagem outra vez.

## 5. `mensagem_ao_cliente_perdida`

Uma mensagem do HND não saiu, ou não se sabe se saiu, e não se tenta mais (KAM-488). É o «humano a caminho», o aviso
de uma pausa ou o do fim do atendimento. Nos dois primeiros o assistente está calado pelo modo, e o cliente pode não
ter recebido nada. No do fim o assistente já responde.

1. Vê o `motivo` e procura a linha dele no registo do HND. Todas levam o `tenant_id`.

   | `motivo` | O que aconteceu | Linha no registo |
   |---|---|---|
   | `esgotada` | O envio falhou em todas as tentativas, ou o processo morreu a meio vezes demais | `mensagem_esgotada`. O erro está em `espelho_tentativa_falhou` (na fila) ou na linha acabada em `_falhou` (sem fila) |
   | `sem_credencial` | O canal não tem ligação, não tem *token* no cofre, ou a chave que o abre está errada. **Nenhuma mensagem dele sai** | a linha acabada em `_falhou`, ou `mensagem_repetida_recusada` |
   | `recusada` | O nosso limite por minuto, um contacto sem destinatário, ou a conversa sem canal | a linha acabada em `_nao_saiu`, ou `mensagem_repetida_recusada`, ou `mensagem_ilegivel` |
   | `por_confirmar` | A linha ficou `queued` sem `wamid`: pode ter saído ou não | `mensagem_repetida_por_confirmar` |

   O princípio do nome diz a mensagem: `mensagem_da_passagem`, `aviso_da_abuso`, `aviso_da_degradacao` ou `aviso_do_fim`.
   A classe `sem_ligacao_a_base` aponta para a base ou para o nó.

2. Chega à conversa. Para o «humano a caminho», corre isto como `kamba_batch`, com o *tenant* do registo. Com a
   `kamba_app` sem *tenant* a RLS devolve zero linhas, e isso não quer dizer que não haja nada.

   ```sql
   SELECT h.handoff_id, h.conversation_id, h.status, h.opened_at
     FROM platform.handoffs h
    WHERE h.tenant_id = :tenant
      AND h.status = 'waiting'
      AND h.opened_at > now() - interval '1 day'
      AND NOT EXISTS (SELECT 1 FROM platform.outbound_messages o
                       WHERE o.tenant_id = h.tenant_id
                         AND o.idempotency_key = 'hnd:' || h.handoff_id || ':msg'
                         AND o.wamid IS NOT NULL);
   ```

   Traz também as que não saíram pela janela fechada. As mensagens de pausa e de fim não aparecem aqui: procura em
   `platform.outbound_messages` a chave que começa por `hnd:abuso:`, por `hnd:degradado:`, ou que acaba em `:fim`. Se nem
   a linha se gravou, só o registo o diz.

3. Corrige a causa primeiro. Com `sem_credencial`, a resposta de um colega sai pelo mesmo canal e também falha.
4. Avisa a loja, conforme a mensagem. No «humano a caminho», um colega responde no Chatwoot e o cliente recebe. Numa
   pausa, ninguém foi chamado e a conversa pode não existir lá: a loja contacta o cliente. No fim do atendimento não há
   nada a fazer.
5. **Não reenvies a mensagem à mão**: uma linha `queued` sem `wamid` pode já ter saído (§4).

## 6. O que este runbook não cobre

As outras supressões do guarda (`modo`, `actividade_humana`, `opt_out`) têm substituta por
construção: o «humano a caminho», o aviso de pausa, a confirmação do «PARAR», ou a própria
pessoa que respondeu. Não alertam.
