#!/bin/bash
# APEX MAP GRAPH2: etap IR (compile_disk.py) na Macu, równolegle do CT100.
# Czyta tylko z ~/apex-ir-mac. Nic nie rusza w CT100, HA ani Apexie. Wynik to LAB (nie do nawigacji).
# Użycie: bash MAC-IR.sh [--check]   (--check: sprawdza wszystko, nie liczy)
set -u
D="${APEX_IR_MAC_DIR:-$HOME/apex-ir-mac}"
CACHE_MIB="${APEX_SQLITE_CACHE_MIB:-12288}"
stop(){ echo "STOP: $*" >&2; exit 2; }
cd "$D" 2>/dev/null || stop "brak katalogu $D (najpierw skopiuj pliki z CT100)"
for c in python3 osmium unzip shasum; do command -v "$c" >/dev/null || stop "brak polecenia $c"; done
for f in routing-poland.pbf routing-source.json evidence/routing-input.sha256 operator.zip; do [ -s "$f" ] || stop "brak pliku $f"; done
[ "$(stat -f %z routing-poland.pbf)" = 449794092 ] || stop "zły rozmiar routing-poland.pbf"
[ "$(stat -f %z routing-source.json)" = 1481 ] || stop "zły rozmiar routing-source.json"
if [ ! -d op ]; then mkdir op && unzip -q operator.zip -d op || stop "rozpakowanie operator.zip"; fi
[ -f op/graph/durable/compile_disk.py ] || stop "brak compile_disk.py w operatorze"
# R4: reguła bramki 14.12 (ostrzeżenia zamiast blokad). Patch nakładany na operator z operator.zip.
if [ -f R4-IR-PATCH.tar ]; then
  tar xf R4-IR-PATCH.tar -C op || stop "rozpakowanie R4-IR-PATCH.tar"
  (cd op && shasum -a 256 -c R4-IR-PATCH.sha256 >/dev/null) || stop "suma patcha R4 niezgodna"
  echo "OK: patch R4 nałożony i sprawdzony"
else echo "UWAGA: brak R4-IR-PATCH.tar, liczę starą regułą (blokady)"; fi
[ -f op/graph/Europe-Warsaw.tzif ] || stop "brak tzif"
FREE_GB=$(df -k "$D" | awk 'NR==2{print int($4/1048576)}'); [ "$FREE_GB" -ge 60 ] || stop "za mało wolnego miejsca: ${FREE_GB} GB"
RAM_GB=$(( $(sysctl -n hw.memsize) / 1073741824 ))
echo "OK: python $(python3 --version 2>&1), osmium $(osmium --version | head -1), RAM ${RAM_GB} GB, wolne ${FREE_GB} GB, cache SQLite ${CACHE_MIB} MiB"
[ "${1:-}" = "--check" ] && { echo "CHECK OK (nic nie liczono)"; exit 0; }
if [ ! -s routing-poland.osm ]; then
  echo "$(date +%T) osmium cat -> routing-poland.osm"
  osmium cat routing-poland.pbf -f osm -o routing-poland.osm.part --overwrite || stop "osmium cat"
  mv routing-poland.osm.part routing-poland.osm
fi
WANT=$(awk '/routing-poland\.osm$/{print $1}' evidence/routing-input.sha256)
[ -n "$WANT" ] || stop "brak sumy .osm w routing-input.sha256"
echo "$(date +%T) sprawdzam sumę routing-poland.osm (ok. 1-2 min)"
GOT=$(shasum -a 256 routing-poland.osm | awk '{print $1}')
if [ "$GOT" != "$WANT" ]; then
  # Różnica tylko w nagłówku: wersja osmium w atrybucie generator (ta sama długość, poprawka w miejscu).
  FROM=$(head -c 4096 routing-poland.osm | grep -o 'generator="osmium/[0-9.]*"' | head -1 | sed 's/generator="//;s/"//'); TO="${APEX_OSM_GENERATOR:-}"
  [ -n "$TO" ] && [ ${#FROM} = ${#TO} ] || stop "SUMA .osm RÓŻNA OD CT100; ustaw APEX_OSM_GENERATOR (np. osmium/1.16.0) tej samej długości co $FROM"
  echo "$(date +%T) poprawiam nagłówek: $FROM -> $TO (bajty 0-4095)"
  python3 - routing-poland.osm "$FROM" "$TO" <<'PY'
import sys
p,a,b=sys.argv[1:4]
with open(p,'r+b') as f:
    h=f.read(4096);assert h.count(a.encode())==1
    f.seek(0);f.write(h.replace(a.encode(),b.encode()))
PY
  GOT=$(shasum -a 256 routing-poland.osm | awk '{print $1}')
  [ "$GOT" = "$WANT" ] || stop "SUMA .osm nadal różna po poprawce nagłówka. Nie liczę. Daj znać Claude."
fi
echo "SUMA .osm ZGODNA z CT100"
[ -e ir ] && [ -z "$(ls -A ir)" ] && rmdir ir
[ -e ir ] && stop "katalog ir już istnieje i nie jest pusty (zostaw go albo przenieś)"
mkdir -p scratch evidence
# miernik postępu co 60 s
( while sleep 60; do
    P=$(pgrep -f "[c]ompile_disk.py" | head -1); [ -n "$P" ] || exit 0
    printf '%s\tsqlite=%s\tspool=%s\trss_kb=%s\n' "$(date -u +%FT%TZ)" \
      "$(stat -f %z scratch/*/source.sqlite 2>/dev/null)" "$(stat -f %z scratch/*/ledger.spool 2>/dev/null)" "$(ps -o rss= -p "$P" | tr -d ' ')" >> evidence/progress-mac.tsv
  done ) &
echo "$(date +%T) START IR (cache ${CACHE_MIB} MiB). Postęp: tail -f $D/evidence/progress-mac.tsv"
APEX_SQLITE_CACHE_MIB="$CACHE_MIB" caffeinate -i python3 -B op/graph/durable/compile_disk.py \
  --xml routing-poland.osm --out ir --source routing-source.json \
  --start 1796601600 --end 1828137600 --tzif op/graph/Europe-Warsaw.tzif --scratch scratch \
  2>&1 | tee evidence/ir-mac.log
RC=${PIPESTATUS[0]}
echo "$(date +%T) KONIEC IR, kod wyjścia $RC"
[ "$RC" = 0 ] && (cd ir && shasum -a 256 * | tee ../evidence/ir-mac.sha256)
exit "$RC"
