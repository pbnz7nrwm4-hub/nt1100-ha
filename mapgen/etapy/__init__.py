"""Etapy mapgen 2 (KONTRAKT.md, p. 4): klucze stałe, kolejność stała.

Moduły etapów NIE są tu importowane: silnik ładuje je leniwie po kluczu (importlib), żeby brak albo błąd jednego modułu
był błędem tego etapu, a nie całego programu. Nazwy i czasy poniżej są zapasowe (gdy modułu nie da się wczytać);
moduł etapu może je nadpisać stałymi NAZWA i OCZEKIWANE_S."""

ETAPY = [
    # (klucz, nazwa w Stacji, domyślny oczekiwany czas w sekundach)
    ('kontrola_wstepna', 'Kontrola wstępna', 60),
    ('osm', 'Pobranie OSM (Geofabrik)', 600),
    ('overture', 'Pobranie Overture', 1800),
    ('poi_snapshot', 'Snapshot POI', 600),
    ('graf_ir', 'Graf: IR i bramka', 3500),
    ('graf_emisja', 'Graf: emisja i kontrola', 2200),
    ('dem_wikipedia', 'Wysokości i Wikipedia', 1200),
    ('kafle', 'Kafle, granice, style', 4700),
    ('rdzen', 'Rdzeń: adresy, POI, wysokości', 2000),
    ('ciekawe', 'Ciekawe miejsca', 600),
    ('skladanie', 'Składanie paczki', 900),
    ('walidacja', 'Walidacja końcowej paczki', 300),
]

KLUCZE = [k for k, _, _ in ETAPY]
NAZWY = {k: n for k, n, _ in ETAPY}
OCZEKIWANE = {k: s for k, _, s in ETAPY}
