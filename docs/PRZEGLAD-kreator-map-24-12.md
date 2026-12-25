# Audyt i poprawki kreatora map (24.12.2026)

Zlecenie Adriana 24.12 15:37: „przejrzyj to dokładnie, czy już wyeliminowano takie błędy jak bliska w Bieruniu na Oświęcimskiej podczas gdy jest tam Orlen, uruchom porządny audyt ale również popraw wszystko”.
Kod: nt1100-ha, gałąź `claude/project-thread-mwutea` (zawiera też mapgen etap 2 z `claude/project-thread-w19qac`). NIESCALONE, NIEZBUDOWANE, bez T797. Zastępuje pierwszą wersję raportu z tego samego dnia.

## Wniosek
Błąd „Bliska” NIE był usunięty: poprawka z 18.12 (6bb5375) leżała na niescalonej gałęzi, a na danych z grudnia i tak by nie wystarczyła. Zrobiona od nowa dla całej Polski. Na tablecie zmieni się dopiero po scaleniu, nowej budowie mapy i jej wgraniu.

## Znalezione i poprawione
| # | FAKT | Poprawka |
|---|---|---|
| 1 | Oświęcimska 422, Bieruń: w Overture 16.12 są cztery wpisy (ORLEN 0321, „Stacja Paliw ORLEN”, „Bliska”, ORLEN Paczka) | jedna stacja na placu; wygrywa obecna marka; punkt kontrolny w każdej budowie (`evidence/stacje-kontrola.json`, UWAGA w Stacji) |
| 2 | Cała Polska: 12 408 wpisów stacji, ok. 7030 po scaleniu; m.in. Bliska→ORLEN 135, LOTOS→MOL 100, LOTOS→ORLEN 76 | dawny szyld (Bliska, Lotos, Statoil…) nigdy nie jest nazwą; 42 samotne = „Stacja paliw” |
| 3 | 15 461 miejsc miało wspólny punkt z innym i oba znikały z poi.json (10 686 bankomatów, 961 aptek, 103 szpitale) | przesunięcie o 1e-6 stopnia; kolizji 0 |
| 4 | Przy limicie poi.json ucinana była północ kraju; aplikacja pomija cały plik > 24 MiB | limit z zapasem, najpierw krótsze pola, potem równomiernie w kraju; raport `uciete_wedlug_rodzaju` |
| 5 | tippecanoe 2.49 gubi punkty z własnym `minzoom` także na z15: STOP 138 z 266, światła i stacje 110 z 290, drzewa 93 z 224 856 (próba, okolice Bierunia) | filtr `-j` po `$zoom` + `-r1` (`kafle_punkty.py`); drzewa w osobnym przebiegu i `tile-join` |
| 6 | Warstwa drzew nie była budowana, choć aplikacja ma przełącznik | włączona, budżet 150 MB (`drzewa_las_mb` w params.json) |
| 7 | U8 podwójny STOP: 44 z 279 znaków ma sąsiada bliżej niż 15 m | scalanie STOP/ustąp 15 m, przejazdy 20 m |
| 8 | Numery E są w OSM w `int_ref`, więc nie było ich w kaflach | pole `eref` i zielona tabliczka obok numeru krajowego |

## Sprostowania pierwszej wersji
- Urzędy, poczty, banki i policja (26–30) idą tylko do `a_poi.nta`; limit poi.json ich nie dotyczy.
- Kolory tarcz: nowsza decyzja z 16.12 (A, S i krajowe czerwone, wojewódzkie żółte, E zielone) zgadza się z kodem; pytanie zbędne.

## Sprawdzone
- Testy mapgen 149 OK (w tym 18 stacji i miejsc), testy Stacji i dodatku 108 OK (test_apex 50, apex_paczka 22, stacja 36).
- `poi_engine` na prawdziwych danych Overture 2026-12-16, prawdziwy skrypt kafli i style na próbce: przechodzi, 4 style poprawne.

## Niesprawdzone
- Pełna budowa Polski; łączenie stacji z pełnym OSM (Geofabrik niedostępny z kontenera, wpis OSM był sztuczny).
- HIPOTEZA: gubienie punktów (5) dotyczy też wersji tippecanoe na Macu i obecnej mapy. Poprawka działa niezależnie.
- HIPOTEZA: drzewa wydłużą budowę o 10–15 min. Nic nie sprawdzono na T797.
- Zostaje świadomie 355 par stacji bliżej niż 100 m (różne adresy, stacje po dwóch stronach drogi).
- Ten sam zapis `minzoom` jest w starej ścieżce CT100 `silnik-tras/apex-build.sh`; nie ruszana.
- Aplikacja nie ma znaku marki MOL (ok. 370 stacji), AVIA i kilku mniejszych; to zmiana w aplikacji, nie w mapie.

## Pierwsza budowa po poprawkach (Mac, wynik wklejony przez Adriana 25.12 01:11)
- 3 h 45 min, 12 etapów, kontrole PASS, 0 blokad. Stacje: 12 815, 1 para bliżej niż 20 m, bez dawnych szyldów. SHA-256 ce2e5dac…a07d. Niepodpisana, niewgrana.
- **poi.json: 105 627 z 337 330 miejsc ucięte.** Kategoria 24 = bankomaty (build_map.py:202), wszystkie 24 867. Pozostałe 80 760 to według kolejności cięcia głównie parkingi (HIPOTEZA do potwierdzenia raportem). Limit 24 MiB i 300 000 wierszy jest w aplikacji (MapPackage.kt), więc samo podniesienie limitu w generatorze sprawi, że zainstalowana aplikacja pominie cały plik. Kolejność: najpierw aplikacja, potem generator.
- „0 uciętych” 18.12 nie zgadza się z notatką z 18.12 (plik ucięty limitem 24 MB) – do sprawdzenia w starym raporcie.
- **Rozmiar 5,81 GB zamiast 3,66 GB – NIEWYJAŚNIONE.** Drzewa z lasów to ok. 0,17 GB (pomiar 5,3 B/drzewo przy odstępie 53 m, 510 300 punktów). Reszta ok. 1,9 GB z innego źródła. HIPOTEZA: tippecanoe przedłużył kafle do z16 (`--extend-zooms-if-still-dropping`); wtedy drzewa (tylko z15) znikałyby przy dużym zbliżeniu.
- **SPROSTOWANIE pkt 5:** tippecanoe 2.49 z kontenera przy własnym `minzoom` gubi także budynki i drogi (na z15 zostaje 840 ze 133 090 i 840 z 49 051). Gdyby Mac miał tę samą wadę, mapa byłaby prawie pusta, więc prawdopodobnie jego wersja jej nie ma. Liczby z pkt 5 dotyczą tylko wersji 2.49; na Macu do sprawdzenia.

## Porównanie z Maca 18.12 ↔ 25.12 (Adrian 25.12 04:56, tylko tekst; plik z pełnymi liczbami nie dotarł)
- map.pmtiles 2,59 → 3,16 GB, zoom 0–15 w obu (hipoteza z16 ODRZUCONA). Z pozostałych ok. 1,6 GB przyrostu paczki brak danych.
- Kafle z14 449 → 814 MB; drogi 3,19 → 4,27 mln. Kod budowy z miejscami dokłada `highway=track` (drogi polne i leśne), które styl ukrywa całkiem (decyzja Adriana 16.12). HIPOTEZA: to one są tym przyrostem. POPRAWIONE: nie trafiają do kafli, w grafie tras zostają (`MAPA_APEX_POLNE=1` przywraca).
- Zoom 8: 300 → 69 kafli: profil mapgen miał `MAPA_APEX_TLO_EUROPA=0` od pierwszego skryptu 15.12; decyzji o wyłączeniu nie znaleziono. Dotyczy tylko tła (morze, granice, miasta, główne drogi sąsiadów) przy oddaleniu; szczegółowa mapa w obu to Polska. POPRAWIONE: włączone.
- SPROSTOWANIE: poprzednia mapa MIAŁA drzewa (62,7 mln, budżet 280 MB); nowa ma 34,8 mln (150 MB).
- test_kafle na Macu: `caffeinate -i` na początku polecenia omijało atrapę w teście, ruszał prawdziwy skrypt na atrapach danych. Błąd testu, nie mapy. POPRAWIONE, z testem.
- tippecanoe 2.79 na Macu.
- poi.json: 248 316 → 337 330 miejsc. Ucięte: bankomaty 24 867, parkingi 71 141, pozostałe 9 619 (z kolejności cięcia: noclegi i miejsca piknikowe, HIPOTEZA). OTWARTE.

## Plik porównania z Maca i poprawki (25.12 09:40)
- PRZYCZYNA uciętych miejsc (FAKT, Overture 2026-12-16): prostokąt Polski obejmuje kawał sąsiednich krajów. 83 700 z 265,7 tys. miejsc było z zagranicy (Czechy 57,8 tys.), a dróg tam nie ma. W tym 40 tys. restauracji i 4,2 tys. stacji przed scaleniem. POPRAWIONE: zostaje tylko Polska.
- Błąd tej samej klasy co „Bliska”: 2 821 „szpitali” z Overture to przychodnie i gabinety, 760 „aptek” to drogerie i zielarnie. POPRAWIONE; szpitale i apteki z OSM bez zmian.
- Kolejność cięcia: noclegi ostatnie (aplikacja szuka ich w rdzeniu, SearchFlow.kt), bankomaty i parkingi przed nimi. Bankomaty aplikacja szuka WYŁĄCZNIE w poi.json, więc w mapie z 25.12 rano nie znalazłaby żadnego.
- SZACUNEK po poprawkach: ok. 254 tys. miejsc i ok. 22,5 MB, czyli bez cięcia i bez zmiany w aplikacji. Do potwierdzenia budową (`ucietych` = 0).
- Rozmiar: kafle +0,57 GB, duże pliki +0,04 GB, ok. 1,5 GB w małych plikach. Stara paczka jest w dawnym formacie (legacy), nowa ma graf tras GRAPH2 (`.ntg2`); assemble.py nie dopuszcza obu grafów naraz, więc nic się nie dubluje. HIPOTEZA: to koszt nowego grafu.
- Liczba stacji 12 815 zawierała stacje zagraniczne; po poprawce będzie wyraźnie mniej i to jest prawidłowe.
- Do sprawdzenia później: apteki z OSM i Overture o różnych nazwach w tym samym miejscu mogą się powtarzać.

## Druga budowa, kod b1cc9ae (Stacja, zrzut Adriana 25.12 13:18)
- Budowa 20261225-094839: 12 etapów i 17 kontroli PASS, 0 blokad w grafie, 15 510 608 krawędzi. Czeka na podpis.
- Bieruń, Oświęcimska 422 = ORLEN (kontrola bez uwagi). Stacji 10 037, jedna para bliżej niż 20 m, bez dawnych szyldów.
- poi.json 260 181 miejsc, bez uwagi o cięciu, czyli `ucietych` = 0 (poprzednio ucięte 105 627).
- Kafle 2,9 GB (było 3,16), paczka 5 523 MB (było 5 805 MB).
- Stacji jest więcej, niż wynikałoby z samego Overture (ok. 7 tys.); część wpisów tylko z OSM może być powtórzeniem w większej odległości. Do sprawdzenia na tablecie.
- Niesprawdzone: liczba kafli na zoomie 6 i 8 (tło sąsiednich krajów), wygląd i działanie na T797.

## „Wyślij na tablet” (MP14, 25.12 13:20)
- Przyczyna: Stacja 1.7 miała przycisk, a agent map na Macu (lokalne-ai main ebff709) nie znał polecenia; obsługa leżała w niescalonym d9a0147.
- Naprawa: lokalne-ai 0fb5fe5 (gałąź claude/project-thread-mwutea): scalony etap 2 (wysyłka, usuwanie budów, sprzątanie, powiadomienia), postęp wprost z wysylka.json, zerwana wysyłka to błąd zamiast wiecznego „wysyłam”. Stacja 1.7.1: podczas wysyłki ekran odświeża się co ok. 20 s (było co 2 min).
- Test całej drogi: `lokalne-ai/studio/bin/test_apex_mapy_tablet.py` (Stacja → panel → agent → mapgen send → atrapa adb). Bez prawdziwego tabletu i Maca.

## Jazda 25.12 (Adrian 16:53)
- „wróciłem z jazdy z nową wersją, nie mam uwag do mapy”. Mapa przyjęta bez uwag na T797; poszczególnych poprawek osobno nie potwierdzano zdjęciami.
- Otwarte: MP8 (znak marki MOL i AVIA w aplikacji), możliwe powtórki aptek i części stacji.
