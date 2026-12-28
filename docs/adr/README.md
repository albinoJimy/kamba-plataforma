# ADRs locais

Este directório guarda **ADRs locais**: decisões de implementação tomadas no
âmbito de um ticket, em formato MADR.

## Porque é que não são `ADR-021`, `ADR-022`…

`specs/01_Engineering_Standards_e_Handoff.md` §5 diz:

> **ADRs em formato MADR.** Novos ADRs numeram-se após o último canónico
> (`../tecnica/00` §8; actualmente ADR-019).

Essa frase está desactualizada: `../tecnica/00` §8 contém **vinte** ADRs canónicos,
`ADR-001` a `ADR-020` — o `ADR-020` (módulos de entrada) foi acrescentado por
decisão do fundador a 2026-10-09 e está marcado FIXA em `specs/00_KAMBA_Carta.md`
§4.2. Numerar um ADR local como `ADR-020` colidiria com ele.

A segunda razão é mais importante do que a colisão: **um ADR local não é um ADR
canónico**, e dar-lhe um número da mesma sequência faz parecer que é. Os ADRs
canónicos vivem num só sítio (`../tecnica/00` §8) e governam o produto todo; estes
governam uma escolha de implementação dentro de um ticket e podem ser
substituídos por quem fizer o ticket seguinte.

Por isso usa-se um espaço de numeração separado:

```
docs/adr/ADR-L<NNN>-<slug>.md
```

`L` de local, numerado a partir de `001`, independente da sequência canónica.

## Quando é que uma decisão sobe de local a canónica

Quando passa a governar mais do que o seu ticket — porque outro subsistema
depende dela, ou porque contradiz um ADR em vigor. Nesse caso entra em
`../tecnica/00` §8 com o número canónico seguinte, a contagem em `../tecnica/INDICE.md`
§5 é actualizada, e o ADR local passa a apontar para ele.

## Índice

| ADR | Decisão | Ticket | Estado |
|---|---|---|---|
| [ADR-L001](ADR-L001-toolchain.md) | Toolchain do monorepo: `make` como fachada, `node --test`, TypeScript 5.x, Starlette no AGR | KAM-001 | Aceite |
| [ADR-L002](ADR-L002-injeccao-de-segredos.md) | Injecção de segredos por variáveis de ambiente no arranque do contentor, e não por ficheiros em `tmpfs`. Emenda *proposta* no §7 (KAM-250): as chaves virtuais do LiteLLM vivem num projecto Doppler próprio e o AGR lê-as pela API, por decisão do fundador de 2026-11-24 | KAM-010 | Aceite |
| [ADR-L003](ADR-L003-verificacao-do-ruleset.md) | O *ruleset* de `main` verifica-se com um *token* de **leitura** (`administration: read`), que compara e nunca aplica, fora do CI deste repositório | KAM-137 | Aceite |
| [ADR-L004](ADR-L004-fila-e-tranca-do-agr.md) | A fila `agr-inbound` consome-se em **TypeScript**, por um *shim* que chama `/internal/turn`; e um turno por conversa serializa-se por *advisory lock* de **sessão** | KAM-025 | Aceite |
| [ADR-L005](ADR-L005-degradacao-e-concierge.md) | Com a política `concierge` activa, a resposta do **modo determinístico também vai a aprovação humana**: os dois mecanismos somam-se e não se substituem | KAM-037 | Aceite |
| [ADR-L006](ADR-L006-origem-do-golden-set.md) | O *golden set* admite as **três origens do KAM-040** — `sintetico`, `t2_anonimizado` e `real_consentido` —, com **registo de consentimento obrigatório** nos reais; a barreira passa a ser a defesa em vez da exclusão | KAM-169 | Aceite |
| [ADR-L007](ADR-L007-ferramenta-de-iac.md) | Infraestrutura como código em **OpenTofu 1.10.6** (MPL-2.0; Terraform fica fora por BUSL) mais **cloud-init** no primeiro arranque (Ansible fica fora por GPL-3.0 e por exigir SSH antes do WireGuard); o fornecedor entra por uma costura `infra/modules/provider-<nome>/` que o gate 2 verifica | KAM-075 | Aceite |
| [ADR-L008](ADR-L008-allowlist-de-colunas-em-unidade-menor.md) | Uma coluna `*_minor` pode existir em `platform` desde que esteja declarada em `EM_UNIDADE_MENOR` com a razão pela qual **não é um saldo**, verificada nos dois sentidos e com o tipo `bigint` afirmado; `saldo`, `balance` e `_kz` continuam proibidos **sem excepção**, com canário que o prova. Ratificada pelo fundador a 2026-11-03 | KAM-172 | Aceite |
| [ADR-L009](ADR-L009-ensaio-da-valkey.md) | O ensaio de compatibilidade da Valkey **está incompleto** e por isso nada muda — e o fundador **deferiu** a D12 com a *flag* em vigor (decisão relatada, §2): BullMQ CONFIRMADO contra uma Valkey real (suite do *gate* 8), Sidekiq apenas INDÍCIO, e o Medusa **não aplicável** (usa módulos em memória). A **D12 continua aberta** e a ADR-P09 continua proposta; o que o ticket protege é a *forma* da decisão (serviço `queue`, imagem e cliente por variável), não a decisão | KAM-076 | Aceite |
| [ADR-L010](ADR-L010-mensagens-de-commit-no-gate-2.md) | O *gate* 2 passa a ler as mensagens dos *commits* **próprios de um PR** (do primeiro ao segundo pai do *merge ref*) e a recusar as que estão fora da forma, sem *job* novo e com as quatro `exemptHeaderPatterns` intactas — pelo que nenhum *commit* de `main` e nenhum *merge* de integração avermelha. Autorizado pelo fundador a 2026-11-03 | KAM-174 | Aceite |
| [ADR-L011](ADR-L011-segundo-facilitador-appypay.md) | A AppyPay como segundo facilitador fica **adiada**, com quatro gatilhos escritos e o rascunho de `ProviderCapabilities`: a documentação pública confirma a consulta de estado e a liquidação directa, e o *webhook* não mostra assinatura; só se escreve o adaptador com *webhook* assinado **ou** consulta de estado confirmada por escrito (ADR-013) | KAM-057 | Proposto |
| [ADR-L012](ADR-L012-pesquisa-no-piloto.md) | A pesquisa no Piloto, por decisão do fundador de 2026-11-16: o *eval-gate* do `golden_search` corre no CI como **aviso** (não exigido) enquanto o *dataset* for 100% sintético; o relatório de *tokens* não resolvidos corre **só sobre o *dataset***, sem nada guardado em produção; e o Piloto fica **só lexical**, com o modelo do `kamba-embed`, o híbrido e a sua calibração adiados para depois do Piloto, com credor no `specs/INDICE.md` §6. A parte «só lexical» (a Decisão 3) ficou substituída a 2026-12-22 pela decisão 5 da ANALISE-56 §8.2: a pesquisa híbrida entra em P pelo KAM-415 (a confirmar por parecer); o *eval-gate* e o relatório de *tokens* mantêm-se | KAM-199 | Aceite; Decisão 3 substituída (2026-12-22) |
| [ADR-L013](ADR-L013-ambiente-de-validacao.md) | O ambiente de validação da primeira onda: `staging` num k3s em servidores do fundador, por decisão dele de 2026-12-01, com a lista fechada do que se afrouxa, o que não se afrouxa, as peças reais da compra e a prova de que `prod` recusa cada linha. Vale só para este ambiente: não decide a orquestração do Piloto, não altera a ADR-P06 e não cria um quarto ambiente. As linhas esperam pela decisão do fundador, uma a uma | KAM-270 | Proposto |
| [ADR-L014](ADR-L014-gates-reservados-sem-bloquear.md) | Os *gates* reservados correm em cada PR **sem bloquear** (`continue-on-error`, fora do `needs` do agregador e dos contextos exigidos) até o ticket que os cria os ligar, e só os que a tabela do ADR lista: hoje nenhum, desde que o KAM-335 ligou o gate 5. Por decisão do fundador de 2026-12-09 (opção A do runbook do KAM-078 §6.2); fecha o único achado do *lint* do gate 18 | KAM-078 | Aceite |
| [ADR-L015](ADR-L015-padroes-partilhados-do-fluxo-do-cliente.md) | Treze padrões partilhados para o código que fala com o cliente de WhatsApp, para que um agente nem consiga escrever os defeitos de 2026-12-14: `id_estavel` com semente imutável (P1), molde de máquinas com saída por prazo (P2), envio e catálogo de textos de fonte única com substituta (P3), versão do modo na resposta (P4), contrato de erro entre serviços (P5), catálogo de intenções e erros da Graph (P6), moldes (P7), *hooks* de edição (P8), skill de domínio (P9) e documentação executável (P10); e a extensão «verticais como configuração» do KAM-345 — `montar_grafo` parametrizado pelas tabelas da vertical (P11), catálogo fechado dos tipos de nó de trabalho com arestas derivadas (P12) e *select-first* nos nós de trabalho (P13). Aprovados pelo fundador a 2026-12-15 (P1–P10, na forma) e a 2026-12-18 (P11–P13, na direcção e no catálogo; a forma no ticket de cada um). Construídos o P8 e o P9 (KAM-345), o `id_estavel` de Python do P1 (KAM-333), o P11 (KAM-373) e o P12 (KAM-374) | KAM-345 | Aceite |
| [ADR-L016](ADR-L016-jornadas-do-cliente-em-aviso.md) | As jornadas do cliente (gate G1, `make ci-g1`) correm em cada PR **sem bloquear** (`continue-on-error`, fora do `needs` do agregador, dos contextos exigidos e do `make ci`) durante uma semana de medição de falsos alarmes; torná-lo bloqueante volta ao fundador com a medição. Por decisão do fundador de 2026-12-14 | KAM-346 | Aceite |
| [ADR-L017](ADR-L017-activacao-do-gate-de-go-live.md) | O *gate* de go-live (`exigir_go_live`, KAM-069) ganha um consumidor em runtime (`destinos/dbapi.py:avisos_de_go_live`) na transição do tenant para `ativo`, chamado pelos semeadores `db/loja_staging.py` e `db/semente_dev.py` antes do `advance_case`: lê o estado do tenant (destinos, DPA; o mapa de tratamentos fica `None` até existir), levanta `GoLiveNegado` em `prod` e devolve avisos fora dele. A imagem `db/Dockerfile` passa a trazer `kamba_core` por `PYTHONPATH` (sem dependências novas). Opção A do fundador de 2026-12-17; alternativas B (`onboarding_gate` na base) e C (serviço dedicado) mortas | KAM-371 | Aceite |
| [ADR-L018](ADR-L018-antivirus-e-leitor-de-pdf.md) | O ClamAV (GPL-2.0) entra como serviço à parte e o pypdfium2 (BSD/Apache) no conversor isolado, por excepção do fundador de 2026-12-27, para os documentos das lojas novas | KAM-531 | Aceite |

As linhas do `ADR-L004` e do `ADR-L005` estavam **duplicadas** nesta tabela, e as
duas cópias saíram ao acrescentar a do `ADR-L006` (KAM-169). Era resíduo de dois
PRs a acrescentarem no mesmo sítio, não dois ADRs distintos: as quatro linhas
tinham texto idêntico, incluindo o ticket.

## Emenda pedida ao canon

`specs/01` §5 deve passar a dizer «actualmente ADR-020» e a nomear este espaço de
numeração para ADRs locais. A emenda está pedida no PR do KAM-001; até ser feita,
este ficheiro é a referência.
