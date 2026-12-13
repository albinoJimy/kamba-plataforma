# Infraestrutura

| Caminho | O que é | Ticket |
|---|---|---|
| [`ENVIRONMENTS.md`](ENVIRONMENTS.md) | A **matriz de ambientes** do doc 09 §6, com uma chave por linha, comparada por máquina com a configuração | KAM-075 |
| [`PORTABILIDADE.md`](PORTABILIDADE.md) | A *checklist* de portabilidade: oito classes de recurso, equivalente por classe, e a linha que não fecha | KAM-075 |
| `envs/{dev,staging,prod}/env.yaml` | A configuração de cada ambiente, em forma maquinável. É a **fonte**; a matriz é a sua forma legível | KAM-075 |
| `envs/{staging,prod}/*.tf` | Os módulos de raiz em OpenTofu. Não declaram recursos: chamam a costura | KAM-075 |
| [`modules/`](modules/) | `provider-pendente/` (a costura do fornecedor, a falhar fechado) e `host-base/` (o cloud-init do primeiro arranque) | KAM-075 |
| `compose/docker-compose.dev.yml` | Pilha de **desenvolvimento local**: Postgres 18.6 + pgvector, fila compatível com Redis (AOF), os cinco serviços, os nove do perfil `consumidores`, o passo `migracoes`, que cria os papéis e migra a base antes deles (KAM-264), e o `graph-falso`, para onde o consumidor envia em vez da Graph real (KAM-265). A loja fictícia semeia-se com `python db/semente_dev.py`, que recusa qualquer outro ambiente (KAM-266) | KAM-001, KAM-264, KAM-265, KAM-266 |
| [`compose/conjunto-reduzido.yaml`](compose/conjunto-reduzido.yaml) | **O conjunto reduzido declarado**: cada serviço `presente`, `pendente` (com ticket) ou `proibido` (com ADR), e a memória proposta. É o outro lado do «exactamente» do critério 1 | KAM-076 |
| `compose/docker-compose.prod.yml` | Pilha de **produção**: o conjunto reduzido em cinco redes isoladas (a quinta, `sto`, só da borda e do armazenamento, KAM-255), contentores endurecidos e limites | KAM-076 |
| `compose/docker-compose.staging.yml` | Pilha de ***staging***, **com as mesmas imagens**, mais o perfil `staging-obs` (Langfuse v4, dados sintéticos). Levanta-se em três passos, com o `../db/preparar_staging.py` no meio (§1.2) | KAM-076, KAM-273 |
| `compose/caddy/Caddyfile` | A borda de `prod`: quem escuta e para onde encaminha. **Não** é o TLS — é o KAM-077 | KAM-076 |
| `compose/staging/Caddyfile` | A borda de *staging*, com as rotas do `onboarding-web` sem o `/onboarding`; o `tools/compose_prod/tests/test_staging.py` compara-a com as rotas que os serviços declaram | KAM-273 |
| `compose/envoy/envoy.yaml` | O proxy de saída. **Ficheiro gerado** de `egress/proxy-saida.yaml` por `python -m compose_prod gerar` | KAM-076 |
| `compose/envoy/sonda.sh` | A sonda de saúde do proxy de saída (a imagem do Envoy não traz `curl` nem `wget`) | KAM-076 |
| `compose/prometheus/prometheus.yml` | A recolha: sete alvos (`gwy`, `com`, `agr` e os quatro processos do `worker-canal`, KAM-187) por `dns_sd_configs`, `rule_files` e o Alertmanager | KAM-080, KAM-187 |
| `compose/prometheus/regras/kamba.yml` | **8** regras com severidade e `runbook_url`, que cobrem **4 das 12** linhas do doc 09 §9.2 (a fila dá duas, uma por serviço) mais três que não são do §9.2. As **8** linhas que faltam não têm métrica que um processo sirva, e estão nomeadas em `../ops/metricas/catalogo.yaml` | KAM-080 |
| `compose/prometheus/regras/testes/kamba_test.yml` | **17 casos de `promtool test rules`**: o que cada regra faz, contra o que devia fazer. Existe porque o `check rules` deixou passar três alertas que nunca disparavam | KAM-080 |
| `compose/alertmanager/alertmanager.yml` | Encaminhamento por severidade (P1/P2/P3), com inibição. **Não notifica**: o canal não está escolhido (KAM-069) | KAM-080 |
| `compose/postgres/initdb/` | Bases e extensões do arranque local (sem tabelas) | KAM-001 |
| `k3s/staging/` | O ambiente de validação num k3s (ADR-L013): os `manifestos/`, o `envoy.yaml` e o `Caddyfile`, **gerados** do `compose/docker-compose.staging.yml`; a `lista.yaml` do que não entra e do que corre por ligar; e a `saidas.yaml`, a lista de saídas dele. Gera-os, confere-os e aplica-os o `../tools/k3s_staging/` (§1.3) | KAM-272 |
| `egress/` | As saídas declaradas por serviço (`por_omissao: negar`) | KAM-067 |
| [`k3s/instalacao/`](k3s/instalacao/) | A instalação do k3s de `staging`, e só de `staging` (ADR-L013): registo de imagens, entrada, TLS e discos. **Nenhum servidor a correu ainda** | KAM-271 |

A ferramenta está fixada em
[`../docs/adr/ADR-L007-ferramenta-de-iac.md`](../docs/adr/ADR-L007-ferramenta-de-iac.md):
**OpenTofu 1.10.6** mais **cloud-init**, com o fornecedor atrás de uma costura.

---

## 1. O que ainda não está aqui

| O que falta | Ticket |
|---|---|
| Alojamento, TLS a sério, *edge* e WAF; *scan* externo de portas | KAM-077 |
| **Envio de logs para o Loki** e **painéis servidos**. Os logs JSON existem (KAM-068) e os painéis existem **como código** em `../ops/paineis/`; o que falta é o Loki e o Grafana, e a razão é de **licença** — são **AGPL-3.0**, que o `../ci/licenses.yaml` nega por prefixo, e entrar exige fechar a licença com um ADR. Medido e devolvido pelo KAM-080, que também não o podia decidir | **decisão de licença** (ver `../docs/observabilidade.md` §6) |
| As **seis** regras de alerta do doc 09 §9.2 que ainda não têm métrica servida: callbacks, WAL, restauro mensal, *quality rating*, *free tier*, `account_update`, segredo a expirar e memória | cada uma com credor próprio em `../ops/metricas/catalogo.yaml` |
| **Sonda sintética externa** (mensagem de teste a cada 5 min ao número de teste de produção, fora do *host* e do fornecedor). Não se escreveu: não há produção, não há número de teste de produção e não há *host* externo onde a pôr. O Alertmanager **já cá está** | KAM-080 mediu; depende da **D1**/KAM-105 |
| O **Medusa**: não há imagem publicada e não há `services/medusa/Dockerfile`. Está `pendente` no conjunto reduzido, com a memória reservada na soma | KAM-042 |
| `pgBackRest`, RPO/RTO, teste de restauro | KAM-079 |
| SBOM por imagem, assinatura cosign e `release.lock` (as imagens já vêm por *digest*, e cada serviço declara as suas saídas em `infra/egress/` e `services/*/egress.yaml`: KAM-067, `../docs/supply-chain.md`) | KAM-078 |

A topologia-alvo está em `../docs/tecnica/09` §3; as regras de rede em §3.2, e
**as quatro estão agora cumpridas e medidas** no compose de produção
(`../docs/evidencia/KAM-076.md` §2 e §3). O compose local cumpre duas delas: a
rede `data` é `internal: true` e nenhuma porta é publicada fora de `127.0.0.1`.

---

## 1.1 Verificar o compose de produção

```bash
cd tools && python -m compose_prod --root .. lint
```

```bash
cd tools && python -m compose_prod --root .. egress-dez
```

O primeiro corre no gate 2 (`make compose-prod-lint`) e o segundo no gate 6
(`make compose-prod-egress`, que precisa de Docker). **Nenhum abre *job* novo**,
pela mesma razão do `env-lint`: um *job* novo acrescenta um contexto exigido ao
*ruleset* de `main`, e isso é alteração de regra de bloqueio.

O que verificam, e o que **não** verificam, está em
[`../tools/compose_prod/README.md`](../tools/compose_prod/README.md). As duas
coisas que não se provam por leitura — o egress e o consumo — estão medidas em
`../docs/evidencia/KAM-076.md`.

> **A pilha de produção não arranca por inteiro nesta máquina**, e é de
> propósito que está dito: os cinco serviços nossos vêm por `build:` e exigem
> `node`/`pnpm`, que não estão no `PATH` (ADR-L001). O `release.lock` que os
> traria por *digest* é o **KAM-078**, que depende deste ticket —
> `../docs/evidencia/KAM-076.md` §5.

---

## 1.2 Levantar a pilha de *staging*, e o passo da base

Com as variáveis do compose num ficheiro de ambiente (nenhum valor se versiona):

```bash
docker compose --env-file <ficheiro> -f infra/compose/docker-compose.staging.yml --profile sto-proprio up -d --wait postgres queue seaweedfs
```

```bash
python db/preparar_staging.py --env-file <ficheiro>
```

```bash
docker compose --env-file <ficheiro> -f infra/compose/docker-compose.staging.yml --profile sto-proprio up -d --build --wait
```

Com o `KAMBA_STORAGE_ENDPOINT` fora da pilha, o passo do *bucket* di-lo e não cria nada; com
ele no `seaweedfs` e sem o perfil `sto-proprio`, o passo falha. O segundo comando corre seis passos, e o primeiro que falha pára tudo
(`../db/migrations/README.md`); o terceiro só se corre com ele a sair com 0, porque os
serviços abrem a base no arranque. O que foi medido está em
`../docs/evidencia/KAM-273.md`.

---

## 1.3 A mesma pilha num k3s: o ambiente de validação

O *compose* de *staging* é a fonte de verdade; os manifestos geram-se dele, e o ensaio do `../tools/k3s_staging/` falha
se divergirem. De dentro de `tools/`:

```bash
python -m k3s_staging --root .. gerar
python -m k3s_staging --root .. check
python -m k3s_staging --root .. segredos --ambiente staging --ssh <destino> --chave <ficheiro> --pais <XX>
python -m k3s_staging --root .. aplicar --ambiente staging --kubeconfig <ficheiro> --contexto <nome>
```

O `aplicar` recusa qualquer outro ambiente antes de falar com o cluster, e pede sempre o ficheiro de acesso. O que não
se versiona põe-no ele: as imagens nossas, por *digest* e do `k3s/imagens.local.json` (KAM-271); o endereço do
resolvedor de nomes; e os ficheiros montados. Prepara a base com os passos do `../db/preparar_staging.py`, e **sem a
marca `base-preparada` o cluster não arranca nenhum Pod que abra a base**.

**Os segredos nunca passam por esta máquina** (KAM-294). O `segredos` manda ao nó, pelo `ssh`, um guião que gera lá
os internos, guarda os que já existem e escreve o Secret `kamba-staging-valores`; imprime nomes e contagens. Os de
terceiros (Meta, fornecedor de LLM) ficam vazios até o fundador os dar: com o Doppler, corre-se no nó com
`doppler run --`. Cada serviço monta um molde sem valores, versionado com os manifestos, e só as chaves do Secret que
o molde lê; a configuração que não é segredo está em `k3s/staging/configuracao.yaml`. O `aplicar` confere as chaves
do Secret pelo nome, sem ler um valor. Um Pod lê o Secret quando arranca: depois de mudar um valor, reinicia-se.

A instalação do k3s, a entrada com TLS e o registo das imagens são do KAM-271. O que foi medido está em
`../docs/evidencia/KAM-272.md` (num k3s local) e `../docs/evidencia/KAM-294.md` (no primeiro nó).

---

## 2. A decisão que falta, e porque está escrita em todo o lado

A **D1** — alojamento em Luanda ou em JNB/CPT — é acto do fundador e está **em
branco**: linha A1 de `../docs/tecnica/evidencia/validacao/GoLive_Gate.md`,
dependente de ≥ 3 cotações das quais **nenhuma foi pedida** (KAM-105).

Tudo o que está em `infra/` foi escrito para ser verificável **sem** essa
decisão. A consequência é que um `tofu plan` **pára**, de propósito, com a
decisão em falta na mensagem. Não é um bloqueio a remover: é a decisão posta no
caminho de quem a tentar saltar.

---

## 3. Verificar os ambientes

```bash
cd tools && python -m env_lint --root .. lint
cd tools && python -m env_lint --root .. canario
```

Corre no gate 2 (`make env-lint`, chamado por `make ci-2`). O que verifica e o
que **não** verifica está em [`../tools/env_lint/README.md`](../tools/env_lint/README.md).

---

## 4. O mapeamento ambiente → (projecto, configuração) de segredos

| Ambiente | Projecto | Configuração | Cofre | Fonte |
|---|---|---|---|---|
| `dev` | `local` — sem projecto remoto | `dev` | nenhum | doc 09 §6: «Local, não reutilizáveis» |
| `staging` | `kamba` | `stg` | Doppler | doc 09 §6 (1.11) e decisão do fundador de 2026-12-11 |
| `prod` | `kamba` | `prd` | Doppler | doc 09 §6 (1.11) e decisão do fundador de 2026-12-11 |

**Os projectos são criados pelo KAM-010, que já está entregue.** O `env.yaml`
define o mapeamento e o gate 2 **falha quando ele é violado**; não se criam
projectos aqui nem se toca no cofre.

**O que separa os ambientes é o par, e não o projecto** (KAM-344). O fundador
decidiu a 2026-12-11 que há um só projecto Doppler, `kamba`, com uma
configuração por ambiente («kamba (stg, prd)»), e que a mudança ia em ticket
próprio («B, ticket próprio»). O gate 2 recusa dois ambientes no mesmo par
(`par-repetido`) e uma configuração que não seja a que a tabela do
`modules/host-base/main.tf` pede ao ambiente (`configuracao-divergente-do-modulo`), e um argumento
`ambiente` passado aos módulos por `envs/<e>/` que não seja `local.env.ambiente`
nem `"<e>"` (`ambiente-do-modulo-divergente`): é dele que sai a configuração.

Uma referência de segredo tem a forma `<projecto>/<ID_EM_MAIÚSCULAS>`, onde o
`ID` é um `id` de `../ops/secrets-inventory.yaml`, e lê-se na configuração do
ambiente. Escrever a referência de um projecto que não é o do ambiente — p. ex.
`local/META_APP_SECRET` dentro de `envs/staging/` — faz o gate 2 falhar com
`segredo-de-outro-ambiente`. **Uma referência `kamba/<ID>` já não diz se é de
`staging` ou de `prod`:** o teste negativo do critério 5 passou da referência
para o par (releitura no bloco do KAM-075, EPIC-08).

> **A divergência que o KAM-075 teve de resolver para escrever a tabela está
> fechada.** O `../ops/runbooks/secrets-export.md` escrevia **um** projecto
> `kamba`; o doc 09 §6 e o código diziam três projectos com os nomes dos
> ambientes, e seguiu-se o doc 09. O fundador fixou a forma do *runbook* a
> 2026-12-11, e o KAM-344 passou-a ao `env.yaml`, ao doc 09 §6 e ao gate 2
> (dívida 163 de `../docs/dividas-documentais.md`, paga).

---

## 5. *Host* novo em ≤ 30 min — o procedimento, e o que dele **não** foi medido

> **O NÚMERO NÃO FOI MEDIDO.** O critério 2 do KAM-075 pede «≤ 30 min, mediana
> de 3 execuções registada» numa conta vazia. **Não houve nenhuma execução**:
> não há conta, não há fornecedor (D1), e não há nada onde cronometrar. Os
> 30 min continuam a ser *proposta* do `../docs/tecnica/09` §8.2, onde entram no
> orçamento de RTO de 2 h — não uma medição deste ticket.
>
> A caixa do critério 2 fica **vazia**, e é esta secção a razão escrita.

O procedimento, para quando houver onde o correr (insumo do runbook RB-K08):

```bash
# 0. Pré-requisitos: a D1 decidida, uma conta no fornecedor escolhido, e
#    `infra/modules/provider-<nome>/` escrito (ver modules/README.md).
cd infra/envs/staging

# 1. Verificar antes de aplicar. Corre offline e sem conta.
tofu init -backend=false && tofu validate

# 2. Ver o que vai acontecer. Com a D1 em branco, PÁRA aqui — por desenho.
tofu plan

# 3. Aplicar, com o cronómetro a correr.
#    O relógio conta do `apply` até o host escrever /etc/kamba/arranque-concluido.
tofu apply

# 4. Idempotência: o segundo apply não altera nada.
tofu plan   # tem de dar «No changes»

# 5. Destruir, para a execução seguinte.
tofu destroy
```

**O que medir, e onde registar.** Três execuções, a mediana dos três tempos, e
o resultado em `../docs/evidencia/KAM-075.md`. O que o cronómetro tem de
abranger, para não medir menos do que o critério pede:

| Passo | Conta para os 30 min? |
|---|---|
| `tofu apply` até o fornecedor devolver o *host* | **Sim** |
| cloud-init: Docker, utilizador não-root, WireGuard, montagem do NVMe | **Sim** — até `/etc/kamba/arranque-concluido` existir |
| Compose de produção a subir | **Não** — é o KAM-076 |
| Restauro da base de dados | **Não** — é outro item do orçamento de RTO (doc 09 §8.2) |

**E o que falta ao procedimento, dito antes de alguém o seguir:** o passo 3 só
funciona com um módulo de fornecedor que não existe, e o passo que vai buscar a
chave do WireGuard ao cofre usa subcomandos do Doppler marcados **NÃO
VERIFICADO** em `../ops/runbooks/secrets-export.md` §7. Nenhum destes correu.

---

## 6. Estado do OpenTofu

**Não há estado**, porque nenhum ambiente foi aplicado. O DoD do KAM-075 exige
estado cifrado, e a configuração disso está escrita — **comentada** — em
`envs/*/estado.tf`, com a razão: *onde* fica o estado é alojamento, logo
ADR-008, logo D1.

O `.gitignore` já exclui `envs/*/.terraform/`, o estado e os planos. A chave da
cifra virá do cofre (KAM-010), nunca de um ficheiro no repositório — é a mesma
regra do «sem chave estática» do ADR-L007 §4, aplicada ao estado.

---

## 7. Verificar o HCL à mão

Não há gate de HCL: meter o OpenTofu num *job* de CI para verificar ficheiros
que ainda não criam nada era acrescentar uma ferramenta por antecipação. Quando
houver fornecedor, o `tofu validate` entra no gate 2 ao lado do `env-lint`.

Até lá, corre-se à mão, em contentor (nesta máquina não há `tofu` no `PATH`):

```bash
docker run --rm -v "$PWD:/w" -w /w/infra/envs/staging \
  --entrypoint /usr/local/bin/tofu ghcr.io/opentofu/opentofu@sha256:879a73a0ee45132abf1b26583e3ab3a1e5443157a13b460114578d13dbe40b6e \
  init -backend=false
docker run --rm -v "$PWD:/w" -w /w/infra/envs/staging \
  --entrypoint /usr/local/bin/tofu ghcr.io/opentofu/opentofu@sha256:879a73a0ee45132abf1b26583e3ab3a1e5443157a13b460114578d13dbe40b6e validate
docker run --rm -v "$PWD:/w" -w /w/infra \
  --entrypoint /usr/local/bin/tofu ghcr.io/opentofu/opentofu@sha256:879a73a0ee45132abf1b26583e3ab3a1e5443157a13b460114578d13dbe40b6e \
  fmt -check -recursive
```

A imagem vai por **`@sha256:`** e não por etiqueta: uma etiqueta é mutável, e esta
imagem é hoje o único artefacto de IaC que de facto se executa (ADR-L007 §5).

Corre **offline**: sem bloco `provider` não há nada para descarregar, que é uma
consequência útil da costura (`modules/README.md`).

O resultado medido a 2026-11-02 está em `../docs/evidencia/KAM-075.md`.
