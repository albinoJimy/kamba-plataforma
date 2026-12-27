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
# Corre como root, com a pilha no ar, e volta a correr-se quando a senha do `kamba_breakglass` rodar. So
# `staging`: um host de `prod` leva o portao pelo `infra/modules/host-base`. Aqui so entram os perfis
# da consola, porque as accoes dos outros sao de um host com Docker.
#
# Sai com 3 quando recusa o ambiente, com 2 quando a lista nao serve e com 1 no resto.
set -euo pipefail
umask 077

AQUI=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
PROGRAMA=/usr/local/sbin/kamba-breakglass
SSHD=/etc/ssh/sshd_config.d/50-kamba-breakglass.conf
SUDOERS=/etc/sudoers.d/kamba-breakglass
PERFIS=/etc/kamba/breakglass-perfis
CONFIGURACAO=/etc/kamba/breakglass.env
CHAVES_DO_SSH=/etc/ssh/kamba-breakglass/authorized_keys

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

if [ -n "$RETIRAR" ]; then
  # Sem perfis, uma sessao que ainda entrasse nao abria. O programa e a conta ficam, sem chave nenhuma.
  rm -f "$PERFIS" "$CONFIGURACAO" "$CHAVES_DO_SSH" "$SUDOERS"
  echo "retirado: nenhuma chave entra por este portao"
  exit 0
fi

[ -f "$CHAVES" ] || falhar "--chaves nao e um ficheiro" 2
LINHA='^((nomes|documentos):)?([a-z][a-z0-9-]{1,31}) ((ssh|ecdsa|sk-ssh|sk-ecdsa)-[a-z0-9@.-]+ [A-Za-z0-9+/=]+)( .*)?$'
perfis="" autorizadas="" vistas=" "
while IFS= read -r linha || [ -n "$linha" ]; do
  linha=${linha%$'\r'}
  case "$linha" in ''|'#'*) continue ;; esac
  [[ $linha =~ $LINHA ]] || falhar "linha ilegivel: escreve-se [nomes:|documentos:]<pessoa> <tipo> <base64>" 2
  chave=${BASH_REMATCH[4]} pessoa=${BASH_REMATCH[3]} perfil=${BASH_REMATCH[1]:-pagamentos:}
  ssh-keygen -lf /dev/stdin <<<"$chave" >/dev/null 2>&1 || falhar "uma chave de $pessoa nao e valida" 2
  case "$vistas" in *" ${chave#* } "*) falhar "a mesma chave aparece duas vezes" 2 ;; esac
  vistas+="${chave#* } "
  perfis+="$perfil$pessoa $chave"$'\n'
  autorizadas+="$chave"$'\n'
done < "$CHAVES"
[ -n "$perfis" ] || falhar "a lista nao tem chaves; para fechar o portao, --retirar" 2

FONTE="$AQUI/../../modules/host-base/kamba_breakglass.py"
/usr/bin/python3 -I -c 'import runpy, sys; runpy.run_path(sys.argv[1])' "$FONTE" || falhar "o portao nao corre no Python deste servidor"
for comando in sudo visudo sshd ssh-keygen; do
  command -v "$comando" >/dev/null || falhar "falta o comando $comando"
done
senha=$(/usr/local/bin/k3s kubectl -n kamba-staging get secret kamba-staging-valores \
  -o go-template='{{index .data "KAMBA_SECRET_DB_BREAKGLASS_PASSWORD" | base64decode}}') || falhar "nao li o Secret da pilha"
[ -n "$senha" ] || falhar "a senha do kamba_breakglass esta vazia no Secret"

install -m 0755 "$FONTE" "$PROGRAMA"
id breakglass >/dev/null 2>&1 || useradd --system --create-home --shell "$PROGRAMA" --password '*' breakglass
[ "$(id -Gn breakglass)" = breakglass ] || falhar "a conta breakglass ja existia, e pertence a outros grupos"
usermod --shell "$PROGRAMA" breakglass >/dev/null
grep -qx "$PROGRAMA" /etc/shells || echo "$PROGRAMA" >> /etc/shells

install -d -m 0755 /etc/ssh/kamba-breakglass /etc/ssh/sshd_config.d
printf '%s' "$perfis" | install -m 0600 /dev/stdin "$PERFIS"
printf '%s' "$autorizadas" | install -m 0644 /dev/stdin "$CHAVES_DO_SSH"
install -m 0600 /dev/stdin "$CONFIGURACAO" <<FIM
KAMBA_BREAKGLASS_ESPACO=kamba-staging
KAMBA_BREAKGLASS_CONTENTOR=postgres
KAMBA_DB_NAME=kamba_platform
KAMBA_SECRET_DB_BREAKGLASS_PASSWORD=$senha
FIM
unset senha
# O `sshd` e o `sudoers`: os do `infra/modules/host-base/cloud-init.yaml.tftpl`, sem as accoes de Docker.
install -m 0644 /dev/stdin "$SSHD" <<'FIM'
Match User breakglass
    AuthorizedKeysFile /etc/ssh/kamba-breakglass/authorized_keys
    ForceCommand /usr/local/sbin/kamba-breakglass
    ExposeAuthInfo yes
    DisableForwarding yes
    AllowTcpForwarding no
    AllowStreamLocalForwarding no
    AllowAgentForwarding no
    X11Forwarding no
    PermitTunnel no
    PermitUserRC no
Match all
FIM
novo=$(mktemp)
cat > "$novo" <<'FIM'
Cmnd_Alias KAMBA_BREAKGLASS = /usr/local/sbin/kamba-breakglass sessao
Defaults!KAMBA_BREAKGLASS env_keep += "SSH_USER_AUTH SSH_ORIGINAL_COMMAND"
breakglass ALL=(root) NOPASSWD: KAMBA_BREAKGLASS
FIM
visudo -cqf "$novo" || falhar "o sudoers nao passa no visudo; nao o pus"
install -m 0440 "$novo" "$SUDOERS"
rm -f "$novo"

# O que o `sshd` vai mesmo fazer com esta conta: sem o `Include` da pasta, o bloco nao valia nada.
# Numa variavel, e nao num cano: o `grep -q` fecha-o cedo, e com o `pipefail` um servidor certo recusava-se.
vale=$(sshd -T -C user=breakglass,host=ensaio,addr=192.0.2.9) || vale=""
if ! grep -qix "forcecommand $PROGRAMA" <<<"$vale"; then
  rm -f "$SSHD" "$CHAVES_DO_SSH"
  falhar "o sshd deste servidor nao le o $SSHD: tirei-o, e a conta ficou sem chaves"
fi
systemctl try-reload-or-restart ssh 2>/dev/null || systemctl try-reload-or-restart sshd

echo "pronto: $(printf '%s' "$perfis" | cut -d' ' -f1 | sort -u | wc -l) pessoa(s), $(printf '%s' "$perfis" | wc -l) chave(s)"
echo "entra-se assim: ssh -t breakglass@<servidor> '<prazo ISO 8601 com fuso> <razao>'"
