# Makefile da KAMBÁ — fachada unica de orquestracao de tarefas (KAM-001).
#
# Uma so ferramenta para correr tarefas, por decisao registada em
# docs/adr/ADR-L001-toolchain.md. `pnpm` e `pip` sao gestores de dependencias,
# nao executores de tarefas: quem precisa de saber como se constroi isto le este
# ficheiro e mais nenhum.
#
# Os tres comandos que importam:
#   make bootstrap   prepara um clone limpo (instala tudo a partir dos lockfiles)
#   make check       verifica tudo o que se verifica sem levantar a pilha
#   make up          levanta a pilha de desenvolvimento
#
# `make help` lista o resto.
#
# Ordem deliberada no bootstrap: a lista de bloqueio corre **antes** de qualquer
# instalacao. Um linter de dependencias que so corresse depois do `pnpm install`
# chegaria sempre tarde para o unico caso que interessa (`docs/tecnica/08` §4.8).

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := help
MAKEFLAGS += --no-print-directory

ROOT := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
COMPOSE_FILE := infra/compose/docker-compose.dev.yml
# `--env-file .env` e obrigatorio e nao opcional: sem ele, o docker compose
# procura o `.env` ao lado do ficheiro de compose (`infra/compose/.env`) e nao na
# raiz, onde o `make bootstrap` o cria. O caminho do `--env-file` e relativo ao
# directorio de trabalho, que aqui e sempre a raiz do repositorio.
COMPOSE := docker compose --env-file .env -f $(COMPOSE_FILE)

VENV := .venv
# `python -m venv` cria `Scripts/python.exe` em Windows e `bin/python` no resto.
# Fixar `bin` deixava `make bootstrap` a morrer no Git Bash — que e um dos dois
# caminhos que o README manda usar em Windows, e o que nao exige instalar uma
# distribuicao Linux.
ifeq ($(OS),Windows_NT)
VENV_BIN := $(VENV)/Scripts
VENV_PYTHON := $(VENV_BIN)/python.exe
PYTHON ?= python
else
VENV_BIN := $(VENV)/bin
VENV_PYTHON := $(VENV_BIN)/python
PYTHON ?= python3
endif

PY_LOCKS := services/agr/requirements/runtime.in tools/requirements/tools.in db/requirements/migrations.in
# As suites de `tools/` descobrem-se pelo disco: toda a `tools/<nome>/tests`.
# Eram duas listas escritas a mao (`test-py` e `coverage-python`), e uma suite
# nova que ficasse fora delas nao era corrida por ninguem — aconteceu com a
# `secrets_inventory` no KAM-010. Eram tambem o sitio onde dois tickets em
# paralelo colidiam sempre. Uma lista vazia e erro, nao e «nada para correr».
#
# Conta como suite o directorio `tools/<nome>/tests` que tenha pelo menos um
# `test_*.py` — nao um `tests/` vazio nem o `__pycache__` que uma troca de ramo
# deixa para tras. O caminho parte de $(ROOT), para a descoberta nao depender
# do directorio de onde se chama o `make`; e a lista vazia verifica-se nas
# receitas que a usam (`exige-suites`), nao a cabeca, para nao matar `make help`.
# O conjunto minimo esperado esta preso em `tools/lint_arch/tests/test_makefile.py`:
# uma suite que desapareca do disco falha la, em vez de deixar de correr calada.
SUITES_DE_TOOLS := $(sort $(patsubst $(ROOT)/tools/%/tests/,%,$(dir $(wildcard $(ROOT)/tools/*/tests/test_*.py))))

# Cobertura das suites de `tools/` em paralelo (KAM-305): quantas de cada vez,
# por omissao o numero de nucleos (`make ci-4 JOBS_COBERTURA=1` repoe a serie).
JOBS_COBERTURA ?= $(shell nproc 2>/dev/null || echo 4)
# As suites que correm **sozinhas**, depois das outras, e a razao e contencao e
# nao estado partilhado: a `supply_chain` copia a arvore (`copytree`) e no
# runner leva 531 s sozinha contra 784 a 1 372 s ao lado das outras — metade
# do tempo em serie de todas as suites, pelo que sobreposta alongava o passo
# em vez de o encurtar (KAM-305; medicoes em `docs/ci.md` §3, gate 4).
SUITES_SOZINHAS := supply_chain
# As partes do `coverage-python` (KAM-418): vazio corre tudo, como sempre; o CI
# parte o gate 4 em *jobs* e pede `tools` (as suites de `tools/`, com o
# `SUITES_DE_TOOLS` dado na linha de comando) ou `libs-agr`. O prefixo
# `[ ... ] ||` salta a linha da outra parte e deixa o codigo de saida dela intacto.
PARTE_PY ?=
SALTA_SE_TOOLS = [ "$(PARTE_PY)" = tools ] ||
SALTA_SE_LIBS = [ "$(PARTE_PY)" = libs-agr ] ||
# As duas suites longas que nao precisam de correr sozinhas (296 e 250 s na
# corrida 50923652340): no CI correm juntas num *job* proprio (KAM-418).
SUITES_LONGAS := canon_lint k3s_staging
# Uma suite de `tools/`, para o `xargs -I{}` do `coverage-python`: o registo
# em `ci/coverage/python-<suite>.log` so sobrevive se a suite falhar. Numa
# linha so, porque uma continuacao dentro de aspas simples chega literal a shell.
# O `GIT_OPTIONAL_LOCKS=0` e cautela, nao correccao: a varredura das suites
# (`docs/ci.md` §3, gate 4) so achou um comando git na raiz real que pode tomar
# o `index.lock` — o `git status` do `reuse_metric` —, e toma-o so de forma
# oportunista; nenhum outro ensaio precisa do fecho, logo nao ha colisao medida.
# Imprime a duracao de cada suite: e por elas que se le onde vai o relogio do
# passo (KAM-306).
COBRE_UMA_SUITE = bash -c 'cd tools && GIT_OPTIONAL_LOCKS=0 "$$0" -m coverage run --branch --parallel-mode --source=. --omit="*/tests/*" -m unittest discover -s "$$1/tests" -t . >"$$2/python-$$1.log" 2>&1 && rm -f "$$2/python-$$1.log"; r=$$?; echo "    $$1 $${SECONDS}s"; exit $$r' "$(ROOT)/$(VENV_PYTHON)" {} "$(ROOT)/ci/coverage"

exige-suites:
	@test -n "$(strip $(SUITES_DE_TOOLS))" || { \
	  echo "nenhuma suite encontrada em $(ROOT)/tools/*/tests/test_*.py" >&2; exit 1; }
	@echo "    suites de tools/ ($(words $(SUITES_DE_TOOLS))): $(SUITES_DE_TOOLS)"

PYTHONPATH_ALL := $(ROOT)/tools:$(ROOT)/libs/py-core/src:$(ROOT)/services/agr/src

# Servicos e portas, para a sonda. Tem de coincidir com o compose.
HEALTHZ_TARGETS := gwy=3000 worker-canal=3025 com=3002 onboarding-web=3003 agr=8000


# Pacotes Node com testes, para a medicao de cobertura por pacote. Enumerados e
# nao descobertos: um pacote novo tem de entrar aqui **e** em ci/thresholds.yaml,
# e e melhor que isso seja uma alteracao visivel do que uma deteccao silenciosa.
# O `tools/meta-sim` (KAM-024) entra aqui e nao e opcional: `tools/**` esta nos
# `padroes` do estrato `restante` de ci/thresholds.yaml, e o `coverage_gate`
# injecta a 0% o que nenhum relatorio mediu. Fora desta lista, os seus ficheiros
# entravam no denominador com zero e afundavam o estrato.
PACOTES_NODE := packages/contracts packages/core-ts services/gwy \
                services/worker-canal services/com services/onboarding-web services/pay \
                tools/meta-sim

export PYTHONPATH := $(PYTHONPATH_ALL)

.PHONY: backlog-sync bootstrap build check ci ci-1 ci-11 ci-2 exige-pnpm exige-suites \
        ci-3 ci-4 ci-5 ci-6 ci-7 ci-8 ci-9 \
        ci-waivers clean coverage-node coverage-python doctor down help \
        hooks lint-arch lint-branch lock lock-check lock-verify logs \
        nuke ps psql queue-cli semente smoke test test-py \
        test-ts typecheck up \
        ci-3b ci-3c canon-lint chatwoot-spike dict-export supply-chain ruleset \
        log-lint money-lint env-lint x11 storage-contrato mermaid reuso \
        compose-prod-lint compose-prod-egress compose-prod-inspeccao \
        paridade paridade-tabela abertura pagina-publica \
        obs-lint obs-promtool \
        bloco-lint \
        subprocessadores \
        ordem-dos-ensaios suites-da-fabrica isolamento-a-seco \
        ci-4-curtas ci-4-longas ci-4-sozinhas ci-4-libs-agr ci-4-ordem ci-4-limiar ci-13-pesquisa ci-g1 jornada-staging \
        release-lock ci-14 ci-16 ci-17 ci-18 smoke-guarda

## help: lista os comandos disponiveis
help:
	@echo "KAMBÁ — comandos disponiveis:"
	@echo
	@grep -E '^## [a-z-]+:' $(MAKEFILE_LIST) \
	  | sed -e 's/^## //' -e 's/:/\t/' \
	  | awk -F'\t' '{printf "  \033[1m%-14s\033[0m %s\n", $$1, $$2}'
	@echo
	@echo "Em Windows, corra estes comandos em WSL ou Git Bash: o Makefile"
	@echo "assume um shell POSIX e o 'make' nao existe no PowerShell."

# -----------------------------------------------------------------------------
# Bootstrap
# -----------------------------------------------------------------------------

## doctor: verifica que a toolchain da maquina serve
doctor:
	@echo "==> toolchain"
	@command -v node     >/dev/null || { echo "FALTA node 24 LTS (ver .node-version)"; exit 1; }
	@command -v corepack >/dev/null || { echo "FALTA corepack (vem com o Node 24)"; exit 1; }
	@command -v $(PYTHON) >/dev/null || { echo "FALTA $(PYTHON) (>= 3.12)"; exit 1; }
	@# As verificacoes de versao sao de UMA linha, de proposito. Com a forma
	@# multi-linha, as barras de continuacao ficam DENTRO das aspas simples: a
	@# shell nao as consome, e o interpretador recebe uma barra literal e morre
	@# com "Expected unicode escape". Estiveram assim e nunca correram.
	@# `$$` e obrigatorio: num Makefile, `${v}` e expansao de variavel do make e
	@# chegava ao node ja vazio — o `doctor` imprimia "node  ok" sem versao nenhuma.
	@node -e 'const v = process.versions.node; if (!v.startsWith("24.")) { console.error(`Node $${v} nao serve: $${require("./package.json").engines.node} (ver .node-version e docs/evidencia/KAM-001-node.md)`); process.exit(1); } console.log(`    node $${v} ok`);'
	@# Minimo 3.12, nao exactamente 3.12. O AGR **corre** em 3.12 (imagem
	@# `python:3.12-slim`, docs/tecnica/09 §3.1), mas o que o `make check` pede a
	@# maquina e correr `lint_arch`, `pip_lock` e os testes, e isso funciona em
	@# 3.12 ou acima. Exigir a minor exacta rejeitaria quem ja tenha 3.13.
	@$(PYTHON) -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else "Python %d.%d nao serve: minimo 3.12 (docs/tecnica/09 3.1)" % sys.version_info[:2])'
	@echo "    $$($(PYTHON) --version) ok"
	@# O docker e preciso para `make up`, nao para instalar dependencias.
	@# Avisa-se e segue-se: um runner que so constroi e testa nao tem de o ter,
	@# e o CA do ticket pede `make bootstrap && make check` verdes, nao `make up`.
	@if command -v docker >/dev/null 2>&1; then echo "    $$(docker --version | cut -d, -f1) ok"; else echo "    AVISO: sem docker - 'make up' nao vai funcionar nesta maquina"; fi

## bootstrap: prepara um clone limpo, so a partir dos lockfiles
bootstrap: doctor lint-arch hooks $(VENV)/.stamp
	@echo "==> .env"
	@# Sai com 1 se o `.env` que ja ca esta tiver valores que nao servem, e nomeia-os.
	@# Aqui e aviso: a pilha nao levanta com eles, mas o resto do bootstrap nao os
	@# usa. Um 2 (o `.env.example` nao se le) para.
	@$(PYTHON) tools/env_dev/gerar.py || [ $$? -eq 1 ]
	@echo "==> dependencias Node (lockfile, sem scripts de instalacao)"
	@corepack enable
	@pnpm install --frozen-lockfile --ignore-scripts
	@echo "==> construcao dos pacotes partilhados"
	@# `packages/contracts` e `packages/core-ts` emitem JavaScript para `dist/`.
	@# Nao e preferencia de estilo: o Node recusa apagar tipos em ficheiros sob
	@# `node_modules`, e e por la que os pacotes do workspace chegam aos
	@# servicos (ver docs/adr/ADR-L001-toolchain.md §9).
	@pnpm run build
	@echo
	@echo "Pronto. Agora: make check   (e depois: make up)"

# O venv depende dos locks: mexer num lock reinstala, e so isso.
$(VENV)/.stamp: services/agr/requirements/runtime.txt tools/requirements/tools.txt db/requirements/migrations.txt
	@echo "==> ambiente Python (--require-hashes)"
	@$(PYTHON) -m venv $(VENV)
	@# Sem `pip install --upgrade pip`: esteve aqui, e era a unica instalacao
	@# do repositorio que ia ao PyPI sem hash — a actualizar precisamente a
	@# ferramenta que impoe os hashes. O `pip` que o `venv` traz chega para
	@# `--require-hashes` (KAM-067; `make supply-chain` falha se a linha voltar).
	@$(VENV_PYTHON) -m pip install --quiet --require-hashes --no-deps \
	  -r tools/requirements/tools.txt \
	  -r db/requirements/migrations.txt
	@$(VENV_PYTHON) -m pip install --quiet --require-hashes --no-deps \
	  -r services/agr/requirements/runtime.txt
	@touch $@

## hooks: aponta o git para tools/githooks
hooks:
	@git config core.hooksPath tools/githooks
	@chmod +x tools/githooks/* 2>/dev/null || true
	@echo "==> git hooks: core.hooksPath = tools/githooks"

# -----------------------------------------------------------------------------
# Verificacao
# -----------------------------------------------------------------------------

## check: tudo o que se verifica sem levantar a pilha
check: lint-arch lint-branch lock-check test-py typecheck test-ts
	@echo
	@echo "make check: verde."

## lint-arch: lista de bloqueio e estrutura da arvore
#
# O segundo passo e o canario da verificacao do titulo do PR (KAM-164), e entra
# **aqui** e nao num *job* novo, pela razao escrita para o `log-lint`, o
# `money-lint` e o `env-lint`: um *job* novo acrescenta um contexto exigido ao
# *ruleset* de `main`, e isso e alteracao de regra de bloqueio.
#
# A verificacao do titulo em si **nao** pode viver aqui — o titulo chega pelo
# evento do PR e nao pelo ramo, e por isso tem *workflow* proprio
# (`.github/workflows/titulo-do-pr.yaml`), que e o unico sitio onde ele existe.
# Mas o canario nao precisa de titulo nenhum: prova, com dezassete casos reais e
# cinco assuntos que estao no `main`, que a verificacao recusa o que tem de
# recusar. Correndo aqui, essa prova entra no *gate* 2 — que ja e contexto
# exigido — e `make ci` passa a corre-la sem passar pelo GitHub, que e o que o §1
# do `docs/ci.md` pede de todo o portao desta casa.
# --- Mensagens dos commits do PR (KAM-174) ------------------------------------
#
# O terceiro e o quarto passo deste alvo leem as mensagens dos *commits* que o PR
# acrescenta, e entram **aqui** pela mesma razao dos dois de cima: um *job* novo
# acrescenta um contexto exigido ao *ruleset* de `main`, e isso e alteracao de
# regra de bloqueio, que e decisao do fundador.
#
# **E um subcomando proprio, e nao um passo dentro do `all`.** O `all` corre em
# `make check` e em cada execucao local; meter-lhe dentro um varrimento que
# precisa de um intervalo de *commits* faria um comando local depender de estado
# de CI. Como subcomando separado, a execucao local cai no modo declarado — diz
# «NAO verificadas» e passa — e so o *gate* 2 lhe da um intervalo.
#
# As duas variaveis vao **em bruto**, como o evento as traz, e este alvo **nao
# decide nada** sobre elas: quem decide e
# `tools/lint_arch/commits.py:decidir_intervalo`, que e uma funcao pura com
# testes. Nao ha *lint* de *workflows* neste repositorio, pelo que uma condicao
# escrita em YAML ou aqui no `make` nao seria verificavel por teste nenhum. Sem
# as variaveis — `make ci-2` na maquina de quem desenvolve, e tambem os outros
# alvos que chamam este — o modo e local, e o comando di-lo em voz alta em vez de
# dar a passagem por satisfeita.
# A bandeira que distingue **a invocacao do portao** das outras. Vazia por
# omissao, e so o alvo `ci-2` a liga: o `bootstrap` tambem depende de `lint-arch`
# — e corre dentro de todos os *jobs* que usam a accao `preparar` —, pelo que uma
# guarda que nao os distinguisse punha o *gate* 2 vermelho em todas as execucoes.
# Medido na corrida `41668266259`: a invocacao do `bootstrap` imprime «NAO
# verificadas (execucao local…)» com `CI=true` definido.
LINT_ARCH_EXIGIR_INTERVALO ?=

GATE2_EVENTO ?=
GATE2_MERGE_REF ?=

lint-arch:
	@echo "==> lint_arch"
	@$(PYTHON) -m lint_arch --root $(ROOT) all
	@$(PYTHON) -m lint_arch --root $(ROOT) pr-title-canario
	@$(PYTHON) -m lint_arch --root $(ROOT) commit-range --evento '$(GATE2_EVENTO)' --merge-ref '$(GATE2_MERGE_REF)' $(LINT_ARCH_EXIGIR_INTERVALO)
	@$(PYTHON) -m lint_arch --root $(ROOT) commit-range-canario

## lint-branch: nome do ramo actual
lint-branch:
	@echo "==> nome do ramo"
	@$(PYTHON) -m lint_arch --root $(ROOT) branch

## lock-check: os locks Python correspondem aos pins (sem rede)
lock-check:
	@echo "==> locks Python (sem drift, offline)"
	@# Deliberadamente offline. O CA do ticket diz "a partir de um clone limpo
	@# termina verde em <= 10 min **usando apenas lockfiles**"; um gate que vai a
	@# PyPI por cada pin falha por ligacao e nao por codigo — o que, para uma
	@# equipa em Luanda e para um runner sem egresso, e o pior tipo de gate.
	@$(PYTHON) tools/pip_lock.py --check-offline $(PY_LOCKS)

## lock-verify: reconfere os hashes e o fecho contra a PyPI (precisa de rede)
lock-verify:
	@echo "==> locks Python (fecho e hashes, contra a PyPI)"
	@$(PYTHON) tools/pip_lock.py --check $(PY_LOCKS)

## lock: regenera os locks Python com hashes a partir dos .in
lock:
	@$(PYTHON) tools/pip_lock.py $(PY_LOCKS)
	@echo "Locks Python regenerados. Para o Node: pnpm install --lockfile-only"

## exige-pnpm: diz o que fazer quando o pnpm nao esta no PATH
exige-pnpm:
	@# O `pnpm` vem do Corepack, que o `make bootstrap` activa. Sem bootstrap, os
	@# alvos que o usam morriam com `pnpm: command not found` e codigo 127 — uma
	@# mensagem que nao diz o que fazer, num ficheiro que em todos os outros
	@# sitios diz. Apanhado a correr `make check` num contentor limpo, nao a ler.
	@command -v pnpm >/dev/null 2>&1 || { \
	  echo "    ERRO: pnpm nao esta no PATH." >&2; \
	  echo "    Vem do Corepack, que o bootstrap activa. Corra 'make bootstrap'." >&2; \
	  exit 1; }

## build: compila os pacotes partilhados (packages/*) para dist/
build: exige-pnpm
	@echo "==> pacotes partilhados"
	@pnpm run build

## test: testes unitarios de Python e de TypeScript
test: test-py test-ts

## test-py: testes unitarios Python
test-py: exige-suites
	@echo "==> testes Python"
	@# lint_arch e py-core nao tem dependencias: correm com qualquer Python 3.12.
	@# As quatro suites de `tools/`, e nao so a do `lint_arch`.
	@#
	@# As tres novas do KAM-002 (`lint_refs`, `scan_secrets`, `sbom`) nao eram
	@# corridas por nenhum alvo que pudesse falhar: so por `coverage-python`,
	@# que engolia o resultado. Uma suite que nada corre nao protege nada.
	@for suite in $(SUITES_DE_TOOLS); do \
	  echo "    $$suite"; \
	  $(PYTHON) -m unittest discover -s "tools/$$suite/tests" -t tools || exit 1; \
	done
	@$(PYTHON) -m unittest discover -s libs/py-core/tests -t libs/py-core/tests
	@# O AGR importa Starlette, que vive no venv. Sem venv, dizer o que fazer e
	@# melhor do que cair no python do sistema e devolver um ImportError opaco.
	@if [ ! -x "$(VENV_PYTHON)" ]; then \
	  echo "    ERRO: $(VENV) nao existe. Corra 'make bootstrap' antes de 'make check'." >&2; \
	  exit 1; \
	fi
	@$(VENV_PYTHON) -m unittest discover -s services/agr/tests -t services/agr/tests

## test-ts: testes unitarios TypeScript (node --test)
test-ts: exige-pnpm
	@echo "==> testes TypeScript"
	@# Os testes importam a fonte `.ts` directamente; os pacotes partilhados
	@# precisam de estar construidos, o que `make bootstrap` garante.
	@pnpm -r run test

## typecheck: verificacao de tipos em todos os pacotes
typecheck: exige-pnpm
	@echo "==> tipos"
	@pnpm -r run typecheck

# -----------------------------------------------------------------------------
# Pilha de desenvolvimento
# -----------------------------------------------------------------------------

## up: levanta a pilha de desenvolvimento e espera pelas sondas
up:
	@command -v docker >/dev/null 2>&1 || { echo "FALTA docker: 'make up' levanta contentores."; exit 1; }
	@# Escreve o que faltar no `.env`, e para se algum valor nao servir (KAM-264): o
	@# servico saia com a classe do erro e sem o nome da variavel.
	@$(PYTHON) tools/env_dev/gerar.py
	@KAMBA_COMMIT_SHA="$$(git rev-parse HEAD 2>/dev/null || echo unknown)" \
	  $(COMPOSE) up --build --detach --wait
	@$(MAKE) smoke

## down: para a pilha (mantem os volumes)
down:
	@$(COMPOSE) down

## ps: estado dos contentores
ps:
	@$(COMPOSE) ps

## logs: segue os logs da pilha
logs:
	@$(COMPOSE) logs --follow --tail=100

## smoke: curl /healthz de cada servico, validado contra o contrato
smoke:
	@echo "==> /healthz de cada servico"
	@if [ ! -x "$(VENV_PYTHON)" ]; then \
	  echo "    ERRO: $(VENV) nao existe. Corra 'make bootstrap' (instala jsonschema)." >&2; \
	  exit 1; \
	fi
	@$(VENV_PYTHON) tools/healthz_check.py --retries 8 --delay 1.5 $(HEALTHZ_TARGETS)

## semente: uma loja ficticia na pilha de dev, com o perfil `consumidores` de pe (KAM-266)
semente:
	@$(PYTHON) db/semente_dev.py

## psql: abre um psql na base da plataforma (a rede `data` e interna)
psql:
	@$(COMPOSE) exec postgres psql -U "$${POSTGRES_USER:-kamba}" -d "$${POSTGRES_DB:-kamba_platform}"

## queue-cli: abre o cliente da fila (valkey-cli ou redis-cli, conforme D12)
queue-cli:
	@$(COMPOSE) exec queue "$${KAMBA_QUEUE_CLI:-valkey-cli}"

## storage-contrato: contrato do StorageProvider contra um SeaweedFS descartavel (KAM-011)
storage-contrato:
	@# Desde o KAM-335 e o gate 5 que a corre em cada PR (`ci-5`); este alvo
	@# fica para a correr sozinha, a mao. A mesma bateria corre no gate 4 sobre
	@# o fake e sobre um S3 em memoria; aqui corre contra um servidor real,
	@# fixado por digest, e apaga-o no fim.
	@$(PYTHON) infra/storage/contrato.py

# =============================================================================
# Gates de CI (KAM-002)
# =============================================================================
#
# Cada gate e um alvo `ci-<n>`. O workflow do GitHub Actions **so os orquestra**:
# nenhuma logica fica presa a plataforma de CI, e qualquer gate corre a mao,
# localmente, com o mesmo comando que o pipeline usa.
#
# A numeracao e a do §4 do Engineering Standards, e nao se renumera: o gate 11 e
# o gate 11 em toda a documentacao, nos waivers e nos tickets a jusante.
#
# Activos: 1, 2, 3, 4, 9, 11 (KAM-002), 8 (KAM-003), 6 (KAM-004) e 5 (KAM-335,
# ligado pelo fundador a 2026-12-10).
# Fora de ambito: 10 (SAST), 12-18 (KAM-067, KAM-078, KAM-088).

## ci: corre todos os gates activos (KAM-002 e o gate 8 do KAM-003)
ci: ci-1 ci-2 ci-3 ci-3b ci-3c ci-4 ci-5 ci-6 ci-7 ci-8 ci-9 ci-11 ci-waivers
	@echo
	@echo "ci: todos os gates activos estao verdes (1, 2, 3, 3b, 3c, 4, 5, 6, 7, 8, 9, 11)."

## ci-waivers: valida ci/waivers.yaml (prazo, referencia, alcance)
ci-waivers:
	@echo "==> waivers"
	@$(PYTHON) tools/ci_waivers.py --root $(ROOT)

## ci-1: gate 1 — build a partir dos lockfiles
ci-1: doctor
	@echo "==> gate 1: build"
	@# `--frozen-lockfile` e `--ignore-scripts` sao a razao de ser do gate: o build
	@# tem de vir do lockfile e nao executar codigo de terceiros na instalacao.
	@corepack enable
	@pnpm install --frozen-lockfile --ignore-scripts
	@pnpm run build
	@$(MAKE) lock-check

## ci-2: gate 2 — lint, formato e tipos
ci-2:
	@echo "==> gate 2: tipos"
	@pnpm -r run typecheck
	@# `--exigir-intervalo` **so aqui**: esta e a invocacao que e o portao. Sem a
	@# distincao, a guarda apanhava tambem o `lint-arch` que o `make bootstrap`
	@# corre dentro da accao `preparar`, que nao tem as variaveis e corre em
	@# todos os *jobs* que a usam.
	@$(MAKE) lint-arch LINT_ARCH_EXIGIR_INTERVALO=--exigir-intervalo
	@$(MAKE) log-lint
	@$(MAKE) money-lint
	@$(MAKE) env-lint
	@$(MAKE) compose-prod-lint
	@# KAM-428: em aviso, como o ticket pede; tirar o --aviso e decisao do fundador.
	@$(MAKE) paridade PARIDADE_AVISO=--aviso
	@$(MAKE) subprocessadores
	@# Nao ha linter de estilo: os gates de lint sao deste ticket, mas a escolha do
	@# ESLint ficou declarada fora de ambito no KAM-001 (ADR-L001 §8) e nao se
	@# decide aqui por conveniencia. `make ci-2` cobre tipos e arquitectura.

# --- Logs sem conteudo (KAM-068) ----------------------------------------------
#
# Dois alvos, e cada um entra num gate que ja existia em vez de abrir um job:
#
#   log-lint  no gate 2. Nenhum servico escreve fora do logger (`console.*`,
#             `print`, `logging`, stdout). O segundo passo e o canario: as
#             fixtures negativas TEM de falhar, cada uma pela sua regra.
#   x11       no gate 6. E o X-11 da suite cruzada de `docs/tecnica/08` §3.7 e
#             §14: 1 000 chamadas com telefones, NIF, e-mails, texto, tokens,
#             IBAN e referencias passam pelos dois loggers; a saida de Python e
#             a de TypeScript tem de ser IGUAL byte a byte e nao ter achado
#             nenhum. O varrimento prova primeiro que ve os identificadores na
#             entrada (controlo positivo) — sem isso, o zero nao dizia nada.
#
# O padrao do NIF e um parametro (`make x11 X11_NIF='<regex>'`): nenhum
# documento o define, e o ticket manda nao o inventar. Sem ele, o varrimento
# diz em voz alta que o NIF nao e medido por padrao proprio.
#
# So biblioteca padrao do lado Python; do lado Node, o `node` que o gate ja tem.

X11_NIF ?=
X11_DIR := ci/x11

## log-lint: nenhum servico escreve fora do logger (KAM-068)
log-lint:
	@echo "==> log_policy: nenhum servico escreve fora do logger"
	@$(PYTHON) -m log_policy --root $(ROOT) lint
	@$(PYTHON) -m log_policy --root $(ROOT) canario

# --- Dinheiro em inteiros (KAM-052) -------------------------------------------
#
# **Entra no gate 2 e nao abre *job* novo**, pela mesma razao escrita acima para
# o `log-lint`: um *job* novo acrescenta um contexto exigido ao *ruleset* de
# `main`, e isso e alteracao de regra de bloqueio.
#
# O criterio 1 do KAM-052 pede «um *lint* falha o *build* se um montante for
# `number` ou virgula flutuante em qualquer ficheiro de `pay-core`». O tipo
# `Minor = bigint` protege as fronteiras; este passo protege o meio — nada
# impede `Number(valor) / 100` dentro de uma funcao, e e la que o centimo se
# perde (medido: `Math.trunc(parseFloat("1024.09") * 100)` da 102408).
#
# O segundo passo e o canario: as seis fixtures negativas **tem** de falhar,
# cada uma pela sua regra, e as quatro positivas tem de passar. Sem ele, a prova
# de que o lint morde vivia so num `unittest` — e um teste de `lint_refs` esteve
# vermelho em sete PRs com o gate verde.
#
# So biblioteca padrao: corre com o Python do anfitriao, em segundos.

# --- A regra de dois, medida (KAM-039) ----------------------------------------
#
# **NAO ESTA EM NENHUM GATE, e isso e o ponto.** O bloco do KAM-039 pede que o
# CI falhe com `grep > 0` e abaixo de 70% de reuso, e as duas coisas sao
# **regras de bloqueio**: mudam o que impede uma fusao. Nesta casa isso decide-o
# quem as assina, e um *job* novo acrescenta um contexto exigido ao *ruleset* de
# `main` — a mesma fronteira, pela mesma razao que o `log-lint` e o `money-lint`
# escrevem acima. O que este alvo entrega e a **medicao**, correivel a mao e
# pronta a entrar num gate que ja existe no dia em que isso for decidido.
#
# Os dois artefactos vao para `ci/`, que o `.gitignore` cobre: sao medicoes, e
# uma medicao committada afirma um numero que deixa de ser verdade no commit
# seguinte. As regras de contagem estao em `docs/reuse-metric.md`; as fronteiras
# em `ci/regra-de-dois.yaml`.
## reuso: regra de dois (ADR-012) — reaproveitamento >= 70% e nucleo sem excepcoes
reuso:
	@echo "==> regra de dois: metrica de reaproveitamento e criterio (d)"
	@mkdir -p ci
	@# **As duas correm sempre, e o alvo falha no fim.** Em duas receitas
	@# separadas, uma primeira vermelha fazia o `make` parar — e sair com **2**,
	@# que e o codigo que esta casa reserva para «declaracao malformada». Quem o
	@# lesse concluia a coisa errada, e nao via o segundo numero. Achado da
	@# revisao adversarial deste ticket.
	@falhou=0; \
	  (cd tools && $(ROOT)/$(PYTHON) -m reuse_metric --root $(ROOT) \
	    --json $(ROOT)/ci/reuso.json medir) || falhou=1; \
	  (cd tools && $(ROOT)/$(PYTHON) -m reuse_metric --root $(ROOT) \
	    --json $(ROOT)/ci/nucleo.json nucleo) || falhou=1; \
	  exit $$falhou

## money-lint: nenhum montante por `number` nem por virgula flutuante (KAM-052)
money-lint:
	@echo "==> money_lint: dinheiro em unidade menor inteira"
	@$(PYTHON) -m money_lint --root $(ROOT) lint
	@$(PYTHON) -m money_lint --root $(ROOT) canario

# --- Ambientes dev/staging/prod (KAM-075) -------------------------------------
#
# **Entra no gate 2 e nao abre *job* novo**, pela mesma razao escrita acima para
# o `log-lint` e o `money-lint`: um *job* novo acrescenta um contexto exigido ao
# *ruleset* de `main`, e isso e alteracao de regra de bloqueio, que precisa do
# fundador.
#
# Verifica cinco coisas que, antes do KAM-075, so existiam em prosa:
#
#   criterio 1  a matriz de `infra/ENVIRONMENTS.md` bate com os tres `env.yaml`
#   criterio 3  nenhum ambiente aceita restauro de copias de `prod`
#   criterio 4  `kamba_data_class=real` exige referencia de D1 **e** `apd_ref`
#   criterio 5  um segredo de um ambiente nao e referenciado noutro
#   criterio 6  nenhum `.tf` fora de `infra/modules/provider-*/` cria recursos
#
# O criterio 2 (host novo em <= 30 min, mediana de 3 execucoes) **nao esta aqui
# e nao foi medido**: nao se mede por leitura de ficheiros, e nao houve conta
# nem fornecedor para o medir — `infra/README.md` §5.
#
# O segundo passo e o canario, e aqui e **por mutacao e nao por fixtures**, ao
# contrario do `log-lint` e do `money-lint`. A razao esta escrita em
# `tools/env_lint/canario.py`: as regras sao sobre relacoes entre tres
# ambientes e uma tabela, pelo que uma fixture por regra era uma copia da
# arvore inteira — e dezenove copias divergem da arvore real sem aviso.
#
# So biblioteca padrao: corre com o Python do anfitriao, em segundos.

## env-lint: a matriz de ambientes bate com a configuracao (KAM-075)
env-lint:
	@echo "==> env_lint: ambientes dev/staging/prod"
	@$(PYTHON) -m env_lint --root $(ROOT) lint
	@$(PYTHON) -m env_lint --root $(ROOT) canario

# --- Compose de producao do conjunto reduzido (KAM-076) -----------------------
#
# **Entra no gate 2 e nao abre *job* novo**, pela mesma razao escrita acima para
# o `log-lint`, o `money-lint` e o `env-lint`: um *job* novo acrescenta um
# contexto exigido ao *ruleset* de `main`, e isso e alteracao de regra de
# bloqueio, que precisa do fundador. (Ha uma recomendacao escrita sobre isso em
# `docs/evidencia/KAM-076.md` §7, com a medicao; a decisao nao e deste ticket.)
#
# Tres passos, e cada um verifica uma coisa diferente:
#
#   lint     os criterios 1, 2, 4, 5 e 8 do bloco, por leitura: o conjunto
#            exacto nos dois sentidos, a *denylist* dos seis nomes, as imagens
#            por digest, as quatro redes e quem esta em cada uma, o
#            endurecimento e a soma dos limites, as replicas e o `/healthz`, as
#            portas, e as *flags* de edicao paga.
#   gerar    a configuracao do proxy de saida e **gerada** da allowlist e
#            versionada (como o `llm/litellm.config.yaml` o e de
#            `llm/aliases.yaml`). `--verificar` falha se divergir: a allowlist
#            deixa de poder discordar da configuracao que a aplica.
#   canario  a prova de que o lint morde, por **mutacao da arvore real** e nao
#            por fixtures — a razao esta em `tools/compose_prod/canario.py`.
#            Trinta e quatro casos; cada um exige o achado da sua regra e **so**
#            esse, e nenhuma regra pode ficar sem caso.
#
# O criterio 3 (egress *default-deny* com dez destinos) **nao esta aqui**: uma
# rota nao se le num ficheiro. Esse e o `compose-prod-egress`, no gate 6, que
# levanta o proxy a serio.
#
# So biblioteca padrao: corre com o Python do anfitriao, em segundos.

## compose-prod-lint: o contrato do compose de producao (KAM-076)
compose-prod-lint:
	@echo "==> compose_prod: conjunto reduzido, redes, endurecimento e limites"
	@$(PYTHON) -m compose_prod --root $(ROOT) lint
	@$(PYTHON) -m compose_prod --root $(ROOT) gerar --verificar
	@$(PYTHON) -m compose_prod --root $(ROOT) canario

# --- A paridade entre staging e producao (KAM-428) ----------------------------
#
# Compara o que os dois ambientes dizem que corre (servicos, redes, variaveis, subscricoes,
# jobs e rotas) e falha com o que o `infra/paridade.yaml` nao explica. A mao sai com 1; no
# gate 2 entra com `--aviso`. So biblioteca padrao.

## paridade: o que difere entre staging e producao e nao esta explicado (KAM-428)
paridade:
	@echo "==> paridade: staging e producao"
	@$(PYTHON) -m paridade --root $(ROOT) check $(PARIDADE_AVISO)

## abertura: o que se liga em producao para a primeira loja, por ordem (LIGAR=a,b confere uma combinacao; KAM-594)
abertura:
	@$(PYTHON) -m paridade --root $(ROOT) abertura $(if $(LIGAR),--ligar $(LIGAR))

## pagina-publica: escreve a pagina /privacidade de producao do texto aprovado em gov/contratos (KAM-593)
pagina-publica:
	@cd $(ROOT)/tools && $(PYTHON) -m pagina_publica --root .. gerar && $(PYTHON) -m k3s_staging --root .. gerar

## paridade-tabela: tudo o que staging tem, e se producao tem (KAM-428)
paridade-tabela:
	@$(PYTHON) -m paridade --root $(ROOT) tabela

# --- Observabilidade: cardinalidade e runbooks (KAM-080) ----------------------
#
# **ESTES DOIS ALVOS NAO ESTAO EM NENHUM `ci-*`, E ISSO E DELIBERADO.**
#
# O criterio 3 do KAM-080 escreve «o CI falha». O ticket entrega o *lint* e a
# medicao de que ele morde, e **para ai**: ligar uma verificacao que trava
# fusoes e alteracao de **regra de bloqueio**, e isso e decisao do fundador.
#
# Vale pelos dois caminhos, e o segundo e o que parece inofensivo:
#
#   1. um *job* novo no `.github/workflows/ci.yaml` acrescenta um **contexto
#      exigido** ao *ruleset* da `main`, e teria de entrar no `esperados=12`
#      escrito a mao da porta final;
#   2. uma linha dentro do `ci-2` — o caminho que o `log-lint` e o `money-lint`
#      usaram — **nao** cria contexto novo, mas muda o **critério** de um portao
#      que ja bloqueia: a partir desse momento o gate 2 reprova arvores que
#      antes aprovava. E a mesma fronteira, por outra porta.
#
# Para ligar, quando essa decisao for tomada, e **uma linha** no `ci-2` acima,
# ao lado do `@$(MAKE) log-lint`:
#
#     @$(MAKE) obs-lint
#
# Nada mais: o alvo ja corre o *lint* e o canario, pela ordem certa.

## bloco-lint: coerencia interna de um bloco de ticket (KAM-183)
#
# **NAO esta ligado a portao nenhum, e e deliberado.** As duas superficies de um
# bloco — a lista de caixas e a coluna `Estado` da tabela de verificacao — podem
# discordar, e nenhum dos onze *jobs* de gate as compara. Este alvo compara-as.
#
# Ligar uma verificacao que trava fusoes e **alteracao de regra de bloqueio**,
# pelos dois caminhos que esta casa ja conhece: um *job* novo acrescenta contexto
# exigido ao *ruleset* de `main` e ao agregador «gates do KAM-002»; e uma linha
# num alvo que **ja corre** muda o **criterio** de um portao que ja bloqueia — a
# partir desse momento ele reprova arvores que antes aprovava. E a fronteira que
# o KAM-080 respeitou ao entregar o `obs_lint` sem portao.
#
# Para ligar, quando essa decisao for tomada, e **uma linha** no `ci-3`:
#
#     @$(PYTHON) -m lint_bloco --root $(ROOT) check
#
# Nada mais: este alvo ja corre o *lint* e o canario, pela ordem certa. A razao,
# a medicao e o credor estao em `docs/lint-bloco.md` §7.
bloco-lint:
	@echo "==> lint_bloco: as duas superficies de cada bloco de ticket"
	@$(PYTHON) -m lint_bloco --root $(ROOT) check
	@$(PYTHON) -m lint_bloco --root $(ROOT) canario

## subprocessadores: o inventario e os tres ficheiros gerados dele (KAM-069 e KAM-513)
#
# Entra no gate 2 e **nao num job novo**, pela decisao que o `log-lint` do
# KAM-068 e o `bloco-lint` do KAM-183 ja escreveram: um job novo acrescenta um
# contexto exigido ao *ruleset* de `main`, e isso e alteracao de regra de
# bloqueio, que e decisao do fundador.
#
# O `--check` nao escreve: falha se a lista publica de subprocessadores ou o
# mapa de tratamentos divergirem de `gov/subprocessadores.yaml`. E o mesmo
# desenho do `dict_export --check` do gate 3b, e pela mesma razao — dois
# documentos gerados que alguem edite a mao passam a descrever um sistema que
# nao existe, e a lista publica e um compromisso com titulares de dados. O
# terceiro e o `mapa.gerado.ts`, a versao aprovada que a activacao das lojas le.
subprocessadores:
	@echo "==> subprocessadores: inventario, lista publica e mapa de tratamentos"
	@$(PYTHON) -m subprocessadores --root $(ROOT) --check

## obs-lint: cardinalidade de etiquetas e runbooks dos alertas (KAM-080)
obs-lint:
	@echo "==> obs_lint: cardinalidade de etiquetas e runbooks dos alertas"
	@$(PYTHON) -m obs_lint --root $(ROOT) lint
	@$(PYTHON) -m obs_lint --root $(ROOT) canario

## obs-promtool: valida as regras de alerta com o promtool (KAM-080)
#
# **Dois passos, e o segundo e o que importa.** O `check rules` le a sintaxe; o
# `test rules` corre as regras contra series sinteticas e confronta o que elas
# fazem com o que deviam fazer.
#
# A razao de haver o segundo foi medida: a primeira versao do `kamba.yml` passou
# o `check rules` com **tres** alertas que nunca disparavam (contadores que
# nascem a 1, que o `increase` nao ve subir) e **um** que nunca resolvia (um
# *gauge* que fica alto para sempre). Uma expressao PromQL sintacticamente
# valida que nunca produz resultado e indistinguivel de uma que funciona, se so
# se verificar a sintaxe — e o `obs_lint` tambem nao a apanha, porque verifica
# etiquetas e runbooks e nao semantica temporal.
obs-promtool:
	@echo "==> promtool: regras de alerta"
	@# Precisa de Docker. O `promtool` vem **dentro** da imagem do Prometheus
	@# que o compose ja fixa por *digest*, pelo que nao ha dependencia nova nem
	@# entrada nova no SBOM: e o mesmo binario que vai avaliar as regras em
	@# producao, e validar com outra versao era validar outra coisa.
	@#
	@# O `digest` esta aqui **literal** e nao numa variavel, e nao e repeticao
	@# por desleixo: o `tools/supply_chain/imagens.py` le esta linha como
	@# **texto** e exige nela uma imagem com digest registado em
	@# `ci/supply-chain/imagens.yaml`. Com `$$(VARIAVEL)` ele ve a variavel e
	@# nao o digest, e o achado `lancador-nao-declarado` e o correcto: um
	@# lancador que se resolve em tempo de execucao nao e um lancador fixado.
	@command -v docker >/dev/null 2>&1 || { \
	  echo "    ERRO: a validacao das regras precisa do Docker." >&2; \
	  exit 1; }
	@# **Tudo numa linha**, imagem e digest incluidos. O `imagens.py` le linha a
	@# linha: com o `docker run` numa e a imagem na continuacao, ele ve um
	@# lancador sem digest e o achado `lancador-nao-declarado` esta certo. E a
	@# mesma forma do lancador do `mermaid_lint` neste ficheiro.
	@# **Os cinco ficheiros de regras numa chamada** (o `kamba-trust.yml` do
	@# KAM-200 e o quarto, o `kamba-offboarding.yml` do KAM-210 o quinto), e
	@# nao um alvo por ficheiro:
	@# o `promtool` aceita varios caminhos e e preciso que aceite, porque um
	@# ficheiro de regras novo que ninguem acrescente aqui fica **sem validacao
	@# nenhuma** e o `check rules` continua a dizer SUCCESS sobre os outros. Um
	@# glob nao serve: ele expandia-se no *host* e os caminhos tem de ser os de
	@# dentro do contentor (`/w/...`).
	@docker run --rm --entrypoint promtool -v "$(ROOT)":/w prom/prometheus:v3.7.3@sha256:49214755b6153f90a597adcbff0252cc61069f8ab69ce8411285cd4a560e8038 check rules /w/infra/compose/prometheus/regras/kamba.yml /w/infra/compose/prometheus/regras/kamba-slo.yml /w/infra/compose/prometheus/regras/kamba-manutencao.yml /w/infra/compose/prometheus/regras/kamba-trust.yml /w/infra/compose/prometheus/regras/kamba-offboarding.yml /w/infra/compose/prometheus/regras/kamba-copia.yml /w/infra/compose/prometheus/regras/kamba-mensalidade.yml
	@echo "==> promtool: comportamento das regras (o que o check rules nao ve)"
	@# **Sete ficheiros de ensaio, e cada um com o seu `evaluation_interval`.**
	@# (O sexto e o `kamba_trust_test.yml`, do KAM-200; o setimo o
	@# `kamba_offboarding_test.yml`, do KAM-210.)
	@# E por isso que sao varios e nao um: o `evaluation_interval` e por
	@# ficheiro, e a janela de 30 dias do orcamento precisa de uma cadencia
	@# grossa (30 min) enquanto as fronteiras dos alertas de *burn rate*
	@# precisam de uma fina (1 min). Sao requisitos incompativeis no mesmo
	@# ficheiro. A razao esta por extenso no cabecalho de cada um.
	@#
	@# O `kamba_slo_producao_test.yml` e o unico que carrega os **dois**
	@# ficheiros de regras de producao ao mesmo tempo, e existe porque sem ele o
	@# `kamba-manutencao.yml` nao estava sob ensaio nenhum: po-lo a `vector(1)`
	@# isentava toda a indisponibilidade nocturna e os outros ensaios ficavam
	@# verdes. Medido pela revisao adversarial do KAM-082.
	@docker run --rm --entrypoint promtool -v "$(ROOT)":/w prom/prometheus:v3.7.3@sha256:49214755b6153f90a597adcbff0252cc61069f8ab69ce8411285cd4a560e8038 test rules /w/infra/compose/prometheus/regras/testes/kamba_test.yml /w/infra/compose/prometheus/regras/testes/kamba_slo_test.yml /w/infra/compose/prometheus/regras/testes/kamba_slo_burn_test.yml /w/infra/compose/prometheus/regras/testes/kamba_manutencao_test.yml /w/infra/compose/prometheus/regras/testes/kamba_slo_producao_test.yml /w/infra/compose/prometheus/regras/testes/kamba_trust_test.yml /w/infra/compose/prometheus/regras/testes/kamba_offboarding_test.yml /w/infra/compose/prometheus/regras/testes/kamba_copia_test.yml /w/infra/compose/prometheus/regras/testes/kamba_particoes_test.yml /w/infra/compose/prometheus/regras/testes/kamba_mensalidade_test.yml

## compose-prod-egress: egress default-deny com dez destinos reais (KAM-076)
compose-prod-egress:
	@echo "==> compose_prod: egress default-deny, 10 destinos (criterio 3)"
	@# Precisa de Docker: levanta o `proxy-saida` do **proprio** compose de
	@# producao, com as quatro redes de verdade, e poe duas sondas — uma em
	@# `data`, outra em `app`. Mede o **veredicto do proxy** e nao se o destino
	@# responde, para que o guiao nao fique vermelho num runner sem saida para a
	@# Internet; a razao esta em `tools/compose_prod/egress_dez.py`.
	@command -v docker >/dev/null 2>&1 || { \
	  echo "    ERRO: o guiao dos dez destinos precisa do Docker." >&2; \
	  exit 1; }
	@$(PYTHON) -m compose_prod --root $(ROOT) egress-dez

## compose-prod-inspeccao: o `docker inspect` de prod sem valores de segredo (KAM-260)
compose-prod-inspeccao:
	@echo "==> compose_prod: docker inspect dos servicos de prod, com segredos de teste"
	@# Precisa de Docker: cria os contentores de **todos** os servicos do compose
	@# de producao, com uma imagem substituta e valores de teste gerados na hora,
	@# e falha se algum valor aparecer no `docker inspect` (ADR-L002) ou se algum
	@# segredo declarado nao chegar ao processo pelo lancador. Depois o canario
	@# planta valores onde o ADR-L002 nao os admite e exige que sejam apanhados.
	@# A razao de cada escolha esta em `tools/compose_prod/inspeccao.py`.
	@command -v docker >/dev/null 2>&1 || { 	  echo "    ERRO: o ensaio do docker inspect precisa do Docker." >&2; 	  exit 1; }
	@$(PYTHON) -m compose_prod --root $(ROOT) inspeccao
	@$(PYTHON) -m compose_prod --root $(ROOT) inspeccao --canario

## isolamento-a-seco: KAM-066 — enumeracao, cobertura de casos e lint do SET LOCAL
#
# O passo do *gate* 6 que **nao** precisa de base de dados, nem de `node`, nem
# de rede. Quatro verificacoes, por ordem de custo, e a primeira que falhar
# para:
#
#   1 enumeracao   as quatro superficies do criterio 2 — rotas, tools do REG,
#                  filas BullMQ, consumidores EVT —, com o sentinela da casa:
#                  um tipo que fique a zero diz-se em vez de passar por conforme
#   2 cobertura    todo o item enumerado tem caso registado ou dispensa escrita;
#                  nenhum caso e nenhuma dispensa esta morta
#   3 lint         nenhum `SET app.tenant_id` sobrevive a transaccao, incluindo
#                  o `is_local` que vem por parametro (e e esse que apanha o
#                  unico sitio real deste conjunto)
#   4 casos        os que nao precisam de nada: os dois contratos de fila
#
# Corre com o `$(PYTHON)` do anfitriao e nao com o do *venv*: so usa a
# biblioteca padrao e o `tools/kamba_yaml.py`, e e isso que o deixa correr
# antes de qualquer instalacao — a mesma razao do `lint_arch`.
isolamento-a-seco:
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from isolamento.cli import main; sys.exit(main(['--root', '$(ROOT)']))"

## x11: X-11 — 1 030 fixtures com dados pessoais pelos dois loggers, 0 achados
x11:
	@echo "==> X-11: logs sem identificadores (1 000 fixtures de canarios e 30 de forma, Python e TypeScript)"
	@command -v node >/dev/null 2>&1 || { echo "    ERRO: o X-11 precisa do node para o logger em TypeScript." >&2; exit 1; }
	@rm -rf $(X11_DIR) && mkdir -p $(X11_DIR)
	@$(PYTHON) -m log_policy fixtures --saida $(X11_DIR)/fixtures.json
	@$(PYTHON) -m log_policy conduzir $(X11_DIR)/fixtures.json --saida $(X11_DIR)/py.log --contadores $(X11_DIR)/py.contadores.json --ponte $(X11_DIR)/py.ponte.log
	@node packages/core-ts/tests/x11_conduzir.ts $(X11_DIR)/fixtures.json $(X11_DIR)/ts.log $(X11_DIR)/ts.contadores.json
	@$(PYTHON) -m log_policy iguais $(X11_DIR)/py.log $(X11_DIR)/ts.log
	@$(PYTHON) -m log_policy iguais $(X11_DIR)/py.contadores.json $(X11_DIR)/ts.contadores.json
	@$(PYTHON) -m log_policy x11 --fixtures $(X11_DIR)/fixtures.json --linhas-esperadas 1030 $(if $(X11_NIF),--nif-padrao '$(X11_NIF)') $(X11_DIR)/py.log $(X11_DIR)/ts.log
	@$(PYTHON) -m log_policy x11 --fixtures $(X11_DIR)/fixtures.json $(if $(X11_NIF),--nif-padrao '$(X11_NIF)') $(X11_DIR)/py.ponte.log

## ci-3: gate 3 — referencias cruzadas, caminhos de handoff e contagens
#
# Tres passos, e cada um le uma coisa diferente do mesmo conjunto:
#
#  1. `lint_refs` le **identificadores** (KAM, ADR, D#) em todo o conjunto.
#  2. `lint_handoff` le **caminhos**, e so dentro dos blocos
#     `### Handoff para Claude Code`, onde a regra e outra: o executor corre
#     na raiz do repositorio, pelo que ali os caminhos sao relativos a raiz
#     (specs/01_Engineering_Standards_e_Handoff.md §5, KAM-145). Fora desses
#     blocos vale a convencao do KAM-128 e o `lint_handoff` nao a le.
#  3. `lint_contagens` le **contagens em prosa** («N tickets», «N ADRs»,
#     «N epics») e confronta cada uma com a fonte que a conta (KAM-158).
#     Nao le zonas de historia — uma linha de «Controlo de versoes» e uma
#     seccao de verificacao registam o que era verdade **entao**.
#
# Entra aqui, e nao como gate novo, de proposito: um gate novo acrescentaria
# um contexto exigido ao ruleset de `main` — alteracao de regra de bloqueio,
# que nao e deste ticket. Assim a convencao passa a ser verificada por
# maquina sem mexer nos sete contextos.
ci-3:
	@echo "==> gate 3: referencias cruzadas"
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from lint_refs.cli import main; sys.exit(main(['--root', '$(ROOT)', 'check']))"
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from lint_handoff.cli import main; sys.exit(main(['--root', '$(ROOT)', 'check']))"
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from lint_contagens.cli import main; sys.exit(main(['--root', '$(ROOT)', 'check']))"

# --- Gate 3b: nomes canonicos (KAM-111) --------------------------------------
#
# Tres passos, e os tres contam:
#
#   1. `canon/dicionario.yaml` corresponde ao §3 do dicionario. A fonte da
#      verdade e o Markdown; um YAML editado a mao, ou um Markdown alterado sem
#      regenerar, falha aqui.
#   2. As quatro superficies (migracoes, schemas de evento, registo e
#      `docs/tecnica/`) so usam nomes do dicionario ou de `canon/extensoes.yaml`.
#   3. O canario: as fixtures negativas TEM de falhar com a mensagem esperada e
#      as positivas tem de passar. Sem este passo, a prova de que o lint morde
#      vivia so num `unittest` — e as superficies `eventos` e `registo` estao
#      hoje vazias, pelo que o passo 2 passa nelas sem ter lido nada.
#
# So biblioteca padrao: corre antes de qualquer instalacao, como o gate 3.

## ci-3b: gate 3b — nomes canonicos (dicionario §3; KAM-111)
ci-3b:
	@echo "==> gate 3b: nomes canonicos"
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from dict_export.cli import main; sys.exit(main(['--root', '$(ROOT)', '--check']))"
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from canon_lint.cli import main; sys.exit(main(['--root', '$(ROOT)', 'check']))"
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from canon_lint.cli import main; sys.exit(main(['--root', '$(ROOT)', 'canario']))"

## mermaid: passa os diagramas Mermaid do conjunto por um parser (KAM-140)
#
# Nao e gate: nao ha *job* que o corra, e isso esta registado em docs/ci.md §7.
# Corre `mermaid.parse` a serio — nao uma heuristica sobre o texto. A regra do
# conjunto e que «escreve-los sem acentos nos IDs nao prova que compilam», e
# ate ao KAM-140 o unico parse alguma vez feito foi a mao, num navegador.
#
# Precisa de Docker e de rede na primeira execucao. O `mermaid` **nao** e
# dependencia do repositorio de proposito: traz uma arvore grande de terceiros
# que iria para o SBOM e para o veredicto de licencas do gate 11, para uma
# ferramenta que nao vai para producao. Corre num contentor descartavel, com a
# imagem do `.node-version` fixada por digest — o padrao que o
# `db/tests_eventos/node.py` ja usa, e pela mesma razao: nao ha Node no *host*.
mermaid:
	@echo "==> diagramas Mermaid"
	@command -v docker >/dev/null 2>&1 || { echo "    ERRO: este alvo precisa de Docker." >&2; exit 2; }
	@# Tudo numa so receita, e o intermedio num temporario e nao em `ci/`: numa
	@# versao anterior, uma cerca por fechar fazia a extraccao sair com 2 e o
	@# `rm` da linha seguinte nunca corria — ficava lixo por versionar dentro do
	@# repositorio. O `trap` so vale dentro da shell que o declara, pelo que as
	@# duas metades tem de partilhar a mesma.
	@#
	@# E o `verificar.mjs` e copiado para junto do `node_modules`: o `NODE_PATH`
	@# **nao** vale para `import` de ESM, e correr o ficheiro de `/lint` deixa a
	@# resolucao a subir uma arvore que nao tem os pacotes (`ERR_MODULE_NOT_FOUND`).
	@blocos="$$(mktemp)"; trap 'rm -f "$$blocos"' EXIT INT TERM; \
	 $(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from mermaid_lint.extrair import main; sys.exit(main(['--root', '$(ROOT)']))" > "$$blocos" && \
	 docker run --rm -i -v "$(ROOT)/tools/mermaid_lint:/lint:ro" node:24.21.0-trixie-slim@sha256:173f125896c3b47ddf056734c7ea789d04595a6a08769a8f78e0df642781fb66 sh -c 'cp -r /lint /tmp/m && cd /tmp/m && npm ci --silent --no-audit --no-fund --ignore-scripts >/dev/null 2>&1 && node /tmp/m/verificar.mjs' < "$$blocos"

# --- Gate 3c: coerencia do backlog mestre com os epics (KAM-138) -------------
#
# Um passo so, e le tres superficies do mesmo backlog: a linha do ticket no
# `specs/INDICE.md` §4, o bloco `## KAM-NNN — ` (em `specs/tickets/` no EPIC-01,
# dentro do ficheiro nos outros dez), e a «Tabela Resumo de Tickets» do §3 de
# cada epic. Compara os campos, os orfaos nos dois sentidos, a reciprocidade
# `Dependencias`<->`Bloqueia`, os ciclos, as inversoes de prioridade e de fase,
# as contagens derivadas e o «Controlo de versoes» de cada documento.
#
# **Porque e gate novo e nao um quarto passo do `ci-3`**, ao contrario do que o
# `lint_handoff` e o `lint_contagens` fizeram. A razao e a mesma que separou o
# 3b do 3: o `ci-3` varre a arvore toda a procura de **citacoes**, e este le as
# **tabelas** de `specs/`. Juntos, a mensagem de falha deixava de dizer qual dos
# dois gates falhou.
#
# O *job* entra nos `needs` de `gates do KAM-002` e **nao** nos
# `required_status_checks` de `.github/rulesets/main.json`, pela mesma razao do
# 3b (lacuna 17 de `docs/ci.md` §7): esse ficheiro e um espelho do que a API do
# GitHub tem e nao e aplicado por nada, pelo que escrever la um contexto que o
# *ruleset* nao tem torna-o falso. Por este caminho o gate bloqueia o merge na
# mesma, porque `gates do KAM-002` e que e o *required check*.
#
# So biblioteca padrao: corre antes de qualquer instalacao, como o 3 e o 3b.

## ci-3c: gate 3c — coerencia do backlog (mestre <-> epics; KAM-138)
ci-3c:
	@echo "==> gate 3c: coerencia do backlog"
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from lint_backlog.cli import main; sys.exit(main(['--root', '$(ROOT)', 'check']))"
	@# G3 e G4 (KAM-348, KAM-349): uma semana em aviso, decisao do fundador de 2026-12-14; tirar o --aviso e dele.
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from lint_backlog.staging import main; sys.exit(main(['--root', '$(ROOT)', '--aviso']))"
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from lint_backlog.dividas import main; sys.exit(main(['--root', '$(ROOT)', '--aviso']))"
	@# E4 (KAM-352): ids de contador, registo dos textos, palavras com dois sentidos e recusas sem
	@# registo. Uma semana em aviso, decisao do fundador de 2026-12-14; tirar o --aviso e dele. O canario bloqueia.
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from lint_cliente.cli import main; sys.exit(main(['--root', '$(ROOT)', 'check', '--aviso']))"
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from lint_cliente.cli import main; sys.exit(main(['--root', '$(ROOT)', 'canario']))"

## chatwoot-spike: o spike do L7 (KAM-019) contra um Chatwoot 4.18 real
chatwoot-spike:
	@echo "==> spike do L7: o token do agent bot passa pending -> open?"
	@# Nao e um gate e nao esta no `ci`: e uma **medicao** que o criterio 8 do
	@# KAM-019 pede por escrito, com o resultado em
	@# `docs/evidencia/KAM-019-bot-open.md`. Levanta um Chatwoot descartavel com
	@# dados sinteticos, fixado por digest, mede, escreve e apaga tudo.
	@#
	@# O primeiro arranque corre as migracoes do Rails e leva minutos. O script
	@# sai com 0 mesmo quando nao conclui: quem decide se a caixa do criterio se
	@# marca e quem le a evidencia, nao o codigo de saida.
	@command -v docker >/dev/null 2>&1 || { 	  echo "    ERRO: o spike precisa do Docker." >&2; exit 1; }
	@if [ -x "$(VENV_PYTHON)" ]; then PY="$(VENV_PYTHON)"; else PY="$(PYTHON)"; fi; 	  "$$PY" infra/chatwoot/spike.py

## canon-lint: o gate 3b pelo nome que o ticket lhe da (igual a ci-3b)
canon-lint: ci-3b

## backlog-sync: reescreve as contagens copiadas do §4 do specs/INDICE.md (§1, §3.1,
## TOTAL, README, prosa do EPIC-07); o gate 3c pede-o quando divergem (KAM-419)
backlog-sync:
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from lint_backlog.cli import main; sys.exit(main(['--root', '$(ROOT)', 'sync']))"

## dict-export: regenera canon/dicionario.yaml a partir do dicionario (§3)
dict-export:
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from dict_export.cli import main; sys.exit(main(['--root', '$(ROOT)']))"

## ci-4: gate 4 — testes unitarios e cobertura
#
# O `ordem-dos-ensaios` (KAM-173) entra aqui como pre-requisito e **nao como
# job novo** no `.github/workflows/ci.yaml`: um job novo acrescenta um contexto
# exigido ao *ruleset* de `main`, e isso e alteracao de regra de bloqueio, que
# e decisao do fundador. E a mesma forma com que o `log-lint` entrou no gate 2
# e o X-11 no gate 6.
#
# **Corre ao mesmo tempo que o `coverage-python` (KAM-311)**, e nao depois: o
# `check` corre ele proprio as duas ordens e nao le nada do que o
# `coverage-python` produz. A serie custava os seus ~467 s ao gate. O
# `ordem-dos-ensaios` vai para segundo plano com o registo em ficheiro, para nao
# se intercalar com o do `coverage-python`, que corre a vista; o `wait` espera
# pelos dois mesmo quando um falha, e o registo do `ordem-dos-ensaios` e impresso
# a seguir. Um vermelho de qualquer um falha o alvo, e o `coverage_gate` so corre
# com os dois verdes. O que as suites escrevem fora de um temporario, e porque
# nao se pisam, esta no docs/ci.md §3.
#
# **O `trap` existe porque o `&` numa shell nao interactiva ignora o SIGINT e o
# SIGQUIT** no filho: um Ctrl-C matava o `coverage-python` e deixava o
# `ordem-dos-ensaios` orfao, a correr minutos e a escrever no mesmo registo da
# corrida seguinte. Num INT, TERM ou HUP, a receita manda TERM ao grupo inteiro,
# que o filho nao ignora (achado da revisao adversarial do KAM-311).
ci-4: coverage-node
	@mkdir -p ci/coverage
	@trap 'trap - INT TERM HUP; kill -TERM 0 2>/dev/null; exit 130' INT TERM HUP; \
	  registo="$(ROOT)/ci/coverage/ordem-dos-ensaios.log"; \
	  registo_fabrica="$(ROOT)/ci/coverage/suites-da-fabrica.log"; \
	  $(MAKE) ordem-dos-ensaios >"$$registo" 2>&1 & ordem=$$!; \
	  $(MAKE) suites-da-fabrica >"$$registo_fabrica" 2>&1 & fabrica=$$!; \
	  cobertura=0; $(MAKE) coverage-python || cobertura=$$?; \
	  estado_ordem=0; wait $$ordem || estado_ordem=$$?; \
	  estado_fabrica=0; wait $$fabrica || estado_fabrica=$$?; \
	  cat "$$registo"; \
	  if [ "$$estado_ordem" != "0" ]; then \
	    echo "    FALHA: ordem-dos-ensaios (codigo $$estado_ordem)" >&2; \
	  else \
	    rm -f "$$registo"; \
	  fi; \
	  cat "$$registo_fabrica"; \
	  if [ "$$estado_fabrica" != "0" ]; then \
	    echo "    FALHA: suites-da-fabrica (codigo $$estado_fabrica)" >&2; \
	  else \
	    rm -f "$$registo_fabrica"; \
	  fi; \
	  if [ "$$cobertura" != "0" ] || [ "$$estado_ordem" != "0" ] || [ "$$estado_fabrica" != "0" ]; then exit 1; fi
	@echo "==> gate 4: cobertura contra ci/thresholds.yaml"
	@if [ -x "$(VENV_PYTHON)" ]; then PY="$(VENV_PYTHON)"; else PY="$(PYTHON)"; fi; \
	  "$$PY" tools/coverage_gate.py --root $(ROOT)

# --- Gate 4 em partes (KAM-418) ----------------------------------------------
#
# O CI corre o gate 4 em cinco *jobs* paralelos, um por parte, e junta-os num
# sexto, o que tem o nome do contexto exigido («gate 4 — unit e cobertura»):
#
#   curtas     a cobertura Node, as suites da fabrica e as suites de `tools/`
#              que nao sao longas nem sozinhas
#   longas     `$(SUITES_LONGAS)`, em paralelo uma com a outra
#   sozinhas   `$(SUITES_SOZINHAS)`, pela contencao (KAM-305)
#   libs-agr   a cobertura do `libs/py-core` e do AGR
#   ordem      o `ordem-dos-ensaios` (KAM-173), sem `coverage`, como sempre
#
# O `ci-4-limiar` junta os dados de cobertura das tres partes de `tools/` num so
# `python-tools.lcov` e corre o `coverage_gate` sobre o **total**, contra o mesmo
# `ci/thresholds.yaml`. O `make ci-4` local continua a correr tudo num so passo.
# Nenhum ensaio saiu e nenhum criterio mudou: preso em
# `tools/lint_arch/tests/test_ci_gates_paralelos.py`.
PARTES4 := curtas longas sozinhas libs-agr ordem
SUITES_CURTAS = $(filter-out $(SUITES_SOZINHAS) $(SUITES_LONGAS),$(SUITES_DE_TOOLS))
# O fim de uma parte de `tools/`: os dados combinados ficam para o `ci-4-limiar`,
# o LCOV parcial apaga-se (so o do total pode chegar ao `coverage_gate`), e a
# lista das suites verdes fica escrita para o limiar conferir a uniao.
ARRUMA_PARTE4 = mv tools/.coverage ci/coverage/dados-tools-$(1).cov && rm -f ci/coverage/python-tools.lcov && for s in $(2); do echo "$$s"; done >ci/coverage/suites-$(1).txt

## ci-4-curtas: gate 4 no CI — Node, fabrica e as suites curtas de tools/ (KAM-418)
ci-4-curtas: coverage-node
	@$(MAKE) suites-da-fabrica
	@$(MAKE) coverage-python PARTE_PY=tools SUITES_DE_TOOLS="$(SUITES_CURTAS)"
	@$(call ARRUMA_PARTE4,curtas,$(SUITES_CURTAS))

## ci-4-longas: gate 4 no CI — as suites longas de tools/ (KAM-418)
ci-4-longas:
	@$(MAKE) coverage-python PARTE_PY=tools SUITES_DE_TOOLS="$(SUITES_LONGAS)"
	@$(call ARRUMA_PARTE4,longas,$(SUITES_LONGAS))

## ci-4-sozinhas: gate 4 no CI — as suites que correm sozinhas (KAM-418)
ci-4-sozinhas:
	@$(MAKE) coverage-python PARTE_PY=tools SUITES_DE_TOOLS="$(SUITES_SOZINHAS)"
	@$(call ARRUMA_PARTE4,sozinhas,$(SUITES_SOZINHAS))

## ci-4-libs-agr: gate 4 no CI — a cobertura do libs/py-core e do AGR (KAM-418)
ci-4-libs-agr:
	@$(MAKE) coverage-python PARTE_PY=libs-agr

## ci-4-ordem: gate 4 no CI — as duas ordens dos ensaios (KAM-418)
ci-4-ordem:
	@$(MAKE) ordem-dos-ensaios

## ci-4-limiar: gate 4 no CI — junta as partes e confere o limiar do total (KAM-418)
# Corre depois das cinco partes, com os `ci/coverage/` delas juntos. Antes do
# limiar, fail-closed: toda a suite de `tools/` que a descoberta ve tem de vir na
# lista de uma parte, e cada LCOV que o `ci-4` produziria tem de estar presente.
# O `grep` le os ficheiros e nao um `cat |`: com o `pipefail` deste Makefile, o
# SIGPIPE do `cat` quando o `grep -q` sai cedo dava a suite por ausente.
ci-4-limiar: exige-suites
	@echo "==> gate 4: as partes juntam-se (KAM-418)"
	@falta=""; \
	for suite in $(SUITES_DE_TOOLS); do \
	  grep -qxF "$$suite" ci/coverage/suites-*.txt 2>/dev/null || falta="$$falta $$suite"; \
	done; \
	for f in python-libs python-services-agr $(foreach p,$(PACOTES_NODE),node-$(subst /,-,$(p))); do \
	  [ -s "ci/coverage/$$f.lcov" ] || falta="$$falta $$f.lcov"; \
	done; \
	if [ -n "$$falta" ]; then echo "    ERRO: nenhuma parte trouxe:$$falta" >&2; exit 1; fi
	@cd tools && $(ROOT)/$(VENV_PYTHON) -m coverage combine --quiet $(ROOT)/ci/coverage/dados-tools-*.cov \
	  && $(ROOT)/$(VENV_PYTHON) -m coverage lcov -o $(ROOT)/ci/coverage/python-tools.lcov --quiet
	@echo "==> gate 4: cobertura contra ci/thresholds.yaml"
	@$(VENV_PYTHON) tools/coverage_gate.py --root $(ROOT)

## ordem-dos-ensaios: nenhuma suite passa pela ordem de carregamento (KAM-173)
#
# Duas metades, e a segunda e que faz dele portao:
#
#   canario   duas fixtures — uma **tem** de ficar vermelha na ordem inversa, e
#             a outra **tem** de ficar verde nas duas. Sem a segunda, um
#             verificador que declarasse tudo dependente da ordem passava o
#             canario e nunca deixava fundir nada.
#   check     cada suite nas duas ordens, a de omissao e a inversa, cada uma
#             no seu processo e sem `coverage`, e exige as duas verdes.
#
# O canario corre **primeiro**, e com o Python do anfitriao: so biblioteca
# padrao, e falha em milissegundos. Nao vale correr as suites para provar uma
# propriedade cujo verificador nao se provou.
#
# As suites sao **duas**, e nao todas as que o `coverage-python` corre. A razao
# esta medida em `specs/tickets/KAM-173.md`: as 18 de `$(SUITES_DE_TOOLS)` que
# existiam antes deste alvo levam **1 911 s** numa passagem nesta maquina, e
# **1 422 desses sao da `supply_chain`** — tres quartos do total numa suite so.
# A execucao a mais nao duplicava o lado Python do gate 4: multiplicava-o.
# Mediram-se mesmo assim, para a divida ser informada e nao cega: **as 18** sem
# nenhuma mudanca de resultado, a `supply_chain` incluida (262 testes, 2 x
# 1 422 s de relogio).
#
# shortcut: cobre `libs/py-core/tests` e `services/agr/tests`, e deixa de fora
# as suites de `tools/*/tests` (esta inclusive) e as de `db/`; revisto ate
# 2026-12-03 pelo Engenheiro de Plataforma, com a pergunta escrita no bloco do
# KAM-173 — se os 1 911 s compram o que, e se a resposta e cobri-las aqui, numa
# prova nocturna, ou nao as cobrir.
#
# **Um interpretador so, e a guarda do .venv vem primeiro.** A primeira versao
# corria o canario com o $(PYTHON) do anfitriao e as suites com o
# $(VENV_PYTHON): a prova de que o portao morde era feita num interpretador e a
# medicao noutro, e nesta maquina os dois nem sao o mesmo (o .venv foi
# construido em contentor). Achado da revisao adversarial.
ordem-dos-ensaios:
	@echo "==> ordem dos ensaios: as duas ordens, em processos proprios (KAM-173)"
	@if [ ! -x "$(VENV_PYTHON)" ]; then \
	  echo "    ERRO: $(VENV) nao existe. Corra 'make bootstrap'." >&2; exit 1; \
	fi
	@$(VENV_PYTHON) -m ordem_dos_ensaios canario
	@$(VENV_PYTHON) -m ordem_dos_ensaios --root $(ROOT) check \
	  --suite libs/py-core/tests --nome libs/py-core
	@$(VENV_PYTHON) -m ordem_dos_ensaios --root $(ROOT) check \
	  --suite services/agr/tests --nome services/agr

## suites-da-fabrica: as suites dos guioes da software-factory (KAM-320)
# Os guioes da admissao e da fila (`lote`, `fila`, `numero_livre`,
# `gates_do_diff`, `superficies`) so se verificavam quando alguem se lembrava
# de os correr. Decisao do fundador de 2026-12-07 (proposta do KAM-316). Correm
# sem `coverage`, ao lado do `coverage-python`, como o `ordem-dos-ensaios`: o
# tempo vem dos repositorios `git` descartaveis, e em serie custavam 305 a 524 s.
# Uma pasta sem ensaios sai com codigo 5 (`unittest` do Python 3.12): falha.
suites-da-fabrica:
	@echo "==> suites da fabrica: .claude/skills/software-factory/scripts/tests (KAM-320)"
	@if [ ! -x "$(VENV_PYTHON)" ]; then \
	  echo "    ERRO: $(VENV) nao existe. Corra 'make bootstrap'." >&2; exit 1; \
	fi
	@cd .claude/skills/software-factory/scripts && \
	  "$(ROOT)/$(VENV_PYTHON)" -m unittest discover -s tests

## coverage-node: mede cobertura dos pacotes e servicos Node (LCOV)
coverage-node:
	@echo "==> cobertura Node"
	@mkdir -p ci/coverage
	@# Um relatorio **por pacote**, com o caminho do pacote no nome do ficheiro.
	@#
	@# Nao se usa `pnpm -r exec` com um nome derivado de `$$PWD`: o `basename`
	@# resolvia para o directorio de quem invocou o make, pelo que os seis
	@# pacotes escreviam no **mesmo** ficheiro e sobreviviam-se uns aos outros.
	@# Ficava um LCOV com tres linhas.
	@#
	@# O caminho no nome tambem resolve o segundo problema: o Node emite caminhos
	@# `SF:` **relativos** ao pacote (`src/app.ts`), e sem saber a que pacote
	@# pertencem nao ha como os classificar contra ci/thresholds.yaml. O
	@# `coverage_gate` le a base do nome do ficheiro.
	@# Um teste vermelho **falha** o alvo. O gate 4 chama-se «unit e cobertura»,
	@# e a primeira versao deste alvo engolia o codigo de saida do `node --test`
	@# com um `|| echo aviso`: media a cobertura do codigo que os testes
	@# cobriam e nunca olhava para o resultado deles. Um teste quebrado passava
	@# o gate verde. Correm-se todos antes de falhar, para o relatorio mostrar
	@# as suites todas e nao so a primeira.
	@#
	@# `--test-coverage-exclude` (KAM-132): o relatorio de cada pacote deixa de
	@# levar o que o ci/thresholds.yaml ja nao conta — os pontos de entrada, os
	@# ficheiros de teste e o `dist/` dos pacotes do workspace. A lista nao se
	@# escreve aqui: pede-se ao `coverage_gate`, que a deriva do mesmo ficheiro
	@# de limiares que depois classifica o que foi medido — uma segunda lista a
	@# divergir dele poe ficheiros fora da medicao sem ninguem dar por isso.
	@#
	@# **Passa-se a exclusao, nao a inclusao.** A primeira versao deste alvo
	@# passava `--test-coverage-include` com o ambito, e a *flag* de inclusao
	@# retira do relatorio tudo o que nao esteja na lista — incluindo um
	@# ficheiro que nenhum estrato classifica, que e precisamente o que tem de
	@# chegar ao gate para o **falhar**. A revisao adversarial reproduziu-o: um
	@# `packages/core-ts/fora.ts` carregado por um teste falhava o gate sem a
	@# *flag* e passava com ela.
	@#
	@# E sao **caminhos exactos**, nao globs. O `ci/thresholds.yaml` le padroes
	@# com `fnmatch` e o Node le-os com o seu proprio glob; traduzir entre os
	@# dois era a armadilha que o ticket nomeia (`*` atravessa barras num e nao
	@# no outro, e um `./` a cabeca faz o padrao do Node nao bater em nada —
	@# medido). Com caminhos exactos nao ha traducao nenhuma.
	@#
	@# O que nenhuma *flag* do Node faz e crescer o denominador: filtram o que o
	@# V8 reportou e nunca vao ao disco. Quem conta o TypeScript sem testes e o
	@# `coverage_gate`, que injecta a 0% o que nenhum relatorio mediu.
	@falhou=""; \
	if [ -x "$(VENV_PYTHON)" ]; then PY="$(VENV_PYTHON)"; else PY="$(PYTHON)"; fi; \
	for pacote in $(PACOTES_NODE); do \
	  nome=$$(echo "$$pacote" | tr "/" "-"); \
	  registo="$(ROOT)/ci/coverage/node-$$nome.log"; \
	  lista="$(ROOT)/ci/coverage/excluidos-$$nome.txt"; \
	  "$$PY" tools/coverage_gate.py --root $(ROOT) --exclusoes-node "$$pacote" >"$$lista"; \
	  excluir=$$(sed "s|^|--test-coverage-exclude=|" "$$lista" | tr "\n" " "); \
	  if (cd "$$pacote" && node --test --experimental-test-coverage $$excluir \
	    --test-reporter=tap --test-reporter-destination=stdout \
	    --test-reporter=lcov \
	    --test-reporter-destination="$(ROOT)/ci/coverage/node-$$nome.lcov" \
	    tests/*.test.ts) >"$$registo" 2>&1; then \
	    rm -f "$$registo"; \
	  else \
	    falhou="$$falhou $$pacote"; \
	    echo "    FALHA: $$pacote" >&2; \
	    grep -n "^not ok" "$$registo" | head -10 >&2 || true; \
	  fi; \
	done; \
	if [ -n "$$falhou" ]; then \
	  echo "" >&2; \
	  echo "  Testes Node vermelhos em:$$falhou" >&2; \
	  echo "  O registo de cada um esta em ci/coverage/node-*.log." >&2; \
	  exit 1; \
	fi
	@ls ci/coverage/node-*.lcov >/dev/null 2>&1 \
	  && echo "    $$(ls ci/coverage/node-*.lcov | wc -l) relatorio(s) Node, testes verdes" \
	  || { echo "    ERRO: nenhum relatorio LCOV produzido" >&2; exit 1; }

## coverage-python: mede cobertura do Python (LCOV)
coverage-python: exige-suites
	@echo "==> cobertura Python"
	@case "$(PARTE_PY)" in ""|tools|libs-agr) ;; *) echo "    ERRO: PARTE_PY=$(PARTE_PY) nao e tools nem libs-agr" >&2; exit 2;; esac
	@mkdir -p ci/coverage
	@if [ ! -x "$(VENV_PYTHON)" ]; then \
	  echo "    ERRO: $(VENV) nao existe. Corra 'make bootstrap'." >&2; exit 1; \
	fi
	@# As quatro suites, nao so uma: `tools` e onde vive o codigo que **impoe**
	@# os gates, e medir so uma delas dava uma percentagem que nao descreve nada.
	@#
	@# E um teste vermelho **falha** o alvo. A primeira versao punha `|| true` em
	@# cada suite com `>/dev/null 2>&1` por cima: o gate 4 media cobertura e
	@# nunca olhava para o resultado dos testes. Um teste de `lint_refs` esteve
	@# vermelho desde que este alvo nasceu, e o gate passou verde em sete PRs.
	@#
	@# **As suites correm em paralelo (KAM-305)**, `$(JOBS_COBERTURA)` de cada
	@# vez, cada uma no seu processo de `coverage run --parallel-mode` — um
	@# `tools/.coverage.<maquina>.<pid>.<aleatorio>` cada —, e o `coverage
	@# combine` junta-os **antes** do `coverage lcov`. O `--append` do laco em
	@# serie deixou de servir: dois processos a acrescentar ao mesmo ficheiro de
	@# dados pisavam-se. Os `.coverage*` de uma corrida anterior apagam-se
	@# primeiro, senao o `combine` juntava-os aos de agora.
	@#
	@# **Uma suite vermelha continua a ser nomeada, e fail-closed:** antes de
	@# lancar, cada suite tem o seu registo escrito a dizer «nao correu»; quem
	@# passa apaga-o. No fim, falhou toda a suite cujo registo ficou — vermelha,
	@# morta a meio ou nunca lancada —, e o codigo do `xargs` diferente de zero
	@# sem suite nomeada tambem falha o alvo.
	@#
	@# Dois lotes: as suites em paralelo, e depois as de `$(SUITES_SOZINHAS)`,
	@# uma a uma (ver a variavel).
	@#
	@# O `PARTE_PY` (KAM-418) deixa o CI correr so as suites de `tools/` ou so
	@# as do `libs/py-core` e do AGR, cada parte no seu *job*; vazio, corre tudo.
	@$(SALTA_SE_LIBS) rm -f tools/.coverage tools/.coverage.*
	@if [ "$(PARTE_PY)" = libs-agr ]; then exit 0; fi; falhou=""; \
	estado=0; \
	for suite in $(SUITES_DE_TOOLS); do \
	  echo "nao correu: o xargs nao a lancou" >"$(ROOT)/ci/coverage/python-$$suite.log"; \
	done; \
	for lote in "$(JOBS_COBERTURA) $(filter-out $(SUITES_SOZINHAS),$(SUITES_DE_TOOLS))" \
	            "1 $(filter $(SUITES_SOZINHAS),$(SUITES_DE_TOOLS))"; do \
	  set -- $$lote; de_cada_vez=$$1; shift; \
	  printf '%s\n' "$$@" \
	    | xargs -P "$$de_cada_vez" -I{} $(COBRE_UMA_SUITE) || estado=$$?; \
	done; \
	for suite in $(SUITES_DE_TOOLS); do \
	  registo="$(ROOT)/ci/coverage/python-$$suite.log"; \
	  if [ -e "$$registo" ]; then \
	    falhou="$$falhou $$suite"; \
	    echo "    FALHA: $$suite" >&2; \
	    grep -nE "^(FAIL|ERROR):|^nao correu" "$$registo" | head -10 >&2 || true; \
	  fi; \
	done; \
	if [ "$$estado" != "0" ] && [ -z "$$falhou" ]; then \
	  echo "    ERRO: o xargs saiu com $$estado sem suite vermelha nomeada" >&2; \
	  falhou=" (xargs)"; \
	fi; \
	(cd tools && $(ROOT)/$(VENV_PYTHON) -m coverage combine --quiet \
	  && $(ROOT)/$(VENV_PYTHON) -m coverage lcov \
	  -o $(ROOT)/ci/coverage/python-tools.lcov --quiet); \
	if [ -n "$$falhou" ]; then \
	  echo "" >&2; \
	  echo "  Testes Python vermelhos em:$$falhou" >&2; \
	  echo "  O registo de cada um esta em ci/coverage/python-*.log." >&2; \
	  exit 1; \
	fi
	@$(SALTA_SE_TOOLS) $(VENV_PYTHON) -m coverage run --branch --source=libs/py-core/src \
	  -m unittest discover -s libs/py-core/tests -t libs/py-core/tests \
	  >ci/coverage/python-libs.log 2>&1 || { \
	    echo "    FALHA: libs/py-core" >&2; \
	    cat ci/coverage/python-libs.log >&2; exit 1; }
	@$(SALTA_SE_TOOLS) rm -f ci/coverage/python-libs.log
	@$(SALTA_SE_TOOLS) $(VENV_PYTHON) -m coverage lcov -o ci/coverage/python-libs.lcov --quiet
	@# E a suite do AGR, que e o unico Python dentro de `services/*/src/**` — o
	@# ambito que o `ci/thresholds.yaml` declara e que nenhum alvo media. Os
	@# testes de `services/agr/tests/` ja existiam e exercitavam os tres
	@# ficheiros a fundo: o que faltava era a **medicao**, pelo que o estrato
	@# `restante` nao descia se alguem lhes mexesse (KAM-151, lacuna 25 do
	@# docs/ci.md §7). E a mesma classe de defeito que o KAM-132 fechou do lado
	@# Node — ambito declarado, medicao em falta — e cura-se aqui, no alvo, e nao
	@# no `universo()` do `coverage_gate`: injectar um `.py` a 0% exigia contar
	@# **instrucoes**, que e a regua do `coverage.py` e nao o numero de linhas do
	@# ficheiro (ver `EXTENSOES_DO_UNIVERSO` em tools/coverage_gate.py).
	@#
	@# **Corre depois do `coverage lcov` do `libs/py-core`, e a ordem nao e
	@# estetica:** `coverage run` sem `--append` apaga o ficheiro de dados, pelo
	@# que um bloco novo entre o `run` e o `lcov` de outro deixava esse outro com
	@# um relatorio vazio, sem erro nenhum. Preso por teste em
	@# `tools/lint_arch/tests/test_makefile.py::TestCoberturaPythonMedeOAmbito`.
	@#
	@# O nome do LCOV e `python-services-agr.lcov` por exigencia do
	@# `coverage_gate.base_do_nome`, que le o pacote do nome do ficheiro:
	@# `python-agr.lcov` dava a base `agr`, que nao e familia nenhuma.
	@$(SALTA_SE_TOOLS) $(VENV_PYTHON) -m coverage run --branch --source=services/agr/src \
	  -m unittest discover -s services/agr/tests -t services/agr/tests \
	  >ci/coverage/python-agr.log 2>&1 || { \
	    echo "    FALHA: services/agr" >&2; \
	    cat ci/coverage/python-agr.log >&2; exit 1; }
	@$(SALTA_SE_TOOLS) rm -f ci/coverage/python-agr.log
	@$(SALTA_SE_TOOLS) $(VENV_PYTHON) -m coverage lcov -o ci/coverage/python-services-agr.lcov --quiet
	@echo "    testes Python verdes"

## ci-9: gate 9 — varrimento de segredos
#
# Duas passagens, e nenhuma substitui a outra (KAM-131):
#
#   tree     o que o git segue agora
#   history  os blobs que o intervalo do PR acrescenta a historia
#
# A segunda existe porque a primeira nao ve o cenario com que o `docs/ci.md` §3
# justifica o *pre-commit*: um segredo posto no commit A e retirado no commit B
# nao esta na arvore final, passa o gate, e entra no `main` com o merge.
#
# O intervalo vem do CI em tres variaveis, e o alvo **nao decide nada** sobre
# elas: quem decide e `tools/scan_secrets/historia.py:decidir_intervalo`, que e
# uma funcao pura com testes. Nao ha *lint* de *workflows* neste repositorio,
# pelo que uma condicao escrita em YAML ou aqui no `make` nao seria verificavel
# por teste nenhum. Sem as variaveis — `make ci-9` na maquina de quem
# desenvolve — o modo e `so-arvore`, e o comando di-lo em voz alta em vez de dar
# a passagem da historia por satisfeita.
GATE9_EVENTO ?=
GATE9_BASE ?=
GATE9_HEAD ?= HEAD

ci-9:
	@echo "==> gate 9: segredos"
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from scan_secrets.cli import main; sys.exit(main(['--root', '$(ROOT)', 'tree']))"
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from scan_secrets.cli import main; sys.exit(main(['--root', '$(ROOT)', 'history', '--evento', '$(GATE9_EVENTO)', '--base', '$(GATE9_BASE)', '--head', '$(GATE9_HEAD)']))"
	@# O canario prova-se **no gate**, e nao so num teste unitario.
	@#
	@# A pasta do canario e a unica area onde um valor com forma real e
	@# permitido, pelo que o varrimento da arvore passa por la sem o apanhar —
	@# e e isso que se quer. Mas assim a unica prova de que o scanner detecta
	@# alguma coisa vinha de um `unittest`, que durante sete PRs nao era
	@# corrido por nada que pudesse falhar. Copia-se o canario para fora da
	@# area e exige-se que seja apanhado: a prova fica no gate.
	@prova="$(ROOT)/ci/prova-canario"; \
	  rm -rf "$$prova"; mkdir -p "$$prova"; \
	  cp tools/scan_secrets/tests/fixtures/canario/segredos.txt "$$prova/"; \
	  cp tools/scan_secrets/tests/fixtures/canario/chave_privada.txt "$$prova/"; \
	  achados=$$($(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from scan_secrets.cli import main; sys.exit(main(['--root', '$(ROOT)', 'files', 'ci/prova-canario/segredos.txt', 'ci/prova-canario/chave_privada.txt']))" 2>&1 | grep -c "possivel segredo" || true); \
	  rm -rf "$$prova"; \
	  if [ "$$achados" -lt 9 ]; then \
	    echo "    ERRO: o canario fora da sua area deu $$achados achados, esperava 9 ou mais." >&2; \
	    echo "    O scanner deixou de detectar o que existe para detectar." >&2; \
	    exit 1; \
	  fi; \
	  echo "    canario fora da area: $$achados achados (prova de que o scanner morde)"
	@# Cada segredo do inventario diz como se troca (KAM-577): le nomes, nunca valores.
	@cd tools && $(PYTHON) -m secrets_inventory --root .. procedimentos

## ci-11: gate 11 — SCA (OSV), licencas e SBOM
ci-11: ci-waivers
	@echo "==> gate 11: SBOM, licencas e vulnerabilidades"
	@if [ -x "$(VENV_PYTHON)" ]; then PY="$(VENV_PYTHON)"; else PY="$(PYTHON)"; fi; \
	  "$$PY" -c "import sys; sys.path.insert(0, 'tools'); from sbom.cli import main; sys.exit(main(['--root', '$(ROOT)', 'check']))"
	@# A lista de bloqueio nao se reimplementa aqui: e a mesma do KAM-001.
	@$(MAKE) lint-arch
	@# O que o KAM-067 acrescenta ao gate 11, sem repetir nada do que esta acima.
	@$(MAKE) supply-chain

# --- Cadeia de abastecimento (KAM-067) ---------------------------------------
#
# Corre dentro do gate 11, e nao num gate proprio. Os gates 14 (imagem) e 18
# (release) do §4 sao do KAM-078, que e quem constroi e publica imagens; o que
# aqui esta e a parte que se verifica **no repositorio**, em cada PR, antes de
# existir imagem nenhuma. Tres passos, e os tres contam:
#
#   1. `check`    imagens por digest e no inventario, sem instalacao em runtime,
#                 servicos so de leitura, lista de saidas por servico, registo
#                 de licencas coerente, quarentena do Renovate, CI sem chaves.
#   2. `canario`  copia o repositorio, aplica um defeito de cada vez e exige que
#                 cada um de vermelho pela regra certa. Sem este passo, a prova
#                 de que as verificacoes mordem vivia so num `unittest`.
#   3. `registo`  pergunta ao registo se cada imagem do inventario existe
#                 (KAM-531). Um digest mal copiado, igual em todo o lado, passa
#                 nos dois primeiros e so se descobre a instalar.
#
# So biblioteca padrao: corre antes de qualquer instalacao.

## supply-chain: digests, instalacao, egress, licencas e quarentena (KAM-067)
supply-chain:
	@echo "==> cadeia de abastecimento (KAM-067)"
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from supply_chain.cli import main; sys.exit(main(['--root', '$(ROOT)', 'check']))"
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from supply_chain.cli import main; sys.exit(main(['--root', '$(ROOT)', 'canario']))"
	@# KAM-531: por ultimo, porque e o unico passo que usa rede.
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from supply_chain.cli import main; sys.exit(main(['--root', '$(ROOT)', 'registo']))"

# --- Ruleset de main: o espelho contra o que o GitHub aplica (KAM-137) -------
#
# Corre sobre **todos** os alvos de `ci/ruleset.yaml` — hoje dois: o
# `albinoJimy/kamba` (privado) e o `albinoJimy/kamba-plataforma` (publico, onde
# os PR vivem). Verde so quando todos estao conformes; um repositorio sem
# ruleset nenhum e VERMELHO. Com um alvo so, correr isto de um clone do publico
# lia o ruleset do privado e dizia «conforme» de dentro de um repositorio sem
# proteccao nenhuma.
#
# NAO esta no `ci:` e nao e required check de nenhum PR, e e deliberado.
# A API dos rulesets exige a permissao `administration`, que o `GITHUB_TOKEN`
# das Actions nao tem; qualquer outro token obrigava a uma referencia
# `secrets.*` num workflow, que e exactamente o que a regra
# `chave-estatica-no-ci` do gate 11 recusa. A decisao, o que custa, e onde vive
# a credencial de leitura estao em `docs/adr/ADR-L003-verificacao-do-ruleset.md`.
#
# Precisa de `gh auth login` com `administration: read` sobre o repositorio.
# Onde nao houver `gh`, `make ruleset TRANSPORTE=http` com KAMBA_RULESET_TOKEN
# no ambiente. Saida 0 = conforme, 1 = diverge, 2 = nao se conseguiu verificar —
# e 2 nunca e verde.

TRANSPORTE ?= gh

## ruleset: compara o ruleset de main com .github/rulesets/main.json (KAM-137)
ruleset:
	@echo "==> ruleset de main (KAM-137)"
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from ruleset_check.cli import main; sys.exit(main(['--root', '$(ROOT)', '--transporte', '$(TRANSPORTE)', 'check']))"

# --- Caminho de release: gates 14 a 18 (KAM-078) ----------------------------
#
# **Nenhum destes alvos esta no `ci:` nem no `.github/workflows/`, e e
# deliberado.** Os gates 14 a 18 bloqueiam a publicacao, a promocao e o deploy,
# e ligar um portao que bloqueia e alteracao de regra de bloqueio — do
# fundador. A proposta de ligacao, com o texto exacto do *workflow*, esta em
# `docs/runbooks/deploy-e-reversao.md` §6. As suites de `tools/release/`
# correm no gate 4 como as outras de `tools/`, porque esse e sobre testes.
#
# Todos falham fechados: sem os artefactos, o alvo da 1 e nao 0. E nenhum lanca
# contentor nenhum: o que se implanta e o `release.lock`, e o que o implanta e
# o *pipeline* de deploy, que nao existe sem *host* (D1, KAM-077).
#
#   release-lock   o lock a partir do compose de producao e dos digests do build
#   ci-14          digest, SBOM, cosign verify e criticas sem waiver, por imagem nossa
#   ci-16          aprovacao: dois revisores se o PR e de dinheiro/seguranca/isolamento
#   ci-17          a reconciliacao do ensaio de rolling sob carga (ids e acks)
#   ci-18          o lint do pipeline: um gate saltado exige ADR, aprovacao ou waiver
#   smoke-guarda   aborta se o alvo do smoke for, ou puder ser, producao

RELEASE_DIR ?= $(ROOT)/ci/release
RELEASE_CONSTRUIDOS ?= $(RELEASE_DIR)/construidos.json
RELEASE_ARTEFACTOS ?= $(RELEASE_DIR)/artefactos
COSIGN_IDENTIDADE ?=
PR ?=
ENSAIO ?= $(RELEASE_DIR)/ensaio.json
SMOKE_AMBIENTE ?= staging
SMOKE_NUMERO ?=
SMOKE_PHONE_NUMBER_ID ?=
SMOKE_PROJECTO ?=
# KAM-344, decisao do fundador de 2026-12-13 («Aceito 1 e 2 (rec.)»): a guarda
# separa pelo par (projecto, configuracao), e o `--configuracao` e obrigatorio.
SMOKE_CONFIGURACAO ?=
SMOKE_GRAPH_BASE ?=
SMOKE_PRODUCAO ?=

## release-lock: gera o release.lock do compose de producao (KAM-078)
release-lock:
	@echo "==> release.lock (KAM-078)"
	@mkdir -p "$(RELEASE_DIR)"
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from release.cli import main; sys.exit(main(['--root', '$(ROOT)', 'lock', 'gerar', '--construidos', '$(RELEASE_CONSTRUIDOS)', '--commit', '$(KAMBA_COMMIT_SHA)', '--saida', '$(RELEASE_DIR)/release.lock']))"

## ci-14: gate 14 — imagem: digest, SBOM, cosign e criticas (KAM-078; nao ligado)
ci-14:
	@echo "==> gate 14: imagem (KAM-078)"
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from release.cli import main; sys.exit(main(['--root', '$(ROOT)', 'imagem', '--lock', '$(RELEASE_DIR)/release.lock', '--artefactos', '$(RELEASE_ARTEFACTOS)', '--cosign-identidade', '$(COSIGN_IDENTIDADE)']))"

## ci-16: gate 16 — aprovacao humana dos PRs da release (KAM-078; nao ligado)
ci-16:
	@echo "==> gate 16: aprovacao (KAM-078)"
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from release.cli import main; sys.exit(main(['--root', '$(ROOT)', 'aprovacao', '--pr'] + '$(PR)'.split()))"

## ci-17: gate 17 — reconciliacao do ensaio de rolling sob carga (KAM-078; nao ligado)
ci-17:
	@echo "==> gate 17: reconciliacao do rolling (KAM-078)"
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from release.cli import main; sys.exit(main(['--root', '$(ROOT)', 'reconciliar', '--ensaio', '$(ENSAIO)']))"

## ci-18: gate 18 — lint do pipeline: nenhum gate saltado sem registo (KAM-078; nao ligado)
ci-18:
	@echo "==> gate 18: lint do pipeline (KAM-078)"
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from release.cli import main; sys.exit(main(['--root', '$(ROOT)', 'pipeline']))"

## smoke-guarda: aborta se o alvo do smoke for producao (KAM-078)
smoke-guarda:
	@echo "==> guarda do smoke (KAM-078)"
	@$(PYTHON) -c "import sys; sys.path.insert(0, 'tools'); from release.cli import main; sys.exit(main(['--root', '$(ROOT)', 'smoke-guarda', '--ambiente', '$(SMOKE_AMBIENTE)', '--numero', '$(SMOKE_NUMERO)', '--phone-number-id', '$(SMOKE_PHONE_NUMBER_ID)', '--projecto', '$(SMOKE_PROJECTO)', '--configuracao', '$(SMOKE_CONFIGURACAO)', '--graph-base', '$(SMOKE_GRAPH_BASE)'] + (['--producao', '$(SMOKE_PRODUCAO)'] if '$(SMOKE_PRODUCAO)' else [])))"

# --- Gates reservados, fail-closed ------------------------------------------
#
# Os gates 5 a 8 existem no §4 do Engineering Standards e sao implementados pelos
# tickets que criam o que eles testam. Os que ainda nao existem ficam aqui a
# **falhar**, de proposito: um job reservado que passasse em silencio fazia
# parecer que o pipeline cobre o que nao cobre, e ninguem se lembraria de o
# ligar. O 6 e o 8 nasceram com o KAM-004 e o KAM-003, o 7 com o KAM-007, e o 5
# ganhou conteudo com o KAM-335 (o `ci-5` abaixo): **desde entao nenhum alvo usa
# esta macro**. Fica para o proximo gate que o §4 nomeie antes de ter ticket.
#
# A valvula e `ci/waivers.yaml`, com prazo de 30 dias e referencia — o que forca
# a revisitar a decisao em vez de a esquecer.

define GATE_RESERVADO
@echo "==> gate $(1): $(2)"
@$(PYTHON) tools/ci_gate_reservado.py --root $(ROOT) --gate $(1) --nome "$(2)" --ticket "$(3)"
endef

## ci-5: gate 5 — integracao: os servicos e o armazenamento contra Postgres, fila e S3 reais (KAM-335)
ci-5:
	@echo "==> gate 5: integracao contra PostgreSQL, fila e armazenamento descartaveis"
	@# Bloqueia desde que o fundador o ligou, a 2026-12-10: job
	@# `gate-5-integracao`, no `needs` do agregador. Antes correu sem bloquear
	@# na matriz `gates-reservados` (ADR-L014). O que corre e a lista fechada de
	@# `docs/ci.md` §2.
	@#
	@# Os contentores sobem pelo mecanismo do gate 8 — a base e a fila pelo
	@# `db/gate_bd.py`, com as imagens fixadas la e no `db/fila_do_gate.py`; o
	@# armazenamento pelo `infra/storage/contrato.py` —, sem terceira lista de
	@# imagens, e apagam-se no fim, tambem quando falha.
	@if [ ! -x "$(VENV_PYTHON)" ]; then \
	  echo "    ERRO: $(VENV) nao existe. Corra 'make bootstrap'." >&2; exit 1; \
	fi
	@command -v docker >/dev/null 2>&1 || { \
	  echo "    ERRO: o gate 5 precisa do Docker para levantar as dependencias." >&2; \
	  exit 1; }
	@# Primeiro o ensaio negativo (criterio 3): sem um contentor, ou com as
	@# variaveis de ligacao vazias, o gate tem de dar vermelho. Corre em cada
	@# PR pela razao dos canarios dos gates 3b, 9 e 11.
	@$(VENV_PYTHON) db/gate5_negativo.py
	@# Os servicos, cada um como processo, contra a base e a fila.
	@$(VENV_PYTHON) db/gate_bd.py --suite tests_integracao
	@# A bateria de contrato do armazenamento contra um SeaweedFS real (KAM-011).
	@$(VENV_PYTHON) infra/storage/contrato.py

## ci-6: gate 6 — isolamento de tenant: RLS FORCE, X-03, X-04, X-05 (KAM-004)
ci-6:
	@# O X-11 primeiro: nao precisa de base de dados, e se os logs levam
	@# identificadores nao vale a pena levantar um PostgreSQL para o saber.
	@$(MAKE) x11
	@# E o passo a seco do KAM-066, pela mesma razao: ele enumera as quatro
	@# superficies — rotas, tools do REG, filas BullMQ, consumidores EVT —,
	@# recusa a que nao tenha caso registado, e corre o *lint* do `SET LOCAL`.
	@# Le ficheiros, leva segundos, e nao vale levantar um PostgreSQL para
	@# descobrir que uma rota nova nao tem caso.
	@$(MAKE) isolamento-a-seco
	@echo "==> gate 6: isolamento de tenant contra um PostgreSQL 18.6 descartavel"
	@# A camada SQL do isolamento (ADR-015): a suite semeia dois tenants com
	@# canarios em todas as tabelas com `tenant_id` — descobertas pelo catalogo —
	@# e tenta ler e escrever os dados de um com o contexto do outro. Desde o
	@# KAM-066 corre tambem os casos do *harness* cruzado (X-01 das rotas, X-02
	@# das tools, isolamento de contacto e as cem transaccoes do *pool*), que e
	@# a unica suite deste repositorio onde ha base, pacote do AGR e `node` ao
	@# mesmo tempo.
	@if [ ! -x "$(VENV_PYTHON)" ]; then \
	  echo "    ERRO: $(VENV) nao existe. Corra 'make bootstrap'." >&2; exit 1; \
	fi
	@command -v docker >/dev/null 2>&1 || { \
	  echo "    ERRO: o gate 6 precisa do Docker para levantar o PostgreSQL." >&2; \
	  exit 1; }
	@$(VENV_PYTHON) db/gate_bd.py --suite tests_isolamento
	@# E o egress *default-deny* do KAM-076 (criterio 3). Entra no gate 6 e nao
	@# num *job* proprio pela mesma razao do X-11, logo acima: o gate 6 ja tem
	@# Docker, e um *job* novo seria um contexto exigido novo no *ruleset*.
	@$(MAKE) compose-prod-egress
	@# E o `docker inspect` dos servicos de producao (KAM-260), pela mesma razao:
	@# o gate 6 ja tem Docker, e um *job* novo seria um contexto exigido novo.
	@$(MAKE) compose-prod-inspeccao

## ci-7: gate 7 — contratos de evento: compatibilidade, PII, exemplos (KAM-007)
ci-7:
	@echo "==> gate 7: contratos de evento"
	@# Quatro verificacoes, e a primeira precisa do ramo base: o criterio 3 do
	@# KAM-007 diz «comparacao com a branch principal», e um contrato nao esta
	@# errado em absoluto — esta errado em relacao ao que os consumidores ja
	@# assinaram. Num `checkout` sem `fetch-depth: 0` o `origin/main` nao
	@# existe, e o gate **recusa** em vez de saltar: uma verificacao que se
	@# desliga sozinha quando nao encontra a base nunca falha no dia em que
	@# alguem configura mal o CI.
	@#
	@# A parte dos **webhooks** da Meta e o KAM-024, e entra aqui — no gate que
	@# o ticket nomeia — e nao num job proprio: sao contratos, e um gate por
	@# ticket e como se perde a conta aos gates.
	@$(VENV_PYTHON) -m contract_diff --root $(ROOT) check
	@$(MAKE) ci-7-meta

## ci-7-meta: a parte do gate 7 que e dos webhooks da Meta (KAM-024)
ci-7-meta:
	@echo "==> gate 7: webhooks Meta (KAM-024)"
	@# Tres verificacoes, e a ordem importa: o **scan** primeiro, porque e o que
	@# protege um dado pessoal, e um PR que o quebre nao precisa de esperar
	@# pelos testes para saber. Depois a cobertura, que e uma afirmacao sobre o
	@# conjunto. Por fim a suite, que inclui a ida e volta contra o GWY.
	@#
	@# O `varrer` confronta o repositorio com o inventario de
	@# `tools/meta-sim/src/inventario.ts`: um numero de forma real num ficheiro
	@# sem entrada falha, e um a **mais** num ficheiro ja declarado tambem.
	@# `docs/meta-sim.md` secao 6 diz porque e um raquete e nao uma isencao.
	@# Sem argumento: a raiz vem do `pnpm-workspace.yaml` e nao do `cwd`, que
	@# aqui e `tools/meta-sim` (o `pnpm --filter exec` poe-no la). Passar
	@# `$(ROOT)` tambem funciona; nao se passa para que o comando do gate seja
	@# **o mesmo** que o `docs/meta-sim.md` documenta.
	@pnpm --filter @kamba/meta-sim exec node src/cli.ts varrer
	@pnpm --filter @kamba/meta-sim exec node src/cli.ts cobertura
	@pnpm --filter @kamba/meta-sim run test
	@# A ida e volta vive no GWY porque quem e posto a prova e o consumidor.
	@pnpm --filter @kamba/gwy exec node --test tests/kam024.ida-e-volta.test.ts

# --- Gate 8 em grupos (KAM-418) ----------------------------------------------
#
# O CI corre o gate 8 em quatro *jobs* paralelos, um por grupo
# (`make ci-8 GRUPO8=<grupo>`, a *matrix* do `gate-8-migracoes`), equilibrados
# pelos tempos da corrida 50923652340 da `main` (`docs/ci.md` §3, gate 8): a
# carga de eventos sozinha (306 s), e os outros tres entre 307 e 347 s.
# Sem `GRUPO8`, o `make ci-8` corre tudo, em serie, como antes. Nenhuma suite
# saiu do gate nem mudou de criterio: so mudou o *job* onde corre.
#
# Cada linha de suite do `ci-8` declara o seu grupo, pelo que a uniao dos grupos
# e o `ci-8` inteiro por construcao. Um grupo fora de `GRUPOS8`, na linha ou no
# `GRUPO8`, e erro, e nao «nada para correr». Preso em
# `tools/lint_arch/tests/test_ci_gates_paralelos.py`, que confere tambem que a
# *matrix* do `ci.yaml` e esta lista.
GRUPOS8 := carga migracoes eventos dominio
GRUPO8 ?=
# Uma suite do gate 8, no grupo que a linha declara: corre se `GRUPO8` esta
# vazio ou e esse grupo. O `$$0` e o interpretador do `.venv`.
SUITE8 = bash -c 'g="$$1"; shift; case " $(GRUPOS8) " in *" $$g "*) ;; *) echo "    ERRO: grupo do gate 8 desconhecido: $$g" >&2; exit 2;; esac; if [ -n "$(GRUPO8)" ] && [ "$(GRUPO8)" != "$$g" ]; then echo "    (corre no job do grupo $$g)"; exit 0; fi; exec "$$0" db/gate_bd.py "$$@"' "$(VENV_PYTHON)"

## ci-8: gate 8 — migracoes: aplicar, reverter e voltar a aplicar (KAM-003)
ci-8:
	@if [ -n "$(GRUPO8)" ]; then case " $(GRUPOS8) " in *" $(GRUPO8) "*) ;; \
	  *) echo "    ERRO: GRUPO8=$(GRUPO8) nao e um de: $(GRUPOS8)" >&2; exit 2;; esac; \
	  echo "==> gate 8, grupo $(GRUPO8) (KAM-418): as outras suites correm noutros jobs"; fi
	@echo "==> gate 8: migracoes contra um PostgreSQL 18.6 descartavel"
	@# O gate levanta o seu proprio PostgreSQL, em tmpfs, e apaga-o no fim. Nao
	@# usa o do compose de desenvolvimento, e nao pode: a suite faz
	@# `downgrade base`, que apaga o schema `platform`. A suite recusa-se a
	@# correr contra uma base que nao se chame `*_gate8`.
	@if [ ! -x "$(VENV_PYTHON)" ]; then \
	  echo "    ERRO: $(VENV) nao existe. Corra 'make bootstrap'." >&2; exit 1; \
	fi
	@command -v docker >/dev/null 2>&1 || { \
	  echo "    ERRO: o gate 8 precisa do Docker para levantar o PostgreSQL." >&2; \
	  exit 1; }
	@# A prova por mutacao completa corre de noite (KAM-143) e nao aqui — sao
	@# horas. Mas a conferencia de que cada mutacao ainda **encontra o seu
	@# texto** leva segundos e so usa a biblioteca padrao, e e o que torna
	@# verdadeira a frase «no PR corre o que e novo»: sem isto, um PR que mude
	@# codigo mutado sem actualizar a lista so era apanhado na manha seguinte.
	@# Corre num job so, o do grupo `migracoes` (KAM-418), e sempre no `make ci-8`.
	@if [ -z "$(GRUPO8)" ] || [ "$(GRUPO8)" = migracoes ]; then \
	  $(PYTHON) db/mutacoes.py --aplicaveis; fi
	@$(SUITE8) migracoes --suite tests
	@# A segunda metade (KAM-008): o modulo de identidade de contacto, que e
	@# TypeScript, contra uma base igual — resolver, fundir, rodar chaves, apagar
	@# — com o *dump* e o registo do servidor procurados por canarios. Outra base
	@# descartavel, e nao a de cima: esta suite quer a tabela de versoes de chave
	@# vazia. Fica no job do gate 8 porque precisa do mesmo PostgreSQL e das
	@# mesmas migracoes; o gate 5 (integracao de servicos) continua reservado.
	@echo "==> gate 8: identidade de contacto contra um PostgreSQL 18.6 descartavel"
	@$(SUITE8) migracoes --suite tests_identidade
	@# A terceira metade (KAM-005): o publicador de eventos, que tambem e
	@# TypeScript, contra a mesma base **e** uma fila real. As garantias do
	@# BullMQ estao NAO VERIFICADO (E4 §2.10): o recuo, a republicacao depois de
	@# um `kill -9`, a eleicao de lider e o atraso sob carga nao se provam contra
	@# uma fila em memoria, e e por isso que esta suite levanta um Valkey (a
	@# omissao da D12) ao lado do PostgreSQL, na mesma rede, os dois em tmpfs e
	@# apagados no fim. Leva mais tempo do que as outras duas juntas, e a razao
	@# e o proprio criterio: o 4 para a fila 60 s, o 8 mede 5 minutos de carga.
	@echo "==> gate 8: publicador de eventos contra PostgreSQL 18.6 e fila reais"
	@$(SUITE8) eventos --suite tests_eventos
	@# A quarta (KAM-006): o **consumidor**, a DLQ e a reposicao. O que so aqui
	@# se prova e que a marca de consumo e o efeito estao na mesma transaccao,
	@# que seis tentativas abrem a DLQ e que o que o Redis perdeu volta a fila —
	@# nada disso se mede com uma base falsa. Corre com o relogio acelerado que
	@# os «Testes Requeridos» do ticket pedem (a escada e a carencia; os valores
	@# reais tem prova propria nos testes sem fila), e por isso leva segundos e
	@# nao os 756 s por teste que a escada do §6.4 custaria.
	@echo "==> gate 8: consumidor, DLQ e reposicao contra PostgreSQL 18.6 e fila reais"
	@$(SUITE8) eventos --suite tests_eventos_consumo
	@# E a medicao de carga, em suite propria: sao cinco minutos (o numero e do
	@# criterio 8), e uma suite custa isso **por cada mutacao** que a escolha.
	@# Separada, as mutacoes do publicador correm em tres minutos e esta corre
	@# uma vez. Nao e opcional: um p95 acima do limiar falha o build.
	@echo "==> gate 8: carga de eventos (50/s durante 5 min)"
	@$(SUITE8) carga --suite tests_eventos_carga
	@echo "==> gate 8: concorrencia da cadeia de auditoria (KAM-012)"
	@$(SUITE8) migracoes --suite tests_auditoria_carga
	@# E a regra de consumo de limites (KAM-009): as mil chamadas paralelas do
	@# criterio 3, a idempotencia (incluindo a chave que uma recusa nao pode
	@# gastar), a fronteira de mes em `Africa/Luanda` com relogio fixo e o
	@# isolamento da **funcao** — que o gate 6 nao prova, porque a politica de
	@# uma tabela nao diz o que uma funcao `SECURITY INVOKER` faz quando quem a
	@# chama e outro tenant. Suite propria pelo custo das mil paralelas.
	@echo "==> gate 8: consumo de limites, TEN (KAM-009)"
	@$(SUITE8) migracoes --suite tests_ten
	@# E a entrada de canal (KAM-013). O que so aqui se prova: que o 200 sai
	@# com o *job* **ja** na fila, que a fila parada da 503 e nunca 200 (e que o
	@# GWY volta a aceitar sem ser reiniciado), que a mesma mensagem em dois
	@# corpos distintos deixa **uma** linha, e que um corpo ilegivel da 200 e
	@# quarentena em vez de comecar sete dias de re-entregas. Nada disto se mede
	@# com uma fila em memoria, e esta suite corre os **processos de producao** —
	@# `services/gwy/src/server.ts` e `services/worker-canal/src/entrada.ts` —
	@# com a assinatura calculada em Python, que e uma segunda implementacao.
	@echo "==> gate 8: entrada de canal contra PostgreSQL 18.6 e fila reais (KAM-013)"
	@$(SUITE8) dominio --suite tests_entrada
	@# E a carga do criterio 7, em suite propria pela mesma razao da de eventos:
	@# e um minuto de relogio, e uma suite custa isso por cada mutacao que a
	@# escolha. Nao e opcional: um p99 acima de 500 ms falha o build.
	@echo "==> gate 8: carga do webhook (200/s durante 60 s, KAM-013)"
	@$(SUITE8) eventos --suite tests_entrada_carga
	@# E o CHR (KAM-014). O que so aqui se prova: que o `phone_number_id` de A
	@# nao devolve o contexto de B — a propriedade vem da chave unica e da
	@# politica `resolver_leitura`, nao do codigo —, que `kamba_app` **sem
	@# contexto** nao consegue responder a pergunta (zero linhas, que o CHR
	@# leria como «canal desconhecido»), que o mesmo cliente visto so por
	@# telefone e so por BSUID converge num `contact_id`, que o gancho de fusao
	@# reaponta conversas dentro da transacao da fusao, e que a guarda do
	@# ADR-011 recusa o arranque com uma linha de Fluxo B e **recusa-se a
	@# correr** com um papel que nao ve tudo. Corre os tres papeis verdadeiros;
	@# nao precisa de fila, porque a porta do AGR e uma interface (KAM-025).
	@echo "==> gate 8: CHR contra PostgreSQL 18.6 (KAM-014)"
	@$(SUITE8) migracoes --suite tests_chr
	@# E a saida de canal (KAM-015). O que so aqui se prova, e nao se simula:
	@# que duas chamadas com a mesma `idempotency_key` deixam **uma** linha (a
	@# unicidade e da base e nao do codigo, e e por tenant — dois tenants com a
	@# mesma chave ficam com duas linhas), que um `delivered` seguido de um
	@# `sent` fica `delivered` contra concorrencia real, que o `pricing` de cada
	@# estado fica guardado por mensagem, e que a RLS recusa a mensagem de A
	@# escrita com o contexto de B. Corre contra o servidor Graph falso do
	@# KAM-024, que e quem conta as chamadas HTTP.
	@echo "==> gate 8: saida de canal contra PostgreSQL 18.6 (KAM-015)"
	@$(SUITE8) migracoes --suite tests_outbound
	@# E a passagem a humano (KAM-019). O que so aqui se prova: que cinco
	@# `openHandoff` concorrentes em **duas ligacoes** deixam uma linha e fazem
	@# uma chamada ao provedor (a idempotencia e da chave primaria derivada),
	@# que a mesma conta do provedor em dois tenants e recusada pela
	@# `handoff_accounts_conta_uq` — o furo que o X-10 procura —, que dois
	@# `close` em paralelo escrevem uma vez so, e que a RLS esconde a passagem
	@# de A do contexto de B. Nao corre contra simulador nenhum: nao ha
	@# simulador de Chatwoot, e o que responde pelo criterio 8 e o spike contra
	@# um Chatwoot real.
	@echo "==> gate 8: passagem a humano contra PostgreSQL 18.6 (KAM-019)"
	@$(SUITE8) eventos --suite tests_handoff
	@#
	@# KAM-020: a midia recebida. Corre as tres baterias do gate 4 **e** o
	@# ensaio de base, e le a saida delas: o que so aqui se prova e o que uma
	@# base falsa nunca poderia provar, porque ela nao le o texto do SQL — o
	@# `ON CONFLICT` da reserva sob concorrencia (em serie a segunda chamada nem
	@# chega ao `INSERT`), a monotonia do `WHERE estado = 'pendente'`, a
	@# `media_assets_armazenado_ck` a recusar pelo caminho do codigo, e o X-03
	@# sobre a tabela nova. Nao corre contra simulador nenhum: a API de midia da
	@# Meta nao tem evidencia no `E1`, e um simulador dela fingiria medicao.
	@echo "==> gate 8: midia recebida contra PostgreSQL 18.6 (KAM-020)"
	@$(SUITE8) dominio --suite tests_media
	@#
	@# KAM-018: os modos da conversa. O que so aqui se prova e o que o objecto
	@# da prova obriga — o servidor: que o
	@# `pg_advisory_xact_lock(hash(tenant_id, contact_id))` e exclusao mutua a
	@# serio (a guarda **bloqueia** a porta de uma transicao em curso, em duas
	@# ligacoes, e nao ha forma de o medir com uma), que duas transicoes
	@# concorrentes deixam **uma** transicao e **um** evento pelo predicado
	@# `mode = ANY(...)` e nao por quem leu primeiro, que as 100 intercalacoes do
	@# criterio 3 — com semente fixa, e corridas duas vezes para o provar — dao 0
	@# mensagens do bot depois de o *echo* estar registado, que o relogio das 24 h
	@# conta do `handoffs.opened_at` quando nao houve actividade humana, e que o
	@# `GRANT UPDATE (mode, last_human_activity_at)` da revisao `0016` existe e e
	@# por coluna. Nao corre contra simulador nenhum: a guarda recusa **antes** de
	@# haver chamada a Meta.
	@echo "==> gate 8: modos da conversa contra PostgreSQL 18.6 (KAM-018)"
	@$(SUITE8) eventos --suite tests_modos
	@#
	@# KAM-115: o aviso ao dono por canal alternativo. O que so aqui se prova e
	@# o que o objecto da prova obriga — o servidor: que as onze cadeias de
	@# `src/avisos/consultas.ts` **correm** (uma base falsa compara-as por texto
	@# e nunca as interpreta, pelo que um erro de sintaxe passava o gate 4
	@# inteiro), que o `ON CONFLICT DO NOTHING` da idempotencia do criterio 2
	@# desempata entre **duas** ligacoes e nao por quem leu primeiro, que o
	@# `owner_notices_lembrete_ck` recusa o quarto lembrete do criterio 4, que a
	@# confirmacao do criterio 6 e atomica — a comparacao do resumo e o prazo
	@# estao na instrucao —, que as tres varreduras correm sem contexto de
	@# tenant e **nao** correm como `kamba_app`, que o endereco do dono nao
	@# aparece em claro em coluna nenhuma, e o X-03 sobre as duas tabelas novas.
	@# Nao corre contra simulador nenhum: o criterio 3 manda medir com
	@# fornecedor falso, e o verdadeiro e um subprocessador por contratar.
	@echo "==> gate 8: aviso ao dono contra PostgreSQL 18.6 (KAM-115)"
	@$(SUITE8) eventos --suite tests_avisos
	@#
	@# KAM-025: o AGR. Python puro, e o que so aqui se prova e o que o objecto
	@# da prova obriga — o servidor: que o `pg_advisory_lock` de **sessao** e
	@# exclusao mutua entre sessoes (com uma ligacao nao ha forma de o medir, e
	@# um teste com uma ligacao so diz «passou» sem medir nada), que a tranca
	@# larga quando a ligacao **morre** — um SIGKILL a serio num processo filho,
	@# que e o criterio 4 e o que dispensa um temporizador que expiraria com o
	@# dono vivo —, que a chave desta tranca **colide** com a do
	@# `pg_advisory_xact_lock` dos modos (KAM-018), que as quatro cadeias de
	@# `services/agr/src/kamba_agr/consultas.py` correm, e que a RLS esconde a
	@# conversa de A do contexto de B (X-02) incluindo no `EXISTS` sobre
	@# `handoffs`. Corre tambem o executor verdadeiro: 20 mensagens da mesma
	@# `thread_id` em serie e por ordem, e a repeticao de um turno com
	@# `idempotency_key = turn_id:seq` e 0 duplicados. Nao precisa de fila: o
	@# consumidor e um shim em TypeScript (ADR-L004).
	@echo "==> gate 8: AGR contra PostgreSQL 18.6 (KAM-025)"
	@$(SUITE8) dominio --suite tests_agr
	@# KAM-047: a agenda da vertical Servicos. O que so aqui se prova e o que o
	@# objecto da prova obriga — o servidor: que a restricao de exclusao
	@# `bookings_sem_sobreposicao` deixa **uma** marcacao em 1.000 tentativas
	@# concorrentes no mesmo recurso e intervalo, com as outras 999 a voltar
	@# `23P01`; que a barreira e **ela** e nao a tranca por recurso que a
	@# acompanha (o passo de canario deixa cair a restricao e afirma que passam
	@# mais do que uma — e nenhuma base falsa o pode medir, porque o que se mede
	@# e o indice GiST a serializar); que as mil **terminam**, o que sem a tranca
	@# nao acontecia (486 `deadlock detected` medidos); que o `LIMIT` do
	@# varrimento e um tecto a serio (um sublink com `FOR UPDATE` nao o e, e
	@# `expirar_holds(2)` libertava cinco de cinco); e que as doze cadeias de
	@# `services/com/src/servicos/consultas.ts` **correm** — a suite le-as do
	@# proprio ficheiro TypeScript, pelo que o que o gate exercita e o texto que
	@# o modulo envia e nao uma copia dele.
	@#
	@# **Entrou aqui tarde, e a licao e a razao deste comentario.** Acrescentar a
	@# suite ao `SUITES` do `gate_bd.py` e ao `correr_suite.py` torna-a
	@# **corrivel**, nao **corrida**: o `ci-8` invoca as suites uma a uma, por
	@# nome, e uma que nao esteja nesta lista nunca corre no CI — em silencio, com
	@# o gate 8 verde. O KAM-047 fundiu-se a um `git push` de ter as mil paralelas
	@# a provar o criterio 1 **so na maquina de quem as escreveu**. E a mesma
	@# classe do `PACOTES_NODE`: a declaracao e enumerada de proposito, e e melhor
	@# que seja uma alteracao visivel do que uma deteccao silenciosa.
	@echo "==> gate 8: agenda da vertical Servicos (KAM-047)"
	@$(SUITE8) dominio --suite tests_servicos
	@# KAM-043: o preco opaco e o stock nao-garantido. O que so aqui se prova,
	@# e nenhuma base falsa pode, porque o objecto da prova e o motor: que o
	@# `offer_terms_preco_ck` recusa as **duas** metades da equivalencia do
	@# criterio 1 (um `sob_consulta` com numero **e** um `fixo` sem ele — e e a
	@# segunda que uma leitura distraida do CHECK deixa passar); que a RLS
	@# `FORCE` esconde a oferta de A do contexto de B e falha fechada **sem**
	@# contexto, com a sonda positiva ao lado, porque quatro zeros contra uma
	@# tabela vazia nao provam nada; que a chave composta `(tenant_id, sku)`
	@# resolve a colisao de SKU entre tenants por construcao (ISO-33..38); que
	@# a FK **composta** do contacto recusa uma cotacao de A sobre um contacto
	@# de B, que a simples aceita (ISO-58, medido no spike KAM-041); e que as
	@# cadeias de `services/com/src/produtos/consultas.ts` **correm** — a suite
	@# le-as do proprio ficheiro TypeScript, como a do KAM-047.
	@#
	@# **Esta linha e que a faz correr.** Ver a licao do `tests_servicos` acima:
	@# por o `SUITES` e o `correr_suite.py` so a tornam corrivel, e uma suite
	@# fora desta lista nunca corre no CI — em silencio, com o gate 8 verde.
	@echo "==> gate 8: preco opaco e stock nao-garantido (KAM-043)"
	@$(SUITE8) dominio --suite tests_produtos
	@#
	@# ------------------------------------------------- KAM-053: o ledger de pagamentos
	@#
	@# O que esta suite prova, e o que nenhum duplo de teste pode: que um
	@# `INSERT` directo em `payment_events` falha por **privilegio** (`42501`)
	@# antes de chegar a qualquer `CHECK` — uma base falsa nao tem papeis, logo
	@# nao pode falhar por privilegio nenhum; que o `deny_mutation` recusa
	@# `UPDATE`, `DELETE` e `TRUNCATE` **ao superutilizador**, que e o unico que
	@# os `REVOKE` nao prendem; que ninguem tem `UPDATE` em `payment_charges`,
	@# que e a caixa do DoD («nao existe caminho de codigo que escreva `paga`
	@# fora de `append_payment_event`») medida por privilegio e nao por `grep`;
	@# que as **vinte** sessoes concorrentes do criterio 3 dao sequencias 1..20
	@# sem lacunas, com o passo de canario que troca o `FOR UPDATE` por um
	@# `SELECT` simples numa copia da funcao e exige que elas colidam — sem ele,
	@# em serie o `1 + count(*)` da sempre o numero certo e o criterio ficava por
	@# provar; que a porta corre `SECURITY DEFINER` e **nao** contorna o `FORCE`
	@# (a afirmacao central do `db/rls.py`, que nomeia este ticket como credor);
	@# que uma falha forcada no `evt_emitir` reverte tambem a linha do ledger; e
	@# que um byte alterado com superutilizador faz o `verify_ledger_chain`
	@# apontar o elo. Mais o criterio 5: mil sequencias validas aleatorias em que
	@# o `rebuild_charge_state` da o mesmo que a projeccao.
	@#
	@# **Esta linha e que a faz correr.** Ver a licao do `tests_servicos` acima.
	@echo "==> gate 8: ledger de pagamentos append-only (KAM-053)"
	@$(SUITE8) dominio --suite tests_pagamentos
	@#
	@# ------------------------------------------- KAM-044: as encomendas
	@#
	@# O que esta suite prova, e o que nenhum duplo de teste pode: que o
	@# *trigger* `BEFORE UPDATE` recusa **78 dos 88** pares que se medem por
	@# execucao — os outros 56 dos 144 sao os 8 `X -> X`, que nao sao
	@# transicoes, e os 48 em que um dos quatro estados do KAM-050 entra,
	@# inalcancaveis por construcao. **A primeira versao deste comentario dizia
	@# «cento e vinte» e a revisao adversarial contou: eram 67, porque o laco
	@# nem exercitava o `em_entrega` como origem.** Com o canario que o desliga
	@# e exige que a
	@# transicao invalida **passe**, sem o qual o ensaio nao distingue o
	@# *trigger* de um `CHECK` de dominio; que vinte transicoes concorrentes
	@# sobre a mesma versao deixam **uma** a escrever e dezanove a reler, com o
	@# canario que tira o `version = $$3` e exige que ganhem mais do que uma (em
	@# serie, uma transicao depois da outra passa sempre e o criterio ficava por
	@# provar); que o `CONSTRAINT TRIGGER` diferido recusa **no `COMMIT`** uma
	@# mudanca de estado sem registo e um `paga` sem evento autenticado do PAY,
	@# que e a barreira do criterio 3 — uma verificacao em TypeScript cobre so a
	@# via do TypeScript, e o DoD diz «nenhuma via»; que uma encomenda nao nasce
	@# paga (`order_nasce_criada`, a quinta via); que o `deny_mutation` recusa
	@# `UPDATE`, `DELETE` e `TRUNCATE` no registo ao **superutilizador**; que o
	@# gerador do `numero_publico` da dez mil valores distintos e usa os trinta e
	@# dois simbolos de Crockford; que uma falha injectada depois da emissao
	@# reverte **as duas** escritas; e que as sete cadeias de
	@# `services/com/src/orders/consultas.ts` **correm** — a suite le-as do
	@# proprio ficheiro TypeScript, como as do KAM-043 e do KAM-047.
	@#
	@# **Esta linha e que a faz correr.** Ver a licao do `tests_servicos` acima:
	@# o `SUITES` do `gate_bd.py` e o `correr_suite.py` so a tornam corrivel, e
	@# uma suite fora desta lista nunca corre no CI — em silencio, com o gate 8
	@# verde.
	@echo "==> gate 8: encomendas, grafo de estados e CAS (KAM-044)"
	@$(SUITE8) dominio --suite tests_encomendas
	@#
	@# KAM-198: o processo de lote do onboarding. TypeScript contra a base: uma
	@# volta do ciclo da fila de revisao com os adaptadores SQL, o screening
	@# gravado como `kamba_app` no tenant do caso, a quota de uma origem contra
	@# vinte aberturas concorrentes (com o trinco e o controlo sem ele) e a lista
	@# de efeitos por reaplicar que sobrevive a um processo novo.
	@echo "==> gate 8: processo de lote do onboarding contra PostgreSQL 18.6 (KAM-198)"
	@$(SUITE8) dominio --suite tests_lote

# --- Gate 13, a parte da pesquisa: o eval-gate do golden_search (KAM-199) ----
#
# **Corre como aviso, e nao bloqueia**: decisao do fundador de 2026-11-16
# (`docs/adr/ADR-L012-pesquisa-no-piloto.md`). O *job* `gate-13-pesquisa` tem
# `continue-on-error` e nao entra no `needs` do agregador, enquanto o *dataset*
# for 100% sintetico; a promocao a exigido volta ao fundador.
#
# Dois passos, os do criterio 6 do KAM-064: o `golden_search` contra o
# PostgreSQL do gate (sem a afinacao, que e trabalho de `dev` e nao de CI), e o
# `gate verificar` contra a linha de base versionada. O relatorio fica em
# `ci/eval-pesquisa/` (no `.gitignore`), e o CI arquiva-o: e ele que se anexa
# para soltar o lexico de *dataset* (`gate anexo`).

## ci-13-pesquisa: gate 13 — eval da pesquisa contra a linha de base (aviso; KAM-199)
ci-13-pesquisa:
	@echo "==> gate 13 (aviso): golden_search contra a linha de base (KAM-199)"
	@if [ ! -x "$(VENV_PYTHON)" ]; then \
	  echo "    ERRO: $(VENV) nao existe. Corra 'make bootstrap'." >&2; exit 1; \
	fi
	@mkdir -p ci/eval-pesquisa
	@$(VENV_PYTHON) db/golden_search.py ci/eval-pesquisa/relatorio.json --sem-afinacao
	@# `$(ROOT)/` e nao o caminho relativo: o `VENV_PYTHON` e relativo a raiz, e
	@# depois do `cd tools` apontava para um `tools/.venv` que nao existe (achado 1
	@# da revisao adversarial: o *job* ficava vermelho em todo o PR, sem regressao).
	@cd tools && $(ROOT)/$(VENV_PYTHON) -m eval_search.gate verificar ../ci/eval-pesquisa/relatorio.json

# As quatro partes do G1 (KAM-473): o CI corre uma por *job*, ao mesmo tempo. Sem
# `PARTE_G1` correm as quatro a seguir, cada uma na sua pilha.
PARTES_G1 := 1 2 3 4
PARTE_G1 ?=

## ci-g1: gate G1 — as jornadas do cliente pela pilha inteira (aviso; KAM-346, ADR-L016)
ci-g1:
	@echo "==> gate G1 (aviso): as jornadas do cliente pela pilha inteira (KAM-346)"
	@# Fora do `ci:` e do `needs` do agregador: corre em aviso uma semana, a
	@# medir falsos alarmes, e torna-lo bloqueante e decisao do fundador
	@# (ADR-L016). A base e a fila sobem pelo `db/gate_bd.py`, como no gate 5.
	@if [ ! -x "$(VENV_PYTHON)" ]; then \
	  echo "    ERRO: $(VENV) nao existe. Corra 'make bootstrap'." >&2; exit 1; \
	fi
	@command -v docker >/dev/null 2>&1 || { \
	  echo "    ERRO: o gate G1 precisa do Docker para levantar as dependencias." >&2; \
	  exit 1; }
	@# Uma parte vermelha nao cala as outras.
	@falhou=0; for p in $(or $(PARTE_G1),$(PARTES_G1)); do \
	  echo "==> gate G1, parte $$p"; \
	  KAMBA_G1_PARTE=$$p $(VENV_PYTHON) db/gate_bd.py --suite tests_jornadas || falhou=1; \
	done; exit $$falhou

## jornada-staging: gate G2 — a jornada do cliente contra o staging real, no no (aviso; KAM-351)
jornada-staging:
	@# A mao, no no pelo ssh. O destino e a chave nao se versionam: STAGING_SSH=root@<no>
	@# STAGING_CHAVE=<ficheiro>. O `aplicar` (e o `puxar` de cada release) corre-a sozinho com o
	@# kubeconfig dele, sem ssh. Em aviso: torna-la bloqueante e do fundador.
	@test -n "$(STAGING_SSH)" -a -n "$(STAGING_CHAVE)" || { \
	  echo "    ERRO: diga STAGING_SSH=root@<no> e STAGING_CHAVE=<ficheiro>." >&2; exit 2; }
	@cd tools && $(PYTHON) -m k3s_staging --root .. jornada --ambiente staging \
	  --ssh "$(STAGING_SSH)" --chave "$(STAGING_CHAVE)"

# -----------------------------------------------------------------------------
# Limpeza
# -----------------------------------------------------------------------------

## clean: remove artefactos locais (mantem os volumes de dados)
clean:
	@rm -rf $(VENV) ci/coverage ci/sbom ci/x11
	@find . -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
	@find . -name 'node_modules' -type d -prune -exec rm -rf {} + 2>/dev/null || true
	@echo "Limpo. 'make bootstrap' reconstroi."

## nuke: clean e APAGA os volumes de dados da pilha local
nuke: clean
	@$(COMPOSE) down --volumes --remove-orphans
	@echo "Volumes de desenvolvimento apagados."
