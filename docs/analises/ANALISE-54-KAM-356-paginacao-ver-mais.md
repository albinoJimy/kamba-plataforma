# ANÁLISE-54 — Revisão adversarial do KAM-356 (paginação «ver mais» do §6.3)

| Campo | Valor |
|---|---|
| Ticket | KAM-356 (EPIC-06) — paginação «ver mais» da pesquisa do Vendedor |
| Ramo | `feature/KAM-356-paginacao-ver-mais` |
| Revisão lançada sobre | a árvore de trabalho sobre `refs/remotes/publico/main` (base `85700e29`) |
| Método | Dois subagentes independentes, **sem** o raciocínio do executor: um de correcção Python (o diff do núcleo e do grafo), um da estação «jornada do cliente» (o diff do fluxo, com as invariantes I1–I4 e o diagrama por referência) |
| Achados | **2** — ambos `CONFIRMADO`. **1 aplicado** (achado 1), **1 documentado** como `shortcut` por estar fora do caminho do Piloto (achado 2). Mais **uma** regressão de ensaio que a revisão não visava e que ficou reparada (§3). A estação da jornada deu as quatro invariantes `RESPEITADA` |
| Data | 2026-12-16 |
| Por verificar | A latência da página de 5 no ambiente de referência (KAM-193, p95 ≤ 300 ms) — a G3, medida em `staging`/k3s, que o fundador exige **antes da fusão** |

---

## 1. Porque é que isto fica escrito

A estação da jornada do cliente existe porque três defeitos passaram todos os
gates e todas as revisões e só o fundador os apanhou no WhatsApp de `staging`
(KAM-347). Um achado vivo corrigido em silêncio deixa a próxima sessão a repetir
o erro; um achado morto por engano paga-se outra vez. Os dois achados desta
revisão são a mesma classe daqueles três: um **beco sem saída** no fluxo do
cliente que nenhum ensaio via, porque o duplo do catálogo dá sempre ofertas
acima do limiar.

## 2. Os dois achados

### Achado 1 (CONFIRMADO, aplicado) — o limiar aplicado **depois** da paginação dava um «ver mais» para uma página vazia

**O defeito.** A consulta (`pesquisa.procurar`, em modo de página) traz
`limite+1` linhas cruas e decide `ha_mais`/`proximo_cursor` pela **contagem
crua**. Mas quem decide o que o cliente vê é o grafo (`retrieve`), que só mostra
as ofertas com `score ≥ deps.limiar_idx` (= `LIMIAR_DO_RRF`, 0,3 normalizado); o
executor (`tls/idx.py`) devolvia **todas** as linhas sem filtrar. Como a ordem é
`o_score DESC`, as aceites são um prefixo: uma pesquisa com 7 candidatos e só 3
acima do limiar mostrava 3 ofertas **e** o botão «ver mais» (porque havia uma 6.ª
linha crua); o toque trazia a página seguinte, toda abaixo do limiar, `ofertas=()`
e o `unknown_reply` respondia «não encontrei». O botão era um beco. E o `total`
contra o tecto de 15 contava linhas que nunca se mostraram.

**Cenário concreto.** Query com 8 artigos que casam o texto, 5 acima de 0,3 e 3
abaixo: página 1 mostra 5 + botão; o toque leva à página 2, com os 3 abaixo do
limiar → `ofertas=()` → «não encontrei nada no catálogo».

**Verificação.** `CONFIRMADO` por leitura do `tls/idx.py:executar` (devolvia
`procura.linhas` todas, com `score` normalizado, sem filtro por `LIMIAR_DO_RRF`) e
do `retrieve` (o filtro `acima` vive no grafo). A observação 1 da estação da
jornada chegou ao mesmo sítio, mas supôs que «o IDX real já vem pré-filtrado» —
**não vinha**; foi o revisor de correcção que o fixou contra o código.

**A correcção.** O limiar passa a aplicar-se **no executor**, antes de decidir a
página: `procurar` devolve a linha-sonda (`limite+1`) **sem aparar**, e o
executor (que conhece o pontuador e o modo) apara pelo `LIMIAR_DO_RRF`, mostra
até cinco das aceites, e decide `ha_mais` e `proximo_cursor` **sobre as ofertas
mostradas**. Como a ordem é por score desc, se houver uma `limite+1`-ésima aceite
há página seguinte; o cursor sai sempre da última **mostrada**, e o `total` conta
só o que se vê. Provado em `services/agr/tests/test_idx.py`
(`TestPaginacaoDoExecutor`): página cheia acima do limiar tem seguinte; a cauda
abaixo do limiar fecha a página sem botão; fora da paginação nada se filtra.

### Achado 2 (CONFIRMADO, documentado) — o cursor mistura escalas de `o_score` se o modo muda entre páginas

**O defeito.** O cursor guarda o `o_score` **cru** e o keyset compara-o directo.
O modo (lexical/híbrido) pode degradar de híbrido para lexical quando o prazo do
vector se esgota, e o `o_score` está em escalas diferentes por modo: um cursor de
uma página híbrida comparado numa página lexical salta ou repete ofertas, sem
rasto.

**Porque fica documentado e não corrigido.** O caminho está **fora do Piloto**:
a `LigacaoVectorial` só vai a híbrido com um modelo escolhido no índice, e o
Piloto corre **só lexical** (KAM-199, `ADR-L012`). Com um só modo, a escala é
estável e o achado não dispara. Fixar o modo no cursor e dar `PESQUISA_EXPIRADA`
numa mudança de modo é trabalho do dia em que o híbrido ligar — que é o KAM-063.
Fica um `shortcut:` no `tls/idx.py`, com o limite escrito e o ticket onde se
revê, pela convenção da casa.

## 3. A regressão que a revisão não visava

A primeira entrega do KAM-356 pôs `if pedido.paginacao:` no `tls/idx.py:executar`
mas não deu o campo `paginacao` ao `_pedido` dos ensaios
(`services/agr/tests/test_idx.py`): 12 dos 18 ensaios do executor rebentavam com
`AttributeError`. Reparado — o `_pedido` leva `paginacao=None` por omissão. É a
lição do «um diff no fluxo do cliente mede-se pela jornada e não só pelo diff»:
o ensaio do executor não corria no lote da jornada, e por isso o vermelho passou
despercebido até esta passagem.

## 4. O que a revisão não cobre

A medição de latência (G3) é a única caixa de aceitação por fechar, e é a que o
fundador assinou como obrigatória antes da fusão: a página de 5 no ambiente de
referência (KAM-193, p95 ≤ 300 ms), medida em `staging`/k3s sobre o cluster real.
Esta análise é leitura do código e dos ensaios (`CONFIRMADO` para o que o código
faz); não mediu latência nem correu contra uma base real.
