#!/usr/bin/env bash
# Instala, ou confirma, o k3s num servidor do ambiente de validacao (KAM-271).
#
#   instalar.sh --ambiente staging --config <no.env> --artefactos <pasta> [--juncao <pasta>]
#
# Corre como root em cada servidor. Aplicado outra vez sem nada ter mudado, nao
# escreve nem reinicia nada, e acaba com `mudancas=0`. Sai com 3 quando recusa o
# ambiente, com 2 quando a configuracao nao serve e com 1 no resto.
#
# O `primeiro` deixa em /etc/kamba/juncao o que os outros precisam (o token e o
# certificado de cliente do registo). Essa pasta copia-se por um caminho cifrado,
# da-se em `--juncao`, e apaga-se da copia.
set -euo pipefail
umask 077

AQUI=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
JUNCAO_DO_NO=/etc/kamba/juncao
MUDANCAS=0
REINICIAR=0

falhar() { echo "instalar: $1" >&2; exit "${2:-1}"; }
mudou() { MUDANCAS=$((MUDANCAS + 1)); echo "mudou: $1"; }

AMBIENTE="" CONFIG="" ARTEFACTOS="" JUNCAO=""
while [ $# -gt 0 ]; do
  [ $# -ge 2 ] || falhar "falta o valor de $1" 2
  case "$1" in
    --ambiente) AMBIENTE=$2 ;;
    --config) CONFIG=$2 ;;
    --artefactos) ARTEFACTOS=$2 ;;
    --juncao) JUNCAO=$2 ;;
    *) falhar "opcao desconhecida: $1" 2 ;;
  esac
  shift 2
done

# --- O ambiente, antes de tudo o resto --------------------------------------
#
# Tres sitios tem de dizer `staging`: a opcao, a configuracao e, se existir, o
# /etc/kamba/ambiente que o `host-base` escreve num host de `prod`. Nada se le
# nem se escreve no servidor antes disto, a nao ser esses ficheiros.

so_staging() { # <valor> <onde>
  [ "$1" = staging ] || falhar "ambiente recusado: '${1:-vazio}' ($2); so staging" 3
}

so_staging "$AMBIENTE" "--ambiente"
[ -f "$CONFIG" ] || falhar "--config nao e um ficheiro" 2

declare -A CFG=()
CHAVES=" KAMBA_ENV KAMBA_PAPEL KAMBA_NO_NOME KAMBA_IP_PRIVADO KAMBA_IF_PRIVADA KAMBA_PRIMEIRO_IP
 KAMBA_IFS_PUBLICAS KAMBA_PORTAS_PUBLICAS KAMBA_ENTRADA KAMBA_DOMINIO KAMBA_ACME_EMAIL
 KAMBA_ACME_DIRECTORIO KAMBA_ACME_CA "
CHAVES=${CHAVES//$'\n'/}
while IFS= read -r linha || [ -n "$linha" ]; do
  linha=${linha%$'\r'}
  case "$linha" in ''|'#'*) continue ;; esac
  [[ $linha == *=* ]] || falhar "linha ilegivel na configuracao" 2
  chave=${linha%%=*}
  case "$CHAVES" in *" $chave "*) ;; *) falhar "chave desconhecida na configuracao: $chave" 2 ;; esac
  [ -z "${CFG[$chave]+x}" ] || falhar "chave repetida na configuracao: $chave" 2
  CFG[$chave]=${linha#*=}
done < "$CONFIG"
c() { printf '%s' "${CFG[$1]:-}"; }

so_staging "$(c KAMBA_ENV)" "KAMBA_ENV da configuracao"
MARCA=${KAMBA_RAIZ_DE_ENSAIO:-}/etc/kamba/ambiente
if [ -e "$MARCA" ]; then
  so_staging "$(sed -n 's/^KAMBA_ENV=//p' "$MARCA" | tail -n 1)" "/etc/kamba/ambiente deste servidor"
fi
# A raiz de ensaio so serve para os ensaios da recusa, que nao passam daqui.
[ -z "${KAMBA_RAIZ_DE_ENSAIO:-}" ] || falhar "KAMBA_RAIZ_DE_ENSAIO definida: paro antes de tocar no servidor" 4

# --- A configuracao ---------------------------------------------------------

exigir() { # <chave> <regex>
  [[ "$(c "$1")" =~ ^($2)$ ]] || falhar "$1 em falta ou invalida" 2
}
IP='([0-9]{1,3}\.){3}[0-9]{1,3}'
exigir KAMBA_PAPEL 'primeiro|junta'
exigir KAMBA_NO_NOME '[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?'
exigir KAMBA_IP_PRIVADO "$IP"
exigir KAMBA_PRIMEIRO_IP "$IP"
exigir KAMBA_IF_PRIVADA '[A-Za-z0-9._-]{1,15}'
exigir KAMBA_IFS_PUBLICAS '[A-Za-z0-9._-]{1,15}( [A-Za-z0-9._-]{1,15})*'
exigir KAMBA_PORTAS_PUBLICAS '([0-9]{1,5}( [0-9]{1,5})*)?'
exigir KAMBA_ENTRADA 'sim|nao'
exigir KAMBA_DOMINIO '([a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+)?'
exigir KAMBA_ACME_EMAIL '([A-Za-z0-9._+-]+@[A-Za-z0-9.-]+)?'
exigir KAMBA_ACME_DIRECTORIO '(https://[A-Za-z0-9._:/-]+)?'
exigir KAMBA_ACME_CA '(/[A-Za-z0-9._/-]+)?'

PAPEL=$(c KAMBA_PAPEL)
for interface in $(c KAMBA_IFS_PUBLICAS); do
  [ "$interface" != "$(c KAMBA_IF_PRIVADA)" ] \
    || falhar "a interface privada tambem esta nas publicas: sem rede privada nao se instala" 2
done
if [ "$PAPEL" = primeiro ]; then
  [ "$(c KAMBA_PRIMEIRO_IP)" = "$(c KAMBA_IP_PRIVADO)" ] || falhar "no primeiro, KAMBA_PRIMEIRO_IP e o dele" 2
  if [ -n "$(c KAMBA_DOMINIO)" ]; then
    [ -n "$(c KAMBA_ACME_EMAIL)" ] || falhar "com dominio e preciso KAMBA_ACME_EMAIL" 2
  fi
else
  [ -z "$(c KAMBA_DOMINIO)" ] || falhar "o dominio so se da ao primeiro" 2
  [ -n "$JUNCAO" ] || [ -s "$JUNCAO_DO_NO/token" ] || falhar "falta --juncao" 2
fi

[ "$(id -u)" = 0 ] || falhar "corre como root"
[ "$(uname -m)" = x86_64 ] || falhar "as somas fixadas sao de amd64"
for comando in ip nft ss openssl sha256sum systemctl; do
  command -v "$comando" > /dev/null || falhar "falta o comando $comando"
done
ip -o -4 addr show dev "$(c KAMBA_IF_PRIVADA)" 2> /dev/null | grep -qF " $(c KAMBA_IP_PRIVADO)/" \
  || falhar "o KAMBA_IP_PRIVADO nao esta na KAMBA_IF_PRIVADA" 2
for interface in $(c KAMBA_IFS_PUBLICAS); do
  [ -e "/sys/class/net/$interface" ] || falhar "interface publica inexistente: $interface" 2
done
# A interface da rota por omissao tem de estar tratada como publica: esquecida na
# lista, deixava a API aberta.
anterior=""
for interface in $(ip -o route show default; ip -o -6 route show default) ; do
  [ "$anterior" = dev ] && [[ " $(c KAMBA_IFS_PUBLICAS) " != *" $interface "* ]] \
    && falhar "a rota por omissao sai por $interface, que nao esta em KAMBA_IFS_PUBLICAS" 2
  anterior=$interface
done
# Quem administra por uma interface publica fica de fora quando as regras entrarem.
for local_ip in $(ss -Htn state established '( sport = :22 )' | awk '{sub(/:22$/, "", $3); print $3}' | sort -u); do
  local_ip=${local_ip#[}; local_ip=${local_ip%]}; local_ip=${local_ip%%%*}; local_ip=${local_ip#::ffff:}
  for interface in $(c KAMBA_IFS_PUBLICAS); do
    if ip -o addr show dev "$interface" | grep -qF " $local_ip/" \
      && [[ " $(c KAMBA_PORTAS_PUBLICAS) " != *" 22 "* ]]; then
      falhar "ha uma sessao SSH por uma interface publica, e a 22 nao fica aberta nela: entra pela rede privada"
    fi
  done
done

# --- Os artefactos ----------------------------------------------------------

v() { sed -n "s/^$1=//p" "$AQUI/versoes.env"; }
conferir() { # <ficheiro> <soma>
  [ -f "$1" ] || falhar "artefacto em falta: $(basename "$1")"
  [ "$(sha256sum "$1" | cut -d' ' -f1)" = "$2" ] || falhar "soma divergente: $(basename "$1")"
}
conferir "$ARTEFACTOS/k3s" "$(v K3S_SHA256)"
conferir "$ARTEFACTOS/k3s-airgap-images-amd64.tar.zst" "$(v K3S_IMAGENS_SHA256)"

# --- Escrever so o que muda -------------------------------------------------

# O conteudo vem da entrada, e nunca por `|`: um `|` punha a funcao num subprocesso,
# e o contador e o `exit` dela perdiam-se. Devolve 1 quando nada mudou.
escrever() { # <destino> <modo>
  local destino=$1 modo=$2 novo
  mkdir -p "$(dirname "$destino")" || falhar "nao consigo criar a pasta de $destino"
  novo=$(mktemp "$(dirname "$destino")/.kamba.XXXXXX") || falhar "nao consigo escrever $destino"
  { cat > "$novo" && chmod "$modo" "$novo"; } || falhar "nao consigo escrever $destino"
  [ -s "$novo" ] || { rm -f "$novo"; falhar "conteudo vazio para $destino"; }
  if [ -f "$destino" ] && cmp -s "$novo" "$destino" && [ "$(stat -c %a "$destino")" = "$((10#$modo))" ]; then
    rm -f "$novo"
    return 1
  fi
  mv -f "$novo" "$destino" || falhar "nao consigo escrever $destino"
  mudou "$destino"
}
copiar() { escrever "$2" "$3" < "$1"; }

if copiar "$ARTEFACTOS/k3s" /usr/local/bin/k3s 755; then REINICIAR=1; fi
if copiar "$ARTEFACTOS/k3s-airgap-images-amd64.tar.zst" \
  /var/lib/rancher/k3s/agent/images/k3s-airgap-images-amd64.tar.zst 600; then REINICIAR=1; fi
escrever /etc/kamba/ambiente 644 <<< "KAMBA_ENV=staging" || true

# --- As regras de entrada ---------------------------------------------------
#
# Antes do DNAT (prioridade -150; o NAT e a -100), para que uma porta publicada
# por um Pod ou por um NodePort caia na mesma regra que uma porta do servidor.

regras() {
  local portas ifs
  ifs=$(for i in $(c KAMBA_IFS_PUBLICAS); do printf '"%s", ' "$i"; done)
  portas=$(c KAMBA_PORTAS_PUBLICAS)
  cat <<FIM
table inet kamba_k3s
delete table inet kamba_k3s
table inet kamba_k3s {
  chain entrada_publica {
    type filter hook prerouting priority -150; policy accept;
    iifname != { ${ifs%, } } accept
    ct state established,related accept
    ip protocol icmp accept
    meta l4proto ipv6-icmp accept
FIM
  if [ -n "$portas" ]; then echo "    tcp dport { ${portas// /, } } accept"; fi
  cat <<FIM
    counter drop
  }
}
FIM
}
FIREWALL=0
if escrever /etc/kamba/k3s-firewall.nft 600 < <(regras); then FIREWALL=1; fi
if copiar "$AQUI/kamba-k3s-firewall.service" /etc/systemd/system/kamba-k3s-firewall.service 644; then FIREWALL=1; fi
nft -c -f /etc/kamba/k3s-firewall.nft
if [ $FIREWALL = 1 ] || ! nft list table inet kamba_k3s > /dev/null 2>&1; then
  systemctl daemon-reload
  systemctl enable --quiet kamba-k3s-firewall.service
  systemctl restart kamba-k3s-firewall.service
  if [ $FIREWALL = 0 ]; then mudou "regras de entrada recarregadas"; fi
fi

# --- O que se junta: token e certificados do registo ------------------------

if [ "$PAPEL" = primeiro ]; then
  J=$JUNCAO_DO_NO
  R=/etc/kamba/registo-ca
  T=/etc/kamba/registo-tls
  mkdir -p $J $R $T
  if [ ! -s $J/token ]; then escrever $J/token 600 < <(openssl rand -hex 32); fi
  chave() { openssl ecparam -name prime256v1 -genkey -noout; }
  if [ ! -s $R/ca.key ] || [ ! -s $R/ca.crt ]; then
    escrever $R/ca.key 600 < <(chave)
    escrever $R/ca.crt 644 < <(openssl req -x509 -new -key $R/ca.key -days 1825 \
      -subj "/CN=kamba-registo" -addext basicConstraints=critical,CA:TRUE \
      -addext keyUsage=critical,keyCertSign)
  fi
  assinar() { # <chave> <nome> <extensoes>
    openssl req -new -key "$1" -subj "/CN=$2" \
      | openssl x509 -req -CA $R/ca.crt -CAkey $R/ca.key -CAserial $R/ca.srl -CAcreateserial \
          -days 825 -extfile <(printf '%s\n' "$3") 2> /dev/null
  }
  # Renova-se o que falte ou acabe em 30 dias. A CA nao se troca sozinha.
  if [ ! -s $T/servidor.crt ] || ! openssl x509 -checkend 2592000 -noout -in $T/servidor.crt > /dev/null; then
    escrever $T/servidor.key 600 < <(chave)
    escrever $T/servidor.crt 644 < <(assinar $T/servidor.key registo \
      "subjectAltName=DNS:registo.kamba.internal,IP:$(c KAMBA_IP_PRIVADO)
extendedKeyUsage=serverAuth")
  fi
  if [ ! -s $J/cliente.crt ] || ! openssl x509 -checkend 2592000 -noout -in $J/cliente.crt > /dev/null; then
    escrever $J/cliente.key 600 < <(chave)
    escrever $J/cliente.crt 644 < <(assinar $J/cliente.key no "extendedKeyUsage=clientAuth")
  fi
  copiar $R/ca.crt $J/ca.crt 644 || true
  copiar $R/ca.crt $T/ca.crt 644 || true
  # O registo corre sem privilegios (65532) e le os certificados desta pasta.
  if [ -n "$(find $T ! -user 65532 -print -quit)" ]; then
    chown -R 65532:65532 $T
    chmod 500 $T
  fi
elif [ -n "$JUNCAO" ]; then
  for nome in token cliente.crt cliente.key ca.crt; do
    [ -s "$JUNCAO/$nome" ] || falhar "a pasta de juncao nao tem $nome" 2
    copiar "$JUNCAO/$nome" "$JUNCAO_DO_NO/$nome" 600 || true
  done
fi

# --- A configuracao do k3s --------------------------------------------------

config_k3s() {
  cat <<FIM
node-name: $(c KAMBA_NO_NOME)
node-ip: $(c KAMBA_IP_PRIVADO)
advertise-address: $(c KAMBA_IP_PRIVADO)
bind-address: $(c KAMBA_IP_PRIVADO)
tls-san:
  - $(c KAMBA_IP_PRIVADO)
  - $(c KAMBA_PRIMEIRO_IP)
flannel-iface: $(c KAMBA_IF_PRIVADA)
flannel-backend: wireguard-native
token-file: $JUNCAO_DO_NO/token
write-kubeconfig-mode: "0600"
secrets-encryption: true
disable:
  - traefik
  - servicelb
  - metrics-server
  - local-storage
FIM
  if [ "$PAPEL" = primeiro ]; then
    echo "cluster-init: true"
  else
    echo "server: https://$(c KAMBA_PRIMEIRO_IP):6443"
  fi
  echo "node-label:"
  echo "  - kamba.registo=$([ "$PAPEL" = primeiro ] && echo sim || echo nao)"
  echo "  - kamba.entrada=$(c KAMBA_ENTRADA)"
}
config_registos() {
  cat <<FIM
mirrors:
  "registo.kamba.internal:5000":
    endpoint:
      - "https://$(c KAMBA_PRIMEIRO_IP):5000"
configs:
  "$(c KAMBA_PRIMEIRO_IP):5000":
    tls:
      ca_file: $JUNCAO_DO_NO/ca.crt
      cert_file: $JUNCAO_DO_NO/cliente.crt
      key_file: $JUNCAO_DO_NO/cliente.key
FIM
}
if escrever /etc/rancher/k3s/config.yaml 600 < <(config_k3s); then REINICIAR=1; fi
if escrever /etc/rancher/k3s/registries.yaml 600 < <(config_registos); then REINICIAR=1; fi
if copiar "$AQUI/k3s.service" /etc/systemd/system/k3s.service 644; then REINICIAR=1; fi

# --- Os manifestos do cluster, so no primeiro -------------------------------

if [ "$PAPEL" = primeiro ]; then
  M=/var/lib/rancher/k3s/server/manifests
  DIRECTORIO=$(c KAMBA_ACME_DIRECTORIO)
  preencher() {
    sed -e "s|@DOMINIO@|$(c KAMBA_DOMINIO)|g" -e "s|@ACME_EMAIL@|$(c KAMBA_ACME_EMAIL)|g" \
      -e "s|@ACME_DIRECTORIO@|${DIRECTORIO:-https://acme-v02.api.letsencrypt.org/directory}|g" \
      -e "s|@IP_DO_REGISTO@|$(c KAMBA_IP_PRIVADO)|g"
  }
  publicar() { escrever "$M/kamba-$1" 600 < <(preencher < "$AQUI/manifestos/$1") || true; }
  publicar discos.yaml
  publicar registo.yaml
  publicar entrada.yaml
  if [ -n "$(c KAMBA_ACME_CA)" ]; then
    ca_do_acme() {
      printf 'apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: kamba-acme-ca\n  namespace: kube-system\ndata:\n  ca.pem: |\n'
      sed 's/^/    /' "$(c KAMBA_ACME_CA)"
    }
    escrever "$M/kamba-acme-ca.yaml" 600 < <(ca_do_acme) || true
  fi
  if [ -n "$(c KAMBA_DOMINIO)" ]; then
    publicar rota.yaml
  elif [ -e "$M/kamba-rota.yaml" ]; then
    falhar "ha uma rota de entrada e a configuracao nao traz o dominio: apaga-a a mao com kubectl antes" 2
  fi
fi

# --- Arrancar, e esperar pelo no --------------------------------------------

if [ $REINICIAR = 1 ]; then
  systemctl daemon-reload
  systemctl enable --quiet k3s.service
  systemctl restart k3s.service
elif ! systemctl is-active --quiet k3s.service; then
  systemctl enable --quiet k3s.service
  systemctl start k3s.service
  mudou "k3s arrancado"
fi

for _ in $(seq 1 100); do
  if [ "$(k3s kubectl get node "$(c KAMBA_NO_NOME)" \
    -o 'jsonpath={.status.conditions[?(@.type=="Ready")].status}' 2> /dev/null)" = True ]; then
    echo "pronto: no do papel $PAPEL; mudancas=$MUDANCAS"
    exit 0
  fi
  sleep 3
done
falhar "o no nao ficou pronto em 5 minutos: journalctl -u k3s"
