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

**Vale só para os *gates* desta lista, e a lista está vazia desde a versão 1.3.**
O último, o gate 5 — Integração, foi ligado pelo [`KAM-335`](../../specs/tickets/KAM-335.md)
por decisão do fundador de 2026-12-10 («Ligar, PR a seguir»): saiu da matriz,
ganhou o *job* `gate-5-integracao` e entrou no `needs` do agregador. O *job*
`gates-reservados` saiu do `ci.yaml` com ele, porque a matriz ficava vazia. A
história da linha está no «Controlo de versões».

Reservar outro *gate* (recriando a matriz `gates-reservados`) exige devolver a
esta secção uma tabela com a linha dele e o ticket que o cria. Essa linha é decisão do fundador, como esta. **O *lint*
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
  `make ci-18` sai com zero achados contra os *workflows* reais. Desde a versão
  1.3 o *job* já não existe, e com ele saiu o `continue-on-error` que o achado
  acusava.
- **Não liga o gate 18 ao CI.** O *job* `gate-18-pipeline` do runbook §6.1
  acrescenta um contexto exigido ao *ruleset*, e isso continua a ser decisão do
  fundador. O credor é o KAM-328.
- **Ficava em aberto, e não era deste ADR:** quem cria o gate 5. Nenhum ticket o
  reclamava (o rótulo `KAM-003` da matriz estava velho). **Desde a versão 1.1, o
  KAM-335**, aberto por decisão do fundador de 2026-12-09: a linha do gate 5 nesta
  tabela acaba no PR que o ligar.
- **Reverte-se** por decisão do fundador: com um *waiver* (a opção B) ou ligando o
  *gate*.

## Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Dezembro 2026 | Primeira versão, no PR do KAM-078: a decisão do fundador de 2026-12-09 sobre o gate 5 (opção A do runbook §6.2) | Equipa KAMBÁ |
| 1.1 | Dezembro 2026 | O gate 5 ganha dono: o **KAM-335**, aberto no PR do KAM-328 pela decisão do fundador de 2026-12-09 («Abrir ticket»). A linha da tabela e a matriz `gates-reservados` passam do rótulo velho `KAM-003` para o KAM-335, e a consequência que deixava a linha sem fim fecha. O critério do gate não muda: continua reservado, sem bloquear, até o KAM-335 o ligar | Equipa KAMBÁ |
| 1.2 | Dezembro 2026 | **KAM-335: o gate 5 passa a ter conteúdo.** O `make ci-5` deixa de ser o `GATE_RESERVADO`: levanta PostgreSQL, fila e SeaweedFS pelo `db/gate_bd.py` e pelo `infra/storage/contrato.py`, corre o ensaio negativo, a suite `tests_integracao` (cada serviço como processo) e a bateria de contrato do armazenamento — a lista fechada está no `docs/ci.md` §2. Pode, por isso, ficar verde, e um vermelho passa a dizer alguma coisa. **A linha do gate 5 fica nesta tabela**: o *job* continua na matriz `gates-reservados`, com `continue-on-error`, fora do `needs` do agregador e do *ruleset*, porque ligá-lo é decisão do fundador. Sai no PR que o ligar | Equipa KAMBÁ |
| 1.3 | Dezembro 2026 | **KAM-335: o gate 5 é ligado**, por decisão do fundador de 2026-12-10 («Ligar, PR a seguir»). Sai da matriz `gates-reservados` e ganha o *job* `gate-5-integracao`, sem `continue-on-error`, no `needs` do agregador `gates do KAM-002` (`esperados=12`), como o gate 7 com o KAM-007, e sem contexto exigido novo no *ruleset* («Só pelos needs», do fundador, na mesma data). A linha dele sai da tabela, que fica vazia, e o *job* `gates-reservados` sai do `ci.yaml`. A decisão de política mantém-se para um *gate* futuro | Equipa KAMBÁ |
