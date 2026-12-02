# O passo da base da pilha de desenvolvimento (KAM-264).
#
# Corre uma vez por `up` e sai: o `db/bootstrap.py`, que cria os papeis de
# `db/ligacao.py`, e o Alembic ate a cabeca. So o compose de desenvolvimento a tem
# como servico. Em `staging` e `prod` as migracoes correm fora da pilha
# (`db/migrations/README.md`), e as dependencias do Alembic nao entram na imagem
# do AGR, que e a de `prod`. Em `staging` quem a corre e o
# `db/preparar_staging.py`, um comando por passo (KAM-273).
#
# O que aqui e igual aos outros Dockerfile, pela razao que la esta escrita: a base
# por digest (KAM-067), o `pip` so do *lockfile* com `--require-hashes`, o `COPY`
# selectivo e o utilizador sem privilegios.
ARG PYTHON_IMAGE=python:3.12-slim-trixie@sha256:a6e34c598f2467ed0e9a8d349809fcd8b5c603269512df273a0bb1784edc11b1

FROM ${PYTHON_IMAGE} AS deps
WORKDIR /app
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1
COPY db/requirements/migrations.txt ./migrations.txt
RUN python -m pip install --require-hashes --no-deps \
    --prefix=/install -r migrations.txt

FROM ${PYTHON_IMAGE} AS runtime
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
COPY --from=deps /install /usr/local
# Todos os modulos de `db/`, e nao uma lista: as revisoes importam os auxiliares
# de la (`rls`, `indice`, `kyc`, `custo`, ...), e uma lista ficava atras na
# primeira revisao que importasse outro. As suites (`db/tests*/`) nao entram.
COPY db/*.py db/
COPY db/migrations db/migrations
USER nobody
# O `&&` faz a falha de um dos dois ser a falha do passo; os servicos que dependem
# da base esperam por `service_completed_successfully`, e por isso nao arrancam.
CMD ["sh", "-c", "python db/bootstrap.py && python -m alembic -c db/migrations/alembic.ini upgrade head"]
