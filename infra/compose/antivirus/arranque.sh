#!/bin/sh
# O antivirus dos documentos das lojas novas (KAM-531). Um processo atende, e outro traz as assinaturas novas de 12 em
# 12 h. Sem assinaturas o `clamd` nao arranca, e nenhum documento entra sem ser visto.
#
# As assinaturas vivem no volume. A imagem traz as do dia em que foi feita: num volume vazio comeca-se por essas, e o
# arranque nao depende da rede. A 2026-12-28 dependia, e a primeira instalacao em `staging` reverteu.
set -eu
dados=/var/log/clamav

for nome in main daily bytecode; do
  if ! ls "$dados/$nome".c?d >/dev/null 2>&1; then
    # Copia-se com outro nome: um arranque interrompido a meio nao deixa um ficheiro cortado com o nome certo.
    cp "/var/lib/clamav/$nome.cvd" "$dados/$nome.parcial"
    mv "$dados/$nome.parcial" "$dados/$nome.cvd"
  fi
done

# So depois de o `clamd` responder, para nao disputar o arranque: a 2026-12-28 em `staging` as duas coisas correram juntas e
# partilharam o mesmo processador. Uma falha aqui nao para nada: a idade das assinaturas tem alerta
# (`antivirus_assinaturas_antigas`). Uma hora entre tentativas: o servidor da ClamAV fecha a porta a quem insiste.
(
  until clamdscan --config-file=/etc/kamba/antivirus/clamd.conf --ping 1 >/dev/null 2>&1; do sleep 5; done
  while :; do
    if freshclam --foreground --stdout --config-file=/etc/kamba/antivirus/freshclam.conf; then sleep 43200; else sleep 3600; fi
  done
) &

exec clamd --foreground --config-file=/etc/kamba/antivirus/clamd.conf
