# Contratos de evento — schemas versionados, compatibilidade e gate 7

| Campo | Valor |
|---|---|
| Documento | `docs/contratos.md` |
| Ticket | KAM-007 — Catálogo de eventos: schemas versionados e teste de compatibilidade |
| Estado | 46 tipos em `contratos/eventos/`, com `v1` e `v2` cada (92 contratos; o `screening.violation_detected` é do KAM-191, o `billing.cycle_paid` do KAM-059, os dois `quote.*` do KAM-123, o `agent.replied` do KAM-224 e o `content.approved` do KAM-122); gate 7 **activo** (`make ci-7`); tipos TS e modelos Python gerados; emendas 1.11, 1.83 e 1.96 do dicionário. As caixas marcadas e as vazias estão nomeadas na secção de verificação do bloco |
| Âmbito | O **contrato** de um evento: o que um produtor pode emitir e o que um consumidor pode esperar, e o que impede isso de mudar sem versão. Não o laço de publicação (`docs/eventos.md`) nem o de consumo (`docs/consumo.md`) |
| Fontes | `docs/tecnica/06` §4, §5, §6.6, §7.1, §7.3; `docs/tecnica/01` §6.3, §7.2; `specs/02` §3.5 (emenda 1.11); ADR-009, ADR-010, ADR-013 |

| Aprovação | Nome | Data |
|---|---|---|
| Arquitecto de Plataforma | | |
| Responsável de Segurança | | |

---

## 1. A tese, numa frase

O envelope é fixo e o que varia é o `payload` de cada `tipo`/`versao`; um
contrato em git diz qual é esse payload, e o CI impede que ele mude de forma
que parta quem já o lê.

O que isto substitui está escrito no §6.6 do documento técnico, e vale
repetir porque é uma correcção e não uma preferência: o documento exploratório
11 dizia que os consumidores «ignoram versões desconhecidas». Isso **perde
dados em silêncio** no dia em que o produtor é actualizado primeiro — que é o
dia normal, porque o produtor é quem tem a funcionalidade nova. A regra passou
a ser o contrário: uma versão sem conversor **bloqueia com alerta**.

## 2. Onde vivem, e porquê ali

```
contratos/eventos/<tipo>/v<N>.schema.json    o contrato
contratos/eventos/<tipo>/exemplo.json        um evento mínimo que o satisfaz
```

**O caminho foi uma decisão, e as fontes discordavam.** O bloco do KAM-007 diz
`packages/contracts/eventos/`; o `docs/tecnica/06` §4, o `ci/canon-lint.yaml`,
os blocos do KAM-055 e do KAM-092, o `docs/eventos.md`, o KAM-111 e dois
comentários de migração dizem `contratos/eventos/`. Pela ordem de fontes da
skill o bloco do ticket está acima do documento técnico — mas **dois outros
blocos de ticket, que estão no mesmo nível, dizem o contrário**, e é esse o
desempate: dois contra um dentro do mesmo nível, mais a configuração viva do
gate 3b, que já esperava este caminho sem precisar de alteração.

O segundo argumento é técnico: `contratos/` à cabeça é igualmente alcançável
de TypeScript e de Python, e a descrição do próprio `packages/contracts` diz
«fonte única para TypeScript e Python». Uma pasta dentro de um pacote Node não
é neutra.

Corrigiu-se o bloco do ticket. É um sítio contra oito.

## 3. O que um contrato declara

O **evento inteiro**, e não só o payload: os catorze campos de topo do
envelope, com `tipo` e `versao` fixos por `const`, e um payload fechado por
`additionalProperties: false` nos dois níveis.

Catorze, e não nove: a linha «Envelope» do dicionário listava nove nomes e o
`platform.evt_emitir` constrói catorze, com o `seq` dentro do `agregado`. A
emenda 1.9 deixou a dúvida escrita («9 ou 14, de quem aprova emendas») e a 1.11
fecha-a pelo lado do código, porque não havia escolha: um contrato com
`additionalProperties: false` e nove campos recusava **todos** os envelopes
reais.

### Os payloads são mínimos, e isso é desenho

A regra do §6.6 — campo novo opcional não custa versão, remover ou mudar custa
— faz do mínimo defensável a escolha barata e do excesso a escolha cara.
Projecta-se o que se consegue justificar hoje e cresce-se sem quebrar nada.

Onde o DDL do `docs/tecnica/03` ou do `02` dá o nome, é esse. Onde nenhum
documento especifica nada — o caso de `query.*`, cujo `assistant_queries` não
tem DDL em lado nenhum — fica o que o envelope não traz e mais nada. Cada
payload é *proposta*: o §5 dá produtor, consumidores, agregado, PII e fase, e
**não dá os campos de nenhum**.

### Dinheiro, e a decisão que já estava tomada

`*_minor` inteiro mais `currency`. O bloco do KAM-007 manda escolher entre isso
e `valor_kz` e diz que o §4 «mostra `valor_kz`» — **não mostra**: o §4 usa
`valor_minor` + `currency` nos dois sítios, e a emenda 1.1 do documento regista
a decisão como já feita pelo KAM-111. O dicionário §2 confirma e lista
`valor_kz` como a variante substituída. Não havia nada a decidir; havia a
registar que estava decidido.

### O `screening.violation_detected`, e porque nasce com duas versões

O tipo do KAM-191 (emenda 1.84 do dicionário) é a violação que a
re-análise do screening (KAM-088) encontra quando um produto publicado passa a
`bloqueada` numa versão nova da política. Agregado `product` com o `sku` como
`id`, classe P0, e um payload de quatro campos — `sku`, `regras`,
`versao_politica` e `sha256` —, sem texto do produto e sem `tenant_id`, que vai
no envelope (nenhum dos outros quarenta leva `tenant_id` no payload).

**O resumo vai em base32 (RFC 4648, minúsculas, sem `=`), e não em hexadecimal.**
O `evt_emitir` recusa todo o payload que case a guarda de telefone
(`\+?244 ?9[0-9]{8}`), e 64 hexadecimais casam-na num conteúdo em cada ~50 mil.
A revisão adversarial encontrou um: a recusa desfazia a decisão, a execução
seguinte da re-análise voltava ao mesmo produto pela mesma ordem, e parava nele
para sempre — e um tenant podia fabricar o conteúdo de propósito. O alfabeto do
base32 não tem `9` nem `+`, pelo que nenhum resumo casa a guarda, por
construção. O resumo chama-se `sha256` e não `conteudo_sha256`, que é o nome
da coluna: o *lint* de PII do §4.2 compara por raiz e `conteudo` é uma delas.
O nome escolhido já é canónico, e uma excepção na lista aprovada seria um campo
que nada mais vigiava.

**Nasce com `v1` e `v2`, e não é zelo.** O *gate* 7 (`dominios`) exige que a última
versão de cada tipo cubra o domínio inteiro de `finalidades` (dez), e o
`lerEnvelope` fixa esse domínio **por número de versão** (oito na `v1`): uma
`v1` só, com as dez, prometia o que o leitor recusa; com as oito, avermelhava o
*gate*. O produtor (`packages/core-ts/src/screening/emissor.ts`) emite a `v1`,
como os eventos de catálogo do COM, porque a finalidade dele (`transacao`) está
nas duas e uma `v1` lê-se em qualquer subscrição sem conversor.

**Duas propriedades que o consumidor (KAM-097) tem de saber.** O agregado
`(product, sku)` é o mesmo do `catalog.product_changed` e do
`catalog.price_changed`, pelo que a sequência `agregado.seq` é partilhada: quem
só subscreve os de catálogo vê saltos no `seq`, e não há hoje consumidor que
exija `seq` contíguo. E a `screening_decision` é *append-only* sem unicidade,
pelo que duas execuções sobrepostas da re-análise podem decidir o mesmo
produto e emitir duas violações com `id` diferentes: a deduplicação por
`event_id` não as junta, e quem conta violações deduplica por
`(tenant_id, sku, versao_politica, sha256)`.

### O `billing.cycle_paid`, e porque não é um `payment.confirmed`

O tipo do KAM-059 (emenda 1.96 do dicionário) é o pagamento de um ciclo da
assinatura que a KAMBÁ cobra às PMEs. Os cinco eventos `payment.*` agregam por
`order` e exigem `order_id`, e a revisão `0035` fechou-os às cobranças de
encomenda — uma cobrança de ciclo não tem encomenda. Este agrega por
`billing_cycle`, classe P0, com um payload de sete campos: `billing_cycle_id`,
`subscription_id`, `charge_id`, `periodo_inicio` e `periodo_fim` (datas civis do
período `[início, fim)`), `valor_minor` e `currency`.

**É emitido pela base, e não por um processo.** O gatilho
`payment_charges_ciclo_pago` corre quando a projecção do *ledger* põe a cobrança
do ciclo em `paga`, e emite na mesma transacção do pagamento — um ciclo emite
**um**, seja o pagamento autenticado pelo facilitador ou confirmado por ops com
dupla aprovação. Nasce com `v1` e `v2` pela razão do `screening.violation_detected`
acima; a base emite a `v1`.

**Uma propriedade partilhada com os outros tipos de identificadores em
hexadecimal, e dita.** A guarda de telefone do `evt_emitir`
(`\+?244 ?9[0-9]{8}`) casa um UUID cujo último bloco seja `2449` seguido de oito
dígitos — uma vez em cerca de três milhões por UUID. Aqui há três, e como o
evento sai na transacção do pagamento, a recusa revertia o pagamento. Corrigido
na guarda pelo KAM-450 (revisão `0146`): um UUID com hífenes passa sempre.

### Os dois `quote.*`, e o que o `quote.sent` leva

Os tipos do KAM-123 são os do Orçamento expresso, que o dicionário §3.7 já
nomeava. Agregam por `quote`, com o `quote_id` da `platform.quote_requests`,
classe P0. O `quote.requested` leva `quote_id`, `contact_id`, `sku` e, quando o
cliente a disse, a `quantidade`; o `quote.sent` leva os mesmos três mais
`valor_minor`, `currency` (sempre `AOA`) e `validade_ate`. **O `valor_minor` é o
que o dono digitou**, e nenhum campo de nenhum dos dois é calculado a partir da
quantidade.

Os dois são emitidos pelo AGR (`kamba_agr/orcamento/repositorio.py`) na
transacção que escreve a linha: um pedido repetido em dez minutos devolve o
mesmo `quote_id` e **não** emite, e uma proposta só emite `quote.sent` quando o
Outbound a deu como enviada em mensagem livre — com a janela fechada sai o
*template* sem número, o estado fica `aguarda_janela`, e o evento sai quando o
valor sai. A exposição dos UUID à guarda de telefone é a do parágrafo de cima:
dois por evento, e a recusa reverte o pedido ou o envio.

### O `agent.replied`, e porque não leva o texto

É a resposta de um turno do AGR (KAM-224, decisão 2 do fundador de
2026-11-19). Agrega por `conversation`, com o `conversation_id`, para que as
respostas de uma conversa caiam na mesma partição; classe P0. O *payload* leva
`reply_id`, `thread_id`, `conversation_id`, `contact_id` e `canal`
(`whatsapp` ou `painel`). **O texto e os botões ficam na
`platform.agent_replies`**, e o consumidor lê-os pelo `reply_id`: o lint de
PII recusa um campo `texto`, e uma resposta a um cliente pode levar o nome
dele. É emitido pelo AGR (`kamba_agr/saida.py`) na transacção que escreve a
linha, e a linha é única por `(tenant_id, chave)`: um turno repetido não
insere e não emite.

### O `content.approved`, e porque não leva o conteúdo

É a aprovação de um item do módulo social pelo dono (KAM-122), que o
dicionário §3.7 já nomeava. Agrega por `content_item`, com o
`content_item_id` da `platform.content_items`; classe P0. O *payload* leva
só o `content_item_id` e a `versao` do item que o dono aprovou. **A legenda
e a arte ficam na tabela e no STO**: a legenda é texto do dono, e um
consumidor que precise dela lê-a pelo `content_item_id`. A `versao` é a do
item, e não a do envelope: uma edição depois da aprovação muda-a e devolve
o item a `pendente_aprovacao`, e a aprovação seguinte emite outro evento
com a versão nova.

É emitido pelo AGR (`kamba_agr/tls/social.py`) na transacção que passa o
item a `aprovado`, depois do botão `confirm:{action_id}` da acção
`aprovar_conteudo`: aprovar duas vezes o mesmo `hash` dá **um** evento.
**Não tem consumidor**: os publicadores de redes que o leriam são
Diferidos (D13), e a entrega ao dono não precisa dele.

## 4. O que impede um contrato de partir

Quatro verificações, em `tools/contract_diff/`, que correm como `make ci-7`.

### 4.1 Compatibilidade

Compara cada contrato com o do ramo principal e classifica cada diferença:

| Diferença | Classe |
|---|---|
| Campo novo **opcional** | aditivo |
| Campo removido, renomeado, com outro tipo | quebrante |
| Campo que passa a obrigatório, ou deixa de o ser | quebrante |
| Valor acrescentado ou removido de um `enum` | quebrante |
| `additionalProperties` aberto ou fechado | quebrante |
| **Qualquer outra coisa** | quebrante |

A última linha é a que importa. **Falha fechada:** uma diferença que o
classificador não saiba ler conta como quebrante. A alternativa — «não sei,
deixa passar» — aprova exactamente as mudanças que ninguém previu, que são as
que precisam de olhos. Um falso quebrante custa uma versão a mais; um falso
aditivo custa consumidores partidos em produção.

E uma que parece contra-intuitiva: **acrescentar um valor a um `enum` é
quebrante**. Um consumidor que trate os valores de forma exaustiva — um
`switch` sem ramo por omissão, uma tabela de conversão — deixa de saber o que
fazer com o valor novo. O §6.6 chama-lhe «mudança de significado»; alargar o
domínio é uma promessa nova, e promessas novas levam versão nova.

Quem quer quebrar escreve `v<N+1>` e deixa o `v<N>` como estava. O `v<N>`
retira-se ≥ 90 dias depois de o último consumidor migrar.

**Falha fechada, agora de verdade.** Esta secção prometia, desde o primeiro
dia, que «uma diferença que o classificador não saiba ler é classificada
quebrante», e isso valia só para as **palavras-chave**: uma forma que ele não
soubesse percorrer — um `items` em tuplo, um `enum` de objectos, um subschema
booleano — levantava `TypeError` e abortava o *gate* inteiro (achado m1).
Nenhuma existe nos contratos de hoje; a que aparecesse no ramo
base matava o *gate* para toda a gente, e um *gate* que morre não bloqueia
nada. O `comparar_fechado` é hoje a porta por onde o *gate* chama o
classificador.

Duas correcções menores da mesma revisão: um `required` novo sobre um campo
que `properties` não declara era o único silêncio do classificador — devolvia
lista vazia, nem quebrante nem aditivo (m2) —, e `default`, `examples`,
`deprecated`, `readOnly` e `writeOnly` custavam uma versão nova, sendo
anotação tão pura como a `description` que já estava isenta (m3).

### 4.2 PII

Nenhum nome de campo contém um dos sete do §7.3 — telefone, nome, morada,
texto, email, msisdn, bsuid — e nenhum ficheiro casa um padrão de telefone.

**A «lista aprovada» do §7.3 não existia.** O documento fala dela e nunca a
enumera; nasce em `ci/contratos-allow.yaml`, e nasce **vazia**: nenhum dos 38
contratos precisa de excepção, e uma lista com entradas «por precaução» é uma
lista que ninguém revê.

**Três padrões de telefone, e usa-se o do código.** O §7.3 escreve
`\+?244\d{9}`; o `evt_emitir` e o `pii.ts` implementam `\+?244 ?9[0-9]{8}` e
`"\+[0-9]{9,15}"`. Usam-se os do código, por paridade: um exemplo que este
lint aprovasse e a base recusasse seria um contrato que não se pode emitir. A
divergência fica por fechar — ver §6.

A regra tem **três** implementações independentes: aqui, na bateria do
`packages/contracts` e na do `libs/py-core`. Não é desperdício: o dia em que
uma se desligar, as outras continuam a gritar. E há uma quarta barreira que
não é um lint — nenhum dos sete nomes é canónico no dicionário, pelo que um
contrato que os usasse falharia **também** no gate 3b.

**A regra é a do §7.1, e não a lista de sete do §7.3.** A primeira versão deste
*lint* comparava os sete nomes por segmento exacto, e com isso quase não
apanhava nada: passavam o plural de cada um — `nomes`, `telefones`, `emails`,
`moradas` — e passava o inglês todo, que é como metade dos campos de software
se chamam: `phone`, `mail`, `address`, `full_name`, `msg`, `wa_id`. A revisão
adversarial demonstrou-o com vinte e cinco nomes (achado C1), e a demonstração
está hoje no `TestOBuracoDoSegmentoExacto`.

A comparação passou a ser por **raiz**, com o plural, e a lista inclui o
vocabulário inglês e as abreviaturas. Não se usa `startswith`, que apanhava
`nomeacao`. O §7.3 nomeia sete porque está a dar o exemplo da regra; a regra é
a do §7.1, «sem PII crua em eventos», e cumprir a letra dos sete deixava-a
aberta de par em par.

E o *lint* deixou de se calar perante metade do JSON Schema: percorria cinco
palavras-chave e ignorava `$defs`, `oneOf`, `patternProperties` e
`additionalProperties`-como-schema (achado m4). Hoje desce por qualquer
subdocumento, e os nomes continuam a sair só dos sítios onde um nome de campo
vive.

**A lista aprovada deixou de estar vazia no mesmo dia**, e é esse o sinal de
que serve para alguma coisa: o primeiro nome que o *lint* apanhou foi
`phone_number_id`, que é o identificador do número de WhatsApp do *tenant* e
não o telefone de ninguém. A entrada está em `ci/contratos-allow.yaml`, com a
razão por extenso.

### 4.3 Exemplos

Um exemplo por contrato, validado contra o próprio contrato com o
`jsonschema` 4.26.0 que já estava fixado com hashes.

É a verificação mais barata e a que apanha o erro mais comum: um schema que
ninguém conseguiu satisfazer. Um `required` esquecido, um `const` com o tipo
errado, um `enum` sem o valor que o produtor vai usar — nada disso aparece a
ler o schema, e tudo aparece a tentar escrever um exemplo.

### 4.4 `versao_max` das subscrições

Cada subscrição declara a versão que o seu consumidor sabe ler, e essa versão
tem de existir em contrato.

**Hoje passa sobre zero, e di-lo.** Não há nenhuma subscrição no repositório —
`registry/` tem o `plans.yaml` do KAM-009, que é a forma dos **planos** e não
tem `subscriptions`, e os ficheiros das verticais nascem com o KAM-038. A
alternativa era passar vacuamente, que é a forma de uma caixa parecer cumprida
sem nada a sustentar, ou inventar a fonte, que é de outro ticket. Faz-se a
terceira: lê `registry/*.yaml` se existirem, imprime **sempre** quantas leu, e
o canário prova com uma subscrição em memória que a verificação morde.

### 4.5 O canário

Oito negativas e quatro positivas que correm em cada execução. Sem ele, um
`return []` em qualquer das quatro verificações passava o CI inteiro a verde.

## 5. Tipos gerados, e o que a validação não faz

`python -m contract_diff gerar` escreve dois ficheiros a partir dos contratos:

```
packages/contracts/src/eventos.gerado.ts          interfaces + catálogo
libs/py-core/src/kamba_core/eventos/contratos.py  TypedDict + catálogo
```

O gate falha se estiverem desactualizados.

**O gerador é nosso**, e tem precedente: o `tools/kamba_yaml.py` recusou o
PyYAML pela mesma razão. O subconjunto de JSON Schema que os contratos usam não
é «o que algum dia venha a aparecer» — é o que este mesmo pacote escreve e o
`canon_lint` verifica, nove palavras-chave. Um gerador de uso geral traria
`oneOf`, `$ref` externos e mais trinta coisas que os contratos não podem ter, e
com elas o SBOM, a licença e a actualização a cada CVE. O custo fica fechado
pelo lado ruidoso: o gerador **recusa** a palavra-chave que não sabe traduzir.

O `validarPayload` de `@kamba/core-ts` corre antes de `evt_emitir` e verifica a
forma que o contrato fecha: tipo conhecido, versão certa, nenhum campo a mais,
nenhum obrigatório em falta.

**Não verifica tipos nem formatos.** Isso é JSON Schema completo em execução, e
é uma dependência que não há. Essa metade é do compilador, pelo tipo gerado: um
`valor_minor: "24500000"` não compila. As duas juntas são a validação; cada uma
sozinha tem um buraco, e os buracos não se sobrepõem. Há um teste que exercita
o limite, para que ele seja uma decisão registada e não uma surpresa de quem
leu o nome da função.

## 6. O que fica por decidir

| # | Decisão | Estado |
|---|---|---|
| 1 | **Três padrões de telefone em três sítios.** O §7.3 escreve `\+?244\d{9}`; o `evt_emitir` e o `pii.ts` implementam `\+?244 ?9[0-9]{8}` e `"\+[0-9]{9,15}"`. São semanticamente diferentes, e o do código tem falsos positivos documentados (`docs/eventos.md` §11, ressalva 11) que fizeram uma transacção de negócio falhar numa medição de carga | Devolvida. Este ticket usa o do código, por paridade com a base; apertar o padrão muda o §6.1 e é alteração ao documento técnico |
| 2 | **Os payloads são *proposta*.** Nenhum documento especifica os campos da maioria dos tipos (o `screening.violation_detected` tem-nos no critério 1 do KAM-191); derivaram-se do DDL e dos epics | Calibra-se com o primeiro produtor de cada tipo (KAM-038, KAM-041 e seguintes). O §6.6 torna isto barato: um campo que falte acrescenta-se sem versão nova |
| 3 | **`tenant.activated` como gatilho do provisioning.** O dicionário diz `tenant.approved` e nomeia os documentos a corrigir; o `docs/00-KAMBA-documento-mestre.md` continua a usar o outro e **não está** na lista | Resíduo documental, registado. O documento mestre é artefacto compilado e não é fonte |
| 4 | **Os tipos de Fase C e D não têm contrato** — `review.removed`, `placement.impression`, `placement.conversion_proven`, `score.computed`, e os `delivery.*` do `docs/tecnica/07` | Por desenho: o critério 1 pede Fase P. Nascem com os tickets que os emitem |
| 5 | **A parte dos webhooks do gate 7** (contratos da Meta) continua por fazer | É o KAM-024; o alvo `ci-7` diz onde se acrescenta |
| 6 | **Quem aprovou uma confirmação manual não vai no evento.** O §5 chama ao `payment.manual_confirmed` «confirmação humana auditada, limite de valor», e o payload não diz quem aprovou nem que limite se aplicou. A revisão adversarial (achado M7) argumenta que devia ir, porque uma referência pseudónima é o que o §7.1 autoriza; a leitura contrária é a do §7.1 também, que classifica uma referência a pessoa como **P1**, e o §5 fixa este evento em P0 — pôr lá o aprovador obriga a reclassificar o evento contra a sua fonte | Devolvida. O que se fez foi o que não tem ambiguidade: os dois eventos deixaram de admitir o mesmo `authn_method`, e passam a ser distinguíveis por mais do que o nome. A auditoria vive no registo de cobranças, com ACL, que é o que o §7.1 manda («vai-se buscar por referência») |
| 7 | **O `docs/tecnica/03` tem um segundo catálogo de eventos**, com `charge_id` e `paga_via` no payload de `payment.confirmed` e nomes que o §5 não conhece | Resíduo documental na parte dos nomes (`docs/dividas-documentais.md`, linha 37). A parte que é desenho — se o `payment.confirmed` deve levar `charge_id` para o COM reconciliar sem ir à base — calibra-se com o KAM-041, que é quem o emite |

## 7. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Outubro 2026 | Emissão (KAM-007): 38 contratos v1, o classificador de diferenças com falha fechada, o *lint* de PII com a lista aprovada que o §7.3 nomeava e nunca enumerou, os exemplos validados, a `versao_max` das subscrições, os tipos gerados e o gate 7 activo. Fecha as decisões abertas 1 e 6 de `docs/eventos.md` e a dúvida «9 ou 14» da emenda 1.9. | Equipa KAMBÁ |
| 1.1 | Outubro 2026 | **O que a revisão adversarial mudou (KAM-007).** O *lint* de PII deixou de comparar sete nomes por segmento exacto — passava o plural de cada um e o inglês todo — e a lista aprovada ganhou a sua primeira entrada no mesmo dia (C1, m4); os trinta e oito contratos deixaram de admitir `classe_pii` P2, que o §7.1 proíbe (M1); o `agregado.tipo` passou a `const` e apanhou **vinte e sete exemplos** com o agregado da primeira pasta copiado (M2); `payment.confirmed` e `payment.manual_confirmed` deixaram de admitir o mesmo método de autenticação (M7); o classificador passou a falhar fechado em vez de rebentar (m1, m2, m3); e o lado Python ganhou `NotRequired` e um `validar_payload` (M5). O catálogo passou a ser verificado contra o §5 e não contra uma contagem (M4). | Equipa KAMBÁ |
| 1.2 | Outubro 2026 | KAM-009: o §4.4 deixa de dizer que `registry/` só tem um `README.md` — tem o `plans.yaml`, que é a forma dos **planos** e não declara `subscriptions`. O `versao_max` continua a passar sobre zero subscrições, e continua a dizê-lo. | Equipa KAMBÁ |
| 1.3 | Novembro 2026 | KAM-191: entra o `screening.violation_detected`, com `v1` e `v2` — a razão das duas está no §3. O cabeçalho deixa de dizer «38 contratos v1», que desde o KAM-159 já não era verdade (eram 76, com a `v2`), e passa a 41 tipos e 82 contratos (com os dois do KAM-050); o §4.1 deixa de fixar o número em prosa, e o §6 deixa de contar os tipos sem campos especificados. | Equipa KAMBÁ |
| 1.4 | Novembro 2026 | KAM-059: entra o `billing.cycle_paid`, com `v1` e `v2`, emitido pela projecção do *ledger*; 42 tipos e 84 contratos. Fica escrita a exposição dos UUID à guarda de telefone do `evt_emitir`, comum aos tipos com identificadores em hexadecimal. | Equipa KAMBÁ |
| 1.5 | Novembro 2026 | KAM-123: entram o `quote.requested` e o `quote.sent`, com `v1` e `v2`, emitidos pelo AGR na transacção da `quote_requests`; 44 tipos e 88 contratos. O §3 diz o que cada *payload* leva e quando o `quote.sent` sai | Equipa KAMBÁ |
| 1.6 | Novembro 2026 | KAM-224: entra o `agent.replied`, com `v1` e `v2`, emitido pelo AGR na transacção da `agent_replies`; 45 tipos e 90 contratos. O §3 diz o que o *payload* leva e porque o texto fica na tabela | Equipa KAMBÁ |
| 1.7 | Novembro 2026 | KAM-122: entra o `content.approved`, com `v1` e `v2`, emitido pelo AGR na transacção que passa o item a `aprovado`; 46 tipos e 92 contratos. O §3 diz o que o *payload* leva, porque a legenda e a arte ficam fora e que não tem consumidor | Equipa KAMBÁ |
| 1.8 | Dezembro 2026 | KAM-450: a exposição dos UUID à guarda de telefone fica corrigida na guarda | Equipa KAMBÁ (redigido por agente) |
