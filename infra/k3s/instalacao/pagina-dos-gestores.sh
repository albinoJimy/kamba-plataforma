#!/usr/bin/env bash
# Liga e desliga a pagina dos gestores num servidor com k3s (KAM-653), e diz-lhe quem entra.
#
#   pagina-dos-gestores.sh --ambiente staging|prod --config <no.env> --pessoas <ficheiro> [--ordem '<quando e onde>']
#   pagina-dos-gestores.sh --ambiente staging|prod --retirar
#
# Corre como root, depois do `instalar.sh` com o KAMBA_DOMINIO_DA_GESTAO e do `rede-das-pessoas.sh`, com a pilha no ar. A
# lista tem uma linha por chave, tal e qual a que a pagina da em `/inscrever`. Com a lista vazia a pagina abre e ninguem
# entra: e assim que se inscreve a primeira pessoa. Repete-se com a lista inteira a cada mudanca, e quem sai dela sai logo.
# Cada vez a pagina para uns segundos e toda a gente volta a entrar; a consola nao da por nada.
#
# Em `prod` exige a ordem do fundador, por escrito, menos para tirar chaves: fechar nunca espera por ninguem.
# Liga e desliga tambem o `gestao-porteiro` (KAM-654), que confere as assinaturas com a mesma lista.
# Sai com 3 quando recusa o ambiente ou a ordem, com 2 quando a configuracao ou a lista nao servem e com 1 no resto. Se a
# pagina nao abrir, fica desligada.
set -euo pipefail
umask 077

falhar() { echo "pagina-dos-gestores: $1" >&2; exit "${2:-1}"; }

RAIZ=${KAMBA_RAIZ_DE_ENSAIO:-}
PASTA=$RAIZ/etc/kamba/pagina-dos-gestores
AMBIENTE="" CONFIG="" PESSOAS="" RETIRAR="" ORDEM=""
while [ $# -gt 0 ]; do
  case "$1" in
    --ambiente) AMBIENTE=${2:-}; shift ;;
    --config) CONFIG=${2:-}; shift ;;
    --pessoas) PESSOAS=${2:-}; shift ;;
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

kc() { /usr/local/bin/k3s kubectl -n "kamba-$AMBIENTE" "$@"; }
# A pagina primeiro: e ela que se fecha. Reiniciam-se os dois mesmo que um falhe, e uma versao antiga pode nao trazer o porteiro.
trocar_os_pods() {
  local um mal=0
  for um in gestao gestao-porteiro; do
    [ -n "$(kc get deployment "$um" --ignore-not-found -o name)" ] || continue
    kc rollout restart "deployment/$um" >/dev/null || mal=1
  done
  for um in gestao gestao-porteiro; do
    [ -n "$(kc get deployment "$um" --ignore-not-found -o name)" ] || continue
    kc rollout status "deployment/$um" --timeout=180s >/dev/null 2>&1 || mal=1
  done
  return $mal
}
# Todas as chaves que ja estiveram na lista, para se conferirem as decisoes de quem ja saiu (`db/assinaturas.py`). So cresce.
lembrar() { grep -vxFf "$PASTA/pessoas-de-sempre" <<<"$1" | grep . >> "$PASTA/pessoas-de-sempre" || true; }
desligar() {
  kc delete configmap gestao gestao-pessoas --ignore-not-found >/dev/null || falhar "o cluster nao responde: a pagina pode continuar ligada"
  rm -f "$PASTA/pessoas"
}
o_cluster() {
  [ "$(kc -n kube-system get configmap kamba-ambiente -o 'jsonpath={.data.ambiente}' 2>/dev/null)" = "$AMBIENTE" ] \
    || falhar "o cluster deste servidor nao diz ser $AMBIENTE"
}

ensaio() { [ -z "$RAIZ" ] || falhar "KAMBA_RAIZ_DE_ENSAIO definida: paro antes de tocar no servidor" 4; }

if [ -n "$RETIRAR" ]; then
  ensaio
  o_cluster
  desligar
  [ -n "$(kc get deployment gestao --ignore-not-found -o name)" ] || { echo "retirada: a pagina nao esta nesta versao"; exit 0; }
  trocar_os_pods || falhar "a pagina perdeu a configuracao, mas os Pods dela nao voltaram: kubectl -n kamba-$AMBIENTE get pods"
  echo "retirada: a pagina responde e recusa toda a gente"
  exit 0
fi

# --- A configuracao e a lista -----------------------------------------------

[ -f "$CONFIG" ] || falhar "--config nao e um ficheiro" 2
c() { sed -n "s/^$1=//p" "$CONFIG"; }
[ "$(c KAMBA_ENV)" = "$AMBIENTE" ] || falhar "a configuracao e de outro ambiente" 3
DOMINIO=$(c KAMBA_DOMINIO_DA_GESTAO)
[ -n "$DOMINIO" ] || falhar "falta o KAMBA_DOMINIO_DA_GESTAO na configuracao" 2
[ -f "$PESSOAS" ] || falhar "--pessoas nao e um ficheiro" 2
# Sem comentarios nem linhas vazias: e o que se compara com a lista que la esta.
lista=$(tr -d '\r' < "$PESSOAS" | sed -e 's/#.*$//' -e 's/[[:space:]]*$//' -e '/^$/d')

if [ "$AMBIENTE" = prod ]; then
  # So encurta a que la esta: passa sem ordem.
  if [ -s "$PASTA/pessoas" ] && { [ -z "$lista" ] || ! grep -qvxFf "$PASTA/pessoas" <<<"$lista"; }; then ORDEM="so se tiraram chaves"; fi
  [[ $ORDEM =~ [^[:space:]] ]] && [ "${#ORDEM}" -le 200 ] || falhar "--ordem: diz quando e onde o fundador a deu, ate 200 letras" 3
fi
# Ver documentos e decidir pagamentos sao duas chaves na consola. Juntar os dois numa pessoa pede a ordem em qualquer ambiente, e
# a lista di-lo no perfil (KAM-656).
juntas=$(awk '$2 == "pagamentos+documentos"' <<<"$lista")
if [ -n "$juntas" ] && { [ ! -s "$PASTA/pessoas" ] || grep -qvxFf "$PASTA/pessoas" <<<"$juntas"; }; then
  [[ $ORDEM =~ [^[:space:]] ]] && [ "${#ORDEM}" -le 200 ] \
    || falhar "$(awk '{print $1}' <<<"$juntas" | sort -u | paste -sd' ') com os dois perfis, pagamentos e documentos: pede a ordem do fundador, em --ordem" 3
fi

ensaio
o_cluster
ip link show kamba-pessoas >/dev/null 2>&1 || falhar "a rede privada das pessoas nao esta de pe: corre primeiro o rede-das-pessoas.sh"
[ "$(kc -n kamba-entrada get ingress gestao --ignore-not-found -o 'jsonpath={.spec.rules[0].host}')" = "$DOMINIO" ] \
  || falhar "a entrada da pagina nao esta no cluster com este nome: corre primeiro o instalar.sh com esta configuracao" 2
for um in gestao gestao-porteiro; do
  [ -n "$(kc get deployment "$um" --ignore-not-found -o name)" ] || falhar "esta versao da pilha nao traz o $um"
done
senhas=" $(kc get configmap "kamba-$AMBIENTE-valores-nomes" -o 'jsonpath={.data.nomes}' | tr '\n' ' ') "
for senha in KAMBA_SECRET_DB_GESTAO_PASSWORD KAMBA_SECRET_DB_GESTAO_PORTEIRO_PASSWORD; do
  [[ $senhas == *" $senha "* ]] || falhar "falta a $senha: corre o comando dos segredos e instala a versao outra vez"
done
kc exec deployment/gestao -c gestao -- true >/dev/null 2>&1 || falhar "a pagina nao esta de pe: corre primeiro com --retirar, e depois outra vez"
# Com o leitor da propria pagina, na imagem que esta a correr: uma linha que ela recuse nao chega a escrever-se.
kc exec -i deployment/gestao -c gestao -- node --input-type=module -e '
  import { lerPessoas } from "/app/services/onboarding-web/src/gestao/chaves.ts";
  let texto = ""; for await (const parte of process.stdin) texto += parte;
  try { console.log(`chaves: ${lerPessoas(texto).size}`); } catch (erro) { console.error(erro.message); process.exit(1); }
' <<<"$lista" || falhar "a pagina nao aceita esta lista; nada mudou" 2

# --- Ligar ------------------------------------------------------------------

mkdir -p "$PASTA"
touch "$PASTA/pessoas-de-sempre"
lembrar "$lista"
por() { kc create configmap "$@" --dry-run=client -o yaml | kc apply --server-side --force-conflicts --field-manager=kamba-gestao -f - >/dev/null; }
por gestao-pessoas --from-file=pessoas=/dev/stdin <<<"$lista" || falhar "nao escrevi a lista no cluster"
por gestao --from-literal=KAMBA_GESTAO=1 --from-literal="KAMBA_GESTAO_ENDERECO=https://$DOMINIO:8443" || falhar "nao escrevi a configuracao no cluster"
printf '%s %s\n' "$(date -u +%FT%TZ)" "${ORDEM:-staging}" >> "$PASTA/ordens"
# `/entrar` e `/numero` so existem com a pagina e o porteiro ligados: o `/healthz` responde igual nos dois casos.
if ! trocar_os_pods || ! kc exec deployment/gestao -c gestao -- node -e \
  'Promise.all(["http://127.0.0.1:3019/entrar", process.env.KAMBA_GESTAO_PORTEIRO_URL + "/numero"].map((u) => fetch(u)))
    .then((rs) => process.exit(rs.every((r) => r.status === 200) ? 0 : 1), () => process.exit(1))'; then
  for um in gestao gestao-porteiro; do kc logs "deployment/$um" -c "$um" --tail=5 >&2 || true; done
  desligar
  trocar_os_pods || falhar "a pagina nao subiu, e os Pods dela nao voltaram: kubectl -n kamba-$AMBIENTE get pods"
  falhar "a pagina nao subiu, e ficou desligada; o porque esta no registo acima"
fi
printf '%s\n' "$lista" > "$PASTA/pessoas.novo" && mv -f "$PASTA/pessoas.novo" "$PASTA/pessoas"

# Por onde as pessoas entram: o nome, a porta da rede privada e o certificado.
CA=$(c KAMBA_ACME_CA)
if curl -fsS --max-time 10 ${CA:+--cacert "$CA"} --noproxy "$DOMINIO" --resolve "$DOMINIO:8443:10.90.0.1" -o /dev/null "https://$DOMINIO:8443/healthz"; then
  echo "pronto: https://$DOMINIO:8443, so pela rede privada"
else
  echo "AVISO: a pagina esta ligada, mas ainda nao responde em https://$DOMINIO:8443. O certificado demora uns minutos; se nao" \
    "vier, falta o registo de DNS com o endereco publico. Ve-se com: k3s kubectl -n kamba-entrada get certificate"
fi
