#!/usr/bin/env bash
# A rede privada por onde as pessoas da KAMBA chegam a um servidor com k3s (KAM-653): a pagina dos gestores e a consola.
#
#   rede-das-pessoas.sh --ambiente staging|prod --config <no.env> --aparelhos <ficheiro> [--ordem '<quando e onde>']
#   rede-das-pessoas.sh --ambiente staging|prod --retirar
#
# Corre como root, depois do `instalar.sh` com a KAMBA_PORTA_DAS_PESSOAS. Uma linha por aparelho:
#
#   <pessoa> <aparelho> <pagina|consola> <numero de 2 a 254> <chave publica do aparelho>
#
# `pagina` alcanca so a pagina dos gestores; `consola` alcanca a pagina e o SSH. Mais nada, em nenhum dos dois. O numero e
# o ultimo do endereco do aparelho: fica o mesmo quando sai outro. A chave privada nasce no aparelho e nunca vem para aqui.
# Repete-se com a lista inteira a cada mudanca: quem sai da lista deixa de entrar, e os outros nao dao por nada.
#
# Em `prod` exige a ordem do fundador, por escrito, menos para tirar aparelhos: fechar nunca espera por ninguem.
# Sai com 3 quando recusa o ambiente ou a ordem, com 2 quando a configuracao ou a lista nao servem e com 1 no resto.
set -euo pipefail
umask 077

falhar() { echo "rede-das-pessoas: $1" >&2; exit "${2:-1}"; }

REDE=kamba-pessoas
SERVIDOR=10.90.0.1
PORTA_DA_GESTAO=8443
RAIZ=${KAMBA_RAIZ_DE_ENSAIO:-}
PASTA=$RAIZ/etc/kamba/rede-das-pessoas
CONF=$RAIZ/etc/wireguard/$REDE.conf

AMBIENTE="" CONFIG="" APARELHOS="" RETIRAR="" ORDEM=""
while [ $# -gt 0 ]; do
  case "$1" in
    --ambiente) AMBIENTE=${2:-}; shift ;;
    --config) CONFIG=${2:-}; shift ;;
    --aparelhos) APARELHOS=${2:-}; shift ;;
    --ordem) ORDEM=${2:-}; shift ;;
    --retirar) RETIRAR=sim ;;
    *) falhar "opcao desconhecida: $1" 2 ;;
  esac
  shift || falhar "falta um valor" 2
done
case "$AMBIENTE" in staging|prod) ;; *) falhar "ambiente recusado: '${AMBIENTE:-vazio}'; so staging ou prod" 3 ;; esac
DITO=$(sed -n 's/^KAMBA_ENV=//p' "$RAIZ/etc/kamba/ambiente" 2>/dev/null || true)
[ "$DITO" = "$AMBIENTE" ] || falhar "o /etc/kamba/ambiente deste servidor diz '${DITO:-nada}'; a opcao diz $AMBIENTE" 3
[ "$(id -u)" = 0 ] || falhar "corre como root"

ensaio() { [ -z "$RAIZ" ] || falhar "KAMBA_RAIZ_DE_ENSAIO definida: paro antes de tocar no servidor" 4; }

if [ -n "$RETIRAR" ]; then
  ensaio
  # A chave do servidor fica: sem ela, voltar a ligar obrigava a mexer em todos os aparelhos.
  systemctl disable --now "wg-quick@$REDE.service" >/dev/null 2>&1 || true
  if ip link show "$REDE" >/dev/null 2>&1; then ip link delete "$REDE" || falhar "a interface $REDE ainda esta de pe"; fi
  rm -f "$CONF" "$PASTA/aparelhos"
  echo "retirada: nenhum aparelho entra por esta rede"
  exit 0
fi

# --- A configuracao e a lista -----------------------------------------------

[ -f "$CONFIG" ] || falhar "--config nao e um ficheiro" 2
c() { sed -n "s/^$1=//p" "$CONFIG"; }
[ "$(c KAMBA_ENV)" = "$AMBIENTE" ] || falhar "a configuracao e de outro ambiente" 3
PORTA=$(c KAMBA_PORTA_DAS_PESSOAS)
[[ $PORTA =~ ^[1-9][0-9]{0,4}$ ]] || falhar "falta a KAMBA_PORTA_DAS_PESSOAS na configuracao" 2
DOMINIO=$(c KAMBA_DOMINIO)
[ -n "$DOMINIO" ] || falhar "falta o KAMBA_DOMINIO: e por ele que os aparelhos acham o servidor" 2
[ -f "$APARELHOS" ] || falhar "--aparelhos nao e um ficheiro" 2

LINHA='^([a-z][a-z0-9-]{1,31}) ([a-z0-9][a-z0-9-]{0,31}) (pagina|consola) ([1-9][0-9]{0,2}) ([A-Za-z0-9+/]{42}[AEIMQUYcgkosw048]=)$'
lista="" vistos=" " todos="" consolas=""
while IFS= read -r linha || [ -n "$linha" ]; do
  linha=${linha%$'\r'}
  case "$linha" in ''|'#'*) continue ;; esac
  [[ $linha =~ $LINHA ]] || falhar "linha ilegivel: escreve-se <pessoa> <aparelho> <pagina|consola> <numero> <chave publica>" 2
  pessoa=${BASH_REMATCH[1]} aparelho=${BASH_REMATCH[2]} numero=${BASH_REMATCH[4]}
  [ "$numero" -ge 2 ] && [ "$numero" -le 254 ] || falhar "o numero de $pessoa $aparelho tem de ser de 2 a 254" 2
  for unico in "$pessoa/$aparelho" "$numero" "${BASH_REMATCH[5]}"; do
    case "$vistos" in *" $unico "*) falhar "repetido na lista, em $pessoa $aparelho: o aparelho, o numero ou a chave" 2 ;; esac
    vistos+="$unico "
  done
  lista+="$linha"$'\n'
  todos+="${todos:+, }10.90.0.$numero"
  if [ "${BASH_REMATCH[3]}" = consola ]; then consolas+="${consolas:+, }10.90.0.$numero"; fi
done < "$APARELHOS"
[ -n "$lista" ] || falhar "a lista nao tem aparelhos; para fechar a rede, --retirar" 2

if [ "$AMBIENTE" = prod ]; then
  # So encurta a que la esta, ou tira a consola a um aparelho: passa sem ordem.
  if [ -s "$PASTA/aparelhos" ] \
    && ! grep -qvxFf <(cat "$PASTA/aparelhos"; sed 's/ consola / pagina /' "$PASTA/aparelhos") <<<"${lista%$'\n'}"; then
    ORDEM="so se tiraram aparelhos"
  fi
  [[ $ORDEM =~ [^[:space:]] ]] && [ "${#ORDEM}" -le 200 ] || falhar "--ordem: diz quando e onde o fundador a deu, ate 200 letras" 3
fi
ensaio
for comando in wg wg-quick nft ip sshd systemctl; do
  command -v "$comando" >/dev/null || falhar "falta o comando $comando (o pacote wireguard-tools traz o wg)"
done
nft -s list table inet kamba_k3s 2>/dev/null | grep -qx "[[:space:]]*udp dport $PORTA accept" \
  || falhar "as regras de entrada ainda nao abrem a porta $PORTA: corre primeiro o instalar.sh com esta configuracao" 2
# Outra interface com esta rede ficava sem caminho, ou esta com o dela.
if ip -o -4 addr show | awk -v r="$REDE" '$2 != r {print $4}' | grep -q '^10\.90\.0\.'; then
  falhar "a rede 10.90.0.0/24 ja esta noutra interface deste servidor"
fi
SSH=$(sshd -T -C user=breakglass,host=ensaio,addr=10.90.0.2 2>/dev/null | awk '$1 == "port" {print $2}' | sort -nu | paste -sd, -) || SSH=""
[ -n "$SSH" ] || falhar "o sshd nao diz em que porta escuta"

# --- O que cada aparelho alcanca --------------------------------------------
#
# Antes do DNAT, como as do `instalar.sh`: a porta da pagina e a de um Pod. Quem entra pela rede so alcanca o endereco
# do servidor nela, nas portas do perfil; nada segue para os Pods, para a base, para a API do k3s nem para outro aparelho.
# O WireGuard prende cada endereco a chave do aparelho. E ao contrario: o endereco so se alcanca por aqui, nem por um Pod
# nem por quem o force pela Internet, e um Pod tambem nao manda nada aos aparelhos.
regras() {
  cat <<FIM
table inet kamba_pessoas
delete table inet kamba_pessoas
table inet kamba_pessoas {
  chain entrada {
    type filter hook prerouting priority -150; policy accept;
    # As respostas aos aparelhos, e as do proprio servidor quando confere a pagina por este endereco.
    iifname != { "lo", "$REDE" } ct state established,related ip daddr 10.90.0.0/24 accept
    iifname != { "lo", "$REDE" } ip daddr 10.90.0.0/24 counter drop
    iifname != "$REDE" accept
    ip daddr $SERVIDOR icmp type { echo-request, destination-unreachable } accept
    ip saddr { $todos } ip daddr $SERVIDOR tcp dport $PORTA_DA_GESTAO accept
FIM
  if [ -n "$consolas" ]; then echo "    ip saddr { $consolas } ip daddr $SERVIDOR tcp dport { $SSH } accept"; fi
  printf '    counter drop\n  }\n}\n'
}
pares() {
  local pessoa aparelho _ numero chave
  while read -r pessoa aparelho _ numero chave; do
    printf '\n# %s %s\n[Peer]\nPublicKey = %s\nAllowedIPs = 10.90.0.%s/32\n' "$pessoa" "$aparelho" "$chave" "$numero"
  done <<<"${lista%$'\n'}"
}
mkdir -p "$PASTA" "$(dirname "$CONF")"
[ -s "$PASTA/chave" ] || { wg genkey > "$PASTA/.chave" && mv -f "$PASTA/.chave" "$PASTA/chave"; }
PUBLICA=$(wg pubkey < "$PASTA/chave") || falhar "a chave deste servidor nao se le"
if grep -qF " $PUBLICA" <<<"$lista"; then falhar "a lista tem a chave deste servidor como se fosse de um aparelho" 2; fi

nft -c -f <(regras) || falhar "o nft recusa as regras; nada mudou"
guardar() { # <destino>: troca-se inteiro, e um corte a meio deixa o anterior
  cat > "$1.novo" && mv -f "$1.novo" "$1" || falhar "nao consigo escrever $1"
}
regras | guardar "$PASTA/regras.nft"
# As regras carregam-se antes da interface, em cada arranque: sem elas, ela nao sobe.
{
  printf '[Interface]\nAddress = %s/24\nListenPort = %s\nPrivateKey = %s\nPreUp = nft -f %s\n' \
    "$SERVIDOR" "$PORTA" "$(cat "$PASTA/chave")" "$PASTA/regras.nft"
  pares
} | guardar "$CONF"

nft -f "$PASTA/regras.nft"
systemctl enable "wg-quick@$REDE.service" >/dev/null 2>&1 || falhar "nao liguei a rede ao arranque"
if ip link show "$REDE" >/dev/null 2>&1; then
  # So muda o que mudou na lista: quem la fica nao cai.
  wg syncconf "$REDE" <(wg-quick strip "$CONF")
else
  systemctl restart "wg-quick@$REDE.service" || falhar "a rede nao subiu: journalctl -u wg-quick@$REDE"
fi
# O que ficou mesmo, e nao o que se pediu.
[ "$(wg show "$REDE" peers | sort)" = "$(awk '{print $5}' <<<"${lista%$'\n'}" | sort)" ] || falhar "os aparelhos que entram nao sao os da lista"
[ "$(wg show "$REDE" listen-port)" = "$PORTA" ] || falhar "a rede nao escuta na porta $PORTA"
printf '%s' "$lista" | guardar "$PASTA/aparelhos"
printf '%s %s\n' "$(date -u +%FT%TZ)" "${ORDEM:-staging}" >> "$PASTA/ordens"

echo "pronto: $(wc -l <<<"${lista%$'\n'}") aparelho(s)"
while read -r pessoa aparelho perfil numero _; do
  cat <<FIM

--- $pessoa, $aparelho ($perfil): junta-se no aparelho, por baixo da linha PrivateKey
Address = 10.90.0.$numero/32

[Peer]
PublicKey = $PUBLICA
Endpoint = $DOMINIO:$PORTA
AllowedIPs = $SERVIDOR/32
PersistentKeepalive = 25
FIM
done <<<"${lista%$'\n'}"
