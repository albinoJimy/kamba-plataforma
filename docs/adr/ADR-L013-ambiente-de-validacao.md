# ADR-L013 — O ambiente de validação: `staging` em k3s, e a lista fechada do que se afrouxa

| Campo | Valor |
|---|---|
| Estado | **Proposto** |
| Data | 2026-12-01 |
| Ticket | KAM-270 — O ambiente de validação decidido num ADR local |
| Âmbito | Local (ver [`README.md`](README.md)): **um** ambiente de validação, em `staging`. **Não** decide a orquestração do Piloto, **não** altera a ADR-P06 e **não** cria um quarto ambiente |
| Decisores | **O fundador**: decidiu o ambiente a 2026-12-01 (§1). As linhas do §4 e as peças do §6 estão decididas na mesma data (§4.1), relatadas pela coordenação. **Este ADR está por ratificar**: só ele o passa a aceite |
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
2. **Uma linha sem prova de que `prod` a recusa não entra.** É a letra do critério do ticket, e cumpre-se
   assim: a linha está escrita para o fundador decidir, e só **entra em vigor** quando a prova existir. A
   prova que falta está dita, com o ticket que a faz.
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
| A activação do adaptador só com a suite de conformidade verde | [`../../packages/core-ts/src/pagamentos/registo.ts`](../../packages/core-ts/src/pagamentos/registo.ts), linha 286. Hoje só está verde contra o servidor falso: corre-se contra a *sandbox* antes de activar | KAM-278 |
| A saída para `ativo` da conta da loja | [`../../packages/core-ts/src/pagamentos/estados.ts`](../../packages/core-ts/src/pagamentos/estados.ts): exige uma primeira cobrança **real** conciliada, e aqui não há nenhuma. A chegada a `teste_sandbox_ok` é outra coisa, e é a linha (q) | KAM-278 |
| A base da Graph é a da Meta | [`../../services/worker-canal/src/consumidor.ts`](../../services/worker-canal/src/consumidor.ts), linha 278: fora de `dev` a variável que a troca recusa o arranque | KAM-276 |
| O endurecimento por serviço (imagem por *digest*, só de leitura, sem privilégios, limites, incluindo o de *swap* do KAM-242) | O `supply_chain` e o `compose_prod`; nos manifestos, o ensaio do KAM-272 | KAM-272 |

## 4. A lista dos afrouxamentos

Cada linha diz a regra de hoje, o que muda aqui, quem decide, quem executa e a prova. A lista tem as sete
linhas obrigatórias do ticket e as que a leitura do repositório e a revisão adversarial encontraram. **As
provas não valem todas o mesmo**, e a coluna di-lo:

- **recusa** — um *gate*, um arranque ou a base recusa o próprio desvio em `prod`, e o §8 tem a medição;
- **detecta** — um *gate* acusa a mudança feita de um só lado. Mudadas as duas superfícies, passa;
- **diff** — nenhum ficheiro que `prod` monta muda, e o `git diff` do PR mostra-o. Não é uma recusa;
- **por fazer** — o ticket que executa a linha faz a prova, com ensaio.

Só as linhas com **recusa** entram já (decisão P0). As outras ficam **em espera de prova**, e o §4.2 diz quem a
faz. O critério do `git diff` está nos blocos do KAM-270, 271, 272 (posto por este ticket), 273, 274, 275, 276, 278,
279, 280, 281 e 284. Não está no do KAM-282 nem no do KAM-283; o KAM-277 só muda documentos.

| # | Regra de hoje, e onde se impõe | O que muda aqui | Decide | Executa | Prova de recusa em `prod` | Decisão |
|---|---|---|---|---|---|---|
| **(a)** | A loja só chega a `ativo` com os seis *gates*, K1, categoria decidida e aceite ([`../../db/migrations/versions/0058_eventos_do_tenant.py`](../../db/migrations/versions/0058_eventos_do_tenant.py), `aprovacao_em_falta`). Quem os escreve sem o percurso é a semente, que só corre em `dev` ([`../../db/semente_dev.py`](../../db/semente_dev.py), linha 159) | Um comando próprio de `staging` escreve as atestações de **uma** loja fictícia | Fundador | KAM-276 | **por fazer (KAM-276):** o comando recusa `prod` e `dev` antes de abrir ligação, com um ensaio por ambiente, e com **duas** travas independentes, como a semente (linhas 159 e 168): a variável do ambiente e outra coisa que a variável não diga. A base não sabe em que ambiente está | **B** |
| **(b)** | `staging` tem dados sintéticos ([`../tecnica/09_Topologia_Operacao_Escala.md`](../tecnica/09_Topologia_Operacao_Escala.md) §6, linha 225; `dados.classe` em [`../../infra/envs/staging/env.yaml`](../../infra/envs/staging/env.yaml), linha 19) | Entram os dados pessoais de quem testa: telefone, identificador da Meta e conversa | Fundador | KAM-276, KAM-281 | **recusa**, só para a classe: `dados.classe: real` em `prod` sai do *gate* 2 com `real-sem-d1` e `real-sem-apd-ref` (§8, M1). **recusa, no arranque do AGR (KAM-274):** a marca `KAMBA_DADOS_DA_LOJA` presente em `prod`. **por fazer (KAM-276):** o comando que cria a loja recusa o mesmo | **A**, com excepção |
| **(c)** | O segredo chega por ficheiro em `tmpfs` e *lançador* em `prod` ([ADR-L002](ADR-L002-injeccao-de-segredos.md) §8), e pelo `environment:` no *compose* de `staging`. O cofre é o Doppler | O cluster não tem *compose*: o segredo entra por um objecto do cluster | Fundador | KAM-272, KAM-275 | **detecta:** `TestProdNaoRefereStaging` e `TestRecusas` ([`../../tools/k3s_staging/`](../../tools/k3s_staging/)): o *compose* de `prod` não monta nem refere um ficheiro próprio de `staging`, e o comando que cria os objectos recusa qualquer outro ambiente. O que já existia toca ao lado: o cofre fora do Doppler em `prod` sai com `cofre-divergente-do-projecto` (§8, M6), e o `compose_prod inspeccao` (*gate* 6, não corrido aqui) falha se um valor ficar no `environment:` de `prod` | **B** |
| **(d)** | `staging` é uma máquina de 4 vCPU e 16 GB (doc 09 §4.4, linha 183, e §6, linha 226; `compute.forma` na linha 29 do `env.yaml`) | Três ou mais servidores, com a pilha a somar mais do que 16 GB | Fundador | KAM-271 | **detecta:** mudar a forma de `prod` sem a matriz sai com `matriz-divergente` (§8, M8) | **B agora, A com os servidores** (em bloco) |
| **(e)** | Há **uma** lista de saídas, a de `prod`, e o *compose* de `staging` monta a mesma ([`../../infra/compose/docker-compose.staging.yml`](../../infra/compose/docker-compose.staging.yml), linhas 144 a 147) | `staging` ganha uma lista própria, com o FQDN da *sandbox* e sem o que não usa | Fundador | KAM-278, KAM-272 | **recusa:** o FQDN da *sandbox* na lista de `prod` sai do *gate* 2 com `allowlist-sem-dono` (§8, M4) | **A** (em bloco) |
| **(f)** | O proxy de saída aplica uma lista única a todos os serviços que o alcançam ([`../../tools/compose_prod/envoy.py`](../../tools/compose_prod/envoy.py)) | Nada, a não ser que o fundador queira a lista por serviço | Fundador | KAM-272 | Não precisa: é um aperto e não um afrouxamento. O Envoy de `prod` não muda | **A** (em bloco) |
| **(g)** | `prod` tem pgBackRest fora do *host*, WAL, PITR e restauro mensal (doc 09 §8, linhas 277 a 283; [`../../infra/backup/cobertura.yaml`](../../infra/backup/cobertura.yaml)) | `staging` não tem backups | Fundador | KAM-271, KAM-281 | **detecta:** mudar o PITR de `prod` de um só lado sai com `pitr-divergente` (§8, M11). Nada em `infra/backup/` muda nesta onda | **A** (em bloco) |
| **(h)** | Um destino de LLM só se autoriza com `apd_ref`, contrato, retenção zero, não-treino e janela ([`../../db/migrations/versions/0036_destinos_de_transferencia.py`](../../db/migrations/versions/0036_destinos_de_transferencia.py), linhas 324 a 343; [`../../libs/py-core/src/kamba_core/destinos/porta.py`](../../libs/py-core/src/kamba_core/destinos/porta.py)), nos três ambientes | Um destino, para `classificacao_de_catalogo` e, desde o KAM-363 (2026-12-16), para a `conversa`; mais nenhuma finalidade | Fundador (ADR-008) | KAM-274 | **recusa** (KAM-274): em `prod` a opção ou a marca presentes, com qualquer valor, recusam o arranque do AGR ([`../../libs/py-core/src/kamba_core/destinos/validacao.py`](../../libs/py-core/src/kamba_core/destinos/validacao.py); ensaio em [`../../services/agr/tests/test_arranque_validacao.py`](../../services/agr/tests/test_arranque_validacao.py)) | **Só a finalidade de catálogo** (em bloco). **A forma: A**, a linha `pendente` da loja com a opção e a marca (fundador, 2026-12-01, §5) |
| **(i)** | Fora de `prod` só entram fotos declaradas sintéticas ([`../../libs/py-core/src/kamba_core/catalogo/pipeline.py`](../../libs/py-core/src/kamba_core/catalogo/pipeline.py), linha 676) | Entrariam fotos que não são sintéticas | Fundador | a segunda onda | **por fazer:** a opção não existe. O KAM-274 não a construiu (fundador, 2026-12-01) | **Fora da primeira onda** (em bloco) |
| **(j)** | Os *aliases*, os preços e a configuração do LiteLLM são os de `prod`. O *compose* de `staging` pedia três chaves de fornecedor (linhas 1136 e 1156 a 1158 da base do ADR; uma só desde o KAM-275), e o AGR traz os *aliases* e os preços **dentro da imagem** ([`../../services/agr/Dockerfile`](../../services/agr/Dockerfile), linha 77) | Ficheiros próprios de `staging`, montados com a `KAMBA_LLM_DIR` e sem outra imagem, com um só fornecedor e só os *aliases* da onda. O preço do modelo também é próprio | Fundador (fornecedor e tecto) | KAM-275 | **diff**, e só de dois dos três ficheiros: o `llm/precos.yaml` não está no critério. **detecta (KAM-275):** `TestProdNaoMontaOLlmDeStaging` ([`../../tools/compose_prod/tests/test_llm_staging.py`](../../tools/compose_prod/tests/test_llm_staging.py)), em que o *compose* de `prod` não monta nem nomeia os três ficheiros de `llm/staging/`, com canário; e o gerador recusa um segundo fornecedor em `staging` | **Sim** (em bloco) |
| **(k)** | *Compose* no Piloto (doc 09 §3.2, linha 128), proposta | k3s de vários nós | Fundador, a 2026-12-01 | KAM-271, KAM-272 | **diff**. **detecta:** `TestProdNaoRefereStaging` ([`../../tools/k3s_staging/`](../../tools/k3s_staging/)), com um canário por ficheiro e por forma de montar | **Decidida** no que toca ao k3s, e a mais nada |
| **(l)** | A borda é a de `prod` ([`../../infra/compose/caddy/Caddyfile`](../../infra/compose/caddy/Caddyfile)), com TLS do KAM-077 e administração só por VPN (doc 09 §3.2, linha 129) | Uma borda própria, com o *callback* do facilitador e TLS do cluster; as rotas, a forma do caminho e os registos são os de `prod` (KAM-285). A administração continua fora da Internet | Fundador | KAM-271, KAM-273, KAM-278 | **diff**. **detecta:** `TestProdNaoRefereStaging` ([`../../tools/compose_prod/tests/test_staging.py`](../../tools/compose_prod/tests/test_staging.py)), em que o *compose* de `prod` não monta nem refere nenhum ficheiro de `staging`, com canário | **Sim** (em bloco) |
| **(m)** | Não há serviço de pagamentos, e as *flags* dele nascem desligadas | Um serviço só de `staging`, com as *flags* ligadas | Fundador | KAM-278 | **detecta:** um serviço novo no *compose* de `prod` fora do [`../../infra/compose/conjunto-reduzido.yaml`](../../infra/compose/conjunto-reduzido.yaml) sai com `conjunto-servico-nao-declarado` (§8, M10); o KAM-278 acrescenta o ensaio próprio | **Sim** (em bloco) |
| **(n)** | O adaptador não toca na *sandbox* real enquanto não houver contrato ([`../../packages/core-ts/src/pagamentos/proxypay/http.ts`](../../packages/core-ts/src/pagamentos/proxypay/http.ts), linhas 5 a 7); o KAM-278 tem `ext:KAM-103` nas dependências | Toca-lhe com chaves da *sandbox* | Fundador | KAM-278 | **recusa** na rede: a prova da (e) fecha a saída de `prod` | **Sim, com condição** |
| **(o)** | O acesso de excepção a um *host* de `staging` passa pela conta `breakglass` do `host-base`, com linha no `audit_log` ([`../../infra/ENVIRONMENTS.md`](../../infra/ENVIRONMENTS.md) §2.0) | Os servidores do fundador não nascem do `host-base`: o acesso é só da equipa, e o de excepção não se serve aqui, salvo as decisões de pagamento (KAM-484, escolha do fundador de 2026-12-25), que passam pelo mesmo portão, instalado à parte | Fundador | KAM-271 | **diff:** o `host-base` e o ambiente de `prod` não mudam. O `acesso.modo` de `prod` é verificado (§8, M9), mas não é esse o desvio | **Só a equipa** (em bloco) |
| **(p)** | O *deploy* de `staging` é um passo da *pipeline*, depois dos *gates*, com *build* por *digest*, assinatura, inventário e análise das imagens (doc 09 §7) | As imagens constroem-se e aplicam-se por comando, fora do CI, e por isso sem essas provas automáticas | Fundador (`.github/`) | KAM-271, KAM-272 | **diff:** o `.github/` não muda, e o *deploy* de `prod` continua do KAM-078 | **Sim** (em bloco) |
| **(q)** | A conta da loja no facilitador só chega a `teste_sandbox_ok` depois de documentos, pedido ao banco, serviços, contrato e um pagamento **real** de teste ([`../../packages/core-ts/src/pagamentos/estados.ts`](../../packages/core-ts/src/pagamentos/estados.ts), linhas 122 a 134; [`../tecnica/04_Pagamentos_Liquidacao_AntiFraude.md`](../tecnica/04_Pagamentos_Liquidacao_AntiFraude.md) §10.2) | Nasce por comando, sem contrato e sem pagamento real: é uma atestação | Fundador | KAM-278, com o KAM-276 | **por fazer (KAM-278):** o comando recusa `prod` e `dev`, com as duas travas da (a) | **A** (em bloco) |
| **(r)** | O isolamento é por redes Docker: `data` sem rota de saída, `app` só pelo proxy (doc 09 §3.2, linha 126) | Políticas de rede do cluster no lugar das redes | Fundador | KAM-272 | **recusa**, do lado de `prod`: as redes do *compose* de `prod` são conferidas pelo `compose_prod` (*gate* 2; o canário dele exercitou as 17 regras, §8, M7). **detecta:** a equivalência no cluster, `TestRedes` ([`../../tools/k3s_staging/`](../../tools/k3s_staging/)), com as quatro diferenças escritas no `caminhos_do_compose` | **Sim** (em bloco) |
| **(s)** | Um *host* nasce por OpenTofu e cloud-init ([ADR-L007](ADR-L007-ferramenta-de-iac.md)) | Os servidores entrega-os o fundador, e a instalação do k3s é um procedimento versionado, sem Ansible nem Terraform | Fundador | KAM-271 | **diff:** nada muda em `infra/envs/prod` | **Sim** (em bloco) |
| **(t)** | A saída é só pelo proxy, com a lista | O certificado público e o registo de imagens (KAM-271) são saídas do cluster e não de um serviço, e não passam pelo proxy | Fundador | KAM-271 | **diff** | **Lista fechada** (em bloco) |
| **(u)** | O armazenamento próprio é um perfil à parte, com a D6 aberta | O perfil `sto-proprio` liga-se, e o armazenamento corre no cluster | Fundador | KAM-272, KAM-273 | **diff.** A recusa de arranque em `prod` fora de Angola e sem `apd_ref` já existe ([`../../packages/core-ts/src/storage/config.ts`](../../packages/core-ts/src/storage/config.ts), linha 210) e não muda; em `staging` é só aviso | **Sim** (em bloco) |
| **(v)** | O *compose* de `staging` já difere do de `prod` sem o dizer: sem limite de *swap* por serviço, com as métricas guardadas 15 dias em vez de 31 (linha 1394) e com variáveis do `onboarding-web` opcionais | Os manifestos decidem se herdam a diferença | Fundador | KAM-272 | **recusa** para o *swap*: o `compose_prod` (KAM-242) exige-o em `prod`, com o mesmo canário | **O valor de `prod`** (em bloco) |

**Diferenças que não são afrouxamento**, porque a matriz dos ambientes já as dá a `staging`: o número de
teste da Meta, a *sandbox* do facilitador, a chave própria de LLM com *budget* baixo e o acesso da equipa
([`../../infra/ENVIRONMENTS.md`](../../infra/ENVIRONMENTS.md) §2). Os agendamentos do KAM-280 existem aqui e ainda não em `prod`:
acrescentam e não tiram.

**O que mudou do lado de `prod` depois desta tabela (2026-12-23, KAM-428).** O fundador decidiu que a produção
corre em k3s, como `staging`, e autorizou preparar o serviço de pagamentos para produção sem o ligar. Na linha (k),
o *compose* deixa de ser a forma de correr `prod` e passa a ser a descrição de onde os manifestos se geram. Na linha
(m), o `pay` está no *compose* de `prod` com o ProxyPay desligado, e o que continua a ser só de `staging` são as
*flags* ligadas: o serviço recusa arrancar com elas noutro ambiente, e o `test_pay_em_prod.py` do `compose_prod`
prende o que o ficheiro de `prod` diz. Na linha (c), os manifestos de `prod` (`infra/k3s/prod/`) levam os segredos por
um objecto do cluster, como os de `staging`: a emenda está proposta no §10 do ADR-L002. **O que não muda:** os
comandos que falam com um cluster recusam tudo o que não seja `staging`, e nada está instalado em `prod`.

O perfil `staging-obs` fica fora, como o KAM-272 e o KAM-273 pedem.

O cabeçalho do *compose* de `staging` dizia «as três diferenças face à produção, e só estas», e a linha (v) mostra
outras. O KAM-273 corrigiu-o: diz sete, e já não diz que são só essas. O KAM-275 acrescentou a oitava, o LLM de `staging`.

### 4.1 As decisões do fundador, de 2026-12-01

Relatadas pela coordenação. **«Em bloco»** quer dizer que lhe foi mostrado um resumo da lista e não cada linha, e
que aceitou as recomendadas. A 2026-12-01 confirmou, na sessão do KAM-270, que em bloco basta para as linhas
obrigatórias (d) a (g). A confirmação não ratifica este ADR.

| Linha | Decisão |
|---|---|
| P0 | **A.** Só a recusa verdadeira em `prod` faz entrar uma linha; as outras entram com o ensaio do ticket que as executa |
| (a) | **B.** A categoria é decisão dele e é `electronica`; os produtos passam pelo *screening* real. O KAM-276 passa a depender do KAM-275 |
| (b) | **A**, com (b1), (b3) na opção i e (b4). Autoriza a excepção escrita no doc 09 §6 e no `ENVIRONMENTS.md` §5.1 |
| (b2) | **Se o ambiente estiver fora de Angola, nenhuma campanha com telemóveis verdadeiros antes de parecer, com uma excepção:** o telemóvel do próprio fundador, só com os dados dele, e com os volumes destruídos no fim. Foi-lhe dito que ninguém confirmou a base legal da excepção, e escolheu-a: é **risco aceite pelo fundador, *(a confirmar por parecer)***. Qualquer outra pessoa espera pelo parecer |
| (c) | **B.** Objecto do cluster montado como ficheiro, com o *lançador* de `prod`. (c1): há conta Doppler, aberta por ele |
| (d) | **B agora, e A quando os servidores chegarem**, com o piso de três nós de 8 vCPU e 16 GB. Em bloco |
| (e) a (m), (o) a (v) | As recomendadas do §5. Em bloco |
| (n) | **Sim, se as condições com que se recebem as chaves o permitirem.** A decisão não tira o `ext:KAM-103` das dependências do KAM-278 |
| P1 | **Sim.** O pagamento simulado pela *sandbox* conta, com «pagamento real não provado» escrito no guião |
| P2 e P4 | As recomendadas: o Chatwoot e as fotos ficam fora do caminho. Em bloco |
| P3 | Decidido no KAM-277 (8A): sem confirmação do dono na primeira onda |

### 4.2 Que linha entra já, e que prova falta às outras

| Linhas | Estado | Prova devida |
|---|---|---|
| (e), (n), e o *swap* da (v) | **Entram**, com a decisão e a recusa que já existe. A (n) entra com a condição da decisão | — |
| (f) | Não é afrouxamento | — |
| (a), (q) | Em espera | O comando recusa `prod` e `dev`, com duas travas e um ensaio por ambiente: KAM-276 e KAM-278 |
| (b) | Em espera. A recusa da classe e a do arranque existem e não chegam | O comando (KAM-276) recusa a excepção em `prod`; o arranque recusa-a desde o KAM-274 |
| (h) | **Entra** com o KAM-274: a decisão, a forma A e a recusa em `prod` com ensaio; a finalidade `conversa` entra com o KAM-363 (decisão do fundador de 2026-12-16, §7) | — |
| (i) | Em espera. Não se usa nesta onda e a opção não existe | A da segunda onda, se a houver |
| (c), (k), (r), (u) e o resto da (v) | **Entram com o KAM-272**, com os dois ensaios da linha de baixo | — |
| (j), (l), (m) | Em espera do ticket de cada uma (a (l) já tem a recusa, do KAM-273) | Um ensaio em que o *compose* de `prod` não monta nem refere nenhum ficheiro de `staging`, com canário: o primeiro ticket que criar um (KAM-272, KAM-273, KAM-275 ou KAM-278), e os seguintes acrescentam os seus. E o comando que aplica os manifestos recusa qualquer ambiente que não seja `staging`: KAM-272 |
| (d), (g), (o), (p), (s), (t) | Em espera | O procedimento de instalação e o de *deploy* recusam qualquer ambiente que não seja `staging`, com ensaio: KAM-271 e KAM-272 (o do *deploy* existe, `TestRecusas`) |

Estes ensaios são critério nos blocos do KAM-271, KAM-272, KAM-275 e KAM-278 (decisão reversível da coordenação). O da
borda (linha (l)) entrou com o KAM-273, que foi o primeiro a criar um ficheiro de `staging`, e o do LLM (linha (j)) com o KAM-275. O KAM-276 já tinha a recusa por ambiente, sem as duas travas.

## 5. As linhas, uma a uma

O que se segue é o que foi ao fundador. Onde diz «recomendação», a resposta está no §4.1.

### P0 — Que prova basta

| Opção | Prós | Contras |
|---|---|---|
| **A. À letra:** só a **recusa** faz entrar uma linha. As outras esperam pelo ensaio do ticket que as executa | Nenhum desvio sem trava em `prod` | Cada ticket da onda traz um ensaio a mais, quase sempre o mesmo: o *compose* de `prod` não monta nem refere o ficheiro de `staging` |
| **B. «Detecta» e «diff» bastam** onde não há código que `prod` possa correr | Menos trabalho | Uma linha entra com uma prova que não a recusa |

**Recomendação: A.** O ensaio é pequeno e serve várias linhas.

### (a) As atestações da loja fictícia

**A regra.** A função `aprovacao_em_falta` e os seis *gates* da `0058`; o `trust_level_guardar` da
[`../../db/migrations/versions/0065_confianca_gradual.py`](../../db/migrations/versions/0065_confianca_gradual.py), que recusa um nível sem K1; e o
`screening_decision_humano_so_do_lote` da
[`../../db/migrations/versions/0080_publicacao_segura_e_teste_em_producao.py`](../../db/migrations/versions/0080_publicacao_segura_e_teste_em_producao.py), que só deixa o lote gravar uma decisão
humana. O percurso real não está disponível: o *Embedded Signup* não está montado no GWY, e o SMS é o falso.

**O que a semente de `dev` atesta** (CONFIRMADO, `db/semente_dev.py`), e que aqui teria de ser atestado:

| Atestação | Linha | O que afirma sem ter acontecido |
|---|---|---|
| Primeira versão da chave de pesquisa do contacto | 196 | Nada fictício, mas é **global**: só se regista se não houver |
| Documentos contratuais vigentes | 210 | Um documento de cada tipo. **É global**: só se insere se não houver vigente |
| Identificadores do registo de comércio | 217 | Que a loja existe no Medusa |
| Caso de adesão, com NIF e telefone | 223 | Que foram recolhidos; são octetos inventados |
| Aceite contratual | 231 | Que um signatário aceitou, com um desafio de OTP inventado |
| Verificação K1 | 248 | Que um documento de identidade foi verificado |
| Categoria permitida, origem humana | 255 | Que uma pessoa reviu a categoria |
| Canal em `ativo`, com a referência da credencial | 260 | Que houve *Embedded Signup* |
| Conta de pagamento manual em `ativo` | 273 | Que a conta passou o percurso; no ambiente seria a da linha (q) |
| Confirmador com o papel de dono | 280 | Que uma pessoa é dona da loja |
| Seis *gates* com `ok` | 287 | `meta_es`, `meta_pagamento`, `catalogo_minimo`, `consentimento`, `dpa` e `e2e` |
| O caminho do caso até `activo`, por `advance_case` | 294 | Cada evento, incluindo o OTP confirmado, com um actor de sistema |
| Nível de confiança 0 | 297 | Que o K1 ficou completo |
| Quantidade em stock, por `UPDATE` | 413 | Que alguém a contou |
| Produtos permitidos, origem humana | 438 | Que uma pessoa reviu cada produto |
| A publicação com a confirmação do dono | 444 | Que o dono confirmou |

| Opção | Prós | Contras |
|---|---|---|
| **A. O comando escreve todas, marcadas.** As mesmas que a semente, só para a loja fictícia, com o actor e a referência da evidência a dizer que vêm desta linha do ADR | O caminho de produto fica intacto; nenhuma restrição se desliga; cada atestação é encontrável pela marca; reverte-se apagando a loja | Uma base de `staging` passa a ter «revisão humana» que não houve |
| **B. A, menos a origem humana inventada.** A decisão da categoria é a resposta do fundador a esta linha, e a referência cita-a. Os produtos passam pelo *screening* real, com uma categoria **da lista permitida** (`moda`, `electronica`, `servicos`, `restauracao_formal` ou `material_construcao`) | Deixa de haver «origem humana» sem humano: o humano é o fundador, uma vez e por escrito. O modelo real é consultado | O modelo **não concede**: quem permite é a regra da categoria, e ele só sobe a restrição até `condicional` ([`../../packages/core-ts/src/screening/classificador.ts`](../../packages/core-ts/src/screening/classificador.ts)). A categoria da semente, `mercearia`, dá `condicional` sem o consultar, e não serve. Sem modelo, os produtos ficam `condicional`: o KAM-276 passa a depender do KAM-275, aresta que o backlog não tem |
| **C. Percurso real** (KYC, fila de revisão, *Embedded Signup*, *smoke*) | Nada atestado | Não existe hoje fora de `dev`: pede o *Embedded Signup* montado e um agregador de SMS. Atrasa a onda por um caminho que ela não valida |

**Recomendação: B.** Condições propostas: o comando recusa uma segunda loja; os dois registos globais só se
escrevem se não houver nenhum; a categoria é da lista permitida; e a coordenação acrescenta a aresta do
KAM-276 para o KAM-275, ou o fundador decide também os produtos por escrito até haver modelo.

### (b) Os dados pessoais de quem testa

**A regra.** Dados sintéticos em `staging` (doc 09 §6); «nunca `real`» no *compose* (linha 75); e o `env_lint`
recusa `real` sem D1 e sem `apd_ref` em qualquer ambiente (§8, M2). O domínio tem dois valores. A tensão
com um número verdadeiro já está escrita, e por resolver, em [`../../infra/ENVIRONMENTS.md`](../../infra/ENVIRONMENTS.md) §5.1. O doc 09
§5.3 (linha 214) admite `staging` em qualquer região **porque** não tem dados pessoais.

**O que se mediu** (CONFIRMADO por leitura e `git grep`, na `f9c789c7`):

- A conversa de quem testa fica em claro na base e na fila (bloco do KAM-232). O telefone e o identificador da
  Meta ficam cifrados.
- **Agendar a retenção não apaga a conversa:** na classe `conversas` só uma tabela tem purga ligada; as outras,
  incluindo a das mensagens e a das respostas, estão como pendentes em
  [`../../libs/py-core/src/kamba_core/retencao/politica.py`](../../libs/py-core/src/kamba_core/retencao/politica.py).
- O apagamento por contacto (`eraseContact`,
  [`../../packages/core-ts/src/identity/contactos.ts`](../../packages/core-ts/src/identity/contactos.ts), linha 637) trata dos identificadores e **não** do texto, **não
  tem chamador** em `services/`, e nenhum serviço consome o `privacy.erasure_requested`. O bloco do KAM-070 já o
  diz.
- O encerramento de uma loja inteira tem processo no *compose* de `staging` (`offboarding-dados`, linha 648), e o
  bloco do KAM-232 diz o que ele ainda não apaga.
- Logo, hoje, **só a destruição dos volumes apaga tudo**. O KAM-281 pede o apagamento «pelo caminho do produto»
  com o *ledger* e a auditoria a ficar: assim escrito, não é executável.
- **Nenhum processo lê o `KAMBA_DATA_CLASS`**: só os *compose*, os ensaios e os linters. Tem omissão
  `synthetic`, e o canário do `compose_prod` (*gate* 2) procura essa linha à letra no *compose* de `staging`: mudá-la lá deixa
  93 de 94 casos a morder (§8, M7).

| Opção | Prós | Contras |
|---|---|---|
| **A. `synthetic`, com uma excepção escrita para quem testa.** A loja é fictícia; os únicos dados pessoais são os de uma lista fechada de pessoas, com consentimento escrito guardado fora do repositório e apagamento no fim de cada campanha | Não mexe no *gate* 2; a excepção é pequena e tem fim | O doc 09 §6 e o `ENVIRONMENTS.md` §5.1 ficam com uma excepção, e escrevê-la lá é canon, do fundador. A base legal é *(a confirmar por parecer)* |
| **B. `real`.** | Diz a verdade sem excepção | Pede a D1 e um `apd_ref`, e o *gate* 2 recusa sem eles: não arranca nesta onda |
| **C. Um terceiro valor no domínio** | Distingue os dois casos por máquina | Muda o *gate* 2, a matriz e o canário; é regra de bloqueio |
| **D. Nenhum dado pessoal.** Sem telemóveis verdadeiros | Nenhuma questão | Deixa de validar a compra por WhatsApp, que é o objectivo |

**E o apagamento, que é uma segunda pergunta (b3):**

| Opção | Prós | Contras |
|---|---|---|
| **i. Destruir os volumes** (base, fila e armazenamento) no fim de cada campanha, depois de arquivar contagens e tempos | Apaga tudo, hoje | O *ledger* e a auditoria vão com eles: a frase do KAM-281 muda |
| **ii. Um ticket que liga a purga antes da primeira campanha** | Prova o caminho do produto, e o *ledger* fica | Trabalho de retenção, que é do fundador, e atrasa a onda |
| **iii. O encerramento da loja, mais o `eraseContact`** | Usa o que existe | Não apaga tudo, e não se pode dizer que apaga |

**Recomendação: A, com i.** Condições a confirmar pelo fundador: **(b1)** quem testa é ele e quem ele nomear, com
consentimento escrito guardado fora do repositório; **(b2)** se os servidores ficarem fora de Angola, a campanha
não corre antes de parecer, porque o ADR-008 fala de dados de produção e a leitura para `staging` é *(a confirmar
por parecer)*; **(b3)** a opção i, com o prazo de cada campanha escrito, e a coordenação a emendar o KAM-281;
**(b4)** a marca de dados fictícios do KAM-274 é uma variável **nova**, sem omissão, só de `staging`, e não o
`KAMBA_DATA_CLASS`, para não mexer no canário do *gate* 2.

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

**Recomendação: A**, com uma condição: as declarações dos serviços são partilhadas com `prod` e nomeiam três
fornecedores de LLM e a *media* da Meta, e tirá-los de lá avermelha `prod`. O ensaio compara com uma lista
fechada de excepções, cada uma com a razão. A lista própria leva só o que a onda usa: a Graph, o FQDN da *sandbox* do ProxyPay (o do
`env.yaml`, linha 51), **um** fornecedor de LLM e o Doppler. A de *media* da Meta só entra se a (i) entrar. Entrou a
2026-12-26, sem a (i) e só para os ficheiros dos clientes: ver a (i), abaixo.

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

- **(h) Destino do LLM.** A forma foi ao fundador pelo KAM-274, e a resposta está no fim deste ponto. Duas coisas medidas que
  mudaram a pergunta: a base exige **cinco** campos e não só o `apd_ref` (`0036`, linhas 324 a 343); e o mesmo
  classificador lê também as condições de um orçamento e os textos do módulo social
  (`classificacao_de_condicoes` e `classificacao_de_conteudo`). **Recomendação:** autorizar só a
  `classificacao_de_catalogo`, que é o que faz «o LLM só vê o catálogo» ser verdade por máquina (até ao KAM-363,
  que juntou a `conversa`: §7).
  **A forma, decidida pelo fundador a 2026-12-01: A.** A porta aceita a linha `pendente` da loja, sem
  `apd_ref`, só em `staging` e só com a opção `KAMBA_VALIDACAO_DESTINO_LLM` (um fornecedor) e a marca
  `KAMBA_DADOS_DA_LOJA=ficticios`. Recusadas a linha `autorizado` com referência marcada, o estado novo na base e
  não afrouxar. A linha regista o que o fornecedor confirmou sobre retenção e treino, mesmo que seja «não». A
  `v_transfer_audit` não lê a finalidade de catálogo e lista cada chamada de *screening* como violação.
- **(i) Fotos.** Depois da declaração de sintética, o *pipeline* pede um destino de visão (linhas 678 a 685), e
  a visão está fora do âmbito do KAM-275. **Sem modelo de visão, a foto fica bloqueada à mesma.**
  **Recomendação:** fica de fora da primeira onda; a loja publica-se sem fotos, como a semente faz.
  **Decidido a 2026-12-26 (KAM-384):** o fundador abriu, só em `staging`, a saída para `lookaside.fbsbx.com`, para se
  guardarem as imagens e os comprovativos que os **clientes** enviam. A linha (i) mantém-se para as fotos do catálogo.
  **Decidido a 2026-12-31 (KAM-614): «Sim, só em staging».** O `claude-haiku-5-5` da Anthropic pode ler o desenho de
  ensaio, reconhecido pelo conteúdo, e nenhuma outra imagem. A excepção da linha (h) passa a cobrir a `visao`, com uma
  linha `pendente` da loja fictícia; o comando que a escreve deixa de contar as lojas por abrir e as encerradas, que as
  medições deixam na base, e continua a recusar outra loja aberta. Produção não muda. Retira-se com `--retirar --finalidade visao`.
- **(j) LiteLLM próprio.** **Recomendação:** sim, com o fornecedor e o tecto do fundador (KAM-275).
- **(k) k3s.** Decidido. **Recomendação:** o *compose* de `prod` continua a única forma de `prod`, e nada do que
  aqui correr conta como prova da orquestração dele.
- **(l) Borda própria.** **Recomendação:** sim. Só as rotas que os serviços servem, e a administração fora da
  Internet.
- **(m) Serviço de pagamentos só em `staging`.** **Recomendação:** sim, com as *flags* ligadas só aqui.
- **(n) Tocar na *sandbox* real.** A regra do KAM-056 fala de contrato e o KAM-278 espera por chaves.
  **Recomendação:** as chaves da *sandbox* bastam para `staging`, se as condições com que o fundador as recebe o
  permitirem. A resposta dele tem de dizer o que acontece ao `ext:KAM-103` nas dependências do KAM-278.
- **(o) Acesso.** **Recomendação:** só a equipa, com contas pessoais, e ninguém de fora. A revisão externa do
  KAM-074 não usa este ambiente.
- **(p) *Deploy* por comando.** **Recomendação:** sim, por *digest* e com o *commit* registado, até o KAM-078; a
  análise das imagens corre-se à mão e fica na evidência.
- **(q) A conta no facilitador.** Três opções. **A.** O comando da loja cria-a **antes** da activação, já em
  `teste_sandbox_ok`, com a referência da credencial definitiva e o valor a entrar depois só no cofre. **B.** O
  KAM-278 cria-a com a loja já activa. **C.** Percorre-se o diagrama, com contrato e pagamento real.
  Medido: depois da activação, criar a conta ou mudar-lhe a referência grava um sinal `mudanca_de_conta` de
  severidade alta ([`../../db/migrations/versions/0067_subscricoes_de_trust.py`](../../db/migrations/versions/0067_subscricoes_de_trust.py)), e a loja de ensaio vai à escada da
  confiança. Também medido: `podeCobrar` admite `teste_sandbox_ok`, mas nada em `services/` o consulta, e a
  reconciliação do ProxyPay só percorre contas activas, pelo que nesta conta não faz nada.
  **Recomendação: A**, e o KAM-280 di-lo na linha da reconciliação.
- **(r) Políticas de rede.** **Recomendação:** sim, com **entrada** e saída negadas por omissão; o KAM-272 só pede a
  saída, e as redes Docker fecham as duas.
- **(s) Servidores sem OpenTofu.** **Recomendação:** sim, só para este ambiente. O ADR-L007 não se emenda.
- **(t) Saídas do cluster.** **Recomendação:** uma lista fechada, com o certificado e o registo, fora do alcance dos
  serviços.
- **(u) Armazenamento no cluster.** **Recomendação:** sim, a dizer por escrito que não decide a D6.
- **(v) Diferenças já existentes.** **Recomendação:** os manifestos tomam o valor de `prod`, e as variáveis opcionais
  ficam obrigatórias se o serviço estiver no caminho.

## 6. As peças da compra, do *webhook* à baixa do stock

Três estados e mais nenhum. **«real»**: código do produto, ou a conta verdadeira do terceiro, sem emulação e **já a
correr neste ambiente**. **«por ligar»**: vai ser real, e há um ticket. **«fora do caminho»**: não entra nesta onda. Uma
peça emulada nunca está «real». **Hoje nenhuma está «real»**: o cluster não existe, e todas as do caminho esperam
pelo menos pelo KAM-272. O executor de cada ticket muda aqui o estado da peça dele, com a medição.

| # | Peça | Estado | Porquê, ou quem a liga |
|---|---|---|---|
| 1 | O número e a app de teste da Meta | por ligar | KAM-276 |
| 2 | Entrada HTTPS do *webhook* | por ligar | KAM-271 (TLS e domínio) |
| 3 | GWY: assinatura, desduplicação e fila | por ligar | KAM-272: com o KAM-273, arranca e responde pela borda no *compose* de `staging` ([`../evidencia/KAM-273.md`](../evidencia/KAM-273.md) §3) |
| 4 | Fila | por ligar | KAM-272; já tem credencial no *compose* |
| 5 | PostgreSQL, com RLS | por ligar | KAM-272: o passo da base está escrito e medido no *compose* (KAM-273) |
| 6 | Resolução do contacto (`worker-canal-entrada`) | por ligar | KAM-276: o identificador de um telemóvel real é NÃO VERIFICADO |
| 7 | AGR e turno do Vendedor, determinístico | por ligar | KAM-272: com o KAM-273, arranca no *compose* de `staging`; o turno não se mediu lá |
| 8 | Pesquisa no índice, lexical | por ligar | KAM-272 e o passo da base (KAM-273); `idx` e `worker-canal-ponte-idx` estão no *compose*; ADR-L012 |
| 9 | A loja, o canal, a credencial e o catálogo | por ligar | KAM-276 |
| 10 | *Screening* do catálogo por LLM | por ligar | KAM-274 e KAM-275 |
| 11 | LiteLLM com um modelo escolhido | por ligar | KAM-275: o modelo (Anthropic `claude-haiku-5-5`) e o tecto (5 USD por mês) decididos pelo fundador a 2026-12-02, os ficheiros de `staging` e a chave única existem; falta a chave real e a primeira chamada |
| 12 | Carrinho que atravessa o turno | por ligar | KAM-272; o código entrou com o KAM-283 (`80d5dde9`) |
| 13 | Criação da encomenda (`/internal/create-order`) | por ligar | KAM-272 e o passo da base (KAM-273); o COM está no *compose* |
| 14 | Passagem a `aguarda_pagamento` | por ligar | KAM-277 e KAM-279 |
| 15 | Reserva do stock | por ligar | KAM-279: sem chamador |
| 16 | Criação da cobrança | por ligar | KAM-277, KAM-278 e KAM-279 |
| 17 | API da *sandbox* do ProxyPay, conta real de teste do terceiro | por ligar | KAM-278, com as chaves do fundador |
| 18 | O pagamento que a *sandbox* aceita | por ligar, com ressalva | KAM-278. É a *sandbox* que o simula, e por decisão do fundador (P1) conta: **não se paga dinheiro**, e o guião escreve «pagamento real não provado» |
| 19 | A referência no telemóvel | por ligar | KAM-284 |
| 20 | *Callback* na borda, com assinatura | por ligar | KAM-278 |
| 21 | G2 a G7 e o *ledger* | por ligar | KAM-278 |
| 22 | Publicador do *outbox* | por ligar | KAM-272 e o passo da base (KAM-273); está no *compose* |
| 23 | Consumidor de pagamentos do COM, e `paga` | por ligar | KAM-279; não está em *compose* nenhum |
| 24 | O `produtor` dos eventos | por ligar | KAM-272 e KAM-279; o código entrou com o KAM-282 (`b6f75876`) |
| 25 | Baixa do stock | por ligar | KAM-277 e KAM-279: sem escritor |
| 26 | O aviso de paga | por ligar | KAM-284 |
| 27 | Envio pela Graph (`worker-canal-consumidor`) | por ligar | KAM-276: falta a credencial do canal |
| 28 | Proxy de saída | por ligar | KAM-278 e KAM-275: a lista da (e) existe ([`../../infra/k3s/staging/saidas.yaml`](../../infra/k3s/staging/saidas.yaml), KAM-272), com a Graph, o Doppler e, desde o KAM-275, o fornecedor do LLM; falta-lhe a *sandbox* |
| 29 | Armazenamento de objectos | por ligar | KAM-272: com o KAM-273, o perfil `sto-proprio` corre no *compose* e o *bucket* cria-se |
| 30 | Chave do *screening* pelo Doppler | por ligar | KAM-275, com a conta da (c1) |
| 31 | Expiração da reserva por si | fora do caminho | Adiada pelo fundador a 2026-12-01 para fora da primeira onda: KAM-289, antes de `prod`. O prazo da confirmação do dono fica no KAM-280 |
| 32 | O SMS falso do `onboarding-web` | fora do caminho | O percurso de adesão não se usa; a loja nasce por comando |
| 33 | *Embedded Signup* e KYC | fora do caminho | A linha (a) |
| 34 | O Graph falso do *compose* de `dev` | fora do caminho | Recusado fora de `dev` |
| 35 | A confirmação manual (`ManualProvider`) | fora do caminho | O pagamento é pelo ProxyPay |
| 36 | O Vendedor com LLM | fora do caminho | Segunda onda |
| 37 | Fotos e visão | fora do caminho | Decisão (i) e P4 |
| 38 | Voz | fora do caminho | Não há fornecedor escolhido |
| 39 | Chatwoot e passagem a humano | fora do caminho | Decisão P2: corre na pilha, e nenhum passo da compra o usa |
| 40 | Confirmação do dono | fora do caminho | Decisão do KAM-277 (8A): só se publicam ofertas sem ela |
| 41 | Medusa | fora do caminho | Pendente no conjunto reduzido; o COM serve a compra sobre a `platform` |
| 42 | Factura AGT | fora do caminho | Matriz, §3: depende da D7 |
| 43 | Reembolso, entrega e recibo | fora do caminho | Fora do âmbito dos tickets da onda |
| 44 | `worker-canal-agr-shim`, da fila ao AGR | por ligar | KAM-272; está no *compose* |
| 45 | `worker-canal-ponte-agr`, dos eventos ao AGR | por ligar | KAM-272; é a base do KAM-284 |
| 46 | As subscrições de eventos | por ligar | KAM-279 e KAM-284, por configuração de implantação |
| 47 | As chaves de identidade e a versão da chave de pesquisa | por ligar | KAM-276, com a linha (c) |

**As perguntas das peças, respondidas no §4.1:** **P1**, a 18: aceita que «sem simuladores» se leia com o
pagamento simulado pela própria *sandbox*, sem que isso torne a corrida inválida no KAM-281, e com o guião a
dizê-lo como não provado? Recomendação: sim; sem isto nenhuma corrida pode dar verde. **P2**, a 39: o Chatwoot fica fora do caminho? Recomendação: sim. **P3**, a 40:
fica com o KAM-277. **P4**, a 37: segue a (i).

## 7. O LLM só vê o catálogo (até ao KAM-363)

Na primeira onda o LLM recebe o texto dos produtos da loja fictícia, para o *screening*, e mais nada. Mediu-se
(CONFIRMADO por leitura, na `f9c789c7`): nenhum nó do Vendedor recebe o cliente do LLM; o
`ClassificadorDeGuarda` ([`../../services/agr/src/kamba_agr/guardas/classificador.py`](../../services/agr/src/kamba_agr/guardas/classificador.py)) existe e ninguém o constrói; e
o `kamba-embed` está por decidir, pelo que a pesquisa não envia a pergunta do cliente a modelo nenhum
(ADR-L012). Autorizar só a finalidade de catálogo (linha h) era o que o segurava se alguém ligasse um deles; o KAM-359 ligou-os,
e o KAM-363 juntou a `conversa` (abaixo).

**Pergunta futura ao fundador, que não se responde aqui:** ligar o LLM às mensagens. Muda três coisas: o texto
de quem testa passa a sair para o fornecedor (finalidade `conversa`, ADR-008); a excepção da (b) deixa de
bastar, porque há uma transferência de dados pessoais; e o verde do KAM-281 deixa de valer, porque o guião
invalida a corrida em que uma mensagem de cliente chega a um modelo.

**Respondida a 2026-12-16 (KAM-363): «Autorizar destino conversa».** Com os classificadores do Vendedor ligados
(KAM-359), a guarda e o `classify` chamam o `kamba-router`, cuja finalidade é a `conversa`. A excepção da linha (h)
passa a cobri-la, pela mesma forma A: uma linha `pendente` da loja fictícia, sem `apd_ref`, escrita pelo
`linha_de_validacao --finalidade conversa`, e só em `staging` com a marca. Os três efeitos acima ficam decididos com
ela: o texto de quem testa sai minimizado (KAM-112) para o fornecedor; a base legal da excepção (b) para o número
real de quem testa fica (a confirmar por parecer); e o verde do KAM-281 lê-se sabendo que as mensagens chegam a um
modelo. Retira-se com `--retirar --finalidade conversa`.

**Limites que a decisão herda** (revisão do KAM-363): a finalidade `conversa` serve também o papel `chat`, que
hoje nenhum código do AGR chama; a porta aceita qualquer linha `pendente` sem `apd_ref` da loja, e não só a
que o comando escreveu (era assim para o catálogo); e cada chamada do `router` em `staging` aparece na
`v_transfer_audit` como a do *screening* aparece, o que quem ler o KAM-281 tem de saber.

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
  tiverem decisão **e** prova (§4.2).
- **O que falta ratificar:** o estado deste ADR. As linhas e as peças estão decididas; as (d) a (v), menos a
  (k) e a (n), em bloco, e o fundador confirmou que basta para as obrigatórias, (d) a (g). O parecer sobre a base legal da excepção (b2) não existe. O ADR-008 não se emenda.
- **Reverte-se** desligando o ambiente: destrói-se o cluster e os volumes, e a `main` fica com manifestos e
  ficheiros de `staging` que nada em `prod` monta. Nenhuma linha deixa rasto em `prod`.
- ***Proposta:* caduca** quando a primeira onda fechar (KAM-281) ou quando o fundador o disser. Uma segunda onda revê a
  lista e não a herda.
