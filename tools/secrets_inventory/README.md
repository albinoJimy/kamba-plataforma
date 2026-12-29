# `secrets_inventory` — verificador do inventário de segredos (KAM-010)

Verifica `ops/secrets-inventory.yaml` em quatro eixos, todos *fail-closed*.

```sh
cd tools && python -m secrets_inventory --root .. all
```

Sem dependências externas: lê o YAML com `yamlsubset`, que aceita exactamente a
forma do inventário e recusa o resto. A razão é a do KAM-001 — as ferramentas
que correm nos *hooks* e no CI têm de funcionar num clone antes de qualquer
instalação.

## 1. `esquema`

Toda a entrada tem os quatro campos que o critério de aceitação do KAM-010 pede
(`owner`, `rotacao_dias`, `ambientes`, `consumidores`) e os que este ticket
acrescentou, com valores dentro dos domínios permitidos. Devolve **todos** os
erros e não o primeiro: quem escreve dezenove entradas corrige uma lista.

As regras com aresta, e porquê:

- `rotacao_dias: null` exige `rotacao_gatilho`. Dois segredos do doc 08 §5 rodam
  por evento e não por calendário (o token de cliente, no *offboard*; o PIN 2FA,
  quando a Meta o descontinuar). Pôr lá um número inventado seria pior do que
  `null`; `null` sem o evento escrito seria igualmente pior.
- `obrigatorio_em ⊆ ambientes`. Um segredo não pode ser obrigatório onde não
  existe — essa combinação produziria um serviço que nunca arranca.
- `consumidores` vazio exige `nota`. Três entradas têm lista vazia de propósito
  (o `kamba_migrator`, o WireGuard, o próprio *service token* do cofre), e em
  cada caso a propriedade que interessa é «nenhum serviço em execução o usa».
- `fonte_08_5: "-"` exige `introduzido_por`. Uma entrada que não vem do canon
  tem de dizer de que ticket vem.

## 2. `cobertura`

100% das linhas da tabela de `docs/tecnica/08` §5 estão cobertas por ao menos
uma entrada.

A tabela é **lida do documento**, não copiada para o código. Se alguém
acrescentar um segredo ao doc 08 §5, esta verificação falha no dia seguinte — que
é o ponto. A comparação normaliza acentos, *backticks* e negrito, para que a
cobertura não falhe por «número» contra «numero»; falhar por um acento é o tipo
de falha que ensina as pessoas a desligar a verificação.

Há também a verificação inversa (`orfas`): uma entrada que reclama uma linha que
não existe — tipicamente uma gralha na cópia do rótulo — é um erro. Sem ela, uma
gralha fazia a cobertura descer sem ninguém saber onde.

## 3. `uso` — «o código pede um segredo ausente do inventário»

Contam como pedir um segredo:

| Forma | Exemplo |
|---|---|
| Método próprio da porta | `.getRing("meta_app_secret")`, `.get_ring(…)`, `.versions(…)` |
| `get` com receptor conhecido | `secrets.get("meta_app_secret")`, `cofre.get(…)` |
| Nome de variável de ambiente | `KAMBA_SECRET_META_APP_SECRET` em compose, `Dockerfile`, `.env` |
| Prefixo a que o código junta a instância | `"KAMBA_SECRET_LITELLM_VIRTUAL_KEY__" + tenant` — confere-se a família, que tem de ter instâncias. Só em código, e seguido do que lhe junta a instância; declarado num compose ou num `.env`, é um nome desconhecido |
| Lista de obrigatórios do arranque | `obrigatorios: ["meta_app_secret"]` / `obrigatorios=[…]` |

E uma que não é um pedido mas falha de qualquer modo: **o pedido
dinâmico** (`secrets.get(nome)`, e também `secrets.get("a_" + nome)`). Não se
consegue comparar com o inventário, pelo que fica proibido; a saída é escrever o
literal ou marcar a linha **da chamada**, com isto logo a seguir ao que abre o
comentário:

```
kamba:secrets-inventory dinamico <razao>
```

A razão diz que famílias o pedido alcança. Uma marca sem razão não conta — uma
excepção sem razão escrita é uma excepção que ninguém revoga —, e o fecho do
comentário e outro comentário a seguir (`# noqa`) não são razão. Os casos legítimos são dois: a referência que vem da base
(`tenant_channels.token_ref`, KAM-003), e o nome que vem de uma constante, que
continua a ser a única dona dele. Cada pedido de uma linha verifica-se por si: um
literal ao lado não cobre um dinâmico. A marca cobre a linha inteira.

Duas formas com o mesmo nome **não** contam, e é a forma que decide, não o
caminho do ficheiro (KAM-269):

- a lista `obrigatorios` do catálogo de contratos de evento, reconhecida pelos
  campos vizinhos `versoes` e `permitidos`, que o arranque da porta não tem;
- em Python, o `get` de um nome que a própria função liga, uma única vez, a uma
  secção de um dicionário (`segredos = bruto.get("segredos") or {}`).

> **`get` sozinho não conta, e isso foi uma correcção.** A primeira versão deste
> verificador apanhava qualquer `.get("x")` e marcou 27 acessos a dicionário do
> `tools/` como segredos em falta. Um verificador que grita em
> `dados.get("version")` é um verificador que alguém desliga. Os nomes de
> receptor que qualificam um `get` estão em `RECEPTORES`, em `uso.py`.

As raízes analisadas e as excepções vivem no próprio inventário
(`analise_raizes`, `analise_excluir`), e cada excepção leva `razao`. Uma raiz
pode ser um **ficheiro** e não só um directório — é como o `.env.example` da raiz
do repositório entra na análise sem que declarar `.` varresse tudo. As excepções
de hoje são os ficheiros da própria porta e os seus testes: servem segredos ou
montam cenários, não os pedem.

**O estado de hoje:** sobre o repositório, `uso` encontra **787** pedidos em
**65** ficheiros e sai com 0 (KAM-269, medido a 2026-12-01). A contagem muda com
cada serviço que pede um segredo; o comando é que diz a de agora. Essa execução
faz-se por comando e não entra na suite (§4). A prova de que a ferramenta morde
são os casos de `tests/test_uso.py` — positivos e negativos — e os canários do
fim, que correm a linha de comandos sobre árvores temporárias com o inventário
real.

**O que ela não vê:** só lê as `analise_raizes`, e a pasta `db/` não está lá. Lê linha a linha e por texto. Escapam-lhe um `get` com
outro nome de receptor, o genérico (`secrets.get<T>("x")`), o opcional
(`secrets?.get("x")`), o que tem o nome do receptor noutra linha, e a lista de
obrigatórios que não seja literal a seguir ao nome do campo — a de um ternário,
como as do `worker-canal`, a que se faz de constantes, ou a que fica dentro de
outra (o `onboarding-web` e o COM). Um `]` dentro da lista corta-a ali. E um
contentor que guarde o próprio cofre (`segredos = d.get("segredos") or {}`)
passa por dicionário, se `d` não tiver nome de cofre, de porta ou de provedor.

> **O que ela já apanhou de verdade.** Ao analisar o `.env.example` pela primeira
> vez, marcou `KAMBA_SECRET_X=`, que estava num comentário a explicar a regra do
> valor vazio, e marcou `KAMBA_SECRET_META_APP_SECRET_ANTERIOR` como um segredo
> chamado `meta_app_secret_anterior`. A primeira ficou como está — a ferramenta
> não distingue comentário de declaração num `.env`, e o comentário passou a usar
> `KAMBA_SECRET_<ID>=`, que lê melhor. A segunda era um defeito: `_ANTERIOR` é a
> segunda posição do anel do mesmo segredo, e sem o corte todo o `.env` com um
> anel definido falharia a verificação.

### 3.1 `procedimentos` — cada segredo diz como se troca (KAM-577)

O campo `procedimento` aponta para uma secção do `docs/runbooks/RB-K07-rotacao-de-segredos.md`. A verificação falha se
o campo faltar, se a secção não existir, ou se a secção não disser o nome do segredo entre *backticks* (`db_*_password`
vale para a família).

```sh
cd tools && python -m secrets_inventory --root .. procedimentos
```

Corre no *gate* 9, por último (`make ci-9`), e demora 0,1 s. Fica fora do `all`, que continua sem *gate* (§4). O limite dela: só
vê os segredos que estão no inventário; um que ninguém lá pôs é do alvo `uso`.

## 4. Ligar a um *gate* — **decisão do fundador, por tomar**

A suite desta ferramenta corre no *gate* 4, pela descoberta das suites de `tools/`
(KAM-142). O alvo `all`, sobre a árvore real, **não corre em *gate* nenhum**: foi
por isso que o `uso` chegou a 180 erros sem aviso (KAM-269). Ligá-lo é mudar uma
regra de bloqueio, e quem a decide é o fundador; o critério 3 do KAM-010, a metade
do CI, continua à espera disso. Um ensaio da suite sobre a árvore real ligava-o
por outra via, e por isso não existe.

A medição para decidir: o alvo `all` demora **9 s** numa máquina Windows, com a
árvore em cache; o `uso`, **29 s** na primeira corrida, e entre **1 min 34 s** e
mais de **2 min** sobre uma cópia acabada de extrair (KAM-269, 2026-11-30). Não
pede instalação nenhuma. E o que acontece sem o *gate*: entre a abertura do KAM-269
e a entrega dele, o KAM-265 acrescentou três erros novos, que ninguém viu.

Os passos, se a decisão for ligar:

| O que | Onde | Conteúdo |
|---|---|---|
| Passo num *job* que já existe | `Makefile`, alvo do *gate* escolhido | `@cd tools && $(PYTHON) -m secrets_inventory --root $(ROOT) all`. É vizinho do *gate* 9 (segredos) e **não** o substitui: aquele varre valores, este verifica nomes |
| Ou *job* novo | `.github/workflows/ci.yaml` e `.github/rulesets/main.json` | um *job* e um contexto exigido a mais |
| Documentação | `docs/ci.md` | a linha na tabela *gate* → alvo → dono |

As duas ordens que correm tudo:

```sh
cd tools && python -m secrets_inventory --root .. all
cd tools && python -m unittest discover -s secrets_inventory/tests -t .
```
