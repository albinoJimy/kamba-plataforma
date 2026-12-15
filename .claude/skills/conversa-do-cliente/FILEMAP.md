# FILEMAP — o código do fluxo do cliente

Gerado por `scripts/filemap.py` a partir do `git ls-files`; não se edita à mão.
Regenera-se com `python .claude/skills/conversa-do-cliente/scripts/filemap.py`.
Ensaios fora. A descrição é a primeira linha do comentário de topo de cada ficheiro.

## CHR (entrada da mensagem)

| Ficheiro | Descrição |
|---|---|
| `packages/core-ts/src/chr/activacao.ts` | O consumidor do `tenant.activated` no CHR (KAM-092, critério 7): a activação |
| `packages/core-ts/src/chr/canal.ts` | `resolve(phone_number_id) → ChannelContext`, com *cache* de 60 s (KAM-014). |
| `packages/core-ts/src/chr/chr.ts` | O CHR: o que acontece a uma `message` ou a um `echo` depois do KAM-013. |
| `packages/core-ts/src/chr/consultas.ts` | O SQL do CHR (KAM-014), num ficheiro só. |
| `packages/core-ts/src/chr/contrato.ts` | O vocabulário do CHR (KAM-014), partilhado por quem resolve e por quem |
| `packages/core-ts/src/chr/conversas.ts` | A conversa entre um contacto e um canal (KAM-014, revisão `0009`). |
| `packages/core-ts/src/chr/eventos.ts` | A emissão de `contact.merged` (KAM-014, critério 4). |
| `packages/core-ts/src/chr/fila.ts` | A fila `agr-inbound`: o que o CHR põe nela e com que chave (KAM-014). |
| `packages/core-ts/src/chr/fluxo_b.ts` | Guarda do Fluxo B: só o Fluxo A em produção no Piloto (ADR-011, KAM-014). |
| `packages/core-ts/src/chr/index.ts` | `@kamba/core-ts/chr` — o ChannelResolver (KAM-014). |
| `packages/core-ts/src/chr/invocacao.ts` | O *job* que o CHR entrega ao AGR: contrato `agent_invocation` (KAM-014). |
| `packages/core-ts/src/chr/metricas.ts` | As métricas do CHR (KAM-014, DoD «Custo e observabilidade», ADR-018). |

## Consentimento e PARAR

| Ficheiro | Descrição |
|---|---|
| `packages/core-ts/src/consentimento/consentimento.ts` | O `ConsentGate`: a barreira anterior ao AGR (KAM-022). |
| `packages/core-ts/src/consentimento/consultas.ts` | O SQL do consentimento (KAM-022). |
| `packages/core-ts/src/consentimento/contrato.ts` | O vocabulário do consentimento no 1.º contacto: tipos, portas e listas |
| `packages/core-ts/src/consentimento/decisao.ts` | A matriz do aviso: seis entradas × três estados (KAM-022). |
| `packages/core-ts/src/consentimento/index.ts` | O consentimento no 1.º contacto (KAM-022). |
| `packages/core-ts/src/consentimento/metricas.ts` | As métricas do consentimento (KAM-022, DoD «Custo e observabilidade»). |
| `packages/core-ts/src/consentimento/parar.ts` | A detecção do «PARAR» (KAM-022, critério 5). |
| `packages/core-ts/src/consentimento/prova.ts` | A prova reproduzível: o `evidence_hash` e o texto preenchido (KAM-022). |
| `packages/core-ts/src/consentimento/textos.ts` | Os dois textos próprios do `ConsentGate` (KAM-333, critério 7): o do «Saber |

## Modos da conversa

| Ficheiro | Descrição |
|---|---|
| `packages/core-ts/src/modos/consultas.ts` | O SQL dos modos da conversa (KAM-018), num ficheiro só. |
| `packages/core-ts/src/modos/contrato.ts` | O vocabulário dos modos da conversa (KAM-018). |
| `packages/core-ts/src/modos/eventos.ts` | A emissão de `conversation.mode_changed` (KAM-018, critério 6). |
| `packages/core-ts/src/modos/guarda.ts` | O `PreSendGuard` (KAM-018, critério 2). |
| `packages/core-ts/src/modos/index.ts` | `@kamba/core-ts/modos` — os modos da conversa e o silenciamento do bot |
| `packages/core-ts/src/modos/ligacao.ts` | A máquina de modos ligada aos sítios onde os gatilhos acontecem (KAM-327). |
| `packages/core-ts/src/modos/metricas.ts` | As métricas dos modos da conversa (KAM-018, DoD «Custo e observabilidade», |
| `packages/core-ts/src/modos/modos.ts` | A máquina de modos da conversa (KAM-018). |
| `packages/core-ts/src/modos/transicoes.ts` | A tabela de transições dos modos da conversa (KAM-018, critério 1). |

## HND (passagem a humano)

| Ficheiro | Descrição |
|---|---|
| `packages/core-ts/src/hnd/arquivo.ts` | Arquivar a conta de atendimento de um *tenant* (KAM-233): a conta que o |
| `packages/core-ts/src/hnd/assinatura.ts` | A autenticação dos *callbacks* do provedor (KAM-019, critério 5). |
| `packages/core-ts/src/hnd/chatwoot.ts` | O provedor de atendimento sobre a API do Chatwoot (KAM-019). |
| `packages/core-ts/src/hnd/consultas.ts` | O SQL do HND, em constantes (KAM-019). |
| `packages/core-ts/src/hnd/contrato.ts` | O contrato do HND: a porta `HandoffProvider` e os seus tipos (KAM-019). |
| `packages/core-ts/src/hnd/estados.ts` | A correspondência entre os desfechos do `close` e os estados da tabela. |
| `packages/core-ts/src/hnd/eventos.ts` | A leitura dos *callbacks* do provedor para `HumanEvent` (KAM-019). |
| `packages/core-ts/src/hnd/fila_bullmq.ts` | A `FilaDoEspelho` sobre o BullMQ (KAM-333): a primeira implementação real. |
| `packages/core-ts/src/hnd/index.ts` | O HND: a passagem a humano (KAM-019). |
| `packages/core-ts/src/hnd/metricas.ts` | As métricas do HND (KAM-019). |
| `packages/core-ts/src/hnd/provedor.ts` | O `HandoffProvider` sobre a base e o provedor (KAM-019). |
| `packages/core-ts/src/hnd/resposta.ts` | A resposta humana que sai ao cliente pelo Outbound (KAM-019, critério 6). |
| `packages/core-ts/src/hnd/retoma.ts` | O cliente de `POST /internal/resume`: o HND pede ao AGR que retome (KAM-019). |

## Outbound (envio)

| Ficheiro | Descrição |
|---|---|
| `packages/core-ts/src/outbound/adapter.ts` | O `ChannelAdapter` de saída (KAM-015). |
| `packages/core-ts/src/outbound/cliente.ts` | O cliente da Graph API (KAM-015). |
| `packages/core-ts/src/outbound/consultas.ts` | O SQL da saída de canal (KAM-015). |
| `packages/core-ts/src/outbound/contrato.ts` | O vocabulário da saída de canal: tipos, portas e listas fechadas (KAM-015). |
| `packages/core-ts/src/outbound/decisao.ts` | A decisão de envio: a tabela do §8.2 em código (KAM-015, critérios 1 e 7). |
| `packages/core-ts/src/outbound/estados.ts` | Ingestão monótona de estados e contagem de custo (KAM-015, critérios 3 e 4). |
| `packages/core-ts/src/outbound/estagio.ts` | O estágio de saída dos `statuses` da Meta (KAM-235, critério 1). |
| `packages/core-ts/src/outbound/index.ts` | A saída de canal: o `ChannelAdapter` do KAM-015. |
| `packages/core-ts/src/outbound/limites.ts` | *Token bucket* por canal e por par, e o *backoff* do `130429` (KAM-015, |
| `packages/core-ts/src/outbound/metricas.ts` | As métricas da saída de canal (KAM-015, DoD «Custo e observabilidade»). |
| `packages/core-ts/src/outbound/tarifas.ts` | As tarifas da Meta, e o custo de uma mensagem entregue (KAM-015, critério 4). |

## Resposta

| Ficheiro | Descrição |
|---|---|
| `packages/core-ts/src/resposta/arte.ts` | A arte do módulo social, lida do STO para sair como imagem (KAM-246). |
| `packages/core-ts/src/resposta/contrato.ts` | A resposta do AGR, do lado de quem a entrega (KAM-224). |
| `packages/core-ts/src/resposta/credencial.ts` | A credencial da Meta de cada canal, para o envio da resposta do AGR (KAM-227). |
| `packages/core-ts/src/resposta/destinatario.ts` | O destinatário de produção da resposta do AGR (KAM-227, critério 2). |
| `packages/core-ts/src/resposta/efeito.ts` | Os dois efeitos da resposta do AGR (KAM-224), para o `consumir` do KAM-006. |
| `packages/core-ts/src/resposta/envio.ts` | O envio de uma resposta pelo `Saida` do KAM-015, numa ligação própria (KAM-224). |
| `packages/core-ts/src/resposta/index.ts` | A resposta do AGR, do lado de quem a entrega (KAM-224). Ver `./contrato.ts`. |
| `packages/core-ts/src/resposta/sql.ts` | As instruções dos dois consumidores da resposta do AGR (KAM-224). |

## Worker do canal

| Ficheiro | Descrição |
|---|---|
| `services/worker-canal/src/agr_shim.ts` | O processo que consome a fila `agr-inbound` e entrega ao AGR (KAM-025). |
| `services/worker-canal/src/app.ts` | Worker de canal — a sonda do `server.ts`, e mais nada. |
| `services/worker-canal/src/consumidor.ts` | O processo do consumidor de eventos (KAM-006). |
| `services/worker-canal/src/entrada.ts` | O processo que consome a fila de entrada do webhook (KAM-013). |
| `services/worker-canal/src/hnd.ts` | O anfitrião do HND: as duas rotas que levam o *handoff* à máquina de modos |
| `services/worker-canal/src/hnd_servidor.ts` | O processo do anfitrião do HND (KAM-333): serve o `criarAppDoHnd` do KAM-329. |
| `services/worker-canal/src/meta.ts` | Identidade do serviço, lida do seu próprio `package.json`. |
| `services/worker-canal/src/ponte.ts` | O processo da ponte fila → consumidor Python (KAM-194). |
| `services/worker-canal/src/publicador.ts` | Processo do publicador de eventos (KAM-005). |
| `services/worker-canal/src/server.ts` | Arranque do worker-canal. |

## AGR: turno e grafos

| Ficheiro | Descrição |
|---|---|
| `services/agr/src/kamba_agr/grafos.py` | A porta `grafos` do AGR, ligada ao registo de verticais (KAM-186). |
| `services/agr/src/kamba_agr/turno.py` | Correr um turno: a secção critica do AGR (KAM-025 criterios 2, 4 e 6). |

## AGR: verticais (nos)

| Ficheiro | Descrição |
|---|---|
| `services/agr/src/kamba_agr/verticais/__init__.py` | As verticais: um pacote por grafo de negocio (ADR-012). |
| `services/agr/src/kamba_agr/verticais/dono/__init__.py` | A persona Assistente do Dono: o grafo, as suas tools e os seus nos (KAM-118). |
| `services/agr/src/kamba_agr/verticais/dono/arestas.py` | Os nos e as arestas do grafo do Assistente do Dono (KAM-118, ADR-020). |
| `services/agr/src/kamba_agr/verticais/dono/catalogo.py` | A conversa do catalogo no grafo do dono (KAM-119): respostas, eco do preco, estado e publicacao. |
| `services/agr/src/kamba_agr/verticais/dono/encaminhadores.py` | Os encaminhadores do grafo do dono — funcoes puras do estado. |
| `services/agr/src/kamba_agr/verticais/dono/grafo.py` | O `build_graph` do Assistente do Dono. E o alvo do `registry/dono.yaml`. |
| `services/agr/src/kamba_agr/verticais/dono/nos.py` | Os nos do grafo do dono: os quatro proprios, e a tabela com os reutilizados. |
| `services/agr/src/kamba_agr/verticais/dono/social.py` | A conversa do modulo social no grafo do dono (KAM-121): perfil, ideias e legendas. |
| `services/agr/src/kamba_agr/verticais/servicos/__init__.py` | A vertical Servicos: o grafo de §8, as suas tools e os seus nos. |
| `services/agr/src/kamba_agr/verticais/servicos/arestas.py` | Os nos e as arestas do grafo de Servicos (§8.1, e o concierge do ADR-L005). |
| `services/agr/src/kamba_agr/verticais/servicos/datas.py` | A leitura de datas e horas do texto do cliente, e o que ela recusa ler. |
| `services/agr/src/kamba_agr/verticais/servicos/encaminhadores.py` | Os encaminhadores do grafo de Servicos — e todos sao funcoes puras do estado. |
| `services/agr/src/kamba_agr/verticais/servicos/fakes.py` | O backend de ensaio da agenda — um *fake* por contrato das cinco tools. |
| `services/agr/src/kamba_agr/verticais/servicos/grafo.py` | O `build_graph` do grafo de Servicos. E o alvo do `registry/servicos.yaml`. |
| `services/agr/src/kamba_agr/verticais/servicos/nos.py` | Os nos do grafo de Servicos: os oito proprios, e a tabela com os reutilizados. |
| `services/agr/src/kamba_agr/verticais/vendedor/__init__.py` | A vertical Vendedor: o grafo de §7, as suas tools e os seus nos. |
| `services/agr/src/kamba_agr/verticais/vendedor/arestas.py` | Os nos e as arestas do grafo do Vendedor (§7.3, o concierge e o modo degradado). |
| `services/agr/src/kamba_agr/verticais/vendedor/degradado/__init__.py` | O sub-grafo deterministico do Vendedor (KAM-037, `docs/tecnica/02` §14). |
| `services/agr/src/kamba_agr/verticais/vendedor/degradado/intencoes.py` | A intencao sem LLM, e o que o modo deterministico serve (criterios 2 e 4). |
| `services/agr/src/kamba_agr/verticais/vendedor/degradado/nos.py` | O no do sub-grafo deterministico: o `degraded_menu` (KAM-037). |
| `services/agr/src/kamba_agr/verticais/vendedor/degradado/textos.py` | Os textos estaticos do modo deterministico, e os identificadores de opcao. |
| `services/agr/src/kamba_agr/verticais/vendedor/encaminhadores.py` | Os encaminhadores do §7.4 — e todos sao funcoes puras do estado. |
| `services/agr/src/kamba_agr/verticais/vendedor/fakes.py` | Os backends de ensaio das cinco tools do Vendedor — *fakes* por contrato. |
| `services/agr/src/kamba_agr/verticais/vendedor/grafo.py` | O `build_graph` do §7.4 — o grafo do Vendedor, montado a partir da tabela. |
| `services/agr/src/kamba_agr/verticais/vendedor/nos.py` | Os **vinte e quatro** nos do grafo do Vendedor (§7.3, §7.4) — e o §7.4 fixa |

## AGR: dono

| Ficheiro | Descrição |
|---|---|
| `services/agr/src/kamba_agr/dono/__init__.py` | O canal do dono no AGR (KAM-118): o portao das accoes sensiveis. |
| `services/agr/src/kamba_agr/dono/accoes.py` | As accoes sensiveis do dono: propor, e confirmar so por botao (KAM-118). |

## AGR: concierge

| Ficheiro | Descrição |
|---|---|
| `services/agr/src/kamba_agr/concierge/__init__.py` | Modo concierge: a IA rascunha e o humano aprova (KAM-114). |
| `services/agr/src/kamba_agr/concierge/consultas.py` | As instrucoes SQL do modo concierge (KAM-114). |
| `services/agr/src/kamba_agr/concierge/maquina.py` | A maquina do rascunho: dominios, identificador, distancia e numero livre. |
| `services/agr/src/kamba_agr/concierge/politica.py` | A politica `concierge` por *tenant* (KAM-114). |
| `services/agr/src/kamba_agr/concierge/portas.py` | As portas do modo concierge (KAM-114). |
| `services/agr/src/kamba_agr/concierge/prazos.py` | A varredura dos rascunhos: o prazo das 24 h e a politica desligada. |
| `services/agr/src/kamba_agr/concierge/rascunho.py` | O servico que abre o rascunho: a linha e a publicacao ao operador (KAM-114). |
| `services/agr/src/kamba_agr/concierge/servico.py` | O *compare-and-set* da decisao e a retoma do grafo (KAM-114, criterios 2 e 4). |
| `services/agr/src/kamba_agr/concierge/substituicao.py` | A substituicao de um rascunho pendente quando o humano toma a palavra. |

## AGR: handoff

| Ficheiro | Descrição |
|---|---|
| `services/agr/src/kamba_agr/handoff/__init__.py` | O *handoff* idempotente em dois nos e a retoma por *compare-and-set* (KAM-034). |
| `services/agr/src/kamba_agr/handoff/autenticacao.py` | A autenticacao de `/internal/resume` pelo `secret` do *agent bot* (criterio 4). |
| `services/agr/src/kamba_agr/handoff/maquina.py` | A maquina de estados de uma passagem a humano (KAM-034, criterio 8). |
| `services/agr/src/kamba_agr/handoff/portas.py` | As portas do *handoff* e a excepcao que o grafo apanha (KAM-034). |
| `services/agr/src/kamba_agr/handoff/prazos.py` | O prazo de 24 h: a varredura que retoma com `outcome=timeout` (criterio 7). |
| `services/agr/src/kamba_agr/handoff/retoma.py` | A retoma por *compare-and-set* e o `Command(resume=...)` (criterios 3 e 8). |
| `services/agr/src/kamba_agr/handoff/servico.py` | O `HandoffService` do §11: a abertura idempotente e a degradacao (KAM-034). |
