#!/bin/bash
# Apex (aplikacja na Androida): paczka mapy = kafle PMTiles + 4 style + glify + core -> www/apex/map.zip i manifest.json.
# Uruchamia aktualizuj.sh po przebudowie mapy, gdy MAPA_APEX=1 w /opt/nt1100-trasy/obszar.env; ręcznie: apex-paczka.sh
# Błąd nie psuje reszty: poprzednia paczka zostaje. Zależności: osmium-tool, tippecanoe (PMTiles), zip, python3.
#
# Obszar paczki (obszar.env, 28.11): BEZ ustawień paczka obejmuje całą mapę silnika (cała Polska: bardzo duża, nie na kontener
# z 6 GB RAM). Zalecane: APEX_BBOX="S,W,N,E" (np. Śląsk 49.3,17.9,51.2,20.1) – wycinek z dane/mapa.osm.pbf, a kafle i core
# powstają z niego; albo APEX_PBF=ścieżka do gotowego wycinka. Z wycinkiem core buduje się od nowa (build_map.py, ~4 min),
# nie kopiuje się z www/mapa. Uwaga: aktualizuj.sh wczytuje obszar.env bez export, więc ten skrypt czyta go sam.
set -euo pipefail
KAT="${APEX_KAT:-/opt/nt1100-trasy}"  # inny katalog roboczy (np. budowa na Macu)
[ -f "$KAT/obszar.env" ] && . "$KAT/obszar.env"
BIN="$KAT/bin"
WWW="$KAT/www"
PBF="${APEX_PBF:-$KAT/dane/mapa.osm.pbf}"
BBOX="${APEX_BBOX:-}"
GLYPHS="${APEX_GLYPHS:-$KAT/dane/apex-glyphs}"
# Candidate POI mode may never reach the existing publication branch.
if [ -n "${MAPA_POI_SNAPSHOT:-}" ] || [ -n "${APEX_CANDIDATE_DIR:-}" ]; then
  [ -n "${MAPA_POI_SNAPSHOT:-}" ] && [ -n "${APEX_CANDIDATE_DIR:-}" ] && [ -s "${APEX_CAPS:-}" ] \
    && [ -n "${APEX_PBF:-}" ] && [ -z "$BBOX" ] || { echo "apex: candidate requires snapshot, new candidate dir, capabilities and exact APEX_PBF; no APEX_BBOX" >&2; exit 2; }
  python3 - "$KAT" "$APEX_CANDIDATE_DIR" <<'PY_CANDIDATE_GUARD'
from pathlib import Path
import sys
root,target=map(lambda p:Path(p).resolve(),sys.argv[1:])
prod=Path('/opt/nt1100-trasy').resolve()
if root==prod or prod in root.parents or target==prod or prod in target.parents or target==root or (root/'www') in target.parents or target==root/'www' or target.exists() or any((root/n).resolve()==prod or prod in (root/n).resolve().parents for n in ('bin','dane','www')):
    raise SystemExit('candidate must use a separate workspace and a new output directory outside production')
PY_CANDIDATE_GUARD
  export MAPA_POI_SNAPSHOT
  export APEX_NE_KAT="$KAT/dane/apex-natural-earth"
fi
[ -s "$PBF" ] || { echo "apex: brak danych OSM ($PBF)"; exit 1; }
if [ -z "$BBOX" ] && [ -z "${APEX_PBF:-}" ]; then
  [ -s "$WWW/mapa/manifest.json" ] || { echo "apex: brak mapy na ekran (www/mapa)"; exit 1; }
fi
if [ -n "$BBOX" ] && ! [[ "$BBOX" =~ ^-?[0-9.]+,-?[0-9.]+,-?[0-9.]+,-?[0-9.]+$ ]]; then
  echo "apex: APEX_BBOX ma mieć postać S,W,N,E (np. 49.3,17.9,51.2,20.1), jest: $BBOX"; exit 1
fi
for z in "Regular" "Bold"; do
  for r in 0-255 256-511 8192-8447; do
    f="$GLYPHS/Noto Sans $z/$r.pbf"
    [ -s "$f" ] && continue
    [ -z "${MAPA_POI_SNAPSHOT:-}" ] || { echo "apex: missing pre-staged glyph $f; candidate does not change glyph cache" >&2; exit 2; }
    mkdir -p "$GLYPHS/Noto Sans $z"
    curl -L --fail -sS --retry 3 -o "$f" "https://raw.githubusercontent.com/klokantech/klokantech-gl-fonts/master/KlokanTech%20Noto%20Sans%20$z/$r.pbf" \
      || { rm -f "$f"; echo "apex: brak glifow $z $r (pobieranie nieudane)"; exit 1; }
  done
done
T0=$(date +%s)
TMP=$(mktemp -d "$KAT/dane/apex-XXXXXX")
trap 'rm -rf "$TMP"' EXIT
if [ -n "${MAPA_POI_SNAPSHOT:-}" ]; then
  cp "$MAPA_POI_SNAPSHOT" "$TMP/poi-snapshot.json"
  export MAPA_POI_SNAPSHOT="$TMP/poi-snapshot.json"
  export APEX_WIKIDATA_CACHE="$TMP/wikidata-cache.json"
fi
SRC="$PBF"
if [ -n "$BBOX" ]; then
  IFS=, read -r S W N E <<< "$BBOX"
  echo "$(date '+%F %T') apex: wycinek $BBOX z $(basename "$PBF")"
  # osmium chce lon_min,lat_min,lon_max,lat_max; strategia complete_ways (drogi przecięte granicą zostają całe)
  osmium extract -b "$W,$S,$E,$N" --strategy=complete_ways "$PBF" -o "$TMP/region.osm.pbf" --overwrite
  SRC="$TMP/region.osm.pbf"
fi
echo "$(date '+%F %T') apex: kafle i style"
T1=$(date +%s)
APEX_RAPORT_KAFLE="$TMP/kafle.json" "$BIN/apex-build.sh" "$SRC" "$TMP/paczka" "$GLYPHS"
T2=$(date +%s)
POI="$KAT/dane/apex-poi.json"
if [ -n "$BBOX" ] || [ -n "${APEX_PBF:-}" ]; then
  echo "$(date '+%F %T') apex: core z wycinka (build_map.py)"
  rmdir "$TMP/paczka/core"
  # build_map.py szuka kafelków DEM w katalogu „dem” obok katalogu wyjściowego, a siec.py w bin/
  ln -s "$WWW/dem" "$TMP/paczka/dem"
  POI="$TMP/poi-region.json"   # adresy miejsc tylko z wycinka (nie z całej Polski)
  # znacznik danych z pliku źródłowego (nie z wycinka), żeby dało się go porównać ze znacznikiem grafu silnika tras
  ZNACZNIK=$(python3 "$BIN/znacznik.py" "$PBF" 2>/dev/null || true)
  MAPA_OSM_ZNACZNIK="$ZNACZNIK" MAPA_APEX_POI="$POI" python3 "$BIN/build_map.py" "$SRC" "$TMP/paczka/core"
  rm -f "$TMP/paczka/dem"
  T3=$(date +%s)
else
  echo "$(date '+%F %T') apex: core z mapy ekranu"
  cp -R "$WWW/mapa/." "$TMP/paczka/core/"
  T3=$(date +%s)
fi
for f in a_index.nta manifest.json; do [ -s "$TMP/paczka/core/$f" ] || { echo "apex: core bez $f"; exit 1; }; done
ls "$TMP/paczka/core"/c_*.ntt >/dev/null 2>&1 || { echo "apex: core bez kwadratów c_*.ntt"; exit 1; }
echo "$(date '+%F %T') apex: adresy miejsc, ciekawe miejsca, opis paczki"
# ciekawe miejsca przycięte do obszaru paczki (wycinek: prostokąt APEX_BBOX albo nagłówek APEX_PBF); cała mapa = bez przycinania
OBSZAR=()
if [ -n "$BBOX" ]; then OBSZAR=(--bbox "$BBOX"); elif [ -n "${APEX_PBF:-}" ]; then OBSZAR=(--pbf "$SRC"); fi
# dodatkowe ciekawe miejsca wprost z OSM (profil: ciekawe_atrakcje, ciekawe_krzyze): lista grup w MAPA_APEX_CIEKAWE_DODATKOWE
if [ -n "${MAPA_APEX_CIEKAWE_DODATKOWE:-}" ]; then
  CF=()
  case ",$MAPA_APEX_CIEKAWE_DODATKOWE," in *,atrakcje,*) CF+=(nwr/tourism=attraction nwr/historic=ruins);; esac
  case ",$MAPA_APEX_CIEKAWE_DODATKOWE," in *,krzyze,*) CF+=(nwr/historic=wayside_cross);; esac
  if [ ${#CF[@]} -gt 0 ]; then
    echo "$(date '+%F %T') apex: ciekawe miejsca z OSM ($MAPA_APEX_CIEKAWE_DODATKOWE)"
    osmium tags-filter "$SRC" "${CF[@]}" -o "$TMP/ciekawe-osm.pbf" --overwrite
    osmium export "$TMP/ciekawe-osm.pbf" -f geojsonseq -o "$TMP/ciekawe-osm.jsonl" --overwrite
    OBSZAR+=(--osm-ciekawe "$TMP/ciekawe-osm.jsonl" --osm-grupy "$MAPA_APEX_CIEKAWE_DODATKOWE")
  fi
fi
# kuracja „Ciekawe” (MAPA_APEX_KURACJA=1, projekt docs/apex-360/PROJEKT-ciekawe-kuracja.md): do OSM dochodzą widoki, przełęcze, szczyty, wodospady, jaskinie,
# muzea, zamki, dwory i zabytki z rejestru (ciekawe_kuracja.py wybiera wyjątki i rozdziela resztę do miejsca-poi.json); krętość dróg z całego PBF
if [ "${MAPA_APEX_KURACJA:-}" = "1" ]; then
  echo "$(date '+%F %T') apex: kuracja ciekawych miejsc (OSM + Wikidata + krętość dróg)"
  osmium tags-filter "$SRC" nwr/tourism=viewpoint,museum,attraction nwr/mountain_pass=yes nwr/natural=saddle,waterfall,cave_entrance,peak nwr/waterway=waterfall \
    nwr/historic=castle,manor,palace,fort,ruins,wayside_cross,wayside_shrine nwr/castle_type nwr/heritage nwr/heritage:operator nwr/man_made=lighthouse,tower \
    -o "$TMP/ciekawe-osm.pbf" --overwrite
  osmium export "$TMP/ciekawe-osm.pbf" -f geojsonseq -o "$TMP/ciekawe-osm.jsonl" --overwrite
  OBSZAR+=(--osm-ciekawe "$TMP/ciekawe-osm.jsonl" --pbf-kr "$SRC" --wikidata-cache "${APEX_WIKIDATA_CACHE:-$TMP/wikidata-cache.json}")
fi
# grupy ciekawych miejsc z profilu (MAPA_APEX_CIEKAWE_GRUPY: lista po przecinku, „-” = bez ciekawych, brak = wszystkie)
[ -n "${MAPA_APEX_CIEKAWE_GRUPY:-}" ] && OBSZAR+=(--grupy "$MAPA_APEX_CIEKAWE_GRUPY")
python3 "$BIN/apex-dodatki.py" "$TMP/paczka" --poi "$POI" --miejsca "$WWW/miejsca.json" \
  --region "${MAPA_APEX_NAZWA:-}" --kafle "$TMP/kafle.json" --raport "$TMP/raport.json" \
  --czasy "{\"kafle\":$((T2-T1)),\"core\":$((T3-T2))}" ${OBSZAR[@]+"${OBSZAR[@]}"}
# profil budowy (agent map na Macu: APEX_PROFIL=plik JSON „co zawiera mapa”): do paczki jako profil.json; brak = bez pliku
[ -n "${APEX_PROFIL:-}" ] && [ -s "$APEX_PROFIL" ] && cp "$APEX_PROFIL" "$TMP/paczka/profil.json"
echo "$(date '+%F %T') apex: zip"
( cd "$TMP/paczka" && DODATKI=""
  for f in poi.json ciekawe.json miejsca-poi.json profil.json; do [ -s "$f" ] && DODATKI="$DODATKI $f"; done
  zip -0 -q -r "$TMP/map.zip" manifest.json map.pmtiles style.json style-moto-day.json style-moto-night.json style-car-day.json style-car-night.json glyphs core $DODATKI )
BYTES=$(wc -c < "$TMP/map.zip" | tr -d " ")
SHA=$(if command -v sha256sum >/dev/null; then sha256sum "$TMP/map.zip"; else shasum -a 256 "$TMP/map.zip"; fi | cut -d' ' -f1)
printf '{"bytes":%s,"sha256":"%s","built":"%s"}\n' "$BYTES" "$SHA" "$(date -u +%FT%TZ)" > "$TMP/manifest.json"
if [ -n "${MAPA_POI_SNAPSHOT:-}" ]; then
  python3 "$BIN/candidate_manifest.py" --pack "$TMP/paczka" --archive "$TMP/map.zip" --pbf "$SRC" \
    --snapshot "$MAPA_POI_SNAPSHOT" --caps "$APEX_CAPS" --out "$TMP/candidate-generations.json"
  python3 "$BIN/r3_gate.py" "$TMP/map.zip" "$TMP/candidate-generations.json" "$APEX_CAPS" "$TMP/r3-gate.json"
  mkdir "$APEX_CANDIDATE_DIR"
  cp "$TMP/map.zip" "$TMP/manifest.json" "$TMP/candidate-generations.json" "$TMP/r3-gate.json" "$APEX_CANDIDATE_DIR/"
  [ ! -f "$TMP/raport.json" ] || cp "$TMP/raport.json" "$APEX_CANDIDATE_DIR/"
  COPY_SHA=$(if command -v sha256sum >/dev/null; then sha256sum "$APEX_CANDIDATE_DIR/map.zip"; else shasum -a 256 "$APEX_CANDIDATE_DIR/map.zip"; fi | cut -d' ' -f1)
  [ "$COPY_SHA" = "$SHA" ] || { echo "apex: candidate copy checksum mismatch" >&2; exit 2; }
  printf '%s\n' 'validated candidate; not published or authorized for activation' > "$APEX_CANDIDATE_DIR/CANDIDATE_READY"
  echo "apex: verified isolated candidate $APEX_CANDIDATE_DIR"
  exit 0
fi
mkdir -p "$WWW/apex"
mv "$TMP/map.zip" "$WWW/apex/map.zip.nowy"
mv "$TMP/manifest.json" "$WWW/apex/manifest.json.nowy"
mv "$WWW/apex/map.zip.nowy" "$WWW/apex/map.zip"
mv "$WWW/apex/manifest.json.nowy" "$WWW/apex/manifest.json"
# raport budowy obok paczki (nie wchodzi do zip): liczby, rozmiary, czasy, ostrzeżenia
python3 - "$TMP/raport.json" "$WWW/apex/raport.json" "$BYTES" "$(( $(date +%s) - T0 ))" <<'PY' || true
import json, sys
try:
    r = json.load(open(sys.argv[1]))
except (OSError, ValueError):
    r = {}
r["rozmiar_paczki"] = int(sys.argv[3]); r.setdefault("czasy_s", {})["razem"] = int(sys.argv[4])
json.dump(r, open(sys.argv[2], "w"), ensure_ascii=False, indent=1)
PY
echo "$(date '+%F %T') apex: gotowe ($BYTES B, $SHA)"
