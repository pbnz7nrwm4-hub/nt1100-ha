# mapgen/operator: skąd jest ten kod (17.12.2026)

Kod operatora GRAPH2 skopiowany do repozytorium, żeby budowa na Macu nie zależała od plików z CT100 ani z ~/apex-ir-mac.
Sumy: `SHA256SUMS` (format `shasum -a 256`, ścieżki względne). Etapy mapgen niczego tu nie zapisują (bez bajtkodu).

## Warstwy zmian
- **R4 (zip operatora, 14.12)**: graph/ (zamrożony graph/code + durable: compile_disk, emit_disk, storage), legacy/, legacy-durable/,
  assets/sprite, assemble.py, prepare_styles.py, patch_prep_vector.py (parkingi znaczące), build_inputs.py, BUILD-INPUTS.json (pin
  snapshotu 7.12 – tylko wzór schematu, budowa pisze własny build-inputs.json), prg/ (PRG-PROVENANCE.json, admin-index.json, prepare_prg.py).
- **R4.1 (14.12)**: reguła check-refs = 1 przyjmowana tylko, gdy bramka IR rozlicza pominiętych członków (była w BUILD-CT100.sh;
  teraz w mapgen/etapy/graf_ir.py).
- **R4.2 (14.12)**: emit_disk.py czyta APEX_SQLITE_CACHE_MIB (tylko pamięć SQLite, wynik bez zmian).
- **R4.3 (14.12)**: legacy-durable/poi_engine.py: kolizja identyfikatorów u32 nie przerywa budowy. Ten plik celowo różni się od
  SHA256SUMS zipu R4 (jedyna różnica względem zipu poza zmianą niżej).

## Zmiana mapgen 2 (jedyna w kodzie operatora)
- build_inputs.py: oprócz `/var/tmp|/mnt` (CT100) przyjmuje PBF z katalogu jawnie podanego w `APEX_PBF_ROOT` (mapgen: `BASE/zasoby/osm`),
  te same dozwolone znaki, bez `..`. Tożsamość (sha256, bajty, nagłówek, znacznik czasu, okno czasu, TZIF) bez zmian. Potrzebne, bo
  emit_disk.py wywołuje read_spec, a na Macu PBF nie leży w /var/tmp ani /mnt.

## Dodane w mapgen 2
- `bin-pomocnicze/`: 7 pomocników z silnik-tras (apex-prep-vector, apex-ne-prep, apex-dodatki, ciekawe_kuracja, miejsca, znacznik, dem)
  dokładnie w wersjach przypiętych przez operator (suma blob git, commit 2c21b42; `PINY.json`). 17.12 bieżąca gałąź = te same bloby.
- `patch_prep_vector_snapshot.py`: dawny mapgen/kafle/patch_prep_vector.py (17.12): warstwa poi w kaflach wg poi-snapshot
  (bez wykluczonych, marki stacji z Overture). Nakładany po patch_prep_vector.py przy składaniu bin/.
- `assets/sprite-1.0.5/`: sprite z tarczami numerów dróg, policzony raz z assets/sprite kodem dawnego mapgen/style/STYLE-1.0.5.py
  (Pillow 13); reszta stylu 1.0.5 w etapie kafle (bajt w bajt ten sam wynik co STYLE-1.0.5.py, sprawdzone 17.12).
- `ZASOBY.json`: sumy zasobu PRG `BASE/zasoby/prg/prg-lines.geojsonseq.gz` (57 MB, poza repozytorium).

## Zmiana 31.12 (OF12, zgoda Adriana; testy/test_nawierzchnia.py)
- `graph/code` i `graph/durable/code`: `osm_graph2.py speed()`: limit 40 km/h tylko dla szutru, gruntu i drogi polnej bez tagu. W danych nawierzchnia
  „nieznana” zostaje zapisana jako 3 (jak dotąd), a rdzeń Apex czyta ją jak asfalt. Sumy w PINS.json i SHA256SUMS poprawione.
- `ni_proof.py` (dowody regionalne NI) celowo bez zmian: budowa Polski go nie używa. Przed ewentualnym użyciem trzeba w nim wyrównać `road_features`.

## Celowo pominięte
BUILD-CT100.sh, PREFLIGHT-READONLY.sh (CT100), stage_store.py (pamięć etapów CT100; mapgen ma własne zasoby), evidence/ (29 MB
dowodów regionalnych), prg/prg-lines.geojsonseq.gz (zasób), START-HERE.md i CHECKPOINT.md (opis stanu z 13.12).

## Zmiany 24.12 (audyt mapy, Adrian: „popraw wszystko”; testy/test_poi_stacje.py)
- `legacy-durable/poi_engine.py`: jeden plac = jedna stacja (`fuel_sites`, powód wykluczenia `fuel_same_site`), marka z głosowania źródeł, wycofane
  szyldy (Bliska, LOTOS, Statoil…) przegrywają z obecnymi; zastępuje regułę „Bliska ≤ 80 m” z 18.12. Dwa miejsca w jednym punkcie dostają
  sąsiednie współrzędne E6 (dawniej oba wypadały z poi.json).
- `legacy-durable/build_map.py`: tylko `write_poi_extras` i `POI_PRIORYTET` (limit poi.json: najpierw krótsze pola, potem równomiernie po kraju).
- `patch_prep_vector_znaki.py`: podwójny STOP i przejazd = jeden znak; `eref` = numer trasy europejskiej.
- `legacy/apex-build-prg.sh` + `legacy/kafle_punkty.py`: punkty (miejscowości, stacje, światła, znaki) nie są rozrzedzane, drzewa w osobnym
  przebiegu z15 i `tile-join`. Przyczyna: tippecanoe rozrzedza punkty z własnym minzoom także na największym zoomie.

## Zmiana 31.12 wieczorem (OF13, zlecenie Adriana „to zrób of 13”; testy/test_nawierzchnia.py, klasa Dostep)
- `osm_graph2.py`: `maxwidth:lanes` zamykał całą drogę w obu kierunkach mimo wyniku PASS (45 dróg, w tym A4 w Gliwicach i Wrocławiu); ograniczenia ocenia się raz, na prawdziwym kierunku.
- `physical_policy.py`: ograniczenie na pas albo w godzinach nie zamyka drogi, gdy każda jego wartość przepuszcza ten pojazd; `maxheight=below_default` bez znaku na drodze publicznej przepuszcza.
- `lane_policy.py`: buspas nie zamyka ulicy, gdy jest choć jeden pas otwarty dla pojazdu.
- `access_policy.py`: `oneway=alternating` (ruch wahadłowy) = oba kierunki.
- `source_resolution.py`: zakaz skrętu bez „from” albo „to” w miejscu, gdzie droga tylko biegnie dalej (dwa odcinki, bez skrzyżowania), jest pomijany z ostrzeżeniem; dotąd zamykał DK86 Murckowską (relacja 9637955).
Bez zmian: bramy i szlabany bez opisu dostępu, zakazy wjazdu, `oneway=reversible`, `CONDITIONAL_CONFLICT`.

## Zmiana 1.01.2027 (przegląd ustawień, Adrian „rób”; testy/test_nawierzchnia.py)
- `osm_graph2.py speed()`: kostka (`paving_stones`, `sett`, `cobblestone`) bez znaku ograniczenia najwyżej 30 km/h, jak w silniku tras; dotąd jak asfalt (ok. 17 000 km).
- `osm_graph2.py`: węzły `toll_booth`, `entrance`, `cattle_grid` nie dostają flagi przeszkody 128 (rdzeń liczył przy nich odcinek 20 razy drożej; ok. 45 km).

