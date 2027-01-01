# Runbook RB-K07 — Rotação de segredos, planeada ou em incidente

| Campo | Valor |
|---|---|
| ID | **RB-K07** |
| Versão | 2.9 |
| Cenário | Um segredo do inventário chega ao fim do seu período de rotação, ou há suspeita de fuga |
| Severidade | **P3** (planeada); em incidente, **P1** pelo [RB-K10](RB-K10-incidente-de-seguranca.md) |
| Alertas que o activam | **Nenhum, hoje.** O cálculo existe desde o KAM-072 — `secret_age_days{segredo}` e `secret_rotation_period_days{segredo}` em `packages/core-ts/src/keyring/idade.ts`, com a idade lida do registo de rotação e o estado `a_expirar` a 80% do prazo —, mas **nenhum processo o expõe** e a regra do Prometheus está por escrever (o `obs_lint` recusa uma regra sobre uma métrica que ninguém serve). Credor: **o fundador** — nenhum ticket do *backlog* liga o rotador a um processo (`ops/metricas/catalogo.yaml`, `regras_por_escrever`) |
| Gatilho manual | O calendário de rotação (hoje de uma pessoa: não há agendador, KAM-071); o RB-K10 (suspeita de fuga); o RB-K02 §3.3 (*callbacks* inválidos depois de uma troca de chave) |
| Nível de degradação | — (uma rotação bem feita não degrada nada; mal feita, o consumidor recusa: 401 no GWY, falha de autenticação no facilitador) |
| Dono | Plataforma/SRE; executa com o `owner` da entrada no inventário (`eng_canais`, `eng_pagamentos`, `sre`…), e com o Responsável de Segurança em incidente |
| Última revisão | 2026-12-29 (KAM-577) |
| Último ensaio | **2026-12-29, num servidor descartável** (KAM-577): anel, senha da base, fila, *token* interno e chave dos ficheiros. **Em `staging`, com vendas a correr: 2026-12-30 e 31**, cinco segredos; e a `pepper_onboarding_ident` a 2027-01-01, sem vendas. O que falta ensaiar, e porquê, está no §6. Evidência: [`../evidencia/KAM-577.md`](../evidencia/KAM-577.md) |
| Linha canónica | [`../tecnica/09_Topologia_Operacao_Escala.md`](../tecnica/09_Topologia_Operacao_Escala.md) §13, linha RB-K07; [`../tecnica/08_Seguranca_Conformidade.md`](../tecnica/08_Seguranca_Conformidade.md) §5 |
| Estado | **Proposta**, ensaiada em parte |

> **O que esta página não substitui.** A rotação das chaves de LLM tem procedimento
> próprio em [`rotacao-de-chaves-de-llm.md`](rotacao-de-chaves-de-llm.md) (KAM-030), e a
> exportação e o restauro do cofre em
> [`../../ops/runbooks/secrets-export.md`](../../ops/runbooks/secrets-export.md) (KAM-010).
> Este runbook dá a **ordem** e as **janelas** entre segredos, e remete para eles.

---

## 0. Antes de começar

- **Um segredo de cada vez**, sem instalação a decorrer, e com alguém a ver os alertas.
- **Nunca se escreve um valor** numa conversa, num registo, num *commit* nem na linha de comandos.
- **Quem faz o quê.** O que o servidor gera troca-o quem opera, sozinho. O que vem de fora (Meta, fornecedores, Doppler)
  gera-o o fundador, e pede-se-lhe tudo de uma vez.
- **Em `staging`** os segredos internos nascem no servidor e trocam-se lá, com o comando do §3.0. Os de fora estão no
  Doppler e entram pelo `segredos --doppler --so <NOME>`: **sempre com `--so`**.
- **Em produção** estão todos no Doppler, e entram pelo `valores-de-prod`
  ([`instalar-producao.md`](instalar-producao.md) §2 e §5).
- **Trocar no cofre não chega:** cada processo lê os segredos ao arrancar. Só um serviço reiniciado tem o valor novo.
- **Antes de trocar uma chave que cifra dados** (§3.5, §3.7, §3.8, §3.9 e §3.12), uma cópia da base feita e lida.
- A troca feita por estes comandos **não fica no `audit_log`**. Regista-se à mão quem, o quê e a que horas, sem o valor.
  O `Rotador` do KAM-072, que a gravaria, continua a ser uma biblioteca que nenhum processo corre contra o cofre.

## 1. Cenário e gatilho

| Caminho | Gatilho | Ordem |
|---|---|---|
| **Planeado** (P3) | o calendário: `rotacao_dias` da entrada, menos 14 dias | §3, pelo tipo do segredo |
| **Incidente** (P1, o RB-K10 comanda) | alguém de fora tem ou pode ter o segredo | §4 |
| **Cofre em baixo** | o Doppler não responde | §5 |

## 2. Diagnóstico: que tipo de segredo é

Cada entrada do [`ops/secrets-inventory.yaml`](../../ops/secrets-inventory.yaml) diz no campo `procedimento` a secção desta
página. Para confirmar que nenhuma ficou sem ela:

```bash
cd tools && python -m secrets_inventory --root .. procedimentos
```

| Tipo | Corte | Secção |
|---|---|---|
| Com anel, sem dados cifrados por baixo | nenhum | §3.1, §3.11 |
| Chave que cifra ou procura dados guardados | nenhum, mas a antiga só sai com zero por passar | §3.5, §3.7, §3.9, §3.12 |
| Senha da base | **sim**: em `staging`, ligações recusadas em dois minutos seguidos e o `idx` parado 23 s | §3.13 |
| Senha da fila | nenhum nos serviços com arranque sobreposto; **o Chatwoot pára**: 195 s em `staging` | §3.14 |
| *Token* interno, par do armazenamento | **sim**, o tempo de reiniciar os dois lados | §3.15 |
| De um fornecedor | depende do fornecedor | §3.2, §3.3, §3.16 a §3.18 |

## 3. Mitigação — um procedimento por tipo

### 3.0 Os comandos

**Em `staging`:**

```bash
cd tools && python -m k3s_staging --root .. trocar --ambiente staging --ssh root@<no> --chave <ficheiro> \
  --nome KAMBA_SECRET_<ID> --passo <passo>
```

Corre no servidor e imprime nomes, contagens e tempos. Recusa outro ambiente, recusa começar outra enquanto houver um passo por acabar, e diz o
passo seguinte. Uma chave já promovida pode esperar, com a antiga, enquanto se trocam outras. **Se cair a meio, corre-se primeiro o
`--passo estado`:** se a troca ainda lá estiver, repete-se o mesmo passo, que não gera outro valor nem perde o que já se fez. Se
disser «sem troca a meio; a última acabou em …», acabou, e repeti-la fazia outra.

Se outro comando escrever ao mesmo tempo, este recusa com «mudou entretanto» e repete-se. O passo só acaba bem depois de confirmar,
em cada serviço, que o processo arrancou com as chaves que se lhe deram.

Num segredo com anel os passos são:

| Passo | O que faz | Volta atrás |
|---|---|---|
| `preparar` | todos os serviços passam a saber abrir com a chave nova; ninguém a usa ainda | `abandonar` |
| `promover` | a nova passa a ser a usada; a antiga ainda abre | `voltar`. Depois disso o `abandonar` recusa, porque a nova já foi usada: ou se promove outra vez, ou se aceita perder, com `--confirmado` |
| `passar` | só nas do §3.5, §3.7, §3.9 e §3.10: o que está guardado passa para a nova, e conta o que falta | — |
| `retirar` | a antiga sai dos serviços. Recusa se ainda fizer falta | — |

**Porque não se promove logo.** Os serviços não reiniciam todos no mesmo segundo. Um que já tivesse a nova escrevia uma coisa
que os outros ainda não abriam.

Nos outros há um só passo, `trocar`.

**Os alertas `orcamento_de_erro_burn_*` podem acender.** Contam o tempo em que falta alguma réplica, e não pedidos falhados: em `staging`, 12,5
minutos em seis trocas seguidas chegaram para os dois. Olha-se para os pedidos, e o alerta apaga-se sozinho.

**A chave que sai não se apaga.** Fica guardada no servidor com o nome `RETIRADA.<nome>.<hora>`, fora do alcance dos serviços,
porque **uma cópia da base feita antes da troca só se abre com ela**. Destrói-se quando já não houver nenhuma dessas
cópias: **70 dias depois da troca, e uma folga** (*proposta*). São os 35 dias em que a cópia vive (`infra/backup/pgbackrest.conf`) e
mais 35 em que o fornecedor guarda as versões apagadas, a que se recorre se alguém roubar a credencial e apagar tudo. É uma conta
sobre a configuração, sem ensaio (`docs/evidencia/KAM-575.md`). Destruí-la não tem volta: pede o sim do fundador.

**Em produção** faz-se o mesmo à mão, no Doppler (`kamba`, `prd`). Em cada linha: mudar no cofre, correr o `valores-de-prod`, e
instalar outra vez a versão que lá está ([`instalar-producao.md`](instalar-producao.md) §5).

| Passo | `KAMBA_SECRET_<ID>` | `KAMBA_SECRET_<ID>_ANTERIOR` |
|---|---|---|
| Hoje | antiga | vazio |
| Preparar | antiga | **nova** |
| Promover | **nova** | antiga |
| Passar (§3.5, §3.7, §3.9, §3.10) | nova | antiga |
| Retirar | nova | vazio, com a antiga guardada à parte, cifrada |

### 3.1 `meta_app_secret` (com anel)

1. O fundador gera o segredo novo na aplicação da Meta e guarda-o no Doppler, sem o activar.
2. `preparar` (com `--doppler`), `promover`. O GWY aceita os avisos assinados com qualquer um dos dois.
3. **Só agora** se activa o novo na aplicação da Meta.
4. `retirar --confirmado` passados **7 dias** (proposta): a Meta volta a entregar durante esse tempo um aviso que falhou, e não
   se sabe se o assina de novo (NÃO VERIFICADO).
5. A cada passo, `increase(gwy_sig_fail[10m])` a zero.

### 3.2 `proxypay_api_key` e `appypay_client_secret` (a chave da API **é** a chave do HMAC)

1. O ProxyPay não tem janela dupla confirmada (`E2`); o anel é nosso. **O reconciliador
   tem de estar activo durante a troca**, para que os pagamentos cujos *callbacks* falhem a
   autenticação sejam apanhados por consulta. O adaptador aceita a chave corrente e a
   anterior da conta (`credenciais_ref` e `credenciais_ref` anterior), e a consulta
   `GET /payments` recupera um pagamento cujo *callback* chegou com a chave revogada —
   **ensaiado contra o servidor falso** do KAM-056 (`packages/core-ts/tests/keyring.pagamentos.test.ts`,
   KAM-072), não contra o *sandbox*. Enquanto nenhum serviço correr o reconciliador em
   produção, **este passo não se executa**: uma rotação agora perderia *callbacks* sem rede.
2. Quando houver: actual → anterior, novo → actual, recriar os consumidores (PAY, GWY),
   trocar no painel do ProxyPay, manter o anterior até a consulta do RB-K02 §2 (ponto 2)
   mostrar 0 falhas de autenticação durante 24 h (proposta).
3. O `appypay_client_secret` é de OAuth: cria-se o novo no painel da AppyPay, guarda-se no cofre, reinicia-se o PAY e revoga-se
   o antigo. **NÃO VERIFICADO:** se a AppyPay aceita dois ao mesmo tempo. Não há adaptador ligado nem conta de teste (KAM-278).

### 3.3 Chaves de LLM (`litellm_master_key`, `llm_provider_key`, `litellm_virtual_key`)

O procedimento é o de [`rotacao-de-chaves-de-llm.md`](rotacao-de-chaves-de-llm.md), com a
ordem do §4 dele em incidente (parar o proxy, fornecedores, *master key*, chaves
virtuais). Em `staging` a `litellm_master_key` troca-se com `trocar` (§3.0): o proxy antigo atende até o
novo estar pronto (KAM-567, por medir em `staging`). A do fornecedor entra pelo `segredos --doppler --so`.

A `stt_provider_key` troca-se como a do fornecedor: emitir, guardar, reiniciar, experimentar um áudio, revogar a antiga. A
`litellm_screening_key` é uma chave virtual da própria plataforma: apaga-se a antiga no proxy e provisiona-se outra (§3 dessa página).

### 3.4 `backup_repo_cifra_passphrase` (anel: não)

Rodar esta passphrase **não re-cifra** os backups existentes: exige repositório novo e
completo novo, e os backups antigos continuam a precisar da passphrase **antiga** até
saírem da retenção (35 dias, `infra/backup/cobertura.yaml`). Logo:

1. guardar a passphrase antiga, com a sua cópia offline (§3.6), até ao fim da retenção;
2. criar a passphrase nova, a stanza num repositório novo e um completo novo;
3. só depois retirar a antiga. Hoje não há `repo1` (D1/KAM-105): nada a rodar.

### 3.5 `pepper_contact_hmac` (com anel): a chave com que se procura um contacto

`preparar`, `promover`, `passar`, `retirar`. O `passar` regista a versão nova na base, refaz a pesquisa de cada contacto em todas
as lojas, e só retira a antiga quando não falta nenhum.

**De muitos contactos só se guardou a pesquisa do telefone, e não o número:** essa não se refaz. O `passar` conta-os e sai com 3.
Há duas escolhas:

- **esperar:** a antiga continua a servir, e cada um passa quando voltar a escrever;
- **`passar --largar-telefones`:** apaga essa pesquisa. O contacto continua a ser reconhecido pelo identificador da Meta, mas não
  por alguém que só saiba o telefone. **Não tem volta.**

Depois de um `passar`, o `voltar` já não serve.

### 3.6 A cópia offline da `backup_repo_cifra_passphrase`

O `specs/EPIC-08` (bloco KAM-079, critério 6 e DoD 2) põe este procedimento no KAM-083.
É **proposta**, não ensaiada; o ensaio numa máquina limpa é da **D1/KAM-105**.

1. **Suporte:** dois suportes físicos, guardados em dois sítios distintos, nenhum deles no
   *host* nem no fornecedor do `repo1`.
2. **Cifra:** a passphrase sai do cofre já cifrada com uma passphrase de cópia que **não
   está no cofre** — a mesma regra do `secrets-export.md` §4.
3. **Dois detentores:** um guarda o suporte, o outro a passphrase de cópia; nenhum tem os
   dois. Os detentores são papéis (Plataforma/SRE e Responsável de Segurança), e a
   atribuição a pessoas fica fora deste repositório.
4. **Prova de que funciona**, a cada rotação e no simulacro trimestral: decifrar a cópia
   numa máquina sem acesso ao cofre e restaurar com ela (cenário C do KAM-085, anexo A do
   [RB-K08](RB-K08-base-de-dados-e-restauro.md), linha 4).
5. **Divergência por resolver**, que este runbook não decide: o
   `infra/backup/cobertura.yaml` escreve que o destino da exportação do cofre é o `repo1`,
   e o `secrets-export.md` §4 que é um volume offline com dois detentores (RB-K08, anexo A,
   linha 12). Credor: **o fundador** — era o KAM-072, que não a decide: é uma escolha
   sobre o destino da exportação do cofre, e não sobre a rotação de uma chave.

### 3.7 `kek_token_cliente` (anel: sim; `kid`: sim)

**Roda-se, desde o KAM-205, pela ordem abaixo — e só por ela.** Até ao KAM-205 o `kid`
gravado em cada criptograma era o rótulo **posicional** que o `EnvSecretProvider` dava
(`actual`), e uma rotação partia todos os *tokens* guardados (achado da revisão adversarial
do KAM-072). Agora:

- o valor da KEK leva o `kid`: **`<kid>:<base64 de 32 octetos>`**, a forma do
  `identity/chaves.ts`. O `kid` vai com o valor quando ele passa a `_ANTERIOR`, e é isso que
  o torna estável (`packages/core-ts/src/secrets/kid.ts`). Um `kid` novo gera-se com o
  `novoKid` do `keyring/anel.ts` (`AAAAMMDD.<base32>`); `actual` e `anterior` não são `kid`;
- o onboarding **recusa cifrar** com uma KEK sem `kid` no valor (`KekSemKidEstavelError`):
  enquanto a KEK de um ambiente estiver na forma antiga, um onboarding novo falha antes de
  guardar o *token*. A primeira rotação abaixo é o que o desbloqueia;
- os criptogramas gravados antes, com `kid` `actual`, abrem pela versão **sem** `kid` no
  valor, em qualquer posição (`KID_LEGADO`, no `onboarding/cifra.ts`). Duas versões sem `kid`
  ao mesmo tempo são recusadas: não se sabe com qual foi feito um criptograma antigo.

**Nunca acrescentar um prefixo `<kid>:` ao valor que já está no cofre.** Os criptogramas
antigos dizem `actual`, e uma KEK que passe a dizer outro `kid` deixa-os sem versão no anel.
A forma antiga sai do cofre **rodando**, como qualquer outra.

1. **`preparar` e `promover`** (§3.0). A leitura continua: cada criptograma escolhe a versão pelo `kid` que leva.
2. **O que vive no servidor.** Em `staging`, `segredos --doppler --so KAMBA_SECRET_META_CLIENT_TOKEN__STAGING`: volta a cifrar com a
   nova o *token* da loja de teste. O `passar` diz o nome se faltar.
3. **`passar`.** Corre no `gwy-canais`, o único que já tem a chave, a escrita no projecto `kamba-meta-tokens` e a ligação à base. Abre
   cada *token* que a base aponta e volta a pô-lo **na mesma referência**, cifrado com a nova. O *token* não muda, e a base também não.
   Escreve um de dois em dois segundos, porque a credencial é a que liga uma loja nova, e o cofre aceita 60 escritas por minuto no
   plano mais baixo. Cortado a meio, repete-se, mesmo com o anterior ainda a acabar.
4. **`retirar`.** Conta outra vez, no cofre e no servidor, e recusa com um por passar ou um por abrir. O `--confirmado` não o salta.

**Sem a `doppler_meta_tokens_escrita` no `gwy-canais` a passagem recusa** (`sem_token_de_escrita`), e a antiga fica: sem ver o cofre não há
zero que valha. É o caso de produção até se ligar o KAM-443.

**Com «ilegíveis» acima de zero, a loja está no registo** (`token_ilegivel`, com o `tenant_id`). Procura-se a chave que o abre nas
`RETIRADA`. Se não houver, o *token* dessa loja só volta com o dono a ligar o número outra vez (RB-K06).

Em produção, dentro do servidor (`E=kamba-prod`): `k3s kubectl -n kamba-prod exec -i deployment/gwy-canais -- /bin/sh /run/kamba/lancador.sh
node services/gwy/src/passar_tokens.ts`, com `--contar` para só contar. Sai com 0 só com tudo a zero.

### 3.8 `storage_sse_kek`: a chave dos ficheiros guardados

**Não se troca no sítio, nem por calendário.** O servidor dos ficheiros lê uma só, e com outra o que já está guardado responde
500. Perdê-la é perder os ficheiros.

Se for comprometida, copiam-se os ficheiros para um servidor novo, que nasce com a chave nova:

1. Parar tudo o que escreve ou apaga ficheiros, e tomar nota de quantas réplicas havia:

   ```bash
   kubectl -n <espaço> scale --replicas=0 deployment/worker-canal-entrada deployment/worker-canal-consumidor deployment/agr \
     deployment/onboarding-web deployment/onboarding-lote deployment/offboarding-dados
   kubectl -n <espaço> get cronjob -o name | xargs -I{} kubectl -n <espaço> patch {} -p '{"spec":{"suspend":true}}'
   ```

   **Pára o assistente inteiro, e não só as fotografias:** ninguém recebe resposta e o painel não abre. A Meta volta a entregar
   durante 7 dias o que não entrou. Faz-se de noite, e avisa-se as lojas. Um ficheiro escrito depois da cópia ficava para trás, e
   um apagado a pedido voltava: por isso pára tudo.
2. Levantar o servidor novo ao lado, com volume e chave próprios.
3. Copiar e restaurar com as funções do KAM-568 (`packages/core-ts/src/storage/copia.ts`), que conferem o resumo de cada um.
4. Só com **zero ilegíveis** e o mesmo número dos dois lados, apontar os serviços para o novo, repor as réplicas e tirar o `suspend`.
5. O servidor antigo fica parado, com a chave dele, até alguém abrir fotografias antigas no painel. Destruí-lo pede o sim do
   fundador.

**Ensaiado numa pilha descartável** a 2026-12-29 (`python infra/storage/prova_da_copia.py`): 1202 ficheiros, iguais um a um no
servidor com outra chave. O passo 3 ainda não tem comando para um servidor verdadeiro.

Em `staging`, se o Secret se perder e o volume não, o `segredos` gera uma chave nova sem avisar: repõe-se o Secret da cópia
(§5) antes de o correr.

### 3.9 As chaves que cifram contactos: `kek_contact_dek`, `kek_contacto_dono`, `kek_telefone_do_caso`, `kek_dados_do_caso`

| Chave | O que se perde se a antiga sair cedo demais |
|---|---|
| `kek_contact_dek` | o telefone e o identificador de cada cliente: a loja deixa de lhes responder |
| `kek_contacto_dono` | o número e o email para onde vão os avisos ao dono |
| `kek_telefone_do_caso` | o número do código de entrada: **o dono não entra no painel** |
| `kek_dados_do_caso` | o NIF e o email do registo |

`preparar`, `promover`, `passar`, `retirar`. O `passar` abre tudo o que está guardado, em todas as lojas, e volta a cifrar com a
nova o que estava na antiga. Repete-se sem estragar nada. Sai com 3 se ficou alguma coisa por passar, ou se alguma não abre com
nenhuma das duas.

**Com «ilegíveis» acima de zero, pára-se.** Não se retira nada, e procura-se a chave que as abre nas `RETIRADA`.

Em produção, dentro do servidor (`E=kamba-prod`):

```bash
k() { k3s kubectl -n kamba-prod exec -i "deployment/$1" -- /bin/sh /run/kamba/lancador.sh node services/onboarding-web/src/passar_chaves.ts "${@:2}"; }
k onboarding-lote --chave kek_contact_dek
k onboarding-lote --chave kek_contacto_dono
k onboarding-lote --lojas | k onboarding-web --chave kek_telefone_do_caso
k onboarding-lote --lojas | k onboarding-web --chave kek_dados_do_caso
```

As chaves de pesquisa do §3.5 e do §3.10 passam-se da mesma forma, com `--chave pepper_contact_hmac` e `--chave pepper_onboarding_ident` na última linha.

**Em produção, as que correm no `onboarding-web` ainda não se passam.** As três do registo e a do §3.5 pedem a ligação `ONBOARDING_IDENTITY_DB_URL`,
que lá só chega com a troca de número do dono (KAM-217, `infra/paridade.yaml`). Sem ela o comando pára com `sem_ligacao` e não escreve
nada. Até lá faz-se `preparar` e `promover`, e a antiga fica.

As do registo correm noutro serviço porque o processo de lote não recebe essas chaves (decisão do fundador de 2026-11-20).

### 3.10 `pepper_onboarding_ident` (com anel): a chave com que se procura o dono e o NIF

É por ela que o painel encontra o dono pelo telefone, e que um NIF já registado se reconhece. `preparar`, `promover`, `passar`,
`retirar`. O `passar` abre o telefone e o NIF guardados em cada registo, e refaz a pesquisa com a chave nova (KAM-618). Usa as duas
chaves do registo do §3.9, que têm de abrir tudo.

**Antes do `preparar`, conta-se:** o comando do §3.9 com `--chave pepper_onboarding_ident --contar`, que não escreve nada, tem de dar zero
ilegíveis. Senão começa-se uma troca que não se consegue acabar. Em `staging`, a loja de teste e as das medições
nascem com um NIF ou um telefone que nunca foram cifrados. Com a loja livre, corre-se antes, em `tools/`:

```bash
python -m k3s_staging --root .. dados-ficticios --ambiente staging --ssh <destino> --chave <chave>
```

Põe fictícios no lugar deles e conta as três chaves do registo. Vale o mesmo antes de trocar a `kek_telefone_do_caso` e a `kek_dados_do_caso` (§3.9).
Só mexe com duas provas: o dado tem menos de 28 octetos, que nunca pode ter sido uma cifra, e a loja é a de teste ou tem o nome de uma medição que
escreve o registo à mão. Uma loja só com a primeira fica como está e sai na lista. **O que continuar ilegível não se troca** até se saber porquê.

**Sai com 3 em três casos**, e em todos a antiga fica até se resolver:

- **uma troca de número feita antes de Dezembro de 2026**, de que não se guardou o número: conta como ilegível, e passa quando o dono o escrever para entrar;
- **uma pesquisa que não é de nenhuma das duas chaves:** não se corrige. Procura-se a chave que a fez nas `RETIRADA`;
- **dois registos vivos com o mesmo NIF**, por passar e não ilegível: a equipa decide qual fica, como em qualquer duplicado.

Os limites por dispositivo e por rede recomeçam no `promover`: contam no máximo um dia, e não se refazem. O mesmo endereço pode, nesse dia, pôr na fila de revisão o dobro dos registos. Em `staging`, duas trocas seguidas levaram 13 minutos (2027-01-01, [`../evidencia/KAM-618.md`](../evidencia/KAM-618.md) §5).

### 3.11 Com anel, sem dados por baixo

`preparar`, `promover`, e `retirar --confirmado` depois da espera:

| Segredo | Espera depois do `promover` |
|---|---|
| `segredo_intents`, `chave_da_ligacao_de_descarga`, `pepper_sms_destino` | 24 horas |
| `segredo_onboarding_assinatura` | 30 dias (proposta), ou os convites mais velhos deixam de abrir |
| `sms_agregador_credencial` | até sair um SMS com a nova; só então se revoga a antiga no fornecedor. `--doppler`. Guarda-se `<fornecedor>::<chave>`; mudar de fornecedor é o [`trocar-fornecedor-de-sms.md`](trocar-fornecedor-de-sms.md) |

O `sms_recibo_segredo` e o `pepper_contact_xtenant` também têm anel, mas `staging` não os tem e o comando recusa-os. Quando se
ligarem: no primeiro a antiga espera por um recibo assinado com o novo; no segundo pode sair logo, e hoje não existe em produção.

### 3.12 `kek_documentos_da_loja` e `offboarding_certificate_key`

- **`kek_documentos_da_loja`:** `preparar` e `promover`. Nada volta a cifrar os documentos: a antiga só se retira quando os
  recebidos antes já saíram pelo prazo de guarda (a confirmar por parecer, KAM-104).
- **`offboarding_certificate_key`:** `trocar`. Só assina, e o certificado diz a versão. A antiga **guarda-se sempre**: é com ela
  que se confere um certificado antigo perante uma auditoria.

### 3.13 As senhas da base (`db_*_password`)

`trocar`. Muda no Secret e na base, reinicia ao mesmo tempo quem a usa, prova que a nova entra e que a antiga é recusada.

**Há corte.** O PostgreSQL aceita uma senha por papel: entre a mudança e o arranque de cada serviço, as ligações novas dele
falham. As abertas continuam. Faz-se fora das horas de venda. No ensaio, com serviços de brincar que arrancam num segundo, a base recusou ligações durante 6 segundos; com
os verdadeiros conta-se com o tempo que o mais lento leva a ficar pronto. Em `staging`, a 2026-12-30, a troca levou 141 s: 15 ligações recusadas,
todas nos dois primeiros minutos, e o `idx` parado 23 s.

**O cliente espera, e a margem é curta.** Na mesma troca, três respostas a clientes saíram 42, 42 e 162 s depois, quando o normal eram 1 a 7 s.
A fila repete o pedido, e a mais lenta entrou na quinta de seis tentativas: a sexta só vinha 10 minutos depois. Com um servidor mais lento,
o cliente recebia o aviso de falha. Antes de começar, confirma-se que nenhum serviço está em falta e que não corre uma instalação.

O inventário diz `anel: true` em algumas, e **isso não evita o corte**: a cadeia de ligação leva uma só. Em produção, a senha
nova entra na base pelo passo que prepara a base em cada instalação. A do `db_copia_password` pede também reiniciar o serviço das cópias.

### 3.14 `queue_password`

`trocar`. A fila aceita as duas senhas enquanto os serviços reiniciam um a um, e não recusa nenhuma (medido no ensaio e em `staging`). No fim tira
a antiga e prova que é recusada. **Mas um serviço que não arranca ao lado do antigo pára enquanto reinicia:** o Chatwoot (`Recreate`) parou
195 s em `staging`, a 2026-12-30. Nesse tempo os colegas da loja não vêem as conversas: faz-se fora das horas de atendimento. A troca toda levou 11 minutos. Em produção, enquanto não houver comando, é uma troca com corte: o §2 e o §5 do
[`instalar-producao.md`](instalar-producao.md) mudam a fila e os serviços no mesmo passo.

### 3.15 Os *tokens* entre serviços e as chaves do armazenamento

`agr_internal_token`, `agr_painel_token`, `agr_screening_token`, `com_internal_token`, `gwy_canais_token`, `hnd_internal_token`,
`idx_internal_token`, `onboarding_lote_token`, os dois pares `storage_*` e o `storage_grpc_tls`.

`trocar`. Quem mostra e quem confere reiniciam ao mesmo tempo. **Há corte** enquanto só um dos lados tem o novo: o que falha fica
na fila e repete-se. As ligações de fotografias já assinadas com o par antigo deixam de abrir.

### 3.16 Os *tokens* do Chatwoot

- **`chatwoot_platform_token`:** `trocar`, e a seguir o `atendimento` (em produção, o `release prod atendimento`), que dá o novo ao Chatwoot.
- **`chatwoot_bot_token`, `chatwoot_user_token`, `chatwoot_bot_secret`, por loja:** geram-se no Chatwoot e guardam-se pela ordem
  de [`atendimento-de-uma-loja.md`](atendimento-de-uma-loja.md): **primeiro o cofre, depois a ligação**. Ao contrário, a passagem
  a uma pessoa pára.

### 3.17 Os acessos ao cofre (`doppler_*`) e às cópias (`backup_repo_credenciais`, `copia_storage_*`)

1. O fundador cria o acesso novo no fornecedor, com a mesma permissão, **sem apagar o antigo**.
2. Guarda-o no Doppler. Em `staging`, `segredos --doppler --so <NOME>`; o `doppler_service_token` fica no próprio servidor.
3. Reinicia-se quem o lê e confirma-se uma leitura.
4. Só então se apaga o antigo no fornecedor, e se confirma que é recusado.

A `email_codigo_senha` troca-se assim: a caixa aceita várias senhas de aplicação ao mesmo tempo (**NÃO VERIFICADO**, Gmail). Se
mudar a própria caixa, a `email_codigo_caixa` e a senha mudam juntas; enquanto não coincidirem o código não sai por email, e sai por SMS.

O `sms_destinos_autorizados` e o `sms_alertas_destino` entram da mesma forma, e não se revogam em lado nenhum. A `vpn_wireguard_admin` troca-se quando
alguém sai: gera-se o par da pessoa, tira-se o antigo do servidor, e prova-se que já não liga.

### 3.18 Os segredos da Meta por loja, e a `sujeito_epoch_key`

- **`meta_client_token`:** não tem troca com janela. O dono volta a ligar o número
  ([`RB-K06`](RB-K06-token-ou-ligacao-invalidados.md)), e o antigo revoga-se na Meta.
- **`meta_verify_token`:** `trocar`, e o valor novo na aplicação da Meta. Só se usa quando ela volta a validar o endereço.
- **`meta_pin_2fa`:** muda-se na Meta e depois no cofre. Nunca ensaiado: espera pela aplicação aprovada (KAM-102).
- **`sujeito_epoch_key`:** nasce uma por mês e nunca se troca. A de um mês comprometido destrói-se: os pseudónimos desse mês
  deixam de se poder calcular. Não tem volta.

## 4. Emergência: alguém tem o segredo

**O alvo é 24 horas da descoberta à troca feita** ([doc 08](../tecnica/08_Seguranca_Conformidade.md) §10). O relógio começa
quando alguém o diz, e escreve-se a hora.

| Quando | O quê |
|---|---|
| Já | Escrever a hora e o nome do segredo, nunca o valor. Abrir o RB-K10 |
| Primeira hora | **Revogar no fornecedor antes de trocar**, se for de fora: LLM, Meta, SMS, pagamentos. Aceita-se o corte |
| Primeira hora | Se foi o servidor que se perdeu, são **todos**, pela ordem: fornecedores, Doppler, senhas da base e da fila, *tokens* internos, chaves de cifra |
| A seguir | A troca do §3, **sem as esperas**: `preparar`, `promover`, `passar`, `retirar --confirmado` logo de seguida. **Menos nas duas de baixo** |
| No fim | Provar que a antiga é recusada, e escrever a hora |

**Trocar uma chave de cifra não protege o que já saiu.** Quem levou a base e a chave lê o que levou. A troca só protege o que se
escrever a seguir, e o RB-K10 decide quem se avisa.

**Duas chaves não se retiram à pressa,** porque há dados que só elas abrem. Faz-se `preparar` e `promover`, que já deixa de escrever
com a roubada, e pára-se aí:

| Chave | O que se perdia |
|---|---|
| `kek_documentos_da_loja` | todos os documentos de registo que as lojas entregaram |
| `kek_token_cliente` | o acesso ao WhatsApp de cada loja por passar (§3.7): deixava de responder. Sai quando o `passar` der zero |

**Em produção são mais quatro, até se ligar o KAM-217:** `pepper_onboarding_ident`, `kek_telefone_do_caso`, `kek_dados_do_caso` e
`pepper_contact_hmac`. O `passar` delas pára com `sem_ligacao` (§3.9), e lá nada impede de tirar a antiga à mão: tirada, os donos deixam de
entrar no painel, e os clientes de ser reconhecidos.

O que se aceita perder ao saltar as esperas: convites por abrir, ligações de descarga, e avisos da Meta que ela volte a entregar.

## 5. O cofre em baixo

**Nada pára.** Os serviços têm os valores no servidor, e o Doppler só se lê para mudar um. Excepção: os segredos por loja e as
chaves de modelo lêem-se do Doppler em marcha; o que já foi lido continua a servir enquanto o processo não reiniciar. **Com o
Doppler em baixo não se reinicia nada.**

Se o cofre se perdeu, repõe-se da exportação ([`secrets-export.md`](../../ops/runbooks/secrets-export.md)). **A exportação do
Doppler não traz os segredos que nasceram no servidor de `staging`**, nem as chaves `RETIRADA`: esses exportam-se do servidor, pelo §5.1
dessa página. Sem isso, perder o servidor é perder as chaves que abrem a cópia da base.

## 6. O que ainda não se ensaiou

| Segredo ou troca | Porquê | Quem resolve |
|---|---|---|
| Tudo o que é em `staging`, com vendas a correr | falta instalar esta versão | KAM-577 |
| `proxypay_api_key`, `appypay_client_secret` | não há contas de teste | KAM-278 |
| `meta_app_secret`, `meta_pin_2fa` de produção | a aplicação da Meta por aprovar | KAM-102 |
| `backup_repo_*`, `copia_storage_*` | o fornecedor das cópias por contratar | KAM-575 |
| `kek_token_cliente`, com *tokens* no Doppler | ensaiado contra um cofre falso; no verdadeiro falta instalar e o sim do fundador | KAM-619 |
| Repor a exportação em 30 minutos, com o Doppler verdadeiro | pede o fundador e a conta | KAM-577 |

## 7. Critério de recuperação

- o `trocar` acabou com 0, e o `estado` diz «sem troca a meio»;
- **a antiga foi recusada**, com um pedido, e não pela leitura da configuração. O comando prova-o na base e na fila; nos outros
  faz-se à mão e escreve-se a resposta;
- os alertas ficaram calados, e a fila de mortos não cresceu;
- o registo tem quem, o quê, a hora do começo e a do fim.

## 8. Escalamento

O `owner` da entrada → Plataforma/SRE → Responsável de Segurança. Suspeita de fuga →
**RB-K10**, que comanda a partir daí.

## 9. Comunicação

Interna. Uma rotação bem feita não se comunica às PMEs; uma que corte o serviço é o
RB-K01 ou o RB-K02, e comunica-se por esses.

## 10. Factos de terceiros

| Facto | Estado | Fonte |
|---|---|---|
| A Meta re-entrega *webhooks* falhados até 7 dias | **CONFIRMADO** | `E1` |
| A Meta re-assina as re-entregas com o segredo novo | **NÃO VERIFICADO** | — |
| O ProxyPay não oferece janela dupla de chave | **NÃO VERIFICADO** (`E2`, pergunta 10) | `ops/secrets-inventory.yaml`, `proxypay_api_key` |

---

## Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 2.9 | 2027-01-01 | **KAM-618**: a `pepper_onboarding_ident` trocou-se duas vezes em `staging` e sai do que falta ensaiar (§3.10 e §6) | Equipa KAMBÁ (redigido por agente) |
| 2.8 | 2026-12-31 | **KAM-618**: o comando `dados-ficticios` arruma em `staging` o que as medições inventaram, em vez do `nif` (§3.10). O cabeçalho passa a dizer as trocas de 30 e 31 de Dezembro | Equipa KAMBÁ (redigido por agente) |
| 2.7 | 2026-12-31 | **KAM-619**: os *tokens* de WhatsApp guardados no cofre passam por um comando, e a `kek_token_cliente` só sai com zero por passar (§3.7, §4 e §6) | Equipa KAMBÁ (redigido por agente) |
| 2.6 | 2026-12-31 | **KAM-618**: a `pepper_onboarding_ident` já se retira (§3.10, §4 e §6). O §3.9 diz o que ainda não se passa em produção. O que falta na `kek_token_cliente` é o KAM-619 | Equipa KAMBÁ (redigido por agente) |
| 2.5 | 2026-12-30 | **KAM-567**: o §3.3, o proxy do modelo troca-se sem parar | Equipa KAMBÁ (redigido por agente) |
| 2.4 | 2026-12-30 | **KAM-577**: o que a troca em `staging` mediu. A da fila pára o Chatwoot (§3.14), e a da base tem o corte verdadeiro (§3.13). | Equipa KAMBÁ (redigido por agente) |
| 2.3 | 2026-12-30 | **KAM-609**: a chave do fornecedor de SMS guarda-se com o nome dele à frente (§3.11) | Equipa KAMBÁ (redigido por agente) |
| 2.2 | 2026-12-29 | **KAM-592**: o `sms_alertas_destino`, o telefone que recebe os alertas em `prod` (§3.17) | Equipa KAMBÁ (redigido por agente) |
| 2.1 | 2026-12-29 | **KAM-577**: a chave de cifra que sai guarda-se 70 dias e uma folga, e não 35: o fornecedor da cópia da base guarda as versões apagadas (KAM-575). | Equipa KAMBÁ (redigido por agente) |
| 2.0 | Dezembro 2026 | **KAM-577**: os procedimentos passam do *compose* para o k3s, um por tipo, com o corte de cada um e a prova de que a antiga é recusada. O §3.0 dá o comando `trocar` e a ordem em que ninguém deixa de ler; o §3.5 passa a ter comando; nascem os §3.9 a §3.18, a emergência (§4), o cofre em baixo (§5) e a lista do que não se ensaiou (§6). Deixa de valer o §0 antigo, do *compose* e do ficheiro de segredos | Equipa KAMBÁ (redigido por agente) |
| 1.4 | Dezembro 2026 | **KAM-566**: o §3.8, a chave-mestra dos ficheiros, que não se roda por calendário. | Equipa KAMBÁ (redigido por agente) |
| 1.3 | Novembro 2026 | **KAM-260**: em `prod` o segredo entra no contentor pelo ficheiro do serviço que o lançador carrega (ADR-L002 §8, *proposta*); o §0 e o §3.1 passam a reescrever esse ficheiro antes de recriar. | Equipa KAMBÁ |
| 1.2 | Novembro 2026 | **KAM-205**: o §3.7 deixa de proibir a rotação da `kek_token_cliente` e escreve a ordem — rodar, re-cifrar, confirmar, revogar. O `kid` vai dentro do valor da KEK (`<kid>:<base64>`) e o `EnvSecretProvider` lê-o de lá; o onboarding recusa cifrar com uma KEK sem `kid`; os criptogramas antigos, com `kid` `actual`, abrem pela versão sem `kid`; a re-cifra é o `recifrarTokensGuardados`, com o `kamba_batch`, e só se revoga com `falhados` vazio. O que falta para correr contra o cofre real continua com o KAM-072 (critérios 5 e 7) | KAM-205 |
| 1.1 | Novembro 2026 | **KAM-072**: o §0 passa a nomear o `Rotador` do `packages/core-ts/src/keyring/` e o que lhe falta para correr contra o cofre real; o cabeçalho diz que a idade dos segredos já se calcula e que ninguém a expõe (credor: o fundador); o §3.5 ganha a ordem da rotação do *pepper* sobre o *job* do KAM-008; o §3.2 e o §0 deixam de dizer que o ProxyPay não tem adaptador (o KAM-056 fundiu) e citam o ensaio da rotação contra o servidor falso; o §3.7 novo manda **não** rodar a KEK dos *tokens* de cliente no Piloto, porque o `kid` do `EnvSecretProvider` é posicional e a rotação parte os *tokens* guardados (achado da revisão adversarial; credor o KAM-205); o credor da divergência do destino passa a ser o fundador; o §0 e o §4 dizem quando a rotação fica no `audit_log` (revisão `0066`) | KAM-072 |
| 1.0 | Novembro 2026 | O *stub* do KAM-080 passa a runbook no modelo comum (**KAM-083**): os dois caminhos e a ordem de incidente, a janela por segredo (com os 7 dias da Meta no `meta_app_secret`), o «recriar e não reiniciar», o procedimento proposto da cópia offline da passphrase do backup, e as faltas medidas no §0 — sem acção de rotação no `audit_log`, sem data de última rotação no inventário | KAM-083 |
