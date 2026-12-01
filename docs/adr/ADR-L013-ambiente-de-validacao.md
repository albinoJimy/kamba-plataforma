# ADR-L013 — O ambiente de validação: `staging` em k3s, e a lista fechada do que se afrouxa

| Campo | Valor |
|---|---|
| Estado | **Proposto** |
| Data | 2026-12-01 |
| Ticket | KAM-270 — O ambiente de validação decidido num ADR local |
| Âmbito | Local (ver [`README.md`](README.md)): **um** ambiente de validação, em `staging`. **Não** decide a orquestração do Piloto, **não** altera a ADR-P06 e **não** cria um quarto ambiente |
| Decisores | **O fundador**: decidiu o ambiente a 2026-12-01 (§1). As linhas do §4 e as peças do §6 decide-as uma a uma, e até lá estão **sem decisão**. Este ADR está por ratificar |
| ADRs canónicos aplicáveis | ADR-004, ADR-007, ADR-008, ADR-010, ADR-011 e ADR-013, em [`../tecnica/00_Arquitectura_Solucao.md`](../tecnica/00_Arquitectura_Solucao.md) §8 |
| ADRs locais aplicáveis | [ADR-L002](ADR-L002-injeccao-de-segredos.md) (segredos), [ADR-L007](ADR-L007-ferramenta-de-iac.md) (IaC), [ADR-L012](ADR-L012-pesquisa-no-piloto.md) (pesquisa só lexical) |
| Decisões abertas que este ADR **não** toca | D1 (alojamento), D3 (registo de comércio), D4 (facilitador), D6 (armazenamento), D12 (fila) |
| Substitui | — |

## 1. Contexto e decisão

**Do fundador, a 2026-12-01:** um ambiente completo e sem simuladores, em `staging`, num k3s de vários
nós em servidores dele, com contas reais de teste, para validar a compra de ponta a ponta. O pagamento é
pela *sandbox* do ProxyPay. Os afrouxamentos são por opção explícita recusada em `prod`, e só com dados
fictícios de loja. Na primeira onda o LLM só vê o catálogo. O KAM-267 e o KAM-268 ficam parados.

**O que existia.** O [`../tecnica/09_Topologia_Operacao_Escala.md`](../tecnica/09_Topologia_Operacao_Escala.md)
§3.2 (linha 128) põe o Piloto em *Compose* e o k3s só nos Clusters, e marca-o como proposta. A ADR-P06
(linha 563 do mesmo documento) diz o mesmo e está fora do canon. Nenhum ADR canónico decide a
orquestração (**CONFIRMADO** por leitura, na `f9c789c7`).

**Porque há uma lista.** Um ambiente que se desvia de `prod` sem lista escrita passa a ser uma segunda
produção sem dono. A regra deste ADR:

1. **Uma linha sem decisão escrita do fundador não vale.** O ticket que a executa não arranca essa parte.
2. **Uma linha sem prova de que `prod` a recusa não entra.** A prova que ainda não existe está dita como
   «por fazer», com o ticket, e a linha só vale quando ela existir.
3. **O que não está na lista não se afrouxa.** Um desvio novo volta ao fundador, pela coordenação.

## 2. Âmbito, fechado

- **Vale** para o ambiente de validação, em `staging`, nos servidores que o fundador der.
- **Não decide a orquestração do Piloto**, nem a de `prod`, que continua a do *compose* de produção.
- **Não altera a ADR-P06**, que fica *proposta* e fora do canon.
- **Não cria um quarto valor de ambiente.** O domínio `dev`, `staging`, `prod` é o de
  [`../../tools/env_lint/lint.py`](../../tools/env_lint/lint.py) (`AMBIENTES`), e uma pasta a mais em `infra/envs/` falha o *gate* 2
  (`ambiente-desconhecido`).
- **Não nomeia os servidores nem lhes fixa a localização.** São do fundador, ainda não foram entregues, e a
  localização é da D1.
- **Não dá nada por provado para `prod`:** o que correr aqui não fecha caixa nenhuma do KAM-077, do KAM-078
  nem do KAM-108.

## 3. O que não se afrouxa

| O quê | Onde se impõe | O que o ambiente prova |
|---|---|---|
| A assinatura do *webhook* da Meta | [`../../services/gwy/src/webhook.ts`](../../services/gwy/src/webhook.ts), linha 262: corpo bruto, 401 sem ela. `meta.assina_corpo` é `true` nos três ambientes (`meta-sem-assinatura`, no *gate* 2) | KAM-276 |
| A assinatura do *callback* do facilitador | [`../../packages/core-ts/src/pagamentos/hooks.ts`](../../packages/core-ts/src/pagamentos/hooks.ts) e ADR-013: só um evento autenticado confirma | KAM-278 |
| RLS e isolamento de *tenant* | As revisões da base e o *gate* 6. Nenhum serviço corre com `BYPASSRLS`, a não ser o papel de lote que já o tem | KAM-279 |
| O *ledger* e o `audit_log` só de acréscimo | A base, por *trigger* e por privilégio, e não por configuração | KAM-279 |
| A guarda do ADR-011 | [`../tecnica/00_Arquitectura_Solucao.md`](../tecnica/00_Arquitectura_Solucao.md) §8: só o fluxo em que o cliente fala com o número da loja | KAM-281 |
| Segredos fora do repositório | O *gate* 9 (`scan_secrets`), o [ADR-L002](ADR-L002-injeccao-de-segredos.md) e o inventário de segredos | Todos |
| Dados fictícios de loja | Nome, catálogo, preços e contas da loja são inventados. O `staging` **nunca** recebe cópia de `prod` (`dados.restauro_de` vazio em [`../../infra/envs/staging/env.yaml`](../../infra/envs/staging/env.yaml); `restauro-de-prod` no *gate* 2) | KAM-276 |
| Números só do Registo (ADR-007) e nada de telefone fora do *Outbound* (ADR-010) | O renderizador e o consumidor `outbound`; *logs* sem conteúdo ([`../tecnica/08_Seguranca_Conformidade.md`](../tecnica/08_Seguranca_Conformidade.md) §7.3) | KAM-284 |
| O dinheiro não passa pela plataforma (ADR-004) | A conta da loja no facilitador; nenhum valor real na *sandbox* | KAM-278 |
| A activação do adaptador só com a suite de conformidade verde | [`../../packages/core-ts/src/pagamentos/registo.ts`](../../packages/core-ts/src/pagamentos/registo.ts), linha 286. A conta da loja fica em `teste_sandbox_ok`, que já emite cobranças ([`../../packages/core-ts/src/pagamentos/estados.ts`](../../packages/core-ts/src/pagamentos/estados.ts), linha 199), e **não** passa a `ativo`, que exige uma primeira cobrança **real** conciliada | KAM-278 |
| A base da Graph é a da Meta | [`../../services/worker-canal/src/consumidor.ts`](../../services/worker-canal/src/consumidor.ts), linha 278: fora de `dev` a variável que a troca recusa o arranque | KAM-276 |
| O endurecimento por serviço (imagem por *digest*, só de leitura, sem privilégios, limites) | O `supply_chain` e o `compose_prod`; nos manifestos, o ensaio do KAM-272 | KAM-272 |

## 4. A lista dos afrouxamentos

Cada linha diz a regra de hoje, o que muda aqui, quem decide, quem executa e a prova de que `prod` a
recusa. **A prova «existe»** quando a correu este ticket, e o §8 tem o comando e a saída. **«Existe, por forma»** quer
dizer que nenhum ficheiro que `prod` monta muda, e que o `git diff` de cada PR da onda o mostra: não é uma
recusa em execução, e está dito por isso. A lista tem as
sete linhas obrigatórias do ticket e mais nove, **(h) a (p)**, que a leitura do repositório encontrou.

| # | Regra de hoje, e onde se impõe | O que muda aqui | Decide | Executa | Prova de recusa em `prod` | Decisão |
|---|---|---|---|---|---|---|
| **(a)** | A loja só chega a `ativo` com os seis *gates*, K1, categoria decidida e aceite ([`../../db/migrations/versions/0058_eventos_do_tenant.py`](../../db/migrations/versions/0058_eventos_do_tenant.py), `aprovacao_em_falta`). Quem os escreve sem o percurso é a semente, que só corre em `dev` ([`../../db/semente_dev.py`](../../db/semente_dev.py), linha 159) | Um comando próprio de `staging` escreve as atestações de **uma** loja fictícia | Fundador | KAM-276 | **Por fazer (KAM-276):** o comando recusa `prod` e `dev` antes de abrir ligação, com um ensaio por ambiente. A base não sabe em que ambiente está, pelo que a recusa é do comando | **Sem decisão** |
| **(b)** | `staging` tem dados sintéticos ([`../tecnica/09_Topologia_Operacao_Escala.md`](../tecnica/09_Topologia_Operacao_Escala.md) §6, linha 225; `dados.classe` em [`../../infra/envs/staging/env.yaml`](../../infra/envs/staging/env.yaml), linha 19) | Entram os dados pessoais de quem testa: telefone, identificador da Meta e conversa | Fundador | KAM-276, KAM-281 | **Existe em parte:** `dados.classe: real` em `prod` sai do *gate* 2 com `real-sem-d1` e `real-sem-apd-ref` (§8, M1). **Por fazer (KAM-274 e KAM-276):** a excepção de quem testa, que fica em `synthetic`, é recusada em `prod` pelo arranque e pelo comando | **Sem decisão** |
| **(c)** | O segredo chega por ficheiro em `tmpfs` e *lançador* em `prod` ([ADR-L002](ADR-L002-injeccao-de-segredos.md) §8), e pelo `environment:` no *compose* de `staging`. O cofre é o Doppler | O cluster não tem *compose*: o segredo entra por um objecto do cluster | Fundador | KAM-272, KAM-275 | **Existe:** em `prod` o cofre fora do Doppler sai com `cofre-divergente-do-projecto` (§8, M6). O `compose_prod inspeccao` (*gate* 6) falha se um valor ficar no `environment:` de `prod`, e não o correu este ticket | **Sem decisão** |
| **(d)** | `staging` é uma máquina de 4 vCPU e 16 GB (doc 09 §4.4, linha 183, e §6, linha 226; `compute.forma` na linha 29 do `env.yaml`) | Três ou mais servidores, com a pilha a somar mais do que 16 GB | Fundador | KAM-271 | **Existe:** mudar a forma de `prod` sem a matriz sai com `matriz-divergente` (§8, M8). É a força que a regra tem: mudadas as duas superfícies, passa | **Sem decisão** |
| **(e)** | Há **uma** lista de saídas, a de `prod`, e o *compose* de `staging` monta a mesma ([`../../infra/compose/docker-compose.staging.yml`](../../infra/compose/docker-compose.staging.yml), linhas 121 a 124) | `staging` ganha uma lista própria, com o FQDN da *sandbox* e sem o que não usa | Fundador | KAM-278, KAM-272 | **Existe:** o FQDN da *sandbox* na lista de `prod` sai do *gate* 2 com `allowlist-sem-dono` (§8, M4) | **Sem decisão** |
| **(f)** | O proxy de saída aplica uma lista única a todos os serviços que o alcançam ([`../../tools/compose_prod/envoy.py`](../../tools/compose_prod/envoy.py)) | Nada, a não ser que o fundador queira a lista por serviço | Fundador | KAM-272 | **Não se aplica:** é um aperto e não um afrouxamento. Nada dele toca no Envoy de `prod` | **Sem decisão** |
| **(g)** | `prod` tem pgBackRest fora do *host*, WAL, PITR e restauro mensal (doc 09 §8, linhas 277 a 283; [`../../infra/backup/cobertura.yaml`](../../infra/backup/cobertura.yaml)) | `staging` não tem backups | Fundador | KAM-271, KAM-281 | **Existe:** mudar o PITR de `prod` de um só lado sai com `pitr-divergente` (§8, M11). Nada em `infra/backup/` muda nesta onda | **Sem decisão** |
| **(h)** | Um destino de LLM só se autoriza com `apd_ref`, contrato, retenção zero, não-treino e janela ([`../../db/migrations/versions/0036_destinos_de_transferencia.py`](../../db/migrations/versions/0036_destinos_de_transferencia.py), linhas 324 a 343; [`../../libs/py-core/src/kamba_core/destinos/porta.py`](../../libs/py-core/src/kamba_core/destinos/porta.py)), nos três ambientes | Um destino, para `classificacao_de_catalogo` e mais nenhuma finalidade | Fundador (ADR-008) | KAM-274 | **Por fazer (KAM-274):** em `prod` a opção presente recusa o arranque. O precedente é o `ConfiguracaoDeProdInvalida` do [`../../libs/py-core/src/kamba_core/destinos/golive.py`](../../libs/py-core/src/kamba_core/destinos/golive.py) | **Sem decisão**; a forma vai pelo KAM-274 |
| **(i)** | Fora de `prod` só entram fotos declaradas sintéticas ([`../../libs/py-core/src/kamba_core/catalogo/pipeline.py`](../../libs/py-core/src/kamba_core/catalogo/pipeline.py), linha 676) | Entrariam fotos que não são sintéticas | Fundador | KAM-274 | **Por fazer (KAM-274):** a mesma recusa de arranque da (h) | **Sem decisão** |
| **(j)** | Os *aliases* e a configuração do LiteLLM são os de `prod`, e o *compose* de `staging` pede três chaves de fornecedor (linhas 1084 e 1104 a 1106) | Ficheiros próprios de `staging`, com um só fornecedor e só os *aliases* da onda | Fundador (fornecedor e tecto) | KAM-275 | **Existe, por forma:** o `git diff` do `llm/` de `prod` vazio é critério de cada ticket da onda | **Sem decisão** |
| **(k)** | *Compose* + redes Docker, com `data` sem rota de saída e `app` só pelo proxy (doc 09 §3.2, linhas 126 e 128); servidores por OpenTofu e cloud-init ([ADR-L007](ADR-L007-ferramenta-de-iac.md)) | k3s, políticas de rede do cluster no lugar das redes Docker, e servidores entregues pelo fundador, sem OpenTofu nem cloud-init | Fundador, a 2026-12-01 (o k3s); as políticas de rede e os servidores vêm com ele | KAM-271, KAM-272 | **Existe, por forma:** o `compose_prod lint` (*gate* 2) lê o *compose* de `prod` e não conhece outro orquestrador | **Decidida** no que toca ao k3s |
| **(l)** | A borda é a de `prod` ([`../../infra/compose/caddy/Caddyfile`](../../infra/compose/caddy/Caddyfile)), com TLS do KAM-077 e administração só por VPN (doc 09 §3.2, linha 129) | Uma borda própria, com o prefixo do `/onboarding`, o *callback* do facilitador e TLS do cluster. A administração continua fora da Internet | Fundador | KAM-271, KAM-273, KAM-278 | **Existe, por forma:** o `git diff` do `infra/compose/caddy` vazio é critério de cada ticket da onda | **Sem decisão** |
| **(m)** | Não há serviço de pagamentos, e as *flags* dele nascem desligadas | Um serviço só de `staging`, com as *flags* ligadas | Fundador | KAM-278 | **Existe:** um serviço novo no *compose* de `prod` fora do [`../../infra/compose/conjunto-reduzido.yaml`](../../infra/compose/conjunto-reduzido.yaml) sai com `conjunto-servico-nao-declarado` (§8, M10); o KAM-278 acrescenta o ensaio próprio | **Sem decisão** |
| **(n)** | O adaptador não toca na *sandbox* real enquanto não houver contrato ([`../../packages/core-ts/src/pagamentos/proxypay/http.ts`](../../packages/core-ts/src/pagamentos/proxypay/http.ts), linhas 5 a 7; `ext:KAM-103`) | Toca-lhe com chaves da *sandbox* | Fundador | KAM-278 | **Existe, por forma:** em `prod` não há serviço que chame o adaptador, e a (e) fecha a saída | **Sem decisão** |
| **(o)** | O acesso de excepção a um *host* de `staging` passa pela conta `breakglass` do `host-base`, com linha no `audit_log` ([`../../infra/ENVIRONMENTS.md`](../../infra/ENVIRONMENTS.md) §2.0) | Os servidores do fundador não nascem do `host-base`: o acesso é só da equipa, e o de excepção não se serve aqui | Fundador | KAM-271 | **Existe:** mudar o `acesso.modo` de `prod` sem a matriz sai com `matriz-divergente` (§8, M9) | **Sem decisão** |
| **(p)** | O *deploy* de `staging` é um passo da *pipeline*, depois dos *gates* (doc 09 §7) | As imagens constroem-se e aplicam-se por comando, fora do CI | Fundador (`.github/`) | KAM-271, KAM-272 | **Existe, por forma:** o `.github/` não muda em nenhum ticket da onda, e o *deploy* de `prod` continua do KAM-078 | **Sem decisão** |

**Diferenças que não são afrouxamento**, porque a matriz dos ambientes já as dá a `staging`: o número de
teste da Meta, a *sandbox* do facilitador, a chave própria de LLM com *budget* baixo e o acesso da equipa
([`../../infra/ENVIRONMENTS.md`](../../infra/ENVIRONMENTS.md) §2). Os agendamentos do KAM-280 existem aqui e ainda não em `prod`:
acrescentam e não tiram. O perfil `staging-obs` continua fora.

**O cabeçalho do *compose* de `staging` fica desactualizado** com esta lista: diz «as três diferenças face à
produção, e só estas» (linha 10). Corrige-o quem mexer no ficheiro (KAM-273, KAM-275 ou KAM-278).

## 5. As linhas, uma a uma

### (a) As atestações da loja fictícia

**A regra.** A função `aprovacao_em_falta` e os seis *gates* da `0058`; o `trust_level_guardar` da
[`../../db/migrations/versions/0065_confianca_gradual.py`](../../db/migrations/versions/0065_confianca_gradual.py), que recusa um nível sem K1; e o
`screening_decision_humano_so_do_lote` da
[`../../db/migrations/versions/0080_publicacao_segura_e_teste_em_producao.py`](../../db/migrations/versions/0080_publicacao_segura_e_teste_em_producao.py), que só deixa o lote gravar uma decisão
humana. O percurso real não está disponível: o *Embedded Signup* não está montado no GWY, e o SMS é o falso.

**O que a semente de `dev` atesta** (CONFIRMADO, `db/semente_dev.py`), e que aqui teria de ser atestado:

| Atestação | Linha | O que afirma sem ter acontecido |
|---|---|---|
| Documentos contratuais vigentes | 210 | Um documento de cada tipo. **É global**, e não da loja: só se insere se não houver vigente |
| Aceite contratual | 231 | Que um signatário aceitou, com um desafio de OTP inventado |
| Verificação K1 | 248 | Que um documento de identidade foi verificado |
| Categoria permitida, origem humana | 255 | Que uma pessoa reviu a categoria |
| Seis *gates* com `ok` | 287 | `meta_es`, `meta_pagamento`, `catalogo_minimo`, `consentimento`, `dpa` e `e2e` |
| Nível de confiança 0 | 297 | Que o K1 ficou completo |
| Produtos permitidos, origem humana | 438 | Que uma pessoa reviu cada produto |

| Opção | Prós | Contras |
|---|---|---|
| **A. O comando escreve todas, marcadas.** As mesmas que a semente, só para a loja fictícia, com o actor e a referência da evidência a dizer que vêm desta linha do ADR | O caminho de produto fica intacto; nenhuma restrição se desliga; cada atestação é encontrável pela marca; reverte-se apagando a loja | Uma base de `staging` passa a ter «revisão humana» que não houve |
| **B. A, menos as que se podem dar a sério.** Os produtos decidem-se pelo modelo (KAM-275), e nunca pela semente; a decisão da categoria é a resposta do fundador a esta linha, e a referência cita-a. O resto é atestado como na A | Deixa de haver «origem humana» sem humano: o humano é o fundador, uma vez e por escrito. O *screening* real fica provado | O catálogo depende do KAM-275 para publicar; sem modelo, os produtos ficam `condicional` |
| **C. Percurso real** (KYC, fila de revisão, *Embedded Signup*, *smoke*) | Nada atestado | Não existe hoje fora de `dev`: pede o *Embedded Signup* montado e um agregador de SMS. Atrasa a onda por um caminho que ela não valida |

**Recomendação: B.** Duas condições propostas: o comando recusa uma segunda loja, e os documentos
contratuais só se inserem se não houver nenhum vigente.

### (b) Os dados pessoais de quem testa

**A regra.** Dados sintéticos em `staging` (doc 09 §6); «nunca `real`» no *compose* (linha 75); e o `env_lint`
recusa `real` sem D1 e sem `apd_ref` em qualquer ambiente (§8, M2). O domínio tem dois valores. A tensão
com um número verdadeiro já está escrita, e por resolver, em [`../../infra/ENVIRONMENTS.md`](../../infra/ENVIRONMENTS.md) §5.1. O doc 09
§5.3 (linha 214) admite `staging` em qualquer região **porque** não tem dados pessoais.

**O que se mediu** (CONFIRMADO por leitura e `git grep`, na `f9c789c7`):

- A conversa de quem testa fica em claro na base e na fila, com os prazos do bloco do KAM-232. O telefone e
  o identificador da Meta ficam cifrados.
- Os prazos só correm quando o KAM-280 agendar a retenção.
- O apagamento do cofre (`eraseContact`,
  [`../../packages/core-ts/src/identity/contactos.ts`](../../packages/core-ts/src/identity/contactos.ts), linha 637) **não tem chamador** em `services/`, e nenhum serviço
  consome o `privacy.erasure_requested`. O bloco do KAM-070 já o diz. O KAM-281 fecha com o apagamento
  «pelo caminho do produto», que assim está por ligar.
- **Nenhum processo lê o `KAMBA_DATA_CLASS`**: só os *compose*, os ensaios e os linters. Tem omissão
  `synthetic`, e o canário do `compose_prod` (*gate* 2) procura essa linha à letra no *compose* de `staging`: mudá-la lá deixa
  93 de 94 casos a morder (§8, M7).

| Opção | Prós | Contras |
|---|---|---|
| **A. `synthetic`, com uma excepção escrita para quem testa.** A loja é fictícia; os únicos dados pessoais são os de uma lista fechada de pessoas, com consentimento escrito guardado fora do repositório e apagamento no fim de cada campanha | Não mexe no *gate* 2; a excepção é pequena e tem fim | O doc 09 §6 e o `ENVIRONMENTS.md` §5.1 ficam com uma excepção, e escrevê-la lá é canon, do fundador. A base legal é *(a confirmar por parecer)* |
| **B. `real`.** | Diz a verdade sem excepção | Pede a D1 e um `apd_ref`, e o *gate* 2 recusa sem eles: não arranca nesta onda |
| **C. Um terceiro valor no domínio** | Distingue os dois casos por máquina | Muda o *gate* 2, a matriz e o canário; é regra de bloqueio |
| **D. Nenhum dado pessoal.** Sem telemóveis verdadeiros | Nenhuma questão | Deixa de validar a compra por WhatsApp, que é o objectivo |

**Recomendação: A**, com quatro condições a confirmar pelo fundador: **(b1)** quem testa é ele e quem ele
nomear, com consentimento escrito; **(b2)** se os servidores ficarem fora de Angola, a campanha não corre
antes de parecer, porque o ADR-008 fala de dados de produção e a leitura para `staging` é *(a confirmar por
parecer)*; **(b3)** o comando do KAM-276 apaga pelo `eraseContact` e pelas rotinas de retenção, e no fim da
onda o volume da base destrói-se; **(b4)** a marca de dados fictícios do KAM-274 é uma variável **nova**, sem
omissão, só de `staging`, e não o `KAMBA_DATA_CLASS`, para não mexer no canário do *gate* 2.

### (c) O mecanismo de segredos no cluster

**A regra.** ADR-L002: o valor chega ao processo pelo ambiente e nunca por um ficheiro versionado. Em `prod`,
desde o §8 (*proposto*), por um ficheiro em `tmpfs` que o *lançador* carrega. O §8 diz que o *compose* de
`staging` não está no âmbito dele (linha 256). A chave do *screening* lê-se pela API do Doppler (§7).

| Opção | Prós | Contras |
|---|---|---|
| **A. Objecto do cluster, referido por variável** | O mais simples; nenhuma imagem muda | O valor fica no ambiente declarado do contentor, que o nó mostra a quem o administra (INDÍCIO): é o que o §8 tirou de `prod` |
| **B. Objecto do cluster, montado como ficheiro, com o *lançador* de `prod`** ([`../../infra/compose/lancador/lancador.sh`](../../infra/compose/lancador/lancador.sh)) | A mesma forma de `prod`: a descrição do Pod não mostra valores, e o volume é em memória (INDÍCIO) | Um `command` por serviço; rodar é reescrever o objecto e reiniciar |
| **C. Um operador que sincroniza o Doppler** | Rotação sem mão | Componente novo, com uma credencial que alcança tudo, e uma saída nova |
| **D. Segredos cifrados no repositório** | Reprodutível | O KAM-272 proíbe-o, e o repositório é público |

**Recomendação: B**, com os valores do projecto Doppler `staging`, que o `env.yaml` já declara, e a cifra em
repouso do k3s ligada. **Pergunta que vem junto (c1):** não há conta Doppler (ADR-L002 §6). A peça do LLM
pede-a, porque a chave do *screening* vive num projecto próprio (KAM-250, KAM-275). Sem conta, os outros
objectos criam-se à mão e o *screening* fica por ligar. **Este ADR não emenda o ADR-L002.**

### (d) A forma da máquina

**A regra.** 4 vCPU e 16 GB, em três sítios que o *gate* 2 compara dois a dois. A forma é de **uma** máquina:
o `env_lint` deriva-a de `vcpu` e `memoria_gb` e não sabe dizer três nós.

**O que se mediu** (CONFIRMADO, soma por *script* do *compose* de `staging`; os `mem_limit` são ESTIMATIVA do
KAM-076, e não consumo medido):

| Conjunto | Soma dos `mem_limit`, com réplicas | Soma dos `cpus` |
|---|---|---|
| Tudo, com os dois perfis | 25 190 MiB (24,6 GiB) | 23,25 |
| Sem o `staging-obs`, que não entra | 23 142 MiB (22,6 GiB) | 22,25 |
| Sem perfis | 22 118 MiB (21,6 GiB) | 21,25 |

O maior contentor é o `postgres`, com 5 120 MiB. Falta o k3s, o serviço de pagamentos e a margem do doc 09
§4.4, que é 65% da memória. Os limites de CPU são tectos e não reservas.

| Opção | Prós | Contras |
|---|---|---|
| **A. A matriz passa a dizer o que os servidores são**, quando forem entregues | Uma só verdade, verificada | Muda o doc 09 §4.4 e §6, o `ENVIRONMENTS.md` e o `env.yaml`, e o `env_lint` não sabe dizer quantos nós: diz-se o **total** dos três, com a nota |
| **B. A matriz fica em 4 vCPU e 16 GB, e este ADR regista a diferença** | Nada muda num *gate* nem no canon | A matriz diz uma máquina que não existe enquanto durar o ambiente |
| **C. Encolher a pilha até 16 GB** | Cabe na regra | Muda os `mem_limit`, que são os de `prod` de propósito (linhas 24 a 26 do *compose*); deixa de reproduzir a falta de memória que `prod` teria |

**Recomendação: B agora, A quando os servidores forem entregues** (é o critério do KAM-271). E um piso,
*proposta*: 22,6 GiB a 65% pedem 35 GiB, pelo que três nós de 8 vCPU e 16 GB (48 GB no total) chegam e
deixam margem; com um nó em baixo, os dois que restam não chegam a essa margem, e o ambiente não promete
alta disponibilidade.

### (e) A lista de saídas de `staging`

**A regra.** Uma lista, gerada para o Envoy dos dois. O comentário do *compose* de `staging` diz que os
destinos da *sandbox* entram «na allowlist, para os dois»: pôr lá o da *sandbox* avermelha o *gate* 2 (§8, M4),
pelo que as duas coisas não são compatíveis hoje.

**O que se mediu:** um ficheiro novo em `infra/egress/` para a lista de `staging` falha o `supply_chain`
(`egress-orfao`; §8, M5). A lista tem de viver fora dessa pasta, e aí **nenhum linter a lê**.

| Opção | Prós | Contras |
|---|---|---|
| **A. Ficheiro próprio, fora de `infra/egress/`, com ensaio próprio** que compara a lista com o que os serviços de `staging` declaram, nos dois sentidos | `prod` não muda; nenhum *gate* muda | O ensaio não é *gate*: corre na suite do ticket |
| **B. Alargar o `compose_prod` a uma segunda lista** | O mesmo rigor de `prod` | Muda um *gate* |
| **C. A mesma lista nos dois** | É o que o comentário diz | Abre a *sandbox* em `prod`, e o *gate* 2 recusa-o |

**Recomendação: A.** A lista própria leva só o que a onda usa: a Graph, o FQDN da *sandbox* do ProxyPay (o do
`env.yaml`, linha 51), **um** fornecedor de LLM e o Doppler. A de *media* da Meta só entra se a (i) entrar.

### (f) A separação das saídas por serviço

**A regra.** A lista do proxy é uma só. Quem não declara destinos não o deve alcançar, e isso em *compose* é
por rede. O KAM-272 pede o mesmo por política de rede e diz que a separação dentro do proxy é proposta.

| Opção | Prós | Contras |
|---|---|---|
| **A. Como hoje:** a política de rede decide quem chega ao proxy, e o proxy aplica a lista única | A mesma forma de `prod` | Um serviço com destino alcança também os dos outros |
| **B. Um ponto de escuta do proxy por serviço,** com a lista dele, e a política de rede a ligar cada serviço ao seu | Menor privilégio, e prova-se de dentro de dois Pods | `staging` deixa de ter a forma de `prod`, e o gerador do Envoy muda |
| **C. Políticas por FQDN no cluster** | Sem proxy | Pede outro componente de rede do que o do k3s (INDÍCIO) |

**Recomendação: A nesta onda,** e B como proposta para os dois ambientes ao mesmo tempo, em ticket próprio,
se o fundador a quiser.

### (g) Sem backups

**A regra.** O doc 09 §8 e o KAM-079 falam de produção. Nenhuma regra pede backups em `staging`: o desvio é
de paridade.

| Opção | Prós | Contras |
|---|---|---|
| **A. Sem backups.** A loja repõe-se por comando, e a evidência (contagens e tempos) arquiva-se fora da base | Nenhuma cópia de dados de quem testa; simples | Perder o disco do nó da base perde o *ledger* e a auditoria das campanhas |
| **B. Uma exportação manual antes de passos destrutivos** | Repõe um ensaio a meio | É uma cópia com dados de quem testa, que precisa de sítio, cifra e prazo |
| **C. pgBackRest também aqui** | Ensaia o KAM-079 | Pede o destino, que é da D1 |

**Recomendação: A**, que serve a (b): o que não se copia não falta apagar.

### (h) a (p): as que a leitura encontrou

- **(h) Destino do LLM.** A forma vai ao fundador pelo KAM-274 e não se decide aqui. Duas coisas medidas que
  mudam a pergunta: a base exige **cinco** campos e não só o `apd_ref` (`0036`, linhas 324 a 343); e o mesmo
  classificador lê também as condições de um orçamento e os textos do módulo social
  (`classificacao_de_condicoes` e `classificacao_de_conteudo`). **Recomendação:** autorizar só a
  `classificacao_de_catalogo`, que é o que faz «o LLM só vê o catálogo» ser verdade por máquina.
- **(i) Fotos.** Depois da declaração de sintética, o *pipeline* pede um destino de visão (linhas 678 a 685), e
  a visão está fora do âmbito do KAM-275. **Sem modelo de visão, a foto fica bloqueada à mesma.**
  **Recomendação:** fica de fora da primeira onda; a loja publica-se sem fotos, como a semente faz.
- **(j) LiteLLM próprio.** **Recomendação:** sim, com o fornecedor e o tecto do fundador (KAM-275).
- **(k) k3s.** Decidido. **Recomendação:** o *Compose* de `prod` continua a única forma de `prod`, e nada do que
  aqui correr conta como prova da orquestração dele.
- **(l) Borda própria.** **Recomendação:** sim. Só as rotas que os serviços servem, e a administração fora da
  Internet.
- **(m) Serviço de pagamentos só em `staging`.** **Recomendação:** sim, com as *flags* ligadas só aqui.
- **(n) Tocar na *sandbox* real.** A regra do KAM-056 fala de contrato e o KAM-278 espera por chaves.
  **Recomendação:** as chaves da *sandbox* pedidas pelo fundador bastam para `staging`, e o fundador diz se as
  condições com que as recebe o permitem.
- **(o) Acesso.** **Recomendação:** só a equipa, com contas pessoais, e ninguém de fora. A revisão externa do
  KAM-074 não usa este ambiente.
- **(p) *Deploy* por comando.** **Recomendação:** sim, por *digest* e com o *commit* registado, até o KAM-078.

## 6. As peças da compra, do *webhook* à baixa do stock

Três estados e mais nenhum. **«real»**: código do produto, ou a conta verdadeira do terceiro, já ligado no
*compose* de `staging` e sem emulação. **«por ligar»**: vai ser real, e há um ticket. **«fora do caminho»**: não
entra nesta onda, e não pode ser usado para dar um passo por feito. Uma peça emulada nunca está «real».
Nenhuma foi medida a correr em `staging`: «real» é por leitura.

| # | Peça | Estado | Porquê, ou quem a liga |
|---|---|---|---|
| 1 | O número e a app de teste da Meta | por ligar | KAM-276 |
| 2 | Entrada HTTPS do *webhook* | por ligar | KAM-271 (TLS e domínio) |
| 3 | GWY: assinatura, desduplicação e fila | por ligar | KAM-273: o bloco de `staging` não lhe dá o ambiente |
| 4 | Fila | real | Com credencial, no *compose* |
| 5 | PostgreSQL, com RLS | por ligar | KAM-273: falta o passo da base |
| 6 | Resolução do contacto (`worker-canal-entrada`) | por ligar | KAM-276: o identificador de um telemóvel real é NÃO VERIFICADO |
| 7 | AGR e turno do Vendedor, determinístico | por ligar | KAM-273: o AGR não recebe o que o arranque exige |
| 8 | Pesquisa no índice, lexical | real | `idx` e `worker-canal-ponte-idx` no *compose*; ADR-L012 |
| 9 | A loja, o canal, a credencial e o catálogo | por ligar | KAM-276 |
| 10 | *Screening* do catálogo por LLM | por ligar | KAM-274 e KAM-275 |
| 11 | LiteLLM com um modelo escolhido | por ligar | KAM-275: todos os *aliases* estão por decidir |
| 12 | Carrinho que atravessa o turno | por ligar | KAM-283 |
| 13 | Criação da encomenda (`/internal/create-order`) | real | O COM está no *compose* |
| 14 | Passagem a `aguarda_pagamento` | por ligar | KAM-277 e KAM-279 |
| 15 | Reserva do stock | por ligar | KAM-279: sem chamador |
| 16 | Criação da cobrança | por ligar | KAM-277, KAM-278 e KAM-279 |
| 17 | API da *sandbox* do ProxyPay | por ligar | KAM-278, com as chaves do fundador |
| 18 | O pagamento do cliente, que a *sandbox* simula | fora do caminho | É o facilitador que o emula: **não se paga dinheiro**, e o guião não o dá por provado. Ver a pergunta P1 |
| 19 | A referência no telemóvel | por ligar | KAM-284 |
| 20 | *Callback* na borda, com assinatura | por ligar | KAM-278 |
| 21 | G2 a G7 e o *ledger* | por ligar | KAM-278 |
| 22 | Publicador do *outbox* | real | `worker-canal-publicador` no *compose* |
| 23 | Consumidor de pagamentos do COM, e `paga` | por ligar | KAM-279; não está em *compose* nenhum |
| 24 | O `produtor` dos eventos | por ligar | KAM-282 |
| 25 | Baixa do stock | por ligar | KAM-277 e KAM-279: sem escritor |
| 26 | O aviso de paga | por ligar | KAM-284 |
| 27 | Envio pela Graph (`worker-canal-consumidor`) | por ligar | KAM-276: falta a credencial do canal |
| 28 | Proxy de saída | por ligar | KAM-272 e KAM-278, com a lista da (e) |
| 29 | Armazenamento de objectos | por ligar | KAM-273; serviços do caminho não arrancam sem ele |
| 30 | Chave do *screening* pelo Doppler | por ligar | KAM-275, com a pergunta (c1) |
| 31 | Expiração da reserva por si | por ligar | KAM-280 |
| 32 | O SMS falso do `onboarding-web` | fora do caminho | O percurso de adesão não se usa; a loja nasce por comando |
| 33 | *Embedded Signup* e KYC | fora do caminho | A linha (a) |
| 34 | O Graph falso do *compose* de `dev` | fora do caminho | Recusado fora de `dev` |
| 35 | A confirmação manual (`ManualProvider`) | fora do caminho | O pagamento é pelo ProxyPay |
| 36 | O Vendedor com LLM | fora do caminho | Segunda onda |
| 37 | Fotos e visão | fora do caminho | A linha (i), se a recomendação for aceite |
| 38 | Voz | fora do caminho | Não há fornecedor escolhido |
| 39 | Chatwoot e passagem a humano | fora do caminho | Corre na pilha, e nenhum passo da compra o usa |
| 40 | Confirmação do dono | fora do caminho | Até o KAM-277 decidir: só se publicam ofertas sem ela |
| 41 | Medusa | fora do caminho | Pendente no conjunto reduzido; o COM serve a compra sobre a `platform` |
| 42 | Factura AGT | fora do caminho | Matriz, §3: depende da D7 |
| 43 | Reembolso, entrega e recibo | fora do caminho | Fora do âmbito dos tickets da onda |

**Perguntas das peças, para o fundador:** **P1**, a linha 18: aceita que «sem simuladores» se leia com o
pagamento simulado pela *sandbox*, e que o guião do KAM-281 o diga como não provado? Recomendação: sim, é a
consequência de usar a *sandbox*. **P2**, a 39: o Chatwoot fica fora do caminho? Recomendação: sim. **P3**, a 40:
fica com o KAM-277. **P4**, a 37: segue a (i).

## 7. O LLM só vê o catálogo

Na primeira onda o LLM recebe o texto dos produtos da loja fictícia, para o *screening*, e mais nada. Mediu-se
(CONFIRMADO por leitura, na `f9c789c7`): nenhum nó do Vendedor recebe o cliente do LLM; o
`ClassificadorDeGuarda` ([`../../services/agr/src/kamba_agr/guardas/classificador.py`](../../services/agr/src/kamba_agr/guardas/classificador.py)) existe e ninguém o constrói; e
o `kamba-embed` está por decidir, pelo que a pesquisa não envia a pergunta do cliente a modelo nenhum
(ADR-L012). Autorizar só a finalidade de catálogo (linha h) é o que o segura se alguém ligar um deles.

**Pergunta futura ao fundador, que não se responde aqui:** ligar o LLM às mensagens. Muda três coisas: o texto
de quem testa passa a sair para o fornecedor (finalidade `conversa`, ADR-008); a excepção da (b) deixa de
bastar, porque há uma transferência de dados pessoais; e o verde do KAM-281 deixa de valer, porque o guião
invalida a corrida em que uma mensagem de cliente chega a um modelo.

## 8. Medições

Os comandos correram-se com `python -m <ferramenta> --root .. <alvo>`, a partir de `tools/`. Todas a 2026-12-01, sobre a árvore da `92226234` (a cabeça do PR que abriu a onda; a `f9c789c7` é o *squash* dela).
As mutações fizeram-se numa cópia fora do repositório, e o ficheiro repôs-se depois de cada uma.

| # | Mutação ou comando | Resultado |
|---|---|---|
| M0 | `compose_prod lint`, `supply_chain egress` e `env_lint lint`, sem mutação | 0 achados nos três, saída 0 |
| M1 | `dados.classe: real`, e a etiqueta, no `env.yaml` de `prod` | `real-sem-d1`, `real-sem-apd-ref` e dois `matriz-divergente`; saída 1 |
| M2 | O mesmo no de `staging` | Os mesmos quatro achados; saída 1 |
| M3 | `compute` de `staging` mudado só no `env.yaml` | `matriz-divergente`; saída 1 |
| M4 | O FQDN da *sandbox* acrescentado a `infra/egress/proxy-saida.yaml` | `allowlist-sem-dono`; saída 1 |
| M5 | Um ficheiro de saídas de `staging` em `infra/egress/` | `egress-orfao`; saída 1 |
| M6 | `segredos.cofre` de `prod` mudado | `cofre-divergente-do-projecto`; saída 1 |
| M7 | O `KAMBA_DATA_CLASS` sem omissão no *compose* de `staging` | `compose_prod lint` fica em 0; o `canario` acusa que a mutação não se aplica, com 93 de 94 casos a morder |
| M8 | `compute` de `prod` mudado só no `env.yaml` | `matriz-divergente`; saída 1 |
| M9 | `acesso.modo` de `prod` mudado só no `env.yaml` | `matriz-divergente`; saída 1 |
| M10 | Um serviço novo no *compose* de `prod` | `conjunto-servico-nao-declarado`; saída 1 |
| M11 | `pitr_dias` mudado só em `infra/backup/cobertura.yaml` | `pitr-divergente`; saída 1 |
| S | A soma dos `mem_limit` e dos `cpus` do *compose* de `staging`, com `replicas` | 25 190, 23 142 e 22 118 MiB (§5 d) |

O `compose_prod inspeccao` e o `egress-dez` pedem Docker e **não se correram** neste ticket: correm no *gate* 6.

## 9. Consequências e reversão

- **Desbloqueia** o KAM-271, o KAM-272, o KAM-274 e o KAM-276, linha a linha: cada um só executa as que
  tiverem decisão.
- **O que falta ratificar:** o estado deste ADR; as linhas do §4; as peças do §6; e as emendas que uma resposta
  pedir no doc 09 §6, no `ENVIRONMENTS.md` §5.1 ou no ADR-008, que são canon.
- **Reverte-se** desligando o ambiente: destrói-se o cluster e os volumes, e a `main` fica com manifestos e
  ficheiros de `staging` que nada em `prod` monta. Nenhuma linha deixa rasto em `prod`.
- **Caduca** quando a primeira onda fechar (KAM-281) ou quando o fundador o disser. Uma segunda onda revê a
  lista e não a herda.
