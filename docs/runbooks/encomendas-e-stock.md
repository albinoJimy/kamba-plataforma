# Runbook — uma encomenda que não bate certo com o stock

**Esboço** (KAM-044). O que a tarefa corrige e o que deixa aberto corre nos testes contra um PostgreSQL real; o procedimento **não foi ensaiado em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | A reconciliação encontrou uma encomenda que não bate certo com as reservas, com o total ou com o registo dela, e não a corrigiu sozinha |
| Severidade | P2 (*proposta*) |
| Quem age | Uma pessoa da operação |
| Prazo | 1 dia útil de Luanda (*proposta*) |
| Alertas que apontam para aqui | `encomendas_por_reconciliar`, P2; `reconciliacao_das_encomendas_parada`, P2; `encomendas_por_reconciliar_por_medir`, P2 |
| Estado | **Esboço** |

## 1. O que está aberto

O CronJob `reconciliacao-de-encomendas` corre de cinco em cinco minutos, corrige o que tem um lado certo e fecha-o na mesma volta. O que passa dos cinco minutos espera por uma pessoa.

```bash
kubectl -n kamba logs -l app.kubernetes.io/name=reconciliacao-de-encomendas --since=1h | grep reconciliacao_
```

O que está aberto, só leitura e sem dados do cliente:

```sql
SELECT i.tenant_id, i.order_id, o.numero_publico, i.tipo, i.detalhe, i.aberta_at
  FROM platform.order_reconciliation_issues i
  LEFT JOIN platform.orders_mirror o ON o.tenant_id = i.tenant_id AND o.id = i.order_id
 WHERE i.estado = 'aberta' ORDER BY i.aberta_at;
```

## 2. O que fazer com cada uma

| `tipo` e `detalhe.sentido` | O que é | O que fazer |
|---|---|---|
| `reserva_sem_encomenda`, `estado_sem_reserva` | Uma encomenda à espera de pagamento sem stock guardado, e o stock já não chega ou o prazo dela já passou | Fora do prazo, a loja cancela-a. Sem stock, dizer à loja. Se houver mais unidades, ela corrige o stock no painel e a volta seguinte guarda-as. Se não houver, cancela-se a encomenda antes de o cliente a pagar |
| `divergencia_de_linhas`, `reservas` | O stock guardado não é o que se pediu, e o que falta não chega | O mesmo |
| `divergencia_de_linhas`, `total` | O total que o cliente vê não é a soma das linhas com a entrega. É um defeito do programa, e o total não se muda depois de criada | Se está por pagar, a loja cancela-a e o cliente volta a pedir. Se está paga, comparar com o que se cobrou e abrir um ticket |
| `divergencia_de_linhas`, `linhas_ilegiveis` | O que o cliente pediu não se lê. É um defeito do programa | O mesmo do total |
| `reserva_sem_encomenda`, `contador` | O artigo diz ter guardadas mais unidades do que as reservas somam, ou as reservas não cabem no stock. **A mais, podem ser vendas antigas já pagas** (antes da revisão `0094` a venda não descia o stock) | Contar as unidades com a loja antes de mexer. Não há correcção pelo painel: abrir um ticket com o artigo, a contagem e o `detalhe` |
| `estado_divergente`, `registo` | O estado não é o do último passo registado. Vale o da encomenda | Alguém escreveu na base por fora do programa. Procurar quem, com o `audit_log`, e abrir um ticket: não há correcção pelo painel |
| `reserva_sem_encomenda`, `reserva_sem_estado` | A tarefa devia ter corrigido, e rebentou | Ver o erro `reconciliacao_da_loja_falhou` no registo da tarefa |

Não se fecha uma linha à mão: a volta seguinte fecha a que deixou de se ver, e abre outra vez a que continua.

## 3. A tarefa parou

Com `reconciliacao_das_encomendas_parada`, há mais de vinte minutos que nenhuma volta corre sem falhas. Ver se ela arranca (`kubectl -n kamba get cronjob reconciliacao-de-encomendas`, coluna `LAST SCHEDULE`) e o registo da última: `reconciliacao_da_loja_falhou` diz a loja e o erro. Uma só loja que falhe sempre também o acende, e as outras continuam a ser conferidas.

## 4. O que estes alertas não vêem

- **O stock de cada ponto.** Confere-se o total do artigo, e não a repartição pelos pontos de stock.

Com `encomendas_por_reconciliar_por_medir`, falta quem leia: ver o `onboarding-lote` (`kubectl -n kamba get pods`) e, no registo dele, `divergencias_por_ler`, que quer dizer que a base não respondeu ([`base-sem-ligacoes.md`](base-sem-ligacoes.md)).

## 5. Controlo de versões

| Versão | Data | Descrição | Autor |
|---|---|---|---|
| 0.1 | Dezembro 2026 | KAM-044: primeira versão, em esboço | Equipa KAMBÁ (redigido por agente) |
