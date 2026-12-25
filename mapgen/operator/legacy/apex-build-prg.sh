#!/usr/bin/env bash
# Kafle Apex: drogi (z krętością), budynki, tereny, woda, koleje, miejscowości, stacje + 4 style.
# Użycie: build.sh region.osm.pbf nowy-katalog glyphs-katalog
set -euo pipefail
[[ $# == 3 ]] || { echo 'build.sh region.osm.pbf nowy-katalog glyphs-katalog' >&2; exit 2; }
input=$1 out=$2 glyphs=$3
here=$(cd "$(dirname "$0")" && pwd)
prep="$here/apex-prep-vector.py"
test ! -e "$out"
test -s "$glyphs/Noto Sans Regular/0-255.pbf"
test -s "$glyphs/Noto Sans Regular/256-511.pbf"
test -s "$glyphs/Noto Sans Bold/0-255.pbf"
test -s "$glyphs/Noto Sans Bold/256-511.pbf"
test -f "$here/apex-style-moto-day.json"
tmp=$(mktemp -d "${TMPDIR:-/tmp}/apex-build.XXXXXX")  # macOS: mktemp -d bez szablonu ignoruje TMPDIR
trap 'rm -rf "$tmp"' EXIT
# jedna funkcja: filtr osmium -> eksport -> warstwa o schemacie z prep-vector.py
layer() { # nazwa rodzaj typ-geometrii filtry...
  local name=$1 kind=$2 geom=$3; shift 3
  osmium tags-filter "$input" "$@" -o "$tmp/$name.osm.pbf" --overwrite
  osmium export "$tmp/$name.osm.pbf" --geometry-types="$geom" -f geojsonseq -o "$tmp/$name.raw" --overwrite
  if [ "${APEX_MAP_BETA:-0}" = 1 ] && [ -n "${MAPA_POI_SNAPSHOT:-}" ] && [ "$kind" = roads ]; then
    python3 "$here/beta_roads.py" "$tmp/$name.raw" "$tmp/$name.jsonl"
  else
    python3 "$prep" "$kind" "$tmp/$name.raw" "$tmp/$name.jsonl"
  fi
}
# Przygotowanie warstw równolegle (29.11): każda warstwa to osobny osmium + python na własnych plikach, więc niezależne od siebie.
# APEX_PARALEL = ile naraz (domyślnie 4; 1 = po kolei jak dotąd); partie zbierane przez wait (bash 3.2 z macOS nie ma wait -n).
PAR="${APEX_PARALEL:-4}"
[[ "$PAR" =~ ^[0-9]+$ ]] && [ "$PAR" -ge 1 ] || { echo "apex-build: APEX_PARALEL ma być liczbą >= 1, jest: $PAR" >&2; exit 2; }
JOBS=()
wait_all() { local p rc=0; for p in ${JOBS[@]+"${JOBS[@]}"}; do wait "$p" || rc=1; done; JOBS=()
  [ "$rc" = 0 ] || { echo "apex-build: przygotowanie warstwy nie powiodło się (szczegóły wyżej)" >&2; exit 1; }; }
bg() { "$@" & JOBS+=($!); if [ ${#JOBS[@]} -ge "$PAR" ]; then wait_all; fi; }
# Dodatki profilu (29.11; zmienne MAPA_APEX_* z agenta map, 1 = włączone, brak/0 = bez zmian w paczce):
#   atrybuty dróg: TUNELE (tunnel), LIMITY (maxspeed), PASY (lanes, turn:lanes), GRUNTOWE (unpaved)
#   warstwy: DRZEWA, SZPALERY (warstwa tree; DRZEWA_PAS_M>0 = tylko pas od dróg), ZNAKI_STOP, PRZEJAZDY_KOLEJOWE, BRODY (warstwa znaki), PROMY (ferry),
#   w warstwie poi: SZCZYTY, ZRODLA
fl() { [ "${1:-0}" = 1 ]; }
# Kafle przeglądowe z0–z5 (29.11, domyślnie włączone, MAPA_APEX_PRZEGLAD=0 = jak dotąd od z6): granica państwa i województw, linia brzegowa,
# duże jeziora, główne miasta. Dane z tego samego pbf co reszta (bez dodatkowych pobrań). Linie tylko do z10 (dalej nie są potrzebne).
PRZ=0; fl "${MAPA_APEX_PRZEGLAD:-1}" && PRZ=1
export APEX_PRZEGLAD=$PRZ
# Tło Europy Środkowej z0–z8 (29.11, profil map „tlo_europa”, MAPA_APEX_TLO_EUROPA=1; brak/0 = bez zmian): morze, linia brzegowa, granice państw,
# jeziora, rzeki, duże miasta i główne drogi w prostokącie Polska ±5° (MAPA_APEX_TLO_BBOX=W,S,E,N), z Natural Earth 1:10m (domena publiczna, tag v5.1.2).
# Pliki pobierane raz do APEX_NE_KAT (domyślnie ~/.cache/apex-natural-earth); morze do z8 (APEX_MORZE_MAXZOOM), dalej brzeg z OSM.
TLO=0; fl "${MAPA_APEX_TLO_EUROPA:-0}" && TLO=1
TLO_BBOX="${MAPA_APEX_TLO_BBOX:-8.85,43.75,29.35,59.84}"
export APEX_TLO=$TLO
ZMIN=6; WLMIN=6; { [ "$PRZ" = 1 ] || [ "$TLO" = 1 ]; } && { ZMIN=0; WLMIN=0; }
ATR=()
fl "${MAPA_APEX_TUNELE:-0}" && ATR+=(tunele)
fl "${MAPA_APEX_LIMITY:-0}" && ATR+=(limity)
fl "${MAPA_APEX_PASY:-0}" && ATR+=(pasy)
fl "${MAPA_APEX_GRUNTOWE:-0}" && ATR+=(gruntowe)
APEX_ROADS_ATTR=""; [ ${#ATR[@]} -gt 0 ] && APEX_ROADS_ATTR=$(IFS=,; echo "${ATR[*]}")
export APEX_ROADS_ATTR
ROAD_CLASSES=motorway,trunk,primary,secondary,tertiary,residential,unclassified,living_street,motorway_link,trunk_link,primary_link,secondary_link,service
if [ "${APEX_MAP_BETA:-0}" = 1 ] && [ -n "${MAPA_POI_SNAPSHOT:-}" ]; then ROAD_CLASSES+=,tertiary_link; fi
# Drogi polne i leśne (highway=track): styl ukrywa je całkiem (decyzja Adriana 16.12), a w budowie 25.12 dróg było o 34% więcej niż bez nich.
# Domyślnie nie trafiają do kafli; w grafie tras zostają. MAPA_APEX_POLNE=1 = jak dotąd.
if fl "${MAPA_APEX_POLNE:-0}"; then ROAD_CLASSES+=,track; fi
bg layer roads roads linestring "w/highway=$ROAD_CLASSES"
# budynki wg profilu (MAPA_APEX_BUDYNKI): wyl = bez warstwy, uproszczone = od zoomu 15 bez małych (prep-vector.py), pelne = od zoomu 14
BUDYNKI="${MAPA_APEX_BUDYNKI:-pelne}"
export APEX_BUDYNKI="$BUDYNKI" APEX_BUDYNKI_MIN_M2="${MAPA_APEX_BUDYNKI_MIN_M2:-40}"
case "$BUDYNKI" in wyl|uproszczone|pelne) ;; *) echo "apex-build: MAPA_APEX_BUDYNKI=wyl|uproszczone|pelne, jest: $BUDYNKI" >&2; exit 2;; esac
if [ "$BUDYNKI" != wyl ]; then bg layer building building polygon a/building; fi
bg layer landcover landcover polygon a/natural=wood,wetland,grassland,scrub,heath a/landuse=forest,farmland,orchard,meadow,grass,village_green,recreation_ground,residential,industrial,retail,commercial,cemetery a/leisure=park,garden,pitch,playground
bg layer water water polygon a/natural=water a/landuse=reservoir
bg layer waterway waterway linestring w/waterway=river,stream,canal
bg layer rail rail linestring w/railway=rail
bg layer place place point n/place=city,town,village,suburb
XLAYERS=()
TLOFLAGS=()
if [ "$TLO" = 1 ]; then
  [[ "$TLO_BBOX" =~ ^-?[0-9.]+,-?[0-9.]+,-?[0-9.]+,-?[0-9.]+$ ]] || { echo "apex-build: MAPA_APEX_TLO_BBOX ma mieć postać W,S,E,N, jest: $TLO_BBOX" >&2; exit 2; }
  NE="${APEX_NE_KAT:-$HOME/.cache/apex-natural-earth}"; mkdir -p "$NE"
  for f in ne_10m_ocean ne_10m_coastline ne_10m_admin_0_boundary_lines_land ne_10m_lakes ne_10m_lakes_europe ne_10m_rivers_europe ne_10m_populated_places ne_10m_roads; do
    [ -s "$NE/$f.geojson" ] && continue
    curl -L --fail -sS --retry 3 -o "$NE/$f.geojson.tmp" "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/$f.geojson" \
      || { rm -f "$NE/$f.geojson.tmp"; echo "apex-build: nie pobrano $f (Natural Earth)" >&2; exit 1; }
    mv "$NE/$f.geojson.tmp" "$NE/$f.geojson"
  done
  mkdir "$tmp/ne"
  python3 "$here/apex-ne-prep.py" "$NE" "$tmp/ne" "$TLO_BBOX"
  for n in morze brzeg granica jezioro rzeka miasto droga; do
    XLAYERS+=(-L "{\"file\":\"$tmp/ne/tlo_$n.jsonl\",\"layer\":\"tlo_$n\"}")
  done
  TLOFLAGS=("--clip-bounding-box=$TLO_BBOX")
fi
if [ "$PRZ" = 1 ]; then
  bg layer granica granica polygon r/admin_level=2,4
  bg layer wybrzeze wybrzeze linestring w/natural=coastline
  XLAYERS+=(-L "{\"file\":\"$tmp/granica.jsonl\",\"layer\":\"granica\",\"minzoom\":0,\"maxzoom\":10}"
            -L "{\"file\":\"$tmp/wybrzeze.jsonl\",\"layer\":\"wybrzeze\",\"minzoom\":0,\"maxzoom\":10}")
fi
if fl "${MAPA_APEX_DRZEWA:-0}" || fl "${MAPA_APEX_SZPALERY:-0}"; then
  TF=(); fl "${MAPA_APEX_DRZEWA:-0}" && TF+=(n/natural=tree); fl "${MAPA_APEX_SZPALERY:-0}" && TF+=(w/natural=tree_row)
  APEX_SZPALERY=0; fl "${MAPA_APEX_SZPALERY:-0}" && APEX_SZPALERY=1
  wait_all     # pas od dróg czyta roads.jsonl, więc drogi muszą być gotowe
  ( APEX_DRZEWA_PAS_M="${MAPA_APEX_DRZEWA_PAS_M:-0}" APEX_ROADS_JSONL="$tmp/roads.jsonl" APEX_SZPALERY=$APEX_SZPALERY \
      layer tree tree point,linestring "${TF[@]}" ) &
  JOBS+=($!)
fi
ZF=()
fl "${MAPA_APEX_ZNAKI_STOP:-0}" && ZF+=(n/highway=stop,give_way)
fl "${MAPA_APEX_PRZEJAZDY_KOLEJOWE:-0}" && ZF+=(n/railway=level_crossing)
fl "${MAPA_APEX_BRODY:-0}" && ZF+=(nw/ford=yes)
if [ ${#ZF[@]} -gt 0 ]; then
  bg layer znaki znaki point,linestring "${ZF[@]}"
  XLAYERS+=(-L "{\"file\":\"$tmp/znaki.jsonl\",\"layer\":\"znaki\",\"minzoom\":14}")
fi
if fl "${MAPA_APEX_PROMY:-0}"; then
  bg layer ferry ferry linestring w/route=ferry
  XLAYERS+=(-L "{\"file\":\"$tmp/ferry.jsonl\",\"layer\":\"ferry\",\"minzoom\":8}")
fi
# stacje paliw i parkingi (punkty i powierzchnie); parkingi pomijane, gdy profil wyłącza grupę „parkingi” (MAPA_POI_BEZ)
POI_FILTRY=(nwr/amenity=fuel)
case ",${MAPA_POI_BEZ:-}," in *,parkingi,*) ;; *) POI_FILTRY+=(nwr/amenity=parking);; esac
# sygnalizacja świetlna (węzły highway=traffic_signals; grupa „swiatla” w profilu, wyłączana przez MAPA_POI_BEZ)
case ",${MAPA_POI_BEZ:-}," in *,swiatla,*) ;; *) POI_FILTRY+=(n/highway=traffic_signals);; esac
fl "${MAPA_APEX_SZCZYTY:-0}" && POI_FILTRY+=(n/natural=peak)
fl "${MAPA_APEX_ZRODLA:-0}" && POI_FILTRY+=(n/natural=spring)
bg layer poi poi point,polygon "${POI_FILTRY[@]}"
wait_all    # wszystkie warstwy gotowe, zanim je policzymy, uzupełnimy minzoom i zbudujemy kafle
if [ -n "${MAPA_POI_SNAPSHOT:-}" ]; then
  POI_OPTS=()
  case ",${MAPA_POI_BEZ:-}," in *,parkingi,*) POI_OPTS+=(--no-parking);; esac
  python3 "$here/poi_engine.py" vector --snapshot "$MAPA_POI_SNAPSHOT" --pbf "$input" --layer "$tmp/poi.jsonl" ${POI_OPTS[@]+"${POI_OPTS[@]}"}
fi
# Drzewa rozsypane w lasach (30.11, profil „drzewa_las_mb”, MAPA_APEX_DRZEWA_LAS_MB = budżet rozmiaru w MB; 0/brak = wyłączone): punkty w wielokątach landcover
# class=wood (apex-prep-vector.py las), dołączane do warstwy tree (od z15). Odstęp liczony z budżetu i bajtów na drzewo (MAPA_APEX_LAS_B_NA_DRZEWO, domyślnie 4,6, zmierzone na próbce Beskidów 30.11).
LASMB="${MAPA_APEX_DRZEWA_LAS_MB:-0}"; case "$LASMB" in ''|*[!0-9]*) LASMB=0;; esac
if [ "$LASMB" -gt 0 ]; then
  APEX_LAS_MB="$LASMB" APEX_LAS_B_NA_DRZEWO="${MAPA_APEX_LAS_B_NA_DRZEWO:-4.6}" python3 "$prep" las "$tmp/landcover.jsonl" "$tmp/tree-las.jsonl"
  cat "$tmp/tree-las.jsonl" >> "$tmp/tree.jsonl" && rm -f "$tmp/tree-las.jsonl"
fi
# UWAGA (29.11): tippecanoe NIE honoruje "minzoom" w -L (sprawdzone na próbce: warstwa z "minzoom":5 jest już w z0). Przy -Z6 nie było to widać
# (wszystko startowało od z6), ale przy -Z0 (przegląd/tło) wszystkie warstwy OSM wchodziłyby od z0 i budowa stawała na kaflu z1.
# Dlatego minzoom warstw wstrzykujemy do każdego obiektu ("tippecanoe":{"minzoom":N}); obiekty, które już go mają (place, water, poi-parkingi),
# zostają bez zmian. Drogi i tereny od z6 jak dotąd (styl ich nie ukrywa), pozostałe od zoomu, który mają w stylach.
if [ "$ZMIN" = 0 ]; then
  minz() { local f="$tmp/$1.jsonl"; [ -s "$f" ] || return 0
    sed '/"tippecanoe"/! s/}$/, "tippecanoe": {"minzoom": '"$2"'}}/' "$f" > "$f.mz" && mv "$f.mz" "$f"; }
  bmz0=14; [ "$BUDYNKI" = uproszczone ] && bmz0=15
  minz roads 6; minz landcover 6; minz building "$bmz0"; minz waterway 10; minz rail 9; minz ferry 8
fi
# Punkty (24.12): minzoom jako atrybut + filtr -j, bo minzoom w obiekcie gubi większość punktów (kafle_punkty.py). Drzewa: osobny przebieg niżej.
for w in "place $WLMIN" "poi 12" "znaki 14"; do
  set -- $w
  if [ -s "$tmp/$1.jsonl" ]; then python3 "$here/kafle_punkty.py" mz "$2" "$tmp/$1.jsonl"; fi
done
PUNKTY_FILTR=$(python3 "$here/kafle_punkty.py" filtr place poi znaki)
# raport budowy: liczba obiektów w każdej warstwie (APEX_RAPORT_KAFLE = plik JSON; brak = bez raportu)
if [ -n "${APEX_RAPORT_KAFLE:-}" ]; then
  { printf '{'; sep=""
    for n in roads building landcover water waterway rail place poi tree znaki ferry granica wybrzeze; do
      if [ -f "$tmp/$n.jsonl" ]; then c=$(wc -l < "$tmp/$n.jsonl" | tr -d ' '); else c=0; fi
      printf '%s"%s":%s' "$sep" "$n" "$c"; sep=","
    done; printf '}\n'; } > "$APEX_RAPORT_KAFLE"
fi
BLAYER=()
if [ "$BUDYNKI" != wyl ]; then
  bmz=14; [ "$BUDYNKI" = uproszczone ] && bmz=15
  BLAYER=(-L "{\"file\":\"$tmp/building.jsonl\",\"layer\":\"building\",\"minzoom\":$bmz}")
fi
if [ -n "${APEX_PRG_LINES:-}" ]; then
  test -s "$APEX_PRG_LINES"
  XLAYERS+=(-L "{\"file\":\"$APEX_PRG_LINES\",\"layer\":\"prg\"}")
fi
tippecanoe -t "$tmp" -o "$tmp/map.pmtiles" -Z$ZMIN -z15 ${TLOFLAGS[@]+"${TLOFLAGS[@]}"} --drop-densest-as-needed --extend-zooms-if-still-dropping \
  -r1 -j "$PUNKTY_FILTR" \
  -L "{\"file\":\"$tmp/water.jsonl\",\"layer\":\"water\",\"minzoom\":$WLMIN}" \
  -L "{\"file\":\"$tmp/landcover.jsonl\",\"layer\":\"landcover\",\"minzoom\":8}" \
  -L "{\"file\":\"$tmp/waterway.jsonl\",\"layer\":\"waterway\",\"minzoom\":10}" \
  -L "{\"file\":\"$tmp/rail.jsonl\",\"layer\":\"rail\",\"minzoom\":9}" \
  -L "{\"file\":\"$tmp/roads.jsonl\",\"layer\":\"roads\",\"minzoom\":6}" \
  ${BLAYER[@]+"${BLAYER[@]}"} \
  ${XLAYERS[@]+"${XLAYERS[@]}"} \
  -L "{\"file\":\"$tmp/place.jsonl\",\"layer\":\"place\",\"minzoom\":$WLMIN}" \
  -L "{\"file\":\"$tmp/poi.jsonl\",\"layer\":\"poi\",\"minzoom\":12}"
if [ -s "$tmp/tree.jsonl" ]; then      # drzewa tylko na z15: osobno, żeby miliony punktów nie przechodziły przez niższe zoomy
  tippecanoe -t "$tmp" -o "$tmp/tree.pmtiles" -Z15 -z15 -r1 --drop-densest-as-needed -L "{\"file\":\"$tmp/tree.jsonl\",\"layer\":\"tree\"}"
  tile-join --no-tile-size-limit -o "$tmp/razem.pmtiles" "$tmp/map.pmtiles" "$tmp/tree.pmtiles"
  mv "$tmp/razem.pmtiles" "$tmp/map.pmtiles"; rm -f "$tmp/tree.pmtiles"
fi
mkdir "$out"
cp "$tmp/map.pmtiles" "$out/"
for s in moto-day moto-night car-day car-night; do
  if [ "${APEX_MAP_BETA:-0}" = 1 ] && [ -n "${MAPA_POI_SNAPSHOT:-}" ]; then
    python3 "$here/beta_styles.py" "$here/apex-style-$s.json" "$out/style-$s.json" "$s"
  else cp "$here/apex-style-$s.json" "$out/style-$s.json"; fi
done
cp "$out/style-moto-day.json" "$out/style.json"
cp -R "$glyphs" "$out/glyphs"
printf '%s\n' '{"version":1,"tiles":"map.pmtiles","style":"style.json","core":"core"}' > "$out/manifest.json"
mkdir "$out/core"
