# Runbook — Off-boarding: um encerramento parado numa fase

**Esboço** (KAM-210, critério 1; actualizado pelo KAM-218). **Não é procedimento ratificado** e nenhum passo foi ensaiado
contra uma pilha com tráfego. O desenho das fases está no [`../offboarding.md`](../offboarding.md) e
no bloco do KAM-098; o processo que as corre, no bloco do KAM-210.

**Não leva número RB-K**, pela razão do [`orcamento-de-erro.md`](orcamento-de-erro.md): a série
`RB-K01`–`RB-K10` é a lista fechada do [`docs/tecnica/09`](../tecnica/09_Topologia_Operacao_Escala.md)
§13.

| Campo | Valor |
|---|---|
| Cenário | Uma fase do encerramento de um tenant está `falhada`; ou `em_curso` com o prazo passado há mais de 24 h; ou `pendente` nas mesmas 24 h **com as fases anteriores concluídas** — podia correr e não correu |
| Severidade | **P2** |
| Quem age | **T2**, com o engenheiro de plataforma (TEN) |
| Alerta que aponta para aqui | `offboarding_fase_parada`, em [`../../infra/compose/prometheus/regras/kamba-offboarding.yml`](../../infra/compose/prometheus/regras/kamba-offboarding.yml) |
| Série | `offboarding_fases_paradas{fase}`, servida pelo `onboarding-lote` |
| Estado | **Esboço.** A folga de 24 h, o `for` de 30 min e o intervalo de 15 min do ciclo são *proposta* |

---

## 1. Qual encerramento

A métrica não leva tenant (`OBS-I`). O encerramento lê-se da `platform.offboarding_run`, **pelo
lote** (`kamba_batch`); a etiqueta `fase` do alerta diz qual procurar.

```sql
SELECT tenant_id, fase, estado, prazo_at, resultado
  FROM platform.offboarding_run
 WHERE estado = 'falhada'
    OR (estado IN ('pendente', 'em_curso') AND prazo_at + interval '24 hours' < now())
 ORDER BY prazo_at;
```

Esta consulta é mais larga do que o alerta: traz também as fases `pendente` que esperam uma anterior
por concluir. A que conta é a **primeira** de cada tenant pela ordem do calendário; as seguintes
esperam por ela.

**Não corrido** contra uma base com dados do Piloto. O `resultado` de cada fase leva contagens,
passos e instantes, e nada do dono.

## 2. O que a fase diz

| Fase | Quem a corre | Causa mais provável hoje | O que fazer |
|---|---|---|---|
| `canal` | `onboarding-lote` | **O *token* do WABA** (`WabaSemTokenError`, desde o KAM-218): `sem_canal` (nenhum canal com `token_ref`), `ambiguo` (o WABA aparece em dois tenants, e o leitor recusa escolher), `sem_segredo` (o cofre não tem o criptograma) ou `nao_abre` (outra KEK, ou um criptograma de outro tenant). Ou a Graph recusou (`GraphRecusouError`, com o estado), ou a KEK `kek_token_cliente` falta ao processo. **Um 404 já não é sucesso** (KAM-332): a repetição do `DELETE` dá 200, e um 404 é um *proxy* mal encaminhado ou um WABA apagado do lado da Meta | Pelo motivo: repor o segredo no cofre, ou a KEK; um `ambiguo` investiga-se antes de tudo — dois tenants com o mesmo WABA é um incidente. Num 404, ver primeiro o encaminhamento do *egress* para a Graph: corrigido, a volta seguinte conclui. Só com o WABA confirmado como apagado no Business Manager se marca a fase, como no último recurso abaixo. Em último caso, cancelar a subscrição à mão no Business Manager e marcar a fase com o resultado, como o código a marca. **Nunca** apagar o WABA nem o número: são do cliente (E1) |
| `pendentes` | `onboarding-lote` | Uma encomenda em curso, uma reserva activa ou um reembolso aberto depois do D7; **ou os telefones da exportação** (KAM-233): sem a `KAMBA_LOTE_IDENTITY_DB_URL`, com a identidade ou o STO a falhar no arranque (`telefones_sem_adaptador` no registo), ou com a decifra a falhar | O `resultado` tem as contagens. Fechar cada uma pelo caminho dela (o dono, ou ops); a volta seguinte conclui. Para os telefones, corrigir a configuração e reiniciar o processo: a fase só fecha com a chave do objecto no `resultado` |
| `exportacao` | `offboarding-dados` | O armazenamento falhou, ou o tenant tem mais de 10 000 objectos (o tecto da listagem do KAM-011); ou a fase `pendentes` fechou **sem** os telefones (um pedido de antes do KAM-233: «a fase pendentes nao entregou os telefones») | Resolver os pendentes; ou, com o STO de volta, chamar `correr_fase` para `exportacao`. Um pedido de antes do KAM-233: voltar a fase `pendentes` a `em_curso`, como `kamba_batch`, e a volta seguinte do lote entrega os telefones e fecha-a |
| `revogacao` | `onboarding-lote` | **O LiteLLM sem a base dele** (o `/key/list` dá 500 «DB not connected» se o proxy arrancou sem a `kamba_litellm` ou sem a `KAMBA_SECRET_DB_LITELLM_PASSWORD`, e a fase pára em `chave_llm`; a base existe desde o KAM-247); o proxy ou o Chatwoot fora do ar, ou sem a base no ambiente (`KAMBA_LLM_PROXY_URL`, `KAMBA_CHATWOOT_URL`); a porta das sessões do painel sem adaptador; uma porta da saga sem adaptador **para um recurso que a saga criou**; ou o tenant ficou `restrito` | O `resultado.passos` diz quais já correram, e os feitos não se repetem: corrigida a causa, a volta seguinte retoma no passo que parou. **Não há passo à mão** desde o KAM-233: a chave sai pelo alias e a conta do Chatwoot suspende-se na própria fase. Um tenant `restrito` não tem aresta para `encerrado` (decisão do fundador) |
| `purga` | `offboarding-dados` | `falhada`: uma unidade levantou, e o `purge_log` tem a linha `falhou` — a `platform.contacts` quando o cofre falhou (a senha do `kamba_identity`, desde o KAM-218) | Corrigir a causa e chamar `correr_fase` para `purga`. **Não se repete sozinha**: cada corrida escreve no `purge_log`, que é *append-only* |
| `purga` (o resto, KAM-332) | `onboarding-lote` | `em_curso` sem concluir: a última linha de `chatwoot.conta` ou de `valkey.trabalhos` no `purge_log` não é `ok`, e a purga dos dados espera por ela | Ler o `erro` da linha `falhou`. O Chatwoot: o `chatwoot_platform_token` e o `KAMBA_CHATWOOT_URL`; se os dois estão certos, a conta pode ainda não ter desaparecido, porque quem a apaga é o Sidekiq do Chatwoot (ver se está de pé e se a fila `low` anda); e, desde o KAM-448, o `doppler_atendimento_escrita`, com que se apagam os segredos dela na mesma unidade ([`atendimento-de-uma-loja.md`](atendimento-de-uma-loja.md)). A fila: a `KAMBA_QUEUE_URL`, ou um trabalho `active` do tenant que só sai quando acabar. A unidade volta a correr sozinha na volta seguinte, e uma linha `falhou` igual à anterior não se repete |
| `certificado` | `offboarding-dados` assina; o dono recebe-o do `onboarding-lote` | `em_curso` com o `documento` no `resultado` e sem `entrega`: **o dono ainda não o recebeu** (não tem email confirmado e não abriu a página, a `KAMBA_SAIDA_DA_LOJA` está desligada, ou o email falha) | Ver no registo do `onboarding-web` os alertas `email_*`. Se o email não for a causa, entregar à mão pelo §2.1. Sem `documento`: o processo dos dados não o assinou, e o registo dele diz porquê |

Uma purga `suspensa_disputa` **não** dispara este alerta, e o certificado atrás dela também não:
espera a disputa, e é o que deve fazer. Uma fase que espera outra por concluir também não: conta a
que está à frente.

### 2.1 Entregar o certificado à mão

1. Tirar o documento, como `kamba_batch`: `SELECT resultado->'documento' FROM platform.offboarding_run WHERE tenant_id = :'tenant' AND fase = 'certificado'`.
2. Mandá-lo ao dono pelo contacto registado, e guardar a prova de que chegou.
3. Se a loja mudou de dono (`SELECT 1 FROM platform.owner_phone_changes WHERE tenant_id = :'tenant' AND estado = 'feita'`), fechar
   primeiro o painel, com o `SQL_FECHAR_O_PAINEL` de `packages/core-ts/src/offboarding/saida.ts`: sem isso, o dono anterior volta a entrar.
4. Só depois, marcar a entrega. A volta seguinte do `offboarding-dados` apaga o contacto do dono e conclui a fase:

```sql
UPDATE platform.offboarding_run
   SET resultado = resultado || jsonb_build_object('entrega', jsonb_build_object('canal', 'painel', 'at', now()))
 WHERE tenant_id = :'tenant' AND fase = 'certificado' AND estado = 'em_curso'
   AND resultado ? 'documento' AND NOT resultado ? 'entrega';
```

**Não corrido** contra uma loja verdadeira. Marcar sem entregar apaga o único contacto que temos do dono.

## 3. Correr uma fase do lado dos dados à mão

`kamba_core.offboarding.correr_fase(abrir_batch, abrir_app, portas, tenant_id, fase, agora)`, com as
mesmas portas do processo. Cada fase pergunta outra vez, sob trinco, se o pedido está vivo e se a
anterior concluiu; correr a mais não duplica nada (KAM-098, critério 9).

## 4. O simulacro em *staging* (KAM-248, critério 7)

**Guião, por correr.** Pela decisão do fundador de 2026-12-09 (P3 = A), o guião fica escrito aqui e a execução
é do **KAM-332**. Antes de correr, quatro condições, cada uma com o seu dono:

- o **projecto Doppler dos *tokens* de cada WABA**, com o *token* só de leitura no `onboarding-lote` (P1 = A) — o
  projecto e o *token* são do fundador, fora do repositório; o leitor é do KAM-332;
- a `main` com este guião reaplicada em *staging* — **cada reaplicação pede a autorização do fundador**;
- um tenant **sintético**, só com números da série 999, ligado ao WABA de ensaio de *staging*: a fase `canal`
  cancela-lhe a subscrição, e o fim do simulacro repõe-a (`POST /subscribed_apps`), numa janela combinada com o
  fundador, como a medição do 404 da Graph (P2 = A).

O que o critério 7 do KAM-210 pede, e como cada parte se mede:

| # | Passo | Como | O que tem de dar |
|---|---|---|---|
| 1 | Semear o tenant sintético, activo, com uma encomenda entregue, um contacto, um objecto no STO, uma chave no LiteLLM e uma conta no Chatwoot | a loja fictícia de *staging* ([`../../db/loja_staging.py`](../../db/loja_staging.py) `semear`) e a saga | o tenant `ativo`, com uma linha por superfície |
| 2 | O pedido do titular, com as duas provas | o painel (`POST /painel/encerramento/provas` e `POST /painel/encerramento`, KAM-332), com o SMS falso de *staging* (`FakeSmsProvider`) e a `KAMBA_CODIGO_POR_EMAIL` e a `KAMBA_SAIDA_DA_LOJA` ligadas, com um email confirmado (sem isso, o primeiro passo recusa); o *token* da ligação é o que o `emitirLigacao` devolve, guardado só durante o passo (a `offboarding_prova` tem o resumo, de que o *token* não se recupera), e nunca vai a registo nem à evidência | as sete fases na `offboarding_run`, a `verificacao` com `confirmacoes` e nada do dono |
| 3 | O calendário comprimido | como administrador da base, o `prazo_at` de cada fase passado para `now()`, **só** nas linhas do tenant sintético | cada volta dos dois processos leva a fase seguinte |
| 4 | Duas voltas seguidas de cada processo | esperar o intervalo do `onboarding-lote` e do `offboarding-dados`, duas vezes | a segunda volta não escreve nada: um `tenant.closed`, uma linha por unidade no `purge_log`, um certificado |
| 5 | Um *crash* em cada fase | apagar o *pod* do processo que corre a fase (`kubectl -n kamba-staging delete pod -l app.kubernetes.io/name=<processo>`) com a fase `em_curso`, e esperar o novo | a fase retoma no passo seguinte, sem efeito repetido (KAM-098, critério 9) |
| 6 | O varrimento por `tenant_id` | a consulta abaixo na base; o STO pelo prefixo `t/<tenant>/`; o LiteLLM pela listagem do alias `tenant-<uuid>`; o Chatwoot pela conta da `handoff_accounts` anotada no passo 1 (que já não deve existir, desde o KAM-332); a fila pelos trabalhos com o `tenant_id` cada tabela com linhas do tenant está **nas retidas do certificado**, com o fundamento — a `tenants` e as contas de pagamento (fiscal), o `kyc_check` e o `fraud_signals` (`retida`), o `onboarding_case` e as três provas que lhe apontam (`kyc_check`, `screening_decision`, `review_case`) —, ou é um **registo do próprio encerramento ou da plataforma** que a purga não apaga por desenho: a `offboarding_run`, o `purge_log`, o `audit_log`, o `events_outbox` (com o `tenant.closed` do passo 4), o `tenant_state_log` e as `entitlements` (desligadas, `ativo = false`, e não apagadas). Qualquer outra é um defeito |

O varrimento da base, como administrador, com o tenant em `:tenant`:

```sql
SELECT format('SELECT %L AS tabela, count(*) AS linhas FROM %I.%I WHERE tenant_id = %L',
              table_schema || '.' || table_name, table_schema, table_name, :'tenant')
  FROM information_schema.columns
 WHERE column_name = 'tenant_id' AND table_schema NOT IN ('pg_catalog', 'information_schema')
\gexec
```

**A evidência** vai para o anexo do KAM-332: o comando de cada passo, a saída redigida (sem ids da Meta, sem
telefones fora da série 999, sem nomes de nó) e o resultado do varrimento.

## 5. Ligar o *token* de leitura do projecto `kamba-meta-tokens` (KAM-332)

O `onboarding-lote`, o `worker-canal-consumidor`, a entrada do `worker-canal` e, em *staging*, o `worker-canal-hnd`
leem o *token* de cada WABA (`meta_client_token`, e o `meta_pin_2fa`) do projecto Doppler `kamba-meta-tokens` **só**
quando `KAMBA_SECRET_DOPPLER_META_TOKENS_LEITURA` está no ambiente. Vazio, que é a omissão nos dois *compose* e no
k3s de *staging*, leem-no do ambiente, como antes. Com ele, essas duas famílias **não** se procuram no ambiente: um
*token* que ainda viva em variável deixa de se ler, e o canal dele pára. O pedido vai à configuração do ambiente
pelo *slug* do Doppler: `stg` em *staging*, `prd` em `prod`.

**Com o *token* de leitura, o Doppler passa a ser condição de arranque destes processos**: cada um descarrega a
configuração antes de aceitar trabalho, e um Doppler que não responde, ou um *token* recusado, deixa-os a reiniciar
(na entrada, pára o CHR, as activações e o AGR, e não só o canal).

**A ordem de operação**, do fundador, por ambiente (`staging` e depois `prod`):

1. Listar os *tokens* de canal que hoje vivem no ambiente dos servidores: as variáveis
   `KAMBA_SECRET_META_CLIENT_TOKEN__<sufixo>`.
2. Copiar cada uma para a configuração do ambiente no projecto `kamba-meta-tokens` (`stg` ou `prd`), **com o mesmo
   nome**, e com o **criptograma** que o processo recebe, e não o valor em claro: o leitor decifra-o com a KEK do
   ambiente, que não vai para o projecto. Em *staging* o criptograma do canal da loja só existe no Secret
   `kamba-staging-valores` (o Doppler do nó tem o valor em claro, que o comando `segredos` cifra): copia-se dessa
   chave do Secret, no nó, sem o mostrar no terminal. Depois de uma rotação da KEK, repete-se a cópia.
3. Confirmar no painel do Doppler que cada nome copiado existe na configuração certa. Não se mostra o valor.
4. Só então pôr o *token* de leitura no ambiente dos servidores, e reiniciar os processos. No k3s de *staging*, na
   chave `KAMBA_SECRET_DOPPLER_META_TOKENS_LEITURA` do Secret: dado pelo Doppler do nó, entra em cada corrida
   seguinte do `segredos`.
5. Medir: os processos arrancam sem reinícios, um envio do Outbound e uma fase `canal` de ensaio leem o *token*.
   Um `sem_segredo` na fase `canal`, ou um envio que falha com o cofre, diz que falta um nome no projecto; um ciclo de
   reinícios no arranque diz que o Doppler não respondeu ou recusou o *token*.
6. **Recuar**: tirar o *token* de leitura e reiniciar os processos, que voltam a ler o ambiente. No k3s de *staging*,
   tirá-lo do Doppler do nó **não chega**: o `segredos` guarda a chave que já está no Secret. Esvazia-se à mão a chave
   `KAMBA_SECRET_DOPPLER_META_TOKENS_LEITURA` do Secret `kamba-staging-valores`, e reiniciam-se os Pods dos quatro
   processos. Depois volta-se ao 2.

`KAMBA_META_TOKENS_PROJECTO` só se dá se o projecto tiver outro nome; vazio, é `kamba-meta-tokens`.

## Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 0.1 | Novembro 2026 | Esboço, com a regra do KAM-210 | Equipa KAMBÁ |
| 0.2 | Novembro 2026 | KAM-218: a fase `canal` com a Meta ligada e os motivos do *token*; as fases de dados no `offboarding-dados`; a purga dos contactos pelo cofre; a entrega manual do certificado aponta para o §7 do `../offboarding.md` | Equipa KAMBÁ |
| 0.3 | Novembro 2026 | KAM-247: a linha da `revogacao` deixa de dar o LiteLLM sem base como o estado de `prod`; o proxy tem a `kamba_litellm`, e o 500 passa a ser o sintoma de um arranque sem ela. | Equipa KAMBÁ |
| 0.4 | Dezembro 2026 | KAM-248: o §4, o guião do simulacro em *staging* (critério 7 do KAM-210), pela decisão do fundador de 2026-12-09 (P3 = A); a execução é do KAM-332. | Equipa KAMBÁ |
| 0.5 | Dezembro 2026 | KAM-332: na linha da fase `canal`, um 404 da Graph deixa de ser sucesso; o passo 2 do simulacro usa as rotas do painel e espera pelo adaptador de e-mail; a linha do resto da purga (o Chatwoot e a fila, no processo de lote) e o varrimento da conta e da fila no simulacro. | Equipa KAMBÁ |
| 0.6 | Dezembro 2026 | KAM-332, o PR de `prod`: o §5, a ordem de operação para ligar o *token* de leitura do projecto `kamba-meta-tokens` sem cortar os canais cujo *token* ainda vive no ambiente | Equipa KAMBÁ |
| 0.7 | Dezembro 2026 | KAM-417: o Medusa sai da revogação, das pré-condições e do varrimento do simulacro. | Equipa KAMBÁ (redigido por agente) |
| 0.8 | Dezembro 2026 | KAM-448: a unidade `chatwoot.conta` apaga também os segredos do atendimento da loja | Equipa KAMBÁ |
| 0.9 | Dezembro 2026 | KAM-548: o PIN da confirmação em dois passos apaga-se do cofre depois de a loja encerrar | Equipa KAMBÁ (redigido por agente) |
| 0.10 | Dezembro 2026 | KAM-098: o certificado espera pelo dono, e a entrega à mão (§2.1) passa a ser só a marca na fase. | Equipa KAMBÁ (redigido por agente) |
| 0.11 | Dezembro 2026 | KAM-098: a unidade `chatwoot.conta` falha enquanto a conta não desaparecer do Chatwoot | Equipa KAMBÁ (redigido por agente) |
