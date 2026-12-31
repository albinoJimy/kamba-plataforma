#!/usr/bin/env bash
# Poe num servidor de `prod` com k3s a consola por onde se decidem os pagamentos retidos (KAM-484, KAM-613).
#
#   consola-de-producao.sh --chaves <ficheiro> --ordem '<quando e onde o fundador a deu>'
#   consola-de-producao.sh --retirar
#
# A lista das chaves e a do `acesso-de-excepcao.sh`, que continua a recusar `prod`. Corre como root, com a pilha no ar, e
# repete-se quando a senha do `kamba_breakglass` rodar ou uma versao nova mudar o programa: a instalacao avisa.
#
# Exige mais do que em `staging`, e antes de escrever seja o que for:
#   - a ordem do fundador, por escrito. O guiao nao a confere: guarda-a no cluster, com a hora;
#   - com chaves de pagamentos, pelo menos duas pessoas (decisao do fundador de 2026-12-28). Conta codigos, e nao gente:
#     quem escreve a lista confere que sao mesmo duas;
#   - o SSH fechado a Internet: entra-se pela rede privada (infra/ENVIRONMENTS.md §2.0, KAM-077).
#
# Sai com 3 quando recusa o ambiente ou uma destas, com 2 quando a lista nao serve e com 1 no resto. O `--retirar`, e uma
# lista que so tira chaves da que la esta, pedem so o ambiente: fechar nunca espera por ninguem.
set -euo pipefail
umask 077

AQUI=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

falhar() { echo "consola-de-producao: $1" >&2; exit "${2:-1}"; }

AMBIENTE=prod CHAVES="" RETIRAR="" ORDEM=""
while [ $# -gt 0 ]; do
  case "$1" in
    --chaves) CHAVES=${2:-}; shift ;;
    --ordem) ORDEM=${2:-}; shift ;;
    --retirar) RETIRAR=sim ;;
    *) falhar "opcao desconhecida: $1" 2 ;;
  esac
  shift || falhar "falta um valor" 2
done
DITO=$(sed -n 's/^KAMBA_ENV=//p' /etc/kamba/ambiente 2>/dev/null || true)
[ "$DITO" = prod ] || falhar "o /etc/kamba/ambiente deste servidor diz '${DITO:-nada}'; so prod" 3
[ "$(id -u)" = 0 ] || falhar "corre como root"

exigencias() {
  # Tirar uma chave roubada nao espera por ninguem: uma lista que so encurta a que la esta passa ja daqui.
  if [ -s "$PERFIS" ] && [ "$(printf %s "$perfis" | wc -l)" -lt "$(wc -l < "$PERFIS")" ] \
    && ! grep -qvxFf "$PERFIS" <<<"${perfis%$'\n'}"; then
    ORDEM="so se tiraram chaves"
    return 0
  fi
  [[ $ORDEM =~ [^[:space:]] ]] && [ "${#ORDEM}" -le 200 ] || falhar "--ordem: diz quando e onde o fundador a deu, ate 200 letras" 3
  [ -z "${decidem// /}" ] || [ "$(wc -w <<<"$decidem")" -ge 2 ] \
    || falhar "as chaves de pagamentos sao todas da mesma pessoa: em producao sao precisas duas" 3
  # So se leem as regras que o `instalar.sh` escreveu, tal e qual: numas mexidas a mao nao se adivinha o que esta aberto.
  local regras portas porta abertas
  regras=$(nft -s list table inet kamba_k3s 2>/dev/null) || regras=""
  [ -n "$regras" ] && [ "$regras" = "$(cat /etc/kamba/.regras-em-vigor 2>/dev/null)" ] \
    || falhar "as regras de entrada em vigor nao sao as do instalar.sh: nao se sabe se o SSH esta aberto a Internet" 3
  abertas=" $(sed -n 's/.*tcp dport \(.*\) accept.*/\1/p' <<<"$regras" | tr -d '{},' | tr -s ' \n' ' ') "
  # As que o `sshd` diz, com as do `ListenAddress`, e as onde ele, ou o systemd por ele, ja escuta.
  portas=$(sshd -T -C user=breakglass,host=ensaio,addr=192.0.2.9 2>/dev/null \
    | awk '$1 == "port" {print $2} $1 == "listenaddress" {sub(/.*:/, "", $2); print $2}') || portas=""
  [ -n "$portas" ] || falhar "o sshd nao diz em que porta escuta" 3
  portas+=" $(ss -Htlnp | awk '/"sshd"|"systemd"/ {sub(/.*:/, "", $4); print $4}')"
  for porta in $portas; do
    case "$abertas" in
      *" $porta "*) falhar "a porta $porta do SSH esta aberta a Internet (KAMBA_PORTAS_PUBLICAS): em producao entra-se pela rede privada" 3 ;;
    esac
  done
}

# shellcheck source=portao.sh
. "$AQUI/portao.sh"
if [ -n "$RETIRAR" ]; then retirar_o_portao; else por_o_portao; fi
