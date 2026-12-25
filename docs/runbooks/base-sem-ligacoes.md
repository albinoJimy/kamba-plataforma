# Runbook — a base está a ficar sem ligações

**Esboço** (KAM-494). O alerta e a soma têm ensaio; o procedimento **não foi ensaiado em `staging`**, e nenhum
passo está ratificado.

**Não leva número RB-K**, pela razão do [`orcamento-de-erro.md`](orcamento-de-erro.md): a série
`RB-K01`–`RB-K10` é a lista fechada do [`docs/tecnica/09`](../tecnica/09_Topologia_Operacao_Escala.md)
§13.

| Campo | Valor |
|---|---|
| Cenário | Os serviços ocupam quase todas as ligações da base. Cheia, ela recusa a seguinte (`53300`), e um cliente que escreve espera pela repetição |
| Severidade | P2 (*proposta*) |
| Quem age | Operação |
| Alertas que apontam para aqui | `base_quase_sem_ligacoes` (P2), acima de 80 % durante cinco minutos (*proposta*) |
| Estado | **Esboço** |

## 1. Ver quem as tem

Na base, como superutilizador:

```sql
SELECT datname, usename, application_name, state, count(*), max(now() - state_change) AS parada_ha
  FROM pg_stat_activity WHERE backend_type = 'client backend'
 GROUP BY 1, 2, 3, 4 ORDER BY 5 DESC;
```

Compara com o máximo de cada serviço no [`infra/ligacoes.yaml`](../../infra/ligacoes.yaml), vezes os Pods dele.

## 2. Decidir

| O que se vê | O que fazer |
|---|---|
| Um serviço acima do máximo dele | É um defeito: abre ligações fora da conta. Reinicia-o, que as larga, e abre um ticket |
| Um serviço no máximo, com as ligações `idle` há mais de um minuto | Num consumidor de eventos é um defeito: largam-se ao fim de 30 s. Reinicia-o. Num servidor com conjunto próprio é normal |
| Muitas `idle in transaction` ou `active` há muito tempo | Alguém espera por uma tranca. Vê quem, com `pg_blocking_pids(pid)`, antes de reiniciar |
| Todos dentro do máximo, e a soma alta | É uso a sério. Depois do pico, volta a fazer a conta do `infra/ligacoes.yaml` |

Durante uma instalação há Pods antigos e novos ao mesmo tempo, e o número sobe uns minutos. A conta já o inclui.

**Se a base já recusa toda a gente**, sobram as duas do acesso de excepção e as três do superutilizador: liga por
aí, e reinicia primeiro o serviço com mais ligações.

## 3. Subir o máximo da base

É a última coisa, e não a primeira. Muda-se o `max_connections` no `infra/ligacoes.yaml` e nos dois *compose*, e
geram-se os manifestos. **Reinicia a base**, e durante esses segundos ninguém compra. Cada ligação usada gastou cerca
de 2,4 MB no ensaio do KAM-494, e o limite de memória da base é 5 GB.

## Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Dezembro 2026 | Emissão (KAM-494) | Equipa KAMBÁ (redigido por agente) |
