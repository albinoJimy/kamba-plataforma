# A imagem de quem copia a base (KAM-575): o PostgreSQL da pilha, o pgBackRest e o `kamba_core`.
#
# A base e a do `postgres` da pilha, pelo mesmo digest: o restauro mensal arranca um servidor sobre os
# ficheiros copiados, e outra `glibc` ordenava os indices de texto de outra maneira. O pgBackRest
# compila-se do arquivo publicado, com a soma fixada: o pacote do PGDG so existe na versao do dia, e uma
# imagem de copias tem de se refazer igual.
ARG POSTGRES_IMAGE=pgvector/pgvector:0.8.7-pg18@sha256:2358fcba361ed2233a5ed81b5fe4ca779ccb304120ce531a3bf51c0ed7e2bc11
ARG PYTHON_IMAGE=python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2
ARG COMPILAR_IMAGE=buildpack-deps:bookworm@sha256:7b33840603e93b1a5ce7bcca1ea536e8bfcc2c2916f176a361641678fb125e4a

FROM ${PYTHON_IMAGE} AS python

FROM ${COMPILAR_IMAGE} AS pgbackrest
COPY --from=python /usr/local /usr/local
RUN ldconfig
WORKDIR /compilar
ADD --checksum=sha256:7409309d5b69365ecc21f3f9c377056a6a4cdc327ce062e41354a442989d22d0 \
    https://github.com/pgbackrest/pgbackrest/archive/refs/tags/release/2.60.0.tar.gz pgbackrest.tar.gz
# Os cabecalhos do lz4, que a imagem de compilar nao traz: a versao da biblioteca que a base ja tem.
ADD --checksum=sha256:0b0e3aa07c8c063ddf40b082bdf7e37a1562bda40a0ff5272957f3e987e0e54b \
    https://github.com/lz4/lz4/archive/refs/tags/v1.9.4.tar.gz lz4.tar.gz
COPY infra/backup/requirements.txt ./
RUN mkdir lz4 && tar -xzf lz4.tar.gz -C lz4 --strip-components=1 \
 && make -s -C lz4/lib install PREFIX=/usr BUILD_STATIC=no && ldconfig
RUN python -m pip install --no-cache-dir --require-hashes --no-deps -r requirements.txt \
 && tar -xzf pgbackrest.tar.gz --strip-components=1 \
 && meson setup saida . \
 && ninja -C saida
# O verificador da cadeia do `audit_log`, com as dependencias do `db/Dockerfile`.
COPY db/requirements/migrations.txt ./
RUN python -m pip install --no-cache-dir --require-hashes --no-deps --prefix=/instalar -r migrations.txt

FROM ${POSTGRES_IMAGE} AS runtime
COPY --from=python /usr/local /usr/local
COPY --from=pgbackrest /instalar /usr/local
COPY --from=pgbackrest /compilar/saida/src/pgbackrest /usr/local/bin/pgbackrest
# A imagem da base nao traz autoridades: sem isto, o tunel recusa o certificado de qualquer fornecedor.
COPY --from=python /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
RUN ldconfig && pgbackrest version \
 && python -c "import ssl; assert ssl.create_default_context().get_ca_certs()"
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/libs/py-core/src:/app/tools
COPY libs/py-core/src/kamba_core libs/py-core/src/kamba_core
COPY tools/backup_lint/__init__.py tools/backup_lint/politica.py tools/backup_lint/
COPY db/auditoria.py db/ligacao.py db/
COPY infra/backup/repor.py ./
COPY infra/backup/pgbackrest.conf /etc/pgbackrest/pgbackrest.conf
# Um volume novo herda daqui o dono; no k3s da-o o `fsGroup`.
RUN install -d -o postgres -g postgres -m 0750 /arquivo /arquivo/fila /descartavel
USER postgres
ENTRYPOINT []
CMD ["python", "-m", "kamba_core.backup"]
