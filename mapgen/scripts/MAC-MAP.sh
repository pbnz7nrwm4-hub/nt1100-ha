#!/bin/bash
# Cała mapa GRAPH2 (etapy po grafie) na Macu. Wznawialna: etap z gotowym wynikiem jest pomijany.
# Wejścia: ~/apex-map-mac/ws (z FETCH-FROM-CT100.sh), ~/apex-map-mac/poland.osm.pbf, IR w ~/apex-ir-mac/ir, emisja w ~/apex-ir-mac/seed-emit/graph-emission,
# operator R4.2 w ~/apex-ir-mac/op-r42. Postęp: ~/apex-map-mac/status.json oraz ~/apex-map-mac/map.log. Niczego nie robi na CT100.
set -uo pipefail
M="$HOME/apex-map-mac"; W="${MAPGEN_WS:-$M/ws}"; OP="$HOME/apex-ir-mac/op-r42"; IRS="$HOME/apex-ir-mac/ir"; EMS="$HOME/apex-ir-mac/seed-emit/graph-emission"
PBF="$M/poland.osm.pbf"; LOG="$M/map.log"; ST="$M/status.json"
TOTAL=7; N=0; STARTED=$(date -u +%FT%TZ)
status() { # stan etap komunikat
  printf '{"state":"%s","stage":"%s","stage_index":%s,"stages_total":%s,"message":"%s","started":"%s","updated":"%s"}\n' "$1" "$2" "$N" "$TOTAL" "$3" "$STARTED" "$(date -u +%FT%TZ)" > "$ST.tmp" && mv "$ST.tmp" "$ST"; }
die() { status failed "$1" "$2"; echo "STOP [$1]: $2" | tee -a "$LOG"; exit 2; }
begin() { N=$((N+1)); status running "$1" "start"; echo "$(date +%H:%M:%S) START $1" | tee -a "$LOG"; }
done_() { echo "$(date +%H:%M:%S) KONIEC $1" | tee -a "$LOG"; status running "$1" "done"; }
( while sleep 60; do
    s=$(du -sk "$W/scratch" 2>/dev/null | cut -f1); o=$(du -sk "$W/offline-map" 2>/dev/null | cut -f1)
    printf '{"state":"running","stage":"%s","stage_index":%s,"stages_total":%s,"scratch_kb":%s,"offline_map_kb":%s,"started":"%s","updated":"%s"}\n' "$(cat "$M/.stage" 2>/dev/null)" "$(cat "$M/.n" 2>/dev/null || echo 0)" "$TOTAL" "${s:-0}" "${o:-0}" "$STARTED" "$(date -u +%FT%TZ)" > "$ST.tmp" && mv "$ST.tmp" "$ST"
  done ) &
MON=$!
trap 'kill $MON 2>/dev/null || true' EXIT
mark() { printf '%s\n' "$1" > "$M/.stage"; printf '%s\n' "$N" > "$M/.n"; }

begin CHECK_INPUTS; mark CHECK_INPUTS
for f in "$PBF" "$W/build-inputs.json" "$W/source.json" "$W/routing-source.json" "$W/poi-snapshot.json" "$W/bin/apex-build-prg.sh" "$IRS/ir-manifest.json" "$EMS/emission.json" "$OP/assemble.py" "$OP/prepare_styles.py"; do [ -e "$f" ] || die CHECK_INPUTS "brak $f"; done
for c in osmium tippecanoe python3 shasum gzip; do command -v $c >/dev/null || die CHECK_INPUTS "brak narzedzia $c"; done
python3 - "$W/build-inputs.json" "$PBF" <<'PY' || die CHECK_INPUTS "PBF niezgodny z build-inputs"
import json,sys,hashlib,os
p=json.load(open(sys.argv[1]))['poland'];f=sys.argv[2]
assert os.path.getsize(f)==p['bytes'],'rozmiar PBF'
h=hashlib.sha256()
with open(f,'rb') as r:
    for b in iter(lambda:r.read(1<<20),b''):h.update(b)
assert h.hexdigest()==p['sha256'],'SHA PBF'
print('PBF zgodny:',p['bytes'],'B')
PY
( cd "$OP" && shasum -a 256 -c SHA256SUMS >/dev/null 2>&1 ) || die CHECK_INPUTS "operator niezgodny z sumami"
[ -e "$W/ir" ] || { cp -Rc "$IRS" "$W/ir" 2>/dev/null || cp -R "$IRS" "$W/ir"; }
[ -e "$W/graph-emission" ] || { cp -Rc "$EMS" "$W/graph-emission" 2>/dev/null || cp -R "$EMS" "$W/graph-emission"; }
mkdir -p "$W/scratch" "$W/evidence"
{ echo "MAC_MAP stages after graph: tiles, addresses, places, assemble"; echo "osmium: $(osmium --version | head -1)"; echo "tippecanoe: $(tippecanoe --version 2>&1 | head -1)"; echo "python: $(python3 --version 2>&1)"; echo "host: $(sw_vers -productVersion 2>/dev/null)"; } > "$W/evidence/mac-map-origin.txt"
export TMPDIR="$W/scratch" APEX_EVIDENCE_DIR="$W/evidence"
APEX_OSMIUM_REAL=$(command -v osmium); export APEX_OSMIUM_REAL
export PATH="$W/bin:$PATH" APEX_GRAPH2_NONROUTING=1
BBOX=$(python3 -c "import json;print(','.join(map(str,json.load(open('$W/build-inputs.json'))['overture_bbox'])))")
# 17.12: zmienne snapshotu POI/Overture ustawiane TU, dla wszystkich etapow (dawniej tylko w etapie kafli: przy wznowieniu rdzen i a_poi.nta szly z surowego OSM = Maldor/Bliska)
export APEX_PRG_LINES="$W/scratch/prg.geojsonseq" MAPA_POI_SNAPSHOT="$W/poi-snapshot.json" APEX_MAP_BETA=1 APEX_PARALEL=${APEX_PARALEL:-4}
export MAPA_APEX_BUDYNKI=pelne MAPA_APEX_PRZEGLAD=1 MAPA_APEX_TLO_EUROPA=0 MAPA_APEX_TUNELE=1 MAPA_APEX_LIMITY=1 MAPA_APEX_PASY=1 MAPA_APEX_GRUNTOWE=1 MAPA_APEX_PROMY=1 MAPA_APEX_ZNAKI_STOP=1 MAPA_APEX_PRZEJAZDY_KOLEJOWE=1 MAPA_APEX_BRODY=1 MAPA_APEX_SZCZYTY=1 MAPA_APEX_ZRODLA=1 MAPA_APEX_POI_DODATKOWE=postoj,uslugi,kemping MAPA_APEX_BARY=1 MAPA_APEX_SZLABANY=1 MAPA_POI_BEZ=
done_ CHECK_INPUTS

begin WIKIPEDIA; mark WIKIPEDIA
if [ "${MAC_WIKI:-1}" = 1 ]; then
  ( cd "$W" && python3 bin/miejsca.py "$PBF" "$W/miejsca.json" --cache "$W/wiki-cache.json" ) 2>&1 | tail -5 | tee -a "$LOG" || die WIKIPEDIA "miejsca.py nie powiodl sie"
fi
[ -s "$W/miejsca.json" ] || die WIKIPEDIA "brak miejsca.json"
done_ WIKIPEDIA

begin DEM; mark DEM
mkdir -p "$W/dem"
( cd "$W" && python3 bin/dem.py "$W" --bbox "$BBOX" --maxzoom 10 ) 2>&1 | tail -3 | tee -a "$LOG" || die DEM "dem.py nie powiodl sie"
[ -d "$W/dem/10" ] || die DEM "brak dem/10"
done_ DEM

begin TILES_PMTILES_PRG; mark TILES_PMTILES_PRG
if [ -e "$W/offline-map/map.pmtiles" ] && [ -s "$W/offline-map/map.pmtiles" ] && [ -e "$W/.tiles-done" ]; then echo "kafelki juz gotowe, pomijam" | tee -a "$LOG"; else
  [ ! -e "$W/offline-map" ] || die TILES_PMTILES_PRG "istnieje niepelny $W/offline-map (usun go recznie i uruchom ponownie)"
  gzip -dc "$OP/prg/prg-lines.geojsonseq.gz" > "$W/scratch/prg.geojsonseq"
  ( cd "$W" && APEX_RAPORT_KAFLE="$W/evidence/vector-layers.json" caffeinate -i bash bin/apex-build-prg.sh "$PBF" "$W/offline-map" "$W/glyphs" ) 2>&1 | tee -a "$LOG" || die TILES_PMTILES_PRG "apex-build-prg.sh nie powiodl sie"
  [ -s "$W/offline-map/map.pmtiles" ] || die TILES_PMTILES_PRG "brak map.pmtiles"
  python3 "$OP/prepare_styles.py" "$W/offline-map" 2>&1 | tee -a "$LOG"
  : > "$W/.tiles-done"
fi
done_ TILES_PMTILES_PRG

begin ADDRESSES_POI_HEIGHTS; mark ADDRESSES_POI_HEIGHTS
if [ ! -e "$W/.core-done" ]; then
  # Niedokonczony wynik z nieudanego podejscia (znacznik .core-done nie istnieje) jest usuwany, bo build_map wymaga nowego katalogu.
  [ -n "$W" ] && [ -d "$W/offline-map/core" ] && rm -rf "$W/offline-map/core"
  ln -sfn "$W/dem" "$W/offline-map/dem"
  ( cd "$W" && MAPA_APEX_POI="$W/poi-extra.json" caffeinate -i python3 bin/build_map.py "$PBF" "$W/offline-map/core" ) 2>&1 | tail -20 | tee -a "$LOG"
  rm -f "$W/offline-map/dem"
  [ -d "$W/offline-map/core" ] && [ -s "$W/poi-extra.json" ] || die ADDRESSES_POI_HEIGHTS "brak core lub poi-extra.json"
  shasum -a 256 "$W/poi-snapshot.json" > "$W/evidence/poi-snapshot.sha256"
  : > "$W/.core-done"
fi
done_ ADDRESSES_POI_HEIGHTS

begin INTERESTING_PLACES; mark INTERESTING_PLACES
if [ ! -e "$W/.places-done" ]; then
  osmium tags-filter "$PBF" nwr/tourism=viewpoint,museum,attraction nwr/mountain_pass=yes nwr/natural=saddle,waterfall,cave_entrance,peak nwr/waterway=waterfall nwr/historic=castle,manor,palace,fort,ruins nwr/castle_type nwr/heritage nwr/heritage:operator nwr/man_made=lighthouse,tower -o "$W/ciekawe-osm.pbf" --overwrite || die INTERESTING_PLACES "osmium tags-filter"
  osmium export "$W/ciekawe-osm.pbf" -f geojsonseq -o "$W/ciekawe-osm.jsonl" --overwrite || die INTERESTING_PLACES "osmium export"
  ( cd "$W" && python3 bin/apex-dodatki.py "$W/offline-map" --poi "$W/poi-extra.json" --miejsca "$W/miejsca.json" --region 'Polska GRAPH2 LAB' --pbf "$PBF" --kafle "$W/evidence/vector-layers.json" --raport "$W/evidence/map-report.json" --osm-ciekawe "$W/ciekawe-osm.jsonl" --pbf-kr "$PBF" --wikidata-cache "$W/wikidata-cache.json" ) 2>&1 | tail -10 | tee -a "$LOG" || die INTERESTING_PLACES "apex-dodatki.py nie powiodl sie"
  # 17.12: decyzja Adriana z 1.12: krzyze, kapliczki, figury i ruiny inne niz zamki/dwory poza „Ciekawymi”
  python3 "$HOME/apex-map-mac/mapgen/ciekawe_filtr.py" "$W/offline-map/ciekawe.json" "$W/evidence/ciekawe-wykluczone.json" 2>&1 | tee -a "$LOG" || die INTERESTING_PLACES "ciekawe_filtr.py"
  : > "$W/.places-done"
fi
cp "$W/miejsca.json" "$W/evidence/wikipedia-places.json"
[ ! -s "$W/wiki-cache.json" ] || shasum -a 256 "$W/wiki-cache.json" > "$W/evidence/wiki-cache.sha256"
[ ! -s "$W/wikidata-cache.json" ] || shasum -a 256 "$W/wikidata-cache.json" > "$W/evidence/wikidata-cache.sha256"
done_ INTERESTING_PLACES

begin ASSEMBLE; mark ASSEMBLE
( cd "$W" && python3 -B "$OP/assemble.py" "$W" ) 2>&1 | tail -20 | tee -a "$LOG" || die ASSEMBLE "assemble.py nie powiodl sie"
Z="$W/APEX-MAP-POLAND-GRAPH2-LAB-NOT_FOR_NAVIGATION.zip"
[ -s "$Z" ] || die ASSEMBLE "brak pakietu zip"
shasum -a 256 "$Z" | tee "$Z.sha256" | tee -a "$LOG"
done_ ASSEMBLE
N=$TOTAL; status done COMPLETE "pakiet: $Z"
echo "GOTOWE: $Z ($(du -h "$Z" | cut -f1))" | tee -a "$LOG"
