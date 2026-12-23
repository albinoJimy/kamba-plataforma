# Convenções da casa — KAMBÁ

Valem **sempre**, em qualquer tarefa deste repositório, dispare ou não a *skill*
`software-factory`. O roteiro do ciclo de um ticket vive na *skill*
(`.claude/skills/software-factory/SKILL.md`); aqui ficam só as regras que não
dependem de haver ticket. Origem: KAM-316.

## Língua e escrita

- **Português europeu/angolano**, na grafia do conjunto: `arquitectura`, `activo`,
  `facto`, `objectivo`, `correcção`, `acção`. Sem PT-BR. Termos técnicos consagrados
  ficam em inglês (`outbox`, `handoff`, `webhook`, `checkpointer`, `fact`).
- **Escala de verificação em três estados** em tudo o que é afirmação sobre o mundo:
  **CONFIRMADO** (fonte primária), **INDÍCIO** (fonte secundária ou inferência),
  **NÃO VERIFICADO**. Valores de desenho ainda não calibrados são *proposta*.
- **Jurídico leva `(a confirmar por parecer)`.** O conjunto trata APD, BNA, AGT e
  Termos da Meta — nenhuma leitura nossa é definitiva.
- **Fase em tudo o que é capacidade:** `P` (Piloto), `C` (Clusters), `D` (Diferido).

## Dados e nomes

- **Dinheiro** em unidade menor inteira (`*_minor`) com moeda explícita; nunca vírgula
  flutuante. Datas em UTC, apresentação em `Africa/Luanda`.
- **Nomes só do dicionário** (`specs/02_Dicionario_de_Dados_Canonico.md` §3). Um nome
  novo entra no dicionário marcado como proposta, antes de entrar num ticket;
  `canon/dicionario.yaml` é gerado dele e regenera-se com `make dict-export`.
- **Documentos formais** levam tabela de cabeçalho, tabela de aprovação e controlo de
  versões; uma alteração relevante acrescenta um **fragmento de versão**: um ficheiro
  novo, sem número, em `specs/versoes/<documento sem .md>/KAM-NNN-<slug>.md`, com
  `ticket`, `data` e `autor` ou `aprovacao` (KAM-419). Vale nos documentos de tabela
  congelada — `specs/INDICE.md`, os epics, `docs/ci.md`, `docs/lint-bloco.md` e
  `docs/tecnica/` —, que o dizem por baixo da tabela; nos outros, a linha de versão
  continua. As contagens copiadas do §4 (§1, §3.1, TOTAL, `README.md`, prosa do
  EPIC-07) não se escrevem à mão: **`make backlog-sync`**. O gate 3c lê o
  «Controlo de versões» de cada documento e os fragmentos, e um documento novo sem
  tabela entra numa dispensa de `ci/backlog-allow.yaml` com prazo — que é dívida,
  não conformidade.

## Git e PRs

- Conventional Commits com o ticket; ramo **`feature/KAM-NNN-<slug>`** (o `pre-push`
  recusa `claude/...`). Tickets pequenos do mesmo tema podem partilhar um PR, com uma
  secção por ticket no corpo.
- **Sem linhas de atribuição** em *commits* nem em PRs (`Co-Authored-By`, «Generated
  with…»).
- Nada de binários, cobertura, `.venv` ou artefactos de build no *commit*. Nenhum
  segredo em texto claro — env var ou ficheiro montado em runtime.
- **Atalho deliberado em código leva comentário `shortcut: <o limite>, <quando se
  revê>`.** A palavra-chave fica em inglês, porque é por ela que o `ponytail-debt`
  procura. Um atalho sem limite escrito é defeito, não atalho.

## Coordenação entre sessões e lições

Decisões do fundador de 2026-12-14 (E5 a E7; KAM-347 a KAM-350).

- **Quem afirma o estado da principal faz `git fetch publico` antes**, na mesma mensagem.
  «Já está na `main`», «a `main` tem N», «ninguém tem o número» ditos com um *fetch* velho
  são afirmações sobre outra árvore.
- **Em `staging` só se aplica o que já fundiu.** O `k3s_staging aplicar` e a `loja_staging`
  recusam um commit fora de `publico/main` (KAM-350); não se contornam. Uma migração de um
  ramo por fundir na base de `staging` não se desfaz com outro `aplicar`.
- **Contagens não se escrevem à mão onde o código ou o catálogo as dão.** Onde a mão é o
  oráculo de propósito (o `ESPERADOS` dos contratos, o `esperados=N` da porta final),
  diz-se no comentário porquê.
- **Um diff no fluxo do cliente** (`chr`, `consentimento`, `modos`, `hnd`, `outbound`,
  `resposta`, os nós e o estado do AGR, o `worker-canal`: o `SUPERFICIES` de
  `tools/lint_backlog/staging.py`) leva a estação «jornada do cliente», com as invariantes
  I1–I4, e o ticket só fecha com a medição em `staging` feita (G3).
- **Uma dívida que exige código é ticket**, e até lá tem dono e prazo na tabela de
  `docs/dividas-documentais.md` (G4).
- **Cada incidente fecha com o portão que o teria apanhado, nomeado na evidência** (E7).
  Uma correcção sem portão deixa a classe aberta.

## Autoridade

- **Alterar um gate é decisão do fundador.** Mudar o que um gate corre, o critério
  dele, um contexto exigido do *ruleset* de `main` ou uma regra de bloqueio entrega-se
  como proposta com a medição — nunca se liga sem a resposta dele.
- **Nada está ratificado** até o fundador o dizer. A Carta está ratificada desde
  2026-12-23, com a classificação dos ADRs do seu §4: as FIXAS só mudam por emenda, as
  CONDICIONAIS e as ABERTAS continuam como lá estão. O dicionário e os limiares marcados
  *proposta* são propostas — não os apresentes como decididos.
- O ciclo, as estações, **uma revisão adversarial por ticket** e as decisões do
  fundador não se graduam por tamanho: um `KAM-NNN` passa sempre por revisão
  adversarial e fecha sempre com evidência nomeada. Onde isto e a letra de um
  ticket discordarem, prevalece o ticket.
- **Não inventes.** Preços, prazos, limites de terceiros, nomes de parâmetros, artigos
  de lei, APIs — sem fonte é `NÃO VERIFICADO`; sem calibração é proposta.
