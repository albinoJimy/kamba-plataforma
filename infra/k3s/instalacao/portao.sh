# O que o `acesso-de-excepcao.sh` (staging) e o `consola-de-producao.sh` (prod) fazem de igual: por e tirar o portao da
# consola num servidor com k3s (KAM-484, KAM-613). Le-se com `.` e nao se corre sozinho: a recusa do ambiente e de quem o le.
#
# De quem le: AMBIENTE, CHAVES, AQUI e `falhar`; e, se quiser, ORDEM e uma funcao `exigencias`, que corre com a lista
# ja lida e antes da primeira escrita. `decidem` tem o codigo de cada pessoa com chave de pagamentos.
PROGRAMA=/usr/local/sbin/kamba-breakglass
SSHD=/etc/ssh/sshd_config.d/50-kamba-breakglass.conf
SUDOERS=/etc/sudoers.d/kamba-breakglass
PERFIS=/etc/kamba/breakglass-perfis
CONFIGURACAO=/etc/kamba/breakglass.env
CHAVES_DO_SSH=/etc/ssh/kamba-breakglass/authorized_keys
ESPACO=kamba-$AMBIENTE

retirar_o_portao() {
  # Sem perfis, uma sessao que ainda entrasse nao abria. O programa e a conta ficam, sem chave nenhuma.
  rm -f "$PERFIS" "$CONFIGURACAO" "$CHAVES_DO_SSH" "$SUDOERS"
  echo "retirado: nenhuma chave entra por este portao"
  /usr/local/bin/k3s kubectl -n "$ESPACO" delete configmap kamba-consola --ignore-not-found >/dev/null 2>&1 || true
}

# Sem recuo, por causa dos textos que escreve.
por_o_portao() {
[ -f "$CHAVES" ] || falhar "--chaves nao e um ficheiro" 2
LINHA='^((nomes|documentos):)?([a-z][a-z0-9-]{1,31}) ((ssh|ecdsa|sk-ssh|sk-ecdsa)-[a-z0-9@.-]+ [A-Za-z0-9+/=]+)( .*)?$'
perfis="" autorizadas="" vistas=" " decidem=" "
while IFS= read -r linha || [ -n "$linha" ]; do
  linha=${linha%$'\r'}
  case "$linha" in ''|'#'*) continue ;; esac
  [[ $linha =~ $LINHA ]] || falhar "linha ilegivel: escreve-se [nomes:|documentos:]<pessoa> <tipo> <base64>" 2
  chave=${BASH_REMATCH[4]} pessoa=${BASH_REMATCH[3]} perfil=${BASH_REMATCH[1]:-pagamentos:}
  ssh-keygen -lf /dev/stdin <<<"$chave" >/dev/null 2>&1 || falhar "uma chave de $pessoa nao e valida" 2
  case "$vistas" in *" ${chave#* } "*) falhar "a mesma chave aparece duas vezes" 2 ;; esac
  vistas+="${chave#* } "
  perfis+="$perfil$pessoa $chave"$'\n'
  if [ "$perfil" = pagamentos: ]; then case "$decidem" in *" $pessoa "*) ;; *) decidem+="$pessoa " ;; esac; fi
  autorizadas+="$chave"$'\n'
done < "$CHAVES"
[ -n "$perfis" ] || falhar "a lista nao tem chaves; para fechar o portao, --retirar" 2

# O que so um ambiente exige da lista e do servidor, antes da primeira escrita.
if declare -F exigencias >/dev/null; then exigencias; fi
[ "$(/usr/local/bin/k3s kubectl -n kube-system get configmap kamba-ambiente -o 'jsonpath={.data.ambiente}')" = "$AMBIENTE" ] \
  || falhar "o cluster deste servidor nao diz ser $AMBIENTE" 3

FONTE="$AQUI/../../modules/host-base/kamba_breakglass.py"
/usr/bin/python3 -I -c 'import runpy, sys; runpy.run_path(sys.argv[1])' "$FONTE" || falhar "o portao nao corre no Python deste servidor"
for comando in sudo visudo sshd ssh-keygen; do
  command -v "$comando" >/dev/null || falhar "falta o comando $comando"
done
senha=$(/usr/local/bin/k3s kubectl -n "$ESPACO" get secret "$ESPACO-valores" \
  -o go-template='{{index .data "KAMBA_SECRET_DB_BREAKGLASS_PASSWORD" | base64decode}}') || falhar "nao li o Secret da pilha"
[ -n "$senha" ] || falhar "a senha do kamba_breakglass esta vazia no Secret"

# Ate ao fim, o cluster nao diz que a consola esta certa: um corte a meio deixa o aviso aceso.
/usr/local/bin/k3s kubectl -n "$ESPACO" delete configmap kamba-consola --ignore-not-found >/dev/null || falhar "o cluster nao responde"
install -m 0755 "$FONTE" "$PROGRAMA"
id breakglass >/dev/null 2>&1 || useradd --system --create-home --shell "$PROGRAMA" --password '*' breakglass
[ "$(id -Gn breakglass)" = breakglass ] || falhar "a conta breakglass ja existia, e pertence a outros grupos"
usermod --shell "$PROGRAMA" breakglass >/dev/null
grep -qx "$PROGRAMA" /etc/shells || echo "$PROGRAMA" >> /etc/shells

install -d -m 0755 /etc/ssh/kamba-breakglass /etc/ssh/sshd_config.d
printf '%s' "$perfis" | install -m 0600 /dev/stdin "$PERFIS"
printf '%s' "$autorizadas" | install -m 0644 /dev/stdin "$CHAVES_DO_SSH"
install -m 0600 /dev/stdin "$CONFIGURACAO" <<FIM
KAMBA_BREAKGLASS_ESPACO=$ESPACO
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

# Que programa ficou, para a instalacao seguinte dizer se esta atrasado (KAM-613; `tools/release/consola.py`).
SOMA=$(sha256sum "$PROGRAMA" | cut -d' ' -f1)
/usr/bin/python3 -I -c 'import json, sys
espaco, soma, hora, ordem = sys.argv[1:]
print(json.dumps({"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "kamba-consola", "namespace": espaco},
                  "data": {"sha256": soma, "hora": hora, "ordem": ordem}}))' \
  "$ESPACO" "$SOMA" "$(date -u +%FT%TZ)" "${ORDEM:-}" \
  | /usr/local/bin/k3s kubectl apply --server-side --force-conflicts --field-manager kamba-consola -f - >/dev/null \
  || echo "aviso: a consola ficou posta, mas o cluster nao o sabe: a instalacao seguinte vai dize-la atrasada" >&2
echo "programa: ${SOMA:0:12}"
}
