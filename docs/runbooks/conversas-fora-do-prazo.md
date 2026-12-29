# Runbook — há conversas no Chatwoot que já deviam estar apagadas

**Esboço** (KAM-564). A volta e os alertas têm ensaio; o procedimento **não foi ensaiado em `staging`**, e nenhum
passo está ratificado.

**Não leva número RB-K**, pela razão do [`orcamento-de-erro.md`](orcamento-de-erro.md): a série
`RB-K01`–`RB-K10` é a lista fechada do [`docs/tecnica/09`](../tecnica/09_Topologia_Operacao_Escala.md)
§13.

| Campo | Valor |
|---|---|
| Cenário | A volta que apaga as conversas do Chatwoot paradas há mais de 90 dias falha numa loja, ou não corre |
| Severidade | P3 (*proposta*): nenhuma loja pára, mas guardamos conversas para lá do prazo que declaramos |
| Quem age | Operação |
| Alertas que apontam para aqui | `conversas_do_chatwoot_fora_do_prazo` (P3), duas voltas seguidas com uma loja em falta; `conversas_do_chatwoot_por_medir` (P3), nenhuma volta acaba há 13 h (*proposta*, os dois) |
| Estado | **Esboço** |

## 1. Ver em que lojas

```sql
SELECT DISTINCT ON (tenant_id) tenant_id, resultado, motivo, linhas, iniciado_at
  FROM platform.purge_log WHERE tabela = 'chatwoot.conversas' ORDER BY tenant_id, iniciado_at DESC, registado_at DESC;
```

O registo do `onboarding-lote` diz porquê, com `outcome` `atendimento_purga_loja_falhou` e a loja:

| `error_code` | O que quer dizer |
|---|---|
| `sem_token_do_atendimento` | o cofre não tem o *token* do Chatwoot dessa loja. Segue o [`atendimento-de-uma-loja.md`](atendimento-de-uma-loja.md) |
| `ProvedorIndisponivelError` | o Chatwoot não respondeu; a volta repete-se de 5 em 5 minutos, seis vezes, e depois de 6 em 6 horas. Logo a seguir a uma instalação é de esperar: o Chatwoot arranca depois |
| `RespostaInesperadaError` | o Chatwoot recusou: o *token* já não é de um administrador da conta, ou a conta está suspensa |

Com `ok` em todas e o alerta a tocar, o Chatwoot aceitou os pedidos e não os cumpriu: quem apaga é a fila `low` do
`chatwoot-worker`. Vê se ele está de pé.

## 2. Nenhuma volta acaba

`outcome` `atendimento_purga_falhou`: a base não respondeu, ou a ligação não é a do `kamba_batch`.

## 3. Ligar e desligar

`KAMBA_PURGA_DO_CHATWOOT` no `onboarding-lote`: só `ligada` a liga. **O que se apaga não volta**, a não ser por uma cópia de
segurança do Chatwoot. Em produção está desligada, e ligá-la é decisão do fundador, com a do `retencao-e-purga`.

**Depois de repor uma cópia da base, desliga-a antes de arrancar o `onboarding-lote`**, e suspende o `retencao-e-purga`. As
retenções legais postas depois da cópia não estão na base reposta, e a volta, que corre logo no arranque, apagava o que elas
guardam. Volta a aplicá-las, e só depois liga.

Para guardar as conversas de um cliente ou de uma loja, aplica um *hold* **antes**: qualquer um deles retém as conversas da
loja inteira no Chatwoot.
