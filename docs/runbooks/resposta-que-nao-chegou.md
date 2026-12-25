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
reenvio único do efeito 60 s depois, ou no tempo que a Meta pediu (KAM-227, KAM-462), e se ele também falhar conta duas vezes. A acção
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

Uma mensagem do HND não saiu e não se tenta mais (KAM-488): o «humano a caminho», o aviso da pausa ou o do fim do
atendimento. O assistente está calado pelo modo, e o cliente pode não ter recebido nada.

1. Vê o `motivo`. **`sem_credencial`**: o canal não tem *token* no cofre, e nenhuma mensagem dele sai. Corrige-se o
   segredo antes de mais nada. **`esgotada`**: o envio falhou em todas as tentativas. A classe do erro está no registo
   `espelho_tentativa_falhou`, em `error_code`; `sem_ligacao_a_base` aponta para a base ou para o nó.
2. Chega à conversa. Quando a mensagem não passou pela fila, o registo `mensagem_esgotada` tem o `tenant_id`. Quando
   passou, não o tem: procura as passagens abertas sem a mensagem delas.

   ```sql
   SELECT h.tenant_id, h.handoff_id, h.conversation_id, h.opened_at
     FROM platform.handoffs h
    WHERE h.opened_at > now() - interval '1 day'
      AND NOT EXISTS (SELECT 1 FROM platform.outbound_messages o
                       WHERE o.tenant_id = h.tenant_id
                         AND o.idempotency_key = 'hnd:' || h.handoff_id || ':msg'
                         AND o.wamid IS NOT NULL);
   ```

3. Avisa a loja, para um colega responder no Chatwoot: a resposta dele chega ao cliente. **Não reenvies a mensagem à
   mão**: uma linha `queued` sem `wamid` pode já ter saído (§4).

## 6. O que este runbook não cobre

As outras supressões do guarda (`modo`, `actividade_humana`, `opt_out`) têm substituta por
construção: o «humano a caminho», o aviso de pausa, a confirmação do «PARAR», ou a própria
pessoa que respondeu. Não alertam.
