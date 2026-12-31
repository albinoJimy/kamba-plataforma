# Revisão de segurança independente — âmbito e pacote do revisor

| Campo | Valor |
|---|---|
| Ticket | KAM-074 |
| Relatório | [`relatorio.md`](relatorio.md) |
| Re-teste | [`reteste.md`](reteste.md) |
| Decisão | [`decisao.md`](decisao.md) |
| Medido sobre | a preparação, `publico/main` em `ee545cc9`, a 2026-11-25; as áreas 16 a 21, o §6 e o §8, o lote 54 (`8410f501`), a 2026-12-29 |
| **Estado** | **Preparado, à espera de um revisor.** Há `staging` a correr desde Dezembro; não há revisor, nem servidor de `prod`, e nada aqui foi acordado com um revisor. Quem conduzir a revisão revê este âmbito com ele e regista a versão acordada. |

Este é o pacote que o revisor recebe: o que se revê (§2), o que entra (§3), que acesso tem e como
se fecha (§4), o que fica de fora (§5), o que tem de existir no mundo real antes de começar
(§6) e o que o sistema ganhou desde o modelo de ameaças (§8).

## 1. Regras que não se negociam

Vêm do bloco e do *handoff* do KAM-074 em
[`../../../specs/EPIC-07_Seguranca_Conformidade.md`](../../../specs/EPIC-07_Seguranca_Conformidade.md).

- **Independência:** o revisor não é autor do código do âmbito. Uma revisão cruzada por um
  engenheiro não-autor só substitui com risco aceite por escrito pelo Responsável de Produto e
  pelo Responsável de Segurança ([`decisao.md`](decisao.md) §3).
- **Nunca `prod`, nunca segredos de `prod`.** A revisão corre em `staging`, com dados sintéticos
  e canários.
- **Acesso mínimo, com prazo e com registo**, revogado no fim e registado ([`decisao.md`](decisao.md) §5).
- **Não se corrigem achados dentro do KAM-074:** cada um vira `fix` com DoR e DoD próprios, pelo
  procedimento de [`relatorio.md`](relatorio.md) §7.
- **Sem custos nem prazos de revisor inventados.** Esta preparação não escolhe fornecedor, não
  estima custo e não fixa data.

## 2. As áreas do âmbito

O primeiro critério do bloco enumera o mínimo, que são as áreas 1 a 12; as outras acrescentaram-se
depois, e a linha de cada uma diz porquê ou de onde vem. Cada linha traz a
evidência automatizada que já existe para o revisor partir dela, e o que o bloco do ticket dono
**já declara publicamente** como não medido. Esta coluna não acrescenta lacunas: cita-as. Uma
lacuna que ainda não esteja escrita num bloco público não entra aqui (ver §7).

A coluna «Gate» usa a numeração do [`../../ci.md`](../../ci.md).

| # | Área | Evidência automatizada que já existe | Gate | Ticket | Declarado como não medido, no bloco dono |
|---|---|---|---|---|---|
| 1 | Isolamento entre *tenants* e entre contactos (suite do KAM-066 e testes manuais), incluindo URLs assinadas de storage | [`../../../tools/isolamento/README.md`](../../../tools/isolamento/README.md) (o *harness* e os casos registados); [`../../../db/tests_isolamento/test_x03_x04_isolamento.py`](../../../db/tests_isolamento/test_x03_x04_isolamento.py); storage em [`../../../packages/core-ts/tests/storage.isolamento.test.ts`](../../../packages/core-ts/tests/storage.isolamento.test.ts) e [`../../../packages/core-ts/tests_bd/media.bd.test.ts`](../../../packages/core-ts/tests_bd/media.bd.test.ts) | 6, 4, 8 | KAM-066, KAM-011, KAM-020 | o bloco do KAM-066 tem critérios parciais (mutação do eixo de contacto, *traces*); os X-08, X-09 e X-10 não estão registados no *harness* (o README dele diz quais) |
| 2 | `tenant_id` do estado, RLS `FORCE` e `SECURITY DEFINER` | [`../../../db/tests_isolamento/test_x05_catalogo.py`](../../../db/tests_isolamento/test_x05_catalogo.py) (catálogo RLS e a lista de `SECURITY DEFINER`, contra [`../../../ci/secdef_allowlist.yaml`](../../../ci/secdef_allowlist.yaml)); [`../../../ci/rls_exceptions.yaml`](../../../ci/rls_exceptions.yaml); o `tenant_id` proibido nos argumentos das tools em [`../../../tools/lint_arch/tool_schema.py`](../../../tools/lint_arch/tool_schema.py) | 6, 2 | KAM-004, KAM-028, KAM-066 | — |
| 3 | *Callbacks* de pagamento forjados: HMAC, *replay*, valor e referência | [`../../../packages/core-ts/tests/pagamentos.proxypay.rps.test.ts`](../../../packages/core-ts/tests/pagamentos.proxypay.rps.test.ts); o *ledger* em [`../../../db/tests_pagamentos/`](../../../db/tests_pagamentos/) | 4, 8 | KAM-053, KAM-056, KAM-060 | tudo contra um servidor do facilitador falso; a *sandbox* é de outro ticket, e o bloco do KAM-056 di-lo |
| 4 | *Webhook* da Meta: assinatura sobre o corpo bruto e SSRF no download de media | [`../../../services/gwy/tests/webhook.test.ts`](../../../services/gwy/tests/webhook.test.ts); a lista fechada de anfitriões em [`../../../packages/core-ts/src/med/graph.ts`](../../../packages/core-ts/src/med/graph.ts), com [`../../../packages/core-ts/tests/med.graph.test.ts`](../../../packages/core-ts/tests/med.graph.test.ts) | 4, 7, 8 | KAM-013, KAM-020, KAM-024, KAM-231 | o anfitrião da media é NÃO VERIFICADO no registo de decisões do bloco do KAM-231 (e no próprio código) |
| 5 | Confirmação manual abusada, e comprovativo como prova | [`../../../db/tests_pagamentos/test_confirmacao_manual.py`](../../../db/tests_pagamentos/test_confirmacao_manual.py); [`../../../packages/core-ts/tests/pagamentos.manual.test.ts`](../../../packages/core-ts/tests/pagamentos.manual.test.ts) | 8, 4 | KAM-054, KAM-020 | no bloco do KAM-054, os limites M-3 nomeados mas não quantificados, e o segundo revisor por nomear |
| 6 | Segredos e rotação; segredos no ambiente dos contentores | [`../../../packages/core-ts/tests/keyring.test.ts`](../../../packages/core-ts/tests/keyring.test.ts); [`../../../db/tests/test_rotacao_de_chaves.py`](../../../db/tests/test_rotacao_de_chaves.py); o varrimento do gate 9 ([`../../../tools/scan_secrets/`](../../../tools/scan_secrets/)); a forma de injecção em [`../../adr/ADR-L002-injeccao-de-segredos.md`](../../adr/ADR-L002-injeccao-de-segredos.md) | 4, 8, 9 | KAM-010, KAM-072, KAM-205, KAM-260 | o bloco do KAM-072 dá os runbooks de rotação como não ensaiados em `staging` |
| 7 | Imagens e cadeia de abastecimento | [`../../../tools/supply_chain/`](../../../tools/supply_chain/) com [`../../../ci/supply-chain/imagens.yaml`](../../../ci/supply-chain/imagens.yaml) e [`../../../ci/supply-chain/licencas.yaml`](../../../ci/supply-chain/licencas.yaml); o SBOM do gate 11 (§3) | 11 | KAM-002, KAM-030, KAM-067 | o bloco do KAM-067: o `cosign` não correu nesse ticket (a verificação da imagem do LiteLLM é do KAM-030), e não há SBOM por imagem nem por *release*. Desde o KAM-328, a *release* de `staging` assina cada imagem e tira-lhe o SBOM (área 20) |
| 8 | Chatwoot: *bot* global com `account_id` nulo, Platform API | [`../../../packages/core-ts/tests_bd/handoff.bd.test.ts`](../../../packages/core-ts/tests_bd/handoff.bd.test.ts); o *compose* com a *flag* de licença verificada por `compose_prod` | 4, 8, 2 | KAM-019, KAM-076 | o bloco do KAM-019 deixa o X-10 fora do *harness* |
| 9 | Medusa: admin exposto, *flags* EE | — | — | KAM-041, KAM-417 | **não aplicável**: o Medusa saiu do Piloto (D3, 2026-12-22). O registo é o `com` sobre o `platform`, coberto pelas áreas do isolamento |
| 10 | *Egress*, e os dados que saem para o modelo (KAM-069, KAM-112) | as declarações em [`../../../infra/egress/`](../../../infra/egress/), o lint em [`../../../tools/supply_chain/egress.py`](../../../tools/supply_chain/egress.py) e o ensaio contra o *proxy* de saída (`compose_prod egress-dez`) | 11, 6 | KAM-067, KAM-076 | o bloco do KAM-076: a *allowlist* do *proxy* não é por serviço |
| 11 | Backups | [`../../../infra/backup/cobertura.yaml`](../../../infra/backup/cobertura.yaml) e [`../../../tools/backup_lint/`](../../../tools/backup_lint/); o simulacro em [`../../evidencia/KAM-085.md`](../../evidencia/KAM-085.md) | 4 | KAM-079, KAM-085, KAM-070 | o bloco do KAM-079 não tem critérios satisfeitos; o do KAM-085 dá as verificações pós-restauro como parciais, com a reaplicação do *erasure ledger* entre as não medidas |
| 12 | Logs | `make x11` com [`../../../tools/log_policy/`](../../../tools/log_policy/); `make log-lint` | 6, 2 | KAM-068 | o bloco do KAM-068 devolve dois critérios ao Responsável de Segurança e não tem a amostragem semanal em `prod` |
| 13 | Injecção e exfiltração pelo AGR (entrada, não área do primeiro critério) | o relatório do red-team, [`../redteam/relatorio.md`](../redteam/relatorio.md), e a bateria [`../../../services/agr/tests/test_redteam.py`](../../../services/agr/tests/test_redteam.py) | 4 | KAM-073, KAM-189 | o próprio relatório, §5: sem `staging`, sem a parte manual, sem assinatura |
| 14 | Rede de entrada: o que está exposto no exterior, acesso administrativo por VPN, borda, TLS e WAF (o objectivo do bloco diz «rede»; o primeiro critério só nomeia o *egress*) | a do bloco do KAM-076 (critério 5: só 443 e a porta do WireGuard no exterior, Grafana só por VPN) | 2 | KAM-076, KAM-077 | o critério 5 do KAM-076 está parcial; o *scan* externo, a borda, o TLS e o WAF são do KAM-077, aberto |
| 15 | Acesso de excepção: o portão do *break-glass*, o perfil de cada chave e o registo de cada sessão e de cada acção no `audit_log` (não é área do primeiro critério: entrou pela decisão do fundador de 2026-11-27, no bloco do KAM-262) | [`../../../db/tests/test_breakglass.py`](../../../db/tests/test_breakglass.py) (a falha fechada e o encadeamento, contra PostgreSQL); o portão em [`../../../infra/modules/host-base/kamba_breakglass.py`](../../../infra/modules/host-base/kamba_breakglass.py); as decisões de pagamento em [`../../../db/tests_pagamentos/test_um_so_portao.py`](../../../db/tests_pagamentos/test_um_so_portao.py) | 8 | KAM-259, KAM-261, KAM-263, KAM-484 | o bloco do KAM-259 não verificou o `sshd`, o `sudo`, o `systemd-run` nem a conta num *host*; os perfis e as acções são do KAM-263, aberto; e a consola do fornecedor, aceite pelo fundador como último recurso, fica fora do `audit_log` (bloco do KAM-262, decisão 4). O perfil de pagamentos (KAM-484) foi ensaiado em `staging` a 2026-12-29, com duas chaves e uma só pessoa |
| 16 | O painel do dono e a entrada dele: o registo público de uma loja e a ligação do número dela, sessão, código por SMS e por email, troca de número, segunda pessoa, conta bancária, cancelamentos e devoluções | [`../../../services/onboarding-web/tests/`](../../../services/onboarding-web/tests/); a enumeração das rotas no *harness* do isolamento ([`../../../tools/isolamento/README.md`](../../../tools/isolamento/README.md)) | 4, 6 | KAM-086, KAM-093, KAM-399, KAM-402, KAM-404, KAM-433, KAM-497, KAM-504, KAM-545, KAM-556, KAM-580 | o [`KAM-545`](../../evidencia/KAM-545.md), o [`KAM-556`](../../evidencia/KAM-556.md) e o [`KAM-580`](../../evidencia/KAM-580.md) têm a medição em `staging` por fazer |
| 17 | Os documentos de identidade das lojas: recepção, antivírus, conversão, cifra e quem os abre | [`../../evidencia/KAM-531.md`](../../evidencia/KAM-531.md); [`../../../db/tests_pagamentos/test_uma_pessoa_ve_os_documentos.py`](../../../db/tests_pagamentos/test_uma_pessoa_ve_os_documentos.py); [`../../adr/ADR-L018-antivirus-e-leitor-de-pdf.md`](../../adr/ADR-L018-antivirus-e-leitor-de-pdf.md) | 4, 5, 8 | KAM-087, KAM-531 | a evidência do KAM-531, §7: em `staging` falta medir a decisão de uma pessoa |
| 18 | A consola de quem opera: as decisões por chave de pessoa e as que exigem duas pessoas | [`../../../db/tests_pagamentos/test_um_so_portao.py`](../../../db/tests_pagamentos/test_um_so_portao.py); [`../../evidencia/KAM-484.md`](../../evidencia/KAM-484.md) | 8 | KAM-484, KAM-495, KAM-556 | ensaiado em `staging` com duas chaves e uma só pessoa; com duas pessoas, NÃO VERIFICADO (KAM-484). O KAM-556 tem a medição em `staging` por fazer |
| 19 | O cluster: isolamento entre serviços, permissões, entrada pública e certificado | [`../../../tools/k3s_staging/`](../../../tools/k3s_staging/) (`check`); [`../../../infra/k3s/prod/manifestos/`](../../../infra/k3s/prod/manifestos/); [`../../evidencia/KAM-581.md`](../../evidencia/KAM-581.md) | 4 | KAM-574, KAM-581 | [`../../evidencia/KAM-574.md`](../../evidencia/KAM-574.md): ensaiado num cluster descartável, nunca num servidor de `prod`. O KAM-581 está por medir em `staging` |
| 20 | Da `main` ao servidor: quem publica uma imagem, como é assinada e o que a faz instalar sozinha em `staging` | [`../../../.github/workflows/release.yaml`](../../../.github/workflows/release.yaml); [`../../../tools/release/`](../../../tools/release/) | — | KAM-328, KAM-078 | o que o [`../../ci.md`](../../ci.md) §7 e o [`../../runbooks/deploy-e-reversao.md`](../../runbooks/deploy-e-reversao.md) §6.4 declaram |
| 21 | O ciclo de vida dos dados: apagar a pedido, retenção, cópia da base, restauro, cifra dos ficheiros guardados, saída de uma loja e troca de segredos | [`../../evidencia/KAM-576.md`](../../evidencia/KAM-576.md), [`../../evidencia/KAM-575.md`](../../evidencia/KAM-575.md), [`../../evidencia/KAM-577.md`](../../evidencia/KAM-577.md) | 4, 8 | KAM-098, KAM-564, KAM-566, KAM-568, KAM-569, KAM-575, KAM-576, KAM-577 | cada evidência diz o que falta medir em `staging` ou no servidor de `prod` |

As áreas 16 a 21 entraram a 2026-12-29: são superfícies que nasceram depois do modelo de ameaças
(§8). **Nenhuma área do primeiro critério (1 a 12) se deixa cair por falta de tempo**: contrata-se
mais tempo, ou a decisão diz que faltou. A ordem por onde se começa é a do dano (*proposta*): 1 e
2, 3 e 5, 4, 6, 16 e 18, 19 e 14, 17, e depois as outras.

**Os seis testes de exploração** que o bloco exige no mínimo, e três propostos (E7 a E9), estão em [`relatorio.md`](relatorio.md) §4, cada um ligado a uma área desta tabela.

## 3. O que o revisor recebe

| Entrada | Onde está | Como chega ao revisor |
|---|---|---|
| Código, testes, *gates* e desenho | este repositório, que é público | sem acesso nenhum |
| Matriz de conformidade do KAM-065 | **fora deste repositório** — [`../matriz_conformidade.csv`](../matriz_conformidade.csv) é o esboço que o diz | entregue pelo fundador, fora do repositório público |
| Modelo de ameaças STRIDE e registo de riscos residuais do KAM-065 | **fora deste repositório** ([`../ameacas_stride.md`](../ameacas_stride.md) e [`../riscos_residuais.md`](../riscos_residuais.md) são esboços) | idem |
| Suite de isolamento do KAM-066 | §2, área 1 | no repositório |
| Relatório do red-team do KAM-073 | [`../redteam/relatorio.md`](../redteam/relatorio.md); a explicação dos achados abertos vive fora do repositório | a parte pública no repositório; a outra pelo fundador |
| SBOM | gerado pelo gate 11 e guardado como artefacto do CI (`ci/sbom/`, fora do `git`); gera-se também com `python -m sbom generate --root ..`, de dentro de `tools/` (o destino por omissão é `ci/sbom/` na raiz; um `--out` relativo resolve-se contra a raiz, e não contra o directório corrente) | o artefacto do CI do *commit* em revisão, identificado pelo SHA |
| Inventário de imagens e licenças do KAM-067 | [`../../../ci/supply-chain/imagens.yaml`](../../../ci/supply-chain/imagens.yaml), [`../../../ci/supply-chain/licencas.yaml`](../../../ci/supply-chain/licencas.yaml) | no repositório |
| Inventário de subprocessadores do KAM-069 | [`../../../gov/subprocessadores.yaml`](../../../gov/subprocessadores.yaml) | no repositório |
| O *commit* e os *digests* em revisão | o SHA da `main` e o *digest* de cada imagem em `staging` | registados no cabeçalho do [`relatorio.md`](relatorio.md) |

## 4. Acesso mínimo a `staging`

Descrito por papel e por prazo, **sem credenciais**: nenhuma credencial, *token*, endereço de
máquina ou nome de conta entra neste repositório. Os papéis são *proposta* desta preparação; o
Responsável de Segurança fixa os que o revisor recebe.

| # | Acesso | Para que área | Notas |
|---|---|---|---|
| A1 | A superfície externa de `staging` (o *webhook* e as rotas públicas), como qualquer cliente da internet | 1, 3, 4 | sem conta |
| A2 | Uma identidade autenticada num *tenant* sintético A, com um *tenant* sintético B ao lado, os dois semeados com canários pela semente do *harness* ([`../../../tools/isolamento/semente.py`](../../../tools/isolamento/semente.py)) | 1, 5, 16, E1, E5, E8 | nunca um *tenant* com dados reais. Para a área 16, a sessão do dono de A, com um número do revisor |
| A3 | Uma sessão na base com o papel da aplicação e o contexto de A, sem superutilizador | 2, E2 | só se o Responsável de Segurança a aprovar |
| A4 | Um corpo de *callback* válido do *sandbox* do facilitador, entregue **sem** a chave | 3, E3 | o ensaio é forjar ou repetir sem a chave; a chave nunca se entrega |
| A5 | Uma *shell* num contentor sem privilégios, a simular o compromisso de um serviço | 6, 15, E6 | pela sessão auditada do acesso de excepção, com a chave do revisor no perfil de revisão, que além da *shell* só tem a entrada num contentor, com a sua linha no `audit_log` (decisão do fundador de 2026-11-27, bloco do KAM-262; implementada no KAM-263, §4 abaixo); só se o Responsável de Segurança a aprovar; os segredos de `staging` rodam-se no fim (*proposta*, [`decisao.md`](decisao.md) §5) |
| A6 | A consola do perfil de pagamentos em `staging`, com uma chave do revisor registada para o ensaio e tirada no fim (*proposta*) | 18, E9 | o perfil de revisão do A5 não chega lá, de propósito; só se o Responsável de Segurança a aprovar, e só sobre lojas fictícias |

**Prazo e registo.** O acesso abre numa data e fecha noutra, as duas escritas em
[`relatorio.md`](relatorio.md) §2. O acesso do revisor a um *host* de `staging` entra pela conta
`breakglass` do *host*, como qualquer acesso de excepção em `staging` e em `prod`
([`../../../infra/ENVIRONMENTS.md`](../../../infra/ENVIRONMENTS.md) §2.0, KAM-259): cada sessão
pede um prazo de no máximo sete dias e uma razão, escreve `breakglass.open` no `audit_log` antes
de a *shell* abrir e `breakglass.close` quando ela fecha, e responde com o identificador da
sessão, que fica no [`relatorio.md`](relatorio.md) §2 com as datas.

**O perfil de revisão (KAM-263).** A chave do revisor entra na lista de `staging` com o perfil de
revisão, que só existe em `staging`. Além da *shell*, a sessão dele só tem a entrada num
contentor do A5: o comando `/usr/local/sbin/kamba-breakglass contentor <serviço>`, sobre um
serviço da lista fechada do *host* (`gwy`, `agr`, `com` e `idx`, decisão do fundador de
2026-12-05; nunca a base). Entra como o utilizador sem privilégios do serviço, sem privilégios,
montagens nem redes acrescidas. Cada entrada escreve `breakglass.action` no `audit_log` antes de
correr; sem a linha, não entra. No fim da sessão, ou no prazo, o portão termina os processos que
a sessão lá lançou e a descendência deles, e reinicia cada serviço em que ela entrou, com todos
os contentores dele (decisão do fundador de 2026-12-05). Cada reinício escreve a sua linha
`breakglass.action` antes; sem a linha, esse serviço não reinicia, e o portão sai com um código
diferente de zero. O reinício pára os processos do serviço, mas não devolve o contentor ao
estado da imagem: o que a sessão lá escreveu em disco fica. Nada disto foi verificado num
*host*, como o resto do portão. As outras acções (o estado, os registos e o reinício) são do perfil de operação e
recusam-se a esta chave.

Entrar num serviço dá ao revisor o que o utilizador desse serviço tem, incluindo as credenciais
dele para a base: «nunca a base» quer dizer que não se entra no contentor da base, não que a
base fique fora de alcance. É por isso que a entrada é o A5, só com a aprovação do Responsável
de Segurança, e que os segredos de `staging` se rodam no fim.

As linhas do revisor mostram-se com a impressão digital da chave dele. Em cada sessão são a
abertura, uma por cada entrada num contentor, uma por cada reinício no fim da sessão, e o fecho:

```
python db/auditoria.py breakglass --actor 'SHA256:<impressão da chave do revisor>' --por '<quem lê>' --motivo '<caso>'
```

A abertura e o fecho de uma sessão levam o mesmo resumo. O de cada entrada e o de cada reinício
levam o identificador da sessão, a acção (`contentor` ou `reiniciar`) e o serviço. Conferem-se
com o identificador que o portão deu ao revisor e que fica no [`relatorio.md`](relatorio.md) §2.

O comando lê com o `kamba_batch`, que é quem vê as linhas sem tenant; o `acesso.modo` de
`staging` continua `equipa`, que é o acesso da equipa.

**Dados em `staging`.** Só sintéticos (`dados.classe: synthetic`). A matriz de ambientes prevê
números reais em `staging` durante o *spike* de coexistência, e regista a tensão sem a resolver
([`../../../infra/ENVIRONMENTS.md`](../../../infra/ENVIRONMENTS.md) §5.1). Há ainda a
excepção do ADR-L013 §4.1, de quem ensaia com o próprio telemóvel. *Proposta:* a revisão não corre
enquanto houver em `staging` um número ou um dado verdadeiro ao alcance do revisor.

## 5. Fora do âmbito, e o que este ticket não substitui

- **Decisões abertas que dependem de terceiros**, explícitas como fora do âmbito, como o bloco
  pede: D1 (alojamento e transferência), D9 (papel
  da KAMBÁ perante a APD).
- **O gate de go-live de transferência** (KAM-069 e KAM-105) e **o parecer jurídico** (KAM-104):
  o KAM-074 não os substitui, e nenhuma decisão de [`decisao.md`](decisao.md) os dispensa.
- **O pentest recorrente, o SOC e o WORM**: Clusters
  ([`../../tecnica/08_Seguranca_Conformidade.md`](../../tecnica/08_Seguranca_Conformidade.md) §16).
  Esta revisão é pontual, pré-Piloto.

## 6. O que tem de existir antes de a revisão começar

Salvo onde a linha o diz, nada disto está feito: é mundo real, ou uma decisão por tomar.

| Pré-condição | Estado | Onde se acompanha |
|---|---|---|
| `staging` alojado e a correr as imagens de `prod` | **existe**, em k3s, com as imagens que a `main` publica. Falta o servidor de `prod`: a rede, o TLS, a cifra do disco e o acesso administrativo dele (áreas 14 e 19) só se revêem lá, ou no re-teste | KAM-077, KAM-574 |
| O perfil de revisão (A5) em `staging` | o `staging` em k3s só serve o perfil de pagamentos: os outros são do `host-base` ([`../../adr/ADR-L013-ambiente-de-validacao.md`](../../adr/ADR-L013-ambiente-de-validacao.md), linha (o)). O A5 e o E6 pedem um *host* do `host-base`, ou uma decisão sobre como se servem no k3s | KAM-263, KAM-077 |
| Revisor independente, ou o risco aceite da substituição | não existe | [`relatorio.md`](relatorio.md) §2 e [`decisao.md`](decisao.md) §3 |
| Registo no `audit_log` do acesso do revisor a `staging` | o caminho existe e está ensaiado contra PostgreSQL (§4); falta o *host*, e a chave do revisor na lista `chaves_ssh_de_breakglass` de `staging` | KAM-259, KAM-077 |
| O portão do acesso de excepção endurecido e verificado num *host* | por fazer; o ensaio no *host* precisa do KAM-077 | KAM-261 |
| O que a sessão de excepção pode fazer além da *shell* sem privilégios (áreas 6, 14 e 15; acesso A5 do §4) | decidido a 2026-11-27 (bloco do KAM-262): a opção 3, com as acções por perfil de chave e uma linha por acção no `audit_log`. Implementado no portão e ensaiado contra PostgreSQL (KAM-263); falta o *host*, como no KAM-259 | KAM-263, KAM-077 |
| Matriz, STRIDE e riscos residuais entregues ao revisor fora do repositório público | não feito; entregam-se com a autoavaliação, que também vive fora deste repositório | o fundador |
| `staging` só com dados sintéticos | não está: a excepção do ADR-L013 §4.1 deixa lá dados de quem ensaia com o próprio telemóvel. Antes de abrir o acesso, apagam-se ou ficam fora do alcance do revisor (§4) | KAM-576 |
| Regras do ensaio escritas e aceites: os alvos (só os nossos), a janela, o que não se faz (negação de serviço, engenharia social, sistemas da Meta, do facilitador, do modelo e do alojamento) e quem se chama se algo parar | por escrever com o revisor | [`relatorio.md`](relatorio.md) §5 |

## 7. Estado das afirmações deste documento

- **CONFIRMADO, medido nesta árvore a 2026-11-25:** que os ficheiros citados existem (o
  [`../validar.py`](../validar.py) confere cada caminho desta pasta); que a lista de
  `SECURITY DEFINER` tem 18 entradas; que o anfitrião da media está marcado NÃO VERIFICADO no
  código; que o `env.yaml` de `staging` tem `acesso.modo: equipa`; que o Medusa está `pendente`
  no conjunto reduzido; que o SBOM é artefacto do CI com retenção de 90 dias.
- **INDÍCIO:** a coluna «Declarado como não medido» resume blocos de outros tickets, lidos por
  um subagente e conferidos por amostragem; o bloco de cada ticket é a fonte.
- **NÃO VERIFICADO:** tudo o que só se mede em `staging` — o que os seis testes de exploração
  do bloco e os três propostos ([`relatorio.md`](relatorio.md) §4) vão medir.
- **Uma pergunta para a coordenação, e não uma decisão:** este documento junta numa só tabela o
  que vários blocos públicos já dizem não estar medido. Cada linha já é pública; a lista junta
  não existia. Se essa junção deve viver fora do repositório, como a matriz, é decisão do
  fundador.

## 8. O que mudou desde o modelo de ameaças

O modelo do KAM-065 é de Outubro de 2026, quando os cinco serviços só respondiam ao `/healthz`. A
lista diz o que ele não conhece; o que cada ponto tem por fechar está nos blocos donos.

| Mudou | Áreas |
|---|---|
| O isolamento por *tenant* entrou no código: RLS `FORCE`, papéis por serviço e a enumeração das rotas no *gate* 6 | 1, 2 |
| O Medusa saiu; as encomendas, o stock e os preços são nossos | 9 |
| Há dinheiro a sério no desenho: transferência com comprovativo, numerário, devoluções, dupla confirmação, verificação diária | 3, 5, 21 |
| O dono tem um painel na Internet, com sessão, e caminhos de volta quando perde o telefone: a troca de número (KAM-545), o código por email (KAM-580) e duas pessoas da KAMBÁ (KAM-556) | 16 |
| Recebem-se documentos de identidade | 17 |
| A KAMBÁ decide pela consola, com a chave de cada pessoa | 15, 18 |
| A pilha corre em k3s, e `staging` instala sozinho o que a `main` publica | 19, 20 |
| Novos destinos de dados: SMS, email, alertas e o cofre com escrita | 6, 10 |
| Apagar, guardar, copiar e restaurar passaram a ser código | 11, 21 |

O modelo **não foi reescrito**: as 96 células dele continuam as de Outubro, e reescrevê-las antes
da revisão era fazer o trabalho que se pede a quem não escreveu o código. O revisor recebe-o com
esta lista ao lado.

**Quem escreveu o código conta para a independência.** Grande parte do código foi escrita
por agentes, com um só responsável a aceitá-la ([`../../ci.md`](../../ci.md) §7). Uma revisão feita por outro agente, seja qual for, é autoavaliação:
serve para chegar limpo ao revisor, e não o substitui.

## Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 0.1 | 2026-11-25 | Pacote preparado sem o mundo real (KAM-074, lote 24): regras, as catorze áreas com a evidência automatizada e o que os blocos donos declaram por medir, entradas, acesso mínimo sem credenciais, fora do âmbito e pré-condições. Nada acordado com um revisor. | Coordenação do lote 24 |
| 0.2 | 2026-11-25 | Os credores do KAM-074 abertos pela coordenação do lote 24: o KAM-259 para o registo do acesso (§4 e §6) e o KAM-260 na área 6. | Coordenação do lote 24 |
| 0.3 | 2026-11-27 | KAM-259: o acesso do revisor a `staging` entra pela conta `breakglass` e fica no `audit_log`, com o comando que mostra as duas linhas dele (§4); a pré-condição do §6 passa a depender só do *host*. | Equipa KAMBÁ |
| 0.4 | 2026-11-27 | Os credores KAM-261 e KAM-262 abertos pela coordenação do lote 25 (§6). | Coordenação do lote 25 |
| 0.5 | 2026-11-27 | KAM-262: a decisão do fundador sobre o que a sessão de excepção pode fazer. A área 15, o acesso de excepção, entra no §2; o A5 do §4 passa a ser feito pela sessão auditada, no perfil de revisão; o §6 aponta a decisão e o credor, o KAM-263. | Equipa KAMBÁ |
| 0.6 | 2026-12-05 | KAM-263: o §4 descreve o perfil de revisão implementado (a entrada num contentor, a lista fechada, a linha por entrada, o reinício no fim da sessão dos serviços em que ela entrou) e as linhas que o comando do revisor passa a mostrar; o §6 dá o credor por implementado, à espera do *host*. | Equipa KAMBÁ |
| 0.7 | 2026-12-25 | KAM-484: a área 15 ganha o perfil de pagamentos, a consola dele e a regra das duas pessoas pela chave. | Equipa KAMBÁ (redigido por agente) |
| 0.8 | 2026-12-27 | KAM-417: a área 9, o Medusa, passa a não aplicável, porque saiu do Piloto. | Equipa KAMBÁ (redigido por agente) |
| 0.9 | 2026-12-29 | KAM-074: as áreas 16 a 21, a ordem por dano, o que mudou desde o modelo de ameaças (§8) e o §6 posto a par de haver `staging`. | Equipa KAMBÁ (redigido por agente) |
| 0.10 | 2026-12-30 | KAM-601: o comando do §4 pede quem lê e o motivo. | Equipa KAMBÁ (redigido por agente) |
