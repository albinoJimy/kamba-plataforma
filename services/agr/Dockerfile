# AGR — imagem multi-stage (KAM-001).
#
# O que esta imagem ja faz: instala as dependencias exclusivamente a partir de
# `requirements/runtime.txt` com `pip install --require-hashes`, sem resolucao e
# sem compilar nada no arranque, e corre como utilizador sem privilegios
# (`docs/tecnica/08` §4.8, `docs/tecnica/09` §3.2).
#
# A base vem por digest (KAM-067), registado em `ci/supply-chain/imagens.yaml`
# com a data e a fonte de onde se leu. O que esta imagem NAO faz: nao gera SBOM
# por imagem e nao e assinada — nao ha ainda pipeline que a construa e publique
# (KAM-078).
#
# Nota sobre os nossos proprios pacotes (`kamba_core`, `kamba_agr`): entram por
# `PYTHONPATH` e nao por `pip install`. Instala-los exigiria isolamento de
# construcao, que descarregaria `setuptools` **sem hash** e abriria exactamente o
# caminho que o `--require-hashes` fecha. Os `pyproject.toml` ficam como contrato
# de empacotamento para quando houver uma roda construida no CI.
ARG PYTHON_IMAGE=python:3.12-slim-trixie@sha256:a6e34c598f2467ed0e9a8d349809fcd8b5c603269512df273a0bb1784edc11b1

FROM ${PYTHON_IMAGE} AS deps
WORKDIR /app
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1
COPY services/agr/requirements/runtime.txt ./runtime.txt
# `--no-deps`: o fecho esta completo no ficheiro (ver tools/pip_lock.py), e deixar
# o pip resolver anularia a garantia de que so entra o que foi revisto.
RUN python -m pip install --require-hashes --no-deps \
    --prefix=/install -r runtime.txt

FROM ${PYTHON_IMAGE} AS runtime
WORKDIR /app
# As artes do social (KAM-122, decisoes D1 e D2 do fundador de 2026-11-21): a
# Noto Sans (OFL-1.1) e o tesseract com os dados do portugues (Apache-2.0), do
# arquivo Debian assinado da base, e **nenhum binario no repositorio**. O
# tesseract corre como processo, sem rede (`social/ocr.py`); a fonte le-se de
# `/usr/share/fonts/truetype/noto` (`social/desenho.py`). As versoes sao as do
# arquivo `trixie` no dia da construcao: o SBOM por imagem, que as fixa, e do
# KAM-078. `--no-install-recommends` e a limpeza das listas mantem a camada
# so com o que se pediu.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends \
        fonts-noto-core tesseract-ocr tesseract-ocr-por \
    && rm -rf /var/lib/apt/lists/*
ARG KAMBA_COMMIT_SHA=unknown
# HOST=0.0.0.0 e definido aqui, e nunca no codigo: dentro do contentor e preciso
# escutar na interface da rede do compose, mas correr o servico a mao na maquina
# de alguem continua a escutar so em 127.0.0.1 (DoD do KAM-001).
ENV HOST=0.0.0.0 \
    PORT=8000 \
    KAMBA_COMMIT_SHA=${KAMBA_COMMIT_SHA} \
    PYTHONPATH=/app/libs/py-core/src:/app/services/agr/src:/app/tools \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
COPY --from=deps /install /usr/local
COPY libs/py-core libs/py-core
COPY services/agr/pyproject.toml services/agr/pyproject.toml
COPY services/agr/src services/agr/src
# O registo das verticais (KAM-027). E o primeiro ficheiro do repositorio que
# um servico deste conjunto le em **execucao**, e isso e consequencia do
# ADR-012: uma vertical e configuracao, logo tem de chegar ao processo como
# configuracao. O `load_all` corre no arranque e sai com 5 se faltar, pelo que
# um `COPY` esquecido aqui nao e um defeito silencioso — e um contentor que nao
# arranca. Continua a ser `COPY` selectivo e nunca `COPY . .` (ADR-L001 §11).
COPY registry registry
# O lexicon de marcadores pt-BR e a politica de alegacoes das legendas do modulo
# social (KAM-121). Leem-se quando se gera uma legenda, e nao no arranque: um
# ficheiro em falta recusa a legenda (`politica_indisponivel`). So as duas
# pastas que o AGR le — a de categorias e do COM, pelo modulo gerado.
COPY policy/lexico policy/lexico
COPY policy/alegacoes policy/alegacoes
# Os aliases e os precos do gateway de LLM (KAM-030), e o leitor de YAML com que o
# `llm/aliases.py` e o `llm/precos.py` os leem **no arranque**. Ate ao KAM-264 nem
# um nem outro estavam na imagem, e o processo saia com `ModuleNotFoundError`
# depois da `toollayer_pronta`, em qualquer ambiente: so a suite, que tem `tools/`
# no `PYTHONPATH`, os encontrava. Os dois ficheiros, e nao a pasta: o
# `litellm.config.yaml` e do proxy.
COPY llm/aliases.yaml llm/precos.yaml llm/
COPY tools/kamba_yaml.py tools/kamba_yaml.py
# O gestor das particoes mensais e o predicado da RLS que ele aplica (KAM-280,
# decisao do fundador de 2026-12-02): o *job* diario da retencao corre nesta
# imagem (`python -m kamba_agr.retencao_diaria`) e cria as particoes M+1 e M+2
# com o `kamba_migrator`. So os dois ficheiros, e nao a pasta `db/`.
COPY db/particoes.py db/rls.py db/
# `nobody` existe na imagem base; nao se cria utilizador para nao fixar um UID
# que a infraestrutura do KAM-075 possa querer escolher.
USER nobody
EXPOSE 8000
# O modulo le HOST e PORT do ambiente, como os servicos Node fazem. O 0.0.0.0
# vem do ENV acima e nao do comando: assim o mesmo codigo, corrido a mao,
# escuta so em 127.0.0.1.
CMD ["python", "-m", "kamba_agr"]
