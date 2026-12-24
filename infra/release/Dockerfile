# A imagem do runner de release (KAM-328): o job do cluster que puxa corre-a.
#
# Leva o `kubectl`, o `cosign` e o `crane` em /usr/local/bin, a arvore do
# repositorio no commit em /kamba e o `release.json` em /kamba/release.json (o
# predicado da atestacao: o lock e as imagens). So biblioteca padrao do Python e
# o que `tools/` ja importa.
#
# **O contexto nao e a pasta de trabalho**: e uma pasta feita por `git archive`
# do commit, sem `docs/`, `specs/` nem `README.md`, com o `release.json` na raiz. O workflow
# `.github/workflows/release.yaml` fa-la; a mao:
#
#   git archive --format=tar HEAD -- . ':(exclude)docs' ':(exclude)specs' ':(exclude)README.md' | tar -x -C <pasta>
#   cp release.json <pasta>/ && docker buildx build -f <pasta>/infra/release/Dockerfile <pasta>
#
# O `.dockerignore` da raiz vem no arquivo e aplica-se tambem aqui: os `*.md` da
# raiz, o `.github` e os padroes de segredos locais nao entram na imagem.
#
# Os tres binarios vem das imagens oficiais, fixadas por digest, e copiam-se
# daqui: nenhum descarregamento por URL na construcao. Digests medidos a
# 2026-12-10 com `docker buildx imagetools inspect <imagem>:<versao>` (o indice
# multi-arquitectura), e registados em ci/supply-chain/imagens.yaml:
#
#   cosign   v3.1.6   ghcr.io/sigstore/cosign/cosign       (binario em /ko-app/cosign)
#   crane    v0.22.1  gcr.io/go-containerregistry/crane    (binario em /ko-app/crane)
#   kubectl  v1.37.4  registry.k8s.io/kubectl              (binario em /bin/kubectl)
#
# O k3s do no e v1.37.2 (CONFIRMADO no no a 2026-12-10): o kubectl fica dentro do
# desvio de uma versao menor que o Kubernetes admite.
#
# O andar `ferramentas` serve tambem o workflow: `--target ferramentas --output
# type=local,dest=<pasta>` tira os tres binarios para o runner das Actions sem
# lancar contentor nenhum, e o digest de cada um fica so aqui.
ARG PYTHON_IMAGE=python:3.12-slim-trixie@sha256:a6e34c598f2467ed0e9a8d349809fcd8b5c603269512df273a0bb1784edc11b1

FROM ghcr.io/sigstore/cosign/cosign:v3.1.6@sha256:7d08ec40d6f6fd9ced81a498c367ee6d4dd90d73218f58a791f78661bdbef769 AS cosign
FROM gcr.io/go-containerregistry/crane:v0.22.1@sha256:1f968817b95790bed063f71175aa6b8ff879fa17064020415f3e18bb6e6a36e1 AS crane
FROM registry.k8s.io/kubectl:v1.37.4@sha256:ffa73f706fa1bd37dee6b5300670334b0275a8754ac263f7623b1ff51e219c21 AS kubectl

FROM scratch AS ferramentas
COPY --from=cosign /ko-app/cosign /cosign
COPY --from=crane /ko-app/crane /crane
COPY --from=kubectl /bin/kubectl /kubectl

FROM ${PYTHON_IMAGE} AS runner
COPY --from=ferramentas / /usr/local/bin/
WORKDIR /kamba
# Dono root e so leitura para o `nobody`: o job nao reescreve a arvore que corre.
COPY . /kamba/
ENV PYTHONPATH=/kamba/tools \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp
# O `HOME` do `nobody` nao existe, e o cosign guarda la a raiz de confianca do
# sigstore (`~/.sigstore`). Com a raiz so de leitura, o manifesto do job tem de
# montar um /tmp gravavel.
USER nobody
CMD ["python", "-m", "release", "--root", "/kamba", "puxar"]
