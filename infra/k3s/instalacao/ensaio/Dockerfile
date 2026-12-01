# Um servidor descartavel para o ensaio da instalacao (KAM-271): Debian com systemd.
# So o ensaio a constroi; nenhum servidor a corre. Os pacotes sao os do arquivo
# assinado da Debian no dia da construcao, e o ensaio regista as versoes.
FROM python:3.12-slim-trixie@sha256:a6e34c598f2467ed0e9a8d349809fcd8b5c603269512df273a0bb1784edc11b1
RUN apt-get update \
 && apt-get install -y --no-install-recommends systemd nftables iproute2 zstd \
 && rm -rf /var/lib/apt/lists/*
STOPSIGNAL SIGRTMIN+3
CMD ["/lib/systemd/systemd"]
