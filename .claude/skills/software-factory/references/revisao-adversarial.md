# Revisão adversarial, evidência e regressão

Lê este ficheiro quando estiveres a rever — o teu trabalho ou o de outro agente.

- [O guião](#o-guião)
- [Os revisores do ECC](#os-revisores-do-ecc)
- [A estação jornada do cliente](#a-estação-jornada-do-cliente)
- [Verificação do achado](#verificação-do-achado)
- [Evidência antes de conclusão](#evidência-antes-de-conclusão)
- [Regressão documental](#regressão-documental)
- [Padrões de defeito neste repositório](#padrões-de-defeito-neste-repositório)
- [Onde fica a revisão](#onde-fica-a-revisão)

---

## O guião

A revisão procura razões para o resultado estar **errado**. Se terminas a rever e não encontraste
nada, a pergunta seguinte não é «está bom?» — é «que classe de defeito é que eu não procurei?».

```text
Que afirmação aqui tem mais confiança do que a evidência sustenta?

Que número apareceu sem fonte e passou a requisito?

Que documento do conjunto fica a contradizer este?

Que decisão foi tomada em silêncio entre duas fontes que discordavam?

Que requisito do ticket pode ter ficado de fora?

Que consumidor deste desenho quebra — ticket, documento, gate, decisão aberta?

O critério de aceitação pode estar satisfeito pela razão errada?

Que nome foi inventado e não está no dicionário?

Que contagem, total ou índice ficou desactualizado?

Existe forma mais simples que preserve o significado?
```

**«O critério de aceitação pode estar satisfeito pela razão errada?»** é a pergunta com melhor
retorno. Formas comuns de um critério verde não provar nada neste repositório:

- o critério verifica a **existência** de uma secção, não o que ela diz;
- o critério é sobre um documento que o ticket escreveu, e não sobre o sistema que descreve;
- a verificação correu sobre o ficheiro errado, ou sobre uma cópia;
- o script de verificação corrigiu e verificou na mesma passagem — passou porque acabou de
  escrever o que foi verificar;
- o diagrama «está correcto» porque foi escrito com cuidado, mas nunca passou por um parser;
- o DDL «está correcto» por leitura, e nunca correu contra um Postgres.

Os dois últimos têm verificação directa e barata. Fá-la.

---

## Os revisores do ECC

Decisão do fundador de 2026-12-06, no KAM-313: cinco agentes do ECC ficam no uso diário e
chamam-se **pelo nome**, pelo eixo do diff.

| Eixo do diff | Agente (`subagent_type`) |
|---|---|
| `.py` | `ecc:python-reviewer` |
| `.ts` e `.js` | `ecc:typescript-reviewer` |
| SQL e migrações (`db/`) | `ecc:database-reviewer` |
| RLS, segredos, identidade ou egress | `ecc:security-reviewer` |
| Tratamento de erros, *fallbacks* e excepções engolidas | `ecc:silent-failure-hunter` |

- **Correm na mesma passagem**, ao lado do `code-review` e do `ponytail-review`. Não são uma
  segunda leitura: continua a haver uma revisão adversarial por ticket.
- **Recebem o mesmo que os outros revisores:** o diff, ou o documento, e os requisitos do
  ticket. Nunca a conclusão nem as justificações de quem fez o trabalho.
- **Os achados deles passam pela mesma verificação** (`CONFIRMADO` / `PLAUSÍVEL` / `MORTO`).
- Trazem instruções próprias e só têm Read, Grep, Glob e Bash: não editam o ramo.

---

## A estação jornada do cliente

Decisão do fundador de 2026-12-14 (KAM-347). Nesse dia o fundador ficou travado no WhatsApp de
`staging` com três defeitos que tinham passado todos os gates e todas as revisões: um
`handoff_id` derivado de um contador do *checkpoint*, que colidiu; o modo `pausada` sem saída; e
uma resposta do bot suprimida para sempre. **Cada revisor tinha visto só o seu diff, e ninguém
era dono da jornada.**

**Quando corre: sempre que o diff toca no fluxo do cliente** — `chr`, `consentimento`, `modos`,
`hnd`, `outbound` e `resposta` do `core-ts`, os nós e a vertical do AGR, o `worker-canal`. Não se
decide de memória: o `gates_do_diff.py` imprime-a como regra transversal, e a lista de caminhos é
uma só, o `SUPERFICIES` de `tools/lint_backlog/staging.py`, que um ensaio confere contra o
`roteamento.json`. Corre na **mesma passagem** dos outros revisores: não é segunda leitura.

**O que o revisor recebe**, e nada mais (nunca as justificações de quem fez):

1. **o diagrama do fluxo** — o da jornada do cliente, quando a E1 o publicar; até lá, o §10.2 do
   `docs/tecnica/01` (quem tem a palavra), o §8.1 (a janela de 24 h) e o §7.2 do `docs/tecnica/02`
   (o grafo do Vendedor);
2. **as quatro invariantes**;
3. **o diff**.

| # | Invariante | A pergunta que o revisor faz ao diff |
|---|---|---|
| **I1** | Toda a mensagem do cliente tem saída útil num prazo | Que mensagem entra por aqui e não leva a resposta, a passagem a humano ou o aviso, e em quanto tempo? |
| **I2** | Todo o modo não-bot tem saída, com prazo ou com instrução ao cliente | Que estado do diagrama este diff alcança e de onde já não sai — por relógio, por gatilho ou por uma frase que diga ao cliente o que fazer? |
| **I3** | Nenhuma resposta suprimida fica sem substituta | Que guarda, recusa ou *dedup* cala uma resposta, e o que sai em vez dela? |
| **I4** | Nenhum id deriva de um contador mutável | Que identificador nasce de um contador do *checkpoint*, do estado ou de uma sequência que reinicia, e o que colide quando reinicia? |

Cada invariante sai `RESPEITADA`, `VIOLADA` ou `FORA DO DIFF`, com o caminho do diagrama que a
decide. Uma `VIOLADA` é achado com **cenário concreto** — a mensagem, o estado em que chega, e o
silêncio ou a colisão que dá — e passa pela verificação como os outros. O ticket só fecha com a
medição em `staging` feita (G3, `python -m lint_backlog.staging`, em aviso até o fundador o
ligar).

---

## Verificação do achado

Um revisor instruído a encontrar problemas encontra problemas, haja-os ou não. Por isso o achado
não é o fim da revisão — é o início da verificação.

```text
ACHADO → verificar contra o código e o canon → CONFIRMADO | PLAUSÍVEL | MORTO
```

| Veredicto | Significa | Destino |
|---|---|---|
| **CONFIRMADO** | reproduzi-o, ou a leitura das fontes não admite outra interpretação | entra no portão de integração |
| **PLAUSÍVEL** | o mecanismo é real, a ocorrência não está demonstrada | relatório, com o que falta para decidir |
| **MORTO** | o canon, um ADR em vigor ou o próprio código desmentem-no | registo, com a evidência que o matou |

**Só o `CONFIRMADO` gera trabalho.** Um achado por verificar que vira ticket produz exactamente o
efeito contrário ao da revisão: ocupa a fábrica a fechar coisas que não estavam abertas.

Um `CONFIRMADO` precisa de **cenário concreto** — as entradas, o documento ou o estado que levam
ao resultado errado. Em trabalho documental, é a citação das duas fontes que se contradizem, com
ficheiro e secção. Se não consegues escrever o cenário, o achado é `PLAUSÍVEL`, por convicto que
estejas.

**Três coisas que matam um achado aqui**, e vale a pena procurá-las antes de o levantar:

- um **ADR em vigor** que já decidiu ao contrário, ou uma decisão aberta `D#` que ainda não
  decidiu nada — e por isso não há contradição, há espera;
- um **estado de verificação** que o achado leu como facto: um `INDÍCIO` citado como `INDÍCIO`
  não é um defeito, é a convenção a funcionar;
- uma **caixa por marcar** que não é trabalho por fazer, mas trabalho feito cuja caixa ninguém
  marcou — o EPIC-02 tem sete nesse estado desde 2026-10-23.

**O `MORTO` regista-se**, em `docs/analises/ANALISE-NN-<slug>.md`. Sem isso, a mesma hipótese
volta na próxima auditoria e paga-se outra vez a verificação — que é o custo que este veredicto
existe para evitar.

**Calibração.** Perto de 100% de achados confirmados significa que a revisão só procurou o
óbvio; perto de 0% significa que está a produzir ruído. Qual é a ordem de grandeza saudável
**neste** repositório é hoje `NÃO VERIFICADO`, e não se importa o número de outro conjunto
([`metricas-e-realimentacao.md`](metricas-e-realimentacao.md)).

---

## Evidência antes de conclusão

Cada afirmação relevante precisa de evidência nomeada.

```text
AFIRMAÇÃO: "O backlog está consistente."
EVIDÊNCIA:
- script de consistência sobre specs/INDICE.md §4 → N tickets, 0 erros (ciclos,
  prioridade invertida, fase invertida, dependências inexistentes);
- N blocos únicos `## KAM-NNN — ` nos 11 epics, 0 duplicados, 0 em falta;
- segunda passagem da sincronia mestre↔epics → 0 divergências.
```

Cita a verificação **pelo que ela faz e pelo resultado**, não pelo nome. «Corri o script de
verificação» não é evidência; «N tickets, 0 erros de consistência» é. O **N** é literal: um exemplo que carrega
a contagem viva fica errado ao ticket seguinte, e o que ele ensina é a forma.

E separa o que verificaste do que não verificaste. Nesta sessão, o conjunto de specs foi
verificado na estrutura (referências, grafo, unicidade, sincronia) e **não** foi lido linha a
linha; o SQL nunca correu. As duas coisas têm de aparecer no relatório.

---

## Regressão documental

Toda a alteração tem três partes, e a segunda é a que ninguém verifica:

```text
AFIRMAÇÃO NOVA  +  AFIRMAÇÃO PRESERVADA  +  CONTRADIÇÃO POSSÍVEL
```

Perguntas obrigatórias:

- Que outros documentos afirmam o que eu acabei de mudar? (`Grep`, não memória)
- Algum ADR passou a ser contrariado sem ser substituído?
- Alguma decisão aberta foi tratada como fechada?
- Algum nome mudou de significado sem passar pelo dicionário?
- Alguma capacidade mudou de fase sem se verificar quem depende dela?
- Alguma contagem, total ou tabela-resumo ficou a dizer o número antigo?
- Algum documento que repetia a versão antiga **continua a repeti-la** porque ninguém olhou?

A última é a assinatura do defeito mais caro deste conjunto. Quando o `docs/tecnica/04` corrigiu a
unicidade do ledger, o `docs/tecnica/08` ficou com a versão antiga — e nenhum dos dois documentos
sabia do outro.

---

## Padrões de defeito neste repositório

Estes padrões não são hipotéticos: todos foram encontrados neste conjunto. Procura-os por nome.

**Afirmação promovida de estado.** Um INDÍCIO citado como CONFIRMADO, ou uma leitura por
sumarizador apresentada como fonte primária. É o defeito mais comum e o mais difícil de ver
depois, porque a frase parece sólida. Antídoto: herdar sempre o estado da fonte, e dizer como
foi lida.

**Número proposto endurecido em requisito.** Um valor que eu escolhi numa conversa aparece três
documentos depois com ar de medição — tectos, limiares, volumes, metas de latência. Antídoto:
marca *proposta* e diz onde se calibra, no sítio onde o número aparece.

**Divergência de vocabulário entre escritores paralelos.** Três esquemas de `contacts`, três
tabelas de consentimento, `valor_kz` contra `valor_minor`, dois eventos para a mesma confirmação
de pagamento. Nenhum escritor errou; faltava dicionário. Antídoto: fixar o vocabulário antes de
paralelizar.

**Documento que fica a contradizer depois de uma correcção.** O vizinho que repetia a versão
antiga não se corrige sozinho. Antídoto: procurar quem mais afirma o mesmo, antes de fechar.

**Dependência em falta e prioridade invertida.** Um P0 que depende de um P1, um ticket que usa o
que outro produz sem o declarar. Cerca de 60 casos neste backlog, nenhum visível na leitura.
Antídoto: grafo verificado por script.

**Ciclo de dependências.** `KAM-027` exigia o gate golden, que vem de `KAM-040`, que depende de
`KAM-031`, que depende de `KAM-027`. Um ciclo não se vê a ler tickets um a um.

**Fase invertida.** Uma capacidade de fase 0 que depende de um ticket de fase 1 — o
`search_catalog` a precisar do índice. Torna o plano de fases impossível sem ninguém notar.

**Gate que não bloqueia o que diz bloquear.** O gate do Piloto não dependia do inventário de
subprocessadores nem da revisão de segurança, apesar de a Carta os exigir no DoD. Um gate é só
tão forte como as suas dependências declaradas.

**Capacidade atribuída a ferramenta cuja licença não a permite.** Typebot e n8n em fluxos de
tenants, publicação automática em redes sem App Review, MinIO depois de arquivado. Antídoto: ler
a licença e os termos antes de desenhar sobre a ferramenta.

**Verificação que valida o próprio trabalho.** Um script que corrige e verifica na mesma passagem
passa sempre. Antídoto: modo de verificação primeiro, escrita depois, e segunda passagem a dar
zero.

**Contagem desactualizada.** «12 ADRs» quando são 20, «13 documentos activos» quando são 14 com o 00 compilado,
totais por epic que não somam. É a assinatura típica de uma alteração feita a meio — e o sinal
mais fácil de procurar.

**Id derivado de contador no *checkpoint*.** `handoff_id = sha256(thread_id:handoff_seq)` com o
`handoff_seq` reposto a 0 em cada turno: a segunda passagem a humano tem o mesmo id da primeira, e
o `ON CONFLICT DO NOTHING` engole-a: ninguém é chamado, e em `staging`, a 2026-12-14, o HND
respondeu 503 e a conversa degradou (dívida 134; o mesmo defeito que o KAM-114 mediu no
`turn_seq`). Antídoto: um id nasce de algo que não volta atrás — um UUID, o `message_id` da Meta —,
e o ensaio corre **dois** turnos sobre o mesmo *checkpoint*.

**Estado sem saída.** Um modo ou um estado que o diff alcança e de que nada o tira: sem relógio,
sem gatilho e sem frase ao cliente que diga como sair (o `pausada` de 2026-12-14). Antídoto: para
cada estado novo ou alcançado, nomear a aresta de saída e o ensaio que a percorre (I2).

**Falha muda.** Uma resposta que não sai, uma passagem que não abre, um envio recusado — e nenhum
log, métrica ou alerta que o diga. Um `DO NOTHING`, um `except: pass`, um *fallback* que devolve
vazio. Antídoto: cada caminho de falha deixa rasto com nome, e o ensaio afirma o rasto e não só a
ausência de excepção (o `ecc:silent-failure-hunter` é o revisor deste eixo).

**Texto que promete o que não acontece.** «Vou chamar um colega» sem passagem aberta, «responda
PARAR» num estado que ignora o `opt_out`, um botão que o grafo não conhece. Antídoto: cada frase ao
cliente que anuncia uma acção aponta para o código que a faz, e o ensaio verifica a acção, não a
frase.

**Palavra com dois sentidos entre vocabulários.** O mesmo termo com dois significados em dois
sítios — «dono» como papel (quem tem a loja) e como modo da conversa, «humano» como intenção do
Vendedor e como modo. Cada lado está certo e a junção falha. Antídoto: o termo vai ao dicionário §3
com um sentido, ou passa a dois nomes.

**Decisão do utilizador apresentada como facto estabelecido.** Uma escolha do fundador é uma
decisão, não uma validação de mercado. A Carta está ratificada desde 2026-12-23, com a
classificação dos ADRs do seu §4; o dicionário e os limiares marcados *proposta* são **propostas**
até ratificação, e apresentá-los como decididos engana quem ler depois.

---

## Onde fica a revisão

As análises adversariais deste conjunto vivem em `docs/analises/ANALISE-NN-<slug>.md`, com:

- **objecto** (o que foi revisto, em que versão);
- **método** (como foi atacado);
- **achados classificados** por gravidade, com evidência por achado;
- **veredicto** explícito;
- o que **não** foi revisto.

A última secção é a que dá honestidade ao resto. Uma revisão que não declara o seu âmbito
convida a ser lida como mais completa do que foi.
