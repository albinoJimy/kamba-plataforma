# ADR-L014 — Os *gates* reservados correm sem bloquear até ao ticket que os cria

| Campo | Valor |
|---|---|
| Estado | Aceite |
| Data | 2026-12-09 |
| Ticket | KAM-078 — CI/CD completo: deploy *rolling* e *smoke* ponta a ponta com número de teste |
| Âmbito | Local (ver [`README.md`](README.md)): o *job* `gates-reservados` de [`../../.github/workflows/ci.yaml`](../../.github/workflows/ci.yaml) e os *gates* que a matriz dele lista. Não acrescenta contexto exigido ao *ruleset* de `main`, não muda o `needs` do agregador e não muda o que o *lint* do *pipeline* reconhece: um `ADR-LNNN` com ficheiro em `docs/adr/` já era registo válido |
| Decisores | **O fundador, a 2026-12-09**, na pergunta do gate 5 do [`../runbooks/deploy-e-reversao.md`](../runbooks/deploy-e-reversao.md) §6.2 (opção A), trazida pela coordenação |
| ADRs canónicos aplicáveis | — |
| Documentos aplicáveis | [`../../specs/01_Engineering_Standards_e_Handoff.md`](../../specs/01_Engineering_Standards_e_Handoff.md) §4 (a regra transversal: nenhum *gate* marcado *skip* sem ADR ou aprovação registada); [`../ci.md`](../ci.md) §2; [`../../tools/release/pipeline.py`](../../tools/release/pipeline.py) (o *lint* do gate 18); [`../../specs/EPIC-08_Topologia_Operacao.md`](../../specs/EPIC-08_Topologia_Operacao.md) (bloco KAM-078) |
| Substitui | — |

## Contexto

O *lint* do *pipeline* do KAM-078 (`make ci-18`) dava **um achado** contra os
*workflows* reais:

```text
.github/workflows/ci.yaml:339: o gate 5 (job `gates-reservados`) tem
`continue-on-error: true` sem ADR, aprovacao nem waiver registado
```

O *job* não bloqueia desde o KAM-002, e o comentário por cima dele citava o
`ci/waivers.yaml` como válvula. Só que não havia *waiver* nenhum, e uma menção em
prosa não é registo. O runbook §6.2 deu duas saídas ao fundador: **A**, este ADR;
**B**, um *waiver* em `ci/waivers.yaml`, renovado de 30 em 30 dias com aprovação
nova.

## Decisão — opção A

Um *gate* **reservado** corre em cada PR com `continue-on-error: true`, fora do
`needs` do agregador e fora dos contextos exigidos do *ruleset*, **até o ticket
que o cria o ligar**. Um *gate* é reservado quando o §4 dos *Standards* o nomeia e
o que ele testa ainda não existe. Fica vermelho à vista em cada PR e não impede a
fusão.

**Vale só para os *gates* desta lista:**

| *Gate* | Ticket que a matriz nomeia | Nota |
|---|---|---|
| 5 — Integração | KAM-003, na matriz | O rótulo da matriz está velho: o bloco do KAM-003 (`specs/tickets/KAM-003.md`) não fala do gate 5, do `ci-5` nem de integração, e tem as caixas marcadas (**CONFIRMADO** por leitura). O [`../ci.md`](../ci.md) §2 está certo: «nenhum ticket o reclama». Quem o cria é decisão do fundador |

Pôr outro *gate* na matriz `gates-reservados` exige uma linha nova nesta tabela,
com o ticket que o cria. Essa linha é decisão do fundador, como esta. **O *lint*
não o confere:** o `pipeline.verificar` aceita qualquer `ADR-LNNN` que exista, seja
qual for o *gate*. Fazê-lo conferir seria mudar o critério de um *gate*, e isso é
decisão do fundador.

**Ligar um *gate* reservado** é o que o gate 7 fez com o KAM-007: sai da matriz,
ganha *job* próprio sem `continue-on-error` e entra no `needs` do agregador. Nesse
PR, a linha dele sai desta tabela.

**Porque não a B.** O *waiver* renova-se de 30 em 30 dias com aprovação nova, para
um estado que não muda enquanto o ticket não chega. A renovação passava a rotina,
e uma aprovação que se dá por rotina deixa de ser uma decisão.

## Consequências

- O comentário do `gates-reservados` passa a citar este ADR num comentário de
  linha inteira, que é a forma que o `pipeline.verificar` lê. Com ele,
  `make ci-18` sai com zero achados contra os *workflows* reais.
- **Não liga o gate 18 ao CI.** O *job* `gate-18-pipeline` do runbook §6.1
  acrescenta um contexto exigido ao *ruleset*, e isso continua a ser decisão do
  fundador. O credor é o KAM-328.
- **Fica em aberto, e não é deste ADR:** quem cria o gate 5. Nenhum ticket o
  reclama (o rótulo `KAM-003` da matriz está velho), e enquanto ninguém o reclamar
  a linha do gate 5 nesta tabela não tem fim. O credor é o fundador.
- **Reverte-se** por decisão do fundador: com um *waiver* (a opção B) ou ligando o
  *gate*.

## Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Dezembro 2026 | Primeira versão, no PR do KAM-078: a decisão do fundador de 2026-12-09 sobre o gate 5 (opção A do runbook §6.2) | Equipa KAMBÁ |
