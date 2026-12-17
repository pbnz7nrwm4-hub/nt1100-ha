#!/bin/bash
# Tworzy NOWY katalog roboczy mapy (ws-RRRRMMDD-GGMM) z wejsciami ze starego ws (klony APFS, szybkie) i wpisuje go do params.json.
# Stary ws zostaje nietkniety. assemble.py przenosi pliki (nie da sie go uruchomic drugi raz w tym samym katalogu), dlatego kazda przebudowa = nowy ws.
set -euo pipefail
M="$HOME/apex-map-mac"; OLD="$M/ws"; NEW="$M/ws-$(date +%Y%m%d-%H%M)"; PJ="$M/mapgen/params.json"
if [ -f "$PJ" ]; then OLD=$(python3 -c "import json,os;print(os.path.expanduser(json.load(open('$PJ')).get('ws','$OLD')))"); fi
[ -d "$OLD" ] || { echo "brak $OLD"; exit 1; }
[ ! -e "$NEW" ] || { echo "juz istnieje $NEW"; exit 1; }
mkdir -p "$NEW"
for f in bin glyphs dem build-inputs.json source.json routing-source.json poi-snapshot.json miejsca.json wiki-cache.json wikidata-cache.json wikipedia-fill; do
  [ -e "$OLD/$f" ] || { echo "(pomijam, brak w starym ws: $f)"; continue; }
  cp -Rc "$OLD/$f" "$NEW/$f" 2>/dev/null || cp -R "$OLD/$f" "$NEW/$f"
done
for f in build-inputs.json source.json routing-source.json poi-snapshot.json bin; do [ -e "$NEW/$f" ] || { echo "BRAK wymaganego wejscia $f w $OLD"; rm -rf "$NEW"; exit 1; }; done
python3 - "$PJ" "$NEW" <<'PY'
import json,os,sys
p,new=sys.argv[1],sys.argv[2]
d=json.load(open(p)) if os.path.exists(p) else {}
d['ws']=new;t=p+'.tmp';json.dump(d,open(t,'w'),indent=1);os.replace(t,p)
PY
echo "nowy katalog roboczy: $NEW (zapisany w $PJ)"
