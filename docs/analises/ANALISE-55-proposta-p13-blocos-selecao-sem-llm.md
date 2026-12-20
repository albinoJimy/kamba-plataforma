# Proposta P13 — *select-first*: bloco de lista seleccionável e resolução id-de-opção → intenção (ANALISE-55)

| Campo | Valor |
|---|---|
| Objecto | O padrão **P13** do [`ADR-L015`](../adr/ADR-L015-padroes-partilhados-do-fluxo-do-cliente.md): os nós de trabalho apresentam opções em vez de pedir texto. Concretiza a alteração de contrato aos blocos **§9.1** de `tecnica/02` e a reabertura do **critério 2 do KAM-037** |
| Método | Proposta com medição: estado actual lido do código e das specs (fonte primária), alteração proposta, opções para o fundador. Decidido a 2026-12-18 (§7) |
| Data | 2026-12-18 |
| Fase | **P** (Piloto) — o *select-first* é do fluxo do cliente no WhatsApp |
| Classificação | Interno — proposta ao fundador |
| Decisão | Do fundador: toca contrato (§9.1) e o validador que o impõe (gate 7 / `lint-bloco`). **Decidido a 2026-12-18, opções A/A/A — ver §7.** A construção é o KAM-375 |

---

## 1. Porque é uma decisão do fundador

O P13 **não cabe no código que já existe**: pede um tipo de bloco novo em `tecnica/02` §9.1 e
reabre um critério de aceitação de um ticket entregue. Pela regra da casa, alterar um contrato ou
um gate entrega-se como proposta com a medição e **nunca se liga sem a resposta do fundador**.
Esta análise reúne a medição para essa decisão.

## 2. Estado actual (medido, CONFIRMADO salvo indicação)

- **Os blocos do §9.1 eram, a 2026-12-18, um conjunto fechado de seis** (o `media` entrou depois, no `BLOCOS` de `services/agr/src/kamba_agr/validador/render.py`; com ele são sete) — `text`, `item`, `total`, `buttons`,
  `datetime`, `referencia_pagamento` (`tecnica/02` §9.1; o enum canónico está em
  `specs/02_Dicionario_de_Dados_Canonico.md` §3.30, linha do `blocks[].type`; o sexto entrou pela
  emenda 1.155, KAM-284). **Nenhum é uma lista seleccionável.**
- **O `buttons` não distingue *reply buttons* de lista** e os *reply buttons* estão limitados a
  três — `MAXIMO_DE_BOTOES = 3`, com `TOO_MANY_BUTTONS`/gate 7 imposto em
  `packages/core-ts/src/outbound/decisao.ts` (e o tecto da lista, `MAXIMO_DE_LINHAS = 10`, é o da
  Meta). Com quatro ids num turno degradado comum, a resposta ficava **sem sair** (achado C6 do
  KAM-037, `EPIC-03` §bloco-KAM-037 critério 2).
- **O critério 2 do KAM-037 está «parcial»** (`EPIC-03`, bloco KAM-037): «o modo serve menu
  principal (≤ 3 botões), lista de opções (≤ 10 linhas), estado do pedido, horário/morada,
  referência de pagamento já emitida e falar com humano». A **forma de lista e os rótulos** (o
  `Corpo` exige `{id, titulo}`) ficaram **em dívida, credor KAM-015**. A pesquisa de catálogo
  ficou de fora por a lista do critério não a enumerar.
- **A resolução de intenção sem LLM já existe, mas só para ids fixos.** `intencao_sem_llm`
  (`services/agr/src/kamba_agr/verticais/vendedor/degradado/intencoes.py`) resolve `confirm:*` e
  `menu:*` **antes do modelo**, pelo mapa fechado `INTENCAO_DA_OPCAO`. Os ids de conjuntos
  dinâmicos — `opt:{sku}`, `var:…`, `qty:{n}` — **não existem** no código (verificado: zero
  ocorrências como prefixo de id).
- **A dívida 124** (`docs/dividas-documentais.md`, credor **KAM-032**) é o **caso adjacente**:
  nenhum dos blocos leva uma **cadeia opaca com dígitos** (referência de pagamento, morada, Plus
  Code), porque um `text` com dígitos levanta de propósito (ADR-007). Toca o P13 só nos rótulos de
  opção que tragam dígitos; a forma de lista em si é a dívida do KAM-015.

## 3. A alteração proposta

Três peças, todas **proposta**:

1. **Um bloco de lista seleccionável no §9.1.** Uma lista de até dez linhas, cada linha
   `{id, titulo}` (e `descricao` opcional), com os tectos da Meta já impostos. O `id` é
   determinista (ver 2). O conteúdo da linha segue a regra de dígitos do ADR-007 — um rótulo com
   dígitos só por *fact* citado, como a dívida 124 pede ao sexto bloco.
2. **A resolução id-de-opção → intenção estendida aos conjuntos dinâmicos.** `intencao_sem_llm`
   passa a reconhecer `opt:{sku}`, `var:…`, `qty:{n}` além de `menu:*`/`confirm:*`, resolvidos
   **antes do LLM** — logo o *select-first* é, por construção, o caminho sem-LLM.
3. **A reabertura do critério 2 do KAM-037** para servir descoberta e selecção sem LLM
   (resultados ≤ 10, variantes, quantidades, modos de entrega, vias de pagamento, acções do
   carrinho). A pesquisa inicial, o nome e a morada ficam texto.

## 4. Raio de impacto (medido, para a decisão)

Acrescentar um tipo de bloco **não é só o §9.1**. O `blocks[].type` é um enum canónico, pelo que
um bloco novo propaga-se, como o `referencia_pagamento` (sexto) propagou pela emenda 1.155:

- `tecnica/02` §9.1 (o contrato e o exemplo) e o dicionário §3.30 (o enum `blocks[].type`).
- O *renderer* e o seu inventário `render.BLOCOS` (`EPIC-03`, bloco KAM-031, critério 6).
- A camada 2 / **gate 7** (`lint-bloco` e `decisao.ts`), que valida o conjunto fechado — **é o
  gate que a decisão do fundador autoriza mexer**.
- Os ensaios de contrato ida-e-volta (`TestIdaEVolta`, `pares_do_compilado`).

## 5. Opções para o fundador

- **Forma do bloco.** **(A, recomendada)** um tipo novo `lista` no §9.1, distinto do `buttons` —
  espelha a distinção da Meta entre *reply buttons* (≤ 3) e *interactive list* (≤ 10), e mantém o
  `buttons` intacto. **(B)** estender o `buttons` com um modo lista — menos superfícies, mas
  sobrecarrega um bloco que hoje é só botões e obriga a um discriminador interno.
- **Âmbito dos ids resolvidos sem LLM no Piloto.** **(A, recomendada)** todos os conjuntos
  enumerados em 3.3. **(B)** só resultados (`opt:`) e quantidades (`qty:`) no Piloto, o resto
  diferido — menos risco, mas deixa variantes e pagamento a texto.
- **Onde entra a construção.** **(A, recomendada)** um ticket de construção próprio do P13 (a
  abrir, como o KAM-373/P11 e o KAM-374/P12), com esta alteração de contrato como pré-requisito
  decidido. **(B)** dobrar no KAM-015, que já é o credor da forma de lista.

## 6. O que fica NÃO VERIFICADO / por decidir

- O nome canónico do bloco novo e dos ids (`lista`, `opt:`, `var:`, `qty:`) são **proposta**:
  entram no dicionário §3 como proposta antes de entrar num ticket — **continuam por ratificar**,
  mesmo depois da decisão do §7.
- As três escolhas de forma e âmbito ficaram **decididas** — ver §7.

## 7. Decisão do fundador (2026-12-18)

O fundador decidiu as três opções da §5, todas nas recomendadas (**A**), por resposta directa
na sessão principal a 2026-12-18:

1. **Forma do bloco: A** — um tipo novo `lista` no §9.1, distinto de `buttons`.
2. **Âmbito dos ids sem LLM no Piloto: A** — todos os conjuntos de 3.3 (`opt:`, `var:`, `qty:`,
   entrega, pagamento, carrinho).
3. **Construção: A** — um ticket próprio, **KAM-375** (aberto no #478), com a alteração de contrato §9.1 como pré-requisito decidido. O **critério 2 do
   KAM-037 reabre e o KAM-375 fecha-o**.

Os nomes `lista`, `opt:`, `var:`, `qty:` **continuam proposta** no dicionário §3: a decisão fixa
a direcção e o âmbito, não ratifica os nomes. Nada mais aqui está ratificado.
