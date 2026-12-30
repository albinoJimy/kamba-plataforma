# FILEMAP — o código do fluxo do cliente

Gerado por `scripts/filemap.py` a partir do `git ls-files`; não se edita à mão.
Regenera-se com `python .claude/skills/conversa-do-cliente/scripts/filemap.py`.
Ensaios fora. A descrição é a primeira linha do comentário de topo de cada ficheiro.

## packages/core-ts/src/chr/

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

## packages/core-ts/src/consentimento/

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

## packages/core-ts/src/modos/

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
| `packages/core-ts/src/modos/trancar.ts` | A tranca da conversa, com o prazo dela (KAM-462, KAM-466). |
| `packages/core-ts/src/modos/transicoes.ts` | A tabela de transições dos modos da conversa (KAM-018, critério 1). |

## packages/core-ts/src/hnd/

| Ficheiro | Descrição |
|---|---|
| `packages/core-ts/src/hnd/arquivo.ts` | Arquivar a conta de atendimento de um *tenant* (KAM-233): a conta que o |
| `packages/core-ts/src/hnd/assinatura.ts` | A autenticação dos *callbacks* do provedor (KAM-019, critério 5). |
| `packages/core-ts/src/hnd/chatwoot.ts` | O provedor de atendimento sobre a API do Chatwoot (KAM-019). |
| `packages/core-ts/src/hnd/conferir.ts` | O HND pergunta ao AGR se o texto de uma passagem recuperada ainda é verdade (KAM-476). |
| `packages/core-ts/src/hnd/consultas.ts` | O SQL do HND, em constantes (KAM-019). |
| `packages/core-ts/src/hnd/contrato.ts` | O contrato do HND: a porta `HandoffProvider` e os seus tipos (KAM-019). |
| `packages/core-ts/src/hnd/estados.ts` | A correspondência entre os desfechos do `close` e os estados da tabela. |
| `packages/core-ts/src/hnd/eventos.ts` | A leitura dos *callbacks* do provedor para `HumanEvent` (KAM-019). |
| `packages/core-ts/src/hnd/fila_bullmq.ts` | A `FilaDoEspelho` sobre o BullMQ (KAM-333): a primeira implementação real. |
| `packages/core-ts/src/hnd/index.ts` | O HND: a passagem a humano (KAM-019). |
| `packages/core-ts/src/hnd/ligacao.ts` | O atendimento de uma loja, do Chatwoot ao cofre (KAM-448): ligar, conferir e |
| `packages/core-ts/src/hnd/metricas.ts` | As métricas do HND (KAM-019). |
| `packages/core-ts/src/hnd/provedor.ts` | O `HandoffProvider` sobre a base e o provedor (KAM-019). |
| `packages/core-ts/src/hnd/rascunho.ts` | O rascunho do concierge no Chatwoot e a decisão do operador (KAM-377). |
| `packages/core-ts/src/hnd/resposta.ts` | A resposta humana que sai ao cliente pelo Outbound (KAM-019, critério 6). |
| `packages/core-ts/src/hnd/retoma.ts` | O cliente de `POST /internal/resume`: o HND pede ao AGR que retome (KAM-019). |

## packages/core-ts/src/outbound/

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

## packages/core-ts/src/resposta/

| Ficheiro | Descrição |
|---|---|
| `packages/core-ts/src/resposta/arte.ts` | A imagem de uma resposta, lida do STO: a arte do módulo social (KAM-246) ou a fotografia de um produto (KAM-362). |
| `packages/core-ts/src/resposta/contrato.ts` | A resposta do AGR, do lado de quem a entrega (KAM-224). |
| `packages/core-ts/src/resposta/copia.ts` | O endereço da cópia dos dados que um cliente pediu (KAM-576), pelo caminho do nome (`./nome.ts`). |
| `packages/core-ts/src/resposta/credencial.ts` | A credencial da Meta de cada canal, para o envio da resposta do AGR (KAM-227). |
| `packages/core-ts/src/resposta/destinatario.ts` | O destinatário de produção da resposta do AGR (KAM-227, critério 2). |
| `packages/core-ts/src/resposta/efeito.ts` | Os dois efeitos da resposta do AGR (KAM-224), para o `consumir` do KAM-006. |
| `packages/core-ts/src/resposta/envio.ts` | O envio de uma resposta pelo `Saida` do KAM-015, numa ligação própria (KAM-224). |
| `packages/core-ts/src/resposta/index.ts` | A resposta do AGR, do lado de quem a entrega (KAM-224). Ver `./contrato.ts`. |
| `packages/core-ts/src/resposta/marcas.ts` | As marcas de envio que a base recusou, à espera de serem gravadas (KAM-462). |
| `packages/core-ts/src/resposta/morada.ts` | A morada de entrega no resumo do pedido (KAM-398), pelo caminho do nome (`./nome.ts`). |
| `packages/core-ts/src/resposta/nome.ts` | O nome do cliente no resumo do pedido (KAM-398). |
| `packages/core-ts/src/resposta/sql.ts` | As instruções dos dois consumidores da resposta do AGR (KAM-224). |

## packages/core-ts/src/coexistencia/

| Ficheiro | Descrição |
|---|---|
| `packages/core-ts/src/coexistencia/avisos.ts` | Um aviso da sincronização, do que a entrada pôs na fila até à base (KAM-543). É o braço `ingestao` da entrada. |
| `packages/core-ts/src/coexistencia/coexistencia.ts` | A coexistência: histórico, sincronização de 24 h, *echoes* e desligamento |
| `packages/core-ts/src/coexistencia/consultas.ts` | O SQL da coexistência (KAM-017). |
| `packages/core-ts/src/coexistencia/contrato.ts` | O vocabulário da coexistência: tipos, portas e listas fechadas (KAM-017). |
| `packages/core-ts/src/coexistencia/eventos.ts` | A emissão de `channel.updated` e de `channel.inactivity_warning` (KAM-017, |
| `packages/core-ts/src/coexistencia/index.ts` | A coexistência: histórico, sincronização de 24 h, *echoes* e desligamento — |
| `packages/core-ts/src/coexistencia/leitura.ts` | O que um aviso `history` ou `smb_app_state_sync` diz da sincronização (KAM-543). Função pura. |
| `packages/core-ts/src/coexistencia/metricas.ts` | As métricas da coexistência (KAM-017). |

## packages/core-ts/src/dono/

| Ficheiro | Descrição |
|---|---|
| `packages/core-ts/src/dono/contrato.ts` | O vocabulário do canal do dono (KAM-118), do lado TypeScript. |
| `packages/core-ts/src/dono/conversa.ts` | A `OwnerPort` (KAM-223): o dono fala com o Assistente do Dono pelo painel. |
| `packages/core-ts/src/dono/conversa_sql.ts` | As instruções da `OwnerPort` (KAM-223), como `kamba_app` com o tenant da sessão. |
| `packages/core-ts/src/dono/foto.ts` | A foto do dono pelo painel (KAM-243): o mesmo caminho da do WhatsApp. |
| `packages/core-ts/src/dono/index.ts` | O canal do dono (KAM-118): persona, canal, proactivas, troca de telefone e o |
| `packages/core-ts/src/dono/persona.ts` | Quem fala: a persona de um remetente e o canal do dono (KAM-118, critérios 1 |
| `packages/core-ts/src/dono/proactivas.ts` | A política de mensagens ao dono no Piloto (KAM-118, critério 8). |
| `packages/core-ts/src/dono/provisionamento.ts` | O contacto `dono` nasce do `tenant.provisioned` (KAM-118, critério 3). |
| `packages/core-ts/src/dono/recuperacao.ts` | O dono que perdeu o telemóvel volta à loja (KAM-556, revisão `0197`). |
| `packages/core-ts/src/dono/sql.ts` | Os adaptadores de base do canal do dono (KAM-211): a troca de telefone e o |
| `packages/core-ts/src/dono/troca.ts` | A mudança de telefone do dono (KAM-118, critério 4), com a prova de posse |

## packages/core-ts/src/avisos/

| Ficheiro | Descrição |
|---|---|
| `packages/core-ts/src/avisos/avisos.ts` | O aviso ao dono por canal alternativo (KAM-115). |
| `packages/core-ts/src/avisos/cifra.ts` | A cifra do contacto alternativo do dono, `owner_contacts.endereco_enc` (KAM-115, usada desde o KAM-483). |
| `packages/core-ts/src/avisos/consultas.ts` | O SQL do aviso ao dono (KAM-115). |
| `packages/core-ts/src/avisos/contacto_email.ts` | O email por onde o dono recebe o código de entrada quando o SMS não aparece (KAM-580). |
| `packages/core-ts/src/avisos/contacto_sms.ts` | O número por onde o dono aceita receber SMS (KAM-483). |
| `packages/core-ts/src/avisos/contrato.ts` | O vocabulário do aviso ao dono: tipos, portas e listas fechadas (KAM-115). |
| `packages/core-ts/src/avisos/decisao.ts` | As decisões do aviso ao dono, sem base de dados e sem relógio de sistema |
| `packages/core-ts/src/avisos/email.ts` | O email com o código de entrada (KAM-580), do nosso serviço para o servidor da nossa caixa de correio, por SMTP com TLS. |
| `packages/core-ts/src/avisos/fornecedor.ts` | O fornecedor de e-mail como subprocessador, e o *gate* de `prod` (KAM-115, |
| `packages/core-ts/src/avisos/index.ts` | O aviso ao dono por canal alternativo: o KAM-115. |
| `packages/core-ts/src/avisos/metricas.ts` | As métricas do aviso ao dono (KAM-115, DoD «Custo e observabilidade»). |
| `packages/core-ts/src/avisos/modelos.ts` | Os cinco modelos do aviso, e a lista branca dos parâmetros (KAM-115, critério 5). |
| `packages/core-ts/src/avisos/sms.ts` | O SMS ao dono quando o WhatsApp não deixa entregar (KAM-483). |

## services/agr/src/kamba_agr/verticais/

| Ficheiro | Descrição |
|---|---|
| `services/agr/src/kamba_agr/verticais/__init__.py` | As verticais: um pacote por grafo de negocio (ADR-012). |
| `services/agr/src/kamba_agr/verticais/dono/__init__.py` | A persona Assistente do Dono: o grafo, as suas tools e os seus nos (KAM-118). |
| `services/agr/src/kamba_agr/verticais/dono/aprovacao.py` | O dono aceita ou recusa um pedido, na conversa dele (KAM-432). |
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
| `services/agr/src/kamba_agr/verticais/servicos/fakes.py` | O backend de ensaio da agenda — um *fake* por contrato das seis tools. |
| `services/agr/src/kamba_agr/verticais/servicos/grafo.py` | O `build_graph` do grafo de Servicos. E o alvo do `registry/servicos.yaml`. |
| `services/agr/src/kamba_agr/verticais/servicos/nos.py` | Os nos do grafo de Servicos: os oito proprios, e a tabela com os reutilizados. |
| `services/agr/src/kamba_agr/verticais/vendedor/__init__.py` | A vertical Vendedor: o grafo de §7, as suas tools e os seus nos. |
| `services/agr/src/kamba_agr/verticais/vendedor/ajuda.py` | Etapa **ajuda**: o que se oferece quando a pesquisa nao da nada, ou so da artigos esgotados (KAM-387). |
| `services/agr/src/kamba_agr/verticais/vendedor/apoio.py` | O que todas as etapas do Vendedor usam (KAM-427): as portas e as `Dependencias`, |
| `services/agr/src/kamba_agr/verticais/vendedor/arestas.py` | Os nos e as arestas do grafo do Vendedor (§7.3, o concierge e o modo degradado). |
| `services/agr/src/kamba_agr/verticais/vendedor/assuntos.py` | O que o cliente diz de um pedido que ja fez, e as despedidas, por regras e sem modelo (KAM-583). |
| `services/agr/src/kamba_agr/verticais/vendedor/cancelamento.py` | O «cancelar» do cliente: o que se largou, e o que continua registado (KAM-460). |
| `services/agr/src/kamba_agr/verticais/vendedor/cancelar_encomenda.py` | Cancelar uma encomenda registada: escolher qual, confirmar, e dizer o que aconteceu (KAM-399). |
| `services/agr/src/kamba_agr/verticais/vendedor/carrinho.py` | Etapa **carrinho**: o no `cart_build` e o que propoe, refaz e guarda o carrinho. |
| `services/agr/src/kamba_agr/verticais/vendedor/classificacao.py` | O no `classify`: decide por regras primeiro, e o modelo so se elas nao decidirem. |
| `services/agr/src/kamba_agr/verticais/vendedor/classificador.py` | O classificador de intencao do Vendedor: o `kamba-router`, so quando as regras nao decidem (KAM-359). |
| `services/agr/src/kamba_agr/verticais/vendedor/comprovativo_do_cliente.py` | O comprovativo que o cliente manda, junto ao pagamento e nunca prova dele (KAM-402). |
| `services/agr/src/kamba_agr/verticais/vendedor/confirmacao.py` | Etapa **confirmacao**: `confirm_gate` e `create_order`. |
| `services/agr/src/kamba_agr/verticais/vendedor/degradado/__init__.py` | O sub-grafo deterministico do Vendedor (KAM-037, `docs/tecnica/02` §14). |
| `services/agr/src/kamba_agr/verticais/vendedor/degradado/intencoes.py` | A intencao sem LLM, e o que o modo deterministico serve (criterios 2 e 4). |
| `services/agr/src/kamba_agr/verticais/vendedor/degradado/nos.py` | O no do sub-grafo deterministico: o `degraded_menu` (KAM-037). |
| `services/agr/src/kamba_agr/verticais/vendedor/degradado/textos.py` | Os textos estaticos do modo deterministico, e os identificadores de opcao. |
| `services/agr/src/kamba_agr/verticais/vendedor/encaminhadores.py` | Os encaminhadores do §7.4 — e todos sao funcoes puras do estado. |
| `services/agr/src/kamba_agr/verticais/vendedor/encomendas.py` | Consultar as encomendas por concluir e retomar o pagamento de uma (KAM-409). |
| `services/agr/src/kamba_agr/verticais/vendedor/entrada.py` | Os nos que recebem o turno: `ingest`, `stt` e `guard_in`. |
| `services/agr/src/kamba_agr/verticais/vendedor/entrega.py` | Etapa **entrega**: levantar ou receber, a zona, e a morada (KAM-395), atras de flag. |
| `services/agr/src/kamba_agr/verticais/vendedor/envio.py` | Da resposta composta ao cliente: `validate`, `guard_out`, `send` e as respostas |
| `services/agr/src/kamba_agr/verticais/vendedor/escolha.py` | Etapa **escolha**: que artigo da ultima oferta o cliente quer, e quantos. |
| `services/agr/src/kamba_agr/verticais/vendedor/estado_da_venda.py` | Em que ponto da venda ficou a conversa, a partir do que o turno deixou (KAM-416). |
| `services/agr/src/kamba_agr/verticais/vendedor/fakes.py` | Os backends de ensaio das cinco tools do Vendedor — *fakes* por contrato. |
| `services/agr/src/kamba_agr/verticais/vendedor/ficha.py` | Etapa **ficha**: depois de escolher um artigo, «Comprar», «Ver detalhes» e «Outro produto» (KAM-388). |
| `services/agr/src/kamba_agr/verticais/vendedor/foto.py` | A fotografia do artigo (KAM-362): quando se mostra, e quando cabe na mensagem. |
| `services/agr/src/kamba_agr/verticais/vendedor/frases_do_carrinho.py` | O que o cliente **escreve** sobre o carrinho que tem a espera (KAM-392), lido por regras. |
| `services/agr/src/kamba_agr/verticais/vendedor/grafo.py` | O `build_graph` do §7.4 — o grafo do Vendedor, montado a partir da tabela. |
| `services/agr/src/kamba_agr/verticais/vendedor/guardado.py` | O carrinho guardado no COM (KAM-393): guarda-lo, larga-lo e traze-lo de volta. |
| `services/agr/src/kamba_agr/verticais/vendedor/identificacao.py` | O nome, o numero e os outros dados do cliente, pedidos antes da encomenda (KAM-394). |
| `services/agr/src/kamba_agr/verticais/vendedor/incerta.py` | A encomenda que ficou sem resposta, do lado do turno (KAM-440). |
| `services/agr/src/kamba_agr/verticais/vendedor/leitura.py` | O que a mensagem do cliente quer dizer, por regras e sem modelo. |
| `services/agr/src/kamba_agr/verticais/vendedor/leitura_da_entrega.py` | O que uma mensagem diz sobre a entrega, por regras e sem estado (KAM-395). |
| `services/agr/src/kamba_agr/verticais/vendedor/leitura_da_sugestao.py` | O que uma resposta escrita quer dizer com a sugestao a vista (KAM-413): recusa, uma opcao, ou outra coisa. |
| `services/agr/src/kamba_agr/verticais/vendedor/linhas.py` | Etapa **linhas**: o carrinho de varias linhas (KAM-392), atras de flag. |
| `services/agr/src/kamba_agr/verticais/vendedor/meios.py` | O meio de pagamento: escolhe-lo ao confirmar, e muda-lo enquanto nao se pagou (KAM-400). |
| `services/agr/src/kamba_agr/verticais/vendedor/menu.py` | O menu de entrada, e a retoma do que o cliente deixou a meio (KAM-383). |
| `services/agr/src/kamba_agr/verticais/vendedor/nos.py` | Os **vinte e quatro** nos do grafo do Vendedor (§7.3, §7.4) — e o §7.4 fixa |
| `services/agr/src/kamba_agr/verticais/vendedor/orcamento.py` | O pedido de orcamento e o «Aceito» a uma proposta da loja (`quote_request`). |
| `services/agr/src/kamba_agr/verticais/vendedor/pagamento.py` | Etapa **pagamento**: o cliente diz que ja pagou. |
| `services/agr/src/kamba_agr/verticais/vendedor/passagem.py` | A passagem a pessoa (`handoff_*`) e os rascunhos do concierge (`draft_*`). |
| `services/agr/src/kamba_agr/verticais/vendedor/passos.py` | O que uma mensagem pode fazer a conversa, conforme quem a leu e o ponto da compra (KAM-587). |
| `services/agr/src/kamba_agr/verticais/vendedor/pedido_visto.py` | O ultimo pedido que o cliente viu, para se saber de qual ele fala a seguir (KAM-587). |
| `services/agr/src/kamba_agr/verticais/vendedor/perguntas.py` | As perguntas do Vendedor, cada uma com a forma declarada (KAM-458). |
| `services/agr/src/kamba_agr/verticais/vendedor/pesquisa.py` | Etapa **pesquisa**: procurar o artigo (`retrieve`, `tools_read`) e a loja |
| `services/agr/src/kamba_agr/verticais/vendedor/ponto_da_compra.py` | Em que ponto esta a compra: o que falta ao carrinho para se poder confirmar (KAM-589). |
| `services/agr/src/kamba_agr/verticais/vendedor/pos_venda.py` | Etapa **pos-venda**: o estado de uma encomenda ja feita (`order_status`). |
| `services/agr/src/kamba_agr/verticais/vendedor/quantidade.py` | Quantas unidades o cliente pediu (KAM-426). Puro: texto a entrada, leitura a saida. |
| `services/agr/src/kamba_agr/verticais/vendedor/refazer.py` | «Refazer pedido»: a encomenda que expirou sem pagamento volta como carrinho (KAM-398). |
| `services/agr/src/kamba_agr/verticais/vendedor/resposta.py` | O no `compose`: junta os *facts* do turno numa resposta. |
| `services/agr/src/kamba_agr/verticais/vendedor/sugestoes.py` | Etapa **sugestoes**: o que mais a loja tem, a quem acabou de juntar um artigo ao carrinho (KAM-413). |
| `services/agr/src/kamba_agr/verticais/vendedor/textos.py` | As frases fixas do Vendedor e os botoes partilhados. |
| `services/agr/src/kamba_agr/verticais/vendedor/variantes.py` | Etapa **variantes**: a combinacao de um produto que se vende por cor, tamanho e parecidos (KAM-389). |
| `services/agr/src/kamba_agr/verticais/vendedor/varios_artigos.py` | Mais do que um artigo na mesma frase: «quero comprar uma camisa azul e um perfume rosa» (KAM-598). |

## services/agr/src/kamba_agr/dono/

| Ficheiro | Descrição |
|---|---|
| `services/agr/src/kamba_agr/dono/__init__.py` | O canal do dono no AGR (KAM-118): o portao das accoes sensiveis. |
| `services/agr/src/kamba_agr/dono/accoes.py` | As accoes sensiveis do dono: propor, e confirmar so por botao (KAM-118). |

## services/agr/src/kamba_agr/concierge/

| Ficheiro | Descrição |
|---|---|
| `services/agr/src/kamba_agr/concierge/__init__.py` | Modo concierge: a IA rascunha e o humano aprova (KAM-114). |
| `services/agr/src/kamba_agr/concierge/consultas.py` | As instrucoes SQL do modo concierge (KAM-114). |
| `services/agr/src/kamba_agr/concierge/hnd.py` | O `postDraft` pela rede interna: o rascunho vai ao anfitriao do HND (KAM-377). |
| `services/agr/src/kamba_agr/concierge/maquina.py` | A maquina do rascunho: dominios, identificador, distancia e numero livre. |
| `services/agr/src/kamba_agr/concierge/politica.py` | A politica `concierge` por *tenant* (KAM-114). |
| `services/agr/src/kamba_agr/concierge/portas.py` | As portas do modo concierge (KAM-114). |
| `services/agr/src/kamba_agr/concierge/prazos.py` | A varredura dos rascunhos: o prazo das 24 h e a politica desligada. |
| `services/agr/src/kamba_agr/concierge/rascunho.py` | O servico que abre o rascunho: a linha e a publicacao ao operador (KAM-114). |
| `services/agr/src/kamba_agr/concierge/servico.py` | O *compare-and-set* da decisao e a retoma do grafo (KAM-114, criterios 2 e 4). |
| `services/agr/src/kamba_agr/concierge/substituicao.py` | A substituicao de um rascunho pendente quando o humano toma a palavra. |

## services/agr/src/kamba_agr/handoff/

| Ficheiro | Descrição |
|---|---|
| `services/agr/src/kamba_agr/handoff/__init__.py` | O *handoff* idempotente em dois nos e a retoma por *compare-and-set* (KAM-034). |
| `services/agr/src/kamba_agr/handoff/autenticacao.py` | A autenticacao de `/internal/resume` pelo `secret` do *agent bot* (criterio 4). |
| `services/agr/src/kamba_agr/handoff/cofre_do_atendimento.py` | De onde o AGR le o `chatwoot_bot_secret` de cada loja (KAM-448). |
| `services/agr/src/kamba_agr/handoff/espelho_do_projecto.py` | O projecto dos segredos do atendimento, espelhado em memoria (KAM-448). |
| `services/agr/src/kamba_agr/handoff/maquina.py` | A maquina de estados de uma passagem a humano (KAM-034, criterio 8). |
| `services/agr/src/kamba_agr/handoff/portas.py` | As portas do *handoff* e a excepcao que o grafo apanha (KAM-034). |
| `services/agr/src/kamba_agr/handoff/prazos.py` | O prazo de 24 h: a varredura que retoma com `outcome=timeout` (criterio 7). |
| `services/agr/src/kamba_agr/handoff/retoma.py` | A retoma por *compare-and-set* e o `Command(resume=...)` (criterios 3 e 8). |
| `services/agr/src/kamba_agr/handoff/servico.py` | O `HandoffService` do §11: a abertura idempotente e a degradacao (KAM-034). |

## services/agr/src/kamba_agr/guardas/

| Ficheiro | Descrição |
|---|---|
| `services/agr/src/kamba_agr/guardas/__init__.py` | Os guardrails de entrada e de saida do AGR (KAM-033, `docs/tecnica/02` §8.4). |
| `services/agr/src/kamba_agr/guardas/classificador.py` | O classificador barato do §8.4: o `kamba-router`, so quando as regras nao decidem. |
| `services/agr/src/kamba_agr/guardas/contadores.py` | Os contadores por contacto (criterio 5): injeccao por hora e abuso por dia. |
| `services/agr/src/kamba_agr/guardas/entrada.py` | A mensagem do cliente, segura para persistir: a unica via para a janela. |
| `services/agr/src/kamba_agr/guardas/politica.py` | A politica dos guardrails: padroes, limiares e a versao SemVer (KAM-033). |
| `services/agr/src/kamba_agr/guardas/prompt.py` | Dados nao fiaveis entram no *prompt* delimitados, e nunca como instrucao. |
| `services/agr/src/kamba_agr/guardas/regras.py` | As regras deterministicas de entrada (§8.4): os seis veredictos, a custo zero. |
| `services/agr/src/kamba_agr/guardas/saida.py` | As regras de saida (§8.4, linhas de saida): os quatro veredictos. |

## services/agr/src/kamba_agr/eventos/

| Ficheiro | Descrição |
|---|---|
| `services/agr/src/kamba_agr/eventos/__init__.py` | `kamba_agr.eventos` — as verticais acordam por evento (KAM-038). |
| `services/agr/src/kamba_agr/eventos/ao_dono.py` | Os avisos ao dono: encomenda nova, pagamento e stock baixo (KAM-434), cancelamento (KAM-399), e o nome |
| `services/agr/src/kamba_agr/eventos/canal_ao_dono.py` | O que o assistente diz ao dono quando a Meta para, limita ou repoe o numero da loja (KAM-441). |
| `services/agr/src/kamba_agr/eventos/consultas.py` | O SQL da subscricao de eventos (KAM-038). |
| `services/agr/src/kamba_agr/eventos/consumo.py` | A entrega de um evento ao AGR, do corpo ao efeito (KAM-038). |
| `services/agr/src/kamba_agr/eventos/desfechos.py` | As tres listas fechadas da subscricao de eventos (KAM-038, dicionario §3.33). |
| `services/agr/src/kamba_agr/eventos/dlq.py` | A fila de mortos do consumidor do AGR (KAM-038, criterios 2 e 3). |
| `services/agr/src/kamba_agr/eventos/encomenda.py` | A encomenda de um evento, lida no COM: o contacto e a cobranca emitida (KAM-284). |
| `services/agr/src/kamba_agr/eventos/entitlement.py` | Que vertical esta activa para este *tenant* (KAM-038). |
| `services/agr/src/kamba_agr/eventos/envelope.py` | O envelope de evento v1, lido e recusado (KAM-038, `docs/tecnica/06` §4). |
| `services/agr/src/kamba_agr/eventos/espera.py` | A espera por uma resposta por entregar, com um tecto e sem gastar tentativas (KAM-492). |
| `services/agr/src/kamba_agr/eventos/fora_da_janela.py` | Os avisos do pedido fora das 24 horas (KAM-553). |
| `services/agr/src/kamba_agr/eventos/guardados.py` | Os avisos ao cliente que ficaram por dar (KAM-475). |
| `services/agr/src/kamba_agr/eventos/handlers.py` | Os *handlers* de Piloto: o que cada evento manda dizer, e a quem (KAM-038). |
| `services/agr/src/kamba_agr/eventos/incertas.py` | O que fazer com um `conversation.order_uncertain`: voltar a perguntar, e dizer como ficou (KAM-440). |
| `services/agr/src/kamba_agr/eventos/notificacao.py` | As duas saidas de uma notificacao por evento (KAM-038, criterios 6 e 7). |
| `services/agr/src/kamba_agr/eventos/pela_resposta.py` | A `PortaDeNotificacao` pela resposta do AGR (KAM-221, sobre o KAM-224). |
| `services/agr/src/kamba_agr/eventos/subscricoes.py` | Das `subscriptions` do registo aos consumidores do AGR (KAM-038, criterio 1). |
| `services/agr/src/kamba_agr/eventos/turnos.py` | O turno por evento: `turn_id = event_id`, sob a tranca (KAM-038, criterio 5). |

## services/agr/src/kamba_agr/turno.py

| Ficheiro | Descrição |
|---|---|
| `services/agr/src/kamba_agr/turno.py` | Correr um turno: a secção critica do AGR (KAM-025 criterios 2, 4 e 6). |

## services/agr/src/kamba_agr/grafos.py

| Ficheiro | Descrição |
|---|---|
| `services/agr/src/kamba_agr/grafos.py` | A porta `grafos` do AGR, ligada ao registo de verticais (KAM-186). |

## services/agr/src/kamba_agr/estado.py

| Ficheiro | Descrição |
|---|---|
| `services/agr/src/kamba_agr/estado.py` | O `ConversaState` base e o estado inicial de um turno (`docs/tecnica/02` §5.3). |

## services/agr/src/kamba_agr/conversa.py

| Ficheiro | Descrição |
|---|---|
| `services/agr/src/kamba_agr/conversa.py` | Quem tem a palavra: a leitura que o criterio 6 obriga. |

## services/agr/src/kamba_agr/mensagens.py

| Ficheiro | Descrição |
|---|---|
| `services/agr/src/kamba_agr/mensagens.py` | A mensagem de texto de um turno, lida pelo identificador (KAM-223). |

## services/agr/src/kamba_agr/saida.py

| Ficheiro | Descrição |
|---|---|
| `services/agr/src/kamba_agr/saida.py` | A saida do AGR: o evento de resposta do turno (KAM-224). |

## services/agr/src/kamba_agr/degradacao.py

| Ficheiro | Descrição |
|---|---|
| `services/agr/src/kamba_agr/degradacao.py` | O detector de degradacao do AGR (KAM-037, `docs/tecnica/02` §14). |

## services/agr/src/kamba_agr/api_interna.py

| Ficheiro | Descrição |
|---|---|
| `services/agr/src/kamba_agr/api_interna.py` | A API interna do AGR: `/internal/turn` e `/internal/resume` (criterio 1). |

## services/worker-canal/src/

| Ficheiro | Descrição |
|---|---|
| `services/worker-canal/src/agr_shim.ts` | O processo que consome a fila `agr-inbound` e entrega ao AGR (KAM-025). |
| `services/worker-canal/src/app.ts` | Worker de canal — a sonda do `server.ts`, e mais nada. |
| `services/worker-canal/src/consumidor.ts` | O processo do consumidor de eventos (KAM-006). |
| `services/worker-canal/src/corrigir_telefone.ts` | Corrige o telefone de um cliente que o pediu (KAM-576). Corre-o quem opera, no ambiente do `worker-canal-entrada`: |
| `services/worker-canal/src/entrada.ts` | O processo que consome a fila de entrada do webhook (KAM-013). |
| `services/worker-canal/src/graph_de_dev.ts` | A base da Graph de `dev` (KAM-265), partilhada pelos processos que enviam ao cliente. |
| `services/worker-canal/src/hnd.ts` | O anfitrião do HND: as rotas que levam o *handoff* à máquina de modos |
| `services/worker-canal/src/hnd_servidor.ts` | O processo do anfitrião do HND (KAM-333): serve o `criarAppDoHnd` do KAM-329. |
| `services/worker-canal/src/meta.ts` | Identidade do serviço, lida do seu próprio `package.json`. |
| `services/worker-canal/src/ponte.ts` | O processo da ponte fila → consumidor Python (KAM-194). |
| `services/worker-canal/src/por_configurar.ts` | O que o cliente lê quando pede uma pessoa e a loja não tem o atendimento configurado (KAM-447). |
| `services/worker-canal/src/publicador.ts` | Processo do publicador de eventos (KAM-005). |
| `services/worker-canal/src/server.ts` | Arranque do worker-canal. |

## services/pay/src/consumo.ts

| Ficheiro | Descrição |
|---|---|
| `services/pay/src/consumo.ts` | O efeito do consumidor `pay`: que evento faz o quê. Vive fora do `server.ts` |
