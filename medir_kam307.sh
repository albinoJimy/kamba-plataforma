#!/usr/bin/env bash
# TEMPORARIO (KAM-307): mede as variantes no runner. Nao fica no ramo final.
set -u
ROOT=$(pwd)
PY=$ROOT/.venv/bin/python
export PYTHONPATH=$ROOT/tools:$ROOT/libs/py-core/src:$ROOT/services/agr/src
OUT=$ROOT/ci/kam307; mkdir -p "$OUT"
cronometro() { # nome comando...
  local nome=$1; shift
  local t0 t1 rc
  t0=$(date +%s.%N); "$@" >"$OUT/$nome.log" 2>&1; rc=$?; t1=$(date +%s.%N)
  printf 'MEDIDA %-28s %8.1f s  rc=%s\n' "$nome" "$(echo "$t1 - $t0" | bc)" "$rc" | tee -a "$OUT/medidas.txt"
}
nproc; python3 --version
for rodada in 1 2; do
  echo "== rodada $rodada" | tee -a "$OUT/medidas.txt"
  # 1. como o coverage-python corre hoje
  cronometro "cov-hoje-libs" $PY -m coverage run --branch --data-file="$OUT/hoje-libs.cov" --source=libs/py-core/src -m unittest discover -s libs/py-core/tests -t libs/py-core/tests
  cronometro "cov-hoje-agr" $PY -m coverage run --branch --data-file="$OUT/hoje-agr.cov" --source=services/agr/src -m unittest discover -s services/agr/tests -t services/agr/tests
  # 2. como o ordem-dos-ensaios corre hoje (duas ordens, sem rastreador, filhos proprios)
  cronometro "ordem-canario" $PY -m ordem_dos_ensaios canario
  cronometro "ordem-hoje-libs" $PY -m ordem_dos_ensaios --root "$ROOT" check --suite libs/py-core/tests --nome libs/py-core
  cronometro "ordem-hoje-agr" $PY -m ordem_dos_ensaios --root "$ROOT" check --suite services/agr/tests --nome services/agr
  # 3. cada ordem, o mesmo corredor, com e sem rastreador
  for s in libs:libs/py-core:libs/py-core/src agr:services/agr:services/agr/src; do
    IFS=: read -r curto base src <<<"$s"
    for ordem in normal inversa; do
      cronometro "sem-$curto-$ordem" $PY -m ordem_dos_ensaios corredor --suite "$ROOT/$base/tests" --topo "$ROOT/$base/tests" --padrao 'test*.py' --ordem $ordem --saida "$OUT/sem-$curto-$ordem-$rodada.json"
      cronometro "com-$curto-$ordem" $PY -m coverage run --branch --data-file="$OUT/com-$curto-$ordem-$rodada.cov" --source="$src" -m ordem_dos_ensaios corredor --suite "$ROOT/$base/tests" --topo "$ROOT/$base/tests" --padrao 'test*.py' --ordem $ordem --saida "$OUT/com-$curto-$ordem-$rodada.json"
    done
  done
done
# veredicto de cada ordem (o TestResult) e a cobertura: a de hoje vs as duas ordens juntas
for j in "$OUT"/*.json; do $PY -c "import json,sys;d=json.load(open(sys.argv[1]));print('VEREDICTO',sys.argv[1].rsplit('/',1)[1],'sucesso=',d['sucesso'],'corridos=',d['corridos'])" "$j"; done
for curto in libs agr; do
  src=libs/py-core/src; [ $curto = agr ] && src=services/agr/src
  $PY -m coverage lcov --data-file="$OUT/hoje-$curto.cov" -o "$OUT/hoje-$curto.lcov" --quiet
  cp "$OUT/com-$curto-normal-1.cov" "$OUT/j-$curto.cov.a"; cp "$OUT/com-$curto-inversa-1.cov" "$OUT/j-$curto.cov.b"
  t0=$(date +%s.%N)
  $PY -m coverage combine --data-file="$OUT/j-$curto.cov" "$OUT/j-$curto.cov.a" "$OUT/j-$curto.cov.b" >/dev/null
  $PY -m coverage lcov --data-file="$OUT/j-$curto.cov" -o "$OUT/juntas-$curto.lcov" --quiet
  t1=$(date +%s.%N); echo "MEDIDA combine+lcov-$curto $(echo "$t1 - $t0" | bc) s"
  for f in hoje juntas; do
    echo "LCOV $f-$curto LF=$(grep -h '^LF:' "$OUT/$f-$curto.lcov" | cut -d: -f2 | paste -sd+ | bc) LH=$(grep -h '^LH:' "$OUT/$f-$curto.lcov" | cut -d: -f2 | paste -sd+ | bc) BRF=$(grep -h '^BRF:' "$OUT/$f-$curto.lcov" | cut -d: -f2 | paste -sd+ | bc) BRH=$(grep -h '^BRH:' "$OUT/$f-$curto.lcov" | cut -d: -f2 | paste -sd+ | bc)"
  done
done
cat "$OUT/medidas.txt"
