#!/bin/sh
# As identidades do S3 do `seaweedfs`, num ficheiro do `tmpfs` (KAM-252).
#
#     /bin/sh identidades.sh <comando da imagem> [argumentos...]
#
# Corre **depois** do lancador (KAM-260), que ja pos os segredos no ambiente, e
# **antes** do `/entrypoint.sh` da imagem: escreve o ficheiro que o
# `-s3.config` do `command` le, tira os segredos do ambiente e faz `exec "$@"`.
# Encadeia-se com os outros passos da `entrypoint` (o mTLS do gRPC do KAM-257
# e outro passo, noutro ficheiro do mesmo `tmpfs`): nenhum reescreve o outro.
#
# Porque um ficheiro, e nao o ambiente: a 4.48 so cria identidades a partir do
# `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` **quando nao ha** ficheiro de
# configuracao, e dai sai uma identidade so — a de administracao. A do painel
# precisa de uma politica, e uma politica so se da por ficheiro.
#
# Duas identidades, e mais nenhuma:
#
# * `kamba_sto` — o par do `StorageProvider` (`storage_access_key_id`), com
#   tudo, como a 4.48 o criava do ambiente (KAM-249);
# * `painel_foto` — o par do painel (`storage_painel_access_key_id`), so com
#   `s3:PutObject` em `arn:aws:s3:::<bucket>/t/<36>/media_imagem/<4>/<2>/<36>`,
#   a forma da chave canonica (`t/{tenant}/{classe}/{aaaa}/{mm}/{uuid}`), com
#   um `?` por caracter e sem `*`; e uma recusa (`Deny`) de qualquer chave com
#   mais de cinco `/`, as da chave canonica. O `?` tambem casa a `/`: sem a
#   recusa, a chave podia ter outros segmentos com o mesmo comprimento (medido).
#   Com as duas, a chave tem os segmentos e os comprimentos da canonica; os
#   caracteres, a politica nao os ve (KAM-304). A forma
#   `actions: ["Write:..."]` nao serve: o `Write` da 4.48 inclui o `DELETE`, e
#   a identidade apagava a foto de outro tenant (medido,
#   `docs/evidencia/KAM-252.md`).
#
# Corre com o uid do `weed` (1000:1000 nos *compose* e `runAsUser: 1000` no
# k3s): o ficheiro e 0600, e um passo como root deixava-o ilegivel ao `weed`,
# que entao sai (fecha, medido).
#
# Fecha, e nao abre: um segredo em falta, vazio, com um caracter fora do ASCII
# imprimivel, ou os dois pares com a mesma chave de acesso, e o processo sai
# sem escrever nada. Sem o ficheiro, o `-s3.config` do `command` nao arranca o
# S3. Os valores nunca vao para a saida. A KEK da cifra
# em repouso (KAM-566) confere-se aqui, pela mesma razao.
set -eu
umask 077

PASTA=/tmp/s3
FICHEIRO="$PASTA/identidades.json"
# 36: o comprimento de `xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx` (o tenant e o uuid
# do objecto); 4 e 2: o ano e o mes.
UUID='????????????????????????????????????'
ANO='????'
MES='??'

falhar() {
  echo "seaweedfs-identidades: $1; o S3 nao arranca" >&2
  exit 1
}

# Um valor do cofre, com a forma verificada e as aspas e as barras do JSON
# escapadas. So o ASCII imprimivel, sem espaco: e o que o inventario aceita
# para um segredo opaco, e nada nele parte o JSON depois de escapado.
valor() {
  eval "v=\${$1:-}"
  [ -n "$v" ] || falhar "$1 em falta"
  case "$v" in
    *[!!-~]*) falhar "$1 com um caracter fora do ASCII imprimivel" ;;
  esac
  printf '%s' "$v" | sed 's/[\\"]/\\&/g'
}

ADMIN_CHAVE=$(valor AWS_ACCESS_KEY_ID)
ADMIN_SEGREDO=$(valor AWS_SECRET_ACCESS_KEY)
PAINEL_CHAVE=$(valor KAMBA_SECRET_STORAGE_PAINEL_ACCESS_KEY_ID)
PAINEL_SEGREDO=$(valor KAMBA_SECRET_STORAGE_PAINEL_SECRET_ACCESS_KEY)
# O bucket nao e segredo, mas entra no recurso da politica. So se fixam os
# caracteres (os de um nome de bucket S3), para nada nele partir o JSON nem o
# recurso; a forma inteira valida-a o `config.ts` do `core-ts`.
BUCKET="${KAMBA_STORAGE_BUCKET:-}"
case "$BUCKET" in
  '' | *[!a-z0-9.-]*) falhar "KAMBA_STORAGE_BUCKET em falta ou mal formado" ;;
esac
# A mesma chave de acesso nos dois pares fazia do painel o administrador.
[ "$ADMIN_CHAVE" != "$PAINEL_CHAVE" ] || falhar "os dois pares tem a mesma chave de acesso"

# KAM-566: a KEK com que o servidor embrulha a chave de cada objecto. A 4.48
# le-a do ambiente (`WEED_S3_SSE_KEK`, 64 hexadecimais) e nunca a escreve em
# `/data`. Sem ela arrancava na mesma e recusava cada escrita com 500: aqui
# fecha no arranque, onde se ve. Fica no ambiente, porque e o `weed` que a le.
case "${WEED_S3_SSE_KEK:-}" in
  '' | *[!0-9a-fA-F]*) falhar "WEED_S3_SSE_KEK em falta ou fora do hexadecimal" ;;
esac
[ "${#WEED_S3_SSE_KEK}" -eq 64 ] || falhar "WEED_S3_SSE_KEK sem 64 caracteres"

mkdir -p "$PASTA"
# A politica vai como texto JSON dentro do JSON: as aspas dela escapam-se.
printf '{"identities":[{"name":"kamba_sto","credentials":[{"accessKey":"%s","secretKey":"%s"}],"actions":["Admin","Read","List","Tagging","Write"]},{"name":"painel_foto","credentials":[{"accessKey":"%s","secretKey":"%s"}],"policy_names":["painel_foto"]}],"policies":[{"name":"painel_foto","content":"{\\"Version\\":\\"2012-10-17\\",\\"Statement\\":[{\\"Effect\\":\\"Allow\\",\\"Action\\":[\\"s3:PutObject\\"],\\"Resource\\":[\\"arn:aws:s3:::%s/t/%s/media_imagem/%s/%s/%s\\"]},{\\"Effect\\":\\"Deny\\",\\"Action\\":[\\"s3:PutObject\\"],\\"Resource\\":[\\"arn:aws:s3:::%s/*/*/*/*/*/*/*\\"]}]}"}]}\n' \
  "$ADMIN_CHAVE" "$ADMIN_SEGREDO" "$PAINEL_CHAVE" "$PAINEL_SEGREDO" "$BUCKET" "$UUID" "$ANO" "$MES" "$UUID" "$BUCKET" > "$FICHEIRO"
unset ADMIN_CHAVE ADMIN_SEGREDO PAINEL_CHAVE PAINEL_SEGREDO
# A 4.48 ignora o par do ambiente quando ha ficheiro; tira-se para nenhum filho
# o herdar.
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY \
  KAMBA_SECRET_STORAGE_PAINEL_ACCESS_KEY_ID KAMBA_SECRET_STORAGE_PAINEL_SECRET_ACCESS_KEY
exec "$@"
