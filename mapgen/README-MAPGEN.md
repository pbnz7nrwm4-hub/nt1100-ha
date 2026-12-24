# mapgen 2: cała mapa na Macu (jeden przebieg)

Wiążący opis: `KONTRAKT.md`. Normalnie uruchamia to agent map ze Stacji („Zbuduj mapę od zera”, „Wznów”, „Zatrzymaj”, „Podpisz paczkę”);
w Terminalu tylko awaryjnie:

- `python3 mapgen.py build --new` – nowa budowa w `~/apex-map-mac/budowy/<RRRRMMDD-GGMMSS>/`, 12 etapów (lista: `etapy/__init__.py`),
  kończy się zwalidowaną paczką czekającą na podpis (kod 0; 2 = błąd etapu, 3 = zatrzymana, 4 = inna budowa trwa).
- `python3 mapgen.py build --resume [ID]` – od pierwszego niezaliczonego etapu. Etap jest pomijany tylko, gdy `etapy/<klucz>.json`
  ma stan „zrobiony” i tę samą sumę wejść (pliki wejściowe + kod etapu + parametry). Nie ma `--rebuild` ani ukrytych znaczników.
- `python3 mapgen.py stop` · `status` (wypisuje `~/apex-map-mac/stan.json`) · `list` · `publish-check [--tryb integracja|publikacja]`
  · `attest konsument ok --note "odczyt T797 PASS"`.
- `python3 mapgen.py sign [--passin-stdin]` – podpis paczki z `biezaca.json` (nic nie podmienia; 5 = złe hasło). Klucz wydawcy
  (jednorazowo): `python3 pakiet.py genkey`.
- `python3 mapgen.py send [--serial S]` – podpisana bieżąca paczka na tablet przez `adb` do `/sdcard/Download/` (`.part`, suma
  SHA-256 liczona na tablecie, potem zmiana nazwy); postęp w `~/apex-map-mac/wysylka.json`. 6 = brak tabletu albo kilka urządzeń
  (numer: `tablet_serial` w `params.json`). Jednorazowo: `brew install android-platform-tools`, na tablecie debugowanie USB.
- `python3 mapgen.py remove ID` (nie bieżąca, nie trwająca, nie wysyłana) · `clean [--na-sucho]` (stare PBF i wydania Overture
  bez odwołań budów, `*.part` starsze niż doba; nie rusza `prg`, `glyphs`, `dem`, `wiki`).

Pliki kodu: `mapgen.py` (polecenia), `silnik.py` (etapy, blokada, `stan.json`, STOP), `pakiet.py` (układ końcowy, walidacja, podpis
w schemacie Apex 1.0.3), `tablet.py` (wysyłka przez adb), `porzadki.py` (historia budów, usuwanie, sprzątanie, rozmiary), `etapy/` (po jednym module na etap), `operator/` (kod operatora, bez zmian). Konfiguracja:
`~/apex-map-mac/mapgen/params.json` (`approval_id`, `integration_only`, `key`, opcjonalnie `overture_release`, `osm_url`,
`drzewa_las_mb` (budżet drzew w kaflach, domyślnie 150, 0 = bez drzew leśnych), `zachowaj_budowy`, `extra_dir` – katalog z `shortcuts-*.apxcch`/`landmarks-*.apxalt` i `SHA256.txt`).

Jednorazowo na Macu: `brew install osmium-tool tippecanoe`; SDK Overture wymaga Pythona ≥ 3.11, więc osobno:
`brew install python@3.12 && /opt/homebrew/bin/python3.12 -m venv ~/apex-map-mac/venv && ~/apex-map-mac/venv/bin/pip install overturemaps`
(mapgen sam znajdzie ten interpreter; inny: `overture_python` w `params.json`). Braki wypisuje etap 1 w Stacji.

Testy (z katalogu repozytorium, bez sieci i danych): `python3 -m unittest discover -s mapgen/testy -v`.

Czego mapgen NIE robi: nie publikuje, nie instaluje niczego na tablecie (`send` kopiuje jeden plik do Download), nie rusza CT100 ani Stacji, nie zapisuje hasła klucza.
