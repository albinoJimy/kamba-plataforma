# ADR-L016 — As jornadas do cliente (G1) correm em aviso durante uma semana de medição

| Campo | Valor |
|---|---|
| Estado | Aceite |
| Data | 2026-12-14 |
| Ticket | KAM-346 — Jornadas do cliente pela pilha inteira e invariantes do que lhe chega |
| Âmbito | Local (ver [`README.md`](README.md)): o *job* `gate-g1-jornadas` de [`../../.github/workflows/ci.yaml`](../../.github/workflows/ci.yaml) e o alvo `make ci-g1`. Não acrescenta contexto exigido ao *ruleset* de `main`, não entra no `needs` do agregador `gates do KAM-002` e não entra no `make ci` |
| Decisores | **O fundador, a 2026-12-14** («Sim, tudo»), na estrutura anti-bloqueio trazida pela sessão de coordenação: o G1 entra «primeiro só como aviso, uma semana, a medir falsos alarmes» |
| ADRs canónicos aplicáveis | — |
| Documentos aplicáveis | [`../../specs/01_Engineering_Standards_e_Handoff.md`](../../specs/01_Engineering_Standards_e_Handoff.md) §4 (nenhum *gate* saltado sem ADR ou aprovação registada); [`../ci.md`](../ci.md) §2; [`../../tools/release/pipeline.py`](../../tools/release/pipeline.py) (o *lint* do gate 18); [`ADR-L012-pesquisa-no-piloto.md`](ADR-L012-pesquisa-no-piloto.md) e [`ADR-L014-gates-reservados-sem-bloquear.md`](ADR-L014-gates-reservados-sem-bloquear.md) (o mesmo padrão) |
| Substitui | — |

## Contexto

O KAM-346 traz cerca de dez jornadas que atravessam os serviços reais (GWY →
entrada → modos → AGR → HND → saída), sobre o Graph falso do `tools/meta-sim`, contra
PostgreSQL e fila descartáveis, e afirmam sobre o que sai para o cliente as
invariantes I1 e I3 (`db/tests_jornadas/invariantes.py`). Várias falham hoje por
defeitos do produto que esperam decisões do fundador; essas levam `@defeito("<nome>")`
e contam como falha esperada.

O que ainda não se sabe é quantas vezes a suite fica vermelha **sem** defeito: pilha
lenta no *runner*, prazo da I1 (60 s, *proposta*) curto de mais, ordem de chegada
entre a resposta e o «PARAR». Ligar um *gate* sem essa medida faria do primeiro
falso alarme um PR bloqueado.

## Decisão

O G1 corre em cada PR com `continue-on-error: true`, **fora** do `needs` do agregador,
fora dos contextos exigidos do *ruleset* e fora do `make ci`, como o gate 13
(ADR-L012). Fica vermelho à vista e não impede a fusão.

**Durante uma semana** a contar da fusão do KAM-346, cada vermelho do G1 regista-se
como **defeito** (uma jornada falhou por uma invariante, sem marca) ou **falso
alarme** (o arnês, o prazo ou o *runner*). A medição entrega-se ao fundador com a
proposta de o tornar bloqueante; **tornar o G1 bloqueante é decisão dele** e não
deste ADR.

## Consequências

- O comentário por cima do *job* cita este ADR numa linha inteira, que é a forma que
  o `pipeline.verificar` lê; o gate 18 continua sem achados.
- Uma jornada marcada que passa parte a suite (`unexpected success`): a correcção de
  um defeito tira a marca no mesmo PR.
- **Reverte-se** por decisão do fundador: ligando o G1 (*job* sem
  `continue-on-error`, no `needs` do agregador) ou retirando-o.

## Aprovação

| Papel | Nome | Data |
|---|---|---|
| Fundador | — (decisão de 2026-12-14, «Sim, tudo») | 2026-12-14 |

## Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Dezembro 2026 | Primeira versão, no PR do KAM-346: o G1 em aviso por uma semana de medição, pela decisão do fundador de 2026-12-14 | Equipa KAMBÁ |
