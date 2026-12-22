---
ticket: KAM-428
data: 2026-12-22
autor: Equipa KAMBÁ (redigido por agente)
---

**KAM-428: o gate 2 ganha um passo em aviso**, o `make paridade`: compara o que `staging` e produção dizem que corre com a tabela `infra/paridade.yaml` e imprime o que ela não explica. Sai sempre 0; nenhum contexto exigido, nem o critério de outro passo, muda. Passá-lo a bloqueante é decisão do fundador. Os ensaios da ferramenta correm no gate 4, sobre uma árvore de ensaio.
