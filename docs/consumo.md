# Consumo de eventos — idempotência, DLQ e reconciliador

| Campo | Valor |
|---|---|
| Documento | `docs/consumo.md` |
| Ticket | KAM-006 — Consumidores idempotentes, `events_consumed` e DLQ |
| Estado | Revisão `0005` aplicada; *wrapper* de consumo (TypeScript e Python), DLQ, `once()` e reconciliador implementados; gate 8 com a *suite* `tests_eventos_consumo` activa (a contagem dá-a a corrida). O *wrapper* está no estrato `critico` da cobertura (`consumo.ts` 97%, `trabalho.ts` 100%). As caixas marcadas e as vazias estão nomeadas na secção de verificação do bloco do ticket |
| Âmbito | O lado do **consumidor**: tornar uma entrega *at-least-once* num efeito exactamente-uma-vez, decidir o que fazer com o que falha, e repor o que a fila perdeu. Nada do lado do produtor — isso é `docs/eventos.md` |
| Fontes | `docs/tecnica/06` §6.3, §6.4, §6.5; `docs/tecnica/00` §6.1; ADR-009, ADR-013; `specs/02` §3 (emenda 1.10) |

| Aprovação | Nome | Data |
|---|---|---|
| Arquitecto de Plataforma | | |
| Responsável de Segurança | | |

---

## 1. A tese, numa frase

A fila entrega **pelo menos uma vez**; o efeito acontece **exactamente uma
vez** porque a marca de consumo e o efeito partilham a transacção.

```
BEGIN
  SET LOCAL app.tenant_id = envelope.tenant_id
  n = INSERT INTO events_consumed (consumer, event_id, …) ON CONFLICT (consumer, event_id) DO NOTHING
  se n == 0: COMMIT; duplicado — e não se faz mais nada
  se exige_ordem: ler o último seq do agregado
  se o tipo causa transição: ler o estado do agregado
                  → Adiar          (a pré-condição ainda não chegou)
                  → ForaDeOrdem    (vem atrasado E a transição é inválida)
  efeito(bd, envelope)        ← na MESMA transacção
COMMIT
```

Em duas transacções haveria dois modos de falha, e os dois acontecem: efeito sem
marca (repete-se à próxima entrega) ou marca sem efeito (perde-se para sempre).
O segundo é o pior, e é por isso que a marca não se escreve antes.

O código está em `packages/core-ts/src/eventos/consumo.ts` e, espelhado, em
`libs/py-core/src/kamba_core/eventos/consumo.py`. Os dois lados existem porque
há consumidores nos dois idiomas, e um teste de paridade
(`TestParidadeDoTypeScript`) lê o TypeScript **como texto** e confronta os
números, o SQL e as assinaturas — duas implementações do mesmo contrato só se
mantêm honestas se houver uma máquina a confrontá-las.

## 2. O que existe na base

A revisão `0005` cria quatro tabelas e duas funções de retenção. O dicionário
tem-nas na **emenda 1.10**.

| Tabela | Chave | Para quê |
|---|---|---|
| `events_consumed` | `(consumer, event_id)` | A janela de deduplicação. 90 dias |
| `events_dlq` | `id` (`bigint IDENTITY`), único em `(consumer, event_id)` | O efeito que ninguém aplicou |
| `evt_dlq_aprovacoes` | `(dlq_id, aprovador)` | Os dois aprovadores do descarte, com o motivo de cada um |
| `evt_acoes` | `idempotency_key` | O `once(key, fn)` dos efeitos externos |

Duas **restrições** que não estão no documento e que esta revisão acrescenta,
declaradas como desvios aditivos:

- `events_consumed.tenant_id`, `agregado_tipo`, `agregado_id` e `agregado_seq`
  são `NOT NULL`. O §6.3 deixa-os nulos; sem eles a tabela não entra na RLS por
  tenant nem serve a leitura do último `seq`;
- `evt_subscricoes_payment_exige_ordem`: `tipo LIKE 'payment.%'` **obriga**
  `exige_ordem`. É a primeira metade do critério 7 — a configuração errada é
  recusada pela base, e não detectada no arranque.

A segunda metade é a verificação de arranque (`exigirOrdemNosPagamentos`, em
`services/worker-canal/src/consumidor.ts`), que continua a valer se alguém
largar a restrição. **As duas existem porque uma guarda que depende da outra não
é uma guarda.**

### As duas retenções

`evt_limpar_consumidos(p_dias int DEFAULT 90)` **recusa** menos de sete dias: a
janela tem de exceder a re-entrega da Meta, ou um evento re-entregue volta a
produzir efeito. `evt_limpar_dlq(p_dias int DEFAULT 30)` apaga 30 dias **após a
resolução** e nunca apaga uma entrada aberta, por mais velha que seja.

**Os *jobs* que as chamam não existem.** O privilégio existe (`EXECUTE` ao
`kamba_batch`); o agendador é o KAM-071 ou o KAM-080. Ver §7.

## 3. Dois papéis, e a razão de serem dois

Esta é a parte que a primeira versão errou, e vale registá-la.

| Trabalho | Papel | Porquê |
|---|---|---|
| Consumir | `kamba_app` | É quem tem `INSERT` em `events_consumed`, `INSERT` na DLQ e `SELECT/INSERT/UPDATE` em `evt_acoes` |
| Reconciliar, e publicar `evt_dlq_open` | `kamba_batch` | Procura o que se perdeu em **todos** os tenants e lê `evt_subscricoes`; tem `BYPASSRLS` e é auditado |

`kamba_app` é `NOBYPASSRLS` e as três tabelas têm `ENABLE`, `FORCE` e a política
`tenant_iso`. Daí a primeira instrução da transacção ser o `SET LOCAL
app.tenant_id`, **tirado do envelope** — que é o arquivo a dizer de quem o
evento é, e não a fila, que trouxe um ponteiro. Sem ele o `INSERT` não falha por
privilégio: falha o `WITH CHECK`, e a mensagem fala de *row-level security* e
não de uma variável esquecida.

O mesmo vale fora da transacção do consumo, e por isso duas funções abrem a sua:

- `paraDlq()` — a transacção do consumo já fez `ROLLBACK` quando se chega aqui,
  e com ela foi-se o contexto. Sem um `SET LOCAL` próprio, o evento que falhou
  seis vezes desaparecia sem deixar linha;
- `once()` — é chamado de dentro **e** de fora da transacção do consumo, e
  depender de um `SET LOCAL` alheio fazia a mesma função funcionar num sítio e
  falhar no outro. Duas transacções curtas, com o efeito externo **entre** as
  duas.

Para a leitura do envelope — que acontece antes de haver transacção — o `tenant_id`
vem do *job*: o publicador põe-no nos dados e o reconciliador também. É um
ponteiro, não uma autoridade: se não for o do evento, a leitura sob RLS não vê
nada e falha fechada.

### A ligação à fila: o consumidor espera, o publicador desiste

O BullMQ **recusa-se** a criar um `Worker` sobre um cliente com
`maxRetriesPerRequest` diferente de `null`, e tem razão: um *worker* fica
bloqueado num `BRPOPLPUSH` à espera do próximo *job*, e uma leitura que desiste
ao fim de N tentativas transforma uma reconexão numa paragem de consumo.

O publicador quer exactamente o oposto, e também por boa razão: com a fila em
baixo, o `add` tem de **falhar** para o *outbox* recuar e tentar outra vez
(`docs/eventos.md` §4, critério 4 do KAM-005). As duas ligações são duas
constantes — `LIGACAO_QUE_ESPERA` e `LIGACAO_QUE_FALHA_DEPRESSA` — e trocá-las
é um defeito em qualquer das direcções: num sentido o consumidor morre ao
arrancar, no outro o *outbox* deixa de saber que a fila caiu. Estão presas por
`db/tests/test_consumo_contrato.py`, `TestLigacaoDoWorker`.

A assimetria não é acidental: o que o publicador perde ao desistir volta pelo
*outbox*; o que o consumidor perderia ao desistir não volta por si, e a rede
para isso é o reconciliador.

### Uma ligação por entrega, e poucas por consumidor

`concurrency: 1` limita a **fila**, não o processo: dezasseis filas são
dezasseis trabalhos ao mesmo tempo. Com uma ligação partilhada, os `BEGIN` e
`COMMIT` de dezasseis transacções intercalavam-se na mesma sessão — um `COMMIT`
de uma fila fechava a transacção de outra, e a marca de consumo de um evento
ficava confirmada com o efeito de outro. Por isso a opção do
`criarTrabalhadores` é `ligar()`, uma fábrica, e cada entrega tem uma ligação só
para ela, da leitura do envelope ao `COMMIT`.

Até ao KAM-494 cada fila guardava a sua para sempre: com o uso, um consumidor chegava
às dezasseis e ficava lá, e a 2026-12-25 a base de `staging` recusou serviços por não
ter lugar. Hoje as filas de um consumidor partilham um conjunto pequeno
(`conjuntoDoConsumo`): no máximo quatro ligações (duas nos consumidores de eventos
raros), uma de cada vez por entrega, e uma que fique 30 s sem trabalho fecha-se. Com
as quatro ocupadas, a entrega seguinte espera pela sua vez, por ordem de chegada; o
BullMQ renova-lhe a tranca, e a ordem dentro da fila não muda. Essa espera não tem
prazo próprio: acaba porque cada entrega à frente tem os limites da secção seguinte. A soma dos máximos de
todos os serviços está no [`infra/ligacoes.yaml`](../infra/ligacoes.yaml), e um ensaio
falha se ela deixar de caber na base. Os três números são *proposta*.

Nenhuma suite de execução vê isto com um evento de cada vez, e é por isso que o
acoplamento está fixado por texto em `db/tests/test_consumo_contrato.py`.

### Uma espera pela base tem fim (KAM-462)

Os consumidores que correm sobre o `criarTrabalhadores` abrem as ligações com limites de
tempo: primeiro só os da resposta ao cliente (`outbound` e `painel`), e desde o KAM-494
todos, porque as filas partilham poucas ligações e uma consulta presa ficava com o lugar
das outras. O PostgreSQL não vê um ciclo
que passa pelo processo: a transacção do consumo espera pelo envio, o envio espera por
uma tranca de um terceiro, e o terceiro espera pela linha que o consumo trancou. A
2026-12-24 isso parou uma fila cinco minutos e meio. Os valores são *proposta*, vivem em
`packages/core-ts/src/ligacoes_pg.ts` e a razão de cada um está lá:

| Espera | Limite |
|---|---|
| Por uma tranca | 5 s (`lock_timeout`) |
| Pela tranca da conversa, que o AGR segura o turno inteiro | 90 s, só nessa instrução |
| Por uma instrução | 15 s no servidor, 120 s do lado do cliente |
| Transacção parada: o consumo, à espera do envio | 30 min, acima do envio mais lento que cabe nos prazos |
| Transacção parada: o envio | 60 s |
| Por uma ligação | consumo 10 s, envio 120 s, identidade 10 s |

**O que solta o ciclo é o limite da tranca**; o de 30 min é a rede. Esgotado, é um erro
técnico (§4): o evento recua pela escada, e a fila segue para o seguinte. Uma tranca que
dure mais do que a escada inteira (cerca de 13 min) leva o evento à DLQ, onde antes
esperava sem fim. Reprocessa-se (§5).

O HND, que não consome por aqui, não os deve ter iguais (KAM-466): não segura
uma transacção à espera de outra ligação, e o `transitar` dele espera de propósito pela
tranca do turno do AGR, que 5 s cortavam.

## 4. Quatro saídas, e a diferença entre elas

A decisão não está no `consumir()` — está no `processar()` de
`packages/core-ts/src/eventos/trabalho.ts`, que se testa **sem fila e sem
BullMQ**, com um cliente SQL falso.

| Saída | Quando | O que acontece |
|---|---|---|
| `Adiar(5 s)` | A pré-condição ainda não se verifica (`payment.confirmed` antes de `aguarda_pagamento`) | Tenta-se outra vez. Esgotadas as tentativas: DLQ com `adiado_sem_resolver:` — **nunca** a transição aplicada à força |
| `EstadoIncompativel` | O agregado está num estado **terminal** para aquele tipo. Desde o KAM-050 **nenhum estado o é** para os dois eventos que pagam: `expirada` é o pagamento tardio, e a `cancelada` e os estados a partir de `paga` vão ao efeito pela `ESTADOS_DE_EXCEPCAO`. A classificação fica, e um efeito pode levantá-la | DLQ à primeira, com `erro = 'estado_incompativel'`. Não há tentativa que resolva um estado que não volta atrás |
| `ForaDeOrdem` | O evento vem atrasado **e** a transição não é válida | DLQ à primeira, com `erro = 'fora_de_ordem'`. Não há tentativa que resolva um atraso |
| qualquer outro erro | Falha técnica | Recua pela escada; na sexta, DLQ com a classe e o lugar do erro, e nunca com a mensagem (KAM-456) |

**A quarta saída é do KAM-055, e a ordem em que se verifica é o que a torna
útil.** Os dois estados terminais caíam, sem ela, em sítios diferentes e
errados: o `cancelada` não tem arestas de saída, pelo que o `podeTransitar` diz
«não» e o consumidor **adiava** — seis tentativas e meia hora de fila para
acabar em `adiado_sem_resolver`, que esconde a razão a quem abre a entrada; e o
`expirada` **está** na `TRANSICOES` com `paga` de propósito (o pagamento tardio
do Multicaixa por referência é um caso real, e é o KAM-050 que o implementa),
pelo que o `podeTransitar` diz «pode» e o efeito ia aplicar uma transição que o
grafo da base recusa com um erro técnico. Por isso a classificação corre
**antes** do `podeTransitar`, e a lista (`ESTADOS_INCOMPATIVEIS`) é distinta da
`TRANSICOES`: o grafo do §6.1 continua a ser o do negócio, e o que a lista diz é
só que **este** consumidor não implementa aquela aresta.

**O KAM-050 esvaziou a lista e acrescentou uma segunda.** Um pagamento
autenticado é dinheiro real em qualquer estado, e o `docs/tecnica/03` §6.6
dá-lhe um destino em cada um: `expirada` paga (regras 1 e 2), `cancelada` e os
estados já pagos pedem reembolso sem transitar (regras 3 e 4). Os primeiros
chegam ao efeito pelo `podeTransitar`; os outros pela `ESTADOS_DE_EXCEPCAO`,
que se consulta **antes** da ordem e do adiamento: a ordem existe para impedir
uma transição fora de tempo, e estes não transitam — dois pagamentos reais
entregues fora de ordem fazem o de `seq` menor chegar depois, e a DLQ perdia o
pedido de reembolso dele. Só `criada` continua a adiar: a referência ainda não
foi emitida.

**O `estadoDe` recebe a ligação da transacção por argumento**, e não um cliente
guardado no construtor da máquina. A razão foi medida ao ligar o primeiro
consumidor real (KAM-055): o `consumir` corre `SET LOCAL app.tenant_id` **dentro**
da sua transacção, pelo que uma máquina ligada a outra sessão lê a réplica sem
contexto — e sob RLS `FORCE` isso não é «vê menos», é `null` **sempre**, que a
pré-condição lê como «o agregado ainda não existe» e adia até à DLQ.

> **O espelho em Python não acompanha estas duas, e isso fica dito.** O
> `libs/py-core/src/kamba_core/eventos/` tem `Adiar`, `ForaDeOrdem` e o
> `estado_de(tipo, id)` sem ligação — não tem `EstadoIncompativel` nem o
> argumento novo. Os 97 ensaios de paridade continuam verdes (medido), porque
> nenhum deles compara o conjunto de saídas entre os dois idiomas. O consumidor
> Python serve as verticais do AGR, que **avisam** e não transitam encomendas,
> pelo que a divergência não tem hoje caminho de dano; mas é uma divergência
> numa classificação de segurança entre dois idiomas da mesma biblioteca, e
> fecha-se com quem é dono da paridade. Credor: **KAM-006**.

A pré-condição de estado é verificada **fora** do `exige_ordem`, e isto foi uma
correcção: com ela dentro, uma subscrição com `exige_ordem = false` sobre um tipo
que causa transição aplicava-a sem verificação nenhuma — e a restrição do DDL só
obriga `exige_ordem` em `payment.%`, pelo que o buraco era alcançável por
configuração. A **ordem** continua dependente de `exige_ordem`: sem o último
`seq` não se sabe se o evento vem atrasado, e sem isso a saída é sempre `Adiar`.

### A escada, e o acoplamento que a tornava decorativa

1 s, 5 s, 30 s, 2 min, 10 min, sobre 1 + 5 tentativas — a escada do §6.4, em
`ESCADA_DO_CONSUMIDOR`. O publicador tem uma escada **diferente** de propósito
(`ESCADA_DE_RECUO`, tecto de 30 s): ali o que recua é a republicação de um
evento que ninguém consumiu; aqui o que recua é um efeito de negócio cuja
pré-condição pode levar minutos a chegar.

**O BullMQ só consulta a escada se o *job* a pedir.** A estratégia de recuo do
*worker* (`backoffStrategy`) só é chamada quando as opções do *job* dizem
`backoff: { type: 'custom' }` — e quem cria o *job* é o **publicador**. Com o
`exponential` que lá estava, o recuo real era 1 s, 2 s, 4 s, 8 s, 16 s: a
contagem de tentativas do critério 2 ficava certa e os **intervalos** errados,
que é a pior combinação porque passa despercebida. Está corrigido em
`filas_bullmq.ts`, e os dois ficheiros estão presos por
`test_o_job_pede_a_escada_do_consumidor`.

O atraso de um `Adiar` **não** é o degrau da escada: são duas razões diferentes
para esperar, e um `Adiar` a herdar o degrau esperava dez minutos por uma
encomenda que ia ser paga a seguir. O `backoffStrategy` recebe o erro e
distingue-as.

E **não** se chama `moveToDelayed`: o BullMQ só aceita esse movimento se o que se
lançar a seguir for um `DelayedError` dele. Com outro erro, o *job* já não está
activo e o tratamento da falha rebenta a dizer que falta o *lock* — um evento
adiado ficava preso em vez de ser retentado.

### Quando o envelope não se lê

A leitura do envelope corre **antes** da política, e por isso fora dela. Um
erro ali, deixado a subir, esgotava as seis tentativas e deixava o *job* em
`failed` no Redis — sem linha na DLQ, sem métrica e sem alerta —, e como não há
`events_consumed` nem `events_dlq` o reconciliador voltava a enfileirá-lo de
cinco em cinco minutos durante 24 h. Um ciclo silencioso, que é a pior forma de
perder um evento. Cada classe de erro tem a sua resposta:

| Erro | Resposta | Porquê |
|---|---|---|
| O *job* não traz `tenant_id` | Falha à primeira, sem DLQ | Nenhuma retentativa acrescenta um tenant a um *job*, e sem tenant não há linha de DLQ possível: a DLQ é isolada por tenant e quem escreve está sujeito à política |
| O arquivo não tem o evento | `Adiar`; na última tentativa, entrada com `tipo = evt.ilegivel` | Pode ser cedo: o publicador põe o *job* na fila **antes** do `COMMIT` que arquiva. Esgotadas as tentativas, abre-se a entrada com o que se sabe — o `event_id`, o tenant e o motivo — em vez de deixar o evento no ciclo |

## 5. A DLQ, e quem a fecha

Uma entrada na DLQ não é um erro técnico: é **um efeito de negócio que ninguém
aplicou**. Um `payment.*` ou um `order.paid` ali é cliente que pagou sem
confirmação — Sev1, e é por isso que a severidade se decide pelo **tipo** e não
pela contagem. As restantes alertam depois de uma hora aberta.

### Uma entrada por ciclo, e não uma por evento

A unicidade é **parcial**: `(consumer, event_id)` **entre as abertas**. Duas
falhas na mesma execução dão uma entrada; um ciclo novo depois de uma
resolução abre a sua, e a anterior fica.

A alternativa — unicidade sobre o par inteiro — tinha este buraco: um evento
falha seis vezes e entra na DLQ, alguém reprocessa-o, o reprocessamento volta a
falhar, e a segunda falha colide com a linha **fechada** e não escreve nada.
Zero entradas abertas sobre um efeito por aplicar, `evt_dlq_open` a zero, e a
retenção de 30 dias a apagar a única evidência. Reabrir a linha fechada com um
`DO UPDATE` resolvia-o, mas obrigava a dar `UPDATE (estado, …)` a `kamba_app` —
e com isso quem consome passava a poder **fechar** uma entrada sozinho, que é
desfazer do lado do código a regra dos dois aprovadores.

A métrica é `evt_dlq_open{tipo}`, a primeira de etiqueta aberta do repositório:
admite nomes com a gramática `familia.verbo` e tem tecto (`MAXIMO_DE_TIPOS = 64`)
— uma métrica que cresce sem fim deixa de ser observabilidade. O KAM-465 juntou-lhe
a idade da mais antiga por tratar (`evt_dlq_age_seconds{tipo}`; uma `agent.replied` com
mais de 24 h não conta, e alerta à parte) e a hora da última leitura (`evt_dlq_read_timestamp_seconds`),
que separa a fila vazia da fila que ninguém leu. É um *gauge* da
realidade e não um contador de chamadas, pelo que quem o publica é o processo,
pela ligação de operação, com `publicarAbertas()` — e não quem acabou de falhar
um evento. Quem consome tem `INSERT` na DLQ e o `SELECT` de **três colunas**, e não tem
`UPDATE` nem `DELETE` — pelo que não pode resolver uma entrada sozinho: a regra
dos dois aprovadores vale também contra código, e não só contra pessoas.

As três colunas não são uma escolha: o `ON CONFLICT (consumer, event_id) WHERE
estado = 'aberta'` precisa dos dois elementos **e** do predicado para o
PostgreSQL achar o índice parcial, e as três contam como leitura. **Medido**
contra o PG 18.6: com `INSERT` sozinho, e com `INSERT` mais `SELECT (estado)`,
o `INSERT` dá `permission denied for table events_dlq`; com as três, corre.

O que fica fechado é o **`id`**, e é essa a propriedade que importa. A RLS já
limita este papel às linhas do seu tenant, pelo que o que ele lê é dele; o que
uma sequência revelaria, pelos saltos, é o volume de falhas do **vizinho** (a
regra do dicionário §2). `SELECT *`, `SELECT id`, `SELECT envelope` e
`SELECT erro` continuam todos recusados, e há teste para cada um.

As regras de alerta são do KAM-465 (§9, linha 1).

Fechar uma entrada é acto de operação, com ferramenta própria:

```bash
python db/dlq.py listar
python db/dlq.py reprocessar <id> --operador <nome>
python db/dlq.py descartar <id> --aprovador <nome>
```

Três regras da ferramenta, e não do costume de quem opera: reprocessar e
descartar recusam-se **pelo lado ruidoso** sobre uma entrada já fechada;
descartar um `payment.*` **recusa-se aqui**, e faz-se pelo acesso de excepção,
com a chave de cada uma das duas pessoas (KAM-484; a base recusa-o também ao
`kamba_batch`); e a ferramenta **não toca na fila** — quem volta a
pôr lá o evento é o reconciliador, na passagem seguinte (até cinco minutos), e
a mensagem di-lo por extenso.

### Reprocessar repõe mesmo (KAM-429)

Até ao KAM-429 a frase de cima era falsa: a consulta do reconciliador saltava
qualquer par com linha na DLQ, **fechada ou não**, e o «Reprocessar» tirava a
entrada da lista sem repor nada. E havia uma segunda camada por baixo: o *job*
acabado fica guardado no Redis com o mesmo `jobId`, e o BullMQ ignora calado o
`add` de um `jobId` que ainda conhece. Corrigir só a consulta não chegava.

O que decide se uma entrada volta:

| Estado das entradas do par `(consumer, event_id)` | O que faz o reconciliador |
|---|---|
| nenhuma | repõe, dentro da janela de 24 h do evento (§6) |
| alguma `aberta` | nada: espera por uma pessoa |
| alguma `descartada` | nada: foi decidido que não se aplica |
| todas `reprocessada` | repõe, dentro de 24 h **contadas da resolução**, e larga antes o *job* acabado que for anterior a ela |

**O efeito não se duplica.** A reposição é a mesma entrega de sempre: o consumo
grava `events_consumed` na transacção do efeito, e um par que já lá esteja não
volta. Um evento reposto que falhe outra vez abre um ciclo novo na DLQ, e essa
entrada, aberta, trava a reposição seguinte. Se a base cair e a falha não chegar
à DLQ, o *job* falhado larga-se e o evento volta a repor-se, dentro da janela.

**O reprocessamento recusa-se, e deixa a entrada aberta**, quando nada a ia
repor: o evento já não está no `events_log`, o consumidor não tem subscrição
activa para aquele tipo, o par já foi descartado, ou há outra entrada aberta. Fechar nesses casos era
apagar a única evidência de um efeito por aplicar.

### O motivo da última falha (KAM-456)

O `listar` mostra, depois do motivo, porque falhou a última tentativa:
`tentativas_esgotadas (sem_conversa)`. São as colunas `ultima_falha` e
`ultima_falha_classe`, que o AGR e o IDX escrevem; a lista dos códigos está no dicionário §3.33. As entradas
anteriores à revisão `0112` não o têm.

| O que se lê | O que quer dizer | Reprocessar serve? |
|---|---|---|
| `sem_conversa`, `sem_contacto` | Não há a quem falar | Só depois de a conversa existir |
| `base_indisponivel`, `servico_indisponivel` | Algo estava em baixo, ou a base ocupada | Sim, com o serviço de volta |
| `base_recusou`, `servico_recusou` | Responderam, e recusaram | Não, sem se corrigir a causa |
| `desconhecido:<Classe>` | Um erro que ninguém previu | Primeiro lê-se o código |

Os consumidores em TypeScript guardam no próprio `erro` a classe, o SQLSTATE e o
lugar do código (`erro_tecnico:TypeError em efeito.ts:210`). **Nenhum dos dois
guarda a mensagem do erro**, que pode citar um telefone ou o texto de um cliente.
As entradas antigas do TypeScript ainda a têm, até à retenção as apagar.

O que fica por saber operar:

- **Depois de 24 h sem efeito, a entrada não volta sozinha.** O `listar` mostra
  as reprocessadas que ainda não têm efeito, e um segundo `reprocessar <id>`
  recomeça a janela. Dentro das 24 h recusa-se: já está mandada.
- **Um envelope que o AGR não conseguiu ler fica em nome de `agr_servicos`**, que
  é o primeiro da tabela, venha da fila que vier. Se ele não subscrever o tipo, a
  recusa diz quem o subscreve; essa entrada não se repõe por aqui.
- **Na primeira passagem depois de instalar o KAM-429, voltam à fila as entradas
  reprocessadas nas 24 h anteriores** sem efeito registado. Antes de instalar,
  vê-se se alguma foi reparada à mão:
  `SELECT id, consumer, tipo, event_id FROM platform.events_dlq WHERE estado = 'reprocessada' AND resolvido_at > now() - interval '24 hours';`
- **Um pagamento reposto sobre uma encomenda entretanto paga abre um pedido de
  reembolso**, porque é tratado como segundo pagamento (KAM-050). Antes de
  reprocessar um `payment.*`, vê-se o estado da encomenda.
- **O aviso ao cliente repete-se** se um `order.created` reposto voltar a falhar
  de vez no serviço de pagamentos: cada ciclo da DLQ avisa.

## 6. O reconciliador: o buraco que o outbox não fecha

O publicador marca `publicado_at` **depois** do `add` à fila. Se o Redis perder
o *job*, a linha do outbox já está publicada e o publicador não lhe volta a
tocar: para ele, o trabalho está feito. O evento ficou arquivado em
`events_log` e nunca chegou a consumidor nenhum.

A verdade usada para o detectar não é a fila — que já perdeu a informação — é a
diferença entre **o que o arquivo diz que foi publicado** e **o que o consumo e
a DLQ dizem que chegou** (a consulta do §6.5), mais as entradas da DLQ mandadas
reprocessar (§5). Corre a cada cinco minutos, com o
**seu** *lock* consultivo (7102, o seguinte ao do publicador): com o do
publicador, uma réplica em espera para publicar ficava em espera para repor.

O `jobId` é o `event_id`, como na publicação: se o *job* original ainda existir,
o BullMQ recusa o duplicado (excepto numa entrada mandada reprocessar, em que o
*job* acabado se larga antes: §5); e se chegar duas vezes, o consumo idempotente
absorve. São as duas redes, e as duas são precisas.

A janela (24 h) e a carência (10 min) do §6.5 são **parâmetros** e não literais
no SQL, por uma razão de prova: com os literais dentro da consulta, verificar a
reposição levava dez minutos de espera real por execução. Os valores por omissão
são os do documento, e há um teste que mostra que a carência de produção protege
o que acabou de ser publicado.

**Uma subscrição nova só vale para o que acontece depois dela** (KAM-485). A
coluna `evt_subscricoes.desde` di-lo, e o publicador e o reconciliador respeitam-na: sem ela, uma
migração que subscrevesse um tipo entregava ao consumidor novo as últimas 24
horas. Tem um minuto de folga, para um evento cuja transacção abriu antes da
migração. **Quem voltar a ligar uma subscrição desligada escreve o `desde`.**

Entre a migração e a troca dos serviços, quem recebe o tipo novo ainda não o
conhece. O AGR e o índice repetem-no pela escada, cerca de doze minutos, antes de
abrirem a entrada `tipo_desconhecido` ou `versao_desconhecida`.

## 7. O que se prova, e onde

| Propriedade | Onde | Como |
|---|---|---|
| A decisão (classificação de erros, escada, `once`) | `packages/core-ts/tests/eventos.consumo.test.ts`, `eventos.dlq.test.ts` | Base falsa, sem fila |
| O espelho em Python e a paridade com o TypeScript | `libs/py-core/tests/test_eventos_consumo.py` | 59 testes (80 com a máquina de estados); o TypeScript lido como texto |
| O esquema, os privilégios e os inventários fechados | `db/tests/` | PostgreSQL real, `downgrade base` incluído |
| Os acoplamentos entre ficheiros | `db/tests/test_consumo_contrato.py` | Texto: o que nenhuma execução distingue de coincidência |
| A DLQ operada (dois aprovadores, códigos de saída) | `db/tests/test_dlq.py` | PostgreSQL real |
| O isolamento das três tabelas | `db/tests_isolamento/` | Dois tenants, leitura cruzada, gate 6 |
| **A transacção, a contagem de tentativas e a reposição** | `db/tests_eventos_consumo/` | PostgreSQL **e fila** reais; 19 testes, ~95 s |
| A recusa de arranque | `services/worker-canal/tests/consumidor.test.ts` | A função, sem levantar o processo |

### O relógio acelerado, e porque é honesto

A *suite* com fila corre com a escada em cinco degraus de 300 ms e a carência da
reposição a zero. É o que os «Testes Requeridos» do ticket pedem, e a razão é
aritmética: com a escada do §6.4, cada um dos testes que esgota as seis
tentativas esperava 756 s, e são dois; com a carência do §6.5, cada verificação
da reposição esperava dez minutos.

O que o relógio acelerado **não** faz é esconder os valores: a escada real está
provada em `TestEscada`, nos dois idiomas, e o acoplamento que a torna efectiva
em `test_o_job_pede_a_escada_do_consumidor`. O que a *suite* com fila mede é a
**contagem** de tentativas e o caminho — que é o que nenhum teste sem fila diz.

## 8. Para quem escreve um consumidor

1. **A subscrição entra em `evt_subscricoes`** — `(consumer, tipo, versao_max,
   finalidade)`. Um `payment.*` sem `exige_ordem` é recusado pela base.
2. **O efeito recebe `(bd, envelope)`** e corre **dentro** da transacção. Usa
   essa ligação e nenhuma outra para o que é base de dados: outra ligação não
   está na transacção, e o que ela escrever sobrevive a um `ROLLBACK`.
3. **Um efeito externo não entra na transacção, e o `once()` também não.** É a
   regra mais fácil de quebrar deste documento, e a mais cara: o PostgreSQL não
   encadeia transacções, pelo que um `BEGIN` do `once()` dentro da transacção
   do consumo é um aviso e mais nada — e o `COMMIT` seguinte **fecha a
   transacção do consumo**, confirmando a marca de `events_consumed` antes de o
   efeito existir. Uma falha a seguir deixava o evento marcado como consumido e
   sem efeito, e toda a re-entrega passava a ler «duplicado»: o efeito nunca
   mais acontecia, não havia entrada na DLQ e o reconciliador saltava-o. O
   `once()` **recusa-se** a correr numa ligação com transacção aberta
   (`TransaccaoAlheiaError`), e é assim que isto falha alto em vez de
   silenciosamente.

   A chave é `consumer:event_id:acção` — a mesma que vai no `Idempotency-Key`
   do pedido ao terceiro, para que quem o recebe possa também deduplicar.
   **Onde corre, hoje, não está decidido:** o esqueleto do `worker-canal` não
   tem efeitos externos e o laço não tem um gancho depois do `COMMIT`. Ver §9,
   ressalva 7.
4. **Um *worker* destas filas tem de definir o `backoffStrategy`.** Os *jobs*
   são criados com `backoff: {type: 'custom'}`, e um *worker* que não forneça a
   estratégia obtém atraso indefinido: retenta de imediato e queima as seis
   tentativas num instante. Quem escrever um consumidor novo usa o
   `criarTrabalhadores()`, que já a traz.
5. **Nada de contadores próprios de tentativas.** O número vem da fila: com duas
   réplicas, um contador próprio contava metade cada uma e o evento ia para a
   DLQ ao dobro das tentativas — ou nunca ia.
6. **Um tipo que causa transição exige máquina de estados.** Sem ela o consumo
   recusa-se a correr, porque o ADR-013 manda que `paga` só se alcance por
   evento autenticado.

## 9. O que fica por decidir

| # | Decisão | Estado |
|---|---|---|
| 1 | **As regras de alerta existem desde o KAM-465**, quatro, no `infra/compose/prometheus/regras/kamba.yml`. Falta o canal que leva o alerta a uma pessoa: o Alertmanager não notifica ninguém | Canal por escolher (`observabilidade.md` §4). A severidade e o prazo da `agent.replied` são *proposta* |
| 2 | **Os *jobs* de retenção não existem.** As duas funções e o `EXECUTE` ao `kamba_batch` existem; quem as chama todos os dias não | Sem ticket; nasce com a retenção (KAM-071) ou com o procedimento de *deploy* (KAM-078) |
| 3 | **O efeito do processo do `worker-canal` é um esqueleto.** Regista e mais nada: as verticais que consomem eventos são o KAM-038 e o *core* de comércio é o KAM-041 | Por desenho. Quem acrescentar uma vertical troca o efeito e mais nada |
| 4 | **`evt_acoes` é nome em proposta**, como o próprio ticket diz. Está no dicionário na emenda 1.10, marcado como tal | Devolvida — de quem aprova emendas |
| 5 | **O consumidor precisa de duas ligações com papéis diferentes** (`KAMBA_CONSUMIDOR_DB_URL` e `KAMBA_CONSUMIDOR_OPS_DB_URL`), e o cofre do KAM-010 ainda não distribui a segunda | Registada. Hoje é configuração de ambiente; o inventário de segredos é o KAM-010 |
| 6 | **Quem recolhe as métricas.** Existem em memória e em `/metrics`; não há Prometheus | Sem ticket, como em `docs/eventos.md` §11 |
| 7 | **Onde corre um efeito externo no laço do consumidor.** O `once()` existe e recusa-se a correr dentro da transacção do consumo (§8, ponto 3), mas o laço não tem um gancho depois do `COMMIT` e o esqueleto não tem efeitos externos | Sem ticket; nasce com a primeira vertical que mande uma mensagem (KAM-038) ou com o *core* de comércio (KAM-041) |
| 8 | **A versão acima de `versao_max` sem conversor.** O ticket pede «evento `bloqueado` com alerta Sev2, nunca descartado», e o consumidor **não o vê**: quem converte é o publicador, à saída (`docs/eventos.md` §4), com a `versao_max` da subscrição. O estado `bloqueado` no `events_outbox` é a ressalva 3 do KAM-005, e é lá que vive | Devolvida, no KAM-005. Aqui fica a nota de que o caminho não passa pelo consumidor |
| 9 | **Quantas ligações à base um consumidor abre.** Eram dezasseis por réplica, sem nunca se largarem, e a base esgotou-se. Desde o KAM-494 são quatro no máximo, ou duas, contra um `max_connections` de 480 (KAM-592; eram 420 no KAM-494, 450 no KAM-521 e 460 no KAM-441) com a soma feita no `infra/ligacoes.yaml` | Decidida, em *proposta*. Medida em `staging` a 2026-12-25: treze medições sem recusas, no máximo 40 ligações ao todo e quatro num consumidor (`docs/evidencia/KAM-494.md`) |

## 10. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Outubro 2026 | Emissão (KAM-006): revisão `0005`, *wrapper* de consumo nos dois idiomas, DLQ com Sev1 por tipo e descarte a dois aprovadores, `once()`, reconciliador com *lock* próprio, e a *suite* `tests_eventos_consumo` no gate 8. Registo de três defeitos que só a base e a fila reais mostraram: o consumo precisa do contexto de tenant na transacção, cada fila precisa da sua ligação, e o *job* tinha de pedir a escada do consumidor para ela ser consultada. | Equipa KAMBÁ |
| 1.1 | Outubro 2026 | Três correcções da revisão adversarial (ANALISE-23): o `once()` passa a **recusar-se** a correr dentro da transacção do consumo, onde o seu `COMMIT` confirmava a marca de consumo sem o efeito (§8, ponto 3); a leitura do envelope passa a ter política própria, sem a qual um evento ilegível ficava num ciclo de reposição silencioso (§4); e a unicidade da DLQ passa a ser **parcial**, para que um ciclo novo depois de uma resolução abra a sua entrada sem precisar de dar `UPDATE` a quem consome (§5). | Equipa KAMBÁ |
| 1.2 | Novembro 2026 | **KAM-055: a quarta saida, e o `estadoDe` a receber a ligacao.** O §4 passa de tres saidas a quatro — entra o `EstadoIncompativel`, com `erro = 'estado_incompativel'` **a primeira tentativa** —, e fica escrito porque a classificacao corre **antes** do `podeTransitar`: sem ela, o `cancelada` adiava seis vezes para acabar em `adiado_sem_resolver` e o `expirada`, que esta na `TRANSICOES` de proposito (pagamento tardio, KAM-050), deixava o efeito tentar uma transicao que o grafo da base recusa. E o `estadoDe` da `MaquinaDeEstados` passa a receber o `bd` por argumento: com o cliente no construtor, a maquina lia a replica sem o `app.tenant_id` da transaccao do consumo e, sob RLS `FORCE`, devolvia `null` **sempre** — isto e, adiava todos os eventos ate a DLQ. Medido ao ligar o primeiro consumidor real; a `MaquinaNaBase` nunca tinha sido construida em producao. **E declara-se o que o espelho em Python nao acompanha** (as duas, com os 97 ensaios de paridade verdes porque nenhum compara o conjunto de saidas entre os idiomas), com credor KAM-006. | Equipa KAMBA |
| 1.3 | Novembro 2026 | **KAM-050: os estados terminais deixam de o ser para os pagamentos.** O §4 diz que a `ESTADOS_INCOMPATIVEIS` ficou vazia e porquê, e que a `ESTADOS_DE_EXCEPCAO` leva ao efeito um pagamento sobre uma encomenda `cancelada` ou já paga, depois da verificação de ordem e antes do adiamento. O espelho em Python continua sem as duas listas, como a versão 1.2 já declarava. | Equipa KAMBÁ |
| 1.4 | Dezembro 2026 | **KAM-429: reprocessar repõe mesmo o evento.** O §5 deixa de prometer uma reposição que não acontecia: a tabela do que cada estado da DLQ faz ao reconciliador, a janela contada da resolução, o *job* acabado largado antes, as recusas da ferramenta e o que fica por saber operar. O §6 remete para lá. Sai a contagem de testes escrita à mão | Equipa KAMBÁ (redigido por agente) |
| 1.5 | Dezembro 2026 | **KAM-456: a DLQ diz porque falhou a última tentativa.** O §5 ganha a leitura da `ultima_falha` e o que cada código pede a quem opera; o §4 deixa de guardar a mensagem do erro | Equipa KAMBÁ (redigido por agente) |
| 1.6 | Dezembro 2026 | **KAM-465: a DLQ passa a dar alerta.** O §5 ganha a idade e a hora da leitura, e a linha 1 do §9 deixa de dizer que a regra não existe. | Equipa KAMBÁ (redigido por agente) |
| 1.7 | Dezembro 2026 | **KAM-462: uma espera pela base tem fim.** O §3 ganha os limites de tempo das ligações do `outbound` e do `painel`, o que acontece quando se esgotam, e porque o HND fica de fora | Equipa KAMBÁ (redigido por agente) |
| 1.8 | Dezembro 2026 | **KAM-485: uma subscrição nova não traz o passado.** O §6 ganha a coluna `desde` e o que acontece a um tipo que o consumidor ainda não conhece | Equipa KAMBÁ (redigido por agente) |
| 1.9 | Dezembro 2026 | **KAM-494: poucas ligações por consumidor.** O §3 deixa de dizer uma ligação por fila, e a linha 9 do §9 passa a dizer o número | Equipa KAMBÁ (redigido por agente) |
| 1.10 | Dezembro 2026 | **KAM-494: medido em `staging`.** A linha 9 do §9 passa a dizer o máximo visto | Equipa KAMBÁ (redigido por agente) |
| 1.11 | Dezembro 2026 | **KAM-484: um `payment.*` já não se descarta pela `db/dlq.py`.** O §5 diz por onde, e com que credencial | Equipa KAMBÁ (redigido por agente) |
| 1.12 | Dezembro 2026 | **KAM-521: o limite da base passa a 450.** A linha 9 do §9 diz o número novo: durante uma instalação há dois `onboarding-web` | Equipa KAMBÁ (redigido por agente) |
