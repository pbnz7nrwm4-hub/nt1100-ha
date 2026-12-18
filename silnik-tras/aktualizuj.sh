#!/bin/bash
# Pobiera świeże dane OSM, buduje mapę na kartę ekranu, kafelki mapy do przeglądarki
# i przebudowuje graf tras.
# Uruchamiane przez install-lxc.sh i co miesiąc z crona. Z --sprawdz (cron codziennie): tylko nowe
# skrypty z repozytorium i przebudowa mapy na kartę, gdy nowy build_map.py ma nowszą wersję mapy
# (bez pobierania OSM i bez zatrzymywania silnika tras).
set -euo pipefail
KAT=/opt/nt1100-trasy
. "$KAT/obszar.env"
# Paczki wybrane na stronie serwera map (pakiety.json) nadpisują ustawienia z obszar.env; bez pliku nic się nie zmienia.
[ -s "$KAT/bin/pakiety.py" ] && eval "$(python3 "$KAT/bin/pakiety.py" env "$KAT/pakiety.json" 2>/dev/null || true)"
# MAPA_EKRAN=0 (obszar.env, 29.11): bez mapy na ekran Tab5 (www/mapa) i bez mapy do przeglądarki (www/kafelki.pmtiles); projekt
# ekranu zamknięty, mapy Apex buduje agent na Macu. Silnik tras i graf budują się jak dotąd; brak tych map nie wywołuje przebudowy.
# Domyślnie 1 = bez zmian.
MAPA_EKRAN="${MAPA_EKRAN:-1}"
PBF="$KAT/dane/mapa.osm.pbf"
URL="https://download.geofabrik.de/${OBSZAR}-latest.osm.pbf"
STAN="$KAT/www/stan.json"
OD=$(date +%s)
# Postęp dla dodatku (Motocykl → Silnik tras): www/stan.json, serwer mapy podaje go pod /stan.json.
etap() {  # etap "opis" numer
  printf '{"etap":"%s","krok":%d,"z":5,"od":%d,"t":%d,"pracuje":true}\n' "$1" "$2" "$OD" "$(date +%s)" > "$STAN.tmp"
  mv "$STAN.tmp" "$STAN"
  echo "$(date '+%F %T') [$2/5] $1"
}
koniec() {  # koniec true|false "opis"
  printf '{"etap":"%s","od":%d,"t":%d,"pracuje":false,"ok":%s}\n' "$2" "$OD" "$(date +%s)" "$1" > "$STAN.tmp"
  mv "$STAN.tmp" "$STAN"
}
BLAD=""
podsumuj() {  # na końcu: gotowe albo lista tego, co się nie udało (też w stan.json dla dodatku)
  if [ -n "$BLAD" ]; then
    koniec false "trasy działają, ale: $BLAD (dziennik: /var/log/nt1100-trasy.log)"
    echo "$(date '+%F %T') UWAGA: $BLAD – szczegóły wyżej"
  else
    koniec true "$1"
    echo "$(date '+%F %T') gotowe"
  fi
  sprawdz
}
sprawdz() {  # co jest w kontenerze
  echo "Stan kontenera:"
  [ -d "$KAT/dane/graf" ] && echo "  [OK] graf tras" || echo "  [BRAK] graf tras"
  if [ "$MAPA_EKRAN" = 0 ]; then
    echo "  [WYŁĄCZONE] mapa na ekran i mapa do przeglądarki (MAPA_EKRAN=0)"
  else
    [ -s "$KAT/www/mapa/manifest.json" ] && echo "  [OK] mapa na ekran ($(du -sh "$KAT/www/mapa" | cut -f1))" || echo "  [BRAK] mapa na ekran"
    [ -s "$KAT/www/kafelki.pmtiles" ] && echo "  [OK] mapa do przeglądarki ($(du -h "$KAT/www/kafelki.pmtiles" | cut -f1))" || echo "  [BRAK] mapa do przeglądarki"
  fi
  [ -d "$KAT/www/dem" ] && echo "  [OK] dane gór ($(du -sh "$KAT/www/dem" | cut -f1))" || echo "  [BRAK] dane gór"
  echo "  wolne miejsce: $(df -Ph "$KAT" | awk 'NR==2{print $4}')"
}
[ "${1:-}" = "--stan" ] && { sprawdz; exit 0; }
# jedno uruchomienie naraz (codzienne sprawdzenie nie wchodzi w miesięczną budowę)
exec 9>/run/nt1100-aktualizuj.lock
flock -n 9 || { echo "$(date '+%F %T') aktualizacja już trwa"; exit 0; }
# codzienne sprawdzenie w cronie (kontenery zainstalowane przed 1.5.23 miały tylko miesięczne)
if [ -f /etc/cron.d/nt1100-trasy ] && ! grep -q -- "--sprawdz" /etc/cron.d/nt1100-trasy; then
  echo "45 4 * * * root $KAT/bin/aktualizuj.sh --sprawdz >> /var/log/nt1100-trasy.log 2>&1" >> /etc/cron.d/nt1100-trasy
fi
trap 'koniec false "przerwane z błędem (dziennik: /var/log/nt1100-trasy.log)"; systemctl start nt1100-trasy.service nt1100-mapa.service || true' ERR
# przerwanie (Ctrl+C, zamknięte okno konsoli): silnik tras nie zostaje wyłączony
trap 'koniec false "przerwane"; systemctl start nt1100-trasy.service nt1100-mapa.service || true; exit 130' INT TERM HUP
mkdir -p "$KAT/www"

# Skrypty kontenera z repozytorium (gałąź main): poprawki budowy mapy dochodzą same, bez ponownej
# instalacji. Wyłączenie: SAMOAKTUALIZACJA=0 w obszar.env. Ustawień (obszar.env, config.yml) nie rusza.
REPO_TAR="https://github.com/pbnz7nrwm4-hub/nt1100-ha/archive/refs/heads/main.tar.gz"
aktualizuj_skrypty() {
  local tmp zmiany="" plik
  tmp=$(mktemp -d)
  if ! curl -L --fail -sS -m 120 -o "$tmp/repo.tgz" "$REPO_TAR" \
     || ! tar -xzf "$tmp/repo.tgz" -C "$tmp" --strip-components=2 --wildcards '*/silnik-tras/*' \
     || ! bash -n "$tmp/aktualizuj.sh" || ! python3 -m py_compile "$tmp/build_map.py" "$tmp/mapa-serwer.py" "$tmp/siec.py"; then
    echo "$(date '+%F %T') skrypty z repozytorium niedostępne, zostają obecne"
    rm -rf "$tmp"; return 0
  fi
  # 1.5.48: config.yml i motocykl.json z repozytorium leżą w bin/ jako wzór; do użytku wchodzą dopiero przy budowie
  # grafu (krok 5), bo działający silnik musi pasować do swojego grafu (np. tryb LM z e3)
  for plik in build_map.py siec.py mapa-serwer.py aktualizuj.sh kafelki.sh dem.py pusta_woda.py pomiar_mapy.py kontrola_zgodnosci.py pakiety.py miejsca.py znacznik.py par_tras.py config.yml motocykl.json auto.json apex-paczka.sh apex-build.sh apex-prep-vector.py apex-ne-prep.py apex-dodatki.py apex-publikuj.py apex-style-moto-day.json apex-style-moto-night.json apex-style-car-day.json apex-style-car-night.json; do
    [ -s "$tmp/$plik" ] || continue
    if ! cmp -s "$tmp/$plik" "$KAT/bin/$plik"; then
      cp "$tmp/$plik" "$KAT/bin/$plik.nowy" && mv "$KAT/bin/$plik.nowy" "$KAT/bin/$plik"
      zmiany="$zmiany $plik"
    fi
  done
  # 1.7.17: zdrowie.sh (cron co minutę) osobno od listy plików powyżej
  if [ -s "$tmp/zdrowie.sh" ] && ! cmp -s "$tmp/zdrowie.sh" "$KAT/bin/zdrowie.sh"; then
    cp "$tmp/zdrowie.sh" "$KAT/bin/zdrowie.sh.nowy" && mv "$KAT/bin/zdrowie.sh.nowy" "$KAT/bin/zdrowie.sh" && chmod +x "$KAT/bin/zdrowie.sh"
    zmiany="$zmiany zdrowie.sh"
  fi
  chmod +x "$KAT/bin/aktualizuj.sh" "$KAT/bin/kafelki.sh"
  rm -rf "$tmp"
  [ -z "$zmiany" ] && return 0
  echo "$(date '+%F %T') nowe skrypty:$zmiany"
  case "$zmiany" in *mapa-serwer.py*|*pakiety.py*) systemctl restart nt1100-mapa.service || true ;; esac
  case "$zmiany" in *aktualizuj.sh*) exec env NT1100_SKRYPTY=1 "$KAT/bin/aktualizuj.sh" "$@" ;; esac
}
# 1.5.48: także po przejściu na nowy aktualizuj.sh (NT1100_SKRYPTY=1) – stara wersja nie znała config.yml
# i motocykl.json, więc nowa pobiera je sama; aktualizuj.sh jest już ten sam, więc nie ma drugiego przejścia
if [ "${SAMOAKTUALIZACJA:-1}" != 0 ]; then
  [ "${1:-}" = "--sprawdz" ] || etap "aktualizacja skryptów" 1
  aktualizuj_skrypty "$@"
fi

# Mapa na ekran zbudowana starszym build_map.py (np. bez warstwy terenu) jest przebudowywana,
# nawet gdy dane OSM się nie zmieniły.
mapa_aktualna() {
  [ "$MAPA_EKRAN" = 0 ] && return 0   # mapa na ekran wyłączona: nic do przebudowy
  local jest chce
  chce=$(python3 "$KAT/bin/build_map.py" --wersja 2>/dev/null || echo 0)
  jest=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("wersja", 0))' \
         "$KAT/www/mapa/manifest.json" 2>/dev/null || echo 0)
  [ "$jest" -ge "$chce" ] 2>/dev/null
}
buduj_mape() {
  if [ "$MAPA_EKRAN" = 0 ]; then
    echo "$(date '+%F %T') MAPA_EKRAN=0: mapa na ekran pominięta"
    return 0
  fi
  etap "mapa na ekran" 2
  # Budowa mapy (Python, 1–3 GB) obok silnika tras (Java do PAMIEC) nie mieści się w RAM kontenera:
  # silnik szedł do swapu i potem nie liczył tras. Na czas budowy silnik stoi; wraca też po błędzie (trap).
  systemctl stop nt1100-trasy.service || true
  trap 'systemctl start nt1100-trasy.service || true' EXIT
  rm -rf "$KAT/www/mapa.nowa"
  [ "${MAPA_APEX:-0}" = "1" ] && export MAPA_APEX_POI="$KAT/dane/apex-poi.json"
  python3 "$KAT/bin/build_map.py" "$PBF" "$KAT/www/mapa.nowa"
  rm -rf "$KAT/www/mapa.stara"
  [ -d "$KAT/www/mapa" ] && mv "$KAT/www/mapa" "$KAT/www/mapa.stara"
  mv "$KAT/www/mapa.nowa" "$KAT/www/mapa"
  rm -rf "$KAT/www/mapa.stara"
  systemctl start nt1100-mapa.service
  systemctl start nt1100-trasy.service || true
  buduj_apex
}

# Apex (aplikacja na Androida): paczka mapy do pobrania przez dodatek (www/apex). Włączane MAPA_APEX=1 w obszar.env;
# błąd nie psuje reszty budowy, poprzednia paczka zostaje.
buduj_apex() {
  [ "${MAPA_APEX:-0}" = "1" ] || return 0
  [ -x "$KAT/bin/apex-paczka.sh" ] || chmod +x "$KAT/bin/apex-paczka.sh" "$KAT/bin/apex-build.sh" 2>/dev/null || true
  etap "paczka mapy dla Apex" 2
  "$KAT/bin/apex-paczka.sh" || echo "$(date '+%F %T') paczka Apex nieudana, zostaje poprzednia"
}

# Paczka „Ciekawe miejsca” (Wikipedia): www/miejsca.json dla dodatku; błąd nie psuje reszty budowy.
buduj_miejsca() {
  [ "${MAPA_MIEJSCA:-0}" = "1" ] || { rm -f "$KAT/www/miejsca.json"; return 0; }
  python3 "$KAT/bin/miejsca.py" "$PBF" "$KAT/www/miejsca.json" --cache "$KAT/dane/miejsca-cache.json" \
    --grupy "${MAPA_MIEJSCA_GRUPY:-}"
}
# Z GUI: tylko ciekawe miejsca (silnik tras działa dalej) albo tylko mapa do przeglądarki (np. po włączeniu budynków).
if [ "${1:-}" = "--miejsca" ]; then
  [ -s "$PBF" ] || { koniec false "brak danych OSM"; exit 1; }
  etap "ciekawe miejsca (Wikipedia)" 2
  if buduj_miejsca; then koniec true "ciekawe miejsca gotowe"; else koniec false "ciekawe miejsca nieudane (dziennik: /var/log/nt1100-trasy.log)"; fi
  exit 0
fi
if [ "${1:-}" = "--kafelki" ]; then
  [ -s "$PBF" ] || { koniec false "brak danych OSM"; exit 1; }
  etap "mapa do przeglądarki (trasy nie liczą się)" 3
  systemctl stop nt1100-trasy.service || true
  trap 'systemctl start nt1100-trasy.service || true' EXIT
  if "$KAT/bin/kafelki.sh" "$PBF"; then koniec true "mapa do przeglądarki gotowa"; else koniec false "mapa do przeglądarki nieudana, zostaje poprzednia"; fi
  exit 0
fi

# Kandydat (z GUI „Buduj”): mapa budowana do www/mapa.kandydat z obecnych danych OSM, bieżąca mapa NIETKNIĘTA.
# Dodatkowe argumenty (np. --bbox) idą do build_map.py. Wynik kontroli zgodności: www/kandydat.json.
if [ "${1:-}" = "--kandydat" ]; then
  shift
  [ -s "$PBF" ] || { koniec false "brak danych OSM do budowy nowej mapy"; exit 1; }
  etap "nowa mapa na próbę: budowa (trasy nie liczą się)" 2
  systemctl stop nt1100-trasy.service || true
  trap 'systemctl start nt1100-trasy.service || true' EXIT
  rm -rf "$KAT/www/mapa.kandydat"
  python3 "$KAT/bin/build_map.py" "$PBF" "$KAT/www/mapa.kandydat" "$@" || { koniec false "budowa nowej mapy nieudana, obecna mapa bez zmian"; exit 1; }
  etap "nowa mapa na próbę: sprawdzanie, czy pasuje do ekranu" 3
  if [ -s "$KAT/www/zgodnosc.json" ]; then
    python3 "$KAT/bin/kontrola_zgodnosci.py" "$KAT/www/mapa.kandydat" "$KAT/www/zgodnosc.json" --json "$KAT/www/kandydat.json" || true
  else
    echo '{"ok":false,"powody":["brak zgodnosc.json z firmware – nie ma z czym porównać"]}' > "$KAT/www/kandydat.json"
  fi
  koniec true "nowa mapa na próbę gotowa, czeka na decyzję; obecna mapa bez zmian"
  exit 0
fi

if [ "${1:-}" = "--sprawdz" ]; then
  if [ -s "$KAT/www/mapa/manifest.json" ] && [ -s "$PBF" ] && ! mapa_aktualna; then
    echo "$(date '+%F %T') nowa wersja mapy na ekran – przebudowa z obecnych danych OSM"
    buduj_mape
    podsumuj "gotowe (nowa wersja mapy na ekran)"
  fi
  exit 0
fi

etap "pobieranie danych OSM" 1
echo "$(date '+%F %T') pobieranie $URL"
curl -L --fail -sS -z "$PBF" -o "$PBF.nowy" "$URL" || { echo "pobieranie nieudane"; koniec false "pobieranie danych OSM nieudane"; exit 1; }
# 1.5.48: WYMUS=1 (Adrian 9.11: jedna pełna przebudowa) – pełna budowa także bez nowych danych OSM
if [ ! -s "$PBF.nowy" ] && [ -n "${WYMUS:-}" ] && [ -s "$PBF" ]; then
  echo "$(date '+%F %T') dane OSM bez zmian, ale WYMUS=1: pełna przebudowa z obecnych"
  rm -f "$PBF.nowy"
elif [ ! -s "$PBF.nowy" ]; then
  echo "dane bez zmian"
  rm -f "$PBF.nowy"
  if [ -d "$KAT/dane/graf" ] && { [ "$MAPA_EKRAN" = 0 ] || [ -s "$KAT/www/mapa/manifest.json" ]; }; then
    # graf i mapa na kartę są; dobuduj tylko to, czego brakuje (np. po aktualizacji do 1.5.0)
    systemctl start nt1100-mapa.service
    if ! mapa_aktualna; then
      echo "$(date '+%F %T') mapa na ekran w starszym formacie – przebudowa"
      buduj_mape
    fi
    if [ "$MAPA_EKRAN" != 0 ] && [ ! -s "$KAT/www/kafelki.pmtiles" ]; then
      etap "mapa do przeglądarki (trasy nie liczą się)" 3
      systemctl stop nt1100-trasy.service || true
      "$KAT/bin/kafelki.sh" "$PBF" || { echo "$(date '+%F %T') kafelki nieudane"; BLAD="mapa do przeglądarki nieudana"; }
    fi
    systemctl start nt1100-trasy.service
    etap "dane wysokości gór" 4
    python3 "$KAT/bin/dem.py" "$KAT/www" || { echo "$(date '+%F %T') dane wysokości niepełne"; BLAD="${BLAD:+$BLAD, }dane gór niepełne"; }
    podsumuj "gotowe (dane bez zmian)"
    exit 0
  fi
else
  mv "$PBF.nowy" "$PBF"
fi

buduj_mape

# Planetiler i import GraphHoppera potrzebują dużo pamięci: silnik tras stoi na czas budowy.
etap "mapa do przeglądarki (trasy nie liczą się)" 3
systemctl stop nt1100-trasy.service || true   # silnik stoi także przy MAPA_EKRAN=0: import grafu (krok 5) nie mieści się w RAM obok niego
if [ "$MAPA_EKRAN" != 0 ]; then
  "$KAT/bin/kafelki.sh" "$PBF" || { echo "$(date '+%F %T') kafelki nieudane, zostaje poprzednia mapa"; BLAD="mapa do przeglądarki nieudana"; }
else
  echo "$(date '+%F %T') MAPA_EKRAN=0: mapa do przeglądarki pominięta"
fi
etap "dane wysokości gór (pobiera tylko brakujące)" 4
python3 "$KAT/bin/dem.py" "$KAT/www" || { echo "$(date '+%F %T') dane wysokości niepełne"; BLAD="${BLAD:+$BLAD, }dane gór niepełne"; }

buduj_miejsca || { echo "$(date '+%F %T') ciekawe miejsca nieudane"; BLAD="${BLAD:+$BLAD, }ciekawe miejsca nieudane"; }

etap "graf tras (trasy nie liczą się)" 5
# 1.5.48: ustawienia silnika z repozytorium (e3 LM, e5, wysokości) wchodzą razem z nowym grafem; gdy import się nie
# uda, wracają poprzedni graf i poprzednie ustawienia – silnik tras dodatku zawsze ma działający graf
# 1.7.16: import idzie do dane/graf.nowy, a działający graf zostaje nietknięty aż do sukcesu (dawniej graf był przenoszony na graf.stary przed
# importem, więc przerwany import – OOM, restart kontenera – zostawiał niepełny graf, a następny przebieg kasował dobrą kopię)
rm -rf "$KAT/dane/graf.nowy"
cp "$KAT/config.yml" "$KAT/config.yml.stary"
cp "$KAT/modele/motocykl.json" "$KAT/modele/motocykl.json.stary"
[ -s "$KAT/bin/config.yml" ] && cp "$KAT/bin/config.yml" "$KAT/config.yml"
[ -s "$KAT/bin/motocykl.json" ] && cp "$KAT/bin/motocykl.json" "$KAT/modele/motocykl.json"
[ -s "$KAT/bin/auto.json" ] && cp "$KAT/bin/auto.json" "$KAT/modele/auto.json"   # profil „auto” (30.11); stary config go nie używa
mkdir -p "$KAT/dane/srtm"
cd "$KAT"
# config na czas importu: ten sam, tylko graph.location wskazuje graf.nowy
sed "s#^\( *graph.location:\).*#\1 $KAT/dane/graf.nowy#" "$KAT/config.yml" > "$KAT/config.import.yml"
grep -q "graf.nowy" "$KAT/config.import.yml" || { echo "$(date '+%F %T') UWAGA: nie udało się wskazać graf.nowy w config.import.yml – import przerwany, graf bez zmian"; BLAD="${BLAD:+$BLAD, }import grafu pominięty (config)"; }
# sterta importu osobno od sterty serwera (import z LM potrzebuje ok. 4,5 GB, serwer mniej): PAMIEC_IMPORT w obszar.env, domyślnie jak PAMIEC
if grep -q "graf.nowy" "$KAT/config.import.yml" && java -Xmx"${PAMIEC_IMPORT:-$PAMIEC}" -Xms1g -jar "$KAT/graphhopper-web.jar" import "$KAT/config.import.yml"; then
  echo "$(date '+%F %T') graf tras: nowy z ustawieniami z repozytorium"
  # podmiana: graf -> graf.stary, graf.nowy -> graf (dwa mv w jednym katalogu), dopiero potem sprzątanie
  rm -rf "$KAT/dane/graf.stary"
  [ -d "$KAT/dane/graf" ] && mv "$KAT/dane/graf" "$KAT/dane/graf.stary"
  mv "$KAT/dane/graf.nowy" "$KAT/dane/graf"
  # znacznik danych grafu: do porównania z paczką mapy Apex (czy liczą na tych samych danych)
  python3 "$KAT/bin/znacznik.py" "$PBF" > "$KAT/dane/graf-znacznik.json.tmp" 2>/dev/null \
    && mv "$KAT/dane/graf-znacznik.json.tmp" "$KAT/dane/graf-znacznik.json" || rm -f "$KAT/dane/graf-znacznik.json.tmp"
  rm -rf "$KAT/dane/graf.stary" "$KAT/config.yml.stary" "$KAT/modele/motocykl.json.stary" "$KAT/config.import.yml"
else
  echo "$(date '+%F %T') graf tras: import NIEUDANY – wraca poprzedni graf i ustawienia"
  rm -rf "$KAT/dane/graf.nowy"       # niepełny graf nowy; działający graf nie był ruszany
  mv "$KAT/config.yml.stary" "$KAT/config.yml"
  mv "$KAT/modele/motocykl.json.stary" "$KAT/modele/motocykl.json"
  BLAD="${BLAD:+$BLAD, }nowy graf tras nieudany (działa poprzedni)"
fi
systemctl start nt1100-trasy.service
podsumuj "gotowe"
echo "$(date '+%F %T') gotowe"
