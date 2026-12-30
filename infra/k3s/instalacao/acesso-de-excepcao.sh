#!/usr/bin/env bash
# Poe num servidor de `staging` o portao das decisoes de pagamento (KAM-484) e dos nomes de produtos (KAM-503).
#
#   acesso-de-excepcao.sh --ambiente staging --chaves <ficheiro>
#   acesso-de-excepcao.sh --ambiente staging --retirar
#
# Cada linha do ficheiro e `<pessoa> <tipo> <base64> [comentario]`: a chave PUBLICA, e um codigo de quem a
# tem. Com `nomes:<pessoa>`, a chave so decide nomes de produtos; sem isso, decide pagamentos e nomes. Com
# `documentos:<pessoa>`, so ve os documentos dos registos e decide os casos deles (KAM-531). Duas
# chaves da mesma pessoa levam o mesmo codigo. O ficheiro substitui a lista anterior toda.
#
# Corre como root, com a pilha no ar, e volta a correr-se quando a senha do `kamba_breakglass` rodar ou o programa
# mudar. So `staging`: em `prod` corre-se o `consola-de-producao.sh`, que exige mais (KAM-613). Aqui so entram os
# perfis da consola, porque as accoes dos outros sao de um host com Docker. O que os dois fazem esta no `portao.sh`.
#
# Sai com 3 quando recusa o ambiente, com 2 quando a lista nao serve e com 1 no resto.
set -euo pipefail
umask 077

AQUI=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

falhar() { echo "acesso-de-excepcao: $1" >&2; exit "${2:-1}"; }

AMBIENTE="" CHAVES="" RETIRAR=""
while [ $# -gt 0 ]; do
  case "$1" in
    --ambiente) AMBIENTE=${2:-}; shift ;;
    --chaves) CHAVES=${2:-}; shift ;;
    --retirar) RETIRAR=sim ;;
    *) falhar "opcao desconhecida: $1" 2 ;;
  esac
  shift || falhar "falta um valor" 2
done
[ "$AMBIENTE" = staging ] || falhar "ambiente recusado: '${AMBIENTE:-vazio}'; so staging" 3
DITO=$(sed -n 's/^KAMBA_ENV=//p' /etc/kamba/ambiente 2>/dev/null || true)
[ "$DITO" = staging ] || falhar "o /etc/kamba/ambiente deste servidor diz '${DITO:-nada}'; so staging" 3
[ "$(id -u)" = 0 ] || falhar "corre como root"

# shellcheck source=portao.sh
. "$AQUI/portao.sh"
if [ -n "$RETIRAR" ]; then retirar_o_portao; else por_o_portao; fi
