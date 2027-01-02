# EPIC-08 — Topologia e Operação

| Campo | Valor |
|---|---|
| Produto | KAMBÁ (nome de trabalho) — plataforma WhatsApp-native de comércio conversacional para Angola |
| Documento | Epic — Topologia e Operação |
| Versão | 1.100 |
| Data | Novembro de 2026 |
| Classificação | Documento de Referência — Interno |
| Documento-fonte | `../docs/tecnica/09_Topologia_Operacao_Escala.md` |
| Documentos relacionados | `../docs/tecnica/00_Arquitectura_Solucao.md`, `../docs/tecnica/08_Seguranca_Conformidade.md`, `../docs/tecnica/evidencia/E1_Meta_WhatsApp.md`, `../docs/tecnica/evidencia/E3_Regulatorio_Dados.md`, `../docs/tecnica/evidencia/E4_Stack_Licencas.md`, `specs/EPIC-01_Fundacoes_Dados.md`, `specs/EPIC-07_Seguranca_Conformidade.md`, `specs/EPIC-10_Spikes_Validacao_Gates.md`, `specs/01_Engineering_Standards_e_Handoff.md`, `specs/00_KAMBA_Carta.md` |

---

## 1. Visão do Epic

Este epic põe a KAMBÁ a **correr de forma operável**: ambientes (`dev`, `staging`, `prod`) por infraestrutura como código, o **Compose de produção do conjunto reduzido** (≈ 18,6 GB de *working set*, ESTIMATIVA: GWY, AGR, Chatwoot, Medusa, `onboarding-web`, Postgres 18.6, Valkey/Redis, LiteLLM, STO, proxies, monitorização, pgBackRest), alojamento e borda, CI/CD com os gates 14–18 de `01_Engineering_Standards_e_Handoff.md` §4, backups com PITR e restauro testado, observabilidade sem conteúdo, SLOs, runbooks, custo por tenant, ensaio de carga e simulacro de recuperação. Existe porque o desenho exploratório tinha três defeitos que o doc 09 corrige: 13 serviços numa máquina de 8 vCPU/32 GB (≈ 42 GB com Langfuse v4), backup no mesmo *host* que a base de dados (RPO efectivo = total) e dependência de MinIO (arquivado desde 2026-04).

O epic concretiza **ADR-008** (alojamento, *backups*, CDN e observabilidade são «alojamento»; nenhum dado pessoal de produção sai de Angola sem registo da APD), **ADR-009** (Redis/Valkey reconstruível a partir do *outbox*), **ADR-014** (`StorageProvider`, sem MinIO), **ADR-018** (observabilidade leve: Langfuse **não** entra em produção no Piloto; tabela de chamadas LLM sem conteúdo), **ADR-002** (n8n e Typebot fora de produção), **ADR-005** (LiteLLM ≥ 1.83.0 por *digest* e cosign), **ADR-006** (Postgres 18.6), **ADR-001** (alertas `PARTNER_REMOVED`, 20 mps em coexistência) e **ADR-019** (`onboarding-web` no Compose, sem vitrine). As propostas locais ADR-P06 a ADR-P10 do doc 09 (host único, pgBackRest, sem Langfuse, Valkey, Node 24/Hono 4.x) são tratadas como **propostas**; a Valkey (ADR-P09) fica condicionada a teste em *staging* (D12).

**Estado das afirmações.** Só os requisitos de recursos de Chatwoot (≥ 4 GB e 4 núcleos), Langfuse v4 (4 núcleos, 16 GiB, 100 GiB) e Medusa (≥ 2 GB) vêm de documentação oficial (CONFIRMADO). A memória por serviço, os preços de VM, o volume por PME, as cotações de Luanda, a latência Luanda↔JNB e os limites do BullMQ são ESTIMATIVA ou NÃO VERIFICADO: os tickets KAM-084 (carga) e KAM-085 (DR) existem para os validar ou corrigir, e nenhum ticket trata um número do doc 09 como requisito sem esse critério de saída. **Fase:** 0 (KAM-075, 076, 077, 080, 187: chão de infraestrutura e observabilidade mínima) e 1 (KAM-078, 079, 081–085, 188, 242). `prod` corre **só com dados sintéticos** até D1 e ao procedimento APD (KAM-105, KAM-069). Abreviaturas: «doc 09» designa `../docs/tecnica/09_Topologia_Operacao_Escala.md`, «doc 00» designa `../docs/tecnica/00_Arquitectura_Solucao.md`, «E1» a «E5» designam `../docs/tecnica/evidencia/E1_…` a `E5_…`.

---

## 2. Critérios de Saída do Epic

- [ ] O Compose de produção contém exactamente o conjunto reduzido; um teste de *denylist* falha se aparecer Langfuse, Nominatim, Typebot, n8n, vitrine ou MinIO; `onboarding-web` está presente.
- [ ] 100% das imagens de produção por *digest* (nunca por tag), com SBOM e assinatura cosign verificada; um `release.lock` por release; *rollback* = reimplantar o `release.lock` anterior.
- [ ] Os gates 14–18 (image scan, deploy *staging* + smoke, aprovação, deploy prod *rolling*, tag SemVer) estão activos e *fail-closed*; o smoke ponta a ponta envia uma mensagem ao número de teste e recebe resposta correcta em ≤ 15 s (p95 de 20 execuções) e fecha o ciclo pedido → referência no sandbox → callback → `paga`.
- [ ] *Rolling deploy* em *staging* sob tráfego sintético: 0 mensagens perdidas e 0 respostas duplicadas; release inválida é revertida automaticamente em ≤ 5 min (*proposta*).
- [ ] Restauro completo a partir do repositório de backup (`repo1`, noutro domínio de falha e dentro da jurisdição autorizada) noutro *host* em ≤ 2 h, com perda de dados ≤ 5 min, **medido** num simulacro (KAM-085); restauro mensal automático com 2 execuções consecutivas verdes.
- [ ] Em hora de ponta no perfil P0: memória ≤ 65% e CPU ≤ 60% sob o ensaio de carga; as estimativas do doc 09 §4.2 estão confirmadas (±20%) ou corrigidas por escrito (KAM-084).
- [ ] As 12 regras de alerta do doc 09 §9.2 estão activas, cada uma testada por injecção de falha e ligada a um runbook; 0 alertas sem runbook; a sonda sintética externa detecta a paragem do ingress em ≤ 11 min.
- [ ] Os 8 SLIs do doc 09 §10 são medidos, com orçamento de erro visível; o custo por tenant reconcilia com os *spend logs* do LiteLLM (desvio ≤ 2%, *proposta*).
- [ ] Nenhum dado pessoal real em `staging`/`dev`; `prod` não aceita `kamba_data_class=real` sem referência de D1 e `apd_ref` (gate de go-live).

---

## 3. Tabela Resumo de Tickets

| ID | Título | Tipo | Estimativa | Prioridade | Dependências |
|---|---|---|---|---|---|
| KAM-075 | Ambientes dev/staging/prod e infraestrutura como código mínima | chore | M | P0 | KAM-001 |
| KAM-076 | Compose de produção do conjunto reduzido e redes isoladas | feature | L | P0 | KAM-075 |
| KAM-077 | Alojamento, TLS, edge e WAF (D1, D12) | chore | M | P0 | KAM-075, ext:KAM-105 |
| KAM-078 | CI/CD completo: deploy rolling e smoke ponta a ponta com número de teste | feature | L | P0 | KAM-002, KAM-076, KAM-024, KAM-293 |
| KAM-079 | Backups pgBackRest fora do host, PITR e restauro mensal automático | feature | L | P0 | KAM-076, ext:KAM-105 |
| KAM-080 | Métricas, logs JSON e alertas (Prometheus, Grafana, Loki) | feature | L | P0 | KAM-076 |
| KAM-081 | Custo por tenant e dashboard de unit economics | feature | M | P1 | KAM-030, KAM-080, KAM-023 |
| KAM-082 | SLOs, orçamento de erro e alertas | feature | S | P0 | KAM-080 |
| KAM-083 | Runbooks operacionais (Meta, facilitador, LLM, rating, free tier, tokens, segredos) | chore | M | P0 | KAM-080, KAM-021, KAM-023, KAM-017, KAM-079 |
| KAM-084 | Teste de carga e validação do dimensionamento | chore | M | P1 | KAM-076, KAM-013, KAM-015, KAM-025, KAM-031, KAM-024 |
| KAM-085 | Simulacro de recuperação (DR drill) com RTO medido | chore | M | P0 | KAM-079 |
| KAM-187 | O compose de produção corre os consumidores do `worker-canal` | feature | L | P0 | KAM-076, KAM-080, KAM-013, KAM-025 |
| KAM-188 | O teste de carga repete-se no *host* P0 | chore | M | P1 | KAM-084, KAM-077, KAM-186, KAM-187 |
| KAM-242 | O compose de produção sem *swap*: o `memswap_limit` igual ao `mem_limit` em todos os serviços, exigido pelo `compose_prod`, e o *swap* do *host* registado | chore | S | P1 | KAM-076, KAM-238 |
| KAM-249 | A fila sem credencial na rede `data`: o Valkey com autenticação, e o S3 do `seaweedfs` medido | fix | M | P1 | KAM-076, KAM-247 |
| KAM-257 | O gRPC do S3 do `seaweedfs` sem credencial: a 18333 reabre o S3 ao anónimo, fechada por mTLS ou pela D6 | fix | M | P2 | KAM-249 |
| KAM-259 | O caminho de abertura do *break-glass* escreve `breakglass.open` no `audit_log`, em `staging` e `prod` | feature | M | P0 | KAM-012, KAM-075, KAM-080 |
| KAM-260 | O `docker inspect` dos serviços de `prod` ensaiado: o que ele mostra do ambiente, e a correcção do que o ensaio apanhar | feature | M | P0 | KAM-010, KAM-076 |
| KAM-261 | O portão do *break-glass* liga a identidade de cada registo à sessão do `sshd` que o invocou, verificado num *host* | feature | S | P0 | KAM-259, KAM-077 |
| KAM-262 | O que uma sessão de *break-glass* pode fazer além da *shell*: opções para o fundador decidir antes da revisão independente | spike | S | P0 | KAM-259 |
| KAM-263 | As acções da sessão de *break-glass* por perfil de chave: leitura, reinício e entrada num contentor, cada uma com a sua linha no `audit_log` | feature | M | P0 | KAM-259, KAM-262 |
| KAM-264 | A pilha de dev arranca e fica verde: as variáveis em falta, a base migrada e o *smoke* | fix | M | P1 | KAM-187 |
| KAM-265 | O Graph falso no *compose* de dev: a base da Graph configurável só em `dev`, e o consumidor sem saída para a Internet | feature | M | P1 | KAM-264, KAM-024 |
| KAM-266 | A semente de dev: tenant, canal com *token* cifrado, catálogo e índice, idempotente e só em `dev` | feature | M | P1 | KAM-264 |
| KAM-267 | O pagamento no dev: o consumidor de pagamentos do COM no *compose* e a confirmação manual de uma encomenda | feature | L | P1 | KAM-264, KAM-266, KAM-055 |
| KAM-268 | Um comando que corre o circuito ponta a ponta contra os simuladores, imprime o traço e diz se fechou | feature | M | P1 | KAM-264, KAM-265, KAM-266, KAM-267 |
| KAM-269 | O alvo `uso` do inventário de segredos volta a dar verde: os falsos positivos, as marcas em falta e os nomes fora do inventário | fix | S | P2 | KAM-010 |
| KAM-270 | O ambiente de validação decidido num ADR local: `staging` em k3s, e a lista fechada do que se afrouxa | chore | S | P1 | KAM-076 |
| KAM-271 | O k3s nos servidores: instalação reproduzível, registo de imagens, entrada, TLS e discos | feature | M | P1 | KAM-270 |
| KAM-272 | Os manifestos de toda a pilha de `staging` em k3s, com as mesmas regras da cadeia de abastecimento | feature | L | P1 | KAM-270, KAM-273 |
| KAM-273 | A pilha de `staging` arranca: o `gwy`, o `agr` e o `onboarding-web`, e a borda que encaminha o que os serviços servem | fix | M | P1 | KAM-076 |
| KAM-276 | A loja e o canal com o número de teste da Meta, fora de `dev` | feature | M | P1 | KAM-270, KAM-271, KAM-272, KAM-273, KAM-266, KAM-275 |
| KAM-280 | Os lotes e os *jobs* agendados no cluster, e o fim do credor em círculo | feature | M | P1 | KAM-272, KAM-278, KAM-279 |
| KAM-281 | O guião da compra real com um telemóvel: o que se corre, o que se mede e o que conta como verde | feature | M | P1 | KAM-271, KAM-272, KAM-273, KAM-274, KAM-275, KAM-276, KAM-277, KAM-278, KAM-279, KAM-280, KAM-282, KAM-283, KAM-284, KAM-294 |
| KAM-285 | O reforço da borda de `prod` | fix | S | P0 | KAM-076 |
| KAM-293 | O *compose* de `prod` dá ao `gwy` e ao `agr` o que o arranque exige, e o Chatwoot arranca | fix | M | P0 | KAM-076, KAM-260 |
| KAM-294 | A pilha de `staging` aplicada no primeiro nó pelo comando versionado, e a saúde medida | feature | S | P1 | KAM-271, KAM-272 |
| KAM-296 | O token do canal da loja de `staging` instalado no nó, para a loja responder | feature | M | P1 | KAM-276, KAM-294 |
| KAM-308 | O fecho da sessão de *break-glass* tem ligações à base reservadas e um registo local dos serviços por reiniciar | feature | S | P1 | KAM-263 |
| KAM-309 | Os `CronJob` de `staging` esperam pelas regras de rede do Pod antes de abrir a base | fix | S | P1 | KAM-280, KAM-294 |
| KAM-310 | A página da política de privacidade de `staging` versionada, para sobreviver ao reinício da borda | fix | S | P1 | KAM-272, KAM-273 |
| KAM-319 | A corrida dos dois `CronJob` de `staging` que nascem no mesmo minuto: medida contentor a contentor, e fechada pela opção que o fundador escolher | fix | S | P1 | KAM-309 |
| KAM-321 | Os serviços de `staging` que abrem a base esperam pelas regras de rede do Pod novo, como os passos e os `CronJob` | fix | S | P1 | KAM-309 |
| KAM-322 | As ligações ao Postgres de longa duração sem tratador de `error`: uma substituição da base derruba o `worker-canal` | fix | M | P1 | — |
| KAM-328 | O gatilho `merge → staging` por puxar: o CI publica por *digest* e assina, e um *job* no cluster confere e implanta | feature | L | P1 | KAM-078 |
| KAM-342 | O `cloud-init` do *host* e o *runbook* de exportação pedem ao Doppler a configuração pelo *slug* (`stg`, `prd`) | fix | S | P1 | KAM-075 |
| KAM-344 | O projecto Doppler passa a `kamba`, e os ambientes separam-se pelo par (projecto, configuração) | fix | S | P1 | KAM-075, KAM-342 |
| KAM-366 | A fixture sintética de go-live em `staging`: o ficheiro de ambientes sintéticos e a variável `KAMBA_GOLIVE_SINTETICO` ligada, para o gate do KAM-069 correr fora de `prod` | feature | S | P1 | — |
| KAM-367 | A conta e a caixa de entrada sintéticas do Chatwoot em `staging`: o handoff, o concierge e a revogação do off-boarding exercitados com dados fictícios | feature | M | P1 | — |
| KAM-370 | A medição viva em `staging` do go-live sintético e do atendimento: o gate do KAM-366 corrido com consumidor em tempo de execução, e o handoff, o concierge e a revogação do off-boarding do KAM-367 medidos contra um Chatwoot em execução | feature | M | P1 | KAM-366, KAM-367, KAM-371 |
| KAM-371 | Activação do gate de go-live: dar a `exigir_go_live` um consumidor em tempo de execução na transição do tenant para `ativo` | feature | S | P1 | — |
| KAM-421 | O nó k3s de `staging` com loadavg de ~40 em 8 núcleos: sondas `httpGet` de 30 s, mais CPU nos serviços pequenos e o `prazo-do-dono` de 5 em 5 min | chore | M | P1 | — |
| KAM-422 | O `puxar` revertia releases boas: o pull da imagem nova entrava nos 120 s de cada Deployment, e o erro não dizia qual | fix | S | P1 | — |
| KAM-423 | O `apply` do `aplicar` recusava a sonda nova depois de uma reversão: o `exec` antigo ficava com outro dono | fix | S | P1 | — |
| KAM-424 | O `rollout status` dava 120 s a cada Deployment, e um de duas réplicas com o nó carregado precisava de 166 s | fix | S | P1 | — |
| [KAM-428](tickets/KAM-428.md) | A paridade entre `staging` e produção: os serviços, os jobs, as subscrições e as variáveis que faltam em produção | chore | L | P1 | — |
| [KAM-429](tickets/KAM-429.md) | A fila de mortos que repõe de facto, e os processos que voltam a ligar-se à base sem reinício à mão | fix | M | P1 | — |
| [KAM-446](tickets/KAM-446.md) | O commit que os processos de `staging` declaram é o da imagem que corre, e não o do último `segredos` | fix | S | P2 | — |
| [KAM-448](tickets/KAM-448.md) | O caminho que leva a conta e os três segredos do Chatwoot de cada loja até produção | feature | M | P1 | — |
| [KAM-449](tickets/KAM-449.md) | O `pay`, o `com-pagamentos` e o `worker-canal-hnd` passam a ter as métricas recolhidas | chore | S | P2 | — |
| [KAM-455](tickets/KAM-455.md) | Os ensaios de `staging` deixam de encher a fila de mortos | fix | S | P2 | — |
| [KAM-456](tickets/KAM-456.md) | A fila de mortos guarda o motivo da última falha, e não só que as tentativas acabaram | fix | M | P2 | — |
| [KAM-457](tickets/KAM-457.md) | A jornada G2 deixa de dar falso alarme no passo «desistencia com rasto» | fix | XS | P2 | — |
| [KAM-459](tickets/KAM-459.md) | Uma instalação deixa de cortar a compra a meio e de entregar o cliente a uma pessoa | fix | M | P1 | — |
| [KAM-463](tickets/KAM-463.md) | Um aviso de pagamento recusado ou uma reconciliação falhada passam a dar alerta | chore | S | P2 | KAM-449 |
| [KAM-464](tickets/KAM-464.md) | Uma cobrança feita durante uma instalação é recuperada | chore | S | P2 | — |
| [KAM-465](tickets/KAM-465.md) | Uma resposta ou um pagamento parado na fila de mortos passa a dar alerta | fix | S | P1 | — |
| [KAM-467](tickets/KAM-467.md) | Uma fusão só de documentação deixa de instalar em `staging` | chore | S | P2 | — |
| [KAM-468](tickets/KAM-468.md) | Uma medição reserva `staging`, e a instalação espera por ela | feature | M | P2 | — |
| [KAM-469](tickets/KAM-469.md) | Os serviços ficam prontos mais depressa durante uma instalação | chore | S | P2 | — |
| [KAM-470](tickets/KAM-470.md) | Um comando corre em sequência as medições de um lote em `staging` | chore | M | P2 | KAM-468 |
| [KAM-485](tickets/KAM-485.md) | Uma subscrição nova não traz eventos antigos nem perde os que chegam durante a instalação | fix | M | P1 | KAM-429 |
| [KAM-486](tickets/KAM-486.md) | O lote de medições repõe o stock da loja de teste antes de cada medição | chore | S | P2 | KAM-470 |
| [KAM-489](tickets/KAM-489.md) | A tarefa do prazo do dono deixa de morrer pelo prazo num nó carregado | fix | XS | P2 | KAM-421 |
| [KAM-490](tickets/KAM-490.md) | A entrada pública deixa de parar quando uma instalação muda as rotas dela | fix | S | P1 | KAM-459 |
| [KAM-493](tickets/KAM-493.md) | As medições em `staging` deixam de avisar o dono verdadeiro da loja de teste | chore | S | P2 | KAM-486 |
| [KAM-496](tickets/KAM-496.md) | O lote de medições conta o que falta para o limite diário da loja de teste antes de comprar | chore | S | P2 | KAM-470 |
| [KAM-498](tickets/KAM-498.md) | Dá para entrar no painel da loja de teste, com um telefone verdadeiro que não fica no repositório | fix | S | P2 | KAM-483 |
| [KAM-512](tickets/KAM-512.md) | Reiniciar o Prometheus numa instalação deixa de dar um alerta falso de falha na venda | fix | S | P2 | KAM-459 |
| [KAM-518](tickets/KAM-518.md) | Trocar um servidor deixa de dar os alertas de entrada parada e de fila a crescer | fix | S | P2 | KAM-512 |
| [KAM-521](tickets/KAM-521.md) | O painel e o registo deixam de parar quando uma instalação troca o `onboarding-web` | fix | S | P2 | KAM-490 |
| [KAM-522](tickets/KAM-522.md) | A entrada pública é sondada de minuto a minuto, e avisa quando deixa de responder | feat | S | P2 | KAM-490 |
| [KAM-527](tickets/KAM-527.md) | Um alerta grave chega por SMS ao telefone de quem opera | feat | M | P1 | KAM-483 |
| [KAM-528](tickets/KAM-528.md) | As medições em `staging` fecham as encomendas que pagam, para não limitarem a loja de teste | chore | S | P2 | KAM-493 |
| [KAM-560](tickets/KAM-560.md) | A reversão de uma instalação repõe também os moldes e os ficheiros que a release mudou | fix | S | P1 | KAM-490 |
| [KAM-562](tickets/KAM-562.md) | Uma instalação que corre bem fecha o alerta da reversão que falhou antes | fix | S | P2 | KAM-560 |
| [KAM-568](tickets/KAM-568.md) | Os ficheiros guardados têm cópia de segurança noutro sítio | feature | M | P1 | KAM-011, KAM-079, KAM-105, KAM-566 |
| [KAM-569](tickets/KAM-569.md) | O disco do servidor de produção fica cifrado, com a base e a fila dentro | feature | M | P1 | KAM-105 |
| [KAM-574](tickets/KAM-574.md) | Produção instala-se e repõe-se com um comando, com os valores a vir do cofre | feature | L | P0 | KAM-075, KAM-077, KAM-078, KAM-105 |
| [KAM-575](tickets/KAM-575.md) | A cópia de segurança da base corre, avisa quando pára e restaura-se noutro servidor | feature | L | P0 | KAM-079, KAM-085, KAM-105 |
| [KAM-578](tickets/KAM-578.md) | Um alerta grave que falha e volta durante uma instalação não gasta SMS | fix | S | P2 | KAM-527 |
| [KAM-581](tickets/KAM-581.md) | A porta da Internet só lê o certificado dela, e não os segredos da pilha | fix | M | P1 | KAM-574 |
| [KAM-582](tickets/KAM-582.md) | Alguém é avisado quando os meses seguintes da base ficam por criar | feature | S | P2 | KAM-574 |
| [KAM-590](tickets/KAM-590.md) | Quem atende clientes entra no painel do atendimento em produção | fix | M | P0 | KAM-574 |
| [KAM-591](tickets/KAM-591.md) | O antivírus e o conversor dos documentos existem em produção, desligados | feature | M | P1 | KAM-574, ext:KAM-105 |
| [KAM-592](tickets/KAM-592.md) | Os três processos que só o ambiente de teste tem existem em produção, desligados | feature | M | P0 | KAM-574 |
| [KAM-593](tickets/KAM-593.md) | Produção tem uma página pública da política de privacidade | feature | S | P0 | KAM-077, ext:KAM-104 |
| [KAM-594](tickets/KAM-594.md) | A primeira loja abre por uma lista única do que se liga, por que ordem e com que condição | feature | M | P0 | KAM-574 |
| [KAM-608](tickets/KAM-608.md) | As medições de `staging` correm dentro do servidor de teste, sem o PC de ninguém | feature | M | P2 | KAM-328, KAM-470 |
| [KAM-610](tickets/KAM-610.md) | Uma instalação só reinicia o serviço cuja chave mudou | fix | S | P2 | KAM-577 |
| [KAM-613](tickets/KAM-613.md) | A consola do servidor funciona em produção | fix | M | P1 | KAM-484, KAM-574 |
| [KAM-621](tickets/KAM-621.md) | A instalação não pára por um envio recusado pelo registo de imagens | fix | S | P2 | KAM-328 |

---

## KAM-075 — Ambientes dev/staging/prod e infraestrutura como código mínima

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 0 |
| Tipo | chore |
| Prioridade | P0 |
| Estimativa | M |
| Dependências | KAM-001 |
| Bloqueia | KAM-076, KAM-077, KAM-259, KAM-342, KAM-344, KAM-574 |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../docs/tecnica/09_Topologia_Operacao_Escala.md` (§5.3, §6, §8.2), `../docs/tecnica/08_Seguranca_Conformidade.md` (§5), ADR-008, ADR-014, `../docs/tecnica/evidencia/E3_Regulatorio_Dados.md` (requisito 24) |

### Contexto
O Piloto tem três ambientes com regras de dados diferentes: `dev` e `staging` só com dados sintéticos (fora do âmbito dos Arts. 33.º–34.º da Lei 22/11), `prod` com dados reais apenas depois de D1 e do procedimento APD. D1 (Luanda ou JNB/CPT) está aberta e as cotações de Luanda são NÃO VERIFICADAS, logo a infraestrutura tem de ser **portátil**: mudar de região não pode exigir reescrita (E3 req. 24; doc 09 §5.3). O orçamento de RTO de 2 h assume «novo *host* por IaC em 30 min» (doc 09 §8.2): este ticket é onde isso passa a ser medido.

### Objectivo
Definir e provisionar `dev`, `staging` e `prod` por infraestrutura como código mínima e agnóstica de fornecedor, com a matriz de ambientes do doc 09 §6 e um *host* novo reproduzível em ≤ 30 min.

### Critérios de Aceitação
- [x] A matriz de ambientes está versionada em `infra/ENVIRONMENTS.md` com as 7 linhas do doc 09 §6 (dados, compute, Meta, facilitador, LLM, segredos, acesso) e é verificada por um teste que compara a matriz com a configuração real. *(Evidência: a tabela de verificação deste bloco; reconferido a 2026-12-22: `env_lint lint` sem achados e `canario` 27 de 27.)*
- [ ] Numa conta vazia, `infra apply staging` produz um *host* com Docker, utilizador não-root, WireGuard e disco NVMe em ≤ 30 min (mediana de 3 execuções registada); um segundo `apply` não altera nada (idempotente).
- [ ] `staging` (4 vCPU/16 GB) cria-se e destrói-se com um comando; uma tentativa de restaurar um backup de `prod` em `staging` falha por controlo (teste negativo).
- [x] `prod` arranca com `kamba_data_class=synthetic`; passar a `real` exige uma referência de decisão D1 e pelo menos um `apd_ref` preenchido, senão o *pipeline* recusa (a lógica do gate de transferência por destino é de KAM-069). *(Evidência: a tabela de verificação deste bloco; reconferido a 2026-12-22: `env_lint lint` sem achados e `canario` 27 de 27.)*
- [x] Mapeamento ambiente → projecto de segredos (`dev`, `staging`, `prod`) definido; chaves Meta e do facilitador **distintas** por ambiente; *scan* de segredos limpo; um segredo de `prod` referenciado em `staging` faz o *pipeline* falhar. *(Evidência: a tabela de verificação deste bloco; reconferido a 2026-12-22: `env_lint lint` sem achados e `canario` 27 de 27; `staging` e `prod` distinguem-se pela configuração do projecto, leitura aceite no KAM-344.)*
- [x] Checklist de portabilidade preenchida: 0 recursos geridos proprietários sem equivalente documentado. *(Evidência: a tabela de verificação deste bloco; reconferido a 2026-12-22: `infra/PORTABILIDADE.md`.)*
- [ ] Etiquetas de custo por ambiente e custo mensal registado a partir de uma cotação real (não do doc 09).

### Detalhes Técnicos
- **Componentes:** infraestrutura transversal (suporta GWY, AGR, HND, COM, PAY, LLM, STO, OBS). Estrutura `infra/{modules,envs/{dev,staging,prod}}`; ferramenta a fixar em ADR local (*proposta*: OpenTofu + Ansible/cloud-init; critério: sem chave estática, sem módulo de fornecedor único).
- **`dev`:** Compose local; Meta por *mocks* com corpo assinado por segredo de teste; facilitador *mock*. **`staging`:** número de teste da app Meta de *staging* (WABA de teste); sandbox ProxyPay (`api.sandbox.proxypay.co.ao`; OPG `900000000` aceita, `900002004` *timeout*, `900003000` recusa, CONFIRMADO) e sandbox AppyPay (INDÍCIO); LiteLLM com chave própria e *budget* baixo. **`prod`:** break-glass auditado (`audit_log`).
- Os projectos de segredos são criados por KAM-010; este ticket só define o mapeamento e falha se o mapeamento for violado.
- DNS com TTL baixo (*proposta*: 300 s) pré-configurado, para o passo «DNS» do orçamento de RTO.

### Testes Requeridos
- Provisionamento a partir do zero num *host* descartável, 3×, com cronometragem; idempotência (`plan` vazio).
- Negativos: backup de `prod` → `staging`; segredo de `prod` em `staging`; `kamba_data_class=real` sem `apd_ref`.
- *Scan* de segredos e de licenças dos módulos de IaC.

### Definition of Done
- [ ] Todos os Critérios de Aceitação satisfeitos e demonstráveis.
- [ ] Sem segredos em código, estado de IaC ou logs; estado de IaC cifrado.
- [ ] Dados: `dev`/`staging` sintéticos; `prod` sem dados reais (privacidade e ADR-008).
- [ ] Dependências de IaC fixadas por versão/hash; licenças permitidas.
- [ ] Custo por ambiente visível (ADR-018).
- [x] Documentação actualizada: `infra/README.md` com o procedimento de «host novo em 30 min» (insumo de RB-K08). *(Evidência: a tabela de verificação deste bloco; reconferido a 2026-12-22: `infra/README.md` §5; o tempo de 30 min não foi medido e pertence ao critério 2.)*

### Handoff para Claude Code
```text
És o executor do ticket KAM-075 da KAMBÁ (plataforma WhatsApp-native de comércio conversacional para Angola).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-075), docs/tecnica/09_Topologia_Operacao_Escala.md (§5.3, §6, §8.2),
specs/01_Engineering_Standards_e_Handoff.md e docs/tecnica/00_Arquitectura_Solucao.md (ADR-008, D1).
Objectivo: IaC mínima e portátil para dev/staging/prod com a matriz do doc 09 §6.
- Cria infra/ com módulos e envs; fixa a ferramenta num ADR local curto (sem chaves estáticas, sem recurso de fornecedor único).
- Implementa kamba_data_class (synthetic|real) em prod: real só com decisão D1 e apd_ref; teste negativo incluído.
- Garante que prod->staging não restaura dados e que segredos de prod nunca são lidos em staging.
- Não escolhas o fornecedor de alojamento (D1/KAM-105): usa um módulo «provider» substituível.
Não expandas escopo: Compose é KAM-076, TLS/edge é KAM-077. Testes: provisionamento 3x cronometrado, idempotência, negativos. PR com o template da §7.
```

### Verificação dos Critérios de Aceitação

Treze caixas — 7 critérios e 6 linhas de DoD —, **7 marcadas e 6 vazias**. As
seis vazias têm a razão escrita, e **quatro delas dependem da D1**, que é acto
do fundador. Os comandos e os números estão em
[`../docs/evidencia/KAM-075.md`](../docs/evidencia/KAM-075.md).

> **O que a D1 bloqueia, dito de uma vez.** O alojamento (Luanda ou JNB/CPT)
> está `em branco` na linha A1 de
> `../docs/tecnica/evidencia/validacao/GoLive_Gate.md`, e depende de ≥ 3
> cotações das quais **nenhuma foi pedida** (KAM-105). Sem conta e sem
> fornecedor não há `apply`, não há cronómetro e não há cotação — e é isso, e
> não falta de trabalho, que deixa os critérios **2**, **3** (metade) e **7**
> por cumprir.

| # | Critério | Estado | Evidência |
|---|---|---|---|
| 1 | Matriz em `infra/ENVIRONMENTS.md` com as 7 linhas do doc 09 §6, verificada por um teste que a compara com a configuração real | **satisfeito** | `infra/ENVIRONMENTS.md` §2 tem as **sete** linhas que o critério nomeia (dados, compute, Meta, facilitador, LLM, segredos, acesso), cada uma com uma **chave** que aponta para um campo de `infra/envs/<ambiente>/env.yaml`. Quem compara é `tools/env_lint` no gate 2: `cd tools && python -m env_lint --root .. lint` → **0**, «3 ambientes, 12 linhas de matriz, 31 segredos do inventário, 37 ficheiros de infra/, 11 regras, 0 achados». Que morde: `env_lint canario` → **0**, «25 de 25 casos a morder, a exercitar 11 de 11 regras», com `matriz-divergente` e `matriz-linha-em-falta` entre eles. Testes: `TestMatriz` em `tools/env_lint/tests/test_lint.py` e `tools/env_lint/tests/test_matriz.py` (17 casos de leitura e recusa). **Uma divergência de contagem registada e não corrigida:** o doc 09 §6 tem **oito** linhas e o critério nomeia sete — seguiu-se a letra do critério, e a oitava (Factura AGT, ligada à D7) está em `ENVIRONMENTS.md` §3 fora do conjunto verificado, com a razão (§2.1) |
| 2 | Numa conta vazia, `infra apply staging` produz um *host* com Docker, utilizador não-root, WireGuard e disco NVMe em ≤ 30 min (mediana de 3 execuções); segundo `apply` não altera nada | **não satisfeito** | **Zero execuções, e portanto nenhum número.** Não há conta nem fornecedor (D1), e um `apply` pára na barreira — medido: `tofu plan` em `infra/envs/prod` → **1**, com quatro precondições falhadas e **zero recursos planeados** (`../docs/evidencia/KAM-075.md` §1.5). Os 30 min continuam ***proposta*** do `../docs/tecnica/09` §8.2, onde entram no orçamento de RTO. O que existe: o documento cloud-init que instala as quatro coisas nomeadas (`infra/modules/host-base/cloud-init.yaml.tftpl`), com a formatação do disco condicional a `blkid -L` para que um segundo arranque não apague a base de dados — **desenho, não medição** —, e o procedimento cronometrado em `infra/README.md` §5, que diz o que conta para os 30 min e o que não conta. **Nenhuma das quatro coisas foi observada num *host***. **KAM-574, 2026-12-29:** o que vem a seguir ao *host*, preparar o k3s e instalar a pilha, já é um comando ensaiado num cluster descartável ([evidência](../docs/evidencia/KAM-574.md)); os 30 min deste critério continuam por medir |
| 3 | `staging` cria-se e destrói-se com um comando; restaurar um *backup* de `prod` em `staging` falha por controlo (teste negativo) | **parcial** | **A metade negativa está feita e medida.** `dados.restauro_de` em `infra/envs/*/env.yaml` está vazia nos três, e qualquer ambiente que não seja `prod` com `prod` nessa lista faz o gate 2 falhar com `restauro-de-prod` — canário: um dos 25 casos, e teste `test_staging_a_aceitar_restauro_de_prod`. É o primeiro mecanismo que impede o que a linha **D10t** do `GoLive_Gate.md` dá hoje como «satisfeito por desenho e **não por medição**». **A metade positiva não:** «um comando» que cria e destrói depende da D1 pela razão acima. Os comandos estão escritos (`infra/README.md` §5) e **nunca correram**. A caixa fica vazia porque o critério tem duas metades e só uma se cumpre |
| 4 | `prod` arranca com `kamba_data_class=synthetic`; passar a `real` exige referência de decisão D1 e ≥ 1 `apd_ref`, senão o *pipeline* recusa | **satisfeito** | `infra/envs/prod/env.yaml` tem `dados.classe: synthetic`, `decisao_d1: null` e `apd_refs: []`. O *pipeline* que recusa é o **gate 2**: `tools/env_lint` dá `real-sem-d1` e `real-sem-apd-ref`, e as duas metades testam-se **separadas** de propósito (dois casos do canário, um por metade; `test_real_sem_d1_e_sem_apd_ref_da_os_dois_achados`). A metade positiva também tem teste — `test_real_com_as_duas_referencias_passa` —, que é o que prova que isto é uma barreira e não um bloqueio permanente. Verifica-se também a forma das duas referências e que a etiqueta de custo não minta sobre a classe. **A forma da referência de D1 é *proposta* deste ticket** (`D1/<AAAA-MM-DD>/<slug>`, em `../specs/02_Dicionario_de_Dados_Canonico.md` §3.41): nenhuma existia, e os dois critérios que a exigem escrevem-na sem formato. **E recusa o ambiente, não o destino** — o gate por destino é do KAM-069 e a `tenant_destinations` não existe (linha D1t do `GoLive_Gate.md`). **A força da barreira está escrita, e é menor do que parece:** verifica a **forma** das duas referências, não a existência da decisão nem do protocolo — um `decisao_d1` inventado passa, medido em revisão adversarial. Vale contra a distracção, que é o modo de falha real; o que impede a entrada de dados reais de verdade é o `GoLive_Gate.md`, que é um acto humano com assinatura (`infra/ENVIRONMENTS.md` §5) |
| 5 | Mapeamento ambiente → projecto de segredos definido; chaves Meta e do facilitador distintas por ambiente; *scan* de segredos limpo; um segredo de `prod` referenciado em `staging` faz o *pipeline* falhar | **satisfeito** | **O mapeamento:** `dev` → `local` (que é a ausência de projecto, doc 09 §6: «Local, não reutilizáveis»), `staging` → `staging`, `prod` → `prod`, em `infra/envs/*/env.yaml` e na tabela de `infra/README.md` §4. **Chaves distintas:** derivam-se (`<projecto>/<ID_EM_MAIÚSCULAS>`, com o `ID` vindo de `../ops/secrets-inventory.yaml`), e o lint **não confia na derivação** — calcula as três referências de `meta_app_secret` e de `proxypay_api_key` e exige que difiram duas a duas (`chave-partilhada-entre-ambientes`; teste `test_dois_ambientes_no_mesmo_projecto`). ***Scan* limpo:** `python -m scan_secrets --root .. tree` → **0**, «limpo — 1606 ficheiros seguidos pelo git». **O negativo:** `prod/META_APP_SECRET` escrito dentro de `infra/envs/staging/` dá `segredo-de-outro-ambiente` — **em duas formas**, o `.tf` e o `terraform.tfvars`, que o OpenTofu auto-carrega (dois casos do canário). **Os projectos não são criados aqui:** são do KAM-010, e este ticket só declara o mapeamento e falha quando é violado, como o bloco manda **Releitura (KAM-344, decisão do fundador de 2026-12-11, «B, ticket próprio»):** o mapeamento passa a ser ambiente → **(projecto, configuração)** — `staging` → (`kamba`, `stg`), `prod` → (`kamba`, `prd`) — e o que o critério pede continua de pé com a mesma letra, lida sobre o par: as chaves são distintas porque os pares o são (`par-repetido`, `configuracao-divergente-do-modulo`, `chave-partilhada-entre-ambientes`, canário do `env_lint`), e «um segredo de `prod` referenciado em `staging`» é hoje a configuração `prd` pedida em `staging` — no `env.yaml`, na tabela do `host-base` ou no argumento `ambiente` que a raiz de `staging` passa aos módulos —, e o gate 2 recusa as três (`configuracao-divergente-do-modulo`, `ambiente-do-modulo-divergente`). A forma literal `prod/META_APP_SECRET` deixou de existir, porque não há projecto `prod`; o negativo do canário passou a um projecto de outro ambiente (`local/META_APP_SECRET` em `staging`) |
| 6 | Checklist de portabilidade preenchida: 0 recursos geridos proprietários sem equivalente documentado | **satisfeito** | `infra/PORTABILIDADE.md`: **oito** classes de recurso, cada uma com forma portátil e equivalente documentado; contagem de recursos geridos proprietários = **0**. A §1 desse documento escreve a distinção que torna o zero honesto: um zero de conjunto vazio (não há fornecedor) e um zero mantido por **regra verificada por máquina** — nenhum ficheiro de configuração nativa fora de `infra/modules/provider-*/` declara `resource`, `data` ou `provider` — e **nas duas formas que o OpenTofu carrega**, o `.tf` e o `.tf.json` —, achado `recurso-fora-da-costura` (dois casos do canário; nove testes entre `TestPortabilidade` e `TestFormasNativasDoOpenTofu`, incluindo o falso positivo de prosa). **E a §3 nomeia as duas linhas que não fecham**, as duas depois da revisão adversarial: a classe 5 (identidade federada não tem equivalente portátil, devolvida como **critério de aceitação da D1**) e a classe 3 (a forma portátil é `nftables` e **não está implementada** — é do KAM-077) |
| 7 | Etiquetas de custo por ambiente e custo mensal registado a partir de uma cotação real (não do doc 09) | **parcial** | **As etiquetas estão feitas:** `kamba_env` e `kamba_data_class` nos três ambientes, a atravessar a costura (`infra/modules/provider-pendente/variables.tf`), com o gate 2 a exigir que a etiqueta de classe não minta sobre `dados.classe` (`etiqueta-de-classe-divergente`, um caso do canário). **O custo não, e não é possível hoje:** o critério exige «cotação real (não do doc 09)» e `../docs/tecnica/evidencia/validacao/Alojamento_Cotacoes.md` registra **«Nenhuma pedida»**. `custo.mensal_usd` é `null` nos três, declarado NÃO VERIFICADO. Pedir cotações é o KAM-105 |

#### Definition of Done

| # | Linha | Estado | Evidência |
|---|---|---|---|
| 1 | Todos os Critérios de Aceitação satisfeitos e demonstráveis | **não satisfeito** | Dos sete: **4 satisfeitos** (1, 4, 5, 6) e **3 parciais ou não satisfeitos** (2, 3, 7). Os três dependem da **D1**, e nenhum se resolve neste ramo |
| 2 | Sem segredos em código, estado de IaC ou logs; estado de IaC cifrado | **parcial** | **A primeira metade está medida:** `scan_secrets tree` → **0** sobre 1606 ficheiros; a chave privada do WireGuard **não** está no `wg0.conf` versionado — entra no arranque do cofre, pela referência (`infra/modules/host-base/cloud-init.yaml.tftpl`), e o que o repositório tem é um `wg0.conf.modelo` sem `PrivateKey`. **A segunda não se demonstra: não há estado.** Nenhum ambiente foi aplicado, pelo que não existe ficheiro de estado para cifrar. A configuração da cifra está escrita e **comentada** em `infra/envs/*/estado.tf`, com a razão: *onde* fica o estado é alojamento, logo ADR-008, logo D1. Estado: **NÃO VERIFICADO**. O `.gitignore` já exclui `infra/envs/*/.terraform/`, o estado e os planos |
| 3 | Dados: `dev`/`staging` sintéticos; `prod` sem dados reais (privacidade e ADR-008) | **satisfeito** | Os três ambientes têm `dados.classe: synthetic`, verificado pelo gate 2 contra a matriz (critério 1). E não é só o valor de hoje: o mecanismo do critério 4 recusa a passagem a `real` sem a decisão D1 e sem `apd_ref`, pelo que `prod` com dados reais deixou de ser uma edição de uma linha. **Uma tensão do documento-fonte, nomeada e não resolvida:** a linha «Meta» do doc 09 §6 prevê, para `staging`, «na semana 1–3, 1–3 números **+244 reais**» para o *spike* de coexistência (H3) — e um +244 real é dado pessoal, o que contraria a linha «Dados» da mesma tabela. A `ENVIRONMENTS.md` §5.1 reproduz a cláusula (a primeira versão deixava-a cair) e devolve a pergunta ao *spike* H3 e ao parecer: declarar a excepção aqui era decidir que `staging` pode ter dados pessoais, o que atravessa o ADR-008, a Lei 22/11 e a **D5** |
| 4 | Dependências de IaC fixadas por versão/hash; licenças permitidas | **satisfeito** | **Versão exacta e não gama:** `required_version = "1.10.6"` em `infra/envs/*/versoes.tf` — uma gama deixava a versão do CI divergir da de quem desenvolve. Medido: `tofu version` na imagem `ghcr.io/opentofu/opentofu:1.10.6` → `OpenTofu v1.10.6`. **Licença CONFIRMADA da fonte primária:** o `LICENSE` na raiz de `opentofu/opentofu` (ramo `main`, lido a 2026-11-02) diz «Mozilla Public License, version 2.0», e `MPL-2.0` está em `../ci/licenses.yaml` `permitidas`. **Não há *provider* fixado porque não há *provider*** — `required_providers` está vazio (ADR-L007 §5), e é essa ausência que faz `tofu init -backend=false` e `tofu validate` correrem **offline**. A metade do *hash* (`.terraform.lock.hcl`) aplica-se ao primeiro `provider-<nome>` real |
| 5 | Custo por ambiente visível (ADR-018) | **não satisfeito** | As **etiquetas** estão definidas e verificadas (critério 7), mas «visível» exige um número e não há nenhum: zero cotações pedidas. `custo.mensal_usd` é `null` nos três ambientes, com a razão escrita no próprio ficheiro e em `infra/ENVIRONMENTS.md` §6 |
| 6 | Documentação actualizada: `infra/README.md` com o procedimento de «host novo em 30 min» (insumo de RB-K08) | **satisfeito** | `infra/README.md` §5: os seis passos (do `init` ao `destroy`), a tabela do que conta para os 30 min e do que não conta (o Compose é KAM-076, o restauro é outro item do orçamento de RTO), e onde registar a mediana. Abre com o aviso de que **o número não foi medido** e fecha com o que falta ao procedimento — o módulo de fornecedor que não existe e os subcomandos do Doppler marcados NÃO VERIFICADO em `../ops/runbooks/secrets-export.md` §7 |

#### As perguntas que ficam com o fundador

| # | Pergunta | Porque não é de quem executa |
|---|---|---|
| 1 | **D1** — fornecedor e região de alojamento | Acto do fundador. Bloqueia os critérios 2, 3 (metade) e 7, e as linhas 1, 2 e 5 do DoD |
| 2 | Um fornecedor **sem identidade federada (OIDC)** é aceitável? | `infra/PORTABILIDADE.md` §3: a única classe de recurso sem equivalente portátil. Aceitá-lo exigiria emendar o ADR-L007 §4a, que proíbe chave estática |
| 3 | A forma de uma referência de decisão D1 | ***Proposta*** deste ticket porque nenhuma existia; quem decidir a D1 pode querer outra |
| 4 | O critério 1 diz «7 linhas» e o doc 09 §6 tem **8** | Seguiu-se a letra do critério e a oitava ficou registada fora do conjunto verificado. **Alterar um critério de aceitação não é acto de quem o executa** |

---

## KAM-076 — Compose de produção do conjunto reduzido e redes isoladas

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 0 |
| Tipo | feature |
| Prioridade | P0 |
| Estimativa | L |
| Dependências | KAM-075 |
| Bloqueia | KAM-078, KAM-079, KAM-080, KAM-084, KAM-187, KAM-242, KAM-249, KAM-260, KAM-270, KAM-273, KAM-285, KAM-293 |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../docs/tecnica/09_Topologia_Operacao_Escala.md` (§3, §4, §20), `../docs/tecnica/08_Seguranca_Conformidade.md` (§4.4, §4.8), ADR-002, ADR-005, ADR-006, ADR-009, ADR-014, ADR-018, ADR-019 |

### Contexto
O doc 09 §3 revê a topologia do doc 11: 13 serviços não cabem em 32 GB com Langfuse v4 (≈ 42 GB). O Piloto corre o **conjunto reduzido** (≈ 18,6 GB, ESTIMATIVA; 58% de 32 GB). Saem Langfuse (ADR-018), Nominatim e vitrine (Clusters), Typebot e n8n (ADR-002, licenças) e MinIO (ADR-014); entra `onboarding-web` (ADR-019). Versões do doc 09 (a reconfirmar na execução, 2026-10-08): Hono 4.13.x em Node 24 LTS, LangGraph 1.2.x como biblioteca, Chatwoot v4.18, Medusa v2.21.x, PostgreSQL 18.6 com pgvector 0.8.7 e pg_trgm, LiteLLM ≥ 1.83.0, SeaweedFS 4.48 (ou S3 gerido, D6).

### Objectivo
Entregar o Compose de produção (e o de *staging*, com as mesmas imagens) do conjunto reduzido, em quatro redes isoladas, com contentores endurecidos e limites de recursos, pronto para receber KAM-078/079/080.

### Critérios de Aceitação
- [ ] `docker compose config` lista exactamente os serviços do conjunto reduzido; um teste de CI falha se `langfuse`, `nominatim`, `typebot`, `n8n`, `storefront` ou `minio` surgirem no ficheiro de produção.
- [ ] 100% das imagens referenciadas por `@sha256:` (nenhuma por tag); teste de CI falha caso contrário. O perfil `staging-obs` (Langfuse v4, dados sintéticos) só existe em *staging* e não arranca com `kamba_data_class=real`.
- [ ] Redes `edge`, `app`, `data`, `ops`: de um contentor em `data` qualquer ligação externa falha; de `app` só têm êxito `graph.facebook.com`, o FQDN do facilitador e os FQDN de LLM/STT autorizados, e as restantes são bloqueadas e registadas (script de teste com 10 destinos).
- [x] Todos os contentores com sistema de ficheiros só de leitura, utilizador não-root, `mem_limit` e `cpus`; a soma dos `mem_limit` ≤ 80% da RAM do *host* (≤ 25,6 GB em 32 GB). *(Evidência: a tabela de verificação deste bloco; reconferido a 2026-12-22: `compose_prod lint` sem achados e `canario` 105 de 105; `supply_chain runtime` conforme.)*
- [ ] GWY e *workers* AGR com 2 réplicas e `/healthz`; no exterior só 443 e a porta UDP do WireGuard estão abertas (*scan* externo); Medusa admin e Grafana só por VPN.
- [ ] Teste de compatibilidade Valkey em *staging* (BullMQ do *outbox*, Sidekiq do Chatwoot, eventos/cache do Medusa) passa; se falhar, regressa-se a Redis e abre-se D12 sobre a licença. Resultado registado em ADR-P09.
- [ ] Se D6 = SeaweedFS: ensaio de *multipart*, URL assinada com TTL ≤ 5 min e *object lock*; falha → S3 gerido (resultado em `../docs/tecnica/evidencia/`).
- [x] Flags de licença verificadas: `rbac`/`auth-oidc` do Medusa, `enterprise/` do Chatwoot e `ee/` do Langfuse inactivos. *(Evidência: a tabela de verificação deste bloco; reconferido a 2026-12-22 por leitura: `DISABLE_ENTERPRISE: "true"` e `LANGFUSE_EE_LICENSE_KEY: ""` nos compose, e o Medusa não está neles.)*

### Detalhes Técnicos
- **Componentes:** GWY, AGR, HND, COM, LLM, STO, EVT, onboarding-web, Postgres, proxy TLS (Caddy ou Traefik), proxy de saída com allowlist de FQDN. Bases separadas `platform`, `medusa`, `chatwoot`; RLS é de KAM-004.
- **Limites propostos (ESTIMATIVA, ≈ 1,25× o doc 09 §4.2):** GWY 2×0,25 GB; AGR 2,5; Chatwoot 5 (mínimo oficial 4 GB, Sidekiq pode exceder 1 GB, INDÍCIO); Medusa 2,5 (mínimo oficial 2 GB); `onboarding-web` 0,75; Postgres 5; Valkey 0,75; LiteLLM 2; STO 1; monitorização 2; SO e proxies 1,5. Soma ≈ 23,5 GB. Ajustados em KAM-084.
- Chatwoot web exposto em 443 (operadores e PMEs); Medusa admin e Grafana só por VPN. O Chatwoot recebe espelho por inbox de tipo API; nunca fala com a Meta (GWY é o único endpoint).
- `release.lock` (lista de *digests*) é a única fonte do Compose; não há *pip/npm install* em arranque; Node 24 LTS (o intervalo de Node aceite pelo Medusa é NÃO VERIFICADO: confirmar em `engines`).

### Testes Requeridos
- Contrato do Compose (denylist, *digests*, limites, utilizador, FS só de leitura) e testes de rede (*default-deny*).
- *Smoke* de arranque a frio: todos os `healthz` verdes em ≤ 5 min; *scan* de portas externo.
- Compatibilidade Valkey e (condicional) SeaweedFS em *staging*.

### Definition of Done
- [ ] Todos os Critérios de Aceitação satisfeitos e demonstráveis.
- [ ] Dependências por *digest*; licenças e lista de bloqueio respeitadas (sem MinIO, sem `langgraph-api`, LiteLLM ≥ 1.83.0).
- [ ] Egress *default-deny* provado; sem segredos em imagens, Compose ou logs.
- [ ] Consumo em repouso medido e registado (comparação com 18,6 GB fica em KAM-084).
- [ ] Dois revisores (infraestrutura que toca segredos e isolamento); documentação e ADR-P09 actualizados.

### Handoff para Claude Code
```text
És o executor do ticket KAM-076 da KAMBÁ (plataforma WhatsApp-native de comércio conversacional para Angola).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-076), docs/tecnica/09_Topologia_Operacao_Escala.md (§3, §4, §20),
docs/tecnica/08_Seguranca_Conformidade.md (§4.4, §4.8) e specs/01_Engineering_Standards_e_Handoff.md.
Objectivo: Compose de produção do conjunto reduzido com redes edge/app/data/ops e contentores endurecidos.
- Serviços: GWY x2, AGR workers x2, Chatwoot, Medusa, onboarding-web, Postgres 18.6, Valkey (a validar), LiteLLM, STO, proxy TLS, proxy de saída, monitorização.
- Proibido em prod: Langfuse, Nominatim, Typebot, n8n, vitrine, MinIO (teste de denylist).
- Imagens só por @sha256 via release.lock; FS só de leitura; não-root; limites propostos; egress default-deny.
- Escreve os testes de rede e o teste de compatibilidade Valkey; não decidas D1/D6, usa as flags.
Não expandas escopo: TLS/edge real é KAM-077, backups KAM-079, alertas KAM-080. PR com o template da §7.
```

### Verificação dos Critérios de Aceitação

Treze caixas — 8 critérios e 5 linhas de DoD —, **3 marcadas (critérios 1, 4 e
8) e 10 vazias ou parciais**. Nenhuma fica sem razão escrita, e **cada uma das
dez nomeia o seu credor** na última coluna — porque uma caixa vazia sem credor
é trabalho que ninguém reclama. Quatro dos credores não são de quem executa: a
**D6** (critério 7), a **D12** (critério 6), a **D1** (metade do critério 5,
pelo *scan* externo) e a inversão **KAM-078 → KAM-076** do `release.lock`
(critério 2). Os comandos e os números
estão em [`../docs/evidencia/KAM-076.md`](../docs/evidencia/KAM-076.md).

> **O que o `release.lock` bloqueia, dito de uma vez.** Os «Detalhes Técnicos»
> deste bloco dizem «`release.lock` (lista de *digests*) é a única fonte do
> Compose». O `release.lock` é produzido pelo **KAM-078**, que **depende deste
> ticket**: hoje não há *digest* publicado de nenhuma imagem nossa, e escrever
> um era inventar um número. É isso, e não falta de trabalho, que deixa o
> critério 2 por cumprir para os **cinco serviços nossos** — as nove referências
> a imagens de terceiros vêm todas por `@sha256:`.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | `docker compose config` lista exactamente o conjunto reduzido; um teste de CI falha se `langfuse`, `nominatim`, `typebot`, `n8n`, `storefront` ou `minio` surgirem no ficheiro de produção | **satisfeito** | `docker compose config --services` → **13** serviços; **14** com `--profile sto-proprio` (o `seaweedfs`, atrás de perfil porque a **D6** está aberta). «Exactamente» exige **dois sentidos**, e um teste que só leia o compose sabe o que *está* lá e não o que *devia* estar: o outro lado é `infra/compose/conjunto-reduzido.yaml`, com cada serviço `presente`, `pendente` (com ticket e razão) ou `proibido` (com ADR). `cd tools && python -m compose_prod --root .. lint` → **0 achados**, «14 serviços, 14 presentes e **5 PENDENTES**, 6 nomes proibidos, 4 destinos na allowlist, 13 regras» — os pendentes são impressos em voz alta porque um verde sobre um conjunto a que faltam cinco serviços não é o mesmo verde. **A *denylist* lê o texto todo** e não só os nomes dos serviços: um `minio` num volume ou um `n8n` numa variável de ambiente conta (dois casos de canário fazem exactamente isso); comentários saltam-se, pela razão do `lint_arch/medusa.py` — um *lint* que falhasse por se documentar a regra proibia documentá-la. **Nos dois sentidos:** `compose_prod canario` → **45 de 45** casos a morder, a exercitar **13 de 13** regras, e três deles são a *denylist* (`minio` num volume, um serviço `langfuse`, um `N8N_WEBHOOK_URL`) | — fecha neste ramo |
| 2 | 100% das imagens por `@sha256:` (nenhuma por tag); o perfil `staging-obs` só existe em *staging* e não arranca com `kamba_data_class=real` | **parcial** | **A segunda metade está satisfeita e medida.** O `langfuse` só existe em `docker-compose.staging.yml`, atrás do perfil `staging-obs`, e a regra `denylist` falha se o nome aparecer no ficheiro de produção; `staging-obs-com-dados-reais` falha se `kamba_data_class` valer `real` em *staging*, e `langfuse-sem-perfil` falha se o serviço estiver solto. As três têm caso de canário. As imagens de *staging* são **as mesmas** de produção, verificado por `staging-com-outras-imagens` (compara *digest* a *digest*). **A primeira metade não:** as **nove referências** a imagens de terceiros vêm por `@sha256:` (nove `image:`, oito imagens distintas — o Chatwoot conta duas vezes), com o *digest* lido da fonte e registado em `ci/supply-chain/imagens.yaml`; os **cinco serviços nossos** vêm por `build:`, pela inversão do `release.lock` dita acima. O que está verificado para esses cinco: a imagem de base de cada `Dockerfile` vem por *digest* e consta do inventário, e nenhum instala em arranque (`supply_chain imagens` e `runtime`, conformes). A regra `imagem-nao-resolvida` **já está escrita e com canário**, pelo que uma variável sem omissão com *digest* falha o *gate* no dia em que alguém tentar o atalho. `../docs/evidencia/KAM-076.md` §5 | **KAM-078** (produz o `release.lock`, e depende deste ticket) |
| 3 | Redes `edge`, `app`, `data`, `ops`: de `data` qualquer ligação externa falha; de `app` só têm êxito `graph.facebook.com`, o FQDN do facilitador e os FQDN de LLM/STT autorizados, e as restantes são bloqueadas **e registadas** (script com 10 destinos) | **parcial** | **O mecanismo está inteiro e medido; faltam dois destinos que não têm dono.** `cd tools && python -m compose_prod --root .. egress-dez` → **«10 destinos, 4 permitidos e 6 recusados, todos com o veredicto esperado e cada recusa registada»**, contra o `proxy-saida` do **próprio** compose de produção e as quatro redes de verdade. **De `data`:** dez destinos, dez vezes `gaierror` — não é *timeout*, **o nome não resolve**; numa rede `internal: true` para o DNS também, e isso mediu-se (`../docs/evidencia/KAM-076.md` §2). **De `app`:** os quatro da allowlist devolveram `200 Connection established` e os seis restantes **403**. **E o guião mudou por causa da revisão:** exigia «não-403» nos permitidos, e um **503** não é 403 — pelo que um destino que o proxy **não alcança** contava como permitido (a revisão viu exactamente isso no `graph.facebook.com`, por cache de DNS fria). Hoje exige **200**, distingue «inalcançável» de «recusado», e declara-se **INCONCLUSIVO** se nenhum permitido for alcançado; e a causa fechou-se com `preresolve_hostnames` na configuração do Envoy. **A `edge` passou a ser sondada também:** tem saída livre e não registada — **10 de 10 destinos abertos**, por desenho, porque é dela que o proxy sai — e deixou de ficar a parecer fechada por não ser medida; quem garante que não se espalha é a regra `servico-em-edge`. **E registadas** — a metade que se esquece: 10 linhas de `access_log` em JSON, com autoridade, método e veredicto, e nunca corpo. **Os dois que faltam, e porquê:** o **FQDN do facilitador** é CONFIRMADO (`E2` §1.2) mas **nenhum serviço do repositório o declara** — não há `services/pay/`, o adaptador é o **KAM-056** —, e um destino na allowlist sem dono é o contrário de negar por omissão, além de ser transferência sem `apd_ref` (KAM-069); o **FQDN de STT** não existe porque **nenhum provedor de STT está escolhido**. O guião testa os dois **como bloqueados**, com a razão no relatório, em vez de os dar por cumpridos | **KAM-056** (FQDN do facilitador, com dono) e a escolha de provedor de **STT** |
| 4 | Todos os contentores com FS só de leitura, utilizador não-root, `mem_limit` e `cpus`; a soma dos `mem_limit` ≤ 80% da RAM (≤ 25,6 GB em 32 GB) | **satisfeito** | **FS só de leitura:** os 14 serviços, verificado pelo `supply_chain runtime` que já o exige em todos os compose do repositório — «42 serviço(s) de compose só de leitura», conforme. Não se duplicou a regra aqui de propósito (duas mensagens para o mesmo defeito divergem com o tempo). **Não-root:** regras `utilizador-por-omissao` e `utilizador-root`, com caso de canário cada. **Limites:** `sem-limite-de-memoria` e `sem-limite-de-cpu`, idem. **E as capacidades:** toda a pilha corre com `cap_drop: ALL`, e a regra `capacidade-acrescentada` falha se um serviço acrescentar uma capacidade que não esteja nomeada no *lint* com a razão — nasceu nesta execução, porque há **uma** excepção e ela foi medida: o `/usr/bin/caddy` traz `cap_net_bind_service=ep` como capacidade de **ficheiro** e com `cap_drop: ALL` o kernel recusa **executar** o binário (`exec: operation not permitted`, com e sem `no-new-privileges`). Concede-se `NET_BIND_SERVICE` — a única da pilha — **e** o Caddy escuta em 8443, acima de 1024, para que ela nunca seja exercida; a porta externa continua 443. **A soma, e a correcção que a revisão adversarial forçou:** o `mem_limit` do compose é **por contentor** e o `deploy.replicas` é honrado fora de swarm (medido: `docker compose config` resolve o `gwy` com `replicas: 2` e um `mem_limit` próprio). A primeira versão punha o total do bloco em **cada** réplica e somava-o **uma** vez: o GWY reservava 2×512 MiB onde o bloco propõe «2×0,25 GB», e o conjunto passava o tecto em **922 MiB** com o *lint* a zero achados. Corrigido: o manifesto declara `replicas` e `memoria_mib` é o **total do serviço**; o `gwy` passa a `256m` e o `agr` a `1280m`. **A reserva real é 20 736 MiB (20,25 GiB) para os 14 presentes**, lida do compose resolvido com `mem_limit × replicas`, e **24 064 MiB = 23,50 GiB** com os cinco `pendente` — que se contam, porque um conjunto que só cabe por lhe faltar metade dos serviços não cabe. Tecto: **26 214 MiB** (80% de 32 GiB). A soma reconcilia **exactamente** com os «≈ 23,5 GB» do bloco, repartida pelos serviços que o compose tem de facto (Chatwoot em dois contentores, o COM a sair do orçamento do Medusa, o `worker-canal` da linha «SO e proxies»), e há um teste que prende os dois números (`test_a_soma_dos_limites_reconcilia_com_os_23_5_gb_do_bloco`). **`memoria-divergente`** falha se `mem_limit × replicas` discordar do total do manifesto, e **`replicas-divergentes`** se as réplicas discordarem — para que a soma não meça outra pilha. **E o tecto deixou de ser editável numa linha:** a revisão mediu que subir `fraccao_maxima_pct` de 80 para 95 punha o *lint* verde, porque os dois lados da comparação vinham do mesmo ficheiro que a regra lê; hoje os números do critério estão **em código** e o manifesto tem de concordar com eles (`tecto-alterado`). **Os limites continuam ESTIMATIVA**, como o bloco os marca; medi-los sob carga é o **KAM-084** | — fecha neste ramo |
| 5 | GWY e *workers* AGR com 2 réplicas e `/healthz`; no exterior só 443 e a porta UDP do WireGuard; Medusa admin e Grafana só por VPN | **parcial** | **As réplicas e o `/healthz`:** `deploy.replicas: 2` no `gwy` e no `agr`, com a sonda a chamar `/healthz`; regras `sem-duas-replicas` e `healthcheck-sem-healthz`, com caso de canário cada, e `sem-healthcheck` para todos os serviços. **E as sondas foram verificadas contra a imagem, uma a uma** — uma sonda que não corre deixa o contentor `unhealthy` para sempre e, com `depends_on: service_healthy`, bloqueia a pilha: a imagem do Envoy **não tem `curl` nem `wget`** e duas das minhas sondas estavam erradas (`../docs/evidencia/KAM-076.md` §8.4). **As portas, por leitura:** só o `proxy-tls` tem `ports:`, e só `443:8443` — porta **externa** 443, que é a que o critério nomeia; a interna é 8443 pela capacidade de ficheiro do binário do Caddy, explicada abaixo; a regra `porta-publicada` tem **dois** casos de canário (outro serviço a publicar, e o proxy a publicar uma porta que não é 443). **O que falta:** o ***scan* externo não foi corrido** — é o KAM-077 por fronteira deste bloco, e exige um *host* a sério, que depende da **D1**. **E o «só por VPN» é hoje uma sentinela:** nem o `medusa` nem o `grafana` estão no compose (o primeiro não tem imagem publicada, KAM-042; o Grafana é **AGPL-3.0**, que o `../ci/licenses.yaml` nega, KAM-080). A regra `admin-sem-vpn` **vê zero serviços** e dispara no dia em que um deles nascer com `ports:` — e o canário prova que dispara, fazendo nascer um Grafana com porta publicada. É a forma do `_rotas_internas_do_com` do `lint_arch/medusa.py`, e está nomeada como sentinela em vez de dada por cumprida | **KAM-077** (*scan* externo, que depende da **D1**/KAM-105); o «só por VPN» é sentinela até o KAM-042 e o KAM-080 trazerem o Medusa e o Grafana |
| 6 | Teste de compatibilidade Valkey em *staging* (BullMQ do *outbox*, Sidekiq do Chatwoot, eventos/cache do Medusa) passa; se falhar, regressa-se a Redis e abre-se D12. Resultado registado em ADR-P09 | **parcial** | Registado em [`../docs/adr/ADR-L009-ensaio-da-valkey.md`](../docs/adr/ADR-L009-ensaio-da-valkey.md). **O ensaio está incompleto, e por isso nada muda:** a **D12 continua aberta** e a ADR-P09 continua **proposta**. Dos três consumidores: **BullMQ CONFIRMADO** — a suite `tests_eventos` do *gate* 8 corre o publicador contra uma **Valkey 9.1.2 real** fixada por *digest*, e não contra uma fila em memória (20 testes, 19 verdes); **Sidekiq apenas INDÍCIO** — o `docker-compose.chatwoot.yml` já aponta o Chatwoot e o Sidekiq para uma Valkey e o spike do KAM-019 correu essa pilha, o que mostra que o **Rails** fala com ela, e **ninguém mediu o Sidekiq a processar um trabalho**; **Medusa NÃO APLICÁVEL** — o Medusa do Piloto usa módulos de event bus e cache **em memória** (`spikes/medusa-d3/contentor.py`), e o bus canónico é o EVT (ADR-009), pelo que não há nada a ensaiar. **Não se executou a segunda metade do critério** («se falhar, regressa-se a Redis»): o ensaio não *falhou* — ficou incompleto, e regressar trocaria BSD-3 por RSAL/SSPL sem medição que o justificasse. O que o ticket entrega é a **forma** da decisão: serviço `queue` (nem `redis` nem `valkey`), imagem e cliente por variável — fechar a D12 é mudar duas variáveis, não editar código. **E um achado:** o 20.º teste daquela suite está **vermelho**. Se é pré-existente fica **NÃO VERIFICADO**: a tentativa de controlo numa árvore pristina de `publico/main` falhou **sete ou mais** testes por lhe faltar o ambiente, logo não distingue nada — e isso está escrito em `../docs/evidencia/KAM-076.md` §4.2 em vez de a conclusão ficar de pé. O que **está** confirmado é que nenhum dos 29 ficheiros deste diff está em `db/` ou `services/com/`, pelo que o diff não pode ter quebrado a suite (`db/` é fronteira com o KAM-044). **E um achado sobre a letra do critério, que é o que torna esta caixa devolvível e não falhada:** ele tem ramo para «passa» e ramo para «falha» («se falhar, regressa-se a Redis e abre-se D12») e **nenhum para «incompleto»**, que foi exactamente o que aconteceu. Executar o ramo da falha trocaria BSD-3 por RSAL/SSPL sem medição que o justificasse; executar o da passagem promoveria dois indícios a facto. O que o ticket entrega em vez disso é a **forma** da decisão, e é ela que a torna uma *flag* e não uma reescrita: o serviço chama-se `queue` e não `redis` nem `valkey`, a imagem é `${KAMBA_QUEUE_IMAGE}` e o cliente `${KAMBA_QUEUE_CLI}` — fechar a D12 em qualquer dos sentidos é mudar duas variáveis de ambiente, e nenhum módulo do repositório sabe qual das duas corre. **E a caixa fecha com a decisão tomada, não com a pergunta em aberto:** a sessão que orquestra relatou que **o fundador deferiu — fica a *flag*, a omissão em Valkey mantém-se e a D12 não fecha agora** (decisão relatada por essa sessão, não lida por mim no registo da Carta §4.2, que não se toca aqui). A razão da deferição fica escrita porque é ela que justifica uma decisão de licença não ter bloqueado um PR: o `${KAMBA_QUEUE_IMAGE}`, o `${KAMBA_QUEUE_CLI}` e o nome neutro `queue` tornam a troca para Redis **um valor de ambiente e não uma reescrita**, e não há produção para afectar enquanto a **D1** não decidir o alojamento. **Não é uma dispensa:** a caixa fica devolvida, com o decisor nomeado e o custo de a reverter medido em **uma variável**. A D12 continua aberta nos dois ficheiros de licença (`../ci/licenses.yaml` e `../ci/supply-chain/licencas.yaml`), onde o Redis e a Valkey seguem os dois `pendentes_de_decisao` — verificado, e de propósito não alterado | **o fundador** (D12, **deferida**). O que falta medir está em ADR-L009 §5, e o «em *staging*» depende da **D1** |
| 7 | Se D6 = SeaweedFS: ensaio de *multipart*, URL assinada com TTL ≤ 5 min e *object lock*; falha → S3 gerido | **parcial** | **Fecha por citação e não por ensaio novo — e não fecha por inteiro, porque o relatório citado traz uma marca que não se promove aqui.** O **KAM-011** mediu as três capacidades contra SeaweedFS 4.48 e registou-as em [`../docs/evidencia/KAM-011-seaweedfs.md`](../docs/evidencia/KAM-011-seaweedfs.md): ***multipart*** §3.1, «1 abertura, 2 partes, 1 fecho; sha256 idêntico» (**CONFIRMADO**); **URL assinada** §3.2, TTL de 60 s — dentro do ≤ 5 min que o critério pede — com **200 antes e 403 depois de 65 s** esperados a sério, mais 403 com a chave trocada e 403 com a chave errada (**CONFIRMADO**); ***object lock*** §3.3, *bucket* com `object-lock-enabled` 200, `PUT` COMPLIANCE 200 com `x-amz-version-id`, `GET ?retention` 200 em COMPLIANCE, **`DELETE` da versão retida 403** e `GET` depois 200. **Este terceiro é INDÍCIO e não CONFIRMADO**, e o próprio §3.3 escreve o que a sonda não prova: que a retenção sobreviva a um reinício (os dados estavam em `tmpfs`), que não se contorne **fora da API S3** (o *filer* e os volumes não foram atacados), o modo `GOVERNANCE`, o *legal hold*, a expiração, e o comportamento com mais de um nó. WORM a sério é Clusters (`../docs/tecnica/08` §6). **E a premissa continua aberta:** «Se D6 = SeaweedFS» — a **D6** não está decidida, e o *Handoff* deste bloco manda «não decidas D1/D6, usa as *flags*». A *flag* é a do Compose: o `seaweedfs` está atrás do perfil **`sto-proprio`**, pelo que uma pilha levantada sem ele não o traz. Não se levantou nada de novo, porque repetir o ensaio do KAM-011 não decidiria a D6. **Uma afirmação minha corrigida pela revisão adversarial:** eu tinha escrito «uma pilha com `KAMBA_STO_MODO=s3-gerido` não o levanta», e era verdadeiro por vacuidade — `grep -rn KAMBA_STO_MODO` devolvia só comentários, **nada lia a variável** | **o fundador** (D6). A profundidade WORM é Clusters (`../docs/tecnica/08` §6) |
| 8 | Flags de licença verificadas: `rbac`/`auth-oidc` do Medusa, `enterprise/` do Chatwoot e `ee/` do Langfuse inactivos | **satisfeito** | **Medusa:** já tinha *lint* próprio do KAM-042 — `tools/lint_arch/medusa.py` cobre **cinco** *flags* (as três do critério mais `MEDUSA_FF_RBAC` e `MEDUSA_FF_RBAC_FILTER_FIELDS`), com treze canários. Não se duplicou. **Chatwoot:** `DISABLE_ENTERPRISE: "true"` nos dois contentores (web e Sidekiq), verificado pela regra `flag-de-licenca`, com caso de canário. **Langfuse:** `LANGFUSE_EE_LICENSE_KEY` vazia, de propósito e não por omissão, e o serviço só existe em *staging*. **E a licença foi relida na versão que corre, não herdada:** o `LICENSE` da v4.74.0 lista **quatro** pastas `ee/` e o `E4` §2.8 (v4.55.0) lista **três** — junta-se `packages/shared/src/server/ee/`. A diferença está registada em `../ci/supply-chain/licencas.yaml`. **Um extra que o bloco pede noutro sítio e aqui se verifica também:** o Chatwoot **não** tem `WHATSAPP_APP_ID`, `WHATSAPP_CONFIGURATION_ID` nem `WHATSAPP_APP_SECRET` (ADR-001: o GWY é o único endpoint), com regra `chatwoot-fala-com-a-meta` e canário | — fecha neste ramo |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Todos os Critérios de Aceitação satisfeitos e demonstráveis | **não satisfeito** | Dos oito: **3 satisfeitos** (1, 4, 8), **4 parciais** (2, 3, 5, 6) e **1 não satisfeito** (7). Nenhum dos cinco se resolve neste ramo: dependem da **D6**, da **D12**, da **D1** e da inversão **KAM-078 → KAM-076** | os cinco credores dos critérios 2, 3, 5, 6 e 7 |
| 2 | Dependências por *digest*; licenças e lista de bloqueio respeitadas (sem MinIO, sem `langgraph-api`, LiteLLM ≥ 1.83.0) | **parcial** | **A metade das licenças e da lista de bloqueio está satisfeita e medida:** `supply_chain licencas` → conforme, «27 componentes (18 permitido, 2 pendente_de_decisao, 6 bloqueado, 1 nao_adoptado)»; sem MinIO (também proibido pela *denylist* do critério 1), sem `langgraph-api`, e o LiteLLM é **v1.104.2**, acima do piso 1.83.0 e fora de {1.82.7, 1.82.8}. As quatro licenças novas foram **lidas** e não herdadas — e uma armadilha ficou registada: a primeira leitura da licença do Envoy «dentro da imagem» apanhou o `copyright` do pacote Debian `adduser`, que é **GPL**, e dá-la como licença do Envoy marcava um componente Apache-2.0 como GPL (`../docs/evidencia/KAM-076.md` §7). **A metade dos *digests* não**, pela razão do critério 2 | **KAM-078** (a metade dos *digests* dos nossos serviços) |
| 3 | Egress *default-deny* provado; sem segredos em imagens, Compose ou logs | **parcial** | **O egress está provado e medido** (critério 3), com a ressalva dos dois destinos sem dono. **Sem segredos:** `scan_secrets tree` limpo, e nenhum valor de segredo está nos dois ficheiros — todos entram por `${...:?}`, que faz o compose **recusar-se a arrancar** sem eles em vez de arrancar com uma chave vazia. O proxy de saída registra autoridade, método e veredicto e **nunca corpo**; o Caddy registra em JSON sem corpo nem cabeçalhos. **O que não se demonstrou:** «sem segredos em **imagens**» exige SBOM e varrimento de camadas por imagem, que é o **KAM-078** — e está NÃO VERIFICADO, como o próprio `ci/supply-chain/imagens.yaml` já diz nas razões de `cosign: por_apurar` | **KAM-078** (SBOM por imagem e varrimento de camadas) |
| 4 | Consumo em repouso medido e registado (comparação com 18,6 GB fica em KAM-084) | **parcial** | **Medido: 637 MiB (0,62 GiB) em repouso**, com **sete** contentores `healthy` — `litellm` 469,6, `seaweedfs` 64,3, `postgres` 45,4, `proxy-saida` 20,6, `prometheus` 18,9, `proxy-tls` 11,1, `queue` 7,2 —, contra 11 008 MiB de limites declarados para esses sete (**5,8%**). Tabela e comandos em `../docs/evidencia/KAM-076.md` §9. **Não é o conjunto todo:** faltam os cinco nossos (exigem `node`/`pnpm`, que não existem no `PATH` desta máquina, ADR-L001), o Chatwoot e o Sidekiq (migrações do Rails, e são o maior consumidor declarado) e os cinco `pendente`. **E levantar a pilha apanhou dois defeitos que o `docker compose config` dava por válidos** (§9.1): o Caddy não executava com `cap_drop: ALL` — capacidade de **ficheiro** no binário, não a porta — e o LiteLLM recusava arrancar porque eu tinha copiado os nomes das variáveis do compose do KAM-030 e o `llm/litellm.config.yaml` gerado lê outros quatro. Os dois corrigidos e remedidos. A comparação com os ≈ 18,6 GB **é do KAM-084** por escrito no bloco | **KAM-084** (a comparação com os 18,6 GB, por escrito no bloco) e a construção dos nossos cinco serviços |
| 5 | Dois revisores (infraestrutura que toca segredos e isolamento); documentação e ADR-P09 actualizados | **parcial** | **Documentação:** `infra/README.md`, `tools/compose_prod/README.md`, esta secção e `../docs/evidencia/KAM-076.md`. **ADR-P09:** o resultado está em `../docs/adr/ADR-L009-ensaio-da-valkey.md`, com o estado honesto (ensaio incompleto, D12 aberta) — a ADR-P09 em si é uma **proposta** num documento de referência, e ratificá-la é acto do fundador. **Dois revisores:** uma revisão adversarial correu sobre este ramo e os achados estão no corpo do PR; a **segunda revisão humana** é do fundador e não de quem executa | **o fundador** (a segunda revisão humana e a ratificação da ADR-P09) |

#### As perguntas que ficam com o fundador

| # | Pergunta | Porque não é de quem executa |
|---|---|---|
| 1 | **D6** — SeaweedFS ou S3 gerido | **Fechada a 2026-12-05 por SeaweedFS** (decisão do fundador, `../docs/tecnica/00_Arquitectura_Solucao.md` §13.3, registada pelo KAM-257). Quando o KAM-076 entregou: decisão aberta, e era só a **decisão** que faltava: o **conteúdo** do ensaio que o critério 7 pede já está medido pelo KAM-011 — *multipart* e URL assinada CONFIRMADO, *object lock* **INDÍCIO** —, pelo que aquele critério passou a **parcial** por citação em vez de vazio. O compose já tem a *flag* (`sto-proprio`) para qualquer dos sentidos |
| 2 | **D12** — licença do Redis/Valkey | Decisão aberta, e o ensaio que a informava ficou **incompleto** (critério 6). O que falta medir está em ADR-L009 §5: o Sidekiq a processar um trabalho, e em *staging* — que depende da **D1** |
| 3 | **Um contexto exigido novo no *ruleset* para o compose de produção?** | Acrescentar um contexto exigido a `main` é alteração de regra de bloqueio. A medição e a recomendação estão em `../docs/evidencia/KAM-076.md` §10: **não criar** — as duas verificações já são *fail-closed* nos gates 2 e 6, e o ganho de um *job* próprio seria um nome no painel. **Não se mexeu em `.github/rulesets/` nem no `ci.yaml`** |
| 4 | ~~**Um teste vermelho no *gate* 8**~~ — **resolvido, e não há pergunta** | `test_mil_eventos_com_a_fila_parada_recuperam_sem_perder_nenhum` falhava **nesta máquina**. O **`gate 8` passou em CI** sobre este ramo, e é ele que corre aquela suite: logo não é pré-existente em `main`, não foi causado por este diff, e o que resta é a sensibilidade do teste a contenção — que fica nomeada em `../docs/evidencia/KAM-076.md` §4.2.1. **Não entra nenhum teste vermelho com este PR.** Fica como lição e não como achado: o controlo que eu montei era inválido, eu disse que era, e por isso a conclusão falsa não chegou a esta tabela |
| 5 | **A allowlist do proxy não é por serviço** — e é o defeito real mais importante que fica | A revisão adversarial mediu-o: o Envoy decide pelo `:authority` e **nunca pela origem**, pelo que qualquer contentor em `app` alcança os quatro FQDN. Os contratos por serviço (`infra/egress/*.yaml`, `services/*/egress.yaml`) dizem cada um «a aplicação na rede é do KAM-076», e este ticket aplicou a **união** deles, não a política por serviço. Fechá-lo exige RBAC do Envoy por IP de origem ou um *listener* por serviço — muda o desenho do proxy e pede revisão própria, pelo que vai como **recomendação com a medição** e não como implementação |
| 6 | **O facilitador e o STT sem dono** | O critério 3 nomeia-os como permitidos e **nenhum serviço os declara**. Abri-los na allowlist sem dono contraria a regra de negar por omissão do próprio repositório; o facilitador entra com o **KAM-056** e o STT quando houver provedor escolhido |

---

## KAM-077 — Alojamento, TLS, edge e WAF (D1, D12)

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 0 |
| Tipo | chore |
| Prioridade | P0 |
| Estimativa | M |
| Dependências | KAM-075, ext:KAM-105 |
| Bloqueia | KAM-188, KAM-261, KAM-574, KAM-593 |
| Responsável sugerido | Plataforma/SRE (com Responsável de Segurança) |
| Documentos de referência | `../docs/tecnica/09_Topologia_Operacao_Escala.md` (§3.2, §5), `../docs/tecnica/08_Seguranca_Conformidade.md` (§8.3, §13 N1/N2, §15), `../docs/tecnica/evidencia/E3_Regulatorio_Dados.md` (§2, §7), `../docs/tecnica/evidencia/E1_Meta_WhatsApp.md` (§5), ADR-008, D1, D12 |

### Contexto
A decisão D1 (KAM-105) escolhe entre Luanda (Raxio, Paratus, Angola Cables, Cloud Nacional) e JNB/CPT com procedimento APD; as cotações de Luanda e a latência Luanda↔JNB/Meta são NÃO VERIFICADAS (doc 09 §19). Alojar em Luanda **não** dispensa o procedimento APD (LLM, STT e Meta já são transferências). O proxy que termina TLS vê o corpo dos webhooks: um CDN/WAF é **subprocessador com acesso a conteúdo** (D12, ../docs/tecnica/08 §13 N1). A Meta exige HTTPS com certificado válido (autoassinado não suportado, CONFIRMADO) e validação de `X-Hub-Signature-256` sobre o corpo bruto.

### Objectivo
Pôr o *host* de produção no alojamento decidido em D1, com TLS válido, DNS, borda, regra de CDN/WAF decidida (D12), acesso administrativo por VPN e o `egress` com allowlist activo, mantendo `prod` sem dados reais até ao gate de go-live.

### Critérios de Aceitação
- [ ] O *host* de produção está no alojamento registado em KAM-105 (D1), com contrato, SLA, jurisdição do DC e 2.º local para backups arquivados em `provas/alojamento/` (entrada na pasta de provas, E3 req. 25).
- [ ] O GET de verificação do webhook devolve o *challenge* por HTTPS e `openssl s_client -verify_return_error` valida a cadeia; TLS ≥ 1.2; renovação automática testada (renovar em *staging* com validade encurtada).
- [ ] Decisão D12 (CDN/WAF) registada com dono e data: (a) CDN assumido como subprocessador e declarado na notificação, ou (b) caminho `/webhooks/*` directo à origem com *rate limit* na origem. Por omissão de construção, aplica-se (b) até parecer em contrário (*proposta*, ../docs/tecnica/08 §15).
- [ ] *Scan* externo: só 443 e a porta UDP do WireGuard; SSH por chave só via VPN; MFA no painel do fornecedor; acesso *break-glass* auditado.
- [ ] RTT medido de uma sonda em Luanda ao *host*, p50/p95 em 24 h, e do *host* a `graph.facebook.com`; tabela em `../docs/tecnica/evidencia/` (substitui os valores INDÍCIO do doc 09 §5.2).
- [ ] `prod` continua `kamba_data_class=synthetic`; o gate de go-live (D1 decidida, `apd_ref` por destino, parecer D9) está documentado com o seu estado (satisfeito ou não) e a data da última verificação.

### Detalhes Técnicos
- **Componentes:** proxy TLS (Caddy ou Traefik), proxy de saída, WireGuard, DNS; subprocessadores a registar em KAM-069 (alojamento, CDN, e-mail/SMS, sonda externa).
- A cotação e a escolha vêm de KAM-105; este ticket não escolhe fornecedor. Regra de trabalho do doc 09 §5.3: Luanda se cotação ≤ 2× JNB, VMs com SLA e 2.º local angolano; senão JNB/CPT com procedimento concluído.
- Backups também são alojamento (ADR-008): a localização de `repo1` é decidida aqui com KAM-079 e registada no inventário (N2: backups cifrados fora de Angola com chave em Angola, a confirmar por parecer).
- Ainda NÃO VERIFICADO: Postgres/objectos geridos em Luanda; entrega de SMS Unitel/Africell; timeout e *retry* exactos do webhook Meta.

### Testes Requeridos
- Verificação do webhook (GET e POST assinado/inválido) a partir do exterior; teste de renovação de certificado.
- *Scan* de portas e teste de egress (destino fora da allowlist bloqueado).
- Medição de RTT durante 24 h (script) e verificação de que o relatório contém números medidos, não estimados.

### Definition of Done
- [ ] Todos os Critérios de Aceitação satisfeitos e demonstráveis.
- [ ] Nenhum dado pessoal real em `prod` antes do gate; destinos registados no inventário com estado do `apd_ref` (ADR-008).
- [ ] Sem segredos em código/logs; MFA e VPN activos; revisão por dois (Plataforma e Segurança).
- [ ] D12 e D1 reflectidas no registo de decisões (`00_KAMBA_Carta.md` §4.2) com data.
- [ ] Documentação actualizada (alojamento, RTT, 2.º local).

### Handoff para Claude Code
```text
És o executor do ticket KAM-077 da KAMBÁ (plataforma WhatsApp-native de comércio conversacional para Angola).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-077), docs/tecnica/09_Topologia_Operacao_Escala.md (§3.2, §5),
docs/tecnica/08_Seguranca_Conformidade.md (§8.3, §15) e a decisão D1 produzida por KAM-105.
Objectivo: configurar TLS, DNS, borda, VPN e egress no host decidido por D1, sem escolher o fornecedor.
- Se KAM-105 ainda não decidiu D1, pára e di-lo: prepara só o staging com o módulo provider substituível.
- Webhook Meta: HTTPS válido, GET de verificação, POST com X-Hub-Signature-256 sobre o corpo bruto; caminho /webhooks/* directo à origem por omissão (D12).
- Escreve o script de medição de RTT (24 h) e o relatório com números medidos; marca NÃO VERIFICADO o que não medires.
- Mantém prod em kamba_data_class=synthetic; nunca ligues dados reais.
Não expandas escopo: pgBackRest é KAM-079, métricas KAM-080. Testes: verificação de webhook externa, scan de portas, egress. PR com o template da §7.
```

### Preparação (sem o mundo real)

**2026-11-25, coordenação do lote 24.** A D1 está em aberto — o KAM-105 pediu
**0** cotações e a linha A1 do `../docs/tecnica/evidencia/validacao/GoLive_Gate.md`
está em branco —, pelo que se seguiu o ramo do *handoff*: «prepara só o
*staging* com o módulo provider substituível». **Este ticket não fecha**:
**nenhuma das seis caixas de critério e nenhuma das cinco de DoD foi marcada**,
porque todas dependem do *host* real, do TLS real, do *scan* externo ou da RTT
medida. Não se escolheu fornecedor nem local; não se criou nenhum recurso; não
entrou nenhum serviço no compose; nenhuma lista de saídas mudou.

**O que ficou feito, com a evidência de cada um:**

| # | O quê | Para que critério | Evidência |
|---|---|---|---|
| 1 | **Sonda de RTT e relatório que recusa sair sem números medidos** — `../tools/borda/` (`rtt-medir`, `rtt-relatorio`, `rtt-verificar`). Mede o *handshake* TCP para a porta 443, resolve o nome antes do cronómetro, guarda as falhas como amostras; o relatório recusa uma série que não cubra 24 h **com medições com sucesso**, que tenha entre duas delas uma lacuna > 600 s (*proposta*), ou um conjunto a que falte uma das duas medições do critério (um alvo `graph.facebook.com` e outro), e sai sem o endereço do *host*; o `rtt-verificar` recalcula a tabela das amostras cujo `sha256` o relatório declara **e volta a aplicar as recusas com as 24 h do critério**. **O que não prova:** que as amostras foram medidas — amostras inventadas com a forma certa passam; a garantia dessa metade é a cadeia de custódia no repositório de provas | 5, e o 3.º Teste Requerido | Suite `tools/borda/tests`: **57 testes**, cobertura de ramos **99%** do pacote, medida com `coverage run --branch`; o caso `test_um_numero_mexido_a_mao_nao_sobrevive` escreve o «52» do doc 09 §5.2 por cima de um p95 medido e o `rtt-verificar` recusa-o, e o `test_verificar_reaplica_a_janela_do_criterio` recusa um relatório feito com a janela baixada a 1 h |
| 2 | **Regras `nftables` do *host*** no cloud-init do `host-base` (`/etc/kamba/firewall.nft` e o serviço `kamba-firewall`): `input` em `policy drop`, aberta ao mundo só na porta UDP do WireGuard e às respostas DHCPv6 da ligação local, SSH só pelo `wg0`, sem `flush ruleset` e sem cadeia no `forward` (o 443 é do Docker, e a metade «só 443» é a regra `porta-publicada` do `compose_prod`); o passo que as carrega é o primeiro do `runcmd` e **pára o arranque** se a tabela não ficar carregada. É a classe 3 de `../infra/PORTABILIDADE.md`, que o KAM-075 deixou a este ticket | 4 (a parte que não precisa de *host*) | `tools/borda/firewall.py` verifica as regras contra uma **lista fechada** das que aceitam, e a classe `TestMorde` tem um caso por propriedade partida e os oito que a primeira versão deixava passar; `nft -c -f` aceita as regras no `nftables` 1.1.3 (Debian 13) e 1.0.9 (Ubuntu 24.04), duas cargas seguidas funcionam e uma tabela alheia sobrevive às duas e ao `ExecStop` |
| 3 | **O caminho do *webhook* na borda estava errado, e foi corrigido.** O `../infra/compose/caddy/Caddyfile` encaminhava `/webhooks/*`, que o GWY não serve — o caminho dele é `/wa/webhook` (`../services/gwy/src/webhook.ts`) | 2, e a opção (b) da D12 | Medido com o Caddy fixado no compose (2.10.2) à frente de um GWY simulado: com o Caddyfile da `main`, `GET /wa/webhook?hub.challenge=4242` dá **404**; com a correcção, **200** e o *challenge* entregue. `caddy validate` aceita o ficheiro |
| 4 | **Registo da D12 (metade CDN/WAF), opção (b), como proposta sem dono nem data** — `../docs/tecnica/evidencia/validacao/D12_CDN_WAF.md`, e o apontador na Carta §4.2 **sem mudar o estado** | 3 (não se marca: pede dono e data) | O documento, §3 e §4. **A (b) está incompleta**: a limitação de débito na origem não existe — **0** módulos de limitação em `caddy list-modules` na imagem fixada, e o GWY não limita por origem |
| 5 | **Índice de provas** — `../provas/alojamento/README.md`: dezassete provas em seis critérios, cada uma com o comando que a produz, todas **por provar**. Os documentos ficam no repositório de provas **privado** (o conjunto já o fixou: `../docs/runbooks/RB-K10-incidente-de-seguranca.md` passo 5); aqui só o índice, com `sha256` e data | 1 a 6 | O ficheiro |
| 6 | **Os candidatos da D1 na costura** — `../infra/modules/README.md`: Raxio, Paratus, Angola Cables, Cloud Nacional e um hiperescalador em JNB/CPT, com o módulo que nasceria e a pergunta que mais custa tarde (há *provider* OpenTofu ou API?), **sem preços** | Detalhes Técnicos («este ticket não escolhe fornecedor») | O ficheiro |

**O que ficou por fazer, e de quem é:**

- **Tudo o que precisa do *host*** — o contrato e o SLA (critério 1), o TLS com
  cadeia válida e a renovação (2), o *scan* externo, o MFA e o *break-glass*
  (4), a RTT de 24 h (5) e o estado de `prod` com data (6): depois da **D1**.
- **A limitação de débito na origem que a opção (b) pede.** Escolher onde vive
  (módulo de terceiro no Caddy, com imagem e *digest* novos, ou limite no GWY) e
  com que valores é desenho com valores por medir; devolvido à coordenação.
- **A janela do primeiro arranque**, em que a porta 22 está como a imagem do
  fornecedor a deixou até o cloud-init chegar ao `runcmd`: fecha-a o grupo de
  segurança do `provider-<nome>`, depois da D1.
- **O TLS com ACME** não se ligou: o `auto_https off` do Caddyfile fica, porque
  ligá-lo pede um domínio (D1) e um destino novo na lista de saídas do
  `proxy-tls`.
- **Hoje as regras deixam o *host* sem SSH nenhum**: o SSH só entra pelo `wg0`,
  e o `wg0` do `host-base` não tem nenhum `[Peer]` nem sobe sem a CLI do cofre
  (KAM-010). A única entrada fica a consola do fornecedor. É a letra do critério
  4 («SSH por chave só via VPN»), e quem abre o caminho certo são os pares do
  WireGuard e a CLI do cofre — escolha devolvida à coordenação, com a
  alternativa (deixar a 22 aberta até o túnel existir) por escrito.
- **NÃO VERIFICADO, e pode morder:** com o `userland-proxy` do Docker, um
  contentor que chame o FQDN público da própria pilha chega à 443 pela `input`
  e é descartado. Mede-se no primeiro *host*.

**O que a revisão adversarial mudou** (uma passagem, read-only, sem ver o
raciocínio do autor: **dez achados** — sete confirmados, dos quais seis
corrigidos e um, o SSH, registado e devolvido; dois plausíveis, um aplicado às
regras e outro registado acima; um de âmbito, devolvido): o
`rtt-verificar` dava verde a relatórios com 1 h, sem a série da Meta ou com um só
sucesso em 1441 amostras; o verificador da *firewall* deixava passar oito formas
de abrir o *host* e passou a lista fechada; o passo da *firewall* falhava aberto;
o índice de provas tinha o caminho errado do *webhook* e um `nmap -sU` que não
distingue a porta do WireGuard de uma porta descartada; o DHCPv4 aceitava de
qualquer origem e saiu; o ICMPv6 passou a aceitar o MLD; e três afirmações dos
documentos ficaram ao nível da evidência. **O de âmbito:** o apontador na Carta
§4.2 (canon nível 1), com o precedente da emenda 1.4 do KAM-105 — devolvido à
coordenação.

---
## KAM-078 — CI/CD completo: deploy rolling e smoke ponta a ponta com número de teste

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P0 |
| Estimativa | L |
| Dependências | KAM-002, KAM-076, KAM-024, KAM-293 |
| Bloqueia | KAM-248, KAM-328, KAM-574 |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `specs/01_Engineering_Standards_e_Handoff.md` (§4, gates 14–18), `../docs/tecnica/09_Topologia_Operacao_Escala.md` (§6, §7), `../docs/tecnica/08_Seguranca_Conformidade.md` (§4.8), `../docs/tecnica/evidencia/E2_Pagamentos_Angola.md` (§1.2), ADR-005, ADR-009 |

### Contexto
KAM-002 entrega os gates 1–13 (CI base); este ticket entrega os gates **14–18** e a ligação a `staging`/`prod`: *image scan* (14), deploy em *staging* + *smoke* ponta a ponta (15), aprovação humana (16), deploy *rolling* em produção (17) e tag SemVer (18). Há uma divergência entre documentos: o doc 09 §7 põe «Tag e `release.lock`» **antes** do deploy de produção e os *Standards* põem a tag como encerramento do release. Resolução deste ticket: o `release.lock` (lista de *digests*) é gerado antes do deploy porque o deploy é por *digest*; a **tag SemVer** só é aplicada após a verificação pós-deploy (gate 18). O AGR re-executa nós após `interrupt()`, por isso o *rolling* só é seguro com acções idempotentes (`../docs/tecnica/02`).

### Objectivo
Automatizar o caminho `merge → imagem assinada → staging → smoke → aprovação → produção rolling → verificação → tag`, com reversão automática e sem nenhum gate contornável em silêncio.

### Critérios de Aceitação
- [ ] **Gate 14:** uma imagem sem *digest*, sem SBOM ou sem assinatura cosign verificada falha o *pipeline*; vulnerabilidade crítica sem excepção registada também falha (2 testes negativos).
- [ ] **Gate 15:** o *smoke* envia uma mensagem ao número de teste da app Meta de *staging* e recebe a resposta correcta em ≤ 15 s (p95 de 20 execuções); o caminho de pedido fecha em `paga` em ≤ 60 s via `ManualProvider` e, quando KAM-056 estiver Done, via referência no sandbox ProxyPay → callback assinado.
- [ ] **Gate 16:** um PR marcado dinheiro/segurança/isolamento não chega a `prod` com menos de 2 aprovações (teste negativo com 1).
- [ ] **Gate 17:** *rolling* de GWY e *workers* (2 réplicas: esvaziar, actualizar, verificar `/healthz` e métricas, passar à outra) sob tráfego sintético de 5 msg/s durante 5 min (1.500 mensagens): 0 perdidas, 0 duplicadas, ack < 500 ms em ≥ 99,9%.
- [ ] Uma release deliberadamente inválida (`/healthz` falha) é revertida para o `release.lock` anterior **sem intervenção humana** em ≤ 5 min (*proposta*).
- [ ] **Gate 18:** tag SemVer + `release.lock` + SBOM arquivados após verificação pós-deploy verde; `skip` ou `allow_failure` num gate exige referência a ADR/aprovação (*lint* do *pipeline*).
- [ ] Migrações classificadas `expand` ou `contract`, com `down` testado ou marcadas *expand-only*; a versão N-1 da aplicação passa o *smoke* contra o schema N.
- [ ] Chaves do número de teste e do sandbox são distintas das de produção; o *smoke* aborta se detectar o número de produção (teste negativo).

### Detalhes Técnicos
- **Componentes:** CI/CD sobre KAM-002; Compose de KAM-076; GWY, AGR, HND, PAY (sandbox). CI com OIDC (sem chaves estáticas); Renovate com quarentena ≥ 7 dias (excepção para correcções de segurança com revisão).
- Fluxo: PR → gates 1–13 → *build* por *digest* + cosign + SBOM (CycloneDX) → *scan* (14) → *staging* → *smoke* (15) → aprovação (16) → *prod rolling* (17) → verificação pós-deploy (`/healthz`, taxa de erro do ingress, idade da fila < 2 min, sonda externa) → tag (18).
- *Smoke* usa o simulador de KAM-024 para o tráfego sintético e o número de teste real da Meta para o fio ponta a ponta; mocks do callback assinam com HMAC-SHA256 do corpo bruto (`X-Signature`). Sandbox ProxyPay: `PUT /references/{id}` e *mock payment* (só sandbox).
- Paragem graciosa do *worker* (*proposta*: ≤ 60 s) para não cortar turnos a meio; dois *workers* nunca ficam em actualização em simultâneo.
- Falhas da Meta no *smoke* (indisponibilidade) classificam-se `inconclusivo`, não `verde`.
- *Jobs* que o deploy liga ao agendador: o `reanalisar` do screening de categorias (`../packages/core-ts/src/screening/reanalise.ts`, montado pela `dependenciasDaReanalise` do `emissor.ts`), que corre quando a versão da política muda e emite `screening.violation_detected` (KAM-088, critério 7; o contrato e o emissor são do KAM-191).

### Testes Requeridos
- Negativos dos gates 14, 16, 18 e do aborto por número de produção; teste de reversão automática.
- *Rolling* sob carga com reconciliação de ids (enviados × processados × respostas); morte de um *worker* a meio de um turno sem efeito duplicado.
- Migração: subir/descer e compatibilidade N-1.

### Definition of Done
- [ ] Todos os Critérios de Aceitação satisfeitos e demonstráveis.
- [ ] Nenhum gate marcado *skip* sem registo; os 5 gates (14–18) visíveis no *pipeline* com dono.
- [ ] Imagens por *digest*, SBOM e cosign em 100% das imagens de produção; sem segredos em logs do CI.
- [ ] Idempotência no *rolling* provada (nenhum efeito de negócio duplicado) e migrações reversíveis.
- [ ] Dois revisores (deploy de produção); documentação do procedimento de *rollback* actualizada.

### Handoff para Claude Code
```text
És o executor do ticket KAM-078 da KAMBÁ (plataforma WhatsApp-native de comércio conversacional para Angola).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-078), specs/01_Engineering_Standards_e_Handoff.md (§4, gates 14-18),
docs/tecnica/09_Topologia_Operacao_Escala.md (§6, §7) e o pipeline base de KAM-002.
Objectivo: gates 14-18, deploy rolling por release.lock e smoke ponta a ponta com o número de teste da Meta.
- Estende o pipeline de KAM-002; não dupliques gates 1-13. OIDC no CI, sem chaves estáticas.
- Smoke: mensagem ao número de teste -> resposta correcta em <=15 s; pedido -> paga (ManualProvider; sandbox ProxyPay se KAM-056 existir).
- Rolling com 2 réplicas, verificação pós-deploy e reversão automática para o release.lock anterior.
- release.lock antes do deploy; tag SemVer só depois da verificação pós-deploy. Qualquer skip exige referência a ADR.
Não expandas escopo: backups (KAM-079), alertas (KAM-080). Testes: negativos, rolling sob carga, reversão. PR com o template da §7.
```

### Preparação (sem o mundo real)

| Campo | Valor |
|---|---|
| Data | 2026-11-25 |
| Autor | Coordenação do lote 24 |
| Âmbito | A parte de código e documentação que não depende do número de teste da app Meta de *staging*, do sandbox ProxyPay, de um *host* nem de um registo de contentores |
| Estado do ticket | **Aberto.** Nenhuma caixa acima foi marcada; esta secção não é a de verificação |

**O que ficou feito, com a evidência de cada coisa.** O pacote `../tools/release/` (Python, só biblioteca padrão) tem uma decisão por gate, cada uma com a execução numa porta injectável, e **157 ensaios** em `../tools/release/tests/` (`cd tools && python -m unittest discover -s release/tests -t .` → `Ran 157 tests`, OK), que correm no gate 4 pela descoberta das suites de `tools/`. Os alvos do `../Makefile` (`release-lock`, `ci-14`, `ci-16`, `ci-17`, `ci-18`, `smoke-guarda`) **não estão no `ci:` nem em *workflow* nenhum**; o procedimento, a reversão manual e a proposta de ligação estão em `../docs/runbooks/deploy-e-reversao.md`.

**Revisão adversarial, uma, com os achados corrigidos.** Um revisor sem acesso ao raciocínio do autor devolveu 17 achados, cada um com pelo menos uma parte CONFIRMADA por execução. As partes confirmadas foram todas corrigidas neste ramo, cada uma com ensaio. Os que mais pesavam falhavam abertos: o gate 16 contava aprovações de qualquer conta, *bots* incluídos, e uma etiqueta `Segurança` com acento não marcava o PR; o *lint* do *pipeline* aceitava uma `aprovacao:` solta e permanente, e deixava escapar `if: 'false'`, *jobs* a quatro espaços e *jobs* em fluxo; a guarda do *smoke* tratava como «presente» uma lista de produção vazia ou com a chave errada, e não via o mesmo número escrito com `00` ou em formato nacional; a reversão podia esvaziar a única réplica saudável, e uma excepção da plataforma saía sem reversão; o duplo do `cosign` decidia sem ler o comando, e por isso um `cosign verify` sem chave passava os ensaios. Uma prova por mutação feita à mão sobre as decisões, incluindo a mutação do revisor ao comando do `cosign`, deu **35 de 35 mordidas**. Ficam por fechar duas partes PLAUSÍVEIS, ditas no runbook: o *lint* não lê as acções compostas nem os *workflows* reutilizáveis, e a unicidade da versão entre execuções é do `git tag`.

| Critério | O que está preparado | Evidência | O que falta, e de quem |
|---|---|---|---|
| Gate 14 | `imagem.verificar`: *digest*, SBOM CycloneDX com componentes, varrimento CycloneDX bem formado, os dois a nomear o *digest* do lock no `metadata.component`, `cosign verify` com o material declarado (binário ausente falha, não salta), crítica (`severity` ou `score` ≥ 9,0) sem *waiver* do gate 14 no `../ci/waivers.yaml` | os **2 testes negativos** do critério: `test_imagem.py::test_negativo_imagem_sem_assinatura_verificada_falha` e `::test_negativo_critica_sem_excepcao_registada_falha` | registo de contentores, *scanner* escolhido e licenciado, `cosign` no *runner*; o formato `vulnerabilities[]` e o campo do `metadata.component` são **INDÍCIO** até um *scanner* real os confirmar |
| Gate 15 | a guarda e a classificação: `smoke.guardar` corre antes de qualquer envio; p95 por posição de 20 execuções ≤ 15 s; Meta em baixo é `inconclusivo`; `paga` ≤ 60 s; um tempo negativo ou NaN é erro de medição, e nunca verde | `test_smoke.py` (32 ensaios) | o número de teste (KAM-102) e o sandbox (KAM-056); em `staging` a guarda aborta sem as listas de produção (pergunta (b) da segunda volta); o fio contra o `meta-sim` deixou de ser caminho: em `staging` não há simuladores (decisão de 2026-12-01) |
| Gate 16 | `aprovacao.decidir_varios`: cada PR da release; dois revisores se o PR tem etiqueta `dinheiro`/`seguranca`/`isolamento` (sem acentos nem maiúsculas) **ou** toca no estrato `critico` do `../ci/thresholds.yaml`; só contam revisores com escrita (`authorAssociation`) e que não sejam *bots*, a última opinião de cada um e sobre a cabeça; uma lista de ficheiros truncada conta como sensível | o teste negativo com 1: `test_aprovacao.py::test_negativo_dinheiro_com_uma_aprovacao_nao_chega_a_prod`; contra o PR #275 real, `python -m release aprovacao --pr 275` → recusa, 0 de 1 | as três etiquetas **não existem** no repositório (medido, `gh label list`); a forma JSON de uma revisão preenchida, `authorAssociation` incluído, é **INDÍCIO** (nenhum PR tem revisões) |
| Gate 17 | **Em `staging`, o *rolling* do k3s e a reversão do `release staging`, medidos no nó (segunda volta, acima).** Para um *host* sem controlador, `rolling.rolar`: uma réplica de cada vez por construção; reversão pela ordem inversa para o lock anterior, que **pára na primeira réplica que não volta** em vez de esvaziar as que servem; uma excepção da plataforma conta como falha e reverte; `rolling.reconciliar` (perdidas, duplicadas, sem resposta, estranhas, ack em [0, 500[ ms em ≥ 99,9% contado por enviado, e as 1.500 do critério, que a linha de comandos não deixa baixar) | `test_rolling.py` (23 ensaios; o duplo mede a concorrência e recusa implantar sem esvaziar); `test_staging.py` (23 ensaios) | o ensaio das 1.500 mensagens, que espera a forma decidida (pergunta (c)); o adaptador de um *host* sem controlador (KAM-077) |
| Reversão ≤ 5 min | **medida em `staging`: 193 s**, sem intervenção, com a borda a 200 o tempo todo (segunda volta, acima); o `rolar` mede os segundos desde que se esvaziou a réplica que falhou até ao fim da reversão, e diz se passou o tecto | `test_rolling.py::test_release_invalida_e_revertida_sem_intervencao` e `::test_a_reversao_mede_o_tempo_e_diz_se_passou_os_cinco_minutos`; `test_staging.py::test_release_invalida_e_revertida_sem_intervencao_para_a_revisao_de_antes` | contra o `release.lock` de `prod`, que não tem deploy; em `staging`, a reversão vai à revisão que estava a correr, e não a um lock arquivado |
| Gate 18 | `tag.arquivar`: SemVer, lock, SBOM e manifesto com `sha256`, só com a verificação pós-deploy verde e com valores possíveis, e uma vez por versão na pasta de destino (o `git tag` garante-o entre execuções); `pipeline.verificar`: `continue-on-error`, `allow_failure`, qualquer `if:` que não corra sempre, ou uma forma que não se lê, num *job* de gate, exige um ADR existente num comentário de linha inteira ou um *waiver* válido | `test_tag.py`, `test_pipeline.py`; contra os *workflows* reais, `make ci-18` → **1 achado**, `ci.yaml:339` (o gate 5 reservado); o gate 13 passa pelo ADR-L012 | a ligação ao CI e a decisão sobre o gate 5 são do fundador (`../docs/runbooks/deploy-e-reversao.md` §6) |
| Migrações expand/contract e N-1 | **não tocado** nesta preparação | — | o *smoke* N-1 precisa do *smoke* |
| Chaves distintas e aborto por número de produção | a guarda aborta com o projecto de segredos de `prod` ou diferente do do ambiente, com o número (pelos últimos nove algarismos) ou o `phone_number_id` nas listas de produção, **e sem as listas** em `staging` — uma lista vazia ou malformada conta como ausente | o teste negativo: `test_smoke.py::test_negativo_aborta_perante_o_numero_de_producao`, mais o mesmo número em três formas | as listas vêm do projecto `prod` do cofre, que só existe com produção |

**O `release.lock` medido contra o compose de produção:** 25 serviços, 10 de terceiros já por `@sha256` e **15 `build:` sem *digest*** — `make release-lock` recusa e nomeia os quinze. É a inversão KAM-078 → KAM-076 do critério 2 do KAM-076, agora com instrumento.

**Proposta ao fundador, não aplicada:** o texto do *job* `gate-18-pipeline` e o esqueleto do *workflow* de *release* estão no §6 do runbook. O gate 18 fica vermelho até se decidir o gate 5 (duas opções no §6.2).

**Segunda volta, 2026-12-06: o deploy em `staging`.** O fundador desbloqueou o ticket a 2026-12-06: o ambiente real é o `staging` em k3s de um nó (KAM-270 a KAM-284, KAM-309 e KAM-310), sem simuladores; o deploy e o *smoke* apontam a `staging`, e `prod` fica preparado **sem deploy**. Esta volta também não abre a secção de verificação: **o ticket continua aberto**, e nenhuma caixa se marcou.

- **O deploy.** `python -m release staging` (`../tools/release/staging.py`) chama o `aplicar` do `../tools/k3s_staging/` sem cópia, com as travas dele, e acrescenta-lhe a reversão: fotografa cada Deployment (revisão e modelo do Pod) e cada `CronJob` antes da primeira escrita e, se um serviço não fica pronto em 120 s, se o `aplicar` levanta depois de escrever, ou se a verificação pós-deploy falha (todos prontos e actualizados, e uma sonda de fora a 200), repõe a revisão de antes de cada Deployment cujo modelo mudou (`rollout undo --to-revision`), o modelo inteiro de cada `CronJob`, e retira os `CronJob` novos. O *rolling* é o do k3s: os serviços de duas réplicas são `RollingUpdate` com uma réplica nova de cada vez e zero indisponíveis; os de uma são `Recreate`. Procedimento no runbook §3.1.
- **Ensaios e revisão.** `../tools/release/tests/test_staging.py`: **23 ensaios**; a suite do `release` dá `Ran 180 tests`, OK. Uma revisão adversarial sem o raciocínio do autor devolveu seis achados, todos corrigidos com ensaio: uma excepção depois de escrever saía sem reversão; a mudança decidia-se pela anotação da revisão, que o controlador escreve depois; o `--espera` de 900 s do `aplicar` tornava o tecto de 300 s impossível; o *merge patch* do `CronJob` deixava as chaves novas, e um `CronJob` novo ficava; e um falhanço antes dos serviços dizia «nada mudou». Prova por mutação, com o arnês do revisor: **15 de 15 mortas**, controlo limpo. Fica por repor, e dito no código (`shortcut:`), o que a release muda no lugar: os `ConfigMap` dos moldes e dos ficheiros, e a base.
- **Medido no nó, a 2026-12-06, pelo túnel do operador.** (1) **Deploy da `main`** (`ddde0ed2`, 7 imagens construídas da árvore e enviadas por *digest*): `implantado`, 28 serviços prontos, 4 *jobs* agendados, sonda de fora a 200, de 22:12:15 a 22:18:37 UTC. (2) **Release deliberadamente inválida** (o `gwy` com a imagem do `onboarding-web`, que existe no registo e não tem o programa dele): `revertido` para a revisão 7, **193 s** da escrita dos serviços ao fim da reversão, sem intervenção; as duas réplicas antigas do `gwy` ficaram prontas o tempo todo, e a sonda a `/healthz` pela borda deu **120 de 120 a 200**, uma leitura a cada 4 s, aproximadamente, de 22:19:44 a 22:28:19. Depois: 29 Deployments prontos, zero reinícios, o `gwy` na imagem da `main`.
- **A guarda do *smoke* aborta sempre em `staging`**, e é o desenho: `smoke-guarda --ambiente staging … --projecto staging` → `ABORTADO: sem a lista de numeros de producao nao se prova que o alvo nao e producao`. As listas vêm do projecto `prod` do cofre, que não existe enquanto não houver produção.

**Perguntas ao fundador desta volta**, além do gate 5 da primeira: (a) o gatilho automático `merge → staging`, que esbarra na regra `chave-estatica-no-ci` do gate 11 (qualquer `secrets.*` num *workflow*) e na API e no registo do nó, que não são públicos — três opções no runbook §6.3, com a recomendação; (b) a guarda do *smoke* em `staging` sem listas de produção — aceitar listas vazias enquanto não há produção afrouxa a guarda, e não se fez; (c) o ensaio das 1.500 mensagens a 5 msg/s sob *rolling*, que sem simuladores faria o agente responder 1.500 vezes pela Graph real.

### Decisões do fundador de 2026-12-09

As quatro perguntas abertas, respondidas pelo fundador e trazidas pela coordenação.
As respostas citam-se tal como ele as escolheu:

| Pergunta | Resposta | O que muda |
|---|---|---|
| Gate 5 (runbook §6.2) | «A: ADR local» | O [`ADR-L014`](../docs/adr/ADR-L014-gates-reservados-sem-bloquear.md) regista que os *gates* reservados correm sem bloquear até ao ticket que os cria. O comentário do *job* `gates-reservados` passa a citá-lo. Não é *waiver* |
| (a) O gatilho `merge → staging` (§6.3) | «C: puxar (recomendada)» | O ticket próprio é o **KAM-328**, que começa pelas três decisões prévias do §6.3: o registo, o *scanner* e as etiquetas |
| (b) A guarda do *smoke* em `staging` | «Manter a abortar» | Não se aceitam listas vazias. As caixas que dependem do *smoke* ficam devolvidas com credor |
| (c) O ensaio das 1.500 mensagens | «Adiar até haver número» | Fica devolvido ao **KAM-102**, num critério novo |

### Verificação dos Critérios de Aceitação

Treze caixas (8 critérios e 5 linhas de DoD): **nenhuma marcada**. As treze ficam
devolvidas, cada uma com credor. O `ADR-L013` já o previa: o que corre em `staging`
não fecha caixa nenhuma do KAM-078. Escrito a 2026-12-09 no ramo
`fix/KAM-078-fecho-pelas-decisoes`, sobre a `main` em `868cecb1`. As medições no nó
são as da segunda volta, acima. Não houve medição nova no nó.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Gate 14 | **vazia** | A decisão e os dois testes negativos do critério estão na árvore (`test_imagem.py`). Falta o *pipeline* que eles fariam falhar: não há registo, *scanner* nem `cosign` no *runner* | KAM-328 (critérios 1 a 3) |
| 2 | Gate 15 | **vazia** | A guarda e a classificação estão em `test_smoke.py`. **A guarda aborta em `staging`**, e o fundador decidiu mantê-la assim: sem as listas de produção, o *smoke* não envia | o número de teste: KAM-102; o sandbox: KAM-056; as listas de produção: o fundador, ao criar o projecto `prod` do cofre |
| 3 | Gate 16 | **vazia** | O teste negativo com 1 aprovação existe (`test_aprovacao.py`), e recusou o PR #275 real. As três etiquetas não existem no repositório, e `prod` não tem deploy | as etiquetas e a leitura das revisões: KAM-328 (critérios 1 e 8); a recusa em `prod`: o fundador, com o deploy de `prod` |
| 4 | Gate 17 | **vazia** | O *rolling* do k3s e a conta do `rolling.reconciliar` existem. Falta o ensaio das 1.500 mensagens, que o fundador adiou até haver número | KAM-102 (critério novo) |
| 5 | Reversão sem intervenção em ≤ 5 min | **parcial** | A metade de `staging` está medida: **193 s** a 2026-12-06 no nó, sem intervenção. O `gwy` levou uma imagem que não tem o programa dele, o *rollout* não ficou pronto, e o `release staging` voltou à revisão de antes. A sonda pela borda deu 120 respostas a 200 em 120. A letra pede o `release.lock` anterior, e em `staging` a reversão vai à revisão que estava a correr, porque o deploy é o do k3s. A reversão por lock está ensaiada na árvore (`test_rolling.py`), sem *host* **KAM-574, 2026-12-29:** a reversão pelo `release.lock` anterior correu num cluster descartável, sem intervenção ([`KAM-574.md`](../docs/evidencia/KAM-574.md)); num *host* de `prod` está por medir | a reversão por lock em `prod`: o fundador, com o deploy de `prod` (decisão de 2026-12-06) |
| 6 | Gate 18 | **parcial** | A metade do *lint* está feita: com o ADR-L014, o `make ci-18` dá **0 achados** contra os *workflows* reais, e contra a `main` de antes dá 1 (`ci.yaml:339`). O *job* não está ligado ao CI. A metade do `tag` corre depois da verificação pós-deploy de `prod`, que não tem deploy **KAM-574, 2026-12-29:** a instalação boa grava a marca de versão no cluster, com o `release.lock`; a etiqueta do repositório é uma linha que o comando imprime, e o SBOM fica no arquivo da corrida ([`KAM-574.md`](../docs/evidencia/KAM-574.md)) | o *job*: KAM-328 (critério 10, proposta ao fundador); o `tag` em `prod`: o fundador |
| 7 | Migrações `expand`/`contract` e N-1 | **vazia** | Não se tocou. O `db/migrations/README.md` pede `down` ou `expand-only`, e o gate 8 sobe e desce. Não se mediu se cada migração declara `expand` ou `contract`, e o *smoke* N-1 precisa do *smoke*, que aborta sem as listas de produção **KAM-574, 2026-12-29:** o `prod instalar` recusa uma migração `contract` cuja versão do meio não esteja instalada, e a versão anterior ficou pronta sobre o esquema novo ([`KAM-574.md`](../docs/evidencia/KAM-574.md)); não é o *smoke* N-1 | a classificação e o `down`: KAM-328 (critério 7); o *smoke* N-1: o fundador, ao criar o projecto `prod` do cofre |
| 8 | Chaves distintas e aborto por número de produção | **parcial** | A metade do aborto está feita: o teste negativo `test_smoke.py::test_negativo_aborta_perante_o_numero_de_producao`, mais o mesmo número em três formas. Não há chaves de produção com que comparar | o fundador, ao criar o projecto `prod` do cofre |

#### O que outros blocos esperam do KAM-078

O KAM-078 fecha com caixas que outros blocos lhe deram como credor. Cada uma passa a
um credor novo. Os blocos de origem não mudam: esta tabela é a ponte (medido com
`git grep -n -iE "(credor|espera|agendador|lan[cç]ador)[^|]{0,80}KAM-078" -- specs docs`).

| O que se espera | Onde se diz | Credor novo |
|---|---|---|
| O agendador de `prod` dos *jobs* que existem como código: as varreduras do KAM-045, KAM-046 e KAM-048 pelo KAM-071, o `agendar` do KAM-058 (critério 3), o `reanalisar` do KAM-088 (critério 7) e as três varreduras do `docs/coexistencia.md`. O de `staging` é do KAM-280 | EPIC-05 (KAM-058), EPIC-09 (KAM-088), EPIC-08 (KAM-280), `../docs/coexistencia.md`, e os Detalhes Técnicos deste bloco | o fundador, com o deploy de `prod` |
| O lançador do cofre que passa a receita aos serviços de `prod`, e o `docker inspect` sem valores | `../docs/adr/ADR-L002-injeccao-de-segredos.md`; a caixa 7 do KAM-248 (EPIC-09) | o fundador, com o deploy de `prod`; o KAM-248 continua credor da caixa dele |
| A dívida 120: nada liga a versão dos aliases que o AGR lê à que o proxy serve. A própria dívida diz que pede código no cliente do AGR, e não no deploy | `../docs/dividas-documentais.md` (linha 120) | o fundador, que escolhe o dono |
| A inversão KAM-078 → KAM-076: os 15 serviços `build:` sem *digest* | `../docs/tecnica/evidencia/validacao/Gate_Fase0.md` (5.2) | KAM-328 (critério 4) |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Todos os critérios satisfeitos e demonstráveis | **não satisfeito — caixa vazia** | Nenhum em oito | os credores da tabela acima |
| 2 | Nenhum *gate* *skip* sem registo; os 5 *gates* visíveis no *pipeline* com dono | **parcial** | A primeira metade está feita: o único *gate* saltado sem registo era o 5, e o ADR-L014 regista-o (`make ci-18` → 0). Os *gates* 14 a 18 não estão no *pipeline* | os gates 14, 15, 16 e 18 até `staging`: KAM-328; o 17 e o `tag` em `prod`: o fundador, com o deploy de `prod` |
| 3 | Imagens por *digest*, SBOM e `cosign` em 100% das imagens de produção; sem segredos em *logs* do CI | **vazia** | Os 15 serviços `build:` do *compose* de produção não têm *digest*, e o `make release-lock` recusa-os | KAM-328 (critérios 2 a 4) para a construção; o fundador para `prod` |
| 4 | Idempotência no *rolling* provada e migrações reversíveis | **vazia** | A prova da idempotência é o ensaio das 1.500 mensagens, que o fundador adiou | a idempotência: KAM-102 (critério novo); as migrações: KAM-328 (critério 7) |
| 5 | Dois revisores (deploy de produção); documentação do *rollback* actualizada | **parcial** | A documentação está feita: runbook §4, e a versão 0.3 com as decisões. Os dois revisores pertencem ao deploy de produção, que não existe | o fundador, com o deploy de `prod` |

**A revisão adversarial** correu uma vez, sobre o diff inteiro. Um subagente recebeu
as decisões do fundador, os ficheiros e as regras da casa, e não o raciocínio.

- **Dois bloqueantes confirmados, corrigidos:**
  - a caixa 5 estava marcada, e a letra pede o `release.lock` anterior. Passou a
    parcial, e o `ADR-L013` já dizia que `staging` não fecha caixas do KAM-078;
  - fechar o ticket deixava órfãos os credores que outros blocos lhe davam. Ficou a
    tabela «O que outros blocos esperam do KAM-078».
- **Cinco médios confirmados, corrigidos:**
  - o gate 16 e a DoD 2 davam ao KAM-328 o que é de `prod`;
  - o *smoke* N-1 estava num critério que aborta, e o `down` testado tinha caído;
  - o ensaio das 1.500 vivia só nos Detalhes Técnicos do KAM-102, que podia fechar
    sem ele. Ganhou um critério;
  - o `docs/ci.md` ainda dava o *waiver* como única válvula;
  - o runbook ainda dizia «hoje fica vermelho».
- **Cinco menores, tratados no texto:**
  - o *lint* não confere a lista do ADR-L014, e isso fica dito;
  - o rótulo `KAM-003` do gate 5 está velho (CONFIRMADO), com o fundador como credor;
  - a visibilidade pública das imagens fica NÃO VERIFICADO, com dono no critério 1
    do KAM-328;
  - o caminho de volta do cluster ao CI ficou escrito;
  - a sonda da segunda volta lia a cada 4 s, aproximadamente, e não a cada 2 s.
- **Mortos:**
  - que o `${{ github.token }}` fosse apanhado pelo gate 11: o revisor correu o
    padrão, e não é;
  - infra no diff;
  - a numeração dos critérios do KAM-328;
  - que o ADR-L014 afrouxasse alguma regra.

Esta secção e as correcções vieram depois da revisão, e não tiveram outra: a regra é
uma revisão por ticket. Confirmaram-se pelos linters do *backlog* e pelo `make ci-18`.

---

## KAM-079 — Backups pgBackRest fora do host, PITR e restauro mensal automático

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P0 |
| Estimativa | L |
| Dependências | KAM-076, ext:KAM-105 |
| Bloqueia | KAM-083, KAM-085, KAM-568, KAM-575 |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../docs/tecnica/09_Topologia_Operacao_Escala.md` (§8), `../docs/tecnica/08_Seguranca_Conformidade.md` (§6, §11, §13 N2, §15), `../docs/tecnica/evidencia/E3_Regulatorio_Dados.md` (§2, req. 14), ADR-008, ADR-009, ADR-014 |

### Contexto
O doc 11 previa WAL e snapshots em MinIO **no mesmo VPS**: perder o *host* perdia tudo (RPO efectivo = total), o MinIO está arquivado e nunca se testava o restauro. O doc 09 §8 corrige: pgBackRest com repositório cifrado **noutro domínio de falha**, WAL contínuo, PITR de 7 dias e restauro mensal automático. O repositório de backup também é alojamento (ADR-008): `repo1` tem de ficar dentro da jurisdição autorizada (hipótese de trabalho: um 2.º local angolano) e, se sair de Angola, só com `apd_ref` (N2 de `../docs/tecnica/08` §13, a confirmar por parecer). Alvos do doc 00 §9: RPO ≤ 5 min, RTO ≤ 2 h. A dependência de KAM-105 (D1) não está declarada no backlog mestre e é tratada aqui como pré-condição para enviar dados **reais**.

### Objectivo
Entregar backups cifrados e verificáveis das bases `platform`, `medusa` e `chatwoot` e dos objectos do STO, com PITR de 7 dias, retenção de 35 dias e prova mensal e automática de que o restauro funciona.

### Critérios de Aceitação
- [ ] `pgbackrest check` e `pgbackrest info` verdes: completo semanal, diferencial diário, WAL contínuo com `archive_timeout = 60 s`; PITR 7 dias; retenção 35 dias; repositório cifrado AES-256.
- [ ] A métrica «idade do último WAL arquivado» dispara o alerta (> 300 s, P1, ligado a RB-K08) em ≤ 5 min quando o `archive_command` é interrompido em *staging* (teste de injecção de falha).
- [ ] PITR provado: com linhas-marcador inseridas a 1/s, o restauro para o instante T num *host* descartável contém os marcadores anteriores a T e nenhum posterior.
- [ ] Restauro completo a partir de `repo1` noutro *host*, com BD sintética ≥ 20 GB: tempo total medido e débito efectivo (Mbps) registados; compara-se com o orçamento do doc 09 §8.2 (≈ 30 min para 20 GB a 100 Mbps, ESTIMATIVA) e corrige-se o orçamento se divergir > 20%.
- [ ] Job mensal automático (restauro para *host* descartável + contagens por tabela + verificação da *hash-chain* do `audit_log` + *smoke*) corre 2× em *staging* com resultado arquivado; falha gera alerta P2.
- [ ] A chave de cifra tem cópia offline; um restauro numa máquina limpa usando só a cópia offline e o `repo1` tem êxito.
- [ ] `repo1` está noutro domínio de falha, fora do *host* primário e na jurisdição decidida em KAM-105; o destino consta do inventário de subprocessadores; enquanto não houver `apd_ref`, `prod` com dados reais não envia para ele (gate).
- [ ] Reaplicação do *erasure ledger* após restauro: com um sujeito apagado e um backup anterior ao apagamento, o *script* de reaplicação remove o sujeito (fixture).

### Detalhes Técnicos
- **Componentes:** OBS, STO, Postgres. Cobertura: bases `platform`/`medusa`/`chatwoot`; objectos do STO (replicação do bucket para o repositório); configuração em git; exportação cifrada semanal do cofre de segredos; âncora diária do último `row_hash` do `audit_log`.
- Valkey/Redis não é fonte de verdade: após restauro, o *outbox* republica eventos e os consumidores idempotentes (`events_consumed`) absorvem repetições; jobs BullMQ reconstroem-se.
- Defesa contra *ransomware*: restauro com credenciais distintas e **sem escrita a partir de produção**; viabilidade depende de *object lock*/versionamento no repositório (NÃO VERIFICADO para SeaweedFS e S3 gerido) — alternativa: *host* de backup que puxa (*pull*). Registar o que for possível.
- Contrato do *erasure ledger*: `erasure_ledger(subject_ref, erased_at)`, propriedade de KAM-070; aqui existe só o *hook* e a fixture.

### Testes Requeridos
- Injecção de falha do `archive_command`; PITR com marcadores; restauro completo cronometrado; restauro com a cópia offline da chave.
- Job mensal em *staging* (2 execuções) com falha forçada a gerar o alerta.
- Reaplicação do *erasure ledger* sobre um restauro.

### Definition of Done
- [ ] Todos os Critérios de Aceitação satisfeitos e demonstráveis.
- [ ] Backups cifrados; chaves no cofre e cópia offline; sem segredos em logs ou configuração versionada.
- [ ] Destino registado no inventário de subprocessadores e coberto por `apd_ref` antes de dados reais (ADR-008).
- [ ] Métricas e alertas de backup nascem com o ticket e têm runbook (RB-K08).
- [ ] Dois revisores (dados de todos os tenants); documentação e orçamento de RTO actualizados.

### Handoff para Claude Code
```text
És o executor do ticket KAM-079 da KAMBÁ (plataforma WhatsApp-native de comércio conversacional para Angola).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-079), docs/tecnica/09_Topologia_Operacao_Escala.md (§8),
docs/tecnica/08_Seguranca_Conformidade.md (§6, §11, §13 N2) e o Compose de KAM-076.
Objectivo: pgBackRest com repo1 fora do host e dentro da jurisdição autorizada, PITR 7 dias, retenção 35 dias, restauro mensal automático.
- Configura stanza, cifra AES-256, archive_timeout=60s, semanal completo/diário diferencial; alerta se o último WAL > 5 min.
- Escreve o job de restauro mensal (host descartável, contagens, hash-chain do audit_log, smoke) e o script de medição de tempo e débito.
- Cobre as 3 bases e os objectos do STO; deixa o hook de erasure ledger com fixture.
- Não envies dados reais para nenhum destino sem apd_ref; em staging usa dados sintéticos.
Não expandas escopo: o simulacro cronometrado completo é KAM-085. Testes: injecção de falha, PITR com marcadores, restauro com chave offline. PR com o template da §7.
```

### Verificação dos Critérios de Aceitação

> **2026-12-29, KAM-576:** o comando do critério 8 existe e remove o sujeito
> (`../docs/runbooks/RB-K08-base-de-dados-e-restauro.md`, anexo B). Ensaiou-se pela base e não com uma cópia do
> `pgbackrest`, e por isso a caixa espera pelo KAM-575.

Treze caixas — 8 critérios e 5 linhas de DoD —, **nenhuma marcada e 13 vazias
ou parciais**. Nenhuma fica sem razão escrita, e **cada uma das treze nomeia o
seu credor** na última coluna. (O critério 8 esteve marcado e voltou a vazio: o
critério pede que o *script* **remove** o sujeito, e o que está entregue é um
filtro. A razão está na célula dele.) Os comandos e os números estão em
[`../docs/evidencia/KAM-079.md`](../docs/evidencia/KAM-079.md).

> **A cadeia que bloqueia este ticket, dita de uma vez, porque é ela que
> explica onze das treze caixas.** Contado na coluna «Credor»: sete critérios
> (1 a 7) e quatro linhas de DoD (1 a 4) nomeiam a **D1**/KAM-105. As duas que
> sobram não são dela — o critério 8 é o **KAM-070** e a DoD 5 é a segunda
> revisão humana com o KAM-085. Três coisas, em cadeia, e nenhuma é de
> engenharia:
>
> 1. **Não há destino.** A **D1** (KAM-105) não escolheu jurisdição nem
>    fornecedor. O `../docs/tecnica/09` §5.3 dá a regra de trabalho e **não dá o
>    fornecedor**.
> 2. **Sem destino não há `repo1`,** e sem `repo1` o `pgbackrest check`, o
>    `pgbackrest info`, o PITR com marcadores, o restauro cronometrado e o
>    restauro com a chave offline **não têm onde correr**. Não é «não se fez»: é
>    que correr qualquer deles contra um repositório inexistente devolve um erro
>    de ligação, e registar isso como «verificado» era pior do que não verificar.
> 3. **Sem agendador não há «mensal automático».** Medido nesta árvore: não há
>    `cron`, `repeat:` nem `delay:` em sítio nenhum; o agendador nasce com o
>    KAM-071/KAM-078.
>
> **O que isso não desculpa, e é o que este ramo entrega:** a configuração em
> git (que os «Detalhes Técnicos» pedem por escrito), **um predicado por
> função** com o relógio por parâmetro e o prazo em coluna, e um *lint* que
> cruza **cinco superfícies** com canário por regra. O que fica por fazer é
> execução contra infra-estrutura que não existe — e isso tem credor, não
> desculpa.

> **A decisão de desenho que mais vale explicar: o pgBackRest não entrou no
> compose de produção, e não foi por falta de trabalho.** `archive_mode = on`
> com um `archive_command` que falha não é um backup incompleto — é uma **falha
> de disponibilidade**: o PostgreSQL não recicla um segmento de WAL até o
> comando devolver 0, pelo que com o repositório inalcançável o `pg_wal` cresce
> a cada 60 s até o disco encher, e um cluster com o disco cheio deixa de
> aceitar escritas. Um ticket de backups que derrubasse a base de dados para
> parecer entregue seria o pior resultado possível. Por isso a configuração está
> em `infra/backup/` e não montada, com as seis chaves de destino e de segredo
> **ausentes do ficheiro**, a vir do ambiente pelo `PGBACKREST_<OPÇÃO>` — sem
> elas o pgBackRest para com «missing required option», que é a recusa que se
> queria. **A primeira versão escrevia-as como `${...:?}` e afirmava que isso
> fazia a configuração recusar-se a funcionar:** o binário mostra que não, porque
> o pgBackRest não expande variáveis dentro do ficheiro, e nada neste
> repositório o renderizava (§1.5 da evidência).
>
> E há um custo medido do lado do KAM-076 que vale nomear:
> `tools/compose_prod/tests/test_lint.py:58` prende a soma do manifesto do
> conjunto reduzido a **24 064 MiB exactos**, que é a soma das linhas de limites
> propostos do bloco do KAM-076. Um serviço de backup é memória que aquela
> proposta não contém, e mudar aquela igualdade é mudar a medição de outro
> ticket. A **rede** já tem a intenção certa escrita no
> `../infra/compose/docker-compose.prod.yml` («com o KAM-079 o pgBackRest … há-de
> sair pelo `proxy-saida` como os outros», isto é, em `ops` e não em `data`,
> porque o `postgres` está só em `data`, que é `internal: true` e sem DNS para
> fora — medido pelo KAM-076: dez destinos, dez `gaierror`).

> **O que eu li na tabela de verificação do KAM-076 antes de assumir que o
> Compose me dava o que preciso, e o que de lá me falta.** O KAM-076 tem **13
> caixas, 3 marcadas e 10 vazias ou parciais**. Duas dessas dez tocam-me
> directamente, e nenhuma se resolve aqui:
>
> * **critério 3, parcial** — a *allowlist* do `proxy-saida` tem quatro destinos
>   e a regra vale nos dois sentidos: todo o destino aprovado é declarado por um
>   serviço, e todo o destino declarado está aprovado. Um `repo1` sem FQDN não dá
>   nenhum dos dois lados. É a mesma leitura com que o
>   `../infra/egress/alertmanager.yaml` tem a lista **vazia** por o canal não
>   estar escolhido. **Não contornei:** o `cobertura.yaml` tem `destinos: []` e
>   um `destinos_por_decidir` com as exigências e o credor;
> * **critério 7, não satisfeito** — a cobertura dos objectos do STO («replicação
>   do bucket para o repositório») pressupõe saber **que** armazenamento é, e a
>   **D6** estava aberta (fechou por SeaweedFS a 2026-12-05): o `seaweedfs` está atrás do perfil `sto-proprio`. Essa
>   linha da cobertura fica `por_cobrir` com o fundador como credor.
>
> **Um achado para abrir, que não é trabalho deste ticket.** O critério 3 do
> KAM-076 é **parcial** por dois destinos sem dono (o facilitador e o STT). O
> `repo1` será um **terceiro** do mesmo tipo, e com uma diferença que o torna
> mais caro: ele recebe **cópias de bases de dados inteiras**, e não chamadas a
> uma API. A recomendação que fica medida é que a linha da *allowlist* e a
> entrada no inventário de subprocessadores (KAM-069) entrem **no mesmo PR** que
> o FQDN, e não em dois.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | `pgbackrest check` e `pgbackrest info` verdes: completo semanal, diferencial diário, WAL contínuo com `archive_timeout = 60 s`; PITR 7 dias; retenção 35 dias; repositório cifrado AES-256 | **parcial** | **Os números estão escritos e verificados nas duas superfícies; os dois comandos não correram e não podem.** `cd tools && python -m backup_lint --root .. lint` → **0 achados**, «7 itens de cobertura (1 coberto, **4 CONFIGURADOS e nunca executados**, 2 por cobrir), 0 destinos e 2 por decidir, 18+6 chaves de configuração, 10 regras» — os `configurado` imprimem-se em voz alta porque um verde sobre itens que nunca correram não é o mesmo verde. O que o *lint* confronta, par a par: `archive_timeout = 60s` no `postgres-arquivo.conf` contra `archive_timeout_segundos: 60` no `cobertura.yaml`; `repo1-retention-archive=7` contra `pitr_dias: 7`; `repo1-cipher-type=aes-256-cbc` contra `cifra: aes-256-cbc`, **e a regra é pelo prefixo `aes-256-` e não por uma lista de cifras más** — a forma protege contra a forma. **A retenção reconcilia e não se copia:** «35 dias» não é uma chave do pgBackRest, que conta **backups**; a tradução é `retencao_completos: 5` × semanal = 35, e há um ensaio que prende o produto (`test_os_trinta_e_cinco_dias_sao_cinco_completos_semanais`) — sem ele, quem compare 35 com 5 conclui que um dos dois está errado. **E a escolha que o critério não nomeia, que esteve errada e que o binário corrigiu:** `repo1-retention-archive-type=diff`. A primeira versão escrevia `=full` com o argumento de que «preso ao diferencial, o WAL expiraria 7 dias contados do último diferencial», e a revisão adversarial apontou o raciocínio como invertido. Está medido, com a ajuda do próprio pgBackRest 2.45 — «If set to **full** pgBackRest will keep archive logs for the number of **full** backups defined by repo-retention-archive. If set to **diff** … for the number of full and differential backups»: a chave conta **backups e não dias**, pelo que `=full` com `repo1-retention-archive=7` acima dos **5** completos retidos reteria o WAL de todos eles — **≈35 dias de WAL** contra os «WAL 7 dias (PITR)» que o `../docs/tecnica/08` §11 escreve, o que é **sobre-retenção de dados pessoais contra a política**. Com `diff` e um diferencial **diário**, 7 diferenciais são 7 dias, e a janela é estável em vez de oscilar com o dia da semana. **O desvio é consciente e fica dito:** a documentação recomenda não mudar esta chave da omissão (`full`); o modo de falha do desvio é seguro na direcção certa — se o diferencial diário parar, 7 diferenciais cobrem **mais** do que 7 dias, nunca menos. A regra chama-se agora `pitr-preso-ao-completo`, com canário, e tem ao lado a `pitr-sem-traducao`, que morde se `ciclo.diferencial` deixar de ser diário — porque é a cadência, e não o número 7, que faz a tradução ser verdade. **A lição de método, que vale mais do que a chave:** a regra invertida tinha **canário verde**. O canário prova que uma regra morde, não que ela está certa, e nenhuma das cinco superfícies apanha uma regra que concorda com uma configuração errada. **Os dois comandos:** não há pgBackRest instalado nem `repo1` — ver a cadeia acima | **KAM-105** (D1: o destino do `repo1`) |
| 2 | A métrica «idade do último WAL arquivado» dispara o alerta (> 300 s, P1, ligado a RB-K08) em ≤ 5 min quando o `archive_command` é interrompido em *staging* | **parcial** | **A métrica e o predicado estão; a regra de alerta não se escreve, e a razão é uma regra deste repositório e não uma omissão.** A métrica é `backup_wal_idade_segundos` (`../libs/py-core/src/kamba_core/backup/metricas.py`), e **nenhum processo a serve** — servi-la exige o pgBackRest a correr. Escrever a regra de alerta hoje **põe o `obs_lint` vermelho** pela regra `metrica_sem_produtor`, que existe para cumprir a promessa escrita no `../ops/metricas/catalogo.yaml`: «um alerta que nunca dispara parece cobertura — e é pior do que a sua ausência». **O que ficou preso em código, em vez da regra:** o limite é **300 s** e está prendido ao `rpo_segundos` por um ensaio (`test_o_limite_do_alerta_e_o_rpo`) e por uma regra de *lint* (`limite-do-wal-divergente`) — o alerta dispara exactamente quando o RPO deixa de estar garantido, e dois números diferentes queriam dizer que dispara antes ou depois disso sem nenhum documento o dizer; a fronteira é **estrita** (`> 300`, não `>=`), porque o §9.2 escreve «> 5 min» e a fronteira exacta não é um incidente; a severidade **P1** e o **RB-K08** estão confrontados com o *stub* do runbook e com as duas entradas de `regras_por_escrever`. **E o caso que mais valia errar e não se errou:** «nunca arquivou» dá `inf` e **não 0** — um zero lê-se como «acabou de arquivar», que é exactamente o estado em que o arquivo nunca funcionou, e o alerta não disparava (`test_nunca_arquivou_da_infinito_e_nao_zero`). Pela mesma razão os três *gauges* ficam **ausentes** da exposição sem medição, enquanto o contador aparece a zero: um contador a zero distingue «nenhum restauro falhou» de «o processo não arrancou»; um *gauge* a zero mente. **A injecção de falha em *staging*** exige um *host* a sério | **KAM-105** (D1, pelo processo que sirva a métrica) e **KAM-077** (o *staging* com *host*, que também depende da D1) |
| 3 | PITR provado: com linhas-marcador a 1/s, o restauro para o instante T num *host* descartável contém os marcadores anteriores a T e nenhum posterior | **vazio** | **Não se fez, e não se simulou.** Um PITR provado contra um Postgres local sem repositório, sem WAL arquivado e sem *host* descartável não prova o PITR: prova que um `SELECT` filtra por data. (**Depois:** o KAM-085 provou-o num ensaio local com repositório e WAL arquivado de verdade, num contentor descartável — todos os marcadores anteriores a T presentes e nenhum posterior, `../docs/evidencia/KAM-085.md` §4. A caixa continua vazia: o critério pede o `repo1`, que não existe.) Não há repositório (D1) nem *host* descartável (KAM-077/D1). O que existe e é adjacente: a **forma** do predicado temporal está provada noutro sítio — o `sujeitos_a_reaplicar` do critério 8 decide pela mesma comparação «antes ou depois do instante T», com a **fronteira exacta** num caso próprio —, e isso não se promove a prova de PITR | **KAM-105** (D1) e **KAM-085** (o simulacro cronometrado, que é quem tem o *host* descartável por escrito no bloco) |
| 4 | Restauro completo a partir de `repo1` noutro *host*, com BD sintética ≥ 20 GB: tempo total e débito efectivo medidos; compara-se com o orçamento do doc 09 §8.2 e corrige-se se divergir > 20% | **parcial** | **O restauro não se fez; o instrumento e a comparação estão, e a comparação produziu um resultado.** `cd tools && python -m backup_lint --root .. debito --bytes 20000000000 --segundos 1600` → **100,0 Mbps**, divergência **−11,11%** contra os 1800 s orçamentados, `orcamento_a_corrigir: false`. **O que isto mede é a aritmética do próprio documento, e vale por si:** o §8.2 escreve «BD ≤ 20 GB ≈ 30 min em 100 Mbps» e marca-o ESTIMATIVA; 20 GB a 100 Mbps são **1600 s = 26,7 min**, e os «≈ 30 min» têm **11,1% de folga** — dentro dos 20% do critério, pelo que o orçamento **não se corrige** e isso é a medição e não uma dispensa (`test_o_orcamento_do_doc_09_reconcilia`). **A regra dos 20% é em valor absoluto**, e isso é desenho: um restauro 40% mais **rápido** também invalida o orçamento, porque um orçamento folgado por 40% faz planear um RTO que não se cumpre quando a base crescer. **E a unidade está no nome da métrica de propósito** (`backup_restauro_debito_mbps`): confundir megabits com megabytes dá um factor de 8, e um factor de 8 num orçamento de RTO é a diferença entre 30 minutos e 4 horas | **KAM-105** (D1) e **KAM-085** (o restauro cronometrado de ≥ 20 GB) |
| 5 | Job mensal automático (restauro + contagens + *hash-chain* + *smoke*) corre 2× em *staging* com resultado arquivado; falha gera alerta P2 | **vazio** | **O predicado está; o agendador não existe, e as duas metades de «mensal automático» têm donos diferentes.** O *mensal* é `restauro_devido(agora, ultimo_em, periodo_dias)`, com o relógio por parâmetro e o prazo em coluna (`periodo_dias: 30` no `cobertura.yaml`): `cd tools && python -m backup_lint --root .. restauro --agora 2026-11-07T00:00:00Z --json` → `devido: true`, `agendador: "ausente"`, `credor_do_agendador: "KAM-071/KAM-078"`. **«Nunca correu» devolve `true`** e não «ainda não é tempo»: a rede de segurança que nunca se ensaiou é a que mais precisa do ensaio. **É idempotente** — não escreve nada e não lê relógio —, que é o que permite ao agendador chamá-lo a cada hora sem produzir dois restauros no mesmo dia. **A métrica do desfecho existe** com domínio fechado em três, e o `inconclusivo` não é enfeite: um restauro que não correu porque o *host* descartável não arrancou não é um restauro falhado nem um bem-sucedido, e juntar os dois casos apagava a diferença entre «a rede de segurança está rota» e «não a conseguimos testar» — é a mesma leitura que o bloco do KAM-078 escreve para o *smoke* da Meta. **O que não existe:** agendador (medido: sem `cron`, `repeat:` nem `delay:` nesta árvore), *host* descartável, e `repo1` | **KAM-071/KAM-078** (o agendador) e **KAM-105** (D1) |
| 6 | A chave de cifra tem cópia offline; um restauro numa máquina limpa usando só a cópia offline e o `repo1` tem êxito | **parcial** | **O segredo está registado com o que o torna recuperável; o procedimento e o ensaio não.** `backup_repo_cifra_passphrase` entrou em `../ops/secrets-inventory.yaml` (`python -m secrets_inventory --root . esquema` → **39 segredos, 39 entradas válidas, verde**), e entrou **antes de haver repositório** exactamente por isto: o §8.1 escreve «cópia offline da chave de cifra (sem ela o backup é inútil)», e um segredo sem registo não tem quem lhe guarde essa cópia. **E a entrada escreve uma consequência que o critério não nomeia e que muda o procedimento:** `anel: false`, porque rodar esta passphrase **não re-cifra os backups existentes** — o pgBackRest cifra por repositório, pelo que a rotação exige repositório novo e completo novo, e os backups antigos continuam a precisar da passphrase **antiga**. É por isso que o `rotacao_gatilho: incidente` é o que manda e os 365 dias são proposta. O **procedimento** da cópia offline é mídia física e é o KAM-083 (runbooks); o **ensaio na máquina limpa** precisa do `repo1`. `obrigatorio_em` fica **vazio** de propósito: marcá-la obrigatória em `prod` impedia a pilha de arrancar por um segredo que nada lê | **KAM-083** (o procedimento da cópia offline) e **KAM-105** (D1, pelo ensaio) |
| 7 | `repo1` noutro domínio de falha, fora do *host* primário e na jurisdição decidida em KAM-105; o destino consta do inventário de subprocessadores; enquanto não houver `apd_ref`, `prod` com dados reais não envia para ele (gate) | **parcial** | **O gate — a parte entre parênteses, que é a que protege titulares — está satisfeito e medido. A localização e o inventário não.** O gate é `pode_enviar`, e é **o único sítio** onde se decide se um dado sai: `--classe real --destino repo1` sai com **código 1** e «dados reais para `repo1` sem `apd_ref`: o `../docs/tecnica/08` §13 N2 está em aberto e o ADR-008 exige a autorização antes do primeiro byte»; `--classe real --apd-ref APD/2026/0001` sai com 0; a omissão é `synthetic`, que é a do compose de produção. **O caso que mais importa e que um gate ingénuo falharia:** um `apd_ref: "pendente"` — ou `TODO`, `n/a`, `none`, `-` — **não abre o gate** (`test_os_marcadores_nao_abrem_o_gate`), porque um marcador num ficheiro de configuração parece uma referência; e uma classe desconhecida (`rael`) nega por omissão. **O ensaio itera a lista inteira — os 16 marcadores, cada um em três formas (como está, em maiúsculas e com espaços) — e isso é uma emenda:** a primeira versão escrevia oito cadeias à mão, duas das quais (`""` e `"  "`) não são marcadores, porque saem pelo `strip()` antes de a lista ser consultada; **6 dos 16** estavam exercitados, e apagar os outros dez deixava a suite verde. Uma amostra escrita à mão prova os itens de que alguém se lembrou. **E o funil é um só, prendido pelo comportamento:** os comandos têm saída de texto **e** `--json`, e `test_os_dois_formatos_dizem_a_mesma_coisa_sobre_o_envio` exige que os dois recusem o mesmo pedido com o mesmo código. **O que esta célula afirmava e não era verdade:** dizia «prendido **estruturalmente**» por um ensaio chamado `test_o_funil_e_um_so`, que **não existe** — existe a classe `TestOFunilEUmSo`, com seis ensaios de nomes diferentes, e nenhum portão deste repositório verifica um nome de ensaio citado em prosa. A revisão adversarial furou a parte estrutural: um segundo funil chamado por referência indirecta (`getattr(politica, "pode_" + "enviar")`) contornou o gate por inteiro — saída **0** onde devia ser 1 — e os **três** ensaios de árvore sintáctica passaram todos, porque contam `ast.Call` com `func.attr == "pode_enviar"` e um `getattr` não é isso. Só o ensaio de comportamento o apanhou. **O furo que esse achado abriu está fechado por igualdade de conjuntos:** `test_os_comandos_com_guarda_sao_exactamente_os_que_escrevem` descobre no analisador os comandos que levam `--classe` e, na árvore, os `_comando_*` que chamam o `_imprimir`, e exige que sejam o **mesmo conjunto** — um comando novo que escreva resultado sem guarda reprova sem ninguém se lembrar dele, que era precisamente o que a lista de dois nomes escrita à mão não fazia. **A forma do «fora do *host* primário»** está verificada: `repo1-host` obrigatório (sem ele o `repo1-path` é um caminho da própria máquina, que é o defeito do doc 11 que o §8.1 corrige) e `repo1-path` fora do `PGDATA`, as duas com canário. **O que falta:** a jurisdição é a **D1**, e o inventário de subprocessadores é o **KAM-069** — e nenhum dos dois se escreve aqui sem inventar um fornecedor | **KAM-105** (D1: jurisdição e domínio de falha) e **KAM-069** (o inventário de subprocessadores) |
| 8 | Reaplicação do *erasure ledger* após restauro: com um sujeito apagado e um backup anterior ao apagamento, o *script* de reaplicação remove o sujeito (fixture) | **parcial** | **Esta caixa esteve marcada e volta a vazia, e a razão é a regra que este bloco já cita no critério 1 do KAM-080: «uma caixa marcada com prova que não é a pedida é pior do que uma caixa vazia».** O verbo do critério é **remove**, e nada remove: o que se entrega é um filtro puro que devolve uma lista ordenada. A defesa que a primeira versão escrevia — que os «Detalhes Técnicos» dizem «aqui existe só o *hook* e a fixture», pelo que é essa frase e não a palavra «*script*» que define o âmbito — é um argumento de **âmbito** e não prova do verbo. É verdade e não basta: pode justificar que o resto seja de outro ticket, não que esta caixa feche. Foi achado da revisão adversarial, e a emenda é esta. **O que está entregue e medido**, e que é a metade que sobrevive a esta correcção: o *hook* é `sujeitos_a_reaplicar(ledger, restaurado_de)` e a fixture é um ficheiro no disco (`../tools/backup_lint/tests/fixtures/erasure_ledger.yaml`), com quatro sujeitos que declaram cada um a resposta esperada **e a razão** — pelo que a tabela de casos se lê sem abrir a suite. **O predicado, e porque não é «reaplicar tudo»:** o backup é de T; quem foi apagado em T' > T **volta** com o restauro e tem de ser reaplicado; quem foi apagado em T' ≤ T não está na cópia. Filtrar não é elegância: um *script* que reaplicasse o ledger inteiro faria `DELETE` sobre linhas inexistentes e, num ledger grande, isso transforma um restauro de 30 minutos num de horas. **A fronteira exacta** (T' = T) tem caso próprio e a resposta é «não reaplicar», e há um ensaio que exige que a fixture **cubra as duas respostas e a fronteira** — uma fixture só com `reaplicar: true` passava com um predicado que devolvesse o ledger inteiro. **É idempotente** e a ordem é cronológica, que é o que mantém o `audit_log` do restauro a contar a mesma história que o original. **E o que esta caixa não inclui, dito:** o `DELETE` em si, e a tabela `erasure_ledger(subject_ref, erased_at)`, que são o **KAM-070** — um apagamento escrito contra uma tabela que não existe não se consegue ensaiar | **KAM-070** (o `DELETE`, a tabela `erasure_ledger` e o *script* que remove) |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Todos os Critérios de Aceitação satisfeitos e demonstráveis | **não satisfeito** | Dos oito: **0 satisfeitos**, **6 parciais** (1, 2, 4, 6, 7, 8) e **2 vazios** (3, 5). **Os números desta célula foram contados na coluna «Credor» da tabela acima e não lidos**, e a contagem corrigiu duas afirmações que a revisão adversarial apanhou: a D1/KAM-105 é credora de **sete** das oito caixas (todas menos a 8), e não de seis; e **nenhuma** caixa de critério tem a **D6** como credora — a D6 aparece numa linha de `cobertura` e numa pergunta devolvida, que não são caixas. Nenhum dos oito se resolve neste ramo. Os outros credores, uma vez cada: o agendador (KAM-071/KAM-078), o inventário de subprocessadores (KAM-069), o procedimento de cópia offline (KAM-083), o simulacro cronometrado (KAM-085), o *staging* com *host* (KAM-077) e o contrato do *erasure ledger* (KAM-070) | os credores dos critérios 1 a 8 |
| 2 | Backups cifrados; chaves no cofre e cópia offline; sem segredos em logs ou configuração versionada | **parcial** | **A metade «sem segredos» está satisfeita e medida:** `python -m scan_secrets --root . tree` → **limpo**, e nenhuma chave sensível do `pgbackrest.conf` tem valor literal — as seis entram por `${NOME:?razão}`, que faz a configuração **recusar-se a funcionar** sem o valor em vez de funcionar com um vazio. Há regra de *lint* (`segredo-em-claro`) com **dois** canários, e o segundo é o que importa: um `${NOME:-omissão}` também morde, porque com omissão a configuração **funciona** contra um palpite. Há ainda um ensaio que repete a verificação fora do `REGRAS` (`test_nenhuma_chave_sensivel_tem_valor_literal`), porque uma regra pode ser desligada da tupla e o ensaio não. **As chaves no cofre:** os dois segredos estão no inventário, com o perfil de **escrita** e o de **leitura** separados (`instancias: provedor`), que é a defesa contra *ransomware* do §8.3 — uma credencial única que produção detenha e possa escrever faz do repositório mais uma coisa que um atacante apaga. **O que não se demonstrou:** «backups cifrados» não se demonstra sem backup, e a **cópia offline** é procedimento | **KAM-083** (cópia offline) e **KAM-105** (D1) |
| 3 | Destino registado no inventário de subprocessadores e coberto por `apd_ref` antes de dados reais (ADR-008) | **não satisfeito** | **A segunda metade está satisfeita e é a que protege titulares** — o gate do critério 7 recusa `real` sem `apd_ref`, hoje **sempre**, porque não há destino nenhum. A primeira **não**: não há destino para registar. O `cobertura.yaml` tem `destinos: []` e um `destinos_por_decidir` que escreve as quatro exigências do `repo1` (outro domínio de falha, jurisdição da D1, inventário KAM-069, `apd_ref` antes de dados reais) com o credor — em vez de um FQDN por antecipação, que **passava o gate** e mandava cópias de bases inteiras para um sítio que ninguém decidiu | **KAM-069** (o inventário) e **KAM-105** (D1) |
| 4 | Métricas e alertas de backup nascem com o ticket e têm runbook (RB-K08) | **parcial** | **As métricas nascem e o runbook existe; os alertas não se escrevem, pela regra do critério 2.** As quatro métricas estão declaradas e **no catálogo** com `exposta_por: []`, que é a declaração que o `obs_lint` lê para recusar uma regra que as cite. `python tools/obs_lint/contar_metricas.py` → **23 módulos, 128 nomes** (eram 22 e 124, depois de a `main` trazer o módulo do KAM-055), e as declaradas vão a **130** pela reconciliação `+2` do `services/com`; a propagação foi às quatro superfícies que citam os números (`../docs/observabilidade.md` §1, §2.1 e §2.2, e a nota do bloco do KAM-080 aqui ao lado), e `python -m obs_lint --root . lint` → **0 achados** com **31 métricas no catálogo**, `canario` → **16 negativas, 2 positivas, todas mordem**. **O runbook RB-K08 foi actualizado** e passou a dizer o que antes não dizia: que a configuração existe, que não está montada, e que por isso **hoje não há backup para restaurar** por quem lá caia num incidente — o que é o estado do sistema e não uma lacuna da página. A série «idade do WAL» do catálogo saiu de `inexistente` para `declarada_nao_exposta`. **E as duas entradas de `regras_por_escrever` passaram a dizer o que hoje falta** — não a métrica, mas o processo que a sirva —, com uma regra de *lint* (`falta-desactualizada`) e canário a prender a prosa à declaração: é o defeito que **nenhum outro portão deste repositório vê**, porque uma divergência entre prosa e código não dá erro em sítio nenhum | **KAM-105** (D1, pelo processo que sirva as métricas) |
| 5 | Dois revisores (dados de todos os tenants); documentação e orçamento de RTO actualizados | **parcial** | **Documentação:** `../infra/backup/README.md`, `../tools/backup_lint/README.md`, esta secção, o `../docs/evidencia/KAM-079.md`, o RB-K08 e as quatro superfícies de números da observabilidade. **O orçamento de RTO: verificou-se e não se corrigiu, e é isso a medição** — os «≈ 30 min para 20 GB a 100 Mbps» do §8.2 são 1600 s de aritmética contra 1800 s escritos, 11,1% de folga, **dentro** dos 20% do critério 4. Corrigi-lo sem medição de restauro real era trocar uma estimativa por outra. **Dois revisores:** uma revisão adversarial correu sobre este ramo e os achados estão no corpo do PR; a **segunda revisão humana** é do fundador e não de quem executa | **o fundador** (a segunda revisão humana) e **KAM-085** (o número medido que substitui a aritmética) |

#### As perguntas que ficam com o fundador

| # | Pergunta | Porque não é de quem executa |
|---|---|---|
| 1 | **D1** (KAM-105) — jurisdição e fornecedor do `repo1` | Decisão aberta, e é a credora de **sete** das oito caixas de critério — contado na coluna, todas menos a 8. Não é só «falta decidir»: sem fornecedor não há FQDN, sem FQDN não há linha na *allowlist* do `proxy-saida` nem entrada no inventário de subprocessadores, e sem repositório o `archive_mode` não se pode ligar sem encher o disco do `postgres`. A configuração está escrita com as seis chaves de destino e de segredo **ausentes do ficheiro**, a vir do ambiente pelo `PGBACKREST_*`, para que ligar seja fornecer o destino e não reescrever nada — e sem elas o pgBackRest para com «missing required option», medido |
| 2 | **D6** — SeaweedFS ou S3 gerido | **Fechada a 2026-12-05 por SeaweedFS** (decisão do fundador, `../docs/tecnica/00_Arquitectura_Solucao.md` §13.3, registada pelo KAM-257). A regra de replicação do `seaweedfs` ainda não tem ticket. Quando o KAM-079 entregou: decide a cobertura dos **objectos do STO**, que é a única linha `por_cobrir` da cobertura que não depende da D1. «Replicação do bucket para o repositório» pressupõe saber que armazenamento é; o `seaweedfs` está atrás do perfil `sto-proprio` desde o KAM-076, e escrever uma regra de replicação para um dos dois era escolher a D6 aqui |
| 3 | **O *object lock* fica NÃO VERIFICADO, e a alternativa custa um *host*** | O bloco marca-o NÃO VERIFICADO e nomeia a alternativa: um *host* de backup que **puxa**. O `../docs/evidencia/KAM-011-seaweedfs.md` §3.3 mediu o *object lock* e é **INDÍCIO** — a sonda não prova que a retenção sobreviva a um reinício (os dados estavam em `tmpfs`) nem que não se contorne fora da API S3. O que fica em código é a **separação de perfis de credencial** (escrita de produção, leitura do restauro); o *host* que puxa é um segundo *host*, que é a D1 outra vez |
| 4 | **Ligar o `backup_lint` a um portão?** | Acrescentar um contexto exigido a `main` — ou mudar o **critério** de um alvo `ci-*` que já bloqueia — é alteração de regra de bloqueio. A medição é esta: o *lint* dá **0 achados** sobre a árvore e o canário **38 de 38 casos a morder, a exercitar 10 de 10 regras**, pelo que ligá-lo não reprovaria a árvore de hoje. **Não se mexeu em `.github/rulesets/` nem no `ci.yaml`**; ligar é uma linha no `Makefile`, no alvo `ci-2`, ao lado do `log-lint`. A suite de testes **já** corre no *gate* 4, como as outras de `tools/`, porque esse portão é sobre testes e não sobre esta configuração |
| 5 | **O `repo1` entra na *allowlist* como destino sem dono declarado, e é o mais caro dessa classe** | O critério 3 do KAM-076 está **parcial** por destinos que a *allowlist* nomeia e nenhum serviço declara — hoje o facilitador e o STT. O `repo1` é da mesma classe, com uma diferença: os outros são chamadas a uma API, e este recebe **cópias de bases de dados inteiras**. **Não se diz quantos são nem qual é o enésimo:** um ordinal aqui é uma afirmação sobre a ordem de fusão e não sobre o código, e fica falso se outro PR acrescentar um destino sem dono primeiro, sem ninguém tocar nesta linha. A recomendação medida é que a linha da *allowlist*, a entrada no inventário de subprocessadores (KAM-069) e o `apd_ref` entrem **no mesmo PR** que o FQDN — e não em dois, porque é entre os dois que a transferência fica aberta sem autorização |
| 6 | **O `lint_bloco` está sem folga, e o piso é de outro ticket** | Esta secção de verificação leva o `medidos` do `tools/lint_bloco` de **85** para **86**. As duas restrições que o `test_os_pisos_valem_alguma_coisa` e o `test_os_pisos_da_arvore_real_ficam_abaixo_do_medido` impõem juntas são `medidos // 2 <= MINIMO_DE_BLOCOS_MEDIDOS <= medidos`, e `86 // 2` são **43**: o piso **sobe para 43**, porque o KAM-069 (#156) fundiu primeiro e trouxe o 86.º bloco. Medido na árvore desta fusão e não copiado — `medidos 86 | piso exigido 43 | piso actual 43`, com `piso - exigido` a **zero**. **Uma versão anterior desta célula dizia «de 83 para 84, e subiu-se para 42»:** verdadeiro no ramo isolado e falso depois de integrar, porque o KAM-182 fundiu entretanto com a mesma emenda. **E não é um caso isolado:** desde os 81 blocos que o `lint_bloco` media quando nasceu, pagaram esta linha **cinco** secções — a do KAM-108, a do KAM-055, a do KAM-182, a do KAM-069 e esta —, pelo que a emenda é a **cadência** do desenho e não uma excepção. **E «folga» tem de dizer qual, porque as duas leituras dão números diferentes e as duas estão certas:** `piso - exigido` é **zero**, e **faltam dois blocos** para a próxima emenda — o 43 serve até aos 87 medidos, e ao 88.º `88 // 2` são 44. Fica escrita a conta e não a palavra, porque a mesma palavra foi usada nos dois sentidos na integração deste ticket. Não se nomeia aqui quem pagará essa emenda — há ramos abertos com secções por fundir, e qual aterra em segundo decide-se na fusão, nunca em antecipação. **A versão anterior desta frase dizia «o KAM-055 trouxe o terceiro, e este o quarto», e era falsa:** contado desde os 81, este é o terceiro, e o ordinal era além disso uma afirmação sobre a **ordem de fusão** — ficava errado se outro PR com secção de verificação fundisse primeiro, sem ninguém tocar numa linha. **E o literal da mutação tinha a mesma dívida, medida:** em `06b8aba2` a constante já era 41 e o literal do `mutacao.py` dizia 40, pelo que a mutação do piso saía «NÃO APLICOU» na `main` e a prova não existia; este ramo põe os dois em 43 — com o piso em metade do medido, cada dois blocos de verificação novos pedem uma emenda a uma constante que vive no ticket de outra pessoa. A pergunta não é se esta subida está certa (está, e é medida): é se o **KAM-183**, que governa a regra, quer esta cadência |

---

## KAM-080 — Métricas, logs JSON e alertas (Prometheus, Grafana, Loki)

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 0 |
| Tipo | feature |
| Prioridade | P0 |
| Estimativa | L |
| Dependências | KAM-076 |
| Bloqueia | KAM-081, KAM-082, KAM-083, KAM-187, KAM-259 |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../docs/tecnica/09_Topologia_Operacao_Escala.md` (§9, §13), `../docs/tecnica/08_Seguranca_Conformidade.md` (§7.3), `../docs/tecnica/evidencia/E1_Meta_WhatsApp.md` (§1, §5), ADR-010, ADR-018 |

### Contexto
O ADR-018 fixa observabilidade leve no Piloto: métricas próprias, logs sem conteúdo e custo por tenant; Langfuse fica fora de produção porque exige quatro serviços de estado e 16 GiB e os seus *traces* contêm conversas (transferência sob ADR-008). A sonda sintética externa é a única forma de detectar que o ingress parou sem alertas internos. A regra do doc 09 §9.2 é «alerta sem runbook é removido»; os runbooks completos são KAM-083 (depende deste), pelo que este ticket cria os *stubs* RB-K01 a RB-K10 (título, gatilho, severidade) e o *lint* que impede alertas sem `runbook_url`.

### Objectivo
Pôr em funcionamento métricas, logs JSON sem conteúdo, painéis, 12 alertas testados e uma sonda externa, desde a Fase 0, para que custo e fiabilidade existam desde o código.

### Critérios de Aceitação
- [ ] Logs JSON em todos os serviços, enviados por Alloy/Vector para Loki (instância única, retenção 30 dias); uma mensagem sintética com número de telefone e texto-canário não deixa nem o telefone nem o texto em Loki (teste de canário).
- [ ] Métricas Prometheus presentes: mensagens recebidas/enviadas por tenant; latência de ingress e de resposta (p50/p95/p99); fila (profundidade e idade do mais antigo); *handoff*; callbacks (ok/falhados/reconciliados); custo LLM por tenant; erros Meta 130429 e 131049; `quality_rating`; idade do WAL; memória/CPU por serviço.
- [ ] *Lint* de cardinalidade: `tenant_id` permitido como etiqueta; `contact_id`, telefone e BSUID proibidos (o CI falha).
- [ ] As 12 regras do doc 09 §9.2 existem com severidade P1/P2/P3 e `runbook_url` válido; cada uma dispara numa injecção de falha em *staging* e chega ao canal certo; CI falha para alerta sem runbook.
- [ ] Sonda externa (fora do *host* e do fornecedor) envia uma mensagem de teste a cada 5 min ao número de teste de produção e verifica `/healthz`; ao parar o GWY em *staging*, o alerta P1 «ingress parado» é recebido em ≤ 11 min.
- [ ] Painéis como código (JSON provisionado): caminho de venda, Meta, pagamentos, infraestrutura; Grafana só por VPN; consumo da pilha de monitorização medido (alvo ≤ 1,5 GB, ESTIMATIVA).
- [ ] Os webhooks de *status* persistem `pricing` (`billable`, `category`, `type`) por mensagem, expostos como métrica agregada por tenant e categoria.

### Detalhes Técnicos
- **Componentes:** OBS (Prometheus, Alertmanager, Grafana, Loki, Alloy/Vector, *exporters*), GWY, AGR, EVT, HND, LLM. Campos de log permitidos em `../docs/tecnica/08` §7.3; nunca conteúdo de mensagens (X-11 é de KAM-068; aqui é o teste de canário).
- Alertas (doc 09 §9.2): ingress parado (sonda 2× ou 0 mensagens > 10 min em horário comercial, P1); fila (idade > 2 min, P2); latência (p95 > 8 s por 10 min, P2); callbacks (falhas HMAC > 3/h ou pagamento por reconhecer, P1); WAL (> 5 min, P1); restauro mensal falhado (P2); *quality rating* (amarelo P3, vermelho P1); *free tier* (80% P3, 100% P2); `account_update` (P2); orçamento LLM (> 80% do diário, P3); segredo a expirar (< 14 dias, P3); memória (> 80% sustentada, P3).
- Horário comercial: 07:00–23:00 WAT. A sonda não transporta dados pessoais, mas o serviço escolhido regista-se no inventário de subprocessadores (KAM-069).
- A tabela de chamadas LLM sem conteúdo é de KAM-030 (`llm_call_log`); aqui só se exporta a métrica.

### Testes Requeridos
- Canário de PII em Loki; *lint* de etiquetas; validação das regras de alerta (`promtool`) e injecção de falha por alerta.
- Teste da sonda externa com GWY parado; verificação de retenção Loki de 30 dias na configuração.

### Definition of Done
- [ ] Todos os Critérios de Aceitação satisfeitos e demonstráveis.
- [x] Logs sem conteúdo nem identificadores directos; sem segredos em logs ou painéis (ADR-010).
- [ ] Métricas e custo nascem com a funcionalidade (ADR-018); painéis versionados.
- [x] 0 alertas sem runbook (existe *stub* para cada `runbook_url`).
- [x] Documentação actualizada (catálogo de métricas, canal de alertas e escalamento inicial).

### Handoff para Claude Code
```text
És o executor do ticket KAM-080 da KAMBÁ (plataforma WhatsApp-native de comércio conversacional para Angola).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-080), docs/tecnica/09_Topologia_Operacao_Escala.md (§9, §13),
docs/tecnica/08_Seguranca_Conformidade.md (§7.3) e o Compose de KAM-076.
Objectivo: métricas, logs JSON sem conteúdo, painéis, 12 alertas com runbook e sonda sintética externa.
- Prometheus/Alertmanager/Grafana/Loki/Alloy como código; Loki 30 dias; etiquetas proibidas: contact_id, telefone, BSUID.
- Cria os stubs RB-K01..RB-K10 e o lint que falha se um alerta não tiver runbook_url válido.
- Escreve o teste de canário de PII e os testes de injecção de falha por alerta; a sonda corre fora do host.
- Nunca registes conteúdo de mensagens; não instales Langfuse em produção.
Não expandas escopo: runbooks completos (KAM-083), SLOs (KAM-082), custo (KAM-081). PR com o template da §7.
```

### Verificação dos Critérios de Aceitação

Doze caixas — 7 critérios e 5 linhas de DoD —, **3 marcadas (DoD 2, 4 e 5) e 9
vazias ou parciais**. Nenhuma fica sem razão escrita, e **cada uma das nove
nomeia o seu credor** — porque uma caixa vazia sem credor é trabalho que ninguém
reclama. Os comandos e os números estão em
[`../docs/evidencia/KAM-080.md`](../docs/evidencia/KAM-080.md); a leitura
operacional está em [`../docs/observabilidade.md`](../docs/observabilidade.md).

**Quatro dos nove credores não são de quem executa**, e vale dizê-lo à cabeça: a
**licença AGPL-3.0** do Grafana e do Loki (critérios 1 e 6), o **portão** do
*lint* de cardinalidade (critério 3), o **canal de alertas** e o inventário de
subprocessadores (critério 4), e a **ausência de *staging* e de produção**
(critérios 4 e 5).

> **A medição que explica quase tudo o que fica vazio.** Das **115** métricas
> declaradas em código, **23** estavam servidas por algum processo e só **7**
> eram alcançáveis numa pilha de `docker compose` (`gwy` 5, `com` 2). Este
> ticket expôs o AGR (**44**) e passa a **51** alcançáveis. As restantes não
> estão por esquecimento: os **dez** módulos `outbound`, `metering`, `hnd`,
> `qualidade`, `coexistencia`, `avisos`, `consentimento`, `modos`, `onboarding`
> e `provisioning` do `packages/core-ts` **não são importados por nenhum
> serviço** (medido: `grep -rn "core-ts/outbound" services` dá zero). São
> biblioteca à espera de quem as ligue, e expô-las publicava **zeros
> permanentes** — que é o defeito que o KAM-076 recusou ao não acrescentar um
> `scrape_config` para um `/metrics` inexistente.
>
> **E o número de declaradas sobe sem que os outros dois subam**, o que é a
> própria tese deste ticket com um exemplo que não é meu: entre a primeira
> medição e a integração final, o **KAM-091** fundiu com um
> `provisioning/metricas.ts` de **6** métricas que nenhum serviço importa — as
> declaradas passaram de 109 a 115 e as servidas ficaram nas mesmas. O problema
> não é faltarem métricas; é faltarem serviços que as importem.
>
> **E uma segunda vez, já depois deste ticket fundir:** o **KAM-116** trouxe um
> `sms/metricas.ts` de **sete** nomes que nenhum serviço importa — quem liga a
> porta `SmsProvider` é o KAM-086 —, e as declaradas passaram de 115 a **122**
> com as servidas e as alcançáveis nas mesmas. Os números acima são os da
> medição **deste** ticket e ficam como estavam; o de hoje lê-se do
> `tools/obs_lint/contar_metricas.py`, e a prosa que o cita está em
> `../docs/observabilidade.md` §2.1.
>
> **E uma terceira, com uma diferença de sítio:** o **KAM-048** trouxe um
> `services/com/src/servicos/reminders/metricas.ts` de **três** nomes, e as
> declaradas passaram de 122 a **125**, outra vez com as servidas e as
> alcançáveis nas mesmas. Os dois anteriores eram biblioteca em
> `packages/core-ts`; este vive **dentro de um serviço** que não o expõe —
> quem vai ligar o módulo dos lembretes é o KAM-071. «Está dentro de um
> serviço» não quer dizer «é servido», e o inventário do `obs_lint` foi outra
> vez o que o apanhou.
>
> **E o KAM-079, que é um terceiro degrau e não um quarto exemplo:** trouxe um
> `libs/py-core/src/kamba_core/backup/metricas.py` de **quatro** nomes, e as
> declaradas passaram de 126 a **130**, com as servidas e as alcançáveis nas
> mesmas. É o único em Python, mas o que o distingue é outra coisa: **a fonte
> dos seus valores não está no processo que o importar** — lêem-se do
> `pgbackrest info` de fora, e por isso três das quatro são *gauges*. E é por
> isso que é um degrau próprio: os lembretes do KAM-048 faltam na **exposição**,
> o pagamento do KAM-055 falta na **recolha**, e este falta **na fonte** — não
> há pgBackRest a correr, porque não há `repo1`, porque a **D1/KAM-105** não
> decidiu. Das três faltas, é a única que não se fecha com um `scrape_config`
> nem com um `import`.
>
> **Sem ordinal, de propósito.** A primeira versão desta nota dizia «o
> primeiro» — uma afirmação sobre a ordem de fusão e não sobre o código, e o
> KAM-055 trouxe um `services/com/src/payments/metricas.ts` pelo mesmo caminho,
> e já está nesta árvore. A propriedade vale nas duas ordens; o ordinal não.
>
> **E o KAM-055 fundiu com o caso paralelo que a nota acima nomeia**, pelo que a
> classe tem dois membros. **O degrau dele é outro:** o
> `services/com/src/payments/metricas.ts` traz **um** nome que **é** importado e
> servido — o processo do consumidor de pagamentos expõe-no no seu `/metrics` —, e
> o que lhe falta é ser **alcançável**, porque o `scrape_config` do `com` aponta
> para a 3002 e aquele processo serve na 3013. Acrescentar um alvo para um
> processo que o `compose` não levanta produz o `up 0` permanente que o critério 4
> do KAM-076 recusa, pelo que a caixa «Custo e métricas» daquele ticket fica
> devolvida com credor **KAM-080** — isto é, com credor **este** ticket. Medido
> neste ramo com a `main` em `fe40048`: **22 módulos, 124 nomes**, 126 declaradas.
> Nenhuma caixa deste epic muda.
>
> **E o KAM-099 trouxe outro membro da classe de cima, dentro de um serviço:** o
> `services/onboarding-web/src/painel/metricas.ts` declara **dois** nomes
> (`painel_pedidos_total{rota}` e `painel_erros_total{rota,motivo}`), que as
> rotas do painel **importam e contam** e que nenhum processo serve: o
> `onboarding-web` não tem rota `/metrics`. Medido no ramo do KAM-099 sobre a
> `publico/main` em `b55d2a84`: **24 módulos, 133 nomes**, 135 declaradas.
> Nenhuma caixa deste epic muda. **O KAM-190 deu-lhe a rota**, e o Prometheus
> raspa-o (`job` `onboarding_web`); os nomes não mudaram, e as contagens também
> não.
>
> **E o KAM-193 trouxe um módulo de `libs/py-core` que é servido:** o
> `libs/py-core/src/kamba_core/idx/metricas.py` declara **três** nomes
> (`idx_query_ms{ramo,modo}`, `idx_results_total` e `idx_mode{modo}`), que o
> executor do `search_catalog` escreve e a `/metrics` do AGR serve. Medido no ramo
> do KAM-193 sobre a `publico/main` em `f7e32c84`: **25 módulos, 136 nomes**, 138
> declaradas, e as restantes nas mesmas. Nenhuma caixa deste epic muda.
>
> **E o KAM-089 trouxe outro, da classe do `sms`:** o
> `packages/core-ts/src/revisao/metricas.ts` declara **quatro** nomes (o p90 do
> tempo útil até à primeira decisão, os casos por tipo e estado, os casos pela
> última decisão e a taxa de falsos aprovados), que nenhum serviço importa — a
> fila de revisão não tem processo próprio. Medido no ramo do KAM-089 com a
> `publico/main` integrada em `ac3f9527`: **26 módulos, 140 nomes**, 142 declaradas.
> Nenhuma caixa deste epic muda.
>
> **E o KAM-063 acrescentou dois nomes ao módulo do IDX, sem módulo novo:**
> `embedding_latency_ms{uso}` e `embedding_fallback_total{motivo}`, servidos pela
> mesma `/metrics` do AGR. Medido no ramo do KAM-063 sobre a `publico/main` em
> `a6bb0ae0`: **26 módulos, 142 nomes**, 144 declaradas. Nenhuma caixa deste epic muda.
> **E o KAM-194 trouxe dois nomes que nascem servidos e raspados:** o
> `packages/core-ts/src/eventos/metricas_ponte.ts` é módulo novo com **um**
> (`evt_ponte_total{outcome}`, servido pelo `ponte.ts` na 3194, `job` `ponte`), e
> o `kamba_core.idx.metricas` ganha o `idx_reindexed_total` (servido pelo processo
> do IDX na 8061, `job` `idx`). Medido no ramo do KAM-194 com a `publico/main`
> integrada em `aff72d29`: **27 módulos, 144 nomes**, 146 declaradas, e as
> restantes nas mesmas. Nenhuma caixa deste epic muda.
> **E o KAM-095 trouxe um módulo importado e não servido:** o
> `packages/core-ts/src/capacidade/metricas.ts`, com **cinco** nomes da lista de
> espera do limite de onboarding, que o `onboarding-web` importa e não serve (não
> tem rota `/metrics`; quem as vai servir é o processo de lote, credor KAM-092).
> Medido no ramo do KAM-095 com a `publico/main` integrada em `ec22756c`: **28 módulos,
> 149 nomes**, 151 declaradas, e as restantes mais cinco. Nenhuma caixa deste
> epic muda.
> **E o KAM-117 trouxe um módulo declarado e não servido:** o
> `libs/py-core/src/kamba_core/kpis/metricas.py`, com **três** *gauges* dos KPIs
> de onboarding, churn e dormentes, cujos valores saem de um *job* de lote sem
> `/metrics`. Medido no ramo do KAM-117 sobre a `publico/main` em `0c393555`:
> **29 módulos, 152 nomes**, 154 declaradas, e as restantes mais três. Nenhuma
> caixa deste epic muda.
> **E o KAM-200 trouxe um módulo servido e citado por regra no mesmo PR:** o
> `packages/core-ts/src/trust/metricas.ts`, com **três** contadores de Trust &
> Safety que o processo de lote do onboarding serve e duas regras do
> `kamba-trust.yml` citam. Medido no ramo do KAM-200 sobre a `publico/main` em
> `234e4739`: **30 módulos, 155 nomes**, 157 declaradas, e as restantes nas
> mesmas. Nenhuma caixa deste epic muda.
> **E o KAM-210 trouxe outro:** o `packages/core-ts/src/offboarding/metricas.ts`,
> com **dois** *gauges* e **um** contador do off-boarding que o processo de lote
> do onboarding serve e a regra do `kamba-offboarding.yml` cita. Medido no ramo
> do KAM-210 sobre a `publico/main` em `94502bc6`: **31 módulos, 158 nomes**,
> 160 declaradas, e as restantes nas mesmas. Nenhuma caixa deste epic muda.
>
> **E o KAM-203 trouxe outro no mesmo processo:** o
> `packages/core-ts/src/confianca/metricas.ts`, com **dois** contadores do
> recálculo da confiança, que o processo de lote do onboarding serve e a regra
> `confianca_recalculo_com_falhas` cita. Medido no ramo do KAM-203 com a
> `publico/main` integrada em `61900afe` (o KAM-210 já fundido): **32 módulos,
> 160 nomes**, 162 declaradas, e as restantes nas mesmas. Nenhuma caixa deste
> epic muda.
>
> **E o KAM-219 trouxe outro, do `tenant_guard`:** o
> `packages/core-ts/src/tenant_guard/metricas.ts`, com **um** contador da recusa
> `42501` da base sobre `platform.trust_level`, que o `onboarding-lote`, o `com`
> e o `worker-canal-entrada` servem e a regra `confianca_tecto_escrita_recusada`
> cita. Medido no ramo do KAM-219 sobre a `publico/main` em `f0a31b54`: **33
> módulos, 161 nomes**, 163 declaradas, e as restantes nas mesmas. Nenhuma caixa
> deste epic muda.
>
> **E o KAM-225 trouxe o par dele, em Python:** o
> `libs/py-core/src/kamba_core/registo_pg/metricas.py`, com **dois** nomes: o
> contador da mesma recusa lida do registo do PostgreSQL e a idade do registo,
> que o recolector `registo-pg` serve e as regras `confianca_tecto_recusado_no_registo`
> e `registo_pg_registo_parado` citam. Medido no ramo do KAM-225 sobre a
> `publico/main` em `95826f19`: **34 módulos, 163 nomes**, 165 declaradas, e as
> restantes nas mesmas. Nenhuma caixa deste epic muda.
>
> É por isso que **8 das 12 linhas do §9.2 não se escreveram**. Um alerta sobre
> uma série que ninguém produz nunca dispara, e um alerta que nunca dispara
> **parece cobertura** — é pior do que a sua ausência, porque ninguém volta a
> olhar. As oito estão nomeadas, uma a uma, com o que falta e o credor, em
> `regras_por_escrever` de [`../ops/metricas/catalogo.yaml`](../ops/metricas/catalogo.yaml).
>
> **A aritmética, corrigida pela revisão adversarial.** O ficheiro tem **8
> regras**, que cobrem **4 das 12 linhas** do §9.2 — a fila dá duas regras, uma
> por serviço — mais **3** que não são do §9.2 (o `alvo_em_baixo`, e os dois que
> o KAM-037 deixou escritos). A versão anterior desta secção dizia «6 das 12» em
> cinco ficheiros, e **sobredeclarava a cobertura**: contava como linhas do §9.2
> os dois do KAM-037. 4 + 8 = 12.

| # | Critério | Estado | Evidência / credor |
|---|---|---|---|
| 1 | Logs JSON em todos os serviços → Alloy/Vector → Loki (30 d); canário de telefone e texto não deixa nada em Loki | **parcial** | **Os logs existem e são verificados**: os cinco serviços instalam o *logger* tipado (12 campos de *allowlist*, `docs/tecnica/08` §7.3), o gate 2 recusa quem escreva fora dele (`make log-lint`, com canário) e o gate 6 corre o **X-11** sobre 1 030 *fixtures* pelos dois *loggers*, exigindo saída igual byte a byte e zero achados — é o canário de PII, e já existia (KAM-068). **O que não existe é o destino:** não há Loki, nem Alloy, nem Vector, e nada envia nada. **Credor: decisão de licença** — o Loki é **AGPL-3.0**, que o `../ci/licenses.yaml` nega por prefixo, e a evidência do KAM-076 já escreveu que «entrar exige fechar a licença com um ADR». **A caixa fica vazia e não se marca com o X-11:** medir o emissor não é medir o Loki, e uma caixa marcada com prova que não é a pedida é pior do que uma caixa vazia |
| 2 | Métricas Prometheus presentes (12 séries nomeadas) | **parcial** | A tabela `series_do_criterio_2` do catálogo dá o estado das **doze**, uma a uma, e os números abaixo são os campos `estado:` contados nela e não uma leitura: **4 expostas** (mensagens recebidas, latência de ingress, fila, *handoff* — e o AGR expõe as suas por inteiro, que são outras e não entram nestas doze), **6 declaradas e não expostas** (mensagens enviadas, latência de resposta, callbacks, custo LLM, `quality_rating` e **idade do WAL**), **2 inexistentes** (erros Meta `130429`/`131049`, memória/CPU). Credores: o ticket que ligar o estágio de saída, **KAM-071/KAM-078** (o processo que serve a idade do WAL, declarada pelo KAM-079) e um *exporter* de contentores (nenhum compose tem um). **Três emendas a esta célula, com a origem de cada uma dita:** a **idade do WAL** saiu de «inexistente» porque o KAM-079 declarou a métrica — essa é propagação daquele ticket; as outras duas **já divergiam em `06b8aba2`** e foram medidas ao emendar esta linha, não introduzidas por ela: o `quality_rating` estava na tabela como declarado e não exposto e nunca foi nomeado nesta prosa, e o AGR estava a somar para o total das doze sem ser uma delas, o que dava 5 onde a tabela diz 4. **E o «por tenant» não se cumpre por desenho e não por falta:** as emendas **1.21** e **1.25** do dicionário já recusaram `tenant_id` em etiqueta, duas vezes, com a saída escrita — «o por-*tenant* sai de consulta». O dicionário é fonte de nível 4 e o bloco de nível 8 |
| 3 | *Lint* de cardinalidade: `tenant_id` permitido; `contact_id`, telefone e BSUID proibidos (**o CI falha**) | **parcial** | **O *lint* existe e morde, e está medido nas duas direcções.** `tools/obs_lint`, **10** regras, 3 superfícies (catálogo, regras de alerta e painéis); sobre a árvore real **0 achados**; canário com **16 negativas e 2 positivas**, cada negativa a morder exactamente a sua regra, as obrigatórias vindas do código e não das *fixtures*. **94 testes**, **91%** de cobertura. O par que prova o critério à letra: `positivas/tenant_id_passa_pelo_nome` (o **nome** passa) e `negativas/valor_fora_da_gramatica__uuid_no_dominio` (um **UUID** não passa, mesmo com o nome permitido). **A revisão adversarial mediu cinco furos neste *lint*, e os cinco estão fechados com negativa própria** — nenhum era visível pelo canário, porque não eram regras a falhar mas verificações que não existiam: (a) `tenant_id` com **só** `cardinalidade_maxima` passava sem que nenhum valor fosse olhado, e 64 UUIDs cabem num tecto de 64; (b) um `label_replace`/`label_join` **criava** um `contact_id` limpo, nas duas superfícies — e criar é pior do que filtrar; (c) um `{__name__="…"}` contornava o catálogo por inteiro; (d) o `templating` e as `annotations` de um painel, que vivem **fora** de `panels`, não eram lidos, nem as subpastas que o Grafana lê recursivamente; (e) o `exposta_por: []` era uma promessa escrita no catálogo que o *lint* não cumpria. Mais dois de menor gravidade: um `cardinalidade_maxima: true` passava (`isinstance(True, int)`) e um `sum by (contact_id)` mordia pela regra errada. **O que não se fez foi ligá-lo a um portão, e é a metade que falta da caixa.** Credor: **o fundador.** Ligar uma verificação que trava fusões é alteração de regra de bloqueio, pelos dois caminhos: um *job* novo acrescenta contexto exigido ao *ruleset* da `main` (e ao `esperados=11`), e uma linha no `ci-2` muda o **critério** de um portão que já bloqueia. Para ligar é **uma linha** no `Makefile`, documentada em `../docs/observabilidade.md` §7 |
| 4 | As 12 regras existem com severidade P1/P2/P3 e `runbook_url` válido; **cada uma dispara numa injecção de falha em *staging*** e chega ao canal certo; CI falha para alerta sem runbook | **parcial** | **8 regras, que cobrem 4 das 12 linhas** do §9.2, em `../infra/compose/prometheus/regras/kamba.yml` → `promtool check rules`: `SUCCESS: 8 rules found`. Todas com `severity` em P1/P2/P3 e `runbook_url` que **resolve para ficheiro no disco**. **Três das que vêm do §9.2 medem um predicado mais fraco**, dito na anotação `limite` de cada uma: a fila mede profundidade e não a idade do mais antigo; a latência mede o último valor com guarda de trânsito e não o p95 (**o AGR não tem histogramas**, ADR-018); o orçamento do LLM dispara no esgotamento e não aos 80%. **As outras 8 linhas não se escreveram** (ver a nota acima). **A revisão adversarial encontrou quatro regras que não funcionavam, e as quatro estão corrigidas com caso de teste:** três alertas do AGR **nunca disparavam na primeira ocorrência** — o `exposicao()` do AGR não emite séries a zero, pelo que o contador nasce já a 1 e o `increase()` não vê subida, e exigiam **duas** ocorrências do que existem para apanhar a primeira; e a `latencia_de_resposta_alta` **nunca resolvia**, porque um *gauge* que fica alto satisfaz a condição para sempre. Mais duas correcções minhas: o `ingress_parado` ficava **calado quando o ingress parava** (`increase()` sobre série ausente devolve nada, não zero) e levava **20 min** em vez dos ≤ 11 do critério 5, porque o `for: 10m` somava-se à janela de `[10m]`. **Nenhuma destas era visível pelo `check rules` nem pelo `obs_lint`**, e daí o `testes/kamba_test.yml`: **17 casos de `promtool test rules`**, que confrontam o que cada regra faz com o que devia fazer. **Não é a injecção em *staging*** que o critério pede — é o motor de regras com séries sintéticas, sem pilha e sem Alertmanager a receber —, e **não há *staging* a correr**. **E «chega ao canal certo» não se cumpre:** os três `receivers` **não têm notificador**, porque o canal não está escolhido (§16 não nomeia transporte; escolher um acrescenta um subprocessador, **KAM-069**). O «CI falha» é o mesmo credor do critério 3 |
| 5 | Sonda externa (fora do *host* e do fornecedor) a cada 5 min ao **número de teste de produção**; P1 «ingress parado» em ≤ 11 min ao parar o GWY em *staging* | **vazia** | **Não há produção, não há número de teste de produção e não há *host* externo onde pôr a sonda.** Nada disto se simula: uma sonda apontada a `localhost` não é uma sonda externa — é um teste a chamar-se sonda, e seria a caixa marcada com a prova errada. **O que se entregou da metade que não depende da sonda:** a regra `ingress_parado` existe, é P1, aponta para o RB-K01 e mede «0 mensagens > 10 min em horário comercial» sobre o `gwy_requests_total`, com a conversão **07:00–23:00 WAT = 06:00–22:00 UTC** escrita (o `hour()` do Prometheus é UTC; sem ela o alerta disparava todas as noites). A metade da sonda fica com credor **D1/KAM-105** (alojamento) e KAM-069 (subprocessador) |
| 6 | Painéis como código (JSON provisionado): venda, Meta, pagamentos, infra; Grafana só por VPN; consumo da pilha ≤ 1,5 GB medido | **parcial** | **Os quatro painéis existem como código**, versionados em [`../ops/paineis/`](../ops/paineis/), com `provisionamento.yaml`, e **verificados**: o `obs_lint` lê-os como terceira superfície e recusa uma consulta que filtre por identificador, **que o crie** com um `label_replace`, ou que cite métrica fora do catálogo (13 consultas, 0 achados). **Três *fixtures* negativas** provam que morde nos painéis, e duas delas vêm de furos medidos pela revisão: o `templating` e as `annotations` vivem **fora** de `panels` e não eram lidos — e uma variável de painel é o melhor sítio para esconder uma consulta —, e o `glob` não era recursivo quando o *file provider* do Grafana **lê as subpastas**. **Dos quatro painéis, o de pagamentos não tem série nenhuma**: é um painel de texto, porque nenhuma métrica de pagamentos está exposta (o módulo `hnd` não é importado por nenhum serviço). Não se desenhou um gráfico a zero — ali ele pareceria dizer que não há falhas de HMAC, quando o que diz é que ninguém está a contar. As 13 consultas repartem-se 9 + 2 + 0 + 2. **O Grafana não corre**, logo «só por VPN» não se verifica: é **AGPL-3.0**, credor **decisão de licença**. **O consumo mediu-se e não é a medição pedida:** tectos declarados, Prometheus 1 024 + Alertmanager 256 = **1 280 MiB** dentro do alvo; com Grafana (512) e Loki (256) a pilha completa dá **2 048 MiB**, acima de 1,5 GB. São tectos e não execução, e a pilha completa não corre |
| 7 | Os webhooks de *status* persistem `pricing` (`billable`, `category`, `type`) por mensagem, expostos como métrica agregada por tenant e categoria | **parcial** | **A persistência já existe e nenhuma migração é necessária** — foi medido antes de se escrever qualquer DDL: `platform.outbound_messages.pricing jsonb` carrega `billable`, `pricing_model`, `type` e `category` desde a revisão **`0010`** (KAM-015), com `COMMENT` nas quatro chaves, e nenhuma revisão `0011`–`0031` a altera. **O que falta é a ligação e a métrica:** o `statuses[]` do webhook chega ao `worker-canal`, mas o `explodirMensagens` extrai só `id`, `status` e as chaves de evento — o `EventoDeEntrada` **não tem campo** para o `pricing` —, e o braço `outbound` do encaminhador só regista o evento. Nenhum serviço importa o módulo `outbound`. **E a métrica agregada não existe**: o `SQL_CUSTO_DO_TENANT` soma por tenant e período e **não** agrupa por categoria. Credor: o ticket que ligar o estágio de saída (KAM-015). O agregado por **categoria** é admissível pelo `OBS-I` (domínio fechado em quatro); o por **tenant** sai de SQL e não de etiqueta, pelas emendas 1.21 e 1.25. **A ligação fê-la o KAM-235 (EPIC-02):** o `EventoDeEntrada.estado` leva o `pricing` do `statuses`, e o estágio dos *statuses* do `worker-canal` grava-o pelo `Saida.ingerir` (o `COALESCE` do `SQL_AVANCAR_ESTADO`). Fica a métrica agregada por categoria, que continua por fazer: o estado da caixa não muda |

| # | DoD | Estado | Evidência / credor |
|---|---|---|---|
| 1 | Todos os Critérios de Aceitação satisfeitos e demonstráveis | **vazia** | Não estão: nenhum dos sete fecha por inteiro. A razão de cada um está na tabela acima, e quatro dos credores não são de quem executa |
| 2 | Logs sem conteúdo nem identificadores directos; sem segredos em logs ou painéis (ADR-010) | **marcada** | Quatro provas, e nenhuma é por leitura. **Logs:** o *logger* tipado impõe a *allowlist* de 12 campos em compilação (tipos) e em execução (rejeição contada em `log_field_rejected_total`), e o **X-11** do gate 6 varre 1 030 *fixtures* pelos dois *loggers* por telefone `+244`/`9\d{8}`, e-mail, IBAN, token e canário — zero achados, saídas iguais byte a byte. **Etiquetas:** o `obs_lint` recusa 16 nomes de identificador em três superfícies, num selector, numa cláusula `by`/`on` **ou criada** por `label_replace`; e a regra do **valor** recusa um UUID mesmo com nome permitido. **Saída real:** `test_depois_de_contar_o_corpo_traz_o_formato_sem_identificadores` lê o corpo servido pelo `/metrics` do AGR. **A revisão adversarial mostrou que a primeira versão deste teste era tautológica** — olhava só para **nomes** de etiqueta, e os nomes de eixo do AGR vêm de dois literais, pelo que um `contact_id=` era impossível por construção e o teste não podia falhar. Passou a olhar também para a **forma dos valores** (UUID, `+244…`, `9########`, 32 hex, `wamid.…`), que é onde um identificador podia de facto viajar, porque o valor vem de quem chama o `contar`. **Painéis:** 13 consultas, 0 achados, com três negativas a provar que morde. **Segredos:** gate 9 sobre a árvore e sobre a história do PR |
| 3 | Métricas e custo nascem com a funcionalidade (ADR-018); painéis versionados | **parcial** | **Painéis versionados: sim** — quatro em `../ops/paineis/`, como código, com provisionamento e verificados pelo *lint*. **«Custo nasce com a funcionalidade»: não** — o `meta_cost_usd_total` e o `meta_cost_usd_estimate` existem em código e nenhum serviço importa o módulo `metering`, pelo que o custo não é observável em execução. Credor: o ticket que ligar o estágio de saída, e **KAM-081** para o custo por tenant |
| 4 | 0 alertas sem runbook (existe *stub* para cada `runbook_url`) | **marcada** | **Dez *stubs* RB-K01–RB-K10** criados, cada um com título, gatilho e severidade, e a linha canónica do §13. **Zero alertas sem runbook**, verificado por máquina: as regras `alerta_sem_runbook` e `runbook_inexistente` do `obs_lint` dão **0 achados** sobre as 8 regras, e o `runbook_url` tem de **resolver para um ficheiro no disco** (não basta parecer um URL). Dois testes prendem-no: `test_cada_runbook_citado_por_uma_regra_existe` e `test_os_dez_stubs_rb_k_existem`. **Mas a caixa escondia um defeito, que a revisão adversarial mediu e está corrigido.** A verificação é da **forma** — o ficheiro existe — e não do **efeito**: cinco dos seis alertas apontavam para o mesmo *stub* (RB-K03), dois deles para uma página que **não os menciona**, e o RB-K03 nomeava `fila_idade`, `latencia_p95` e `orcamento_llm`, três nomes que **não existiam em regra nenhuma** — quem atendesse abriria uma página a falar de outros alertas. Corrigido: os dois do AGR apontam para `runbooks/degradacao-do-agr.md`, que os reivindica por escrito, e **as dez linhas «Alertas que apontam para aqui» passaram a distinguir o que existe do que está por escrever**. **Uma ressalva que fica:** o 12.º alerta do §9.2 (memória) **não tem runbook no canon** — aquela linha diz «Escalar» —, o que contradiz a regra «alerta sem runbook é removido» do mesmo §9.2. Como esse alerta não se escreveu (não há *exporter*), não há hoje alerta sem runbook; o conflito fica medido em `../docs/observabilidade.md` §3.2 para quem governa o §9.2 |
| 5 | Documentação actualizada (catálogo de métricas, canal de alertas e escalamento inicial) | **marcada** | [`../docs/observabilidade.md`](../docs/observabilidade.md): **§2** o catálogo (com o legível por máquina em `../ops/metricas/catalogo.yaml`), **§4.1** o canal — documentado como **não escolhido**, com o efeito dito sem rodeios e os dois sítios que ele terá de tocar —, **§4.2** o escalamento inicial do §16 (primário → secundário aos 15 min → arquitecto, rotação semanal ≥ 3, 07:00–23:00 WAT) e **porque é que o Alertmanager não o implementa**. Mais `../docs/evidencia/KAM-080.md` com os comandos e as saídas. **Propagação feita:** o `docs/runbooks/degradacao-do-agr.md` dizia «não há sistema de alertas» e «o AGR não expõe `/metrics`» — as duas deixaram de ser verdade e o bloco foi reescrito; o `infra/README.md` e o comentário de cabeçalho do `prometheus.yml` idem. **A revisão adversarial encontrou duas que eu tinha deixado atrás, e estão corrigidas:** a *docstring* do `services/agr/src/kamba_agr/app.py` continuava a dizer que `create_app()` dá «só a `/healthz`» — no próprio ficheiro onde a rota nova está —, e o comentário do `prometheus` no compose dizia ser «o único membro de `ops`» três parágrafos acima do parágrafo que anuncia o Alertmanager ao lado. Mais a aritmética «6 das 12», que estava errada em cinco ficheiros |

---

## KAM-081 — Custo por tenant e dashboard de unit economics

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | M |
| Dependências | KAM-030, KAM-080, KAM-023 |
| Bloqueia | KAM-117, KAM-124 |
| Responsável sugerido | Plataforma/SRE (com Responsável de Produto) |
| Documentos de referência | `../docs/tecnica/09_Topologia_Operacao_Escala.md` (§9.1, §9.3, §14, §17), `../docs/tecnica/evidencia/E1_Meta_WhatsApp.md` (§1), `../docs/tecnica/evidencia/E4_Stack_Licencas.md` (§3), `specs/EPIC-10_Spikes_Validacao_Gates.md` (KAM-109), ADR-005, ADR-018 |

### Contexto
O princípio 11 do doc 00 exige custo medido por tenant. O doc 09 §14 estima o custo de uma PME típica (300 conversas/mês × 8 turnos): LLM+STT ≈ $1,9 (cenário baixo), $6,4 (misto) ou $28 (tudo Sonnet), e Meta ≈ $7,5 (1.880 mensagens acima das 1.000 grátis a $0,004). São **ESTIMATIVAS**: o preço de LLM é reconferido antes de fixar tarifas e o volume por PME é medido no Piloto (H6). Este dashboard é o instrumento que alimenta H6 (custo ≤ 15% da mensalidade, KAM-109) e o ponto de equilíbrio (≈ 8 a 28 PMEs, hipótese).

### Objectivo
Calcular e mostrar, por tenant e por conversa, o custo de LLM, STT e mensagens Meta, o consumo do *free tier*, a margem face à mensalidade e o custo fixo por PME, com reconciliação contra as fontes.

### Critérios de Aceitação
- [ ] Vista `v_tenant_cost_daily` (tenant, dia, rubrica, USD, Kz): LLM (de `llm_call_log`), STT, Meta por categoria (de `pricing` dos *status*), com `fx_aoa_per_usd` parametrizável (omissão 913, INDÍCIO) e modo de sensibilidade +7,4% (981) e +35% (1.232).
- [ ] «Conversa» definida como mensagens do mesmo contacto sem pausa > 24 h; comando `h6-export` produz a amostra das últimas N conversas (omissão 500) com custo LLM, STT e Meta, percentis p50/p90/p99 e rácio custo/mensalidade; validado numa *fixture* com totais conhecidos (igualdade exacta).
- [ ] Reconciliação em *staging* com tráfego sintético de 7 dias: custo LLM de `llm_call_log` vs *spend logs* do LiteLLM com desvio ≤ 2% por tenant (*proposta*); custo Meta calculado vs tarifa (0,004 USD após 1.000/número/mês) com desvio ≤ 1% na *fixture*.
- [ ] Painel do *free tier*: mensagens/1.000 por número com *reset* à 00:00 do fuso da conta; alerta a 80% e 100% (reutiliza KAM-023); alerta de orçamento LLM diário > 80% por tenant.
- [ ] Painel de unit economics: custo fixo mensal (infra + ferramentas) ÷ n.º de PMEs, margem por mensalidade (parâmetro, 30–60 mil Kz), ponto de equilíbrio e comparação **estimado vs medido** com os valores do doc 09 §14.3–14.4; desvio > 30% numa rubrica gera um item de revisão do doc.
- [x] Parâmetro `meta_payer = pme|kamba`; o painel mostra «custo para a KAMBÁ» e «custo total para o cliente (inclui Meta)».
- [ ] Sem conteúdo nem `contact_id` nos painéis ou vistas expostas; acesso por VPN e papel.

### Detalhes Técnicos
- **Componentes:** OBS, LLM, TEN, Postgres. `llm_call_log` (KAM-030) corresponde à tabela `llm_calls` descrita em `../docs/tecnica/09` §9.3 (tenant_id, turn_id, model, tokens_in, tokens_out, cached, cost_usd, latency_ms, outcome), sem conteúdo.
- Os preços Meta por mensagem consomem-se de KAM-015/KAM-023; se não existir tabela de `pricing` por mensagem, abre-se um `fix` (não se cria aqui).
- Fixos de referência (ESTIMATIVA, a substituir por cotações): infra Piloto $450–680/mês, ferramentas $20–50, LLM+STT $20–65.
- Reconciliação com a factura real da Meta é **manual e mensal** (Billing Hub da PME; para um Tech Provider a visibilidade da factura é NÃO VERIFICADA): documentar o procedimento.
- Preços de LLM e tokenizador (+30% nos modelos Anthropic ≥ 4.7): tabela de preços versionada com data de leitura; a subida do Gemini Flash 3.7/3.8 a 2027-01-01 é um evento da *watch list*.

### Testes Requeridos
- Unit da fórmula de custo (por rubrica, câmbio, *free tier*); *fixture* de conversas com totais conhecidos.
- Integração: reconciliação LiteLLM × `llm_call_log`; teste de ausência de PII nas vistas.

### Definition of Done
- [ ] Todos os Critérios de Aceitação satisfeitos e demonstráveis.
- [ ] Custo por tenant e por conversa disponível (ADR-018); sem conteúdo nem PII nas vistas.
- [x] Tabela de preços versionada com data; valores de mercado marcados como a reconferir.
- [x] Documentação do procedimento de reconciliação mensal e de `h6-export`; ligação a KAM-109.
- [ ] Testes unitários e de integração verdes; cobertura não regride.

### Handoff para Claude Code
```text
És o executor do ticket KAM-081 da KAMBÁ (plataforma WhatsApp-native de comércio conversacional para Angola).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-081), docs/tecnica/09_Topologia_Operacao_Escala.md (§9, §14),
docs/tecnica/evidencia/E1_Meta_WhatsApp.md (§1) e o esquema de llm_call_log de KAM-030.
Objectivo: custo por tenant e por conversa (LLM, STT, Meta), free tier, margem e comparação estimado vs medido.
- Cria a vista v_tenant_cost_daily, o comando h6-export (amostra de N conversas, percentis, rácio à mensalidade) e os painéis.
- Preços e câmbio são parâmetros versionados com data; não fixes tarifas de terceiros como factos.
- Reconcilia LiteLLM x llm_call_log (<=2%) e Meta (tarifa 0,004 USD acima de 1.000 por número).
- Nenhum conteúdo, telefone ou contact_id em vistas ou painéis.
Não expandas escopo: os alertas de free tier são de KAM-023; a decisão H6 é de KAM-109. PR com o template da §7.
```

### Verificação dos Critérios de Aceitação

> **O que se entrega:** a vista `platform.v_tenant_cost_daily` (revisão
> [`0041`](../db/migrations/versions/0041_custo_por_tenant.py), com o SQL em
> [`../db/custo.py`](../db/custo.py), declarado como auxiliar de migração em
> `../ci/canon-lint.yaml`), o comando `h6-export`
> ([`../db/h6_export.py`](../db/h6_export.py)), os painéis
> [`../ops/paineis/custo-por-tenant.json`](../ops/paineis/custo-por-tenant.json) e
> [`../ops/paineis/unit-economics.json`](../ops/paineis/unit-economics.json), o
> procedimento em [`../ops/custo.md`](../ops/custo.md) e a emenda 1.75 do
> dicionário (§3.53). **Nada foi medido em operação**: não há tráfego, *staging*
> nem Grafana a correr. As provas são ensaios — **45 sem base**
> (`db/tests/test_custo.py`) e **14 contra um PostgreSQL 18.6 descartável**
> (`db/tests/test_custo_schema.py`), que importam o SQL do módulo em vez de o
> copiar.
>
> **Três factos do repositório decidem metade desta tabela, e mediram-se antes
> de escrever:** não há registo de chamadas de STT (o `papel` da
> `dat.llm_call_log` é lista fechada de quatro; o STT é do KAM-036); a
> `dat.llm_call_log` não tem chave para uma conversa (tem `trace_id`, que não é
> o `turn_id` — nota do custo na revisão `0024`); e as mensagens de texto da
> entrada não se guardam com contacto (`platform.inbound_events` não tem
> `tenant_id` nem `contact_id`). Por isso a vista **não tem rubrica de STT** em
> vez de a ter a zero, o LLM por conversa é **rateado** e a conversa mede-se na
> linha do tempo das mensagens de **saída** — e o `h6-export` escreve as três
> coisas no campo `metodo` da própria saída.
>
> **A revisão adversarial, independente, levantou catorze achados**: dez
> CONFIRMADOS e quatro PLAUSÍVEIS. Os confirmados ficaram todos corrigidos, cada
> um com um ensaio que o reproduz:
>
> - **o painel de unit economics fazia divisão inteira** (`30000 / 913` = 32 em
>   PostgreSQL) e dava outro ponto de equilíbrio que o `economia()`. Agora um
>   ensaio compara os dois sobre os mesmos dados, e com a divisão inteira de
>   volta fica vermelho (`Decimal('32.000000') != Decimal('32.858708')`);
> - **o LLM de um dia sem mensagens de saída saía do rateio sem rasto** — sai
>   agora em `llm_nao_atribuido`;
> - **o rácio à mensalidade dependia do N** e do corte da amostra; passa a ser o
>   do mês inteiro, lido da vista, e o mês corrente sai marcado como incompleto;
> - **a metade Meta do critério 3 era um ensaio tautológico** e não estava ligada
>   a comando nenhum. Passa a ter o subcomando `reconciliar-meta`, por número e
>   mês, medido contra a base com 1.003 mensagens;
> - **o ensaio de PII da vista importava o oráculo do alvo**: com
>   `o.contact_id AS contacto` na vista e no `COLUNAS`, ficava verde. Agora tem a
>   lista escrita no ensaio, e exige uma só coluna `uuid`;
> - **o ensaio dos painéis contornava-se** com uma junção por vírgula ou um
>   `join` em minúsculas;
> - e mais quatro: o painel abria no mês corrente, que é parcial; um `billable`
>   em texto contava, e um `"talvez"` derrubava a vista para todos; o câmbio
>   aceitava zero e negativo; e a linha de comandos dava *traceback*.
>
> **Os PLAUSÍVEIS decidem uma caixa:** o critério 5 volta a vazio — a comparação
> com o §14.4 não está feita, e o «item de revisão» é uma linha de saída e não um
> item que dure. Também ficou corrigida a leitura do «custo total para o
> cliente», que passa a ser o que ele paga e não o custo de o servir.
>
> **E um ensaio apanhou um defeito antes da revisão:** o SQL dos painéis nunca
> tinha corrido, e o do *free tier* ordenava por uma coluna que a
> `tenant_channels` não tem (`42703`).

| # | Critério | Estado | Evidência / credor |
|---|---|---|---|
| 1 | Vista `v_tenant_cost_daily` (tenant, dia, rubrica, USD, Kz): LLM, STT, Meta por categoria, câmbio parametrizável (913) e sensibilidade 981 / 1.232 | **parcial** | **Feito e medido contra a base:** oito colunas (`tenant_id`, `dia`, `rubrica`, `unidades`, `sem_preco`, `custo_usd`, `custo_aoa_minor`, `fx_aoa_per_usd`), `security_invoker = true`; `llm` de `dat.llm_call_log` sem as recusas de destino e com as chamadas sem preço em `sem_preco`; `meta_<categoria>` do `pricing` das entregues com `billable` booleano verdadeiro, com a categoria desconhecida em `meta_outra` a custo nulo — `test_os_totais_da_fixture` dá os quatro totais esperados por igualdade exacta. O câmbio é o parâmetro `app.fx_aoa_per_usd` (omissão 913; `test_o_cambio_e_parametro_de_sessao` mede o 1.232 e o regresso à omissão; ilegível, zero ou negativo dão `22P02`), e os três modos estão em `custo.MODOS_DE_CAMBIO` e no `--modo` do comando. O Kz é `custo_aoa_minor` (cêntimos), porque o *gate* 8 proíbe o sufixo «_kz». **Falta o STT**: não há registo de transcrição, e uma rubrica a zero afirmava que a voz não custou nada — credor **KAM-036** |
| 2 | Conversa = mesmo contacto sem pausa > 24 h; `h6-export` com as últimas N (500), custo LLM, STT e Meta, p50/p90/p99 e rácio à mensalidade; *fixture* com totais conhecidos (igualdade exacta) | **parcial** | **Feito:** `segmentar()` com 24 h que não partem e 24 h + 1 µs que partem; `exportar` com `--n 500` por omissão, só com conversas inteiras (as por fechar e as cortadas pela janela contam em `excluidas`), percentis por posição mais próxima, o rácio do mês inteiro e o LLM não atribuído; a *fixture* de quatro conversas dá os totais calculados à mão por igualdade de `Decimal` (`test_os_totais_por_conversa`, `test_os_percentis`, `test_o_racio_a_mensalidade_e_do_mes_inteiro`); e corre contra a base sem devolver o contacto (`test_o_h6_export_corre_contra_a_base_sem_devolver_o_contacto`). **O que não fecha:** o STT sai `null` (**KAM-036**); o LLM por conversa é **rateado** pelas mensagens do dia, e não medido — a chave entre chamada e conversa não existe (devolvido pelas três saídas da `0024`); e a conversa mede-se nas mensagens de saída (**INDÍCIO**: o bot responde a cada turno) |
| 3 | Reconciliação em *staging* com 7 dias de tráfego: LLM vs *spend logs* do LiteLLM ≤ 2% por tenant; Meta vs tarifa ≤ 1% na *fixture* | **parcial** | **A Meta está feita contra a base:** o `reconciliar-meta` compara, por número e mês, o medido pelo `pricing` com a contagem pela tarifa (1.000 *service* grátis), e com 1.003 mensagens de serviço e 2 de utility dá 20.000 micro-USD dos dois lados (`test_a_reconciliacao_meta_por_numero_contra_a_base`); um número a que a Meta cobrou tudo é achado (`test_por_numero_a_meta_medida_e_a_da_tarifa`). **O LLM tem o comando e a *fixture*** (`reconciliar`, 2%, um tenant de um só lado é achado), **mas não os sete dias em *staging***: a 2026-12-30 mediram-se 16 chamadas, 0,0007495 USD no LiteLLM contra 0,000749 no nosso registo ([`KAM-567`](../docs/evidencia/KAM-567.md) §3.1); os sete dias medem-se a partir de 8 de Janeiro ([evidência](../docs/evidencia/KAM-081.md) §5). O caminho da API de *spend* do LiteLLM é **NÃO VERIFICADO** — o KAM-030 mediu o `/key/list` e mais nada |
| 4 | Painel do *free tier* por número com *reset* à 00:00 do fuso da conta; alerta a 80% e 100% (KAM-023); alerta de orçamento LLM diário > 80% por tenant | **parcial** | **O painel existe** em `custo-por-tenant.json`, com limiares visuais a 80 e 100 e a consulta medida contra a base. **O *reset* é o do KAM-023**, no fuso do **tenant** e não da conta — não há fuso por canal (dívida 66). **Os dois alertas não existem como alerta:** o do *free tier* é a `meta_free_tier_used_ratio`, sem serviço que a sirva (credor **KAM-023**, `regras_por_escrever` do catálogo); o do orçamento LLM é o `LIMIAR_DE_ALERTA` 0,80 do `infra/llm/chaves.py`, sem agendador nem regra (credor **KAM-030**/**KAM-071**). O painel mostra o gasto LLM do dia, não a fracção do tecto, que vive no LiteLLM |
| 5 | Painel de unit economics: fixo ÷ PMEs, margem por mensalidade (30–60 mil Kz), equilíbrio, estimado vs medido com o doc 09 §14.3–14.4; desvio > 30% gera item de revisão | **parcial** | **Feito:** `unit-economics.json` com o custo fixo por PME (parâmetro `fixo_usd`, 470 por omissão, a ponta baixa do §14.4, ESTIMATIVA), margem e ponto de equilíbrio com a mensalidade a 30/45/60 mil Kz, e a tabela estimado contra medido do §14.3 com a coluna `rever_doc_09` a 30%; abre no mês anterior, que é inteiro. Os números do painel são os do `economia()` sobre os mesmos dados (`test_o_painel_de_unit_economics_da_os_numeros_do_comando`), e as estimativas lêem-se do documento (`TestEstimativasDoDoc09`). **O que não fecha:** a comparação com o **§14.4** por estágio não está feita — dele só se usa a omissão do fixo —, e o «item de revisão» é uma linha na saída do `economia` e uma coluna no painel, não um item que fique escrito. **O Grafana não corre**: a fonte e o deploy são do KAM-080. Até lá, uma pessoa lê o custo, o que cada loja deixa e o ponto de equilíbrio no comando `custos` da consola (revisão `0213`, [evidência](../docs/evidencia/KAM-081.md)) |
| 6 | Parâmetro `meta_payer = pme\|kamba`; o painel mostra «custo para a KAMBÁ» e «custo total para o cliente (inclui Meta)» | **satisfeito** | `--meta-payer pme\|kamba` no `economia` (`test_quem_paga_a_meta_muda_o_custo_para_a_kamba_e_nao_o_do_cliente`). O painel mostra as duas grandezas **nas duas leituras** do `meta_payer`: o `obs_lint` lê o `query` de uma variável do Grafana como PromQL e recusava `pme,kamba` como duas métricas, e a D9 está por decidir. **A leitura do «custo total para o cliente», escrita para quem a quiser rever:** é o que ele paga — a mensalidade, mais a Meta por cima quando é a PME quem a paga —, e não o custo de o servir |
| 7 | Sem conteúdo nem `contact_id` nos painéis ou vistas expostas; acesso por VPN e papel | **parcial** | **Sem pessoas, provado nas três superfícies:** as colunas da vista contra uma lista **escrita no ensaio**, com uma só coluna `uuid` (`test_as_colunas_sao_estas_e_nenhuma_aponta_para_pessoas`); o `h6-export` troca o contacto e o canal por ordinais **na base**; e nenhum `rawSql` de painel nomeia um identificador nem escreve uma relação qualificada fora das três permitidas, com o ensaio a morder as formas da revisão (`TestPaineis`). **Mutações da ligação:** com `NULL::uuid AS contact_id` na vista, e com `o.contact_id AS contacto` na vista **e** no `COLUNAS`, o ensaio da vista fica vermelho. **O limite:** a prova dos painéis é sobre o texto do SQL; a que não depende dele é a fonte do Grafana ler com um papel só com `SELECT` na vista, que é do deploy. **Papel: feito** — `SELECT` só do `kamba_batch`, e `kamba_app` e `kamba_audit` levam `42501` (`test_so_o_lote_le`). **VPN: não** — é do deploy do Grafana (KAM-080) |

| # | DoD | Estado | Evidência / credor |
|---|---|---|---|
| 1 | Todos os Critérios de Aceitação satisfeitos e demonstráveis | **vazia** | Um de sete. Os seis parciais estão na tabela acima, e três dos credores (KAM-036, KAM-075, o deploy do KAM-080) não são de quem executa |
| 2 | Custo por tenant e por conversa disponível (ADR-018); sem conteúdo nem PII nas vistas | **parcial** | **Por tenant: sim**, na vista. **Por conversa: rateado** no LLM e sem STT, pelas razões do critério 2. **Sem PII: sim**, pelo critério 7. E nada disto corre em operação: o `metering` continua sem serviço que o importe (KAM-080) |
| 3 | Tabela de preços versionada com data; valores de mercado marcados como a reconferir | **marcada** | Meta: `config/meta_rates.yaml`, efectivas 2026-10-01, CONFIRMADO, copiado no `CASE` da vista com ensaio de paridade (`TestTarifas`). LLM: `llm/precos.yaml` ganha `lido_em: "2026-10-08"` (a data do `E4` §3), com o estado por linha que já tinha. As duas e o câmbio estão em `../ops/custo.md` §5 com «a reconferir antes de fixar tarifas» |
| 4 | Documentação do procedimento de reconciliação mensal e de `h6-export`; ligação a KAM-109 | **marcada** | `../ops/custo.md`: §2 o `h6-export` e os seus limites, §3 a reconciliação com o LiteLLM, §4 a reconciliação da Meta — pela tarifa, por comando, e contra a factura, manual e mensal (com a visibilidade do Tech Provider como NÃO VERIFICADA) —, §6 a unit economics; o cabeçalho nomeia o KAM-109 como quem decide a H6 |
| 5 | Testes unitários e de integração verdes; cobertura não regride | **parcial** | **Verdes:** 45 + 14 ensaios, medidos contra o PostgreSQL 18.6 do *gate* 8. **Cobertura:** `db/**` está fora da medição do *gate* 4 (`ci/thresholds.yaml`), pelo que não regride por construção. **Falta** o ensaio de integração «reconciliação LiteLLM × `llm_call_log`» contra um LiteLLM real: o *gate* 8 não levanta o *proxy*, e o caminho da API de *spend* é NÃO VERIFICADO (critério 3) |

---
## KAM-082 — SLOs, orçamento de erro e alertas

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P0 |
| Estimativa | S |
| Dependências | KAM-080 |
| Bloqueia | KAM-110 |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../docs/tecnica/09_Topologia_Operacao_Escala.md` (§10, §16, §17), `../docs/tecnica/00_Arquitectura_Solucao.md` (§9), `../docs/tecnica/evidencia/E1_Meta_WhatsApp.md` (§5), ADR-018 |

### Contexto
O doc 00 §9 fixa 99,5% de disponibilidade do caminho de venda no Piloto (99,9% na Escala), ack do webhook < 500 ms e RPO/RTO. O doc 09 §10 traduz isto em 8 SLIs com orçamento de erro a 30 dias: 99,5% = 216 min (3,6 h). Esse orçamento **não cobre** noites inteiras sem resposta, pelo que a sonda externa (KAM-080) e a rotação de *on-call* são parte do SLO e não acessórios. A política de orçamento (> 50% consumido em 14 dias congela mudanças não urgentes) só tem valor se estiver ligada ao *pipeline*.

### Objectivo
Medir os 8 SLIs, mostrar o orçamento restante, alertar por consumo (*burn rate*) e ligar a política de orçamento e a rotação de *on-call* a regras verificáveis.

### Critérios de Aceitação
- [x] `ops/slo.md` define os 8 SLIs do doc 09 §10 (numerador, denominador, janela de 30 dias, fonte, SLO, orçamento): disponibilidade do caminho de venda 99,5% (216 min); ack < 500 ms em 99,9% dos pedidos; perda de mensagens = 0; p95 de resposta texto ≤ 8 s e voz ≤ 12 s; callback → cliente notificado p95 ≤ 30 s e p99 ≤ 2 min; reconciliação de pagamentos por reconhecer ≤ 15 min; frescura do backup (WAL ≤ 5 min, restauro mensal OK); 0 horas de número em vermelho > 24 h.
- [ ] *Recording rules* e painel mostram o orçamento restante; com 30 min de falha injectada do ingress em *staging* o orçamento desce 13,9% (30/216) e o alerta de *burn rate* dispara.
- [ ] «Perda de mensagens» operacionalizada como: ids aceites no ingress sem desfecho (processado, duplicado ou DLQ) após 15 min = 0 (*proposta*); testada com uma mensagem retida artificialmente.
- [ ] Alertas de *burn rate* rápido e lento activos (*proposta*: 2% do orçamento numa hora → P2; 5% em 6 h → P3), calibrados e documentados.
- [ ] Política: > 50% do orçamento consumido em 14 dias marca o estado `congelado`; o gate 16 recusa deploys não urgentes nesse estado (excepto aprovação do Arquitecto registada); 100% → só trabalho de fiabilidade; testes do gate.
- [ ] Janelas de manutenção anunciadas fora de 07:00–23:00 WAT contam como indisponibilidade **só** se afectarem mensagens (regra implementada e testada com duas janelas).
- [ ] *On-call*: rotação semanal com ≥ 3 pessoas, cobertura 07:00–23:00 WAT; fora disso um alerta P1 chama apenas o primário; um alerta não reconhecido escala ao secundário em 15 min e depois ao Arquitecto (teste de simulação).

### Detalhes Técnicos
- **Componentes:** OBS, Alertmanager, pipeline de KAM-078. SLO de 99,9% da Escala fica documentado mas inactivo.
- O SLI de disponibilidade combina a sonda sintética (5 min) com o tráfego real; o horário comercial é 07:00–23:00 WAT, o SLO é medido 24/7.
- Alvos auxiliares do doc 09 §17: tempo para fechar um alerta P1 ≤ 2 h; 0 alertas sem runbook; memória ≤ 65% em hora de ponta. *Post-mortem* sem culpa em ≤ 5 dias; compensação de *on-call* e dia de folga após P1 nocturno (decisão de gestão, fora do código).
- Os valores de *burn rate* e de atraso de 15 min são propostas; calibram-se nos primeiros 30 dias.

### Testes Requeridos
- Injecção de falha de 30 min e verificação aritmética do orçamento; teste do gate 16 em estado `congelado`.
- Simulação de escalamento de *on-call* com alerta não reconhecido; teste das duas janelas de manutenção.

### Definition of Done
- [ ] Todos os Critérios de Aceitação satisfeitos e demonstráveis.
- [x] Métricas dos SLIs sem conteúdo nem PII; painéis versionados.
- [x] Cada alerta de SLO tem runbook; relatório mensal de SLO com modelo.
- [ ] Rotação de *on-call* publicada com nomes e substitutos (prova do critério de ≥ 3 pessoas).
- [x] Documentação actualizada; alterações de SLO passam por registo.

### Handoff para Claude Code
```text
És o executor do ticket KAM-082 da KAMBÁ (plataforma WhatsApp-native de comércio conversacional para Angola).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-082), docs/tecnica/09_Topologia_Operacao_Escala.md (§10, §16, §17)
e as métricas de KAM-080.
Objectivo: SLIs, orçamento de erro, alertas de burn rate, política de congelamento ligada ao gate 16 e simulação de on-call.
- Escreve ops/slo.md e as recording rules dos 8 SLIs (216 min = 99,5% a 30 dias).
- Implementa o estado congelado e o teste do gate 16; marca como proposta os valores de burn rate.
- Não inventes ligações a pessoas reais: a rotação é um ficheiro com marcadores a preencher pelo Responsável de Produto.
Não expandas escopo: runbooks são KAM-083. Testes: injecção de 30 min, congelamento, escalamento. PR com o template da §7.
```

### Verificação dos Critérios de Aceitação

Doze caixas — 7 critérios e 5 linhas de DoD —, **4 marcadas (critério 1 e DoD 2,
3 e 5), 4 parciais e 4 vazias**. Nenhuma fica sem razão escrita, e **cada uma das
oito nomeia o seu credor**. Os comandos e as saídas estão em
[`../docs/evidencia/KAM-082.md`](../docs/evidencia/KAM-082.md); a definição dos
SLI está em [`../ops/slo.md`](../ops/slo.md).

**Duas caixas devolvem-se por serem de outra autoridade, e dizem-se à cabeça:**

- **O critério 5 (estado `congelado` ligado ao *gate* 16).** O *gate* 16 **não é
  um *job* de CI**: o `specs/01` §4 define-o como «**Aprovação** — gate humano»,
  e o `ci.yaml` tem *jobs* para os gates 1, 2, 3, 3b, 3c, 4, 6, 7, 8, 9 e 11 e
  mais nenhum. Ligar um portão a recusar *deploys* é **alteração de regra de
  bloqueio pelos dois caminhos** — um *job* novo acrescenta contexto exigido ao
  *ruleset* da `main` e ao agregador «gates do KAM-002», e mudar o critério de um
  portão que já bloqueia é a mesma fronteira por outra porta. Entrega-se a
  **política escrita** (`ops/slo.md` §6.1) e a **medição de que ela morde** (o
  painel, com o limiar de 0,5 marcado). **Credor: o fundador.**
- **O critério 7 (*on-call*).** Rotação semanal com ≥ 3 pessoas é gente, não
  código, e **o repositório é público**: uma escala com nomes é um inventário de
  quem está acordado a que horas. Entrega-se `ops/on-call.md` com marcadores de
  **papel** e nenhum nome, como o próprio *handoff* manda. **Credor: o fundador**,
  e **KAM-069** para o canal.

> **A medição que decide a forma deste ticket, e fez-se antes de escrever
> regras.** O §10 tem **oito** SLI; deles, **um** tem série que algum processo
> sirva e que o `prometheus.yml` raspe. Das **120** métricas declaradas em código
> (medido: `tools/obs_lint/contar_metricas.py`; **122** pela reconciliação `+2`
> do `services/com`), só **51** são alcançáveis numa pilha de `docker compose`,
> porque onze módulos do `packages/core-ts` não são importados por nenhum
> serviço. Um SLI assente numa série que ninguém produz **nunca dispara**, e um
> alerta que nunca dispara **parece cobertura** — pior do que a sua ausência,
> porque ninguém volta a olhar. **Os sete não se escreveram como regras inertes**;
> ficam definidos em prosa, com numerador, denominador, janela, fonte, SLO,
> orçamento e **credor**, em `ops/slo.md` §2.2. É a mesma leitura com que o
> KAM-080 deixou oito das doze regras do §9.2 por escrever.
>
> **E um dos sete tinha este ticket como credor.** O catálogo do KAM-080 escreveu
> «o p95 não é computável… credor: KAM-082 (SLOs), que é quem precisa do
> quantil». A resposta medida é que **dar histogramas ao AGR é contrariar o
> ADR-018** («observabilidade leve»), escrito no próprio `metricas.py`, e que a
> modalidade (texto contra voz) não existe como etiqueta — criá-la é emenda ao
> dicionário. As duas são decisões de canon, não de execução: o credor passa a ser
> **o fundador**, com a medição feita e não a suposição herdada.
>
> **Um defeito encontrado a medir, e corrigido:** o
> `--storage.tsdb.retention.time` do `docker-compose.prod.yml` era **15d**, e um
> `avg_over_time(...[30d])` sobre 15 dias de dados **não dá erro** — devolve a
> média das amostras que existem. Era um número errado com ar de certo e
> enviesado para o optimismo, porque uma avaria de há 20 dias cai fora da janela e
> o orçamento «sara» duas semanas antes do devido. Está em **31d**.

| # | Critério | Estado | Evidência / credor |
|---|---|---|---|
| 1 | `ops/slo.md` define os 8 SLI do doc 09 §10 (numerador, denominador, janela de 30 dias, fonte, SLO, orçamento) | **marcada** | [`../ops/slo.md`](../ops/slo.md): os **oito**, cada um com os seis campos. O §2.1 dá o operacional por extenso (disponibilidade, 99,5%, **216 min**, por `up{job=~"gwy\|agr"}`); o §2.2 dá os outros sete em tabela, cada um com numerador, denominador, SLO, orçamento, **fonte** (a coluna do §10, copiada e não reinterpretada) e **o que falta com o credor**, sobre a janela de 30 dias que é a mesma dos oito e está dita acima da tabela. Os valores são os do §10 à letra, reconferidos linha a linha contra a tabela do documento-fonte — **e a coluna «Fonte» entrou numa segunda passagem**, porque a primeira versão desta tabela tinha cinco dos seis campos e o critério pede seis: a caixa estava marcada com um campo a menos, e foi a revisão adversarial que o ia levantar. O critério pede que o ficheiro **defina**, e define — o que cada um deles ainda não mede está nas caixas 2 a 4 e no §2.2, não escondido aqui |
| 2 | *Recording rules* e painel mostram o orçamento restante; com 30 min de falha injectada do ingress em *staging* o orçamento desce 13,9% (30/216) e o alerta de *burn rate* dispara | **parcial** | **A aritmética está provada, e por ensaio e não por afirmação.** Oito *recording rules* em [`../infra/compose/prometheus/regras/kamba-slo.yml`](../infra/compose/prometheus/regras/kamba-slo.yml) → `promtool check rules`: `SUCCESS: 10 rules found`. O caso `orcamento: 30 min de falha injectada descem 13,9% (30/216)` dá **0,1388888…** e **186 min**, com o controlo (30 dias limpos → 216 inteiros) e o estouro (240 min → **−24 min**, negativo de propósito). A segunda metade do critério tem caso próprio: `criterio 2: 30 min de falha do ingress disparam o burn rapido`. O painel é [`../ops/paineis/orcamento-de-erro.json`](../ops/paineis/orcamento-de-erro.json), com o restante em minutos e o consumido em fracção lado a lado. **O que falta é a injecção em *staging*:** o Prometheus só existe no `docker-compose.prod.yml`, **não há ambiente implantado** e o `make up` (dev) não levanta Prometheus nenhum. `promtool test rules` é o motor de regras com séries sintéticas — sem pilha, sem GWY a morrer, sem Alertmanager a receber — e **não é** a injecção que o critério pede. Credores: **D1/KAM-105** (alojamento) e **KAM-069** (subprocessador), os mesmos do critério 5 do KAM-080 |
| 3 | «Perda de mensagens» operacionalizada como ids aceites no ingress sem desfecho após 15 min = 0 (*proposta*); testada com uma mensagem retida artificialmente | **parcial** | **A operacionalização está escrita** (`ops/slo.md` §2.2, linha 3), com as duas faltas medidas e não supostas. (a) O `inbound_events_total{desfecho}` com o domínio fechado `registado`/`duplicado`/`recuperado` é servido pelo `entrada.ts` na porta 3013, e **desde o KAM-187 é o que o compose corre e o que o Prometheus raspa** (`job="entrada"`): **paga**, com a medição na verificação do KAM-187 (critérios 2 e 5) — e com a ressalva de que em `prod` o `entrada.ts` ainda não arranca (`../docs/identidade.md` §8, linha 2). *Esta metade dizia, até ao KAM-187, que o `CMD` da imagem era o `server.ts` e que nenhum alvo existia.* (b) A correlação **por id** entre aceite e desfecho não é expressável em métricas agregadas: sai de consulta SQL sobre `platform.channel_events`, pela mesma razão por que o por-*tenant* sai de SQL (emendas **1.21** e **1.25** do dicionário). **A caixa não se marca com o ensaio de uma mensagem retida**, porque não havia processo que servisse a série nem pilha onde a retenção acontecesse (o KAM-187 mediu a retenção com o serviço do `entrada.ts` parado, mas o predicado é por id e fica com a metade (b)) — marcá-la com a prova errada é pior do que a deixar vazia. Credor: **KAM-110** para a consulta (a metade (a) foi paga pelo KAM-187) |
| 4 | Alertas de *burn rate* rápido e lento activos (*proposta*: 2% do orçamento numa hora → P2; 5% em 6 h → P3), calibrados e documentados | **parcial** | **Os dois existem, com os limiares que o critério propõe e a severidade que ele dá** (`orcamento_de_erro_burn_rapido` P2, `orcamento_de_erro_burn_lento` P3), ambos com `runbook_url` que resolve para ficheiro no disco, e **documentados** em `ops/slo.md` §4 e no *runbook* [`../docs/runbooks/orcamento-de-erro.md`](../docs/runbooks/orcamento-de-erro.md), que os reivindica por nome. **O que prende a calibração são os casos em volta do limiar e não um caso que dispare:** 4 min de falha numa hora → calado, 5 min → dispara; 10 min em seis horas → calado, 11 min → dispara; e o caso que mostra que o lento não é redundante (11 min no **início** das seis horas disparam o lento com o rápido calado). **A palavra «calibrados» não se cumpre**, e a razão está nos Detalhes Técnicos do próprio ticket: «os valores de *burn rate* … são propostas; calibram-se nos primeiros 30 dias». Calibrar exige tráfego real, que não existe. Credor: **Plataforma/SRE**, no primeiro relatório mensal com tráfego (modelo em [`../ops/slo-relatorio-modelo.md`](../ops/slo-relatorio-modelo.md), §7) |
| 5 | Política: > 50% do orçamento em 14 dias marca `congelado`; o *gate* 16 recusa *deploys* não urgentes nesse estado (excepto aprovação do Arquitecto registada); 100% → só fiabilidade; testes do *gate* | **vazia** | **Devolvida, e é a primeira das duas que se diz à cabeça.** A política está escrita por extenso nos três estados em `ops/slo.md` §6.1, com «urgente» definido como *proposta* (o §10 e o bloco não o definem), e a **medição** está no painel. O que não se fez é o estado e a ligação ao portão, por duas razões medidas: o *gate* 16 **não existe como *job*** (é o gate humano de aprovação do `specs/01` §4; o `ci.yaml` tem onze *jobs* de gate e nenhum é o 16), e ligá-lo é **alteração de regra de bloqueio pelos dois caminhos**. Registada também a divergência de janela: a política fala de **14 dias** e as regras medem **30**, que é a janela que o critério 1 e o §10 definem — a segunda janela é uma linha de PromQL e **não se escreveu**, porque sem o estado a existir ela não tinha consumidor e seria mais uma série a parecer cobertura. **Credor: o fundador** |
| 6 | Janelas de manutenção anunciadas fora de 07:00–23:00 WAT contam como indisponibilidade **só** se afectarem mensagens (regra implementada e testada com duas janelas) | **parcial** | **A regra está implementada nas três condições que o critério tem** — anunciada, fora de 06:00–22:00 UTC (= 07:00–23:00 WAT, porque o `hour()` do Prometheus é UTC) e sem mensagens afectadas — e a isenção faz-se por `unless`, pelo que o tempo isento sai do numerador **e** do denominador. **Testada com duas janelas, e com uma terceira que prende a condição que elas não prendiam:** isenta; conta porque afectou mensagens; conta porque era horário comercial. O mecanismo do **anúncio** tem ensaio próprio em [`../infra/compose/prometheus/regras/testes/kamba_manutencao_test.yml`](../infra/compose/prometheus/regras/testes/kamba_manutencao_test.yml), com duas janelas sobre uma *fixture*, para que quem anunciar a primeira a sério não estreie a expressão. **E o ficheiro de regras de produção das janelas passou a estar sob ensaio**, o que não estava: a revisão adversarial mediu que pôr o `vector(0)` do `kamba-manutencao.yml` a `vector(1)` isentava **toda** a indisponibilidade nocturna sem *shed* e deixava os quatro ficheiros de ensaio verdes — um orçamento de erro que para de contar sem um único teste vermelho, e com o procedimento documentado para anunciar uma janela a ser *editar aquela expressão*. Fechado pelo `testes/kamba_slo_producao_test.yml`, que carrega os **dois** ficheiros de produção juntos e exige que a bandeira valha 0 e que o tempo conte. **O limite que fica, com a consequência tirada e não só o limite dito:** «afectou mensagens» é `increase(gwy_shed_total[30m]) > 0`, e com o GWY em baixo **não existe série** `gwy_shed_total` — o `increase` sobre série ausente devolve nada, o `or vector(0)` dá 0, e a janela é julgada «não afectou mensagens». Para uma janela que derrube o ingress, que é o caso normal, esta condição responde **sempre «não»**: o «**só** se afectarem mensagens» do critério é, na prática, **incondicional**. A primeira versão deste ticket dizia o limite em três sítios e **não tirava dele esta conclusão**. Fica assim por escolha e não por engano — a isenção é uma afirmação de quem anunciou a janela, e esta pilha só a pode **refutar**, nunca confirmar; inverter o omisso tornava a regra letra morta pelo outro lado. O que a torna auditável é o anúncio ser um **commit** e o relatório mensal ter uma coluna para ela. O predicado completo é o que a sonda externa responderia: credores **D1/KAM-105** e **KAM-069**. E a lista de janelas anunciadas está **vazia**, porque nenhuma foi anunciada |
| 7 | *On-call*: rotação semanal com ≥ 3 pessoas, cobertura 07:00–23:00 WAT; fora disso um P1 chama apenas o primário; não reconhecido escala ao secundário em 15 min e depois ao Arquitecto (teste de simulação) | **vazia** | **Devolvida, e é a segunda que se diz à cabeça.** Entregue: [`../ops/on-call.md`](../ops/on-call.md) com os requisitos do §16 fixados, a escala em **marcadores de papel** e **nenhum nome de pessoa** — o repositório é público, e o *handoff* do ticket manda-o por escrito. **O «teste de simulação» não se faz, e não é por falta de tempo:** o Alertmanager **não notifica ninguém** (os três `receivers` não têm notificador, porque o canal não está escolhido — **KAM-069**), e o escalamento temporizado **não é dele**: ele reenvia e inibe, mas não sabe se alguém *reconheceu* um alerta nem muda de destinatário por isso, o que exige um gestor de plantão, que é outro subprocessador. Simular escalamento sem canal e sem pessoas seria um ficheiro a ler-se a si próprio. **Credor: o fundador** para a rotação; **KAM-069** para o canal |

| # | DoD | Estado | Evidência / credor |
|---|---|---|---|
| 1 | Todos os Critérios de Aceitação satisfeitos e demonstráveis | **vazia** | Não estão: **1 dos 7** fecha por inteiro. A razão de cada um está na tabela acima, e **dois dos credores são o fundador** |
| 2 | Métricas dos SLI sem conteúdo nem PII; painéis versionados | **marcada** | **Três provas, e nenhuma é por leitura.** (a) As **nove** séries novas têm `etiquetas: []` no catálogo — **não levam etiqueta nenhuma**, pelo que não há onde um identificador viaje; são derivadas por *recording rule* e o seu valor é uma fracção. (b) O `obs_lint` lê as três superfícies com o catálogo e o painel novos dentro: **0 achados** sobre **27 métricas, 20 regras em 3 ficheiros, 10 alertas e 22 consultas em 5 painéis**. (c) O canário continua a morder: **16 negativas e 2 positivas**, todas a morder a sua regra. Painéis versionados: o quinto é `ops/paineis/orcamento-de-erro.json`, e o `provisionamento.yaml` não precisou de mudar porque o provedor lê a pasta inteira |
| 3 | Cada alerta de SLO tem *runbook*; relatório mensal de SLO com modelo | **marcada** | **Zero alertas sem *runbook*, verificado por máquina:** as regras `alerta_sem_runbook` e `runbook_inexistente` do `obs_lint` dão 0 achados sobre os **10** alertas, e o `runbook_url` tem de **resolver para um ficheiro no disco**. O *runbook* é [`../docs/runbooks/orcamento-de-erro.md`](../docs/runbooks/orcamento-de-erro.md), e **reivindica os dois alertas por nome** — que é a correcção que o KAM-080 teve de fazer quando cinco dos seis alertas apontavam para uma página que não falava deles. **Não leva número RB-K** de propósito: a série RB-K01–RB-K10 é a lista fechada do §13 e inventar um RB-K11 era acrescentar uma linha a um canon que este ticket não governa. Modelo mensal: [`../ops/slo-relatorio-modelo.md`](../ops/slo-relatorio-modelo.md), oito secções, **cada número com a consulta que o produz** |
| 4 | Rotação de *on-call* publicada com nomes e substitutos (prova do critério de ≥ 3 pessoas) | **vazia** | **Não se cumpre por desenho, e a razão é o repositório ser público.** «Publicada com nomes» num repositório público é publicar quem está acordado a que horas. O `ops/on-call.md` tem três linhas de rotação (três, porque com menos de três uma pessoa está de serviço em semanas seguidas) com marcadores de **papel**; a atribuição de pessoas fica fora do repositório, num sítio com controlo de acesso. **Credor: o fundador** |
| 5 | Documentação actualizada; alterações de SLO passam por registo | **marcada** | **O registo existe:** `ops/slo.md` §9, `ops/on-call.md` §4 e `ops/slo-relatorio-modelo.md` §8 têm «Controlo de versões». **E não é verificado por máquina, ao contrário do que esta célula dizia** — a revisão adversarial mediu-o: o corpus do `tools/lint_backlog/versoes.py` é `('specs/**/*.md', 'docs/**/*.md', 'README.md')`, com `docs/analises/` e `docs/evidencia/` excluídos por `PASTAS_DE_REGISTO`, pelo que **`ops/` não entra** e os 78 documentos contados não incluem nenhum destes três (medido: 78 antes e 78 depois do ticket). Um buraco na sequência de versões destes ficheiros passa. **Não se alargou o corpus aqui:** `versoes.py` é o instrumento do *gate* 3c, e alargá-lo muda o critério de um portão que já bloqueia — a mesma fronteira que o critério 5 devolve. Credor: **o fundador**, com a emenda de uma linha nomeada. O que fica verificado por máquina é o resto da propagação, abaixo. **Propagação feita, e medida contra o que deixou de ser verdade:** o `docs/observabilidade.md` dizia no «Não cobre» que os SLOs não existiam e contava **quatro** painéis — hoje diz onde eles estão e conta cinco, com linha nova para as regras de SLO e emenda **1.2** no seu controlo de versões; o comentário do `ops/paineis/provisionamento.yaml` dizia «os quatro painéis». **O que não se tocou:** as contagens do §3 e do §5 do `observabilidade.md`, que dizem «as 8 regras do `kamba.yml`» e continuam exactas — reescrever a medição de outro ticket era reescrever a medição de outro ticket |

---

## KAM-083 — Runbooks operacionais (Meta, facilitador, LLM, rating, free tier, tokens, segredos)

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | chore |
| Prioridade | P0 |
| Estimativa | M |
| Dependências | KAM-080, KAM-021, KAM-023, KAM-017, KAM-079 |
| Bloqueia | KAM-110 |
| Responsável sugerido | Plataforma/SRE (com Responsável de Segurança) |
| Documentos de referência | `../docs/tecnica/09_Topologia_Operacao_Escala.md` (§9.2, §12, §13), `../docs/tecnica/08_Seguranca_Conformidade.md` (§5, §10), `../docs/tecnica/01_Canais_WhatsApp_Fluxo_Dual.md` (§10.5, §14), `../docs/tecnica/evidencia/E1_Meta_WhatsApp.md`, `../docs/tecnica/evidencia/E2_Pagamentos_Angola.md` |

### Contexto
A regra do doc 09 é «alerta sem runbook é removido». O doc 09 §13 lista 10 runbooks (RB-K01 a RB-K10): Meta em baixo, facilitador em baixo, LLM em baixo ou sem *budget*, *quality rating* vermelho, *free tier* esgotado, token/ligação invalidado (`PARTNER_REMOVED`), rotação de segredos, BD/PITR, *flood* e *denial of wallet*, incidente de segurança. O título do backlog nomeia 7; os 10 estão aqui por serem os que os alertas de KAM-080 referenciam. Os factos Meta usados nos runbooks são CONFIRMADOS (E1): sem método de pagamento a Meta **deixa de entregar** service messages após as 1.000 grátis; qualidade baixa já não reduz o limite mas pode pausar templates; a re-sincronização de histórico em coexistência é um passo único e com prazo de 24 h; os webhooks falhados repetem até 7 dias.

### Objectivo
Transformar os stubs de KAM-080 em 10 runbooks executáveis por quem não esteve na conversa, ensaiados por outra pessoa que não o autor, e ligados 1:1 aos alertas.

### Critérios de Aceitação
- [ ] `ops/runbooks/RB-K01..RB-K10.md` seguem o modelo: cenário, alertas que o activam, severidade, diagnóstico (consultas e comandos exactos), mitigação passo a passo, critério de recuperação, escalamento, comunicação, dono, data da última revisão e do último ensaio.
- [ ] Cada runbook foi ensaiado por uma pessoa distinta do autor (mesa-redonda para K02, K04–K07, K09, K10; injecção de falha em *staging* para K01, K03; K08 por mesa-redonda aqui e simulacro completo em KAM-085); tempos e lacunas registados; 0 lacunas abertas à data de fecho.
- [ ] Verificação em CI de bijecção alerta ↔ runbook: todo o alerta de KAM-080 aponta para um runbook existente e todo o runbook tem pelo menos um alerta ou gatilho manual declarado.
- [ ] Os textos de comunicação à PME (PT-AO) para K01, K02, K04, K05 e K06 estão redigidos e aprovados pelo Responsável de Produto, com **canal alternativo** definido (e-mail/SMS) e registado no inventário de subprocessadores; o canal operacional da KAMBÁ segue a decisão D10 (entretanto, o canal do fundador).
- [ ] K07 (segredos) especifica a ordem e as janelas: GWY aceita `[actual, anterior]`; ProxyPay (chave API = chave HMAC) com reconciliador activo; LiteLLM e provedores primeiro em incidente; registo em `audit_log`; ensaiado em *staging*.
- [x] Nenhum runbook contém segredos, dados pessoais ou conteúdo de conversa; os segredos citam-se pelo nome da entrada no cofre.
- [ ] Calendário do *game day* semestral (injecta K01, K03, K08) com a primeira data fixada.

### Detalhes Técnicos
- **Componentes:** OBS, GWY, LLM, PAY, HND, STO. Fontes: doc 09 §13 (tabela de sinais, diagnóstico, mitigação), degradação N0–N6 do §12, estados de canal de `../docs/tecnica/01` §10.5.
- K04: pausar marketing, rever templates, reduzir frequência, contactar *Direct Support*; tenant → `suspenso` se persistir. K05: modo conciso (1 mensagem por turno), exigir método de pagamento no Billing Hub, avisar a PME do custo (0,004 USD). K06: alertar o dono por canal alternativo, fluxo de reconexão, tenant → `suspenso` até repor. K09: bloqueio e *handoff*, *budget* por contacto, limite a nível de CDN.
- K10 alinha-se com `../docs/tecnica/08` §10: a notificação à APD em 72 h é boa prática e possível obrigação da Circular 02 (a confirmar por parecer; não se afirma como lei no runbook).
- Dependências não declaradas no backlog mestre que o autor deve verificar: K02 usa o reconciliador de KAM-056; K04/K05 usam KAM-021/KAM-023; K06 usa KAM-017; K07 usa KAM-010/KAM-072.

### Testes Requeridos
- Ensaios documentados (mesa-redonda e injecção de falha) com folha de tempos; verificação de CI da bijecção alerta ↔ runbook.
- *Scan* de segredos e de PII sobre `ops/runbooks/`.

### Definition of Done
- [ ] Todos os Critérios de Aceitação satisfeitos e demonstráveis.
- [x] Sem segredos nem PII; textos às PMEs em português de Angola.
- [x] 0 alertas sem runbook (ADR-018); runbooks versionados com data de revisão.
- [x] Factos de terceiros marcados com estado (CONFIRMADO/INDÍCIO/NÃO VERIFICADO) e fonte.
- [ ] Dois revisores (Plataforma e Segurança); documentação actualizada.

### Handoff para Claude Code
```text
És o executor do ticket KAM-083 da KAMBÁ (plataforma WhatsApp-native de comércio conversacional para Angola).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-083), docs/tecnica/09_Topologia_Operacao_Escala.md (§9.2, §12, §13),
docs/tecnica/08_Seguranca_Conformidade.md (§5, §10), docs/tecnica/01_Canais_WhatsApp_Fluxo_Dual.md (§10.5) e os stubs de KAM-080.
Objectivo: 10 runbooks executáveis (RB-K01..RB-K10), com modelo único, comandos exactos e textos às PMEs.
- Preenche cada stub a partir das tabelas do doc 09; não acrescentes factos de terceiros que não estejam nas fontes (marca NÃO VERIFICADO).
- Escreve o modelo, a folha de ensaio (tempos, lacunas) e o check de CI da bijecção alerta<->runbook.
- Prepara o roteiro de cada ensaio; os ensaios e a aprovação dos textos são feitos por humanos.
- Sem segredos nem PII nos ficheiros.
Não expandas escopo: o simulacro de DR é KAM-085. PR com o template da §7.
```

### Verificação dos Critérios de Aceitação

Doze caixas — 7 critérios e 5 linhas de DoD —, **4 marcadas (critério 6 e DoD 2, 3
e 4), 5 parciais e 3 vazias**. Nenhuma fica sem razão escrita, e **cada uma das oito
nomeia o seu credor**. Os comandos e as saídas estão em
[`../docs/evidencia/KAM-083.md`](../docs/evidencia/KAM-083.md); o índice, o modelo e
as duas listas alerta ↔ runbook em [`../docs/runbooks/README.md`](../docs/runbooks/README.md).

**Três caixas devolvem-se por serem de pessoas, e dizem-se à cabeça:** o critério 2
(os ensaios exigem uma pessoa que não seja o autor), o critério 7 (a primeira data do
*game day* compromete pessoas de uma escala que não existe, num *staging* que não
existe) e a aprovação dos textos do critério 4 (Responsável de Produto). **Credor: o
fundador.**

> **A medição que decide a forma deste ticket.** Os dez runbooks escreveram-se contra o
> sistema que existe, e não contra o desenho do doc 09 §13: cada comando leva a marca
> `verificado` (corrido, e contra quê) ou `não verificado` (e porquê). Verificar
> mostrou que **boa parte das mitigações do §13 não tem mecanismo** — não há adaptador do
> facilitador nem reconciliador (K02), o LiteLLM do compose **não tem base de dados e
> por isso não tem chaves virtuais nem orçamentos** (K03, K09; medido contra a imagem
> fixada: `/key/*` → 500 «DB not connected»), nada trata os eventos de qualidade, de
> *free tier* ou de `account_update` (K04–K06), não há acção de rotação no `audit_log`
> (K07), não há `repo1` (K08), e não há bloqueio de contacto nem limite por IP (K09). E
> **o GWY do compose não arranca tal como está escrito** (exige `KAMBA_QUEUE_URL`,
> `KAMBA_AMBIENTE` e os segredos da Meta, que nenhum compose passa). Cada runbook di-lo
> na sua secção 0, antes do primeiro passo, porque um passo certo sobre um mecanismo
> ausente falha a meio de um incidente. Os achados fora de âmbito, com credor, estão no
> §5 da evidência.
>
> **E verificar apanhou um erro meu:** a consulta de custo de LLM filtrava por
> `criado_at`, que a tabela `dat.llm_call_log` não tem (a coluna é `ts`). Escrita a
> partir da leitura do esquema, passava em qualquer revisão de texto; correu contra uma
> base com as migrações até à 0039 e falhou. As consultas SQL dos runbooks
> correram todas assim, na forma exacta do runbook (evidência §2).
>
> **E a revisão adversarial apanhou o que verificar não apanhou**, porque eu tinha
> verificado o comando de dentro e não o invólucro: os cerca de cinquenta
> `docker compose -f infra/compose/docker-compose.prod.yml …` da primeira versão **não
> corriam** — o compose interpola o ficheiro inteiro, com variáveis obrigatórias, mesmo
> para um `ps`. Passaram a chamar o contentor pelo nome (`kamba-prod-<serviço>-<n>`,
> padrão medido). E mediu duas coisas sobre os alertas que entram nas listas: o
> `alvo_em_baixo` **não apanha um contentor parado** (sai do DNS, e um alvo sem série
> `up` não dispara `up == 0`), e as cadeias que o RB-K01 e o RB-K03 mandavam procurar nos
> logs (`falta a variável de ambiente`, `grafo_nao_registado`) não aparecem nos logs.
> Seis achados altos e sete médios, todos corrigidos neste ramo ou devolvidos com credor.

| # | Critério | Estado | Evidência / credor |
|---|---|---|---|
| 1 | `ops/runbooks/RB-K01..RB-K10.md` seguem o modelo: cenário, alertas que o activam, severidade, diagnóstico (consultas e comandos exactos), mitigação passo a passo, critério de recuperação, escalamento, comunicação, dono, data da última revisão e do último ensaio | **parcial** | **O modelo está e os dez seguem-no:** `../docs/runbooks/README.md` §3 fixa os nove campos do cabeçalho e as oito secções, e cada runbook tem-nos todos, com «Última revisão: 2026-11-09» e «Último ensaio: **Nunca**», com o roteiro e o credor. Os comandos levam marca, e as consultas foram corridas (evidência §1 e §2). **Duas coisas impedem a caixa, e uma é de letra:** os dez vivem em **`docs/runbooks/`** e não em `ops/runbooks/` — o `runbook_url` das regras, o `RUNBOOKS` do `tools/obs_lint` (com ensaio que exige um ficheiro por número nessa pasta) e o do `tools/backup_lint` apontam para lá, e mudar a pasta é editar regras de alerta e o critério de dois *linters* de portão. A leitura está escrita no README §2 e a decisão devolvida: **ou o critério passa a dizer `docs/runbooks/`, ou a mudança faz-se num ticket que possa tocar nas regras**. A outra é o «último ensaio», que só o critério 2 preenche. **Credor: o fundador** |
| 2 | Cada runbook foi ensaiado por uma pessoa distinta do autor (mesa-redonda para K02, K04–K07, K09, K10; injecção de falha em *staging* para K01, K03; K08 por mesa-redonda aqui e simulacro completo em KAM-085); tempos e lacunas registados; 0 lacunas abertas à data de fecho | **vazia** | **Devolvida.** Quem escreveu não pode ensaiar sem anular o ensaio, e um agente não é «uma pessoa». Entregue o que a pessoa precisa: [`../docs/runbooks/folha-de-ensaio.md`](../docs/runbooks/folha-de-ensaio.md) com as regras que fazem do ensaio uma medição, a folha de tempos (T0–T5, lacunas, comandos não verificados corridos) e um roteiro por runbook — injecção para K01 e K03, mesa-redonda para os outros oito. As injecções do K01 e K03 precisam de *staging* com *host*. **Credores: o fundador** (as pessoas) e **KAM-077** (o *staging*) |
| 3 | Verificação em CI de bijecção alerta ↔ runbook: todo o alerta de KAM-080 aponta para um runbook existente e todo o runbook tem pelo menos um alerta ou gatilho manual declarado | **parcial** | **A primeira metade está em CI e a segunda está medida, não imposta.** «Todo o alerta aponta para runbook existente» é o `tools/obs_lint` (regras `alerta_sem_runbook` e `runbook_inexistente`, *gate* 4). «Todo o runbook tem alerta ou gatilho manual» mediu-se (evidência §3): **10 regras, 0 sem `runbook_url`, 10 com runbook que fala delas**; **8 dos 10 RB-K sem regra a apontar, os 8 com «Gatilho manual» declarado**. **Não se acrescentou a regra ao `obs_lint`**: acrescentar o que um *linter* de portão recusa é mudar o critério do portão. As duas listas pedidas ao lado (alertas sem runbook; runbooks sem alerta) estão no README §5. **Credor: o fundador** |
| 4 | Os textos de comunicação à PME (PT-AO) para K01, K02, K04, K05 e K06 estão redigidos e aprovados pelo Responsável de Produto, com **canal alternativo** definido (e-mail/SMS) e registado no inventário de subprocessadores; o canal operacional da KAMBÁ segue a decisão D10 (entretanto, o canal do fundador) | **parcial** | **Redigidos, e não aprovados.** Seis textos (K01, K02, K04, K05 com dois, K06), cada um na secção 6 do runbook, marcados «proposta, por aprovar pelo Responsável de Produto». **Canal alternativo: e-mail**, e é aí que a caixa pára pela segunda vez: o fornecedor está no inventário de subprocessadores (`gov/subprocessadores.yaml`, entrada `email_sms`) com **`estado: pendente`** (KAM-104), e o envio automático ao dono (`avisos`, KAM-115) não está ligado — os runbooks dizem que, até lá, o envio é **manual** a partir do canal operacional, que segue a D10 (entretanto, o do fundador). **Credores: o Responsável de Produto** (a aprovação) e **KAM-104** (o fornecedor) |
| 5 | K07 (segredos) especifica a ordem e as janelas: GWY aceita `[actual, anterior]`; ProxyPay (chave API = chave HMAC) com reconciliador activo; LiteLLM e provedores primeiro em incidente; registo em `audit_log`; ensaiado em *staging* | **parcial** | **A ordem e as janelas estão** ([`../docs/runbooks/RB-K07-rotacao-de-segredos.md`](../docs/runbooks/RB-K07-rotacao-de-segredos.md) §1 e §3): o GWY primeiro e a Meta depois, com o anel lido por `KAMBA_SECRET_<ID>_ANTERIOR` e **7 dias** de janela (a Meta re-entrega até 7 dias); o ProxyPay só com reconciliador activo — **que não existe**, e por isso o runbook diz que o passo não se executa hoje; LiteLLM e fornecedores primeiro em incidente. **Duas metades não se cumprem, medidas:** o **registo em `audit_log` é impossível** — o domínio de `action` tem nove valores e nenhum de rotação (revisões 0006 e 0038), e um `INSERT` com uma acção nova é recusado pela restrição; e o **ensaio em *staging*** não se fez. **Credores: o fundador** (a acção nova é emenda ao dicionário e migração) e **KAM-077** |
| 6 | Nenhum runbook contém segredos, dados pessoais ou conteúdo de conversa; os segredos citam-se pelo nome da entrada no cofre | **marcada** | **Três provas.** (a) `python -m scan_secrets --root .. files` sobre os **20** ficheiros do ramo → **limpo**, saída 0. (b) Os padrões de telefone do varredor do *gate* 7 (`tools/meta-sim/src/numeros.ts`) mais a sequência de nove dígitos do X-11, por `grep`, sobre **as linhas que o ramo acrescenta** → **0 ocorrências** (sobre os ficheiros inteiros há uma, antiga: os números do *sandbox* do ProxyPay no bloco KAM-075). (c) Os segredos aparecem pelo `id` do `ops/secrets-inventory.yaml` (`meta_app_secret`, `proxypay_api_key`, `backup_repo_cifra_passphrase`…) e por variável `KAMBA_SECRET_<ID>`, nunca por valor; os contactos são **papéis e canais**; os textos às PMEs levam marcadores (`{hora}`, `{n}`). O X-11 não serve para Markdown (classifica todas as linhas como fora do formato) e não se usou como prova (evidência §4) |
| 7 | Calendário do *game day* semestral (injecta K01, K03, K08) com a primeira data fixada | **vazia** | **Devolvida.** O calendário está em `folha-de-ensaio.md` §4, com as três condições para a primeira edição: *staging* com *host* (KAM-077), escala de *on-call* com pessoas (`ops/on-call.md`) e os oito ensaios de mesa-redonda feitos. Fixar a data sem as três seria uma data que passa sem ninguém dar por ela. **Credor: o fundador** |

| # | DoD | Estado | Evidência / credor |
|---|---|---|---|
| 1 | Todos os Critérios de Aceitação satisfeitos e demonstráveis | **vazia** | Não estão: **1 dos 7** fecha (o 6). A razão de cada um está na tabela acima, e o fundador é credor de cinco |
| 2 | Sem segredos nem PII; textos às PMEs em português de Angola | **marcada** | A primeira metade é o critério 6, com as mesmas três provas. Os seis textos estão em português de Angola, sem promessas de prazo, com tratamento neutro («Caro parceiro») e a moeda e os montantes como a Meta os cobra (USD). **A aprovação deles é o critério 4**, e não esta caixa |
| 3 | 0 alertas sem runbook (ADR-018); runbooks versionados com data de revisão | **marcada** | **0 em 10 regras**, medido duas vezes: pelo `obs_lint` no *gate* 4 e pelo *script* da evidência §3, que confirma também que **cada runbook fala da regra que lhe aponta**. Os dez RB-K e os dois ficheiros novos têm «Controlo de versões» com a linha 1.0 e o campo «Última revisão» no cabeçalho. **O que esta caixa não diz, e está no README §5.2:** a linha «Memória» do §9.2 não tem regra nem runbook (credor: o fundador), e o `alvo_em_baixo` com `job="com"` aponta para o RB-K01, que não cobre o COM e o diz |
| 4 | Factos de terceiros marcados com estado (CONFIRMADO/INDÍCIO/NÃO VERIFICADO) e fonte | **marcada** | Cada runbook tem a secção 7 «Factos de terceiros», com estado e fonte por linha, herdados do `E1`/`E2` e não promovidos — o *Direct Support* para o nosso tipo de parceiro ficou **NÃO VERIFICADO**, porque o `E1` o associa ao *Solution Partner*; a re-assinatura das re-entregas da Meta, **NÃO VERIFICADO**. O K09 não assenta em factos de terceiros e di-lo |
| 5 | Dois revisores (Plataforma e Segurança); documentação actualizada | **parcial** | **Documentação actualizada:** `docs/observabilidade.md` (linha «Runbooks» e «Não cobre», versão 1.8), `docs/seguranca/resposta_incidentes.md` (o RB-K10 existe e remete para lá, versão 0.3), `docs/runbooks/orcamento-de-erro.md` (deixa de prometer o KAM-083) e o comentário do `infra/backup/pgbackrest.conf` (a cópia offline está no RB-K07 §3.6). **Revisores:** uma revisão adversarial independente, que confrontou os comandos com o código, a configuração e os contentores (6 achados altos, 7 médios e 8 baixos; os altos e os médios corrigidos, e os que mexem em regras de alerta devolvidos ao fundador); **não** são os dois revisores humanos que a caixa nomeia. **Credor: o fundador** |

---

## KAM-084 — Teste de carga e validação do dimensionamento

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | chore |
| Prioridade | P1 |
| Estimativa | M |
| Dependências | KAM-076, KAM-013, KAM-015, KAM-025, KAM-031, KAM-024 |
| Bloqueia | KAM-188 |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../docs/tecnica/09_Topologia_Operacao_Escala.md` (§4, §11, §12, §14), `../docs/tecnica/evidencia/E1_Meta_WhatsApp.md` (§5), `../docs/tecnica/evidencia/E4_Stack_Licencas.md` (§2.2, §2.10), ADR-009 |

### Contexto
O dimensionamento do doc 09 §4 é ESTIMATIVA, salvo os mínimos oficiais de Chatwoot (≥ 4 GB e 4 núcleos, até 10.000 conversas/dia) e Medusa (≥ 2 GB). O total de ≈ 18,6 GB (58% de 32 GB), os ≈ 50 conversas simultâneas por processo AGR, o limite de ~10k jobs/min do BullMQ (NÃO VERIFICADO) e o consumo de monitorização (1,5 GB) nunca foram medidos. O volume do Piloto (10 PMEs, ~25–30 mil mensagens/mês) é pequeno; o ensaio existe para achar a **primeira fronteira** (×10 para o perfil Clusters, rajada de reentrega da Meta, *flood*) e para corrigir o doc 09 com números.

### Objectivo
Medir consumo, latência, ack e comportamento sob carga, falha de LLM e rajada no perfil P0, e produzir um relatório que confirma (±20%) ou corrige cada estimativa do doc 09 §4.2 e define o limite de cada recurso.

### Critérios de Aceitação
- [ ] Relatório `../docs/tecnica/evidencia/Carga_Dimensionamento.md` com uma linha por serviço do §4.2: memória estimada, medida (p50/p95 em carga), veredicto («confirmado ±20%» ou «corrigido para X») e proposta de novo `mem_limit`.
- [ ] Cenário S1 (pico do Piloto, 10 PMEs) e S2 (×10): memória ≤ 65% (≤ 20,8 GB em 32 GB) e CPU ≤ 60%; ack do webhook < 500 ms em ≥ 99,9%; idade da fila < 2 min; 0 mensagens perdidas por reconciliação de ids. Se S2 falhar, regista-se o limite como fronteira do perfil P0.
- [ ] Cenário de rampa até saturação: identifica-se o primeiro recurso saturado (AGR, Postgres, Chatwoot, BullMQ ou LiteLLM) e a carga a que ocorre; o ponto «~50 conversas simultâneas por processo AGR» e «~10k jobs/min» ficam medidos ou continuam marcados NÃO VERIFICADO com o motivo.
- [x] Cenário de rajada: reentrega de 1 h de backlog a 20× o ritmo normal (reentrega Meta até 7 dias); sem perda, sem duplicados, fila drenada num tempo registado.
- [ ] Cenário de degradação: LiteLLM com latência de 20 s e 5xx injectados activa N1/N2 (fluxo determinístico com menus ≤ 10 linhas e botões ≤ 3, estado do pedido e *handoff*) e o utilizador recebe resposta em ≤ 10 s; recuperação automática ao normalizar.
- [ ] Cenário de limites Meta: o *rate limiter* por número respeita 20 mps (coexistência) e 80 mps (Cloud API) com o simulador; erro 130429 simulado leva a *backoff* sem martelar.
- [ ] Cenário *flood*: um contacto a 100 mensagens/min é limitado e redireccionado a *handoff* sem afectar os outros tenants (RB-K09); custo LLM do contacto limitado pelo *budget*.
- [x] Custo do ensaio e do *host* temporário registados; o relatório lista os itens do doc 09 que mudam (§4.2, §14.4).

### Detalhes Técnicos
- **Componentes:** GWY, EVT, AGR, LLM (com *stub* de latência configurável e uma amostra com LLM real), HND, Postgres, OBS. Ferramenta de carga a escolher (*proposta*: k6 ou Locust; licença registada no SBOM de ferramentas).
- Perfil de partida (ESTIMATIVA do doc 09 §14.1): 10 PMEs × 300 conversas × 8 turnos = 24.000 mensagens de cliente/mês e ≈ 28.800 do bot; 25% notas de voz de 30 s. O factor de hora de ponta é uma hipótese a medir, não a assumir.
- Corre no *host* de produção **antes do go-live** ou num clone 8 vCPU/32 GB criado por IaC; nunca com dados reais.
- Usa o simulador de webhooks de KAM-024. Dependências efectivas não declaradas no backlog mestre: o ensaio só é significativo com GWY, outbound, AGR e Vendedor operacionais (KAM-013, KAM-015, KAM-025, KAM-031).

### Testes Requeridos
- Os 7 cenários acima com *scripts* versionados e repetíveis; reconciliação de ids em todos.
- Verificação de que a medição de memória usa *working set* (não reservado) e a mesma definição do doc 09 §1.4.

### Definition of Done
- [ ] Todos os Critérios de Aceitação satisfeitos e demonstráveis.
- [x] Nenhum dado real usado; tráfego e dados sintéticos; sem segredos em *scripts*.
- [ ] Resultados e desvios registados; itens do doc 09 a corrigir abertos como tickets `fix`/docs.
- [ ] Métricas do ensaio disponíveis nos painéis de KAM-080; custo do ensaio registado.
- [ ] Scripts e relatório versionados; documentação actualizada.

### Handoff para Claude Code
```text
És o executor do ticket KAM-084 da KAMBÁ (plataforma WhatsApp-native de comércio conversacional para Angola).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-084), docs/tecnica/09_Topologia_Operacao_Escala.md (§4, §11, §12, §14),
docs/tecnica/evidencia/E1_Meta_WhatsApp.md (§5) e o simulador de KAM-024.
Objectivo: validar ou corrigir as estimativas de dimensionamento com 7 cenários de carga no perfil P0.
- Escreve os scripts de carga (S1, S2, rampa, rajada, degradação, limites Meta, flood) e a recolha de memória working set por serviço.
- Gera o relatório com a tabela estimado vs medido e veredicto por serviço; nunca marques como confirmado o que não mediste.
- Usa dados sintéticos e um host que não tenha dados reais; regista o custo do ensaio.
- Se um serviço necessário (GWY, AGR, Vendedor) não existir, pára e di-lo.
Não expandas escopo: ajustar limites no Compose é um PR de seguimento. PR com o template da §7.
```

### Verificação dos Critérios de Aceitação

Treze caixas — 8 critérios e 5 linhas de DoD —, **3 marcadas (critérios 4 e 8 e
DoD 2) e 10 vazias**, cada uma com a razão e o credor. O relatório é
[`../docs/tecnica/evidencia/Carga_Dimensionamento.md`](../docs/tecnica/evidencia/Carga_Dimensionamento.md),
e o instrumento é [`../db/tests_dimensionamento/`](../db/tests_dimensionamento/test_cenarios.py)
(`python db/carga.py`, um ponto de entrada próprio e fora do CI por desenho: não está no `SUITES` do `db/gate_bd.py`, que é a lista do que o CI corre).

**A condição de paragem do *handoff* disparou, e diz-se à cabeça.** «Se um serviço
necessário (GWY, AGR, Vendedor) não existir, pára e di-lo»: o Vendedor existe como
código e **não como processo** — o `services/agr/src/kamba_agr/__main__.py` passa
`grafos=sem_grafos` ao `ExecutorDeTurnos`, e o `/internal/turn` responde 503 a todos
os turnos. Disse-se ao orquestrador antes de escrever, e a decisão foi entregar o
medível e **não** montar o grafo num arnês fora do processo. As caixas que precisam
de turnos ficam com o **KAM-186**, que liga a porta, e o **KAM-188**, que mede no
*host* P0.

**A escala é a de uma estação de trabalho**: 8 vCPU e **7,6 GiB** na VM do Docker
Desktop, e não 8 vCPU / 32 GB; o que passar disso no relatório está escrito como
extrapolação. **Os números abaixo são da corrida 5** (relatório §4.1): VM sem outros
contentores nos cinco cenários, **com os limites do compose de produção** nos cinco
contentores medidos, e a ponta `1c1b1c04` com a `publico/main` `6583930f` integrada.
Das outras cinco corridas, a 1 mediu o caminho da falha do CHR, a 2 e a 6 tiveram
outro ticket na mesma VM, a 3 correu sem os limites, e a rajada da 4 apanhou duas
horas de espera do Windows.

**A revisão adversarial levantou quinze achados, e a verificação das correcções
mais sete**; os confirmados mudaram este bloco: o critério 6 e a DoD 5 deixaram de estar marcados, a rajada passou a medir
os dois níveis de deduplicação (só media o primeiro, e o texto atribuía-a ao
segundo), os *jobs* do AGR passaram a comparar-se por identidade, o ensaio passou a
correr com os limites do compose (sem eles, «não é CPU» era falso para produção), e
a CPU por contentor ganhou um relógio certo. O excesso de duplicados está preso à
causa medida, com as mutações de controlo no relatório §4.2. Na verificação: as
repetidas da rajada escolhiam-se por posição e saíam todas mensagens num grupo e
todas estados no outro (N1) — hoje escolhem-se por tipo, e a correcção mediu-se outra
vez na corrida 8 —, os duplicados passaram a conferir-se por identidade (N2), e a
morte do *worker* na corrida 5 revelou-se um artefacto do ensaio, porque o
`mem_limit` entrava depois do arranque do V8 (N3).

| # | Critério | Estado | Evidência / credor |
|---|---|---|---|
| 1 | Relatório com uma linha por serviço do §4.2: estimada, medida (p50/p95 em carga), veredicto e proposta de `mem_limit` | **vazia** | O relatório tem **uma linha por serviço do §4.2** (§5 dele), mais a do `worker-canal`, que falta no doc 09. **Só o GWY tem veredicto**: **corrigido para ~0,13 GB no pico do Piloto** (p95 de 131 MiB nas duas réplicas no S1, −66%), com os 0,4 GB confirmados como tecto a partir de 50/s. O *worker* de entrada tem medição e **não** tem proposta de `mem_limit` provada: a morte a 251,7 de 256 MiB da corrida 5 é um artefacto do ensaio (relatório §6.6). As outras ficam «não medido» ou «não comparável», com a razão. Credores: **KAM-186** (a porta `grafos`) e **KAM-188** (o *host* P0) |
| 2 | S1 e S2: memória ≤ 65% e CPU ≤ 60%; ack < 500 ms em ≥ 99,9%; idade da fila < 2 min; 0 mensagens perdidas por reconciliação de ids | **vazia** | **À escala desta máquina, os cinco números cumprem-se** (relatório §4.2 e §4.3): ack < 500 ms em **100%** nos dois (p99 no GWY de 4 ms), idade na fila no máximo **0,04 e 0,06 s**, **0 perdidas** (1 500 de 1 500 e 15 000 de 15 000, com 375 e 3 750 *jobs* do AGR iguais às mensagens únicas por identidade), CPU da VM no p95 a **6,1% e 12,9%** e memória usada a **14,7% e 20,1%**. A corrida 4 deu o mesmo. **A caixa fica vazia porque a letra é outra**: o critério mede memória e CPU no *host* de 32 GB com o conjunto inteiro, e aqui correram cinco dos catorze serviços numa VM de 7,6 GiB. Credor: **KAM-188** |
| 3 | Rampa até saturação: o primeiro recurso saturado e a carga a que ocorre; «~50 conversas por processo AGR» e «~10k jobs/min» medidos ou NÃO VERIFICADO com o motivo | **vazia** | **No segmento de entrada está medido** (relatório §4.4): o primeiro recurso saturado é o ***worker* de entrada, por CPU, no tecto de 0,5 núcleo** que o compose lhe dá, **entre 100 e 400 eventos/s, conforme a corrida** (a 200/s drenou na corrida 5 e acumulou na 4; 100/s ficou folgado nas três com limites). O GWY e o BullMQ responderam a tudo até **1 200/s**, com o GWY a 0,78 núcleo e o Valkey a 0,99 no máximo — os dois perto do tecto deles. **«~10k jobs/min» medido**: o BullMQ aceitou ~71 400 *jobs*/min durante 45 s, e o limite é o consumidor. **A fila da rampa não drenou** porque o *worker* deixou de responder, e isso é **artefacto do ensaio**: o `mem_limit` entrou depois do arranque, com o V8 dimensionado para 2 240 MiB e não para 256 (medido). **«~50 conversas por processo AGR» continua NÃO VERIFICADO, com o motivo**: o AGR não corre turnos. A caixa fica vazia porque o critério pede o primeiro recurso saturado **de entre** AGR, PostgreSQL, Chatwoot, BullMQ e LiteLLM, e três deles não estão no ensaio. Credores: **KAM-186** (a porta `grafos`) e **KAM-188** (o *host* P0) |
| 4 | Rajada: reentrega de 1 h de *backlog* a 20× o ritmo normal; sem perda, sem duplicados, fila drenada num tempo registado | **marcada** | **Sem perda e sem duplicados, na corrida 8** (relatório §4.2): 18 000 *webhooks* únicos (1 h do S1) a 100/s, **mais 1 800 repetidos 30 s depois**, cada grupo com metade mensagens e metade estados — 900 com os mesmos bytes, que o GWY reconhece pelo `jobId = sha256(corpo)`, e 900 com o mesmo JSON e outros bytes, que passam o GWY e só a `UNIQUE (kind, event_key)` da base apanha, o caminho de uma reentrega da Meta fora da retenção. **0 em falta, 0 a mais**; os 900 com outros bytes vistos como `entrada_duplicado` **pelo seu `msg_id`**, **450 deles mensagens**, nenhum dos iguais a passar o GWY, excesso 0; e **4 500 *jobs* do AGR para 4 500 mensagens únicas, por identidade** — **nenhum *job* a mais**. **Fila drenada num tempo registado, na corrida 5**, sem contenção: nunca passou de **6** *jobs* e estava vazia **0,0 s** depois do último envio. A corrida 8 teve contenção, e os tempos dela não se citam; a correcção vale com contenção. A corrida 5 tinha as repetidas mal escolhidas (todas as mensagens num grupo, achado N1), e por isso a sua correcção já não se cita |
| 5 | Degradação: LiteLLM a 20 s e 5xx activa N1/N2 e o utilizador tem resposta em ≤ 10 s; recuperação automática | **vazia** | **Não medido.** O detector de degradação existe (`degradacao.py`, KAM-037) e não está ligado: o `__main__.py` não constrói `Dependencias`, e sem turno nenhum o LLM não é chamado. Credores: **KAM-186** (a porta `grafos`) e **KAM-188** (o *host* P0) |
| 6 | Limites Meta: o *rate limiter* por número respeita 20 mps (coexistência) e 80 mps (Cloud API) com o simulador; `130429` simulado leva a *backoff* sem martelar | **vazia** | **A regra está provada, e não com o simulador.** O `tests_outbound` repetido nesta árvore passa (`Ran 10 tests … OK`), e os dois ensaios da regra — «100 envios … nunca passam de 15 em nenhuma janela de 1 s» e «tres 130429 e depois um 200: 1 entregue, 0 duplicados» — correm com relógio por parâmetro e com uma `MetaFalsa` em processo; o único ensaio que usa o `GraphFalso` não tem cenário de ritmo nem de `130429`. E «sem martelar» só está provado por mensagem. **A revisão adversarial apontou-o, e a caixa desmarcou-se** (relatório §4.6). Credor: **KAM-188**, com o processo de saída a correr |
| 7 | *Flood*: um contacto a 100 msg/min é limitado e redireccionado a *handoff* sem afectar os outros tenants (RB-K09); custo LLM limitado pelo *budget* | **vazia** | **Não medido**, e com uma divergência de texto: o tecto de ritmo do `admissao.py` (20 msgs/min por contacto) faz «**descarte silencioso**», e o critério pede **redirecção a *handoff*** (relatório §6.3). A divergência paga-a o critério 11 do KAM-186. Credores: **KAM-186** (a porta `grafos`) e **KAM-188** (o *host* P0) |
| 8 | Custo do ensaio e do *host* temporário registados; o relatório lista os itens do doc 09 que mudam (§4.2, §14.4) | **marcada** | Relatório §7: **0 USD** — não houve *host* temporário (o ensaio correu numa estação de trabalho existente), nem chamada a LLM real, nem serviço pago (o Graph falso responde pela Meta). Os itens do doc 09: §4.2 (GWY corrigido para o pico do Piloto; falta a linha do `worker-canal`), §11 (o BullMQ aceita ~71 400 *jobs*/min e não é o limite deste caminho; o AGR continua NÃO VERIFICADO), §12 (não medido) e §14.4 (**sem alteração**). Se o KAM-188 correr num clone, o custo dele junta-se aqui (critério 7 dele) |

| # | DoD | Estado | Evidência / credor |
|---|---|---|---|
| 1 | Todos os Critérios de Aceitação satisfeitos e demonstráveis | **vazia** | **2 dos 8.** A razão de cada um está na tabela acima |
| 2 | Nenhum dado real usado; tráfego e dados sintéticos; sem segredos em *scripts* | **marcada** | Telefones com o indicativo `999`, que a UIT não atribui (`gerador.Canal.telefone`, com o teste `test_telefone_sem_pais`); tenants e canais sintéticos; os segredos do GWY e as chaves de identidade nascem em cada corrida (`db/tests_entrada`) e passam pelo ambiente. `python -m scan_secrets staged` → «limpo» em cada *commit* |
| 3 | Resultados e desvios registados; itens do doc 09 a corrigir abertos como tickets `fix`/docs | **vazia** | **Registados**: relatório §4 a §7, com sete achados. **Três têm ticket**: o compose sem consumidores e a linha do `worker-canal` no KAM-187, e o ritmo que descarta no critério 11 do KAM-186. **O doc 09 não tem ticket que o corrija** (a linha do GWY, a do `worker-canal` e o §11), e o *worker* com um *backlog* grande e o `mem_limit` no arranque está por medir. Credores: **KAM-187** e **KAM-188** |
| 4 | Métricas do ensaio disponíveis nos painéis de KAM-080; custo do ensaio registado | **vazia** | O custo está registado (critério 8). **As métricas não estão nos painéis**: o ensaio não levanta o Prometheus, e o compose de produção não corre o processo que serve as métricas de entrada (relatório §6.1). Credor: **KAM-188** |
| 5 | Scripts e relatório versionados; documentação actualizada | **vazia** | **Versionados**: os cinco cenários com sujeito em `db/tests_dimensionamento/test_cenarios.py`, a medição em `medicao.py`, o gerador em `gerador.py`, e **42 ensaios** sem base que fixam as definições — o *working set* é `memory.current − inactive_file` e não o reservado (o «Testes Requeridos» à letra), o percentil é um valor observado, os limites são os do compose, o `jobId` do AGR e o `msg_id` do *logger* são os do código (com os valores calculados pelo Node), as repetidas escolhem-se por tipo, e os duplicados conferem-se por identidade com as mutações de controlo a ficar vermelhas. **Não está tudo**: dos 7 cenários do «Testes Requeridos», 4 têm *script*, e o doc 09 continua a dizer «~10k jobs/min NÃO VERIFICADO» e sem a linha do `worker-canal`. A revisão adversarial apontou-o e a caixa desmarcou-se. Credores: **KAM-186** (a porta `grafos`) e **KAM-188** (o *host* P0) |

---

## KAM-085 — Simulacro de recuperação (DR drill) com RTO medido

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | chore |
| Prioridade | P0 |
| Estimativa | M |
| Dependências | KAM-079 |
| Bloqueia | KAM-110, KAM-575 |
| Responsável sugerido | Plataforma/SRE (executa o *on-call* que não escreveu o runbook) |
| Documentos de referência | `../docs/tecnica/09_Topologia_Operacao_Escala.md` (§8.2, §8.3, §13 RB-K08), `../docs/tecnica/08_Seguranca_Conformidade.md` (§11), `specs/00_KAMBA_Carta.md` (§5), ADR-008, ADR-009 |

### Contexto
Os alvos RPO ≤ 5 min e RTO ≤ 2 h (doc 00 §9) só valem se forem medidos. O doc 09 §8.2 orça o RTO em ≈ 105 min: detecção 10 + decisão 10 + novo *host* por IaC 30 + restauro da base (BD ≤ 20 GB ≈ 30 min a 100 Mbps; 50 GB ≈ 70 min) + *replay* de WAL 10 + verificação (*hash-chain*, E2E) e DNS 15. É uma ESTIMATIVA. Com BD > 40 GB o RTO de 2 h deixa de ser seguro e o perfil P1 (réplica de espera) passa a necessário. A Carta (§5) exige «backups com restauro testado e RTO medido» para o Piloto estar *done*. Este ticket é o primeiro exercício trimestral cronometrado.

### Objectivo
Executar, num ambiente de ensaio com dados sintéticos, a perda do *host* de produção e a corrupção lógica, medir RTO e RPO reais passo a passo, e decidir com números se a Fase 1 mantém o perfil P0 ou exige réplica de espera.

### Critérios de Aceitação
- [ ] Cenário A (perda do *host*): novo *host* por IaC + restauro PITR a partir do `repo1` noutro *host*; **RTO medido ≤ 2 h** e **perda de dados ≤ 5 min** (linhas-marcador a 1/s até ao instante da falha); cada passo do orçamento (detecção, decisão, IaC, restauro, *replay*, verificação, DNS) cronometrado e comparado com os 105 min.
- [ ] Cenário B (corrupção lógica): PITR para antes do erro (migração defeituosa injectada) + *replay* de eventos do *outbox*; 0 efeitos de negócio duplicados (consumidores idempotentes, `events_consumed`).
- [ ] Verificações pós-restauro: contagens por tabela, *hash-chain* do `audit_log` íntegra, *erasure ledger* reaplicado, Valkey/BullMQ reconstruídos, *smoke* ponta a ponta verde.
- [ ] Cenário C (cofre indisponível): sem acesso ao Doppler, o procedimento usa a exportação cifrada semanal e o RTO adicional é registado.
- [ ] Executado por uma pessoa de *on-call* que não escreveu RB-K08, **só com o runbook**; todas as ambiguidades encontradas corrigidas no runbook (0 abertas).
- [ ] BD de ensaio ≥ 20 GB; extrapolação para 50 GB com o débito medido; se o RTO extrapolado > 2 h ou se BD prevista > 40 GB, abre-se o ticket de réplica de espera (P1).
- [ ] Cenário de credenciais comprometidas / *ransomware* ensaiado em mesa-redonda (a execução completa pode exceder 2 h, aceite e documentado).
- [ ] *Post-mortem* sem culpa em ≤ 5 dias com acções datadas; resultado arquivado; próxima data trimestral fixada; falha de objectivo = incidente P2.

### Detalhes Técnicos
- **Componentes:** pgBackRest (KAM-079), IaC (KAM-075), Compose (KAM-076), OBS, STO, EVT. O ensaio usa `staging`/clone com dados sintéticos; **nunca** restaura dados reais fora do destino autorizado (ADR-008).
- DNS: TTL pré-configurado (KAM-075); mede-se o tempo de propagação real.
- Instrumentação: relógio comum, folha de passos com carimbos, linhas-marcador e *script* que calcula RPO como diferença entre o último marcador restaurado e o último marcador confirmado antes da falha.
- Cenários não cobertos aqui: perda de região completa (usa o mesmo procedimento noutro local; ensaiado trimestralmente) e perda do número/token Meta (RB-K04/K06, a Meta re-entrega webhooks até 7 dias).

### Testes Requeridos
- Os cenários A, B e C com cronometragem e verificações pós-restauro; repetição do cenário A se o resultado ficar entre 100 e 120 min.
- Verificação de que o runbook, seguido à letra, basta (observador regista cada desvio).

### Definition of Done
- [ ] Todos os Critérios de Aceitação satisfeitos e demonstráveis.
- [x] Nenhum dado real; sem segredos nos registos do exercício.
- [ ] RTO e RPO medidos registados em `../docs/tecnica/evidencia/` e no painel de SLO (frescura do backup).
- [ ] RB-K08 actualizado; *post-mortem* publicado; decisão sobre réplica de espera registada com dono e data.
- [ ] Documentação do orçamento de RTO corrigida com os valores medidos.

### Handoff para Claude Code
```text
És o executor do ticket KAM-085 da KAMBÁ (plataforma WhatsApp-native de comércio conversacional para Angola).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-085), docs/tecnica/09_Topologia_Operacao_Escala.md (§8, §13 RB-K08),
docs/tecnica/08_Seguranca_Conformidade.md (§11) e os artefactos de KAM-079.
Objectivo: preparar e analisar um simulacro de DR com RTO e RPO medidos.
- Prepara a folha de passos com carimbos, o script de linhas-marcador (1/s) e o script que calcula RPO e RTO por passo.
- Prepara o gerador da base sintética (>=20 GB) e o script de verificações pós-restauro (contagens, hash-chain, smoke).
- Gera o relatório e o modelo de post-mortem; a execução do simulacro e as decisões são feitas por humanos (on-call), seguindo só o runbook.
- Não uses dados reais nem o repositório de produção.
Não expandas escopo: a réplica de espera, se necessária, é ticket novo. PR com o template da §7.
```

### Verificação dos Critérios de Aceitação

Treze caixas — 8 critérios e 5 linhas de DoD —, **uma marcada** (DoD 2) e **doze vazias ou
parciais**, cada uma com a razão e o credor. Os comandos e os números estão em
[`../docs/evidencia/KAM-085.md`](../docs/evidencia/KAM-085.md), e os resultados em bruto
(folhas, marcadores, JSON de cada fase) em `../docs/evidencia/KAM-085/`.

> **O que se entregou, e o que isso não é.** Os instrumentos que o *handoff* pede — a folha
> de passos com carimbos, o escritor de linhas-marcador a 1/s, o cálculo de RPO e RTO por
> passo, o gerador da base sintética e as verificações pós-restauro — estão em
> `../tools/dr_simulacro/` e **correram**: os cenários A, B e C executaram-se num ensaio
> local com o PostgreSQL 18.6 da imagem do compose, o pgBackRest real, a configuração de
> `../infra/backup/` tal como está em git, o esquema real e **22,19 GB** de dados
> sintéticos. **Não é o simulacro do critério 5**, que é executado por uma pessoa e não por
> um *script*, e não tem `repo1` noutro domínio de falha, IaC nem DNS — a D1 (KAM-105) não
> escolheu fornecedor. Por isso o que fecha aqui são **medições de passos técnicos**, e o
> RTO contra as 2 h é sempre um **composto** dito como tal.

> **Três achados que o bloco não pedia e que o ensaio mediu.** (1) Com o `archive-async=y`
> de `../infra/backup/pgbackrest.conf` e o `postgres` como PID 1 — como em todos os composes
> deste repositório —, um `archive-push` que falha **reinicia o cluster inteiro**: 13
> reinícios em 180 s sem `init`, 0 com ele. (2) No cenário C a passphrase tem de chegar ao
> `restore_command` do servidor e não só ao `pgbackrest restore`: a primeira versão restaurou
> e não arrancou. (3) No cenário B o defeito é o efeito externo **órfão**, e não o duplicado:
> PITR e republicar deixam 63 efeitos externos sem o evento que os causou; reimportar a
> exportação feita no primário vivo leva-os a 0, e cria 63 efeitos internos sobre
> encomendas apagadas. Os três foram para o RB-K08 §4.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Cenário A (perda do *host*): novo *host* por IaC + restauro PITR a partir do `repo1` noutro *host*; RTO medido ≤ 2 h e perda de dados ≤ 5 min (linhas-marcador a 1/s até ao instante da falha); cada passo do orçamento cronometrado e comparado com os 105 min | **parcial** | **Medido:** restauro **302,2 s** (22 185 730 797 bytes; 587 Mbps de disco e CPU), *replay* **3,0 s**, verificação **49,1 s**; **RPO 30,0 s** (30 marcadores perdidos, **0 buracos**), contagens iguais em 64 tabelas (56 delas vazias), cadeia íntegra; motor sossegado durante a medição (CPU alheio ≤ 0,3%). **RTO:** 6,0 min medidos (com os 2,8 s de relógio entre passos); **80,1 min** compostos com o restauro de disco e **101,5 min** com o termo de rede a 100 Mbps sobre os 19,86 GB medidos do repositório — o *replay* entra pelos 10 min orçados, porque os 3 s medidos são o WAL de minutos atrás de um backup acabado de fazer. **Os 101,5 min caem na faixa de 100–120 min que manda repetir o A**, e a repetição útil é a do simulacro humano: dos 101,5, **74,2 são orçamento** (detecção, decisão, IaC, *replay* e DNS), 26,5 aritmética de rede e 0,9 medidos — repetir o ensaio local não move nenhum dos dois primeiros. O `repo1` foi um volume Docker, e não outro *host* | **KAM-105** (D1: o `repo1`, o fornecedor do IaC e o DNS), **KAM-075** (o *host* por IaC), **o fundador** (o simulacro humano, critério 5) |
| 2 | Cenário B (corrupção lógica): PITR para antes do erro (migração defeituosa injectada) + *replay* de eventos do *outbox*; 0 efeitos de negócio duplicados (consumidores idempotentes, `events_consumed`) | **parcial** | **Medido, com as tabelas reais do *outbox*:** PITR provado pelos marcadores (todos os anteriores a T presentes, nenhum posterior); a migração (`UPDATE` sem `WHERE`) desfeita (0 encomendas a zero); **0 duplicados internos e 0 externos** nas duas variantes. **E o que o critério não nomeia:** à letra (B1), **63 efeitos externos órfãos** e 63 eventos perdidos; com a exportação feita no primário vivo e reimportada (B2), 0 órfãos externos — **mas 63 efeitos internos sobre encomendas que o PITR apagou**: o B2 troca um órfão pelo outro e não é receita fechada. **Porque não fecha:** o publicador e os consumidores são a regra em SQL e **síncronos**, não o código TypeScript com BullMQ, pelo que o «0 duplicados» do B1 é uma prova vazia — não havia nada por republicar em T; a exportação arquivada filtrou por `criado_at >= T`, que é o início da transacção (o instrumento passou a usar margem, sem nova corrida); e o RPO de uma corrupção lógica é o tempo até à detecção (**64,0 s** aqui), não os 5 min que o doc 09 §8.3 lhe dá | **KAM-187** (o compose que corre os consumidores reais, hoje parados em todos os composes), **KAM-077** (o *staging* onde se repete o B com eles), **KAM-083** (a receita do *replay* e o ramo de correcção dirigida), **o fundador** (a emenda ao doc 09 §8.3) |
| 3 | Verificações pós-restauro: contagens por tabela, *hash-chain* do `audit_log` íntegra, *erasure ledger* reaplicado, Valkey/BullMQ reconstruídos, *smoke* ponta a ponta verde | **parcial** | **Duas de cinco, medidas:** contagens (A e C: 0 divergências em 64 tabelas, 56 delas vazias, com a única tabela escrita na janela medida pelo RPO e não pela contagem) e cadeia (verificador real, íntegra em A, C, B1 e B2; e a âncora **posterior** a T dá SEV1 sobre uma cadeia íntegra — a âncora certa é a anterior). **Não feitas:** o *erasure ledger* (não há *script* de reaplicação; o contrato é do KAM-070), a fila e o *smoke* (o ensaio não levanta a pilha) | **KAM-070** (o *erasure ledger*), **KAM-187** (os consumidores que reconstroem a fila), **KAM-077** (a fila e o *smoke* em *staging*) |
| 4 | Cenário C (cofre indisponível): sem acesso ao Doppler, o procedimento usa a exportação cifrada semanal e o RTO adicional é registado | **parcial** | **Medido:** sem passphrase, `pgbackrest info` sai com 37; o passo `cofre` (decifrar a exportação `gpg` AES256 para `/dev/shm`, conferir 9 de 9, pôr a passphrase num `conf.d` 0600) levou **0,50 s**; o restauro que se seguiu é igual ao do A (0 divergências, o mesmo RPO). **O RTO adicional registado é só o de máquina:** ir buscar o volume offline aos dois detentores é humano. E os comandos do Doppler continuam **NÃO VERIFICADO** (`../ops/runbooks/secrets-export.md` §7): sem cofre, o ensaio não o pôde desligar | **KAM-072** (a exportação semanal automática e o seu destino), **o fundador** (o simulacro humano) |
| 5 | Executado por uma pessoa de *on-call* que não escreveu RB-K08, só com o runbook; todas as ambiguidades encontradas corrigidas no runbook (0 abertas) | **vazio** | **Não é de quem executa.** O que este ramo deixa para essa pessoa: a folha (`python -m dr_simulacro carimbar`), os papéis de executor e observador e o modelo de *post-mortem* em `../docs/runbooks/simulacro-de-dr.md`, e o RB-K08 §4 com doze linhas para o KAM-083 — nove encontradas pelo ensaio e três por leitura do esquema e dos documentos. **E o runbook humano precisou de uma correcção que só a revisão apanhou:** a primeira versão não mandava criar a tabela dos marcadores antes do backup base nem dar a palavra-passe ao escritor, e seguida à letra dava um simulacro sem um marcador. **As ambiguidades «0 abertas» não se podem contar** antes de alguém o seguir | **o fundador** |
| 6 | BD de ensaio ≥ 20 GB; extrapolação para 50 GB com o débito medido; se o RTO extrapolado > 2 h ou se BD prevista > 40 GB, abre-se o ticket de réplica de espera (P1) | **parcial** | **Medido:** BD de **22 185 517 353 bytes** (20,66 GiB). **Extrapolado a 50 GB:** restauro de disco 11,35 min → RTO **86,4 min**; com o termo de rede a 100 Mbps, 59,68 min → **134,7 min > 2 h**, e a regra dá `necessaria`. Ponto de viragem: ≈ **37,7 GB** destes dados — **abaixo** dos 40 GB que o §8.2 dá como limiar. **O ticket não se abriu, e não é omissão:** a decisão sobre a réplica de espera é do fundador; o termo de rede assenta em 100 Mbps, que é ESTIMATIVA; os dados aleatórios são o pior caso de compressão; e não há previsão do tamanho da BD | **o fundador** (a decisão), **KAM-105** (o débito real até ao `repo1`) |
| 7 | Cenário de credenciais comprometidas / *ransomware* ensaiado em mesa-redonda (a execução completa pode exceder 2 h, aceite e documentado) | **vazio** | **Uma mesa-redonda é de pessoas.** O cartão da sessão está em `../docs/runbooks/simulacro-de-dr.md` §6, e a pergunta que ele faz primeiro já tem resposta incómoda: com o desenho de hoje (`push`), produção comprometida apaga backups — a alternativa *pull* depende da D1 | **o fundador** |
| 8 | *Post-mortem* sem culpa em ≤ 5 dias com acções datadas; resultado arquivado; próxima data trimestral fixada; falha de objectivo = incidente P2 | **vazio** | **O resultado do ensaio está arquivado** (`../docs/evidencia/KAM-085/`) e o modelo de *post-mortem* escrito, com a regra «código de saída 1 do `calcular` é incidente P2». **O *post-mortem* é do simulacro humano**, que não correu, e a data trimestral fixa-a quem é dono do exercício | **o fundador** |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Todos os Critérios de Aceitação satisfeitos e demonstráveis | **não satisfeito** | Dos oito: **0 satisfeitos**, **5 parciais** (1, 2, 3, 4, 6) e **3 vazios** (5, 7, 8) | os credores dos critérios 1 a 8 |
| 2 | Nenhum dado real; sem segredos nos registos do exercício | **satisfeito** | A base é sintética (`gen_random_bytes` e um *tenant* fictício); os segredos geraram-se por execução e passaram aos contentores por `-e NOME`, sem valor na linha de comandos; o varrimento dos valores contra todos os ficheiros de saída deu **0 ocorrências** antes de se arquivar o que quer que fosse; o ficheiro que os guardava apagou-se no `limpar` com os volumes; e o `scan_secrets` do *pre-commit* deu limpo nos ficheiros deste ramo | — |
| 3 | RTO e RPO medidos registados em `../docs/tecnica/evidencia/` e no painel de SLO (frescura do backup) | **parcial** | Registados em `../docs/evidencia/KAM-085.md`, ao lado dos anexos por ticket, e **não** em `../docs/tecnica/evidencia/`, de propósito: aquela pasta guarda factos sobre o mundo com estado de verificação, e um RTO de ensaio local, com o `repo1` num volume, lido lá passaria por RTO de produção. **O painel de SLO não tem a série:** a frescura do backup é o `backup_wal_idade_segundos`, que nenhum processo serve (KAM-079, critério 2) | **KAM-105** (o processo que serve a métrica), **o fundador** (se o número de ensaio local deve ir para `../docs/tecnica/evidencia/`) |
| 4 | RB-K08 actualizado; *post-mortem* publicado; decisão sobre réplica de espera registada com dono e data | **parcial** | **RB-K08 actualizado:** §4 com doze linhas, cada uma com o estado: cinco CONFIRMADO por inteiro (1, 2, 4, 6, 9), três em parte (5, 7, 8 — o que se mediu, e o resto como proposta ou por decidir), uma INDÍCIO (3), duas NÃO VERIFICADO (10, 11) e uma divergência entre superfícies (12). **Não:** o *post-mortem* (critério 8) e a decisão da réplica (critério 6) | **o fundador** |
| 5 | Documentação do orçamento de RTO corrigida com os valores medidos | **parcial** | **Verificou-se, e o restauro não se corrige:** 30 min orçados contra **26,48 min** de rede sobre os bytes **medidos** do repositório (−11,7%, dentro dos 20%). O *replay* medido (3 s) não corrige os 10 min — é o WAL de minutos atrás de um backup acabado de fazer, e não as até 24 h de um diferencial diário. O `process-max` ficou na omissão (1), como está em git, e o efeito de o subir — que o `../infra/backup/postgres-arquivo.conf` pede ao KAM-085 — **não se mediu**: com a rede a mandar no restauro, o termo de disco não decide nada até haver `repo1`. As rubricas humanas e de IaC não se mediram. Corrigir o §8.2 com números de um disco local era trocar uma estimativa por outra | **KAM-105** (o restauro pela rede real e o `process-max` contra ele), **o fundador** (o simulacro humano, que mede as outras rubricas) |

---

## KAM-187 — O compose de produção corre os consumidores do `worker-canal`

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 0 |
| Tipo | feature |
| Prioridade | P0 |
| Estimativa | L |
| Dependências | KAM-076, KAM-080, KAM-013, KAM-025 |
| Bloqueia | KAM-108, KAM-188, KAM-264 |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../services/worker-canal/Dockerfile`, `../services/worker-canal/src/`, `../infra/compose/docker-compose.prod.yml`, `../infra/compose/docker-compose.staging.yml`, `../infra/compose/docker-compose.dev.yml`, `../infra/compose/conjunto-reduzido.yaml`, `../infra/compose/prometheus/prometheus.yml`, `../ops/slo.md` (§2.1 e §2.2), `../docs/tecnica/09_Topologia_Operacao_Escala.md` (§4.2), ADR-009, `ADR-L004` |

### Contexto

**Em produção ninguém consome a `wa-inbound`.** O GWY põe cada *webhook* na fila,
e o processo que a consome existe, está testado — e não corre em compose nenhum.
Medido na `publico/main` em `e20e4953`:

```text
services/worker-canal/Dockerfile:70     CMD ["node", "services/worker-canal/src/server.ts"]
server.ts (30 linhas)                   serve /healthz e nada mais; /metrics da 404
                                        por teste do KAM-001
docker-compose.prod.yml:251-279         o servico worker-canal nao tem command:,
docker-compose.staging.yml:190          logo corre o CMD; o mesmo nos tres
docker-compose.dev.yml:185              ficheiros
git grep -n -E "entrada\.ts|agr_shim|publicador|consumidor\.ts" -- infra/
                                        3 linhas, todas comentarios de regras do
                                        Prometheus que dizem isto mesmo
```

Os quatro processos que fazem o trabalho estão em `services/worker-canal/src/`, e
cada um diz no cabeçalho que é um processo próprio por causa de como escala —
com réplicas, ou, no caso do publicador, com réplicas em espera:

| Processo | O que consome | `/metrics` | Ticket |
|---|---|---|---|
| `entrada.ts` | a `wa-inbound` → `inbound_events`, CHR, `agr-inbound` | 3013 | KAM-013 |
| `agr_shim.ts` | a `agr-inbound` → `POST /internal/turn` | 3025 (`AGR_SHIM_PORT`, «tem de coincidir com o compose») | KAM-025 |
| `publicador.ts` | o *outbox* → as partições | 3011 | KAM-005 |
| `consumidor.ts` | as partições → `events_consumed`, DLQ | 3012 | KAM-006 |

O `package.json` tem *script* para três deles e **não** para o `agr_shim.ts`.

**Duas superfícies afirmam o contrário.** O `infra/compose/conjunto-reduzido.yaml`
(`:78-85`) declara o `worker-canal` `presente` com a razão «Consumidor da fila de
entrada do canal (KAM-013)», e o `compose_prod lint` passa sobre isso, porque
confere o nome do serviço e não o que ele corre. E o cabeçalho do `publicador.ts` chama ao
`server.ts` «o consumidor da fila de entrada». Nenhuma das duas é verdade desde
que o KAM-013 separou o `entrada.ts`.

**Já está registado com credor sem número.** O critério 3 da verificação do
**KAM-082** (perda de mensagens) fica `parcial` por isto, e o credor escrito é
«o ticket que decidir qual processo do `worker-canal` o compose corre». O mesmo
credor está no `../ops/slo.md` (§2.1, limite 2, e §2.2, linha 3). O **KAM-076**
não o regista: a verificação dele conta os serviços pelo nome e mede o consumo em
repouso sem os cinco serviços nossos (DoD 4). **Não há ticket com este objecto** —
procurado no §4 por `worker-canal`, `consumidor` e `compose`: só o KAM-006 e o
KAM-076 casam, e nenhum dos dois é este.

**Porque é Fase 0 e P0, e bloqueia o KAM-108.** O critério **G0-1** do gate da
Fase 0 corre «num ambiente com a Meta real», e o **G0-5** pede o «Compose reduzido
a correr em *staging*». Com o `server.ts` como único processo, a mensagem do
telemóvel chega ao GWY, entra na `wa-inbound` e fica lá: o G0-1 não tem como
passar, e o G0-5 passava sobre uma pilha que não processa nada. **Bloqueia também
o KAM-188**, que repete o ensaio de carga no *host* P0 e precisa de uma pilha que
consuma a fila — um ensaio de carga sobre uma fila que ninguém lê mede o GWY e o
Valkey, e mais nada.

**As dependências.** O compose e as suas regras são do **KAM-076**; os alvos do
Prometheus são do **KAM-080**, que já escreveu a razão para não os pôr antes do
tempo: um alvo para um processo que o compose não levanta é um `up 0`
permanente. Dos quatro processos, declaram-se os
dois do caminho da mensagem: o **KAM-013** (`entrada.ts`) e o **KAM-025**
(`agr_shim.ts`). O publicador e o consumidor de eventos (KAM-005, KAM-006) fundiram
e ficam fora da coluna: são trabalho que este ticket monta e não ordem que tenha
de esperar.

### Objectivo

Pôr o `docker-compose.prod.yml` e o `docker-compose.staging.yml` a correr os
quatro processos do `worker-canal`, cada um com o seu comando, réplicas,
`healthcheck` e alvo de métricas, e deixar o `conjunto-reduzido.yaml` a dizer o
que o compose de facto corre.

### Critérios de Aceitação

- [x] 1. **Os quatro processos são serviços do compose de produção e do de
  *staging*, cada um com o seu `command:`**, com a mesma imagem do `worker-canal`.
  Medido por `docker compose config`, que lista cada serviço com o comando dele —
  e nas **duas direcções**: uma regra do `compose_prod` falha se um dos quatro
  faltar ou se o comando de algum for o `server.ts`, com caso de canário por
  processo. O `server.ts` fica, sai ou passa a ser a sonda de um deles, com a
  razão escrita no bloco.
- [ ] 2. **Uma mensagem posta na `wa-inbound` é consumida numa pilha levantada**, e
  não num `config`. Com os quatro `healthy`, um *job* sintético na `wa-inbound` dá
  uma linha em `inbound_events` e o desfecho `registado` no
  `inbound_events_total{desfecho}`; com o serviço do `entrada.ts` parado, o mesmo
  *job* fica na fila e o `inbound_queue_depth` sobe. O mesmo par para a
  `agr-inbound` e o `agr_shim.ts`, medido pelo `agr_shim_total{outcome}`.
- [x] 3. **As réplicas dizem como cada processo escala.** O `entrada.ts` e o
  `agr_shim.ts` escalam com réplicas; o `publicador.ts` escala **em espera** — só
  quem ganha o `pg_try_advisory_lock(7101)` publica —, e duas réplicas dele não
  publicam a dobrar (medido: com duas, o número de publicações é o de uma). O
  `consumidor.ts` continua a recusar arrancar com uma subscrição de `payment.*` sem
  `exige_ordem`.
- [x] 4. **A soma dos `mem_limit` continua dentro do orçamento.** Cada serviço novo
  entra no `conjunto-reduzido.yaml` como `presente`, com `memoria_mib`, rede e
  razão, e a soma continua ≤ 80% da RAM do *host* (critério 4 do KAM-076), medida
  pelo `compose_prod lint` e não de cabeça. **E há uma soma fixada:** o
  `tools/compose_prod/tests/test_lint.py:58-70` exige `soma == 24064` MiB,
  reconciliada com a proposta do KAM-076, e a razão do `worker-canal` diz que a
  linha «SO e proxies» fecha exacta. A memória dos serviços novos sai de uma
  linha nomeada do orçamento, ou o total sobe com a razão escrita, e o ensaio muda
  com essa razão — não se acerta o número para o ensaio passar. A razão actual do
  `worker-canal` («Consumidor da fila de entrada») é corrigida no mesmo PR.
- [ ] 5. **Cada processo que o compose levanta tem alvo no `prometheus.yml`, e só
  esses.** Numa pilha levantada, `up` vale 1 para os quatro, e nenhum alvo fica
  em `up 0` permanente por falta de processo. É isto que paga a metade (a)
  do critério 3 do KAM-082: o `inbound_events_total{desfecho}` passa a ser
  raspado. A metade (b) — a correlação por id — continua com o credor que tem.
- [x] 6. **Os serviços novos passam as regras de endurecimento sem dispensa nova:**
  FS só de leitura, não-root, `mem_limit`, `cpus`, `cap_drop: ALL`, `healthcheck`
  com `/healthz` e redes mínimas (`app` e `data`, e nenhuma saída para a Internet
  que o `infra/egress/` não declare). Medido pelo `compose_prod lint` e pelo
  `supply_chain runtime`.
- [x] 7. **O compose de desenvolvimento** (`docker-compose.dev.yml`, o do `make up`)
  corre os mesmos quatro, ou o bloco escreve porque não. A razão não pode ser «o
  `make smoke` não os conhece»: o `HEALTHZ_TARGETS` do `Makefile` é uma lista que
  se acrescenta, e os quatro servem `/healthz` com a carga útil do contrato.
- [x] 8. **O que dizia que nenhum processo consome a fila deixa de o dizer**,
  sítio a sítio e não por padrão: um `grep` apanha as linhas de versão e este
  bloco, que são história. Os sítios: o `../ops/slo.md` (§2.1, limite 2, e §2.2,
  linha 3), o `../docs/runbooks/orcamento-de-erro.md` (limite 3), os comentários
  de `infra/compose/prometheus/regras/kamba-slo.yml:35-41` e de
  `infra/compose/prometheus/regras/kamba.yml:117-120` (este nomeia o **KAM-005**,
  que fundiu), o cabeçalho do `publicador.ts`, o `services/worker-canal/src/app.ts`
  e a `description` do `services/worker-canal/package.json` (os dois dizem que o
  serviço é o consumidor da fila de entrada). A verificação lista cada um com o que
  passou a dizer.
- [x] 9. **O `worker-canal` entra no numerador do SLI operacional, ou fica escrito
  porque não.** O limite 2 do §2.1 do `../ops/slo.md`, de que este ticket passa a
  ser credor, é «o `worker-canal` não está no numerador»: a regra de
  `kamba-slo.yml` lê `up{job=~"gwy|agr"}`. Com os alvos do critério 5, a regra
  passa a incluir os processos do caminho da mensagem, com os casos do
  `promtool test rules` a prendê-lo — uma falha só do *worker* desce o SLI —, ou o
  bloco devolve a decisão, porque mudar a definição de um SLI passa pelo registo
  do `../ops/slo.md`.

### Detalhes Técnicos

- **Componentes:** `infra/compose/` (os três ficheiros e o `conjunto-reduzido.yaml`),
  `infra/compose/prometheus/prometheus.yml`, `tools/compose_prod` (a regra nova do
  critério 1) e `services/worker-canal/` (o *script* do `agr_shim.ts` e o
  cabeçalho do `publicador.ts`).
- **A imagem é uma só**, e o comando muda por serviço: não se escreve um
  `Dockerfile` por processo. O `release.lock` do KAM-078 continua a ter **uma**
  entrada para o `worker-canal`.
- **Os nomes dos serviços novos** são nomes de infraestrutura e não do dicionário;
  se algum entrar numa métrica como etiqueta, é o dicionário que manda primeiro.
- **As ligações à base:** o `entrada.ts` abre três papéis (`kamba_app`,
  `kamba_resolver`, `kamba_identity`), o `consumidor.ts` dois e o `agr_shim.ts`
  **nenhum**. As variáveis de cada um entram por `${...:?}`, como as outras, e
  nenhum segredo entra no compose.

### Testes Requeridos

O caso de canário do `compose_prod` por processo em falta e por comando errado
(critério 1). A pilha levantada com o *job* sintético nas duas filas, com o
controlo do serviço parado (critério 2). As duas réplicas do publicador (critério
3). O `compose_prod lint` e o `supply_chain runtime` sobre os três ficheiros
(critérios 4 e 6). O `up` de cada alvo numa pilha levantada (critério 5).

### Definition of Done

- [ ] Critérios de aceitação satisfeitos e demonstráveis, com as caixas abertas a
  nomear o credor.
- [x] Nenhum segredo no compose; nenhuma dispensa nova em `ci/`.
- [x] Consumo em repouso dos serviços novos medido e registado ao lado do do
  KAM-076.
- [x] `../ops/slo.md` e o critério 3 do KAM-082 actualizados, com linha de versão.
- [x] Secção «Verificação dos Critérios de Aceitação» no bloco, com a medição de
  cada caixa e a ponta onde foi medida.

### Handoff para Claude Code

```text
És o executor do ticket KAM-187 da KAMBÁ.
Le specs/EPIC-08_Topologia_Operacao.md (blocos KAM-187, KAM-076, KAM-080 e
KAM-082), services/worker-canal/Dockerfile, os cabecalhos dos cinco ficheiros de
services/worker-canal/src/, infra/compose/docker-compose.prod.yml,
infra/compose/conjunto-reduzido.yaml, infra/compose/prometheus/prometheus.yml e
ops/slo.md.
Objectivo: o compose de producao e o de staging correm os quatro processos do
worker-canal, cada um com comando, replicas, healthcheck e alvo de metricas.
- Uma imagem so; o comando muda por servico.
- Mede numa pilha levantada, nao com docker compose config: um job sintetico em
  cada fila, e o controlo com o servico parado.
- O publicador escala em espera (lock 7101): duas replicas nao publicam a dobrar.
- Nao acrescentes alvo para processo que o compose nao corre.
Nao expandas escopo: ligar a porta grafos do AGR e o KAM-186. PR com o template da §7.
```

### Verificação dos Critérios de Aceitação

Catorze caixas — 9 critérios e 5 linhas de DoD —, **onze marcadas** e **três
vazias** (os critérios 2 e 5, e a linha 1 do DoD, que depende deles), cada uma com
a razão e o credor. Medido no ramo `feature/KAM-187-consumidores` sobre a base `6583930f`;
a pilha levantada correu de 14:12 a 14:24 UTC de 2026-11-09, com as imagens
construídas da árvore deste PR e os sete veredictos do ensaio a verdadeiro. Os comandos, as saídas e as tabelas completas estão em
[`../docs/evidencia/KAM-187.md`](../docs/evidencia/KAM-187.md), e o ensaio em
`../db/ensaio_consumidores.py`.

> **O `server.ts` sai dos três composes, e a razão é o defeito.** Uma sonda que não
> consome nada é um contentor verde sobre uma fila parada — o que o `worker-canal`
> era até aqui. Os quatro processos servem cada um o seu `/healthz`, pelo que a
> sonda não faz falta a nenhum. O ficheiro fica, como o `CMD` por omissão da imagem
> (e com os testes do KAM-001), e a regra `consumidor-com-server-ts` recusa um
> serviço desta imagem que o corra — por extenso ou por não ter `command:`.

> **Três achados que o bloco não pedia, e que a pilha levantada mediu.** (1) **Em
> `prod` o `entrada.ts` não arranca**: o `Identidade.arrancar` do KAM-008 recusa o
> provedor de chaves de ambiente com `KAMBA_ENV=prod`, e não há provedor de cofre —
> é a contradição do `../docs/identidade.md` §8, linha 2, devolvida ao fundador e
> sem ticket. Em `staging` também não arrancava, por outra razão, e essa
> corrigiu-se aqui: o processo pedia um provedor de `dev` para qualquer valor que
> não fosse `prod`, e o KAM-008 recusa a diferença (`ambienteDasChaves`, com teste).
> (2) **O AGR de `staging`/`prod` não fica saudável**: o compose não lhe passa
> `KAMBA_ENV`, a credencial interna nem as variáveis da base do *checkpointer*, e
> com elas o registo acaba em `ModuleNotFoundError`. (3) **O GWY não arranca em
> compose nenhum**: nenhum lhe passa `KAMBA_QUEUE_URL` nem `KAMBA_AMBIENTE`, que o
> `server.ts` dele exige. Os dois últimos ficam fora do escopo e vão no relatório.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Os quatro processos como serviços de produção e de *staging*, com `command:` e a mesma imagem; regra do `compose_prod` nos dois sentidos, com canário por processo | **satisfeito** | **Os serviços:** `worker-canal-entrada`, `-agr-shim`, `-publicador` e `-consumidor` nos dois ficheiros, todos com `dockerfile: services/worker-canal/Dockerfile` e o seu `command:`; o `docker compose config` da pilha de *staging* lista cada um com o comando dele (anexo §1.1). **A regra** é a `r_consumidores` (`../tools/compose_prod/lint.py`), sobre produção **e** *staging*: `consumidor-em-falta` quando nenhum serviço desta imagem corre um dos quatro sem perfil, e `consumidor-com-server-ts` quando um serviço desta imagem corre o `server.ts` ou não tem `command:`. **E a ligação, e não só o comando** — a revisão adversarial mostrou doze mutações que deixavam a fila sem consumidor e passavam a primeira versão: `consumidor-mal-ligado` (um `entrypoint:`, a variável da porta diferente da sonda, uma variável que o processo exige no arranque em falta, fora de `app` ou `data`, um `KAMBA_ENV` de outro ambiente, mais de uma réplica do consumidor, réplicas diferentes entre produção e *staging*; `scale: 0` conta como não correr) e `consumidor-sem-alvo` (o `job` do processo no `prometheus.yml` sem o nome do serviço e a porta). **O canário** tem dezoito casos novos: por processo, «passa a correr outro dos quatro» e «passa a correr o `server.ts`»; o `command:` apagado em *staging*; o consumidor atrás de um perfil e com `scale: 0`; e oito da ligação. `compose_prod canario`: **63 de 63** a morder, 14 de 14 regras; a suite do `compose_prod`: 36 testes OK. O `server.ts`: sai, com a razão na nota acima | — |
| 2 | Uma mensagem consumida numa pilha levantada; o controlo com o serviço parado; o mesmo par para a `agr-inbound` e o `agr_shim_total{outcome}` | **parcial** | **A metade do `entrada.ts` cumpre-se**, com os quatro `healthy`: um *job* na `wa-inbound` deu `inbound_events` 0 → **1** e `inbound_events_total{desfecho="registado"}` 0 → **1**; com o serviço parado, o mesmo *job* ficou na fila (`LLEN bull:wa-inbound:wait` 0 → **1** em 15 s, `inbound_events` parado em 1) e drenou ao voltar (anexo §1.2). **Duas coisas não são à letra.** A subida mediu-se com `LLEN` e não com o `inbound_queue_depth`, que é um *gauge* do **GWY** — e o GWY não arranca em compose nenhum (achado 3). E **a metade do `agr_shim.ts` não se cumpre**: o *shim* consome (a fila esvazia, e com ele parado enche 0 → 1), mas o AGR não responde e o `agr_shim_total{outcome}` ficou em **0, sem nenhum `outcome`** — só o `agr_shim_failed_total` subiu (4). O predicado é o desfecho do AGR, e não há | **KAM-186** (o AGR saudável nos composes); o `inbound_queue_depth` fica para o ticket que der ao GWY as variáveis de arranque, que **não existe** e está no relatório |
| 3 | As réplicas dizem como cada processo escala; o publicador em espera não publica a dobrar; o consumidor recusa `payment.*` sem `exige_ordem` | **satisfeito** | `entrada` e `agr-shim` com `replicas: 2`; o publicador com **2 em espera** e o consumidor com **1** — a ordem por agregado assenta em concorrência 1 por fila de partição (`../docs/eventos.md` §4), e uma segunda réplica punha dois *workers* na mesma partição. **Medido com duas réplicas do publicador:** **uma** sessão com o lock 7101 em `pg_locks`; 20 eventos emitidos → `evt_publish_total{desfecho="entregue"}` **0 numa réplica e 20 na outra**, 20 somados e não 40; 20 *jobs* e 20 em `events_consumed` (anexo §1.3). O oráculo é a soma das publicações e não os *jobs*: o publicador usa o id do envelope como `jobId` e o BullMQ absorve um duplicado, pelo que contar *jobs* não podia falhar — a revisão adversarial mediu-o, e o ensaio mudou. A recusa do consumidor é código que este ticket não toca; a prova continua a ser `../services/worker-canal/tests/consumidor.test.ts` («recusa, e nomeia a subscrição culpada») | — |
| 4 | A soma dos `mem_limit` dentro do orçamento; cada serviço novo no manifesto; a soma fixada muda com a razão; a razão do `worker-canal` corrigida | **satisfeito** | Os quatro entram `presente` em `../infra/compose/conjunto-reduzido.yaml`, com `memoria_mib`, `replicas`, rede e razão; o `worker-canal` **sai** (e com ele a razão «Consumidor da fila de entrada»). **A memória não sai de nenhuma linha do bloco**: o doc 09 §4.2 não tem linha para o *worker* (o KAM-084 §6.2 chama-lhe «linha em falta»), e os 256 MiB que o `server.ts` tirava da linha «SO e proxies» eram de um processo que não consumia nada. Os quatro somam **1 344 MiB** (2×256 + 2×192 + 2×128 + 192); o total do manifesto passa de **24 064 para 25 152 MiB** (76,8% de 32 GiB, abaixo dos 80%), e a reserva real dos presentes de 20 992 para **22 080**. O `test_lint.py` mudou com a conta escrita — `24064 − 256 + 1344` — e não com o número solto. `compose_prod lint`: **0 achados**. Os 256 MiB do `entrada.ts` são a recomendação do KAM-084 (máximo medido 200,6 MiB); os outros três são *proposta* | — |
| 5 | Um alvo no `prometheus.yml` por processo que o compose levanta, e só esses; `up` = 1 numa pilha levantada | **parcial** | Quatro `job` novos — `entrada`, `agr_shim`, `publicador`, `consumidor` — por `dns_sd_configs` (três correm com duas réplicas). Na pilha de *staging*: **`up` = 1 nas sete séries** dos quatro (anexo §1.4). O `inbound_events_total{desfecho}` passa a ser raspado, que é a metade (a) do critério 3 do KAM-082. A regra `consumidor-sem-alvo` prende cada `job` ao nome do serviço e à porta. **Porque não se marca:** o critério diz que «nenhum alvo fica em `up 0` permanente», e num compose de **produção** o `entrada.ts` reinicia em ciclo (achado 1) — o alvo `entrada` ficava a 0 para sempre, o `alvo_em_baixo` disparava e o SLI-1 contava o caminho como mau. À letra, a medição em *staging* não chega para uma propriedade de produção | **O fundador** (o arranque do `entrada.ts` em `prod`: `../docs/identidade.md` §8, linha 2) |
| 6 | Endurecimento sem dispensa nova; redes mínimas; nenhuma saída que o `infra/egress/` não declare | **satisfeito** | Os quatro herdam o `x-node` (FS só de leitura, `user: node`, `cap_drop: ALL`, `no-new-privileges`), com `mem_limit`, `cpus` e `healthcheck` a `/healthz`; redes **`app` e `data`**; **sem** `*saida` — o `services/worker-canal/egress.yaml` tem `destinos: []` e as duas redes são `internal: true`. Cada serviço tem a sua lista de saídas vazia em `../infra/egress/worker-canal-{entrada,agr-shim,publicador,consumidor}.yaml` — o `supply_chain egress` pede uma por serviço de compose cujo nome não é uma pasta de `services/`, e a primeira versão deste PR deixava o *gate* 11 vermelho com quatro `egress-em-falta` (apanhado pela revisão). `compose_prod lint`: 0 achados; `supply_chain check`: conforme em todos os passos menos o `cosign-sem-binario`, que é desta máquina (o binário não está instalado) e não do ramo. **Nenhuma dispensa:** a única linha nova em `ci/` é a declaração do lançador do ensaio em `ci/supply-chain/imagens.yaml` (`sem_imagem`, a forma do `infra/chatwoot/spike.py`) | — |
| 7 | O compose de desenvolvimento corre os mesmos quatro, ou o bloco escreve porque não | **satisfeito** | Os quatro estão no `docker-compose.dev.yml` com o mesmo `command:`; o `agr_shim.ts` corre sempre (é o do `make smoke`: `HEALTHZ_TARGETS` passou a `worker-canal=3025`), e os outros três ficam atrás de `--profile consumidores`. **Porque não correm sempre:** o compose de desenvolvimento **não corre migrações**, e os três abrem a base no arranque — a guarda do ADR-011 contra `channels`, a leitura de `evt_subscricoes` —, pelo que numa base vazia saem com erro e o `make up --wait` não ficava verde. Não é o `make smoke`. `docker compose config --services`: sem perfil, só o *shim*; com perfil, os quatro (anexo §3) | — |
| 8 | O que dizia que nenhum processo consome a fila deixa de o dizer, sítio a sítio | **satisfeito** | `../ops/slo.md` §2.1 limite 2 (reescrito: o *worker* entra pelos dois processos do caminho da mensagem) e §2.2 linha 3 (uma falta de duas); `../docs/runbooks/orcamento-de-erro.md` limite 3 (e o 1, que dizia «GWY e AGR»); `kamba-slo.yml` (o comentário passa a dizer que o *worker* está no numerador desde o KAM-187); `kamba.yml` (a nota que nomeava o KAM-005 diz que o publicador corre e é raspado, e que a série dele não responde àquela linha); o cabeçalho do `publicador.ts` (o consumidor da fila é o `entrada.ts`); o `app.ts` («a sonda do `server.ts`, e mais nada»); a `description` do `package.json`, que ganhou também o *script* `agr_shim`. **E os que a lista não nomeava**, quase todos apanhados pela revisão: o `../docs/eventos.md` §6 (versão 1.5: o `server.ts`, e «não há quem recolha estas métricas»); a razão do `conjunto-reduzido.yaml` (critério 4); a nota do `../ops/metricas/catalogo.yaml` e o painel `../ops/paineis/caminho-de-venda.json`, que diziam que o publicador não estava em compose nenhum; e os «24 064 MiB exactos» do `../infra/backup/README.md`, do `../infra/backup/pgbackrest.conf` e do comentário do `alertmanager` no compose. **Fica como está**, por ser o contrato de outro bloco escrito antes deste: a frase do KAM-186 no `EPIC-03` que diz que o `agr_shim.ts` não corre em compose nenhum e nomeia o KAM-187 como quem o resolve | — |
| 9 | O `worker-canal` no numerador do SLI operacional, com `promtool` a prendê-lo, ou a decisão devolvida | **satisfeito** | `slo_caminho_de_venda_bom` passa a `min(up{job=~"gwy\|agr\|entrada\|agr_shim"})`: os dois processos do caminho da mensagem. O publicador e o consumidor **ficam de fora**, por serem o barramento de eventos. **E um `job` do numerador que nunca foi descoberto conta como mau** — o `min()` ignora séries que não existem, e um processo em ciclo de reinício pode sair do DNS do compose (apanhado pela revisão): a regra multiplica pela contagem de `job` distintos `== bool 4`. Quatro casos novos em `kamba_slo_burn_test.yml`: só o `entrada` em baixo → mau; só o `agr_shim` em baixo → mau; o `entrada` sem série nenhuma → mau; publicador e consumidor em baixo → bom. Os casos antigos ganharam as séries dos dois `job` novos a 1, que é o que lhes mantém o significado. `promtool test rules` aos cinco ficheiros: SUCCESS; tirar a guarda, o `entrada` ou o `agr_shim` do *regex*, ou juntar o publicador, deixa-o vermelho. A mudança de definição passou pelo registo: `../ops/slo.md` **versão 1.2**. O domínio do `job` no `../ops/metricas/catalogo.yaml` ganhou os quatro valores (`obs_lint`: 0 achados) | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos e demonstráveis, com as caixas abertas a nomear o credor | **não satisfeito** | Sete de nove satisfeitos; o **2** e o **5** ficam parciais, com o credor nomeado | **KAM-186** (critério 2), **o fundador** (critério 5) |
| 2 | Nenhum segredo no compose; nenhuma dispensa nova em `ci/` | **satisfeito** | Todo o segredo entra por `${...:?}` (prod e *staging*) ou `${...:-}` (dev, com a razão escrita); o `scan_secrets` do *pre-commit* deu limpo nos 27 ficheiros; `git diff 6583930f -- ci/` vazio. O ensaio gera as senhas por execução e não as imprime | — |
| 3 | Consumo em repouso dos serviços novos medido e registado ao lado do do KAM-076 | **satisfeito** | Em `../docs/evidencia/KAM-187.md` §1.5, na mesma pasta do `KAM-076.md`: **43,7 a 51,6 MiB** por contentor (*working set* do cgroup), nas sete réplicas | — |
| 4 | `../ops/slo.md` e o critério 3 do KAM-082 actualizados, com linha de versão | **satisfeito** | `../ops/slo.md` versão **1.2**; a linha 3 da verificação do KAM-082 diz que a metade (a) está paga, e o KAM-110 fica credor da (b); este epic ganha a linha 1.14 | — |
| 5 | Secção de verificação no bloco, com a medição de cada caixa e a ponta | **satisfeito** | Esta secção; a ponta é `feature/KAM-187-consumidores` sobre `6583930f` | — |

---

## KAM-188 — O teste de carga repete-se no *host* P0

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | chore |
| Prioridade | P1 |
| Estimativa | M |
| Dependências | KAM-084, KAM-077, KAM-186, KAM-187 |
| Bloqueia | — |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `KAM-084` neste epic (critérios 2 e 8, Detalhes Técnicos, DoD 4), `KAM-077` neste epic, `../docs/tecnica/09_Topologia_Operacao_Escala.md` (§1.4, §4.2, §14), `../infra/compose/docker-compose.prod.yml`, `../ops/paineis/` |

### Contexto

**O KAM-084 pede um *host* que ainda não existe.** O bloco dele, na `publico/main`
em `e20e4953`, fixa o predicado e o sítio:

```text
criterio 2       S1 (pico do Piloto) e S2 (x10): memoria <= 65% (<= 20,8 GB em
                 32 GB) e CPU <= 60%; ack do webhook < 500 ms em >= 99,9%;
                 idade da fila < 2 min; 0 mensagens perdidas por reconciliacao
                 de ids. Se S2 falhar, regista-se o limite como fronteira do
                 perfil P0
Detalhes         «Corre no host de producao antes do go-live ou num clone
                 8 vCPU/32 GB criado por IaC; nunca com dados reais.»
DoD 4            «Metricas do ensaio disponiveis nos paineis de KAM-080»
```

O *host* de produção é o **KAM-077**, que depende da decisão **D1** (alojamento,
`ext:KAM-105`) e não tem *merge* na `main` — medido:
`git log --oneline refs/remotes/publico/main | grep -c "KAM-077"` dá **0**.

**A entrega do KAM-084 mediu numa estação de trabalho, e por isso deixa caixas por
fechar.** O ramo dele está empurrado e por fundir (`feature/KAM-084-teste-de-carga`,
`bfa96cd8`), e a secção de verificação que traz diz-o à cabeça: «8 vCPU e **7,6 GiB**
na VM do Docker Desktop, e não 8 vCPU / 32 GB», e o AGR sem turnos, porque o
`__main__.py` passa `grafos=sem_grafos`. Lido nesse ramo, e não na `main`: **as
caixas podem mudar até ele fundir**, e o critério 6 lê-as de lá quando fundir. O que
o ramo diz hoje:

| Caixa do KAM-084 | Credor que o ramo escreve |
|---|---|
| Critério 2 (S1 e S2: memória, CPU, ack, idade da fila) | a corrida 3 do próprio KAM-084 e «o ticket que repete o teste de carga no *host* P0» |
| DoD 4 (os painéis) | «o ticket que repete o teste de carga no *host* P0» |
| Critérios 1 e 3 (o relatório por serviço; a rampa) | esse e «o ticket que liga a porta `grafos` do processo do AGR» |
| Critérios 5 e 7 (degradação; *flood*) | «o ticket que liga a porta `grafos` do processo do AGR» |

**O primeiro credor é este ticket. O segundo é o KAM-186 para a ligação, e este
ticket para a medição:** o KAM-186 não tem critério de carga, e um cenário de
degradação ou de *flood* só se mede com uma pilha que sirva turnos e com a carga a
correr. Logo este ticket repete também os cenários que dependem de turnos, e não só
os que dependem do *host*.

**Porque depende do KAM-186 e do KAM-187, e não só do KAM-084 e do KAM-077.**
Um ensaio de carga sobre a pilha de produção mede o que essa pilha faz. Hoje o
compose não consome a `wa-inbound` (**KAM-187**) e o AGR responde 503 a todo o
turno que chega ao grafo (**KAM-186**): o S1 e o S2 mediam o GWY e o Valkey a
encher uma fila que ninguém lê, com o AGR parado — e a memória «≤ 65%» passava
pela razão errada. O próprio KAM-084 o previu no *handoff*: «se um serviço
necessário (GWY, AGR, Vendedor) não existir, pára e di-lo».

**Porque M, e porque Fase 1 e P1.** Os *scripts*, a recolha de *working set* e o
relatório são do KAM-084, e aqui correm noutro *host*; mas há um clone a criar por
IaC, se o *host* do KAM-077 ainda não existir, e três cenários que o KAM-084 não
chegou a correr (degradação, *flood* e a parte da rampa que satura o AGR). A fase e
a prioridade são as do KAM-084, de que este é a continuação: o dimensionamento não
bloqueia o *gate* da Fase 0, e é necessário ao Piloto.

### Objectivo

Repetir no *host* P0, com uma pilha que consuma a fila e sirva turnos, os cenários
do KAM-084 que dependem do *host* ou dos turnos, e fechar com essa medição as
caixas que o KAM-084 deixou abertas por não ter nenhum dos dois.

### Critérios de Aceitação

- [ ] 1. **O *host* é o P0, e está medido.** O ensaio corre no *host* do KAM-077 ou
  num clone de 8 vCPU e 32 GB nominais criado pela IaC do KAM-075, nunca numa
  estação de trabalho; o relatório regista vCPU, RAM total e a RAM que o Docker vê,
  com a saída de `nproc`, `free -g` e `docker info`. As percentagens do critério 3
  calculam-se sobre a RAM que o Docker vê, e essa base fica escrita ao lado de cada
  uma — um *host* de 32 GB nominais mostra sempre um pouco menos, e isso não o
  reprova; uma VM com uma fracção dele, como os 7,6 GiB do KAM-084, reprova.
- [ ] 2. **A pilha serve antes de ser medida, e com texto.** Antes do S1, o
  relatório mostra uma mensagem sintética com texto do cliente a entrar na
  `wa-inbound`, a ser consumida (KAM-187) e a produzir uma resposta do grafo
  (KAM-186) — não basta um 200 `executado` com a janela vazia. Sem esta linha, o
  ensaio não corre: uma pilha que não processa mensagens dá memória baixa pela razão
  errada.
- [ ] 3. **S1 e S2 à letra do critério 2 do KAM-084**, com os *scripts* dele sem
  alteração ou com o *diff* justificado no relatório: memória ≤ 65% e CPU ≤ 60%,
  ack do *webhook* < 500 ms em ≥ 99,9%, idade da fila < 2 min e 0 mensagens perdidas
  por reconciliação de ids, com o *working set* na definição do doc 09 §1.4. Se o
  S2 falhar, regista-se o limite como fronteira do perfil P0 e a caixa fecha com
  esse limite — que é o que o critério manda, e não um vermelho.
- [ ] 4. **Os cenários que precisam de turnos correm**, à letra dos critérios do
  KAM-084: a degradação (LiteLLM a 20 s e 5xx activa N1/N2, resposta em ≤ 10 s,
  recuperação automática), o *flood* (um contacto a 100 msg/min, sem afectar os
  outros *tenants*, com o comportamento que o critério 11 do KAM-186 deixar), e a
  rampa até ao primeiro recurso saturado de entre AGR, PostgreSQL, Chatwoot, BullMQ
  e LiteLLM, com o «~50 conversas por processo AGR» medido ou NÃO VERIFICADO com o
  motivo. O relatório por serviço (critério 1 do KAM-084) ganha as linhas que
  ficaram «não medido» por falta de turnos.
- [ ] 5. **As métricas do ensaio estão nos painéis do KAM-080** (DoD 4 do KAM-084),
  medido por consulta ao Prometheus da pilha sobre a janela do ensaio: as
  consultas dos painéis devolvem séries não vazias nessa janela. Uma captura de
  ecrã não é a prova.
- [ ] 6. **As caixas do KAM-084 fecham com esta evidência, ou ficam com a razão.**
  O relatório ganha as colunas do *host* P0 ao lado das da estação de trabalho, e
  cada caixa que a secção de verificação do KAM-084, **tal como fundir**, der a «o
  ticket que repete o teste de carga no *host* P0» ou à medição de turnos passa a
  marcada no bloco do KAM-084 ou fica aberta com a razão. Nenhuma caixa se marca com
  um número medido na estação.
- [ ] 7. **O custo do *host* temporário e do ensaio fica registado** (critério 8 do
  KAM-084), se o *host* for um clone.

### Detalhes Técnicos

- **Componentes:** o *host* (KAM-077 ou clone por IaC do KAM-075), o compose de
  produção com os consumidores (KAM-187), o AGR a servir turnos (KAM-186), a
  monitorização (KAM-080) e os *scripts* do KAM-084.
- **Só dados sintéticos**, como no KAM-084: `prod` continua em
  `kamba_data_class=synthetic` até ao *gate* de *go-live*.
- **A rajada e os limites da Meta não se repetem por omissão:** o ramo do KAM-084
  marca-os, e o denominador deles não depende do *host* nem dos turnos. Repetem-se
  se o relatório mostrar que dependem, e diz-se porquê.

### Testes Requeridos

Os cenários S1 e S2 com os *scripts* versionados do KAM-084 e reconciliação de ids;
a consulta aos painéis sobre a janela do ensaio; e a verificação de que a memória
medida é *working set* e não reservada.

### Definition of Done

- [ ] Critérios de aceitação satisfeitos e demonstráveis, com as caixas abertas a
  nomear o credor.
- [ ] Nenhum dado real usado; sem segredos em *scripts* nem no relatório.
- [ ] As caixas do KAM-084 que este ticket fecha estão marcadas no bloco dele, com
  linha de versão no epic.
- [ ] Secção «Verificação dos Critérios de Aceitação» no bloco, com a medição de
  cada caixa e o *host* onde foi medida.

### Handoff para Claude Code

```text
És o executor do ticket KAM-188 da KAMBÁ.
Le specs/EPIC-08_Topologia_Operacao.md (blocos KAM-188, KAM-084 e KAM-077), o
relatorio e os scripts que o KAM-084 entregou, e docs/tecnica/09_Topologia_Operacao_Escala.md (§1.4, §4.2).
Objectivo: repetir S1 e S2 no host P0 e fechar as caixas do KAM-084 que ficaram
abertas por falta de host.
- Se o host do KAM-077 nao existir e nao houver clone de 8 vCPU e 32 GB, para e di-lo.
- Antes de medir, prova que a pilha serve turnos e consome a wa-inbound.
- Nunca marques uma caixa com um numero medido na estacao de trabalho.
- So dados sinteticos.
Nao expandas escopo: ajustar limites no compose e um PR de seguimento. PR com o template da §7.
```

---

## KAM-242 — O compose de produção sem *swap*: o `memswap_limit` igual ao `mem_limit` em todos os serviços, exigido pelo `compose_prod`, e o *swap* do *host* registado

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | chore |
| Prioridade | P1 |
| Estimativa | S |
| Dependências | KAM-076, KAM-238 |
| Bloqueia | — |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `EPIC-08_Topologia_Operacao.md` (bloco KAM-076, critério 4), `EPIC-11_Modulos_Entrada.md` (bloco KAM-238, decisão do fundador de 2026-11-22), `../docs/evidencia/KAM-238.md` §3, `../infra/compose/docker-compose.prod.yml`, `../tools/compose_prod/lint.py` |

### Contexto

Credor do KAM-238, aberto no PR dele por decisão do fundador de 2026-11-22. A medição do KAM-238 mostrou que um `mem_limit` sem `memswap_limit` deixa o contentor usar **outro tanto de *swap***: sob `mem_limit: 54m`, o consumidor `dono` «sobreviveu» com 19 MiB em *swap* e o `memory.peak` colado ao limite (`../docs/evidencia/KAM-238.md` §3). O *compose* de `prod` não fixa `memswap_limit` em serviço nenhum, e se o *host* de produção tem *swap* é **NÃO VERIFICADO**: não há menção a *swap* em `../infra/` nem no `../docs/tecnica/09_Topologia_Operacao_Escala.md`. Se tiver, a soma do critério 4 do KAM-076 mede só metade do que os processos podem ocupar, e um limite «medido» pode estar a contar com *swap* que ninguém declarou.

### Objectivo

Que cada `mem_limit` do *compose* de `prod` seja um tecto real de memória, sem *swap* por omissão, e que o estado do *swap* do *host* fique escrito.

### Critérios de Aceitação

- [x] Cada serviço do `../infra/compose/docker-compose.prod.yml` com `mem_limit` tem `memswap_limit` igual a ele.
- [x] O `tools/compose_prod` recusa um serviço com `mem_limit` sem `memswap_limit` igual, com uma regra nova e um caso de canário que a faz morder.
- [x] O estado do *swap* do *host* de produção (tem ou não tem, e com que política) fica registado com o seu estado de verificação; enquanto não houver *host*, a linha diz **NÃO VERIFICADO** e o que o mede.

### Detalhes Técnicos

- O `memswap_limit` é a memória **mais** o *swap*: igual ao `mem_limit` quer dizer zero de *swap*. O `docker compose` honra-o fora de *swarm*, como o `mem_limit`.
- Um processo que hoje caiba no limite só com *swap* passa a ter OOM: antes de fixar, confirma que nenhum limite do manifesto assenta numa medição feita com *swap* (o KAM-225 mediu com `--memory-swap` igual ao limite; o KAM-084 e o KAM-187 mediram o *working set*).
- Mexer na regra do `compose_prod` não muda o tecto nem a soma: é uma condição a mais sobre cada serviço.

### Testes Requeridos

- Unidade: a regra nova do `tools/compose_prod`, com um caso de canário.
- Integração: a suite do `tools/compose_prod` sobre a árvore real.

### Definition of Done

- [x] Critérios de Aceitação satisfeitos; o §3 do `../docs/evidencia/KAM-238.md` aponta para o resultado.
- [ ] Nenhum segredo no *compose*; `make up && make smoke` verde.

### Handoff para Claude Code

```text
És o executor do ticket KAM-242 da KAMBÁ (o compose de produção sem swap).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-076 e KAM-242) e docs/evidencia/KAM-238.md §3.
Objectivo: memswap_limit igual ao mem_limit em todos os serviços de prod, exigido pelo compose_prod, e o swap do host registado.
Regras: não mexer no tecto nem nos limites; uma regra nova com canário; o swap do host fica NÃO VERIFICADO até se medir.
```

### Verificação dos Critérios de Aceitação

Cinco caixas — 3 critérios e 2 linhas de DoD —, **quatro marcadas** e **uma vazia** (a linha 2 do DoD,
pelo `make smoke`, que não correu). Medido no ramo `feature/KAM-242-sem-swap` sobre a base `4e9909b9`, a
2026-11-23. Os comandos, a medição e o que fica por medir estão em
[`../docs/evidencia/KAM-242.md`](../docs/evidencia/KAM-242.md).

> **Nenhum limite medido assentava em *swap*.** O KAM-084 já aplicava os limites com `--memory-swap`
> igual a eles (`db/tests_dimensionamento/test_cenarios.py`), e o KAM-225 também; o resto é estimativa ou
> proposta. O «200,6 MiB» que o manifesto dá ao `worker-canal-entrada` é de uma corrida do KAM-084 **sem**
> limites, numa versão do anexo que a corrida 5 substituiu (dívida 216).

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Cada serviço de `prod` com `mem_limit` tem `memswap_limit` igual | **satisfeito** | Os **24** serviços, com o `memswap_limit` na linha a seguir ao `mem_limit` e o mesmo valor; `python -m compose_prod --root .. lint` → 24 serviços, **0 achados**; `test_todos_os_servicos_de_prod_tem_memswap_igual_ao_limite` lê-os um a um sem passar pela regra. Medido nesta máquina que o `docker compose` o honra: `memory.swap.max` a **0** com ele, e igual ao limite sem ele (anexo §2). Nenhum limite assentava numa medição com *swap* (anexo §3 e a nota acima) | — |
| 2 | O `compose_prod` recusa um serviço com `mem_limit` sem `memswap_limit` igual, com regra nova e canário | **satisfeito** | A regra **`memoria-com-swap`** (`../tools/compose_prod/lint.py`, `_swap`, chamada pelo `r_endurecimento`), que compara o valor lido (`1g` = `1024m`; `-1` e `0` recusados, os dois medidos no anexo §2). Três casos de canário — `swap-em-falta`, `swap-maior-que-o-limite`, `swap-ilimitado` — e a entrada em `MINIMO_POR_REGRA`; os quatro casos que trocavam o texto do `mem_limit` passaram a trocar os dois. `test_o_mesmo_valor_noutra_unidade_nao_e_achado` e `test_zero_nao_e_igual_ao_limite` | — |
| 3 | O *swap* do *host* registado, com estado e o que o mede | **satisfeito** | **NÃO VERIFICADO** — não há *host* (D1). Três linhas no anexo §4 (tem *swap* e quanto; a política; o *kernel* honra o limite por contentor), cada uma com o comando que a responde, e uma linha nos «Riscos do Epic e itens NÃO VERIFICADOS» deste epic | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos; o §3 do anexo do KAM-238 aponta para o resultado | **satisfeito** | Os três acima; o `../docs/evidencia/KAM-238.md` §3 ganha o parágrafo «Resolvido pelo KAM-242» (versão 1.1) | — |
| 2 | Nenhum segredo no *compose*; `make up && make smoke` verde | **parcial** | O diff do *compose* são 24 linhas `memswap_limit` e um comentário, sem segredo nenhum. O `make smoke` **não correu**: levanta o `docker-compose.dev.yml`, que este ticket não toca, e nesta máquina não há `make` | nenhum ticket: a caixa fica vazia até o `make smoke` correr |


---

## KAM-249 — A fila sem credencial na rede `data`: o Valkey com autenticação, e o S3 do `seaweedfs` medido

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | fix |
| Prioridade | P1 |
| Estimativa | M |
| Dependências | KAM-076, KAM-247 |
| Bloqueia | KAM-257 |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `EPIC-03_Agent_Runtime_Verticais.md` (bloco KAM-247, decisões do fundador de 2026-11-23), `../docs/evidencia/KAM-247.md` §5, `../infra/compose/docker-compose.prod.yml` (`queue`, `seaweedfs`), `../docs/dividas-documentais.md` (linha 95) |

### Contexto

Credor do KAM-247, aberto no PR dele por decisão do fundador de 2026-11-23. A A1 do KAM-247 pôs o
`litellm` na rede `data`, e a leitura do compose de `prod` mostrou o que isso alcança
(`../docs/evidencia/KAM-247.md` §5): a **`queue` não pede credencial nenhuma** — o comando não tem
`requirepass` nem ACL, e o `KAMBA_QUEUE_URL` dos serviços não leva credencial —, pelo que qualquer
membro de `data` lê e injecta trabalhos BullMQ, a entrada e a saída de WhatsApp incluídas. O risco já
existia para os quinze serviços de aplicação que estão em `data`; o proxy de LLM, que o E4 chama o
componente de maior superfície de ataque, herda-o. E o S3 do `seaweedfs` (perfil `sto-proprio`) arranca
sem `-s3.config`: que aceite pedidos anónimos é **PLAUSÍVEL** e não está medido.

Fora deste ticket, por decisão do fundador: o `CONNECT` do PUBLIC às bases `postgres`
e `kamba_chatwoot`, que fica na dívida 95.

### Objectivo

Que a fila da rede `data` só aceite quem apresenta credencial, e que se saiba, medido, se o S3 do
`seaweedfs` aceita pedidos anónimos.

### Critérios de Aceitação

- [x] A `queue` de `prod` e de `staging` exige credencial: um cliente sem ela recebe `NOAUTH` (ou o
  equivalente da imagem fixada), medido.
- [x] Os serviços que usam a fila apresentam-na, vinda do cofre (`ADR-L002`), e o segredo está no
  `../ops/secrets-inventory.yaml` com os consumidores certos; o compose recusa-se a arrancar sem ela.
- [x] O S3 do `seaweedfs`, levantado com o perfil `sto-proprio`, medido com um pedido anónimo: se
  aceitar, fecha-se com uma configuração de identidades e mede-se a recusa; se recusar, o resultado
  fica no anexo.
- [x] Um ensaio, ou uma regra do `compose_prod`, que falhe se a `queue` voltar a arrancar sem
  credencial.

### Detalhes Técnicos

- **Componentes:** a fila (ADR-009), os serviços que a usam (o `worker-canal`, o AGR, o IDX, o lote do
  onboarding e os outros membros de `data`), o STO.
- **Esquema:** nenhum.
- **A fila é reconstruível a partir do *outbox*** (ADR-009): mudar a credencial não perde mensagens,
  mas reinicia os consumidores.

### Testes Requeridos

- Medição contra a imagem fixada da fila: com e sem credencial.
- Medição do S3 anónimo com o perfil `sto-proprio`.
- O canário da regra nova, se for uma regra.

### Definition of Done

- [x] Critérios satisfeitos, com o comando de cada medição registado.
- [x] Sem segredos em ficheiro: a credencial pelo cofre.

### Decisões do fundador

| Data | Autor | Pergunta | Decisão |
|---|---|---|---|
| 2026-11-24 | O fundador (respondida no chat da coordenação, e trazida por ela) | Critério 3. O S3 do `seaweedfs` mediu-se aceitando anónimos e fechou-se com identidades e com o *filer* no *loopback* (anónimo a 403, *filer* inalcançável). Mas a 18333, o gRPC do S3, aceita um `PutIdentity` sem credencial de qualquer membro de `data` e reabre o S3 ao anónimo (**CONFIRMADO**, anexo §3.4), e a 4.48 não tem *flag* que a feche. Opções: **A** entregar o fecho medido, com a 18333 como achado e credor; **B** o mTLS do gRPC neste ticket (credenciais novas, **NÃO VERIFICADO** com o `weed server`); **C** deixar o S3 fora e o critério 3 parcial | **A**: «fecho agora, credor». Entrega-se o fecho medido do S3 e do *filer*; a 18333 fica achado **CONFIRMADO** com o credor **KAM-257** (mTLS no gRPC, ou S3 gerido pela D6); o critério 3 marca-se à letra, com o achado nomeado. **Recusadas:** a B (o mTLS neste ticket) e a C (o S3 fora, o critério 3 parcial). O credor abriu com um número provisório e tomou o máximo da `main` + 1 na integração |

### Verificação dos Critérios de Aceitação

Seis caixas — 4 critérios e 2 linhas de DoD —, **seis marcadas**. Medido no ramo
`feature/KAM-249-valkey-com-autenticacao` sobre a base `cf5a563f`, a 2026-11-24, com as imagens fixadas
dos dois *compose* e com o serviço levantado pelo **próprio** *compose* de `prod` e de `staging`. Os
comandos, as tabelas e o que fica por medir estão em
[`../docs/evidencia/KAM-249.md`](../docs/evidencia/KAM-249.md).

> **O S3 fechou-se e há uma porta que o reabre.** O critério 3 cumpre-se à letra (o anónimo mediu-se
> aceite, fechou-se com identidades e mediu-se a recusa), e a medição encontrou duas coisas que ele não
> nomeava: o *filer* da 8888 aceitava escrita anónima por baixo do S3 — fechou-se aqui, prendendo-o ao
> *loopback* —, e a 18333, o gRPC do S3, aceita um `PutIdentity` sem credencial que reabre o S3 ao
> anónimo (**CONFIRMADO**, anexo §3.4). A 4.48 não tem *flag* que a feche. Pela decisão do fundador de
> 2026-11-24 (acima, opção A), fica com o credor **KAM-257**: o mTLS do gRPC, ou a D6 a escolher S3
> gerido.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | A `queue` de `prod` e de `staging` exige credencial; sem ela, `NOAUTH` | **satisfeito** | Pela imagem fixada e pelo próprio *compose* (`docker compose -f infra/compose/docker-compose.<ambiente>.yml up -d --no-deps queue`), de outro contentor na rede `data`: `valkey-cli -h queue ping` e `lpush bull:wa-inbound:wait` sem credencial → `NOAUTH Authentication required.` nos dois ambientes; credencial errada → `WRONGPASS`; com ela → `PONG`; `healthy`, `appendonly yes`, `noeviction` (anexo §2.2 e §2.3). A senha chega pelo stdin e não por argumento: **0** processos com ela no `cmdline`, e o `docker stop` sai com 0 e paragem limpa (o `--requirepass` em argumento ficava no `cmdline` do PID 1; o *pipe* matava o servidor sem fechar o AOF, saída 143) | — |
| 2 | Os serviços que usam a fila apresentam-na, do cofre; inventário com os consumidores; o *compose* recusa arrancar sem ela | **satisfeito** | Os **10** URLs da fila de `prod` e os **11** de `staging` (com o Langfuse) levam `redis://:${KAMBA_SECRET_QUEUE_PASSWORD:?...}@queue:6379`: o `config` renderizado tem 10 e 11 com a credencial e **0** sem ela; sem a variável, `docker compose ... config -q` sai **1** com «required variable KAMBA_SECRET_QUEUE_PASSWORD is missing a value» (anexo §2.3). Os clientes medidos com a senha no URL: o `Redis::Config` do Chatwoot, o `ioredis` do Langfuse e o `FilasBullmq`/`opcoesDaUrl` do núcleo dão `PONG`/0, e sem ela `NOAUTH` (anexo §2.4). Segredo novo `queue_password` em `../ops/secrets-inventory.yaml`, com os consumidores EVT, GWY, CHR, AGR, GOV, TEN, HND, OBS e COM, e no §3.12 do dicionário (emenda 1.148). Os **serviços** `agr` e `idx` não a recebem: não falam com a fila, recebem pela ponte HTTP (o AGR que o inventário lista como consumidor é o `worker-canal-agr-shim`, que consome a `agr-inbound`). O GWY e o consumidor de pagamentos do COM (`services/com/src/payments/consumidor.ts`) exigem-na no código e nenhum *compose* lhes liga a fila (para o GWY, dívida do `../docs/evidencia/KAM-083.md`, achado 1): a regra do critério 4 obriga a credencial no dia em que lha derem | — |
| 3 | O S3 do `seaweedfs` medido com um pedido anónimo; se aceitar, fecha-se com identidades e mede-se a recusa | **satisfeito** | **Aceitava**: ListBuckets, CreateBucket, PutObject e GetObject anónimos a 200, e o *filer* da 8888 a 201/200 (anexo §3.1). Fechado com o par do `StorageProvider` em `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` (a identidade de administração, sem ficheiro) e o *master*, o *volume* e o *filer* no *loopback*; pelo próprio *compose* com `--profile sto-proprio`, nos dois ambientes: os cinco pedidos anónimos a **403 `AccessDenied`**, o assinado a 200, o segredo errado a 403 `SignatureDoesNotMatch`, e só a 8333 e a 18333 alcançáveis (anexo §3.3). A sonda passou a `8333/healthz`. **Fica aberta a 18333** (nota acima e anexo §3.4), pela decisão do fundador de 2026-11-24 | KAM-257 (a 18333) |
| 4 | Um ensaio, ou uma regra do `compose_prod`, que falhe se a `queue` voltar a arrancar sem credencial | **satisfeito** | A regra **`r_fila_com_credencial`** (`../tools/compose_prod/lint.py`), em `prod` e em `staging`, com três achados: `fila-sem-credencial`, `fila-senha-em-argumento` e `cliente-da-fila-sem-credencial`. A primeira lê a **forma** do comando, e não o texto `requirepass`: o `-` como primeiro argumento do `docker-entrypoint.sh`, o *here-doc* fechado, uma só linha `requirepass` efectiva e igual à esperada, o `:?` e o `REDISCLI_AUTH` na sonda — a revisão adversarial mediu a fila a arrancar **aberta**, com a sonda verde, sem o `-`, com a linha comentada e com um `requirepass ""` a seguir, e a regra que procurava o texto não via nenhuma das três (anexo §2.2). A terceira apanha também `valkey://`, o anfitrião em maiúsculas e o nome do contentor. E a **`r_armazenamento_com_credencial`**, para o S3 não voltar atrás: `armazenamento-anonimo` e `armazenamento-exposto`. Quinze casos de canário, um por fuga medida, e as duas entradas em `MINIMO_POR_REGRA`; `python -m compose_prod --root .. lint` → **0 achados**, 16 regras; `canario` → **86 de 86** casos a morder, 16 de 16 regras | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando de cada medição | **satisfeito** | Os quatro acima; cada tabela do anexo diz o comando que a produziu, o §5 diz como se repete, e o §6 tem os guiões inteiros (as portas, o S3 com SigV4, o `PutIdentity` da 18333 e os clientes da fila) | — |
| 2 | Sem segredos em ficheiro: a credencial pelo cofre | **satisfeito** | Nenhum valor em ficheiro: a senha e o par são interpolações `${...:?...}` que o lançador do cofre enche (ADR-L002), e a regra `cliente-da-fila-sem-credencial` recusa um URL com a senha escrita (caso `cliente-da-fila-com-senha-escrita`). Nas medições, os valores geraram-se em cada corrida e as saídas trocam-nos por `<SENHA>` | — |

### Handoff para Claude Code

```text
És o executor do ticket KAM-249 da KAMBÁ (a fila sem credencial na rede data).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-076 e KAM-249), specs/EPIC-03_Agent_Runtime_Verticais.md
(bloco KAM-247), docs/evidencia/KAM-247.md e infra/compose/docker-compose.prod.yml.
Objectivo: a queue com credencial, apresentada por todos os serviços que a usam, e o S3 do seaweedfs medido.
Regras: a credencial pelo cofre; o compose recusa-se a arrancar sem ela; nada de dados reais.
Testes: a medição com e sem credencial na imagem fixada, o S3 anónimo, e o canário se houver regra nova.
```

---

## KAM-257 — O gRPC do S3 do `seaweedfs` sem credencial: a 18333 reabre o S3 ao anónimo, fechada por mTLS ou pela D6

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | fix |
| Prioridade | P2 |
| Estimativa | M |
| Dependências | KAM-249 |
| Bloqueia | — |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | bloco KAM-249 (decisões do fundador de 2026-11-24), `../docs/evidencia/KAM-249.md` §3.4, `../infra/compose/docker-compose.prod.yml` (`seaweedfs`), `../docs/tecnica/00_Arquitectura_Solucao.md` §13.3 (D6) |

### Contexto

Credor do KAM-249, aberto no PR dele por decisão do fundador de 2026-11-24 (opção A). O KAM-249 mediu o S3
do `seaweedfs` (perfil `sto-proprio`) a aceitar pedidos anónimos e fechou-o: o par do `StorageProvider`
como identidade de administração, e o *master*, o *volume* e o *filer* no *loopback*. Mas a **18333**, o
gRPC do S3, segue o `-s3.ip.bind` e a 4.48 não tem *flag* que a feche nem que a prenda ao *loopback*
(`-s3.port.grpc=0` deixa-a aberta, medido). O serviço `messaging_pb.SeaweedS3IamCache` dessa porta aceita
um `PutIdentity` **sem credencial**, e um só pedido de qualquer membro de `data` — os quinze serviços de
aplicação e o `litellm` — reabre o S3 ao anónimo: o ListBuckets anónimo passa de 403 a 200, medido pelo
próprio *compose* de `prod` e de `staging` (**CONFIRMADO**, `../docs/evidencia/KAM-249.md` §3.4).

O perfil `sto-proprio` não corre enquanto a D6 (SeaweedFS ou S3 gerido) estiver aberta. Este ticket é a
condição para ele correr com o S3 fechado.

### Objectivo

Que nenhum membro de `data` consiga mudar as identidades do S3 sem credencial, medido; ou que a D6 escolha
S3 gerido e o `seaweedfs` saia do *compose*.

### Critérios de Aceitação

- [x] Um `PutIdentity` sem credencial na 18333, de outro contentor em `data`, é recusado, e o ListBuckets
  anónimo continua a 403 depois dele, medido pelo *compose* de `prod` e de `staging` com o perfil
  `sto-proprio`; ou a D6 decidida por S3 gerido, o `seaweedfs` fora dos dois *compose* e este critério
  marcado com a decisão.
- [x] O que o fecha (certificados, chaves, CA) chega pelo cofre (`ADR-L002`), está no
  `../ops/secrets-inventory.yaml`, e o *compose* recusa-se a arrancar sem ele.
- [x] O `StorageProvider` continua a ler e escrever pelo S3 assinado depois do fecho (o *filer* empurra as
  identidades para o S3 pela mesma porta), medido.
- [x] Uma regra do `compose_prod`, com canário, que falhe se o fecho sair do *compose*.

### Detalhes Técnicos

- **Componentes:** o STO (`seaweedfs`), o `compose_prod`.
- **Esquema:** nenhum.
- **Caminho provável, NÃO VERIFICADO:** o mTLS do gRPC do SeaweedFS (`security.toml`, secções `[grpc.s3]`
  e `[grpc.client]`), com os ficheiros escritos em `tmpfs` ao arranque a partir do ambiente, como a fila
  do KAM-249 recebe a senha. Como o `weed server` se comporta com mTLS só numa parte dos componentes não
  está medido. Uma versão do SeaweedFS com *flag* para prender o gRPC ao *loopback* também fecharia.

### Testes Requeridos

- O `PutIdentity` sem credencial, antes e depois, com o ListBuckets anónimo como prova.
- O S3 assinado depois do fecho.
- O canário da regra nova.

### Definition of Done

- [x] Critérios satisfeitos, com o comando de cada medição registado.
- [x] Sem segredos em ficheiro versionado; memória dentro do tecto do manifesto.

### Decisões do fundador

| Data | Autor | Pergunta | Decisão |
|---|---|---|---|
| 2026-12-05 | O fundador (respondida no chat da coordenação, e trazida por ela) | **D6** — SeaweedFS ou S3 gerido. Decide a saída do critério 1: o mTLS do gRPC, ou o `seaweedfs` fora dos dois *compose* | **SeaweedFS**, no k3s dos servidores dele. **Recusados:** o S3 gerido de fornecedor e adiar. A saída «D6 por S3 gerido» do critério 1 deixa de existir, e o fecho é técnico. Registada por este ticket em `../docs/tecnica/00_Arquitectura_Solucao.md` §13.3 e na Carta §4.2 |
| 2026-12-05 | O fundador (respondida no chat da coordenação, e trazida por ela) | A mudança ao *compose* de `prod` que este ticket faz, na forma do commit `fdbab949` | **Aprovada**: o segredo `storage_grpc_tls` no `x-segredos`, a `entrypoint` do `seaweedfs` com o `sh -c` *inline* que escreve o certificado no `tmpfs`, e os comentários |

### Verificação dos Critérios de Aceitação

Seis caixas — 4 critérios e 2 linhas de DoD —, **seis marcadas**. Medido no ramo
`fix/KAM-257-seaweed-grpc-mtls` sobre a base `e88d5b58`, a 2026-12-05, com a imagem fixada e com o serviço
levantado pelo **próprio** *compose* de `prod` e de `staging` (`--profile sto-proprio up -d --wait --no-deps
seaweedfs`). Os comandos, as tabelas e o que fica por medir estão em
[`../docs/evidencia/KAM-257.md`](../docs/evidencia/KAM-257.md).

> **Onde corre o `seaweedfs` hoje.** Em `prod`, pelo *compose*. Em `staging`, no k3s do ambiente real,
> com um manifesto **gerado** do *compose* de `staging` e da entrada do de `prod`
> (`../infra/k3s/staging/manifestos/seaweedfs.yaml`, regenerado aqui). A letra serve o ambiente de hoje
> (anexo §2). Aplicar o manifesto no k3s vivo é passo da operação depois da fusão: primeiro o `segredos`,
> que gera o certificado no nó, depois o `aplicar`, que recusa enquanto ele faltar.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | O `PutIdentity` sem credencial na 18333 recusado, e o ListBuckets anónimo a 403 depois dele, pelos dois *compose* | **satisfeito** | **Antes**, sem mTLS: o `PutIdentity` em claro passava o anónimo de 403 a **200** (anexo §3, reproduz o `KAM-249.md` §3.4). **Depois**, nos dois *compose*: o `PutIdentity` em claro, por TLS sem certificado de cliente e por TLS com outro certificado auto-assinado são **recusados** (ligação fechada, `CERTIFICATE_REQUIRED`, `BAD_CERTIFICATE`), e o anónimo fica a **403** depois de cada um (anexo §5). O controlo positivo, com o certificado do cofre, é aceite e reabre o S3 (403 → 200): é o mTLS que fecha. A saída por S3 gerido deixou de existir pela decisão do fundador de 2026-12-05 (acima) | — |
| 2 | O que fecha chega pelo cofre, está no inventário, e o *compose* recusa arrancar sem ele | **satisfeito** | Um segredo, `storage_grpc_tls` (`KAMBA_SECRET_STORAGE_GRPC_TLS`): o certificado e a chave em PEM, em base64 numa linha, auto-assinado, servidor, cliente e autoridade de uma vez (os quatro componentes do `weed server` correm num processo e nenhum outro serviço fala gRPC com ele; não há chave de autoridade a guardar). No `x-segredos` de `prod` (ADR-L002, emenda do KAM-260) e no `environment` de `staging`, com `:?`; em `../ops/secrets-inventory.yaml` e no §3.11 do dicionário (emenda 1.163). Sem ele, `docker compose ... config -q` sai **1** com «required variable KAMBA_SECRET_STORAGE_GRPC_TLS is missing a value», nos dois. A `entrypoint` escreve-o em `/tmp/grpc/tls.pem` (modo 600, no `tmpfs`), faz `unset` e dá-o ao `weed` pelas `WEED_GRPC_*`: **0** processos com ele no `cmdline` e **0** no ambiente do PID 1. Com um valor estragado, nenhuma porta abre (anexo §4). Em `staging`, gera-o o `segredos` do `tools/k3s_staging` no nó, com o `openssl` e os argumentos `OPENSSL_DO_GRPC` de `../tools/env_dev/gerar.py` | — |
| 3 | O `StorageProvider` continua a ler e escrever pelo S3 assinado depois do fecho, medido | **satisfeito** | Com o mTLS ligado, nos dois *compose*: CreateBucket, PutObject, GetObject e ListBuckets assinados com o par do `StorageProvider` a **200**; o segredo errado e a chave inexistente a 403. E as identidades do *filer* continuam a chegar ao S3: uma identidade nova pelo `weed shell` (`s3.configure ... -apply`, com o certificado) e um GetObject assinado com ela a **200** (anexo §5). Sonda `healthy` em 9 s (`prod`) e 7 s (`staging`) | — |
| 4 | Uma regra do `compose_prod`, com canário, que falhe se o fecho sair do *compose* | **satisfeito** | A regra **`r_grpc_do_armazenamento_com_mtls`** (`../tools/compose_prod/lint.py`), em `prod` e em `staging`, com dois achados: `armazenamento-grpc-sem-mtls` compara a `entrypoint` **inteira** com a forma fixada (e não procura um texto: o `for` das `WEED_GRPC_*` ou o `grep` que recusa um valor que não é PEM, a menos, deixam o contentor arrancar com a 18333 em claro), e `armazenamento-grpc-sem-certificado` exige o segredo do cofre com `:?` (em `prod`, pelo `x-segredos`, e não pelo `environment:`, que o `docker inspect` lê). Seis casos de canário, um por forma de perder o fecho, e a entrada em `MINIMO_POR_REGRA`. `python -m compose_prod --root .. lint` → **0 achados**, 18 regras; `canario` → **100 de 100** casos a morder, 18 de 18 regras. O `tools/k3s_staging` recusa uma entrada de `staging` diferente da de `prod` sem o lançador | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando de cada medição registado | **satisfeito** | Os quatro acima; cada tabela do anexo diz o comando, o §7 diz como se repete e o §8 tem o guião novo (os outros são os do `KAM-249.md` §6) | — |
| 2 | Sem segredos em ficheiro versionado; memória dentro do tecto do manifesto | **satisfeito** | Nenhum valor em ficheiro: o segredo é uma interpolação `${...:?...}` que o cofre enche, e o ficheiro que o `weed` lê vive no `tmpfs` do contentor. Nas medições, os valores geraram-se em cada corrida e nenhum se imprimiu. Memória em repouso **62 MiB** de **1 024** (`mem_limit`), nos dois | — |

### Handoff para Claude Code

```text
És o executor do ticket KAM-257 da KAMBÁ (o gRPC do S3 do seaweedfs sem credencial).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-249 e KAM-257), docs/evidencia/KAM-249.md
e infra/compose/docker-compose.prod.yml.
Objectivo: a 18333 recusa o PutIdentity sem credencial, ou a D6 tira o seaweedfs do compose.
Regras: o que fecha vem do cofre; o StorageProvider continua a funcionar; nada de dados reais.
Testes: o PutIdentity antes e depois, o S3 assinado, e o canário da regra nova.
```

---

## KAM-259 — O caminho de abertura do *break-glass* escreve `breakglass.open` no `audit_log`, em `staging` e `prod`

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P0 |
| Estimativa | M |
| Dependências | KAM-012, KAM-075, KAM-080 |
| Bloqueia | KAM-074, KAM-261, KAM-262, KAM-263 |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../infra/ENVIRONMENTS.md` (§2, linha «Acesso»), `../infra/envs/prod/env.yaml`, `../infra/envs/staging/env.yaml`, `../infra/modules/host-base/cloud-init.yaml.tftpl`, `../db/migrations/versions/0006_audit_log.py`, `../docs/seguranca/revisao_independente/escopo.md` (§4) |

### Contexto

Credor do KAM-074, aberto por decisão da coordenação do lote 24 a 2026-11-25 (**reversível**): o KAM-074 passa a depender deste ticket, para que o revisor independente o encontre feito. Corresponde à L-33 do espelho privado.

A matriz de ambientes dá a `prod` o acesso `break-glass-auditado`, com registo no `audit_log`, e o domínio de `audit_log.action` já tem a acção `breakglass.open` desde a revisão `0006`. O pacote do revisor do KAM-074 pede que o acesso dele a `staging` fique registado da mesma forma, com prazo, e revogado no fim.

### Objectivo

Que cada abertura de acesso de excepção a um *host* de `staging` ou de `prod` deixe uma linha `breakglass.open` no `audit_log`, com quem, quando, onde e até quando, escrita pelo próprio caminho de abertura e com ensaio.

### Critérios de Aceitação

- [x] O caminho de abertura do *break-glass* (o procedimento e o código que ele corre) escreve uma linha `breakglass.open` no `audit_log` antes de o acesso ficar utilizável, com o actor, o ambiente, o *host*, a razão e o prazo.
- [x] Vale em `staging` e em `prod`; o acesso da equipa em `staging` continua como a matriz de ambientes o define, e o acesso de quem não é da equipa (o revisor do KAM-074) passa pelo caminho auditado. Se isso mudar o `acesso.modo` de `staging`, a mudança fica em `../infra/envs/staging/env.yaml` e na matriz, com o `env_lint` verde.
- [x] Um ensaio prova que a abertura sem a linha no `audit_log` não completa (falha fechada), e outro que a linha fica encadeada como as outras do `audit_log`.
- [x] O fecho do acesso também fica registado, e o KAM-074 tem o comando que mostra as duas linhas do revisor.
- [x] Nenhum segredo, chave ou endereço de máquina em ficheiro versionado.

### Detalhes Técnicos

- **Componentes:** o *host* (`../infra/modules/host-base/`), o `audit_log`, a matriz de ambientes.
- **Esquema:** nenhum — a acção já está no domínio. Se o fecho precisar de acção própria, é esquema novo e pára-se para pedir vaga de migração.
- **Fora do âmbito:** a auditoria contínua dos acessos (alertas, revisão periódica), que é do KAM-080.

### Testes Requeridos

- A abertura com e sem a escrita no `audit_log`, contra um PostgreSQL real.
- O encadeamento da linha nova.

### Definition of Done

- [x] Critérios satisfeitos, com o comando de cada medição registado.
- [x] A matriz de ambientes e o `env_lint` coerentes com o que mudar.

### Decisões do fundador

| Data | Autor | Pergunta | Decisão |
|---|---|---|---|
| 2026-11-25 | O fundador (respondida no chat da coordenação, e trazida por ela) | O caminho de abertura pede duas coisas que a letra não fixa: uma acção para o fecho (o critério 4), que é esquema novo, e quem escreve as linhas sem tenant do `audit_log` — até aqui o `kamba_batch`, que o `../docs/tecnica/08` §3.3, regra (5), tira do acesso humano a produção. Opções: **A** uma conta `breakglass` no `host-base` com `ForceCommand` do `sshd`, cuja sessão escreve `breakglass.open` e só depois abre a *shell*, e `breakglass.close` no fim; uma migração com a acção do fecho e um papel estreito `kamba_breakglass`, com `EXECUTE` só numa função `SECURITY DEFINER` que aceita as duas acções; prazo obrigatório com tecto de sete dias, sem notificação. **B** a mesma, com a escrita pelo `kamba_batch` e sem papel novo. **C** sem esquema, com o fecho só no prazo gravado | **A**, com a revisão **0093**. O prazo é obrigatório, com tecto de sete dias; a notificação fica com o KAM-080. **Recusadas:** a B (escrever com o `kamba_batch` contraria o §3.3, regra (5), do `../docs/tecnica/08`) e a C (sem o fecho, o critério 4 ficava por cumprir) |

### Verificação dos Critérios de Aceitação

Sete caixas — 5 critérios e 2 linhas de DoD —, **sete marcadas**. Medido no ramo
`feature/KAM-259-breakglass-audit` sobre a base `b9beb18e`, a 2026-11-27, com o PostgreSQL 18.6 da
imagem fixada levantado pelo `../db/gate_bd.py`.

> **O que só um *host* mede.** O núcleo do portão e a escrita pelo `psql` do contentor da base — o
> mesmo `docker exec` que o *host* corre — estão ensaiados contra a base. O `sshd`, o `sudo`, o
> `systemd-run` e a conta, que só existem num *host*, renderizam-se pelo OpenTofu e **não foram
> verificados**, porque nenhum *host* existe (`../infra/README.md` §5), como o resto do
> `host-base`. O primeiro *host* de `staging` é o KAM-077.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | O caminho de abertura escreve `breakglass.open` antes de o acesso ficar utilizável, com o actor, o ambiente, o *host*, a razão e o prazo | **satisfeito** | O procedimento: a conta `breakglass` do [`../infra/modules/host-base/cloud-init.yaml.tftpl`](../infra/modules/host-base/cloud-init.yaml.tftpl), cuja *shell* de login e `ForceCommand` é o portão [`../infra/modules/host-base/kamba_breakglass.py`](../infra/modules/host-base/kamba_breakglass.py), que entra como root pelo único comando do `sudoers` da conta, sem argumentos variáveis. O código: o `sessao` só chama a *shell* depois de a escrita voltar sem erro; `test_a_linha_de_abertura_esta_confirmada_antes_da_shell` e `test_pelo_psql_do_contentor_a_linha_esta_antes_da_shell` (`../db/tests/test_breakglass.py`) leem, de dentro da *shell* e por uma ligação nova, a linha já confirmada. A linha leva o actor (a impressão digital da chave, `test_a_impressao_e_a_do_ssh_keygen`, contra o `ssh-keygen -lf`), o ambiente e o *host* em `entity_id`, e a razão e o prazo no `payload_hash` com o identificador da sessão (`test_o_resumo_muda_com_cada_campo`): **a razão entra por hash e não em claro**, pela regra do `audit_log` (só *hashes* e identificadores, `../docs/tecnica/08` §7.1); o portão responde com o identificador e o prazo, que ficam no `relatorio.md` §2 do KAM-074 | — |
| 2 | Vale em `staging` e em `prod`; a equipa em `staging` fica como a matriz diz, e quem não é da equipa passa pelo caminho auditado | **satisfeito** | O `host-base` é o mesmo módulo nos dois ambientes, e os dois `main.tf` passam a referência da credencial (`staging/DB_BREAKGLASS_PASSWORD`, `prod/DB_BREAKGLASS_PASSWORD`); renderizado pelo OpenTofu 1.10.6 nos dois, com a conta, o `sshd_config.d`, o `sudoers` e o programa embutido igual byte a byte ao versionado. O `acesso.modo` de `staging` **não muda** (`equipa`): o modo descreve o acesso da equipa, e o de excepção é o mesmo nos dois, em [`../infra/ENVIRONMENTS.md`](../infra/ENVIRONMENTS.md) §2.0 (versão 1.1) e nos dois `env.yaml`. `python -m env_lint --root .. lint` → **0 achados**, 11 regras; `canario` → **25 de 25** casos a morder | — |
| 3 | Um ensaio prova que a abertura sem a linha não completa, e outro que a linha fica encadeada | **satisfeito** | Falha fechada, contra a base: `test_sem_a_escrita_a_shell_nunca_abre` (o `EXECUTE` revogado), `test_pelo_psql_do_contentor_uma_recusa_da_base_fecha_a_porta` (o mesmo, pelo `psql` do contentor), `test_sem_base_a_shell_nunca_abre` e `test_um_pedido_invalido_nao_escreve_nem_abre` (oito pedidos) — saída 69 ou 64, a *shell* nunca chamada e nenhuma linha. O ensaio do `psql` morde: sem o `ON_ERROR_STOP` e sem o `check`, um de cada vez, fica vermelho (medido). Encadeamento: `test_as_duas_linhas_ficam_encadeadas_na_cadeia_de_plataforma` recalcula em Python o `row_hash` das duas linhas, confere o `prev_hash` da abertura contra a cabeça que havia e o do fecho contra a abertura, e a cabeça final. A porta, revisão [`../db/migrations/versions/0093_breakglass_auditado.py`](../db/migrations/versions/0093_breakglass_auditado.py): só as duas acções, só sem tenant, só o `kamba_breakglass` a executa, e ele não insere nem lê a tabela (`TestAPorta`, oito ensaios); a descida recusa com um fecho escrito e, sem ele, desce e volta (`TestDowngradeDoBreakglass`). **27** ensaios, `Ran 27 … OK` | — |
| 4 | O fecho também fica registado, e o KAM-074 tem o comando que mostra as duas linhas do revisor | **satisfeito** | `breakglass.close` no domínio (vigésima segunda acção, emenda 1.152 do dicionário, §3.87), escrito num `finally` quando a *shell* fecha (`test_uma_shell_que_rebenta_ainda_regista_o_fecho`; um fecho que não se escreve muda o código de saída, `test_o_fecho_que_nao_se_escreve_muda_o_codigo`). O comando: `python db/auditoria.py breakglass --actor 'SHA256:<impressão>'`, em [`../docs/seguranca/revisao_independente/escopo.md`](../docs/seguranca/revisao_independente/escopo.md) §4 e em [`../docs/auditoria.md`](../docs/auditoria.md) §6; `test_o_comando_do_kam_074_mostra_as_duas_linhas_de_uma_chave` mostra as duas linhas de uma chave e nenhuma de outra | — |
| 5 | Nenhum segredo, chave ou endereço de máquina em ficheiro versionado | **satisfeito** | A credencial do `kamba_breakglass` entra do cofre no arranque, para um ficheiro só de root, pela referência `<projecto>/DB_BREAKGLASS_PASSWORD` (`db_breakglass_password` no `../ops/secrets-inventory.yaml`); as chaves públicas e o nome do contentor são variáveis do módulo, vazias por omissão. A chave do ensaio é a pública de um par descartável, gerado para ele. `python -m scan_secrets --root .. tree` → **limpo**, depois do `git add` | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando de cada medição | **satisfeito** | Os cinco acima. Os ensaios de base correm por `python db/gate_bd.py`, com a base descartável: a suite nova e as listas fechadas que o papel e a acção tocam (`test_auditoria`, `test_catalogo`, `test_privilegios`, `test_ligacao`, `test_rotacao_de_chaves`, `test_contacto_da_encomenda`, `test_canal_do_dono_schema`, `test_inventario`, `test_migracao`) e o X-05 e o X-03/X-04 do gate 6. O `tests` inteiro do gate 8 fica para o CI | — |
| 2 | A matriz de ambientes e o `env_lint` coerentes com o que mudar | **satisfeito** | O `acesso.modo` não muda; a matriz ganha o §2.0 e a linha 1.1 do controlo de versões; `env_lint lint` → 0 achados | — |

### Handoff para Claude Code

```text
És o executor do ticket KAM-259 da KAMBÁ (o caminho de abertura do break-glass escreve breakglass.open no audit_log).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-075, KAM-080 e KAM-259), infra/ENVIRONMENTS.md,
infra/envs/staging/env.yaml, infra/envs/prod/env.yaml, infra/modules/host-base/ e db/migrations/versions/0006_audit_log.py.
Objectivo: cada abertura de acesso de excepção em staging e prod deixa breakglass.open no audit_log, antes de o acesso valer.
Regras: falha fechada; sem esquema novo sem vaga; nada de segredos nem endereços em ficheiro versionado.
Testes: abertura com e sem a escrita, contra PostgreSQL real; o encadeamento da linha.
```

---

## KAM-260 — O `docker inspect` dos serviços de `prod` ensaiado: o que ele mostra do ambiente, e a correcção do que o ensaio apanhar

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P0 |
| Estimativa | M |
| Dependências | KAM-010, KAM-076 |
| Bloqueia | KAM-074, KAM-293 |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../docs/adr/ADR-L002-injeccao-de-segredos.md` (Consequências), `../infra/compose/docker-compose.prod.yml`, `../ops/secrets-inventory.yaml`, `../docs/seguranca/revisao_independente/escopo.md` (§2, área 6) |

### Contexto

Credor do KAM-074, aberto por decisão da coordenação do lote 24 a 2026-11-25 (**reversível**): o KAM-074 passa a depender deste ticket, para que o revisor independente o encontre feito. Corresponde à L-34 do espelho privado.

O `ADR-L002` fixa como os segredos chegam aos serviços e o que o `docker inspect` de um contentor de `prod` pode mostrar. O pacote do revisor do KAM-074 inclui a extracção de segredos do ambiente de contentores entre os testes de exploração. Este ticket faz desse limite um ensaio que corre.

### Objectivo

Um ensaio que levanta os serviços do *compose* de `prod` com segredos de teste e compara o que o `docker inspect` de cada um mostra com o que o `ADR-L002` admite; e a correcção, no mesmo ticket, de tudo o que o ensaio apanhar.

### Critérios de Aceitação

- [x] Um ensaio levanta o *compose* de `prod` com valores de teste (nunca de `staging` nem de `prod`), corre o `docker inspect` de cada serviço, e falha se algum valor de segredo do `../ops/secrets-inventory.yaml` aparecer na saída.
- [x] O ensaio morde: com um valor de teste posto de propósito onde o `ADR-L002` não o admite, fica vermelho.
- [x] O que o ensaio apanhar corrige-se aqui, mantendo o que o `ADR-L002` decidiu; se a correcção pedir mudar a decisão, pára-se e devolve-se ao fundador.
- [x] O ensaio fica ligado a um alvo que um *gate* existente já corre, sem *job* novo.
- [x] Nenhum valor real em ficheiro versionado; os valores de teste são gerados pelo ensaio.

### Detalhes Técnicos

- **Componentes:** o *compose* de `prod`, o lançador dos serviços, o inventário de segredos.
- **Esquema:** nenhum.
- **Nota sobre o KAM-078:** o `ADR-L002` dá ao deploy do KAM-078 a receita do lançador aos serviços. Se o ensaio precisar do que o KAM-078 prepara, aproveita-o onde já estiver na `main` e regista o que faltar; não espera por ele.
- **Fora do âmbito:** as imagens publicadas e o registo, que são do KAM-078; e a rotação, que é do KAM-072.

### Testes Requeridos

- O ensaio do `docker inspect` sobre os serviços do *compose* de `prod`.
- O canário que prova que o ensaio morde.

### Definition of Done

- [x] Critérios satisfeitos, com o comando de cada medição registado.
- [x] O `compose_prod lint` e o `supply_chain` verdes, se o *compose* mudar.

### Decisões do fundador

| Data | Autor | Pergunta | Decisão |
|---|---|---|---|
| 2026-11-27 | O fundador (respondida no chat da coordenação, e trazida por ela) | Critério 3. Para o `docker inspect` de um contentor de `prod` não mostrar valores, o valor tem de entrar no contentor depois de ele ser criado, e isso muda o transporte que o `ADR-L002` §1 e §3 fixam. Que transporte? | **B**: um ficheiro de ambiente por serviço, que o `doppler run` do anfitrião escreve num `tmpfs` com modo `0400`, montado só de leitura, e um *entrypoint* em `sh` que o carrega e faz `exec`. Não mudam os consumidores, os serviços, os binários nem as saídas de rede; a rotação continua por reinício. Fica uma emenda ao `ADR-L002` §1 e §3, *proposta* até ele a ratificar (§8 do ADR). **Recusadas:** a A (o lançador do Doppler dentro de cada contentor: o CLI em onze imagens e saída para a rede `data`), a C (um `SecretProvider` por ficheiro, que reverte o `ADR-L002` sem nenhum gatilho do §6) e a D (manter o transporte e mudar o critério 1). |

### Verificação dos Critérios de Aceitação

Sete caixas (5 critérios e 2 linhas de DoD), **sete marcadas**. Medido no ramo
`feature/KAM-260-docker-inspect` sobre a base `b9beb18e`, a 2026-11-27, nesta máquina (Docker 29.7.2,
Compose 5.5.0), e assente depois em `36f9eba3` (KAM-107, KAM-109, KAM-110 e KAM-077; só o EPIC-08 em comum, na tabela
de versões), onde se repetiram os linters, os ensaios e a medição com Docker. Para que o ensaio fique verde por construção, os segredos de `prod` passam do
`environment:` para o ficheiro do lançador, pela decisão do fundador de 2026-11-27 (acima, opção B).

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | O ensaio levanta o *compose* de `prod` com valores de teste, corre o `docker inspect` e falha se um segredo do inventário aparecer | **satisfeito** | `cd tools && python -m compose_prod --root .. inspeccao` (`../tools/compose_prod/inspeccao.py`) → saída 0, «0 valores de segredo no `docker inspect`, e todos os segredos declarados chegam ao processo pelo lancador». Gera um valor em base32 por segredo do inventário, mais o `_ANTERIOR`, os segredos com instância que o *compose* nomeia e as cadeias `*_DB_URL` com a senha do papel. Nenhum vem de `staging` nem de `prod`: nascem em `secrets.token_bytes` em cada execução. Cria os contentores de **todos** os serviços, com todos os perfis, e arranca um contentor de cada serviço que recebe segredos (`docker compose run`, com o `user:`, as montagens e as redes do serviço). Inspecciona uns e outros e procura cada valor em toda a saída: `Config.Env`, `Cmd`, `Entrypoint`, `Labels`, `Path`, `Args`, montagens e *healthcheck*. A imagem de cada serviço é a sonda do `egress-dez`, já fixada: o ambiente que vem de uma **imagem** é do KAM-078 e do gate 9. Uma prova de entrega, por SHA-256, exige que cada segredo declarado chegue ao ambiente do processo pelo lançador com o valor certo. Foi ela que apanhou um `\r` que o gravador escrevia no Windows (`O_BINARY`, corrigido). | — |
| 2 | O ensaio morde | **satisfeito** | `cd tools && python -m compose_prod --root .. inspeccao --canario` → saída 0, «4 de 4 casos apanhados, 0 valores que nao foram plantados». Os quatro casos (`CASOS_DO_CANARIO`) plantam um valor de teste no `environment:` de um serviço que já tem ficheiro, no `environment:` de um que não tem, numa etiqueta e num `command:`. O canário exige cada um no campo onde foi plantado, e recusa um segredo que não tenha sido plantado. | — |
| 3 | A correcção mantém o que o `ADR-L002` decidiu, e o que pede mudar a decisão volta ao fundador | **satisfeito** | Parou-se e devolveu-se ao fundador, que decidiu a B (acima); a emenda é o §8 do [`ADR-L002`](../docs/adr/ADR-L002-injeccao-de-segredos.md), *proposta*. Cada serviço que recebe segredos declara-os em `x-segredos:` (o *compose* interpola-os, e um `:?` em falta continua a recusar o arranque; um campo `x-` não chega ao contentor). Também monta o seu ficheiro só de leitura (`create_host_path: false`) e o lançador ([`../infra/compose/lancador/lancador.sh`](../infra/compose/lancador/lancador.sh)), e tem `entrypoint: ["/bin/sh", "/run/kamba/lancador.sh", <entrypoint original da imagem>]`. Na `queue`, o `init: true` põe o `tini` do Docker como PID 1, porque a imagem alternativa da D12 não traz o da imagem. O ficheiro escreve-o `python -m compose_prod segredos --destino <tmpfs>` ([`../tools/compose_prod/segredos.py`](../tools/compose_prod/segredos.py)), modo `0400`, com o UID do serviço como dono quando corre como `root`. Que as imagens de terceiros têm `/bin/sh` mediu-se em cada uma (`docker run --entrypoint /bin/sh <imagem> -c 'echo sh-ok'`): as nove têm. A cadeia com as imagens reais mediu-se com o `postgres`, a `queue` e o `seaweedfs` levantados pelo próprio *compose* (`up --wait`): os três ficaram `healthy`. A fila responde `NOAUTH` sem credencial e `PONG` pelo lançador, e a senha não está no `docker inspect` do `postgres`. A sonda da `queue` passa pelo lançador, porque um `docker exec` não herda o ambiente do PID 1, e a regra `fila-sem-credencial` do `compose_prod` exige-o (caso de canário `fila-sonda-sem-lancador`). O gravador recusa um destino vazio ou dentro do repositório, uma forma de interpolação que não segue e correr sem `root`. | — |
| 4 | Ligado a um alvo que um *gate* existente já corre, sem *job* novo | **satisfeito** | O alvo `compose-prod-inspeccao` do `../Makefile` corre o ensaio e o canário, e o `ci-6` chama-o depois do `compose-prod-egress`, pela mesma razão: o gate 6 já tem Docker, e um *job* novo seria um contexto exigido novo. `.github/` não muda. | — |
| 5 | Nenhum valor real versionado; os valores de teste gerados pelo ensaio | **satisfeito** | O *compose* só tem `${…}` e o inventário só tem nomes. Os valores de teste nascem em cada execução, numa pasta temporária que se apaga no fim, e a pilha sai com `down -v` (medido: 0 contentores sobram). O `test_os_valores_nascem_em_cada_execucao` exige valores diferentes de uma execução para a outra. O `scan_secrets` do *pre-commit* deu «limpo» nos ficheiros do ramo. | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando de cada medição | **satisfeito** | Os cinco acima, cada um com o comando. Os ensaios sem Docker estão em [`../tools/compose_prod/tests/test_inspeccao.py`](../tools/compose_prod/tests/test_inspeccao.py) e fixam a forma que o ensaio mede: nenhum `environment:` de `prod` leva um segredo, e quem tem `x-segredos` passa pelo lançador e monta o **seu** ficheiro. Fixam também o gravador (interpolação, aspas, sem `\r`, nada escrito se faltar um segredo). | — |
| 2 | O `compose_prod lint` e o `supply_chain` verdes, se o *compose* mudar | **satisfeito** | `python -m compose_prod --root .. lint` → 0 achados. `canario` → 94 de 94 casos. Os três novos cobrem o `entrypoint:` do lançador, o único que a regra `consumidor-mal-ligado` aceita, trocado e com um comando a seguir; e a sonda da fila sem o lançador. `python -m supply_chain --root .. check` → `runtime` conforme (o `lancador.sh` lê-se no repositório). O único achado é o `cosign-sem-binario`, que é desta máquina e não do ramo. `python -m supply_chain --root .. canario` → 59 mutações, 59 vermelhas pela regra esperada, 0 sobreviventes; a suite do `supply_chain` → `Ran 262 tests`, `OK`. | — |

**Revisão adversarial** (uma, em subagente independente). Oito achados, todos verificados contra a árvore e corrigidos aqui:
- a regra da fila deixava de ver a sonda;
- a fila perdia o `tini` como PID 1;
- os *runbooks* de rotação mandavam um `up -d`, que não recria quando só o ficheiro muda: reescrever e reiniciar;
- um `--destino` vazio escrevia no repositório;
- sem `root`, o gravador saía com 0 com ficheiros que nenhum serviço lê;
- formas de interpolação que o gravador não segue;
- o reinício do anfitrião, registado no §8 do ADR;
- as chaves do `docker inspect`, que não se percorriam.

**Fora do âmbito, registado:**
- O *compose* de `staging` fica fora deste ticket. O mesmo endurecimento pede um ticket próprio, que a coordenação abre.
- A chamada ao gravador pelo deploy é do KAM-078, e com ela a ordem de arranque do anfitrião. O `tmpfs` esvazia-se num reinício, e os serviços só voltam depois de o gravador correr. O `0400` com o UID do serviço como dono fica NÃO VERIFICADO até haver anfitrião (D1).

### Handoff para Claude Code

```text
És o executor do ticket KAM-260 da KAMBÁ (o docker inspect dos serviços de prod ensaiado).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-076 e KAM-260), docs/adr/ADR-L002-injeccao-de-segredos.md,
infra/compose/docker-compose.prod.yml e ops/secrets-inventory.yaml.
Objectivo: um ensaio compara o docker inspect de cada serviço de prod com o que o ADR-L002 admite, e corrige-se o que ele apanhar.
Regras: valores de teste gerados pelo ensaio; sem job novo; mudar a decisão do ADR-L002 é do fundador.
Testes: o ensaio e o canário que prova que ele morde.
```

---

## KAM-261 — O portão do *break-glass* liga a identidade de cada registo à sessão do `sshd` que o invocou, verificado num *host*

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P0 |
| Estimativa | S |
| Dependências | KAM-259, KAM-077 |
| Bloqueia | KAM-074 |
| Responsável sugerido | Plataforma/SRE (com Responsável de Segurança) |
| Documentos de referência | `../infra/modules/host-base/kamba_breakglass.py`, `../infra/modules/host-base/cloud-init.yaml.tftpl`, `../infra/ENVIRONMENTS.md` (§2.0), o bloco do KAM-259, `../docs/seguranca/revisao_independente/escopo.md` (§4, §6) |

### Contexto

Credor do KAM-074, aberto pela coordenação do lote 25 a 2026-11-27, pela decisão do fundador da mesma data sobre a revisão adversarial do KAM-259. Corresponde à L-35 do espelho privado.

O KAM-259 pôs o acesso de excepção a passar por um portão que escreve `breakglass.open` e `breakglass.close` no `audit_log`, com a impressão digital da chave autenticada. Este ticket endurece o portão: o actor de cada par vem da autenticação da sessão do `sshd`, e o portão falha fechado quando não a consegue confirmar. Verifica-o também num *host* real, que o KAM-259 não tinha.

### Objectivo

A impressão digital de cada par `breakglass.open`/`breakglass.close` vem da autenticação da sessão do `sshd`, confirmada pelo portão antes de escrever, e isso fica provado num *host* de `staging`.

### Critérios de Aceitação

- [ ] Antes de escrever, o portão confirma que a identidade a registar vem da autenticação da sessão do `sshd` que o invocou. Se não o conseguir confirmar, sai sem escrever e sem *shell* (falha fechada).
- [ ] Um ensaio no *host* de `staging` (KAM-077) repete os casos de falha fechada do ensaio local deste ticket. O mesmo ensaio prova que a abertura normal continua a escrever as duas linhas.
- [ ] Fica escrito no bloco o que a confirmação lê do sistema, com o comando que o mediu no *host*. O que não se medir fica NÃO VERIFICADO, e a caixa fica por marcar.
- [ ] As duas linhas de uma chave de ensaio continuam a mostrar-se com o comando que o `../docs/seguranca/revisao_independente/escopo.md` §4 dá ao revisor do KAM-074.
- [ ] Nenhum segredo, chave ou endereço de máquina em ficheiro versionado.

### Detalhes Técnicos

- **Componentes:** o portão e o `cloud-init` do `host-base`.
- **Esquema:** nenhum.
- **Fora do âmbito:** o que a sessão pode fazer além da *shell* sem privilégios (decidido no KAM-262, implementado no KAM-263, cujas linhas por acção herdam o actor que este ticket confirma).

### Testes Requeridos

- A falha fechada do portão quando não confirma a sessão, num ensaio local que não precisa de *host*.
- O mesmo, e a abertura normal, num *host* de `staging`.

### Definition of Done

- [ ] Critérios satisfeitos, com o comando de cada medição registado.
- [ ] O OpenTofu renderiza `staging` e `prod`, e o programa embutido é igual byte a byte ao versionado.

### Handoff para Claude Code

```text
És o executor do ticket KAM-261 da KAMBÁ (o portão do break-glass endurecido e verificado num host).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-259 e KAM-261), infra/ENVIRONMENTS.md §2.0 e infra/modules/host-base/.
Objectivo: o actor de cada registo de break-glass vem da autenticação da sessão do sshd, confirmada pelo portão; falha fechada quando não a confirma.
Regras: sem esquema novo; o que não se medir num host fica NÃO VERIFICADO; o texto público não descreve como contornar o portão.
Testes: a falha fechada e a abertura normal, localmente e num host de staging.
```

---

## KAM-262 — O que uma sessão de *break-glass* pode fazer além da *shell*: opções para o fundador decidir antes da revisão independente

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | spike |
| Prioridade | P0 |
| Estimativa | S |
| Dependências | KAM-259 |
| Bloqueia | KAM-074, KAM-263 |
| Responsável sugerido | Responsável de Segurança (decisão do fundador) |
| Documentos de referência | o bloco do KAM-259, `../infra/ENVIRONMENTS.md` (§2.0), `../docs/seguranca/revisao_independente/escopo.md` (§2, áreas 6 e 14; §4, acesso A5; §6), `../docs/seguranca/revisao_independente/relatorio.md` (ensaio E6), `../docs/tecnica/08_Seguranca_Conformidade.md` (§3.3) |

### Contexto

Credor do KAM-074, aberto pela coordenação do lote 25 a 2026-11-27, pela decisão do fundador da mesma data: um ticket para desenhar já. Desenha e não implementa.

O KAM-259 abre uma *shell* sem privilégios na conta `breakglass`. Não está decidido se a sessão pode, além disso, usar o `sudo`, o `docker` ou outra via para agir sobre os serviços do *host*. O revisor do KAM-074 precisa dessa resposta para as áreas 6 e 14.

### Objectivo

Levar ao fundador as opções, com prós e contras, para que decida antes de o revisor começar.

### Critérios de Aceitação

- [x] Ficam escritas pelo menos três opções, uma delas manter só a *shell* sem privilégios. Para cada uma:
  - o que a sessão passa a poder fazer;
  - o que fica registado no `audit_log` e o que não fica;
  - o risco que acrescenta;
  - o custo de implementação;
  - o que o revisor testa nas áreas 6 e 14.
- [x] A recomendação da coordenação vem marcada como recomendação, com as perguntas que só o fundador responde. O executor não escolhe nenhuma opção.
- [x] A decisão do fundador fica registada na secção «Decisões do fundador» deste bloco, com data e autor.
- [x] Se a decisão pedir implementação, o credor abre-se como ticket, com dependências e arestas no KAM-074. Se não pedir, o `escopo.md` §6 diz o que ficou decidido.
- [x] Nenhum texto público descreve como contornar o portão ou o `audit_log`.

### Detalhes Técnicos

- **Componentes:** nenhum de software. O artefacto é o texto das opções, neste bloco ou num documento de `../docs/seguranca/` que este bloco aponte.
- **Fora do âmbito:** a implementação da opção escolhida, e o endurecimento do portão (KAM-261).

### Testes Requeridos

- Nenhum ensaio de código. A verificação é ler cada opção contra o `../infra/ENVIRONMENTS.md` §2.0 e o `../docs/tecnica/08` §3.3.

### Definition of Done

- [x] Critérios satisfeitos, com a decisão do fundador registada.
- [x] O pacote do revisor (`../docs/seguranca/revisao_independente/escopo.md`) aponta a decisão.

### Opções para o fundador

Escritas a 2026-11-27 sobre a `publico/main` em `b81c439c`, para o fundador decidir. Foram escritas
antes da decisão, que está em «Decisões do fundador», abaixo. Descrevem propriedades a ter, não a forma de as pôr à prova. O que fica por
endurecer no portão é do KAM-261 (a L-35 do espelho privado) e não entra aqui.

**De onde se parte.** São factos lidos nos ficheiros. Nenhum foi medido num *host*, porque
nenhum existe (o KAM-077 é o primeiro):

- **A conta.** A conta `breakglass` não tem grupos, nem `sudo` nem `docker`. O único `sudo` dela
  é o do próprio portão, sem argumentos variáveis
  ([`../infra/modules/host-base/cloud-init.yaml.tftpl`](../infra/modules/host-base/cloud-init.yaml.tftpl),
  secção 5). O mesmo ficheiro lembra que estar no grupo `docker` é ser root por outro nome.
- **O acesso por ambiente.**
  - Em `prod` a lista de chaves de administração está vazia
    ([`../infra/envs/prod/main.tf`](../infra/envs/prod/main.tf)), e o *break-glass* é o único
    acesso humano previsto.
  - Em `staging` a equipa entra pela conta de administração.
  - O acesso de excepção é **o mesmo nos dois** ([`../infra/ENVIRONMENTS.md`](../infra/ENVIRONMENTS.md)
    §2.0). Foi essa igualdade que deixou o `acesso.modo` de `staging` como estava.
- **O revisor.** O critério 2 do KAM-259, satisfeito, faz passar quem não é da equipa (o revisor
  do KAM-074) pelo caminho auditado. Dar-lhe acesso por outra via reabre esse critério.
- **O que fica escrito.**
  - Cada sessão deixa hoje duas linhas no `audit_log`, `breakglass.open` e `breakglass.close`.
  - Em claro vão o actor (a impressão digital da chave), o ambiente e o *host*. A sessão, a
    razão e o prazo entram só pelo `payload_hash`, que é um resumo e não se lê sem o original.
  - O que se faz dentro da sessão não fica registado em lado nenhum.
- **A falha fechada.** A sessão só abre depois de a base aceitar a linha de abertura. Com a base
  em baixo, nenhuma das opções abaixo abre sessão.
- **O que o doc 08 pede.** O
  [`../docs/tecnica/08_Seguranca_Conformidade.md`](../docs/tecnica/08_Seguranca_Conformidade.md)
  §6 pede, para o *break-glass*, o registo de quem e do âmbito. O §3.3, regra (5), diz que o
  acesso humano a produção é *break-glass* com registo e não usa o `kamba_batch`.
- **O acesso A5.** O A5 do pacote do revisor é uma *shell* num contentor sem privilégios, a
  simular o compromisso de um serviço. Serve a área 6 e o ensaio E6, e só vale com a aprovação
  do Responsável de Segurança. A rotação dos segredos de `staging` no fim é *proposta*
  ([`../docs/seguranca/revisao_independente/escopo.md`](../docs/seguranca/revisao_independente/escopo.md)
  §4).
- **As áreas do revisor.** Nenhuma das áreas do `escopo.md` §2 trata do próprio acesso
  privilegiado. A área 6 é a dos segredos e a 14 a da rede de entrada. Os ensaios do portão
  ficam abaixo como «fora das duas» (pergunta 5).

**O que as opções 1 a 3 mantêm.**
- A falha fechada.
- O fecho registado.
- O prazo obrigatório, de sete dias no máximo.
- A entrada só pelo túnel.
- O portão endurecido pelo KAM-261.
- A conta fora do grupo `docker` e sem `sudo` livre.

A opção 4 não mantém estas propriedades, e di-lo.

#### Opção 1 — só a *shell* sem privilégios (o estado actual)

- **O que a sessão pode fazer:** o que um utilizador sem grupos faz no *host*. Lê o que é
  legível por todos e corre programas sem privilégio. Não vê os contentores, não lê os logs
  deles e não reinicia nada.
- **O que fica no `audit_log`:** a abertura e o fecho, como hoje. Não ficam os comandos. O
  âmbito é um só, a *shell* sem privilégios, e é a própria conta que o fixa.
- **Risco que acrescenta:** nenhum. Mas deixa duas lacunas:
  - Em `prod`, um incidente que peça para agir sobre um serviço não tem caminho auditado. Resta
    a consola do fornecedor, que não escreve no `audit_log` e fica fora do que a regra (5) do
    doc 08 §3.3 descreve (pergunta 4).
  - O revisor não faz o A5. O E6 corre sem uma *shell* num contentor, e o A5 fica `não testado`
    com essa razão.
- **Custo:** nenhum código. Só o `escopo.md` §6 a apontar a decisão, e o A5 do §4 reescrito.
- **O que o revisor testa:**
  - na área 6, que a sessão não lê nenhum segredo do *host* nem do ambiente de um serviço;
  - na área 14, que a conta só entra pelo túnel e só pelo portão;
  - fora das duas, a falha fechada e o fecho.

#### Opção 2 — a *shell*, mais um conjunto fechado de acções de operação

- **O que a sessão pode fazer:** além da *shell*, um conjunto fechado de acções, por um comando
  fixo que o portão controla.
  - **Leitura:** ver o estado dos serviços e ler os logs de um serviço.
  - **Operação:** reiniciar um serviço.
  - Pode ficar só a leitura (pergunta 2).
  - O serviço escolhe-se de uma lista fechada, e nenhuma acção aceita argumentos livres.
  - A lista fecha-se no ticket credor, com o Responsável de Segurança.
- **O que fica no `audit_log`:** a abertura e o fecho. O registo das acções depende da pergunta 3:
  - **(a)** Uma linha por acção, escrita antes de a acção correr, com falha fechada. A acção e
    o serviço vão no resumo da linha, como a razão vai hoje.
  - **(b)** Só o perfil da sessão, dentro do resumo da abertura, e as acções no diário do
    *host*. No `audit_log` fica um resumo, que só se confere contra o original. O diário vive
    no próprio *host* e não está encadeado.

  O que a sessão faz na *shell*, fora das acções, continua sem registo.
- **Risco que acrescenta:**
  - Cada acção é código que corre como root, e o comando fixo é uma superfície nova do portão.
  - Reiniciar um serviço de `prod` tem efeito no cliente. A leitura não tem.
  - Ler os logs de `prod` é acesso a dados de operação. O lint dos logs cobre o código da
    KAMBÁ, mas não os logs dos serviços de terceiros. Uma lista com algum deles pede essa
    verificação à parte (área 12).
  - Com (b), o que se fez numa sessão prova-se só pelo *host*.
- **Custo:**
  - Código no portão, no `sudoers` e no `cloud-init`, com ensaios: um ticket credor de tamanho
    M, aberto na decisão.
  - Com (a), uma acção nova no domínio do `audit_log`. É uma migração e uma emenda ao
    dicionário, e o credor espera pela vaga de migração. Com (b), não há esquema.
  - O que só existe num *host* fica NÃO VERIFICADO até ao KAM-077, como no KAM-259.
- **O que o revisor testa:**
  - na área 6, o que testa na opção 1, e que a saída de nenhuma acção traz segredos;
  - na área 14, o que testa na opção 1;
  - fora das duas, que nenhuma acção sai da lista fechada e, com (a), que uma acção sem a sua
    linha não corre.

#### Opção 3 — a opção 2, mais a entrada num contentor sem privilégios

- **O que a sessão pode fazer:** o mesmo que na opção 2, e mais uma acção: abrir uma *shell*
  dentro de um contentor da lista fechada.
  - Entra como o utilizador sem privilégios do serviço.
  - Não ganha privilégios nem montagens nem redes.
  - A lista não inclui a base, pela regra (5) do doc 08 §3.3 e pelo A3 do pacote (na base, só o
    papel da aplicação, sem superutilizador).
  - O prazo e o fim da sessão valem também dentro do contentor. É propriedade a exigir, e fica
    NÃO VERIFICADA até haver *host*.

  É o A5 do pacote do revisor, feito pela própria sessão auditada.
- **O que fica no `audit_log`:** o mesmo que na opção 2. A entrada no contentor regista-se como
  as outras acções, mas o que se faz dentro dele não fica registado.
- **Risco que acrescenta:**
  - Dentro do contentor, a sessão vê o que o serviço vê, incluindo as credenciais e a rede dele.
    É o que o A5 simula.
  - Em `prod` daria a uma pessoa as credenciais de um serviço. É por isso que a pergunta 1
    admite ligar esta acção só a algumas chaves.
- **Custo:**
  - O credor da opção 2, com mais uma acção e o ensaio de que a entrada não dá privilégio
    acrescido. Continua M.
  - Não pede esquema além do da pergunta 3.
  - Precisa do *compose* de `staging` num *host* (KAM-077) para ser medido.
- **O que o revisor testa:**
  - na área 6, o E6 de dentro do contentor (o que um serviço comprometido extrai), e que a
    entrada não dá mais do que o serviço tem;
  - na área 14, o que testa na opção 1;
  - fora das duas, que a entrada não chega à base nem a contentor fora da lista.

#### Opção 4 — `sudo` amplo, com o registo da sessão

- **O que a sessão pode fazer:** tudo o que o root do *host* faz.
- **O que fica no `audit_log`:** a abertura. Os comandos ficariam numa gravação da sessão,
  enviada para fora do *host*. Essa gravação não existe e a ferramenta está por escolher (NÃO
  VERIFICADO).
- **Risco que acrescenta:**
  - Com root, a sessão tem sobre o *host* o poder do administrador, incluindo sobre o próprio
    portão e sobre a base onde o `audit_log` vive.
  - Deixam de estar garantidos o fecho registado, o prazo e o registo do que se faz a seguir.
    A prova passa a depender só de registos fora do *host*, e nenhum existe hoje. O envio da
    âncora do `audit_log` para fora do *host* é do KAM-079.
  - Uma chave de *break-glass* comprometida passa a valer root. Um segundo factor, ou a
    aprovação de uma segunda pessoa, reduziria isto (o doc 08 §5 pede MFA para acesso humano).
- **Custo:**
  - O `sudo`, a gravação da sessão e o envio para fora do *host*, com o segundo factor se o
    fundador o quiser.
  - Um ticket credor de tamanho L, que depende de haver um destino fora do *host* (KAM-079).
  - Sem esquema, a não ser que se queira o âmbito em linha própria.
- **O que o revisor testa:**
  - na área 6, que a gravação não guarda segredos em claro;
  - na área 14, o que testa na opção 1;
  - fora das duas, que nenhuma sessão corre sem gravação;
  - o caminho da gravação para fora do *host* é *egress* (área 10).

#### Lado a lado

| | 1 | 2 | 3 | 4 |
|---|---|---|---|---|
| Agir sobre um serviço | não | lista fechada | lista fechada, e entrar num contentor que não seja a base | tudo |
| O A5 pela sessão auditada | não (`não testado`) | não (`não testado`) | sim | sim |
| Acções no `audit_log` | — | (a) uma linha por acção, ou (b) o perfil, por resumo | como a 2 | não: gravação fora do *host* |
| Esquema | nenhum | só com (a) | só com (a) | só com o âmbito em linha própria |
| Credor | nenhum | M | M | L, depois do destino fora do *host* (KAM-079) |
| Incidente em `prod`, com a base de pé | consola do fornecedor | as acções da lista | as acções da lista | tudo, se a gravação existir |
| Incidente em `prod`, com a base em baixo | consola do fornecedor | consola do fornecedor | consola do fornecedor | consola do fornecedor |

#### Recomendação da coordenação

> **Recomendação** (não é decisão; o fundador escolhe): a **opção 3, com as acções por perfil de
> chave**, e a resposta **(a)** à pergunta 3.
>
> - **O mecanismo é o mesmo nos dois ambientes**, como o §2.0 da matriz diz.
> - **Cada chave da lista declara o seu perfil**, como a lista de chaves já é declarada por
>   ambiente.
>   - A chave do revisor, em `staging`, recebe só a entrada em contentor. É o mínimo para o A5,
>     sem ler logs nem reiniciar.
>   - As chaves de operação recebem as acções da opção 2, sem a entrada em contentor.
> - **Assim:**
>   - o revisor faz o A5 pela sessão auditada, como o critério 2 do KAM-259 pede;
>   - um incidente em `prod` com a base de pé tem caminho auditado para as acções que se
>     esperam, sem dar a uma pessoa as credenciais de um serviço e sem root;
>   - a linha por acção cumpre o «âmbito» do doc 08 §6 dentro do próprio `audit_log`, com a
>     mesma falha fechada da abertura.
> - **Fica de fora a opção 4.** Tira ao portão o que lhe dá valor, e a prova dependeria de um
>   registo fora do *host* que ainda não existe.
> - **Custo.** Um ticket credor M, com uma vaga de migração, que bloqueia o KAM-074. O §2.0 da
>   matriz ganha os perfis.
> - **O que fica por rever.** O revisor nunca entra em `prod`, e por isso não exerce o perfil de
>   operação. Revê o código, que é o mesmo nos dois ambientes.

#### Perguntas que só o fundador responde

1. **Que opção?** A 1, a 2, a 3 ou a 4. Se for a 3, a entrada em contentor fica ligada ao perfil
   de cada chave, como a recomendação propõe, ou vale para todas as sessões?
2. **Se for a 2 ou a 3, o que entra nas acções de operação?** Só a leitura (estado e logs), ou
   também o reinício de um serviço?
3. **Se for a 2 ou a 3, como se registam as acções?**
   - **(a)** Uma linha por acção no `audit_log`, com falha fechada. Pede migração.
   - **(b)** Só o perfil, dentro do resumo da abertura, e as acções no diário do *host*. Não
     pede esquema.
4. **E um incidente em `prod` que a opção escolhida não cubra?** É o caso da base em baixo, em
   todas as opções, ou de um caso fora da lista. Aceita-se a consola do fornecedor como último
   recurso, fora do `audit_log` e fora da regra (5) do doc 08 §3.3, com um registo escrito
   depois fora do `audit_log`? Ou pede-se outra via?
5. **O próprio portão entra no âmbito do revisor como área nova do `escopo.md` §2?** Nenhuma
   das catorze áreas trata do acesso privilegiado. Sem área nova, os ensaios marcados acima
   como «fora das duas» ficam com o KAM-261.

### Decisões do fundador

| Data | Autor | Pergunta | Decisão |
|---|---|---|---|
| 2026-11-27 | O fundador (respondida no chat da coordenação, e trazida por ela) | 1. Que opção? E, se for a 3, a entrada num contentor fica ligada ao perfil de cada chave ou vale para todas as sessões? | **Opção 3, com perfil por chave**, como a recomendação. A chave do revisor, em `staging`, tem só a entrada num contentor. As chaves de operação têm as acções e não têm a entrada num contentor. **Recusadas:** a 1, a 2 sem a entrada num contentor e a 4 |
| 2026-11-27 | O fundador (respondida no chat da coordenação, e trazida por ela) | 2. O que entra nas acções de operação? | A **leitura** (o estado dos serviços e os logs de um serviço) e o **reinício** de um serviço da lista |
| 2026-11-27 | O fundador (respondida no chat da coordenação, e trazida por ela) | 3. Como se registam as acções? | **(a)**: uma linha por acção no `audit_log`, com falha fechada |
| 2026-11-27 | O fundador (respondida no chat da coordenação, e trazida por ela) | 4. Um incidente em `prod` que a opção escolhida não cubra? | A consola do fornecedor **fica aceite como último recurso** quando nenhuma opção cobre o incidente. Fica fora do `audit_log` e da regra (5) do `../docs/tecnica/08_Seguranca_Conformidade.md` §3.3, com um registo escrito depois, também fora do `audit_log` |
| 2026-11-27 | O fundador (respondida no chat da coordenação, e trazida por ela) | 5. O portão entra no âmbito do revisor como área nova? | **Sim:** a área 15 do `../docs/seguranca/revisao_independente/escopo.md` §2, o acesso de excepção |
| 2026-12-25 | O fundador (cartão de decisão na conversa do KAM-484, «Alargar o acesso excepcional») | 6. Quem pode parar as confirmações de uma loja e libertar um pagamento retido, e com que acesso? | **Alarga as decisões 1 e 2:** um terceiro perfil, `pagamentos`, em `staging` e em `prod`, só com as decisões de pagamento. Uma pessoa chega para parar; são precisas duas para libertar ou retomar, cada uma com a sua chave. Risco aceite: uma chave roubada chega a mais coisas. **Recusada:** um acesso separado, só para isto. O resto das decisões de 2026-11-27 não muda. Nada se liga em produção sem ordem dele |

A implementação, com a acção nova do domínio e a migração, vai para o credor **KAM-263**, aberto
pela coordenação neste PR. Este ticket não tem esquema.

### Verificação dos Critérios de Aceitação

Sete caixas (5 critérios e 2 linhas de DoD), **sete marcadas**. Medido no ramo
`feature/KAM-262-breakglass-opcoes` sobre a base `b81c439c`, a 2026-11-27. É um *spike* que
desenha e não implementa, pelo que nenhuma caixa pede ensaio de código.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Pelo menos três opções, uma delas só a *shell* sem privilégios, cada uma com o que a sessão pode fazer, o que fica e não fica no `audit_log`, o risco, o custo e o que o revisor testa nas áreas 6 e 14 | **satisfeito** | A secção «Opções para o fundador», acima, tem quatro opções. A opção 1 é o estado actual. Cada uma tem os cinco campos, e a tabela «Lado a lado» resume-as. Cada opção foi lida contra o `../infra/ENVIRONMENTS.md` §2.0 e contra o `../docs/tecnica/08_Seguranca_Conformidade.md` §3.3, como os «Testes Requeridos» pedem. Uma revisão adversarial, num subagente independente, devolveu 17 achados. Os confirmados ficaram corrigidos no texto antes de ir ao fundador: a âncora fora do *host* é do KAM-079, a igualdade dos dois ambientes na matriz, o critério 2 do KAM-259, a sessão com a base em baixo, o resumo por *hash*, e a correspondência das áreas. Os dois plausíveis (o prazo dentro de um contentor e a exclusão da base) entraram como propriedades a exigir | — |
| 2 | A recomendação marcada como tal, com as perguntas que só o fundador responde, sem o executor escolher | **satisfeito** | O bloco «Recomendação da coordenação» começa por «**Recomendação** (não é decisão; o fundador escolhe)». Seguem-se cinco perguntas. O texto que foi ao fundador está no *commit* `57698c23` e não escolhia nenhuma opção | — |
| 3 | A decisão do fundador registada em «Decisões do fundador», com data e autor | **satisfeito** | A secção acima: cinco linhas de 2026-11-27, uma por pergunta, com o autor «o fundador (respondida no chat da coordenação, e trazida por ela)» e as opções recusadas | — |
| 4 | Se a decisão pedir implementação, o credor abre-se como ticket, com dependências e arestas no KAM-074 | **satisfeito** | O **KAM-263**, abaixo, é o menor número livre. Foi medido a 2026-11-27 pelo §4 da `publico/main` em `b81c439c` (o maior era o 262), pelo `gh pr list` (nenhum PR aberto) e pelo `git ls-remote` (nenhum ramo com o 263). Depende do KAM-259 e do KAM-262 e bloqueia o KAM-074. As arestas recíprocas estão nas `Dependências` do KAM-074 (EPIC-07 e §4 do INDICE) e no `Bloqueia` do KAM-259 e deste bloco. Em `python -m lint_backlog --root .. check`, conforme, com 263 linhas no §4 | — |
| 5 | Nenhum texto público descreve como contornar o portão ou o `audit_log` | **satisfeito** | As opções descrevem propriedades a ter, e não a forma de as pôr à prova. O que fica por endurecer no portão é citado só como «a L-35 do espelho privado». A revisão adversarial procurou esse defeito e não o encontrou. A correcção da âncora retirou a afirmação sem a trocar por uma descrição da fraqueza. O texto novo do KAM-263 e do `escopo.md` passou por uma segunda revisão adversarial, num subagente independente, sobre o *diff* desde `57698c23`. Ela não encontrou nenhum texto que descreva como contornar o portão. Os achados de cobertura que levantou estão corrigidos no KAM-263: o perfil de revisão só em `staging`, o actor das linhas de acção, a porta da `0093`, e o comando do revisor alargado às linhas das acções | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com a decisão do fundador registada | **satisfeito** | Os cinco acima, e as «Decisões do fundador» | — |
| 2 | O pacote do revisor aponta a decisão | **satisfeito** | O [`../docs/seguranca/revisao_independente/escopo.md`](../docs/seguranca/revisao_independente/escopo.md) foi actualizado em três secções. O §2 ganha a área 15 (o acesso de excepção). O §4 reescreve o A5, que passa a ser feito pela sessão auditada, com o perfil de revisão. O §6 diz que a decisão está tomada e que a implementação é do KAM-263. É a versão 0.5 | — |

### Handoff para Claude Code

```text
És o executor do ticket KAM-262 da KAMBÁ (o que uma sessão de break-glass pode fazer além da shell).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-259 e KAM-262), infra/ENVIRONMENTS.md §2.0 e docs/seguranca/revisao_independente/escopo.md.
Objectivo: opções com prós e contras para o fundador decidir; este ticket desenha e não implementa.
Regras: não escolhes; a decisão é do fundador e chega pela coordenação; nada público descreve como contornar o portão.
Testes: nenhum de código.
```

---

## KAM-263 — As acções da sessão de *break-glass* por perfil de chave: leitura, reinício e entrada num contentor, cada uma com a sua linha no `audit_log`

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P0 |
| Estimativa | M |
| Dependências | KAM-259, KAM-262 |
| Bloqueia | KAM-074, KAM-308 |
| Responsável sugerido | Plataforma/SRE (com Responsável de Segurança) |
| Documentos de referência | o bloco do KAM-262 («Opções para o fundador» e «Decisões do fundador»), `../infra/modules/host-base/kamba_breakglass.py`, `../infra/modules/host-base/cloud-init.yaml.tftpl`, `../infra/ENVIRONMENTS.md` (§2.0), `../db/migrations/versions/0093_breakglass_auditado.py`, `../docs/seguranca/revisao_independente/escopo.md` (§2, área 15; §4, acesso A5) |

### Contexto

Credor do KAM-074, aberto no PR do KAM-262 pela decisão do fundador de 2026-11-27, registada no
bloco do KAM-262. A decisão é a opção 3, com perfil por chave: acções de leitura e de reinício,
uma linha por acção no `audit_log`.

O KAM-259 abre uma *shell* sem privilégios na conta `breakglass`. Este ticket acrescenta-lhe as
acções que o fundador decidiu. Cada chave tem um perfil, e cada acção deixa a sua linha antes
de correr.

### Objectivo

Que cada chave de *break-glass* declare o seu perfil, e que a sessão dessa chave só possa fazer
as acções do perfil, cada uma registada no `audit_log` antes de correr.

### Critérios de Aceitação

- [x] **O perfil.** Cada chave da lista de *break-glass* de um ambiente declara o seu perfil,
  de um conjunto fechado:
  - o de **revisão**, só com a entrada num contentor, e só na lista de `staging`;
  - o de **operação**, com a leitura (o estado dos serviços e os logs de um serviço) e com o
    reinício de um serviço, sem a entrada num contentor.

  Uma chave de revisão na lista de `prod` é recusada: o OpenTofu não a renderiza, e o portão não
  lhe abre sessão. Uma chave sem perfil válido também não abre sessão (falha fechada; *proposta*,
  a confirmar com o Responsável de Segurança).
- [x] **O comando.** As acções correm por um comando fixo que o portão controla, sem argumentos
  livres, sobre os serviços de uma lista fechada. A lista fecha-se com o Responsável de
  Segurança, e a da entrada num contentor não inclui a base. A conta continua fora do grupo
  `docker` e sem `sudo` livre.
- [x] **O registo.** Cada acção, incluindo a entrada num contentor, escreve uma linha no
  `audit_log` antes de correr. Se a escrita falhar, a acção não corre (falha fechada).
  - O actor de cada linha é o da sessão aberta, e não vem do pedido da acção.
  - A acção e o serviço vão no resumo, com o identificador da sessão, e o bloco diz onde fica o
    original que confere o resumo.
- [x] **O esquema.** A acção nova entra numa migração própria, na vaga seguinte à última revisão
  da `main` (hoje a `0093`), com a emenda ao dicionário. Entra no domínio de `audit_log.action`
  e também na porta `breakglass_registar` e na política que a acompanha, que hoje só aceitam as
  duas acções da `0093`. O nome da acção propõe-se no dicionário antes de entrar no código.
- [x] **A entrada num contentor.** A sessão entra como o utilizador sem privilégios do serviço,
  sem privilégios, montagens nem redes acrescidas. O prazo e o fim da sessão valem também dentro
  do contentor.
- [x] **Os ensaios.** Contra um PostgreSQL real, provam:
  - a falha fechada de cada acção, incluindo a entrada num contentor;
  - a recusa de uma acção fora do perfil;
  - a recusa de um contentor fora da lista;
  - a recusa de uma chave de revisão em `prod`.

  O que só um *host* mede fica escrito como NÃO VERIFICADO até ao KAM-077, como no KAM-259.
- [x] **O comando do revisor.** O `python db/auditoria.py breakglass --actor …` mostra também as
  linhas das acções de uma chave, e não só a abertura e o fecho. O
  `../docs/seguranca/revisao_independente/escopo.md` §4 diz que linhas o revisor vê.
- [x] **A matriz e o pacote do revisor.** O `../infra/ENVIRONMENTS.md` §2.0 ganha os perfis, com
  o `env_lint` verde. O `../docs/seguranca/revisao_independente/escopo.md` §4 aponta o perfil de
  revisão.
- [x] **Nada versionado.** Nenhum segredo, chave ou endereço de máquina em ficheiro versionado.

### Detalhes Técnicos

- **Componentes:** o portão, o `sudoers` e o `cloud-init` do `host-base`, o `audit_log`, o
  comando de `../db/auditoria.py` e a matriz de ambientes.
- **Esquema:** uma migração, com uma revisão por fundir de cada vez.
- **Ao lado do KAM-261**, que endurece o mesmo portão:
  - o KAM-261 confirma o actor da sessão, e este ticket faz cada linha de acção herdar esse
    actor;
  - este ticket não depende do resultado dele e não espera pelo *host* (*proposta* da
    coordenação, reversível);
  - os dois fundem um de cada vez, e quem funde em segundo integra.
- **Fora do âmbito:**
  - o endurecimento do portão (KAM-261);
  - a consola do fornecedor como último recurso, que o fundador aceitou fora do `audit_log`
    (bloco do KAM-262, pergunta 4).

### Testes Requeridos

- Cada acção com e sem a escrita da sua linha, contra um PostgreSQL real, incluindo a entrada num
  contentor.
- Uma chave sem perfil, uma acção fora do perfil e uma chave de revisão em `prod`, recusadas.
- A entrada num contentor sem privilégio acrescido, e um contentor fora da lista recusado.
- O comando do revisor a mostrar as linhas das acções de uma chave, e nenhuma de outra.

### Definition of Done

- [x] Critérios satisfeitos, com o comando de cada medição registado.
- [x] O OpenTofu renderiza `staging` e `prod`, e o programa embutido é igual byte a byte ao versionado.

### Decisões do fundador

| Data | Autor | Pergunta | Decisão |
|---|---|---|---|
| 2026-12-05 | O fundador (respondida no chat da coordenação, e trazida por ela) | 1. As duas listas de serviços do critério 2 ficam como estão no PR? | **Aprovadas como estão.** A de operação tem os catorze serviços da própria KAMBA, do `gwy` ao `offboarding-dados`. A da entrada num contentor tem `gwy`, `agr`, `com` e `idx`, só em `staging`. As listas deixam de ser *proposta* e não esperam pelo Responsável de Segurança |
| 2026-12-05 | O fundador (respondida no chat da coordenação, e trazida por ela) | 2. O que faz o fecho de uma sessão de revisão dentro dos contentores em que ela entrou? | **O portão reinicia cada contentor em que ela entrou.** Cada reinício tem a sua linha no `audit_log`, escrita antes, com falha fechada como as outras acções. Implementa-se neste ticket |
| 2026-12-05 | O fundador (respondida no chat da coordenação, e trazida por ela) | 3. O que a revisão adversarial deixou por resolver fora do âmbito deste ticket vai para o espelho privado? | **Sim.** O registo é da coordenação, e nenhum texto público o descreve |
| 2026-12-05 | O fundador (respondida no chat da coordenação, e trazida por ela) | 4. O que se faz ao achado da revisão adversarial sobre o reinício no fecho? | **Vai ao espelho privado**, e nenhum texto público o descreve. O remédio é o **KAM-308**, aberto neste PR: ligações à base reservadas ao papel do portão e um registo local, só root, dos serviços que o fecho deixou por reiniciar |
| 2026-12-05 | O fundador (respondida no chat da coordenação, e trazida por ela) | 5. A falha fechada do reinício no fecho mantém-se? | **Mantém-se.** Sem a linha `breakglass.action`, esse serviço não reinicia, e o fecho sai com o código 71 |

### Verificação dos Critérios de Aceitação

Onze caixas (9 critérios e 2 linhas de DoD), **onze marcadas**. Medido no ramo
`feature/KAM-263-breakglass-por-perfil` sobre a base `e88d5b58`, a 2026-12-05, com o PostgreSQL
18.6 da imagem fixada levantado pelo `../db/gate_bd.py` e o OpenTofu 1.10.6 da imagem oficial.

> **Onde isto vale.** O ambiente de `prod` continua o *compose* de produção num *host* do
> `host-base`, e o ambiente de validação em k3s não serve o acesso de excepção (linha (o) do
> [`../docs/adr/ADR-L013-ambiente-de-validacao.md`](../docs/adr/ADR-L013-ambiente-de-validacao.md),
> «Só a equipa»; a revisão do KAM-074 não usa esse ambiente). Por isso a letra deste bloco
> mantém-se: o reinício e a entrada são sobre contentores do *compose* de um *host* do
> `host-base`, e nada do k3s muda.
>
> **O que só um *host* mede.** O núcleo do portão, a escrita pelo `psql` do contentor da base e
> a entrada num contentor (contra o contentor da base do ensaio) estão ensaiados. O `sshd`, o
> `sudo`, o `systemd-run`, o *scope* por onde uma acção encontra a sua sessão, o *compose* dos
> serviços e o fim da sessão dentro de um contentor **não foram verificados**, porque nenhum
> *host* existe; o primeiro é o KAM-077. O reinício no fim de uma sessão de revisão também
> fica por medir num *host*: os ensaios provam a ordem e a falha fechada contra a base, e não o
> `docker restart` do *compose*.
>
> **O segundo *commit* da decisão de 2026-12-05.** As listas, o reinício no fecho e esta secção
> foram medidos outra vez no mesmo ramo, a 2026-12-05. Uma revisão adversarial independente do
> que mudou deu um achado bloqueante e três importantes. Estão corrigidos ou entregues à
> coordenação, como a decisão 3 manda.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | O perfil: cada chave declara o seu, de um conjunto fechado; revisão só em `staging`; uma chave de revisão em `prod` recusa-se no OpenTofu e no portão; uma chave sem perfil válido não abre sessão | **satisfeito** | A lista `chaves_ssh_de_breakglass` do [`../infra/modules/host-base/variables.tf`](../infra/modules/host-base/variables.tf) passa a `list(object({chave, perfil}))`, com três validações. Medido com `tofu apply` num módulo de raiz de ensaio: uma chave de revisão em `prod` sai com «o perfil de revisao so existe em staging», e um perfil `admin` com «cada chave de break-glass tem o perfil operacao ou revisao». No *host*, o perfil fica em `/etc/kamba/breakglass-perfis`, só de root, e o portão confere-o pela impressão digital, como o actor (`perfil_da_chave`; `test_o_perfil_da_chave_e_o_da_sua_linha`: sem linha, dois perfis, perfil desconhecido e linha curta recusam). O portão recusa antes de escrever: `test_uma_chave_de_revisao_em_prod_nao_abre_sessao`, `test_uma_chave_sem_perfil_nao_abre_sessao`, e os casos `sem-perfil`, `perfil-desconhecido` e `revisao-em-prod` de `test_um_pedido_invalido_nao_escreve_nem_abre`, todos com saída 64, sem *shell* e sem linha. O perfil e o actor só se lêem numa sessão aberta a partir do *login* do `sshd`: chamada de dentro de uma sessão, ou de outro sítio da árvore de *cgroups*, a abertura recusa antes de ler a chave (`de_um_login`; `test_a_sessao_so_abre_a_partir_de_um_login`, NÃO VERIFICADO num *host*). O perfil entra no resumo da abertura (o âmbito, `../docs/tecnica/08` §6). A falha fechada da chave sem perfil é *proposta* do bloco, a confirmar com o Responsável de Segurança | — |
| 2 | O comando: comando fixo do portão, sem argumentos livres, sobre uma lista fechada que se fecha com o Responsável de Segurança; a da entrada sem a base; a conta fora do `docker` e sem `sudo` livre | **satisfeito** | O mecanismo está: o `sudoers` enumera cada acção por extenso (`Cmnd_Alias KAMBA_BREAKGLASS_ACCOES`, gerado pelo [`../infra/modules/host-base/main.tf`](../infra/modules/host-base/main.tf)), sem coringa e sem `env_keep` (`test_o_sudoers_tem_as_accoes_do_portao_e_nenhum_coringa`, que cruza o módulo com o portão). O portão confere outra vez a acção, o perfil e o serviço (`test_um_servico_fora_da_lista_recusa_sem_escrever`, oito casos). A base fica fora da entrada nos dois lados: a validação do módulo (medida: «a entrada num contentor nunca inclui a base») e o portão, mesmo com a lista do *host* a trazê-la (caso `a-base`; `test_a_base_fica_fora_da_entrada_nos_dois_lados`). Em `prod` a lista da entrada é vazia e o `sudoers` não tem nenhuma entrada (medido no render). A conta continua sem grupos. As duas listas (`servicos_de_operacao` e `servicos_de_contentor`) fecharam-se pela decisão do fundador de 2026-12-05, que as aprovou como estavam, em vez do Responsável de Segurança («Decisões do fundador», acima): os catorze serviços da própria KAMBA, e a entrada em `gwy`, `agr`, `com` e `idx`. As `description` do módulo dizem-no | — |
| 3 | O registo: cada acção escreve a sua linha antes de correr, com falha fechada; o actor é o da sessão aberta; a acção e o serviço no resumo, com o identificador da sessão, e o bloco diz onde fica o original | **satisfeito** | `test_cada_accao_escreve_a_sua_linha_antes_de_correr` (as quatro acções, nos dois perfis): uma ligação nova vê `breakglass.open` e `breakglass.action` confirmadas antes de a acção correr. Falha fechada de cada acção, contra a base: `test_sem_a_escrita_nenhuma_accao_corre` (o `EXECUTE` revogado), `test_pelo_psql_do_contentor_uma_recusa_fecha_cada_accao` (o transporte do *host*) e `test_sem_base_nenhuma_accao_corre`: saída 69 e a acção nunca chamada. O actor: a acção não recebe actor nenhum; lê o estado que o portão guardou depois da abertura, pelo identificador da sessão, que no *host* vem do *scope* em que o processo corre, pelo caminho inteiro de cada hierarquia do systemd (`sessao_do_cgroup`; `test_a_sessao_vem_do_scope` recusa o mesmo nome noutro ramo da árvore e abaixo do *scope*); `test_o_actor_de_cada_accao_e_o_da_sua_sessao` abre duas sessões ao mesmo tempo e chega a cada uma pelo *scope* e pelo estado publicado (`accao_de_dentro`, o caminho do *host*), e `test_sem_a_linha_de_abertura_nao_ha_estado_para_as_accoes` prova que sem a abertura não há estado. **O original do resumo** é `["accao", sessão, actor, ambiente, host, acção, serviço]`, em JSON compacto e UTF-8 (`resumo_da_accao`; `test_o_resumo_da_accao_e_o_da_receita_do_revisor` calcula-o sem o portão): o identificador da sessão é o que o portão mostra a quem a abre, e que fica com quem pediu (para o revisor, no `relatorio.md` §2 do KAM-074); o resto está em claro na linha ou é de listas fechadas | — |
| 4 | O esquema: migração própria na vaga seguinte, com a emenda ao dicionário; a acção no domínio, na porta e na política; o nome proposto no dicionário antes do código | **satisfeito** | O nome `breakglass.action` entrou primeiro no dicionário: emenda 1.165, §3.2 (a vigésima terceira) e §3.87 (uma linha nova; a porta e a política com as três). A revisão é a [`../db/migrations/versions/0099_breakglass_por_perfil.py`](../db/migrations/versions/0099_breakglass_por_perfil.py), sobre a `0098`, a última da `main` (confirmado na base: `alembic upgrade head` termina na `0099`). `CREATE OR REPLACE` da porta e `ALTER POLICY`, sem papel nem privilégio novos (`test_a_politica_aceita_as_tres_e_so_as_tres`, `test_escreve_as_tres_accoes_na_cadeia_de_plataforma`). A descida recusa com uma linha da acção e, sem ela, desce à `0093` com o `EXECUTE` intacto e volta (`TestDowngradeDaAccao`) | — |
| 5 | A entrada num contentor: como o utilizador sem privilégios do serviço, sem privilégios, montagens nem redes acrescidas; o prazo e o fim da sessão valem dentro do contentor | **satisfeito** | O comando é `docker exec -i [-t] -u <utilizador do serviço> -e <marca da sessão> <contentor> /bin/sh` e mais nada (`test_a_entrada_nao_acrescenta_nada`); o utilizador lê-se do contentor, e o vazio, o `root` e o zero, em qualquer grafia, como utilizador ou grupo, recusam-se. Medido de verdade contra o contentor da base do ensaio: `test_entra_como_o_utilizador_do_servico_sem_capacidades` dá uid e gid 999 e as capacidades efectivas, permitidas, herdáveis e ambiente a zero; `test_o_contentor_que_corre_como_root_recusa_a_entrada`. O prazo: a entrada corre com o tempo que falta à sessão; no fim dela, ou no prazo, o portão termina os processos com a marca da sessão e a descendência deles (`terminar_na_sessao`, ensaiado sobre um `/proc` de ensaio). **O fim da sessão, pela decisão do fundador de 2026-12-05:** a entrada anota primeiro o serviço no estado da sessão, só de root, e sem a anotação não entra (`test_sem_a_anotacao_nao_se_entra`). A anotação é uma linha por serviço, e uma leitura acima do tecto recusa em vez de cortar. No fecho, ou no prazo, o portão ignora os sinais do terminal, termina os processos marcados e depois reinicia cada serviço anotado, com todos os contentores dele, um a um, sem conferir o prazo, pelo mesmo `Correr` da acção `reiniciar` (`fim_do_host`, `fim_da_sessao`, `reiniciar_no_fecho`; `test_o_fim_do_host_cala_os_sinais_antes_de_tudo`). O reinício pára os processos; não devolve o contentor ao estado da imagem. Cada reinício escreve antes a sua linha `breakglass.action`, com o resumo de `["accao", sessão, actor, ambiente, host, "reiniciar", serviço]`, a acção que já existe; o domínio de `audit_log.action` não ganha valor novo. `test_o_fecho_reinicia_cada_servico_em_que_entrou_com_a_linha_antes`: duas entradas no `gwy` e uma no `agr` dão um reinício de cada, e uma ligação nova vê a linha de cada reinício confirmada antes de ele correr; a sessão fica com sete linhas, todas com o actor dela. A falha fechada, contra a base: `test_sem_a_linha_esse_reinicio_nao_corre_e_os_outros_seguem` revoga o `EXECUTE` só na primeira linha do fecho, e esse serviço não reinicia, o seguinte reinicia com a sua linha, o fecho escreve-se e a saída é 71 (`SAIDA_FIM_INCOMPLETO`), e não 0; `test_pelo_psql_do_contentor_a_linha_do_reinicio_esta_antes` mede o transporte do *host*. `test_uma_entrada_sem_linha_ainda_reinicia_no_fecho`: a anotação vem antes da linha da entrada, e o serviço reinicia mesmo que a entrada não tenha corrido. `test_com_o_terminal_fechado_e_um_sinal_o_fecho_vai_ate_ao_fim`: com cada aviso a levantar, um reinício a levar um sinal e outro a falhar, os três são tentados, cada um com a sua linha, e o fecho escreve-se. Uma sessão de operação não reinicia nada (`test_uma_sessao_de_operacao_nao_reinicia_nada`). Fora da lista da entrada, ou a base, não reinicia; o reinício corre mesmo que o terminar falhe e depois do prazo, e o estado sai sempre (cinco ensaios sem base em `TestAsPecasDasAccoes`). O `sudoers` não muda: o reinício corre no processo de root da sessão, fora do *scope*. **NÃO VERIFICADO** num *host*, até ao KAM-077: o `docker restart` do *compose* e o fim da sessão dentro do contentor | — |
| 6 | Os ensaios, contra PostgreSQL real: a falha fechada de cada acção, uma acção fora do perfil, um contentor fora da lista e uma chave de revisão em `prod`, recusados | **satisfeito** | Em [`../db/tests/test_breakglass.py`](../db/tests/test_breakglass.py): os do critério 3 para a falha fechada; `test_uma_accao_fora_do_perfil_recusa_sem_escrever` (as quatro acções contra o perfil errado, e uma acção desconhecida); `test_um_servico_fora_da_lista_recusa_sem_escrever`; `test_uma_chave_de_revisao_em_prod_nao_abre_sessao` e `test_um_estado_de_revisao_em_prod_nao_corre_accao`. Cada recusa sai com 64, sem linha e sem a acção. `python db/gate_bd.py`, corredor focado na suite: **`Ran 74`, `OK`**. **Mutações medidas à mão, 44 de 44 apanhadas** pela suite contra a base: a acção a correr antes da linha ou mesmo sem ela, sem a conferência do perfil, sem o prazo, sem a lista de operação, a base na entrada, a revisão também em `prod`, o estado publicado antes da abertura, o resumo sem o serviço, a entrada sem o `-u`, com `--privileged` ou a aceitar `root`, dois *scopes* aceites, o *scope* aceite com outra hierarquia fora dele, a abertura sem a guarda do *login*, o zero só por extenso, perfis que discordam aceites, a marca casada por substring, a varredura sem a descendência, a porta sem a acção, a descida sem a guarda e o comando do revisor sem as acções. As quinze do reinício no fecho: o fecho sem reinício, o reinício sem a linha ou antes dela, fora da lista, da base ou com o resumo de outra acção, um reinício falhado esquecido, o estado apagado antes do reinício, o reinício só se o terminar passar, o fim incompleto calado, a entrada sem anotar, sem anotador aceite, com a anotação falhada aceite ou anotada só depois da linha, e as anotações deixadas no fim. E as sete das correcções da revisão do fecho: o aviso que rebenta com o terminal fechado, o fim incompleto com saída 0, a anotação repetida, as entradas sem tecto, o fim do *host* sem calar os sinais ou a reiniciar por outra acção, e o anotador que não anota. Não entram no `../db/mutacoes.py`, como as do KAM-259 | — |
| 7 | O comando do revisor mostra também as linhas das acções de uma chave; o `escopo.md` §4 diz que linhas o revisor vê | **satisfeito** | `python db/auditoria.py breakglass --actor 'SHA256:<impressão>'` passa a ler as três acções ([`../db/auditoria.py`](../db/auditoria.py)); `test_o_comando_do_revisor_mostra_as_accoes_de_uma_chave` mostra a abertura, a entrada e o fecho de uma chave, e nenhuma linha da outra. O [`../docs/seguranca/revisao_independente/escopo.md`](../docs/seguranca/revisao_independente/escopo.md) §4 (versão 0.6) diz que linhas o revisor vê e como se confere o resumo de cada entrada | — |
| 8 | A matriz e o pacote do revisor: o §2.0 ganha os perfis, com o `env_lint` verde; o `escopo.md` §4 aponta o perfil de revisão | **satisfeito** | [`../infra/ENVIRONMENTS.md`](../infra/ENVIRONMENTS.md) §2.0, versão 1.5: a tabela dos dois perfis, as listas fechadas e a linha por acção; o `acesso.modo` dos dois ambientes não muda. `python -m env_lint --root .. lint` → **0 achados**, 11 regras; `canario` → **25 de 25** casos a morder. O `escopo.md` §4 aponta o perfil de revisão e o §6 dá o credor por implementado, à espera do *host* | — |
| 9 | Nenhum segredo, chave ou endereço de máquina em ficheiro versionado | **satisfeito** | As chaves e o perfil de cada uma são variáveis do módulo, vazias por omissão; os nomes dos serviços são os do *compose*. A segunda chave do ensaio é a pública de um par descartável, gerado para ele, cuja privada se apagou. `scan_secrets tree` → **limpo**, 3325 ficheiros seguidos pelo `git`; o do *commit* → **limpo**, os 21 ficheiros em *stage* | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando de cada medição | **satisfeito** | Os nove. Os ensaios de base correm por `python db/gate_bd.py`, com a base descartável: a suite do break-glass e as listas fechadas que a acção toca (`test_breakglass`, `test_auditoria`, `test_catalogo`, `test_privilegios`, `test_ligacao`, `test_rotacao_de_chaves`, `test_contacto_da_encomenda`, `test_canal_do_dono_schema`, `test_inventario` e `test_migracao`: **`Ran 239`, `OK`**; e, na suite `tests_isolamento`, o X-05 e o X-03/X-04: **`Ran 65`, `OK`**). O `tests` inteiro do gate 8 fica para o CI | — |
| 2 | O OpenTofu renderiza `staging` e `prod`, e o programa embutido é igual byte a byte ao versionado | **satisfeito** | OpenTofu 1.10.6: `tofu apply` sobre módulos de ensaio com uma chave de cada perfil em `staging` e uma de operação em `prod`, e `tofu console` sobre `module.host_base.cloud_init` dos módulos de raiz [`../infra/envs/staging/`](../infra/envs/staging/) e [`../infra/envs/prod/`](../infra/envs/prod/) (o `apply` desses pára antes, na saída do fornecedor pendente, à espera da D1, como já parava). Os quatro renderizam, e o programa embutido, lido do `cloud-init`, é igual byte a byte a [`../infra/modules/host-base/kamba_breakglass.py`](../infra/modules/host-base/kamba_breakglass.py). O `sudoers` de `prod` tem 29 acções e nenhuma entrada num contentor; o de `staging` tem 33, com as quatro entradas; nenhum tem coringa; o ficheiro de perfis é `0600` | — |

**Fora do âmbito, registado:**
- O endurecimento do portão é do KAM-261: as linhas por acção herdam o actor que a sessão tiver, e
  é ele que confirma esse actor.
- A consola do fornecedor como último recurso fica fora do `audit_log` (bloco do KAM-262, decisão 4).

### Handoff para Claude Code

```text
És o executor do ticket KAM-263 da KAMBÁ (as acções da sessão de break-glass por perfil de chave).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-259, KAM-261, KAM-262 e KAM-263), infra/ENVIRONMENTS.md §2.0,
infra/modules/host-base/ e db/migrations/versions/0093_breakglass_auditado.py.
Objectivo: cada chave declara um perfil; a sessão só faz as acções dele, cada uma com a sua linha no audit_log antes de correr.
Regras: falha fechada; o perfil de revisão só em staging; uma migração, na vaga seguinte; a entrada em contentor não inclui a base; o texto público não descreve como contornar o portão.
Testes: cada acção com e sem a escrita, contra PostgreSQL real; recusas fora do perfil e fora da lista.
```

---

## KAM-264 — A pilha de dev arranca e fica verde: as variáveis em falta, a base migrada e o *smoke*

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | fix |
| Prioridade | P1 |
| Estimativa | M |
| Dependências | KAM-187 |
| Bloqueia | KAM-265, KAM-266, KAM-267, KAM-268 |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../infra/compose/docker-compose.dev.yml`, `../.env.example`, `../Makefile`, `../db/bootstrap.py`, `../db/ligacao.py`, `../db/migrations/README.md`, `../db/ensaio_consumidores.py`, `../services/gwy/src/server.ts`, `../services/agr/src/kamba_agr/__main__.py`, `../tools/supply_chain/egress.py`, `../ops/secrets-inventory.yaml`, `../docs/adr/ADR-L002-injeccao-de-segredos.md` |

### Contexto

Aberto pela coordenação a 2026-11-30, a pedido do fundador: um ambiente que teste ponta a ponta no Docker, sem Meta, LLM nem facilitador reais. É o primeiro de cinco tickets (KAM-264 a KAM-268), e os outros quatro dependem dele.

O `../infra/compose/docker-compose.dev.yml` constrói, mas não fica de pé. A coordenação levantou-o a 2026-11-30 sobre a `cb7ee4f2`, e os serviços entraram em ciclo de reinícios com `ConfiguracaoEmFalta`, `SegredoMalFormadoError`, `ChaveMalFormadaError` e `DatabaseError` (medição da coordenação, sem registo versionado). A leitura do código na mesma árvore dá as causas (**CONFIRMADO** por leitura; o arranque não se repetiu neste PR):

- **O GWY não recebe o que exige.** O bloco `gwy` passa `PORT`, `NODE_ENV`, `HOST` e `KAMBA_COMMIT_SHA`. O `../services/gwy/src/server.ts` exige `KAMBA_QUEUE_URL`, `KAMBA_AMBIENTE` e os segredos `meta_app_secret` e `meta_verify_token`.
- **O AGR não recebe a senha do *checkpointer*.** Falta-lhe `KAMBA_SECRET_DB_AGR_PASSWORD`, e sem ela sai com 4. O comentário do *compose* diz que o segredo interno é o único que o arranque exige, e isso já não é verdade. O AGR confere também privilégios em `platform.tool_audit` e em `dat.llm_call_log`, e por isso precisa da base migrada.
- **A base não migra sozinha.** Os papéis vêm do `../db/bootstrap.py` e o Alembic corre à parte. O Postgres de dev não publica porta, e nenhuma imagem traz o Alembic e a pasta `../db/`. É por isso que nove processos estão atrás de `--profile consumidores`.
- **O `.env.example` está incompleto.** O `../db/bootstrap.py` lê dez senhas de papel (`../db/ligacao.py`), e faltam ao `.env.example` as de `MIGRATOR`, `BATCH`, `RESOLVER`, `IDENTITY` e `AUDIT`. Faltam ainda `KAMBA_SECRET_KEK_CONTACT_DEK`, `KAMBA_SECRET_KEK_TOKEN_CLIENTE`, `KAMBA_DB_NAME` e três segredos que o inventário dá por obrigatórios em `dev` (`storage_access_key_id`, `storage_secret_access_key`, `offboarding_certificate_key`).
- **Os valores `mude-me-localmente` não servem onde o segredo tem forma**, e é de propósito: o COM sai com 2 (`SegredoMalFormadoError`) e o `onboarding-web` com 1 (`ChaveMalFormadaError`), medido nas imagens pela revisão deste PR. O registo leva a classe do erro e não o nome do segredo, ao contrário do que dizem o `.env.example` e o comentário do *compose*. O `make bootstrap` copia o `.env.example` e não gera valores, pelo que ninguém chega a uma pilha verde sem escrever à mão cada `<kid>:<base64 de 32 octetos>`. O `pepper_contact_hmac` e a `kek_contact_dek` não se validam no arranque de `dev`: um valor sem forma só rebenta na primeira mensagem.

### Objectivo

Que uma máquina só com Docker e Python levante a pilha de dev inteira, com a base criada e migrada, a partir de um `.env` gerado localmente, e que o *smoke* fique verde.

### Critérios de Aceitação

- [x] **A pilha sem perfil fica verde.** Com volumes limpos e um `.env` acabado de gerar, o `docker compose --env-file .env -f infra/compose/docker-compose.dev.yml up --build --detach --wait` sai com 0. O `python tools/healthz_check.py --retries 8 --delay 1.5 gwy=3000 worker-canal=3025 com=3002 onboarding-web=3003 agr=8000` também sai com 0. O `make up` faz o mesmo.
- [x] **O perfil `consumidores` fica verde.** O mesmo `up`, com `--profile consumidores`, sai com 0, e os nove serviços do perfil (os que o `docker compose --profile consumidores config --services` acrescenta) ficam saudáveis. Cinco minutos depois, o `docker inspect -f '{{.RestartCount}}'` de cada contentor da pilha dá 0.
- [x] **A base cria-se e migra-se no `up`.** Um serviço único, só neste *compose*, corre o `../db/bootstrap.py` e o Alembic até à cabeça, e sai.
  - Depois do `up`, o `alembic current` é igual ao `alembic heads`.
  - Um segundo `up` sobre a mesma base sai com 0 e não aplica revisão nenhuma.
  - Se o passo falhar, os serviços que dependem da base não arrancam, e um ensaio prova-o.
  - Os papéis e as senhas vêm do `../db/ligacao.py`, e não de uma lista copiada.
- [x] **O `.env.example` cobre o que a pilha pede.** Um ensaio compara-o com o que o *compose* de dev interpola, com as senhas do `../db/ligacao.py` e com os `obrigatorio_em: dev` do inventário. Um canário tira uma variável e o ensaio falha.
- [x] **O gerador local do `.env`.** Um comando escreve o `.env` (ignorado pelo `git`), com a forma certa em cada segredo e valores desta execução.
  - Não altera um valor que já lá esteja e não imprime nenhum.
  - O `KAMBA_SECRET_META_APP_SECRET` começa por `ensaio-`, que é o que o `tools/meta-sim` exige para assinar.
  - Cada valor que tem forma passa pelo validador do serviço que o lê, incluindo os que o arranque de `dev` não valida.
- [x] **Os valores do `.env.example` continuam a não servir.** Com a cópia crua do `.env.example`, o COM continua a sair com 2 e o `onboarding-web` com 1, com a classe do erro no registo. O `.env.example` e o comentário do *compose* passam a dizer isso, e quem nomeia a variável mal formada é o gerador.
- [x] **Os comentários acompanham.** O cabeçalho do *compose* de dev (que diz que o ficheiro não corre migrações), a razão escrita dos perfis, o comentário do AGR e a contagem de segredos do `.env.example` dizem o que passa a ser verdade.
- [x] **Os portões desta superfície verdes:** `python -m supply_chain`, `python -m secrets_inventory` e `python -m scan_secrets`, da pasta `tools/`. Nada muda em `.github/`, no `ci/thresholds.yaml` nem no `../infra/compose/docker-compose.prod.yml` (`git diff --name-only refs/remotes/publico/main`).

### Detalhes Técnicos

- **Componentes:** o *compose* de dev, o `.env.example`, o `Makefile`, uma imagem para o passo da base.
- **Esquema:** nenhum.
- **As regras que um serviço novo tem de cumprir** (`../tools/supply_chain/`): imagem por *digest* ou construída aqui, `read_only: true`, nenhuma instalação em execução, um `infra/egress/<serviço>.yaml` com `destinos: []` e, se houver um `Dockerfile` novo fora de `services/`, um `egress.yaml` ao lado dele. As dependências do Alembic estão em `../db/requirements/migrations.txt`. Não entram na imagem do AGR, que é a de `prod`.
- **A receita já escrita:** `../db/ensaio_consumidores.py` (a sobreposição que chega ao Postgres, o `bootstrap.py` e o Alembic). A lista `PAPEIS` desse ensaio está escrita à mão, tem nove papéis e não tem o `BREAKGLASS`, pelo que está atrás do `../db/ligacao.py`. O passo novo não a copia.
- **Nesta máquina não há `make`.** Cada critério tem o comando directo, e o alvo do `Makefile` chama-o.
- **Fora do âmbito:** o armazenamento (`seaweedfs`) no *compose* de dev, e com ele a média, a arte e a foto; o LiteLLM; a correcção dos ensaios de `db/` que copiam a lista de papéis.

### Testes Requeridos

- A pilha levantada de raiz, sem e com o perfil, com os códigos de saída e os reinícios registados.
- O segundo `up`, e a falha do passo da base.
- A comparação do `.env.example`, com o canário.
- O gerador: primeira corrida, segunda corrida sem alteração, e a forma de cada segredo.

### Definition of Done

- [x] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum valor de segredo em ficheiro versionado nem na saída do gerador.

### Verificação dos Critérios de Aceitação

Dez caixas (8 critérios e 2 linhas de DoD): **as dez marcadas**. A 8 e a linha 1 do DoD ficaram
por marcar na entrega e fecharam com o KAM-269. As outras oito foram medidas no ramo `feature/KAM-264-pilha-de-dev` sobre a base
`4a12fad5`, a 2026-11-30, em Windows com o Docker Desktop (*compose* v5.5.0). As pilhas correram com
o nome de projecto `kam264` e `kam264-ensaio`, e desceram com `down -v`.

O instrumento é o `python db/ensaio_pilha_dev.py --espera 300`, que gera o `.env`, levanta a pilha de
raiz e escreve um relatório só com códigos, nomes e contagens. Saiu com 0 e com os sete blocos a
`true`. Não corre no CI: o que se mede sem pilha está em `../tools/env_dev/tests/`, que o *gate* 4
corre.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | A pilha sem perfil fica verde, e o `make up` faz o mesmo | **satisfeito** | Com volumes limpos e o `.env` gerado, o `up --build --detach --wait` sai com **0** e o `python tools/healthz_check.py --retries 8 --delay 1.5 gwy=3000 worker-canal=3025 com=3002 onboarding-web=3003 agr=8000` com **0** (bloco `sem_perfil` do ensaio). O `make up`, corrido num contentor com `make` sobre a mesma árvore e sem `.env`, gerou-o e saiu com **0** | — |
| 2 | O perfil `consumidores` fica verde, sem reinícios cinco minutos depois | **satisfeito** | O `up` com `--profile consumidores` sai com **0**. Os nove que o `config --services` acrescenta (`idx`, `offboarding-dados`, `onboarding-lote`, `onboarding-provisionamento`, `worker-canal-consumidor`, `-entrada`, `-ponte-agr`, `-ponte-idx` e `-publicador`) ficam `healthy`. 300 s depois, o `RestartCount` dos dezassete contentores é **0**, e só o `migracoes` está parado (bloco `consumidores`) | — |
| 3 | A base cria-se e migra-se no `up` | **satisfeito** | O serviço `migracoes` (`../db/Dockerfile`) corre o `../db/bootstrap.py` e o Alembic, e sai. O `alembic current` e o `alembic heads` dão **0093**; o primeiro `up` aplicou 93 revisões, e o segundo saiu com 0, repôs os atributos dos dez papéis e aplicou **zero** (bloco `base`). A falha mede-se duas vezes, com o `bootstrap.py` a falhar e com o Alembic a falhar depois de o `bootstrap.py` acabar: o `up` não sai com 0 e nenhum dos dez dependentes arranca (bloco `falha`). Os papéis e as senhas são os que o `bootstrap.py` lê de `../db/ligacao.py`; o *compose* só nomeia as variáveis que entrega ao contentor, para o passo não receber o `.env` inteiro, e o `test_as_senhas_do_passo_sao_as_do_ligacao` falha se essas linhas deixarem de ser as do `ligacao.py` | — |
| 4 | O `.env.example` cobre o que a pilha pede | **satisfeito** | `../tools/env_dev/tests/test_cobertura.py`: o `test_cobre_o_que_a_pilha_pede` compara-o com a interpolação do *compose*, com o `VARIAVEL_DA_SENHA` do `ligacao.py` e com os `obrigatorio_em: dev` do inventário. O `test_canario_tirar_uma_variavel_falha` tira cada variável pedida, uma a uma, e exige que seja ela a nomeada | — |
| 5 | O gerador local do `.env` | **satisfeito** | `python tools/env_dev/gerar.py`. Um `.env` que já exista só cresce no fim, o que o `test_gerar.py` mede octeto a octeto, também com BOM, CRLF, linhas repetidas e linhas que não se seguem. Nenhum valor sai na saída (`test_nenhum_valor_sai_na_saida`). O prefixo `ensaio-` confere-se com o literal do `tools/meta-sim`. O bloco `formas` do ensaio passa cada valor com forma pelo validador do serviço, dentro da imagem dele, com a `pepper_contact_hmac` e a `kek_contact_dek` incluídas; e o `formas_mordem` mede que o *placeholder* não passa nenhum | — |
| 6 | Os valores do `.env.example` continuam a não servir | **satisfeito** | Bloco `copia_crua`: com a cópia crua, o `up` não sai com 0, o COM sai com **2** e `SegredoMalFormadoError` no registo, e o `onboarding-web` com **1** e `ChaveMalFormadaError`, sem o nome do segredo. O `.env.example` e o comentário do *compose* dizem-no. Sobre a cópia crua, o gerador sai com 1 e nomeia as 31 variáveis | — |
| 7 | Os comentários acompanham | **satisfeito** | O cabeçalho do *compose* de dev, a razão dos perfis (hoje o tamanho da pilha), o comentário do AGR e o texto dos segredos no `.env.example`, que deixa de trazer uma contagem. Acertados também os documentos que diziam o estado antigo: `../README.md`, `../infra/README.md`, `../db/migrations/README.md`, `../docs/eventos.md`, `../docs/supply-chain.md` e `../docs/agr.md` | — |
| 8 | Os portões desta superfície verdes, e nada muda nos ficheiros proibidos | **satisfeito** | Na entrega, `.github/`, `ci/thresholds.yaml` e o *compose* de prod sem diferença, e o `python -m secrets_inventory` saía com 1 e **180** erros de `uso`, já presentes na `4a12fad5`. O **KAM-269** limpou-os, por decisão do fundador de 2026-11-30, e os três comandos mediram-se de novo no ramo dele, a 2026-12-01, sobre a `6040a79a` integrada (a leitura da caixa por estes comandos é decisão reversível da coordenação, de 2026-11-30): `python -m secrets_inventory --root .. all` sai com **0** (57 entradas, 11 de 11 linhas do doc 08, 787 pedidos em 65 ficheiros); `python -m scan_secrets --root .. tree`: limpo (3126 ficheiros); `python -m supply_chain --root .. check`: conforme, menos o `cosign-sem-binario`, que é da máquina e o *gate* 11 do CI não tem | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando e a saída de cada medição registados | **satisfeito** | A tabela acima, com o critério 8 fechado pelo KAM-269 | — |
| 2 | Nenhum valor de segredo em ficheiro versionado nem na saída do gerador | **satisfeito** | `python -m scan_secrets --root .. tree`: limpo; `test_nenhum_valor_sai_na_saida`, e `test_um_env_que_nao_e_utf8_nao_se_toca`, que prende a mensagem de um ficheiro ilegível | — |

#### O que a pilha mostrou e o bloco não dizia

- **A imagem do AGR não arrancava em ambiente nenhum.** O `llm/aliases.py` e o `llm/precos.py` importam o
  `kamba_yaml` e lêem `llm/` no arranque desde o KAM-030, e a imagem não trazia nem um nem outro: o
  processo saía com `ModuleNotFoundError` depois da `toollayer_pronta`. A suite não o via, porque corre
  com `tools/` à vista. O `../services/agr/Dockerfile` passa a copiá-los, sem mais nada, e o
  `services/agr/tests/test_imagem.py` lê os `COPY` da última fase. Entra aqui porque sem isso o critério 1
  não fecha. É a imagem de `prod`, e o *compose* de prod não muda.
- **A sonda do Postgres dava verde durante o `initdb`.** O `pg_isready` pelo *socket* responde ao servidor
  temporário, e o `migracoes` entrava nessa janela. Passa a TCP no *compose* de dev; os de *staging* e de
  prod têm a forma antiga e não têm passo nenhum à espera dela.
- **Revisão adversarial** (subagente independente, sobre a `bcd6943d`): dezassete achados. Um P1 (a lista
  fechada do `test_arvore_yaml.py` sem o `migracoes`) e três formas de o gerador mudar um valor existente,
  que passou a só acrescentar; corrigidos, com ensaio, e o ensaio da pilha repetido depois deles. O A16
  (o gerador exige a forma mais estreita dos validadores) fica como decisão, escrita no cabeçalho do
  `gerar.py`; o A17 é o critério 8. A segunda lista fechada do `supply_chain` (as
  contagens do `test_canario_e_cli.py`) apanhou-a o *gate* 4 do PR, porque a suite excede o tempo
  nesta máquina.

### Handoff para Claude Code

```text
És o executor do ticket KAM-264 da KAMBÁ (a pilha de dev arranca e fica verde).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-264), infra/compose/docker-compose.dev.yml, .env.example, Makefile,
db/bootstrap.py, db/ligacao.py, db/ensaio_consumidores.py, services/gwy/src/server.ts e services/agr/src/kamba_agr/__main__.py.
Objectivo: um .env gerado localmente, a base criada e migrada no up, e o healthz_check a 0 com e sem o perfil consumidores.
Regras: sem esquema novo; nada em .github/, ci/thresholds.yaml nem no compose de prod; os valores do .env.example continuam a não servir.
Testes: a pilha de raiz, o segundo up, a falha do passo da base, e o canário do .env.example.
```

---

## KAM-265 — O Graph falso no *compose* de dev: a base da Graph configurável só em `dev`, e o consumidor sem saída para a Internet

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | M |
| Dependências | KAM-264, KAM-024 |
| Bloqueia | KAM-268 |
| Responsável sugerido | Plataforma/SRE (com a equipa de Canais) |
| Documentos de referência | `../services/worker-canal/src/consumidor.ts` (`portasDoOutbound`), `../packages/core-ts/src/resposta/credencial.ts`, `../packages/core-ts/src/outbound/cliente.ts`, `../tools/meta-sim/src/graph.ts`, `../tools/meta-sim/src/cli.ts`, `../infra/egress/worker-canal-consumidor.yaml`, `../infra/envs/dev/env.yaml` (`meta.modo`), `../tools/lint_arch/destinos.py`, o bloco do KAM-227 |

### Contexto

Segundo dos cinco tickets do ambiente ponta a ponta de dev (KAM-264 a KAM-268).

A resposta ao cliente vai sempre para a Graph real. O `portasDoOutbound` chama `clienteDaGraphPorCanal({ cofre })` sem `base`, e a omissão do `ClienteDaGraph` é `https://graph.facebook.com`. O `OpcoesDaCredencial` já aceita uma `base`, mas nada a lê do ambiente (**CONFIRMADO** por leitura na `cb7ee4f2`).

O `GraphFalso` do `tools/meta-sim` imita a superfície que o envio usa. Escuta em `127.0.0.1`, sem opção para outro endereço, e por isso outro contentor não o alcança. Não tem imagem nem serviço. O registo do que recebeu é um *getter* em memória, sem leitura por HTTP, e o ensaio do KAM-268 precisa de o ler.

O consumidor de dev está na rede `app`, que tem saída. Um erro de configuração chegaria hoje à Graph real com o *token* do canal.

### Objectivo

Que, em `dev`, a resposta do AGR chegue ao Graph falso pela rede do *compose*, que o consumidor não tenha caminho para a Internet, e que nenhum outro ambiente aceite uma base da Graph diferente da real.

### Critérios de Aceitação

- [x] **O Graph falso é um serviço do *compose* de dev**, com imagem própria e sonda, saudável no `up --wait`. Escuta no endereço que a rede do *compose* precisa, por opção explícita. Sem a opção, o `GraphFalso.ouvir()` continua em `127.0.0.1`, e um ensaio prende essa omissão.
- [x] **O registo lê-se por HTTP**, por um caminho fora de `/v<maior>.<menor>/`. Cada entrada tem o método, o caminho, a versão, o identificador da mensagem e o corpo enviado. Não tem o cabeçalho `Authorization` nem o *token*, e um ensaio prova-o com um *token* de ensaio na entrada.
- [x] **A base da Graph do consumidor vem de uma variável de ambiente** (o nome é *proposta* e propõe-se no PR), e chega ao `clienteDaGraphPorCanal`.
- [x] **Fora de `dev`, recusa-se.** Com `KAMBA_ENV` em `staging` ou `prod` e a variável definida, qualquer que seja o valor, o arranque do `outbound` falha e nomeia a variável. Sem a variável, os três ambientes comportam-se como hoje. Há ensaio dos três, com e sem a variável.
- [x] **O consumidor de dev não sai.** De dentro do contentor `worker-canal-consumidor`, uma ligação a `graph.facebook.com:443` e a um IP público falham, e uma ao Graph falso passa. O comando das três está registado. A `compose config` mostra-o só em redes `internal: true`.
- [x] **Uma resposta chega ao Graph falso.** Com um canal e um *token* de ensaio, um `agent.replied` consumido pelo `outbound` deixa uma entrada no registo do Graph falso e uma linha enviada na `outbound_messages`.
- [x] **Os portões desta superfície verdes:** `supply_chain` (o `infra/egress/` do serviço novo, o `egress.yaml` ao lado do `Dockerfile`, o inventário das imagens), `lint_arch` (o inventário de clientes de saída) e o varrimento do *gate* 7. Nada muda em `.github/`, no `ci/thresholds.yaml` nem no `../infra/compose/docker-compose.prod.yml`.

### Detalhes Técnicos

- **Componentes:** o `tools/meta-sim`, o `worker-canal` (só o `consumidor.ts`), o *compose* de dev.
- **Esquema:** nenhum.
- **A recusa fica onde o ambiente se lê** (`ambienteDoOutbound`), e não no `ClienteDaGraph`, que serve também os ensaios.
- **Onde o Graph falso se lê.** Um contentor só em redes internas não publica portas (medido no `postgres` deste *compose*). O Graph falso fica também numa rede que publique em `127.0.0.1`, ou o registo lê-se por `docker exec`. O consumidor não entra nessa rede.
- **O código novo do simulador** entra na cobertura do estrato `restante`, com ensaios, sem mexer no `ci/thresholds.yaml`.
- **O segredo do simulador.** O `exigirSegredoDeEnsaio` recusa um segredo que não comece por `ensaio-`, ou que seja igual a um `KAMBA_SECRET_*` do ambiente do próprio simulador. O contentor do simulador não recebe o `.env`.
- **Fora do âmbito:** a descarga de média (`entrada.ts`, que em dev arranca sem ela, por não haver armazenamento) e o `GraphHttp` do *onboarding*, cuja base o processo de lote fixa. Ficam ditos e não mudam.

### Testes Requeridos

- A omissão `127.0.0.1` e a opção explícita.
- O registo por HTTP sem o *token*.
- A recusa fora de `dev`, nos dois ambientes, e o comportamento de hoje sem a variável.
- A rede do consumidor, medida de dentro do contentor.

### Definition of Done

- [x] Critérios satisfeitos, com o comando de cada medição registado.
- [x] Nenhum segredo versionado; telefones fictícios só da série 999.

### Verificação dos Critérios de Aceitação

Nove caixas (7 critérios e 2 linhas de DoD), **as nove marcadas**. Medido no ramo
`feature/KAM-265-graph-falso` sobre a base `9fedf99a`, a 2026-11-30, em Windows com o Docker
Desktop. O instrumento da pilha é o `python db/ensaio_graph_falso.py`: levanta o *compose* de dev
com o projecto `kam265-ensaio` e um `.env` gerado, escreve um relatório só com códigos, nomes e
contagens, e desce com `down -v`. Saiu com 0 e com os cinco blocos a `true`. Não corre no CI.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | O Graph falso é um serviço do *compose* de dev, e o `ouvir()` continua em `127.0.0.1` | **satisfeito** | O `up --build --detach --wait` sem perfil sai com **0**, e o `graph-falso` (`../tools/meta-sim/Dockerfile`) fica `healthy`, sem porta publicada, só na rede `graph` e com quatro variáveis, todas da imagem menos a `NODE_ENV` (bloco `servico`). O `--endereco 0.0.0.0` está no `CMD`. O `servidor.test.ts` mede a omissão por TCP: em `127.0.0.2` o servidor recusa sem a opção e responde com ela | — |
| 2 | O registo lê-se por HTTP, sem o *token* | **satisfeito** | `GET /ensaio/registo`, com `caminho`, `corpo`, `estado`, `mensagem`, `metodo` e `versao`. O `servidor.test.ts` põe o *token* no cabeçalho, na consulta, no caminho (também codificado), num valor e numa chave do corpo e dentro do `wamid`, e nenhum sai. Da média guarda-se o tipo e os octetos, porque o corpo não é JSON. O ensaio mede o mesmo na pilha (`token_no_registo` e `authorization_no_registo` a `false`) | — |
| 3 | A base da Graph vem de uma variável de ambiente | **satisfeito** | `KAMBA_META_GRAPH_BASE`, **nome *proposta*** (proposto no PR #292). O `consumidor.test.ts` cifra um *token*, monta as portas de produção e lê o URL que o `fetch` recebe: `http://graph-falso:3026/v23.0/…`. Em `dev`, um valor vazio ou que não seja uma origem recusa, e não cai na Graph real | — |
| 4 | Fora de `dev`, recusa-se | **satisfeito** | A recusa está no `ambienteDoOutbound`, e o arranque chama-o antes de abrir a base. Ensaio dos três ambientes, com e sem a variável; definida e vazia também recusa. O processo, num ensaio do CI e na pilha (`KAMBA_ENV` em `staging` e em `prod`, com o valor do *compose* e com ele vazio), sai com **1** e o registo leva `arranque_recusado` e `KAMBA_META_GRAPH_BASE`. Sem a variável, os três vão a `https://graph.facebook.com` | — |
| 5 | O consumidor de dev não sai | **satisfeito** | De dentro do contentor, `docker compose exec -T worker-canal-consumidor node -e <sonda TCP>`: `graph.facebook.com:443` falha, `9.9.9.9:443` falha e `graph-falso:3026` abre. O controlo, do `worker-canal-publicador` (rede `app`) para o mesmo IP, abre. A `docker compose config --format json` dá o consumidor só em `data` e `graph`, as duas `internal: true` (bloco `rede`). O `../tools/env_dev/tests/test_graph_falso.py` prende-o no CI | — |
| 6 | Uma resposta chega ao Graph falso | **satisfeito** | Um canal com um *token* de ensaio cifrado, um contacto criado pela identidade e um `agent.replied` emitido com o SQL do `saida.py`, pelo publicador e pela fila: **uma** linha `sent` na `outbound_messages` e **uma** entrada no registo, com o mesmo `wamid`, o BSUID e o texto, quinze segundos depois do envio (bloco `resposta`) | — |
| 7 | Os portões desta superfície verdes | **satisfeito** | `python -m supply_chain check`: conforme (7 Dockerfile, 75 serviços, 33 listas de saídas), menos o `cosign-sem-binario`, que é da máquina e o *gate* 11 do CI não tem. `python -m lint_arch --root .. all`: conforme. O *gate* 7 e o 11 do PR verdes. `.github/`, `ci/thresholds.yaml` e o *compose* de prod sem diferença | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando de cada medição registado | **satisfeito** | A tabela acima, e o `../db/ensaio_graph_falso.py` | — |
| 2 | Nenhum segredo versionado; telefones fictícios só da série 999 | **satisfeito** | O *gate* 9 do PR verde. O `meta-sim varrer --cru` sobre os ficheiros do ticket: zero ocorrências. Os contactos são BSUID de ensaio | — |

#### O que ficou decidido e o que apareceu

- **O registo lê-se por `docker compose exec`**, e o `graph-falso` não publica porta: fica só na rede
  `graph`, que partilha com o consumidor e com mais ninguém. O KAM-268 lê-o da mesma forma.
- **A base não se interpola** no *compose*: um `.env` não a pode apontar para outro sítio.
- **A semente do simulador é outra em cada arranque.** Os `wamid` saem dela e a `outbound_messages` tem
  `UNIQUE (wamid)`: com a semente fixa, um contentor reiniciado sobre a mesma base repetia o primeiro.
- **O `1.1.1.1` não serve de alvo** na rede onde isto se mediu, que o bloqueia. O controlo apanhou-o: o
  consumidor não lhe chegava, e o publicador também não.
- **Revisão adversarial** (subagente independente, sobre a `037394dc`): nenhum P1, dois P2 e doze P3.
  Corrigidos os canários que não prendiam a sua regra, a credencial que saía aninhada, codificada ou em
  base64 no `wamid`, a recusa que vinha depois da base e sem ensaio do processo, o *token* no argv do
  ensaio, as asserções fracas dele, e um `//` que matava o servidor. Fica como está o nome de projecto
  fixo do ensaio, pela razão do `../db/ensaio_pilha_dev.py`: duas corridas ao mesmo tempo destroem-se.

### Handoff para Claude Code

```text
És o executor do ticket KAM-265 da KAMBÁ (o Graph falso no compose de dev).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-264 e KAM-265), services/worker-canal/src/consumidor.ts,
packages/core-ts/src/resposta/credencial.ts, packages/core-ts/src/outbound/cliente.ts, tools/meta-sim/src/graph.ts e infra/compose/docker-compose.dev.yml.
Objectivo: a resposta do AGR chega ao Graph falso em dev, o consumidor não sai para a Internet, e staging e prod recusam a base configurada.
Regras: só o compose de dev ganha o serviço; o simulador não recebe o .env; o token nunca sai no registo.
Testes: a omissão do ouvir(), o registo sem token, a recusa fora de dev, e a rede medida de dentro do contentor.
```

---

## KAM-266 — A semente de dev: tenant, canal com *token* cifrado, catálogo e índice, idempotente e só em `dev`

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | M |
| Dependências | KAM-264 |
| Bloqueia | KAM-267, KAM-268, KAM-276, KAM-283 |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../db/tests/factories.py`, `../db/ensaio_idx.py`, `../db/tests_isolamento/sementes.py`, `../packages/core-ts/src/onboarding/cifra.ts`, `../packages/core-ts/src/resposta/credencial.ts`, `../packages/core-ts/src/chr/consultas.ts`, `../packages/core-ts/src/ten/consultas.ts`, `../services/com/src/api/interna.ts`, `../registry/plans.yaml`, `../ops/secrets-inventory.yaml` (`meta_client_token`) |

### Contexto

Terceiro dos cinco tickets do ambiente ponta a ponta de dev (KAM-264 a KAM-268).

Não há semente de dev. As receitas que existem servem outra coisa: o `../db/tests_isolamento/sementes.py` é um oráculo de RLS, e o `../db/ensaio_idx.py` e o `../db/tests/factories.py` criam o que cada ensaio precisa. Nenhuma produz uma loja a que se possa escrever. O que uma mensagem precisa para chegar à resposta, lido no código da `cb7ee4f2` (**CONFIRMADO** por leitura, salvo onde se diz):

- **O tenant em `ativo`.** Um *trigger* da revisão `0040` só o deixa com os aceites dos documentos vigentes. Um tenant em `onboarding` regista a mensagem e não a processa.
- **O `medusa_merchant_id` preenchido**, senão as operações do COM levantam `MerchantEmFaltaError` (até ao KAM-417, que tirou essa exigência: basta o tenant existir).
- **O canal em `ativo`** em `platform.tenant_channels` (a omissão é `pendente`), com `phone_number_id`, `origem` e vertical que a guarda do ADR-011 aceite.
- **A credencial do canal.** A `token_ref` aponta para um criptograma no cofre. Em `dev`, é a variável `KAMBA_SECRET_META_CLIENT_TOKEN__<instância>`. O criptograma liga-se ao UUID do tenant e à `kek_token_cliente`. O *compose* de dev não passa essa variável ao consumidor, e sem ela o desfecho é `sem_credencial`, consumido sem repetir.
- **O *entitlement* do módulo `vendedor`**, sem o `concierge`, que deixa a resposta em rascunho. O `manual_max_minor` tem de estar declarado, senão criar a encomenda recusa com `LIMIT_EXCEEDED`.
- **O nível de confiança.** O *trigger* `payment_charges_dentro_do_tecto` (revisão `0065`) recusa a cobrança de um tenant sem linha em `platform.trust_level`, e essa linha só nasce com o caso de *onboarding* e o `kyc_check` em K1. A receita é a função `confianca` do `../db/tests/factories.py`.
- **O catálogo** em `platform.offer_terms`, com preço `fixo` e stock. A publicação pela rota do COM passa pelo *screening*, que sem LLM responde `condicional`.
- **O índice.** O `idx.search_doc` enche-se por eventos `catalog.product_changed`, pelo publicador, a ponte e o IDX, que estão no perfil `consumidores`.

### Objectivo

Que um comando deixe a base de dev com uma loja fictícia que recebe mensagens, tem credencial de canal, catálogo e índice, e que esse comando não corra em mais nenhum ambiente.

### Critérios de Aceitação

- [x] **Um comando semeia tudo**, com a pilha do KAM-264 de pé e o perfil `consumidores`: o tenant, o canal, o *token* cifrado, os *entitlements*, o catálogo e o índice. Sai com 0 e imprime só identificadores e contagens.
- [x] **É idempotente.** Duas corridas seguidas deixam a mesma contagem de linhas em cada tabela semeada, e os mesmos identificadores. Um ensaio compara as duas.
- [x] **Recusa fora de `dev`.** Com `KAMBA_ENV` diferente de `dev` ou ausente, ou com a base num anfitrião que não seja o da pilha local, sai com 2 antes de abrir ligação. Há um ensaio por cada recusa.
- [x] **O *token* cifra-se aqui.** O criptograma produz-se na semente, com a `kek_token_cliente` do `.env` gerado, e chega ao consumidor pela variável da instância. Um ensaio prova que o `clienteDaGraphPorCanal` o abre. O bloco diz como o consumidor o recebe depois de semeado, e nenhum valor fica versionado.
- [x] **O índice enche-se pelo caminho real.** Depois da semente, cada oferta publicada tem a sua linha no `idx.search_doc`, escrita pelo IDX a partir do `catalog.product_changed`, e não por um `INSERT` da semente.
- [x] **O Piloto não se contorna.** A guarda do ADR-011 (`KAMBA_FASE=piloto`) arranca verde com a semente aplicada, e a semente não desliga gatilho, RLS nem restrição nenhuma.
- [x] **O que o pagamento precisa também se semeia:** a conta de pagamento, o nível de confiança com K1, um confirmador que não é o cliente, e os quatro limites manuais (`manual_max_minor`, `manual_daily_max_minor`, `manual_max_por_contacto_24h` e `manual_dupla_acima_minor`). Uma cobrança de uma encomenda do tenant semeado insere-se, e um ensaio prova-o. Assim o KAM-267 não escreve dados de loja.
- [x] **Só dados fictícios.** Telefones da série 999, nomes inventados, sem NIF nem IBAN. As colunas cifradas do caso de *onboarding* que a base obriga a encher levam octetos inventados, e nunca um NIF cifrado. O varrimento do *gate* 7 fica verde, e nada muda em `.github/`, no `ci/thresholds.yaml` nem no `../infra/compose/docker-compose.prod.yml`.

### Detalhes Técnicos

- **Componentes:** um comando novo em `tools/` ou em `db/`, o *compose* de dev (a variável da instância no consumidor), a cifra do `packages/core-ts`.
- **Esquema:** nenhum. Se faltar uma coluna, o ticket pára e pede vaga de migração.
- **Forma a medir na implementação** (NÃO VERIFICADO): se os *entitlements*, os destinos de transferência e a conta bloqueiam mais alguma ferramenta do turno; se a publicação se faz pelas rotas do COM ou pela receita do `../db/ensaio_idx.py`. A escolha fica no bloco, com a razão.
- **A instância da `token_ref` é fixa e escrita no *compose***, porque ele só interpola nomes que lá estão, e o nome da variável deriva dela. Se a instância for o UUID do tenant, esse UUID é fixo, é um valor de dev, e a semente recusa usá-lo fora de `dev`.
- **Onde vive o código**, sem mexer no `ci/thresholds.yaml`: em `db/` (excluído da medição), ou em `tools/` com ensaios que cheguem ao estrato `restante`.
- **Fora do âmbito:** várias lojas, a vertical Serviços, o *onboarding* pelo `onboarding-web`.

### Testes Requeridos

- Duas corridas contra um PostgreSQL real, com as contagens comparadas.
- As recusas fora de `dev`.
- A abertura do *token* cifrado pelo cliente do consumidor.
- O índice depois da semente, com o publicador e o IDX a correr.

### Definition of Done

- [x] Critérios satisfeitos, com o comando de cada medição registado.
- [x] Nenhum segredo, telefone real, NIF ou IBAN em ficheiro versionado.

### Verificação dos Critérios de Aceitação

Dez caixas (8 critérios e 2 linhas de DoD): **dez marcadas**. Medido no ramo
`feature/KAM-266-semente-dev` sobre a base `cf14541e`, com o KAM-265 integrado, a 2026-11-30, em Windows com o Docker Desktop.
A pilha correu com o nome de projecto `kam266`, de volumes limpos, e desceu com `down -v`.

Dois instrumentos. O `python db/ensaio_semente_dev.py --projecto kam266` precisa da pilha e não corre no
CI: saiu com 0, com os oito blocos a `true`, e o relatório leva só códigos, nomes e contagens. O
`db/tests/test_semente_dev.py` corre no *gate* 8 (25 ensaios, contra um PostgreSQL real), com os papéis
por `SET LOCAL ROLE` numa transacção que nunca confirma.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Um comando semeia tudo | **satisfeito** | `python db/semente_dev.py` (ou `make semente`), com a pilha de pé e o perfil `consumidores`: sai com **0** e imprime um JSON de identificadores e contagens (bloco `primeira`). As contagens das dezassete tabelas são todas maiores do que zero, e nenhum dos segredos do `.env` aparece na saída (32 procurados, 0 achados) | — |
| 2 | É idempotente | **satisfeito** | Bloco `segunda`: os mesmos identificadores e contagens, o mesmo `.env`, e zero eventos a mais. O `test_duas_corridas_deixam_as_mesmas_linhas` compara linha a linha, com o `ctid`, que vê um `UPDATE` com os mesmos valores. Duas corridas ao mesmo tempo fazem-se uma a seguir à outra (tranca consultiva de sessão) | — |
| 3 | Recusa fora de `dev` | **satisfeito** | Sai com **2** com `KAMBA_ENV` trocada, vazia ou ausente, com a base noutro anfitrião, com o Docker de outra máquina e com um projecto cujo `postgres` não é o do *compose* de dev. `TestRecusasDentro` mede que nenhuma ligação se abre, com o controlo que chega à base; `test_cada_recusa_trava_antes_do_contentor` mede a ligação de cada recusa do anfitrião; o bloco `recusas` repete quatro na pilha, cada uma com a mensagem dela | — |
| 4 | O *token* cifra-se aqui | **satisfeito** | Bloco `token`: o `clienteDaGraphPorCanal` abre a credencial **no contentor do consumidor**, com o ambiente dele; outro tenant dá `sem_canal`, e sem a variável dá `sem_segredo`. Como o consumidor a recebe está abaixo. Nenhum valor versionado (`scan_secrets tree`: limpo) | — |
| 5 | O índice enche-se pelo caminho real | **satisfeito** | Bloco `indice`: três ofertas publicadas, três linhas visíveis no `idx.search_doc`, três `catalog.product_changed` consumidos pelo `idx`, zero na DLQ e zero por publicar. A semente não escreve no `idx` (o `kamba_batch` nem tem privilégio nele) | — |
| 6 | O Piloto não se contorna | **satisfeito** | Bloco `piloto`: com a semente, o `worker-canal-entrada` (`KAMBA_FASE=piloto`) reinicia-se e fica saudável. `test_a_guarda_do_piloto_arranca_verde` corre a guarda sobre a loja, e o controlo, com o canal em `origem = 'plataforma'`, é recusado. Nenhuma ligação é do administrador, e nada desliga *trigger*, RLS nem restrição | — |
| 7 | O que o pagamento precisa | **satisfeito** | Conta `manual` activa, nível 0 de confiança com K1, confirmador `dono` que não é o cliente, e os quatro limites lidos pelo `ten_tecto`. `test_uma_cobranca_de_uma_encomenda_da_loja_insere_se`, pelo `kamba_app`; o controlo recusa acima do tecto, sem nível e sem a conta | — |
| 8 | Só dados fictícios | **satisfeito** | Nenhum telefone na semente; as colunas cifradas levam um octeto nulo, e as de HMAC o `sha256` de um texto fixo. `scan_secrets tree` limpo. `.github/`, `ci/thresholds.yaml` e o *compose* de prod sem diferença | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando de cada medição registado | **satisfeito** | A tabela acima | — |
| 2 | Nenhum segredo, telefone real, NIF ou IBAN em ficheiro versionado | **satisfeito** | `python -m scan_secrets --root .. tree`: limpo | — |

#### Como o consumidor recebe o *token*

A `token_ref` é `meta_client_token/DEV`, e a variável que o `EnvSecretProvider` lê por ela é a
`KAMBA_SECRET_META_CLIENT_TOKEN__DEV`, que o *compose* de dev passa ao `worker-canal-consumidor`. A semente
cifra um valor aleatório dentro da imagem do consumidor, pela cifra do `core-ts`, e acrescenta o criptograma ao
fim do `.env`, onde vale a última linha. Depois corre `up --detach --wait --no-deps worker-canal-consumidor`, que
recria o serviço porque o ambiente mudou, e abre a credencial lá dentro. Se a que lá está já abre, não muda nada.

#### As formas que estavam NÃO VERIFICADO

- **A publicação faz-se pelas rotas do COM**, e não pela receita do `../db/ensaio_idx.py`. Essa insere como
  administrador uma oferta já `publicado` e emite o evento à mão: salta a guarda da `0080`, que só morde nos
  papéis de serviço, e o evento deixava de ser o da publicação. A semente corre `upsert-product-draft`, `screen` e
  `publish-product`. A categoria `mercearia` não está na lista da política, e o motor responde `condicional` por
  regra, sem consultar modelo nenhum (`dat.llm_call_log` vazio). **A decisão humana que a levanta, os seis *gates*
  de activação e o K1 são atestados pela semente**, pelo `kamba_batch`, e levam `semente_dev` ou `semente-dev`
  escrito na linha.
- **O tenant chega a `ativo` pelo `advance_case`** do KAM-092, de `registo` a `activo` numa transacção só.
- **Os *entitlements*, os destinos de transferência e a conta não bloqueiam a pesquisa nem o carrinho.** Com um
  *webhook* assinado pelo `tools/meta-sim`, «quero comprar arroz agulha» deu `search_catalog` e `propose_cart` com
  `ok`, e a resposta com o preço semeado e o botão `confirm:`, sem destino de transferência nenhum e sem LLM. Não
  se mediu o `criar_pedido`, pela razão do segundo ponto da lista seguinte.
- **Faltava ao bloco uma linha de loja:** sem uma versão `actual` em `platform.hmac_key_versions`, nenhum contacto
  se resolve, e a primeira mensagem falha com `SemChaveActualError`. A semente regista o `kid` do `.env`.
- **O `stock_quantidade` não tem escritor em nenhum serviço**, e uma oferta `garantido` sem ele não se reserva. A
  semente escreve-o, pelo `kamba_batch`.

#### O que a medição encontrou fora da semente

- **Os eventos do COM não se publicavam, em ambiente nenhum.** O `Pool` do `../services/com/src/server.ts` não dava
  `application_name`, o `evt_emitir` gravava `produtor` vazio e o publicador bloqueava o evento com
  `envelope_invalido`. Corrigido aqui, porque sem isso o critério 5 não fecha, com o
  `../services/com/tests/produtor.test.ts`. **O mesmo defeito fica em dois sítios que este ticket não toca:** o
  `../services/com/src/payments/consumidor.ts`, que emite o `order.paid` (credor: KAM-267, cujo critério não fecha
  sem isso), e o `../services/worker-canal/src/entrada.ts`, que emite o `contact.merged` (credor: a coordenação).
- **O botão do carrinho não cria a encomenda.** O `estado_inicial` (`../services/agr/src/kamba_agr/estado.py`) põe
  `cart` a nulo em cada turno, e o turno do botão encontra o carrinho apagado: sai `STALE_CONFIRMATION`. Medido
  nos *checkpoints* da pilha. É o defeito que o KAM-035 corrigiu no `stage`. Bloqueia o circuito do KAM-268 e o
  produto. Credor: o KAM-283, que o corrige.
- **Antes do KAM-265, uma resposta a uma mensagem de dev saía para a Graph real**, com o *token* fictício: a
  semente dá ao consumidor a credencial que lhe faltava. Aconteceu uma vez nesta medição (um pedido, só com dados
  fictícios, recusado com o código 190). O KAM-265, já integrado, fecha a saída.

#### Revisão adversarial

Subagente independente, sobre a `bced7cfc`: cinco P2 e nove P3. Corrigidos, com ensaio: a oferta publicada sem stock
depois de uma corrida que morre a meio, as recusas do anfitrião sem ensaio da ligação (quatro mutações, as quatro
morrem), o `kid` partido sem se conferir a forma, o que a conferência da loja não lia, a ordem da verificação da
chave, as corridas concorrentes, o *pipe* remoto, o proxy e a recusa do ensaio que passava pela razão errada. O
`produtor` dos outros emissores fica com credor, acima.

### Handoff para Claude Code

```text
És o executor do ticket KAM-266 da KAMBÁ (a semente de dev).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-264 e KAM-266), db/ensaio_idx.py, db/tests/factories.py,
packages/core-ts/src/onboarding/cifra.ts, packages/core-ts/src/resposta/credencial.ts e infra/compose/docker-compose.dev.yml.
Objectivo: um comando idempotente que deixa a base de dev com uma loja fictícia pronta a receber mensagens, e que recusa qualquer outro ambiente.
Regras: sem esquema novo; o índice enche-se pelo caminho real; nenhum gatilho nem RLS desligado; telefones só da série 999.
Testes: duas corridas iguais, as recusas fora de dev, o token aberto pelo consumidor, e o índice cheio pelo IDX.
```

---

## KAM-267 — O pagamento no dev: o consumidor de pagamentos do COM no *compose* e a confirmação manual de uma encomenda

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | L |
| Dependências | KAM-264, KAM-266, KAM-055 |
| Bloqueia | KAM-268 |
| Responsável sugerido | Equipa de Comércio e Pagamentos (com Plataforma/SRE) |
| Documentos de referência | `../services/com/src/payments/consumidor.ts`, `../services/com/src/payments/arranque.ts`, `../packages/core-ts/src/pagamentos/manual.ts`, `../db/migrations/versions/0032_confirmacao_manual_auditada.py`, `../db/migrations/versions/0035_payment_order_fks.py`, `../services/com/src/orders/create_order.ts`, `../docs/tecnica/03_Core_Comercio.md` (§6.2, §12), `../docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md` (§4.1), `../docs/tecnica/06_Dados_Eventos_Analytics.md` (§5), `../docs/dividas-documentais.md` (37, 148, 198), o bloco do KAM-055, ADR-013 |

### Contexto

> **Parado por decisão do fundador de 2026-12-01:** o ambiente ponta a ponta passa a ser o real, em `staging` (KAM-270 a KAM-284), sem simuladores. Nenhuma caixa muda, e a análise do pagamento serve de base ao KAM-277.
>
> **Fechado como substituído, por decisão do fundador de 2026-12-06:** ver a secção «Decisão do fundador» abaixo. Nenhum critério foi satisfeito e nenhuma caixa se marca.

Quarto dos cinco tickets do ambiente ponta a ponta de dev (KAM-264 a KAM-268).

Entre a encomenda criada e a encomenda paga, o caminho está partido em quatro sítios (**CONFIRMADO** por leitura na `cb7ee4f2`):

1. **Ninguém passa a encomenda a `aguarda_pagamento`.** O `createOrder` deixa-a em `criada`. A rota `/internal/transition` aceita a transição, e nenhum serviço a chama. Sem ela, um `payment.*` é adiado e acaba na DLQ.
2. **Ninguém cria a cobrança da encomenda nem emite a referência.** O `payment.reference_issued` tem contrato, e a função SQL do *ledger* emite-o a partir do facto `referencia_emitida`. Só o *billing* da plataforma escreve esse facto, e só em cobranças de ciclo, que não têm encomenda e não produzem o evento. O `charge.requested` não tem contrato nem está no dicionário.
3. **Ninguém corre a confirmação manual.** As funções `manual_declarar` e `manual_confirmar` da revisão `0032` existem, e o TypeScript tem só as cadeias SQL. Nenhuma rota, comando ou consumidor as executa, e nenhum serviço instancia um `PaymentProvider`.
4. **O consumidor de pagamentos do COM não está em *compose* nenhum**, e nenhuma migração semeia a subscrição dele. O dicionário propõe o nome `com_pagamentos` e diz que a linha é configuração de implantação, por ambiente. Sem a linha, o processo recusa arrancar.

**Os pontos 1 e 2 mexem no desenho, e o canon não escolhe.** O `../docs/tecnica/03` (§6.2 e §12) põe o COM a emitir `charge.requested`. O `../docs/tecnica/06` §5 põe o PAY a emitir `payment.reference_issued`, que o COM consome para `aguarda_pagamento`. O `../docs/tecnica/04` §4.1 põe o AGR a chamar o PAY. A dívida 37 regista a divergência entre o primeiro e o segundo, e o bloco do KAM-055 já devolveu ao fundador quem consome o evento. Não há `services/pay/` (dívida 148).

**A base já fixa uma parte.** Na via manual, uma cobrança só chega a `pendente_confirmacao` a partir de `emitida`, e só chega a `emitida` pelo facto `referencia_emitida` (`next_state`, revisão `0032`). Esse facto emite o `payment.reference_issued` quando há encomenda (revisão `0035`). O `ManualProvider` declara que não emite referência (`refMaxLen: 0`), e o evento leva então a identidade da cobrança no lugar dela. O que fica em aberto é quem escreve a cobrança e o facto, e quem passa a encomenda a `aguarda_pagamento`.

### Objectivo

Que, em `dev`, uma encomenda criada pelo Vendedor chegue a `paga` por uma confirmação manual auditada, pelo consumidor real do COM, sem facilitador e sem contornar nenhuma barreira da base.

### Critérios de Aceitação

- [ ] **O consumidor está no *compose* de dev**, no perfil `consumidores`, com a imagem do COM e o `command:` próprio, e fica saudável no `up --wait`. O modo `reembolsos` fica de fora.
- [ ] **A subscrição está semeada em `dev`**, pela semente ou pelo passo da base, e não por migração: `com_pagamentos`, para `payment.confirmed` e `payment.manual_confirmed`, activa e com `exige_ordem`. Apagada a linha, o processo recusa arrancar, e um ensaio prova-o.
- [ ] **A forma vai ao fundador pela coordenação, antes de qualquer código dos dois critérios seguintes.** O executor mede e devolve as opções sobre quem faz a transição `criada → aguarda_pagamento` e quem escreve a cobrança e o facto `referencia_emitida`. A resposta fica escrita no bloco. Sem ela, este critério e os dois seguintes ficam por marcar, e o resto do ticket avança. Nenhuma destas formas fica decidida aqui.
- [ ] **A via de dev emite e confirma, por comando.** Na forma que o fundador decidir, e para uma encomenda do tenant semeado:
  - a encomenda passa a `aguarda_pagamento`, e o `order_state_log` tem a linha;
  - a cobrança existe e passou a `emitida`, e o `payment.reference_issued` que a base impõe tem a encomenda como agregado;
  - a confirmação corre pelas funções da revisão `0032`, com declaração do cliente e um confirmador que não é o cliente, e sai um só `payment.manual_confirmed`;
  - o `com_pagamentos` leva a encomenda a `paga`, com `paga_via` em `manual_auditado`, e sai um só `order.paid`;
  - repetir o comando não acrescenta evento nem transição nenhuma.
- [ ] **A via não contorna a base e não corre fora de `dev`.** Corre com o papel que a aplicação usa, sem `BYPASSRLS`, sem `UPDATE` directo ao estado da encomenda e sem `INSERT` no *ledger*. Com `KAMBA_ENV` diferente de `dev`, sai com 2 antes de abrir ligação. O `com_pagamentos` é o único caminho até `paga`.
- [ ] **As recusas mantêm-se:** o cliente a confirmar o próprio pagamento, um valor diferente do da encomenda e um confirmador que não está registado são recusados, e nenhum deles deixa evento na *outbox*.
- [ ] **Nada fora do dev.** O serviço novo só no *compose* de dev. Nada muda em `.github/`, no `ci/thresholds.yaml` nem no `../infra/compose/docker-compose.prod.yml`, e o `supply_chain` fica verde.

### Detalhes Técnicos

- **Componentes:** o COM (o processo `consumidor.ts`, que existe), o PAY (as funções da `0032`, que existem), o *compose* de dev, e a via de dev.
- **Esquema:** nenhum. Um contrato de evento novo, uma coluna ou uma subscrição por migração são desenho, e vão ao fundador pela coordenação.
- **O que o processo exige:** `KAMBA_COM_PAGAMENTOS_CONSUMER`, `KAMBA_COM_DB_URL` (`kamba_app`), `KAMBA_COM_OPS_DB_URL` (`kamba_batch`, só para ler a subscrição) e `KAMBA_QUEUE_URL`. A porta de omissão é a 3013.
- **O que a confirmação manual exige** (revisão `0032`): a cobrança em `pendente_confirmacao`, a fase `declaracao_cliente` antes, um `payment_confirmers` activo, o valor exacto, e os limites preenchidos. Com o `manual_daily_max_minor` ou o `manual_max_por_contacto_24h` nulo, a confirmação fica retida. Com o `manual_dupla_acima_minor` nulo, exige uma segunda aprovação de outro confirmador. A cobrança exige o nível de confiança (revisão `0065`). Os dados vêm da semente do KAM-266.
- **Porque depende do KAM-266**, e não só do KAM-264: só o `kamba_batch` escreve o `payment_confirmers`, e nenhum código de serviço escreve a conta nem o confirmador. São dados de loja, e a semente é o dono deles.
- **Onde vive o código da via**, sem mexer no `ci/thresholds.yaml`: em `db/`, que está excluído da medição, ou com ensaios que cheguem ao estrato do caminho. Um ponto de entrada novo em `services/com/src/payments/` cai no estrato `critico`, e excluí-lo é do fundador.
- **Fora do âmbito:** o facilitador, a AppyPay e a ProxyPay, o modo `reembolsos`, e o caminho de produto da referência em `staging` e `prod`.

### Testes Requeridos

- O consumidor com e sem a linha da subscrição.
- O circuito `criada → aguarda_pagamento → paga` contra um PostgreSQL e uma fila reais, e a repetição.
- As três recusas, com a *outbox* vazia.
- A recusa da via fora de `dev`.

### Definition of Done

- [ ] Critérios satisfeitos, com o comando de cada medição registado e a decisão do fundador citada.
- [ ] Nenhum segredo, telefone real, NIF ou IBAN em ficheiro versionado.

### Decisão do fundador

- **2026-12-01 — parado.** O ambiente ponta a ponta passa a ser o real, em `staging` (KAM-270 a KAM-284), sem
  simuladores. A análise do pagamento deste ticket serve de base ao KAM-277.
- **2026-12-06 — fechado como substituído.** O fundador escolheu «Fechar KAM-267», no chat da coordenação. O ticket
  fecha sem entrega: o pagamento deixa de se provar em `dev` e passa a provar-se no ambiente real, em `staging`.

### Verificação dos Critérios de Aceitação

**Fechado como substituído, sem entrega.** Sete caixas de critérios e duas de DoD, **nenhuma marcada**, e nenhuma
se marca: nada deste ticket se implementou nem se mediu. O estado `não aplicável` diz que o critério deixou de
se pedir, e não que se cumpriu. Quem fica com cada coisa:

- **o ambiente real em `staging`**, os KAM-270 a KAM-284, pela decisão de 2026-12-01;
- **a forma do pagamento**, o KAM-277, que decidiu quem cria a cobrança, quem transita e quem reserva o stock;
- **o caminho até `paga`**, o KAM-279 (da encomenda à `paga` no produto, com o consumidor de pagamentos do COM
  implantado), e o aviso ao cliente, o KAM-284.

| # | Critério | Estado | Evidência |
|---|---|---|---|
| 1 | O consumidor no *compose* de dev | não aplicável — substituído | Não se acrescentou serviço nenhum ao *compose* de dev. O consumidor de pagamentos do COM vai para `staging` pelo KAM-279. |
| 2 | A subscrição semeada em `dev` | não aplicável — substituído | Não se semeou nada em `dev`. A subscrição do consumidor em `staging` fica com o caminho real (KAM-279), e não se mede aqui. |
| 3 | A forma vai ao fundador antes do código | não aplicável — substituído | Não houve resposta para a via de dev. A forma do caminho de produto ficou com o KAM-277, que partiu da análise deste ticket. |
| 4 | A via de dev emite e confirma, por comando | não aplicável — substituído | Não há via de dev. Da encomenda à `paga` no produto: KAM-279. A referência e o aviso de paga no telemóvel do cliente: KAM-284. |
| 5 | A via não contorna a base e não corre fora de `dev` | não aplicável — substituído | Não há via de dev, e não há nada a recusar fora de `dev`. |
| 6 | As recusas mantêm-se | não aplicável — substituído | Não há via nova a ensaiar. Este fecho não toca nas funções da revisão `0032`. |
| 7 | Nada fora do dev | não aplicável — substituído | Não há serviço novo. Este fecho só muda o *backlog*. |

#### Definition of Done

| # | Item | Estado | Evidência |
|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando e a decisão citada | não aplicável — substituído | Nenhum critério se satisfez. A decisão do fundador está citada na secção acima. |
| 2 | Nenhum segredo, telefone real, NIF ou IBAN | não aplicável — substituído | Não se entregou código nem dados. |

**O que fica deste ticket fora dele:**

- **O credor que o KAM-266 lhe deu já está pago.** O bloco do KAM-266 diz que o
  `../services/com/src/payments/consumidor.ts` emitia o `order.paid` sem `produtor`, com «credor: KAM-267». O
  KAM-282 corrigiu-o (`b6f75876`, #297). A ligação abre-se hoje com `application_name: com:<modo>`
  (`consumidor.ts`, linhas 96 e 97).
- **O KAM-268 continua parado**, pela decisão de 2026-12-01, e não se muda aqui. Continua a depender deste ticket,
  e a aresta fica: o KAM-268 não arranca como está escrito, e a decisão sobre ele é do fundador.

### Handoff para Claude Code

```text
És o executor do ticket KAM-267 da KAMBÁ (o pagamento no dev).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-264, KAM-266 e KAM-267), services/com/src/payments/consumidor.ts e arranque.ts,
packages/core-ts/src/pagamentos/manual.ts, db/migrations/versions/0032_confirmacao_manual_auditada.py e o bloco KAM-055.
Objectivo: em dev, uma encomenda do Vendedor chega a paga por confirmação manual auditada, pelo consumidor real do COM.
Regras: a forma da transição, da cobrança e da referência vai ao fundador pela coordenação antes do código; sem esquema novo; a via só corre em dev e não contorna a base.
Testes: o consumidor com e sem subscrição, o circuito até paga e a repetição, as três recusas, e a via recusada fora de dev.
```

---

## KAM-268 — Um comando que corre o circuito ponta a ponta contra os simuladores, imprime o traço e diz se fechou

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | M |
| Dependências | KAM-264, KAM-265, KAM-266, KAM-267 |
| Bloqueia | — |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../tools/gate_fase0/README.md`, `../tools/gate_fase0/cenario.py`, `../tools/gate_fase0/consulta.py`, `../tools/meta-sim/src/assinatura.ts`, `../services/agr/src/kamba_agr/verticais/vendedor/nos.py`, `../services/agr/src/kamba_agr/eventos/consumo.py`, `../services/agr/src/kamba_agr/eventos/handlers.py`, `../docs/logs.md`, os blocos do KAM-108 e do KAM-184 |

### Contexto

> **Parado por decisão do fundador de 2026-12-01:** o circuito passa a ser o real, em `staging` (KAM-270 a KAM-284), sem simuladores. O guião do KAM-281 substitui-o como medição, e não como código. Nenhuma caixa muda.

Quinto dos cinco tickets do ambiente ponta a ponta de dev (KAM-264 a KAM-268).

O guião do esqueleto andante (`../tools/gate_fase0/`, passos P0 a P7) é humano e com a Meta real. Não há um comando que corra o circuito contra simuladores. Este ticket escreve-o.

**Não substitui a demonstração do KAM-108.** O passo P0 exige uma mensagem de um telemóvel para um número da Meta, «nunca simulador», e um circuito verde aqui não marca caixa nenhuma do KAM-108 nem prova nada sobre o canal.

O que a leitura do código diz sobre o circuito (**CONFIRMADO** por leitura na `cb7ee4f2`, por medir em execução):

- **O turno do Vendedor não precisa de LLM.** O grafo não recebe o cliente de LLM, e os classificadores estão por ligar. Decidem as regras. «quero comprar …» faz a proposta de carrinho com um botão `confirm:{cart_id}`, e só o *webhook* `interactive` desse botão cria a encomenda. O texto «confirmo» não a cria.
- **O *webhook* tem de trazer o BSUID** (`from_user_id`), que o `tools/meta-sim` já põe. Só com o telefone, a resposta sai `NO_RECIPIENT`.
- **O consumo pela vertical não fecha hoje.** O `agr_servicos` e o `agr_vendedor` subscrevem `payment.manual_confirmed`, e as portas de que precisam estão por ligar (`MarcacaoPorLigar` e `ContactoPorLigar`). O `__main__` não injecta nenhuma das duas.
  - Com o Vendedor activo, que é o que a semente faz, o `agr_vendedor` tem de avisar o cliente, não resolve o contacto e levanta antes do consumo. A rota responde 500, a ponte esgota a escada e o reconciliador repõe o evento durante a janela dele. Não fica recibo nem DLQ, nem para o `agr_servicos`, porque a marca de quem não tem a vertical só se escreve depois dos activos.
  - Com a vertical Serviços também activa, o `agr_servicos` abre a DLQ à sexta tentativa, cerca de 12,6 min depois pela escada do consumo, e o `agr_vendedor` fica como acima.
  - O recibo com efeito vazio só existe num tenant sem nenhuma das duas verticais, que não consegue criar a encomenda.
  - Nenhum ticket aberto liga estas portas. A origem do `booking_id` está devolvida ao fundador desde o KAM-184.

### Objectivo

Que um comando, numa máquina só com Docker e Python, levante a pilha de dev, semeie, percorra o circuito contra os simuladores e diga, por um traço e um código de saída, se ele fechou.

### Critérios de Aceitação

- [ ] **Um comando faz tudo** (por exemplo `make e2e`, com o comando directo escrito): levanta a pilha do KAM-264 com o perfil `consumidores`, semeia (KAM-266), espera pelas sondas, corre o circuito, imprime o traço e deixa a pilha como estava antes, salvo pedido em contrário.
- [ ] **O circuito.** O comando injecta no GWY um *webhook* assinado com o segredo de ensaio e segue, por identificador:
  - a resposta no registo do Graph falso;
  - o botão do carrinho que essa resposta traz;
  - o segundo *webhook*, com esse botão;
  - a encomenda criada;
  - a referência e a confirmação manual, pela via do KAM-267;
  - a encomenda `paga` e o `order.paid`;
  - o consumo do `payment.manual_confirmed` pelo `agr_servicos`, com o estado que o critério seguinte define.
- [ ] **O elo do consumo diz o que aconteceu.** Para cada consumidor, o traço distingue quatro estados: consumo com efeito, recibo com efeito vazio, DLQ, e nem recibo nem DLQ dentro do tecto de espera. Só o primeiro se apresenta como consumo da vertical. Enquanto as portas do AGR estiverem por ligar, o elo sai como `por ligar`, de uma lista fechada no código, com credor escrito. Uma entrada da lista que já não seja verdade falha (declaração morta). A leitura deste elo como verde ou vermelho é *proposta* e volta à coordenação.
- [ ] **O código de saída.** 0 se todos os elos fecharem ou estiverem na lista fechada; 1 se um elo falhar; 2 se o comando não conseguir correr (Docker em baixo, `.env` ausente, porta ocupada). Uma opção estrita faz também do elo `por ligar` um 1. Há um ensaio por código, e um elo cortado de propósito (o consumidor parado) dá 1.
- [ ] **Repete-se.** Duas corridas seguidas dão o mesmo veredicto, e a segunda não conta a encomenda da primeira.
- [ ] **Nada de fora.** A pilha corre sem `litellm` nem facilitador. Depois da corrida, o `dat.llm_call_log` não tem linhas novas, e o `worker-canal-consumidor` continua sem rota para a Internet (KAM-265).
- [ ] **O traço só leva identificadores.** Usa as barreiras do `../tools/gate_fase0/traco.py` (lista fechada, forma e guarda da saída), e um ensaio negativo prova que nem texto de mensagem nem telefone saem, na saída de texto e na de JSON.
- [ ] **O que isto não prova fica escrito na saída.** O comando imprime que não substitui a demonstração do KAM-108.
- [ ] **Corre localmente.** Ligá-lo ao CI mexe em `.github/`, que é do fundador. A ligação fica no bloco como proposta, com o tempo medido de uma corrida. Nada muda em `.github/`, no `ci/thresholds.yaml` nem no `../infra/compose/docker-compose.prod.yml`.

### Detalhes Técnicos

- **Componentes:** um comando novo em `tools/`, o `Makefile`, o `tools/gate_fase0` (reutilizado, sem mudar o guião humano).
- **Esquema:** nenhum.
- **Espera pela decisão do fundador.** A encomenda só chega a `paga` pela via do KAM-267, cuja forma o fundador decide. Até lá, o ticket não arranca por inteiro, mesmo com o KAM-267 fundido em parte, e o elo do pagamento não entra na lista fechada dos elos `por ligar`.
- **O injector assina dentro de um contentor**, com o `tools/meta-sim`, que é TypeScript: a máquina não tem de ter Node, e não há segunda implementação da assinatura.
- **O injector não herda o `.env`.** O `exigirSegredoDeEnsaio` do simulador recusa um segredo igual a um `KAMBA_SECRET_*` do ambiente em que corre.
- **O tempo de espera de cada elo** é configurável e tem um tecto escrito. Um elo que não chega a tempo é um 1 com o nome do elo, e não um bloqueio. O elo `com_pagamentos` só abre depois de `aguarda_pagamento`.
- **Onde vive o código**, sem mexer no `ci/thresholds.yaml`: em `tools/`, com ensaios que cheguem ao estrato `restante`.
- **Fora do âmbito:** a ligação das portas do AGR (`MarcacaoPorLigar` e `ContactoPorLigar`), a demonstração do KAM-108 e o *smoke* com número de teste do KAM-078.

### Testes Requeridos

- O circuito completo, duas vezes seguidas.
- Um elo cortado de propósito, por cada troço do circuito.
- A declaração morta na lista fechada.
- O ensaio negativo do traço.

### Definition of Done

- [ ] Critérios satisfeitos, com o comando, o traço e o tempo de cada corrida registados.
- [ ] Nenhum segredo, telefone real, NIF ou IBAN em ficheiro versionado nem no traço.

### Verificação dos Critérios de Aceitação

**Fechado sem entrega, substituído pela E3, que é o KAM-351 (EPIC-02).** O fundador parou este ticket a 2026-12-01: queria um ambiente real num k3s dele, e não uma pilha verde contra simuladores. A 2026-12-15 decidiu fechá-lo («Sim, fecha-o»), porque a E3 corre a conversa do cliente ponta a ponta contra o *staging* real depois de cada instalação. Nenhum critério foi medido, e nenhum código deste ticket existe. O que dele ainda vale — o circuito seguido por identificador, o traço só com identificadores e o código de saída 0/1/2 — passa à E3 como credor.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Um comando faz tudo | **devolvido** | Não medido: o ticket fecha sem entrega, por decisão do fundador | E3 |
| 2 | O circuito | **devolvido** | Não medido: o ticket fecha sem entrega, por decisão do fundador | E3 |
| 3 | O elo do consumo diz o que aconteceu | **devolvido** | Não medido: o ticket fecha sem entrega, por decisão do fundador | E3 |
| 4 | O código de saída | **devolvido** | Não medido: o ticket fecha sem entrega, por decisão do fundador | E3 |
| 5 | Repete-se | **devolvido** | Não medido: o ticket fecha sem entrega, por decisão do fundador | E3 |
| 6 | Nada de fora | **devolvido** | Não medido: o ticket fecha sem entrega, por decisão do fundador | E3 |
| 7 | O traço só leva identificadores | **devolvido** | Não medido: o ticket fecha sem entrega, por decisão do fundador | E3 |
| 8 | O que isto não prova fica escrito na saída | **devolvido** | Não medido: o ticket fecha sem entrega, por decisão do fundador | E3 |
| 9 | Corre localmente | **devolvido** | Não medido: o ticket fecha sem entrega, por decisão do fundador | E3 |
| 10 | Critérios satisfeitos, com o comando, o traço e o tempo de c | **devolvido** | Não medido: o ticket fecha sem entrega, por decisão do fundador | E3 |
| 11 | Nenhum segredo, telefone real, NIF ou IBAN em ficheiro versi | **devolvido** | Não medido: o ticket fecha sem entrega, por decisão do fundador | E3 |

### Handoff para Claude Code

```text
És o executor do ticket KAM-268 da KAMBÁ (o comando ponta a ponta de dev).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-264 a KAM-268), tools/gate_fase0/README.md, tools/gate_fase0/cenario.py,
tools/meta-sim/src/assinatura.ts e services/agr/src/kamba_agr/eventos/consumo.py.
Objectivo: um comando que levanta a pilha, semeia, corre o circuito contra os simuladores, imprime o traço e sai com 0, 1 ou 2.
Regras: não substitui o KAM-108; o elo do consumo com as portas por ligar não se apresenta como verde; só identificadores no traço; .github/ intocado.
Testes: o circuito duas vezes, um elo cortado por troço, a declaração morta, e o ensaio negativo do traço.
```

---

## KAM-269 — O alvo `uso` do inventário de segredos volta a dar verde: os falsos positivos, as marcas em falta e os nomes fora do inventário

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | fix |
| Prioridade | P2 |
| Estimativa | S |
| Dependências | KAM-010 |
| Bloqueia | — |
| Responsável sugerido | Plataforma/SRE (com o Responsável de Segurança) |
| Documentos de referência | `../tools/secrets_inventory/uso.py`, `../tools/secrets_inventory/README.md` (§4), `../tools/secrets_inventory/tests/test_uso.py`, `../ops/secrets-inventory.yaml`, `../packages/contracts/src/eventos.gerado.ts`, `../docs/evidencia/KAM-076.md` (os nomes das chaves de LLM), o bloco do KAM-264 (critério 8), `tickets/KAM-010.md` (critério 3) |

### Contexto

Credor da caixa 8 do KAM-264 e da linha 1 do DoD dele. O fundador decidiu a 2026-11-30 abrir este ticket, em vez de ler aquele critério só por `esquema` e `cobertura`. O KAM-264 já fundiu e não ganha dependência, para não prender os tickets que dependem dele.

O `python -m secrets_inventory --root .. uso` sai com 1 e **180** erros, em 913 pedidos e 66 ficheiros (**CONFIRMADO**, medido na `9fedf99a`; o bloco do KAM-264 regista os mesmos 180 na `4a12fad5`). O *gate* 4 corre a suite da ferramenta, e nenhum *gate* corre o alvo `uso`: por isso a contagem cresceu sem aviso. Os 180 dividem-se assim:

| Quantos | Onde | O que são |
|---|---|---|
| 132 | `../packages/contracts/src/eventos.gerado.ts` | O `BLOCO_OBRIGATORIOS` casa qualquer lista `obrigatorios`, e o catálogo de eventos usa esse nome de campo. São nomes de campos de evento lidos como segredos, 51 distintos, e nenhum é um `id` do inventário (**CONFIRMADO**). Na árvore de hoje são os únicos achados desta regra, pelo que o lado positivo dela se prova por ensaio |
| 35 | O AGR (11), o `core-ts` (15, sete deles nos `tests_bd`), o GWY (4), o `onboarding-web` (2), o `worker-canal` (2) e o `py-core` (1) | Ocorrências com um nome que não é um literal, sem a marca `kamba:secrets-inventory dinamico <razao>` na linha (**CONFIRMADO**). A maior parte são pedidos por constante (`REF_*`, `SEGREDO_*`). Pelo menos duas não são pedidos (uma *docstring* em `tls/com.py` e o texto que um ensaio procura em `test_social_painel.py`), e algumas são uma porta a delegar ou um duplo de ensaio |
| 13 | `docker-compose.llm.yml` (3), `env_lint` (4), `meta-sim` (1), AGR (5) | Nomes que não estão no inventário. Os três do *compose* são o nome antigo da família `llm_provider_key`, que o inventário tem (**CONFIRMADO**: `../docs/evidencia/KAM-076.md`). Os do `env_lint` são acessos a um dicionário, o do `meta-sim` é de ensaio, e os cinco do AGR são um prefixo que acaba em `__` (uma *docstring* e quatro linhas de ensaio) |

Um verificador que dá 180 erros que ninguém lê não avisa do 181.º.

### Objectivo

Que o alvo `uso` saia com 0 na árvore real, e que continue a sair com 1 quando o código pede um segredo que não está no inventário.

### Critérios de Aceitação

- [x] **Verde na árvore real.** Da pasta `tools/`, o `python -m secrets_inventory --root .. uso` e o `python -m secrets_inventory --root .. all` saem com 0. A saída do `uso`, com a contagem de pedidos e de ficheiros, fica registada.
- [x] **Os 132 deixam de contar por a regra ficar certa**, e não por excluir a pasta `packages/contracts` nem o ficheiro gerado. Um ensaio prova as duas direcções: o `obrigatorios` de um contrato de evento não conta, e o `obrigatorios` do arranque da porta de segredos, em lista literal (`.ts` e `.py`), conta.
- [x] **Cada um dos 35 fica resolvido numa tabela no bloco.** O caso normal, o nome que vem de uma constante, leva a marca com uma razão que diz que famílias o pedido alcança; a constante continua a ser a dona do nome, e nenhum literal a duplica. O que não é um pedido (*docstring*, texto de ensaio, porta a delegar, duplo) reescreve-se, leva a marca com essa razão, ou sai por a regra ficar certa. Não há marca sem razão: um ensaio prova-o por cada forma de comentário que a árvore usa, e outro prova que cada pedido de uma linha é verificado.
- [x] **Cada um dos 13 fica classificado numa tabela no bloco:** falso positivo (com a correcção da regra), nome de ensaio (com a exclusão por ficheiro e a razão no `analise_excluir`, só se esse ficheiro não tiver pedidos verdadeiros), nome antigo de uma família que o inventário já tem (corrige-se o nome em quem o usa), ou segredo em falta. Um segredo em falta não se inscreve sem passar pela coordenação, porque uma entrada nova traz um dono e uma rotação.
- [x] **Continua a morder.** Quatro canários na suite, cada um sobre uma árvore temporária com o inventário real e um ficheiro com o defeito, saem com 1 e nomeiam o ficheiro e a linha: um pedido literal fora do inventário, um pedido dinâmico sem marca, uma variável `KAMBA_SECRET_*` desconhecida e um `obrigatorios` do arranque com um nome desconhecido. Os mesmos quatro correm-se uma vez, por comando, sobre uma cópia da árvore real, e a saída fica no bloco.
- [x] **O KAM-264 fecha.** A caixa 8 dele lê-se com os comandos que a evidência dela já regista: `secrets_inventory --root .. all`, `scan_secrets --root .. tree` e `supply_chain check`, este com a ressalva do `cosign-sem-binario`, que é da máquina (decisão reversível da coordenação, de 2026-11-30). Medidos de novo, a caixa 8 e a linha 1 do DoD ficam marcadas, e mudam as linhas das duas tabelas dele e a contagem «oito marcadas e duas por marcar».
- [x] **A ferramenta diz o estado de hoje:** o `../tools/secrets_inventory/README.md` (a contagem de pedidos do §3 e o §4, que ainda espera pelo KAM-002), a *docstring* do `uso.py` e a do `tests/test_uso.py`.
- [x] **Nenhum portão muda.** Nada muda em `.github/`, no `ci/thresholds.yaml`, no `Makefile` nem nos *rulesets*. A árvore real mede-se por comando e não entra na suite: a suite corre no *gate* 4, e um ensaio sobre a árvore real ligava o alvo a um *gate*. Ligá-lo é decisão do fundador (os passos estão no §4 do README); o ticket mede o tempo do alvo e devolve a medição.

### Detalhes Técnicos

- **Componentes:** `tools/secrets_inventory` e as linhas que ele aponta. Nenhum comportamento de serviço muda. A excepção é o nome das três variáveis do `docker-compose.llm.yml`, se a medição confirmar que é o antigo; esse *compose* é o do *proxy* local.
- **A marca vai na linha da chamada**, e um literal fica na mesma linha que ela: o verificador lê linha a linha.
- **O `__` final:** a família `litellm_virtual_key` exige instância, e cortar o `__` sem mais troca um erro por outro.
- **Esquema:** nenhum.
- **Medir na árvore do ramo**, e não confiar nos números daqui: o KAM-265 e o KAM-266 correm ao mesmo tempo e acrescentam pedidos.
- **Fora do âmbito:** o critério 3 do KAM-010 (a metade do CI), que continua dele.

### Testes Requeridos

- As duas direcções do `obrigatorios`.
- Os quatro canários, e a marca sem razão.
- A árvore real por comando, fora da suite.
- A suite de `tools/secrets_inventory` verde.

### Definition of Done

- [x] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum valor de segredo em ficheiro versionado.

### Verificação dos Critérios de Aceitação

Dez caixas (8 critérios e 2 linhas de DoD), **as dez marcadas**. Medido no ramo `fix/KAM-269-alvo-uso`
a 2026-11-30 e a 2026-12-01, em Windows com o Python 3.13. Sobre a base `6e6147a7` o alvo `uso` sai com 1 e **180**
erros, em 913 pedidos e 66 ficheiros: os números do Contexto, confirmados na árvore do ramo. O KAM-265
e o KAM-266 fundiram entretanto: sobre a `cf14541e` são **183**, em 917 pedidos e 67 ficheiros, e sobre a
`6040a79a` os mesmos **183**, em 920 pedidos e 67 ficheiros. Salvo onde se diz outra coisa, o que se segue foi
medido depois de integrar a `6040a79a`.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Verde na árvore real | **satisfeito** | `python -m secrets_inventory --root .. uso`: `==> uso: 787 pedidos de segredo em 65 ficheiros`, `secrets_inventory: verde.`, saída **0**. `python -m secrets_inventory --root .. all`: saída **0**, com 57 entradas válidas e 11/11 linhas do doc 08 §5. A conta fecha: 920 menos os 132 dos contratos e os 4 do `env_lint` são 784, e as três variáveis do *compose* trocam uma ocorrência por duas (o nome no contentor passa a ser o mesmo) | — |
| 2 | Os 132 deixam de contar por a regra ficar certa | **satisfeito** | Nenhuma exclusão: o `../ops/secrets-inventory.yaml` não muda. A lista não conta quando os campos vizinhos, adjacentes, são `versoes: [números]` antes e `permitidos: [` depois (`ENTRADA_DE_CONTRATO` e `VERSOES_DE_CONTRATO`), que o arranque da porta não tem. `test_o_contrato_de_evento_nao_conta`, `test_o_arranque_da_porta_conta` (`.ts` e `.py`, numa linha e em várias) e `test_e_a_forma_que_decide_e_nao_o_ficheiro`, que põe um arranque dentro do ficheiro gerado e exige que conte, tira um dos dois vizinhos de cada vez, afasta-os da lista, e troca-os por um parecido | — |
| 3 | Cada um dos 35 resolvido numa tabela, e nenhuma marca sem razão | **satisfeito** | A tabela «Os 35». `test_marca_sem_razao_nao_conta` tem uma linha por forma de comentário (`//`, `#`, `/* */` antes e depois da chamada, ` * ` e `<!-- -->`): o fecho do comentário, outro comentário a seguir (`# noqa`, `// eslint-disable-line`), a pontuação, um número e o código a seguir ao fecho não são razão. `test_marca_fora_de_um_comentario_nao_conta` inclui a cadeia que traz o seu `//` ou `#`. `test_cada_pedido_da_linha_e_verificado`: antes, um literal na linha escondia o dinâmico ao lado, e um literal com mais alguma coisa (`"a_" + nome`) não contava | — |
| 4 | Cada um dos 13 classificado numa tabela | **satisfeito** | A tabela «Os 13». Nenhum segredo em falta, e nenhuma exclusão nova. Mais três ocorrências, que vieram com o KAM-265, na última linha | — |
| 5 | Continua a morder | **satisfeito** | `TestCanarios`: os quatro defeitos, o `obrigatorios` em `.ts` (no próprio ficheiro gerado) e em `.py`, cada um com saída 1, um só erro, e o ficheiro e a linha nomeados; e uma árvore sem defeito, com 0. Sobre uma cópia da árvore real (`git checkout-index`), por comando: a tabela «Os canários». Cinquenta e nove mutações do `uso.py` na versão final, corridas por um guião sobre uma cópia e não versionado: morrem todas | — |
| 6 | O KAM-264 fecha | **satisfeito** | A caixa 8 e a linha 1 do DoD dele, com os três comandos medidos de novo no bloco dele | — |
| 7 | A ferramenta diz o estado de hoje | **satisfeito** | O `../tools/secrets_inventory/README.md` (§3: as formas, a contagem e o que não se vê; §4: o que é decisão do fundador, e a medição) e as *docstrings* do `uso.py` e do `tests/test_uso.py` | — |
| 8 | Nenhum portão muda | **satisfeito** | `git diff --name-only refs/remotes/publico/main -- .github ci Makefile` sai vazio. Nenhum ensaio lê a árvore real: o `TestCanarios` copia o inventário e o doc 00 para uma árvore temporária. A medição devolvida: o alvo `all` demora **8,5 s** com a árvore em cache, **29 s** na primeira corrida do `uso` nesta árvore, e entre 1 min 34 s e mais de dois minutos na primeira sobre uma cópia acabada de extrair, nesta máquina Windows. E os três erros que o KAM-265 acrescentou sem aviso, entre a abertura e a entrega deste ticket, são o custo de não o ligar | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando e a saída de cada medição registados | **satisfeito** | As tabelas desta secção | — |
| 2 | Nenhum valor de segredo em ficheiro versionado | **satisfeito** | `python -m scan_secrets --root .. tree`: limpo (3126 ficheiros) | — |

#### Os 35

A linha é a da árvore do ramo na entrega; a marca está na linha da chamada.

| Quantos | Ficheiro | Linhas | Resolução |
|---|---|---|---|
| 1 | `../services/agr/src/kamba_agr/__main__.py` | 604 | Marca: «a constante `SEGREDO_DO_COM` do `tls/com.py` e a dona do nome; alcanca `com_internal_token`» |
| 1 | `../services/agr/src/kamba_agr/__main__.py` | 1064 | Marca: «a constante `SEGREDO_DA_API` do `api_interna.py` e a dona do nome; alcanca `agr_internal_token`» |
| 1 | `../services/agr/src/kamba_agr/__main__.py` | 1077 | Marca: «a constante `REF_SEGREDO_DO_BOT` deste ficheiro e a dona do nome; alcanca `chatwoot_bot_secret`, uma instancia por conta, pedida pelo tenant_id» |
| 1 | `../services/agr/src/kamba_agr/llm/cofre_das_chaves.py` | 92 | Marca: «a porta a delegar em si mesma; a ref vem do chamador e alcanca `litellm_virtual_key` e `litellm_screening_key`» |
| 3 | `../services/agr/src/kamba_agr/llm/cofre_das_chaves.py` | 96, 104, 107 | Marca: «a porta a delegar no provedor; a ref vem do chamador e alcanca `litellm_virtual_key` e `litellm_screening_key`» |
| 1 | `../services/agr/src/kamba_agr/llm/cofre_das_chaves.py` | 128 | Marca: «a constante `REF_DO_TOKEN_DE_LEITURA` deste ficheiro e a dona do nome; alcanca `doppler_llm_chaves_leitura`» |
| 1 | `../services/agr/tests/test_llm_chaves.py` | 49 | Marca: «um duplo de ensaio: `self.segredos` e um dict, e nao o cofre» |
| 1 | `../services/agr/tests/test_social_painel.py` | 302 | Marca: «o texto do `__main__` que o ensaio procura, e nao um pedido» |
| 2 | `../services/gwy/src/server.ts` | 123, 154 | Marca: «a constante `REF_DO_APP_SECRET` do `segredos.ts` e a dona do nome; alcanca `meta_app_secret`» |
| 2 | `../services/gwy/src/server.ts` | 124, 155 | Marca: «a constante `REF_DO_VERIFY_TOKEN` do `segredos.ts` e a dona do nome; alcanca `meta_verify_token`» |
| 1 | `../services/onboarding-web/src/server.ts` | 423 | Marca: «a constante `REF_KEK_DOS_DADOS` deste ficheiro e a dona do nome; alcanca `kek_dados_do_caso`» |
| 1 | `../services/onboarding-web/src/server.ts` | 483 | Marca: «a constante `REF_DA_CREDENCIAL_DO_LOTE` do `lote/interno.ts` e a dona do nome; alcanca `onboarding_lote_token`» |
| 1 | `../services/worker-canal/src/agr_shim.ts` | 136 | Marca: «a constante `SEGREDO_DA_API` deste ficheiro e a dona do nome; alcanca `agr_internal_token`» |
| 1 | `../services/worker-canal/src/ponte.ts` | 181 | Marca: «o nome e um dos da lista fechada `SEGREDOS_DA_PONTE` deste ficheiro; alcanca `agr_internal_token` e `idx_internal_token`» |
| 2 | `../packages/core-ts/src/keyring/tokens.ts` | 108, 109 | Marca: «a constante `REF_DA_KEK` e a dona do nome; alcanca `kek_token_cliente`» |
| 1 | `../packages/core-ts/src/keyring/tokens.ts` | 250 | Marca: «o `token_ref` do canal, lido da base; alcanca `meta_client_token`, instancia do tenant» |
| 4 | `../packages/core-ts/src/onboarding/onboarding.ts` | 505, 506, 770, 771 | Marca: «a constante `REF_DA_KEK` e a dona do nome; alcanca `kek_token_cliente`» |
| 1 | `../packages/core-ts/src/onboarding/onboarding.ts` | 763 | Marca: «a ref do token, guardada pelo onboarding; alcanca `meta_client_token`, instancia do tenant» |
| 2 | `../packages/core-ts/tests_bd/onboarding.bd.test.ts` | 93, 94 | Marca: «um duplo de ensaio a delegar no `OpenBaoFakeProvider`; alcanca o que o ensaio semeia, `kek_token_cliente`» |
| 1 | `../packages/core-ts/tests_bd/onboarding.bd.test.ts` | 848 | Marca: «o ensaio le a ref que o onboarding guardou; alcanca `meta_client_token`, instancia do tenant» |
| 1 | `../packages/core-ts/tests_bd/onboarding.bd.test.ts` | 867 | Marca: «o ensaio le o `pin_ref` que o onboarding guardou; alcanca meta_pin_2fa, instancia do tenant» |
| 1 | `../packages/core-ts/tests_bd/onboarding.bd.test.ts` | 1144 | Marca: «a constante `REF_DA_KEK` e a dona do nome; alcanca `kek_token_cliente`» |
| 2 | `../packages/core-ts/tests_bd/onboarding.bd.test.ts` | 1158, 1159 | Marca: «um duplo de ensaio a delegar no cofre da KEK; alcanca `kek_token_cliente`» |
| 1 | `../libs/py-core/src/kamba_core/idx/__main__.py` | 150 | Marca: «a constante `SEGREDO_DA_API` do `processo.py` e a dona do nome; alcanca `idx_internal_token`» |
| 1 | `../services/agr/src/kamba_agr/tls/com.py` | 181 | Reescrita: era uma *docstring* a citar a forma do código, e não um pedido |

#### Os 13

| Quantos | Onde | Classificação | Resolução |
|---|---|---|---|
| 4 | `../tools/env_lint/lint.py` (`projecto`, `cofre`) | Falso positivo | Regra: em Python, o `get` de um nome que a própria função liga, uma única vez, a `outro.get("chave") or {}` é um acesso a dicionário (`_linhas_de_dicionario`, pelo `ast`). Um parâmetro, um atributo, um nome do módulo ou de uma classe, uma segunda ligação em qualquer ponto da função e uma secção tirada de um nome de cofre, porta ou provedor continuam a contar, e um módulo que o `ast` não leia conta inteiro (`TestDicionarioComNomeDeCofre`) |
| 5 | O AGR (`cofre_das_chaves.py` e quatro linhas de ensaio): `KAMBA_SECRET_LITELLM_VIRTUAL_KEY__` | Falso positivo | Regra: o nome que acaba em `__` é o prefixo a que o código junta a instância. Só em código, e seguido do que lha junta. Confere-se a família, que tem de estar no inventário e de ter instâncias (`test_o_prefixo_confere_a_familia`). Declarado num *compose* ou num `.env`, ou lido inteiro, continua a ser um nome desconhecido (`test_declarado_ou_lido_inteiro_nao_e_um_prefixo`) |
| 1 | `../tools/meta-sim/tests/simulador.test.ts` (`KAMBA_SECRET_VAZIO`) | Nome de ensaio | O ficheiro tem outra variável que convém conferir, pelo que não se exclui: o ensaio passa a usar `KAMBA_SECRET_META_VERIFY_TOKEN`, vazia. O que ele mede não muda |
| 3 | `../infra/compose/docker-compose.llm.yml` (`LLM_KEY_P1` a `LLM_KEY_P3`) | Nome antigo de `llm_provider_key` | Confirmado no `../llm/litellm.config.yaml`, que lê `KAMBA_SECRET_LLM_PROVIDER_KEY__anthropic`, `__openai` e `__google`, e no `../llm/aliases.yaml`, que dá a P1 à `anthropic`, a P2 à `openai` e a P3 à `google`. Muda o nome nos dois lados, como no *compose* de prod |
| 3, fora dos 13 | `../tools/env_dev/tests/test_graph_falso.py` (`KAMBA_SECRET_X`), do KAM-265 | Nome de ensaio | O mesmo que o do `meta-sim`: passa a `KAMBA_SECRET_META_APP_SECRET`. O ensaio mede que a chave existe, e não que nome tem |

#### Os canários sobre uma cópia da árvore real

Sem defeito, a cópia (com a `6040a79a` integrada) dá 787 pedidos, 65 ficheiros e saída 0. Cada linha é uma linha acrescentada ao fim do
ficheiro, e todas saem com 1 e um só erro.

| Defeito | Saída |
|---|---|
| Pedido literal fora do inventário | `services/gwy/src/segredos.ts:34: o codigo pede o segredo 'chave_inventada', que nao esta em ops/secrets-inventory.yaml` |
| Pedido dinâmico sem marca | `libs/py-core/src/kamba_core/idx/__main__.py:177: pedido de segredo com nome dinamico; …` |
| Variável desconhecida | `infra/compose/docker-compose.dev.yml:1028: o codigo pede o segredo 'chave_inventada', …` |
| `obrigatorios` do arranque com um nome desconhecido, em `.ts` | `packages/contracts/src/eventos.gerado.ts:946: o codigo pede o segredo 'chave_inventada', …` |
| O mesmo, em `.py` | `services/agr/src/kamba_agr/__main__.py:1156: o codigo pede o segredo 'chave_inventada', …` |

#### O que fica fora, e onde

- **A `LITELLM_MASTER_KEY` do `docker-compose.llm.yml`** tem o mesmo defeito que as três chaves tinham: o
  config gerado lê `KAMBA_SECRET_LITELLM_MASTER_KEY`. O nome no contentor não é um pedido, o `uso` não o vê,
  e o ticket só autoriza as três. Está no `../docs/evidencia/KAM-076.md` §11.2 e é do KAM-030. Os
  comentários dos *compose* de prod e de *staging* que citam os nomes antigos, e o do `chave_env` no
  `../llm/aliases.yaml`, são a dívida **218**. O ponteiro do KAM-010 para o §4 do README é a **219**.
- **A lista de obrigatórios num ternário** (o `worker-canal`, em `consumidor.ts` e `entrada.ts`) não se lê,
  nem antes nem agora, e há outras formas que a leitura por texto não vê. Estão ditas no §3 do README da
  ferramenta.
- **A pasta `db/` não está nas `analise_raizes`**, desde o KAM-010, e o `uso` não a lê: o `semente_dev.py` do
  KAM-266 incluído. Corrida a regra sobre ela à parte, dá onze achados que hoje não contam: seis nomes
  partidos (`KAMBA_SECRET_DB_` e o papel a seguir) e cinco pedidos dinâmicos sem marca. Alargar as raízes não
  é deste ticket.
- **Revisão adversarial** (subagente independente, sobre a `931e4963`): catorze achados, nenhum P1 e cinco
  P2. Corrigidos: o prefixo `__` numa declaração, as marcas com outro comentário por razão ou dentro de uma
  cadeia, o dicionário, que passou do texto para o `ast`, os ensaios que não seguravam as regras, e as três
  ocorrências do KAM-265, que não estavam escritas. Dos P3 corrigiram-se a vírgula final de um literal, o
  `versoes: []`, a razão do `chatwoot_bot_secret`, o que o README não dizia e as contagens; dois são as
  dívidas 218 e 219. Fica por decisão: um literal que não é só um literal (`get("x", None)`, ou um nome fora
  da forma) sai como «nome dinâmico», que acusa em vez de calar.

### Handoff para Claude Code

```text
És o executor do ticket KAM-269 da KAMBÁ (o alvo uso do inventário de segredos).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-264 e KAM-269), tools/secrets_inventory/uso.py, o README e os ensaios dela,
e ops/secrets-inventory.yaml.
Objectivo: o alvo uso sai com 0 na árvore real e continua a morder.
Regras: corrige a regra; uma exclusão só por ficheiro, com razão, e nunca o catálogo de eventos; nenhuma marca sem razão; a árvore real não entra na suite; um segredo novo no inventário passa pela coordenação; .github/, ci/thresholds.yaml e Makefile intocados.
Testes: as duas direcções do obrigatorios, os quatro canários, e a árvore real por comando.
```

---

## KAM-270 — O ambiente de validação decidido num ADR local: `staging` em k3s, e a lista fechada do que se afrouxa

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | chore |
| Prioridade | P1 |
| Estimativa | S |
| Dependências | KAM-076 |
| Bloqueia | KAM-271, KAM-272, KAM-274, KAM-276 |
| Responsável sugerido | Plataforma/SRE (com o Responsável de Segurança) |
| Documentos de referência | `../docs/adr/README.md`, `../docs/tecnica/09_Topologia_Operacao_Escala.md` (§3.2, e a *proposta* ADR-P06 no §20), `../docs/adr/ADR-L007-ferramenta-de-iac.md`, `../infra/compose/docker-compose.staging.yml`, `../infra/envs/staging/env.yaml`, `../tools/env_lint/lint.py` |

### Contexto

Da primeira onda do ambiente real (KAM-270 a KAM-284): o fundador decidiu a 2026-12-01 um ambiente completo e sem simuladores, em `staging`, num k3s em servidores dele, com contas reais de teste, para validar a compra de ponta a ponta. Substitui, como caminho, o KAM-267 e o KAM-268, que ficam parados.

O `../docs/tecnica/09_Topologia_Operacao_Escala.md` §3.2 propõe *Compose* no Piloto e k3s só depois, e a ADR-P06 está *proposta*, fora do canon. Nenhum ADR canónico decide a orquestração (**CONFIRMADO** por leitura na `da470668`). O fundador escolheu o k3s para este ambiente, e não para o Piloto. Escolheu também `staging`, e não um quarto ambiente: o domínio `dev`, `staging`, `prod` é canon e não muda.

Um ambiente que se desvia da produção sem lista escrita passa a ser uma segunda produção sem dono. Este ticket escreve a lista, e os outros cumprem-na.

### Objectivo

Que a decisão, o âmbito dela e cada desvio face a `prod` estejam escritos num ADR local, por ratificar, antes de haver manifestos ou afrouxamentos.

### Critérios de Aceitação

- [x] **Um ADR local no `../docs/adr/`**, com o número seguinte da sequência `L`, estado *proposta*, e a linha no `../docs/adr/README.md`. Só o fundador o passa a aceite, e o critério não fecha por ele: fica escrito o que falta ratificar.
- [x] **O âmbito está fechado:** vale para o ambiente de validação em `staging`. O ADR diz por escrito que não decide a orquestração do Piloto, que não altera a ADR-P06 e que não cria um quarto valor de ambiente.
- [x] **A lista dos afrouxamentos é fechada e tem forma de tabela:** por linha, a regra que existe e onde se impõe (ficheiro citado), o que muda aqui, quem decide (o fundador, nas de conformidade e segurança), o ticket que a executa, e a prova de que `prod` a recusa. Uma linha sem prova de recusa em `prod` não entra.
- [x] **O que não se afrouxa também está escrito:** assinatura do *webhook*, RLS e isolamento de *tenant*, *ledger* só de acréscimo, guarda do ADR-011, segredos fora do repositório e dados fictícios de loja.
- [x] **Linhas obrigatórias, que o fundador decide uma a uma:** (a) as atestações da loja fictícia fora de `dev` (nível de confiança, *gates* e revisão humana que a semente escreve); (b) os dados pessoais de quem testa, face ao `../docs/tecnica/09_Topologia_Operacao_Escala.md` §6 e ao `dados.classe` do `../infra/envs/staging/env.yaml`; (c) o mecanismo de segredos no cluster, face ao ADR-L002; (d) a forma da máquina de `staging` (4 vCPU e 16 GB) face à pilha, que soma cerca de 25 GB com réplicas e perfis; (e) a lista de saídas de `staging` própria, com o FQDN da *sandbox* e separada da de `prod`; (f) a separação de saídas por serviço, como proposta; (g) a ausência de backups, face à de `prod`. Uma linha sem decisão escrita é uma linha que não vale.
- [x] **A lista das peças reais da compra é fechada** e está aqui: do *webhook* da Meta à baixa do stock, cada peça com «real», «por ligar» ou «fora do caminho». O SMS falso fica «fora do caminho», e uma peça emulada não pode estar «real».
- [x] **O LLM da primeira onda só vê o catálogo**, e o ADR di-lo. O que muda ao ligá-lo às mensagens fica nomeado como pergunta futura ao fundador.
- [x] **Nada muda em `prod`, nem nos ficheiros que o *compose* de prod monta.** O `git diff --name-only refs/remotes/publico/main -- .github ci/thresholds.yaml infra/compose/docker-compose.prod.yml infra/compose/caddy infra/compose/envoy infra/egress/proxy-saida.yaml llm/aliases.yaml llm/litellm.config.yaml` sai vazio. O que `staging` precisar de diferente vai para um ficheiro próprio de `staging`; o que tiver de ser comum vai ao fundador, pela coordenação, antes do código.

### Detalhes Técnicos

- **Componentes:** só documentos.
- **Esquema:** nenhum.
- **Os servidores são do fundador** e ainda não estão entregues: o ADR não os nomeia nem lhes fixa a localização, que é da D1.
- **Fora do âmbito:** instalar, escrever manifestos ou mudar código.

### Testes Requeridos

- `lint_refs` e `lint_contagens` verdes com o ADR novo.
- Uma leitura por agente independente que procura um desvio sem linha na lista.

### Definition of Done

- [x] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [x] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado; a saída arquivada fica redigida.

### Verificação dos Critérios de Aceitação

Medido a 2026-12-01, sobre a `f9c789c7`. O documento é o `../docs/adr/ADR-L013-ambiente-de-validacao.md`, e as
medições por mutação são as do §8 dele.

| # | Critério | Estado | Evidência |
|---|---|---|---|
| 1 | Um ADR local, *proposta*, com a linha no README | **satisfeito** | O `ADR-L013`, com estado **Proposto**, e a linha no `../docs/adr/README.md`. O §9 diz o que falta ratificar, e só o fundador o passa a aceite |
| 2 | O âmbito está fechado | **satisfeito** | ADR §2: não decide a orquestração do Piloto, não altera a ADR-P06 e não cria um quarto ambiente |
| 3 | A lista dos afrouxamentos é fechada e tem forma de tabela | **satisfeito** | ADR §4: vinte e duas linhas, (a) a (v), com regra, mudança, quem decide, quem executa e prova. As que não têm recusa em `prod` **não entram** e estão no §4.2 com a prova devida, pela decisão P0 |
| 4 | O que não se afrouxa está escrito | **satisfeito** | ADR §3, as seis do critério e mais sete |
| 5 | As sete linhas obrigatórias, decididas uma a uma | **satisfeito** | As sete têm decisão escrita do fundador (ADR §4.1). A (a), a (b) e a (c) foram uma a uma. A **(d), a (e), a (f) e a (g) foram aceites em bloco**, com um resumo e não linha a linha, e o fundador confirmou a 2026-12-01, na sessão deste ticket, que em bloco basta para esta caixa |
| 6 | A lista das peças reais da compra é fechada | **satisfeito** | ADR §6: do *webhook* à baixa do stock. Hoje **nenhuma** está «real»; o SMS falso está «fora do caminho»; a ressalva da peça 18 é a decisão P1 |
| 7 | O LLM da primeira onda só vê o catálogo | **satisfeito** | ADR §7, medido por leitura, com a pergunta futura nomeada |
| 8 | Nada muda em `prod`, nem nos ficheiros que o *compose* dele monta | **satisfeito** | O comando do critério sai vazio |

#### Definition of Done

| # | Linha | Estado | Evidência |
|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando e a saída de cada medição | **satisfeito** | ADR §8, e a tabela acima: os oito critérios satisfeitos |
| 2 | Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal | **satisfeito** | `scan_secrets` limpo nos ficheiros em *stage*, e leitura do `git diff` |
| 3 | Nenhum domínio, endereço, nome de nó, porta nem identificador | **satisfeito** | Leitura do `git diff`; a localização dos servidores não está escrita |

#### Decisões

- **Do fundador, 2026-12-01, relatadas pela coordenação:** as do ADR §4.1. Inclui a emenda ao
  `../docs/tecnica/09_Topologia_Operacao_Escala.md` §6 e ao `../infra/ENVIRONMENTS.md` §5.1, que ele autorizou, e
  a excepção (b2), que é risco aceite por ele, *(a confirmar por parecer)*.
- **Do fundador, 2026-12-01, escrita por ele na sessão deste ticket:** a aceitação em bloco da (d), da (e), da (f) e da
  (g) basta para o critério 5.
- **Da coordenação, reversíveis:** o critério do `git diff` no bloco do KAM-272; a dependência do KAM-276 para o
  KAM-275, com o `Bloqueia` recíproco; a frase do KAM-281 sobre o apagamento; e os ensaios do ADR §4.2 como critério
  nos blocos do KAM-271, KAM-272, KAM-275 e KAM-278.
- **Deste ticket, reversíveis:** pôr no §4.2 do ADR a prova devida por linha; escrever a equivalência das políticas de
  rede da linha (r), que o §4 dá ao KAM-272, junto desses critérios; e não mexer no `dados.classe` nem em nenhum *token* da matriz.

#### Revisão adversarial

Uma, por agente independente, sobre a `f7b0a8c9`: quatro achados P1, doze P2 e oito pontos P3. Os que mudavam
recomendações confirmaram-se no código e corrigiram-se numa passagem: o apagamento da conversa, a conta em
`teste_sandbox_ok`, a força de cada prova, o critério em falta no KAM-272, a lista da semente, a categoria do
*screening*, os estados das peças e as linhas (q) a (v).

#### O que fica fora, e onde

- **A ratificação do ADR** é do fundador: o estado continua **Proposto**.
- **O ensaio da borda no KAM-273** (linha (l) do ADR) não é critério no bloco dele, que tem PR aberto: é da coordenação.
- **O critério das fotos do KAM-274** fica sem uso nesta onda, pela decisão (i).
- **O comando de limpeza do KAM-276** apaga o que semeia; o apagamento da conversa é o da (b3).

### Handoff para Claude Code

```text
És o executor do ticket KAM-270 da KAMBÁ (o ADR do ambiente de validação).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-270), docs/adr/README.md, docs/tecnica/09_Topologia_Operacao_Escala.md e infra/compose/docker-compose.staging.yml.
Objectivo: a decisão e a lista fechada dos desvios escritas num ADR local proposto.
Regras: não ratificas; não mudas a ADR-P06 nem o domínio dos ambientes; cada afrouxamento tem a prova de que prod o recusa.
Testes: os linters de documentação e a leitura independente.
```

---

## KAM-271 — O k3s nos servidores: instalação reproduzível, registo de imagens, entrada, TLS e discos

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | M |
| Dependências | KAM-270 |
| Bloqueia | KAM-276, KAM-278, KAM-281, KAM-294 |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../docs/adr/ADR-L007-ferramenta-de-iac.md`, `../infra/README.md`, `../infra/modules/`, `../infra/compose/caddy/Caddyfile`, `../infra/compose/docker-compose.staging.yml`, o bloco do KAM-077 |

### Contexto

Da primeira onda do ambiente real (KAM-270 a KAM-284): o fundador decidiu a 2026-12-01 um ambiente completo e sem simuladores, em `staging`, num k3s em servidores dele, com contas reais de teste, para validar a compra de ponta a ponta. Substitui, como caminho, o KAM-267 e o KAM-268, que ficam parados.

Não há cluster, manifestos, *Helm* nem registo de imagens no repositório: há OpenTofu para um *host* (**CONFIRMADO** por leitura na `da470668`). Os três ou mais servidores e o domínio são do fundador e **ainda não foram entregues**: o ticket escreve e ensaia a instalação sem eles, e fecha com eles.

A soma dos `mem_limit` da pilha de `staging` é de cerca de 25 GB, sem o k3s (**INDÍCIO**: somada por leitura do *compose*, com réplicas e perfis, e não numa máquina).

### Objectivo

Que um k3s de vários nós se instale e se reinstale por um procedimento versionado, com entrada HTTPS pública, discos persistentes e imagens puxadas por *digest*.

### Critérios de Aceitação

- [x] **A instalação é um procedimento versionado** e repetível: aplicado duas vezes, a segunda corrida não muda nada. Sem Ansible nem Terraform, pelo ADR-L007; a versão do k3s e de cada componente fica por *digest* ou soma de verificação.
- [x] **Ensaia-se sem os servidores**, em contentores ou máquinas virtuais locais, com três nós, e o comando e a saída ficam registados. Um nó que se desliga e volta não perde os volumes dos outros.
- [x] **As imagens próprias vêm de um registo por *digest*.** Que registo é, e se é privado, vai à coordenação com opções. Um comando constrói as imagens, envia-as e escreve os *digests* onde os manifestos os lêem, e repetido sobre a mesma árvore dá os mesmos. Ligá-lo ao CI é decisão do fundador. Nenhuma credencial do registo fica versionada.
- [x] **A entrada termina TLS com um certificado que uma cadeia pública valida**, no domínio que o fundador der. `openssl s_client -verify_return_error` sai com 0, e o comando fica registado. Sem domínio, este critério fica por marcar.
- [x] **Os volumes persistem:** um Pod do Postgres recriado noutro momento encontra os dados, e o ensaio prova-o. Não há promessa de alta disponibilidade da base.
- [x] **Administração fora da Internet:** a API do k3s e as consolas não têm porta pública. Um varrimento de portas a partir de fora só mostra as que o fundador aprovou; a lista não se versiona, e a saída arquivada fica redigida.
- [ ] **A forma da máquina fica acertada:** o `../infra/envs/staging/env.yaml` e o `../infra/ENVIRONMENTS.md` dizem o que os servidores são, com o `env_lint` verde, ou o ticket devolve a diferença ao fundador. A decisão (d) do KAM-270 vem antes.
- [x] **A instalação e o comando das imagens recusam qualquer ambiente que não seja `staging`**, antes de tocar num nó ou no registo, e nomeiam o ambiente recusado. Há um ensaio por ambiente. Sem ele, as linhas (d), (g), (o), (p), (s) e (t) do ADR não entram. *(Decisão reversível da coordenação, pelo §4.2 do `../docs/adr/ADR-L013-ambiente-de-validacao.md`.)*
- [x] **Nada muda em `prod`, nem nos ficheiros que o *compose* de prod monta.** O `git diff --name-only refs/remotes/publico/main -- .github ci/thresholds.yaml infra/compose/docker-compose.prod.yml infra/compose/caddy infra/compose/envoy infra/egress/proxy-saida.yaml llm/aliases.yaml llm/litellm.config.yaml` sai vazio. O que `staging` precisar de diferente vai para um ficheiro próprio de `staging`; o que tiver de ser comum vai ao fundador, pela coordenação, antes do código.

### Detalhes Técnicos

- **Componentes:** ficheiros novos em `infra/`, a pasta é do executor.
- **Esquema:** nenhum.
- **O inventário de imagens** do `tools/supply_chain` cobre as imagens que o k3s puxar, por *digest*.
- **O TLS de `prod`** continua a ser do KAM-077: aqui não se fecha nada dele.
- **Fora do âmbito:** os manifestos da pilha (KAM-272) e backups.

### Testes Requeridos

- A instalação duas vezes, com a segunda sem mudanças.
- O volume que sobrevive ao Pod.
- O varrimento de portas e a cadeia TLS, quando houver servidores e domínio.
- A recusa do ambiente, um ensaio por cada um.

### Definition of Done

- [ ] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [x] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado; a saída arquivada fica redigida.

### Verificação dos Critérios de Aceitação

Doze caixas (9 critérios e 3 linhas de DoD): **10 marcadas e 2 vazias**. Medido no ramo `feature/KAM-271-k3s`, integrado com a `ad4c00e9`, a 2026-12-02: em três nós descartáveis e num nó só, em Docker, e no **primeiro servidor do fundador**, reinstalado pelo procedimento como nó único (decisões do fundador de 2026-12-02: cgroup v2, nó único, TLS pelo cert-manager). O servidor, o domínio e o endereço não se escrevem aqui. A saída de cada passo está em `../docs/evidencia/KAM-271.md`; o ensaio é `../infra/k3s/instalacao/ensaio/ensaio.py`, e a suite `../tools/k3s_instalacao/tests` corre no *gate* 4.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | A instalação é um procedimento versionado e repetível | **satisfeito** | `../infra/k3s/instalacao/instalar.sh`, em *bash*, sem Ansible nem Terraform. A segunda corrida dá `mudancas=0` nos três nós, com os ficheiros, os processos e as regras iguais (anexo §2), no nó só (§7.1) e no primeiro servidor, depois de corrigida a CA que o OpenSSL 1.1.1 estragava (§9). O k3s e o arquivo das imagens dele vão por soma no `versoes.env`, conferida antes de escrever (`TestAOrdemDoGuiao`), e cada componente que corre vai por *digest* nos manifestos. Uma corrida interrompida acaba na seguinte | — |
| 2 | Ensaia-se sem os servidores, com três nós; um nó que cai não perde os volumes dos outros | **satisfeito** | Três nós em contentores com systemd, comando e saída no anexo §2. Com o `kam271-b` desligado, os dados dos outros dois lêem-se; quando volta, estão os três (anexo §3). Um nó perdido reinstala-se pelo mesmo comando (§7). O ensaio desliga o `fsync` do etcd, e por isso não prova o disco | — |
| 3 | As imagens próprias vêm de um registo por *digest*, por um comando que dá os mesmos sobre a mesma árvore | **satisfeito** | O registo foi à coordenação com opções, e o fundador escolheu a B (próprio, num servidor, só na rede privada). O `python -m k3s_instalacao imagens` constrói as seis imagens do commit, envia-as e escreve `../infra/k3s/imagens.local.json`, que não se versiona; a segunda volta não envia nada e o ficheiro sai igual (anexo §4). O registo recusa quem não traga certificado de cliente; os certificados nascem no servidor. Não está ligado ao CI | — |
| 4 | A entrada termina TLS com uma cadeia pública, no domínio do fundador | **satisfeito** | No primeiro servidor, com o nome que o fundador escolheu no domínio dele: o cert-manager emite por HTTP-01 pelo Traefik, com a conta ACME preservada, e de fora `openssl s_client -verify_return_error` sai com 0, emitido por Let's Encrypt, válido até 2 de Março de 2027 (anexo §9). Ensaiado antes com um servidor ACME local (§5) | — |
| 5 | Os volumes persistem quando o Pod do Postgres é recriado | **satisfeito** | Um Postgres por nó, com PVC: o Pod recriado é outro e encontra os dados (anexo §3) | — |
| 6 | A administração fica fora da Internet, provado por um varrimento de fora | **satisfeito** | As 65 535 portas TCP do primeiro servidor, a partir de uma máquina na Internet: só respondem as que o fundador aprovou, e a lista não se escreve aqui; a API, o etcd e o kubelet escutam lá e não respondem (anexo §9). Ensaiado antes com isca e controlo (§6) | — |
| 7 | A forma da máquina fica acertada na matriz | **não satisfeito** | Chegou um servidor de 8 vCPU e 23 GiB, e não os três do piso. A linha (d) do ADR-L013 decidiu A quando os servidores chegarem; mudar a matriz (doc 09, `ENVIRONMENTS.md` e `env.yaml`) é do fundador, e a diferença vai-lhe pela coordenação. A matriz continua a dizer uma máquina de 4 vCPU e 16 GB, com o `env_lint` verde | Fundador |
| 8 | A instalação e o comando das imagens recusam qualquer ambiente que não seja `staging` | **satisfeito** | Recusam pela opção, pela configuração e pela marca do servidor (a instalação) e pela opção e pela `KAMBA_ENV` (as imagens), antes de tocar no nó, no `git`, no `docker` ou no registo, e nomeiam o ambiente. Um ensaio por ambiente em `TestRecusa` (as duas suites) e num nó (anexo §1). Um servidor sem a marca recusa-se | — |
| 9 | Nada muda em `prod` | **satisfeito** | O `git diff --name-only refs/remotes/publico/main` do critério sai vazio. `TestProdNaoUsaOK3s` confere que o *compose* de `prod` e os ficheiros que ele monta não nomeiam o k3s, com canário | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando e a saída de cada medição registados | **parcial** | Oito dos nove, com as saídas no anexo; o 7 espera pelo fundador | Fundador |
| 2 | Nenhum segredo nem dado pessoal versionado | **satisfeito** | `python -m scan_secrets --root .. tree`: limpo. O *token*, a CA e os certificados nascem no servidor | — |
| 3 | Nenhum domínio, endereço, nome de nó, porta exposta nem identificador; a saída arquivada redigida | **satisfeito** | A configuração de cada servidor fica fora do repositório (`no.env.exemplo` vazio), e a porta da entrada vem dela; `TestOQueSeVersiona` recusa endereços, chaves e portas nos manifestos. Os nomes do ensaio são os dos contentores dele, e o domínio do ensaio é da zona reservada `.test`. O anexo não leva endereços | — |

#### O que a medição encontrou

- **O k3s 1.37 traz dois componentes que a documentação dele não lista no `--disable` antigo**: o `gateway-api-crd`, que corre Helm, e o `runtimes`. A instalação desliga-os.
- **O provisionador dos discos procura a conta de serviço pelo nome do manifesto de origem**, e com outro nome nenhum volume se criava. Tem ensaio.
- **Com o etcd e o processador lentos, o k3s perde a liderança e reinicia-se.** A instalação espera por um arranque que falhe até ficar pronto, em vez de desistir.
- **No primeiro servidor:** estava em cgroup v1, e o kubelet do Kubernetes 1.35 em diante não arranca assim (CHANGELOG-1.35, #134298); passou a cgroup v2 por decisão do fundador. E o OpenSSL 1.1.1 da Ubuntu 20.04 estragava a CA do registo, que o ensaio (OpenSSL 3) não mostrava.
- **O Traefik sem permissão de ler os nós não monta rota nenhuma**: o desafio do cert-manager dava 404.
- **A revisão adversarial levantou 21 achados**, corrigidos antes do ensaio: entre eles uma corrida interrompida que se dava por feita, regras de entrada que só se confirmavam pela tabela existir, e uma entrada com credencial do cluster.

#### Decisões técnicas, reversíveis

- **O Traefik e o `local-path` não são os que o k3s traz**: são manifestos próprios, com as imagens por *digest*. O `local-path` de origem usa o busybox, que é GPL-2.0 e a política nega. O Traefik lê `Ingress` e `Secret` só no `kamba-staging`, porque o HTTP-01 do cert-manager o pede (decisão do fundador).
- **O cert-manager é o manifesto da versão, fixado por soma**, com as imagens trocadas pelos *digests* do `imagens-do-cert-manager.yaml`; uma imagem que ficasse por etiqueta recusa a instalação.
- **Um nó só (`KAMBA_NOS=1`) sem rede privada**: a interface do cluster é a pública, e as regras fecham-na a tudo o que não esteja aprovado. **Com mais, etcd embebido nos três**, rede dos Pods cifrada por WireGuard, e os segredos do cluster cifrados em repouso.
- **As regras de entrada fecham as interfaces públicas antes do DNAT**, para que uma porta de um Pod ou um `NodePort` caia na mesma regra. Fecham o que entra e não o que sai: a lista de saídas do cluster (linha (t)) não se impõe por elas.
- **A etiqueta das imagens é o resumo da árvore do git**, e o registo é a memória: não se mediu que duas construções dêem o mesmo *digest*.

### Handoff para Claude Code

```text
És o executor do ticket KAM-271 da KAMBÁ (o k3s nos servidores).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-271), docs/adr/README.md, infra/README.md e o bloco KAM-270.
Objectivo: um k3s de vários nós que se instala por procedimento versionado.
Regras: sem Ansible nem Terraform; nenhuma credencial versionada; nenhuma porta de administração pública; o que depende dos servidores fica por marcar, dito.
Testes: a instalação repetida, o volume e o varrimento.
```

---

## KAM-272 — Os manifestos de toda a pilha de `staging` em k3s, com as mesmas regras da cadeia de abastecimento

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | L |
| Dependências | KAM-270, KAM-273 |
| Bloqueia | KAM-275, KAM-276, KAM-278, KAM-279, KAM-280, KAM-281, KAM-294, KAM-310, KAM-350, KAM-351 |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../infra/compose/docker-compose.staging.yml`, `../infra/compose/conjunto-reduzido.yaml`, `../tools/supply_chain/`, `../tools/compose_prod/lint.py`, `../infra/egress/`, `../db/bootstrap.py`, `../db/migrations/README.md` |

### Contexto

Da primeira onda do ambiente real (KAM-270 a KAM-284): o fundador decidiu a 2026-12-01 um ambiente completo e sem simuladores, em `staging`, num k3s em servidores dele, com contas reais de teste, para validar a compra de ponta a ponta. Substitui, como caminho, o KAM-267 e o KAM-268, que ficam parados.

A pilha de `staging` só existe em *compose*. O `tools/supply_chain` já exige *digest* em qualquer `image:` de um YAML (**CONFIRMADO** por leitura do `../tools/supply_chain/imagens.py`), mas o que confere por serviço (`read_only`, utilizador, lista de saídas) lê o *compose*.

### Objectivo

Que toda a pilha de `staging` corra no k3s a partir de manifestos versionados, sem perder nenhuma das propriedades que o *compose* já tem.

### Critérios de Aceitação

- [x] **Todos os serviços do *compose* de `staging` têm manifesto**, ou uma linha numa lista fechada que diz porque não. Um ensaio compara as duas listas e falha se um serviço aparecer só de um lado, com canário.
- [x] **As mesmas propriedades por serviço:** imagem por *digest*, sistema de ficheiros só de leitura, utilizador sem privilégios, capacidades retiradas, limites de CPU e memória. Um ensaio confere-as em cada manifesto e um canário tira uma de cada vez.
- [x] **Saída negada por omissão:** cada serviço só alcança o proxy de saída se a sua lista em `../infra/egress/` tiver destinos, e o proxy só abre os FQDN da lista dele. Mede-se de dentro de dois Pods, um com destino e outro sem, e o comando fica registado. A separação por serviço dentro do proxy é proposta ao fundador, e não se faz sem decisão.
- [x] **A base prepara-se por passos únicos** antes dos serviços que a abrem: o `../db/bootstrap.py` e o Alembic, a preparação do Chatwoot (`db:chatwoot_prepare`) e a do armazenamento (o perfil `sto-proprio` e o *bucket*). Um segundo *apply* não aplica nada de novo. Se um passo falhar, os serviços que dependem dele não arrancam. O perfil `staging-obs` não entra.
- [ ] **A pilha fica saudável** num cluster local de ensaio: todos os Pods prontos, zero reinícios ao fim de 10 minutos, e a prova de saúde de cada serviço responde, com os comandos registados. A mesma medição nos servidores é do KAM-281, que depende do KAM-271.
- [x] **O que ainda não funciona diz-se:** cada serviço por ligar (por exemplo o Chatwoot sem rotas) tem linha na lista, e nenhum é substituído por um simulador.
- [x] **Os portões desta superfície verdes:** `supply_chain` e `scan_secrets`. Alargar um *gate* existente para ler manifestos é decisão do fundador e volta por opções. Nada muda em `.github/`, no `ci/thresholds.yaml` nem no `../infra/compose/docker-compose.prod.yml`.
- [x] **O *compose* de `prod` não monta nem refere nenhum ficheiro de `staging`:** um ensaio percorre os ficheiros próprios de `staging` (manifestos, políticas de rede e objectos de segredo) e falha se o *compose* de `prod` nomear um deles, com um canário que o faz. Se outro ticket já tiver criado o ensaio, este acrescenta os seus ficheiros. Sem ele, as linhas (c), (j), (k), (l), (m), (r), (u) e o resto da (v) do ADR não entram. *(Decisão reversível da coordenação, pelo §4.2 do `../docs/adr/ADR-L013-ambiente-de-validacao.md`.)*
- [x] **O comando que aplica os manifestos recusa qualquer ambiente que não seja `staging`**, antes de falar com o cluster, e nomeia o ambiente recusado. Há um ensaio por ambiente. *(Decisão reversível da coordenação, pelo §4.2 do `../docs/adr/ADR-L013-ambiente-de-validacao.md`.)*
- [x] **As políticas de rede equivalem às redes do *compose* de `staging`:** entrada e saída negadas por omissão, e um ensaio compara, por serviço, com quem fala de um lado e do outro, com um canário que abre um caminho a mais. É a linha (r) do ADR. *(Decisão reversível da coordenação, pelo §4.2 do `../docs/adr/ADR-L013-ambiente-de-validacao.md`.)*
- [x] **Nada muda em `prod`, nem nos ficheiros que o *compose* de prod monta.** O `git diff --name-only refs/remotes/publico/main -- .github ci/thresholds.yaml infra/compose/docker-compose.prod.yml infra/compose/caddy infra/compose/envoy infra/egress/proxy-saida.yaml llm/aliases.yaml llm/litellm.config.yaml` sai vazio. O que `staging` precisar de diferente vai para um ficheiro próprio de `staging`; o que tiver de ser comum vai ao fundador, pela coordenação, antes do código.

### Detalhes Técnicos

- **Componentes:** manifestos novos em `infra/`, e o `../infra/compose/docker-compose.staging.yml` fica fonte de verdade das variáveis.
- **Esquema:** nenhum.
- **Os segredos** entram por objectos do cluster criados à mão ou pelo cofre, e nunca por um ficheiro versionado.
- **Fora do âmbito:** o *host* de `prod` e o *deploy rolling* (KAM-078).

### Testes Requeridos

- A comparação das duas listas, com canário.
- As propriedades por manifesto, com canário.
- As saídas, medidas de dentro de dois Pods.
- A falha do passo da base.
- O *compose* de `prod` sem ficheiros de `staging`, com canário.
- A recusa do ambiente, um ensaio por cada um.
- A equivalência das políticas de rede, com canário.

### Definition of Done

- [ ] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [x] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado; a saída arquivada fica redigida.

### Verificação dos Critérios de Aceitação

Catorze caixas (11 critérios e 3 linhas de DoD): **doze marcadas**, e duas por marcar, que são a mesma: a pilha inteira
num cluster, com credor no KAM-294, aberto neste PR. Medido no ramo `feature/KAM-272-manifestos` sobre a `6f66b274`, a 2026-12-02, em Windows com o Docker
Desktop, num k3s v1.37.2+k3s1 de um nó dentro de um contentor, com o ficheiro de acesso dele e nenhum outro.

Dois instrumentos. O `../tools/k3s_staging/` gera, confere e aplica, e os ensaios dele correm no *gate* 4 (61). O
`python -m k3s_staging.ensaio` levanta o cluster e não corre no CI. As saídas estão em `../docs/evidencia/KAM-272.md`, que leva códigos, nomes e
contagens, e nenhum valor.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Todos os serviços têm manifesto, ou linha numa lista fechada | **satisfeito** | 25 manifestos e o `langfuse` em `../infra/k3s/staging/lista.yaml`, com a razão. `TestListas` falha com cada um dos 25 tirado de um lado e do outro | — |
| 2 | As mesmas propriedades por serviço, com canário | **satisfeito** | `TestPropriedades` compara cada manifesto com o *compose*: imagem por *digest* (ou o Dockerfile, para as nossas), só de leitura, utilizador, capacidades, limites, ambiente, comando, sonda, montagens e redes; 18 mutações comuns em cada uma das 26 implantações e 19 do *compose* em cada serviço. No cluster: utilizador, raiz só de leitura, capacidades a zero, `NoNewPrivs`, `memory.max` e `memory.swap.max` a 0, medidos dentro de quatro contentores (anexo §3.3) | — |
| 3 | Saída negada por omissão, medida de dentro de dois Pods | **satisfeito** | Do `gwy` (com destinos): o proxy deixa a Graph e o Doppler e dá 403 ao resto; a ligação directa a fora é recusada. Do `idx` (sem destinos): nem chega ao proxy. A lista própria é a `../infra/k3s/staging/saidas.yaml` (linha (e) do ADR-L013), e a separação por serviço dentro do proxy não se fez: é a (f), decidida «como hoje». Anexo §3.2 | — |
| 4 | A base prepara-se por passos únicos, e a falha pára os serviços | **satisfeito** | Os cinco passos do `../db/preparar_staging.py`, sem cópia, cada um num `Job` ou no Pod do dono dos dados. Com um passo a falhar: código 1, os seguintes não correm, e um `gwy` aplicado à mão fica sem arrancar, porque monta a marca `base-preparada` que só o fim da preparação cria. Numa segunda aplicação, nenhum dos 99 objectos que o comando escreve muda, medido pela hora da última escrita; a primeira medida apanhou uma política que mudava sempre, já corrigida, e a da corrida final saiu vazia e não conta (anexo §3.1). Os passos dizem «nada a mudar». O `staging-obs` não entra | — |
| 5 | A pilha fica saudável num cluster local de ensaio | **parcial** | Num k3s local, **10 dos 26 Pods** (a máquina não tem memória para todos): 11 contentores prontos e **0 reinícios** ao fim de 600 s, com as sondas a responder. «Todos os Pods prontos» fica por medir | KAM-294 |
| 6 | O que ainda não funciona diz-se | **satisfeito** | `por_ligar` na `lista.yaml`: oito serviços, cada um com a razão e o ticket. Nenhum simulador | — |
| 7 | Os portões desta superfície verdes; nenhum *gate* alargado | **satisfeito** | `supply_chain` e `scan_secrets` conformes (o achado `cosign-sem-binario` é desta máquina, que não tem o binário). Nenhum *gate* lê os manifestos de novo: o `supply_chain` já lia qualquer `image:`. Nada muda em `.github/`, no `ci/thresholds.yaml` nem no *compose* de `prod` | — |
| 8 | O *compose* de `prod` não monta nem refere ficheiro de `staging` | **satisfeito** | `TestProdNaoRefereStaging`, com um canário por ficheiro próprio, nove formas de o nomear, e a pasta-mãe ou uma origem com omissão | — |
| 9 | O comando que aplica recusa qualquer ambiente que não seja `staging` | **satisfeito** | `TestRecusas`: seis ambientes, um ensaio cada, e o que os valores e o processo dizem, tudo antes de falar com o cluster. A segunda trava é o cluster dizer que é `staging` (`kube-system/kamba-ambiente`, escrito pela instalação do KAM-271): sem ela, recusa antes de escrever (anexo §3) | — |
| 10 | As políticas de rede equivalem às redes do *compose* | **satisfeito** | `TestRedes` avalia as políticas versionadas e compara-as, porta a porta, com as redes do *compose* e quatro diferenças escritas (todas mais fechadas, menos o resolvedor, que no *compose* é o do Docker); dez caminhos a mais, cada um apanhado. No cluster, as ligações do anexo §3.2 | — |
| 11 | Nada muda em `prod`, nem nos ficheiros que o *compose* de prod monta | **satisfeito** | O `git diff --name-only` do critério sai vazio | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando e a saída de cada medição | **parcial** | Dez dos onze; o 5 fica parcial | KAM-294 |
| 2 | Nenhum segredo nem dado pessoal versionado | **satisfeito** | `scan_secrets` limpo em cada *commit*; os segredos chegam ao cluster por objectos que o `aplicar` cria, e nenhum vai a argumento, anotação ou registo | — |
| 3 | Nenhum domínio, endereço, nó, porta exposta nem identificador | **satisfeito** | Os FQDN que há são de terceiros; o registo das imagens e o endereço da API não se versionam (o `imagens.local.json` está no `.gitignore`), e o anexo diz de quem é um endereço em vez de o escrever | — |

#### Decisões técnicas, reversíveis

- **Os manifestos geram-se do *compose***, e o ensaio falha se divergirem: duas fontes escritas à mão divergiam.
- **Um resolvedor de nomes próprio do espaço**: o do `kube-system` resolve nomes de fora, e uma consulta tirava dados
  de um Pod sem saída. Só o proxy de saída resolve fora.
- **Os segredos por ficheiro, com o lançador de `prod`** (linha (c), B). Um `Secret` por serviço.
- **A marca `base-preparada`** monta-se em cada Pod que abre a base; sem ela, o cluster não o arranca.
- **A segunda trava** é uma marca que a instalação escreve no cluster, e o `--kubeconfig` nunca é o da máquina.
- **O pedido de memória é metade do limite**, e o de CPU um décimo (*proposta*); o limite é o do *compose*. Da
  coordenação, a 2026-12-02: o primeiro nó tem 23 GiB e a pilha soma 22,6 GiB de limites, pelo que com o pedido igual
  ao limite ficavam Pods por arrancar. Com os três nós do ADR-L013, volta a ser o limite.

#### O que a medição encontrou

- **A marca da base não travava nada**, na primeira versão: o volume existia e nenhum contentor o montava, e o
  kubelet ignora esses volumes. Achado da revisão adversarial; corrigido e medido no cluster.
- **A política que nega tudo mudava a cada aplicação**, por levar listas vazias. Corrigido.
- **A medida da segunda corrida saía vazia**: o `kubectl` não devolve quem escreveu sem `--show-managed-fields`.
  Corrigida, e medida outra vez com um canário que a faz morder.

A revisão adversarial (uma, independente) levantou onze achados e quatro hipóteses: os onze confirmados, todos
corrigidos ou escritos. Das hipóteses, duas ficaram medidas (anexo §4), a janela entre um Pod arrancar e as regras de rede chegarem não se mediu, e a do SNAT do balanceador é do KAM-271.

### Handoff para Claude Code

```text
És o executor do ticket KAM-272 da KAMBÁ (os manifestos da pilha de staging).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-272), infra/compose/docker-compose.staging.yml, tools/supply_chain e o bloco KAM-273.
Objectivo: toda a pilha de staging no k3s, com as propriedades que o compose já tem.
Regras: nada por simulador; nenhum segredo versionado; alargar um gate é do fundador.
Testes: as duas listas, as propriedades, as saídas e a falha da base.
```

---

## KAM-273 — A pilha de `staging` arranca: o `gwy`, o `agr` e o `onboarding-web`, e a borda que encaminha o que os serviços servem

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | fix |
| Prioridade | P1 |
| Estimativa | M |
| Dependências | KAM-076 |
| Bloqueia | KAM-272, KAM-275, KAM-276, KAM-278, KAM-281, KAM-310 |
| Responsável sugerido | Plataforma/SRE (com as equipas de Canais e do AGR) |
| Documentos de referência | `../infra/compose/docker-compose.staging.yml`, `../services/gwy/src/server.ts`, `../services/agr/src/kamba_agr/__main__.py`, `../services/onboarding-web/src/rotas.ts`, `../infra/compose/caddy/Caddyfile`, `../docs/evidencia/KAM-083.md`, `../docs/evidencia/KAM-187.md` |

### Contexto

Da primeira onda do ambiente real (KAM-270 a KAM-284): o fundador decidiu a 2026-12-01 um ambiente completo e sem simuladores, em `staging`, num k3s em servidores dele, com contas reais de teste, para validar a compra de ponta a ponta. Substitui, como caminho, o KAM-267 e o KAM-268, que ficam parados.

Medido por leitura na `da470668`, sem levantar a pilha:

- O bloco do `gwy` no *compose* de `staging` só lhe dá `PORT`, as âncoras do Node e as de saída. O `server.ts` exige a fila, o ambiente e os dois segredos da Meta (**CONFIRMADO**).
- O bloco do `agr` não declara `KAMBA_DB_*`, as senhas da base nem `KAMBA_SECRET_AGR_INTERNAL_TOKEN`, que o arranque exige (**CONFIRMADO** por leitura; que o processo saia é **INDÍCIO** até se levantar a pilha).
- O `onboarding-web` recusa arrancar em `prod` por o SMS ser o falso, e em `staging` não (revisto pelo KAM-574: em `prod` arranca com os SMS `desligado`, e recusa sem a escolha escrita). O que lhe falte em `staging` é **NÃO VERIFICADO**.
- A borda passa `/onboarding/*` sem cortar o prefixo, e as rotas do serviço não o têm (**CONFIRMADO**); que o resultado seja um 404 é **INDÍCIO**.
- A borda não tem rota para o *callback* do facilitador; o Chatwoot só tem `/app/*` (**CONFIRMADO**).

### Objectivo

Que a pilha de `staging` arranque inteira com um ambiente de ensaio, e que a borda chegue a cada rota que os serviços servem hoje.

### Critérios de Aceitação

- [x] **A pilha de `staging` fica verde:** com volumes limpos e variáveis de ensaio, o *compose* de `staging` sai com 0 e sem reinícios ao fim de 5 minutos, com o perfil `sto-proprio` e o *bucket* criado, e sem o `staging-obs`. O comando e a saída ficam registados.
- [x] **O passo da base está escrito** para `staging`: o `../db/bootstrap.py`, o Alembic e a preparação do Chatwoot (`db:chatwoot_prepare`), com a ordem e o que acontece se um falhar. Corre-se duas vezes, e a segunda não muda nada.
- [x] **O `gwy` e o `agr` recebem o que o arranque exige**, pelo *compose* e por variáveis sem valor por omissão. Um ensaio compara o que o *compose* dá com o que o serviço exige no arranque, e um canário tira uma variável.
- [x] **O `onboarding-web` responde** na rota que o dono abre, medida com `curl` através da borda, com o código e o destino registados.
- [x] **A borda de `staging` encaminha o prefixo certo** do `/onboarding/*`, num `Caddyfile` próprio de `staging` (o `../infra/compose/caddy/Caddyfile` é montado pelo *compose* de prod e não muda). O que o serviço serve e a borda não encaminha fica numa lista fechada com a razão, e um ensaio compara as duas.
- [x] **Nada é contornado:** o `NODE_ENV` continua `production`, e nenhuma regra de arranque que hoje recusa deixa de recusar.
- [x] **Nada muda em `prod`, nem nos ficheiros que o *compose* de prod monta.** O `git diff --name-only refs/remotes/publico/main -- .github ci/thresholds.yaml infra/compose/docker-compose.prod.yml infra/compose/caddy infra/compose/envoy infra/egress/proxy-saida.yaml llm/aliases.yaml llm/litellm.config.yaml` sai vazio. O que `staging` precisar de diferente vai para um ficheiro próprio de `staging`; o que tiver de ser comum vai ao fundador, pela coordenação, antes do código.

### Detalhes Técnicos

- **Componentes:** o *compose* de `staging`, um `Caddyfile` próprio dele, e só o código que a medição obrigar a mudar.
- **Esquema:** nenhum.
- **O TLS** não se liga aqui: é do KAM-271 neste ambiente e do KAM-077 em `prod`.
- **Um defeito que apareça e não seja deste âmbito** vai à coordenação com o ficheiro e a linha.

### Testes Requeridos

- A pilha de raiz, duas vezes.
- A comparação do ambiente dado com o exigido, com canário.
- As rotas da borda, uma a uma.

### Definition of Done

- [x] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [x] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado; a saída arquivada fica redigida.

### Verificação dos Critérios de Aceitação

Dez caixas (7 critérios e 3 linhas de DoD): **dez marcadas**. Medido no ramo `feature/KAM-273-staging-arranca` sobre a base `f9c789c7`, com o KAM-282 e o KAM-283 integrados, a 2026-12-01, em Windows com o Docker Desktop. A pilha correu com o projecto `kam273`, de volumes limpos, e desceu com `down -v`.

Dois instrumentos. O `python db/ensaio_pilha_staging.py` precisa da pilha e não corre no CI; o `../tools/compose_prod/tests/test_staging.py` corre no *gate* 4 (36 ensaios). As saídas estão em `../docs/evidencia/KAM-273.md`, que leva códigos, nomes e contagens, e nenhum valor.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | A pilha de `staging` fica verde | **satisfeito** | `docker compose … --profile sto-proprio up -d --wait` sai com **0** duas vezes, de volumes limpos (zero volumes do projecto antes); 300 s depois, 30 contentores `healthy`, **0 reinícios**, nenhum serviço do *compose* sem contentor, o `langfuse` de fora e o *bucket* criado. Anexo §3.1 | — |
| 2 | O passo da base está escrito | **satisfeito** | O `../db/preparar_staging.py` corre os cinco passos pela ordem, e o primeiro que falha pára tudo com 1: medido com cada um a falhar (anexo §3.2). Corrido duas vezes, o esquema, o conteúdo, o acesso, os papéis, as revisões e os *buckets* ficam iguais. **Leitura da letra, decidida pelo fundador:** o `../db/bootstrap.py` redefine sempre as onze palavras-passe que cria, com a mesma senha e outro sal SCRAM, e isso conta como «não muda nada». O ensaio compara os verificadores e só aceita essa diferença, pelo nome | — |
| 3 | O `gwy` e o `agr` recebem o que o arranque exige | **satisfeito** | `TestArranque`: o exigido lê-se do `server.ts` e do `__main__.py` (4 e 16 variáveis), cada segredo é a própria variável com `:?`, e o canário tira cada uma e dá-lhe omissão. Na pilha: o controlo fica `healthy`, e com cada variável vazia o processo sai com 1 (`gwy`) e com 2, 4 ou 6 (`agr`). Anexo §3.3 | — |
| 4 | O `onboarding-web` responde | **satisfeito** | Pela borda, com um convite assinado: `GET /onboarding/entrar` e `GET /entrar` dão **200** e quem responde é o `onboarding-web` (parado, dá 502). As 58 chamadas às rotas do dono chegam-lhe todas, nenhuma 404. Anexo §3.4 | — |
| 5 | A borda de `staging` encaminha o prefixo certo | **satisfeito** | O `../infra/compose/staging/Caddyfile`, com as rotas por nome e o prefixo cortado. `TestBorda` compara-o com as rotas que os serviços declaram: uma rota nova sem linha avermelha, uma forma que o leitor não conhece levanta, e o que fica de fora está numa lista fechada com a razão. Na pilha, 55 pedidos ao que fica de fora dão 404 da borda | — |
| 6 | Nada é contornado | **satisfeito** | `NODE_ENV=production` em todos os serviços Node (`test_nenhum_servico_node_sai_de_production`); nenhuma linha de código de serviço muda, só um comentário. As sondas mudam o `start_period`, e não o que verificam | — |
| 7 | Nada muda em `prod` | **satisfeito** | O `git diff --name-only` do critério sai vazio | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando e a saída de cada medição registados | **satisfeito** | Os sete acima, com as medições no anexo | — |
| 2 | Nenhum segredo nem dado pessoal versionado | **satisfeito** | `python -m scan_secrets --root .. tree`: limpo. Os valores geram-se em cada execução, e o convite e a assinatura também | — |
| 3 | Nenhum domínio, endereço, nó, porta exposta nem identificador | **satisfeito** | Os ficheiros levam nomes de serviço da pilha; a borda do ensaio sai em `127.0.0.1` | — |

#### O que a medição encontrou

- **O Chatwoot não arrancava em `staging`**, e nada o dizia: o `tmpfs` da `/app/tmp` nasce do root, e o Rails saía em ciclo (8 reinícios em dez minutos). Passa a ser do utilizador da imagem.
- **Com 20 s de `start_period`, o `up --wait` desistia** de serviços que já tinham arrancado. Passa a 300 s.
- **Ninguém criava o papel do Chatwoot** (achado 8 do `../docs/evidencia/KAM-076.md`): em `staging` cria-o o `../db/papel_do_chatwoot.py`.
- **O `onboarding-web` não montava o painel do dono** em `staging`, e monta-o em `prod`: faltavam o COM interno e o *proxy* de confiança.

#### Decisões técnicas, reversíveis

- **As rotas do dono têm duas portas**, com o prefixo e na raiz, porque as páginas chamam caminhos absolutos. Dar ao serviço um caminho de base era mudar código que `prod` corre.
- **O guia do ES e a consola da equipa ficam fora da borda**, porque `staging` não os monta. Um ensaio avermelha se o *compose* passar a dar as quatro variáveis do guia.
- **O Chatwoot fica com `/app/*`**, como em `prod`: as outras rotas dele pedem um nome próprio na entrada (KAM-271).
- **O passo da base é um guião e não um serviço do *compose***, para a pilha ter os serviços de `prod` e nenhum a mais. O KAM-272 leva os mesmos comandos para um passo único do cluster.

A revisão adversarial (uma, independente) levantou 17 achados e matou 6 hipóteses: 14 confirmados e 3 plausíveis. Doze dos confirmados e os três plausíveis estão corrigidos aqui; o da letra do critério 2 é o que o fundador decidiu, e o que faltava era este anexo.

### Handoff para Claude Code

```text
És o executor do ticket KAM-273 da KAMBÁ (a pilha de staging arranca).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-273), infra/compose/docker-compose.staging.yml, services/gwy/src/server.ts, services/agr/src/kamba_agr/__main__.py e infra/compose/caddy/Caddyfile.
Objectivo: o gwy, o agr e o onboarding-web arrancam em staging e a borda encaminha o que servem.
Regras: nenhuma regra de arranque afrouxa; o compose de prod não muda; o que for NÃO VERIFICADO mede-se antes de se afirmar.
Testes: a pilha de raiz, o ambiente exigido e as rotas.
```

---

## KAM-276 — A loja e o canal com o número de teste da Meta, fora de `dev`

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | M |
| Dependências | KAM-270, KAM-271, KAM-272, KAM-273, KAM-266, KAM-275 |
| Bloqueia | KAM-278, KAM-281, KAM-296 |
| Responsável sugerido | Equipa de Canais (com Plataforma/SRE) |
| Documentos de referência | `../db/semente_dev.py`, `../packages/core-ts/src/onboarding/cifra.ts`, `../packages/core-ts/src/resposta/credencial.ts`, `../services/gwy/src/webhook.ts`, `../infra/compose/docker-compose.staging.yml`, o bloco do KAM-266, o bloco do KAM-016 |

### Contexto

Da primeira onda do ambiente real (KAM-270 a KAM-284): o fundador decidiu a 2026-12-01 um ambiente completo e sem simuladores, em `staging`, num k3s em servidores dele, com contas reais de teste, para validar a compra de ponta a ponta. Substitui, como caminho, o KAM-267 e o KAM-268, que ficam parados.

A semente do KAM-266 só corre na pilha local de `dev`, e tem de continuar assim. Fora de `dev`, a loja, o canal e a credencial do canal só nascem pelo *Embedded Signup*, que o GWY não monta (**CONFIRMADO** por leitura: o `server.ts` não passa a dependência). O *compose* de `staging` não passa ao consumidor a variável com a instância da credencial (**INDÍCIO**, por leitura; sem ela o envio sai `sem_credencial`, medido no KAM-266).

O número é o de teste da app da Meta, do fundador, com os telemóveis de quem testa registados nela.

### Objectivo

Que um comando de operação deixe em `staging` uma loja fictícia com canal, credencial cifrada e catálogo, ligada ao número de teste, sem afrouxar a semente de `dev`.

### Critérios de Aceitação

- [x] **A semente de `dev` não muda de âmbito:** o comando novo é outro, ou uma opção que a semente de `dev` não aceita. As recusas do KAM-266 continuam a passar na suite, sem edição.
- [x] **O comando recusa `prod` e `dev`** antes de abrir ligação, e nomeia o ambiente. Há ensaio de cada um.
- [x] **Sem a decisão (a) e (b) do KAM-270, o comando não corre:** recusa e diz o que falta. As atestações da loja fora de `dev` são as que o fundador aprovou, e cada uma fica marcada com a origem.
- [ ] **Tudo o que o KAM-266 mediu como necessário fica semeado, e o comando é idempotente:** o *tenant* em `ativo` pelo caminho do produto, o canal, o *entitlement*, o nível de confiança com K1, a chave de pesquisa, os limites e a oferta com quantidade. O índice enche-se pelo caminho real. Duas corridas deixam as mesmas contagens e os mesmos identificadores.
- [x] **Só ofertas sem confirmação do dono** se publicam, a não ser que o KAM-277 decida que a primeira onda a inclui.
- [ ] **A credencial cifra-se** com a KEK do ambiente, e a chave chega ao consumidor por uma variável com a instância fixa, escrita no *compose* ou no manifesto de `staging`. Um ensaio prova que o `clienteDaGraphPorCanal` a abre, e o *token* nunca fica na saída do comando, no registo nem num ficheiro versionado.
- [ ] **O passo da Meta é humano e está escrito por extenso, sem identificadores:** apontar o *webhook* ao domínio, subscrever `messages`, e registar os telemóveis de quem testa na app. O *challenge* responde, um POST assinado com o segredo da app é aceite, e um com outro segredo é recusado. Sem app entregue, este critério fica por marcar.
- [ ] **Uma mensagem de um telemóvel registado** chega ao GWY, ao AGR e tem resposta no mesmo telemóvel, com o tempo medido. Como o BSUID de um telemóvel real se resolve em contacto é **NÃO VERIFICADO** e mede-se aqui. Sem app, fica por marcar.
- [ ] **Dados pessoais:** o telefone de quem testa não aparece em ficheiro versionado, na evidência, no nome de um recurso nem num registo de aplicação. A evidência leva contagens e identificadores internos. O comando diz no fim quantas linhas guardou, e um comando de limpeza apaga-as.
- [x] **Nada muda em `prod`, nem nos ficheiros que o *compose* de prod monta.** O `git diff --name-only refs/remotes/publico/main -- .github ci/thresholds.yaml infra/compose/docker-compose.prod.yml infra/compose/caddy infra/compose/envoy infra/egress/proxy-saida.yaml llm/aliases.yaml llm/litellm.config.yaml` sai vazio. O que `staging` precisar de diferente vai para um ficheiro próprio de `staging`; o que tiver de ser comum vai ao fundador, pela coordenação, antes do código.

### Detalhes Técnicos

- **Componentes:** um comando de operação, o *compose* e o manifesto de `staging`.
- **Esquema:** nenhum.
- **O catálogo** publica-se pelas rotas do COM, como na semente, e nenhuma guarda se salta.
- **O que o KAM-277 decidiu** (fundador, 2026-12-01): este comando é o **único** que declara ou sobe a
  `stock_quantidade`, com o papel de lote (5A; a função da 6B só a baixa), e a loja só tem ofertas `garantido`, sem confirmação do dono (8A).
- **O tecto manual vale para todos os pedidos**, também com ProxyPay (`create_order.ts:668-674`): o limite da loja de
  `staging` fica acima dos valores de teste. O tecto de confiança (revisão `0065`) também, porque a base recusa a cobrança
  acima dele com a encomenda já criada.
- **A limpeza só liberta stock** depois do fim da referência (24 h) mais a folga, ou passando a encomenda a `expirada` na
  mesma operação: uma reserva libertada com a referência ainda pagável deixa pagar sem stock.
- **Fora do âmbito:** o *Embedded Signup*, o registo do número com PIN e os *templates*.

### Testes Requeridos

- As recusas de `prod` e `dev`.
- A credencial aberta e o *token* fora da saída.
- A suite da semente de `dev`, sem edição.

### Definition of Done

- [ ] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [x] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado; a saída arquivada fica redigida.

### Verificação dos Critérios de Aceitação

Medido a 2026-12-02 sobre a `790417e3`, na máquina de desenvolvimento: os ensaios sem base contra um cluster falso, e
os da base num PostgreSQL descartável do *gate* 8. **Nada correu no nó**: as chaves da Meta e da Anthropic não existem,
e as acções no servidor pedem autorização. O comando é o `../db/loja_staging.py`; os ensaios são o
`../db/tests/test_loja_staging.py`; a medição está em `../docs/evidencia/KAM-276.md`.

A 2026-12-02, sobre a `eb64330e`, correu no nó de `staging` a parte que o utilizador autorizou: `semear --sem-activar`
e `contar`, com identificadores da Meta **fictícios** por decisão do fundador. A loja lê agora os segredos da base do
Secret do nó, pelo molde do KAM-294 (evidência, §9). Nenhuma caixa muda.

| # | Critério | Estado | Evidência |
|---|---|---|---|
| 1 | A semente de `dev` não muda de âmbito | **satisfeito** | Comando novo; o `git diff` da `publico/main` para o `../db/semente_dev.py` e o ensaio dele sai vazio, e os 25 ensaios dele passam na mesma corrida (65, OK) |
| 2 | Recusa `prod` e `dev` antes de abrir ligação, e nomeia o ambiente | **satisfeito** | `TestTravas`: um ensaio por ambiente e por trava, zero pedidos ao cluster na primeira, só a pergunta do ambiente na segunda, e nenhum `ligar` dentro; o passo de dentro recusa pelo ficheiro e fora de um Pod. Mutação: sem a primeira trava, 14 falhas; sem a segunda, 3; sem a de dentro, 25 |
| 3 | Sem as decisões (a) e (b), não corre; atestações aprovadas e marcadas | **satisfeito** | As duas estão decididas (`../docs/adr/ADR-L013-ambiente-de-validacao.md` §4.1: (a) B, (b) A). Sem a marca da (b4), recusa e nomeia a variável. As atestações levam o actor e a evidência da linha (a), e a única de origem humana é a da categoria, do fundador (`test_as_atestacoes_vao_marcadas_e_so_a_categoria_e_humana`) |
| 4 | Tudo semeado, idempotente, índice pelo caminho real | **parcial** | A base: duas corridas deixam as mesmas linhas, com o `ctid` (`test_duas_corridas_deixam_as_mesmas_linhas`), e o stock só se declara ou sobe; com `--sem-activar` a loja pára antes do `activar`, para a conta do KAM-278 nascer antes, sem sinal (linha (q)). **No nó** (§9): `semear --sem-activar` duas vezes, com as mesmas 23 linhas e as mesmas contagens, e a `tenant_state_log` a zero. **Por medir:** a oferta publicada e o índice, que pedem o *screening* real e o modelo; sem chave o produto fica `condicional` e o comando pára, como deve. Credor: as chaves do fundador (Anthropic) e a corrida no nó |
| 5 | Só ofertas sem confirmação do dono | **satisfeito** | As três ofertas são `garantido`; a confirmação do dono nasce só do `stock_modo` `confirmar_dono` (`../services/com/src/orders/cart.ts`), e o comando recusa uma oferta com outro modo |
| 6 | A credencial cifra-se, chega ao consumidor, e o *token* não sai | **parcial** | A variável com a instância fixa está no *compose* de `staging` e não no de `prod`; o *token* não aparece no `stdout`, no `stderr`, no `Job` nem no ficheiro, só no `Secret` transitório, que se apaga com o `Job` e o registo dele, e um passo que falha sai redigido; ruído em vez do *token* só por extenso (`TestCredencial`). **Por medir:** a abertura pelo `clienteDaGraphPorCanal` **no cluster** (`verificar`). Credor: a corrida no nó, e as chaves do fundador (Meta) para o *token* verdadeiro. **Achado** (§9.3): depois do KAM-294, a `credencial` não tem a KEK nesta máquina, e o *token* passa a entrar pelo comando `segredos` do nó. Credor: esse comando, com o *token* real da Meta |
| 7 | O passo da Meta, escrito e medido | **parcial** | Escrito por extenso e sem identificadores na evidência, §5. O *challenge* e os dois POST ficam por medir. Credor: chaves do fundador (Meta) |
| 8 | Uma mensagem de um telemóvel registado | **não satisfeito** | Sem app. Credor: chaves do fundador (Meta) |
| 9 | Dados pessoais, contagens e limpeza | **parcial** | O comando não recebe telefone nenhum, e a saída leva identificadores internos e contagens (`linhas_guardadas`). A limpeza destrói os volumes da base, da fila e do armazenamento, e recusa com uma referência pagável (`TestLimpar`, `test_pagaveis_conta_o_prazo_e_a_folga`). **Por medir:** a destruição no nó |
| 10 | Nada muda em `prod` | **satisfeito** | O comando do critério sai vazio |

#### Definition of Done

| # | Linha | Estado | Evidência |
|---|---|---|---|
| 1 | Critérios satisfeitos | **parcial** | Cinco de dez; os cinco que faltam pedem o nó ou as chaves |
| 2 | Nenhum segredo nem dado pessoal versionado | **satisfeito** | `scan_secrets staged` limpo, e leitura do `git diff` |
| 3 | Nenhum domínio, endereço nem identificador | **satisfeito** | Leitura do `git diff`: os identificadores da Meta chegam pelos valores e não se imprimem; os dos ensaios são fictícios, da série do ticket |

#### Decisões

- **Deste ticket, reversíveis:** o comando corre no cluster por `Job`s, com o código em `python -c`, porque a imagem
  pode ser anterior; o *token* entra pela entrada; o `limpar` é a destruição dos volumes da linha (b3), porque
  nenhuma linha da loja se apaga pelos papéis do produto (três tabelas só de acréscimo, e nenhum `DELETE` nas outras);
  a folga da referência é de 2 h, *proposta*; a loja não tem conta de pagamento nem confirmador, que são do KAM-278.
- **Para a coordenação:** a ordem da linha (q) — a conta antes da activação — fica possível com
  `semear --sem-activar`, a conta do KAM-278, e `semear`; o bloco do KAM-278 pode dizê-lo (evidência, §7).

#### Revisão adversarial

Uma, por agente independente, sobre a `dc3c19c5`: dois P2 e sete P3, nenhum P1, todos corrigidos numa passagem com
ensaio. Os dois P2: o passo de dentro aceite pelo ficheiro, com uma só trava, em qualquer imagem da base; e a limpeza,
que falhava com o PV ainda a sair. A lista está na evidência, §8.

### Handoff para Claude Code

```text
És o executor do ticket KAM-276 da KAMBÁ (a loja e o canal fora de dev).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-276), db/semente_dev.py, packages/core-ts/src/resposta/credencial.ts e os blocos KAM-266 e KAM-273.
Objectivo: uma loja fictícia com canal e credencial em staging, ligada ao número de teste.
Regras: a semente de dev não se afrouxa; o token não sai; telefones de testadores não ficam versionados nem em registos.
Testes: as recusas, a credencial, o webhook e a suite da semente.
```

---

## KAM-280 — Os lotes e os *jobs* agendados no cluster, e o fim do credor em círculo

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | M |
| Dependências | KAM-272, KAM-278, KAM-279 |
| Bloqueia | KAM-281, KAM-309 |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../services/agr/src/kamba_agr/retencao.py`, `../db/particoes.py`, `../services/com/src/reservations/scheduler.ts`, `../services/com/src/orders/reconcile.ts`, `../services/com/src/orders/owner_confirmation.ts`, `../packages/core-ts/src/pagamentos/proxypay/reconcile.ts`, `../packages/core-ts/src/screening/reanalise.ts`, os blocos KAM-045, KAM-046, KAM-048, KAM-071 e KAM-078 |

### Contexto

Da primeira onda do ambiente real (KAM-270 a KAM-284): o fundador decidiu a 2026-12-01 um ambiente completo e sem simuladores, em `staging`, num k3s em servidores dele, com contas reais de teste, para validar a compra de ponta a ponta. Substitui, como caminho, o KAM-267 e o KAM-268, que ficam parados.

Vários *jobs* existem como código e nada os chama a horas. Os blocos do KAM-045, do KAM-046 e do KAM-048 nomeiam o KAM-071 como agendador; o KAM-071 está fundido e devolve-o ao KAM-078, que está aberto e trata de *deploy* (**CONFIRMADO** por leitura dos blocos). Dois processos já têm ciclo próprio em *compose*: o `onboarding-lote` e o `offboarding-dados`.

A lista a seguir é a que se mediu por leitura. O que está marcado **NÃO VERIFICADO** não se afirma que esteja por agendar: mede-se primeiro.

- Retenção e purga; partições dos meses seguintes; expiração de reservas; prazo da confirmação do dono; lembretes de marcação; reconciliação de encomendas; reconciliação do ProxyPay (com o KAM-278); `reanalisar` do *screening* quando a política muda.
- **NÃO VERIFICADO** quem os chama: *billing* e régua; varredura de orçamento; reconciliação do provisionamento; reconciliador de eventos; restauro mensal.

### Objectivo

Que cada *job* da lista corra por si no ambiente de validação, ou esteja escrito porque não, e que os blocos deixem de apontar em círculo.

### Critérios de Aceitação

- [x] **Um inventário versionado dos *jobs***, um por linha: ponto de entrada, papel da base, periodicidade com a fonte, onde corre hoje e quem o chama. As linhas NÃO VERIFICADO do Contexto saem resolvidas, com ficheiro e linha. Um ensaio compara o inventário com os pontos de entrada, com canário.
- [ ] **Cada *job* que falte agendar tem um objecto de agendamento** no manifesto, com papel da base próprio, concorrência proibida onde o código a não suporte e prazo máximo. Um ensaio confere as três coisas em cada um.
- [x] **O *job* corre:** para cada um, duas execuções seguidas em dados fictícios com o código de saída, e a segunda sem efeito a mais onde o código é idempotente. A falha de um *job* fica visível, e nenhum repete sem limite.
- [x] **Uma linha vencida expira por si:** um prazo do dono vencido é tratado pelo agendamento, e não por comando, dentro da periodicidade escrita. A expiração das reservas **não** se agenda aqui.
- [x] **O círculo acaba:** as células de credor do KAM-045, do KAM-046 e do KAM-048 passam a apontar para este ticket no que toca ao agendamento de `staging`, e a frase do KAM-071 também. Nenhuma caixa desses blocos muda. O agendamento de `prod` continua do KAM-078.
- [x] **Nada muda em `prod`, nem nos ficheiros que o *compose* de prod monta.** O `git diff --name-only refs/remotes/publico/main -- .github ci/thresholds.yaml infra/compose/docker-compose.prod.yml infra/compose/caddy infra/compose/envoy infra/egress/proxy-saida.yaml llm/aliases.yaml llm/litellm.config.yaml` sai vazio. O que `staging` precisar de diferente vai para um ficheiro próprio de `staging`; o que tiver de ser comum vai ao fundador, pela coordenação, antes do código.

### Detalhes Técnicos

- **Componentes:** manifestos, e só o código que faltar para o ponto de entrada.
- **Esquema:** nenhum.
- **A expiração das reservas fica adiada** (fundador, 2026-12-01, trazida pela coordenação): vai para o ticket da
  expiração automática, a abrir pela coordenação (a 9B do KAM-277). O inventário escreve-a como não agendada, com a
  razão. O prazo do dono mantém-se.
- **Um *job* que precise de segredo** recebe-o pelo cofre do cluster.
- **Fora do âmbito:** o agendamento em `prod` e o canal dos alertas.

### Testes Requeridos

- O inventário comparado, com canário.
- Duas execuções de cada *job*.
- A linha vencida que expira sozinha.

### Definition of Done

- [ ] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [x] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado; a saída arquivada fica redigida.

### Verificação dos Critérios de Aceitação

Entregue no PR #308 (`feature/KAM-280-jobs-agendados`). A evidência, com os comandos e as saídas, está em
`../docs/evidencia/KAM-280.md`. As caixas acima marcam-se por esta tabela; a do critério 2 e a primeira da DoD ficam vazias. **Seis critérios, cinco
satisfeitos**; a reconciliação do ProxyPay e a cobrança esperam pelo serviço do KAM-278, e o nó de `staging` não foi
tocado. A retenção e a auditoria seguem a decisão do fundador de 2026-12-02 (opção A nas duas, trazida pela
coordenação).

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Inventário versionado, as linhas NÃO VERIFICADO resolvidas, e um ensaio que o compara com os pontos de entrada, com canário | **satisfeito** | `../infra/k3s/staging/jobs.yaml`: 23 *jobs*: três agendados, um dentro de outro (as partições, na retenção), quatro em ciclo próprio e 15 por agendar, cada um com a razão. `python -m k3s_staging --root .. jobs` dá o `ficheiro:linha` de cada ponto de entrada, e o lint falha se o texto lá não estiver ou se o comando não o chamar (`TestOInventario`, com canário). A comparação ao contrário (um ponto de entrada novo sem linha) não se faz | — |
| 2 | Cada *job* que falte agendar tem um objecto de agendamento, com papel da base próprio, concorrência proibida e prazo, e um ensaio confere as três coisas | **parcial** | Três `CronJob` em `../infra/k3s/staging/manifestos/30-jobs.yaml`, gerados do inventário: o `prazo-do-dono` (a cada minuto), a `retencao-e-purga` (03:00 UTC, na imagem do AGR, com as partições M+1 e M+2 dentro dela) e a `verificacao-da-auditoria` (02:30 UTC, na imagem da base). Cada um com o seu molde (o mecanismo do KAM-294: um ConfigMap sem valores) e só as chaves do Secret dos valores que esse molde lê, pelo que o papel da base é o dele (o lint deriva o papel dessas chaves e compara com o declarado), `concurrencyPolicy: Forbid`, `activeDeadlineSeconds` e `startingDeadlineSeconds`; `TestOsCronJobs` confere-as, com canário cada uma. Dos outros, 15 ficam escritos porque não (a âncora da auditoria espera pelo destino WORM do KAM-079). **O que falta à letra:** a reconciliação do ProxyPay e a cobrança, que vivem no serviço do KAM-278, por fundir | KAM-278 |
| 3 | Duas execuções seguidas em dados fictícios, com o código de saída; a falha visível e sem repetição sem limite | **satisfeito** | No k3s de ensaio (`../tools/k3s_staging/ensaio_jobs.py`), os três: o `prazo-do-dono` pelo horário, código 0 e 0 e a segunda sem efeito; a `retencao-e-purga` e a `verificacao-da-auditoria` a partir do `CronJob` (o horário é diário), código 0 e 0 cada, a segunda volta da retenção sem partição nova e a verificação a dizer «cadeia intacta» as duas vezes. Com a cadeia do `kamba_app` estragada no molde, o `prazo-do-dono` fica `Failed`, um Pod, código 1, `backoffLimit: 0`, no histórico; os três têm o mesmo `backoffLimit` e histórico | — |
| 4 | Um prazo do dono vencido expira pelo agendamento, dentro da periodicidade; as reservas não se agendam | **satisfeito** | No k3s de ensaio, uma encomenda `pendente` há 20 minutos passou a `cancelada/expirada` 46 s depois de o `CronJob` existir, sem comando, com causa `ttl` e actor `sistema`; a que estava no prazo ficou `pendente`. A expiração das reservas está por agendar no inventário, com o KAM-289. O nó de `staging` fica por medir | — |
| 5 | As células de credor do KAM-045, KAM-046, KAM-048 e a frase do KAM-071 apontam para este ticket no agendamento de `staging` | **satisfeito** | Sete células reapontadas no EPIC-04 (1.38) e no EPIC-07 (1.76), com o de `prod` no KAM-078. Nenhuma caixa desses blocos mudou | — |
| 6 | Nada muda em `prod` nem nos ficheiros que o *compose* de `prod` monta | **satisfeito** | O `git diff --name-only refs/remotes/publico/main` sobre a lista do critério sai vazio | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando e a saída de cada medição | **parcial** | Cinco dos seis; o 2 fica parcial | KAM-278 |
| 2 | Nenhum segredo nem dado pessoal versionado | **satisfeito** | `scan_secrets` limpo em cada *commit*; os moldes dos *jobs* não levam valores, os valores nascem no nó (o comando `segredos` do KAM-294) e o `aplicar` não cria Secret nenhum para os *jobs* (`TestAplicarOsJobs`) | — |
| 3 | Nenhum domínio, endereço, nó, porta exposta nem identificador | **satisfeito** | O ensaio correu num k3s em contentor, com endereços de documentação nos ensaios; o anexo não leva nenhum | — |

#### Decisões técnicas, reversíveis

- **O instante do pedido ao dono é o `atualizado_at`**, por não haver coluna própria e o ticket não mudar o esquema:
  nunca expira antes do prazo, e um segundo pedido ao dono recomeça a contar.
- **O *job* usa a cadeia do `kamba_batch` que os valores de `staging` já montam** (a do publicador), com o nome do COM
  do lado de dentro; não há valor novo no nó, e o lint recusa uma variável que os valores não tenham.
- **`backoffLimit: 0` e prazo de 50 s:** uma volta falhada não se repete; a seguinte é a do minuto seguinte.
- **As partições correm dentro da retenção**, como o `kamba_core.retencao.jobs` já as chama, e não num `CronJob`
  próprio: o inventário di-lo com o estado `dentro_de`. A imagem do AGR passa a copiar o `db/particoes.py` e o
  `db/rls.py`, e o `db/rls.py` tolera a falta do Alembic, que só as migrações usam.
- **A âncora da auditoria fica por agendar** (decisão do fundador): escrevê-la num disco do nó não é prova fora do
  sistema, e o destino é do KAM-079.

### Handoff para Claude Code

```text
És o executor do ticket KAM-280 da KAMBÁ (os lotes agendados no cluster).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-280), services/com/src/reservations/scheduler.ts, db/particoes.py e o bloco KAM-078.
Objectivo: cada job da lista corre por si no cluster, ou está escrito porque não.
Regras: o que é NÃO VERIFICADO mede-se antes; prod não muda; nenhuma caixa dos blocos apontados muda.
Testes: o inventário, as execuções e a linha vencida.
```

---

## KAM-281 — O guião da compra real com um telemóvel: o que se corre, o que se mede e o que conta como verde

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | M |
| Dependências | KAM-271, KAM-272, KAM-273, KAM-274, KAM-275, KAM-276, KAM-277, KAM-278, KAM-279, KAM-280, KAM-282, KAM-283, KAM-284, KAM-294 |
| Bloqueia | KAM-297 |
| Responsável sugerido | Plataforma/SRE (com as equipas de Canais e de Pagamentos) |
| Documentos de referência | `../tools/gate_fase0/README.md`, o bloco do KAM-078 (critério do *smoke*), o bloco do KAM-268, o bloco do KAM-108 |

### Contexto

Da primeira onda do ambiente real (KAM-270 a KAM-284): o fundador decidiu a 2026-12-01 um ambiente completo e sem simuladores, em `staging`, num k3s em servidores dele, com contas reais de teste, para validar a compra de ponta a ponta. Substitui, como caminho, o KAM-267 e o KAM-268, que ficam parados.

É a medição que fecha a primeira onda. Não substitui o KAM-108 nem o *smoke* do KAM-078: corre numa loja fictícia, com o número de teste e a *sandbox*, e não abre a produção. O KAM-268, parado, media o mesmo circuito com simuladores; este não usa nenhum.

### Objectivo

Que um guião curto e repetível prove, com um telemóvel verdadeiro e a *sandbox* do ProxyPay, que a compra funciona no cluster, e que diga com clareza o que não prova.

### Critérios de Aceitação

- [ ] **O guião está escrito por passos**, cada um com o que se faz, quem o faz (pessoa ou comando), a prova e o prazo: mensagem ao número de teste, pesquisa, carrinho, confirmação, referência do ProxyPay, pagamento na *sandbox*, `paga` e stock descontado. Corre-o alguém que não o escreveu.
- [ ] **Verde é cumprir tudo:** a primeira resposta ao cliente em 15 s ou menos em cada uma das três corridas (o mesmo tecto do KAM-078, e não o p95 de 20 execuções dele), a encomenda em `paga` em 60 s ou menos depois do pagamento (o prazo do KAM-078), a referência recebida no telemóvel igual à da cobrança, um só aviso de paga, o disponível a descer uma vez, e um só `order.paid`. Três corridas seguidas, com a tabela das medições.
- [ ] **A pilha nos servidores:** todos os Pods prontos, zero reinícios ao fim de 10 minutos e a prova de saúde de cada serviço, com o comando registado e a saída redigida.
- [ ] **Nenhum simulador:** o guião confere, antes de correr, que nenhuma peça da lista do ADR do KAM-270 está substituída, e uma substituição torna a corrida inválida e não verde.
- [x] **Os estados que não são verde estão escritos:** vermelho (um passo falhou), inconclusivo (a Meta ou o facilitador indisponíveis) e inválido (uma peça emulada ou dados reais). Um inconclusivo não conta como verde.
- [x] **O que não fica provado** está escrito na mesma página: carga, alta disponibilidade, backups, o Vendedor com LLM, voz, *handoff*, reembolso, a confirmação do dono se o KAM-277 a deixar de fora, e `prod`.
- [ ] **Dados pessoais:** o telefone de quem testa não aparece no guião, na tabela nem num registo. A evidência leva contagens, tempos e identificadores internos. O guião termina em duas fases, por esta ordem: **exporta a evidência sem dados pessoais** (as contagens do *ledger* e da auditoria, os tempos e os identificadores internos) e **destrói os volumes** da base, da fila e do armazenamento, com o comando e a prova de que não existem (linha (b3) do `../docs/adr/ADR-L013-ambiente-de-validacao.md`; o caminho de apagamento do produto não apaga hoje a conversa). Testa quem a linha (b2) deixa: se o ambiente estiver fora de Angola e não houver parecer, só o telemóvel do próprio fundador. Um ensaio sobre a evidência arquivada procura padrões de telefone e falha se os achar.
- [x] **Nada muda em `prod`, nem nos ficheiros que o *compose* de prod monta.** O `git diff --name-only refs/remotes/publico/main -- .github ci/thresholds.yaml infra/compose/docker-compose.prod.yml infra/compose/caddy infra/compose/envoy infra/egress/proxy-saida.yaml llm/aliases.yaml llm/litellm.config.yaml` sai vazio. O que `staging` precisar de diferente vai para um ficheiro próprio de `staging`; o que tiver de ser comum vai ao fundador, pela coordenação, antes do código.

### Detalhes Técnicos

- **Componentes:** o guião e o que faltar para medir, sem mudar serviços.
- **Esquema:** nenhum.
- **O que o KAM-277 deixou de fora** (fundador, 2026-12-01), e o guião lista como não provado: a confirmação do dono
  (8A) e a expiração automática (9A). Um pedido por pagar prende o stock da loja de teste: o guião diz como se repõe
  entre corridas, pela limpeza do KAM-276 e com a regra dela.
- **Um pagamento com valor diferente** não tem quem o trate: ninguém consome o `payment.failed`, e a encomenda fica à
  espera só com alerta. Se o KAM-279 não o mudar, fica escrito como não provado.
- **Nesta onda o LLM só vê o catálogo.** Um passo do guião que leve mensagem de cliente a um modelo invalida a corrida.
- **Quem testa** dá o telefone directamente na app da Meta: nunca por chat nem por ficheiro.

### Testes Requeridos

- Três corridas seguidas do guião.
- O ensaio que procura telefones na evidência, com um canário fictício da série 999.
- A corrida inválida por uma peça emulada, provada.

### Definition of Done

- [ ] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [x] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado; a saída arquivada fica redigida.

### Verificação dos Critérios de Aceitação

Medido a 2026-12-02 sobre a `eb64330e`, na máquina de desenvolvimento: os ensaios contra um cluster falso e um
cursor falso, 27 mutações às guardas, e as consultas num PostgreSQL descartável do *gate* 8 migrado até à
cabeça, pelos dois papéis das leituras. **Nada correu no nó**:
as chaves de terceiros não estão no cofre, e o KAM-278, o KAM-279, o KAM-280 e o KAM-284 estão por fundir. O guião
é `../docs/runbooks/compra-real-staging.md`; o comando é `../tools/compra_real/`; a medição está em
`../docs/evidencia/KAM-281.md`.

| # | Critério | Estado | Evidência |
|---|---|---|---|
| 1 | O guião por passos, com quem, prova e prazo, corrido por quem não o escreveu | **parcial** | Escrito: o guião, §1, §2 e §5, cada passo com quem, o que se faz, a prova e o prazo, da mensagem ao `paga` e ao stock. **Por fazer:** o pedido exacto do pagamento simulado na *sandbox* (NÃO VERIFICADO até haver chaves; credor o KAM-278), e a corrida por outra pessoa (credor: a campanha) |
| 2 | Verde é cumprir tudo, três corridas seguidas, com a tabela | **parcial** | A regra está no comando e tem ensaio: a primeira resposta até a Meta dizer que chegou ao telemóvel, a `paga` só pelo *callback*, a referência da cobrança paga, o aviso gravado e aceite uma vez (`TestVerde`, `TestVermelho` com 21 casos, `TestCampanha`, e a campanha verde pelo CLI em `TestCampanhaPeloCli`); os tectos são os do KAM-078, importados. **Por medir:** as três corridas e a tabela. Credor: as chaves do fundador e os PR da onda |
| 3 | A pilha nos servidores: prontos, zero reinícios em 10 min, saúde de cada serviço | **não satisfeito** | O comando `saude` existe, com duas amostras separadas por dez minutos medidos pelo relógio, e uma sonda de prontidão exigida em cada serviço (`TestSaude`). Não correu no nó: o `gwy` e o `litellm` esperam pelas chaves (anexo do KAM-294, §3). Credor: as chaves do fundador |
| 4 | Nenhum simulador: conferido antes de correr; uma substituição invalida | **parcial** | A conferência lê as cargas, os ConfigMaps e os Pods (nunca um Secret) e compara-os inteiros com o que o `aplicar` põe no cluster (`TestConferir`, uma forma de emular por ensaio); a corrida inválida por uma peça emulada está provada de ponta a ponta pelo CLI, também com a peça só no início ou só no fim, e com o controlo verde (`TestCorridaInvalida`, `TestCampanhaPeloCli`). **Por medir:** a conferência no cluster real, que ainda não tem o serviço de pagamentos. Credor: o KAM-278 e a corrida no nó |
| 5 | Os estados que não são verde escritos; inconclusivo não conta | **satisfeito** | O guião, §4, e o `classificar.py`: vermelho, inconclusivo (dito por quem testa ou pela base) e inválido (peça emulada, modelo chamado, outra pessoa, pagamento fora do facilitador, dados reais declarados por quem testa, com as travas a só deixar correr num ambiente sintético e com a marca da loja fictícia); `TestInconclusivo`, `TestInvalido`, e a campanha inconclusiva com uma inconclusiva nas três |
| 6 | O que não fica provado, na mesma página | **satisfeito** | O guião, §6, com o pagamento real, carga, alta disponibilidade, backups, o Vendedor com LLM, voz, *handoff*, reembolso, a confirmação do dono (8A), a expiração automática (9A), o pagamento com valor diferente e `prod`; a mesma lista vai em cada exportação (`NAO_PROVADO`) |
| 7 | Dados pessoais: fora do guião, da tabela e dos registos; exportar e só depois destruir; quem testa; o ensaio sobre a evidência | **parcial** | O comando não recebe telefone; as leituras devolvem identificadores internos, contagens e tempos, e a referência sai como booleano, comparada com sal num `Job` que sai do cluster (`test_a_referencia_nao_sai`, `TestJobDasLeituras`); tudo o que grava passa por um funil que recusa forma de telefone antes de abrir o ficheiro (`TestGravar`); o ensaio sobre a evidência arquivada corre no CI com o canário da série 999 montado em execução, também agrupado de outras formas (`TestEvidenciaArquivada`, `TestCanario`). As duas fases e quem testa estão no guião (§5, cabeçalho). **Por medir:** a exportação e a destruição dos volumes, no fim da campanha |
| 8 | Nada muda em `prod` | **satisfeito** | O comando do critério sai vazio |

#### Definition of Done

| # | Linha | Estado | Evidência |
|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando e a saída de cada medição | **parcial** | Três de oito; os outros pedem a campanha |
| 2 | Nenhum segredo nem dado pessoal versionado | **satisfeito** | `scan_secrets` limpo, o `varrer` do próprio comando sobre o anexo e o guião, e leitura do `git diff` |
| 3 | Nenhum domínio, endereço nem identificador | **satisfeito** | Leitura do `git diff`: o FQDN da *sandbox* lê-se do `env.yaml` e não se repete; nenhum nó, endereço, porta nem identificador da Meta |

#### Decisões

- **Deste ticket, reversíveis:** as leituras correm com o `kamba_batch` e o `kamba_app`, nunca com o dono, cada um
  numa transacção `READ ONLY` que a base impõe; a primeira resposta mede-se da chegada ao GWY até a Meta dizer que a
  entregou; a `paga` do primeiro `pagamento_recebido` ao `paga_at`, e só pelo *callback*; uma chamada a um modelo ou
  um segundo contacto na janela invalidam a corrida; a conferência compara tudo com o versionado. O porquê de cada
  uma está no anexo, §5.
- **Para a coordenação:** o pedido do pagamento simulado na *sandbox* não existe em comando nenhum do repositório;
  o guião deixa-o NÃO VERIFICADO até o KAM-278 ter as chaves.

#### Revisão adversarial

Uma, por agente independente, sobre a `8283b07c`: **um P1, seis P2 e oito P3**, todos tratados numa passagem, com
ensaio e com 27 mutações apanhadas. O P1: a referência nunca casava com a mensagem, porque o AGR a escreve em grupos
de três; nenhuma corrida podia dar verde. Os P2: a conferência por lista de sinais deixava passar seis formas de
emular; o `Job` tinha o nome do primeiro passo do `aplicar` e ficava no cluster; os tempos eram mais estreitos do que
o critério; um aviso podia chegar duas vezes pelo reenvio; guardas sem ensaio; e as leituras com o dono da base. Dois
P3 ficam escritos como limites (contactos sem resposta; chamadas fora do registo). A lista está no anexo, §7.

### Handoff para Claude Code

```text
És o executor do ticket KAM-281 da KAMBÁ (o guião da compra real).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-281), tools/gate_fase0/README.md e os blocos KAM-270 a KAM-284.
Objectivo: um guião que prova a compra no cluster com um telemóvel verdadeiro.
Regras: nenhum simulador; nenhum telefone versionado nem em registos; inconclusivo não é verde; não substitui o KAM-108.
Testes: três corridas, a corrida inválida e o varrimento da evidência.
```

---

## KAM-285 — O reforço da borda de `prod`

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | fix |
| Prioridade | P0 |
| Estimativa | S |
| Dependências | KAM-076 |
| Bloqueia | KAM-074 |
| Responsável sugerido | Plataforma/SRE (com o Responsável de Segurança) |
| Documentos de referência | `../infra/compose/caddy/Caddyfile`, os blocos do KAM-076, do KAM-077 e do KAM-273; as entradas L-36 e L-37 do registo interno de segurança, que não são deste repositório |

### Contexto

Aberto pela coordenação depois dos KAM-273, KAM-277, KAM-282 e KAM-283, por decisão do fundador a 2026-12-01 (respostas no chat da coordenação). Não é da primeira onda do ambiente real e não bloqueia o KAM-281.

Este ticket é o reforço da borda de `prod`, conforme a L-36 e a L-37 do registo interno. O detalhe lê-se lá, e não se escreve aqui, no PR nem na evidência. Tem de estar feito antes de haver `prod`: o KAM-074 depende dele.

### Objectivo

Que a borda de `prod` cumpra o que a L-36 e a L-37 pedem, com o mesmo serviço às páginas e ao *webhook*.

### Critérios de Aceitação

- [x] **A forma vai ao fundador antes do código:** o ficheiro é o de `prod`. As opções vão pela coordenação, pelo registo interno, com o que muda para quem usa cada rota. O `/onboarding/*`, que o bloco do KAM-273 já descreve, entra na forma a aprovar. No bloco fica a opção escolhida, sem descrever as entradas, e até lá os critérios seguintes ficam por marcar.
  **Opção escolhida (fundador, 2026-12-03):** a borda de `prod` toma a forma da de `staging`, sem o `/hooks/pay/*` — a recusa da forma do caminho antes de qualquer rota, o `onboarding-web` pelas duas portas (`/onboarding/<rota>` sem o prefixo, e `/<rota>`) com as rotas por nome, e os dois registos com o caminho e o `Location` sem a consulta, e sem o `Referer` (o `Location` pela mesma decisão, à revisão adversarial). A forma dos registos é a mesma em `staging` (o `../infra/compose/staging/Caddyfile` e o gerado do k3s).
- [x] **A L-36 e a L-37 ficam fechadas,** com um ensaio por entrada. O nome e as mensagens do ensaio não descrevem a entrada.
- [x] **As rotas legítimas continuam a servir-se:** uma lista fechada das rotas corre depois da correcção, e cada uma dá o código e o destino que a forma aprovada diz.
- [x] **O ficheiro é lido pelo próprio servidor:** a validação da imagem de `prod`, pelo *digest* dela, sai com 0, e o `python -m compose_prod --root .. lint` e o `python -m compose_prod --root .. canario` também, este com os casos a morder (letra emendada pela coordenação a 2026-12-03: o CLI não tem `check`).
- [x] **A evidência de antes da correcção fica no registo interno.** No repositório, no PR e na saída arquivada só entra o verde; o ensaio e a correcção vão num só *commit*, e a coordenação lê a descrição do PR antes de ele abrir.
- [x] **Nenhum portão muda:** nada em `.github/`, no `ci/thresholds.yaml` nem nos *rulesets*.

### Detalhes Técnicos

- **Componentes:** a borda de `prod` e o ensaio dela. Nenhum serviço muda.
- **Esquema:** nenhum.
- **Como se escreve:** o comentário do ficheiro diz a regra e não a razão.
- **Fora do âmbito:** TLS, WAF e alojamento, que são do KAM-077.

### Testes Requeridos

- Um ensaio por entrada.
- As rotas.
- A validação do ficheiro e o canário do `compose_prod`.

### Definition of Done

- [x] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [x] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado; a saída arquivada fica redigida.

### Verificação dos Critérios de Aceitação

Nove caixas (6 critérios e 3 linhas de DoD): **nove marcadas**. Medido no ramo `fix/KAM-285-borda-prod` sobre a base `9848a59e`, a 2026-12-03, em Windows com o Docker Desktop.

Dois instrumentos. O `../tools/compose_prod/tests/test_borda_prod.py` corre no *gate* 4, sem Docker; o `python tools/compose_prod/tests/ensaio_borda_prod.py` corre a borda na imagem do `proxy-tls`, pelo *digest*, com um Caddy da mesma imagem no lugar de cada serviço, e não corre no CI. A saída abaixo leva códigos e contagens, e nenhum endereço, porta ou valor.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | A forma vai ao fundador antes do código | **satisfeito** | A opção escolhida está na caixa, com a data; o ficheiro de `prod` não mudou antes dela | — |
| 2 | A L-36 e a L-37 ficam fechadas | **satisfeito** | Um ensaio por entrada: `TestFormaDoCaminho` e `TestRegisto`, cada um com canário: as mutações do texto levantam no leitor, e seis mutações da expressão classificam mal pelo menos um caminho. Na imagem, os veredictos `forma` (31 pedidos, todos **404** da borda) e `registo` (142 linhas de acesso, número que depende das sondas do arranque; a do pedido guarda `/entrar?` e o `Location` `/destino?`, nenhuma guarda o valor da consulta, o do `Referer` nem o da consulta do `Location`, e nenhuma tem `Referer`) | — |
| 3 | As rotas legítimas continuam a servir-se | **satisfeito** | A lista fechada lê-se do código (`borda_staging.chamadas_de`) e corre pelas portas da borda: `gwy` 3 pedidos, `onboarding-web` 56 e `chatwoot` 1, todos **200** e no serviço e caminho certos (o `/onboarding/<rota>` chega sem o prefixo); o que fica de fora, 49 pedidos, todos **404** da borda. `TestRotas`: a borda de `prod` é a de `staging` sem o `pay`, e compara-se com as rotas do código e com a lista fechada | — |
| 4 | O ficheiro é lido pelo próprio servidor | **satisfeito** | `caddy validate` na imagem `caddy:2.10.2-alpine@sha256:4c6e91c6…` sai com **0** nas três bordas (`prod`, `staging` e a gerada do k3s). `python -m compose_prod --root .. lint`: 0 achados, sai 0; `python -m compose_prod --root .. canario`: 94 de 94 casos a morder, 17 de 17 regras, sai 0 | — |
| 5 | A evidência de antes fica no registo interno | **satisfeito** | No registo interno, versão 0.1.9; aqui só o verde. O ensaio e a correcção vão no mesmo *commit*, e a descrição do PR foi lida pela coordenação antes de ele abrir | — |
| 6 | Nenhum portão muda | **satisfeito** | `git diff --name-only refs/remotes/publico/main -- .github ci/thresholds.yaml` sai vazio; os *rulesets* não se tocaram | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando e a saída de cada medição registados | **satisfeito** | Os seis acima | — |
| 2 | Nenhum segredo nem dado pessoal versionado | **satisfeito** | `python -m scan_secrets --root .. tree`: limpo. Os valores do ensaio do registo geram-se em cada execução e não se imprimem | — |
| 3 | Nenhum domínio, endereço, nó, porta exposta nem identificador | **satisfeito** | Os ficheiros levam nomes de serviço da pilha; a borda do ensaio sai em `127.0.0.1` numa porta que o Docker escolhe, e o relatório não a leva | — |

### Handoff para Claude Code

```text
És o executor do ticket KAM-285 da KAMBÁ (o reforço da borda de prod).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-285), infra/compose/caddy/Caddyfile e, no registo interno, a L-36 e a L-37.
Objectivo: a borda de prod cumpre a L-36 e a L-37 e serve as rotas aprovadas.
Regras: a forma vai ao fundador antes do código; nada no repositório, no PR nem na evidência descreve as entradas; a evidência de antes da correcção fica no registo interno, o ensaio e a correcção vão num só commit, e a coordenação lê o PR antes de abrir; .github/ e ci/thresholds.yaml intocados.
Testes: um por entrada, as rotas e a validação do ficheiro.
```

---

## KAM-293 — O *compose* de `prod` dá ao `gwy` e ao `agr` o que o arranque exige, e o Chatwoot arranca

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | fix |
| Prioridade | P0 |
| Estimativa | M |
| Dependências | KAM-076, KAM-260 |
| Bloqueia | KAM-078 |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../infra/compose/docker-compose.prod.yml`, `../infra/compose/docker-compose.staging.yml`, `../services/gwy/src/server.ts`, `../services/agr/src/kamba_agr/__main__.py`, `../tools/compose_prod/`, `../docs/adr/ADR-L002-injeccao-de-segredos.md` §8, `../docs/evidencia/KAM-076.md` §12.2 (achado 8), os blocos do KAM-260 e do KAM-273 |

### Contexto

Aberto pela coordenação depois dos KAM-273, KAM-277, KAM-282 e KAM-283, por decisão do fundador a 2026-12-01 (respostas no chat da coordenação). Não é da primeira onda do ambiente real e não bloqueia o KAM-281.

O KAM-273 (PR #299) fechou estas faltas em `staging` e não tocou em `prod`:

- **`gwy`:** o arranque exige a fila e o ambiente do cofre, e lê os segredos da Meta. O bloco de `prod` só lhe dá a porta, as âncoras e a saída, e o serviço não tem ficheiro de segredos (**CONFIRMADO** por leitura do *compose* e do `server.ts`).
- **`agr`:** o bloco de `prod` não lhe dá a base (`KAMBA_DB_*` e as duas senhas) nem a credencial da API interna (**CONFIRMADO** por leitura). Em `staging`, a mesma falta fez o processo sair antes de servir (medido pelo KAM-273).
- **Chatwoot:** as três pastas temporárias de cada contentor montam-se sem dono, e em `staging` o processo não escrevia nelas (medido pelo KAM-273; em `prod` as linhas são as mesmas, **CONFIRMADO** por leitura).
- **O papel do Chatwoot na base:** o *compose* exige um utilizador que nada cria (achado 8 do KAM-076). Em `staging` cria-o um passo próprio, do KAM-273 (`db/papel_do_chatwoot.py`); em `prod` é decisão do fundador.

Nada disto correu em `prod`, porque ainda não há `prod`. Tem de estar feito antes de haver: o KAM-078 depende deste ticket.

### Objectivo

Que cada serviço do *compose* de `prod` receba o que o arranque exige, pelo mecanismo de segredos de `prod`.

### Critérios de Aceitação

- [x] **O papel do Chatwoot vai ao fundador antes do código,** com opções (um passo como o de `staging`, o `bootstrap`, ou um procedimento à mão) e o privilégio de cada uma, incluindo quem cria as extensões que esse papel não pode criar. A resposta fica no bloco.
- [x] **O `gwy` e o `agr` recebem o que exigem,** com os segredos pelo ficheiro e pelo *lançador* do KAM-260, e nunca pelo `environment:`. O inventário de segredos fica conforme, e uma entrada nova passa antes pela coordenação.
- [x] **Um ensaio compara o *compose* de `prod` com o código:** o que cada serviço exige no arranque está no bloco dele ou no ficheiro de segredos. Tem canário (uma variável obrigatória a menos) e cobre todos os serviços de `prod` com imagem construída aqui, e não só estes dois. O que aparecer fora do `gwy`, do `agr` e do Chatwoot fica numa lista fechada no bloco, com credor, e não se corrige aqui.
- [x] **O `gwy` e o `agr` ficam saudáveis** com o *compose* de `prod` e valores fictícios, com o comando e a saída, e sem ligação a nenhum terceiro.
- [x] **As pastas do Chatwoot são dele:** `uid`, `gid` e modo nos `tmpfs` dos dois contentores, e o processo chega a saudável com a base preparada pela forma que o fundador escolher.
- [x] **Os limites não mudam:** a memória, o *swap* e o CPU de cada serviço e o total ficam iguais, medidos pelo `compose_prod`, e não há serviço permanente novo. Um passo que corre e sai só entra se for a forma que o fundador escolher para o Chatwoot. O canário dele continua a morder.
- [x] **Nenhum portão muda:** nada em `.github/`, no `ci/thresholds.yaml` nem nos *rulesets*.

### Detalhes Técnicos

- **Componentes:** o *compose* de `prod`, o passo do Chatwoot que o fundador escolher e o ensaio. Nenhum serviço muda de código.
- **Esquema:** nenhum; o papel do Chatwoot é de outra base.
- **Os verificadores que lêem o *compose* de `prod`** (`compose_prod`, `supply_chain` e o ensaio do *egress*) têm literais e marcadores: uma variável obrigatória nova muda-os no mesmo PR, sem afrouxar nenhuma regra deles.
- **Fora do âmbito:** a borda de `prod` (KAM-285), o alojamento (KAM-077) e o *deploy* (KAM-078).

### Testes Requeridos

- O ensaio do *compose* contra o código, com canário.
- O `gwy`, o `agr` e o Chatwoot saudáveis com valores fictícios.
- O `compose_prod` com o canário, e o inventário de segredos.

### Definition of Done

- [x] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [x] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado; a saída arquivada fica redigida.

### Verificação dos Critérios de Aceitação

Dez caixas (7 critérios e 3 linhas de DoD): **dez marcadas**. Medido no ramo `fix/KAM-293-compose-prod` sobre a base `83733fd4` (com o KAM-285), a 2026-12-03, em Windows com o Docker Desktop. Dois instrumentos: o `../tools/compose_prod/tests/test_arranque_prod.py` corre no *gate* 4 (27 ensaios), e o `python db/ensaio_pilha_prod.py` precisa da pilha e não corre no CI. As saídas estão em `../docs/evidencia/KAM-293.md`, que leva códigos, nomes e contagens, e nenhum valor.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | O papel do Chatwoot vai ao fundador antes do código | **satisfeito** | Seis decisões, levadas pela coordenação antes do primeiro *commit*, com as opções e o privilégio de cada uma; a resposta está na tabela abaixo (D1-A) | — |
| 2 | O `gwy` e o `agr` recebem o que exigem, pelo ficheiro e pelo lançador | **satisfeito** | `TestExactos`: o exigido lê-se do `server.ts` e do `__main__.py` (4 e 16), cada segredo é a própria variável com `:?` e está no `x-segredos:`; o `gwy` passa pelo lançador, com o `command:` do `CMD` da imagem. O inventário não ganha entrada (as cinco já tinham `prod`); só a nota da `queue_password` muda (D5). `secrets_inventory esquema` e `cobertura` verdes | — |
| 3 | Um ensaio compara o *compose* de `prod` com o código, com canário, em todos os serviços com imagem daqui | **satisfeito** | `TestFormas`: os 15 serviços (2 exactos, 13 por formas), cada um lido pelo que o `command:` corre; uma forma que o leitor não conhece levanta. Canário: 106 variáveis tiradas uma a uma, a omissão, um segredo no `environment:`, uma leitura nova em quinze formas (nove TS e seis Python), uma forma por ler a levantar e um serviço novo. A lista fechada está abaixo: 22 entradas, nove com credor por decidir | — |
| 4 | O `gwy` e o `agr` ficam saudáveis com o *compose* de `prod` e valores fictícios | **satisfeito** | Três corridas da pilha: nas três, os dois `gwy` e os dois `agr` ficam `healthy`, sem reinícios, 300 s depois; o `up --wait` sai com 0 na 2.ª e na 3.ª e com 1 na 1.ª, que o anexo §4 regista. Só o `postgres` e a `queue` sobem com eles: sem `proxy-saida`, e `app` e `data` são internas | — |
| 5 | As pastas do Chatwoot são dele, e o processo chega a saudável com a base preparada | **satisfeito** | `uid=1001,gid=1001,mode=0700` nas três pastas dos dois contentores (`TestChatwoot`); vistas de dentro, `1001 1001 700`. Sem o passo, o `db:chatwoot_prepare` sai com 1 e `password authentication failed`; com o `../db/preparar_prod.py`, os dois contentores ficam `healthy`, e a segunda volta não cria nada | — |
| 6 | Os limites não mudam | **satisfeito** | `compose_prod lint`: 0 achados, com a soma e o tecto da base; o diff não toca em `mem_limit`, `memswap_limit`, `cpus` nem `replicas`, e não há serviço novo no *compose*. O canário do `compose_prod` morde 94 de 94 (dois casos passam a mutar o bloco do `worker-canal-entrada` pelo nome, porque o primeiro `entrypoint:` do lançador passou a ser o do `gwy`) | — |
| 7 | Nenhum portão muda | **satisfeito** | `git diff --name-only refs/remotes/publico/main -- .github ci/thresholds.yaml` sai vazio. O `../ci/supply-chain/imagens.yaml` ganha os dois guiões novos, com a razão, como o `supply_chain` exige a quem chama o Docker | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando e a saída de cada medição registados | **satisfeito** | Os sete acima, com as medições no anexo | — |
| 2 | Nenhum segredo nem dado pessoal versionado | **satisfeito** | `python -m scan_secrets --root .. tree`: limpo. Os valores geram-se em cada execução | — |
| 3 | Nenhum domínio, endereço, nó, porta exposta nem identificador | **satisfeito** | Os ficheiros levam nomes de serviço da pilha e domínios `.invalid`; o ensaio não publica portas | — |

#### O que a medição encontrou

- **O canário do `compose_prod` deixava de morder em dois casos** (92 de 94): mutava o primeiro `entrypoint:` do lançador do ficheiro, que passou a ser o do `gwy`. Corrigido no `canario.py`, sem afrouxar a regra (achado da revisão adversarial).
- **Três funcionalidades do `onboarding-web` não estão ligadas em `prod`**: a conversa do dono com o Assistente, a troca do número e o guia do ES. O serviço arranca sem elas. Ficam na lista fechada com credor por decidir; não se corrigem aqui.
- **O `up --wait` saiu com 1 numa de três corridas**, com tudo saudável depois. INDÍCIO de um `start_period` curto com a máquina carregada; não se mudou (anexo §4).

A revisão adversarial (uma, independente) levantou nove achados e matou onze hipóteses. Os nove são confirmados ou plausíveis, e estão todos corrigidos aqui, menos um, que vai à coordenação: a correcção da nota da `queue_password` muda a frase inteira, onde o COM também estava errado (só o compose de `staging` lhe liga a fila), e não só a parte do GWY.

#### Decisões do fundador (2026-12-03, pela coordenação)

| # | Pergunta | Resposta |
|---|---|---|
| D1 | Quem cria o papel e a base do Chatwoot em `prod` | **A:** o passo de `staging`, no *deploy*. O `../db/preparar_prod.py` corre o `../db/papel_do_chatwoot.py` e o `db:chatwoot_prepare` antes do `up`, como admin, e é o admin quem cria as extensões que o papel não pode (`vector`, `pg_stat_statements`). Recusadas: o `bootstrap`, o procedimento à mão (pedia entrar na base como admin, que o acesso de excepção do KAM-262 exclui) e o serviço de uma só corrida |
| D2 | A forma do ensaio | **B:** exactos no `gwy` e no `agr` (os leitores do KAM-273), e formas nos outros treze serviços com imagem construída aqui |
| D3 | O modo das pastas do Chatwoot | `0700`, só o processo |
| D4 | As alterações ao *compose* | Aprovadas como propostas: o `gwy` pelo lançador, com `command:` explícito; os segredos dos dois pelo `x-segredos:`. O `agr_painel_token` fica de fora, na lista fechada, com credor por decidir |
| D5 | A nota da `queue_password` no inventário | Corrigir só a frase sobre o GWY |
| D6 | A medição do critério 4 | Um guião versionado em `db/`, fora do CI, com a saída redigida no anexo |

#### A lista fechada do critério 3

O que os dezasseis serviços leem (eram treze até ao KAM-428, que trouxe o `worker-canal-hnd`, o `pay` e o `com-pagamentos`) do ambiente e o *compose* de `prod` não dá, ou dá com omissão. É a `LISTA_FECHADA` do `../tools/compose_prod/tests/arranque_prod.py`, e um ensaio compara as duas: uma entrada que deixe de ser achado avermelha, e uma linha que falte aqui também. Credor «—» quer dizer «assim por desenho». As «por decidir» são três funcionalidades que `prod` não liga (no `onboarding-web`, a conversa com o Assistente, a troca do número e o guia do ES); não se corrigem aqui.

| Serviço | Variável | Razão | Credor |
|---|---|---|---|
| `worker-canal-consumidor` | `KAMBA_META_GRAPH_BASE` | Só existe em `dev`; fora dele o consumidor recusa-a | — |
| `worker-canal-entrada` | `KAMBA_META_GRAPH_BASE` | Só existe em `dev`, para o aviso de consentimento ir ao Graph falso (KAM-346); fora dele a entrada recusa-a | — |
| `worker-canal-entrada` | `COM_MORADA_DE_ENTREGA` | Interruptor do KAM-395, o mesmo do `com`: guarda a localização que o cliente envia. `prod` não o liga | — |
| `worker-canal-entrada` | `KAMBA_IMAGEM_DO_CLIENTE` | Interruptor do KAM-384: guarda a imagem do cliente e lê a legenda como texto. `prod` não o liga | — |
| `worker-canal-entrada` | `KAMBA_CONTINUAR_ESCRITO` | Interruptor do KAM-635: em pausa, «continuar» escrito vale o botão. `prod` não o liga antes do parecer | — |
| `worker-canal-entrada` | `KAMBA_AVISOS_DA_META` | Interruptor do KAM-441: trata os avisos da Meta sobre o número. `prod` não o liga | — |
| `worker-canal-entrada` | `KAMBA_COMPROVATIVO_DE_TRANSFERENCIA` | Interruptor do KAM-402, que `prod` não liga; o mesmo do `agr`, do `onboarding-web` e do `onboarding-lote`: liga-se nos quatro, com o de cima | — |
| `com` | `COM_DELIVERY_ENABLED` | Bandeira que só «1» liga, desligada no Piloto | — |
| `com` | `COM_RESERVA_NA_CRIACAO` | Bandeira do KAM-279, que `prod` não liga | — |
| `com` | `COM_REEMBOLSOS_DO_DONO` | Bandeira do KAM-404, que `prod` não liga | — |
| `com` | `COM_PREPARACAO` | Bandeira do KAM-406, que `prod` não liga | — |
| `com` | `COM_PAINEL_DO_DIA` | Bandeira do KAM-410, que `prod` não liga | — |
| `com` | `KAMBA_INDICADORES` | Interruptor do KAM-412, que `prod` não liga; o mesmo do `agr`, do `onboarding-web` e do *job* `indicadores` | — |
| `com` | `COM_MEIOS_DE_PAGAMENTO` | Lista do KAM-400, vazia em `prod` | — |
| `com` | `COM_SEGUNDA_PESSOA` | Bandeira do KAM-433, que `prod` não liga; a do `agr` é a `KAMBA_SEGUNDA_PESSOA`, e ligam-se as duas | — |
| `com` | `COM_STOCK_DO_DONO` | Bandeira do KAM-390, que `prod` não liga | — |
| `com` | `COM_CODIGO_DE_BARRAS` | Bandeira do KAM-385, que `prod` não liga | — |
| `com` | `COM_ZONAS_DE_ENTREGA` | Bandeira do KAM-396, que `prod` não liga | — |
| `com` | `COM_PONTOS_DE_LEVANTAMENTO` | Bandeira do KAM-397, que `prod` não liga | — |
| `com` | `COM_PONTOS_DE_STOCK` | Bandeira do KAM-391, que `prod` não liga; pede a `COM_STOCK_DO_DONO` | — |
| `com` | `COM_VARIANTES` | Bandeira do KAM-389, que `prod` não liga; pede a `COM_STOCK_DO_DONO` | — |
| `com` | `COM_PAINEL_DE_GESTAO` | Bandeira do KAM-411, que `prod` não liga | — |
| `com` | `KAMBA_CARRINHO_GUARDADO` | Interruptor do KAM-393, que `prod` não liga | — |
| `com` | `KAMBA_LEMBRETE_DO_CARRINHO` | Interruptor do KAM-393, que `prod` não liga; só vale com o de cima | — |
| `com` | `KAMBA_IDENTIFICACAO_DO_CLIENTE` | Interruptor do KAM-394, que `prod` não liga; pede a `KAMBA_COM_IDENTITY_DB_URL`, sem a qual nenhum dado se guarda | — |
| `com` | `COM_MORADA_DE_ENTREGA` | Interruptor do KAM-395, que `prod` não liga; pede a `COM_ZONAS_DE_ENTREGA` e a `KAMBA_COM_IDENTITY_DB_URL` | — |
| `com` | `COM_FICHA_DO_PRODUTO` | Bandeira do KAM-388, que `prod` não liga | — |
| `com` | `COM_APROVACAO_DO_DONO` | Bandeira do KAM-432, que `prod` não liga | — |
| `com` | `COM_CANCELAMENTO` | Bandeira do KAM-399, que `prod` não liga | — |
| `com` | `COM_SAIDA_E_ENTREGA` | Bandeira do KAM-408, que `prod` não liga; pede a `COM_PREPARACAO` | — |
| `com` | `COM_PERGUNTA_SE_RECEBEU` | Bandeira do KAM-675, que `prod` não liga; pede a `COM_SAIDA_E_ENTREGA` | — |
| `com` | `KAMBA_REVISAO_DA_ENCOMENDA` | Interruptor do KAM-398, que `prod` não liga | — |
| `com` | `KAMBA_LEMBRETES` | Interruptor do KAM-438, que o *job* `lembretes` lê, e não o serviço | — |
| `com` | `KAMBA_SECRET_KEK_CONTACT_DEK` | Obrigatória só com a `KAMBA_COM_IDENTITY_DB_URL`, que é opcional (KAM-206) | — |
| `onboarding-web` | `COM_REEMBOLSOS_DO_DONO` | Bandeira do KAM-404, a mesma do `com`: liga-se nos dois | — |
| `onboarding-web` | `COM_PREPARACAO` | Bandeira do KAM-406, a mesma do `com` e do `com-pagamentos`: liga-se nos três | — |
| `onboarding-web` | `COM_PAINEL_DO_DIA` | Bandeira do KAM-410, a mesma do `com`: liga-se nos dois | — |
| `onboarding-web` | `KAMBA_INDICADORES` | Interruptor do KAM-412, o mesmo do `com`, do `agr` e do *job* `indicadores`: liga-se nos quatro | — |
| `onboarding-web` | `KAMBA_CONFIRMAR_NO_PAINEL` | Interruptor do KAM-410, que `prod` não liga; o mesmo do `agr`: liga-se nos dois | — |
| `onboarding-web` | `KAMBA_ASSISTENTE_NO_PAINEL` | Interruptor do KAM-526, que `prod` não liga; o mesmo do `agr`: liga-se nos dois | — |
| `onboarding-web` | `KAMBA_CODIGO_POR_EMAIL` | Interruptor do KAM-580: o código de entrada por email. Ligado em `prod`, o serviço recusa arrancar | — |
| `onboarding-web` | `KAMBA_SAIDA_DA_LOJA` | Interruptor do KAM-098, que `prod` não liga; o mesmo do `onboarding-lote`: liga-se nos dois. Pede a `KAMBA_CODIGO_POR_EMAIL` | — |
| `onboarding-web` | `KAMBA_FOTO_DO_PRODUTO` | Interruptor do KAM-362, que `prod` não liga; o mesmo do `agr`: liga-se nos dois. Com ele, o dono põe ou troca a fotografia de um produto (KAM-614) | — |
| `onboarding-web` | `KAMBA_AVISOS_AO_DONO` | Interruptor do KAM-434, que `prod` não liga; o mesmo do `agr`: liga-se nos dois | — |
| `onboarding-web` | `COM_SEGUNDA_PESSOA` | Bandeira do KAM-433, a mesma do `com`: a página que regista a segunda pessoa | — |
| `onboarding-web` | `KAMBA_COMPROVATIVO_DE_TRANSFERENCIA` | Interruptor do KAM-402, que `prod` não liga; o mesmo do `agr` | — |
| `onboarding-web` | `KAMBA_DOCUMENTOS_DA_LOJA` | Interruptor do KAM-531, que `prod` não liga; o mesmo nos dois processos do registo | — |
| `onboarding-web` | `KAMBA_DOCUMENTOS_PARECER` | Exige-a a de cima, em `prod`: a referência do parecer do KAM-104 | — |
| `onboarding-web` | `KAMBA_DOCUMENTOS_DIAS_DE_GUARDA` | Exige-a a do KAM-531, em `prod`: o prazo de guarda (a confirmar por parecer) | — |
| `onboarding-web` | `KAMBA_CONTRATOS_DA_LOJA` | Interruptor do KAM-444: só `ligada` o liga, e `prod` não o liga | — |
| `onboarding-web` | `KAMBA_CONVERSOR_URL` | Só com a do KAM-531 ligada; `prod` não tem o `conversor` | — |
| `onboarding-web` | `KAMBA_ANTIVIRUS` | Só com a do KAM-531 ligada; `prod` não tem o `antivirus` | — |
| `onboarding-web` | `KAMBA_ONBOARDING_WEB_URL` | Só com a do KAM-531 ligada | — |
| `onboarding-web` | `KAMBA_AVISOS_POR_SMS` | Interruptor do KAM-483, que `prod` não liga; o mesmo do `onboarding-lote`: liga-se nos dois | — |
| `onboarding-web` | `KAMBA_SECRET_KEK_CONTACTO_DONO` | Idem: só se lê com a `KAMBA_AVISOS_POR_SMS` | — |
| `onboarding-lote` | `KAMBA_AVISOS_POR_SMS` | Interruptor do KAM-483, que `prod` não liga; em `prod` não há fornecedor | — |
| `onboarding-lote` | `KAMBA_SECRET_KEK_CONTACTO_DONO` | Idem: só se lê com a `KAMBA_AVISOS_POR_SMS` | — |
| `onboarding-lote` | `KAMBA_SECRET_PEPPER_SMS_DESTINO` | Idem | — |
| `onboarding-web` | `KAMBA_SMS_PROVIDER` | O fornecedor de SMS (KAM-483), que `prod` não liga; vazio é o falso | — |
| `onboarding-lote` | `KAMBA_SMS_PROVIDER` | Idem | — |
| `onboarding-web` | `COM_STOCK_DO_DONO` | Bandeira do KAM-390, a mesma do `com`: liga-se nos dois | — |
| `onboarding-web` | `COM_CODIGO_DE_BARRAS` | Bandeira do KAM-385, a mesma do `com`: liga-se nos dois | — |
| `onboarding-web` | `COM_ZONAS_DE_ENTREGA` | Bandeira do KAM-396, a mesma do `com`: liga-se nos dois | — |
| `onboarding-web` | `COM_MORADA_DE_ENTREGA` | Bandeira do KAM-395, a mesma do `com`: diz ao painel se uma loja só com zonas vende (KAM-615) | — |
| `onboarding-web` | `COM_PONTOS_DE_LEVANTAMENTO` | Bandeira do KAM-397, a mesma do `com`: liga-se nos dois | — |
| `onboarding-web` | `COM_PONTOS_DE_STOCK` | Bandeira do KAM-391, a mesma do `com`: liga-se nos dois | — |
| `onboarding-web` | `COM_VARIANTES` | Bandeira do KAM-389, a mesma do `com`: liga-se nos dois | — |
| `onboarding-web` | `KAMBA_SUGESTOES` | Interruptor do KAM-413, que `prod` não liga; o mesmo do `agr`: liga-se nos dois | — |
| `onboarding-web` | `COM_PAINEL_DE_GESTAO` | Bandeira do KAM-411, a mesma do `com`: liga-se nos dois | — |
| `onboarding-web` | `KAMBA_CARRINHO_GUARDADO` | Interruptor do KAM-393, o mesmo do `com`: liga-se nos dois | — |
| `onboarding-web` | `KAMBA_LEMBRETE_DO_CARRINHO` | Interruptor do KAM-393, o mesmo do `com`: liga-se nos dois | — |
| `onboarding-web` | `KAMBA_IDENTIFICACAO_DO_CLIENTE` | Interruptor do KAM-394, o mesmo do `com` e do `agr`: liga-se nos três | — |
| `onboarding-web` | `KAMBA_COPIA_DOS_DADOS` | Interruptor do KAM-576, que `prod` não liga; o mesmo do `agr` e do `onboarding-lote`: liga-se nos três | — |
| `onboarding-web` | `COM_FICHA_DO_PRODUTO` | Bandeira do KAM-388, a mesma do `com`: liga-se nos dois | — |
| `onboarding-web` | `COM_APROVACAO_DO_DONO` | Bandeira do KAM-432, a mesma do `com`: liga-se nos dois | — |
| `onboarding-web` | `COM_CANCELAMENTO` | Bandeira do KAM-399, a mesma do `com`: liga-se nos dois | — |
| `onboarding-web` | `COM_SAIDA_E_ENTREGA` | Bandeira do KAM-408, a mesma do `com` e do `com-pagamentos`: liga-se nos três | — |
| `onboarding-web` | `KAMBA_REVISAO_DA_ENCOMENDA` | Interruptor do KAM-398, o mesmo do `com`: liga-se nos dois | — |
| `onboarding-web` | `KAMBA_LEMBRETES` | Interruptor do KAM-438, que `prod` não liga; espera pela vertical de Serviços (KAM-435) | — |
| `onboarding-web` | `PAINEL_PRECO_MAXIMO_KZ` | Tem omissão no código | — |
| `onboarding-web` | `KAMBA_AGR_URL` | A conversa do dono com o Assistente (KAM-223) não está ligada em `prod` | por decidir |
| `onboarding-web` | `KAMBA_SECRET_AGR_PAINEL_TOKEN` | Idem: só se exige com a conversa ligada (D4) | por decidir |
| `onboarding-web` | `ONBOARDING_IDENTITY_DB_URL` | A troca do número do dono (KAM-217) não está ligada em `prod` | por decidir |
| `onboarding-web` | `KAMBA_SECRET_PEPPER_CONTACT_HMAC` | Idem: só se exige com a troca ligada | por decidir |
| `onboarding-web` | `KAMBA_SECRET_KEK_CONTACT_DEK` | Idem | por decidir |
| `onboarding-lote` | `COM_SEGUNDA_PESSOA` | Bandeira do KAM-433, a mesma do `com`: regista o dono e a segunda pessoa que confirmam pagamentos | — |
| `onboarding-lote` | `KAMBA_COMPROVATIVO_DE_TRANSFERENCIA` | Interruptor do KAM-402, que `prod` não liga; o mesmo do `agr` | — |
| `onboarding-lote` | `KAMBA_COPIA_DOS_DADOS` | Interruptor do KAM-576, que `prod` não liga; o mesmo do `agr` e do `onboarding-web` | — |
| `onboarding-lote` | `KAMBA_COFRE_SEM_DONO` | Sem ela, a volta das credenciais sem dono só conta; `prod` recusa a revogação (KAM-514) | — |
| `onboarding-lote` | `KAMBA_ABANDONO_DOS_REGISTOS` | interruptor do KAM-537: só `ligado` o liga, e nenhum ambiente a liga | — |
| `onboarding-lote` | `KAMBA_DOCUMENTOS_DA_LOJA` | Interruptor do KAM-531, que `prod` não liga; o mesmo nos dois processos do registo | — |
| `onboarding-lote` | `KAMBA_DOCUMENTOS_PARECER` | Exige-a a de cima, em `prod`: a referência do parecer do KAM-104 | — |
| `onboarding-lote` | `KAMBA_DOCUMENTOS_DIAS_DE_GUARDA` | Exige-a a do KAM-531, em `prod`: o prazo de guarda (a confirmar por parecer) | — |
| `onboarding-lote` | `KAMBA_CONVERSOR_URL` | Só com a do KAM-531 ligada; `prod` não tem o `conversor` | — |
| `onboarding-lote` | `KAMBA_ANTIVIRUS` | Só com a do KAM-531 ligada; `prod` não tem o `antivirus` | — |
| `onboarding-lote` | `KAMBA_TEMPLATES_DA_LOJA` | Interruptor do KAM-550, que `prod` não liga: pede análises à Meta em nome de cada loja | — |
| `onboarding-lote` | `KAMBA_TEMPLATES_DOS_AVISOS` | Interruptor do KAM-553, que `prod` não liga: junta os treze avisos do pedido ao que o de cima pede à Meta | — |
| `onboarding-lote` | `KAMBA_ONBOARDING_WEB_URL` | Só com a do KAM-531 ligada | — |
| `onboarding-lote` | `KAMBA_SECRET_KEK_DOCUMENTOS_DA_LOJA` | Só com a do KAM-531 ligada | — |
| `onboarding-lote` | `KAMBA_LIMITE_POR_ENTREGAR` | Interruptor do KAM-676: só `ligada` o liga, e `prod` não o liga | — |
| `onboarding-lote` | `KAMBA_CORRELACAO_ENTRE_TENANTS` | Interruptor desligado por omissão, e trancado em `prod` (KAM-208) | — |
| `onboarding-lote` | `ONBOARDING_LOTE_AMOSTRAGEM_DESDE` | Opcional: vazia, não há amostragem | — |
| `onboarding-lote` | `LOTE_INTERVALO_MS` | Tem omissão no código | — |
| `onboarding-lote` | `LOTE_TRUST_INTERVALO_MS` | Tem omissão no código | — |
| `onboarding-lote` | `LOTE_OFFBOARDING_INTERVALO_MS` | Tem omissão no código | — |
| `worker-canal-hnd` | `KAMBA_META_GRAPH_BASE` | Só existe em `dev`; fora dele o HND recusa-a | — |
| `worker-canal-hnd` | `KAMBA_TEXTOS_DA_PAUSA` | Os textos da pausa (KAM-353), ligados só em `staging`; sem ela ficam os anteriores | KAM-353 |
| `pay` | `KAMBA_PAY_PROXYPAY_BASE` | Só se exige com o ProxyPay ligado, e `prod` não o liga (KAM-428) | — |
| `pay` | `KAMBA_PAY_CONFORMIDADE` | Idem: vazia, nenhum adaptador activa | — |
| `pay` | `KAMBA_NUMERARIO` | Interruptor do KAM-401, que `prod` não liga; o mesmo do `agr`: liga-se nos dois | — |
| `pay` | `KAMBA_PAGAMENTOS_INCOMPLETOS` | Interruptor do KAM-403, que `prod` não liga; o mesmo do `agr`, e só com a `KAMBA_NUMERARIO` | — |
| `pay` | `KAMBA_PAY_BILLING_DB_URL` | Só se exige com a `KAMBA_MENSALIDADE` ligada, e `prod` não a liga (KAM-534) | — |
| `pay` | `KAMBA_COMMISSION_ENABLED` | A comissão, que `prod` não liga: sem parecer (D8) o serviço recusa arrancar (KAM-059) | — |
| `pay` | `KAMBA_COMMISSION_TENANTS` | Idem, por loja | — |
| `pay` | `KAMBA_COMMISSION_PARECER_REF` | A referência do parecer; só se exige com uma das duas de cima | — |
| `onboarding-web` | `KAMBA_SECRET_GWY_CANAIS_TOKEN` | Só se exige com a página de ligar o número, e `prod` tem-na desligada (KAM-592) | KAM-102 |
| `com-pagamentos` | `KAMBA_REEMBOLSOS` | O interruptor do KAM-592 é do modo `reembolsos`, e este é o outro | — |
| `copia-base` | `KAMBA_COPIA_BUCKET` | Sem destino não se copia nada; com destino e sem ela recusa arrancar (KAM-575) | KAM-105 |
| `copia-base` | `KAMBA_COPIA_REGIAO` | Idem | KAM-105 |
| `copia-base` | `KAMBA_SECRET_BACKUP_REPO_CIFRA_PASSPHRASE` | Idem | KAM-105 |
| `copia-base` | `KAMBA_SECRET_BACKUP_REPO_CREDENCIAIS__escrita` | Idem | KAM-105 |
| `copia-base` | `KAMBA_SECRET_BACKUP_REPO_CREDENCIAIS__leitura` | Só no restauro noutro servidor (RB-K08) | — |
| `copia-base` | `KAMBA_DATA_CLASS` | Em `prod` não se lê: tudo é tratado como dados reais | — |
| `idx` | `KAMBA_IDX_REINDEX_INTERVALO_S` | Tem omissão no código (60 s) | — |
| `idx` | `KAMBA_IDX_REINDEX_LOTE` | Tem omissão no código | — |
| `idx` | `KAMBA_FILTROS_DA_PESQUISA` | Interruptor do KAM-386, que `prod` não liga; o mesmo do `agr`, por qualquer ordem | — |
| `offboarding-dados` | `KAMBA_OFFBOARDING_INTERVALO_S` | Tem omissão no código | — |

**O limite do leitor por formas:** o que uma biblioteca lê de um ambiente que recebe inteiro (`Identidade.arrancar`, a configuração do armazenamento) não se vê daqui. Essas exigências estão nos ensaios das bibliotecas, e o *compose* dá-as; este leitor não as prova.

### Handoff para Claude Code

```text
És o executor do ticket KAM-293 da KAMBÁ (o arranque do gwy, do agr e do Chatwoot no compose de prod).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-273 e KAM-293), infra/compose/docker-compose.prod.yml, services/gwy/src/server.ts e docs/adr/ADR-L002-injeccao-de-segredos.md.
Objectivo: cada serviço de prod recebe o que o arranque exige, pelo mecanismo de segredos de prod.
Regras: o papel do Chatwoot vai ao fundador antes do código; segredos só pelo ficheiro; nem limites nem serviços permanentes novos; .github/ e ci/thresholds.yaml intocados.
Testes: o ensaio com canário, os três saudáveis e o compose_prod.
```

---

## KAM-294 — A pilha de `staging` aplicada no primeiro nó pelo comando versionado, e a saúde medida

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | S |
| Dependências | KAM-271, KAM-272 |
| Bloqueia | KAM-281, KAM-296, KAM-309 |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../infra/k3s/staging/`, `../tools/k3s_staging/`, `../infra/README.md`, `../docs/evidencia/KAM-272.md`, `../docs/adr/ADR-L013-ambiente-de-validacao.md` |

### Contexto

Aberto no PR do KAM-272, por decisão reversível da coordenação de 2026-12-02. O KAM-272 escreveu os manifestos e o comando que os aplica, e mediu-os num k3s local com 10 dos 26 Pods, por falta de memória: a caixa da pilha inteira ficou parcial. O fundador decidiu a 2026-12-02 conformar o primeiro nó real com o repositório: o KAM-271 reinstala-o pelo procedimento dele. Este ticket aplica lá a pilha, e mede-a.

O nó é **um**, e não os três do ADR-L013. O pedido de memória de cada contentor é metade do limite, para a pilha caber nele (decisão reversível da coordenação de 2026-12-02, no bloco do KAM-272); o limite é o do *compose*.

### Objectivo

Que a pilha inteira de `staging` corra no primeiro nó, aplicada pelo comando versionado, e que se saiba com números que fica saudável.

### Critérios de Aceitação

- [x] **Aplicada pelo comando versionado**, `python -m k3s_staging aplicar`, com os segredos do cofre e as imagens do registo do KAM-271 por *digest*; nenhum objecto escrito à mão além do que a instalação escreve. O comando, o código de saída e a cabeça do repositório ficam registados.
- [ ] **A pilha fica saudável:** os 26 Pods prontos, **zero reinícios ao fim de 10 minutos**, e a sonda de cada serviço a responder, com os comandos registados.
- [x] **Uma segunda aplicação não muda nada**, medido pela hora da última escrita do comando em cada objecto, como no anexo do KAM-272 (§3.1).
- [x] **As saídas medem-se de dentro de dois Pods**, um com destinos e outro sem, como no KAM-272, agora num nó com Internet verdadeira.
- [x] **A entrada chega à borda:** um pedido pelo nome público, com TLS, chega ao `proxy-tls` e a uma rota de um serviço; quem responde mede-se como no KAM-273.
- [x] **O que não arranca diz-se**, com a causa e o ticket que a fecha; nenhum serviço é substituído por um simulador.
- [x] **Nada muda em `prod`, nem nos ficheiros que o *compose* de prod monta.** O `git diff --name-only refs/remotes/publico/main -- .github ci/thresholds.yaml infra/compose/docker-compose.prod.yml infra/compose/caddy infra/compose/envoy infra/egress/proxy-saida.yaml llm/aliases.yaml llm/litellm.config.yaml` sai vazio.

### Detalhes Técnicos

- **Componentes:** nenhum ficheiro novo à partida; o que a medição pedir para corrigir nos manifestos corrige-se no gerador do KAM-272.
- **Esquema:** nenhum.
- **O acesso ao nó** é um ficheiro próprio, com o contexto pelo nome, e nunca entra no repositório. Nenhum endereço, domínio, nome de nó nem identificador vai ao repositório nem à saída arquivada.
- **Fora do âmbito:** a compra ponta a ponta (KAM-281), o número da Meta (KAM-276), o pagamento (KAM-278).

### Testes Requeridos

- A aplicação e a segunda aplicação.
- A saúde ao fim de 10 minutos.
- As saídas de dentro de dois Pods.
- A entrada pela borda.

### Definition of Done

- [ ] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [x] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado; a saída arquivada fica redigida.

### Verificação dos Critérios de Aceitação

Dez caixas (7 critérios e 3 linhas de DoD): **oito marcadas**. Medido no primeiro nó real (k3s v1.37.2, um só nó) a
2026-12-02, com o ramo `feature/KAM-294-pilha-no-no` sobre a `a9871831`, por autorização do utilizador nesta sessão;
depois da correcção da revisão adversarial, os valores rodaram e a pilha foi aplicada de raiz na `47caacb7`, com a `main`
em `790417e3`. Os números abaixo são dessa instalação.
O endereço, o nome público e o acesso não se escrevem; as saídas estão em `../docs/evidencia/KAM-294.md`, com códigos, nomes e contagens.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Aplicada pelo comando versionado | **satisfeito** | `segredos` (40 chaves, 35 geradas no nó, versão 1; a segunda corrida não gera nenhuma) e `aplicar`, de raiz: os cinco passos (as 93 migrações), a marca e os 26 serviços aplicados. O `aplicar` sai com **1** porque o `gwy` não fica pronto (critério 2). Nada escrito à mão além da instalação do KAM-271. Anexo §1 e §2 | — |
| 2 | A pilha fica saudável | **parcial** | **29 dos 32** contentores prontos e **0 reinícios** em três amostras, a última 26 minutos depois de os Pods nascerem. Os três de fora são os do `gwy` (2) e do `litellm`, cada um a dizer no arranque a chave que lhe falta. Anexo §3 | chaves do fundador |
| 3 | Uma segunda aplicação não muda nada | **satisfeito, pela leitura da coordenação** | Duas corridas seguidas: dos 134 objectos (sem Secrets) muda **só** a `base-preparada`, e nenhum Pod é substituído. A `base-preparada` é a marca do próprio protocolo: apaga-se antes do primeiro passo e volta depois do último, de propósito (achado da revisão adversarial do KAM-272); o estado final é igual. **Leitura rotulada**, decisão reversível da coordenação de 2026-12-02, no precedente do KAM-264: essa marca não conta como mudança. Anexo §4 | — |
| 4 | As saídas, de dentro de dois Pods | **satisfeito** | Do `agr` (com destinos): o proxy deixa a Graph, o Doppler e o fornecedor de LLM (que o KAM-275 juntou) e dá 403 ao resto; a ligação directa é recusada. Do `idx` (sem destinos): nem chega ao proxy. Anexo §5 | — |
| 5 | A entrada chega à borda | **satisfeito** | `openssl s_client -verify_return_error` sai com 0 (Let's Encrypt). Pelo nome público: o `onboarding-web` responde 403 e 401, o Chatwoot 302, e o `/healthz` dá 502 por o `gwy` estar em baixo. As formas recusadas dão 404. Anexo §6 | — |
| 6 | O que não arranca diz-se | **satisfeito** | O `gwy` e o `litellm`, com a variável e o ticket. Nenhum simulador | — |
| 7 | Nada muda em `prod` | **satisfeito** | O `git diff --name-only` do critério sai vazio | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando e a saída de cada medição | **parcial** | Seis dos sete; o 2 espera as chaves | chaves do fundador |
| 2 | Nenhum segredo nem dado pessoal versionado | **satisfeito** | Os valores nascem no nó, e o guião imprime só nomes e contagens; os moldes versionados não levam valores (`TestClassificacao`, `TestGuiao`). De fora do nó só se lê o ConfigMap dos nomes: a revisão adversarial encontrou duas leituras que traziam o Secret inteiro à memória do `kubectl` local, corrigidas, e o `Falso` reprova qualquer pedido de Secret. Anexo §7 | — |
| 3 | Nenhum domínio, endereço, nó, porta exposta nem identificador | **satisfeito** | O destino do `ssh`, o país e o *commit* passam no comando e não se versionam; o anexo diz de quem é cada coisa em vez de a nomear | — |

#### Decisões técnicas, reversíveis

- **Da coordenação, 2026-12-02:** os segredos internos geram-se no nó, e os de terceiros ficam vazios até o
  fundador os dar; o país do armazenamento é `ZZ` até se saber; e a `base-preparada` não conta como mudança no
  critério 3 (leitura rotulada, como no KAM-264).
- **Um Secret só, e um molde por serviço** no lugar de um Secret por serviço: os manifestos dizem por nome que chaves
  cada serviço lê, e o `lint` confere-as contra o molde.
- **Cada passo espera pela base** num contentor de entrada (§7 do anexo).

#### O que a medição encontrou

- **A API recusa dois itens com o mesmo caminho**: o `bootstrap` pedia o `POSTGRES_PASSWORD` duas vezes.
- **As regras de rede chegam a um Pod novo depois de ele arrancar**: um passo perdia a corrida para a base.
- **O comando de imagens do KAM-271 falhava em Python 3.13**; corrigido no #305.
- **Ler um Secret de fora traz os valores**, porque a API devolve o objecto inteiro: a confirmação e a medição
  passaram a ler um ConfigMap só com os nomes e uma versão, que também reinicia os serviços quando um valor muda.

### Handoff para Claude Code

```text
És o executor do ticket KAM-294 da KAMBÁ (a pilha de staging aplicada no primeiro nó).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-294, KAM-272 e KAM-271), infra/README.md §1.3 e docs/evidencia/KAM-272.md.
Objectivo: a pilha inteira aplicada pelo comando versionado no primeiro nó, e a saúde medida.
Regras: nada à mão além da instalação; nenhum endereço, domínio nem acesso no repositório; nenhum simulador.
Testes: a aplicação duas vezes, a saúde, as saídas e a entrada.
```

---

## KAM-296 — O token do canal da loja de `staging` instalado no nó, para a loja responder

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | M |
| Dependências | KAM-276, KAM-294 |
| Bloqueia | — |
| Responsável sugerido | Equipa de Canais (com Plataforma/SRE) |
| Documentos de referência | `../db/loja_staging.py`, `../tools/k3s_staging/`, `../docs/evidencia/KAM-276.md`, `../docs/evidencia/KAM-294.md`, `../packages/core-ts/src/resposta/credencial.ts`, `../packages/core-ts/src/onboarding/cifra.ts`, o bloco do KAM-276, o bloco do KAM-294 |

### Contexto

A loja de `staging` do KAM-276 **recebe** no GWY — o webhook está ligado à app da Meta do fundador, com o número de teste, e a subscrição da app ao WABA foi feita — mas **não responde** pela Graph API. O token do canal (`meta_client_token/STAGING`, na variável `KAMBA_SECRET_META_CLIENT_TOKEN__STAGING`) é um criptograma cifrado com a KEK, e **não tem via de instalação** depois do KAM-294.

O KAM-276 deixou-o escrito no «O que fica» (`../docs/evidencia/KAM-276.md` §9.3): a `credencial` do `db/loja_staging.py` ainda monta o ambiente do consumidor a partir dos valores desta máquina, que já não têm a KEK, e guarda o criptograma num `--env-file` que o `aplicar` deixou de ler (KAM-294). O token da Meta passa a entrar pelo comando `segredos` do nó, e **o credor é esse comando** — por atribuir até existir este ticket.

No modelo do KAM-294, os segredos internos geram-se no nó e os **externos reais** ficam vazios para o operador os preencher (um Secret só, `kamba-staging-valores`, com um molde por serviço). O token do canal é um desses externos reais: a diferença é que não entra em claro — entra **cifrado com a KEK da loja**, para o consumidor o decifrar ao responder.

### Objectivo

Que o token do canal da loja de `staging` tenha uma via de instalação no modelo do KAM-294 — cifrado com a KEK e guardado no Secret do nó, sob `KAMBA_SECRET_META_CLIENT_TOKEN__STAGING` — e que a loja, com o token real, **responda** pela Graph API; e que a `credencial` obsoleta do `db/loja_staging.py` deixe de prometer o que já não faz.

### Critérios de Aceitação

- [ ] **Via de instalação do token do canal no nó**, no modelo do KAM-294: o operador dá o token real do canal, ele é **cifrado com a KEK da loja** e guardado como criptograma sob `KAMBA_SECRET_META_CLIENT_TOKEN__STAGING` no Secret `kamba-staging-valores`, sem passar por ficheiro versionado nem pela memória do `kubectl` local. O comando, o código de saída e a cabeça do repositório ficam registados.
- [ ] **O `segredos`/`aplicar` não o sobrescreve:** o token do canal é um externo real (classificado como os outros externos do KAM-294), fica vazio até o operador o dar, e uma segunda corrida do `segredos` não o apaga nem o regenera. Medido como no KAM-294 (§3.1).
- [ ] **A loja responde:** com o token real instalado, uma resposta de saída da loja de `staging` chega à Graph API da Meta, medida com o token redigido. (Espera pelo token real do canal; marca-se `parcial` enquanto ele não existir, como o critério 2 do KAM-294.)
- [x] **A `credencial` obsoleta deixa de enganar:** o subcomando `credencial` do `db/loja_staging.py` é removido ou redireccionado para a via nova, e deixa de ler a KEK dos valores desta máquina e de escrever no `--env-file` que o `aplicar` já não lê. A docstring do ficheiro e o `../docs/evidencia/KAM-276.md` §9.3 passam a descrever a via real, não a prometida.
- [x] **Nada muda em `prod`, nem nos ficheiros que o *compose* de prod monta.** O `git diff --name-only refs/remotes/publico/main -- .github ci/thresholds.yaml infra/compose/docker-compose.prod.yml infra/compose/caddy infra/compose/envoy infra/egress/proxy-saida.yaml llm/aliases.yaml llm/litellm.config.yaml` sai vazio.

### Detalhes Técnicos

- **Componentes:** `tools/k3s_staging/` (a classificação e a instalação dos segredos externos, no modelo do KAM-294), `db/loja_staging.py` (a `credencial` obsoleta), `docs/evidencia/KAM-276.md` §9.3 (a nota do «O que fica»). A cifra reutiliza a KEK e a forma do criptograma já existentes (`../packages/core-ts/src/onboarding/cifra.ts`, `../packages/core-ts/src/resposta/credencial.ts`); nada de esquema de cifra novo.
- **Esquema:** nenhum.
- **Nomes:** reutiliza `meta_client_token/STAGING` e a variável `KAMBA_SECRET_META_CLIENT_TOKEN__STAGING`, já canónicos/derivados; nenhum nome novo no dicionário.
- **O token real do canal é do fundador**, da app da Meta dele; nunca entra no repositório nem na saída arquivada, e nenhum endereço, domínio, nome de nó, app, WABA ou número vai a ficheiro versionado.
- **Fora do âmbito:** o número e a app da Meta (KAM-276); o guião da compra de ponta a ponta (KAM-281), que esta via desbloqueia na perna da resposta mas não implementa.

### Testes Requeridos

- A instalação do token cifrado no Secret do nó, e a segunda corrida que não o toca.
- O consumidor a ler o criptograma e a responder pela Graph API (com o token real; `parcial` enquanto não existir).
- A `credencial` removida ou redireccionada, com o teste que prova que já não lê a KEK local nem escreve o `--env-file` morto.

### Definition of Done

- [ ] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [x] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado; a saída arquivada fica redigida.

### Verificação dos Critérios de Aceitação

Oito caixas (5 critérios e 3 linhas de DoD): **quatro marcadas**. Medido na máquina de desenvolvimento a 2026-12-04, no
ramo `feature/KAM-296-token-canal` sobre a `28415191`; **nada correu no nó**, e o *token* real do canal não existe fora
da app da Meta do fundador. As saídas estão em `../docs/evidencia/KAM-296.md`.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Via de instalação do token do canal no nó | **parcial** | A via existe: os `cifrados` de `../infra/k3s/staging/configuracao.yaml` e o passo no guião do `segredos`, que lê o *token* em claro do ambiente do nó (`LOJA_TOKEN_DO_CANAL`, pela porta do Doppler), o cifra **dentro do consumidor em execução** com a KEK dele, pelo `kubectl exec` do próprio nó e pela entrada, e guarda só o criptograma em `KAMBA_SECRET_META_CLIENT_TOKEN__STAGING`; o *token* não passa por esta máquina nem pelo `kubectl` local (`TestCifrado`, e a cifra medida na imagem do consumidor, anexo §4). Falta a instalação no nó com o comando, o código e a cabeça registados (anexo §2) | a coordenação, com o fundador |
| 2 | O `segredos`/`aplicar` não o sobrescreve | **parcial** | Classificado como `cifrado`, e não como terceiro à letra: vazio até o operador o dar e nunca gerado, como os externos, mas sem entrar em claro (critério 1; leitura no anexo §1). Vazio até ser dado, e uma segunda corrida, com o mesmo *token* ou sem nenhum, não muda o Secret nem a versão; o controlo: um *token* novo cifra-se e sobe a versão (`TestCifrado.test_a_segunda_corrida_nao_o_apaga_nem_o_regenera`). A medição no nó, como no KAM-294 (§3.1), espera a instalação | a coordenação, com o fundador |
| 3 | A loja responde | **parcial** | Espera o *token* real do canal. O criptograma feito pelo passo abre pela mesma `decifrarToken` do `clienteDaGraphPorCanal` (anexo §4, linha 2) | o fundador (Meta) e a coordenação |
| 4 | A `credencial` obsoleta deixa de enganar | **satisfeito** | O subcomando só diz por onde o *token* entra e sai com 2, antes de ler os valores, a entrada ou o `--env-file` e antes de falar com o cluster; saíram a cifra local, a escrita no `--env-file` e a leitura do *token* (`TestCredencial.test_a_credencial_recusa_sem_ler_a_kek_nem_escrever_o_env_file`, com controlo, e `test_o_caminho_de_antes_saiu`). A docstring e o §9.3 do `../docs/evidencia/KAM-276.md` descrevem a via nova | — |
| 5 | Nada muda em `prod` | **satisfeito** | O `git diff --name-only` do critério sai vazio (anexo §6) | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando e a saída de cada medição | **parcial** | Dois dos cinco; o 1, o 2 e o 3 esperam a instalação no nó e o *token* real | a coordenação, com o fundador |
| 2 | Nenhum segredo nem dado pessoal versionado | **satisfeito** | O *token* nasce na app da Meta e vai ao ambiente do nó; o guião não o imprime nem imprime o criptograma, e o *token* não vai em argumento (`TestCifrado`); o *token* da medição do anexo §4 é inventado | — |
| 3 | Nenhum domínio, endereço, nó, porta exposta nem identificador | **satisfeito** | O destino do `ssh`, o país e os valores passam no comando; o tenant versionado é o fixo e sintético da loja | — |

#### Decisões técnicas, reversíveis

- **Cifrar no consumidor em execução, e não no guião.** O nó tem Python 3.8 só com a biblioteca padrão, sem AES-GCM, e
  uma cifra escrita à mão era um esquema novo, que este bloco proíbe. O custo: na primeira instalação de raiz, com o
  *token* já dado, o `segredos` sai com 1 até o consumidor correr, e corre-se outra vez depois do `aplicar`.
- **O *token* em claro entra pelo ambiente do nó**, a porta que o KAM-294 deixou para os terceiros (`--doppler`).
- **A `credencial` fica a recusar, em vez de sair do analisador**, para quem a corra ler por onde o *token* entra.
- **Da revisão adversarial:** o guião só guarda um criptograma com o formato do `cifra.ts` e sem o valor dado dentro,
  e só mantém um criptograma da versão actual da KEK (anexo §8).

### Handoff para Claude Code

```text
És o executor do ticket KAM-296 da KAMBÁ (o token do canal da loja de staging instalado no nó).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-296, KAM-276 e KAM-294), docs/evidencia/KAM-276.md §9.3 e docs/evidencia/KAM-294.md.
Objectivo: o token do canal cifrado com a KEK e guardado no Secret do nó, a loja a responder pela Graph API, e a credencial obsoleta do db/loja_staging.py removida ou redireccionada.
Regras: nada à mão além da instalação; o token real é do fundador e nunca entra no repositório; nenhum endereço, domínio, app, WABA nem número versionado; nenhum simulador.
Testes: a instalação e a segunda corrida, a resposta pela Graph API, e a credencial que deixa de ler a KEK local.
```

---

## KAM-308 — O fecho da sessão de *break-glass* tem ligações à base reservadas e um registo local dos serviços por reiniciar

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | S |
| Dependências | KAM-263 |
| Bloqueia | — |
| Responsável sugerido | Plataforma/SRE (com Responsável de Segurança) |
| Documentos de referência | `../infra/modules/host-base/kamba_breakglass.py`, `../infra/ENVIRONMENTS.md` (§2.0), o bloco do KAM-263 (decisões do fundador 4 e 5), `../docs/seguranca/revisao_independente/escopo.md` (§4), `../db/gate_bd.py` (a imagem do PostgreSQL) |

### Contexto

Aberto no PR do KAM-263 pela coordenação, pela decisão do fundador de 2026-12-05 (decisão 4 do bloco do KAM-263). Fecha o que a revisão adversarial do KAM-263 deixou registado no espelho privado sobre o fecho de uma sessão de revisão.

O KAM-263 faz o portão reiniciar, no fecho de uma sessão de revisão, cada serviço em que ela entrou, com a linha `breakglass.action` escrita antes e a falha fechada (decisão 5: sem a linha, esse serviço não reinicia, e o fecho sai com o código 71). Este ticket dá ao papel do portão ligações à base que os serviços não gastam, e deixa no *host* um registo local de cada serviço que o fecho não reiniciou.

### Objectivo

O papel `kamba_breakglass` liga à base com ligações reservadas, e cada serviço que o fecho deixa por reiniciar fica num registo local do *host*, legível só por root.

### Critérios de Aceitação

- [x] A base de `staging` e a de `prod` reservam ligações (`reserved_connections`), e o papel `kamba_breakglass` é membro de `pg_use_reserved_connections`. A reserva e a pertença vêm de ficheiros versionados. Um ensaio contra o PostgreSQL real prova que o papel ainda liga quando as ligações não reservadas se esgotam, e que um papel de serviço não liga.
- [x] Quando o fecho deixa serviços por reiniciar, o portão escreve no *journald* do *host*, antes de sair, a sessão e cada serviço por reiniciar, num registo legível só por root. O registo não leva segredo nem conteúdo da sessão. Há um ensaio local da escrita e da falha dela.
- [x] A decisão 5 do KAM-263 mantém-se: sem a linha `breakglass.action`, o serviço não reinicia, com ou sem o registo local.
- [ ] Fica escrito no bloco o que se mediu num *host* de `staging` (KAM-077), com o comando: a reserva em vigor, a pertença do papel e as permissões do registo. O que não se medir fica NÃO VERIFICADO, e a caixa fica por marcar.
- [x] Nenhum segredo, chave ou endereço de máquina em ficheiro versionado.

### Detalhes Técnicos

- **Componentes:** a configuração do PostgreSQL de `staging` e de `prod`, a pertença do papel e o portão do `host-base`.
- **Esquema:** a pertença do `kamba_breakglass` a `pg_use_reserved_connections`. Escrita como «numa revisão nova»; vai no `../db/bootstrap.py`, porque só o superutilizador concede um papel predefinido (as revisões correm como `kamba_migrator`) e o *bootstrap* revoga, a cada execução, as pertenças que não declara (medido; ver a verificação). Se o §3.87 do dicionário enumerar os privilégios do papel, a emenda acompanha-a.
- **Versão:** a imagem da base fixada no `../db/gate_bd.py` é o PostgreSQL 18.6, que tem o parâmetro `reserved_connections` e o papel `pg_use_reserved_connections` (CONFIRMADO a 2026-12-05 com `postgres --describe-config` dentro da imagem). O valor da reserva fica no bloco, com a razão.
- **Fora do âmbito:** a falha fechada do reinício no fecho, que fica como está (decisão 5 do KAM-263), e o resto do que se regista no espelho privado.

### Testes Requeridos

- A ligação do papel com as ligações não reservadas esgotadas, e a recusa a um papel de serviço, contra o PostgreSQL real.
- A escrita do registo local quando o fecho deixa serviços por reiniciar, e o código de saída quando a escrita falha.

### Definition of Done

- [ ] Critérios satisfeitos, com o comando de cada medição registado.
- [x] O OpenTofu renderiza `staging` e `prod`, e o programa embutido é igual byte a byte ao versionado.

### Decisões do fundador

| Data | Autor | Pergunta | Decisão |
|---|---|---|---|
| 2026-12-06 | O fundador (respondida no chat da coordenação, e trazida por ela) | 1. A pertença ao papel predefinido vai no *bootstrap* em vez de numa revisão? | **Aprovada como está.** `GRANT pg_use_reserved_connections TO kamba_breakglass WITH INHERIT TRUE, SET FALSE`, declarada em `PERTENCAS` no `../db/bootstrap.py`, que a repõe a cada execução. A revisão `0100`, reservada para este ticket, não foi usada e fica livre |
| 2026-12-06 | O fundador (respondida no chat da coordenação, e trazida por ela) | 2. O valor da reserva? | **Aprovado como está:** `reserved_connections=2` em `staging`, em `prod` e no *gate* de base. Os serviços ficam com 95 ligações. Revê-se se houver mais do que duas sessões ao mesmo tempo num *host* |
| 2026-12-06 | O fundador (respondida no chat da coordenação, e trazida por ela) | 3. Os ficheiros de `prod` que mudam? | **Aprovados como estão:** o `postgres` do `../infra/compose/docker-compose.prod.yml` e o `../infra/modules/host-base/kamba_breakglass.py`, embutido no `cloud-init` de `staging` e de `prod` |
| 2026-12-06 | O fundador (respondida no chat da coordenação, e trazida por ela) | 4. O código de saída quando o registo local falha? | **Aprovado como está:** **74** (`SAIDA_SEM_REGISTO_LOCAL`), com o 70 à frente quando a linha de fecho também falha. O critério 4, a medição no *host*, fica por marcar até ao KAM-077 |

### Verificação dos Critérios de Aceitação

Sete caixas (5 critérios e 2 linhas de DoD): **cinco marcadas**. Medido no ramo
`feature/KAM-308-reserva-e-registo-do-breakglass` sobre a `publico/main` em `e9447823`, a 2026-12-06, com o
PostgreSQL 18.6 da imagem fixada, levantado pelo `../db/gate_bd.py`, e o OpenTofu 1.10.6 da imagem oficial.
**Nenhum *host* existe** (o primeiro é o KAM-077): o critério 4 fica por marcar, e com ele a linha 1 do DoD.
Uma revisão adversarial independente deu dois achados de peso (o manifesto do k3s de `staging` por regenerar, e o
envio ao *journald* sem prazo) e cinco menores; estão todos corrigidos neste ramo.

> **A pertença não vai numa revisão, e a reserva tem um valor.** As revisões correm como `kamba_migrator`, e só
> quem tem o `ADMIN` de um papel predefinido o concede, que é o superutilizador. Medido na imagem do *gate*: um papel
> `NOSUPERUSER NOCREATEROLE` que faça `GRANT pg_use_reserved_connections` recebe «permission denied to grant role»,
> com o detalhe «Only roles with the ADMIN option». E o `../db/bootstrap.py`, que corre como administrador antes
> das revisões, revoga a cada execução todas as pertenças dos papéis da plataforma: uma pertença concedida numa
> revisão desaparecia no *deploy* seguinte. Por isso a pertença é declarada no próprio *bootstrap* (`PERTENCAS`),
> que a repõe com herança e sem `SET ROLE`. A revisão `0100`, reservada para este ticket, não foi usada e fica livre. **A reserva é de duas ligações**
> (decisão 2 do fundador, abaixo): o portão escreve cada linha numa ligação curta, uma de cada vez por sessão, e duas chegam para o
> fecho de uma sessão a par de uma acção de outra. Saem das 97 ligações que os serviços tinham (100 por omissão,
> menos 3 do superutilizador), que ficam 95. A razão está no comentário do `postgres` do
> [`../infra/compose/docker-compose.prod.yml`](../infra/compose/docker-compose.prod.yml).

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | A reserva e a pertença, de ficheiros versionados, e o ensaio com as ligações esgotadas | **satisfeito** | `reserved_connections=2` no `command:` do `postgres` de [`../infra/compose/docker-compose.staging.yml`](../infra/compose/docker-compose.staging.yml) e do de `prod`, e no manifesto gerado do k3s de `staging` ([`../infra/k3s/staging/manifestos/postgres.yaml`](../infra/k3s/staging/manifestos/postgres.yaml), `k3s_staging gerar --verificar` a zero); o `../db/gate_bd.py` levanta a base do ensaio com o mesmo valor (`LIGACOES_RESERVADAS`), e `test_a_reserva_e_a_mesma_em_staging_em_prod_e_no_gate` cruza as quatro superfícies e o `SHOW reserved_connections` da base. A pertença: `PERTENCAS` no [`../db/bootstrap.py`](../db/bootstrap.py); `test_o_papel_pertence_por_heranca_e_sem_set_role` (herança sim, `ADMIN` e `SET` não, e o `SET ROLE` recusado com 42501) e `test_o_bootstrap_repoe_a_pertenca_e_as_opcoes` (revogada à mão volta; concedida à mão com `ADMIN` e `SET` é revogada e reposta sem eles). O esgotamento, contra a base: `test_com_as_ligacoes_dos_servicos_esgotadas_o_portao_ainda_liga` abre ligações do `kamba_app` até a base recusar a seguinte com 53300, que nomeia o papel predefinido; aí o `kamba_batch` também é recusado com 53300, e o `kamba_breakglass` liga e tem o `EXECUTE` da porta (a escrita pela porta mede-se nos ensaios do KAM-263). `TestPertencas` em [`../db/tests/test_privilegios.py`](../db/tests/test_privilegios.py) passa a esperar exactamente esta pertença | — |
| 2 | O registo local no *journald*, só de root, sem segredo nem conteúdo da sessão, com o ensaio da escrita e da falha | **satisfeito** | No fim da sessão, com serviços por reiniciar, o portão manda ao *socket* nativo do *journald* uma entrada com a sessão e os serviços, e mais nada: `MESSAGE`, `PRIORITY`, `SYSLOG_IDENTIFIER`, `KAMBA_BREAKGLASS_SESSAO` e `KAMBA_BREAKGLASS_POR_REINICIAR` (`entrada_do_journald`; `test_a_entrada_do_journald_so_tem_a_sessao_e_os_servicos`). Nem o actor, nem a razão, nem o prazo. Formas fora das listas fechadas recusam, e um fim de linha, no meio ou no fim, não injecta campo nem parte a entrada (`test_a_entrada_do_journald_recusa_o_que_nao_e_das_formas_fechadas`). O envio tem prazo de 5 s: um *journald* encravado conta como registo falhado, e não pendura o fecho. A escrita vem antes da saída e antes da linha de fecho: `test_sem_a_linha_esse_reinicio_nao_corre_e_os_outros_seguem` e `test_com_o_terminal_fechado_e_um_sinal_o_fecho_vai_ate_ao_fim` vêem a sessão e os serviços por reiniciar no registo, e um fecho completo não escreve nada (`test_com_o_fecho_completo_o_registo_local_nao_se_tenta`). A falha: sem o registo, o fecho sai com **74** (`SAIDA_SEM_REGISTO_LOCAL`), e não 71 (`test_sem_o_registo_local_sai_com_74_e_sem_a_linha_nao_reinicia`, `test_a_saida_da_sessao_segue_a_falha_do_fim`), também quando o `terminar` falhou antes (`test_com_o_terminar_e_o_registo_a_falhar_a_saida_e_a_do_registo`). Se a linha de fecho também falhar, a saída é 70, que passa à frente: é a linha do `audit_log` que falta, e o aviso de cada falha fica no terminal (o caso `fecho-sem-linha` do mesmo ensaio). O envio a um *socket* de datagramas numa pasta temporária, e a falha sem *socket* (`test_o_envio_ao_journald_chega_ao_socket_e_falha_sem_ele`); a recepção só se mede onde há `AF_UNIX` de datagramas, que é o CI e o *host*, e foi medida num contentor Linux. **Só root:** o portão corre como root, e a entrada vai para o diário do sistema, que root e os grupos `adm`, `systemd-journal` e `wheel` lêem; nenhuma conta com nome do `cloud-init` está nesses grupos (`test_nenhuma_conta_do_host_le_o_diario_do_sistema`); a conta por omissão da imagem pode estar no `adm`, e já é root pelo `sudo`. As permissões no *host* medem-se no critério 4 | — |
| 3 | A decisão 5 do KAM-263 mantém-se | **satisfeito** | O `reiniciar_no_fecho` não muda. `test_sem_o_registo_local_sai_com_74_e_sem_a_linha_nao_reinicia`: a primeira linha do fecho falha e o registo local também; o serviço sem linha não reinicia, o outro reinicia com a sua, e o fecho escreve-se. `test_sem_a_linha_esse_reinicio_nao_corre_e_os_outros_seguem`: com o registo local escrito, o serviço sem linha também não reinicia, e a saída continua 71 | — |
| 4 | O que se mediu num *host* de `staging`, com o comando | **não verificado** | Nenhum *host* existe. A medir no KAM-077: `SHOW reserved_connections` na base; a pertença em `pg_auth_members`; e `journalctl -t kamba-breakglass` como root e como a conta `breakglass` (que tem de ser recusada), com as permissões dos ficheiros em `/var/log/journal` | o KAM-077 |
| 5 | Nenhum segredo, chave ou endereço de máquina versionado | **satisfeito** | A reserva é um número e a pertença dois nomes de papel; a entrada do registo não leva segredo. `python -m scan_secrets --root .. tree` → **limpo**, 3339 ficheiros seguidos pelo `git` | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando de cada medição | **parcial** | Quatro dos cinco; o 4 espera o *host*. Os ensaios de base correm por `python db/gate_bd.py`, com a base descartável: `test_breakglass`, `test_privilegios`, `test_migracao`, `test_papel_do_litellm` e `test_papel_do_chatwoot`, **`Ran 156`, `OK`**. Mutações à mão, apanhadas contra a base, cada uma com um contentor novo e um controlo verde: o *bootstrap* sem repor a pertença, a revogação a ignorar as opções, a pertença com `SET ROLE` e o *gate* sem a reserva. E sem base: a saída do fecho sem o 74, o registo local não tentado, a sua falha calada, a falha dele perdida atrás da do `terminar`, a entrada sem a validação da sessão ou dos serviços, ou sem o campo dos serviços; o envio sem o `sendto` (num contentor Linux; no Windows a recepção não corre) | o KAM-077 |
| 2 | O OpenTofu renderiza `staging` e `prod`, e o programa embutido é igual byte a byte ao versionado | **satisfeito** | OpenTofu 1.10.6: `tofu apply` num módulo de ensaio com uma chave de cada perfil em `staging` e uma de operação em `prod`, e `tofu console` sobre `nonsensitive(module.host_base.cloud_init)` dos módulos de raiz [`../infra/envs/staging/`](../infra/envs/staging/) e [`../infra/envs/prod/`](../infra/envs/prod/) (que param antes, na saída do fornecedor pendente, como no KAM-263). Os quatro renderizam, e o programa embutido, descodificado do `cloud-init`, é igual byte a byte ao [`../infra/modules/host-base/kamba_breakglass.py`](../infra/modules/host-base/kamba_breakglass.py) | — |

**Fora do âmbito, registado:**
- A base de validação em k3s não serve o acesso de excepção (ADR-L013, linha (o)); o manifesto dela, gerado do *compose* de `staging`, ganha a mesma reserva, e só entra no nó na próxima reaplicação.
- O gate de base fica com duas ligações a menos para as suites (95 em vez de 97).

### Handoff para Claude Code

```text
És o executor do ticket KAM-308 da KAMBÁ (ligações reservadas para o portão do break-glass e o registo local do que o fecho não reiniciou).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-263 e KAM-308), infra/ENVIRONMENTS.md §2.0 e infra/modules/host-base/.
Objectivo: o kamba_breakglass liga com ligações reservadas; cada serviço por reiniciar fica num registo local, só root.
Regras: a falha fechada do reinício no fecho mantém-se; o que não se medir num host fica NÃO VERIFICADO; o texto público não descreve como contornar o portão.
Testes: a reserva contra o PostgreSQL real; o registo local e a falha dele num ensaio local.
```

---

## KAM-309 — Os `CronJob` de `staging` esperam pelas regras de rede do Pod antes de abrir a base

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | fix |
| Prioridade | P1 |
| Estimativa | S |
| Dependências | KAM-280, KAM-294 |
| Bloqueia | KAM-319, KAM-321 |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../tools/k3s_staging/`, `../infra/k3s/staging/jobs.yaml`, `../infra/k3s/staging/manifestos/30-jobs.yaml`, `../services/com/src/orders/varrer_prazo_do_dono.ts`, `../docs/evidencia/KAM-309.md`, o bloco do KAM-280, o bloco do KAM-294 |

### Contexto

No nó de `staging`, o `CronJob` `prazo-do-dono` (KAM-280) corre a cada minuto e **saía com 1 em parte das voltas**,
com uma só linha de registo, `prazo_do_dono_falhou:Error`, e sem causa: o *logger* regista a classe do erro e nunca a
mensagem. As outras voltas davam `prazo_do_dono_ok`. Medido a 2026-12-05 (`../docs/evidencia/KAM-309.md` §1): na
versão `83733fd4`, **5 de 7** voltas; depois do `aplicar` da `12cbecec`, **3 de 16**, e o `encomendas-sem-referencia`
(KAM-289, a cada cinco minutos) **2 de 3**, sempre nos minutos em que os dois Pods nascem juntos. A loja não tem encomendas, pelo que a volta falhada não
chegava a ler nada: caía ao ligar à base.

A causa mediu-se no nó, só com leituras (`../docs/evidencia/KAM-309.md` §2): no segundo em que uma volta falhada nasce,
as cadeias do kube-router à frente dos dois Pods do resolvedor `dns` contam pacotes rejeitados (`REJECT`), e na volta
que passa não contam nenhum. O Pod novo pergunta pelo nome `postgres` antes de as regras de rede do k3s o conhecerem;
a pergunta é rejeitada, o `pg` falha logo, e o *job*, sem repetição (`backoffLimit: 0`), sai com 1. É a corrida que o
KAM-294 mediu e resolveu nos passos da base com um contentor de espera, e que os `CronJob` do KAM-280 não tinham. Um
`Deployment` não a sente: reinicia e entra na segunda tentativa.

### Objectivo

Que cada `CronJob` de `staging` só arranque o contentor do *job* depois de o Pod alcançar a base — pelo mesmo contentor
de espera dos passos —, e que o lint recuse um `CronJob` sem ele.

### Critérios de Aceitação

- [x] **Cada `CronJob` agendado tem o contentor de espera**, gerado do inventário: o mesmo `espera-pela-base` dos passos
  do KAM-294, endurecido como eles, com a imagem da base dada pelo `aplicar` por *digest*. O lint recusa um `CronJob`
  sem ele, com ele mexido ou com outro ao lado (canário para cada caso).
- [x] **No nó, a falha deixa de aparecer:** depois do `aplicar` com esta alteração, **30 voltas seguidas** do
  `prazo-do-dono` sem nenhuma saída 1, e nenhum pacote rejeitado à frente do `dns` vindo do contentor do *job* nem do
  segundo do fim da espera.
  - **Como se mede:** pela captura dos ICMP, ligada ao Pod e aos tempos dos contentores
    (`../docs/evidencia/KAM-319.md` §1).
  - **Os pacotes da espera,** que ela existe para absorver, contam-se e registam-se, e não reprovam.
  - **De onde vem a letra:** é a da decisão do fundador de 2026-12-09, a opção A do KAM-319. Até então dizia «nenhum
    pacote rejeitado à frente do `dns` no segundo em que cada uma nasce».
  - **O que fica registado:** o comando, a cabeça e as contagens.
- [x] **Nada muda em `prod`.** O `git diff --name-only refs/remotes/publico/main -- .github ci/thresholds.yaml infra/compose/docker-compose.prod.yml infra/compose/caddy infra/compose/envoy infra/egress/proxy-saida.yaml llm/aliases.yaml llm/litellm.config.yaml` sai vazio.

### Detalhes Técnicos

- **Componentes:** `tools/k3s_staging/` (o gerador e o lint dos `CronJob`, e o `aplicar`, que dá a imagem à espera),
  o manifesto gerado `infra/k3s/staging/manifestos/30-jobs.yaml`, e o `conferir` do `tools/compra_real/`, que compara
  o cluster com o que o `aplicar` aplica. O texto da espera passa do `aplicar` ao `gerar`,
  para os passos e os *jobs* usarem o mesmo.
- **Esquema:** nenhum. **Nomes:** nenhum novo.
- **Fora do âmbito:** o *logger* do COM, que regista a classe e nunca a mensagem, por política (`docs/logs.md`): é o que
  tornou a causa invisível, e não muda aqui.

### Testes Requeridos

- O lint dos `CronJob` com a espera, e um canário por cada forma de a perder.
- O `aplicar` dá à espera de cada `CronJob` a imagem da base, por *digest*, e um ensaio falha se não der.
- As 30 voltas no nó, depois do `aplicar`, com os pacotes rejeitados pela captura do KAM-319
  (`../docs/evidencia/KAM-319.md` §1).

### Definition of Done

- [x] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [x] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado.

### Verificação dos Critérios de Aceitação

Seis caixas (3 critérios e 3 linhas de DoD): **seis marcadas**, as duas últimas pelo KAM-319. Medido a 2026-12-05 no ramo
`fix/KAM-309-cronjob-espera-pela-rede` sobre a `12cbecec`; a causa, no nó, só com leituras. As saídas estão em
`../docs/evidencia/KAM-309.md`.

O critério 2 mediu-se a 2026-12-06, depois do `aplicar` da `3725694a`, que leva esta alteração (anexo §7): **31
voltas seguidas** do `prazo-do-dono`, todas `Completed`, mas uma cadeia `REJECT` à frente do `dns` contou 4
pacotes às 20:55:06, no minuto em que os dois `CronJob` nascem juntos. A espera absorve a corrida, e a corrida
continua. **Decisão do fundador de 2026-12-06, trazida pela coordenação:** o critério 2 fica **parcial** e por
marcar, o KAM-309 não fecha, e a corrida dos dois `CronJob` no mesmo minuto vai ao KAM-319, que fica
credor.

O KAM-319 mediu-o a 2026-12-09 pela letra da opção A, que o fundador escolheu. A medição ligou cada pacote
rejeitado ao Pod e ao contentor: caem todos na espera, e nenhum no contentor do *job*
(`../docs/evidencia/KAM-319.md` §3 e §7).

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Cada `CronJob` agendado tem o contentor de espera | **satisfeito** | Os quatro `CronJob` do `30-jobs.yaml` levam o `espera-pela-base` sem imagem (`TestOsCronJobs.test_cada_cronjob_espera_pela_rede`); o lint recusa-o em falta, como `root`, com um comando que não espera e com outro ao lado (`test_canario_a_espera_pela_rede`); o `aplicar` dá-lhe a imagem da base por *digest* (`TestAplicarOsJobs.test_os_jobs_vao_no_fim_completos`), e sem a linha que a dá o ensaio falha; o `conferir` do `../tools/compra_real/` espera a espera com a mesma imagem, e sem isso seis ensaios falham (anexo §3). As suites do `k3s_staging` (121 ensaios) e do `compra_real` (109), verdes | — |
| 2 | No nó, a falha deixa de aparecer | **satisfeito** (pelo KAM-319) | **Pela letra da opção A**, a 2026-12-09 (`../docs/evidencia/KAM-319.md` §7). As primeiras 30 voltas do `prazo-do-dono` desde o arranque da amostragem (14:32 – 15:01 UTC) não têm nenhum pacote rejeitado à frente do `dns` vindo do contentor do *job* nem do segundo do fim da espera, e nenhuma saída diferente de 0. São 49 seguidas até às 15:20, e a primeira janela da medição do KAM-319 deu 59 (anexo do KAM-319 §3). Os pacotes da espera contam-se: 11 das 30 voltas. Às 15:21, fora das 30, uma volta deu um pacote no segundo do fim da espera (anexo do KAM-319 §7). **Antes, pela letra antiga:** Depois do `aplicar` da `3725694a`, a 2026-12-06: das 20:30 às 21:00 UTC, 31 voltas seguidas do `prazo-do-dono` e 7 do `encomendas-sem-referencia`, todas `Completed`, nenhuma com saída 1. Mas a amostragem dos contadores `REJECT` à frente do `dns`, das 20:36:29 às 21:02:29, viu 4 pacotes às 20:55:06, quando os dois `CronJob` nascem juntos; as voltas das 20:30 às 20:36 ficaram sem ela (anexo §7). Antes, na `12cbecec` aplicada: o `prazo-do-dono` 3 falhas em 16 voltas e o `encomendas-sem-referencia` 2 em 3 (anexo §1); a causa está no anexo §2 | — |
| 3 | Nada muda em `prod` | **satisfeito** | O `git diff --name-only` do critério sai vazio (anexo §4) | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando e a saída de cada medição | **satisfeito** (pelo KAM-319) | Os três. O 2 ficou parcial a 2026-12-06 (anexo §7) e fechou-se a 2026-12-09 pela medição do KAM-319, com o comando e a saída em `../docs/evidencia/KAM-319.md` §1 e §7 | — |
| 2 | Nenhum segredo nem dado pessoal versionado | **satisfeito** | O diff só tem código, o manifesto gerado sem valores e prosa; `scan_secrets` no gate 9 | — |
| 3 | Nenhum domínio, endereço, nó, porta exposta nem identificador | **satisfeito** | O anexo dá nomes de Pods, horas e contagens; o endereço do nó e o do resolvedor não se escrevem | — |

### Handoff para Claude Code

```text
És o executor do ticket KAM-309 da KAMBÁ (os CronJob de staging esperam pelas regras de rede do Pod).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-309, KAM-280 e KAM-294) e docs/evidencia/KAM-309.md.
Objectivo: cada CronJob de staging com o contentor de espera pela base dos passos do KAM-294, conferido pelo lint, e 30 voltas do prazo-do-dono sem saída 1 no nó.
Regras: nada à mão no nó além do aplicar versionado; nenhum endereço, domínio nem nó versionado; nada muda em prod.
Testes: o lint com canário, a imagem da espera dada pelo aplicar, e as 30 voltas no nó.
```

---

## KAM-310 — A página da política de privacidade de `staging` versionada, para sobreviver ao reinício da borda

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | fix |
| Prioridade | P1 |
| Estimativa | S |
| Dependências | KAM-272, KAM-273 |
| Bloqueia | — |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../infra/compose/docker-compose.staging.yml`, `../infra/compose/staging/Caddyfile`, `../infra/compose/staging/privacidade/`, `../tools/compose_prod/tests/borda_staging.py`, `../docs/evidencia/KAM-310.md`, o bloco do KAM-272, o bloco do KAM-273 |

### Contexto

A app de teste da Meta pede o URL de uma política de privacidade. A 2026-12-03 pôs-se à mão no nó de `staging` um
nginx com a página (`Deployment`, `Service` e `ConfigMap` `privacidade`), e na borda uma rota `/privacidade*` que só
existia no ficheiro montado no Pod do `proxy-tls`. O `aplicar` de 2026-12-05 repôs o ConfigMap versionado da borda sem
a rota. A página só continua a responder porque o Pod do `proxy-tls` não reiniciou: no próximo reinício, cai
(`../docs/evidencia/KAM-310.md` §1). A imagem manual não tinha *digest*, nem limites, nem o resolvedor da pilha.

A 2026-12-05 o fundador decidiu, e a coordenação trouxe a decisão: a página passa à pilha versionada num ticket
próprio, este, e o texto da política e o alargamento do lint da borda ficam para a aprovação dele, com o diff exacto.

A 2026-12-06 o fundador respondeu às três questões, e a coordenação trouxe as respostas:

1. O texto da política fica aprovado como o nó o serve, com uma excepção: o `default.conf` ganha `server_tokens off`,
   para o nginx deixar de anunciar a versão. O critério 4 mede-o no nó.
2. O alargamento do lint da borda fica aprovado como está no PR.
3. Depois da fusão, apagam-se à mão no nó o `Deployment`, o `Service` e o `ConfigMap` `privacidade` de 2026-12-03, e
   corre logo o `aplicar`. A seguir confirma-se que o `/privacidade` dá 200 e que o `/wa/webhook` continua a dar 403.

### Objectivo

Que a página da política de `staging` faça parte da pilha versionada. O serviço, o texto e a rota passam ao compose de
`staging`, de onde o `k3s_staging gerar` faz os manifestos, e o lint da borda conhece o serviço novo. `prod` não muda.

### Critérios de Aceitação

- [x] **O serviço `privacidade` está no compose de `staging` como os outros.** A imagem vai por *digest* e consta do
  inventário de imagens e do de licenças. O serviço é endurecido (raiz só de leitura, sem capacidades, sem root), tem
  limites de memória e CPU, uma sonda, só a rede `app`, e uma lista de saídas vazia. O `gerar` faz-lhe o manifesto do
  k3s.
- [x] **O texto versionado é o que o nó servia.** O sha256 do `index.html` do repositório é igual ao do ConfigMap
  manual e ao do que o Pod serve. O `default.conf` é o do nó com uma linha a mais, `server_tokens off`, por decisão do
  fundador de 2026-12-06.
- [x] **A borda leva ao serviço só o caminho exacto `/privacidade`, e o lint da borda conhece-o.** O leitor da borda
  aceita o `privacidade` como destino, na porta 8080, só por esse caminho. Uma rota com prefixo, com `/*`, noutra porta
  ou em falta avermelha, com canário para cada forma.
- [ ] **No nó, depois de fundir:** apagam-se os objectos manuais e corre o `aplicar`. A página responde 200 pela
  entrada, com o mesmo sha256, e sem a versão do nginx no cabeçalho `Server`. O `/privacidade-nao-existe` dá 404, e o
  `/wa/webhook` continua a dar 403. As respostas mantêm-se depois de reiniciar o `proxy-tls`. Ficam registados o
  comando e a cabeça.
- [x] **Nada muda em `prod`.** O `git diff --name-only refs/remotes/publico/main -- .github ci/thresholds.yaml infra/compose/docker-compose.prod.yml infra/compose/caddy infra/compose/envoy infra/egress/proxy-saida.yaml llm/aliases.yaml llm/litellm.config.yaml` sai vazio, e a borda de `prod` com a rota avermelha.

### Detalhes Técnicos

- **Componentes:**
  - o compose de `staging` e a borda dele;
  - os dois ficheiros de `infra/compose/staging/privacidade/`;
  - os manifestos gerados `infra/k3s/staging/manifestos/privacidade.yaml` e `infra/k3s/staging/Caddyfile`;
  - `infra/egress/privacidade.yaml`;
  - os inventários de `ci/supply-chain/`;
  - o leitor da borda e os seus ensaios em `tools/compose_prod/tests/`.
- **Para aprovação do fundador:** o texto da política, que diz finalidade, conservação e direitos, e o alargamento do
  lint da borda (`PORTAS`, `DO_PRIVACIDADE` e os destinos aceites).
- **Esquema:** nenhum. **Nomes:** nenhum novo no dicionário.
- **Fora do âmbito:** o conteúdo da política para `prod`, que pede parecer (ADR-008, D5). O tratamento de dados que a
  página descreve também fica de fora.

### Testes Requeridos

- O leitor da borda com o `privacidade`, e um canário por cada forma de o perder ou de o alargar.
- A borda de `prod` igual à de `staging` sem o `pay` e sem a privacidade, e um canário com a rota em `prod`.
- O `k3s_staging check`, o `compose_prod lint` e o `supply_chain` (imagens, licenças e saídas) conformes.
- A medição no nó, depois de fundir.

### Definition of Done

- [ ] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] O fundador aprova o texto da política e o alargamento do lint da borda.
- [x] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [x] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado.

### Verificação dos Critérios de Aceitação

Nove caixas (5 critérios e 4 linhas de DoD): **sete marcadas**. Medido a 2026-12-05 no ramo
`fix/KAM-310-privacidade-versionada` sobre a `72ec81a7`. O nó foi só lido. As saídas estão em
`../docs/evidencia/KAM-310.md`.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | O serviço `privacidade` como os outros | **satisfeito** | O bloco do compose e o manifesto gerado: *digest* do índice lido da fonte e igual ao `imageID` do nó, raiz só de leitura, uid 101, 64 MiB e 0,1 CPU, rede `app` e `dnsPolicy: None`. O `k3s_staging check` e o `compose_prod lint` estão conformes; o `supply_chain egress` dá 37 serviços com lista de saídas; as suites do `compose_prod`, do `k3s_staging` e do `supply_chain` estão verdes, com as contagens fixas delas acertadas (anexo §3 e §4) | — |
| 2 | O texto versionado é o que o nó servia | **satisfeito** | O sha256 do `index.html` é igual no repositório, no ConfigMap manual e dentro do Pod; o `default.conf` difere só pelo `server_tokens off` que o fundador pediu, e `test_as_portas_sao_as_do_compose` exige-o (anexo §2) | — |
| 3 | Só o caminho exacto, e o lint conhece o serviço | **satisfeito** | `test_a_privacidade_so_pelo_caminho_exacto_e_so_em_staging` e `test_canario_da_privacidade`; o destino tem de ser um serviço do compose e a porta a do `default.conf`; sete mutações, todas apanhadas (anexo §4) | — |
| 4 | No nó, depois de fundir | **não satisfeito** | Pede a fusão, que se apaguem os três objectos manuais, o que o fundador autorizou a 2026-12-06, e o `aplicar` (anexo §6) | a coordenação, na reaplicação seguinte |
| 5 | Nada muda em `prod` | **satisfeito** | O `git diff --name-only` do critério sai vazio, e há `test_canario_a_privacidade_em_prod` (anexo §5) | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando e a saída de cada medição | **parcial** | Quatro dos cinco; o 4 espera a reaplicação | a coordenação |
| 2 | O fundador aprova o texto e o lint | **satisfeito** | A 2026-12-06, trazido pela coordenação: o texto com o `server_tokens off`, e o lint como estava no PR (Contexto) | — |
| 3 | Nenhum segredo nem dado pessoal versionado | **satisfeito** | A página não tem contacto, nome nem endereço; `scan_secrets` no *commit* | — |
| 4 | Nenhum domínio, endereço, nó, porta exposta nem identificador | **satisfeito** | O anexo dá nomes de objectos, horas e contagens; o endereço do nó e o domínio da entrada não se escrevem | — |

### Handoff para Claude Code

```text
És o executor do ticket KAM-310 da KAMBÁ (a página da política de privacidade de staging versionada).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-310, KAM-272 e KAM-273) e docs/evidencia/KAM-310.md.
Objectivo: o serviço privacidade, o texto e a rota no compose de staging, o lint da borda a conhecê-los, e a página a sobreviver ao reinício do proxy-tls no nó.
Regras: o texto e o lint são do fundador; nada no nó antes de fundir; os objectos manuais apagam-se antes do aplicar, por decisão do fundador de 2026-12-06; nenhum endereço, domínio nem nó versionado; nada muda em prod.
Testes: o leitor da borda com canários, a borda de prod sem a rota, os linters da pilha e a medição no nó.
```

---

## KAM-319 — A corrida dos dois `CronJob` de `staging` que nascem no mesmo minuto: medida contentor a contentor, e fechada pela opção que o fundador escolher

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | fix |
| Prioridade | P1 |
| Estimativa | S |
| Dependências | KAM-309 |
| Bloqueia | — |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../infra/k3s/staging/jobs.yaml`, `../infra/k3s/staging/manifestos/30-jobs.yaml`, `../tools/k3s_staging/gerar.py`, `../docs/evidencia/KAM-309.md` (§2 e §7), o bloco do KAM-309, o bloco do KAM-280 |

### Contexto

O KAM-309 pôs à frente de cada `CronJob` de `staging` o contentor de espera pela base, e no nó as voltas deixaram de
falhar: depois do `aplicar` da `3725694a`, a 2026-12-06, **31 voltas seguidas** do `prazo-do-dono` e 7 do
`encomendas-sem-referencia`, todas `Completed` (`../docs/evidencia/KAM-309.md` §7). Mas a amostragem dos contadores
`REJECT` à frente do resolvedor `dns`, das 20:36:29 às 21:02:29 UTC, viu **4 pacotes às 20:55:06**, no minuto em que
os dois `CronJob` nascem juntos. O critério 2 do KAM-309 pede «nenhum pacote rejeitado à frente do `dns` no segundo em que cada uma nasce», e ficou
**parcial**.

A 2026-12-06 o fundador decidiu, e a coordenação trouxe a decisão: o KAM-309 não fecha, e a corrida dos dois
`CronJob` no mesmo minuto vai a um ticket próprio, credor do critério 2 e da linha 1 da DoD dele. É este.

Três factos limitam as saídas:

- **Desfasar o horário não chega.** O `prazo-do-dono` corre a cada minuto (`* * * * *`) e o
  `encomendas-sem-referencia` a cada cinco (`*/5 * * * *`): cada volta do segundo nasce no minuto de uma do primeiro,
  e o `cron` do Kubernetes não tem segundos.
- **A corrida não aparece em todos os minutos partilhados.** Na janela amostrada houve cinco (20:40, 20:45, 20:50,
  20:55 e 21:00), e só um contou pacotes.
- **Não se sabe quem fez a pergunta rejeitada.** As duas voltas das 20:55 acabaram `Completed`. É **INDÍCIO** de que
  a pergunta foi da espera, que existe para a absorver, e não do contentor do *job*; e a ligação aos `CronJob` é só a
  coincidência do minuto, pelo que um Pod que não é de nenhum deles também a explica. A amostragem do KAM-309 lê o
  contador da regra, à entrada do resolvedor, e não liga o pacote ao Pod nem ao contentor.

### Objectivo

Saber de que Pod e de que contentor vêm os pacotes rejeitados nos minutos partilhados. Com isso, propor ao fundador
como fechar a corrida, aplicar a opção que ele escolher e medir de novo no nó.

### Critérios de Aceitação

- [x] **A origem medida, contentor a contentor.** No nó e só a ler, cada pacote rejeitado à frente do resolvedor fica
  ligado ao Pod que o mandou: o `REJECT` devolve um ICMP `port-unreachable` cujo destino é esse Pod, e uma captura
  desses ICMP junta-se ao mapa endereço → Pod tirado no mesmo segundo. O Pod regista-se pelo `CronJob` e pela hora
  da volta, e o endereço não se versiona; se a ferramenta de captura faltar no nó, instalá-la pede autorização. Os
  instantes de arranque e de fim de cada contentor recolhem-se antes de a limpeza do `CronJob` apagar o Pod
  (`successfulJobsHistoryLimit: 1`). Cada pacote cai numa de quatro classes: durante a espera, depois dela no
  contentor do *job*, no mesmo segundo do fim da espera, ou de um Pod que não é de nenhum `CronJob`. Amostra-se até
  haver pelo menos **3 minutos partilhados com pacotes**, e nunca menos de 10 minutos partilhados. Registam-se o
  comando, a cabeça aplicada e as contagens por classe.
- [x] **A proposta ao fundador**, com o que a medição mostrar. Leva pelo menos duas opções, cada uma com o que muda, o
  que custa e o que deixa por medir, e uma recomendação. Se os pacotes caírem todos durante a espera, uma das opções é
  o critério 2 do KAM-309 contar só os do contentor do *job*; se vierem de outro Pod, a corrida não é dos `CronJob`,
  e a proposta di-lo. Mudar o critério de um *gate* é decisão do fundador.
- [x] **A opção escolhida, aplicada e medida no nó.** Depois do `aplicar` com ela, ficam registadas as voltas do
  `prazo-do-dono` e do `encomendas-sem-referencia` de pelo menos **15 minutos partilhados** seguidos, amostrados desde
  o primeiro segundo, sem nenhuma saída 1 e conferidos pelo critério que o fundador fixar. Quinze, e não menos: com a
  taxa medida de um minuto com pacotes em cinco, 15 minutos limpos acontecem por acaso cerca de 3,5% das vezes
  (0,8¹⁵), e 6 cerca de 26%. O bloco do KAM-309 fica com o critério 2 e a linha 1 da DoD marcados; outro credor só se
  a decisão do fundador o nomear por escrito.

  **Com a opção A**, pela decisão do fundador de 2026-12-09:
  - **O critério fixado.** Nenhum pacote rejeitado à frente do resolvedor vindo do contentor do *job*, nem do segundo
    do fim da espera. Mede-se pela captura dos ICMP, ligada ao Pod e aos tempos dos contentores
    (`../docs/evidencia/KAM-319.md` §1). Os pacotes da espera contam-se e registam-se.
  - **O `aplicar`.** A opção não muda o nó: o `aplicar` com ela é o que já está aplicado. «Desde o primeiro segundo»
    conta-se do arranque da amostragem, antes do primeiro minuto partilhado.
  - **Os 15 minutos.** A conta dos 15 é da letra antiga, que contava os pacotes da espera; com a opção A ficam como
    piso.
- [x] **Nada muda em `prod`.** O `git diff --name-only refs/remotes/publico/main -- .github ci/thresholds.yaml infra/compose/docker-compose.prod.yml infra/compose/caddy infra/compose/envoy infra/egress/proxy-saida.yaml llm/aliases.yaml llm/litellm.config.yaml` sai vazio.

### Detalhes Técnicos

- **Componentes:** a medição no nó, só com leituras, até à decisão. Depois, o que a opção escolhida pedir:
  `tools/k3s_staging/` e os manifestos gerados, se mudar a espera ou os `CronJob`, ou só o bloco do KAM-309, se mudar
  o critério.
- **Esquema:** nenhum. **Nomes:** nenhum novo.
- **Fora do âmbito:** o *logger* do COM, que regista a classe do erro e nunca a mensagem, por política
  (`docs/logs.md`), como no KAM-309. O mesmo vale para o tempo de sincronização do kube-router noutros nós.

### Testes Requeridos

- A amostragem no nó, com cada pacote ligado ao Pod e à classe, até haver 3 minutos partilhados com pacotes.
- Se a opção mudar o gerador ou o lint dos `CronJob`, um ensaio e um canário por cada forma de a perder, como no
  KAM-309.
- Os 15 minutos partilhados no nó, depois do `aplicar`. Com a opção A, sobre o que está aplicado, pela captura do
  anexo §1.

### Definition of Done

- [x] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] O fundador escolhe a opção.
- [x] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [x] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado.

### Opções para o fundador

Escritas a 2026-12-09 sobre a `publico/main` em `1ae1f8f4`, a partir da medição do critério 1
(`../docs/evidencia/KAM-319.md`). Foi feita no nó, só com leituras, das 12:41 às 14:16 UTC, com a `449763e9` aplicada.

**O que a medição mostra:**

- **Todos os pacotes rejeitados à frente do resolvedor vindos dos Pods dos `CronJob` caem durante a espera.** São 105
  voltas fora do `aplicar` que outra sessão correu às 13:41–13:47. Delas, 38 tiveram pacotes rejeitados, e as 38
  caíram na espera: **zero** no segundo do fim da espera, **zero** no contentor do *job*, e nenhuma volta com saída 1.
  O primeiro ICMP cai 0 a 3 s depois de a espera arrancar. O contentor do *job* arranca 2 a 13 s depois do último.
- **A corrida não é dos dois `CronJob`.** É de cada Pod novo, que pergunta pelo nome da base antes de o kube-router o
  pôr no conjunto que a política `resolvedor` deixa passar. O `prazo-do-dono` perdeu-a em **8 de 18** minutos
  partilhados e em **23 de 69** sem o outro: o minuto partilhado não a explica, e a diferença não se distingue com 18
  minutos (Fisher, p = 0,42). Fora dos
  `CronJob`, só os Pods que o `aplicar` alheio fez nascer (passos e `Deployment`) a perderam, e da mesma maneira.
- **A amostragem do KAM-309 via só parte das rejeições.** Os contadores voltam a zero entre leituras, e em 7 das 37
  voltas com rejeição em que já corriam a leitura de cada segundo viu zero (anexo §5). Isso explica uma perda de uma
  em cinco, e não a diferença entre o minuto em 26 do KAM-309 e o um em cada três desta medição, que fica por
  explicar.

**As opções.** O critério 2 do KAM-309, à letra («nenhum pacote rejeitado à frente do `dns` no segundo em que cada uma
nasce»), só se cumpre se a pergunta deixar de ser rejeitada. Mudar o critério de um *gate* é decisão do fundador.

| | A. O critério conta só o contentor do *job* | B. A espera dorme antes da primeira pergunta | C. O resolvedor aceita pelo bloco de endereços dos Pods |
|---|---|---|---|
| **O que muda** | A letra do critério 2 do KAM-309 e do critério 3 deste, que passam a dizer «nenhum pacote rejeitado do contentor do *job* (nem no segundo do fim da espera), e nenhuma saída 1». As rejeições da espera contam-se e registam-se, e não reprovam. Medem-se pela captura do anexo §1. Nada muda no nó nem no código | O `ESPERA_PELA_BASE` de `../tools/k3s_staging/gerar.py` ganha um `time.sleep(4)` antes do ciclo, e o lint e o canário que fixam o texto mudam com ele. Chega a todos os que usam a espera: passos, `CronJob` e, pelo KAM-321, serviços | A política `resolvedor` deixa de aceitar pelo `podSelector: {}`, que é o conjunto que o kube-router actualiza depois de o Pod nascer, e passa a aceitar por um `ipBlock` com o bloco de endereços dos Pods. O bloco não se versiona: o `aplicar` lê-o do nó. Lint e canário novos |
| **Custo** | Texto em dois blocos, mais a medição do critério 3 com os instrumentos que já existem (15 minutos partilhados seguidos, uns 75 minutos) | Uma linha, um ensaio, o canário e um `aplicar`. Mais 4 s em cada volta e em cada arranque de Pod que abre a base | M, maior do que o S do ticket: o gerador, o `aplicar`, o lint, os ensaios e um `aplicar` |
| **Risco, e o que fica por medir** | O resolvedor continua a rejeitar a primeira pergunta de cerca de um Pod novo em três. Um pacote rejeitado sem ICMP, pelo limite do kernel, atrasa a espera até ao tempo do resolver; o limite real é o prazo do *Job* (50 s no `prazo-do-dono`), e um `DeadlineExceeded` não é uma saída 1, pelo que se conta à parte. A espera mais longa medida foi de 9 s. Se um dia o *job* perguntar antes de a espera acabar, a classe do contentor do *job* apanha-o | Não fecha a corrida, só a reduz. Os 4 s vêm do máximo medido entre o arranque da espera e o primeiro ICMP (3 s), sem margem demonstrada: a espera chegou a durar 9 s. O critério à letra pode voltar a falhar | Fecha a corrida à frente do resolvedor, porque o bloco casa sem esperar pela sincronização. Mas o resolvedor de `kamba-staging` passa a responder a Pods de outros espaços do cluster, o que enfraquece o isolamento por espaço. A mesma corrida à frente da base, a do KAM-294, continua e fica à espera |

**Recomendação: A.** A espera existe para absorver esta corrida (KAM-294, KAM-309), e a medição mostra que a absorve
em todas as voltas: o contentor do *job* nunca viu um pacote rejeitado. B paga quatro segundos por Pod sem garantir o
critério à letra. C fecha a corrida à custa do isolamento do resolvedor, e só a dele. Com A, o credor do critério 2 e
da linha 1 da DoD do KAM-309 continua a ser este ticket, que os marca depois da medição do critério 3.

### Decisão do fundador

A 2026-12-09, na sessão deste ticket, o fundador respondeu às opções acima: «Opção A». Pela coordenação chegou a
mesma resposta: «A (recomendada)».

- O critério 2 do KAM-309 e o critério 3 deste passam a contar só os pacotes rejeitados à frente do resolvedor que
  vêm do contentor do *job*, ou do segundo do fim da espera. Contam também as saídas 1. Os da espera contam-se e
  registam-se, e não reprovam. Medem-se pela captura dos ICMP ligada ao Pod e aos tempos dos contentores (anexo §1).
  A letra dos dois critérios mudou com esta decisão, e a do KAM-309 guarda a anterior.
- Nada muda no nó nem no código: não há `aplicar` com a opção, e o critério 3 mede-se sobre o que está aplicado.
- O credor do critério 2 e da linha 1 da DoD do KAM-309 continua a ser este ticket.

### Verificação dos Critérios de Aceitação

Oito caixas (4 critérios e 4 linhas de DoD): **oito marcadas**. Medido a 2026-12-09 no nó de `staging`, só com
leituras, no ramo `fix/KAM-319-corrida-dos-cronjob`. As saídas estão em `../docs/evidencia/KAM-319.md`.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | A origem medida, contentor a contentor | **satisfeito** | Das 12:41 às 14:16 UTC, com a `449763e9` no `Secret` e o `aplicar` alheio das 13:41–13:47 à parte. Captura dos ICMP, mapa endereço → Pod, tempos dos contentores de 3 em 3 s e contadores, com os comandos no anexo §1. 105 voltas, 38 com pacotes rejeitados à frente do resolvedor: 38 na espera, 0 no segundo do fim da espera, 0 no contentor do *job* e 0 saídas 1. A quarta classe só aparece durante o `aplicar` alheio (anexo §3). 18 minutos partilhados, 10 com pacotes (anexo §4): acima do piso de 3 e de 10 | — |
| 2 | A proposta ao fundador | **satisfeito** | Três opções (A, B e C), cada uma com o que muda, o custo e o risco, e a recomendação A, em «Opções para o fundador». A opção de contar só o contentor do *job* é a A, como o critério pede | — |
| 3 | A opção escolhida, aplicada e medida no nó | **satisfeito** | Opção A, sem `aplicar` (a opção não muda o nó). Das 14:31:20 às 15:47:27 UTC: **15 minutos partilhados seguidos** (14:35 – 15:45), 10 com pacotes, todos na espera. **Zero** no contentor do *job*, **zero** no segundo do fim da espera e nenhuma saída diferente de 0 (anexo §7). Fora deles, a volta das 15:21 do `prazo-do-dono` deu um pacote no segundo do fim da espera. Pelos tempos, veio da espera: o *job* só arrancou às 15:21:05. Fica registado nessa classe. Marca o critério 2 e a linha 1 da DoD do KAM-309 | — |
| 4 | Nada muda em `prod` | **satisfeito** | O `git diff --name-only` do critério sai com 0 linhas; o ramo muda só o anexo e este documento (anexo §8) | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando e a saída de cada medição | **satisfeito** | Os quatro, com os comandos no anexo §1, §7 e §8 | — |
| 2 | O fundador escolhe a opção | **satisfeito** | «Opção A», dada na sessão do ticket. A mesma resposta chegou pela coordenação: «A (recomendada)». Está em «Decisão do fundador» | — |
| 3 | Nenhum segredo nem dado pessoal versionado | **satisfeito** | O diff é prosa e tabelas de contagens e horas | — |
| 4 | Nenhum domínio, endereço, nó, porta exposta nem identificador | **satisfeito** | O anexo regista os Pods pelo `CronJob` e pela hora da volta. Não escreve o endereço do nó, os dos Pods, o do resolvedor, o sufixo dos Pods nem o nome das cadeias | — |

**A revisão adversarial** correu uma vez, sobre o anexo §1–§6, a proposta e a letra nova dos dois critérios. Um
subagente recebeu os documentos e os requisitos, e não o raciocínio.

- **Onze achados confirmados, todos corrigidos:**
  - a cabeça aplicada na segunda metade da janela;
  - uma afirmação causal sobre o KAM-309, agora NÃO VERIFICADO;
  - a diferença de 44% e 33% sem teste, agora com o de Fisher;
  - a letra do critério do KAM-309, que se contradizia;
  - a letra nova sem o método de medida;
  - o critério 3, que dizia `aplicar` e «desde o primeiro segundo» sem os ler pela opção A;
  - a conta de 0,8¹⁵ apresentada como a da opção A;
  - «17 `Deployment`», que são 20 Pods de 15;
  - «8 de 41» sem a população;
  - o limite de 120 s, que é o prazo do *Job*, de 50 s;
  - o «sob carga» da opção B.
- **Os plausíveis ficaram tratados no texto:**
  - os 1769 ICMP, que são 1732 respostas atrasadas e 37 TCP;
  - o mecanismo da reescrita das cadeias, como INDÍCIO;
  - «quase sempre dois ICMP»;
  - os comandos exactos.
- **Um morto:** que a captura não chegava para dar o contentor. Chega ao segundo, e a classe do fim da espera existe
  para isso.

O §7, o §8 e esta secção vieram depois da revisão, e não tiveram outra: a regra é uma revisão por ticket. Confirmaram-se
pela saída do classificador e pelos linters do *backlog*.

### Handoff para Claude Code

```text
És o executor do ticket KAM-319 da KAMBÁ (a corrida dos dois CronJob de staging que nascem no mesmo minuto).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-319, KAM-309 e KAM-280) e docs/evidencia/KAM-309.md (§2 e §7).
Objectivo: ligar cada pacote rejeitado à frente do dns ao Pod e ao contentor que o mandou, propor ao fundador como fechar a corrida, e medir no nó a opção escolhida.
Regras: no nó só leituras até à decisão; nada fora do aplicar versionado; nenhum endereço, domínio, nó nem nome de Pod com sufixo versionado; nada muda em prod.
Testes: a amostragem até 3 minutos partilhados com pacotes, o canário se a opção mexer no gerador, e os 15 minutos partilhados no nó.
```

---

## KAM-321 — Os serviços de `staging` que abrem a base esperam pelas regras de rede do Pod novo, como os passos e os `CronJob`

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | fix |
| Prioridade | P1 |
| Estimativa | S |
| Dependências | KAM-309 |
| Bloqueia | — |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../tools/k3s_staging/gerar.py`, `../tools/k3s_staging/lint.py`, `../infra/k3s/staging/manifestos/`, `../services/worker-canal/src/entrada.ts`, o bloco do KAM-294, o bloco do KAM-309, o bloco do KAM-319 |

### Contexto

No `aplicar` da `5b069737`, a 2026-12-07, o `worker-canal-entrada` reiniciou uma vez. O primeiro contentor morreu
cerca de 30 s depois de arrancar, com `excepcao_nao_tratada:Error` e sem ter registado o `midia_ligada`; o segundo
ficou pronto em 5 s. Os outros serviços arrancaram sem reiniciar.

O que se mediu, e o que não:

- **Onde morreu.** Antes do `midia_ligada`, a entrada só fala com a base: três `Client.connect` sem nova tentativa, o
  `verificarArranque` e a identidade. O caminho do MED não usa a rede. **CONFIRMADO** pela leitura do
  `services/worker-canal/src/entrada.ts`.
- **De que lado.** A classe é `Error`, e não `DatabaseError`: não foi uma recusa do servidor. O Postgres não registou
  nenhum erro na janela. **CONFIRMADO** pelo registo do Postgres no nó.
- **O nó estava carregado nesse minuto.** O etcd respondia entre 0,3 e 1 s, houve 31 sondas `exec` a passar do prazo
  em 50 s e as montagens de volumes também passaram do prazo. **CONFIRMADO** pelo `journalctl` do k3s.
- **A causa: uma ligação feita antes de as regras de rede do Pod novo chegarem.** É **INDÍCIO**, e não está provada.
  É a corrida que o KAM-294 mediu nos passos e o KAM-309 nos `CronJob`. O Pod e os registos foram apagados pela
  reaplicação seguinte, e o *logger* guarda só a classe do erro, nunca a mensagem (`docs/logs.md`). Na reaplicação
  das 14:02 UTC, com outras imagens, as duas réplicas da entrada arrancaram sem reiniciar: a falha é intermitente.

A defesa já existe, mas só nos passos e nos `CronJob`: o contentor de entrada `espera-pela-base`. Os `Deployment` de
serviço montam a marca `base-preparada`, que diz que a base está preparada, e não que a rede do Pod já chega a ela.

### Objectivo

Dar a espera aos serviços que montam a marca. Assim, o primeiro `connect` de um serviço passa a acontecer depois de a
rede do Pod chegar à base, como já acontece nos passos e nos `CronJob`.

### Critérios de Aceitação

- [x] **O gerador dá a espera a quem abre a base.** Cada `Deployment` de serviço na rede `data`, fora dos que guardam
  estado (`gerar.espera_pela_base`), leva `initContainers: [espera-pela-base]`. É o mesmo contentor dos `CronJob`
  (`gerar.contentor_de_espera()`). Os outros não o levam. Os manifestos versionados regeneram-se.
- [x] **O lint prende-o nos dois sentidos.** `a espera pela rede`: a espera existe só onde o
  `gerar.espera_pela_base` o pede. `sem contentor de entrada a mais`: em qualquer `Deployment`, o único contentor de
  entrada admitido é a espera, igual à dos *jobs*. Há um canário para cada forma de a perder.
- [x] **A espera corre na imagem da base**, a única que tem o `python`. O `aplicar.completar` já lha dava nos
  `CronJob` e passa a dá-la também nos `Deployment`, e um ensaio confere-o serviço a serviço.
- [ ] **No nó, depois da fusão:** dois `aplicar` seguidos da `main` com esta alteração. Em cada um, os `Deployment`
  que esperam ficam prontos, com 0 reinícios do contentor do serviço, e a espera de cada Pod sai com 0. Zero
  reinícios em duas voltas não provam a causa. Mostram que a espera não parte o arranque, e a amostra do reinício
  continua a ser uma só.
- [x] **Nada muda em `prod`.** O `git diff --name-only refs/remotes/publico/main -- .github ci/thresholds.yaml infra/compose/docker-compose.prod.yml infra/compose/caddy infra/compose/envoy infra/egress/proxy-saida.yaml llm/aliases.yaml llm/litellm.config.yaml` sai vazio.

### Detalhes Técnicos

- **Componentes:** `tools/k3s_staging/gerar.py` (`pod`), `tools/k3s_staging/lint.py` (`_comuns` e
  `_como_no_compose`), os ensaios e os 19 manifestos de serviço gerados.
- **Custo:** a espera é um contentor de entrada. Acaba antes de o serviço arrancar, e o pedido do Pod passa a ser o
  maior dos dois, não a soma. O limite dela é de 64 MiB e 0,25 de CPU. A imagem da base já está no nó, porque os
  passos a usam. Com a base de pé, a espera sai à primeira ligação.
- **Esquema:** nenhum. **Nomes:** nenhum novo.
- **Relação com o KAM-319:** os serviços e os `CronJob` partilham o `contentor_de_espera`. Se a opção que o fundador
  escolher no KAM-319 mudar a espera, a mudança chega aos dois.
- **Fora do âmbito:** uma nova tentativa no `connect` do arranque do `worker-canal`. Seria código do serviço, valeria
  também em `prod` e tem outro raio de efeito; fica como proposta, se a medição no nó voltar a ver um reinício.

### Testes Requeridos

- `tools/k3s_staging/tests/test_lint.py`: os canários `a espera pela rede` (em cada serviço, com a espera tirada ou
  posta) e `sem contentor de entrada a mais` (em cada `Deployment`).
- `tools/k3s_staging/tests/test_aplicar.py`: quem espera pela marca espera pela rede, com a imagem da base.
- Os dois `aplicar` no nó, depois da fusão.

### Definition of Done

- [ ] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [ ] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [ ] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado.

### Verificação dos Critérios de Aceitação

Medido a 2026-12-07, sobre a `44cbc992`.

| Critério | Estado | Evidência |
|---|---|---|
| 1. O gerador dá a espera a quem abre a base | **satisfeito** | `python -m k3s_staging gerar` reescreveu os 19 manifestos de serviço que esperam pela marca, com 25 linhas cada. `gerar --verificar` dá rc=0 |
| 2. O lint prende-o nos dois sentidos | **satisfeito** | `python -m k3s_staging check`: `conforme`. Os dois canários estão em `test_lint.py`, com um `subTest` por serviço e por `Deployment` |
| 3. A espera corre na imagem da base | **satisfeito** | `test_quem_espera_pela_marca_espera_pela_rede_com_a_imagem_da_base`, na suite `tools/k3s_staging/tests`: `Ran 122 tests in 361.198s`, `OK`. A revisão adversarial achou que o ensaio dava a todas as origens a mesma imagem, e que uma espera na imagem do serviço passava verde. A imagem da base passou a ser outra; com o `completar` mutado para pôr a imagem do serviço na espera, o ensaio fica vermelho, com `FAILED (failures=16)`: um `subTest` por cada serviço com imagem própria. O `test_aplicar` inteiro, depois da emenda: `Ran 33 tests`, `OK` |
| 4. No nó, depois da fusão | **NÃO VERIFICADO** | Lido no nó a 2026-12-07, só de leitura: o `staging` corre a `449763e9`, anterior a este ticket, e nenhum `Deployment` tem a espera. A linha de base sem a espera é de **1 reinício no arranque em cerca de 54 arranques** de Pods de serviço (1 no `aplicar` da `5b069737`, 0 nos dois da `449763e9`, às 19:23 e às 22:00 UTC). Com esta taxa, dois `aplicar` sem reinícios não distinguem «com espera» de «sem espera»: mostram só que a espera não parte o arranque. **Credor:** o próximo `aplicar` da `186757bb` ou de uma `main` posterior. A mesma leitura achou o defeito do **KAM-322** |
| 5. Nada muda em `prod` | **satisfeito** | O `git diff` do critério sai vazio |

A revisão adversarial deu um achado confirmado, o do critério 3, e quatro mortos: o lint nunca lê um manifesto completado com a imagem; a espera partilha as etiquetas de rede e o resolvedor do Pod; os dois canários procuram cada um o texto exacto da sua regra; e as contagens batem. Fica um plausível de risco baixo: o `ensaio.py` do servidor de ensaio não dá imagem ao contentor de entrada no `--validate=strict`, como já não dava aos `CronJob`. Só um ensaio real o confirma.

### Handoff para Claude Code

```text
És o executor do ticket KAM-321 da KAMBÁ (os serviços de staging esperam pelas regras de rede do Pod novo).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-321, KAM-309 e KAM-294) e tools/k3s_staging/gerar.py (contentor_de_espera).
Objectivo: o gerador dá aos Deployment que montam a marca base-preparada o mesmo contentor espera-pela-base dos CronJob; o lint prende-o nos dois sentidos; no nó, dois aplicar seguidos sem reinícios.
Regras: o contentor é o mesmo dos jobs, sem cópia; nada muda em prod; nenhum endereço, domínio, nó nem nome de Pod com sufixo versionado.
Testes: os canários do lint, o ensaio do aplicar e os dois aplicar no nó depois da fusão.
```

---

## KAM-322 — As ligações ao Postgres de longa duração sem tratador de `error`: uma substituição da base derruba o `worker-canal`

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | fix |
| Prioridade | P1 |
| Estimativa | M |
| Dependências | — |
| Bloqueia | — |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../services/worker-canal/src/entrada.ts`, `../services/worker-canal/src/publicador.ts`, `../services/worker-canal/src/consumidor.ts`, `../packages/core-ts/src/eventos/trabalhador_bullmq.ts`, `../packages/core-ts/src/logger/index.ts`, `../docs/logs.md`, o bloco do KAM-321 |

### Contexto

A 2026-12-07, ao ler o `staging` para o critério 4 do KAM-321, viu-se que o Pod do Postgres foi substituído às
20:46:33 UTC (um `ReplicaSet` novo, pelo que houve escrita no `Deployment`: INDÍCIO de um `aplicar` de outra
sessão). Às 20:46:32 UTC, no segundo em que a base antiga fechou as ligações, **5 Pods** saíram
com 1: o `worker-canal-entrada` (2 réplicas), o `worker-canal-publicador` (2) e o `worker-canal-consumidor` (1). O
registo do contentor anterior de cada um acaba em `excepcao_nao_tratada:DatabaseError`. Tinham arrancado havia 83
minutos, e o kubelet recriou os contentores no mesmo Pod. **CONFIRMADO** pelo `restartCount`, pelo
`lastState.terminated` (código 1, à mesma hora) e pelo registo anterior de cada Pod, lidos às 22:02 UTC, quando os
cinco Pods ainda eram os das 19:23 UTC.

**A causa, CONFIRMADA pelo código.** Um `pg.Client` aberto no arranque e usado para sempre não tem ouvinte de
`error`. Quando o servidor fecha a ligação, o `Client` emite `error`; sem ouvinte, o `EventEmitter` lança, e o
`instalar()` do *logger* (`packages/core-ts/src/logger/index.ts`) regista a classe e sai com 1:

| Onde | Ligação | Tratador de `error` |
|---|---|---|
| `services/worker-canal/src/entrada.ts:565-569` | `bd`, `resolvedorBd`, `identidadeBd` | nenhum |
| `services/worker-canal/src/publicador.ts:97` | `bd` (com o *lock* do publicador) | nenhum |
| `services/worker-canal/src/consumidor.ts:391` | `operacao` (o reconciliador) | nenhum; o `envios` (:399) e o `pool` (:404) têm |

**A varredura** dos `new Client(` e `new Pool(` fora dos ensaios, a 2026-12-07 sobre a `186757bb`:

| Onde | Forma | Estado |
|---|---|---|
| `services/worker-canal/src/entrada.ts:602`, `services/worker-canal/src/consumidor.ts:429`, `services/com/src/payments/consumidor.ts:97`, `services/pay/src/server.ts:209`, `services/onboarding-web/src/lote/processo.ts:1031` e `:1064`, `services/onboarding-web/src/provisionamento/processo.ts:177` | `Client` da fábrica `ligar` do `criarTrabalhadores`: um por fila, aberto à primeira entrega e guardado | **INDÍCIO** do mesmo defeito. O `trabalhador_bullmq.ts` não lhe põe ouvinte. O `largarLigacao` só corre depois de uma consulta falhar, e não quando a ligação cai parada. Não caíram às 20:46 porque, sem entregas em `staging`, nenhuma estava aberta |
| `services/com/src/server.ts:234` (`pool`), `services/pay/src/server.ts:75-76` (`poolDaApp`, `poolDosHooks`) | `pg.Pool` sem ouvinte | **INDÍCIO**: um `Pool` emite `error` quando cai uma ligação **parada** dele. O COM e o `pay` não reiniciaram às 20:46, e é provável que não tivessem nenhuma parada (por omissão o `Pool` fecha uma ligação parada ao fim de 10 s, segundo a documentação do `node-postgres`: INDÍCIO) |
| `services/worker-canal/src/consumidor.ts:399` e `:404`, `services/onboarding-web/src/lote.ts:68-69` e `:86`, `services/onboarding-web/src/provisionamento.ts:45-46` | `pg.Pool` com ouvinte só no conjunto | **INDÍCIO**: enquanto empresta um cliente, o `Pool` tira-lhe o ouvinte, e o `error` sai do cliente (nota do achado 7 do KAM-217, em `services/onboarding-web/src/server.ts:612-617` e `services/com/src/server.ts:279-282`). Uma substituição da base a meio de um envio ou de uma volta do lote derruba o processo |
| `services/com/src/server.ts:274`, `services/onboarding-web/src/server.ts:604` | `pg.Pool` com ouvinte no conjunto e em cada cliente (`on("connect")`) | conforme |
| `services/pay/src/sandbox_real.ts:28` | `pg.Pool` de um comando de uma volta (`pay/src/sandbox.ts`, que fecha no fim) | conforme, como os `CronJob` |
| `services/com/src/payments/consumidor.ts:79` | `Client` de arranque | conforme: fecha-se no `finally`, antes de levantar os *workers* |
| `services/com/src/orders/varrer_prazo_do_dono.ts`, `services/com/src/orders/varrer_sem_referencia.ts` | `Client` de um `CronJob` | conforme: vivem uma volta, e um erro faz o `Job` sair com 1, que é o que se quer |

**Vale também em `prod`.** O *compose* de `prod` corre as mesmas imagens. Um reinício do contentor do Postgres, um
*failover* ou um `pg_terminate_backend` derrubam os mesmos processos. Com uma réplica e `restart`, o serviço fica em
baixo até o Docker o recriar, e o que estava a meio perde-se; a entrega volta pela fila. O *lock* do publicador
(`pg_try_advisory_lock`, de sessão) liberta-se sozinho quando a sessão morre, pelo que não fica preso.

### Objectivo

Uma ligação que cai deixa de derrubar o processo sem registo próprio. Uma ligação que se pode reabrir reabre-se, e
uma que não se pode reabrir sai de forma ordenada, com registo próprio.

### Critérios de Aceitação

- [x] **Os `Client` de arranque usados para sempre** (`entrada.ts` ×3, `publicador.ts`, `operacao` do `consumidor.ts`)
  têm ouvinte de `error`. Cada um regista um desfecho próprio, sem a mensagem (`docs/logs.md`), e faz uma de duas
  coisas, por ligação: religa, ou sai de forma ordenada, com código diferente de 0. O *lock* do publicador não
  precisa de ser largado: é de sessão, e a sessão já morreu. **Proposta:** sair de forma ordenada, que é o mínimo que não perde registo; religar fica para quando
  a medição o pedir.
- [x] **Os `Client` da fábrica `ligar`** recebem ouvinte de `error` no `trabalhador_bullmq.ts`, e não em cada serviço.
  O ouvinte larga só o seu próprio `Client` (o mesmo que o emitiu, e não o da promessa `minha` do momento, que já pode
  ser outro), e a entrega seguinte abre outra. Sem reinício do processo. Cobre os sete da fábrica, os três do
  `onboarding-web` incluídos.
- [x] **Os `Pool` sem ouvinte ou com ouvinte só no conjunto** (`com/server.ts:234`, `pay/server.ts:75-76`,
  `worker-canal/src/consumidor.ts:399` e `:404`, `onboarding-web/src/lote.ts:68-69` e `:86`,
  `onboarding-web/src/provisionamento.ts:45-46`) ficam com os dois ouvintes, como o `onboarding-web/src/server.ts:604`:
  `on("error")` no conjunto e `on("connect")` que põe `on("error")` em cada cliente, com registo próprio.
- [x] **Um ensaio por forma, que mata a mutação de tirar o ouvinte.** Para cada uma das três formas, um ensaio derruba
  a ligação e exige que o processo não saia pela `excepcao_nao_tratada`. Na base de ensaio, com
  `pg_terminate_backend` à ligação do serviço; ou, onde a base não estiver ao alcance, com um `Client` cujo `emit`
  de `error` lança quando não tem ouvinte. Tirado o `.on('error')` de cada sítio, um de cada vez, o ensaio respectivo
  fica vermelho. Regista-se o comando e a saída de cada mutante.
- [x] **Um ensaio de inventário** falha quando aparece em `services/*/src` ou em `packages/core-ts/src` um
  `new Client(`, `new pg.Client(`, `new Pool(` ou `new pg.Pool(` sem o seu ouvinte, fora de uma lista fechada de
  excepções com razão: os `CronJob` e os comandos de uma volta, as ligações fechadas no `finally`, e os `Client`
  devolvidos por uma fábrica `ligar` do `criarTrabalhadores`, cujo ouvinte está no `core-ts`. Um `Pool` só conta
  como conforme com os dois ouvintes do critério anterior. É um ensaio, e não um *gate* novo.
- [x] **No nó de `staging`, depois da fusão:** com a pilha aplicada e de pé, substitui-se o Pod do Postgres
  (`rollout restart` do `postgres`). Nenhum Pod de serviço sai pela `excepcao_nao_tratada`; os que saírem de forma
  ordenada registam o desfecho próprio. Registam-se a hora UTC, o `restartCount` antes e depois, e o desfecho de cada
  serviço.
- [x] **Nada muda nos ficheiros de `prod`.** O `git diff --name-only refs/remotes/publico/main -- .github ci/thresholds.yaml infra/compose/docker-compose.prod.yml infra/compose/caddy infra/compose/envoy infra/egress/proxy-saida.yaml llm/aliases.yaml llm/litellm.config.yaml` sai vazio. A correcção chega a `prod` pelas imagens.

### Detalhes Técnicos

- **Componentes:** os três ficheiros do `worker-canal`, o `trabalhador_bullmq.ts` do `core-ts`, o `server.ts` do COM,
  o `server.ts` do `pay`, o `lote.ts` e o `provisionamento.ts` do `onboarding-web`, e os ensaios de cada um.
- **Esquema:** nenhum. **Nomes:** os desfechos novos de registo seguem a *allowlist* do `docs/logs.md` e entram no
  dicionário se o pedirem.
- **Para o ensaio dos `Client` de arranque:** nascem dentro do `principal()`, sem forma de os injectar, e três não
  têm `application_name` (`entrada.ts:567` e `:569`, `publicador.ts:97`). O mutante só morre com o processo num
  subprocesso contra a base de ensaio, e o `pg_terminate_backend` escolhe a sessão pelo papel ou pelo `pid`; ou
  dá-se `application_name` a cada um, que também ajuda a ler o `pg_stat_activity`.
- **O `pg.Client` não religa sozinho:** depois de uma queda, toda a consulta devolve «Client has encountered a
  connection error and is not queryable» (nota do `largarLigacao`). Religar é abrir outro `Client`.
- **Fora do âmbito:** as ligações Python (`psycopg`), que não usam `EventEmitter`; e o *failover* da base em `prod`,
  que é do KAM-079 e do KAM-085.

### Testes Requeridos

- Um ensaio por forma (arranque, fábrica `ligar`, `Pool`), com o mutante de tirar o ouvinte a ficar vermelho.
- O ensaio de inventário dos `new Client(` e `new Pool(`.
- A substituição do Postgres no nó de `staging`, depois da fusão.

### Definition of Done

- [x] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [x] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado.

### Verificação dos Critérios de Aceitação

Medido a 2026-12-09, sobre a `4029fa0b`, com o ramo deste ticket. A *toolchain* correu no contentor `node:24.21.0-trixie-slim`.

| Critério | Estado | Evidência |
|---|---|---|
| 1. Os `Client` de arranque | **satisfeito** | Os cinco chamam o `sairQuandoCair` (`packages/core-ts/src/ligacoes_pg.ts`) antes do `connect`. Cada um tem o seu código: `ligacao_da_base_caiu`, `ligacao_do_resolvedor_caiu`, `ligacao_da_identidade_caiu` e `ligacao_da_operacao_caiu`. O ouvinte regista-o pelo `log.excepcao`, que escreve `error_code` = `<código>:<Classe>`, sem a mensagem (`docs/logs.md`), e sai com `SAIDA_DA_LIGACAO_QUE_CAIU` = 1. Foi tomada a proposta do critério: sair de forma ordenada, sem religar |
| 2. Os `Client` da fábrica `ligar` | **satisfeito** | O ouvinte está no `ligacaoPorFila` do `trabalhador_bullmq.ts`, e o `criarTrabalhadores` usa-o. Larga só o seu próprio `Client` (a promessa `esta` e não a `minha` do momento), fecha-o, e a entrega seguinte abre outro. A revisão adversarial achou que uma `ligar()` rejeitada também ficava guardada para sempre. Passou a largar-se, com o seu ensaio e o seu mutante (M6) |
| 3. Os `Pool` | **satisfeito** | Os nove `Pool` de longa duração chamam o `vigiarConjunto`, que põe `on("error")` no conjunto e, pelo `on("connect")`, em cada cliente: `com/server.ts` (dois), `pay/server.ts` (dois), `worker-canal/src/consumidor.ts` (dois), `onboarding-web/src/lote.ts` (três, um deles opcional), `onboarding-web/src/provisionamento.ts` (dois) e `onboarding-web/src/server.ts` (o `poolDe`) |
| 4. Um ensaio por forma, que mata a mutação | **satisfeito** | `packages/core-ts/tests/ligacoes_pg.test.ts`, com o `pg` real como veículo: os dois primeiros casos provam que um `pg.Client` e um `pg.Pool` sem ouvinte **lançam** no `emit("error")`. `sh mutantes.sh`, que muta, corre `node --test tests/ligacoes_pg.test.ts` e repõe: sem mutante, `rc=0`, `pass 16`, `fail 0`. Os nove mutantes do código ficam vermelhos, todos com `rc=1`: M1, `sairQuandoCair` sem `on("error")` (`fail 1`); M2 e M3, `vigiarConjunto` sem o ouvinte do conjunto e sem o do cliente (`fail 1` cada); M4, `ligacaoPorFila` sem `on('error')` (`fail 2`); M5, o ouvinte larga a guardada de outra (`fail 1`); M6, a `ligar()` rejeitada fica guardada (`fail 1`); M7, o ouvinte fecha a guardada e não a sua (`fail 2`); M8, o ouvinte não fecha (`fail 1`); M9, o `criarTrabalhadores` contorna o `ligacaoPorFila` (`fail 2`). E **um mutante por sítio**, que apaga a linha da chamada ao ouvinte: os 17 sítios ficam vermelhos no inventário, com `rc=1`, `pass 5`, `fail 1` cada. Isto prende cada sítio ao seu ouvinte pelo inventário, e não por um subprocesso contra a base de ensaio: o critério admite o `Client` que lança, e os `Client` de arranque nascem dentro do `principal()` |
| 5. O ensaio de inventário | **satisfeito** | É um ensaio do `core-ts` e não um *gate*. Lê o `src` de cada serviço e o do `core-ts`: **30 ligações** (17 `Client` e 13 `Pool`). Um `Pool` só passa com `vigiarConjunto` e um `Client` com `sairQuandoCair`, ou então está numa lista fechada de 12 excepções com razão (`ligar`, `uma_volta`, `finally`). Uma excepção `ligar` tem de estar dentro de um `ligar: async () => {`, e uma excepção que deixe de bater falha. Três casos sintéticos provam o que ele apanha |
| 6. No nó de `staging`, depois da fusão | **satisfeito na 2.ª medição** (não satisfeito na 1.ª) | **1.ª medição.** Medido a 2026-12-10 sobre a `eee4d2b6`, que contém a fusão deste ticket, com o código novo confirmado dentro das imagens. `rollout restart` do `postgres` às 08:00:12 UTC, pronto às 08:01:20; os dados vivem no PVC. `restartCount` antes e depois: os cinco Pods do `worker-canal` com ligações de arranque (`entrada` ×2, `publicador` ×2, `consumidor` ×1) de **0 a 2**; todos os outros, o `pay`, o `com-pagamentos` e os três do `onboarding` incluídos, de 0 a 0. Às 08:04 estavam todos `1/1 Running`. O desfecho da 1.ª saída de cada um (a da queda) **não ficou registado**: o kubelet guarda só o registo do contentor anterior. Na 2.ª saída, com a base ainda em baixo quando o kubelet religou o contentor, o `publicador` saiu com `arranque_falhou:Error`, e o `entrada` e o `consumidor` com **`excepcao_nao_tratada:Error`**: o `await principal()` de topo não apanhava o `connect` recusado. **Corrigido** em `entrada.ts` e `consumidor.ts`, que passam a sair com `arranque_falhou` e código 1, como o `publicador.ts`. Ensaio: `services/worker-canal/tests/arranque.test.ts` arranca os três processos contra uma base que aceita a ligação e a fecha, e conta as ligações, para provar que chegaram ao `connect`; com a correcção dá `pass 3`, e tirado o `catch` do `entrada` ou do `consumidor` fica vermelho o caso respectivo, com a mesma `excepcao_nao_tratada:Error` de `staging`. O `com` não se pôde medir: um `aplicar` de outra sessão tinha substituído o Pod às 07:58. **2.ª medição, no mesmo dia, satisfeita.** `aplicar` da `b534df86` (a fusão da correcção) pelo `release staging`: `implantado`, 28 serviços prontos e 4 *jobs* agendados, com a correcção confirmada dentro da imagem do `worker-canal` (o comentário do critério 6 no `entrada.ts` e no `consumidor.ts` que correm). Antes de substituir a base, o registo de cada um dos 34 Pods de serviço passou a ser seguido (`kubectl logs -f --timestamps`, religado a cada contentor novo). `rollout restart` do `postgres` às 12:58:33 UTC, pronto às 12:58:40. `restartCount` antes: os 35 Pods a 0. Depois: os dois `entrada` a 2, os dois `publicador` e o `consumidor` a 1, os outros 30 a 0, e às 12:59:25 todos `1/1 Running`. Desfechos às 12:58:33: os dois `publicador` com `ligacao_da_base_caiu:DatabaseError`, o `consumidor` com `ligacao_da_operacao_caiu:DatabaseError`, e os dois `entrada` com `ligacao_da_base_caiu:DatabaseError` e `ligacao_do_resolvedor_caiu:DatabaseError`. Às 12:58:38, religados com a base ainda em baixo, os dois `entrada` saíram com `arranque_falhou:Error`. Todos registaram `service_started` entre as 12:58:42 e as 12:58:56. O `onboarding-lote` registou `ligacao_perdida:DatabaseError` do conjunto e não reiniciou; o `com`, o `pay` e o `com-pagamentos` não registaram nada e não reiniciaram. **`excepcao_nao_tratada` em 0 dos 34 registos.** O `KAMBA_COMMIT_SHA` dos Pods diz `449763e9`: vem do Secret, escrito pelo último `segredos`, e não da imagem |
| 7. Nada muda em `prod` | **satisfeito** | O `git diff --name-only refs/remotes/publico/main -- .github ci/thresholds.yaml infra/compose/docker-compose.prod.yml infra/compose/caddy infra/compose/envoy infra/egress/proxy-saida.yaml llm/aliases.yaml llm/litellm.config.yaml` sai vazio |

As suites tocadas, no mesmo contentor, cada uma com `tsc -p tsconfig.json` sem erros: `worker-canal` com 80 ensaios, `com` com 754, `pay` com 130 e `onboarding-web` com 324, todas com `fail 0` e `cancelled 0`.

A revisão adversarial deu dois achados confirmados, ambos corrigidos: a `ligar()` rejeitada guardada para sempre (M6), e nenhum ensaio prender o `criarTrabalhadores` ao `ligacaoPorFila` (M9, por leitura estática, porque o `criarTrabalhadores` quer um Redis). Deu ainda um plausível: o «larga só a sua» não via que a ligação substituta ficava aberta. Passou a ver, e mata o M7. Ficou um confirmado menor, **por decisão**: o COM e o `onboarding-web` registavam a queda do `Pool` com `log.warn` e o `error_code` igual ao SQLSTATE. Agora registam-na pelo `log.excepcao`, ao nível `error`, com o código da ligação e a classe, sem SQLSTATE. Nenhum alerta nem painel lê os códigos antigos. Morreram: o alcance do inventário, o erro antes do ouvinte, a saída ordenada (o `stdout` é síncrono num *pipe*), a ausência de dados pessoais no diff e a concordância das três superfícies do piso do `lint_bloco`.

### Handoff para Claude Code

```text
És o executor do ticket KAM-322 da KAMBÁ (ligações ao Postgres de longa duração sem tratador de error).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-322), packages/core-ts/src/eventos/trabalhador_bullmq.ts (largarLigacao) e docs/logs.md.
Objectivo: ouvinte de error nos Client de arranque, nos da fábrica ligar e nos Pool que o não têm; quem pode religar religa, quem não pode sai de forma ordenada com registo próprio.
Regras: um ensaio por forma que mata a mutação de tirar o ouvinte; um ensaio de inventário dos new Client( e new Pool(; nada muda nos ficheiros de prod; sem gate novo.
Testes: os ensaios por forma, o inventário e a substituição do Postgres no nó de staging depois da fusão.
```

---

## KAM-328 — O gatilho `merge → staging` por puxar: o CI publica por *digest* e assina, e um *job* no cluster confere e implanta

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | L |
| Dependências | KAM-078 |
| Bloqueia | KAM-336, KAM-608, KAM-621 |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../docs/runbooks/deploy-e-reversao.md` (§3.1, §5, §6, §7), `../docs/adr/ADR-L014-gates-reservados-sem-bloquear.md`, `../tools/release/`, `../tools/k3s_staging/`, `../tools/supply_chain/ci_chaves.py`, `../ci/licenses.yaml`, `../ci/thresholds.yaml`, `../.github/workflows/ci.yaml` |

### Contexto

O deploy em `staging` corre hoje **à mão**: o operador abre um túnel ao nó e corre o
`python -m release staging` (runbook §3.1, medido a 2026-12-06 no KAM-078). O gatilho
automático esbarrava em duas coisas, medidas na mesma data:

- o gate 11 recusa qualquer referência ao cofre de segredos do GitHub num *workflow*
  (regra `chave-estatica-no-ci`);
- a API do k3s e o registo do nó não são públicos.

O runbook §6.3 deu três opções ao fundador. **A 2026-12-09 ele escolheu a C, puxar**,
que era a recomendada. O CI constrói, assina com `cosign` *keyless* (OIDC) e publica
por *digest* num registo de contentores. Um *job* dentro do cluster lê o que se
publicou, confere a assinatura e implanta. Nada de fora entra no nó.

A regra do gate 11 não apanha o `${{ github.token }}`: o padrão casa a palavra
`secrets`, e esta forma não a tem (**CONFIRMADO** por leitura do `_REFERENCIA` de
`ci_chaves.py`). A forma `secrets.GITHUB_TOKEN` é apanhada, e por isso não serve.

O §6.3 nomeia **três decisões que vêm antes do primeiro passo**: o registo, o
*scanner* e as etiquetas. Este ticket começa por elas.

Também recebe do KAM-078, que fecha com elas devolvidas:

- o gate 14 no *pipeline*;
- as etiquetas e o `environment` do gate 16;
- a proposta do *job* do gate 18;
- o alerta `reversao_falhou`;
- os 15 serviços `build:` sem *digest* do `release.lock`;
- a compatibilidade N-1 das migrações.

### Objectivo

Que um *merge* em `main` chegue a `staging` sem mão humana e sem nenhum segredo no
GitHub: imagens por *digest*, assinadas e varridas, conferidas dentro do cluster antes
de implantar, com a reversão automática do KAM-078. `prod` continua sem deploy até
decisão do fundador.

### Critérios de Aceitação
- [ ] **As três decisões prévias** ficam escritas neste bloco antes do primeiro *workflow*, cada uma com a fonte: o **registo** (o da opção C é o registo de contentores do GitHub, com a visibilidade pública do pacote mudada por quem o fundador disser); o ***scanner*** (nome, versão fixada e licença registada em `../ci/licenses.yaml`; o formato do varrimento real confirma ou corrige os dois INDÍCIOS do gate 14, o `vulnerabilities[]` e o campo do `metadata.component`); e as **etiquetas** `dinheiro`, `seguranca` e `isolamento` criadas no repositório, por quem o fundador disser.
- [x] Em `push` para `main` e em `workflow_dispatch`, um *workflow* constrói cada imagem nossa e publica-a por *digest*, autenticado com o `${{ github.token }}` (`packages: write`). O gate 11 passa sobre ele com zero achados, e um ensaio negativo prova que o mesmo *workflow* com uma referência a `secrets` dá achado.
- [ ] Cada imagem é assinada com `cosign` *keyless* (`id-token: write`), com SBOM CycloneDX e varrimento por imagem. O `make ci-14 COSIGN_IDENTIDADE=<o workflow que assinou>` passa contra os artefactos reais, e falha com uma imagem assinada por outra identidade (teste negativo).
- [x] O `release.lock` gera-se dos *digests* construídos, sem os 15 serviços `build:` sem *digest* que o KAM-078 mediu contra o *compose* de produção.
- [ ] Um *job* no cluster lê o lock publicado, confere a assinatura antes de qualquer escrita e corre o `python -m release staging` com as travas e a reversão do KAM-078. As permissões do *job* são `Role`, nunca `ClusterRole`: no espaço `kamba-staging`, e fora dele só leituras estreitas por `resourceNames` (o `ConfigMap` `kube-system/kamba-ambiente` e as `EndpointSlice` do serviço `kubernetes` em `default`); os objectos do cluster que o `aplicar` escreve ficam com o operador. Nenhuma porta do nó se abre para fora. *(Letra emendada a 2026-12-10 por decisão do fundador, «A: roles estreitas».)* Ensaio negativo: uma imagem com assinatura de outra identidade não se implanta.
- [x] A guarda do *smoke* corre depois do deploy. **Enquanto não houver as listas de produção, aborta**, por decisão do fundador de 2026-12-09. O *pipeline* regista `abortado`, nunca `verde`, e não passa ao gate 16 (teste negativo).
- [ ] Migrações: cada migração declara-se `expand` ou `contract`, com `down` testado, ou `expand-only`, e o *workflow* recusa uma que não o diga. O *smoke* da imagem N-1 contra o *schema* N não é deste ticket: espera pelas listas de produção, como o critério anterior.
- [ ] Gate 16: o `make ci-16 PR=<n>` corre para cada PR da release. Fica medido se o `${{ github.token }}` com `pull-requests: read` lê as revisões, o que no KAM-078 ficou NÃO VERIFICADO.
- [ ] O *job* do cluster emite o alerta `reversao_falhou` (runbook §7) quando a reversão automática não fica pronta.
- [ ] **Proposta ao fundador, não ligada:** o *job* `gate-18-pipeline` do runbook §6.1, com a medição (`make ci-18` dá zero achados desde o ADR-L014). Acrescenta um contexto exigido ao *ruleset*, e liga-se só com a resposta dele.
- [ ] Nada muda em `prod`: nem deploy, nem o `environment` `prod` com revisores. Este fica como proposta.

### Detalhes Técnicos
- **Componentes:** `.github/workflows/` (o *workflow* de *release*, novo), `tools/release/` (sem duplicar as decisões dos gates 14, 16 e 18), `tools/k3s_staging/` (o `aplicar` que o `release staging` já chama) e um `CronJob` ou `Deployment` no espaço `kamba-staging` para o *job* que puxa.
- **As imagens passam a públicas.** Que um pacote publicado por *workflow* fique público por omissão é NÃO VERIFICADO; a visibilidade muda-se à parte (critério 1). São de um repositório público, e o gate 9 e a `inspeccao` do `compose_prod` provam que não levam segredos. Uma imagem pública que o *job* lê sem credencial dispensa qualquer segredo no cluster para o registo.
- Se faltar algum segredo no GitHub, **pára e diz ao fundador o que é preciso**: quem o cria é ele. A opção C existe para que não falte nenhum.
- O esqueleto do *workflow* está no runbook §6.3, passos 1 a 6. O passo 6 (`prod`) fica de fora.
- **No modelo de puxar o resultado não volta sozinho ao CI.** O deploy, a guarda e a reversão correm no cluster depois de o *workflow* acabar. O ticket diz por onde o desfecho (`implantado`, `revertido`, `abortado`) fica visível, e que o gate 16 corre no *workflow* de `prod`, que não existe. O alerta `reversao_falhou` segue as regras do KAM-080.

### Testes Requeridos
- Negativos:
  - o gate 11 com uma referência a `secrets`;
  - o gate 14 com assinatura de outra identidade;
  - o *job* do cluster a recusar uma imagem mal assinada;
  - o *pipeline* a não ficar `verde` com a guarda do *smoke* abortada.
- Um *merge* real em `main` que chega a `staging` sem intervenção, com a saída do *workflow* e do *job* do cluster. Mais uma release deliberadamente inválida, revertida pelo mesmo caminho.

### Definition of Done
- [ ] Todos os Critérios de Aceitação satisfeitos e demonstráveis.
- [ ] Nenhum segredo no GitHub, nos *logs* do CI nem no repositório; nenhum IP, domínio ou nome de nó no repositório.
- [ ] O runbook (§3.1, §6 e §7) diz o caminho automático e o manual que fica para a reversão que não chega.
- [ ] Revisão adversarial uma vez, com os achados resolvidos.

### Handoff para Claude Code
```text
És o executor do ticket KAM-328 da KAMBÁ (o gatilho merge -> staging por puxar, opção C do fundador).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-078 e KAM-328), docs/runbooks/deploy-e-reversao.md (§3.1, §5, §6, §7) e tools/release/.
Começa pelas três decisões prévias (registo, scanner, etiquetas); as etiquetas cria-as o fundador.
Objectivo: CI constrói, publica por digest com o github.token, assina keyless e varre; um job no cluster confere a assinatura e corre o release staging.
Regras: nenhum secrets.* em workflow (gate 11); nenhum segredo no GitHub sem o fundador; o smoke aborta sem as listas de produção e isso nunca é verde; nada em prod; o job do gate 18 é proposta.
Testes: os negativos do bloco e um merge real que chega a staging sem intervenção.
```

### Primeira volta (2026-12-09): as três decisões prévias

Escrita no ramo `feature/KAM-328-gatilho-por-puxar`, sobre a `main` em `ea306edc` e integrado com a `156894b4`.
As decisões do fundador chegaram pela coordenação a 2026-12-09, e citam-se tal
como ele as escolheu. **Nenhum *workflow* se escreveu nesta volta**, por duas
razões medidas abaixo: a visibilidade dos pacotes não se muda pela via que a
decisão nomeia, e o *scanner* espera pela escolha do fundador, que a pediu
**antes** de se fixar.

| Decisão | Resposta do fundador | O que se fez | Estado |
|---|---|---|---|
| O registo | Registo de contentores do GitHub (opção C, «puxar»). A visibilidade pública de cada pacote muda-a «A sessão, pelo gh», pacote a pacote, com registo neste bloco | Nada se mudou: **não há pacote nenhum** (o *workflow* que os publica não existe), e a via nomeada não existe. Ver «A visibilidade não se muda pelo `gh`» | **devolvida ao fundador**; respondida a 2026-12-10 (abaixo) |
| O *scanner* | «A sessão mede e propõe» | Trivy e Grype medidos contra uma imagem nossa, com as licenças lidas das fontes primárias e a saída CycloneDX conferida contra os dois INDÍCIOS do gate 14. Ver «A medição dos dois *scanners*» | **proposta ao fundador**; respondida a 2026-12-10 (abaixo) |
| As etiquetas | «A sessão, pelo gh» | Criadas a **2026-12-09, 22:06 UTC**, com `gh label create`: `dinheiro` (`B60205`), `seguranca` (`D93F0B`) e `isolamento` (`5319E7`), sem acento, que é a forma que o `ETIQUETAS_SENSIVEIS` do `aprovacao.py` compara. Medido depois com `gh label list`: as três existem | **feita** |
| O gate 5 | «Abrir ticket» | Aberto o **KAM-335** (EPIC-01, `../specs/tickets/KAM-335.md`), que diz o que o `make ci-5` correrá e o critério. A matriz `gates-reservados`, o `make ci-5`, o `ADR-L014` (versão 1.1), o `../docs/ci.md` e o `../.github/rulesets/README.md` passam a apontar para ele. **O gate não se ligou**: ligá-lo é decisão do fundador | **feita** |

#### As respostas do fundador (2026-12-10)

Chegaram pela coordenação, e citam-se tal como ele as escolheu:

| Pergunta | Resposta | O que muda |
|---|---|---|
| O *scanner* | «Trivy + Grype relatório (rec.)» | O **Trivy 0.77.0**, fixado pelo *digest*, decide o gate 14. O **Grype** corre como segundo varrimento, só para relatório, e não bloqueia: cobre o runtime do Node, que o Trivy não vê. **Ligar o gate 14 continua a ser decisão do fundador.** Se a regra que junta escalas e fornecedores (achado abaixo) pedir um critério novo ou *waivers*, isso vai-lhe como proposta com a medição, e o gate não se liga |
| A visibilidade dos pacotes | «A: mudas na web (rec.)» | O fundador muda-a na interface web, pacote a pacote, depois da primeira publicação. O passo está no runbook §6.3, e o credor é ele |
| O critério 5 | «A: roles estreitas (rec.)» | `Role` estreitas por `resourceNames` para as duas leituras fora do espaço; a letra do critério 5 foi emendada em conformidade |

#### A visibilidade não se muda pelo `gh`

Medido a 2026-12-09, por três vias:

- **A API REST de pacotes não tem rota para mudar a visibilidade.** A página
  `docs.github.com/en/rest/packages/packages` lista ler, apagar e restaurar
  pacotes e versões, e nenhuma rota que mude a visibilidade. A página
  «Configuring a package's access control and visibility» descreve a mudança só
  na interface web. **INDÍCIO** forte: uma rota que a documentação não lista
  pode existir, mas não se prova sem um pacote a que a aplicar.
- **Um pacote publicado por *workflow* nasce privado**, e um pacote de
  contentor **não herda a visibilidade do repositório**, só o acesso. A mesma
  página: o repositório ligado dá o acesso «(but not the visibility)»; e a do
  registo de contentores: «When you first publish a package, the default
  visibility is private». Isto responde ao NÃO VERIFICADO dos «Detalhes
  Técnicos»: **as imagens não ficam públicas sozinhas.**
- **O *token* do `gh` desta máquina não lê pacotes:** os âmbitos são `gist`,
  `read:org`, `repo` e `workflow`, e `gh api "/users/<dono>/packages?package_type=container"`
  responde `403`, «You need at least read:packages scope». Acrescentar o âmbito é
  o `gh auth refresh -s read:packages`, que abre o navegador e é do dono da conta.

Sem imagens públicas, o *job* do cluster não as puxa sem credencial, e uma
credencial no cluster é um segredo que a opção C queria dispensar. **As
saídas, e a escolha é do fundador:**

| Opção | O que é | Custo |
|---|---|---|
| A | O fundador muda a visibilidade na interface web, uma vez por pacote, depois da primeira publicação. São oito imagens: `agr`, `com`, `gwy`, `onboarding-web` e `worker-canal` (os 15 serviços `build:` do *compose* de produção saem de 5 `Dockerfile`), o `pay` (que só o *compose* de `staging` constrói), a `db` do `k3s_staging` e a `release` do *job* que puxa. A primeira volta contou seis, sem o `pay` nem a `release`; corrigido na segunda | oito cliques, uma vez; uma imagem nova pede outro. Segundo o resumo da mesma página, uma imagem pública não volta a privada (**NÃO VERIFICADO** à letra) |
| B | As imagens ficam privadas, e o *job* do cluster lê-as com um *token* clássico só com `read:packages`, num `Secret` do espaço `kamba-staging`, que o fundador cria | um segredo no cluster, com prazo e renovação; o GitHub continua sem segredo nenhum |

Recomendação: **A.** É a que a decisão de 2026-12-09 já queria (imagens
públicas), e nenhum segredo entra no cluster.

#### A medição dos dois *scanners*

A imagem medida é a `gwy` construída localmente (`kamba-validar-gwy`), com o
índice OCI `sha256:2d24cdfd…7fb7` e o manifesto `amd64` `sha256:cfde201c…eac7`.
Foi lida de duas formas:

- **do *daemon*** do Docker: o Grype às 2026-12-09T23:31Z, e o Trivy às
  2026-12-10T07:32Z;
- **de um registo local, pelo *digest***, que é a forma do *workflow*: os dois a
  partir das 2026-12-10T07:59Z. O *push* para esse registo devolveu o *digest*
  `2d24cdfd…7fb7`, o do índice, e é esse que vai para o lock.

Cada *scanner* correu na imagem oficial, fixada pelo *digest*:

- **Trivy 0.77.0** (`ghcr.io/aquasecurity/trivy@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36`),
  com `trivy image --format cyclonedx --scanners vuln`. Sem o `--scanners vuln`, o
  CycloneDX sai sem vulnerabilidades: é só o SBOM.
- **Grype 0.122.1** (`ghcr.io/anchore/grype@sha256:661583704a253c0448ed63998b5ea2cd9d5a76ee71eedc4aed439b8ce3e93a1c`),
  com `grype <origem> -o cyclonedx-json`.

Os documentos passaram pelas próprias funções do `../tools/release/imagem.py`
(`_cyclonedx`, `criticas` e `_nomeia_o_digest`), e não por uma leitura à parte:

| | Trivy 0.77.0 | Grype 0.122.1 |
|---|---|---|
| Licença, lida do `LICENSE` do repositório | Apache-2.0 | Apache-2.0 (a do Syft, que faria o SBOM, também) |
| CycloneDX | 1.7 | 1.7 |
| **INDÍCIO 1: `vulnerabilities[]` com `id` e `ratings[].severity`** | **CONFIRMADO**: 192 entradas, todas lidas pelo `criticas` sem `VarrimentoMalformado` | **CONFIRMADO**: 329 entradas, idem. 322 *ratings* não têm `severity`, mas têm `score`: são o EPSS da FIRST (de 0 a 1) e o KEV (1). Ver o achado sobre o gate 14, abaixo |
| **INDÍCIO 2: o `metadata.component` nomeia o *digest* do lock** | **CONFIRMADO nas duas leituras**: o `purl` e o `bom-ref` levam `pkg:oci/<nome>@sha256:<índice>`. O manifesto `amd64` não aparece, e não precisa: o lock leva o índice | **Do *daemon*, REFUTADO**: o `version` é `sha256:03f5ad17…`, que não é o índice, nem o manifesto, nem o *config* (`12ab0edf…`, lido do `docker save`). O gate recusaria com `artefacto-de-outra-imagem`. **Do registo:** **NÃO VERIFICADO**: a corrida pelo *digest* (`registry:<registo>/gwy@sha256:<índice>`) passou dos 60 minutos nesta máquina, com 3,6 GB de memória, e não acabou |
| O que cataloga | 341 componentes: 340 bibliotecas e o sistema operativo | 3053 componentes: as mesmas bibliotecas (dos *purls*, 323 em comum de 335 e 336, e parte da diferença é só a grafia da *epoch* Debian), **o binário do Node** (`pkg:generic/node@24.21.0`) e 2711 entradas de ficheiro |
| **O runtime do Node** | **não o vê**: o único «node» é o `@types/node` do npm | vê-o, com 23 vulnerabilidades, entre elas a única crítica que deu |
| SBOM | o mesmo binário, com o mesmo `metadata.component` | outro binário, o Syft (não medido) |
| Críticas pela regra do gate (`severity: critical` ou `score` ≥ 9,0) | **4**, nas duas leituras | **1**: a `CVE-2026-111497`, do Brotli embutido no Node, por CPE da NVD, com o *rating* «Listed in CISA KEV». Que o emparelhamento por CPE seja certo é NÃO VERIFICADO |
| Tempo | 212 s do *daemon*, depois de uma primeira tentativa falhada por falta de certificados de CA no contentor improvisado (não conta). Com a base em *cache*: 61 s do registo, e 3 s para o SBOM | 1351 s do *daemon*, com a base a descarregar por uma rede lenta. Do registo: mais de 60 min, sem acabar. Nenhum dos tempos é número do *runner* |
| Incidentes na cadeia de fornecimento | **Sim**: o GHSA-69fq-xp46-6x23 (CVE-2026-33634), de 2026-03-19 a 2026-03-23 (UTC). Abrangeu a 0.69.4 maliciosa, as imagens 0.69.5 e 0.69.6 no Docker Hub, 76 das 77 *tags* do `trivy-action` e as 7 do `setup-trivy`. A 0.77.0 está fora desse intervalo | não procurados: **NÃO VERIFICADO** |

**As críticas dos dois não se cruzam**: nenhuma CVE é crítica nos dois. As do
Trivy são de pacotes Debian, que o Grype também cataloga, mas com bases de
vulnerabilidades lidas com oito horas de distância. A do Grype está num
componente que o Trivy não vê. Um não serve de prova do outro.

**A escolha é do fundador, e cada um tem um defeito medido:**

| | A favor | Contra |
|---|---|---|
| **Trivy** | passa o gate 14 sem cola: nomeia o índice no `metadata.component`, do *daemon* e do registo; o SBOM e o varrimento saem do mesmo binário | **é cego ao runtime do Node**, que corre em todas as imagens Node nossas, e é aí que está a única crítica com KEV; e teve o incidente de Março |
| **Grype** | vê o runtime do Node | do *daemon*, não nomeia o *digest*; do registo, por medir (a corrida não acabou aqui); e o SBOM pede um segundo binário, o Syft |

**Proposta:** **o Trivy para o gate 14**, porque é o único dos dois cuja saída medida passa o formato do gate sem cola. **E o fundador decide também como se cobre o runtime do Node**, que o Trivy não vê. Há duas saídas: o Grype como segundo varrimento, só para o relatório (o gate lê o do Trivy); ou aceitar a lacuna, com a versão do Node fixada pela imagem base e revista à mão. Se o Grype, lido do registo, nomear o índice, passa a ser candidato único, e essa medição faz-se no *runner*.

Qualquer dos dois corre como contentor fixado pelo *digest* acima. O Trivy
**nunca** pelo `trivy-action` nem pelo `setup-trivy`, que foram o vector do
incidente de Março. A licença regista-se em `../ci/licenses.yaml` depois da
escolha.

**E um achado sobre o gate 14, que não se corrige aqui**, porque mudar a regra é
mudar o critério de um gate. A regra «`severity: critical` ou `score` ≥ 9,0 em
**qualquer** *rating*» junta fornecedores e escalas:

- **O `score` de qualquer escala.** A `CVE-2005-2541` (o `tar`) só é crítica pelo
  `score` 10 de um *rating* CVSSv2 da NVD, e a Debian dá-lhe `low`. No Grype, o
  EPSS (uma probabilidade de 0 a 1) também é lido como se fosse CVSS. Hoje é
  inócuo, porque nunca passa de 1.
- **A `severity` de qualquer fornecedor.** A `CVE-2025-69720` só é crítica pelas
  classificações `azure` e `cbl-mariner`. A NVD e a Red Hat dão-lhe `high` 7,8, e
  não há *rating* Debian. A `CVE-2019-1010022` tem `debian: low` e é crítica pelo
  CVSSv3 9,8 da NVD.

Sem o CVSSv2, a `gwy` continuaria com 3 críticas no Trivy, duas delas contra a
classificação da Debian ou vindas de outra distribuição. A primeira corrida do
*pipeline* fica vermelha até haver *waivers* do gate 14, imagens base mais novas,
ou uma regra que o fundador decida.

#### O que o desenho do *job* do cluster já mediu

O critério 5 pede as permissões **só no espaço `kamba-staging`, por `Role`**. O
`aplicar` que o `release staging` chama escreve e lê fora dele (lido em
`../tools/k3s_staging/gerar.py` e `aplicar.py`):

- escreve um `Namespace`, uma `ClusterRole` e uma `ClusterRoleBinding`
  (`gerar.py`), que são objectos do cluster e não do espaço;
- lê o `ConfigMap` `kube-system/kamba-ambiente`, a trava que prova que o cluster
  é o de `staging` (KAM-271);
- lê as `EndpointSlice` do serviço `kubernetes` no espaço `default`
  (`api_do_cluster`, chamada no `_aplicar`), para saber o endereço da API.

Um *job* com uma `Role` só em `kamba-staging` não faz nenhuma das cinco, e o
Kubernetes recusa a quem cria uma `ClusterRole` sem as permissões que ela dá.
**A leitura do critério diverge da letra, e a decisão é de quem o escreveu:**

- **Proposta:** o *job* aplica só os objectos do espaço; os do cluster ficam com
  o operador, pelo caminho manual do §3.1, e mudam raramente.
- **As duas leituras fora do espaço:** ou uma `Role` em `kube-system` que só dá
  `get` a esse `ConfigMap` pelo nome (`resourceNames`), e outra em `default` que só
  dá `list` às `EndpointSlice`; ou cópias no espaço `kamba-staging`, escritas pela
  instalação (a marca e o endereço da API). A primeira guarda a trava inteira e
  sai da letra «só no espaço»; a segunda fica na letra e passa a confiar numa
  marca que quem escreve no espaço também pode escrever. Dentro de um *pod*, o
  endereço da API também se lê do ambiente (`KUBERNETES_SERVICE_HOST`), o que
  dispensaria a segunda leitura (**NÃO VERIFICADO** contra o uso que o `aplicar`
  lhe dá).

### Segunda volta (2026-12-10): o *workflow* e o *job* que puxa

Pedida pela coordenação a 2026-12-10, no mesmo PR, com quatro limites:
- o *workflow* não entra como contexto exigido nem nos `needs` do agregador;
- nenhum critério de gate muda, nem o `../ci/thresholds.yaml`;
- só `staging`;
- o gate 14 fica desligado.

Nenhum dos quatro se tocou. **Nada se aplicou ao cluster**: o *job* instala-o o operador, e
cada reaplicação diz-se antes à coordenação.

| Peça | Ficheiros | O que faz |
|---|---|---|
| *Workflow* de *release* | `../.github/workflows/release.yaml` | Em `push` para `main` e `workflow_dispatch`: o `plano` lê o que se constrói do *compose* de produção e do comando das imagens; hoje são 7 `Dockerfile` e 15 serviços. As `imagens` constroem, publicam por *digest* com o `${{ github.token }}` e conferem o *digest* contra o registo. Assinam com `cosign` *keyless*, tiram o SBOM e o varrimento do Trivy, e o relatório do Grype, que não bloqueia. As `migracoes` vêm a seguir. O `lock-e-runner` faz o `release.lock`, o `release.json` e a imagem do *runner*, que assina, atesta e etiqueta `staging`. A `aprovacao-medida` é medição e não gate. Em `pull_request` que lhe mexa, só constrói |
| Imagem do *runner* | `../infra/release/Dockerfile`, `../infra/release/egress.yaml` | A `PYTHON_IMAGE` do `db/Dockerfile`, como `nobody`. Leva o `kubectl` v1.37.4, o `cosign` v3.1.6 e o `crane` v0.22.1, copiados de imagens oficiais fixadas por *digest* (medido a 2026-12-10), e a árvore do *commit* sem `docs/` nem `specs/` |
| O *job* que puxa | `../tools/release/puxar.py`, `../infra/k3s/release/puxar.yaml` | O §6.4 do runbook: atestação e assinaturas antes de qualquer escrita, a árvore extraída do *digest* atestado, o `release staging`, a guarda do *smoke*, o `ConfigMap` do desfecho e o alerta. Corre no espaço `kamba-release`, com `Role` só, sem `secrets` |
| Objectos do cluster com o operador | `../tools/k3s_staging/aplicar.py` | `--sem-objectos-do-cluster` salta o que não tem espaço. A `EndpointSlice` da API lê-se pelo nome `kubernetes` (**CONFIRMADO** no nó a 2026-12-10, k3s v1.37.2), para o `resourceNames` servir |
| Migrações | `../tools/release/migracoes.py`, `../db/migrations/README.md` | Cada revisão nova declara `fase` (`expand`, `contract` ou `expand-only`). As três fases exigem um `downgrade()` com corpo (a `expand-only` desde o **KAM-336**). «Nova» é a que o commit acrescenta face a uma base (`--base`, desde o **KAM-336**), e não a que passa de um número: a 0101, do KAM-248, fundiu antes da regra e fica como está. Corre no gate 8 desde o KAM-336 |
| Inventário do gate 11 | `../ci/supply-chain/imagens.yaml`, `../ci/supply-chain/licencas.yaml` | As cinco imagens novas, com `cosign: por_apurar`, e as licenças: Apache-2.0 nas cinco. CONFIRMADO para o crane, o kubectl e o Trivy; INDÍCIO para o cosign e o Grype, que a detecção do GitHub dá como NOASSERTION |

**Medido nesta árvore:**
- 235 testes do `release` (42 do `puxar`) e 125 do `k3s_staging`, verdes;
- `k3s_staging check` conforme; `release pipeline`: «0 gates saltados sem registo»; `release migracoes`: 0 achados;
- o gate 11 (`supply_chain check`), corrido no contentor do *runner*, que tem `cosign`, com 0 achados. O ensaio negativo, uma cópia do *workflow* com `secrets.X`, dá o achado `chave-estatica-no-ci`;
- a imagem do *runner* constrói, e dentro dela o `kubectl`, o `cosign`, o `crane` e o `import release, k3s_staging` correm;
- sete mutações à mão no `puxar` avermelham os testes: tirar a recusa das assinaturas, correr a guarda sem deploy, ignorar o código de saída do `verify-attestation`, a recusa da `corrida` antiga, a validação da `corrida`, a detecção de `em_curso` e a gravação dele. A revisão adversarial correu mais 18, e 17 morreram: a que sobreviveu era o código de saída, que agora tem teste.

**Por medir, só a primeira corrida o mede:**
- o *digest* do `--metadata-file` com o *driver* do *runner* (se divergir do registo, o *job* falha de propósito);
- o OIDC do `cosign` num passo `run:`;
- a forma do envelope do `cosign verify-attestation`;
- o `tokenFile` num *kubeconfig*;
- a rota do Alertmanager;
- a saída do *pod* ao registo e ao sigstore;
- o `canario` do gate 11, que passou dos 1500 s nesta máquina.

**Decisões *proposta*:**
- o `schedule` de cinco em cinco minutos e o `activeDeadlineSeconds` de 7200;
- o `endsAt` do alerta a 24 h;
- o *job* sai 1 depois de qualquer deploy, porque nada é verde sem o *smoke* e o gate 16;
- um *digest* já tentado não se repete sozinho.

**Uma inferência a levar ao fundador:** uma revisão `expand-only` sem `downgrade()`
provavelmente parte o gate 8, que desce até `base` (NÃO VERIFICADO). Mudar isso é mudar o
critério de um gate. Medi-la é um critério do **KAM-336**. **Medida e decidida no KAM-336:**
parte, sem `downgrade()` e só com `pass`. O fundador escolheu a 2026-12-10 «(i) downgrade
com corpo (rec.)»: a regra exige-o também à `expand-only`, e o critério do 8 não muda.

**A revisão adversarial da segunda volta** (uma, sobre `42c06d16..915b638e`) deu dez achados.
Nenhum limite foi violado, e nenhum caminho implanta uma imagem que o *workflow* de `main` não
tenha assinado. Corrigidos no código: a frescura da atestação (a `corrida` do *workflow*,
monotónica), o estado `em_curso` antes da primeira escrita, a `NetworkPolicy` do espaço
`kamba-release`, a concorrência entre `push` e `workflow_dispatch` e o teste do código de saída
do `verify-attestation`. Ficam como consequências do desenho, e ditas aqui:

- **A regra da `fase` e o *build* só se medem depois da fusão.** Em PR, o *workflow* só corre
  quando muda ele próprio ou `infra/release/`. Um PR com uma migração sem `fase`, ou com um
  `Dockerfile` que não constrói, funde verde e deixa o `release` vermelho em `main`: a etiqueta
  `staging` não se move e nada avisa. Já aconteceu na integração deste PR: a `0101` do KAM-248
  fundiu antes da regra. Passar a verificação para o CI de PR é mudar um gate. **O fundador
  decidiu a 2026-12-10:** «Ticket próprio (rec.)». É o **KAM-336** (EPIC-01), que mede a regra
  sobre as revisões que o PR acrescenta, sem número a dispensar as antigas, e a corre em PR sem
  bloquear; ligá-la continua a ser do fundador.
- **Quem pode criar *deployments* em `kamba-staging` pode usar a conta do resolvedor**, que tem
  uma `ClusterRole` de `list`/`watch` em `namespaces`, `services` e `endpointslices` (`gerar.py`).
  O Kubernetes não confere o uso de uma `ServiceAccount`, pelo que o `puxador` lê esses três
  recursos do cluster inteiro, por interposto *pod* (CONFIRMADO pela leitura do RBAC; não medido
  no cluster). Junta-se ao `pods/exec`, que já equivale a ler os Secrets do espaço.
- **Uma falha de um *digest* não se repete sozinha**, mesmo transitória (um `kubectl` que falha
  uma vez, um `RoleBinding` por aplicar no primeiro arranque). Repete-se com um *push* novo, ou
  apagando a chave `digest` do `ConfigMap` `kamba-release`.
- **Um objecto do cluster que o `gerar` mude não se detecta**: o *job* diz «saltado» e implanta
  com o anterior. Reaplica-o o operador, pelo §3.1 do runbook.
- Em `pull_request`, os *jobs* `imagens` e `lock-e-runner` pedem `packages: write` e
  `id-token: write`. Os passos que os usam estão guardados por `if`, e quem abre o PR controla o
  *workflow* de qualquer forma. Separá-los em *jobs* próprios fecha o resto.

### A primeira corrida em `main` (2026-12-10)

A corrida `48614437068` do `release.yaml`, no `push` do `51af54fb` (a fusão do #386). Medido, e
**CONFIRMADO**:

- **O *digest* do *metadata-file*.** O passo que o confere com o `crane digest` do registo passou
  nas 7 imagens: com o *driver* `docker` do *buildx*, o `containerimage.digest` é o que o registo
  serve.
- **O OIDC do `cosign`.** A assinatura *keyless* (chaves efémeras, certificado do Fulcio) fez-se
  nas 7 imagens e no *runner*, e a atestação do *runner* também. A etiqueta `staging` aponta para
  `release@sha256:d5bd19e3…`, com a `corrida` 6.
- **O envelope do `verify-attestation`.** O `cosign` v3.1.6 fixado do *runner*, sem credenciais,
  contra `release:staging`: rc 0 e uma linha DSSE. O `puxar.da_atestacao` lê-a: o *subject* é o
  *digest* da etiqueta, o *commit* é o `51af54fb`, a `corrida` 6 e há 7 imagens.
- **As assinaturas das 7 imagens.** O `cosign verify` com a identidade de `main` dá rc 0 nas 7,
  sem credenciais. Os pacotes já se lêem sem autenticação.
- **A regra da `fase`** passou em `main` depois da fusão.
- **O *lock*:** 25 serviços, 15 construídos, nenhum sem *digest*; `release lock verificar` conforme.

**Um defeito, corrigido no PR seguinte:** o *job* `aprovacao-medida`, que devia sair sempre 0,
saiu com 1. O GitHub corre o passo com `bash -e`, e o `set -uo pipefail` não o desliga, pelo que
a recusa do `release aprovacao` abortou o passo antes de escrever o resumo. Não bloqueou nada, e
a etiqueta moveu-se. A correcção (`codigo=0; (…) || codigo=$?`) leva um ensaio que corre o texto
real do passo sob `bash -e`, com o `gh` e o `python` falsos.

**O que falta medir** pede a instalação do *job* no cluster, que é do operador (§6.4 do runbook):
o `tokenFile`, a rota até ao Alertmanager e a primeira implantação real até à guarda do *smoke*.

### A instalação em `staging` (2026-12-10)

O fundador autorizou a instalação do `puxar.yaml` só em `staging`, com a imagem do *runner*
fixada por *digest* (`release@sha256:d5bd19e3…`, a `corrida` 6). Antes de aplicar, medido e
**CONFIRMADO**: os 8 pacotes servem o manifesto sem credenciais; o `cosign verify` do *runner*
pela identidade de `main` dá rc 0; o `apply --server-side --dry-run=server` valida o que fica
fora do espaço novo. Aplicado às 20:16 UTC e desinstalado com `kubectl delete -f` às 21:24 UTC.

**Medido no cluster, CONFIRMADO:**

- **O RBAC do `puxador`** (`kubectl auth can-i --as`): cria *deployments* e altera *configmaps* em
  `kamba-staging`, e não lista nem lê *secrets*; em `kube-system` lê o `kamba-ambiente` e não
  outro; em `default` lê a `EndpointSlice` `kubernetes`; em `kamba-release` não cria nem lista
  *pods*.
- **O `tokenFile`**: o *job* falou com a API e aplicou dezenas de objectos de `kamba-staging`.
- **A rota até ao Alertmanager**: um *pod* no espaço `kamba-release`, sob a `puxar-saidas`, chegou
  a `alertmanager.kamba-staging:9093/-/ready` pela `alertmanager-recebe-do-release` e recebeu
  `200 OK`. O envio de um alerta real não se mediu.
- **A saída ao registo e ao sigstore**: dentro do cluster, a atestação e as 7 assinaturas
  verificaram antes de qualquer escrita.

**A primeira puxada falhou antes dos serviços.** A corrida 7 (`4990d38f`) gravou
`staging: falhou_antes_dos_servicos` e `smoke: nao_correu`: o passo `bootstrap` esperou 60 min
pela imagem `db` e o `aplicar` saiu com 1. Nenhum *Deployment* mudou, e **a guarda do *smoke* não
chegou a correr**: o critério 6 continua por medir no cluster. Uma segunda corrida (a 13,
`5c0e5cc3`) reaplicou os `ConfigMap` e as `NetworkPolicy` e ficou presa no mesmo passo; a
desinstalação interrompeu-a.

**O pull do GHCR no nó:**

- CONFIRMADO: as puxadas pedidas pelo *kubelet* recebem `403 Forbidden` no pedido do *token*
  (`ghcr.io/token?scope=repository:…:pull`). O registo do k3s tem 384 linhas destas entre as
  20:17 e as 21:29 UTC, 352 da `db` e 32 do `release`.
- CONFIRMADO: do mesmo nó, o pedido anónimo ao *token* dá 200 em 13 de 13, seguidos e com o
  cabeçalho do containerd, e o `crictl pull` da imagem do *runner* e das duas `db` sai com 0. O nó
  só sai por IPv4. O 403 não depende, pois, da origem, da frequência nem do cabeçalho.
- CONFIRMADO: o `/root/.docker/config.json` do nó, de 2026-01-27, tem uma entrada `auths` para
  `ghcr.io`; nenhuma `ServiceAccount` de `kamba-staging` tem `imagePullSecrets`.
- INDÍCIO: o *kubelet* do k3s, que corre como root, lê esse ficheiro e envia a credencial, que o
  GHCR recusa; o `crictl` e o `curl` não a enviam. A saída não é pôr uma credencial: é tirar
  esta, ou dar-lhe acesso aos pacotes. Decide o fundador, porque o ficheiro é dele.
- NÃO VERIFICADO: o pedido do *token* com essa credencial, que não se usou.

**Um efeito das medições:** os `crictl pull` deixaram a imagem `db` no nó, e o `passo-1` da segunda
corrida arrancou e completou às 21:29 UTC, depois da desinstalação. É o `db/bootstrap.py`, idempotente:
repôs os atributos e as palavras-passe dos papéis a partir dos valores do ambiente.

**Outro implantador em `staging` (INDÍCIO):** durante a puxada, a imagem do `agr` mudou no registo
interno, de `6471c777…` para `890a3e6e…`, sem passar pelo *job*. Outra sessão ou o operador
implanta à mão ao mesmo tempo.

**O que ficou em `kamba-staging`:** os `ConfigMap` e as `NetworkPolicy` do `5c0e5cc3`, que o
fundador mandou deixar. Por ordem dele, apagaram-se às 21:36 UTC o `Job` `passo-1` e o `ConfigMap`
`kamba-release`, que guardava `staging: em_curso` e `smoke: nao_correu` da corrida 13 (`5c0e5cc3`):
com ele, uma reinstalação encontraria `em_curso` e alertaria.

### A reinstalação e a primeira implantação (2026-12-10)

**O 403 resolvido.** O fundador decidiu tirar a entrada do `ghcr.io`. Às 21:47 UTC ficou uma cópia
do `/root/.docker/config.json` do nó, com a data, ao lado do original, e saiu dele só essa entrada;
o resto do ficheiro ficou como estava. Medido, **CONFIRMADO**: um *pod* de teste num espaço
temporário, com a imagem do *runner* por *digest* e `imagePullPolicy: Always`, foi puxado pelo
*kubelet* em 571 ms («Successfully pulled»), e o registo do k3s deixou de ter 403. O espaço
temporário foi apagado a seguir. Com isto, o INDÍCIO da secção anterior fica **CONFIRMADO**: o 403
vinha da credencial que o *kubelet* lia desse ficheiro.

**Um efeito da primeira puxada, achado antes da reinstalação.** O `ConfigMap` `base-preparada`
tinha saído: o `aplicar` tira-a antes dos passos da base, e a puxada que falhou não a repôs (o
desfecho `falhou_antes_dos_servicos` do §6.4 do runbook prevê-o). Os `CronJob`
`encomendas-sem-referencia` e `prazo-do-dono` ficaram presos no arranque
(`configmap "base-preparada" not found`), e um *Deployment* que reiniciasse ficaria também. Os
serviços continuaram a ligar-se à base depois do *bootstrap*: todos prontos, sem reinícios, e
nenhum `password authentication failed` no Postgres nem nos serviços.

**A reinstalação.** O `puxar.yaml`, com o mesmo *runner* (`release@sha256:d5bd19e3…`), aplicado às
21:48 UTC. A primeira corrida (21:50 a 21:54 UTC), **CONFIRMADO**:

- a atestação da etiqueta `staging` (a `corrida` 16, `60f81ebe`) e as 7 assinaturas verificadas
  antes de qualquer escrita;
- os passos da base todos (`bootstrap`, `alembic`, `subscricoes`, `papel`, `chatwoot`, `bucket`),
  a marca `base-preparada` reposta, 28 serviços prontos e 4 *jobs* agendados;
- o desfecho gravado no `ConfigMap` `kamba-release`: `staging: implantado`, `smoke: abortado`. A
  guarda do *smoke* correu depois do deploy e deu `ABORTADO: numero alvo vazio ou incompleto`; o
  gate 16 não correu, e o *job* saiu com 1, como está desenhado;
- depois: os 29 *Deployments* prontos, 17 com as imagens do GHCR por *digest* (as nossas); 0 linhas
  de 403 no k3s e 0 de `password authentication failed` no Postgres; os dois `CronJob` que estavam
  presos completaram na corrida seguinte;
- a corrida seguinte do `puxar` (21:55 UTC) diz «já foi tentado: nada a fazer» e sai com 0.

Não medido: o envio de um alerta real ao Alertmanager (nenhuma reversão falhou) e a reversão
automática no cluster. O *job* fica instalado.

**Quem é credor do «numero alvo vazio ou incompleto».** Não é uma variável do cluster: o `puxar`
chama a guarda com `--numero ""` escrito no código, num atalho marcado (`shortcut:` em
`../tools/release/puxar.py`). A guarda (`../tools/release/smoke.py`) confere pela ordem, e a mensagem
é a da primeira que falha; preenchido o número, abortava na seguinte. Os credores, por essa ordem:

| O que falta | Credor | O passo do fundador |
|---|---|---|
| O número de teste da app Meta de `staging` e o seu `phone_number_id` | **KAM-102** (o nome do atalho e da linha do gate 15 no runbook §5) | Obter o número de teste da app de `staging` e pô-lo no cofre de `staging`. Nunca no repositório |
| As duas listas de produção (números e `phone_number_id`), sem as quais `numero-de-teste` aborta por decisão dele | **o fundador**, ao criar o projecto `prod` do cofre (como na linha do gate 15 da auditoria do KAM-078) | Criar o projecto `prod` do cofre com as listas. O *job* lê-as com um *token* só de leitura e por ficheiro |
| Passar o número e as listas ao *job*, e o envio do *smoke* | o atalho do `puxar` (**KAM-102**) e o gate 15 do **KAM-078** | Nenhum: é código, depois dos dois de cima |

Mesmo com a guarda a passar, o desfecho é `inconclusivo` e nunca `verde`, enquanto o *smoke* não
enviar. O critério 6 pede só que aborte, e aborta.

### Verificação dos Critérios de Aceitação

Quinze caixas (11 critérios e 4 linhas de DoD). **Três marcadas** (os critérios 2 e 4, medidos
na primeira corrida em `main`, e o 6, medido na primeira implantação); as outras ficam
com o estado e o credor. A proposta do gate 18 (critério 10) está medida,
mas não à letra (ver a linha dela). Medido a 2026-12-09 e 2026-12-10 no
ramo `feature/KAM-328-gatilho-por-puxar`, sobre a `main` em `ea306edc` e integrado com a `156894b4`.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | As três decisões prévias | **parcial** | As etiquetas existem (`gh label list`, 2026-12-09). O registo é o do GitHub, mas a visibilidade não se muda pelo `gh` (secção acima). O *scanner* está medido e proposto, e a licença só se regista em `../ci/licenses.yaml` depois da escolha | este ticket; o fundador respondeu a 2026-12-10 (o *scanner* e a forma da visibilidade). Falta a licença em `../ci/licenses.yaml` e a visibilidade mudada por ele depois da primeira publicação |
| 2 | *Workflow* que constrói e publica por *digest* com o `github.token` | **satisfeito** | Escrito (`release.yaml`). O gate 11 dá 0 achados sobre ele, e o ensaio negativo com `secrets.X` dá achado. Medido na primeira corrida em `main` (`48614437068`, sobre `51af54fb`): as 7 imagens publicadas com o `github.token`, e o *digest* do *metadata-file* confere com o que o registo serve em todas | — |
| 3 | `cosign` *keyless*, SBOM e varrimento por imagem; `make ci-14` contra os artefactos reais | **parcial** | Escrito: assinatura, SBOM e varrimento do Trivy por imagem, o Grype para relatório, e os artefactos na disposição do `imagem.py`. O gate 14 está desligado e **não corre** no *workflow*. O `make ci-14` contra os artefactos reais mede-se à mão depois da primeira corrida, e espera-se vermelho (as 4 críticas da medição) | este ticket; ligar o gate 14, o fundador |
| 4 | O `release.lock` dos *digests* construídos | **satisfeito** | O `lock-e-runner` gera-o dos 15 serviços `build:`, com o `release lock gerar`. O lock da corrida `48614437068`, descarregado: 25 serviços, 15 construídos e 10 de terceiros, nenhum sem *digest*, e o `release lock verificar` dá «conforme» | — |
| 5 | O *job* no cluster, com `Role` e não `ClusterRole` | **parcial** | Escrito (`puxar.py`, `puxar.yaml`), só com `Role`. Fora do espaço, só as duas leituras por `resourceNames`. A recusa por outra identidade está testada sem rede, e não escreve nada. Instalado a 2026-12-10, desinstalado pelo 403 e reinstalado: o RBAC medido no cluster confere, e a primeira implantação verificou as assinaturas antes de escrever (secções «A instalação em `staging`» e «A reinstalação»). Por medir no cluster: a reversão e o ensaio negativo com outra identidade | este ticket |
| 6 | A guarda do *smoke* aborta e nunca dá `verde` | **satisfeito** | O `puxar` chama-a depois de um `implantado`. Sem as listas de produção dá `abortado`, e uma guarda que passasse daria `inconclusivo`. Não há chamada ao gate 16, e o teste negativo prova que depois da guarda só se grava o desfecho. Medido no cluster a 2026-12-10, na primeira implantação (`corrida` 16): `ABORTADO: numero alvo vazio ou incompleto`, o `ConfigMap` grava `smoke: abortado`, e o gate 16 não corre | — |
| 7 | Migrações `expand`/`contract` | **parcial** | `release migracoes` no *workflow*, antes do lock. 11 testes; a árvore real dá 0 achados. Desde o **KAM-336**, a regra mede as revisões que o commit acrescenta face a uma base, e as que fundiram antes dela ficam como estão. O N-1 contra o *schema* N não é deste ticket | este ticket, depois da fusão; a regra no CI de PR e a inferência do gate 8, o **KAM-336** |
| 8 | `make ci-16 PR=<n>` por PR da release, e se o `github.token` lê as revisões | **parcial** | O job `aprovacao-medida` corre o `release aprovacao` e o `gh pr view --json reviews` por PR do *commit*, e escreve no resumo se o token leu. É medição: não bloqueia. Na primeira corrida em `main`, o `release aprovacao` do #386 deu «0 de 1 aprovações (ninguém)», e o passo abortou antes do resumo: o GitHub corre-o com `bash -e`. Corrigido com `\|\| codigo=$?`, e o `test_aprovacao_medida.py` corre o texto real do passo sob `bash -e` com uma recusa: sai 0 e escreve a linha, e a forma antiga aborta. O «0» não distingue um *token* que não lê de um PR sem revisões | a próxima corrida em `main` depois da correcção |
| 9 | O alerta `reversao_falhou` | **parcial** | O `puxar` envia-o ao Alertmanager de `staging` (P1, com o *digest*, o *commit* e o runbook). Uma `NetworkPolicy` só deixa entrar o espaço `kamba-release`, na 9093. Testado sem rede. Se o envio falha, o *job* sai com 2. A rota está medida no cluster (200 do Alertmanager a partir de `kamba-release`); um alerta real não | este ticket, depois da reinstalação |
| 10 | Proposta do *job* `gate-18-pipeline`, não ligada | **parcial** | A medição está feita nesta árvore: `release pipeline` → «0 gates saltados sem registo», rc=0. O texto do *job* no runbook §6.1 vem do KAM-078, e a mudança ao agregador (`needs` e `esperados`) está lá em prosa, não em texto exacto. A proposta segue para a coordenação com este PR. Marca-se quando houver o texto exacto do agregador e a resposta do fundador registada. Não se ligou | este ticket; a resposta: o fundador |
| 11 | Nada muda em `prod` | **parcial** | Esta volta não toca em `prod`: o diff não tem *deploy*, `environment` nem revisores. O critério só se fecha com o ticket inteiro | este ticket |

O DoD fica por marcar: «todos os critérios» espera pelos dez de cima; «nenhum
segredo nem endereço» foi medido só sobre o diff desta volta (o `scan_secrets`
abaixo); o runbook (§6.3) diz o estado das decisões, mas não ainda o caminho
automático; e a revisão adversarial desta volta está na descrição do PR. O
credor das quatro é este ticket.

---

## KAM-342 — O `cloud-init` do *host* e o *runbook* de exportação pedem ao Doppler a configuração pelo *slug* (`stg`, `prd`)

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | fix |
| Prioridade | P1 |
| Estimativa | S |
| Dependências | KAM-075 |
| Bloqueia | KAM-344 |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../infra/modules/host-base/main.tf`, `../infra/modules/host-base/cloud-init.yaml.tftpl`, `../ops/runbooks/secrets-export.md`, `../docs/dividas-documentais.md` (163) |

### Contexto

Achado da revisão adversarial do KAM-340 (PR #406). O fundador confirmou a 2026-12-11 que as configurações dos projectos Doppler do
ambiente se chamam «stg e prd», os *slugs* por omissão do Doppler. O `cloud-init` do `host-base` lia a chave do WireGuard e
a credencial do *break-glass* com `--config '${ambiente}'`, isto é `staging` ou `prod`, configurações que não existem: assim que
a CLI do cofre estiver no *host* (KAM-010), o WireGuard não subiria e o *break-glass* ficaria fechado. O *runbook* de exportação pedia `--config staging`.
**O projecto fica fora deste ticket, por decisão do fundador a 2026-12-11** («B, ticket próprio»): há um só projecto `kamba`, e passar-lhe
o `--project` muda o critério do `env-lint` e a guarda do *smoke*, que hoje separam os ambientes pelo projecto. O credor é o ticket seguinte.

### Objectivo

Um *host* novo lê os dois segredos da configuração certa, e o *runbook* exporta a configuração que existe.

### Critérios de Aceitação

- [x] **O `host-base` traduz o ambiente no *slug*:** o `local.configuracao_do_cofre` (`dev`, `stg`, `prd`), a mesma tabela do `CONFIGURACAO_DO_DOPPLER`, passa ao modelo, e os dois `doppler secrets get` pedem-no. Um ambiente fora da tabela falha no `plan`. Nada mais muda no que corre no *host*.
- [x] **O *runbook* de exportação pede `--config stg`**, e o ficheiro cifrado leva o mesmo *slug*, que o passo 1 do restauro confere.
- [x] **Ensaio que morde:** `test_o_cofre_e_lido_pelo_slug_da_configuracao` lê a tabela do `main.tf` e os dois pedidos do modelo; falha com um pedido de volta a `${ambiente}` e com a tabela de volta ao nome do ambiente, e nenhuma outra linha com `doppler` leva `${ambiente}`.
- [ ] **Num *host* novo, o WireGuard sobe e o *break-glass* lê a credencial**, medido na próxima criação de um *host*.

### Definition of Done

- [x] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum segredo, endereço ou dado pessoal em ficheiro versionado.

### Handoff para Claude Code

```text
És o executor do ticket KAM-342 da KAMBÁ (o slug da configuração do Doppler no cloud-init).
Lê specs/EPIC-08_Topologia_Operacao.md (bloco KAM-342), infra/modules/host-base/main.tf e cloud-init.yaml.tftpl,
e ops/runbooks/secrets-export.md.
Objectivo: o cloud-init e o runbook pedem a configuração stg ou prd.
Regras: só o nome da configuração muda no que corre no host; o projecto fica como está (dívida 163).
Testes: db/tests/test_breakglass.py (TestOModuloDoHost).
```

### Verificação dos Critérios de Aceitação

Medido na árvore do ramo `fix/KAM-342-slug-do-doppler-no-cloud-init`, sobre a `main` em `de0ab465`.

| Critério | Estado | Evidência |
|---|---|---|
| 1 — o `host-base` traduz o ambiente no *slug* | **satisfeito** | `../infra/modules/host-base/main.tf` (`local.configuracao_do_cofre`) e `../infra/modules/host-base/cloud-init.yaml.tftpl` (os dois `--config '${configuracao_do_cofre}'`). Renderizado com OpenTofu 1.10.6 em contentor, para `staging` e `prod`, contra o da `main`: só mudam as duas linhas `--config` (`staging` → `stg`, `prod` → `prd`) e três linhas de comentário YAML |
| 2 — o *runbook* pede `--config stg` | **satisfeito** | `../ops/runbooks/secrets-export.md` §5 e §6 |
| 3 — ensaio que morde | **satisfeito** | `python -m unittest tests.test_breakglass.TestOModuloDoHost` em `db/`: 5 OK. Com o pedido do WireGuard de volta a `${ambiente}`: 1 falha; com `staging = "staging"` na tabela: 1 falha |
| 4 — num *host* novo, o WireGuard sobe | **por medir** | Na próxima criação de um *host*, depois de a CLI do cofre lá estar (KAM-010) e de o `--project` passar a `kamba`, o que o KAM-344 fez (dívida 163, paga); credor: o fundador, que cria os *hosts* | O KAM-574 deixa-o no último critério dele, no servidor de produção

| DoD | Estado | Evidência |
|---|---|---|
| Critérios com o comando e a saída | **satisfeito** | A tabela acima |
| Nenhum segredo, endereço ou dado pessoal | **satisfeito** | O diff só tem nomes de configuração e referências |

---

## KAM-344 — O projecto Doppler passa a `kamba`, e os ambientes separam-se pelo par (projecto, configuração)

| Campo | Valor |
|---|---|
| Epic | EPIC-08 — Topologia e Operação |
| Fase | 1 |
| Tipo | fix |
| Prioridade | P1 |
| Estimativa | S |
| Dependências | KAM-075, KAM-342 |
| Bloqueia | — |
| Responsável sugerido | Plataforma/SRE |
| Documentos de referência | `../infra/envs/*/env.yaml`, `../infra/ENVIRONMENTS.md`, `../tools/env_lint/`, `../tools/release/smoke.py`, `../specs/02_Dicionario_de_Dados_Canonico.md` §3 (infraestrutura), `../docs/dividas-documentais.md` (163) |

### Contexto

O fundador decidiu a 2026-12-11 que há **um só** projecto Doppler para os segredos do ambiente, `kamba`, com uma configuração por
ambiente («kamba (stg, prd)»), e que a mudança ia num ticket próprio («B, ticket próprio»). O KAM-342 passou o `--config` ao *slug*;
o `--project` ficou com os nomes dos ambientes (`staging`, `prod`), projectos que não existem. Passá-lo a `kamba` não era só mudar o
`env.yaml`: o gate 2 (`env_lint`) e a guarda do *smoke* (gate 15) separavam os ambientes **pelo projecto**, e medido na `main`
(`a9b4dea6`) o `env_lint` dava cinco achados com `kamba` nos dois ambientes (`matriz-divergente` ×2, `projecto-repetido`,
`chave-partilhada-entre-ambientes` ×2), e a guarda abortava sempre em `staging` por o projecto ser o de `prod`.

### Objectivo

Os *hosts* pedem os segredos ao projecto `kamba`, e o que separa `staging` de `prod` — no gate 2 e na guarda do *smoke* — é o par
(projecto, configuração).

### Critérios de Aceitação

- [x] **O `env.yaml` declara o par:** `segredos.projecto: kamba` em `staging` e `prod`, e `segredos.configuracao` (`dev`, `stg`, `prd`); a matriz do `infra/ENVIRONMENTS.md` diz o mesmo (§2 e §7).
- [x] **O gate 2 separa pelo par:** `par-repetido` em vez de `projecto-repetido`, `configuracao-divergente-do-modulo` contra a tabela do `host-base`, `ambiente-do-modulo-divergente` contra o argumento `ambiente` que cada raiz passa aos módulos, a chave de cada ambiente calculada com a configuração; o canário muta a configuração do `env.yaml`, a tabela do módulo e o argumento.
- [x] **A guarda do *smoke* separa pelo par:** `--configuracao` obrigatório; o par de `prod` aborta, uma configuração vazia aborta, e o par tem de ser o que o ambiente declara. O Job do cluster passa o par do `env.yaml` da árvore da *release*, e o alvo `smoke-guarda` do `Makefile` leva `SMOKE_CONFIGURACAO` (decisão do fundador de 2026-12-13, «Aceito 1 e 2 (rec.)»).
- [x] **No que corre nos servidores só muda o `--project`:** renderização do `host-base` com OpenTofu, para `staging` e `prod`, contra a `main`.
- [x] **Canon:** emenda 1.178 do dicionário (*proposta*), doc 09 §6 (1.11), releitura do critério 5 do KAM-075 e a dívida 163 paga.

### Definition of Done

- [x] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] O `env_lint` medido antes e depois, na mesma árvore.
- [x] Nenhum segredo, endereço ou dado pessoal em ficheiro versionado.

### Handoff para Claude Code

```text
És o executor do ticket KAM-344 da KAMBÁ (o projecto Doppler kamba, e o par projecto/configuração).
Lê specs/EPIC-08_Topologia_Operacao.md (blocos KAM-075, KAM-342 e KAM-344), infra/envs/*/env.yaml, infra/ENVIRONMENTS.md,
tools/env_lint/ e tools/release/smoke.py.
Objectivo: o --project passa a kamba, e o env_lint e a guarda do smoke separam os ambientes pelo par (projecto, configuração).
Regras: no que corre nos servidores só muda o --project; mexer no gate leva a medição antes e depois.
Testes: tools/env_lint/tests, o canário do env_lint, tools/release/tests (smoke, cli, puxar).
```

### Verificação dos Critérios de Aceitação

Medido na árvore do ramo `feature/KAM-344-projecto-kamba-no-cofre`, sobre a `main` em `a9b4dea6`.

| Critério | Estado | Evidência |
|---|---|---|
| 1 — o `env.yaml` declara o par | **satisfeito** | `../infra/envs/{dev,staging,prod}/env.yaml` e `../infra/ENVIRONMENTS.md` (1.6). `python -m env_lint --root .. lint` → **0 achados**, «3 ambientes, **13** linhas de matriz» (eram 12: entra a `segredos.configuracao`) |
| 2 — o gate 2 separa pelo par | **satisfeito** | **Antes**, na `main`: `lint` → 0 achados, 12 linhas; `canario` → 25 de 25 casos, 23 achados distintos; 94 testes OK. E com `kamba` nos dois `env.yaml` da `main`: **5 achados**, exit 1. **Depois**: `lint` → 0 achados; `canario` → **27 de 27** casos, **25** achados distintos, 11 de 11 regras; `unittest discover -s env_lint/tests` → **104 OK**. O `ambiente-do-modulo-divergente` e a leitura da tabela sem comentários vêm da revisão adversarial: com um só projecto, um `ambiente = "prod"` em `infra/envs/staging/main.tf` dava ao *host* de staging as chaves de produção com **0 achados**, medido antes da correcção |
| 3 — a guarda do *smoke* separa pelo par | **satisfeito** | `unittest release.tests.test_smoke release.tests.test_cli release.tests.test_puxar` → antes 89 OK, depois **92 OK**; casos novos: a configuração `prd` (em três grafias) aborta, a vazia aborta, a de outro ambiente aborta, e o Job passa `kamba`/`stg`. **Medido na CLI, alvo `staging` com as chaves de produção** (`smoke-guarda --ambiente staging --numero +999000000001 …`): **antes**, na `main` (`a9b4dea6`), `--projecto prod` → `ABORTADO: … 'prod', o de producao` e `--projecto kamba --configuracao prd` → erro do argparse (o par não existia); **depois**, `--projecto kamba --configuracao prd` → `ABORTADO: o projecto e a configuracao de segredos sao 'kamba' e 'prd', os de producao`, exit 1, também com `PRD ` em maiúsculas e espaço; sem `--configuracao` → exit 2; `--configuracao stg` → `ABORTADO` pela falta das listas de produção, que é o comportamento desenhado. A linha do alvo do `Makefile`, corrida com `SMOKE_CONFIGURACAO=prd`, dá o mesmo `ABORTADO`. O `Makefile` e o `puxar.py` mudaram por decisão do fundador de 2026-12-13, «Aceito 1 e 2 (rec.)» |
| 4 — nos servidores só muda o `--project` | **satisfeito** | `cloud_init` do `host-base` renderizado com OpenTofu 1.10.6 em contentor, para `staging` e `prod`, na `main` e no ramo: mudam as duas `referencia=` (`staging/…` e `prod/…` → `kamba/…`, de onde sai o `--project`) e linhas de comentário YAML; os dois `--config` já estavam em `stg`/`prd` (KAM-342) |
| 5 — canon | **satisfeito** | Dicionário 1.178 (*proposta*); `../docs/tecnica/09_Topologia_Operacao_Escala.md` 1.11; releitura no critério 5 do KAM-075; dívida 163 riscada (`../docs/dividas-documentais.md` 1.132) |

| DoD | Estado | Evidência |
|---|---|---|
| Critérios com o comando e a saída | **satisfeito** | A tabela acima |
| O `env_lint` antes e depois | **satisfeito** | Critério 2 |
| Nenhum segredo, endereço ou dado pessoal | **satisfeito** | O diff só tem nomes de projecto, de configuração e referências |

---

## Riscos do Epic e itens NÃO VERIFICADOS

| Risco / item | Estado | Decisão | Tratamento no epic |
|---|---|---|---|
| Cotações de Raxio, Paratus, Angola Cables e Cloud Nacional; serviços geridos em Luanda; custo ×1–2 de JNB como hipótese | NÃO VERIFICADO | D1 | KAM-105 obtém cotações; KAM-075 e KAM-077 são portáteis; custo de infra §14 é ESTIMATIVA até cotação |
| Latência real Luanda ↔ JNB / UE / Meta | INDÍCIO (biblioteca) / NÃO VERIFICADO | D1 | KAM-077 mede RTT em 24 h |
| Localização do `repo1` na jurisdição autorizada; backups cifrados fora de Angola com chave em Angola | Aguarda parecer (N2) | D1, D9 | KAM-079 só envia dados reais após `apd_ref`; destino no inventário (KAM-069) |
| CDN/WAF como subprocessador com acesso a conteúdo (N1) | Aguarda parecer | D12 | KAM-077: caminho de webhooks directo à origem por omissão |
| Valkey com BullMQ e Chatwoot; licença actual do Redis | NÃO VERIFICADO | D12 | KAM-076: teste em *staging*; ADR-P09 só se passar |
| SeaweedFS: *multipart*, URLs assinadas, *object lock* | NÃO VERIFICADO | D6 (fechada por SeaweedFS, 2026-12-05) | KAM-076 ensaia se D6 = SeaweedFS; senão S3 gerido |
| gRPC do S3 do SeaweedFS (18333) sem credencial: um `PutIdentity` de qualquer membro de `data` reabre o S3 ao anónimo, e a 4.48 não tem *flag* que a feche | **Fechado** (2026-12-05) | D6 (fechada por SeaweedFS) | KAM-249 mediu-o (`../docs/evidencia/KAM-249.md` §3.4); o KAM-257 fechou-o por mTLS do gRPC, medido pelos dois *compose* (`../docs/evidencia/KAM-257.md` §5), com a regra `r_grpc_do_armazenamento_com_mtls` |
| Garantias de entrega do BullMQ e limite de ~10k jobs/min | NÃO VERIFICADO | ADR-009 | KAM-084 mede; handlers idempotentes em qualquer caso |
| Memória por serviço (18,6 GB), custo de infra ($450–680), custo por PME ($49–80 no Piloto) | ESTIMATIVA | — | KAM-084 e KAM-081 medem; KAM-085 valida o RTO |
| *Swap* do *host* de produção: se tem, quanto, a política (`vm.swappiness`) e se o *kernel* honra o limite de *swap* por contentor | NÃO VERIFICADO | D1 | KAM-242: o *compose* de `prod` fixa `memswap_limit` igual ao `mem_limit`, pelo que o *swap* do *host* deixa de contar para o tecto se o *kernel* o honrar; mede-se no *host* (`../docs/evidencia/KAM-242.md` §4) |
| Timeout e *retry* exactos do webhook Meta; comportamento de desactivação após falhas | NÃO VERIFICADO | D5 | KAM-078 e KAM-084 testam o ack < 500 ms; pergunta em KAM-101 |
| Quem paga os custos em USD (Meta, cloud, LLM) | Não decidido | D9 | KAM-081 parametriza `meta_payer`; decisão em KAM-104/KAM-105 |
| Preços de LLM e tokenizador (+30%); Gemini Flash dobra a 2027-01-01 | INDÍCIO-forte | ADR-005 | KAM-081 usa tabela de preços versionada com data |
| Equipa pequena em *on-call* (3–4 pessoas); noites sem cobertura | Risco operacional | — | KAM-082: sonda externa, degradação automática, escalamento de 15 min |
| Segredos num SaaS (Doppler) em desastre | Risco | — | KAM-085 cenário C; cópia local cifrada semanal |
| Repositório de backup sem *object lock* (resistência a *ransomware*) | NÃO VERIFICADO | D6 (fechada por SeaweedFS, 2026-12-05) | KAM-079: alternativa *pull*; registo do que for possível |
| Câmbio USD/AOA (913; spread ~7%; choque +35%) | INDÍCIO | — | KAM-081: modo de sensibilidade |

---

## Tabela de aprovação

| Papel | Nome | Assinatura | Data |
|---|---|---|---|
| Arquitecto de Plataforma |  |  |  |
| Responsável de Segurança |  |  |  |
| Responsável de Produto |  |  |  |

---

## Controlo de versões

| Versão | Data | Descrição | Autor |
|---|---|---|---|
| 1.0 | Outubro 2026 | Emissão inicial: KAM-075 a KAM-085 (topologia, alojamento, CI/CD, backups, observabilidade, SLOs, runbooks, carga e DR). | Equipa KAMBÁ |
| 1.1 | Outubro 2026 | KAM-129: as 13 referências aos anexos E1–E4 passam a `../docs/tecnica/evidencia/…`; antes não resolviam de posição nenhuma. A referência ao relatório `Carga_Dimensionamento.md` (saída do KAM-084) **já estava correcta** e não foi tocada. Sem alteração de conteúdo técnico. | Equipa KAMBÁ |
| 1.2 | Outubro 2026 | KAM-145: os **21** caminhos dentro dos blocos de *handoff* passam a ser relativos à raiz do repositório, que é onde o executor corre; lidos de lá, antes apontavam para **fora** da árvore. A regra ficou declarada em `specs/01_Engineering_Standards_e_Handoff.md` §5, e o gate `lint_handoff` passa a recusá-los. Fora dos blocos de *handoff* nada muda. Sem alteração de conteúdo técnico. | Equipa KAMBÁ |
| 1.3 | Novembro 2026 | **KAM-075 entregue**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **13 caixas, 7 marcadas e 6 vazias**, e as seis com a razão escrita. Quatro das seis dependem da **D1**, que está `em branco` e é acto do fundador — sem conta e sem fornecedor não há `apply`, não há cronómetro e não há cotação, pelo que **os 30 minutos de um *host* novo não foram medidos** (zero execuções) e o custo mensal a partir de cotação real não existe (nenhuma pedida). O que fica entregue e medido: a estrutura `infra/{modules,envs/*}`, a matriz do doc 09 §6 em forma comparada por máquina no gate 2 (`tools/env_lint`, 0 achados, canário com 25 de 25 mutações a morder, a exercitar as 11 regras), o mapeamento ambiente → projecto de segredos com o negativo que o faz falhar, a recusa de `kamba_data_class=real` sem referência de D1 e sem `apd_ref`, a recusa de restauro de `prod` noutro ambiente, e a costura `infra/modules/provider-pendente/` que **falha fechado** — um `tofu plan` pára nela com zero recursos planeados. A ferramenta fica no ADR-L007 (OpenTofu mais cloud-init; Terraform e Ansible excluídos pela política de licenças do próprio repositório). Quatro perguntas devolvidas ao fundador no fim da secção, entre elas a divergência entre as «7 linhas» do critério 1 e as **oito** do doc 09 §6, registada em vez de corrigida. **A revisão adversarial reprovou o ramo** e as suas duas razões estão corrigidas: um gate 4 vermelho deste diff (o cabeçalho do `../specs/02` em 1.52 com a emenda 1.53) e a caixa do critério 5, que era evitável escrevendo a referência num `terraform.tfvars` em vez de num `.tf`. Os quatro furos que ela mediu eram todos da camada de **recolha** e não das regras — o filtro de extensões, o filtro `.tf`, as 12 chaves comparadas e a lista fixa de três ambientes —, e as quatro mutações são hoje casos de canário. Mais dois defeitos do cloud-init que nenhuma máquina podia apanhar: o `mkfs` podia formatar o disco de arranque, e o `sudo` do `admin` era inutilizável com a palavra-passe bloqueada (reproduzido). Nenhum *host* esteve em risco, porque nunca houve *host*. | Equipa KAMBÁ |
| 1.4 | Novembro 2026 | **KAM-076 entregue**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **13 caixas, 4 marcadas e 9 vazias ou parciais**, cada uma com a razão. Entregue e medido: o Compose de produção e o de *staging* do conjunto reduzido, **com as mesmas imagens**, em quatro redes isoladas; o conjunto declarado em `infra/compose/conjunto-reduzido.yaml` com os três estados (`presente`, `pendente` com ticket, `proibido` com ADR), que é o outro sentido do «exactamente» do critério 1; o novo `tools/compose_prod` no gate 2 (**0 achados**, canário com **45 de 45** mutações a morder e **13 de 13** regras, 36 testes próprios) e o guião dos dez destinos no gate 6 — **10 destinos, 4 permitidos e 6 recusados, todos com o veredicto esperado e cada recusa registada** no `access_log`, que é a metade do critério 3 que se esquece. As quatro redes mediram-se: numa rede `internal: true` **não para só o tráfego, para o DNS**, e uma rede declarada e sem membros **não é criada** — foi por isso que o `ops` nasceu com o Prometheus dentro. A soma dos limites fecha **exacta** nos ≈ 23,5 GB do bloco (24 064 MiB, 92% do tecto de 80% de 32 GiB), com teste que prende os dois números. Consumo em repouso **medido**: 637 MiB com sete contentores `healthy`. O intervalo de Node do Medusa sai de **NÃO VERIFICADO** para **CONFIRMADO** por leitura do `engines` (Medusa 2.21.2 aceita `^20.19.0 || >=22.12.0`, logo **Node 24 serve**). As quatro imagens novas foram reconfirmadas, três **por execução**, e as licenças lidas e não herdadas — o Envoy entrou no lugar do Squid **por licença** (GPL-2.0 é negada) e o Grafana e o Loki ficam de fora pela mesma razão (AGPL-3.0), o que devolve ao KAM-080 uma decisão de licença que ninguém tinha visto. **O que não se cumpre, e porquê:** o critério 2 para os cinco serviços nossos, porque o `release.lock` é do **KAM-078**, que depende deste ticket; o critério 3 para o FQDN do facilitador e o de STT, porque **nenhum serviço os declara** e um destino aprovado sem dono é o contrário de negar por omissão; o critério 7 por inteiro, porque a **D6** está aberta; e o critério 6 porque o ensaio da Valkey ficou **incompleto** (BullMQ CONFIRMADO, Sidekiq INDÍCIO, Medusa **não aplicável** — usa módulos em memória), pelo que a **D12 continua aberta** e a ADR-P09 continua proposta (ADR-L009). **Dois defeitos que só apareceram a correr a pilha** e que nenhum `docker compose config` apanha: o Caddy não **executava** com `cap_drop: ALL` (capacidade de ficheiro no binário, não a porta) e o LiteLLM recusava arrancar com os nomes de variável que eu copiei do compose do KAM-030, que o config gerado já não procura — os dois corrigidos, remedidos, e o segundo deixou um achado no `docker-compose.llm.yml`, que tem o mesmo defeito. **E um erro meu, corrigido em vez de apagado:** escrevi que a falha de `tests_eventos` era pré-existente «medido» a partir de um controlo que falhava os **vinte** testes por lhe faltar o ambiente; a conclusão caiu e o estado é **NÃO VERIFICADO**. Não se mexeu em `.github/rulesets/` nem no `ci.yaml`: a recomendação de não criar contexto exigido novo vai com a medição, e a decisão é do fundador. | Equipa KAMBÁ |
| 1.5 | Novembro 2026 | **KAM-080 entregue**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **12 caixas, 3 marcadas (DoD 2, 4 e 5) e 9 vazias ou parciais**, cada uma com a razão e **com o credor nomeado** — e quatro dos credores não são de quem executa. Entregue e medido: o `tools/obs_lint` (**10** regras, **3 superfícies** — catálogo, regras de alerta e painéis —, 0 achados na árvore, canário com **16 negativas e 2 positivas**, 94 testes e **91%** de cobertura), **8** regras de alerta que cobrem **4 das 12 linhas** do §9.2 com **17 casos de `promtool test rules`**, os **dez** *stubs* RB-K01–RB-K10, o Alertmanager 0.28.1 (Apache-2.0 **lido do projecto na etiqueta, porque a imagem não traz `/LICENSE`** — a armadilha que o Envoy já tinha pregado) no orçamento de 256 MiB que o conjunto reduzido lhe reservava, os quatro painéis como código, e o **`/metrics` do AGR**, que servia **zero** das suas 44 métricas e cuja falta o próprio `docs/runbooks/degradacao-do-agr.md` nomeava. **A medição que explica o resto, agora com instrumento no repositório** (`tools/obs_lint/contar_metricas.py`, com o predicado escrito antes da contagem): das **115** métricas declaradas, só **7** eram alcançáveis numa pilha de `compose` (agora 51), porque **dez** módulos do `packages/core-ts` **não são importados por nenhum serviço** — e o número de declaradas subiu de 109 para 115 durante a integração, com o `provisioning` do KAM-091, sem que as servidas mudassem — logo 8 das 12 linhas do §9.2 não se escreveram, e **não como YAML inerte**: um alerta que nunca dispara parece cobertura. **A revisão adversarial deu 19 achados e mudou código**, e os mais graves eram desta classe: **quatro das regras não funcionavam** — três alertas do AGR nunca disparavam na primeira ocorrência (o `exposicao()` não emite séries a zero, logo o contador nasce a 1 e o `increase` não vê subida) e a latência nunca resolvia (um *gauge* que fica alto) — e o *lint* tinha **cinco furos**, nenhum visível pelo canário porque não eram regras a falhar mas verificações que não existiam: `tenant_id` com só um tecto, um `label_replace` a **criar** um `contact_id`, um `{__name__="…"}` a contornar o catálogo, o `templating` e as subpastas dos painéis sem leitura, e o `exposta_por: []` como promessa não cumprida. Todos corrigidos, cada um com caso de teste ou *fixture* negativa. Mais dois defeitos meus, encontrados antes: o `ingress_parado` ficava **calado quando o ingress parava** (`increase()` sobre série ausente devolve nada, não zero) e levava 20 min em vez dos ≤ 11 do critério 5. **O que se devolve medido em vez de se fingir:** o canário em Loki e os painéis servidos, porque o **Grafana e o Loki são AGPL-3.0** e a decisão de licença que o KAM-076 devolveu a este ticket **também não é deste**; a injecção de falha em *staging* e a sonda ao número de produção, porque **não há *staging* nem produção** (uma sonda apontada a `localhost` não é uma sonda externa); o «chega ao canal certo», porque os três `receivers` **não têm notificador** — o §16 não nomeia transporte e escolher um acrescenta um subprocessador (KAM-069); e o consumo da pilha, porque 1 280 MiB é o tecto do que corre e 2 048 MiB o da pilha completa, acima do alvo. **O *lint* entrega-se sem portão**, e pelos dois caminhos: um *job* novo acrescenta contexto exigido ao *ruleset*, e uma linha no `ci-2` muda o critério de um portão que já bloqueia — é a mesma fronteira, e a decisão é do fundador. **Nenhuma migração foi escrita, e mediu-se porquê:** o `pricing` com `billable`, `pricing_model`, `type` e `category` existe em `platform.outbound_messages` desde a revisão `0010`, e o que falta é a ligação do `statuses[]` e um `GROUP BY`. Quatro divergências do canon ficam nomeadas e não resolvidas: o 12.º alerta do §9.2 não tem runbook («Escalar»), o que contradiz a regra do próprio §9.2; o critério 3 pede `tenant_id` em etiqueta, que as emendas **1.21** e **1.25** do dicionário já recusaram duas vezes; o `exposicao()` do AGR não emite séries a zero, preso por três testes de outro ticket; e em *staging* todo o alerta sai com `ambiente: prod`, porque os dois composes montam o mesmo `prometheus.yml`. | Equipa KAMBÁ |
| 1.6 | Novembro 2026 | **KAM-116**, e é uma emenda de **propagação** e não de conteúdo deste epic: o inventário fechado de módulos de métricas do `tools/obs_lint` ficou vermelho com o `packages/core-ts/src/sms/metricas.ts`, e a mensagem do próprio *gate* manda levar os números novos à secção de verificação do KAM-080. Medido: `contar_metricas` passa de **19 módulos, 113 nomes** para **20 módulos, 120 nomes**, e a reconciliação `+2` do `services/com` dá **122** declaradas, eram 115. **Os números da medição do KAM-080 ficam como estavam** — são a medição daquele ticket, e reescrevê-los era reescrever a medição de outro; o que entra é uma nota a dizer onde o número está hoje. E a nota vale por si: o KAM-080 argumenta que «o número de declaradas sobe sem que os outros dois subam», com o KAM-091 como exemplo — o KAM-116 é o **segundo**, à letra, com sete nomes que nenhum serviço importa, porque quem liga a porta `SmsProvider` é o KAM-086. Nenhuma caixa deste epic muda. | Equipa KAMBÁ |
| 1.7 | Novembro 2026 | **KAM-082 entregue**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **12 caixas, 4 marcadas (critério 1 e DoD 2, 3 e 5), 4 parciais e 4 vazias**, cada uma com a razão e **com o credor nomeado**. Entregue e medido: os **oito** SLI do §10 definidos em [`../ops/slo.md`](../ops/slo.md) com numerador, denominador, janela de 30 dias, fonte, SLO e orçamento; **oito *recording rules*** do orçamento de **216 min** e **dois alertas de *burn rate*** (rápido P2 a 2% numa hora, lento P3 a 5% em seis) em `kamba-slo.yml`, com a bandeira das janelas de manutenção em `kamba-manutencao.yml`; o painel `ops/paineis/orcamento-de-erro.json`; e **21 casos de `promtool test rules`** (na unidade do KAM-080: blocos `- interval:`), com **43** afirmações em quatro ficheiros novos — quatro porque o `evaluation_interval` é por ficheiro e a janela de 30 dias e a fronteira dos alertas pedem cadências incompatíveis, e porque o quarto é o único que carrega os **dois** ficheiros de regras de produção juntos. **A aritmética do critério 2 está provada e não afirmada:** 30 min de falha dão **0,1388888…** e **186 min** restantes, com controlo (30 dias limpos → 216 inteiros) e estouro (240 min → **−24 min**, negativo de propósito). **E a força dos ensaios foi medida três vezes, porque as duas primeiras medições discordaram.** A minha, de seis mutações escolhidas por mim: 6 mortas, 0 sobreviventes — verdadeira sobre as seis e **falsa sobre o que parecia dizer**, porque um canário só prova os defeitos que quem o escreve escolheu, e quem escolhe é quem escreveu os ensaios. A da revisão adversarial, com 23 pontos escolhidos por quem não os escreveu: **10 sobreviventes**, e quase todos as **decisões semânticas centrais** — o `or vector(0)`, o AGR no numerador, as janelas dos dois alertas, as fronteiras do horário, o divisor da escala, e o `kamba-manutencao.yml`, que **não estava carregado por ensaio nenhum**. A terceira, depois de fechar as dez: **29 mortas, 0 sobreviventes, de 29**. Uma das dez tinha causa na *fixture* e não no ensaio — as janelas começavam em instantes que não são múltiplos do intervalo de avaliação, logo a fronteira **não era consultável**, e a lição é geral: uma fronteira que não cai num instante de avaliação não é testável, e o ensaio que a rodeia parece prendê-la. **A medição que decide a forma do ticket:** o §10 tem oito SLI e só **um** tem série que algum processo sirva e que o `prometheus.yml` raspe — das **120** métricas declaradas (122 com a reconciliação `+2` do `services/com`) só **51** são alcançáveis em `compose`, porque onze módulos do `core-ts` não são importados por nenhum serviço. Os sete restantes **não se escreveram como regras inertes**, porque um alerta que nunca dispara parece cobertura: ficam definidos em prosa com credor. **Um deles tinha este ticket como credor** (o p95, que o catálogo do KAM-080 deixou ao KAM-082) e devolve-se medido: dar histogramas ao AGR contraria o **ADR-018**, e a modalidade texto/voz não existe como etiqueta — as duas são canon, logo **o fundador**. **Um defeito encontrado a medir e corrigido:** a retenção do TSDB era **15d** e a janela do SLO é de **30d** — um `avg_over_time(...[30d])` sobre 15 dias **não dá erro**, devolve a média do que existe, e o orçamento «sarava» duas semanas antes do devido. Está em **31d**, sem mexer em `mem_limit` nenhum. **Devolve-se com credor, e à cabeça:** a ligação do estado `congelado` ao *gate* 16 — que **não é um *job* de CI**, é o gate humano de aprovação do `specs/01` §4, e ligá-lo é alteração de regra de bloqueio pelos dois caminhos (**o fundador**) — e a rotação de *on-call*, que é gente e não código, entregue em `ops/on-call.md` com marcadores de papel e **sem nomes de pessoas**, porque o repositório é público (**o fundador**, e **KAM-069** para o canal). **E a injecção de falha em *staging* dos critérios 2 e 3 não tem onde correr:** o Prometheus só existe no compose de produção, não há ambiente implantado, e `promtool test rules` **não é** a injecção pedida — diz-se, em vez de se marcar a caixa com a prova errada. **A revisão adversarial deu 15 achados e verificaram-se os 15 contra a árvore: 15 CONFIRMADOS, nenhum morto** — e três eram afirmações minhas falsas, que é a classe que mais custa. (a) A célula do DoD 5 oferecia o `lint_backlog` como prova de máquina das tabelas de versão dos três documentos novos, e o corpus dele é `('specs/**/*.md', 'docs/**/*.md', 'README.md')`: **`ops/` não entra**, e os 78 documentos contados são 78 antes e 78 depois. Corrigida, e **o corpus não se alargou** — o `versoes.py` é o instrumento do *gate* 3c, e alargá-lo muda o critério de um portão que já bloqueia, a mesma fronteira que o critério 5 devolve. (b) Os números do `lint_refs` no anexo não reproduziam, porque foram medidos antes de os ficheiros novos estarem versionados — e **os lints só vêem o que está versionado**. (c) O `b6c4ddb` deixou uma frase partida no próprio spec. Mais duas propagações em falta: o `catalogo.yaml` continuava a nomear o KAM-082 credor do p95 que este ticket devolveu ao fundador (dois documentos com credores diferentes para a mesma falta), e o comentário do contentor do Prometheus dizia «oito regras de alerta» quando o `rule_files` monta a pasta inteira e ele carrega **20 regras em 3 ficheiros, 10 delas alertas**. E o achado mais afiado não era código, era uma conclusão não tirada: com o ingress em baixo **não existe série** `gwy_shed_total`, logo o predicado «afectou mensagens» responde sempre «não» e o «**só** se afectarem mensagens» do critério 6 é, no caso comum, **incondicional** — o limite estava escrito em três sítios e a consequência em nenhum. **E o próprio defeito da retenção tinha o chão aberto:** um Prometheus que arrancou há três dias publica um «orçamento de 30 dias» calculado sobre 10% da janela, sem erro e sem aviso; entrou a série `slo_caminho_de_venda_amostras_30d` e um painel ao lado do número. **E um gate 4 vermelho meu, que a revisão deu por verde e a medição não:** o `test_os_quatro_paineis_do_criterio_6_existem` do `obs_lint` é um `assertEqual` com quatro nomes e o quinto painel parte-o — partido em dois, o critério 6 continua exigido pelo nome e um painel sem ticket que o reivindique continua a falhar. O `log_policy` vermelho é do **ambiente** e não do ramo: `ModuleNotFoundError: kamba_core` com `Ran 69`, e com o `PYTHONPATH` completo dá **Ran 114, OK**. | Equipa KAMBÁ |
| 1.8 | Novembro 2026 | **KAM-055**, e é uma emenda de **propagação** como a 1.6, pelo mesmo mecanismo: o inventário fechado de módulos de métricas do `tools/obs_lint` ficou vermelho com o `services/com/src/payments/metricas.ts`, e a mensagem do *gate* manda levar os números novos à secção de verificação do KAM-080. Medido: `contar_metricas` passa de **20 módulos, 120 nomes** para **21 módulos, 121 nomes**, e a reconciliação `+2` do `services/com` dá **123** declaradas, eram 122. **Os números da medição do KAM-080 ficam como estavam**, pela razão da 1.6. A nota que entra diz o que distingue este caso dos dois anteriores: a métrica nova **é** importada e servida — o consumidor de pagamentos expõe-na no seu `/metrics` —, e o que lhe falta é ser **alcançável**, porque acrescentar um alvo para um processo que o `compose` não levanta produz o `up 0` permanente que o critério 4 do KAM-076 recusa. Nenhuma caixa deste epic muda. **A ponta onde isto foi medido:** este ramo com a `publico/main` integrada em `74ddc23`. O número diz-se sempre com a base ao lado, porque outro ramo em revisão acrescenta um módulo ao mesmo inventário — quem fundir em segundo remede, e sem a base escrita o mesmo número é verdadeiro e falso conforme o dia. | Equipa KAMBÁ |
| 1.9 | Novembro 2026 | **KAM-079 entregue**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **13 caixas, nenhuma marcada, 13 vazias ou parciais**, cada uma com a razão e **com o credor nomeado**. O desequilíbrio tem uma causa só, e está medida: **não há `repo1`** — a **D1** (KAM-105) não escolheu jurisdição nem fornecedor —, e sem repositório o `pgbackrest check`, o `pgbackrest info`, o PITR com marcadores, o restauro cronometrado e o restauro com a chave offline **não têm onde correr**. Não é «não se fez»: correr qualquer deles contra um repositório inexistente devolve um erro de ligação, e registar isso como «verificado» era pior do que não verificar. **A decisão de desenho que mais vale, e que é o contrário de entregar menos:** o compose de produção **não monta** esta configuração, porque `archive_mode = on` com um `archive_command` que falha não é um backup incompleto — é uma **falha de disponibilidade**: o PostgreSQL não recicla WAL até o comando devolver 0, pelo que o `pg_wal` cresceria a cada 60 s do `archive_timeout` até o disco encher e o cluster deixar de aceitar escritas. Um ticket de backups que derrubasse a base de dados para parecer entregue seria o pior resultado possível. **E a recusa de arrancar sem destino é real e é do próprio pgBackRest, o que não era verdade na primeira versão:** as seis chaves de destino e de segredo estão **ausentes** do ficheiro e vêm do ambiente pelo `PGBACKREST_<OPÇÃO>` — sem elas, `pgbackrest info` para com «ERROR: [037]: info command requires option: repo1-cipher-pass», medido. A primeira versão escrevia-as como `${NOME:?razão}` e afirmava, em seis sítios, que isso fazia a configuração «recusar-se a funcionar»; o binário mostra que não — «ERROR: [032]: '${KAMBA_X:?razao}' must begin with /» —, porque o pgBackRest **não expande variáveis dentro do ficheiro** e nada neste repositório o renderizava. **Entregue e medido:** a configuração em git (`infra/backup/`: `cobertura.yaml` como fonte única dos números, `pgbackrest.conf`, `postgres-arquivo.conf`); o novo `tools/backup_lint` com **10 regras** sobre **cinco superfícies que dizem o mesmo** (**0 achados**, canário com **38 de 38 casos a morder** e **10 de 10 regras** exercitadas, **93 testes**); e **um predicado por função**, com o relógio por parâmetro e o prazo em coluna — um `now()` por dentro obrigava a esperar 31 dias para provar que o restauro está em dívida. **Porque é que são cinco superfícies:** a divergência entre elas **não dá erro em sítio nenhum** — o limite do alerta do WAL está escrito em **quatro** sítios, e um `archive_timeout` de 60 s no manifesto e de 300 s no `.conf` passa por todos os portões deste repositório. **A retenção reconcilia e não se copia:** «35 dias» não é chave do pgBackRest, que conta backups; a tradução é 5 completos × semanal = 35, prendida por ensaio. **E a chave do PITR estava errada, com o cuidado aplicado a uma e não à outra:** a primeira versão punha `repo1-retention-archive-type=full` com o argumento de que preso ao diferencial o WAL expiraria antes dos 7 dias. A ajuda do binário diz o contrário — «If set to full pgBackRest will keep archive logs for the number of **full** backups defined by repo-retention-archive» —, pelo que `full` com `repo1-retention-archive=7` acima dos 5 completos retidos retinha o WAL de **todos**: ≈**35 dias de WAL** contra os «WAL 7 dias» do `../docs/tecnica/08` §11, que é **sobre-retenção de dados pessoais contra a política escrita**. Está em `diff`, onde 7 diferenciais diários são 7 dias com janela estável; o desvio à recomendação da documentação fica dito, e o modo de falha dele é retenção **a mais** e nunca a menos. **A lição:** a regra de *lint* que certificava isto tinha **canário verde** — um canário prova que uma regra morde, não que está certa, e as cinco superfícies concordavam porque repetiam a mesma leitura errada. O que quebrou o empate foi correr o binário. **O gate do critério 7 está satisfeito e é o que protege titulares:** `pode_enviar` recusa `real` sem `apd_ref` (código de saída 1), a omissão é `synthetic`, e os **16 marcadores** de `_NAO_SAO_REFERENCIA` (`pendente`, `TODO`, `n/a`, …) **não abrem o gate**, cada um em três formas — num ficheiro de configuração, `pendente` parece uma referência. (Eram **8 cadeias escritas à mão**, duas delas sem ser marcadores: **6 dos 16** estavam exercitados, e apagar os outros dez deixava a suite verde.) **E o funil é um só, prendido pelo comportamento:** os dois formatos de saída têm de recusar o mesmo pedido com o mesmo código, e o conjunto dos comandos com `--classe` tem de ser **igual** ao dos que chamam o `_imprimir` — pelo que um comando novo que escreva resultado sem guarda reprova sem ninguém se lembrar dele. **A primeira versão dizia «prendido estruturalmente» e citava um ensaio `test_o_funil_e_um_so` que não existe**; um segundo funil acrescentado por `getattr` contornou o gate por inteiro (saída 0 onde devia ser 1) e os três ensaios de árvore sintáctica passaram todos. **O orçamento de RTO verificou-se e não se corrigiu, e isso é a medição:** os «≈ 30 min para 20 GB a 100 Mbps» do doc 09 §8.2 são **1600 s** de aritmética contra 1800 s escritos — 11,1% de folga, **dentro** dos 20% do critério 4 —, e a regra dos 20% é em **valor absoluto**, porque um orçamento folgado por 40% faz planear um RTO que não se cumpre quando a base crescer. **Dois valores «óbvios» que eram os errados:** «nunca arquivou» dá `inf` e não 0 (um zero lê-se como «acabou de arquivar», que é exactamente o estado em que o arquivo nunca funcionou), e «nunca restaurou» está **em dívida** e não «ainda não é tempo»; pelo mesmo motivo os três *gauges* ficam **ausentes** da exposição sem medição enquanto o contador aparece a zero, e o `NaN` recusa-se — uma comparação com `NaN` é sempre falsa, pelo que um alerta `> 300` deixaria de disparar sem nada avisar. **As métricas nascem e os alertas não se escrevem, por regra deste repositório:** quatro métricas declaradas em `libs/py-core/src/kamba_core/backup/metricas.py`, com `exposta_por: []` no catálogo, porque escrever a regra de alerta hoje **põe o `obs_lint` vermelho** (`metrica_sem_produtor`) — «um alerta que nunca dispara parece cobertura». O que mudou foi **o que falta**: as duas entradas de `regras_por_escrever` passaram de «não há métrica» para «há métrica e nenhum processo a serve», com uma regra de *lint* e canário a prender a prosa à declaração. Propagação do inventário fechado: `contar_metricas` passa de **22 módulos, 124 nomes** para **23 e 128** (**130** declaradas pela reconciliação `+2` do `services/com`) e as «restantes» do §2.2 de 58 para **62**, nas quatro superfícies — medido **depois** de integrar a `main`, que trouxe o módulo do KAM-055 ao mesmo inventário. **O custo pago noutro ticket, dito em voz alta:** esta secção leva o `medidos` do `lint_bloco` (KAM-183) de **85** para **86**, e `86 // 2` são 43 — pelo que o piso **sobe para 43**, e a emenda é de quem funde em segundo. Medido na árvore da fusão com a `main` em `b974dda4`, e não copiado de nenhuma ponta: `medidos 86 | piso exigido 43 | piso actual 43`, com `piso - exigido` a **zero**. **Duas versões anteriores desta linha ficaram falsas sem ninguém tocar numa linha de código:** a primeira dizia «de 83 para 84, e o piso subiu de 41 para 42» e caiu quando o KAM-182 fundiu com a mesma emenda; a segunda dizia «de 84 para 85, e o piso fica em 42» e caiu quando o **KAM-069** (#156) trouxe o 86.º bloco. É exactamente a classe de afirmação que depende da ordem de fusão e que nenhum linter apanha, e a defesa é remedir na integração. Quem subiu o piso é um dado sobre a ordem de fusão e não sobre o corpus. Desde os 81, pagaram esta linha **cinco** blocos — o do KAM-108, o do KAM-055, o do KAM-182, o do KAM-069 e este —, o que faz da emenda uma **cadência** e não uma excepção: com o piso em metade do medido, cada dois blocos de verificação novos pedem uma emenda a uma constante que vive no ticket de outra pessoa. A conta fica escrita em vez da palavra, porque «folga» foi usada nos dois sentidos e os dois estão certos: `piso - exigido` é **zero** e **faltam dois blocos** para a próxima emenda, que o 88.º bloco traz. Não se nomeia aqui quem a pagará: há ramos abertos com secções por fundir, e qual aterra em segundo decide-se na fusão. Fica registado para o KAM-183, que governa a regra. **E o `lint_bloco` apanhou exactamente o que existe para apanhar:** a tabela dizia «satisfeito» no critério 8 com a caixa `- [ ]` — e a resolução acabou por ser pelo outro lado, com a **tabela** a passar a «parcial», depois de a revisão adversarial mostrar porquê. **A revisão adversarial deu 29 achados e verificaram-se todos contra a árvore: nenhum morreu, e dois eram bloqueadores.** (1) **O *gate* 4 estava vermelho por causa deste ramo, com o *lint* a dar zero achados:** o inventário de módulos de métricas do `obs_lint` é uma lista **literal e fechada**, e o ticket levou os números novos às quatro superfícies de prosa que o recado do próprio teste nomeia e **deixou o inventário atrás** — pelo que `obs_lint lint` dava 0 e só a suite via. A lista é a **quinta** superfície da propagação, e está dito no comentário que entrou com o módulo. Com ela, a célula do critério 2 do KAM-080 ficou certa, e a contagem apanhou duas divergências que **já vinham de `06b8aba2`** e que estão nomeadas como tal: o `quality_rating` nunca nomeado na prosa, e o AGR a somar para o total das doze séries sem ser uma delas. (2) **A configuração do pgBackRest fazia o contrário do que prometia, em três chaves, e o *lint* certificava-a.** Resolveu-se a instalar o pgBackRest 2.45 num contentor, porque cinco superfícies que concordam entre si não distinguem uma leitura certa de uma errada: o `archive_command` levava `--async`, que **não existe** («invalid option»), e com ele o arquivo nunca funcionaria; as referências `${...:?}` eram lidas **literalmente**; e o `retention-archive-type=full` retinha 35 dias de WAL onde a política escreve 7. **Sete mutações tinham sobrevivido, e as sete morrem agora.** Quatro eram a âncora do `audit_log`, que estava prendida por três greps de subcadeia e por nada que medisse a propriedade — resolveu-se a correr a consulta contra um **PostgreSQL 18 real**, com uma *fixture* que distingue «o último» de «o menor» e põe uma linha na fronteira: a consulta do ramo dá `ccc`, e as mutações dão `aaa`, `aaa`, a linha do dia seguinte e as 01:00. As outras três eram o **denominador** dos -11,11% publicados (nenhum ensaio afirmava uma percentagem), o parâmetro `quanto` do contador (nunca exercitado) e dez dos dezasseis marcadores do gate. **E três afirmações minhas eram falsas sobre verificações que não existem**, que é a classe que esta casa persegue: um `anti_ransomware` que dizia que «o *lint* falha se o perfil de restauro aparecer com permissão de escrita» — não há tal regra nem tais dados; um «predicado que verifica que a chave do restauro não é a de produção», que não existe em sítio nenhum; e a afirmação de que as credenciais do repositório entravam por referência de ambiente, quando só a passphrase entra e o transporte é SSH. As três estão corrigidas no sítio onde estavam escritas, com o credor. **O que isto custou em números publicados:** quatro contagens desta secção estavam medidas em `cb5c7439`, **antes** da integração da `main`, num ficheiro cujo cabeçalho dizia tê-las medido depois — 77 testes por 93, 31 métricas por 32, 2038 ficheiros por 2098 e 34 migrações/30 documentos por 35/33. Remedidas, e a regra que fica: um número escrito antes da integração não é um número medido. **O que não se tocou, e porquê:** `tools/compose_prod/` e `infra/compose/`, porque `test_lint.py:58` prende a soma do manifesto do conjunto reduzido a **24 064 MiB exactos** — a soma das linhas de limites propostos do bloco do **KAM-076** —, e um serviço de backup é memória que aquela proposta não contém; e `.github/rulesets/` e o `ci.yaml`, porque ligar o `backup_lint` a um portão é alteração de regra de bloqueio, com a medição entregue e a decisão do fundador. **Seis perguntas devolvidas**, entre elas a **D6** (que decide a cobertura dos objectos do STO), o *object lock* que fica **NÃO VERIFICADO** (**INDÍCIO** no KAM-011 §3.3: a sonda não prova que a retenção sobreviva a um reinício nem que não se contorne fora da API S3), e o aviso de que o `repo1` entra na *allowlist* do `proxy-saida` como destino **sem dono declarado** — da mesma classe do facilitador e do STT, mas mais caro, porque recebe cópias de bases de dados inteiras e não chamadas a uma API (sem ordinal: quantos são depende de que PR funda primeiro): a linha da *allowlist*, a entrada no inventário (KAM-069) e o `apd_ref` têm de entrar **no mesmo PR** que o FQDN. | Equipa KAMBÁ |
| 1.10 | Novembro 2026 | **KAM-187** e **KAM-188** acrescentados, e **não entregues no mesmo PR**: o que se entrega são os tickets. O KAM-188 lê as caixas que o ramo do KAM-084 (`feature/KAM-084-teste-de-carga`, por fundir) deixa ao «ticket que repete o teste de carga no *host* P0» e a medição das que deixa ao «ticket que liga a porta `grafos`». Dois blocos, duas linhas na «Tabela Resumo» e a fase de cada um no §1. Arestas recíprocas nos cabeçalhos: o `Bloqueia` do KAM-076 e do KAM-080 ganha o KAM-187, e o do KAM-077 e do KAM-084 ganha o KAM-188. **O credor do critério 3 do KAM-082** — «o ticket que decidir qual processo do `worker-canal` o compose corre» — ganha o número **KAM-187**, e a caixa continua `parcial`. Nenhuma outra caixa muda. | Equipa KAMBÁ |
| 1.11 | Novembro 2026 | **KAM-085 entregue**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **13 caixas, 1 marcada (DoD 2) e 12 vazias ou parciais**, cada uma com a razão e **com o credor nomeado**. Entregue: `tools/dr_simulacro/` (folha de passos com carimbos, linhas-marcador a 1/s, cálculo de RPO e RTO por passo, extrapolação e a regra da réplica, e o ensaio local em Docker, **64 testes**) e `docs/runbooks/simulacro-de-dr.md` (papéis, folha, cálculo, cartão da mesa-redonda e modelo de *post-mortem*). **Medido num ensaio local** com o PostgreSQL 18.6 do compose, o pgBackRest real, a configuração de `infra/backup/` tal como está em git, o esquema real e **22,19 GB** sintéticos: perda do *host* — restauro **302,2 s**, *replay* 3,0 s, verificação 49,1 s, **RPO 30,0 s** sem buracos; RTO composto **101,5 min** com o termo de rede a 100 Mbps sobre os 19,86 GB medidos do repositório e o *replay* orçado, dos quais 74,2 min são orçamento — na faixa que manda repetir o A, e a repetição útil é a humana; extrapolado a 50 GB, **134,7 min**, com o ponto de viragem em ≈ 37,7 GB, abaixo dos 40 GB do §8.2 — a regra da réplica de espera dispara com os 100 Mbps orçados, e a decisão fica com o fundador. Corrupção lógica — PITR provado pelos marcadores e **0 duplicados** (vazio no B1, com o publicador síncrono), mas **63 efeitos externos órfãos** quando só se republica o *outbox*; reimportar a exportação feita no primário vivo leva-os a 0 e cria 63 efeitos internos sobre encomendas apagadas. A revisão adversarial reproduziu dois defeitos do instrumento (o RTO ignorava o relógio entre passos, e o RPO não via a perda no princípio da série), corrigidos sem mudar nenhum número arquivado, e obrigou a refazer o RTO composto. Cofre indisponível — 0,50 s de máquina, e a passphrase tem de chegar ao `restore_command` do servidor. **E um achado de disponibilidade:** com o `archive-async=y` em git e o `postgres` como PID 1, um `archive-push` que falha reinicia o cluster (13 vezes em 180 s sem `init`, 0 com ele); o comentário do `infra/backup/pgbackrest.conf` e o RB-K08 §4 passaram a dizê-lo. **O que não fecha, e não é de quem executa:** o simulacro por uma pessoa de *on-call* que não escreveu o RB-K08, a mesa-redonda, o *post-mortem*, a data trimestral e a réplica são do fundador; o `repo1`, o IaC e o DNS são da D1. | Equipa KAMBÁ |
| 1.12 | Novembro 2026 | **KAM-083 entregue**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **12 caixas, 4 marcadas (critério 6 e DoD 2, 3 e 4), 5 parciais e 3 vazias**, cada uma com a razão e o credor. Os dez runbooks ficam em `docs/runbooks/` e não em `ops/runbooks/` — a leitura e a decisão devolvida estão no critério 1 | KAM-083 |
| 1.13 | Novembro 2026 | **KAM-084 entregue em parte**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **13 caixas, 3 marcadas (critérios 4 e 8 e DoD 2) e 10 vazias**, cada uma com a razão e o credor. A condição de paragem do *handoff* disparou: o AGR não corre turnos (`grafos=sem_grafos`), pelo que o LLM, a degradação, o *flood* e o AGR em carga ficam com o KAM-186 e o KAM-188, e o que pede o *host* de 32 GB com o KAM-188. Medido o segmento de entrada com os processos de produção e os limites do compose: o S1 e o S2 cumprem o critério 2 à escala da estação, a rajada passa mensagens e estados pelos dois níveis de deduplicação sem *job* do AGR a mais, conferidos por identidade, e o primeiro recurso saturado é o *worker* de entrada, por CPU, entre 100 e 400 eventos/s conforme a corrida. Relatório em `../docs/tecnica/evidencia/Carga_Dimensionamento.md`, com sete achados. | Equipa KAMBÁ |
| 1.14 | Novembro 2026 | **KAM-187 entregue**, com a secção «Verificação dos Critérios de Aceitação» no bloco: os quatro processos do `worker-canal` nos composes de produção e de *staging* (e no de desenvolvimento, três atrás de um perfil), a regra `r_consumidores` do `compose_prod`, os alvos do Prometheus e o *worker* no numerador do SLI-1. Onze caixas marcadas e três vazias (critérios 2 e 5, e DoD 1; credores KAM-186 e o fundador). A linha 3 da verificação do **KAM-082** passa a dizer que a metade (a) está paga. | Equipa KAMBÁ |
| 1.15 | Novembro 2026 | **KAM-081 entregue em parte**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **12 caixas, 3 marcadas (critério 6, DoD 3 e 4) e 9 vazias**, cada uma com a razão e o credor. A vista `v_tenant_cost_daily` (revisão `0041`), o `h6-export`, os dois painéis de custo e o `../ops/custo.md`. A revisão adversarial levantou catorze achados, dez confirmados e corrigidos, e devolveu o critério 5 a vazio. **Sem rubrica de STT**, porque não há registo de transcrição (KAM-036); o LLM por conversa é **rateado**, porque a `dat.llm_call_log` não tem chave para uma conversa. | Equipa KAMBÁ |
| 1.16 | Novembro 2026 | **KAM-099**, e é uma emenda de **propagação** como a 1.6 e a 1.8: o inventário fechado de módulos de métricas do `tools/obs_lint` ficou vermelho com o `services/onboarding-web/src/painel/metricas.ts`, e a mensagem do *gate* manda levar os números novos à nota do KAM-080. Medido: `contar_metricas` passa de **23 módulos, 131 nomes** para **24 módulos, 133 nomes**, e a reconciliação `+2` do `services/com` dá **135** declaradas, eram 133. **Os números da medição do KAM-080 ficam como estavam**, pela razão da 1.6. Nenhuma caixa deste epic muda. **A ponta onde isto foi medido:** o ramo do KAM-099 sobre a `publico/main` em `b55d2a84`; quem fundir em segundo remede. | Equipa KAMBÁ |
| 1.17 | Novembro 2026 | **KAM-193**, e é uma emenda de **propagação** como a 1.16: o inventário fechado de módulos de métricas do `tools/obs_lint` passa a ter o `libs/py-core/src/kamba_core/idx/metricas.py`, e a nota da verificação do KAM-080 ganha a linha com os números novos — **25 módulos, 136 nomes**, 138 declaradas, medidos sobre a `publico/main` em `f7e32c84`. As três métricas são servidas pela `/metrics` do AGR. Nenhuma caixa deste epic muda. | Equipa KAMBÁ |
| 1.18 | Novembro 2026 | **KAM-191**: os Detalhes Técnicos do KAM-078 passam a nomear o agendador do `reanalisar` do screening entre os *jobs* que o deploy liga, para que a parte que falta ao critério 7 do KAM-088 (nada agenda a re-análise quando a versão da política muda) tenha credor com a caixa no próprio bloco. Só essa linha; nenhum critério novo. | Equipa KAMBÁ |
| 1.19 | Novembro 2026 | **KAM-089**, e é uma emenda de **propagação** como a 1.6, a 1.8, a 1.16 e a 1.17: o inventário fechado de módulos de métricas do `tools/obs_lint` ficou vermelho com o `packages/core-ts/src/revisao/metricas.ts`, e a mensagem do *gate* manda levar os números novos à nota do KAM-080. Medido: `contar_metricas` passa de **25 módulos, 136 nomes** para **26 módulos, 140 nomes**, e a reconciliação `+2` do `services/com` dá **142** declaradas, eram 138. **Os números da medição do KAM-080 ficam como estavam**, pela razão da 1.6. Nenhuma caixa deste epic muda. **A ponta onde isto foi medido:** o ramo do KAM-089 com a `publico/main` integrada em `ac3f9527`, que já traz o módulo do KAM-193. | Equipa KAMBÁ |
| 1.20 | Novembro 2026 | **KAM-063**, emenda de **propagação** como a 1.17 e a 1.19: dois nomes novos no módulo de métricas do IDX (`embedding_latency_ms{uso}` e `embedding_fallback_total{motivo}`), sem módulo novo, e a nota da verificação do KAM-080 ganha a linha com os números — **26 módulos, 142 nomes**, 144 declaradas, medidos no ramo do KAM-063 sobre a `publico/main` em `a6bb0ae0`. Nenhuma caixa deste epic muda. | Equipa KAMBÁ |
| 1.21 | Novembro 2026 | **KAM-194**, e é uma emenda de **propagação** como a 1.19: o inventário fechado de módulos de métricas do `tools/obs_lint` ficou vermelho com o `packages/core-ts/src/eventos/metricas_ponte.ts`, e o `libs/py-core/src/kamba_core/idx/metricas.py` ganhou um nome. Medido: `contar_metricas` passa de **26 módulos, 142 nomes** (depois do KAM-063) para **27 módulos, 144 nomes**, e a reconciliação `+2` do `services/com` dá **146** declaradas, eram 144. Os dois nomes são servidos e raspados no mesmo PR (`job` `ponte` e `job` `idx`), pelo que as restantes não se movem. **Os números da medição do KAM-080 ficam como estavam**, pela razão da 1.6. Nenhuma caixa deste epic muda. **A ponta onde isto foi medido:** o ramo do KAM-194 com a `publico/main` integrada em `aff72d29`, que já traz o KAM-063, o KAM-049, o KAM-197 e o KAM-196 (nenhum dos três últimos acrescenta métricas); quem fundir em segundo remede. | Equipa KAMBÁ |
| 1.22 | Novembro 2026 | **KAM-095**, emenda de **propagação** como a 1.21: o inventário fechado de módulos de métricas do `tools/obs_lint` ganha o `packages/core-ts/src/capacidade/metricas.ts`, com cinco nomes importados pelo `onboarding-web` e não servidos. Medido: `contar_metricas` passa de **27 módulos, 144 nomes** para **28 módulos, 149 nomes**, e a reconciliação `+2` do `services/com` dá **151** declaradas, eram 146. Nenhuma caixa deste epic muda. **A ponta onde isto foi medido:** o ramo do KAM-095 com a `publico/main` integrada em `ec22756c` (o KAM-097, o KAM-056, o KAM-124 e o KAM-092 já fundidos, sem nenhuma métrica a mais). | Equipa KAMBÁ |
| 1.23 | Novembro 2026 | **KAM-117**, emenda de **propagação** como a 1.22: o inventário fechado de módulos de métricas do `tools/obs_lint` ganha o `libs/py-core/src/kamba_core/kpis/metricas.py`, com três *gauges* (`onboarding_activation_minutes`, `churn_signal{sinal}`, `tenants_dormentes`) que um *job* de lote calcula e nenhum processo serve. Medido: `contar_metricas` passa de **28 módulos, 149 nomes** para **29 módulos, 152 nomes**, e a reconciliação `+2` do `services/com` dá **154** declaradas, eram 151. Nenhuma caixa deste epic muda. **A ponta onde isto foi medido:** o ramo do KAM-117 sobre a `publico/main` em `0c393555`. | Equipa KAMBÁ |
| 1.24 | Novembro 2026 | **KAM-190**, emenda de propagação: a nota do KAM-099 sobre o `painel` do `onboarding-web` dizia que nenhum processo servia as duas séries; o KAM-190 deu-lhe o `GET /metrics` e o `job` `onboarding_web` no Prometheus. Os nomes não mudaram, e as contagens do inventário também não. Nenhuma caixa deste epic muda. | Equipa KAMBÁ |
| 1.25 | Novembro 2026 | **KAM-200**, emenda de **propagação** como a 1.23: o inventário fechado de módulos de métricas do `tools/obs_lint` ganha o `packages/core-ts/src/trust/metricas.ts`, e a nota do bloco do KAM-080 passa a **30 módulos, 155 nomes** e 157 declaradas. Nenhuma caixa muda. | Equipa KAMBÁ |
| 1.26 | Novembro 2026 | **KAM-210**, emenda de **propagação** como a 1.25: o inventário fechado de módulos de métricas do `tools/obs_lint` ganha o `packages/core-ts/src/offboarding/metricas.ts`, e a nota do bloco do KAM-080 passa a **31 módulos, 158 nomes** e 160 declaradas. Nenhuma caixa muda. | Equipa KAMBÁ |
| 1.27 | Novembro 2026 | **KAM-203**, emenda de **propagação** como a 1.25: o inventário fechado de módulos de métricas do `tools/obs_lint` ganha o `packages/core-ts/src/confianca/metricas.ts`, e a nota do bloco do KAM-080 passa a **32 módulos, 160 nomes**, 162 declaradas, com o KAM-210 já fundido. Nenhuma caixa muda. | Equipa KAMBÁ |
| 1.28 | Novembro 2026 | **KAM-219**, emenda de **propagação** como a 1.25: o inventário fechado de módulos de métricas do `tools/obs_lint` ganha o `packages/core-ts/src/tenant_guard/metricas.ts`, e a nota do bloco do KAM-080 passa a **33 módulos, 161 nomes**, 163 declaradas. Nenhuma caixa muda. | Equipa KAMBÁ |
| 1.29 | Novembro 2026 | **KAM-235**, emenda de **propagação**: a linha do critério 7 do KAM-080 regista que o `pricing` dos *statuses* passou a persistir pelo estágio de saída do `worker-canal`. A métrica agregada por categoria continua por fazer, e a caixa não muda | Equipa KAMBÁ |
| 1.30 | Novembro 2026 | **KAM-242** acrescentado, no PR do **KAM-238** (EPIC-11), por decisão do fundador de 2026-11-22: o *compose* de `prod` passa a fixar o `memswap_limit` igual ao `mem_limit`, com o `compose_prod` a exigi-lo, e o *swap* do *host* fica registado (hoje NÃO VERIFICADO). Um bloco e uma linha na «Tabela Resumo», e a fase no §1. Arestas recíprocas: o `Bloqueia` do KAM-076 ganha o KAM-242 (e o do KAM-238, no EPIC-11). Número **provisório**, o maior da `main` (KAM-240) mais dois: renumera-se na integração se outro fundir antes. Nenhuma caixa deste epic muda. | Equipa KAMBÁ |
| 1.31 | Novembro 2026 | **KAM-225**, emenda de **propagação** como a 1.25: o inventário fechado de módulos de métricas do `tools/obs_lint` ganha o `libs/py-core/src/kamba_core/registo_pg/metricas.py`, e a nota do bloco do KAM-080 passa a **34 módulos, 163 nomes**, 165 declaradas. Nenhuma caixa muda. | Equipa KAMBÁ |
| 1.32 | Novembro 2026 | **Aresta recíproca, sem alteração de conteúdo:** o `Bloqueia` do KAM-078 ganha o **KAM-248** (EPIC-09), aberto no PR do KAM-233: o *token* de cada WABA chega ao `onboarding-lote` pelo lançador do cofre (ADR-L002) | Equipa KAMBÁ |
| 1.33 | Novembro 2026 | **KAM-249** acrescentado, no PR do **KAM-247** (EPIC-03), que o abre e não o implementa, por decisão do fundador de 2026-11-23: a A1 do KAM-247 mantém-se, com um credor para a fila sem credencial na rede `data` e o S3 do `seaweedfs` por medir. Aresta recíproca: o `Bloqueia` do KAM-076 ganha o KAM-249. | Equipa KAMBÁ |
| 1.34 | Novembro 2026 | **KAM-242 entregue.** O `memswap_limit` igual ao `mem_limit` nos 24 serviços do *compose* de `prod`, a regra `memoria-com-swap` do `compose_prod` com três casos de canário, e o *swap* do *host* registado como NÃO VERIFICADO, com o que o mede (uma linha nova nos «Riscos do Epic e itens NÃO VERIFICADOS»). Quatro caixas de cinco marcadas; a linha 2 do DoD fica parcial (o `make smoke` não correu). Anexo `../docs/evidencia/KAM-242.md`. Número **provisório**: renumera-se na integração. | Equipa KAMBÁ |
| 1.35 | Novembro 2026 | **KAM-249 entregue.** A `queue` de `prod` e de `staging` exige credencial (`queue_password`, pelo cofre, lida pelo servidor do stdin e apresentada por todos os clientes no URL), e o S3 do `seaweedfs` mediu-se aceitando anónimos e fechou-se com identidades e com o *filer* no *loopback*. Duas regras novas no `compose_prod`, com canário. Os seis itens marcados com evidência; a 18333 do S3, que o reabre, fica como achado **CONFIRMADO** pela decisão do fundador de 2026-11-24 (opção A, registada no bloco). **KAM-257** acrescentado, o credor dela (mTLS no gRPC, ou a D6 a escolher S3 gerido): aberto com um número provisório e com o máximo da `main` + 1 na integração; aresta recíproca no `Bloqueia` do KAM-249, e uma linha nos riscos do epic. Anexo `../docs/evidencia/KAM-249.md`. | Equipa KAMBÁ |
| 1.36 | Novembro 2026 | **KAM-078, preparação do lote 24** (o ticket continua aberto): o bloco ganha a secção «Preparação (sem o mundo real)», com o que ficou feito em `../tools/release/` para os gates 14 a 18 sem o número de teste, o sandbox, um *host* ou um registo, a evidência de cada critério, e o que falta com o credor. Nenhuma caixa marcada, nenhum critério alterado. | Equipa KAMBÁ |
| 1.37 | Novembro 2026 | **KAM-259 e KAM-260** acrescentados, credores do KAM-074, por decisão da coordenação do lote 24 a 2026-11-25 (reversível): o KAM-074 passa a depender dos dois, para que o revisor independente os encontre feitos. Só com dependências fechadas, para arrancarem já. O `Bloqueia` do KAM-075, do KAM-076 e do KAM-080 ganha a aresta recíproca. Números provisórios: renumeram-se na integração. | Equipa KAMBÁ |
| 1.38 | Novembro 2026 | **KAM-077, preparação sem o mundo real (lote 24)**, e o ticket **não fecha**: secção «Preparação (sem o mundo real)» no bloco, nenhuma caixa marcada. Entregues a sonda de RTT e o relatório que recusa sair sem 24 h medidas (`../tools/borda/`), as regras `nftables` do `host-base` (classe 3 de `../infra/PORTABILIDADE.md`), o índice `../provas/alojamento/README.md`, os candidatos da D1 em `../infra/modules/README.md` e o registo da metade CDN/WAF da **D12** com a opção (b) como **proposta** sem dono nem data. **E um defeito da borda corrigido:** o Caddyfile encaminhava `/webhooks/*` e o GWY serve `/wa/webhook` — o GET de verificação dava 404, medido. Número **provisório**: renumera-se na integração. | Equipa KAMBÁ |
| 1.39 | Novembro 2026 | **KAM-260 entregue.** O ensaio do `docker inspect` dos serviços de `prod` (`compose_prod inspeccao`, com canário e prova de entrega, no gate 6 pelo alvo `compose-prod-inspeccao`), e o endurecimento que o deixa verde: os segredos de `prod` passam do `environment:` para um ficheiro por serviço, montado só de leitura e carregado pelo `lancador.sh` (decisão do fundador de 2026-11-27, opção B, com emenda *proposta* ao `ADR-L002` §1 e §3 no §8 dele). Sete caixas, sete marcadas. | Equipa KAMBÁ |
| 1.40 | Novembro 2026 | **KAM-259 entregue.** O acesso de excepção a um *host* de `staging` e de `prod` entra pela conta `breakglass` do `host-base`, cujo portão escreve `breakglass.open` no `audit_log` antes de abrir a *shell* e `breakglass.close` quando ela fecha; revisão `0093` com o fecho, o papel `kamba_breakglass` e a porta `breakglass_registar`, pela decisão do fundador de 2026-11-25 (opção A, registada no bloco). As sete caixas marcadas com evidência; o que só um *host* mede fica dito na verificação. | Equipa KAMBÁ |
| 1.41 | Novembro 2026 | **KAM-261 e KAM-262** acrescentados, credores do KAM-074, abertos pela coordenação do lote 25 pela decisão do fundador de 2026-11-27 sobre a revisão adversarial do KAM-259. O primeiro endurece o portão do *break-glass* e verifica-o num *host*. O segundo desenha, para o fundador decidir, o que a sessão pode fazer além da *shell*. O `Bloqueia` do KAM-259 e do KAM-077 ganha as arestas recíprocas. Nenhuma caixa muda. Números provisórios: renumeram-se na integração. | Coordenação do lote 25 |
| 1.42 | Novembro 2026 | **KAM-262 entregue.** O bloco tem as opções que foram ao fundador e a decisão dele de 2026-11-27: a opção 3, com as acções por perfil de chave (leitura e reinício para as chaves de operação, só a entrada num contentor para a do revisor) e uma linha por acção no `audit_log`. As sete caixas estão marcadas com evidência. **KAM-263** acrescentado, credor do KAM-074, com a implementação e a migração da acção nova. O `Bloqueia` do KAM-259 e do KAM-262 ganha a aresta recíproca. Número provisório: renumera-se na integração. | Equipa KAMBÁ |
| 1.43 | Novembro 2026 | **KAM-264 a KAM-268** acrescentados: o ambiente ponta a ponta de dev, pedido pelo fundador à coordenação, que o abre em tickets a 2026-11-30 e não o implementa aqui. O KAM-264 põe a pilha de dev verde, com a base migrada; o KAM-265 leva o Graph falso ao *compose* e recusa a base configurada fora de `dev`; o KAM-266 é a semente; o KAM-267 é o pagamento por confirmação manual, com a forma da transição, da cobrança e da referência por decidir pelo fundador; o KAM-268 é o comando que corre o circuito, e não substitui o KAM-108. O `Bloqueia` do KAM-187 ganha a aresta recíproca. Nenhuma caixa muda. Números provisórios: renumeram-se na integração. | Equipa KAMBÁ |
| 1.44 | Novembro 2026 | **KAM-264 entregue**, menos a caixa do `secrets_inventory`. A pilha de dev levanta-se de raiz com a base migrada (o serviço `migracoes`), com um `.env` gerado pelo `../tools/env_dev/gerar.py`, e o perfil `consumidores` fica verde. A imagem do AGR ganha o que lê no arranque e não trazia. | Equipa KAMBÁ |
| 1.45 | Novembro 2026 | **KAM-269** acrescentado, credor da caixa 8 do KAM-264, aberto pela coordenação por decisão do fundador de 2026-11-30: o alvo `uso` do inventário de segredos limpa-se, e o critério do KAM-264 não se lê só por `esquema` e `cobertura`. O `Bloqueia` do KAM-010 ganha a aresta recíproca. Nenhuma caixa muda. Número provisório: renumera-se na integração. | Equipa KAMBÁ |
| 1.46 | Novembro 2026 | **KAM-265 entregue.** O Graph falso do `../tools/meta-sim` é um serviço do *compose* de dev, o consumidor envia-lhe as respostas pela `KAMBA_META_GRAPH_BASE` (nome *proposta*) e fica só em redes internas, e em `staging` e `prod` a variável definida recusa o arranque. As nove caixas marcadas com evidência. | Equipa KAMBÁ |
| 1.47 | Novembro 2026 | **KAM-266 entregue.** O `../db/semente_dev.py` deixa na pilha de dev uma loja fictícia pronta a receber mensagens, com o *token* do canal cifrado, o catálogo publicado pelas rotas do COM e o índice cheio pelos eventos. Recusa qualquer ambiente que não seja a pilha local de `dev`. O `Pool` do COM passa a dizer o `application_name`, sem o qual nenhum evento do COM se publicava. | Equipa KAMBÁ |
| 1.48 | Novembro 2026 | **KAM-269 entregue.** O alvo `uso` do inventário de segredos sai com 0 na árvore real e continua a morder: a regra distingue o contrato de evento, o prefixo da instância e o dicionário, cada pedido de uma linha verifica-se por si, e trinta e quatro pedidos por constante, por referência da base ou por duplo levam a marca com a razão. As dez caixas marcadas com evidência. **Fecham a caixa 8 e a linha 1 do DoD do KAM-264.** Nenhum *gate* muda. Número provisório: renumera-se na integração. | Equipa KAMBÁ |
| 1.49 | Dezembro 2026 | **KAM-270, KAM-271, KAM-272, KAM-273, KAM-276, KAM-280, KAM-281** acrescentados: a primeira onda do ambiente real, por decisão do fundador de 2026-12-01 (`staging` em k3s, sem simuladores). Não são entregues no mesmo PR. O `Bloqueia` do KAM-076 e do KAM-266 ganha a aresta recíproca. O KAM-267 e o KAM-268 ganham a nota de que estão parados. Nenhuma caixa muda. Números provisórios: renumeram-se na integração. | Equipa KAMBÁ |
| 1.50 | Dezembro 2026 | **KAM-270 entregue**, com as caixas marcadas com evidência; das sete linhas obrigatórias, quatro foram aceites em bloco, e o fundador confirmou que basta. O `../docs/adr/ADR-L013-ambiente-de-validacao.md`, proposto, tem a lista fechada dos desvios do ambiente de validação, o que não se afrouxa, as peças da compra e as decisões do fundador de 2026-12-01. Por decisão reversível da coordenação, o KAM-272 ganha o critério do `git diff`, o KAM-276 a dependência do KAM-275, e o KAM-281 a frase do apagamento; os ensaios do §4.2 do ADR passam a critério no KAM-271 e no KAM-272. Só documentos. | Equipa KAMBÁ |
| 1.51 | Dezembro 2026 | **KAM-273 entregue**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **10 caixas, as 10 marcadas**; a letra do critério 2 leu-a o fundador: a mesma senha com outro sal SCRAM não é mudança. A pilha de `staging` sai com 0 duas vezes, de volumes limpos, sem reinícios ao fim de 5 minutos; o `gwy` e o `agr` recebem o que o arranque exige; a borda tem um `Caddyfile` próprio, comparado por ensaio com as rotas que os serviços declaram; e o passo da base é o `../db/preparar_staging.py`. Medido em `../docs/evidencia/KAM-273.md`. Nada muda em `prod`. | Equipa KAMBÁ |
| 1.52 | Dezembro 2026 | **KAM-277 (EPIC-05):** os blocos do KAM-276 e do KAM-281 ganham o que o fundador decidiu a 2026-12-01 e os achados que lhes cabem (o tecto manual e o `payment.failed` sem consumidor). O **KAM-280** deixa de agendar a expiração das reservas e fica com o prazo do dono, por decisão do fundador da mesma data. Nenhuma caixa muda. | Equipa KAMBÁ |
| 1.53 | Dezembro 2026 | **KAM-285, KAM-293** acrescentados, por decisão do fundador a 2026-12-01 (respostas no chat da coordenação), e não entregues no mesmo PR. O `Bloqueia` do KAM-076 ganha KAM-285, KAM-293. O `Bloqueia` do KAM-260 ganha KAM-293. As `Dependências` do KAM-078 ganham KAM-293 (decisão reversível da coordenação: antes de `prod`). Nenhuma caixa muda. Números provisórios: renumeram-se na integração. | Equipa KAMBÁ |
| 1.54 | Dezembro 2026 | **KAM-272 entregue**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **14 caixas, 12 marcadas**; a pilha inteira num cluster fica por medir, com credor no **KAM-294**, acrescentado no mesmo PR por decisão reversível da coordenação de 2026-12-02 (depende do KAM-271 e do KAM-272, com o `Bloqueia` recíproco; o KAM-281 passa a depender dele). Os manifestos da pilha de `staging` geram-se do *compose* (`../tools/k3s_staging/`), conferem-se contra ele e aplicam-se por um comando que recusa outro ambiente e prepara a base pelos passos do `../db/preparar_staging.py`. Medido num k3s local (`../docs/evidencia/KAM-272.md`). | Equipa KAMBÁ |
| 1.55 | Dezembro 2026 | **KAM-276 entregue em parte**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **10 caixas, 5 marcadas**, e as cinco que faltam pedem o nó ou as chaves do fundador. A loja de `staging` nasce pelo `../db/loja_staging.py`, que recusa `prod` e `dev` com duas travas independentes, passa os produtos pelo *screening* real e só declara ou sobe o stock; o *compose* de `staging` passa ao consumidor a credencial com a instância fixa. Medido sem o nó (`../docs/evidencia/KAM-276.md`). Nada muda em `prod`. | Equipa KAMBÁ |
| 1.56 | Dezembro 2026 | **KAM-271 entregue em parte**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **12 caixas, 10 marcadas e 2 vazias**. A instalação do k3s de `staging` ensaiou-se em três nós descartáveis e num nó só, e reinstalou o primeiro servidor do fundador como nó único, com o TLS pelo cert-manager validado por uma cadeia pública. A forma da máquina na matriz espera pelo fundador. A saída está em `../docs/evidencia/KAM-271.md`. | Equipa KAMBÁ |
| 1.57 | Dezembro 2026 | **KAM-294 entregue**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **10 caixas, 8 marcadas**; a saúde espera as chaves de terceiros do fundador (os três contentores do `gwy` e do `litellm`), e a segunda aplicação conta pela leitura da coordenação: só muda a marca `base-preparada`, de propósito. A pilha de `staging` aplicada no primeiro nó real pelo comando versionado, com os segredos internos gerados no próprio nó (`../docs/evidencia/KAM-294.md`). | Equipa KAMBÁ |
| 1.58 | Dezembro 2026 | **KAM-276, a primeira corrida no nó:** `semear --sem-activar` e `contar` no nó de `staging`, com identificadores da Meta fictícios por decisão do fundador, idempotente (23 linhas nas duas corridas). A loja passa a ler os segredos da base do Secret do nó, pelo molde do KAM-294; a `credencial` fica como achado, com credor no comando `segredos` do nó (`../docs/evidencia/KAM-276.md` §9). Nenhuma caixa muda. | Equipa KAMBÁ |
| 1.59 | Dezembro 2026 | **KAM-280 entregue em parte**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **seis critérios, cinco satisfeitos**; o 2 fica parcial (a reconciliação do ProxyPay e a cobrança esperam pelo KAM-278). O inventário dos *jobs* (`infra/k3s/staging/jobs.yaml`) e três `CronJob` entram — o prazo do dono, a retenção com as partições e a verificação da auditoria, estas duas pela decisão do fundador de 2026-12-02 (A e A) —, medidos num k3s de ensaio; anexo `docs/evidencia/KAM-280.md`. Nenhuma caixa muda. Números provisórios: renumeram-se na integração. | Equipa KAMBÁ |
| 1.60 | Dezembro 2026 | **KAM-281 entregue em parte**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **8 caixas, 3 marcadas**, e as cinco que faltam pedem a campanha no nó, com as chaves do fundador e os PR da onda fundidos. O guião é o `../docs/runbooks/compra-real-staging.md` e o comando o `../tools/compra_real/`. | Equipa KAMBÁ |
| 1.61 | Dezembro 2026 | **KAM-285 entregue**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **nove caixas, nove marcadas**. A borda de `prod` toma a forma da de `staging` sem o `pay`, pela opção que o fundador escolheu a 2026-12-03 e que a caixa 1 regista; a forma dos registos é a mesma em `staging`. A linha (l) do ADR-L013 deixa de dar o prefixo do `/onboarding` como diferença de `staging`, e o dicionário emenda a 1.157 (§3.76). A letra do critério 4 passa de `check` a `lint` e `canario`, que são os comandos do CLI (emenda da coordenação). | Equipa KAMBÁ |
| 1.62 | Dezembro 2026 | **Aresta recíproca, sem alteração de conteúdo:** o `Bloqueia` do KAM-281 ganha o **KAM-297** (EPIC-05), o pagamento simulado na *sandbox* que o guião passa a usar. Nenhuma caixa muda. Número provisório: renumera-se na integração. | Equipa KAMBÁ |
| 1.63 | Dezembro 2026 | **KAM-293 entregue**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **dez caixas, dez marcadas**. O *compose* de `prod` dá ao `gwy` e ao `agr` o que o arranque exige, pelo ficheiro de segredos do KAM-260, e o Chatwoot arranca com as pastas dele e o papel criado pelo passo de `staging` no *deploy* (`../db/preparar_prod.py`), pelas seis decisões do fundador de 2026-12-03 que o bloco regista. Um ensaio compara os quinze serviços com imagem daqui com o código, e a lista fechada do que fica de fora está no bloco. Número provisório: renumera-se na integração. | Equipa KAMBÁ |
| 1.64 | Dezembro 2026 | **KAM-296 entregue em parte**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **oito caixas, quatro marcadas**; a instalação no nó e a resposta pela Graph API esperam o *token* real do canal e a coordenação com o fundador. O *token* do canal da loja de `staging` ganha uma via no modelo do KAM-294: a secção `cifrados` da configuração do k3s, e o `segredos` cifra-o no consumidor em execução, com a KEK dele, sem o *token* passar por esta máquina; a `credencial` do `../db/loja_staging.py` passa a recusar e a dizer por onde ele entra (`../docs/evidencia/KAM-296.md`). Número provisório: renumera-se na integração. | Equipa KAMBÁ |
| 1.65 | Dezembro 2026 | **KAM-257 entregue**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **seis caixas, seis marcadas**. A 18333 do `seaweedfs` passa a exigir certificado: mTLS no gRPC de todos os componentes do `weed server`, com o segredo novo `storage_grpc_tls` pelo cofre, escrito no `tmpfs` pela `entrypoint` e lido pelas `WEED_GRPC_*`; medido pelos dois *compose* (o `PutIdentity` recusado nas três formas, o anónimo a 403, o S3 assinado e as identidades do *filer* a 200). Regra nova `r_grpc_do_armazenamento_com_mtls` no `compose_prod`, com seis casos de canário; o manifesto do k3s de `staging` regenerado. A **D6** fechou por SeaweedFS (decisão do fundador de 2026-12-05, registada no bloco, no `../docs/tecnica/00` §13.3 e na Carta §4.2), e a linha de risco da 18333 passa a fechada; as perguntas da D6 do KAM-076 e do KAM-079, o resumo do KAM-079 e as duas linhas de risco que dependiam dela dizem-na fechada. O passo `bucket` do `../db/preparar_staging.py` (e do `aplicar` do k3s) leva o certificado de cliente ao `weed shell`. A mudança ao *compose* de `prod` aprovada pelo fundador a 2026-12-05, registada no bloco. Anexo `../docs/evidencia/KAM-257.md`. | Equipa KAMBÁ |
| 1.66 | Dezembro 2026 | **KAM-263 entregue**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **onze caixas, onze marcadas**, com cinco decisões do fundador de 2026-12-05 na secção «Decisões do fundador» do bloco: as duas listas de serviços aprovadas como estavam; o reinício, no fecho de uma sessão de revisão, de cada serviço em que ela entrou, com a sua linha antes; o que a revisão adversarial deixou fora do âmbito vai ao espelho privado; a falha fechada desse reinício mantém-se. **KAM-308** acrescentado, credor da decisão 4: ligações à base reservadas ao papel do portão e um registo local, só root, dos serviços que o fecho deixou por reiniciar. Fase 1, P1, S, depende do KAM-263, cujo `Bloqueia` o ganha. Um bloco e uma linha na «Tabela Resumo». Cada chave de *break-glass* declara um perfil, operação ou revisão, e a sessão aberta ganha as acções do perfil pelo portão: o estado, os registos e o reinício de um serviço da lista, e, só em `staging` e só no perfil de revisão, a entrada num contentor da lista, nunca a base, como o utilizador do serviço. Cada acção escreve antes de correr uma linha `breakglass.action` (emenda 1.165 do dicionário, revisão `0099`), com falha fechada. O *host* fica NÃO VERIFICADO até ao KAM-077. Escrita como 1.65 e renumerada na integração, depois do KAM-257. O número KAM-308 vem depois dos quatro tomados por outros ramos ainda por fundir. | Equipa KAMBÁ |
| 1.67 | Dezembro 2026 | **KAM-309 acrescentado e entregue em parte**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **seis caixas, quatro marcadas**; as 30 voltas no nó esperam a reaplicação. Cada `CronJob` de `staging` passa a ter o contentor de espera pela base dos passos do KAM-294, conferido pelo lint: o `prazo-do-dono` e o `encomendas-sem-referencia` saíam com 1 em parte das voltas, por perguntar pelo nome da base antes de as regras de rede do k3s conhecerem o Pod (`../docs/evidencia/KAM-309.md`). O `Bloqueia` do KAM-280 e do KAM-294 ganha a aresta recíproca. Escrita como 1.66 e renumerada na integração, depois do KAM-263 e do KAM-308. | Equipa KAMBÁ |
| 1.68 | Dezembro 2026 | Escrita como 1.66 e renumerada na integração, depois do KAM-263, do KAM-308 e do KAM-309. **KAM-310 acrescentado e entregue em parte**, com a secção «Verificação dos Critérios de Aceitação» no bloco: **nove caixas, sete marcadas**; a medição no nó espera a fusão. O fundador aprovou a 2026-12-06 o texto da política, com `server_tokens off` no `default.conf`, e o alargamento do lint, e autorizou apagar à mão os objectos manuais antes do `aplicar`. A página da política de privacidade de `staging`, posta à mão no nó a 2026-12-03, passa ao compose de `staging` com a rota exacta na borda (`../docs/evidencia/KAM-310.md`). O `Bloqueia` do KAM-272 e do KAM-273 ganha a aresta recíproca | Equipa KAMBÁ |
| 1.69 | Dezembro 2026 | Escrita como 1.68 e renumerada na integração, depois do KAM-310. **KAM-308 entregue em parte**, com as «Decisões do fundador» de 2026-12-06 (as quatro aprovadas como estão; a revisão `0100` não foi usada) e a secção «Verificação dos Critérios de Aceitação» no bloco: **sete caixas, cinco marcadas**; a medição num *host* de `staging` espera o KAM-077. A base de `staging` e a de `prod` reservam duas ligações (`reserved_connections`, no *compose*), e o papel `kamba_breakglass` é o único membro de `pg_use_reserved_connections`, pelo `../db/bootstrap.py` e não por uma revisão: só o superutilizador concede um papel predefinido (emenda 1.166 do dicionário). O fecho que deixa serviços por reiniciar escreve a sessão e os serviços no *journald* do *host* antes de sair, e sai com 74 se essa escrita falhar; a decisão 5 do KAM-263 mantém-se. O *gate* de base passa a levantar o PostgreSQL com a mesma reserva. | Equipa KAMBÁ |
| 1.70 | Dezembro 2026 | Escrita como 1.69 e renumerada na integração, depois do KAM-308. **KAM-267 fechado como substituído**, sem entrega, por decisão do fundador de 2026-12-06 («Fechar KAM-267», no chat da coordenação). O bloco ganha as secções «Decisão do fundador» e «Verificação dos Critérios de Aceitação»: **nove caixas, nenhuma marcada**, cada uma `não aplicável — substituído`. O pagamento passa a provar-se no ambiente real, em `staging` (KAM-270 a KAM-284): a forma no KAM-277, o caminho até `paga` no KAM-279 e o aviso ao cliente no KAM-284. O credor que o KAM-266 lhe dava, o `produtor` do `order.paid`, já foi pago pelo KAM-282. O KAM-268 continua parado pela decisão de 2026-12-01 e não muda | Equipa KAMBÁ |
| 1.71 | Dezembro 2026 | **KAM-309:** o critério 2 mediu-se no nó a 2026-12-06, depois do `aplicar` da `3725694a`: 31 voltas seguidas do `prazo-do-dono` e 7 do `encomendas-sem-referencia`, todas `Completed`; mas 4 pacotes rejeitados à frente do `dns` às 20:55:06, no minuto em que os dois `CronJob` nascem juntos. Por decisão do fundador de 2026-12-06, o critério fica **parcial** e por marcar, o ticket não fecha, e a corrida vai a um ticket próprio, credor, que se abre noutro PR. As caixas continuam seis, quatro marcadas. Anexo `../docs/evidencia/KAM-309.md` §7. Escrita como 1.69 e renumerada na integração, depois do KAM-308 e do KAM-267. | Equipa KAMBÁ |
| 1.72 | Dezembro 2026 | Escrita como 1.69 e renumerada na integração, depois do KAM-308, do KAM-267 e do KAM-309. **KAM-078, segunda volta da preparação**, sem secção de verificação: o ticket continua aberto. O deploy em `staging` pelo `python -m release staging`, o `aplicar` do k3s com reversão automática para a revisão de antes, medido no nó: o deploy da `main` implantado, e uma release deliberadamente inválida revertida em 193 s sem intervenção, com a borda a 200 o tempo todo. Três perguntas novas ao fundador: o gatilho automático contra a regra `chave-estatica-no-ci`, a guarda do *smoke* sem listas de produção, e o ensaio das 1.500 mensagens sem simuladores | Equipa KAMBÁ |
| 1.73 | Dezembro 2026 | Escrita como 1.72 e renumerada na integração, depois do KAM-078. **KAM-319** acrescentado, sem implementação, por decisão do fundador de 2026-12-06 sobre o critério 2 do KAM-309: a corrida dos dois `CronJob` de `staging` que nascem no mesmo minuto. O ticket mede no nó, contentor a contentor, de onde vêm os pacotes rejeitados à frente do `dns`, propõe ao fundador como a fechar e mede a opção escolhida. Depende do KAM-309, cujo `Bloqueia` o ganha, e passa a ser o credor do critério 2 e da linha 1 da DoD dele. | Equipa KAMBÁ |
| 1.74 | Dezembro 2026 | **KAM-321** acrescentado e entregue no mesmo PR, menos a medição no nó, que espera pela fusão. O `worker-canal-entrada` reiniciou uma vez no `aplicar` da `5b069737`, com `excepcao_nao_tratada:Error` antes do `midia_ligada`. A causa provável, um `connect` à base antes de as regras de rede do Pod novo chegarem, é INDÍCIO. Os `Deployment` de serviço que montam a marca `base-preparada` passam a levar o contentor `espera-pela-base` dos `CronJob` (KAM-309), e o lint prende-o nos dois sentidos. O `Bloqueia` do **KAM-309** ganha o 321. | Equipa KAMBÁ |
| 1.75 | Dezembro 2026 | **KAM-322** acrescentado, sem implementação: às 20:46:32 UTC de 2026-12-07 a substituição do Pod do Postgres de `staging` derrubou 5 Pods do `worker-canal` com `excepcao_nao_tratada:DatabaseError`, porque os `pg.Client` de longa duração não têm ouvinte de `error`; a varredura acha a mesma forma nos sete `Client` da fábrica `ligar`, em dois `Pool` sem ouvinte e em cinco com ouvinte só no conjunto, e vale também em `prod`. E o critério 4 do **KAM-321** fica **NÃO VERIFICADO**, com a linha de base lida no nó (1 reinício no arranque em cerca de 54) e o credor no próximo `aplicar` da `186757bb` ou posterior. | Equipa KAMBÁ |
| 1.76 | Dezembro 2026 | **KAM-322** entregue, menos a substituição do Postgres no nó, que espera pela fusão (critério 6, NÃO VERIFICADO, com credor). Os `Client` de arranque saem com desfecho próprio (`sairQuandoCair`), os da fábrica `ligar` largam só o seu no `ligacaoPorFila` do `core-ts`, e os `Pool` levam os dois ouvintes (`vigiarConjunto`). Um ensaio por forma e o inventário das 30 ligações matam os nove mutantes do código e os 17 de sítio | Equipa KAMBÁ |
| 1.77 | Dezembro 2026 | Escrita como 1.77; renumera-se na integração se outra fundir antes. **KAM-319** entregue: medida no nó, só com leituras, a origem de cada pacote rejeitado à frente do resolvedor, ligada ao Pod e ao contentor (todos na espera, nenhum no contentor do *job*, e a corrida é de cada Pod novo e não do minuto partilhado). O fundador escolheu a opção A, que muda a letra do critério 2 do KAM-309 e do critério 3 deste para contar só o contentor do *job* e o segundo do fim da espera. Os 15 minutos partilhados medidos depois dela fecham o critério 3 deste e o critério 2 e a linha 1 da DoD do KAM-309. Anexo novo: `../docs/evidencia/KAM-319.md` | Equipa KAMBÁ |
| 1.78 | Dezembro 2026 | Escrita como 1.78; renumera-se na integração se outra fundir antes. **KAM-078 fechado** pelas decisões do fundador de 2026-12-09, trazidas pela coordenação: o gate 5 pela opção A (o `ADR-L014`, citado no comentário do *job* `gates-reservados`, e o `make ci-18` passa de 1 achado a 0); o gatilho `merge → staging` pela C; a guarda do *smoke* a abortar em `staging`; e o ensaio das 1.500 mensagens adiado para o KAM-102. O bloco ganha as secções «Decisões do fundador de 2026-12-09» e «Verificação dos Critérios de Aceitação», com **nenhuma caixa marcada** e as treze devolvidas com credor (a reversão em `staging`, 193 s, fica parcial: a letra pede o `release.lock`), e com a tabela «O que outros blocos esperam do KAM-078», que passa cada um a um credor novo; o `Bloqueia` ganha o KAM-328. A segunda volta deixa de dizer que a sonda lia a cada 2 s: lia a cada 4 s, aproximadamente. **KAM-328** acrescentado, sem implementação: o gatilho por puxar, credor do *pipeline* do KAM-078, que começa pelas três decisões prévias do runbook §6.3 (registo, *scanner* e etiquetas). | Equipa KAMBÁ |
| 1.79 | Dezembro 2026 | Escrita como 1.79; renumera-se na integração se outra fundir antes. **KAM-322**, critério 6 medido em `staging` a 2026-12-10 e não satisfeito: depois da substituição do Postgres, o `entrada` e o `consumidor` do `worker-canal` voltaram a arrancar com a base em baixo e saíram pela `excepcao_nao_tratada`, porque o arranque não apanhava o `connect` recusado. Passam a sair com `arranque_falhou`, como o `publicador`, com o ensaio `arranque.test.ts`; o critério fica NÃO VERIFICADO até se repetir a medição depois de um `aplicar` com a correcção | Equipa KAMBÁ |
| 1.80 | Dezembro 2026 | Escrita como 1.80; renumera-se na integração se outra fundir antes. **KAM-322 fechado**: o critério 6 medido outra vez em `staging` a 2026-12-10, depois do `aplicar` da `b534df86`, com o registo dos 34 Pods de serviço seguido desde antes da substituição do Postgres. Nenhum saiu pela `excepcao_nao_tratada`; os cinco do `worker-canal` com ligações de arranque saíram com o desfecho próprio e voltaram, e os outros 30 não reiniciaram. A caixa do critério 6 e a primeira da DoD ficam marcadas | Equipa KAMBÁ |
| 1.81 | Dezembro 2026 | Escrita como 1.79 e renumerada duas vezes na integração: depois da 1.79 do KAM-322, e depois da 1.80 do fecho do KAM-322 (#388). **KAM-328, primeira volta**, sem *workflow*: as três decisões prévias do fundador de 2026-12-09 ficam no bloco, na secção «Primeira volta (2026-12-09): as três decisões prévias». As etiquetas `dinheiro`, `seguranca` e `isolamento` foram criadas pelo `gh`. A visibilidade dos pacotes volta ao fundador, porque a API REST de pacotes não tem rota que a mude e um pacote publicado por *workflow* nasce privado. O *scanner* fica medido (Trivy e Grype contra a imagem `gwy`) e proposto. O desenho do *job* do cluster mede que o `aplicar` escreve objectos do cluster e lê `kube-system`, o que diverge da letra do critério 5. O bloco ganha a «Verificação dos Critérios de Aceitação», com as caixas devolvidas a credor. O gate 5 ganha dono, o **KAM-335** (EPIC-01). As respostas do fundador de 2026-12-10 entram no bloco: o Trivy decide o gate 14 e o Grype corre só para relatório; a visibilidade muda-a ele na web; e a letra do critério 5 é emendada para `Role` estreitas por `resourceNames`. **Segunda volta**: o *workflow* de *release*, a imagem do *runner*, o *job* que puxa (espaço `kamba-release`, só `Role`), o `--sem-objectos-do-cluster` do `aplicar` e a regra da `fase` das migrações; nada aplicado ao cluster. | Equipa KAMBÁ |
| 1.82 | Dezembro 2026 | Escrita como 1.82; renumera-se na integração se outra fundir antes. **KAM-328: a primeira corrida em `main`** (`48614437068`, sobre `51af54fb`). Medidos o *digest* do *metadata-file*, o OIDC do `cosign`, o envelope do `verify-attestation`, as assinaturas das 7 imagens sem credenciais, a regra da `fase` e o *lock* real. Os critérios 2 e 4 ficam satisfeitos. O critério 8 fica parcial: o *job* `aprovacao-medida` abortou por `bash -e`, e corrige-se no mesmo PR. Falta a instalação do *job* no cluster, do operador. | Equipa KAMBÁ |
| 1.83 | Dezembro 2026 | Escrita como 1.82 e renumerada na integração, depois da 1.82 do KAM-328 (#391). O bloco do **KAM-328** deixa de falar da dispensa por número: desde o **KAM-336** (EPIC-01), a regra da `fase` mede as revisões que o commit acrescenta face a uma base, e corre em PR sem bloquear. | Equipa KAMBÁ |
| 1.84 | Dezembro 2026 | Escrita como 1.84; renumera-se na integração se outra fundir antes. **KAM-328: a instalação em `staging`**, autorizada pelo fundador. Medidos no cluster o RBAC do `puxador`, o `tokenFile`, a rota até ao Alertmanager e a verificação das assinaturas. A primeira puxada falhou antes dos serviços: o *kubelet* recebe 403 do GHCR, com o INDÍCIO de uma credencial antiga no nó; o *job* foi desinstalado. A guarda do *smoke* não correu. Nenhuma caixa muda. | Equipa KAMBÁ |
| 1.85 | Dezembro 2026 | Escrita como 1.84, renumerada para 1.85 na integração do #395; renumera-se outra vez se o #397 fundir antes. O bloco do **KAM-328** com a decisão do fundador de 2026-12-10 no **KAM-336**: a inferência sobre o `expand-only` fica medida e decidida («(i) downgrade com corpo (rec.)»), e a regra da `fase` corre no gate 8. | Equipa KAMBÁ |
| 1.86 | Dezembro 2026 | Escrita como 1.85, renumerada para 1.86 na integração do #394; renumera-se outra vez se outra fundir antes. **KAM-328: a reinstalação e a primeira implantação em `staging`.** O 403 do GHCR fica CONFIRMADO como a credencial do `ghcr.io` no nó, que o fundador mandou tirar. A primeira puxada falhada tinha tirado a marca `base-preparada`. A reinstalação implantou a `corrida` 16 (`60f81ebe`), repôs a marca e gravou `implantado` com o *smoke* `abortado`. O critério 6 fica satisfeito. | Equipa KAMBÁ |
| 1.87 | Dezembro 2026 | **KAM-333, decisão «3A» do fundador de 2026-12-11:** na lista fechada do arranque de `prod`, a entrada do `worker-canal-entrada` passa do `KAMBA_SECRET_AGR_INTERNAL_TOKEN` para o `KAMBA_SECRET_HND_INTERNAL_TOKEN`, a credencial própria que apresenta ao HND. | Equipa KAMBÁ |
| 1.88 | Dezembro 2026 | Escrita como 1.87 e renumerada na integração, depois da 1.87 do KAM-333; o ticket foi escrito como KAM-341 e passou a KAM-342, que o #407 tomou o número. **KAM-342** acrescentado e entregue no mesmo PR: o `cloud-init` do `host-base` (WireGuard e *break-glass*) e o *runbook* de exportação pedem ao Doppler a configuração pelo *slug* (`stg`, `prd`), que o fundador confirmou a 2026-12-11. **Aresta recíproca:** o `Bloqueia` do KAM-075. | Equipa KAMBÁ |
| 1.89 | Dezembro 2026 | **KAM-344** acrescentado e entregue no mesmo PR, por decisão do fundador de 2026-12-11 («kamba (stg, prd)»; «B, ticket próprio») e de 2026-12-13 para o `Makefile` e o `puxar.py` («Aceito 1 e 2 (rec.)»): o projecto Doppler passa a `kamba`, e o gate 2 e a guarda do *smoke* separam os ambientes pelo par (projecto, configuração). Releitura no critério 5 do KAM-075; o critério 4 do KAM-342 perde a dependência do `--project`. **Arestas recíprocas:** o `Bloqueia` do KAM-075 e do KAM-342. | Equipa KAMBÁ |
| 1.90 | Dezembro 2026 | **KAM-346:** a lista fechada do bloco do KAM-293 ganha a linha `worker-canal-entrada` / `KAMBA_META_GRAPH_BASE`. A entrada e o HND (que não está no *compose* de `prod`) passam a ler a base da Graph só em `dev`, para o aviso de consentimento e as mensagens do HND irem ao Graph falso nas jornadas do cliente, e recusam-na fora de `dev`, como o consumidor. É a mesma entrada da `LISTA_FECHADA` do `tools/compose_prod`. | Equipa KAMBÁ |
| 1.91 | Dezembro 2026 | O `Bloqueia` do **KAM-272** ganha o **KAM-350** (EPIC-01), que faz o `aplicar` recusar imagens e manifestos de um commit fora de `publico/main`. | Equipa KAMBÁ |
| 1.92 | Dezembro 2026 | **KAM-268 fechado sem entrega**, por decisão do fundador de 2026-12-15 («Sim, fecha-o»): substituído pela E3 (o ticket que a sessão da E3 abre), a conversa sintética contra o *staging* real. As onze caixas ficam devolvidas à E3. | Equipa KAMBÁ |
| 1.93 | Dezembro 2026 | O `Bloqueia` do **KAM-272** ganha o **KAM-351** (EPIC-02), que corre a jornada do cliente depois do `aplicar` como gate G2 em aviso. O fecho do **KAM-268** nomeia o ticket da E3 que o substitui: o KAM-351. | Equipa KAMBÁ |
| 1.94 | Dezembro 2026 | **KAM-366** e **KAM-367** acrescentados, da auditoria de paridade `staging`↔`prod` de 2026-12-16 (decisão do fundador: «dados sintéticos; não desligar a protecção»). O KAM-366 cria a fixture sintética de go-live e liga `KAMBA_GOLIVE_SINTETICO` em `staging`, para o gate do KAM-069 correr fora de `prod`; o KAM-367 semeia a conta e a *inbox* sintéticas do Chatwoot, para o handoff, o concierge e a revogação do off-boarding. Ambos **por implementar**, para revisão do fundador. Sem arestas recíprocas (`Dependências: —`). | Equipa KAMBÁ |
| 1.95 | Dezembro 2026 | **KAM-370** acrescentado, da medição viva em `staging` (G3) que o KAM-366 e o KAM-367 deixaram por fazer. Liga um consumidor em tempo de execução ao gate de go-live do KAM-366 e mede-o vivo, mede o handoff, o concierge e a revogação do off-boarding do KAM-367 contra um Chatwoot em execução, e reconfirma a HIPÓTESE do KAM-294 (medida a 200 na evidência do KAM-233). **Por implementar — ticket para revisão do fundador.** Depende do KAM-366 e do KAM-367, com o `Bloqueia` recíproco dos dois actualizado. Escrito como KAM-368 e renumerado para KAM-370 na integração, depois de fundido o #467. | Equipa KAMBÁ |
| 1.96 | Dezembro 2026 | **KAM-371** acrescentado, da activação do gate de go-live (opção A do fundador de 2026-12-17): um consumidor em tempo de execução para `exigir_go_live` (KAM-069) na transição do tenant para `ativo`, nos semeadores `db/loja_staging.py` e `db/semente_dev.py` antes do `advance_case`, com o `kamba_core` trazido à imagem `db/Dockerfile` por `PYTHONPATH` (sem dependências novas). **Por fundir — para revisão do fundador.** Sem dependências; `Bloqueia` o KAM-370, cujo `Dependências` ganha o KAM-371. Assenta sobre o KAM-370 (#468), gama contígua. ADR-L017; alternativas B e C mortas. | Equipa KAMBÁ |
| 1.97 | Dezembro 2026 | **KAM-371 fechado**: a secção de verificação com a evidência do #470, e `docs/evidencia/KAM-371.md`. A corrida viva do semeador fica no KAM-370. | Equipa KAMBÁ |
| 1.98 | Dezembro 2026 | **KAM-370 fechado**: o go-live vivo pelo estado do tenant (emenda do critério 1, opção A do fundador), a revogação viva com a HIPÓTESE do KAM-294 reconfirmada, e o handoff vivo depois do KAM-376; o concierge passa ao KAM-377 (o `postDraft` nunca foi escrito) e a falha a meio do handoff ao KAM-378. | Equipa KAMBÁ (redigido por agente) |
| 1.99 | Dezembro 2026 | **KAM-366 implementado**, por medir em `staging`: os valores da fixture passam a claramente fictícios (`fornecedor-ficticio:finalidade-ficticia`, `mapa_ref=0.0+000000000000`), as decisões do fundador de 2026-12-20 ficam ratificadas no ticket, e o arranque do `agr` passa a ler a fixture fora de `prod` e a recusar arrancar em `prod` com ela (`exigir_ambiente`). | Equipa KAMBÁ (redigido por agente) |
| 1.100 | Dezembro 2026 | **KAM-366 fechado**: medido em `staging` a 2026-12-21, depois da implantação do #495 pelo `puxar`, o `agr` arranca com a fixture fictícia e regista `golive_sintetico_carregado`; evidência em `docs/evidencia/KAM-366.md`. | Equipa KAMBÁ (redigido por agente) |

> **Tabela congelada na 1.100.** Desde o KAM-419, cada alteração deste documento regista-se num fragmento de versão sem número, um ficheiro por alteração, em `specs/versoes/specs/EPIC-08_Topologia_Operacao/`; o cabeçalho fica nesta versão. A regra está em `.claude/rules/fabrica.md`.
