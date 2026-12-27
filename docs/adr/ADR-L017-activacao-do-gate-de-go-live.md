# ADR-L017 — O *gate* de go-live ganha consumidor em runtime no semeador da activação (opção A)

| Campo | Valor |
|---|---|
| Estado | Aceite |
| Data | 2026-12-17 |
| Ticket | KAM-371 — Activação do *gate* de go-live: dar a `exigir_go_live` um consumidor em runtime na transição do tenant para `ativo` |
| Âmbito | Local (ver [`README.md`](README.md)): o consumidor em [`../../libs/py-core/src/kamba_core/destinos/dbapi.py`](../../libs/py-core/src/kamba_core/destinos/dbapi.py) (`avisos_de_go_live`) e as suas chamadas em [`../../db/loja_staging.py`](../../db/loja_staging.py) e [`../../db/semente_dev.py`](../../db/semente_dev.py). Não altera o *gate* (`golive.py`), não acrescenta contexto exigido ao *ruleset* de `main` e não entra no `needs` de nenhum agregador |
| Decisores | **O fundador, a 2026-12-17** (opção A ratificada): dar a `exigir_go_live` um consumidor em runtime, chamando-o na transição do tenant para `ativo` — o chamador de `platform.advance_case` |
| ADRs canónicos aplicáveis | ADR-008 (transferências e go-live) |
| Documentos aplicáveis | [`../../libs/py-core/src/kamba_core/destinos/golive.py`](../../libs/py-core/src/kamba_core/destinos/golive.py) (`exigir_go_live`, `destinos_do_tenant`, o credor **KAM-110** nomeado no cabeçalho), [`../../libs/py-core/src/kamba_core/destinos/dbapi.py`](../../libs/py-core/src/kamba_core/destinos/dbapi.py), [`../../db/Dockerfile`](../../db/Dockerfile), KAM-069, KAM-366 (a fixture sintética), KAM-370 (a medição viva G3), [`ADR-L013-ambiente-de-validacao.md`](ADR-L013-ambiente-de-validacao.md) |
| Substitui | — |

## Contexto

O *gate* de go-live (`exigir_go_live`, KAM-069, critério 8) foi **entregue com o
chamador nomeado e não ligado**: o cabeçalho de `golive.py` di-lo por extenso
(«a barreira existe, está provada e **não tem chamador**; credor: KAM-110»).
Ninguém escreve a transição `onboarding` → `ativo` a partir do Python a não ser
os semeadores — o `advance_case(..., 'activar', ...)` de `db/loja_staging.py`
(`staging`) e de `db/semente_dev.py` (`dev`) —, e nenhum deles consultava o
*gate*. A activação de produção é TypeScript (`packages/core-ts/src/activacao/`)
e não chama o *gate* Python.

O KAM-366 criou a fixture sintética (`KAMBA_GOLIVE_SINTETICO`,
`ConfiguracaoSintetica`) para o *gate* correr fora de `prod`, mas **montou-a no
serviço `agr`** (`docker-compose.staging.yml`, `agr.yaml`) — e o `agr` não
conduz a activação. Resultado medido (INDÍCIO do KAM-366, CONFIRMADO em código):
o *gate* ficou **dormente** — só `test_destinos.py` o exercitava. A medição viva
em `staging` (G3, KAM-370) depende de o *gate* correr vivo na activação.

A decisão aberta #1 do KAM-366 — «o *gate* alimentado pela fixture **substitui**
o `advance_case`, ou os dois **coexistem**?» — ficou para o fundador.

## Decisão

**Opção A, ratificada pelo fundador a 2026-12-17: os dois coexistem.** Mantém-se
o `advance_case` a semear o caso, e acrescenta-se um consumidor em runtime que
chama `exigir_go_live` **na transição para `ativo`**, antes de o `advance_case`
a fazer. O consumidor (`avisos_de_go_live`, em `destinos/dbapi.py`) lê os três
sinais do **estado do tenant**, e não da fixture:

- os destinos activos por `destinos_do_tenant` (`platform.tenant_destinations`);
- o DPA aceite por um aceite do documento `dpa` em `contract_acceptance` (`0040`),
  a mesma leitura que o `db/piloto_export.py` já faz;
- a referência do mapa de tratamentos pelo `mapa_ref` que o chamador souber —
  e **hoje não há** (o documento não existe, KAM-090), pelo que fica `None`.

Em `prod` o consumidor levanta `GoLiveNegado` antes de o caso avançar; fora de
`prod` devolve os avisos, que o semeador escreve no `stderr` e o caso avança na
mesma. É a forma que o próprio `golive.py` desenhou («quando quem chama [o mapa]
a souber»): a ausência do mapa é uma recusa em `prod` por desenho, e um aviso
fora dele.

Para o *gate* (em `kamba_core`) correr no semeador, a imagem `db/Dockerfile`
passa a trazer o pacote por **`PYTHONPATH`** (como o `services/agr/Dockerfile`),
**sem dependências novas** — `kamba_core.destinos` é só biblioteca-padrão.

### Adenda de 2026-12-27 (KAM-442): a activação automática

A activação automática das lojas é TypeScript e passa a consultar o mesmo *gate* antes do `activar`
(`packages/core-ts/src/activacao/golive.ts`). **A decisão não muda**: as três condições, a recusa em `prod` e o aviso fora
dele são os de cima. A regra passa a existir em duas linguagens, e os casos são um só ficheiro, `policy/golive.casos.json`,
que as duas baterias correm; as consultas comparam-se letra a letra. Chamar o Python a partir do lote pedia uma rota nova
entre serviços para uma função pura. Desde o KAM-513 a referência vem de `docs/seguranca/mapa_aprovacao.yaml`, pela imagem, e tem de ser a da versão viva; enquanto ninguém aprovar, continua nula.

## Alternativas consideradas e mortas

- **B — modelar o go-live como mais um `onboarding_gate` na base.** O
  `platform.onboarding_gate` (revisão `0058`) já guarda os seis *gates* de
  activação, e um sétimo (`go_live`) deixaria a verificação na mesma transacção
  que o `advance_case` consulta (`onboarding_gates_em_falta`). **Morta:** duplica
  a lógica que `avaliar_go_live` já é — a conjunção das três condições, as
  mensagens que nomeiam a falta — numa segunda superfície (SQL) que divergiria da
  primeira em silêncio, e move para a base a decisão que o ADR-008 pôs no código.
  O `onboarding_gate` prova *gates* booleanos com evidência; o go-live devolve
  **quais** faltas, e isso não cabe num booleano.
- **C — um serviço de activação dedicado.** Um processo que escutasse
  `tenant.activated` ou conduzisse ele próprio a transição, com o *gate* lá
  dentro. **Morta:** não há hoje quem escreva a transição em runtime a não ser os
  semeadores (o cabeçalho de `golive.py` mede-o), pelo que o serviço nasceria sem
  tenant real para activar e seria infra-estrutura para uma transição que ainda
  não acontece — exactamente o que a opção A evita ao ligar-se ao chamador que
  **existe**. Quando o KAM-110 escrever a activação de produção, o mesmo
  `exigir_go_live` liga-se lá pela mesma porta.

## Consequências

- A imagem `db/Dockerfile` passa a carregar `kamba_core` (só biblioteca-padrão,
  por `PYTHONPATH`); nenhuma dependência de `pip` entra.
- A fixture do KAM-366 (no `agr`) **não** é a fonte deste consumidor: fica como
  artefacto testado (`TestFixtureSinteticaDeStaging`) e opção futura, não caminho
  de runtime. Uma superfície só, e não duas a decidir o mesmo.
- Em `staging`/`dev` a activação do tenant fictício emite **um aviso** (o mapa de
  tratamentos, que não existe); os destinos estão vazios (não é falta de destino)
  e o DPA está aceite. É o comportamento esperado da G3 — o *gate* corre vivo.
- **Pré-requisito do KAM-370** (medição viva G3): a aresta `Bloqueia` liga-se no
  `specs/INDICE.md`.
- **Reverte-se** retirando a chamada dos dois semeadores e o `COPY`/`PYTHONPATH`
  do `db/Dockerfile`; o *gate* volta a ficar dormente.

## Aprovação

| Papel | Nome | Data |
|---|---|---|
| Fundador | — (decisão de 2026-12-17, opção A ratificada) | 2026-12-17 |

## Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Dezembro 2026 | Primeira versão, no PR do KAM-371: o *gate* de go-live ganha consumidor em runtime no semeador da activação, pela opção A do fundador de 2026-12-17; alternativas B (`onboarding_gate` na base) e C (serviço dedicado) mortas | Equipa KAMBÁ |
| 1.1 | Dezembro 2026 | **KAM-442:** adenda da activação automática, que passa a consultar o mesmo *gate* em TypeScript, com os casos partilhados pelas duas linguagens. A decisão não muda | Equipa KAMBÁ (redigido por agente) |
| 1.2 | Dezembro 2026 | **KAM-513:** de onde vem a referência do mapa na activação automática. A decisão não muda | Equipa KAMBÁ (redigido por agente) |
