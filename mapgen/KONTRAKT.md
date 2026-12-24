# mapgen 2: kontrakt (17.12.2026)

Cel (decyzja Adriana 17.12): „Zbuduj mapę od zera” w Stacji = JEDEN przebieg od pobrania świeżych danych do zwalidowanej paczki
czekającej na podpis. Zero poleceń w Terminalu w normalnej pracy. Nic nie publikuje, nie instaluje na tablecie, nie rusza CT100.

## 1. Miejsca (Mac, macOS, Python 3.9, tylko biblioteka standardowa + narzędzia: osmium, tippecanoe, openssl, overturemaps)

- `BASE = ~/apex-map-mac` (nadpisywalne zmienną `MAPGEN_BASE`; testy używają katalogu tymczasowego).
- Kod: WYŁĄCZNIE z repozytorium nt1100-ha, katalog `mapgen/`. Agent map rozpakowuje wskazany commit do `BASE/kod/<commit>/mapgen/`
  i uruchamia `python3 BASE/kod/<commit>/mapgen/mapgen.py …`. Kod nie pisze do własnego katalogu.
- `BASE/budowy/<ID>/` (ID = `RRRRMMDD-GGMMSS`): `budowa.json` (stan budowy), `dziennik.log` (jedyny dziennik), `wejscia/`,
  `praca/` (katalog roboczy etapów, odpowiednik dawnego ws), `etapy/<klucz>.json` (rozliczenie etapu), `paczka/` (wynik).
- `BASE/zasoby/`: pamięć podręczna rzeczy wielokrotnego użytku, każda z sumą SHA-256 w nazwie albo pliku obok:
  `osm/`, `overture/<release>/`, `prg/`, `glyphs/`, `dem/`, `wiki/` (wiki-cache.json, wikidata-cache.json).
  Przy pierwszym uruchomieniu etap „kontrola_wstepna” zasila zasoby z istniejących katalogów (`~/apex-ir-mac/op-r42/prg`,
  `~/apex-map-mac/ws/{glyphs,dem,wiki-cache.json,wikidata-cache.json}`), jeżeli tam są; brak wymaganych = błąd z jasnym komunikatem.
- `BASE/stan.json`: stan dla agenta/Stacji (p. 3). Zapis atomowy (plik tymczasowy + `os.replace`), co ≤ 30 s i przy każdej zmianie.
- `BASE/biezaca.json`: wskaźnik ostatniej ZWALIDOWANEJ budowy `{id, paczka, sha256, files_sha256, graph_generation_id, zrodla, czas}`.
  Zmieniany dopiero po udanej walidacji. Nieudana budowa go nie dotyka.
- `BASE/mapgen/params.json`: konfiguracja użytkownika (zostaje): `approval_id`, `integration_only`, `key`, opcjonalnie `overture_release`
  (domyślnie najnowsze), `osm_url` (domyślnie https://download.geofabrik.de/europe/poland-latest.osm.pbf), `zachowaj_budowy` (domyślnie 2).
- Blokada: `BASE/.budowa.lock` (flock). Druga budowa = kod wyjścia 4 i komunikat „budowa już trwa”.

## 2. Polecenia (`mapgen.py`)

| Polecenie | Działanie | Kod wyjścia |
| --- | --- | --- |
| `build --new` | nowy katalog budowy, wszystkie etapy na świeżych danych | 0 = paczka zwalidowana, czeka na podpis; 2 = błąd etapu; 3 = zatrzymana; 4 = zajęte |
| `build --resume [ID]` | wznawia ostatnią (albo wskazaną) niezakończoną budowę od pierwszego niezaliczonego etapu | jak wyżej |
| `stop` | prosi trwającą budowę o zatrzymanie: plik `STOP` w katalogu budowy + SIGTERM do grupy procesów etapu | 0 |
| `sign [--passin-stdin]` | podpisuje paczkę z `biezaca.json`; NICZEGO nie podmienia w treści | 0, 2, 5 = złe hasło |
| `status` | wypisuje `stan.json` | 0 |
| `list` | lista budów (JSON): id, stan, rozmiar, czy bieżąca | 0 |
| `publish-check [--tryb integracja|publikacja]` | jak dotąd (bramka) | 0 / 3 |
| `attest ID STAN [--note]` | jak dotąd | 0 |

Brak opcji `--rebuild`, brak ukrytych znaczników. Etap jest pomijany tylko wtedy, gdy `etapy/<klucz>.json` istnieje, ma `stan: "zrobiony"`
i jego `wejscia_sha256` równa się sumie policzonej teraz z tożsamości wejść (sumy plików wejściowych + suma kodu etapu + parametry).

## 3. `stan.json` (nadzbiór formatu Stacji 1.6.0; istniejące pola zachowują znaczenie)

```json
{
 "status": "bezczynny|buduje|zatrzymywanie|zatrzymana|blad|czeka_na_podpis|gotowa_do_publikacji",
 "generator": "mapgen", "wersja_kontraktu": 2, "region": "polska", "aktualizacja": "2026-12-17T20:00:00Z",
 "budowa": {"id": "20261217-210000", "start": "…Z", "kod_commit": "8d12f1a…", "katalog": "…/budowy/20261217-210000"},
 "postep": {"procent": 37, "nr_kroku": 5, "kroków": 12, "pozostalo_s": 9000, "koniec": "01:30",
   "kroki": [{"krok": "osm", "nazwa": "Pobranie OSM (Geofabrik)", "stan": "oczekuje|trwa|zrobiony|pominiety|blad",
              "s": 312, "oczekiwane_s": 600, "szczegol": "2,1 GB, 2026-12-16"}]},
 "zrodla": [{"nazwa": "OSM (PBF)", "rola": "…", "wersja": "2026-12-16", "stan": "ok|blad|nieznane", "sprawdzono": "…"}],
 "bramki": [{"id": "generator|dataset|poi|binaria|konsument|odbior", "stan": "ok|blad|nie_wykonano", "przyczyna": "…", "raport": null}],
 "paczka": {"sha256": null, "format_grafu": "apex-map-d1-graph/2.0", "graph_generation_id": null, "files_sha256": null,
            "release_approval_id": null, "integration_only": true, "podpisana": false, "bytes": null},
 "bramka_publikacji": {"tryb": "integracja", "dozwolone": false, "powody": [], "sprawdzono": "…"},
 "podpis": {"stan": "brak|czeka_na_haslo|podpisano|anulowano|blad", "komunikat": "", "czas": "…"},
 "blad": "[graf_ir] bramka: 12 blokad",            
 "blad_szczegoly": {"etap": "graf_ir", "komunikat": "…", "ogon": ["ostatnie ≤ 30 wierszy dziennika etapu"]},
 "dziennik_ogon": ["ostatnie ≤ 50 wierszy dziennik.log"],
 "decyzja": "tekst dla człowieka, co dalej"
}
```
`oczekiwane_s` to szacunek (z ostatniej udanej budowy, gdy jest; inaczej domyślne). `procent` liczony z etapów zrobionych + bieżącego.
`pole "podpis"` dopisuje agent (on prowadzi okienko z hasłem); mapgen przy `sign` ustawia `paczka.podpisana` i `status`.

## 4. Etapy (klucze stałe, kolejność stała)

| Nr | Klucz | Nazwa w Stacji | Skrót treści |
| --- | --- | --- | --- |
| 1 | `kontrola_wstepna` | Kontrola wstępna | narzędzia i wersje, wolne miejsce (≥ 80 GB), zasoby, params, suma kodu operatora |
| 2 | `osm` | Pobranie OSM (Geofabrik) | pobranie PBF + md5 z Geofabrik, `osmium fileinfo`, `build-inputs.json` |
| 3 | `overture` | Pobranie Overture | `rc_overture.py` (SDK overturemaps), `source.json`, `routing-source.json` |
| 4 | `poi_snapshot` | Snapshot POI | `poi_engine.py prepare` → `poi-snapshot.json` |
| 5 | `graf_ir` | Graf: IR i bramka | tags-filter, check-refs (reguła R4.1), `osmium cat`, `compile_disk.py`, bramka 0 blokad |
| 6 | `graf_emisja` | Graf: emisja i kontrola | `emit_disk.py` emit, parity, structural |
| 7 | `dem_wikipedia` | Wysokości i Wikipedia | `dem.py`, `miejsca.py` z pamięcią podręczną i ponawianiem 429 |
| 8 | `kafle` | Kafle, granice, style | `apex-build-prg.sh`, `prepare_styles.py`, styl końcowy (dawny STYLE-1.0.5) |
| 9 | `rdzen` | Rdzeń: adresy, POI, wysokości | `build_map.py` ze snapshotem POI |
| 10 | `ciekawe` | Ciekawe miejsca | `apex-dodatki.py` + filtr (dawny ciekawe_filtr) |
| 11 | `skladanie` | Składanie paczki | `assemble.py` + układ końcowy (dawna część „build” z MAKE-RELEASE bez podpisu) |
| 12 | `walidacja` | Walidacja końcowej paczki | kontrole dawnego VALIDATE-PACKAGE-RC na paczce końcowej; zapis `biezaca.json` |

## 5. Interfejs etapu (Python)

`mapgen/etapy/<klucz>.py` definiuje:
```python
NAZWA = "Pobranie OSM (Geofabrik)"; OCZEKIWANE_S = 600
def wejscia(ctx) -> dict:      # tożsamość wejść: {"nazwa": "sha256 albo wartość"}; silnik dodaje sumę kodu etapu
def wykonaj(ctx) -> dict:      # robi etap; zwraca {"szczegol": "tekst dla Stacji", ...dowolne metadane do etapy/<klucz>.json}
```
`ctx` (dostarcza silnik, `mapgen/silnik.py`): `ctx.base`, `ctx.budowa` (katalog budowy), `ctx.praca`, `ctx.wejscia_dir`, `ctx.zasoby`,
`ctx.operator` (katalog `mapgen/operator` w kodzie), `ctx.params` (dict), `ctx.log(tekst)`, `ctx.sh(cmd: list, env=None, cwd=None)`
(uruchamia w nowej grupie procesów, wyjście do dziennika, wyjątek `BladEtapu` przy kodzie ≠ 0, reaguje na STOP),
`ctx.szczegol(tekst)` (bieżący opis w stan.json), `ctx.wynik(klucz)` (metadane wcześniejszego etapu), `ctx.sha256(plik)`.
Błąd etapu = `raise BladEtapu("komunikat po polsku, co się stało i co zrobić")`.

## 6. Paczka i podpis

- Etap 11 tworzy paczkę w UKŁADZIE KOŃCOWYM (manifest.json i pliki mapy w katalogu głównym, wszystkie flagi i `release_approval_id`
  z params), bez `release.json` i `release.sig`, plus osobny ZIP dowodów. Style, `poi.json`, `ciekawe.json`, pliki dodatkowe:
  wszystko wchodzi w etapach 8–11, u źródła.
- Etap 12 waliduje tę paczkę i zapisuje jej `files_sha256` do `biezaca.json`.
- `sign`: liczy `files_sha256` paczki, porównuje z `biezaca.json` (różnica = odmowa), tworzy `release.json` w dotychczasowym
  schemacie (bajt w bajt te same pola co dotychczasowy MAKE-RELEASE.py; kontrakt Apex 1.0.3 NIE może się zmienić), podpisuje
  ECDSA P-256 kluczem z params, dopisuje oba pliki do ZIP-a, weryfikuje podpis kluczem publicznym, zapisuje `release-report.json`.
  Hasło tylko ze stdin (`--passin-stdin`) albo z pytania openssl; nigdy w argumentach, pliku, dzienniku.
- Poprzednia podpisana paczka nie jest nadpisywana: każda budowa ma własny katalog `paczka/`.

## 7. Agent map na Macu (lokalne-ai `studio/bin`) i Stacja (nt1100-ha `stacja/`)

- Agent: `buduj polska --wymus` (Stacja: `/api/apex/mapy-akcja {op:"buduj_wymus", region:"polska"}`) = pobranie kodu z repozytorium
  (`git archive <ref> mapgen` z `konf["repo"]`, ref = `konf["mapgen_ref"]`, domyślnie `origin/main`) + `mapgen.py build --new`.
  Zwykłe `buduj polska` = `build --resume` gdy jest niedokończona budowa, inaczej `build --new`.
- Nowe polecenia agenta (Stacja: `/api/apex/mapy-polecenie {op: …}`): `budowa_zatrzymaj` → `mapgen.py stop`;
  `budowa_wznow` → `build --resume` w tle; `podpisz` → okienko macOS z hasłem → `mapgen.py sign --passin-stdin` (jak dotąd).
- `status.json` agenta przekazuje z `BASE/stan.json` pola: `generator, budowa, postep, zrodla, bramki, paczka, bramka_publikacji,
  blad, blad_szczegoly, dziennik_ogon, decyzja` oraz dopisuje `podpis` (z `sign-result.json`). Status mapgen `czeka_na_podpis`
  agent pokazuje jako własny status `czeka_na_podpis`.
- Stacja: ekran Budowa pokazuje 12 etapów z `postep.kroki[].nazwa/stan/s/szczegol`, `dziennik_ogon`, `blad_szczegoly`, `zrodla`,
  stan `podpis`; przyciski: „Zbuduj mapę od zera”, „Wznów”, „Zatrzymaj”, „Podpisz paczkę”. Tekst z agenta zawsze przez `esc()`.

## Uzupełnienia (przegląd niezależny, 17.12.2026 – doprecyzowania, treść powyżej bez zmian)

1. `overturemaps` to pakiet Pythona (SDK), nie narzędzie w PATH. Aktualne wydania wymagają Pythona ≥ 3.11, więc etap 3
   uruchamia `rc_overture.py` osobnym interpreterem: `params.json` → `overture_python`, potem `BASE/venv/bin/python`,
   potem interpreter mapgen i `python3`. Kontrola wstępna sprawdza import SDK tym interpreterem. Reszta mapgen: Python 3.9.
2. `silnik.py` i `mapgen.py` dopisują `/opt/homebrew/bin` i `/usr/local/bin` na koniec PATH (launchd daje tylko systemowy).
3. Błąd poza etapami też trafia do `stan.json`: `blad_szczegoly.etap` = `silnik` (wyjątek w silniku, przed lub między
   etapami) albo `agent` (agent map nie pobrał kodu, nie uruchomił mapgen albo mapgen padł bez wpisu). Stacja ma dla
   obu nazwy. Wiersze `ogon` i `dziennik_ogon` są przycinane do 600 znaków.
4. `kod_commit`: nazwa katalogu `kod/<commit>/`, a gdy nie jest skrótem – zmienna `MAPGEN_KOD_COMMIT` (hex 7–64).
5. `budowa_wznow` → agent `buduj polska --wznow` → zawsze `mapgen.py build --resume` (nigdy `--new`). Przed decyzją
   „wznowić czy od zera” agent odświeża stan poleceniem `mapgen.py status`.
6. Agent przekazuje `zatrzymywanie` w trakcie budowy; stan „buduje” bez żywego procesu agenta pokazuje jako
   `zatrzymana` (da się wznowić). `sign-result.json` ma dodatkowe pole `budowa` (id podpisanej budowy); wynik podpisu
   innej budowy nie jest pokazywany przy nowej paczce.
7. Tożsamość etapu 11 (`skladanie`) liczy się z etapów 2–10; ponowna kontrola wstępna przy wznowieniu jej nie zmienia.
   Wejścia etapu 6 biorą skrót manifestu IR z zapisu etapu 5, bo `assemble.py` przenosi pliki IR do `evidence/`.
   Jeśli po składaniu trzeba powtórzyć etap 5–10, mapgen mówi wprost: „Zbuduj mapę od zera”.
8. Etap 3 kopiuje `build-inputs.json` → `evidence/BUILD-INPUTS.json` i `graph/PINS.json` → `evidence/COUNTRY-PINS.json`
   (jak `BUILD-CT100.sh`).
9. (18.12, etap 2, doprecyzowania p. 9) `send`: adb najpierw z `params.adb` (gdy wpisany), potem PATH, `/opt/homebrew/bin`,
   `/usr/local/bin`, `~/Library/Android/sdk/platform-tools`. Kod 6 także dla tabletu `unauthorized`/`offline` i gdy widać więcej
   niż jedno urządzenie W DOWOLNYM stanie bez numeru (paczka nie może trafić na telefon). Wolne miejsce: `df -k`, zapasowo
   `stat -f`; nieodczytane = błąd 2 (nie wysyłamy w ciemno); potrzeba = paczka + 1 GiB − rozmiar istniejącego `.part`. Przerwane
   albo stojące > 5 min kopiowanie i niezgodna suma = `.part` usunięty, kod 2. `wysylka.json` ma też `tablet` i `bytes`
   (pole `tablet` w `stan.json` też je przenosi); `stan: trwa` bez żywej blokady `.wysylka.lock` jest pokazywane jako `blad`
   („wysyłka przerwana”).
10. `list`: `stan` bez zmian znaczenia (wartość z `budowa.json`, np. `zwalidowana`), `rozmiar` = `bytes`; obok pola z p. 9.2,
    a stan w słowniku p. 9.2 jako `stan_stacji`. Bez limitu 10.
11. `clean`: plik towarzyszący przerwanego pobrania `*.part.json` traktowany jak `*.part`. Wyjście ma dodatkowe pole `uwagi`
    (pominięte dowiązania, wątpliwości). Budowa, której odwołań do PBF/Overture nie da się odczytać (nieczytelny JSON, etap
    zrobiony bez zapisanego pliku/wydania, katalog budowy bez `budowa.json`), wstrzymuje sprzątanie tego rodzaju zasobów.
    Odmowa (trwa budowa) = jedno zdanie na wyjściu, kod 2. `clean` i `remove` trzymają przez chwilę `BASE/.budowa.lock`
    (opis blokady bez `id`), żeby w tym czasie nie wystartowała budowa.
12. `remove`: katalog najpierw dostaje nazwę `BASE/budowy/.usuwane-<ID>-<pid>`, potem jest kasowany bez śledzenia dowiązań;
    za budowy uchodzą tylko katalogi o nazwie `RRRRMMDD-GGMMSS`. Nieczytelny `biezaca.json` albo blokada budowy bez `id` = odmowa.
    Wyjście: jedno zdanie (kod 0 albo 2).
13. `stan.json`: `dysk.policzono` (czas ostatniego liczenia rozmiarów); pola bez danych = `null`, nie 0. Po podpisie paczki
    `integration_only` `decyzja` zaczyna się od „paczka podpisana, gotowa do wysłania na tablet; nie jest przeznaczona do
    publikacji dla kolegów” i dopisuje stan wysyłki na tablet.
14. (18.12, przegląd niezależny etapu 2) `send`: numer urządzenia po Wi-Fi zaczynający się od `adb-` jest zwykłym urządzeniem;
    plik docelowy tej budowy o zgodnym rozmiarze, ale złej sumie, jest usuwany przed nowym kopiowaniem (nie zostaje pod końcową
    nazwą, gdy kopiowanie się nie uda); limit kopiowania 3 h (krócej niż 4 h limitu agenta). Blokady `.budowa.lock` i
    `.wysylka.lock`: zajęcie ponawiane przez ok. 0,3 s, bo samo sprawdzanie stanu trzyma je przez chwilę. `remove`: odmowa także,
    gdy `biezaca.json` nie ma czytelnego `id` albo jego `paczka` leży w usuwanym katalogu. Katalog `.usuwane-<ID>-<pid>` po
    przerwanym `remove` (proces już nie żyje) kasuje następne `remove` i `clean`; `clean --na-sucho` go wlicza. `clean`:
    `BASE/budowy` istniejące, ale niedostępne (dowiązanie do odłączonego dysku) wstrzymuje sprzątanie PBF i Overture; katalog
    w `BASE/budowy` o innej nazwie z `budowa.json` (ręczna kopia) też chroni swoje zasoby. Agent: polecenie, którego nie zna
    wersja kodu paczki, wykonuje najnowsza rozpakowana wersja, a gdy żadna go nie zna – jasny komunikat; `uwagi` z `clean`
    trafiają do tekstu dla Stacji; strona agenta oznacza zdanie wyniku `<p id=komunikat>` i Stacja czyta je stamtąd.

## 9. Etap 2 (18.12.2026): tablet, historia budów, sprzątanie, powiadomienia

Zasada bez zmian: nic nie dzieje się samo. Każda z tych czynności to osobny przycisk w Stacji z potwierdzeniem.

### 9.1 Nowe polecenia `mapgen.py`

| Polecenie | Działanie | Kod wyjścia |
| --- | --- | --- |
| `send [--serial S]` | kopiuje PODPISANĄ bieżącą paczkę (`biezaca.json`, podpis sprawdzony `sprawdz_podpisana`) na tablet przez `adb` | 0 = wysłano i suma zgodna; 2 = błąd; 4 = wysyłka już trwa; 6 = brak tabletu / więcej niż jeden bez `--serial` i bez `params.tablet_serial` |
| `remove ID` | usuwa katalog `BASE/budowy/<ID>` | 0; 2 = odmowa |
| `clean` | sprząta `BASE/zasoby` (reguły niżej) | 0; 2 |
| `list` | jak dotąd + pola z 9.3 | 0 |

`send`: `adb` szukany w PATH, `/opt/homebrew/bin`, `~/Library/Android/sdk/platform-tools`, `params.adb`. Cel na tablecie:
`/sdcard/Download/APEX-MAP-POLAND-GRAPH2-RC-<ID>.zip` (najpierw `….zip.part`, po zgodności rozmiaru i SHA-256 liczonych NA
TABLECIE (`adb shell sha256sum`, zapasowo `toybox sha256sum`) zmiana nazwy `mv`). Przed wysyłką kontrola wolnego miejsca na
tablecie (rozmiar paczki + 1 GB). Na tablecie mapgen dotyka wyłącznie własnego pliku `.part` i pliku docelowego tej budowy;
niczego nie instaluje, nie uruchamia aplikacji, nie kasuje innych plików. Plik o tej samej nazwie i zgodnej sumie = „już jest”
(kod 0, bez kopiowania). Postęp i wynik: `BASE/wysylka.json` (zapis atomowy)
`{"stan": "trwa|wyslano|blad", "budowa": ID, "plik": "/sdcard/Download/…", "procent": 0-100, "bytes": N, "komunikat": "…", "czas": "…Z", "tablet": "model/serial skrócony"}`;
blokada `BASE/.wysylka.lock`. Wysyłka nie wymaga blokady budowy (może biec w czasie nowej budowy).

`remove ID`: ID musi pasować do `^\d{8}-\d{6}$` i istnieć w `BASE/budowy`. Odmowa, gdy: to budowa z `biezaca.json`,
budowa właśnie trwa (blokada), albo trwa jej wysyłka. Usuwa tylko ten katalog (ścieżka sprawdzona `realpath` wewnątrz
`BASE/budowy`, dowiązań nie śledzi).

`clean`: usuwa w `BASE/zasoby/osm` pliki PBF (i ich pliki towarzyszące), do których nie odwołuje się żadna istniejąca budowa
ani `biezaca.json`, z wyjątkiem najnowszego; w `BASE/zasoby/overture/` wydania nieużywane przez żadną istniejącą budowę,
z wyjątkiem najnowszego; katalogi i pliki `*.part` oraz `.niezgodny-*` starsze niż 24 h. Nie rusza `prg`, `glyphs`, `dem`, `wiki`.
Odmowa, gdy trwa budowa. Wypisuje JSON `{"usuniete": [{"sciezka", "bytes"}], "zwolniono_bytes": N}`; opcja `--na-sucho`
tylko liczy (to samo wyjście, nic nie kasuje).

### 9.2 `stan.json`: nowe pola

```json
"tablet": {"stan": "brak|trwa|wyslano|blad", "budowa": "…", "plik": "…", "procent": 40, "komunikat": "…", "czas": "…Z"},
"budowy": [{"id": "20261218-093153", "stan": "zrobiona|blad|zatrzymana|trwa", "start": "…Z", "koniec": "…Z", "bytes": 61234567890,
            "biezaca": true, "podpisana": true, "zrodla": {"osm": "2026-12-17", "overture": "2026-12-16.0"},
            "files_sha256": "9ed262b5…", "graph_generation_id": "e7eb9576…"}],
"dysk": {"wolne_bytes": 0, "budowy_bytes": 0, "zasoby_bytes": 0, "do_zwolnienia_bytes": 0}
```
`budowy` najnowsze pierwsze, najwyżej 10. Rozmiary liczone najwyżej raz na 10 min (pamięć podręczna w `BASE/.rozmiary.json`),
żeby zapis stanu co 30 s nie chodził po dysku. `tablet` pochodzi z `wysylka.json` i dotyczy tylko bieżącej paczki.
Status po podpisie: gdy paczka jest `integration_only`, `decyzja` mówi wprost „podpisana, gotowa do wysłania na tablet;
nie jest przeznaczona do publikacji dla kolegów”.

### 9.3 Agent map i Stacja

- Nowe polecenia agenta (`/api/apex/mapy-polecenie`): `tablet_wyslij` (w tle, 202; 409 gdy trwa), `budowa_usun`
  (pole `id` = ID budowy, wymaga `potwierdzam=tak`), `zasoby_sprzataj` (wymaga `potwierdzam=tak`; bez potwierdzenia agent
  zwraca wynik `clean --na-sucho` jako tekst „do zwolnienia X GB”). Stacja dla `budowa_usun` dopuszcza `id` w formacie `^\d{8}-\d{6}$`.
- `status.json` agenta przekazuje dodatkowo `tablet`, `budowy`, `dysk`. Dla regionu z generatorem mapgen agent NIE przekazuje
  pól starego generatora `raport` i `czas_budowy_s` (myliły: opisywały mapę starego generatora).
- Powiadomienia: agent po zakończeniu budowy (zwalidowana / błąd z nazwą etapu / zatrzymana), po podpisie i po wysyłce na tablet
  wysyła jedno krótkie zdanie istniejącym mechanizmem Maca (`~/studio/powiadom_url.txt`, jak `przeglad_rejestru.py`). Brak pliku =
  brak powiadomień, bez błędu. Żadnych adresów ani tokenów w repozytorium i w dzienniku.
- Stacja, ekran Budowa (mapgen): przycisk „Wyślij na tablet” (widoczny, gdy paczka podpisana; potwierdzenie; pasek postępu i wynik
  z `tablet`), sekcja „Budowy” (tabela z `budowy`: data, stan, źródła, rozmiar, bieżąca/podpisana, przycisk „Usuń” tylko dla
  niebieżących, z potwierdzeniem zawierającym ID), wiersz „Dysk” z przyciskiem „Posprzątaj zasoby” (najpierw pokazuje, ile zwolni).
  Etykieta statusu dla podpisanej paczki `integration_only`: „podpisana, tylko na tablet” zamiast „gotowa do publikacji”.
