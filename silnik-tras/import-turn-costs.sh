#!/bin/bash
# 17.12.2026: dopisuje turn_costs do profili auto i motocykl (zakazy/nakazy skretu z OSM) i przebudowuje graf.
# Ruszane TYLKO: config.yml (kopia config.yml.przed-turn) i dane/graf (stary graf zostaje do sukcesu).
# Przy bledzie wraca stary config i graf; silnik tras zawsze jest ponownie wlaczany.
set -euo pipefail
KAT=/opt/nt1100-trasy
. "$KAT/obszar.env"
exec 9>/run/nt1100-aktualizuj.lock
flock -n 9 || { echo "trwa inna aktualizacja, przerywam"; exit 1; }
[ -d "$KAT/dane/graf" ] || { echo "brak $KAT/dane/graf"; exit 1; }
if grep -q "turn_costs" "$KAT/config.yml"; then echo "config juz ma turn_costs"; exit 1; fi
need=$(du -sk "$KAT/dane/graf" | cut -f1); free=$(df -Pk "$KAT" | awk 'NR==2{print $4}')
echo "graf: $((need/1024)) MB, wolne: $((free/1024)) MB"
[ "$free" -gt $((need*13/10)) ] || { echo "za malo miejsca na drugi graf"; exit 1; }
trap 'systemctl start nt1100-trasy.service || true' EXIT
cp "$KAT/config.yml" "$KAT/config.yml.przed-turn"
python3 - "$KAT/config.yml" "$KAT/config.nowy.yml" <<'PY'
import sys,re
s=open(sys.argv[1]).read()
def add(s,fn,veh):
    a="      custom_model_files: [%s]\n"%fn
    assert a in s, fn
    return s.replace(a,a+"      turn_costs:\n        vehicle_types: [%s]\n        u_turn_costs: 60\n"%veh)
s=add(s,"motocykl.json","motorcycle");s=add(s,"auto.json","motorcar")
open(sys.argv[2],"w").write(s)
PY
sed "s#^\( *graph.location:\).*#\1 $KAT/dane/graf.nowy#" "$KAT/config.nowy.yml" > "$KAT/config.import.yml"
grep -q "graf.nowy" "$KAT/config.import.yml"
rm -rf "$KAT/dane/graf.nowy"
echo "$(date '+%F %T') zatrzymuje silnik tras, import grafu (godziny)"
systemctl stop nt1100-trasy.service
cd "$KAT"
if java -Xmx"${PAMIEC_IMPORT:-$PAMIEC}" -Xms1g -jar "$KAT/graphhopper-web.jar" import "$KAT/config.import.yml"; then
  rm -rf "$KAT/dane/graf.stary"
  mv "$KAT/dane/graf" "$KAT/dane/graf.stary"; mv "$KAT/dane/graf.nowy" "$KAT/dane/graf"
  mv "$KAT/config.nowy.yml" "$KAT/config.yml"
  systemctl start nt1100-trasy.service
  echo "import OK, czekam na start silnika"
  for i in $(seq 1 60); do curl -fs http://localhost:8989/info >/dev/null && break; sleep 5; done
  echo "TEST (po poprawce NIE powinno byc 'Turn left onto Elizy Orzeszkowej' na 225 m):"
  curl -s "http://localhost:8989/route?point=50.1047,18.9966&point=50.1063,18.9979&profile=auto&points_encoded=false" | python3 -c "import sys,json;p=json.load(sys.stdin)['paths'][0];print(round(p['distance']));[print(i['text'],round(i['distance'])) for i in p['instructions']]"
  echo "stary graf zostaje w $KAT/dane/graf.stary (do usuniecia po akceptacji)"
else
  echo "IMPORT NIEUDANY: zostaje stary graf i stary config"
  rm -rf "$KAT/dane/graf.nowy" "$KAT/config.nowy.yml" "$KAT/config.import.yml"
  exit 1
fi
