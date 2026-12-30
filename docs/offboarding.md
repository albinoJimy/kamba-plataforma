# Off-boarding de um tenant — o pedido, a exportação, a revogação, a purga e o certificado

| Campo | Valor |
|---|---|
| Documento | `docs/offboarding.md` |
| Ticket | KAM-098 — Off-boarding: exportação, revogação, purga e certificado; KAM-210 e KAM-218 — o off-boarding em produção; KAM-248 — o que depende de fora |
| Estado | **Proposta.** As fases estão na revisão do off-boarding e medidas em `db/tests/test_offboarding.py` e em `packages/core-ts/tests_bd/offboarding.bd.test.ts`; o processo de lote corre as fases do lado TypeScript desde o KAM-210, e as de dados correm no processo `offboarding-dados` desde o KAM-218 (§6 e §7); algumas portas para fora continuam sem adaptador (§6). Todos os prazos são *proposta* |
| Âmbito | O que acontece, e em que ordem, quando uma PME pede para sair ou quando T&S encerra um tenant suspenso; o que se apaga, o que fica e porquê; e o que fazer quando uma fase pára |
| Fontes | `docs/tecnica/10` §15.2; `docs/tecnica/08` §8.4, §8.8 e §11; `specs/02` §3.55 e §3.77; ADR-010, ADR-014; E1, E3 §6 |

| Aprovação | Nome | Data |
|---|---|---|
| Fundador | *(por ratificar)* | — |

## 1. As sete fases

Uma linha por fase em `platform.offboarding_run`, escritas todas pelo pedido com o prazo de cada
uma. Cada fase lê o seu estado antes de agir e é idempotente: correr outra vez não repete nada, e
uma fase que parou a meio retoma no passo seguinte.

| Fase | Prazo (*proposta*) | Quem a corre | O que faz |
|---|---|---|---|
| `verificacao` | D0 | `abrirPedido` (TS) | Exige as **duas** confirmações do titular — o OTP ao telefone provado e a ligação ao e-mail registado —, ou, por T&S, um tenant `suspenso` e a referência da decisão. Escreve as sete fases |
| `canal` | D1 | `desligarCanal` (TS) | Cancela a subscrição de *webhooks* de cada WABA e põe o canal `desligado`: o CHR deixa de encaminhar, e é isso que bloqueia encomendas novas. **O WABA e o número ficam do cliente** |
| `pendentes` | D7 | `verificarPendentes` (TS) | Conta encomendas em curso, reservas activas e reembolsos abertos. Sem pendentes, conclui; uma encomenda em disputa não impede, e fica escrita para a purga |
| `exportacao` | D7 | `exportar` (Python) | O pacote ao titular: clientes, encomendas, conversas, consentimentos, a lista de ficheiros e (KAM-210) os bytes até ao tecto, e (KAM-218) as ofertas e a prova de aceite, em JSON e CSV, com manifesto e `sha256`. Uma geração nova a cada pedido, cada uma auditada |
| `revogacao` | D7 | `revogar` (TS) | Só no D7 e com a exportação concluída: a chave LiteLLM, a *inbox* do Chatwoot, os entitlements a `false`, os canais `encerrado` e o tenant `encerrado`, com o evento do encerramento |
| `purga` | D30 | `purgar` (Python) | Apaga os dados operacionais pelos caminhos medidos, com o `purge_log`. Uma disputa ou um *hold* legal suspendem-na |
| `certificado` | D30 | `emitir_certificado` (Python) | O que saiu e o que ficou, com fundamento, assinado; entregue ao titular |

## 2. Cancelar

O titular cancela até ao D7 — **só o pedido dele**: um encerramento por T&S não o cancela o dono, e um
pedido de T&S sobre um pedido vivo do titular toma-o. O canal volta ao estado de antes (a subscrição
refaz-se), as fases por fazer ficam `cancelada`, e nada se apaga. Um pedido novo, verificado de novo,
**reabre** um cancelado, e o calendário recomeça do novo D0.

## 3. O que fica, e porquê

* **Os registos fiscais** (encomendas, pagamentos e o que os aponta, incluindo a linha do tenant e
  as contas de pagamento): ficam pelo prazo do CGT, que está **NÃO VERIFICADO**. Sem
  `fiscal_retention_years` definido, nada fiscal se apaga. O `payment_events` não tem
  identificadores directos de ninguém (o inventário do *gate* 8 di-lo coluna a coluna).
* **O que está em disputa**: com um *hold* legal no tenant ou num contacto dele, ou uma encomenda
  `em_disputa`, a purga fica `suspensa_disputa` e nada sai. Levantado o *hold*, a purga corre.
* **O que ainda não tem caminho**: os casos de onboarding e o que deles depende, as ingestões do
  catálogo e os trabalhos de foto. Ficam `recusada` / `sem_caminho` no `purge_log` e no certificado,
  nunca como apagados. **Os contactos saem desde o KAM-218**: o processo dos dados apaga-os pelo cofre
  (o *crypto-shredding* do KAM-008 — os endpoints apagados, o embrulho de cada DEK destruído, o
  contacto datado como apagado), como `kamba_identity`, com a linha `platform.contacts` no `purge_log`.
* **As mensagens e as respostas do assistente** (`agent_messages` e `agent_replies`) saem com as conversas, desde o KAM-564: até lá,
  a purga de uma loja com mensagens parava na chave estrangeira. As decisões de rascunho e a idempotência das ferramentas não têm
  texto, e saem pela volta diária da retenção, até 91 dias depois de escritas e não no D30.
* **Os pontos de levantamento** (`pickup_points`, KAM-397) limpam-se em vez de se apagarem: as encomendas
  apontam para eles e ficam pelo prazo fiscal. O endereço e o contacto saem, o ponto fica desligado, e o
  certificado di-lo retido com esse fundamento, nunca apagado.
* **O stock por ponto** (`stock_points` e `stock_levels`, KAM-391) fica como as ofertas: não tem dado de pessoa, e as reservas
  apontam para os pontos. Vai no pacote do titular.
* **O que vive fora da base**: os *traces*, as *caches* e os fornecedores de LLM e STT. Não têm caminho de
  eliminação nesta versão, e o certificado lista-os como retidos, com o fundamento. **A conta do Chatwoot e os
  trabalhos da fila saem desde o KAM-332**, pelo processo de lote, antes da purga dos dados (§6); o certificado
  (versão 1.2.0) lista-os como apagados quando a linha deles no `purge_log` é `ok`.
  Os objectos do STO (as fotos, os bytes da mídia cujas linhas saíram, os pacotes de exportação) saem
  desde o KAM-210 quando a purga recebe o armazenamento, e o certificado diz quantos; sem ele, ficam
  retidos como os outros.
* **Um objecto do STO com a chave fora da forma canónica** (`t/{tenant_id}/{classe}/{aaaa}/{mm}/{uuid}`)
  no prefixo do tenant não pára nenhuma das duas fases (KAM-304). A **purga** apaga-o por uma via que
  só ela usa — a guarda do armazenamento continua a recusar estas chaves a todos os outros chamadores —,
  só dentro de `t/{tenant_id}/` do tenant que sai, e conta-o à parte dos canónicos, numa linha
  `sto.objectos_fora_da_forma` do `purge_log` (escrita só quando houve algum); o certificado soma-os aos
  objectos do escopo `sto`. Qualquer caracter serve, porque a chave vai codificada na URL; uma chave
  que nem essa via aceita (acima de 1024 bytes, com um segmento vazio, `.`, `..`, ou um caracter de
  controlo) fica, e a unidade do STO fica `falhou`, com o alerta da fase parada. A **exportação** não
  lê os bytes dele: a chave e o tamanho vão em `ficheiros.json`, o manifesto diz `objectos/<chave>` em
  `indisponiveis` com a razão (sem subir a versão: nenhum campo entra), a fase conta-os em
  `objectos_fora_da_forma`, e o resto do pacote sai.
* **O contacto do dono** fica até o certificado lhe ser entregue, e sai logo a seguir.

## 4. As cópias de segurança

Não se reescrevem: expiram pelo ciclo do repositório (35 dias, KAM-079). O certificado **não diz**
que foram apagadas; diz até quando podem ter os dados. Depois de qualquer restauro corre-se
`reaplicar_apos_restauro` com a lista dos tenants purgados e os *holds* **de fora da cópia** (a
exportação do KAM-079): um tenant purgado depois da cópia volta a ser apagado.

## 5. Quando uma fase pára

| Sintoma | O que fazer |
|---|---|
| `pendentes` em `em_curso` | O resultado tem as contagens. Fechar as encomendas, libertar as reservas e registar os reembolsos pelos caminhos de cada um, e correr a fase outra vez |
| `revogacao` a meio | O resultado tem os passos já feitos. Corrigir a porta que falhou e correr outra vez: os feitos não se repetem |
| `purga` em `falhada` | O resultado tem as tabelas que falharam, e o `purge_log` a linha `falhou` (Sev2). Corrigir e correr outra vez |
| `purga` em `suspensa_disputa` | Esperar o fecho da disputa, levantar o *hold*, correr outra vez |
| `certificado` em `em_curso` | A entrega falhou. Correr outra vez: entrega o mesmo documento, com a mesma data |

## 6. O processo, e o que falta para correr em produção

**Os dois processos.** O processo de lote do onboarding (`onboarding-lote`) corre o canal, os
pendentes e a revogação num ciclo agendado (`LOTE_OFFBOARDING_INTERVALO_MS`, 15 min por omissão,
*proposta*) e serve as métricas das **sete** fases (KAM-210). As três fases de dados correm no
processo `offboarding-dados` (KAM-218), `python -m kamba_core.offboarding` com a imagem do AGR: a
volta do `correr_volta` de `KAMBA_OFFBOARDING_INTERVALO_S` em `KAMBA_OFFBOARDING_INTERVALO_S`
segundos (900 por omissão, *proposta*), cada fase no seu `try`. Uma purga `falhada` ou suspensa não
se repete sozinha. A regra `offboarding_fase_parada` dispara sobre uma fase `falhada`, ou por acabar
24 h depois do prazo, seja qual for o processo que a corre, e o *runbook* da fase parada é o
[`runbooks/offboarding.md`](runbooks/offboarding.md).

**O que está ligado.** A Meta, na fase `canal` (KAM-218): o *token* de cada WABA lê-se do cofre
pela referência da `tenant_channels` e abre-se com a `kek_token_cliente`; um WABA de dois tenants
recusa. **O limite que fica:** o leitor procura o criptograma no ambiente do processo
(`KAMBA_SECRET_META_CLIENT_TOKEN__<instância>`, ADR-L002), e nenhum *compose* passa essas instâncias
por tenant ao contentor — como chegam lá é o mecanismo do lançador do cofre, por fechar; até lá a
fase `canal` falha com `sem_segredo` e pára com alerta. **O caminho está decidido** (fundador, 2026-12-09, P1 = A, no
KAM-248): um projecto Doppler só para estes *tokens*, com um *token* de leitura para o `onboarding-lote` e o consumidor,
como o do KAM-250 (ADR-L002 §7); o código é do **KAM-332**, e criar o projecto e o *token* de leitura é um acto do
fundador fora do repositório. O STO na exportação e na purga (KAM-210). As
ofertas e a prova de aceite do KAM-090 no pacote, e os contactos pelo cofre na purga (KAM-218).

**A revogação, sem passo à mão (KAM-233).** Pela decisão do fundador de 2026-11-21 (Q1 = A), a fase
`revogacao` corre sete passos (eram oito: o do canal de comércio saiu no KAM-417), e cada um grava o desfecho (`concluido`, `inexistente` ou
`sem_recurso`) no resultado:

| Passo | O que faz | Por onde |
|---|---|---|
| `chave_llm` | apaga a chave do tenant no LiteLLM, sempre pelo alias `tenant-<uuid>`, e confirma-o pela listagem inteira | `ChaveDoLlmPeloProxy`, a `litellm_master_key` e o `KAMBA_LLM_PROXY_URL` |
| `inbox` | desliga a *inbox* do Chatwoot, só se a saga a criou | sem adaptador |
| `conta_atendimento` | suspende a conta Chatwoot do tenant, lida da `handoff_accounts` | o `archiveAccount` do HND, o `chatwoot_platform_token` e o `KAMBA_CHATWOOT_URL` |
| `entitlements`, `canais` | os módulos a `ativo = false`, os canais `encerrado` | a base |
| `sessoes_do_painel` | revoga as sessões do painel do dono emitidas até ao passo | a `platform.painel_revogacao` do KAM-236 |
| `encerramento` | o tenant a `encerrado`, com o `tenant.closed` | a base |

Os dois pedidos de fora estão medidos nas imagens fixadas ([`evidencia/KAM-233.md`](evidencia/KAM-233.md)):
o `/key/delete` dá 200 com o `deleted_keys` e 404 numa repetição (§3), e arquivar uma conta do Chatwoot
é suspendê-la, `PATCH /platform/api/v1/accounts/:id` com `status: suspended` (§5). **E a mesma medição
achou o limite maior:** o LiteLLM de `prod` arrancava sem base de dados, e sem ela a imagem não tem
chaves virtuais (o `/key/generate` e o `/key/list` davam 500). **Fechou-o o KAM-247**, pela decisão do fundador de
2026-11-23 (opção A1): o proxy tem a base `kamba_litellm` no cluster da plataforma, com um papel que não entra na
base da plataforma, e a revogação pelo alias e a listagem que a confirma respondem
([`evidencia/KAM-247.md`](evidencia/KAM-247.md)). Medido na pilha local; a fase `revogacao` de um tenant de ensaio
em *staging* fica por medir. A fase continua a **falhar alto** se o proxy não responder: pára no passo `chave_llm`,
com o alerta da fase parada. O `python infra/llm/chaves.py revogar <tenant>` continua, para correr à mão.

**Os telefones na exportação (KAM-233).** Pelas decisões do fundador de 2026-11-21 (Q2 = B) e de 2026-11-22
(Q2b = A), o fecho da fase `pendentes` decifra os telefones dos clientes vivos do tenant no `onboarding-lote`, como
`kamba_identity` (uma linha `privacy.telefones_exportados` por contacto, na transacção da decifra), e grava-os no STO
do tenant, na classe `dsar` e com o destino ADR-008 do pacote, a expirar no prazo da purga. A exportação lê-os pela
chave que a fase guarda, e recusa sem ela. **O custo aceite** é uma segunda cópia em claro no STO até à purga, igual à
do ZIP. Sem a `KAMBA_LOTE_IDENTITY_DB_URL`, ou com a identidade ou o STO a falhar no arranque, o processo arranca na
mesma (`telefones_sem_adaptador` no registo) e a fase `pendentes` pára, com alerta.

**A purga das operacionais (KAM-233).** Pela decisão do fundador de 2026-11-21 (Q3 = B), a purga apaga também os
gates, o teste e a lista de espera do caso, as acções do dono, os pedidos de orçamento, a
marca e o conteúdo, as ingestões do catálogo e os trabalhos de foto (revisão `0086`). O `kyc_check` e o
`fraud_signals` ficam `retida`, com o motivo `branqueamento_sem_parecer`: a lei de prevenção do branqueamento pode
pedir a retenção, e falta o parecer. O caso de onboarding fica `sem_caminho`, com o fundamento das três FK que lhe
apontam (Q3b = A, 2026-11-22). **O `onboarding_otp` (`0084`, KAM-236) e o `onboarding_guia` (`0090`, KAM-239) saem
desde a `0101` (KAM-248)**: pela decisão do fundador de 2026-12-09 (P4 = A), o `kamba_batch` apaga-os com a
`painel_revogacao` e a `offboarding_prova` (as provas do pedido do titular), com uma linha `ok` de cada no
`purge_log`.

**As provas do titular (KAM-248).** O OTP ao telefone do dono e a ligação ao e-mail dele guardam-se na base
(`platform.offboarding_prova`, revisão `0101`): o OTP é o do registo (o `Otp` do KAM-086 e do KAM-236, com os mesmos limites,
pela porta de SMS do KAM-116), a ligação é um *token* de 32 octetos de que a base só guarda o resumo, e cada prova confere uma
vez. O `ProvasNaBase` é a porta que o `abrirPedido` pede.

**O pedido do titular, de ponta a ponta (KAM-332).** O dono pede pelo painel, em dois passos, e o tenant é sempre o
da sessão, nunca o do pedido:

| Passo | O que faz | Por onde |
|---|---|---|
| `POST /painel/encerramento/provas` | emite a ligação ao e-mail **primeiro** e entrega-a; só depois envia o OTP ao telefone do caso do dono | o `onboarding-web`, que tem o *pepper* do OTP, com um `ProvasNaBase` por pedido e a sua ligação à base (`kamba_app`) |
| `POST /painel/encerramento` | confere as duas provas com o código e o *token*; a ligação só se consome com o código certo, e uma que falte dá 401 com as que faltam | o mesmo `ProvasNaBase` (`provasEmFalta`) |
| `POST /interno/encerramento/abrir` | abre o pedido (`abrirPedido`, origem `titular`) e escreve as sete fases | o `onboarding-lote`, como `kamba_batch`, que só abre se as duas provas daquele tenant têm a marca de acerto dos últimos 5 min (`provasConferidasNaBase`, *proposta*; a marca é do KAM-339) |

O pedido abre-se no lote porque só o `kamba_batch` escreve o `offboarding_run`, e as provas conferem-se no painel
porque só ele tem o *pepper*; o lote não as repete, mas confirma na base que foram acertadas.
**As barreiras do lote são duas (KAM-339, revisão `0102`):** a credencial `onboarding_lote_token`, e a marca
`acertado_at`, que só a função `platform.offboarding_acertar` escreve, ao consumir a ligação com o OTP do tenant já
consumido. O `kamba_app` não a escreve (`42501`), e um `usado_at` escrito à mão, ou gravado pelo esgotamento do OTP,
já não abre sozinho o pedido; a função não distingue o OTP acertado do esgotado, e quem só a chama depois do acerto
é o painel. **O limite:** o `kamba_app` emite as provas, e quem o tenha pode reemitir a ligação com um
*token* seu e consumi-la pela função; contra esse, a barreira é a credencial. A ligação vai para
o email confirmado do dono (KAM-580, KAM-098), e **sem email confirmado, ou com a `KAMBA_SAIDA_DA_LOJA` desligada, o código
não sai** e o passo recusa: nada finge que foi enviado. **O limite escrito:** dentro da janela de 5 min, um pedido que o
dono cancelou pode voltar a abrir-se com as mesmas provas, com um toque dele na mesma sessão.

**A página de encerrar a loja (KAM-098).** Em `/painel/encerramento`, com a sessão do dono. Está **desligada**: só existe com a
`KAMBA_SAIDA_DA_LOJA` = `ligada` no `onboarding-web` e no `onboarding-lote`, e desligada dá 404. Tem o que o dono precisa do
pedido até ao fim, e nada disto pede uma pessoa da KAMBÁ:

| O dono | Regra | Por onde |
|---|---|---|
| pede o encerramento | a ligação no email dele e o código por SMS, as duas | as duas rotas da tabela de cima |
| vê em que passo está e até quando | as fases e os prazos, e quantas encomendas, reservas e devoluções faltam fechar | `GET /interno/encerramento/estado`, no lote |
| cancela | até ao D7, só com a sessão: cancelar não perde nada | `POST /painel/encerramento/cancelar` |
| descarrega os dados | com um código novo por SMS, de cada vez, até um dia antes da purga; cada descarga fica no `audit_log` | `POST /painel/encerramento/dados` |
| pede um pacote novo | uma vez por hora no máximo; a geração seguinte é a do processo dos dados | `POST /painel/encerramento/gerar` |
| recebe o certificado | por email, a pedido do lote, ou descarregado na página: o primeiro que acontecer conta como entrega, e na página só conta depois de o ficheiro chegar ao aparelho | `GET` e `POST /painel/encerramento/certificado` |

**Duas leituras que divergem da letra do KAM-098, por decidir pelo fundador.** (1) O critério 4 pede uma «ligação assinada
de 24 h» para os dados; a página pede a sessão **e** um código por SMS, porque uma ligação dá os telefones de todos os
clientes a quem a tiver. (2) O certificado é assinado com HMAC, que só a KAMBÁ verifica (ver abaixo).

**Uma loja que mudou de dono.** Quem a tem hoje lê-se da `owner_phone_changes`. A purga apagava-a no D30, e a partir daí o
certificado e a entrada no painel voltavam ao dono anterior. Desde o KAM-098 ela sai com o contacto do dono, só depois da entrega; e
nessas lojas o painel fecha-se com a entrega, porque o número de antes voltava a entrar. Quem não trocou continua a entrar.

**O que fica escrito, e quem age.** Um dono sem email confirmado que nunca volte à página não recebe o certificado: a fase
fica `em_curso`, o contacto dele não se apaga, e o alerta `offboarding_fase_parada` chama uma pessoa
([`runbooks/offboarding.md`](runbooks/offboarding.md) §2). Se a marca da entrega falhar depois de o email sair, o dono recebe
o mesmo documento duas vezes. As mensagens do pacote podem trazer uma morada que um cliente escreveu na conversa *(a
confirmar por parecer)*.

**O 404 da Graph (KAM-332).** O `cancelarSubscricao` deixou de tratar um 404 como sucesso. A repetição medida do
`DELETE` é um `200 {"success":true}` ([`evidencia/KAM-248.md`](evidencia/KAM-248.md)), e um 404 de um *proxy* mal
encaminhado daria por desligado um canal vivo. Um 404 sobe como `GraphRecusouError`, e a fase `canal` pára com
alerta. Um WABA apagado do lado da Meta, que não foi medido, também pára a fase, e resolve-se pelo
[`runbooks/offboarding.md`](runbooks/offboarding.md).

**O resto da purga: o Chatwoot e a fila (KAM-332).** No D30, o processo de lote corre duas unidades antes da purga
dos dados, cada uma com a sua linha no `purge_log`, debaixo do mesmo trinco consultivo da purga Python:

| Unidade | O que apaga | Por onde |
|---|---|---|
| `chatwoot.conta` | a conta de atendimento do tenant, lida da `handoff_accounts` | o `DELETE` da Platform API do Chatwoot, com o `chatwoot_platform_token`; um 404 só conta como «já não existe» se o Chatwoot responder na sonda |
| `valkey.trabalhos` | os trabalhos do tenant em cada fila, em todos os estados | a `KAMBA_QUEUE_URL`; um trabalho que não sai (um `active` trancado) faz a unidade falhar e voltar na volta seguinte |

Com um *hold* ou uma encomenda em disputa, as duas não correm. Uma unidade em `ok` não volta a correr. A purga
Python **espera** pelas duas: sem a última linha de cada uma em `ok`, não apaga nada, a fase fica `em_curso` e o alerta
da fase parada di-lo. O 200 do `DELETE` do Chatwoot só diz que o pedido ficou na fila dele (CONFIRMADO na v4.18.0,
[`evidencia/KAM-530.md`](evidencia/KAM-530.md)): a conta só conta como apagada quando a leitura dela dá 404. Espera-se até
cerca de dez segundos; se ainda lá estiver, a unidade fica em `falhou` e a volta seguinte repete-a.

**O que falta** (credor **KAM-332**, com a razão de cada um no bloco dele): medir em *staging* a página, a ligação por
email e a entrega do certificado, escritas no KAM-098 e desligadas; o projecto Doppler dos *tokens* de cada WABA e a infraestrutura de
`prod` que o lê (fundador); e o simulacro em *staging*, pelo guião do [`runbooks/offboarding.md`](runbooks/offboarding.md) §4. O
pedido de eliminação aos fornecedores de LLM e STT é um acto do fundador. A fase `revogacao` medida em *staging* com
o LiteLLM com base continua por medir (o KAM-247 mediu-a na pilha local). A assinatura do certificado é HMAC, e não
assimétrica.

## 7. O processo dos dados em produção (*runbook*)

**Esboço** (KAM-218). Nenhum passo foi ensaiado contra uma pilha com tráfego.

| Campo | Valor |
|---|---|
| Serviço | `offboarding-dados`, nos três *compose*; uma réplica |
| Comando | `python -m kamba_core.offboarding` (imagem do AGR) |
| Sonda | `GET /healthz` em `OFFBOARDING_DADOS_PORT` (8062) |
| Papéis | `kamba_batch` (as fases), `kamba_app` (as colecções da exportação, sob a RLS do tenant), `kamba_identity` (só os contactos, na purga) |
| Segredos | as três senhas da base, `offboarding_certificate_key` (`<kid>:<base64 de 32 octetos>`), e o par do armazenamento |
| Configuração | `KAMBA_ENV`, `KAMBA_OFFBOARDING_COPIAS_DIAS` (o `retencao_dias` do `infra/backup/cobertura.yaml`), as seis do armazenamento; `KAMBA_OFFBOARDING_INTERVALO_S` é opcional |
| Saída para fora | nenhuma (`infra/egress/offboarding-dados.yaml`) |

**Arrancar.** O processo arranca em `prod` e **não arranca** (código 2, `arranque_invalido` no
registo, sem o valor de nada) sem qualquer uma das três senhas, sem a chave do certificado ou com ela
sem `kid`, sem o par do armazenamento, sem o ciclo das cópias, ou com o armazenamento fora de Angola
sem `apd_ref` (ADR-008). Arrancado, regista `offboarding_entrega` com `entrega_pelo_titular`: este
processo assina e guarda o certificado, e quem o entrega é o painel ou o email (KAM-098).

**Cada volta** regista `offboarding_dados_volta_concluida`, ou `offboarding_dados_volta_com_falhas`
com as fases que falharam no `error_code` (`listagem`, `exportacao`, `purga`, `certificado`) — nunca
o tenant nem a mensagem. Uma `listagem` que falha é a base: o processo continua, e a volta seguinte
tenta outra vez.

**O certificado espera pelo dono (KAM-098).** A primeira volta depois da purga assina-o e guarda-o no `resultado` da fase
(`documento`), que não leva dados de pessoas, com a fase `em_curso`. O documento não volta a mudar: tem a mesma data e o mesmo
`sha256` em cada entrega. Quando o dono o recebe, o lote escreve `entrega` (o canal e a hora), e a volta seguinte apaga o
contacto do dono e conclui a fase. Com a `KAMBA_SAIDA_DA_LOJA` desligada ninguém o entrega: faz-se à mão, pelo
[`runbooks/offboarding.md`](runbooks/offboarding.md) §2.1.

**Rodar a chave do certificado.** Uma versão nova `<kid>:<base64>` no cofre, e reiniciar o serviço:
a chave lê-se no arranque, e o processo só assina com a actual — não lê a anterior. Um certificado
antigo verifica-se com a versão do `kid` que ele traz, e por isso o cofre guarda as versões retiradas;
quem verifica (perante uma auditoria ou a APD) lê-as de lá, e não deste processo.

**Correr à mão** uma fase de um tenant: `kamba_core.offboarding.correr_fase(abrir_batch, abrir_app,
portas, tenant_id, fase, agora)`, com as portas que o `servico.montar_portas` monta. Correr a mais
não duplica nada (KAM-098, critério 9).

## 8. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Novembro 2026 | KAM-098: emissão inicial — as sete fases, o cancelamento e a reabertura, o que fica (incluindo o que vive fora da base), as cópias de segurança e o que fazer quando uma fase pára. Um tenant `restrito` não se encerra: o grafo da `0058` não tem a aresta. | Equipa KAMBÁ |
| 1.1 | Novembro 2026 | KAM-210: o §6 passa a dizer o processo que corre as fases, as métricas e o alerta da fase parada (com o *runbook* próprio), e o STO na exportação e na purga; o que falta tem credor, o KAM-218. | Equipa KAMBÁ |
| 1.2 | Novembro 2026 | KAM-218: o §6 passa a dizer os dois processos e o que está ligado (a Meta pelo cofre, os contactos pelo cofre, as ofertas e a prova de aceite no pacote); o §3 tira os contactos do que não tem caminho; o §7 novo é o *runbook* do processo dos dados (`offboarding-dados`). O que falta continua com credor no KAM-218. | Equipa KAMBÁ |
| 1.3 | Novembro 2026 | KAM-247: o §6 deixa de dizer que nenhum tenant de `prod` se encerra por falta de base no LiteLLM. O proxy tem a base `kamba_litellm` (decisão do fundador de 2026-11-23, opção A1), e o que fica por medir é a fase em *staging*; a lista do que falta diz o mesmo. | Equipa KAMBÁ |
| 1.4 | Dezembro 2026 | KAM-304: o §3 diz o que acontece a um objecto do STO com a chave fora da forma canónica — a purga apaga-o e conta-o à parte, a exportação regista-o no manifesto, e nenhuma das duas sai do prefixo do tenant. | Equipa KAMBÁ |
| 1.5 | Dezembro 2026 | KAM-248: o §6 diz as provas do titular na base (`0101`), o caminho do *token* de cada WABA (P1 = A, projecto Doppler), que o `onboarding_otp` e o `onboarding_guia` saem na purga (P4 = A), e passa o que falta ao KAM-332. | Equipa KAMBÁ |
| 1.6 | Dezembro 2026 | KAM-332: o §6 diz o pedido do titular de ponta a ponta (as duas rotas do painel e a operação interna do lote que abre o pedido, com as provas conferidas na base) e que o ramo do 404 da Graph saiu; o §3 tira a conta do Chatwoot e os trabalhos da fila do que não tem caminho, e o §6 diz o resto da purga (as duas unidades no processo de lote, e a purga dos dados à espera delas) e que o projecto Doppler dos *tokens* e a infraestrutura de `prod` que o lê são do fundador. | Equipa KAMBÁ |
| 1.7 | Dezembro 2026 | KAM-391: o §3 diz que o stock por ponto fica, como as ofertas, e que vai no pacote do titular. | Equipa KAMBÁ (redigido por agente) |
| 1.8 | Dezembro 2026 | KAM-417: a revogação passa a sete passos, sem o canal do Medusa. | Equipa KAMBÁ (redigido por agente) |
| 1.9 | Dezembro 2026 | KAM-548: numa loja encerrada, o PIN da confirmação em dois passos apaga-se do cofre pela volta do `gwy-canais`, antes da purga; o aviso ao dono diz-lhe que a desligue antes de usar o número noutro serviço. | Equipa KAMBÁ (redigido por agente) |
| 1.10 | Dezembro 2026 | KAM-564: a purga apaga as mensagens e as respostas do assistente antes das conversas; sem isso parava numa loja com mensagens. | Equipa KAMBÁ (redigido por agente) |
| 1.11 | Dezembro 2026 | KAM-098: a página de encerrar a loja, a ligação e o certificado por email, o texto das conversas no pacote, e o certificado guardado até o dono o receber. Desligado. | Equipa KAMBÁ (redigido por agente) |
| 1.12 | Dezembro 2026 | KAM-098: a conta do Chatwoot só conta como apagada quando deixa de existir. | Equipa KAMBÁ (redigido por agente) |
