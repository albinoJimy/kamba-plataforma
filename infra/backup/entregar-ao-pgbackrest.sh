#!/bin/sh
# O `archive_command` do PostgreSQL (KAM-575): pousa o segmento na pasta de entrega, e mais nada.
#
#   archive_command = '/etc/kamba/entregar-ao-pgbackrest.sh --stanza=kamba archive-push %p'
#
# Quem o leva ao fornecedor e outro contentor, o `copia-base`. A base nao fala com a rede, nao tem as
# credenciais da copia, e nada do que la falhe a pode parar.
#
# **Com o destino em baixo a base continua.** O PostgreSQL guarda um segmento enquanto este comando nao
# sair a 0, e um disco cheio pára as escritas de todas as lojas. Por isso, acima do limite da fila ou com o
# disco quase cheio, o segmento deita-se fora e fica a marca `perdido`: entre ele e a copia seguinte nao se
# consegue voltar atras. O alerta toca aos 5 minutos, muito antes.
#
# Recebe os argumentos do pgBackRest, e o nome leva «pgbackrest»: o `backup` recusa um `archive_command` sem ele.
set -u
origem=$3
nome=${origem##*/}
entrega=${KAMBA_COPIA_ENTREGA:-/arquivo}
fila_max_kib=${KAMBA_COPIA_FILA_MAX_KIB:-8388608}
livre_min_pct=${KAMBA_COPIA_LIVRE_MIN_PCT:-15}

# Sem destino configurado nao ha fila: quem a esvazia ainda nao a pediu.
[ -f "$entrega/ligado" ] || exit 0

fila=$(du -sk "$entrega/fila" | cut -f1) || exit 1
usado=$(df -Pk "$entrega" | awk 'NR == 2 { print int($5) }')
if [ "$fila" -ge "$fila_max_kib" ] || [ "$usado" -gt $((100 - livre_min_pct)) ]; then
  : > "$entrega/perdido" || true
  exit 0
fi

# So fica com o nome final o que esta inteiro no disco. Com a hora do original (`-p`), que e a da ultima escrita
# dele: a da entrega adiantava a idade do arquivo o tempo que o segmento esperou.
cp -p "$origem" "$entrega/fila/.$nome" && sync "$entrega/fila/.$nome" &&
  mv "$entrega/fila/.$nome" "$entrega/fila/$nome" && sync "$entrega/fila" && exit 0
rm -f "$entrega/fila/.$nome"
exit 1
