#!/usr/bin/env bash
# Constroi uma imagem e publica-a, a repetir o envio se o registo o recusar (KAM-621).
#
#   publicar.sh <metadata.json> <repo:etiqueta, ou vazio num PR> <argumentos do buildx>
#
# O ghcr recusa as vezes um envio bom («blob unknown to registry», duas vezes a
# 2026-12-31), e uma so imagem recusada parava a release a espera de uma pessoa.
# Depois de uma falha volta-se a construir sem enviar: se nao construir, o defeito e
# da imagem e para logo; se construir, repete-se. Uma construcao que falhe uma so vez
# (a rede do `pnpm`) tambem se repete assim. Ao fim de tres tentativas sai com o
# codigo da falha, e a release para como antes. Conferir o
# digest contra o registo, assinar e varrer ficam nos passos seguintes do workflow.
set -euo pipefail

metadata=$1
etiqueta=$2
shift 2
constroi=(docker buildx build --platform linux/amd64 --provenance=false --sbom=false)

if [ -z "$etiqueta" ]; then
  exec "${constroi[@]}" --metadata-file "$metadata" "$@"
fi

# Segundos antes da segunda e da terceira tentativa: *proposta*, sem calibracao.
read -r -a esperas <<< "${KAMBA_ESPERAS_DO_ENVIO-20 60}"
tentativa=1
while :; do
  rm -f "$metadata"
  codigo=0
  "${constroi[@]}" --metadata-file "$metadata" --tag "$etiqueta" --push "$@" || codigo=$?
  [ "$codigo" -ne 0 ] || exit 0
  if [ "$tentativa" -gt "${#esperas[@]}" ]; then
    echo "::error::o envio de $etiqueta falhou $tentativa vezes seguidas" >&2
    exit "$codigo"
  fi
  "${constroi[@]}" "$@" || { echo "::error::a imagem nao constroi; nao se repete" >&2; exit "$codigo"; }
  espera=${esperas[tentativa - 1]}
  echo "::warning::a publicacao de $etiqueta falhou (tentativa $tentativa) e a imagem constroi; repete-se dentro de $espera s" >&2
  sleep "$espera"
  tentativa=$((tentativa + 1))
done
