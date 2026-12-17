#!/bin/bash
# Przebudowa SAMYCH kafelkow (map.pmtiles) z poprawka poi-snapshot (marki stacji, wykluczone) + ponowne zlozenie paczki LAB. Graf nie jest ruszany.
# Uzycie: bash REBUILD-KAFLE.sh   (ok. 50-60 min; log: ~/apex-map-mac/kafle-rebuild.log). Wznawianie: nie, uruchom od nowa (stare pliki odkladane do *.przed-kaflami).
set -euo pipefail
M="$HOME/apex-map-mac"; W="$M/ws"; OP="$HOME/apex-ir-mac/op-r42"; PBF="$M/poland.osm.pbf"; LOG="$M/kafle-rebuild.log"
HERE="$(cd "$(dirname "$0")" && pwd)"
exec > >(tee -a "$LOG") 2>&1
echo "== $(date) start"
for f in "$PBF" "$W/poi-snapshot.json" "$W/bin/apex-build-prg.sh" "$W/bin/apex-prep-vector.py" "$OP/assemble.py" "$OP/prepare_styles.py" "$OP/prg/prg-lines.geojsonseq.gz" "$W/offline-map/map.pmtiles" "$W/glyphs"; do [ -e "$f" ] || { echo "BRAK $f"; exit 2; }; done
python3 "$HERE/patch_prep_vector.py" "$W/bin/apex-prep-vector.py" || true
grep -q MAPA_POI_SNAPSHOT "$W/bin/apex-prep-vector.py" || { echo "latka nie weszla"; exit 2; }
rm -rf "$W/tiles-new"
export TMPDIR="$W/scratch" APEX_EVIDENCE_DIR="$W/evidence"
APEX_OSMIUM_REAL=$(command -v osmium); export APEX_OSMIUM_REAL
export PATH="$W/bin:$PATH" APEX_GRAPH2_NONROUTING=1
gzip -dc "$OP/prg/prg-lines.geojsonseq.gz" > "$W/scratch/prg.geojsonseq"
export APEX_PRG_LINES="$W/scratch/prg.geojsonseq" MAPA_POI_SNAPSHOT="$W/poi-snapshot.json" APEX_MAP_BETA=1 APEX_PARALEL=${APEX_PARALEL:-4}
export MAPA_APEX_BUDYNKI=pelne MAPA_APEX_PRZEGLAD=1 MAPA_APEX_TLO_EUROPA=0 MAPA_APEX_TUNELE=1 MAPA_APEX_LIMITY=1 MAPA_APEX_PASY=1 MAPA_APEX_GRUNTOWE=1 MAPA_APEX_PROMY=1 MAPA_APEX_ZNAKI_STOP=1 MAPA_APEX_PRZEJAZDY_KOLEJOWE=1 MAPA_APEX_BRODY=1 MAPA_APEX_SZCZYTY=1 MAPA_APEX_ZRODLA=1 MAPA_APEX_POI_DODATKOWE=postoj,uslugi,kemping MAPA_APEX_BARY=1 MAPA_APEX_SZLABANY=1 MAPA_POI_BEZ=
( cd "$W" && APEX_RAPORT_KAFLE="$W/evidence/vector-layers.json.nowe" caffeinate -i bash bin/apex-build-prg.sh "$PBF" "$W/tiles-new" "$W/glyphs" )
[ -s "$W/tiles-new/map.pmtiles" ] || { echo "brak nowego map.pmtiles"; exit 2; }
python3 "$OP/prepare_styles.py" "$W/tiles-new"
echo "== zamiana kafelkow"
mv "$W/offline-map/map.pmtiles" "$W/map.pmtiles.przed-kaflami"
cp "$W/tiles-new/map.pmtiles" "$W/offline-map/map.pmtiles"
[ ! -s "$W/evidence/vector-layers.json.nowe" ] || { mv "$W/evidence/vector-layers.json" "$W/evidence/vector-layers.json.przed-kaflami"; mv "$W/evidence/vector-layers.json.nowe" "$W/evidence/vector-layers.json"; }
Z="$W/APEX-MAP-POLAND-GRAPH2-LAB-NOT_FOR_NAVIGATION.zip"
[ ! -e "$Z" ] || mv "$Z" "$Z.przed-kaflami"
( cd "$W" && python3 -B "$OP/assemble.py" "$W" )
[ -s "$Z" ] || { echo "brak zip po assemble"; exit 2; }
shasum -a 256 "$Z" | tee "$Z.sha256"
echo "== $(date) KONIEC. Teraz: python3 ~/apex-map-mac/mapgen/mapgen.py status ; walidacja + podpis osobnym poleceniem."
