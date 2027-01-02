#!/usr/bin/env bash
# Instala, ou confirma, o k3s num servidor de `staging` (KAM-271) ou de `prod` (KAM-574).
#
#   instalar.sh --ambiente staging|prod --config <no.env> --artefactos <pasta> [--juncao <pasta>]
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
# Tres sitios tem de dizer o mesmo, `staging` ou `prod`: a opcao, a configuracao e o
# /etc/kamba/ambiente do servidor. Este ultimo escreve-o o `host-base` num host de
# `prod`, e num servidor de `staging` escreve-o quem o entrega, a mao, antes: um
# servidor sem marca pode ser qualquer um, e recusa-se. Nada se le nem se escreve
# no servidor antes disto, a nao ser esses ficheiros.

case "$AMBIENTE" in
  staging|prod) ;;
  *) falhar "ambiente recusado: '${AMBIENTE:-vazio}' (--ambiente); so staging ou prod" 3 ;;
esac
o_mesmo() { # <valor> <onde>
  [ "$1" = "$AMBIENTE" ] || falhar "ambiente recusado: '${1:-vazio}' ($2); a opcao diz $AMBIENTE" 3
}
[ -f "$CONFIG" ] || falhar "--config nao e um ficheiro" 2

declare -A CFG=()
CHAVES=" KAMBA_ENV KAMBA_PAPEL KAMBA_NO_NOME KAMBA_IP_PRIVADO KAMBA_IF_PRIVADA KAMBA_PRIMEIRO_IP
 KAMBA_IFS_PUBLICAS KAMBA_PORTAS_PUBLICAS KAMBA_ENTRADA KAMBA_PORTA_DA_ENTRADA KAMBA_PORTA_HTTP
 KAMBA_DOMINIO KAMBA_ACME_EMAIL KAMBA_ACME_DIRECTORIO KAMBA_ACME_CA KAMBA_ACME_CONTA KAMBA_NOS
 KAMBA_PORTA_DAS_PESSOAS KAMBA_DOMINIO_DA_GESTAO "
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

o_mesmo "$(c KAMBA_ENV)" "KAMBA_ENV da configuracao"
MARCA=${KAMBA_RAIZ_DE_ENSAIO:-}/etc/kamba/ambiente
DITOS=""
if [ -e "$MARCA" ]; then DITOS=$(sed -n 's/^KAMBA_ENV=//p' "$MARCA"); fi
# Mais do que uma linha nao e nenhum dos dois: compara-se o texto inteiro.
o_mesmo "$DITOS" "/etc/kamba/ambiente deste servidor"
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
PORTA='[1-9][0-9]{0,4}'
exigir KAMBA_PORTAS_PUBLICAS "($PORTA( $PORTA)*)?"
exigir KAMBA_PORTA_DA_ENTRADA "($PORTA)?"
exigir KAMBA_PORTA_HTTP "($PORTA)?"
exigir KAMBA_PORTA_DAS_PESSOAS "($PORTA)?"
for porta in $(c KAMBA_PORTAS_PUBLICAS) $(c KAMBA_PORTA_DA_ENTRADA) $(c KAMBA_PORTA_HTTP) $(c KAMBA_PORTA_DAS_PESSOAS); do
  [ "$porta" -le 65535 ] || falhar "porta invalida na configuracao" 2
done
exigir KAMBA_ENTRADA 'sim|nao'
NOME='([a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+)?'
exigir KAMBA_DOMINIO "$NOME"
exigir KAMBA_DOMINIO_DA_GESTAO "$NOME"
exigir KAMBA_ACME_EMAIL '([A-Za-z0-9._+-]+@[A-Za-z0-9.-]+)?'
exigir KAMBA_ACME_DIRECTORIO '(https://[A-Za-z0-9._:/-]+)?'
exigir KAMBA_ACME_CA '(/[A-Za-z0-9._/-]+)?'
exigir KAMBA_ACME_CONTA '(/[A-Za-z0-9._/-]+)?'
# `1` e um servidor so, sem rede privada (decisao do fundador de 2026-12-02): a
# interface da rede do cluster e a publica, e as regras fecham-na a tudo o que nao
# esteja em KAMBA_PORTAS_PUBLICAS. Com mais do que um, a rede privada e obrigatoria.
exigir KAMBA_NOS '[1-9][0-9]?'
UM_SO=$([ "$(c KAMBA_NOS)" = 1 ] && echo sim || echo nao)
# A rede privada das pessoas (KAM-653). O k3s usa a 51820 e a 51821 para cifrar o trafego entre os nos.
PORTA_DA_GESTAO=8443
case "$(c KAMBA_PORTA_DAS_PESSOAS)" in 51820|51821) falhar "a KAMBA_PORTA_DAS_PESSOAS e do k3s: escolhe outra" 2 ;; esac
# Fechar so a porta nao cortava quem ja esta ligado: a ligacao mantem-se viva sozinha.
if [ -z "$(c KAMBA_PORTA_DAS_PESSOAS)" ] && ip link show kamba-pessoas >/dev/null 2>&1; then
  falhar "a rede das pessoas esta de pe: para a fechar, corre primeiro rede-das-pessoas.sh --retirar" 2
fi
if [ -n "$(c KAMBA_DOMINIO_DA_GESTAO)" ]; then
  [ -n "$(c KAMBA_DOMINIO)" ] && [ -n "$(c KAMBA_PORTA_DAS_PESSOAS)" ] \
    || falhar "com KAMBA_DOMINIO_DA_GESTAO sao precisos KAMBA_DOMINIO e KAMBA_PORTA_DAS_PESSOAS" 2
  [ "$(c KAMBA_DOMINIO_DA_GESTAO)" != "$(c KAMBA_DOMINIO)" ] || falhar "a pagina dos gestores precisa de um nome so dela" 2
  case " $(c KAMBA_PORTAS_PUBLICAS) $(c KAMBA_PORTA_DA_ENTRADA) $(c KAMBA_PORTA_HTTP) " in
    *" $PORTA_DA_GESTAO "*) falhar "a porta $PORTA_DA_GESTAO e da pagina dos gestores, e nao pode ser publica" 2 ;;
  esac
fi

PAPEL=$(c KAMBA_PAPEL)
for interface in $(c KAMBA_IFS_PUBLICAS); do
  [ "$interface" != "$(c KAMBA_IF_PRIVADA)" ] || [ $UM_SO = sim ] \
    || falhar "a interface privada tambem esta nas publicas: sem rede privada so se instala com KAMBA_NOS=1" 2
done
[ $UM_SO = nao ] || [ "$PAPEL" = primeiro ] || falhar "com KAMBA_NOS=1 nao ha nos a juntar" 2
if [ "$PAPEL" = primeiro ]; then
  [ "$(c KAMBA_PRIMEIRO_IP)" = "$(c KAMBA_IP_PRIVADO)" ] || falhar "no primeiro, KAMBA_PRIMEIRO_IP e o dele" 2
  [ -n "$(c KAMBA_PORTA_DA_ENTRADA)" ] || falhar "no primeiro e preciso KAMBA_PORTA_DA_ENTRADA" 2
  if [ -n "$(c KAMBA_DOMINIO)" ]; then
    [ -n "$(c KAMBA_ACME_EMAIL)" ] || falhar "com dominio e preciso KAMBA_ACME_EMAIL" 2
    [ -n "$(c KAMBA_PORTA_HTTP)" ] || falhar "com dominio e preciso KAMBA_PORTA_HTTP, onde o desafio HTTP-01 chega" 2
  fi
else
  [ -z "$(c KAMBA_DOMINIO)" ] || falhar "o dominio so se da ao primeiro" 2
  for nome in token cliente.crt cliente.key ca.crt; do
    [ -s "${JUNCAO:-$JUNCAO_DO_NO}/$nome" ] || falhar "a pasta de juncao nao tem $nome (da-se em --juncao)" 2
  done
fi

[ "$(id -u)" = 0 ] || falhar "corre como root"
[ "$(uname -m)" = x86_64 ] || falhar "as somas fixadas sao de amd64"
for comando in ip nft ss openssl sha256sum systemctl; do
  command -v "$comando" > /dev/null || falhar "falta o comando $comando"
done
# Um servidor com outro Kubernetes nao e nosso.
if [ -e /etc/kubernetes ] || systemctl cat kubelet.service > /dev/null 2>&1; then
  falhar "ha outro Kubernetes neste servidor"
fi
if [ -e /etc/systemd/system/k3s.service ] && ! grep -q '^Description=k3s da KAMBA' /etc/systemd/system/k3s.service; then
  falhar "ha outro k3s neste servidor"
fi
if systemctl is-enabled --quiet nftables.service 2> /dev/null; then
  falhar "o nftables.service esta ligado e apaga as regras ao arrancar e ao parar: desliga-o primeiro"
fi
ip -o -4 addr show dev "$(c KAMBA_IF_PRIVADA)" 2> /dev/null | grep -qF " $(c KAMBA_IP_PRIVADO)/" \
  || falhar "o KAMBA_IP_PRIVADO nao esta na KAMBA_IF_PRIVADA" 2
for interface in $(c KAMBA_IFS_PUBLICAS); do
  [ -e "/sys/class/net/$interface" ] || falhar "interface publica inexistente: $interface" 2
done
# A lista das interfaces publicas e a barreira: uma esquecida deixava a API aberta.
# Tem de la estar a da rota por omissao, e toda a que tenha um endereco publico.
PRIVADOS='^(10\.|192\.168\.|169\.254\.|127\.|172\.(1[6-9]|2[0-9]|3[01])\.|100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.|f[cd]|fe80:)'
[[ "$(c KAMBA_IP_PRIVADO)" =~ $PRIVADOS ]] || [ $UM_SO = sim ] || falhar "o KAMBA_IP_PRIVADO nao e privado" 2
publica() { case " $(c KAMBA_IFS_PUBLICAS) " in *" $1 "*) return 0 ;; esac; return 1; }
while read -r interface; do
  publica "$interface" || falhar "a rota por omissao sai por $interface, que nao esta em KAMBA_IFS_PUBLICAS" 2
done < <({ ip -o route show default; ip -o -6 route show default; } \
  | awk '{for (i = 1; i < NF; i++) if ($i == "dev") print $(i + 1)}' | sort -u)
while read -r interface endereco; do
  if [[ ! $endereco =~ $PRIVADOS ]]; then
    publica "$interface" || falhar "$interface tem um endereco publico e nao esta em KAMBA_IFS_PUBLICAS" 2
  fi
done < <(ip -o addr show scope global | awk '{sub(/\/.*/, "", $4); print $2, $4}')
# Quem administra por uma interface publica fica de fora quando as regras entrarem.
# So contam as ligacoes que entram numa porta onde o `sshd` escuta: as que ele abre
# para fora (um tunel ate a API, por exemplo) tem uma porta qualquer do lado de ca, e
# nao sao sessoes de ninguem. Medido no primeiro servidor, com um tunel aberto.
ESCUTA_DO_SSHD=" $(ss -Htlnp | awk '/sshd/ {sub(/.*:/, "", $4); print $4}' | sort -u | tr '\n' ' ')"
while read -r local; do
  porta=${local##*:}
  [[ $ESCUTA_DO_SSHD == *" $porta "* ]] || continue
  endereco=${local%:*}
  endereco=${endereco#[}; endereco=${endereco%]}; endereco=${endereco#::ffff:}; endereco=${endereco%%%*}
  interface=$(ip -o addr show | awk -v e="$endereco" '{sub(/\/.*/, "", $4)} $4 == e {print $2; exit}')
  if [ -n "$interface" ] && publica "$interface" && [[ " $(c KAMBA_PORTAS_PUBLICAS) " != *" $porta "* ]]; then
    falhar "ha uma sessao SSH por uma interface publica, e a porta dela nao fica aberta: entra pela rede privada"
  fi
done < <(ss -Htnp state established | awk '/sshd/ {print $3}' | sort -u)
M=/var/lib/rancher/k3s/server/manifests
for rota in "kamba-rota.yaml kamba-$AMBIENTE" "kamba-rota-publica.yaml kamba-entrada"; do
  if [ -e "$M/${rota% *}" ] && [ -z "$(c KAMBA_DOMINIO)" ]; then
    falhar "ha uma rota de entrada e a configuracao nao traz o dominio: apaga $M/${rota% *} e o Ingress entrada do ${rota#* }, e corre outra vez" 2
  fi
done

# --- Os artefactos ----------------------------------------------------------

v() { sed -n "s/^$1=//p" "$AQUI/versoes.env"; }
conferir() { # <ficheiro> <soma>
  [ -f "$1" ] || falhar "artefacto em falta: $(basename "$1")"
  [ "$(sha256sum "$1" | cut -d' ' -f1)" = "$2" ] || falhar "soma divergente: $(basename "$1")"
}
conferir "$ARTEFACTOS/k3s" "$(v K3S_SHA256)"
conferir "$ARTEFACTOS/k3s-airgap-images-amd64.tar.zst" "$(v K3S_IMAGENS_SHA256)"
if [ "$PAPEL" = primeiro ]; then
  conferir "$ARTEFACTOS/cert-manager.yaml" "$(v CERT_MANAGER_SHA256)"
fi
if [ -n "$(c KAMBA_ACME_CONTA)" ]; then
  # So a chave sai do ficheiro: o resto (dono, versao, anotacoes) era do cluster antigo.
  CHAVE_DA_CONTA=$(sed -n 's/^  tls\.key: *//p' "$(c KAMBA_ACME_CONTA)" 2> /dev/null)
  [[ $CHAVE_DA_CONTA =~ ^[A-Za-z0-9+/=]{40,}$ ]] || falhar "KAMBA_ACME_CONTA nao traz um tls.key" 2
fi

# --- Escrever so o que muda -------------------------------------------------

# O conteudo vem da entrada, e nunca por `|`: um `|` punha a funcao num subprocesso,
# e o contador e o `exit` dela perdiam-se. Devolve 1 quando nada mudou.
#
# O terceiro argumento e a marca do que falta fazer depois (reiniciar, recarregar).
# Nasce antes do ficheiro e so se apaga feita: uma corrida que morra a meio nao deixa
# a seguinte julgar que nada mudou.
escrever() { # <destino> <modo> [<marca>]
  local destino=$1 modo=$2 marca=${3:-} novo
  mkdir -p "$(dirname "$destino")" || falhar "nao consigo criar a pasta de $destino"
  novo=$(mktemp "$(dirname "$destino")/.kamba.XXXXXX") || falhar "nao consigo escrever $destino"
  { cat > "$novo" && chmod "$modo" "$novo"; } || falhar "nao consigo escrever $destino"
  [ -s "$novo" ] || { rm -f "$novo"; falhar "conteudo vazio para $destino"; }
  if [ -f "$destino" ] && cmp -s "$novo" "$destino" && [ "$(stat -c %a "$destino")" = "$((10#$modo))" ]; then
    rm -f "$novo"
    return 1
  fi
  if [ -n "$marca" ]; then : > "$marca" || falhar "nao consigo escrever $marca"; fi
  mv -f "$novo" "$destino" || falhar "nao consigo escrever $destino"
  mudou "$destino"
}
copiar() { escrever "$2" "$3" "${4:-}" < "$1"; }
mkdir -p /etc/kamba
REINICIO=/etc/kamba/.por-reiniciar
RECARGA=/etc/kamba/.por-recarregar
REGISTO=/etc/kamba/.por-reiniciar-registo

copiar "$ARTEFACTOS/k3s" /usr/local/bin/k3s 755 $REINICIO || true
copiar "$ARTEFACTOS/k3s-airgap-images-amd64.tar.zst" \
  /var/lib/rancher/k3s/agent/images/k3s-airgap-images-amd64.tar.zst 600 $REINICIO || true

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
    udp sport 67 udp dport 68 accept
    ip6 saddr fe80::/10 udp sport 547 udp dport 546 accept
FIM
  if [ -n "$portas" ]; then echo "    tcp dport { ${portas// /, } } accept"; fi
  if [ -n "$(c KAMBA_PORTA_DAS_PESSOAS)" ]; then echo "    udp dport $(c KAMBA_PORTA_DAS_PESSOAS) accept"; fi
  # O nome da pagina dos gestores tem dois enderecos: o publico, por onde o emissor prova o
  # dominio, e o da rede privada. Um navegador que tente o publico tem de ser recusado ja, para
  # passar ao outro: o silencio demorava. Passa aqui so para levar a recusa, que as duas
  # cadeias de baixo dao: a do servidor, e a do que o DNAT levasse a um Pod.
  if [ -n "$(c KAMBA_DOMINIO_DA_GESTAO)" ]; then
    cat <<FIM
    tcp dport $PORTA_DA_GESTAO accept
    counter drop
  }
  chain gestao_recusada {
    type filter hook input priority -10; policy accept;
    iifname { ${ifs%, } } tcp dport $PORTA_DA_GESTAO reject with tcp reset
  }
  chain gestao_sem_passagem {
    type filter hook forward priority -10; policy accept;
    iifname { ${ifs%, } } meta l4proto tcp ct direction original ct original proto-dst $PORTA_DA_GESTAO reject with tcp reset
  }
}
FIM
  else
    printf '    counter drop\n  }\n}\n'
  fi
}
# Confere-se antes de trocar: um ficheiro que o `nft` recusa deixava o arranque
# seguinte sem regras.
nft -c -f <(regras) || falhar "o nft recusa as regras"
escrever /etc/kamba/k3s-firewall.nft 600 $RECARGA < <(regras) || true
copiar "$AQUI/kamba-k3s-firewall.service" /etc/systemd/system/kamba-k3s-firewall.service 644 $RECARGA || true
ligar() { # <unidade>
  if ! systemctl is-enabled --quiet "$1" 2> /dev/null; then
    systemctl daemon-reload
    systemctl enable --quiet "$1"
    mudou "$1 ligado ao arranque"
  fi
}
ligar kamba-k3s-firewall.service
# O que esta em vigor, sem contadores, contra o que ficou em vigor da ultima vez: a
# tabela existir nao chega, porque uma regra a mais ou a menos tambem a abre.
em_vigor() { nft -s list table inet kamba_k3s 2> /dev/null || true; }
if [ -e $RECARGA ] || [ ! -s /etc/kamba/.regras-em-vigor ] \
  || [ "$(em_vigor)" != "$(cat /etc/kamba/.regras-em-vigor)" ] \
  || ! systemctl is-active --quiet kamba-k3s-firewall.service; then
  systemctl daemon-reload
  # `reload`, e nao `restart`: o k3s depende desta unidade e reiniciava com ela.
  systemctl reload-or-restart kamba-k3s-firewall.service
  [ -n "$(em_vigor)" ] || falhar "as regras de entrada nao ficaram em vigor"
  em_vigor > /etc/kamba/.regras-em-vigor
  rm -f $RECARGA
  mudou "regras de entrada em vigor"
fi

# --- O que se junta: token e certificados do registo ------------------------

if [ "$PAPEL" = primeiro ]; then
  J=$JUNCAO_DO_NO
  R=/etc/kamba/registo-ca
  T=/etc/kamba/registo-tls
  mkdir -p $J $R $T
  if [ ! -s $J/token ]; then escrever $J/token 600 < <(openssl rand -hex 32); fi
  chave() { openssl ecparam -name prime256v1 -genkey -noout; }
  # A configuracao da CA e so esta, e nao a do sistema: o OpenSSL 1.1.1 (Ubuntu 20.04)
  # juntava a extensao `basicConstraints` dele a nossa, e uma CA com a extensao repetida
  # nao valida nada. Medido no primeiro servidor. Uma CA que nao se valide a si propria
  # refaz-se, e os certificados dela com ela.
  config_da_ca() {
    printf '[req]\ndistinguished_name = dn\nx509_extensions = ca\nprompt = no\n[dn]\nCN = kamba-registo\n'
    printf '[ca]\nbasicConstraints = critical,CA:TRUE\nkeyUsage = critical,keyCertSign\nsubjectKeyIdentifier = hash\n'
  }
  if [ ! -s $R/ca.key ] || [ ! -s $R/ca.crt ] || ! openssl verify -CAfile $R/ca.crt $R/ca.crt > /dev/null 2>&1; then
    escrever $R/ca.key 600 < <(chave)
    escrever $R/ca.crt 644 < <(openssl req -x509 -new -key $R/ca.key -days 1825 -config <(config_da_ca))
  fi
  # Com o identificador da chave de quem assina e da propria: o Python 3.13 valida em modo
  # estrito e recusa um certificado sem o primeiro (medido pelo KAM-294).
  assinar() { # <chave> <nome> <extensoes>
    openssl req -new -key "$1" -subj "/CN=$2" \
      | openssl x509 -req -CA $R/ca.crt -CAkey $R/ca.key -CAserial $R/ca.srl -CAcreateserial -days 825 \
          -extfile <(printf '%s\nauthorityKeyIdentifier = keyid,issuer\nsubjectKeyIdentifier = hash\n' "$3") 2> /dev/null
  }
  # Renova-se o que falte, acabe em 30 dias, nao seja desta CA ou nao de o endereco.
  presta() { # <certificado> <chave>
    [ -s "$1" ] && [ -s "$2" ] && openssl x509 -checkend 2592000 -noout -in "$1" > /dev/null \
      && openssl verify -CAfile $R/ca.crt "$1" > /dev/null 2>&1 \
      && [ "$(openssl x509 -in "$1" -noout -pubkey)" = "$(openssl pkey -in "$2" -pubout)" ] \
      && openssl x509 -in "$1" -noout -text | grep -q 'X509v3 Authority Key Identifier'
  }
  if ! presta $T/servidor.crt $T/servidor.key \
    || [[ "$(openssl x509 -in $T/servidor.crt -noout -checkip "$(c KAMBA_IP_PRIVADO)")" != *"does match"* ]]; then
    escrever $T/servidor.key 600 $REGISTO < <(chave)
    escrever $T/servidor.crt 644 $REGISTO < <(assinar $T/servidor.key registo \
      "subjectAltName=DNS:registo.kamba.internal,IP:$(c KAMBA_IP_PRIVADO)
extendedKeyUsage=serverAuth")
  fi
  if ! presta $J/cliente.crt $J/cliente.key; then
    escrever $J/cliente.key 600 < <(chave)
    escrever $J/cliente.crt 644 < <(assinar $J/cliente.key no "extendedKeyUsage=clientAuth")
  fi
  copiar $R/ca.crt $J/ca.crt 644 || true
  copiar $R/ca.crt $T/ca.crt 644 $REGISTO || true
  # O registo corre sem privilegios (65532) e le os certificados desta pasta.
  if [ -n "$(find $T ! -user 65532 -print -quit)" ]; then
    chown -R 65532:65532 $T
    chmod 500 $T
    mudou "dono dos certificados do registo"
  fi
elif [ -n "$JUNCAO" ]; then
  for nome in token cliente.crt cliente.key ca.crt; do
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
  - gateway-api-crd
  - runtimes
FIM
  if [ "$PAPEL" = primeiro ]; then
    echo "cluster-init: true"
  else
    echo "server: https://$(c KAMBA_PRIMEIRO_IP):6443"
  fi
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
escrever /etc/rancher/k3s/config.yaml 600 $REINICIO < <(config_k3s) || true
escrever /etc/rancher/k3s/registries.yaml 600 $REINICIO < <(config_registos) || true
copiar "$AQUI/k3s.service" /etc/systemd/system/k3s.service 644 $REINICIO || true

# --- Os manifestos do cluster, so no primeiro -------------------------------

if [ "$PAPEL" = primeiro ]; then
  DIRECTORIO=$(c KAMBA_ACME_DIRECTORIO)
  preencher() {
    sed -e "s|\"@AMBIENTE@\"|$AMBIENTE|g" -e "s|@AMBIENTE@|$AMBIENTE|g" -e "s|@DOMINIO@|$(c KAMBA_DOMINIO)|g" -e "s|@DOMINIO_DA_GESTAO@|$(c KAMBA_DOMINIO_DA_GESTAO)|g" -e "s|@ACME_EMAIL@|$(c KAMBA_ACME_EMAIL)|g" \
      -e "s|@ACME_DIRECTORIO@|${DIRECTORIO:-https://acme-v02.api.letsencrypt.org/directory}|g" \
      -e "s|@IP_DO_REGISTO@|$(c KAMBA_IP_PRIVADO)|g" \
      -e "s|\"@PORTA_DA_ENTRADA@\"|$(c KAMBA_PORTA_DA_ENTRADA)|g" \
      -e "s|\"@PORTA_HTTP@\"|$(c KAMBA_PORTA_HTTP)|g" \
      -e "s|@ACME_CA_B64@|$([ -z "$(c KAMBA_ACME_CA)" ] || base64 -w0 "$(c KAMBA_ACME_CA)")|g" \
      -e "$([ -n "$(c KAMBA_ACME_CA)" ] && echo 's|x|x|' || echo '/# so com KAMBA_ACME_CA$/d')"
  }
  publicar() { escrever "$M/kamba-$1" 600 < <(preencher < "$AQUI/manifestos/$1") || true; }
  publicar ambiente.yaml
  publicar discos.yaml
  publicar registo.yaml
  publicar espaco-da-entrada.yaml
  # Com a rota antiga ainda la, o Traefik so muda de espaco no fim (`passar_a_entrada`).
  [ -e $M/kamba-rota.yaml ] || publicar entrada.yaml
  # O cert-manager e o manifesto da versao, fixado por soma, com cada imagem trocada pelo
  # digest do `imagens-do-cert-manager.yaml`. Uma imagem que fique por etiqueta recusa.
  cert_manager() {
    local trocas=() imagem
    while read -r imagem; do
      trocas+=(-e "s#${imagem%@*}\([\"' ]\|\$\)#$imagem\1#g")
    done < <(sed -n 's/^  - image: //p' "$AQUI/imagens-do-cert-manager.yaml")
    sed "${trocas[@]}" "$ARTEFACTOS/cert-manager.yaml"
  }
  if cert_manager | grep -E 'jetstack/[a-z-]+:v[0-9.]+' | grep -qv '@sha256:'; then
    falhar "uma imagem do cert-manager ficaria por etiqueta"
  fi
  escrever "$M/kamba-cert-manager.yaml" 600 < <(cert_manager) || true
  if [ -n "$(c KAMBA_DOMINIO)" ]; then
    if [ -n "${CHAVE_DA_CONTA:-}" ]; then
      conta() {
        printf 'apiVersion: v1\nkind: Secret\nmetadata:\n  name: kamba-acme-conta\n  namespace: cert-manager\n'
        printf 'type: Opaque\ndata:\n  tls.key: %s\n' "$CHAVE_DA_CONTA"
      }
      escrever "$M/kamba-acme-conta.yaml" 600 < <(conta) || true
    fi
    publicar emissor.yaml
    [ -e $M/kamba-rota.yaml ] || publicar rota-publica.yaml
  fi
  # A entrada da pagina dos gestores (KAM-653). Sem o nome, sai do cluster: o k3s apaga o que
  # deixa de estar num ficheiro que ja aplicou, e nao o que estava num ficheiro apagado.
  if [ -n "$(c KAMBA_DOMINIO_DA_GESTAO)" ]; then
    publicar entrada-da-gestao.yaml
  elif [ -e $M/kamba-entrada-da-gestao.yaml ]; then
    escrever $M/kamba-entrada-da-gestao.yaml 600 <<< $'apiVersion: v1\nkind: List\nitems: []' || true
  fi
fi

# --- Arrancar, e esperar pelo no --------------------------------------------

ligar k3s.service
if [ -e $REINICIO ]; then
  systemctl daemon-reload
  # Um arranque que falha volta a tentar-se sozinho (`Restart=always`): o primeiro pode
  # estar ocupado. Quem decide se ficou pronto e a espera abaixo, e a marca so se apaga
  # depois dela.
  systemctl restart k3s.service || echo "o k3s ainda nao arrancou: espero por ele"
  mudou "k3s reiniciado"
elif ! systemctl is-active --quiet k3s.service; then
  systemctl start k3s.service || echo "o k3s ainda nao arrancou: espero por ele"
  mudou "k3s arrancado"
fi

no() { k3s kubectl "$1" node "$(c KAMBA_NO_NOME)" "${@:2}"; }
for volta in $(seq 1 200); do
  if systemctl is-active --quiet k3s.service && [ "$(no get -o 'jsonpath={.status.conditions[?(@.type=="Ready")].status}' 2> /dev/null)" = True ]; then break; fi
  [ "$volta" != 200 ] || falhar "o no nao ficou pronto em 10 minutos: journalctl -u k3s"
  sleep 3
done

rm -f $REINICIO

# As etiquetas por aqui, e nao no `config.yaml`: la so contam no registo do no.
etiqueta() { # <nome> <valor>
  if [ "$(no get -o "jsonpath={.metadata.labels.$1}")" != "$2" ]; then
    no label --overwrite "${1//\\/}=$2" > /dev/null
    mudou "etiqueta ${1//\\/}"
  fi
}
etiqueta 'kamba\.registo' "$([ "$PAPEL" = primeiro ] && echo sim || echo nao)"
etiqueta 'kamba\.entrada' "$(c KAMBA_ENTRADA)"
if [ -e $REGISTO ]; then
  if k3s kubectl -n kamba-registo get deploy/registo > /dev/null 2>&1; then
    k3s kubectl -n kamba-registo rollout restart deploy/registo > /dev/null
    mudou "registo reiniciado com os certificados novos"
  fi
  rm -f $REGISTO
fi

# --- A passagem da entrada ao espaco dela (KAM-581) --------------------------
#
# So num servidor instalado antes: a rota e o certificado viviam no espaco da pilha, e o
# Traefik lia la todos os Secrets. O certificado em uso copia-se primeiro, para o emissor
# o adoptar em vez de pedir outro; a rota nova fica pronta com a antiga a servir; so depois
# o Traefik muda, e so com o dominio a responder como antes sai a rota antiga. Falhada a
# meio, corre-se outra vez. O Secret antigo fica: e com ele que a versao anterior deste
# guiao volta atras.

ANTIGO=kamba-$AMBIENTE
# Nasce antes de se apagar a rota antiga e so sai com tudo limpo, como a do reinicio.
LIMPEZA=/etc/kamba/.entrada-por-limpar
ONDE_ESTA="a rota antiga continua a servir"

kc() { k3s kubectl "$@"; }
aguardar() { # <segundos> <o que> <comando...>
  local fim=$((SECONDS + $1)) o_que=$2
  shift 2
  until "$@" > /dev/null 2>&1; do
    [ $SECONDS -lt $fim ] || falhar "a passagem da entrada parou: $o_que; $ONDE_ESTA. Corre outra vez, ou a versao anterior deste guiao para voltar atras"
    sleep 1
  done
}
# Um erro da API nao se confunde com um Secret que nao existe: esse passava a entrada sem certificado.
certificado_vale() { # <espaco>
  local crt
  crt=$(kc -n "$1" get secret entrada-tls --ignore-not-found -o 'jsonpath={.data.tls\.crt}') \
    || falhar "a API nao deixou ler o certificado de $1; $ONDE_ESTA. Corre outra vez"
  [ -n "$crt" ] && base64 -d <<< "$crt" | openssl x509 -checkend 0 -noout > /dev/null 2>&1
}
na_entrada() { # o que se manda ja por TLS, pela entrada deste servidor, com o nome publico
  timeout 10 openssl s_client -connect "$(c KAMBA_IP_PRIVADO):$(c KAMBA_PORTA_DA_ENTRADA)" -servername "$(c KAMBA_DOMINIO)" "$@" 2> /dev/null
}
impressao() { openssl x509 -noout -fingerprint -sha256 2> /dev/null; }
serve_o_novo() {
  local nosso servido
  nosso=$(kc -n kamba-entrada get secret entrada-tls -o 'jsonpath={.data.tls\.crt}' | base64 -d | impressao)
  servido=$(na_entrada < /dev/null | impressao)
  [ -n "$nosso" ] && [ "$nosso" = "$servido" ]
}
# O codigo da resposta a um pedido verdadeiro: o certificado certo nao diz que se chega a borda.
resposta() {
  printf 'GET /sonda HTTP/1.1\r\nHost: %s\r\nConnection: close\r\n\r\n' "$(c KAMBA_DOMINIO)" \
    | na_entrada -quiet | sed -n '1s/^HTTP[^ ]* \([0-9]*\).*/\1/p' || true
}
responde_como_antes() { [ "$(resposta)" = "$1" ]; }
caminho_ate_a_borda() {
  local fixo
  fixo=$(sed -n 's/^      clusterIP: //p' "$AQUI/manifestos/rota-publica.yaml")
  [ "$(kc -n "$ANTIGO" get service entrada -o 'jsonpath={.spec.clusterIP}')" = "$fixo" ] \
    && [[ "$(kc -n "$ANTIGO" get endpointslice -l kubernetes.io/service-name=entrada -o 'jsonpath={.items[*].endpoints[*].conditions.ready}')" == *true* ]]
}
traefik_no_novo() {
  [[ "$(kc -n kube-system get deploy/traefik -o 'jsonpath={.spec.template.spec.containers[0].args}')" == *namespaces=kamba-entrada* ]] \
    && kc -n kube-system rollout status deploy/traefik --timeout=5s
}
certificado_pronto() {
  [ "$(kc -n kamba-entrada get certificate entrada-tls -o 'jsonpath={.status.conditions[?(@.type=="Ready")].status}')" = True ]
}
sem_os_segredos() {
  [ "$(kc auth can-i list secrets -n "$ANTIGO" --as=system:serviceaccount:kube-system:traefik \
    --as-group=system:serviceaccounts --as-group=system:serviceaccounts:kube-system --as-group=system:authenticated 2> /dev/null)" = no ]
}
passar_a_entrada() {
  local antes verbo=create
  aguardar 90 "o espaco kamba-entrada nao apareceu" kc get namespace kamba-entrada
  antes=$(resposta)
  # Copia-se por cima de um que ja acabou: fica assim depois de uma volta atras demorada.
  if ! certificado_vale kamba-entrada && certificado_vale "$ANTIGO"; then
    if [ -n "$(kc -n kamba-entrada get secret entrada-tls --ignore-not-found -o name)" ]; then verbo=replace; fi
    # O valor passa de um comando ao outro, e nao toca no disco nem num argumento.
    kc -n "$ANTIGO" get secret entrada-tls -o go-template='{"apiVersion":"v1","kind":"Secret","type":{{printf "%q" .type}},"metadata":{"name":"entrada-tls","namespace":"kamba-entrada","annotations":{ {{- $v := "" -}}{{range $k, $x := .metadata.annotations}}{{if ne $k "kubectl.kubernetes.io/last-applied-configuration"}}{{$v}}{{printf "%q:%q" $k $x}}{{$v = ","}}{{end}}{{end}} }},"data":{ {{- $v := "" -}}{{range $k, $x := .data}}{{$v}}{{printf "%q:%q" $k $x}}{{$v = ","}}{{end}} }}' \
      | kc $verbo -f - > /dev/null || falhar "o certificado em uso nao se copiou; $ONDE_ESTA"
    mudou "certificado em uso copiado para o kamba-entrada"
  fi
  publicar rota-publica.yaml
  aguardar 120 "o Service entrada nao chega ao proxy-tls (o endereco dele esta tomado, ou a borda nao esta pronta)" caminho_ate_a_borda
  # Sem certificado a copiar, so o Traefik ja mudado leva o desafio ao emissor.
  if certificado_vale kamba-entrada; then
    aguardar 300 "o emissor nao adoptou o certificado copiado" certificado_pronto
  fi
  ONDE_ESTA="o Traefik ja mudou, e a entrada pode estar parada"
  publicar entrada.yaml
  aguardar 180 "o Traefik nao ficou pronto" traefik_no_novo
  aguardar 300 "o certificado nao ficou pronto" certificado_pronto
  aguardar 60 "o dominio nao responde com o certificado do kamba-entrada" serve_o_novo
  aguardar 60 "o dominio nao responde como antes (${antes:-sem resposta})" responde_como_antes "$antes"
  aguardar 60 "a conta do Traefik ainda le os Secrets da pilha" sem_os_segredos
  : > $LIMPEZA
}
limpar_a_rota_antiga() {
  ONDE_ESTA="a rota nova ja serve"
  rm -f $M/kamba-rota.yaml
  # O k3s nao volta a aplicar um ficheiro cuja soma ja viu: sem isto, a versao anterior
  # deste guiao nao repunha a rota. So depois do `rm`: com o ficheiro la, aplicava-o.
  { kc -n kube-system patch addon kamba-rota --type merge -p '{"spec":{"checksum":""}}' \
    && kc -n "$ANTIGO" delete ingress entrada --ignore-not-found; } > /dev/null \
    || falhar "a rota antiga nao se limpou toda; $ONDE_ESTA. Corre outra vez"
  rm -f $LIMPEZA
  mudou "a entrada passou ao espaco kamba-entrada"
}
if [ -e $M/kamba-rota.yaml ]; then passar_a_entrada; fi
if [ -e $LIMPEZA ]; then limpar_a_rota_antiga; fi

echo "pronto: no do papel $PAPEL; mudancas=$MUDANCAS"
