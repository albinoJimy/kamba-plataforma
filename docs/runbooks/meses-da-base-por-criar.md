# Runbook — falta criar na base um mês que vem

**Esboço** (KAM-582). A métrica, os alertas e a reparação têm ensaio numa base descartável; os comandos do `kubectl`
**não foram ensaiados em `staging`**, e nenhum passo está ratificado.

**Não leva número RB-K**, pela razão do [`orcamento-de-erro.md`](orcamento-de-erro.md): a série
`RB-K01`–`RB-K10` é a lista fechada do [`docs/tecnica/09`](../tecnica/09_Topologia_Operacao_Escala.md)
§13.

| Campo | Valor |
|---|---|
| Cenário | A tarefa que cria os meses seguintes das tabelas partidas falhou, ou não correu |
| Severidade | P3 (*proposta*): faltam dias para o mês, e nenhuma venda pára se ele chegar sem partição |
| Quem age | Operação |
| Alertas que apontam para aqui | `mes_seguinte_da_base_por_criar` (P3): falta o mês que vem e faltam 10 dias ou menos, ou o mês já virou e a tarefa continua parada; `particoes_por_medir` (P3): ninguém lê a base há 15 minutos |
| Estado | **Esboço** |

**Um P3 não manda mensagem a ninguém, em `staging` nem em produção.** Só o vê quem abre o Alertmanager
([`observabilidade.md`](../observabilidade.md) §4.1).

O que se perde se ninguém agir: nenhuma linha. As do mês sem partição ficam na partição por omissão (`_default`), que
nenhum prazo de retenção apaga, e criar esse mês passa a ser recusado (`23514`).

Nos comandos, `NS` é `kamba-staging` ou `kamba-prod`, e o `N` faz um nome novo de cada vez, para se poder repetir: corre
`N=$(date +%H%M%S)` antes de cada um. O `until` espera que a tarefa comece.

## 1. Ver o que falta

No Prometheus:

| Série | O que diz |
|---|---|
| `base_particao_existe{tabela,mes}` | 1 se o mês existe. `seguinte` e `segundo` são os dois que a tarefa cria. A soma dos dois é quantos há |
| `base_particao_existe{mes="corrente"}` a 0 | normal no primeiro mês de `staging`. Uma base instalada depois do KAM-582 nasce com ele. Nos outros meses, virou sem partição: vai ao §3 |
| `base_particao_omissao_bytes{tabela}` | acima de 0, a partição por omissão recebeu linhas. Em `staging` são as de Dezembro de 2026, e ficam assim até se fazer o §3. Pode não descer enquanto lá houver linhas de outros meses: quem diz é a consulta do §3 |

E a tarefa, com o registo do último *Job*:

```bash
kubectl -n $NS get cronjob particoes-dos-meses-seguintes
kubectl -n $NS get jobs | grep particoes-dos-meses-seguintes
kubectl -n $NS logs job/<o último>
```

`particoes: por criar: events_log_2027_01 (23514)` diz a tabela, o mês e o código:

| Código | O que é | O que fazer |
|---|---|---|
| nenhum *Job* de hoje | a tarefa está parada (`SUSPEND`) ou o cluster não a lançou | §2 |
| `23514` | a partição por omissão já tem linhas desse mês | §3 |
| `55P03` | outra ligação segurava a tabela | repete |
| `28P01`, `InterfaceError` | a senha do `kamba_migrator`, ou a base não responde | resolve isso primeiro ([RB-K08](RB-K08-base-de-dados-e-restauro.md)) |

**Uma tabela partida nova** aparece na métrica sozinha, mas a tarefa só cria os meses das que estão no `ALVOS` do
`db/particoes.py`. Se o alerta toca com uma que lá não está, falta esse passo no código.

## 2. Criar os dois meses seguintes à mão

É a mesma tarefa, corrida agora. Repeti-la não estraga nada, e nunca apaga:

```bash
kubectl -n $NS create job --from=cronjob/particoes-dos-meses-seguintes criar-os-meses-$N
until kubectl -n $NS logs -f job/criar-os-meses-$N; do sleep 3; done
```

`particoes: garantidas as de 2027-01 e 2027-02` é o fim. O alerta cala-se em um a dois minutos.

## 3. O mês já tem linhas na partição por omissão

Vê que meses lá estão. Só o administrador da base as vê:

```bash
kubectl -n $NS exec -i deploy/postgres -- /bin/sh /run/kamba/lancador.sh sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQL'
SELECT date_trunc('month', ocorrido_em AT TIME ZONE 'UTC')::date AS mes, count(*) FROM platform.events_log_default GROUP BY 1 ORDER BY 1;
SELECT date_trunc('month', ts AT TIME ZONE 'UTC')::date AS mes, count(*) FROM dat.llm_call_log_default GROUP BY 1 ORDER BY 1;
SQL
```

Para cada mês da lista, o mais antigo primeiro, trocando `2027-01`:

```bash
kubectl -n $NS create job --from=cronjob/particoes-dos-meses-seguintes mover-2027-01-$N --dry-run=client -o json |
  kubectl patch --local -f - --type=json -o json \
    -p '[{"op":"replace","path":"/spec/template/spec/containers/0/args/2","value":"mover"},{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"2027-01"}]' |
  kubectl create -f -
until kubectl -n $NS logs -f job/mover-2027-01-$N; do sleep 3; done
```

O comando cria o mês e leva para lá as linhas dele, nas duas tabelas, cada uma numa transacção: conta-as antes de tirar
alguma do sítio, e se faltar uma desfaz tudo. Diz quantas levou.

- **A tabela fica fechada enquanto dura**: quem grava um evento espera. No ensaio foram cerca de 1 s para 69 270 linhas em cada
  tabela, e 15 s para um milhão, numa máquina de desenvolvimento. Com milhões de linhas, fá-lo de madrugada.
- **A tarefa tem 600 s.** Passados eles morre sem dizer porquê, e nada mudou na tabela em que ia.
- **`por mover (55P03)`**: outra ligação segurava a tabela há 10 s. Nada mudou; repete.
- **`ja existe`**: não há nada a mover nessa tabela.
- Um mês mais velho do que o prazo de retenção apaga-se na noite seguinte à mudança, onde a purga estiver ligada. É o que
  devia ter acontecido antes; se há uma retenção legal, a purga respeita-a.

No fim corre o §2, e repete a consulta: só devem sobrar os meses que decidiste deixar.

## 4. `particoes_por_medir`

O `onboarding-lote` não lê a base, ou não corre. O registo dele diz `particoes_por_ler` com o código do PostgreSQL. Segue o
[`nome-por-rever.md`](nome-por-rever.md) §4, que trata do mesmo processo.

## 5. Limites

- A tarefa só cria o mês corrente se ele ainda não tiver linhas, que é o caso de uma instalação de raiz. Se já tiver, essas linhas
  **não se apagam no fim do prazo** enquanto estiverem na partição por omissão: depois de o mês acabar, o §3 leva-as.
- **Um mês que virou sem partição deixa de tocar assim que a tarefa volta a correr**: ela cria os seguintes, e não o
  corrente, que já tem linhas. As linhas dele ficam na partição por omissão até alguém fazer o §3. Depois de reparar a tarefa, vê sempre a
  `base_particao_existe{mes="corrente"}`.
- A métrica não vê tabelas partidas por mais de uma coluna, por uma expressão, ou por mês só no segundo nível. Hoje não há
  nenhuma.
- O alerta conta os dias em UTC, como a tarefa.

## 6. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 0.1 | Dezembro 2026 | Primeira versão, com a reparação ensaiada numa base descartável (KAM-582) | Equipa KAMBÁ (redigido por agente) |
| 0.2 | Dezembro 2026 | A tarefa cria o mês corrente numa base que ainda não o tem escrito (KAM-582) | Equipa KAMBÁ (redigido por agente) |
