#!/bin/sh
# O antivirus dos documentos das lojas novas (KAM-531). Um processo atende, e outro traz as assinaturas novas de 12 em
# 12 h. Sem assinaturas o `clamd` nao arranca, e os documentos esperam: nenhum entra sem ser visto.
#
# As assinaturas vivem no volume. Num volume vazio descarregam-se antes de abrir a porta.
set -eu
dados=/var/lib/clamav

actualizar() { freshclam --foreground --stdout --config-file=/etc/kamba/antivirus/freshclam.conf; }

# Dez minutos entre tentativas: o servidor da ClamAV fecha a porta a quem insiste.
until ls "$dados"/main.c?d >/dev/null 2>&1; do actualizar || sleep 600; done

# Uma falha aqui nao para nada: a idade das assinaturas tem alerta (`antivirus_assinaturas_antigas`).
while sleep 43200; do actualizar || true; done &

exec clamd --foreground --config-file=/etc/kamba/antivirus/clamd.conf
