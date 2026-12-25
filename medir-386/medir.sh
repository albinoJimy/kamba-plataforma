#!/bin/sh
# KAM-386, criterio 5. Corre no no de staging, com o medir-indice-386.yaml ao lado; escreve o relatorio em
# ./kam-386-latencia.json e apaga tudo o que criou. KUBECTL muda o comando (por omissao, `k3s kubectl`).
set -eu
K="${KUBECTL:-k3s kubectl} -n kamba-staging"
NOME=medir-indice-386
IMAGEM=${IMAGEM:-$($K get cronjob verificacao-da-auditoria -o 'jsonpath={.spec.jobTemplate.spec.template.spec.containers[0].image}')}
[ -n "$IMAGEM" ] || { echo "nao achei a imagem da base no CronJob verificacao-da-auditoria" >&2; exit 2; }
echo "imagem da base: $IMAGEM" >&2
if $K get "job/$NOME" >/dev/null 2>&1; then echo "ja ha um job/$NOME: outra medicao a correr?" >&2; exit 2; fi
limpar() { $K delete "job/$NOME" "configmap/$NOME" --ignore-not-found --wait=true >&2; }
trap limpar EXIT
trap 'exit 130' INT TERM
sed "s#__IMAGEM_DA_BASE__#$IMAGEM#" medir-indice-386.yaml | $K create -f - >&2
fim=""
i=0
while [ $i -lt 150 ]; do
  fim=$($K get "job/$NOME" -o 'jsonpath={.status.conditions[?(@.status=="True")].type}')
  case "$fim" in *Complete*|*Failed*) break;; esac
  i=$((i + 1)); sleep 10
done
$K logs "job/$NOME" -c medir > kam-386-latencia.json || :
cat kam-386-latencia.json
case "$fim" in *Failed*) $K get pods -l "app.kubernetes.io/name=$NOME" >&2; exit 1;; *Complete*) ;; *) echo "nao acabou a tempo" >&2; exit 1;; esac
