# Runbook RB-K08 — Base de dados indisponível ou corrompida; restauro PITR

| Campo | Valor |
|---|---|
| ID | **RB-K08** |
| Versão | 1.6 |
| Cenário | WAL parado, *host* perdido, erro de integridade, corrupção lógica (migração, *bug*), ou restauro mensal falhado |
| Severidade | **P1** (WAL parado, *host* perdido, corrupção); **P2** (restauro mensal falhado) |
| Alertas que o activam | `copia_arquivo_parado` (P1, 5 minutos sem um segmento no destino); `copia_atrasada`, `copia_completa_atrasada`, `copia_restauro_por_provar` e `copia_restauro_falhado` (P2). Regras em [`kamba-copia.yml`](../../infra/compose/prometheus/regras/kamba-copia.yml) |
| Gatilho manual | Serviços com erro de ligação à base nos logs (o Prometheus não raspa o Postgres, e o caminho do *webhook* não toca na base: o `ingress_parado` não o apanha, embora o §9.2 lhe dê o destino «RB-K01/K08»); erro de integridade visto em logs; uma migração ou *bug* que escreveu mal; o simulacro trimestral ([`simulacro-de-dr.md`](simulacro-de-dr.md)) |
| Nível de degradação | **N5** (doc 09 §12): BD só de leitura ou lenta — o ingress continua a aceitar e a enfileirar, sem confirmações de dinheiro |
| Dono | Plataforma/SRE |
| Última revisão | 2026-12-29 (KAM-575) |
| Último ensaio | **Nunca como mesa-redonda** (roteiro em [`folha-de-ensaio.md`](folha-de-ensaio.md) §3.3). Os comandos de restauro correram no **ensaio local** do KAM-085 (anexo A), conduzido por quem escreveu o ensaio — não é o critério 2. Credor: o fundador |
| Linha canónica | [`../tecnica/09_Topologia_Operacao_Escala.md`](../tecnica/09_Topologia_Operacao_Escala.md) §13, linha RB-K08; §8 (backups e DR) |
| Estado | **Proposta**, não ensaiada por quem não a escreveu |

---

## 0. Antes de começar

- **Enquanto não houver fornecedor (KAM-105), não há cópia nenhuma para restaurar.** O processo está escrito e
  ensaiado ([`../evidencia/KAM-575.md`](../evidencia/KAM-575.md)), arranca, não envia nada, e os alertas tocam.
  Até lá, perder o *host* é perder os dados.
- **Quem faz a cópia é o `copia-base`**, e não o contentor da base. O que o anexo A, linha 1, mediu (uma cópia
  a falhar reiniciava a base) deixou de se aplicar: o PostgreSQL só pousa ficheiros numa pasta.
- **Quem pediu para se apagar depois da cópia volta com ela.** A base reposta não sabe que se apagou, nem que
  pediu. O registo está fora do servidor (`apagamentos/`), e o comando do anexo B repete os apagamentos. **Sem o
  fornecedor da cópia (KAM-575) não há registo de fora**, e em produção, por isso, também não se apaga ninguém.
- **Antes de arrancar os serviços sobre uma base reposta, pára as duas purgas e o apagamento a pedido** (KAM-564,
  KAM-576): suspende o `retencao-e-purga` e põe a `KAMBA_PURGA_DO_CHATWOOT` e a `KAMBA_APAGAR_A_PEDIDO` em `desligada`. As retenções legais postas depois
  da cópia não estão nela, e a purga apagava o que elas guardam. Volta a aplicá-las, e só depois liga.
- **Não há âncora diária automática do `audit_log`** (KAM-071/KAM-078).

## 1. Cenário e gatilho

| Ramo | Sinal | Vai para |
|---|---|---|
| **A — o Postgres não responde** | `pg_isready` falha; serviços com erro de ligação | §2.1, depois §3.1 |
| **B — disco cheio ou WAL parado** | `copia_arquivo_parado`; `df` acima de 90%; `pg_wal` a crescer | §2.2, depois §3.2 |
| **C — *host* perdido** | o *host* não volta | §3.3 (restauro completo) |
| **D — corrupção lógica** | dados errados escritos por migração ou *bug*, com o primário vivo | §3.4 (PITR) |
| **E — uma cópia em atraso, ou o restauro mensal falhou** | os quatro alertas P2 | §3.5 |

O WAL é P1 e o restauro mensal é P2, e a ordem não é arbitrária: o WAL parado é perda
de dados **a acontecer agora**; o restauro falhado é a descoberta de que a rede de
segurança pode não estar lá — grave, mas sem relógio a correr.

## 2. Diagnóstico

### 2.1 O Postgres responde?

```bash
docker ps -a --filter label=com.docker.compose.project=kamba-prod --filter label=com.docker.compose.service=postgres
docker exec kamba-prod-postgres-1 \
  sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
docker logs --since 30m kamba-prod-postgres-1
# Desde o KAM-225 o servidor regista em `jsonlog`, no volume `postgres-log`: o
# `docker logs` só tem o arranque, até «redirecting log output to logging
# collector process». O resto lê-se assim — as linhas da última hora, sem o
# texto das consultas (`log_min_error_statement=panic`):
docker exec kamba-prod-postgres-1 \
  sh -c 'tail -n 50 "$(ls -t /var/log/postgresql/*.json | head -1)"'
```
`verificado` o `pg_isready` na imagem `pgvector/pgvector:0.8.7-pg18` do compose,
num contentor isolado, a 2026-11-09 («accepting connections»). `não verificado`
contra produção. O `docker logs` com o colector ligado mediu-se no KAM-225
(`../evidencia/KAM-225.md` §2); o `tail` do `jsonlog` é `não verificado`.

```bash
# Está em recuperação (réplica, ou restauro a meio)? «f» é primário normal.
docker exec kamba-prod-postgres-1 \
  sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "SELECT pg_is_in_recovery()"'
```
`verificado` na mesma imagem a 2026-11-09 (devolve `f`).

### 2.2 Disco e WAL

```bash
docker exec kamba-prod-postgres-1 df -h /var/lib/postgresql
docker exec kamba-prod-postgres-1 \
  sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "SELECT * FROM pg_stat_archiver"'
```
Um `failed_count` a subir quer dizer que o PostgreSQL não consegue pousar segmentos na pasta. Com o destino em
baixo ele **não** sobe: aí o que cresce é a fila do `copia-base`.

No cluster, e no compose com `docker exec kamba-prod-copia-base-1` no lugar de `kubectl … --`:

```bash
kubectl -n kamba-prod exec deploy/copia-base -- sh -c 'ls -l /arquivo /arquivo/fila; tail -n 20 /arquivo/falha-*'
kubectl -n kamba-prod logs deploy/copia-base --since=1h
```
- `ligado` em falta: não há destino, ou os dados não podem sair (`sem_destino`, `copia_recusada` no registo).
- fila a crescer: o destino não responde. O `falha-archive-push.txt` diz porquê.
- `perdido`: a fila encheu e há segmentos que se perderam. O processo faz uma cópia nova sozinho, e até ela acabar
  a idade do arquivo conta desde a perda.

O que o destino guarda, e se um segmento fechado agora lá chega (`info` e `check` do pgBackRest). O lançador é o
que lhe dá os segredos; sem ele, o comando recusa:

```bash
kubectl -n kamba-prod exec deploy/copia-base -- sh /run/kamba/lancador.sh python repor.py --ver
```

`verificado` no ensaio do KAM-575, em contentores e num cluster descartável.

### 2.3 A cadeia do `audit_log`

```bash
python db/auditoria.py verificar --tenant "<tenant_id>"
python db/auditoria.py verificar --tenant "<tenant_id>" --ancora "<ficheiro-da-ancora>"
```
Sai **0** com «cadeia intacta» e **2** com «SEV1 auditoria» no stderr
([`../auditoria.md`](../auditoria.md)). **Hoje não há onde o correr:** a ferramenta liga-se
pelo `db/ligacao.py` (`KAMBA_DB_HOST`, por omissão `127.0.0.1`, `KAMBA_DB_PORT`,
`KAMBA_DB_NAME` e `KAMBA_SECRET_DB_BATCH_PASSWORD`), e o `postgres` de produção não publica
porta e só está na rede interna `data`. Precisa de um contentor de operação nessa rede com
o repositório e as dependências — que o compose não tem. `não verificado`; a falta está na
evidência §5. Depois de um
PITR, usa-se a **última âncora anterior a T** (anexo A, linha 9).

## 3. Mitigação

### 3.1 Ramo A — o Postgres não responde

1. Ler os logs do §2.1. Se for falta de memória ou de disco, ir ao ramo B.
2. `docker restart kamba-prod-postgres-1`, **uma**
   vez. Se não voltar em 5 min, é ramo C. (`não verificado` contra produção.)
3. Enquanto está em baixo, o sistema está em **N5**: o GWY continua a responder e a
   enfileirar no Valkey; nenhum serviço confirma dinheiro.

### 3.2 Ramo B — disco cheio ou WAL parado

1. **A loja não pára.** Com o destino em baixo a base continua a escrever, e a fila guarda até 8 GiB, ou até só
   sobrarem 15% de disco. **Enquanto não voltar, perder o servidor é perder tudo desde o último segmento
   arquivado.** Escreve essa hora no incidente: é a da idade que o alerta mostra.
2. Vê a razão no §2.2 e fala com o fornecedor. Quando ele volta, a fila esvazia-se sozinha.
3. Acima do limite os segmentos deitam-se fora, para a base não parar. Entre a perda e a cópia seguinte não se
   consegue voltar a um instante. **Não se apaga nada à mão**, nem na fila nem no `pg_wal`.
4. Se o `pg_wal` cresce e a fila não, é a pasta: permissões ou disco. O PostgreSQL guarda o segmento até a
   entrega resultar, e aí sim um disco cheio pára a base.

### 3.3 Ramo C — *host* perdido (restauro completo)

1. **Declarar o incidente** e escolher o restauro — decisão humana (o primeiro passo
   que o simulacro do KAM-085 não mede).
2. Novo *host* por IaC: [`../../infra/README.md`](../../infra/README.md) §5 («host
   novo em 30 min»).
3. **Com a base e o `copia-base` parados**, repor sobre o volume novo e vazio. Sem cofre, a chave da cifra é a da
   cópia guardada fora ([RB-K07](RB-K07-rotacao-de-segredos.md) §3.6).

   No cluster, com a pilha já instalada, os segredos incluídos (`verificado` num cluster descartável, também num
   servidor instalado de raiz). Corre-se numa pasta de trabalho: os dois ficheiros `.txt` fazem falta no passo 8. O `noclobber` recusa escrevê-los outra vez: se
   recomeças a meio, guarda os que tens e salta essas duas linhas.

   ```bash
   # a. Pára quem usa a base e fecha a entrada. Guarda o que estava ligado.
   set -o noclobber
   kubectl -n kamba-prod get deploy -o custom-columns=N:.metadata.name,R:.spec.replicas --no-headers \
     | grep -vE '^(postgres|copia-base|queue|seaweedfs|dns|proxy-saida|prometheus|alertmanager) ' > parados.txt
   kubectl -n kamba-prod get cronjob \
     -o jsonpath='{range .items[?(@.spec.suspend==false)]}{.metadata.name}{"\n"}{end}' > tarefas.txt
   while read -r n; do kubectl -n kamba-prod patch cronjob "$n" -p '{"spec":{"suspend":true}}' < /dev/null; done < tarefas.txt
   kubectl -n kamba-prod scale $(awk '{print "deploy/" $1}' parados.txt) --replicas=0

   # b. A base primeiro, e só ela.
   kubectl -n kamba-prod scale deploy/postgres --replicas=0
   kubectl -n kamba-prod wait --for=delete pod -l app.kubernetes.io/name=postgres --timeout=5m

   # c. O copia-base leva o que falta. Repete até não listar nada; num servidor novo já está vazia.
   kubectl -n kamba-prod exec deploy/copia-base -c copia-base -- ls /arquivo/fila
   kubectl -n kamba-prod scale deploy/copia-base --replicas=0
   kubectl -n kamba-prod wait --for=delete pod -l app.kubernetes.io/name=copia-base --timeout=5m

   # d. Repõe. Repete o `logs` até sair o resultado.
   kubectl -n kamba-prod get deploy copia-base postgres -o json \
     | python infra/backup/repor_no_cluster.py --por-de-lado | kubectl create -f -
   kubectl -n kamba-prod logs -f pod/repor-a-base
   kubectl -n kamba-prod delete pod repor-a-base
   ```
   - **O `parados.txt` e o `tarefas.txt` só se escrevem uma vez.** Repetidos com tudo parado, nada se religava no fim.
   - **`--por-de-lado`** muda o nome à base que lá está, a que a instalação criou ou a estragada, para
     `docker.antes-<hora>`, e não apaga nada. Sem espaço para as duas, recusa. Se o passo d se
     repete, a base verdadeira é a da hora **mais antiga**. Sem a opção, o comando recusa um volume
     com uma base.
   - **«ha N segmentos na fila», «segmentos que nao chegou a entregar» ou «perderam-se segmentos»**: há escritas que só
     existem neste servidor. Liga a base e o `copia-base`, espera, e volta ao passo b. Se o destino não as aceita (o
     volume da base perdeu-se e a base nova encheu a fila, por exemplo), `--sem-a-fila` repõe sem elas e guarda a fila em
     `/arquivo/fila.antes-<hora>`.
   - **Para voltar atrás, só antes do passo 6.** Depois de o `copia-base` ligar sobre a base reposta, um restauro segue
     essa e não a antiga, e o que se escrevesse na antiga perdia-se. Com a base parada, no servidor, em `/var/lib/rancher/k3s/storage/*_kamba-prod_postgres-data/18`:
     tira-se a pasta `docker` e muda-se o nome da `docker.antes-<hora>` para `docker`. `verificado`.
   - **Se já se voltou atrás depois do passo 6**, o alerta do arquivo toca e o `/arquivo/estado.json` do `copia-base` tem
     `abandonada`. Não se perdeu nada: repete o passo 3 com `--linha N`. O N lê-se antes de parar a base, como no §3.4,
     passo 4, na pasta `docker`. `verificado`.
   - **«ainda corre, ou nao fechou em condicoes»**: liga e volta a parar a base, para ela fechar bem. Se ela já não
     arranca, muda à mão, na mesma pasta do servidor, o nome da `docker` para `docker.antes-<hora>`, e repete o passo d.
     A mudança à mão com esse ficheiro lá é `não verificado`.
   - Uma base que ficou a meio não arranca: o `postgres` reinicia sem parar, com «could not restore file».

   Fora do cluster (`verificado` no ensaio), com a credencial de **leitura**:

   ```bash
   docker run --rm --env-file repor.env -v <volume novo da base>:/var/lib/postgresql <imagem do copia-base> \
     python repor.py --para /var/lib/postgresql/18/docker
   ```
   O `repor.env` tem modo 0600 e apaga-se no fim. Leva `KAMBA_ENV=prod`, `KAMBA_COPIA_ENDPOINT`,
   `KAMBA_COPIA_BUCKET`, `KAMBA_COPIA_REGIAO`, `KAMBA_COPIA_APD_REF`, `KAMBA_DB_NAME`, `POSTGRES_USER`,
   `KAMBA_SECRET_BACKUP_REPO_CIFRA_PASSPHRASE` e `KAMBA_SECRET_BACKUP_REPO_CREDENCIAIS__leitura`. **Não leva o
   `HTTPS_PROXY`** do compose: fora da rede da pilha esse nome não existe, e o comando falha a ligar.

   Repõe, recupera até ao último segmento guardado, confere os índices, as contagens e a cadeia do `audit_log`, e
   imprime até que minuto voltou (`ate`; vazio quer dizer o fim da última cópia, sem nada escrito depois). Sai com «NAO REPOS» se alguma coisa não confere, e aí não se arranca.
   **«a recuperacao parou antes do ultimo segmento»** ou **«um segmento do arquivo nao se conseguiu ler»**: a base
   está na pasta, inteira até esse ponto, e falta o que vem depois. Tenta outra vez num volume vazio, que pode ter
   sido a rede. Se se repete, usa o passo 4. Aceitá-la assim é decisão de quem dirige o incidente, com a perda escrita.
4. **Se alguém apagou ou estragou o que estava no destino**, acrescenta `--destino-em '<hora anterior ao estrago>'`:
   lê as versões guardadas. Só vale 35 dias.
5. Com as duas purgas e o apagamento a pedido parados (§0), arrancar a base e esperar por `SELECT pg_is_in_recovery()` = `f` (§2.1).
   No cluster:

   ```bash
   kubectl -n kamba-prod scale deploy/postgres --replicas=1
   kubectl -n kamba-prod rollout status deploy/postgres --timeout=5m
   kubectl -n kamba-prod exec deploy/postgres -- \
     sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "SELECT pg_is_in_recovery()"'
   ```
6. Ligar o `copia-base` com a credencial de escrita (`kubectl -n kamba-prod scale deploy/copia-base --replicas=1`). A base reposta está noutra linha temporal, e ele faz logo
   uma cópia completa e um ensaio do restauro. **Até a completa acabar, o alerta do arquivo toca, e é verdade:** o
   que se escreve nesta base ainda não volta. Confirma com o `--ver` do §2.2. `verificado` no ensaio e no cluster.
7. **Repetir os apagamentos feitos desde a cópia** (anexo B), depois de voltar a aplicar as retenções legais e
   **antes** de ligar os serviços e de abrir a entrada aos clientes. Não se pode saltar. Precisa do Chatwoot, que o
   passo a desligou: `kubectl -n kamba-prod scale deploy/chatwoot deploy/chatwoot-worker --replicas=1`. O comando
   está no anexo B, passo 4.
8. Ligar os serviços, correr o *smoke* da pilha, e só depois a entrada e as tarefas. No cluster (`verificado`, menos o *smoke*):

   ```bash
   grep -v '^proxy-tls ' parados.txt \
     | while read -r n r; do kubectl -n kamba-prod scale "deploy/$n" --replicas="$r" < /dev/null; done
   # o smoke, e depois:
   kubectl -n kamba-prod scale deploy/proxy-tls --replicas="$(awk '$1 == "proxy-tls" { print $2 }' parados.txt)"
   while read -r n; do kubectl -n kamba-prod patch cronjob "$n" -p '{"spec":{"suspend":false}}' < /dev/null; done < tarefas.txt
   ```
9. Com a base conferida e uma cópia completa nova, apagar a antiga:
   `kubectl -n kamba-prod exec deploy/postgres -- sh -c 'rm -rf /var/lib/postgresql/18/docker.antes-*'`.

### 3.4 Ramo D — corrupção lógica (PITR)

1. Com o primário **vivo**, fixar T: ler a hora no registo da migração ou do
   *deploy*; correr o `--ver` do §2.2, que fecha um segmento e espera por ele no destino (anexo A, linha 5).
2. **Antes do PITR**, exportar as linhas do `events_outbox` e as marcas de
   `events_consumed` dos consumidores com efeito externo, com margem antes de T
   (anexo A, linha 5).
3. Se a corrupção está confinada a **uma tabela**: restaurar para um *host* lateral e
   corrigir só essa tabela, em vez de PITR do primário — perde-se menos (anexo A,
   linha 8; **proposta**, não ensaiada).
4. Senão, PITR: o §3.3 do passo 3 ao 9, com `--ate '<T, com fuso>'`. No cluster junta-se ao `--por-de-lado`, e a base
   viva fica ao lado até a nova estar conferida; fora dele repõe-se para um volume **novo**. **«o arquivo guardado
   nao chega ao instante pedido»**: o segmento de T ainda não estava no destino. Volta-se atrás (§3.3), liga-se a base e
   o `copia-base`, e repete-se o passo 1.
   - **Segunda tentativa, com outro T, depois de a base já ter sido reposta uma vez:** junta `--linha N`, com a linha em que T
     aconteceu. Sem ela o restauro segue a base reposta, e **dá a base errada sem erro nenhum**. O N lê-se na base verdadeira:
     `kubectl -n kamba-prod exec deploy/postgres -- pg_controldata /var/lib/postgresql/18/docker.antes-<hora>`, em
     «Latest checkpoint's TimeLineID».
   - **Confere no resultado** a `linha` que se seguiu e o `ate`, que tem de ficar logo antes de T.
5. **Os efeitos externos órfãos** (eventos posteriores a T que já tinham produzido
   efeito fora): **proposta deste runbook**, que fica por ensaiar — reimportar o
   exportado no passo 2 **só para os consumidores de efeito externo** e com o
   consumidor interno parado, e reconciliar à mão as encomendas que o PITR apagou.
   O anexo A, linha 7, mediu que reimportar para todos troca um órfão externo por
   63 internos; a escolha entre os dois é do Arquitecto, registada, até haver
   ensaio.
6. Verificar a cadeia com a **última âncora anterior a T** (anexo A, linha 9),
   já com os apagamentos repetidos no §3.3, passo 7.

### 3.5 Ramo E — restauro mensal falhou

P2, sem relógio. O resultado de cada ensaio está em `/arquivo/restauros/`, e a razão em `/arquivo/falha-*.txt`
(§2.2). `inconclusivo` é falta de espaço para o ensaio, e não uma cópia má. Um que falha repete-se no dia
seguinte, e uma cópia que falha repete-se ao fim de 15 minutos. Se falhar duas vezes, repete-o à mão pelo ramo C,
passo 3, para um volume descartável.

## 4. Critério de recuperação

- `pg_isready` aceita ligações e `pg_is_in_recovery()` devolve `f` (§2.1);
- `df` abaixo de 80% e `pg_stat_archiver` com `last_archived_time` a avançar (§2.2);
- `python db/auditoria.py verificar` sai 0 para os *tenants* verificados (§2.3);
- o *smoke* da pilha passa e o `ingress_parado` e o `alvo_em_baixo` resolvem
  (`amtool … alert query` sem eles; ver RB-K01 §2);
- o comando do anexo B saiu com 0, ou com 3 e só pedidos em `retencao_legal`, `pessoa_da_loja` ou `encomenda_por_acabar`.

## 5. Escalamento

Primário → secundário (15 min) → Arquitecto (doc 09 §16). A decisão de PITR, de
desligar o arquivo ou de aceitar órfãos é **do Arquitecto**, registada. Corrupção por
acesso indevido → **RB-K10**. Fornecedor do `repo1` (por decidir, D1).

## 6. Comunicação

- **Interna:** a linha temporal do incidente, com T, a decisão e o RPO efectivo.
- **PMEs:** só se o restauro perder escritas delas (RPO > 0 ou PITR). O texto é o do
  RB-K01 §6 (serviço interrompido), com a frase do que se perdeu — que só se sabe
  depois do restauro. **Proposta, por aprovar** pelo Responsável de Produto.

## 7. Factos de terceiros

| Facto | Estado | Fonte |
|---|---|---|
| `pg_ctl -w` pode voltar antes do fim da recuperação com `hot_standby` | **INDÍCIO** | anexo A, linha 3 |

---

## Anexo A — o que o ensaio do KAM-085 mediu

**Era o §4 até à versão 1.0 desta página**, e é por esse número que o
`specs/EPIC-08` (bloco KAM-085) e a [`../evidencia/KAM-085.md`](../evidencia/KAM-085.md)
o citam. O conteúdo não mudou; os passos do §3 remetem para as linhas por número.

O KAM-085 correu os cenarios A (perda do *host*), B (corrupcao logica) e C (cofre
indisponivel) **num ensaio local**: PostgreSQL 18.6 da imagem do compose, o
pgBackRest do PGDG, a configuracao de `infra/backup/` tal como esta em git, o
esquema real e dados sinteticos. O repositorio era um volume Docker e nao um
`repo1` noutro dominio de falha. Os numeros e os comandos estao em
[`../evidencia/KAM-085.md`](../evidencia/KAM-085.md); a forma de conduzir o
simulacro humano esta em [`simulacro-de-dr.md`](simulacro-de-dr.md).

**Isto nao e o procedimento**, pela razao da secao 3. Sao as correccoes que o
procedimento do KAM-083 tem de trazer escritas — as linhas 1 a 9 encontradas pelo
ensaio, as 10 a 12 por leitura do esquema e dos documentos —, cada uma com o
estado em que ficou:

| # | O que o procedimento tem de dizer | Estado |
|---|---|---|
| 1 | **Antes de montar o arquivo em producao, o contentor do `postgres` leva `init: true`.** Com `archive-async=y` e o `postgres` como PID 1, um `archive-push` que falha (repositorio inalcancavel, stanza em falta) reinicia o cluster inteiro: 13 reinicios em 180 s sem `init`, 0 com `--init`. Nenhum compose deste repositorio tem `init` | **CONFIRMADO** (ensaio `pid1`) |
| 2 | Perda do *host*: `pgbackrest --stanza=kamba restore`, sem alvo, recupera ate ao fim do WAL arquivado. O repositorio **montado so de leitura** basta para restaurar | **CONFIRMADO** (cenario A) |
| 3 | A recuperacao so acabou quando `SELECT pg_is_in_recovery()` devolve `f`. O `pg_ctl -w` pode voltar antes, porque com `hot_standby` o servidor aceita ligacoes a meio da recuperacao | **INDICIO** — comportamento documentado do PostgreSQL; o ensaio esperou pelo `f`, mas com 3 s de *replay* nao ha artefacto que mostre o `pg_ctl` a voltar antes |
| 4 | **Sem cofre, a passphrase do repositorio tem de chegar ao servidor, e nao so ao `pgbackrest restore`.** O `restore_command` que o pgBackRest escreve e um `archive-get` que o servidor corre durante a recuperacao; com a passphrase so no ambiente do `restore`, o restauro passa e o arranque falha. O que funcionou: decifrar a exportacao para `/dev/shm`, conferir a contagem, escrever a passphrase num `/etc/pgbackrest/conf.d/*.conf` com modo 0600, e apaga-lo quando o *host* voltar a ter cofre | **CONFIRMADO** (cenario C) |
| 5 | Corrupcao logica, **com o primario vivo e antes do PITR**: `SELECT pg_switch_wal()` e `pgbackrest check`, para que o instante T esteja no WAL arquivado; exportar as linhas do `events_outbox` e as marcas de `events_consumed` dos consumidores cujo efeito sai da base, **com margem antes de T** — o `criado_at` do *outbox* e o inicio da transaccao e nao o *commit* | os passos correram (B1, B2); **que o `pg_switch_wal` seja necessario nao se ensaiou** — passaram 60 s de `archive_timeout` depois de T; a margem e **proposta** (achado da revisao, nao ensaiado) |
| 6 | PITR: `pgbackrest --stanza=kamba restore --type=time --target="<T>" --target-action=promote`, com T lido no registo da migracao | **CONFIRMADO** |
| 7 | **Depois do PITR, republicar o *outbox* nao basta.** Os eventos posteriores a T perdem-se com o resto, e os efeitos externos que eles ja tinham produzido ficam orfaos (sem a linha que os causou): 63 no ensaio. Reimportar o que se exportou no passo 5 leva os orfaos externos a 0 — **mas o consumidor interno processa os eventos reimportados e produz 63 efeitos sobre encomendas que o PITR apagou**: troca-se o orfao externo por um interno. Qual dos dois se aceita, ou se se reconstroi o produtor a partir dos eventos, e decisao do procedimento | o orfao externo e a troca: **CONFIRMADO**, com o publicador e os consumidores do ensaio (a regra em SQL, sincronos, nao o codigo de producao); a receita: **por decidir** (KAM-083) |
| 8 | O PITR descarta tambem as escritas **boas** posteriores a T: o RPO de uma corrupcao logica e o tempo ate a deteccao (64 s no ensaio), e nao os 5 min que o `docs/tecnica/09` §8.3 lhe da. O procedimento precisa de um ramo para a corrupcao confinada a uma tabela (restaurar para um *host* lateral e corrigir so essa tabela), que o ensaio nao executou | o RPO **CONFIRMADO**; o ramo e **proposta**; a emenda ao §8.3 do doc 09 e do fundador, que nao foi feita aqui |
| 9 | Verificar a cadeia do `audit_log` com a **ultima ancora anterior a T**. A ancora do proprio dia, se for posterior a T, da SEV1 sobre uma cadeia integra (o elo ancorado foi descartado pelo PITR) | **CONFIRMADO** |
| 10 | Depois de promover o *host* restaurado: passar da credencial de restauro (so leitura) a de escrita e fazer um completo novo, porque o ultimo completo e da linha temporal anterior | **NAO VERIFICADO** — o ensaio nao o executou |
| 11 | O *erasure ledger* vive na mesma base: um apagamento feito na janela que o restauro perde perde tambem a sua linha do ledger, e a reaplicacao nao o ve | **NAO VERIFICADO** — raciocinio sobre o esquema (`erasure_ledger`, revisao 0038), nao exercitado |
| 12 | Onde esta a exportacao do cofre. O `infra/backup/cobertura.yaml` escreve que o destino dela e o `repo1`; o `ops/runbooks/secrets-export.md` §4 que o unico destino aceite e um volume offline com dois detentores. O ensaio usou a segunda forma. As duas nao sao equivalentes: no `repo1`, a perda do fornecedor do repositorio leva o backup **e** a exportacao | divergencia entre duas superficies, por resolver (KAM-072) |

---

## Anexo B — repetir os apagamentos depois de um restauro (KAM-576)

Escrito e ensaiado contra um PostgreSQL e um armazém S3 descartáveis; **não ensaiado num restauro verdadeiro**.

1. Os serviços parados, a base, o armazém de ficheiros, o Chatwoot e a saída para fora de pé. No cluster é como o §3.3 os
   deixa no passo 7, e o comando recusa se não estiverem assim.
2. **Voltar a aplicar as retenções legais postas depois da cópia, antes do comando:** ele apaga quem não as tem, e não volta.
   A base reposta não diz quais faltam, e não há registo delas fora do servidor. Pergunta a quem as pede (o Responsável de
   Produto e o jurídico) e **pára aqui até teres a resposta**, mesmo que seja «nenhuma». Cada uma, como `POSTGRES_USER`:

   ```sql
   SELECT platform.audit_append('<loja>'::uuid, 'staff', '<quem opera>', 'retention.hold_aplicado',
                                'retention_hold_contact', '<contacto>', NULL, sha256(convert_to('<motivo>', 'UTF8')));
   -- A loja inteira: 'retention_hold_tenant' e outra vez '<loja>' no lugar do contacto.
   ```
3. Se foi o destino que se estragou (§3.3, passo 4), repõe primeiro a pasta `apagamentos/` a partir das versões guardadas: o
   comando lê a que lá está. `não verificado`: não há comando nosso para isso.
4. No cluster, na pasta do repositório:

   ```bash
   kubectl -n kamba-prod rollout status deploy/chatwoot --timeout=10m
   kubectl -n kamba-prod rollout status deploy/chatwoot-worker --timeout=10m
   kubectl -n kamba-prod get deploy -o json \
     | python infra/backup/repetir_apagamentos_no_cluster.py | kubectl create -f -
   # Repete esta linha até deixar de dizer Pending ou Running. Leva até 6 minutos, ou mais com muitos pedidos.
   kubectl -n kamba-prod get pod repetir-apagamentos \
     -o jsonpath='{.status.phase} {.status.containerStatuses[0].state.terminated.exitCode}{"\n"}'
   ```

   E só depois de o ler:

   ```bash
   kubectl -n kamba-prod logs pod/repetir-apagamentos
   kubectl -n kamba-prod delete pod repetir-apagamentos
   ```

   Fora do cluster, numa execução única da imagem do `onboarding-lote`, com o ambiente dele:
   `node services/onboarding-web/src/reaplicar_apagamentos.ts`.
5. Sai com `0` quando não ficou nenhum, `1` se falhou, e `3` se ficaram pedidos à espera, com o porquê no registo. Outro
   número não é sucesso. Cada `pedido_reposto` é alguém que tinha voltado. Com `1`, ou com `falha` ou `por_aplicar`,
   corrige-se a causa e repete-se: repetir não faz nada a mais.
   - `sem_registo_fora` ou `apagamento_por_configurar`: faltam as `KAMBA_COPIA_STORAGE_*`. **Não se ligam os serviços.**
   - `registo_vazio`: o destino está trocado, ou nunca ninguém pediu para se apagar. Só no segundo caso se repete com
     `--registo-vazio`.
   - `RegistoDeForaIndisponivelError`: o destino de fora recusou ou não respondeu. Pode ser a credencial, a cifra (tem de
     aceitar AES256) ou a saída: o nome do destino tem de estar em `infra/egress/onboarding-lote.yaml`.
6. Ligar a `KAMBA_APAGAR_A_PEDIDO` só depois disto.

O comando não pergunta de que hora é a cópia: repete o registo todo, porque repetir um apagamento que ela já tinha não faz
nada e saltar um traz a pessoa de volta. **O que não alcança:** um pedido escreve-se fora até cinco minutos depois de feito, e só
com a `KAMBA_APAGAR_A_PEDIDO` ligada. Os que se fizeram antes disso, e depois da cópia, perdem-se com a base. E **não dá por
um ficheiro que falte entre outros**: se alguém mexeu no destino, compara antes a pasta `apagamentos/` com as versões guardadas.

## Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Novembro 2026 | O *stub* do KAM-080 passa a runbook no modelo comum (**KAM-083**): cinco ramos (A–E), diagnóstico com comandos marcados, mitigação por ramo que remete para as linhas medidas pelo KAM-085, critério de recuperação e escalamento. A tabela do KAM-085 passa do §4 para o **anexo A**, sem alteração de conteúdo | KAM-083 |
| 1.1 | Novembro 2026 | **KAM-225**: o §2.1 diz que o `docker logs` do `postgres` só tem o arranque, porque o servidor passou a registar em `jsonlog` no volume `postgres-log`, e dá o comando que o lê. | Equipa KAMBÁ |
| 1.2 | 2026-12-28 | **KAM-564**: antes de arrancar sobre uma base reposta param-se as duas purgas (§0 e §3.3). | Equipa KAMBÁ (redigido por agente) |
| 1.3 | 2026-12-29 | **KAM-576**: há um comando que repete os apagamentos feitos desde a cópia (anexo B), e o apagamento a pedido também se pára antes de arrancar (§0, §3.3, §3.4 e §4). | Equipa KAMBÁ (redigido por agente) |
| 1.4 | 2026-12-29 | **KAM-575**: há processo de cópia, com alertas. Diagnóstico pela fila (§2.2), o que se perde com o destino em baixo (§3.2), restauro por um comando, também a partir das versões guardadas (§3.3, §3.4), e o ensaio mensal (§3.5). | Equipa KAMBÁ (redigido por agente) |
| 1.5 | 2026-12-29 | **KAM-575**: os comandos do restauro no cluster, ensaiados num descartável (§3.3): a base pára primeiro e a fila esvazia-se, a base que lá estava fica ao lado, e religa-se só o que estava ligado. Voltar atrás só antes de o `copia-base` ligar, e `--linha` para repetir um restauro. O mesmo caminho para voltar a um instante (§3.4). | Equipa KAMBÁ (redigido por agente) |
| 1.6 | 2026-12-29 | **KAM-576**: o comando que repete os apagamentos no cluster (anexo B e §3.3, passo 7). Deixa de perguntar a hora da cópia, e um registo vazio é um erro. As retenções legais têm comando (anexo B, passo 2). | Equipa KAMBÁ (redigido por agente) |
