#!/bin/bash
# Emisja grafu GRAPH2 (emit, parity, structural) na Macu z IR w ~/apex-ir-mac/ir, kodem operatora R4.2 (~/apex-ir-mac/op-r42).
# Wynik: ~/apex-ir-mac/seed-emit (graph-emission + sumy). Nic nie dotyka CT100.
set -eu
B="$HOME/apex-ir-mac"; OP="$B/op-r42"; IR="$B/ir"; SE="$B/seed-emit"; SC="$B/scratch-emit"
[ -f "$OP/graph/durable/emit_disk.py" ] || { echo "Brak $OP (uruchom najpierw HOTFIX-R42.sh)"; exit 1; }
[ -f "$IR/ir-manifest.json" ] || { echo "Brak IR w $IR"; exit 1; }
[ ! -e "$SE" ] || { echo "Istnieje $SE. Nic nie kasuje; usun go lub zmien nazwe i uruchom ponownie."; exit 1; }
if [ -e "$SC" ]; then echo "Istnieje $SC (stary scratch). Usun go (rm -rf $SC) i uruchom ponownie."; exit 1; fi
( cd "$OP" && shasum -a 256 -c SHA256SUMS | grep -v ': OK$' ) && { echo "Operator niezgodny z sumami"; exit 1; } || true
mkdir -p "$SE" "$SC"
export APEX_BUILD_SPEC="$OP/BUILD-INPUTS.json" APEX_SQLITE_CACHE_MIB=${APEX_SQLITE_CACHE_MIB:-12288} SQLITE_TMPDIR="$SC" PYTHONDONTWRITEBYTECODE=1 LC_ALL=en_US.UTF-8 LANG=en_US.UTF-8
echo "python: $(python3 --version) sqlite: $(python3 -c 'import sqlite3;print(sqlite3.sqlite_version)') cache ${APEX_SQLITE_CACHE_MIB} MiB"
LOG="$SE/mac-emit.log"
( while sleep 60; do printf '%s emission=%s scratch=%s\n' "$(date -u +%FT%TZ)" "$(du -sk "$SE/graph-emission" 2>/dev/null | cut -f1)KB" "$(du -sk "$SC" 2>/dev/null | cut -f1)KB"; done ) >> "$LOG" &
MON=$!
trap 'kill $MON 2>/dev/null || true' EXIT
for ph in emit parity structural; do
  echo "$(date +%H:%M:%S) START $ph" | tee -a "$LOG"
  caffeinate -i python3 -I -B "$OP/graph/durable/emit_disk.py" "$ph" "$IR" "$SE/graph-emission" "$SC" 2>&1 | tee -a "$LOG"
  echo "$(date +%H:%M:%S) KONIEC $ph" | tee -a "$LOG"
done
kill $MON 2>/dev/null || true
( cd "$SE" && find graph-emission -type f | sort | while read -r f; do shasum -a 256 "$f"; done > SEED-EMIT.sha256 )
shasum -a 256 "$IR/ir-manifest.json" | cut -d' ' -f1 > "$SE/ir-manifest.sha256"
echo "KONIEC EMISJI, pliki: $(wc -l < "$SE/SEED-EMIT.sha256"), rozmiar: $(du -sh "$SE" | cut -f1)"
