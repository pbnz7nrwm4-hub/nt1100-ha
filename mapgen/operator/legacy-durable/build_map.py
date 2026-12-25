#!/usr/bin/env python3
"""Buduje mapę dla ekranu NT1100 z wycinka OpenStreetMap (plik .osm.pbf).

Wynik: katalog z plikami kwadratów 0,1° × 0,1° (c_<lat10>_<lon10>.ntt) i
manifest.json. Każdy kwadrat ma drogi (klasa, limit prędkości, nazwa,
skrzyżowania) oraz punkty (fotoradary, odcinkowe pomiary, stacje, POI).
Ten sam format czyta dodatek Home Assistant (nav.py) i ekran.

użycie: build_map.py WEJSCIE.osm.pbf KATALOG_WYJSCIOWY [--bbox S,W,N,E]
        build_map.py --wersja       (wersja zawartości mapy, dla aktualizuj.sh)

Potrzebny jest program `osmium` (pakiet osmium-tool) i `sort` z coreutils.
Pamięć: ok. 1–2 GB dla Polski; czas: kilka–kilkanaście minut.

Format kwadratu (little-endian):
  "NTT1" u8 wersja=1 u8 0 i16 lat10 i16 lon10 u32 n_dróg u32 n_punktów
  u32 n_napisów u32 bajty_napisów
  napisy: u32 offset[n_napisów], potem bajty UTF-8 zakończone 0
  drogi: u32 id_osm u8 klasa u8 flagi u8 limit_kmh u8 limit_tył(0=ten sam)
         u16 nazwa(0xFFFF brak) u16 ref u16 n_pkt u16 n_skrzyż
         i32 lat1e6 i32 lon1e6 (pierwszy), potem varint zygzak (dlat, dlon)
         skrzyżowania: u16 indeks_pkt u32 id_węzła
  punkty: u32 id_osm i32 lat1e6 i32 lon1e6 u8 rodzaj u8 limit u16 nazwa u16 para
  (rodzaj: 1 fotoradar, 2/3 początek/koniec odcinkowego, 4 sygnalizacja świetlna – mapa 8, 10–19 miejsca,
  19 parking – mapa 8)
  (od 2026-11, gdy bajt 5 nagłówka ma bit 0 = 1) za punktami część „tło”:
  u32 n_wód u32 n_rzek u32 n_miejscowości
  wody (wielokąty przycięte do kwadratu z marginesem, uproszczone):
         u8 rodzaj (1 = woda, 2 = wyspa w wodzie, rysowana kolorem tła po wodach)
         u16 nazwa u16 n_pkt i32 lat1e6 i32 lon1e6, potem varint zygzak (dlat, dlon)
  rzeki: u8 rodzaj (1 = rzeka, 2 = kanał) u16 nazwa u16 n_pkt, punkty jak wyżej
  miejscowości: i32 lat1e6 i32 lon1e6 u8 rodzaj (1 miasto, 2 miasteczko, 3 wieś)
         u8 ranga (0–255, większa = ważniejsza, z liczby mieszkańców) u16 nazwa
  (od wersji mapy 2, gdy bajt 5 ma też bit 1 = 1) za tłem część „teren” do mapy w stylu B:
  u32 n_terenów, potem: u8 rodzaj u16 n_pkt i32 lat1e6 i32 lon1e6, varint zygzak (dlat, dlon)
         rodzaj: 1 las, 2 łąka/park/trawa, 4 osiedle, 5 przemysł/handel, 7 mokradło, 8 cmentarz, 9 boisko/sport;
         rodzaj | 0x80 = polana (dziura w lesie, rysowana kolorem tła po lasach). Pola uprawne = tło.
         Część „tło” jest wtedy zawsze zapisana (choćby z zerami).
Starsze czytniki kończą na punktach (albo na tle) i ignorują resztę pliku.

Od wersji mapy 3 obok kwadratów są pliki grafu tras g_<lat10>_<lon10>.ntg (nawigacja offline na
ekranie, te same kwadraty 0,1°). Węzeł = skrzyżowanie (albo koniec drogi) leżące w tym kwadracie,
krawędź = kawałek drogi między dwoma kolejnymi skrzyżowaniami, w kierunku, w którym wolno jechać.
  "NTG1" u8 wersja=1 u8 0 i16 lat10 i16 lon10 u32 n_węzłów u32 n_kraw_głównych u32 n_kraw_bocznych
  u32 n_zakazów
  węzły (16 B): i32 lat1e6 i32 lon1e6 u32 pierwsza_główna u32 pierwsza_boczna
         (krawędzie węzła i: od pierwsza[i] do pierwsza[i+1]-1, dla ostatniego do n_kraw)
  krawędzie główne (drogi klasy 1–6 i łączniki 11–15), potem boczne (7–10); każda 22 B:
         i8 dlat i8 dlon (kwadrat węzła końcowego minus ten kwadrat) u32 węzeł_końcowy (numer w tamtym
         kwadracie) u16 długość_m u8 prędkość_kmh u8 klasa u8 flagi (1 płatna, 2 tunel, 4 rondo,
         8 pod prąd geometrii drogi, 16 most, 128 szlaban/brama/słupek na krawędzi [tylko z MAPA_APEX_SZLABANY=1]) u8 nawierzchnia (0 utwardzona/nieznana, 1 szuter,
         2 grunt) u8 priorytet_% (stały, z motocykl.json) u8 krętość×250 (odległość w linii prostej
         / długość, jak curvature w GraphHopperze) u32 id_drogi (jak w .ntt) u16 pkt_od u16 pkt_do
         (indeksy punktów tej drogi w .ntt kwadratu węzła początkowego; pkt_od > pkt_do = pod prąd)
  zakazy skrętu (13 B): u32 węzeł (w tym kwadracie) u32 droga_z u32 droga_do u8 rodzaj
         (1 = zakaz wjazdu z drogi_z w drogę_do, 2 = z drogi_z wolno tylko w drogę_do)

Od wersji mapy 4 są też adresy (wybór celu offline): a_<lat10>_<lon10>.nta – miejscowości, których
środek leży w tym kwadracie, z ulicami i numerami; a_index.nta – spis wszystkich miejscowości.
Napis = u8 długość + UTF-8. Miejscowość = addr:city albo addr:place; te same nazwy dalej niż ok. 20 km
od siebie to osobne miejscowości. Nazwa „złożona” = małe litery bez polskich znaków (szukanie bez ogonków).
  a_*.nta: "NTA1" u8 wersja=1 u8 0 i16 lat10 i16 lon10 u32 n_miejscowości, potem miejscowości:
         napis nazwa, napis kod_pocztowy, i32 lat1e6 i32 lon1e6 (środek), u32 n_ulic, ulice (po nazwie
         złożonej): napis nazwa ("" = numery bez ulicy, addr:place), u32 n_numerów, numery (rosnąco):
         napis numer, i32 lat1e6, i32 lon1e6
  a_index.nta: "NTAI" u8 wersja=1 u8 0 u32 n, wpisy (po nazwie złożonej, większe wcześniej):
         napis nazwa_złożona, napis nazwa, napis kod_pocztowy, i32 lat1e6 i32 lon1e6, u32 n_adresów,
         i16 lat10 i16 lon10 (plik a_*), u32 przesunięcie miejscowości w tym pliku
         po wpisach (od 10.11.2026, ekran 2.10.0) dopisek "WOJ1" + n × u8 województwo (kod TERYT 2..32, 0 = nieznane)
         w kolejności wpisów; wersja zostaje 1 – starsze ekrany i dodatek czytają n wpisów i resztę pomijają
  W manifeście: "addr": {"format":1, "bytes":N, "cells":[[nazwa, bajty, crc32], ...]} (z a_index.nta).

Od wersji mapy 5 jest też spis nazwanych miejsc całej mapy (szukanie offline po nazwie: stacje, jedzenie,
hotele, widoki, przełęcze, serwisy, ładowarki – rodzaje jak punkty .ntt, także budynki i obszary):
  a_poi.nta: "NTAP" u8 wersja=1 u8 0 u32 n, wpisy (po nazwie złożonej): napis nazwa_złożona (nazwa, marka
         i miejscowość, do szukania słowami), napis nazwa, napis miejscowość (addr:city albo najbliższa ze
         spisu adresów do 10 km), u8 rodzaj, i32 lat1e6, i32 lon1e6. W manifeście w "addr" (cells).

Od wersji mapy 6 (wszystko obok, starsze pliki bez zmian – obecny ekran i dodatek czytają je jak dotąd):
- warstwy szczegółów l<poziom>_<lat10>_<lon10>.ntt (poziomy 1–4, patrz LODS): ten sam format NTT1 co kwadrat,
  ale kwadrat ma bok LODS[i]["size"] × 0,1° (klucz = róg południowo-zachodni w 0,1°), drogi tylko ważniejszych
  klas, połączone w dłuższe linie (poziomy 2–4) i uproszczone, bez skrzyżowań (id drogi 0) i bez punktów; teren,
  woda, rzeki i miejscowości tylko większe. Priorytety napisów są w danych: nazwę ulicy ma tylko droga dość długa
  na danym poziomie (poziom 1), na poziomach 2–4 tylko numery dróg (ref) i miejscowości od progu rangi.
  Ekran wybiera poziom z oddalenia: c_ do ok. 2 m/piksel, potem l1 (do 5), l2 (15), l3 (50), l4 (200).
- znaki n_<lat10>_<lon10>.ntn (pasy ruchu, kierunki z drogowskazów, numery zjazdów):
  "NTN1" u8 wersja=1 u8 0 i16 lat10 i16 lon10 u32 n_napisów u32 bajty_napisów, napisy jak w .ntt,
  u32 n_znaków, znaki (11 B): u32 id_drogi (jak w .ntt) u8 kierunek (0 = na końcu drogi w kierunku jej
  punktów, 1 = na początku, jadąc pod prąd geometrii) u16 pasy (turn:lanes, np. "left|through|right")
  u16 kierunki (destination, np. "Kraków;Tarnów") u16 numery (destination:ref, np. "A4;S7");
  u32 n_zjazdów, zjazdy (14 B): i32 lat1e6 i32 lon1e6 u16 numer (ref węzła motorway_junction) u16 nazwa u16 0.
  Znak leży w kwadracie punktu, przy którym obowiązuje (koniec albo początek drogi).
- w grafie .ntg flaga krawędzi 32 = droga „tylko dojazd” (access/motor_vehicle=destination).
- wysokości h_<lat10>_<lon10>.nth (profil trasy i cieniowanie gór, z kafelków DEM kontenera www/dem):
  "NTH1" u8 wersja=1 u8 0 i16 lat10 i16 lon10 u16 nx u16 ny i16 min_m i16 max_m, potem nx × ny i16 wysokość
  w metrach (-32768 = brak), wiersze od północy, kolumny od zachodu, środek próbki j,i:
  lat = (lat10 + 1) / 10 − (j + 0,5) × 0,1 / ny, lon = lon10 / 10 + (i + 0,5) × 0,1 / nx.
W manifeście części "lod1".."lod4" ({"format":1,"level","size_deg","max_mpp","bytes","cells"}), "znaki" i "wys"
(lista plików zawsze pod "cells", jak "graph").

manifest.json: {"format":1,"wersja":6,"built":"RRRR-MM-DD","bytes":N,"files":[[nazwa, bajty, crc32], ...],
"graph": {"format":1, "bytes":N, "cells":[[nazwa, bajty, crc32], ...]}, "addr": {...}}
(lista grafu nazywa się „cells”, nie „files”, bo proste czytniki JSON na ekranie szukają pierwszego „files”).
crc32 jak w zlib (binascii.crc32), dziesiętnie.
"""
import array
import binascii
import collections
import json
import math
import os
import struct
import subprocess
import sys
import time
import zlib

FORMAT = 1
# Wersja zawartości mapy: aktualizuj.sh przebudowuje kwadraty, gdy kontener ma starszą
# (także gdy dane OSM się nie zmieniły). 1 = drogi, punkty, tło; 2 = + teren (styl B);
# 3 = + graf tras (g_*.ntg) do nawigacji offline na ekranie; 4 = + adresy (a_*.nta);
# 5 = + spis nazwanych miejsc (a_poi.nta); 6 = + warstwy szczegółów, znaki (pasy, kierunki, zjazdy),
# droga „tylko dojazd” w grafie, wysokości; 7 = + sieci przeskoków dla ekranu 2.8.0 (siec.py: pliki
# <profil>_<lat10>_<lon10>.nto, długie trasy offline bez wczytywania całego grafu).
MAP_VERSION = 8   # 8: sygnalizacja świetlna w punktach kwadratów (P_SIGNALS); 7: sieci przeskoków
CELL = 10  # kwadraty 0,1 stopnia

CLASSES = {
    "motorway": 1, "trunk": 2, "primary": 3, "secondary": 4, "tertiary": 5,
    "unclassified": 6, "residential": 7, "service": 8, "track": 9, "living_street": 10,
    "motorway_link": 11, "trunk_link": 12, "primary_link": 13, "secondary_link": 14, "tertiary_link": 15,
}
ROAD_FILTER = ",".join(CLASSES)
# Drogi serwisowe tylko jako dojazdy do stacji itp.; drogi gruntowe zostają
# (ekran je pokazuje i omija przy liczeniu trasy).
SKIP_SERVICE = {"parking_aisle", "driveway", "emergency_access"}

H_EXTRA = 1  # bajt 5 nagłówka: plik ma część „tło” (woda, rzeki, miejscowości)
H_TERRAIN = 2  # bajt 5 nagłówka: za tłem jest część „teren” (lasy, łąki, osiedla...)
W_WATER, W_ISLAND = 1, 2
R_RIVER, R_CANAL = 1, 2
PL_CITY, PL_TOWN, PL_VILLAGE = 1, 2, 3
PLACES = {"city": PL_CITY, "town": PL_TOWN, "village": PL_VILLAGE}
WATER_FILTER = ["a/natural=water", "a/landuse=reservoir", "w/waterway=river,canal", "n/place=city,town,village"]
WATER_MIN_M2 = 20000      # mniejsze stawy pomijamy
WATER_TOL = 0.00008       # uproszczenie konturu, ok. 6–9 m
CLIP_MARGIN = 0.002       # zapas przycięcia wokół kwadratu (ok. 200 m)

# Teren do mapy w stylu B (lasy z drzewkami, łąki, osiedla). Pola uprawne nie: to kolor tła.
T_FOREST, T_GRASS, T_HOMES, T_INDUSTRY, T_WETLAND, T_CEMETERY, T_SPORT = 1, 2, 4, 5, 7, 8, 9
T_HOLE = 0x80
TERRAIN_TAGS = (
    ("landuse", {"forest": T_FOREST, "meadow": T_GRASS, "grass": T_GRASS, "village_green": T_GRASS,
                 "recreation_ground": T_GRASS, "allotments": T_GRASS, "residential": T_HOMES,
                 "industrial": T_INDUSTRY, "commercial": T_INDUSTRY, "retail": T_INDUSTRY, "railway": T_INDUSTRY,
                 "garages": T_INDUSTRY, "cemetery": T_CEMETERY}),
    ("natural", {"wood": T_FOREST, "grassland": T_GRASS, "heath": T_GRASS, "scrub": T_GRASS,
                 "wetland": T_WETLAND}),
    ("leisure", {"park": T_GRASS, "pitch": T_SPORT, "sports_centre": T_SPORT, "golf_course": T_GRASS}),
)
TERRAIN_FILTER = ["a/%s=%s" % (k, ",".join(sorted(v))) for k, v in TERRAIN_TAGS]
TERRAIN_MIN_M2 = {T_FOREST: 15000, T_GRASS: 15000, T_HOMES: 15000, T_INDUSTRY: 15000, T_WETLAND: 15000,
                  T_CEMETERY: 5000, T_SPORT: 5000}
SPILL_PARTS = 200000      # co tyle kawałków terenu zapis na dysk (ok. 50–100 MB pamięci)
HOLE_MIN_M2 = 15000       # polany mniejsze niż 1,5 ha pomijamy
TERRAIN_TOL = 0.0001      # uproszczenie konturu, ok. 7–11 m

F_ONEWAY, F_UNPAVED, F_TOLL, F_ROUNDABOUT, F_FERRY, F_TUNNEL, F_BRIDGE, F_LIT = 1, 2, 4, 8, 16, 32, 64, 128

UNPAVED = {"unpaved", "gravel", "dirt", "ground", "grass", "sand", "mud", "fine_gravel", "compacted",
           "earth", "cobblestone", "sett", "pebblestone", "woodchips", "rock", "unhewn_cobblestone"}

# Graf tras dla ekranu (nawigacja offline). Prędkości jak domyślne „car_average_speed”
# GraphHoppera; z limitem: 0,9 × limit. Reguły wyboru drogi (warianty, omijanie) stosuje ekran
# tak samo jak dodatek w gh_custom_model (nav.py) – zob. nt1100_jazdy/graf.py.
GRAPH_FORMAT = 1
MAIN_CLASSES = {1, 2, 3, 4, 5, 6, 11, 12, 13, 14, 15}
CLASS_KMH = {1: 100, 2: 70, 3: 65, 4: 60, 5: 50, 6: 30, 7: 30, 8: 20, 9: 15, 10: 5,
             11: 70, 12: 65, 13: 60, 14: 50, 15: 40}
G_TOLL, G_TUNNEL, G_ROUNDABOUT, G_REVERSE, G_BRIDGE, G_DESTINATION = 1, 2, 4, 8, 16, 32
G_BARRIER = 128  # 29.11, tylko z MAPA_APEX_SZLABANY=1: na krawędzi jest brama, szlaban albo słupek (węzeł barrier=gate|lift_gate|bollard)
S_PAVED, S_GRAVEL, S_DIRT = 0, 1, 2
SURF_GRAVEL = {"gravel", "fine_gravel", "compacted"}
SURF_DIRT = {"unpaved", "dirt", "ground", "grass", "sand", "mud", "earth", "woodchips", "rock"}
R_NO, R_ONLY = 1, 2
EDGE_TMP = struct.Struct("<qqiiiiHBBBBBBqHH")   # krawędź w pliku roboczym (pełne id węzłów)
EDGE_REC = struct.Struct("<bbIHBBBBBBIHH")     # krawędź w pliku .ntg (22 B)
NODE_REC = struct.Struct("<iiII")
RESTR_REC = struct.Struct("<IIIB")
GRAPH_HEAD = struct.Struct("<4sBBhhIIII")

ADDR_FORMAT = 1
ADDR_GRID = 0.2   # miejscowości o tej samej nazwie w stykających się oczkach 0,2° to jedna miejscowość
PL_FOLD = str.maketrans("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ", "acelnoszzACELNOSZZ")

# Rodzaje punktów.
P_CAMERA, P_SECTION_START, P_SECTION_END = 1, 2, 3
P_SIGNALS = 4   # mapa 8 (Adrian 9.11 16:52, światła z OSM): highway=traffic_signals i przejścia crossing=traffic_signals
P_FUEL, P_RESTAURANT, P_CAFE, P_VIEWPOINT, P_PASS, P_HOTEL, P_CHARGING, P_MOTO_SHOP, P_PICNIC = 10, 11, 12, 13, 14, 15, 16, 17, 18
P_PARKING = 19   # mapa 8 (Adrian 9.11 20:26: parkingi przy celu, jak w Amap)
# Rodzaje dla paczki Apex (29.11, tylko pod MAPA_APEX_POI i profilem): postój, usługi, kemping
P_TOILET, P_WATER, P_PHARMACY, P_HOSPITAL, P_ATM, P_CAMP = 20, 21, 22, 23, 24, 25
POI_TAGS = (
    (("amenity", "fuel"), P_FUEL), (("amenity", "restaurant"), P_RESTAURANT), (("amenity", "cafe"), P_CAFE),
    (("amenity", "fast_food"), P_RESTAURANT), (("tourism", "viewpoint"), P_VIEWPOINT),
    (("mountain_pass", "yes"), P_PASS), (("natural", "saddle"), P_PASS),
    (("tourism", "hotel"), P_HOTEL), (("tourism", "guest_house"), P_HOTEL), (("tourism", "motel"), P_HOTEL),
    (("amenity", "charging_station"), P_CHARGING), (("shop", "motorcycle"), P_MOTO_SHOP),
    (("shop", "motorcycle_repair"), P_MOTO_SHOP), (("tourism", "picnic_site"), P_PICNIC),
    (("amenity", "parking"), P_PARKING),
)
_APEX = bool(os.environ.get("MAPA_APEX_POI"))   # dodatki tylko dla paczki Apex; mapa na ekran (kontener 100) zostaje bez zmian
if _APEX:   # 29.11: lody, bary i puby jako podtypy jedzenia w poi.json (restauracje, fast food, kawiarnie już są)
    if os.environ.get("MAPA_APEX_BARY", "1") != "0":   # profil: poi_bary (domyślnie włączone, jak dotąd)
        POI_TAGS += ((("amenity", "ice_cream"), P_RESTAURANT), (("amenity", "bar"), P_RESTAURANT), (("amenity", "pub"), P_RESTAURANT))
    _DOD = {g for g in os.environ.get("MAPA_APEX_POI_DODATKOWE", "").split(",") if g}   # profil: poi_postoj, poi_uslugi, poi_kemping
    if "postoj" in _DOD:
        POI_TAGS += ((("amenity", "toilets"), P_TOILET), (("amenity", "drinking_water"), P_WATER))
    if "uslugi" in _DOD:
        POI_TAGS += ((("amenity", "pharmacy"), P_PHARMACY), (("amenity", "hospital"), P_HOSPITAL), (("amenity", "atm"), P_ATM))
    if "kemping" in _DOD:
        POI_TAGS += ((("tourism", "camp_site"), P_CAMP),)
# Urzędy tylko do szukania po nazwie w Apex (30.11, zgłoszenie „Starostwo Powiatowe w Będzinie”: nie było go w spisie miejsc).
# Trafiają wyłącznie do a_poi.nta: nie do kafli mapy i nie do poi.json, więc mapa nie dostaje nowych ikon ani wagi.
P_OFFICE, P_POST, P_BANK, P_POLICE, P_COURT = 26, 27, 28, 29, 30
POI_SZUKANIE = ()
if _APEX and "urzedy" not in {g for g in os.environ.get("MAPA_POI_BEZ", "").split(",") if g}:
    POI_SZUKANIE = ((("amenity", "townhall"), P_OFFICE), (("office", "government"), P_OFFICE), (("amenity", "post_office"), P_POST),
                    (("amenity", "bank"), P_BANK), (("amenity", "police"), P_POLICE), (("amenity", "courthouse"), P_COURT))
# Paczki (strona serwera map → pakiety.json → MAPA_POI_BEZ): grupy punktów pominięte w tej budowie.
# Puste = komplet jak dotąd. Mniej punktów nie zmienia formatu mapy, ekran czyta ją tak samo.
POI_GRUPA = {P_RESTAURANT: "jedzenie", P_CAFE: "jedzenie", P_HOTEL: "noclegi", P_VIEWPOINT: "widoki", P_PASS: "widoki",
             P_PICNIC: "widoki", P_CHARGING: "ladowarki", P_MOTO_SHOP: "moto", P_PARKING: "parkingi",
             P_TOILET: "postoj", P_WATER: "postoj", P_PHARMACY: "uslugi", P_HOSPITAL: "uslugi", P_ATM: "uslugi", P_CAMP: "kemping"}
_BEZ = {g for g in os.environ.get("MAPA_POI_BEZ", "").split(",") if g}
POI_TAGS = tuple((kv, kind) for kv, kind in POI_TAGS if POI_GRUPA.get(kind) not in _BEZ)
# MAPA_APEX_SZLABANY=1 (profil: szlabany, tylko graf tras): węzły bram, szlabanów i słupków oznaczają krawędzie grafu (flaga 128)
SZLABANY = os.environ.get("MAPA_APEX_SZLABANY") == "1"
BARIERY = ("gate", "lift_gate", "bollard")
NODE_FILTER = ["n/highway=speed_camera,motorway_junction,traffic_signals", "n/crossing=traffic_signals"] + ["n/%s=%s" % kv for kv, _ in POI_TAGS] + \
              (["n/barrier=" + ",".join(BARIERY)] if SZLABANY else [])
POI_FILTER = ["nwr/%s=%s" % kv for kv, _ in POI_TAGS]
POI_TOWN_M = 10000  # bez addr:city: najbliższa miejscowość ze spisu adresów, jeśli nie dalej

IMPLICIT = {"PL:urban": 50, "PL:rural": 90, "PL:motorway": 140, "PL:expressway": 120, "PL:living_street": 20,
            "PL:trunk": 100, "urban": 50, "rural": 90, "walk": 7, "none": 0,
            "CZ:urban": 50, "CZ:rural": 90, "CZ:motorway": 130, "SK:urban": 50, "SK:rural": 90, "SK:motorway": 130,
            "DE:urban": 50, "DE:rural": 100, "LT:urban": 50, "LT:rural": 90, "UA:urban": 50, "UA:rural": 90,
            "BY:urban": 60, "BY:rural": 90}


# Warstwy szczegółów (mapa 6). Liczby: rozmiar kwadratu × 0,1°, do jakiego oddalenia (m/piksel) ekran używa
# warstwy, klasy dróg, uproszczenie (stopnie, ok. 1 piksel przy tym oddaleniu), napisy ulic od długości drogi (m),
# numery dróg dla klas, teren {rodzaj: min m²} i jego uproszczenie, woda min m², rzeki, miejscowości (rodzaje, min
# ranga: 40 × log10(mieszkańców), 100 ≈ 300 osób, 160 = 10 tys.).
_ALL_ROADS = set(CLASSES.values())
_MAIN = {1, 2, 3, 4, 5, 6, 11, 12, 13, 14, 15}
LODS = (
    {"level": 1, "size": 1, "mpp": 5, "classes": _ALL_ROADS - {8, 9}, "tol": 0.00003, "merge": False, "names": 100,
     "refs": _MAIN, "terrain": {T_FOREST: 50000, T_GRASS: 50000, T_HOMES: 50000, T_INDUSTRY: 50000, T_WETLAND: 50000,
                               T_CEMETERY: 20000, T_SPORT: 20000},
     "ttol": 0.00005, "water": 20000, "rivers": {R_RIVER, R_CANAL}, "places": {PL_CITY, PL_TOWN, PL_VILLAGE}, "rank": 0},
    {"level": 2, "size": 2, "mpp": 15, "classes": _MAIN, "tol": 0.0001, "merge": True, "names": None,
     "refs": {1, 2, 3, 4, 11, 12, 13}, "terrain": {T_FOREST: 200000, T_HOMES: 200000, T_INDUSTRY: 500000,
                                                     T_WETLAND: 500000, T_GRASS: 500000},
     "ttol": 0.00015, "water": 50000, "rivers": {R_RIVER}, "places": {PL_CITY, PL_TOWN, PL_VILLAGE}, "rank": 100},
    {"level": 3, "size": 5, "mpp": 50, "classes": {1, 2, 3, 4, 11, 12, 13}, "tol": 0.0003, "merge": True,
     "names": None, "refs": {1, 2, 3}, "terrain": {T_FOREST: 1000000, T_HOMES: 1000000},
     "ttol": 0.0005, "water": 500000, "rivers": {R_RIVER}, "places": {PL_CITY, PL_TOWN}, "rank": 0},
    {"level": 4, "size": 10, "mpp": 200, "classes": {1, 2, 3, 11, 12}, "tol": 0.001, "merge": True, "names": None,
     "refs": {1, 2}, "terrain": {T_FOREST: 10000000, T_HOMES: 5000000},
     "ttol": 0.002, "water": 5000000, "rivers": {R_RIVER}, "places": {PL_CITY, PL_TOWN}, "rank": 160},
)
LOD_MAX_PTS = 60000       # dłuższe połączone linie dzielone (u16 n_pkt w formacie)
HEIGHT_N = 100            # próbek na bok kwadratu 0,1° (ok. 110 × 70 m)
HEIGHT_ZOOM = 10          # kafelki DEM: piksel ok. 100 m na szerokości Polski
SIGN_REC = struct.Struct("<IBHHH")
# NTN2 (MAPA_ZNAKI_V2=1, 29.11): rekord 16 B = rekord NTN1 + u8 liczba pasów (lanes) + u16 destination:lanes + u16 ref drogi (own ref, np. "44")
SIGN_REC2 = struct.Struct("<IBHHHBHH")
ZNAKI_V2 = os.environ.get("MAPA_ZNAKI_V2") == "1"
EXIT_REC = struct.Struct("<iiHHH")


def parse_maxspeed(v):
    if not v:
        return 0
    v = v.strip()
    if v in IMPLICIT:
        return IMPLICIT[v]
    try:
        mph = v.endswith("mph")
        n = float(v.replace("mph", "").replace("km/h", "").strip())
        if mph:
            n *= 1.609
        return max(0, min(255, int(round(n))))
    except ValueError:
        return 0


def zigzag(n):
    return (n << 1) ^ (n >> 63)


def varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def cell_of(lat, lon):
    return math.floor(lat * CELL), math.floor(lon * CELL)



# LAB Graph2 nonrouting build: private disk working set; no NTG1 output.
_DISK=None
def work_map(default=None):
    return _DISK.map(default) if _DISK is not None else (collections.defaultdict(default) if default else {})
def work_appendmap():
    return _DISK.appendmap() if _DISK is not None else collections.defaultdict(list)

class Cell:
    def __init__(self, key, prefix="t"):
        self.key = key
        self.prefix = prefix
        self.strings = {}
        self.string_bytes = bytearray()
        self.offsets = []
        self.ways = bytearray()
        self.nways = 0
        self.points = bytearray()
        self.npoints = 0
        self.waters = bytearray()
        self.nwaters = 0
        self.rivers = bytearray()
        self.nrivers = 0
        self.places = bytearray()
        self.nplaces = 0
        self.terrain = bytearray()
        self.nterrain = 0

    def string(self, s):
        if not s:
            return 0xFFFF
        s = s[:60]
        i = self.strings.get(s)
        if i is None:
            if len(self.offsets) >= 0xFFFE:
                return 0xFFFF
            i = len(self.offsets)
            self.strings[s] = i
            self.offsets.append(len(self.string_bytes))
            self.string_bytes += s.encode("utf-8") + b"\0"
        return i

    def add_way(self, wid, cls, flags, limit, limit_back, name, ref, pts, junctions):
        rec = bytearray(struct.pack("<IBBBBHHHH", wid, cls, flags, limit, limit_back, self.string(name),
                                    self.string(ref), len(pts), len(junctions)))
        plat, plon = int(round(pts[0][0] * 1e6)), int(round(pts[0][1] * 1e6))
        rec += struct.pack("<ii", plat, plon)
        for lat, lon in pts[1:]:
            ilat, ilon = int(round(lat * 1e6)), int(round(lon * 1e6))
            rec += varint(zigzag(ilat - plat)) + varint(zigzag(ilon - plon))
            plat, plon = ilat, ilon
        for idx, nid in junctions:
            rec += struct.pack("<HI", idx, nid & 0xFFFFFFFF)
        self.ways += rec
        self.nways += 1

    @staticmethod
    def _coords(pts):
        plat, plon = int(round(pts[0][0] * 1e6)), int(round(pts[0][1] * 1e6))
        rec = bytearray(struct.pack("<ii", plat, plon))
        for lat, lon in pts[1:]:
            ilat, ilon = int(round(lat * 1e6)), int(round(lon * 1e6))
            rec += varint(zigzag(ilat - plat)) + varint(zigzag(ilon - plon))
            plat, plon = ilat, ilon
        return rec

    def add_water(self, kind, name, ring):
        if len(ring) < 3 or len(ring) > 0xFFFF:
            return
        self.waters += struct.pack("<BHH", kind, self.string(name), len(ring)) + self._coords(ring)
        self.nwaters += 1

    def add_river(self, kind, name, pts):
        if len(pts) < 2 or len(pts) > 0xFFFF:
            return
        self.rivers += struct.pack("<BHH", kind, self.string(name), len(pts)) + self._coords(pts)
        self.nrivers += 1

    def add_terrain(self, kind, ring):
        if len(ring) < 3 or len(ring) > 0xFFFF:
            return
        self.terrain += struct.pack("<BH", kind, len(ring)) + self._coords(ring)
        self.nterrain += 1

    def spill_terrain(self, folder):
        """Teren całej Polski nie mieści się w pamięci kontenera: odkłada go na dysk."""
        if not self.terrain:
            return
        self.terrain_file = os.path.join(folder, "%s_%d_%d.bin" % ((self.prefix,) + tuple(self.key)))
        with open(self.terrain_file, "ab") as f:
            f.write(self.terrain)
        self.terrain = bytearray()

    def terrain_bytes(self):
        path = getattr(self, "terrain_file", None)
        if not path:
            return bytes(self.terrain)
        with open(path, "rb") as f:
            return f.read() + bytes(self.terrain)

    def add_place(self, lat, lon, kind, rank, name):
        self.places += struct.pack("<iiBBH", int(round(lat * 1e6)), int(round(lon * 1e6)), kind, rank,
                                   self.string(name))
        self.nplaces += 1

    def add_point(self, nid, lat, lon, kind, limit, name, pair):
        self.points += struct.pack("<IiiBBHH", nid & 0xFFFFFFFF, int(round(lat * 1e6)), int(round(lon * 1e6)),
                                   kind, limit, self.string(name), pair)
        self.npoints += 1

    def data(self):
        extra = self.nwaters or self.nrivers or self.nplaces or self.nterrain
        hflags = (H_EXTRA if extra else 0) | (H_TERRAIN if self.nterrain else 0)
        head = struct.pack("<4sBBhhIIII", b"NTT1", FORMAT, hflags, self.key[0], self.key[1],
                           self.nways, self.npoints, len(self.offsets), len(self.string_bytes))
        out = head + struct.pack("<%dI" % len(self.offsets), *self.offsets) + self.string_bytes + self.ways + self.points
        if extra:
            out += struct.pack("<III", self.nwaters, self.nrivers, self.nplaces) + self.waters + self.rivers + self.places
        if self.nterrain:
            out += struct.pack("<I", self.nterrain) + self.terrain_bytes()
        return bytes(out)

    def write(self, path):
        """Zapisuje kwadrat; zwraca (bajty, crc32)."""
        b = self.data()
        with open(path, "wb") as f:
            f.write(b)
        return len(b), binascii.crc32(b)


def simplify(pts, tol):
    """Douglas–Peucker (stopnie, długość skalowana cos(lat))."""
    if len(pts) < 4:
        return pts
    k = math.cos(math.radians(pts[0][0]))
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        ay, ax = pts[a][0], pts[a][1] * k
        by, bx = pts[b][0], pts[b][1] * k
        dy, dx = by - ay, bx - ax
        L = dx * dx + dy * dy
        best, bi = -1.0, -1
        for i in range(a + 1, b):
            py, px = pts[i][0], pts[i][1] * k
            if L == 0:
                d = (px - ax) ** 2 + (py - ay) ** 2
            else:
                t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L))
                d = (px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2
            if d > best:
                best, bi = d, i
        if bi > 0 and best > tol * tol:
            keep[bi] = True
            stack.append((a, bi))
            stack.append((bi, b))
    return [p for p, f in zip(pts, keep) if f]


def ring_area_m2(ring):
    k = math.cos(math.radians(ring[0][0])) * 111320.0
    a = 0.0
    for (y1, x1), (y2, x2) in zip(ring, ring[1:] + ring[:1]):
        a += (x1 * k) * (y2 * 110540.0) - (x2 * k) * (y1 * 110540.0)
    return abs(a) / 2


def clip_ring(ring, s, w, n, e):
    """Sutherland–Hodgman: wielokąt przycięty do prostokąta."""
    def edge(pts, inside, cut):
        out = []
        for i, cur in enumerate(pts):
            prev = pts[i - 1]
            if inside(cur):
                if not inside(prev):
                    out.append(cut(prev, cur))
                out.append(cur)
            elif inside(prev):
                out.append(cut(prev, cur))
        return out

    def at_lat(v):
        return lambda a, b: (v, a[1] + (b[1] - a[1]) * (v - a[0]) / (b[0] - a[0]))

    def at_lon(v):
        return lambda a, b: (a[0] + (b[0] - a[0]) * (v - a[1]) / (b[1] - a[1]), v)
    pts = ring
    for inside, cut in ((lambda p: p[0] >= s, at_lat(s)), (lambda p: p[0] <= n, at_lat(n)),
                        (lambda p: p[1] >= w, at_lon(w)), (lambda p: p[1] <= e, at_lon(e))):
        if not pts:
            break
        pts = edge(pts, inside, cut)
    return pts


def cell_box(key, margin=CLIP_MARGIN):
    return key[0] / CELL - margin, key[1] / CELL - margin, (key[0] + 1) / CELL + margin, (key[1] + 1) / CELL + margin


def box_cells(s, w, n, e):
    for la in range(math.floor(s * CELL), math.floor(n * CELL) + 1):
        for lo in range(math.floor(w * CELL), math.floor(e * CELL) + 1):
            yield la, lo


def line_pieces(pts):
    """Linia pocięta na kawałki w kwadratach (kawałek ma też punkt przed i za kwadratem)."""
    out = {}
    for a, b in zip(pts, pts[1:]):
        for key in box_cells(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])):
            runs = out.setdefault(key, [])
            if runs and runs[-1][-1] == a:
                runs[-1].append(b)
            else:
                runs.append([a, b])
    return out


def lod_key(lat, lon, size):
    return math.floor(lat * CELL / size) * size, math.floor(lon * CELL / size) * size


def lod_box(key, size, margin):
    return (key[0] / CELL - margin, key[1] / CELL - margin, (key[0] + size) / CELL + margin,
            (key[1] + size) / CELL + margin)


def lod_box_cells(s, w, n, e, size):
    a, b = lod_key(s, w, size), lod_key(n, e, size)
    for la in range(a[0], b[0] + 1, size):
        for lo in range(a[1], b[1] + 1, size):
            yield la, lo


def lod_way_cells(pts, size):
    """Kwadraty warstwy, przez które przechodzi linia (każdy odcinek: jego prostokąt)."""
    keys = set()
    for a, b in zip(pts, pts[1:]):
        keys.update(lod_box_cells(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]), size))
    return keys


def lod_line_pieces(pts, size):
    out = {}
    for a, b in zip(pts, pts[1:]):
        for key in lod_box_cells(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]), size):
            runs = out.setdefault(key, [])
            if runs and runs[-1][-1] == a:
                runs[-1].append(b)
            else:
                runs.append([a, b])
    return out


def line_length_m(pts):
    return sum(dist_m(a, b) for a, b in zip(pts, pts[1:]))


def merge_lines(lines):
    """Łączy linie o wspólnych końcach w dłuższe (kolejność punktów może się odwrócić).
    lines: listy punktów (krotki liczb całkowitych); zwraca nowe listy."""
    ends = collections.defaultdict(list)
    for i, l in enumerate(lines):
        ends[l[0]].append(i)
        ends[l[-1]].append(i)
    used = [False] * len(lines)
    out = []

    def take(p):
        for j in ends.get(p, ()):
            if not used[j]:
                used[j] = True
                l = lines[j]
                return l if l[0] == p else l[::-1]
        return None
    for i, l in enumerate(lines):
        if used[i]:
            continue
        used[i] = True
        cur = list(l)
        while True:
            nxt = take(cur[-1])
            if nxt is None:
                break
            cur.extend(nxt[1:])
        while True:
            prv = take(cur[0])
            if prv is None:
                break
            cur[0:0] = prv[::-1][:-1]
        out.append(cur)
    return out


class Lod:
    """Warstwy szczegółów l1..l4 (mapa 6): zbierane razem z pełnymi kwadratami, zapisywane na końcu."""

    def __init__(self):
        self.cells = {lv["level"]: work_map() for lv in LODS}
        self.lines = {lv["level"]: work_appendmap() for lv in LODS if lv["merge"]}

    def cell(self, lv, key):
        cs = self.cells[lv["level"]]
        c = cs.get(key)
        if c is None:
            c = cs[key] = Cell(key, "l%d" % lv["level"])
        return c

    def way(self, cls, name, ref, pts):
        length = None
        for lv in LODS:
            if cls not in lv["classes"]:
                continue
            sp = simplify(pts, lv["tol"])
            if len(sp) < 2:
                continue
            nm = ""
            if lv["names"] and name:
                if length is None:
                    length = line_length_m(pts)
                if length >= lv["names"]:
                    nm = name
            rf = ref if cls in lv["refs"] else ""
            keys = lod_way_cells(sp, lv["size"])
            if lv["merge"]:
                flat = array.array("i")
                for lat, lon in sp:
                    flat.append(int(round(lat * 1e6)))
                    flat.append(int(round(lon * 1e6)))
                for k in keys:
                    self.lines[lv["level"]][k].append((cls, rf, nm, flat))
            else:
                for k in keys:
                    for part in range(0, len(sp) - 1, LOD_MAX_PTS - 1):
                        self.cell(lv, k).add_way(0, cls, 0, 0, 0, nm, rf, sp[part:part + LOD_MAX_PTS], [])

    def place(self, lat, lon, kind, rank, name):
        for lv in LODS:
            if kind in lv["places"] and rank >= lv["rank"]:
                self.cell(lv, lod_key(lat, lon, lv["size"])).add_place(lat, lon, kind, rank, name)

    def _ring(self, lv, ring, tol):
        pts = simplify(ring + ring[:1], tol)[:-1]
        if len(pts) < 3:
            return
        lats = [p[0] for p in pts]
        lons = [p[1] for p in pts]
        margin = CLIP_MARGIN * lv["size"]
        for key in lod_box_cells(min(lats), min(lons), max(lats), max(lons), lv["size"]):
            part = clip_ring(pts, *lod_box(key, lv["size"], margin))
            if len(part) >= 3:
                yield key, part

    def water(self, kind, name, ring, area):
        for lv in LODS:
            if area >= lv["water"]:
                for key, part in self._ring(lv, ring, lv["ttol"]):
                    self.cell(lv, key).add_water(kind, name, part)

    def river(self, kind, name, pts):
        for lv in LODS:
            if kind not in lv["rivers"]:
                continue
            sp = simplify(pts, lv["ttol"])
            for key, runs in lod_line_pieces(sp, lv["size"]).items():
                for r in runs:
                    self.cell(lv, key).add_river(kind, name, r)

    def terrain(self, kind, ring, area):
        n = 0
        for lv in LODS:
            need = lv["terrain"].get(kind & 0x7F)
            if not need or area < need:
                continue
            for key, part in self._ring(lv, ring, lv["ttol"]):
                self.cell(lv, key).add_terrain(kind, part)
                n += 1
        return n

    def spill(self, folder):
        for cs in self.cells.values():
            for c in cs.values():
                c.spill_terrain(folder)

    def write(self, out):
        """Zapisuje warstwy; zwraca części manifestu {"lod1": {...}, ...}."""
        parts = {}
        for lv in LODS:
            level = lv["level"]
            if lv["merge"]:
                for key, items in self.lines[level].items():
                    groups = collections.defaultdict(list)
                    for cls, rf, nm, flat in items:
                        groups[(cls, rf, nm)].append(tuple(zip(flat[0::2], flat[1::2])))
                    for (cls, rf, nm), lines in sorted(groups.items()):
                        for l in merge_lines(lines):
                            sp = simplify([(a / 1e6, b / 1e6) for a, b in l], lv["tol"])
                            for part in range(0, len(sp) - 1, LOD_MAX_PTS - 1):
                                self.cell(lv, key).add_way(0, cls, 0, 0, 0, nm, rf, sp[part:part + LOD_MAX_PTS], [])
                self.lines[level].clear()
            files = []
            total = 0
            cs = self.cells[level]
            for key in sorted(cs):
                name = "l%d_%d_%d.ntt" % ((level,) + tuple(key))
                n, crc = cs[key].write(os.path.join(out, name))
                files.append([name, n, crc])
                total += n
            cs.clear()
            parts["lod%d" % level] = {"format": FORMAT, "level": level, "size_deg": lv["size"] / CELL,
                                      "max_mpp": lv["mpp"], "bytes": total, "cells": files}
            print("warstwa %d: %d kwadratów, %.1f MB" % (level, len(files), total / 1e6), flush=True)
        return parts


class Signs:
    """Pasy ruchu, kierunki z drogowskazów i numery zjazdów (pliki n_*.ntn, mapa 6)."""

    def __init__(self):
        self.cells = work_map()

    def _cell(self, key):
        c = self.cells.get(key)
        if c is None:
            c = self.cells[key] = {"strings": {}, "bytes": bytearray(), "offsets": [], "signs": bytearray(),
                                   "nsigns": 0, "exits": bytearray(), "nexits": 0}
        return c

    @staticmethod
    def _string(c, s):
        if not s:
            return 0xFFFF
        s = s[:120]
        i = c["strings"].get(s)
        if i is None:
            if len(c["offsets"]) >= 0xFFFE:
                return 0xFFFF
            i = len(c["offsets"])
            c["strings"][s] = i
            c["offsets"].append(len(c["bytes"]))
            c["bytes"] += s.encode("utf-8") + b"\0"
        return i

    def sign(self, lat, lon, wid, direction, lanes, dest, dest_ref, lane_count=0, dest_lanes="", road_ref=""):
        """NTN1: tylko turn:lanes, destination, destination:ref. NTN2 (MAPA_ZNAKI_V2=1): dodatkowo liczba pasów, destination:lanes i ref drogi."""
        if ZNAKI_V2:
            if not (lanes or dest or dest_ref or lane_count > 1 or dest_lanes or road_ref):
                return
            c = self._cell(cell_of(lat, lon))
            c["signs"] += SIGN_REC2.pack(wid & 0xFFFFFFFF, direction, self._string(c, lanes), self._string(c, dest),
                                         self._string(c, dest_ref), min(max(lane_count, 0), 255), self._string(c, dest_lanes),
                                         self._string(c, road_ref))
            c["nsigns"] += 1
            return
        if not (lanes or dest or dest_ref):
            return
        c = self._cell(cell_of(lat, lon))
        c["signs"] += SIGN_REC.pack(wid & 0xFFFFFFFF, direction, self._string(c, lanes), self._string(c, dest),
                                    self._string(c, dest_ref))
        c["nsigns"] += 1

    def exit(self, lat, lon, ref, name):
        if not (ref or name):
            return
        c = self._cell(cell_of(lat, lon))
        c["exits"] += EXIT_REC.pack(int(round(lat * 1e6)), int(round(lon * 1e6)), self._string(c, ref),
                                    self._string(c, name), 0)
        c["nexits"] += 1

    def write(self, out):
        files = []
        total = 0
        for key in sorted(self.cells):
            c = self.cells[key]
            data = struct.pack("<4sBBhhII", b"NTN1", 2 if ZNAKI_V2 else 1, 0, key[0], key[1], len(c["offsets"]), len(c["bytes"])) + \
                struct.pack("<%dI" % len(c["offsets"]), *c["offsets"]) + bytes(c["bytes"]) + \
                struct.pack("<I", c["nsigns"]) + bytes(c["signs"]) + struct.pack("<I", c["nexits"]) + bytes(c["exits"])
            name = "n_%d_%d.ntn" % key
            with open(os.path.join(out, name), "wb") as f:
                f.write(data)
            files.append([name, len(data), binascii.crc32(data)])
            total += len(data)
        self.cells.clear()
        print("znaki: %d kwadratów, %.1f MB" % (len(files), total / 1e6), flush=True)
        return {"format": 2 if ZNAKI_V2 else 1, "bytes": total, "cells": files}


def lane_count(tags, forward, oneway_dir):
    """Liczba pasów w danym kierunku jazdy po drodze (0 = nieznana): lanes:forward/backward, dla jednokierunkowej tag lanes, dla dwukierunkowej połowa parzystego lanes."""
    side = "forward" if forward else "backward"
    v = tags.get("lanes:" + side)
    if v is None and oneway_dir is not None:
        if oneway_dir == forward:
            v = tags.get("lanes")
        else:
            return 0   # przeciwny kierunek jednokierunkowej: nie jedziemy
    elif v is None:
        total = tags.get("lanes", "")
        v = str(int(total) // 2) if total.isdigit() and int(total) % 2 == 0 else None
    try:
        return int(v) if v is not None and 0 < int(v) <= 255 else 0
    except ValueError:
        return 0


def png_rgb(path):
    """Czyta PNG 8 bitów RGB/RGBA bez przeplotu (kafelki DEM Terrarium); zwraca (szer, wys, bpp, piksele)."""
    with open(path, "rb") as f:
        b = f.read()
    if b[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos, idat, w = 8, [], None
    while pos + 8 <= len(b):
        n, typ = struct.unpack(">I4s", b[pos:pos + 8])
        body = b[pos + 8:pos + 8 + n]
        if typ == b"IHDR":
            w, h, depth, ctype, _, _, inter = struct.unpack(">IIBBBBB", body)
            if depth != 8 or ctype not in (2, 6) or inter:
                return None
            bpp = 3 if ctype == 2 else 4
        elif typ == b"IDAT":
            idat.append(body)
        elif typ == b"IEND":
            break
        pos += 12 + n
    if w is None:
        return None
    raw = zlib.decompress(b"".join(idat))
    stride = w * bpp
    out = bytearray(h * stride)
    prev = bytearray(stride)
    p = 0
    for y in range(h):
        ft = raw[p]
        line = bytearray(raw[p + 1:p + 1 + stride])
        p += 1 + stride
        if ft == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 255
        elif ft == 2:
            line = bytearray((a + c) & 255 for a, c in zip(line, prev))
        elif ft == 3:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 255
        elif ft == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                c = prev[i - bpp] if i >= bpp else 0
                up = prev[i]
                pa, pb, pc = abs(up - c), abs(a - c), abs(a + up - 2 * c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else up if pb <= pc else c)) & 255
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return w, h, bpp, out


def build_heights(dem, keys, out):
    """Wysokości na kwadrat 0,1° z kafelków DEM (Terrarium) kontenera; zwraca część manifestu albo None."""
    t0 = time.time()
    z = HEIGHT_ZOOM
    if not os.path.isdir(os.path.join(dem, str(z))):
        print("wysokości: brak kafelków %s/%d – pomijam" % (dem, z), flush=True)
        return None
    cache = collections.OrderedDict()
    scale = (1 << z) * 256

    def tile(tx, ty):
        k = (tx, ty)
        if k in cache:
            cache.move_to_end(k)
            return cache[k]
        p = os.path.join(dem, str(z), str(tx), "%d.png" % ty)
        t = None
        if os.path.exists(p):
            try:
                t = png_rgb(p)
            except (zlib.error, struct.error, ValueError):
                t = None
        cache[k] = t
        if len(cache) > 64:
            cache.popitem(last=False)
        return t
    files = []
    total = 0
    n = HEIGHT_N
    for key in sorted(keys):
        hs = array.array("h")
        for j in range(n):
            lat = (key[0] + 1) / CELL - (j + 0.5) / CELL / n
            r = math.radians(lat)
            py = (1 - math.log(math.tan(r) + 1 / math.cos(r)) / math.pi) / 2 * scale
            for i in range(n):
                lon = key[1] / CELL + (i + 0.5) / CELL / n
                px = (lon + 180) / 360 * scale
                t = tile(int(px) >> 8, int(py) >> 8)
                if not t:
                    hs.append(-32768)
                    continue
                w, h, bpp, pix = t
                o = ((int(py) & 255) * w + (int(px) & 255)) * bpp
                v = pix[o] * 256 + pix[o + 1] + pix[o + 2] / 256.0 - 32768
                hs.append(max(-32767, min(32767, int(round(v)))))
        known = [v for v in hs if v != -32768]
        if not known:
            continue
        data = struct.pack("<4sBBhhHHhh", b"NTH1", 1, 0, key[0], key[1], n, n, min(known), max(known)) + hs.tobytes()
        name = "h_%d_%d.nth" % key
        with open(os.path.join(out, name), "wb") as f:
            f.write(data)
        files.append([name, len(data), binascii.crc32(data)])
        total += len(data)
    print("wysokości: %d kwadratów, %.1f MB (%.0f s)" % (len(files), total / 1e6, time.time() - t0), flush=True)
    return {"format": 1, "n": n, "zoom": z, "bytes": total, "cells": files}


def place_rank(kind, population):
    try:
        pop = int(str(population).replace(" ", "").split(";")[0])
    except (TypeError, ValueError):
        pop = {PL_CITY: 100000, PL_TOWN: 10000, PL_VILLAGE: 500}[kind]
    return max(1, min(255, int(round(math.log10(max(pop, 10)) * 40))))


def add_background(src, work, cell, lod=None):
    """Woda, rzeki i miejscowości (do rysowania tła na ekranie)."""
    t0 = time.time()
    wpbf = os.path.join(work, "woda.pbf")
    run(["osmium", "tags-filter", src] + WATER_FILTER + ["-o", wpbf, "--overwrite"])
    nw = nr = npl = 0
    with subprocess.Popen(["osmium", "export", wpbf, "-f", "geojsonseq", "--add-unique-id=type_id"],
                          stdout=subprocess.PIPE, text=True, bufsize=1 << 20) as exp:
        for line in exp.stdout:
            line = line.lstrip("\x1e")
            if not line.startswith("{"):
                continue
            f = json.loads(line)
            geom, tags = f.get("geometry") or {}, f.get("properties") or {}
            gt = geom.get("type")
            name = tags.get("name") or ""
            if gt == "Point":
                kind = PLACES.get(tags.get("place"))
                if kind and name:
                    lon, lat = geom["coordinates"]
                    rank = place_rank(kind, tags.get("population"))
                    cell(cell_of(lat, lon)).add_place(lat, lon, kind, rank, name)
                    if lod:
                        lod.place(lat, lon, kind, rank, name)
                    npl += 1
            elif gt == "LineString":
                kind = {"river": R_RIVER, "canal": R_CANAL}.get(tags.get("waterway"))
                if not kind:
                    continue
                pts = simplify([(c[1], c[0]) for c in geom["coordinates"]], WATER_TOL)
                for key, runs in line_pieces(pts).items():
                    for r in runs:
                        cell(key).add_river(kind, name, r)
                if lod:
                    lod.river(kind, name, pts)
                nr += 1
            elif gt in ("Polygon", "MultiPolygon"):
                if tags.get("natural") != "water" and tags.get("landuse") != "reservoir":
                    continue
                polys = [geom["coordinates"]] if gt == "Polygon" else geom["coordinates"]
                for poly in polys:
                    for ri, ring in enumerate(poly):
                        pts = [(c[1], c[0]) for c in ring[:-1]]
                        if len(pts) < 3:
                            continue
                        area = ring_area_m2(pts)
                        if area < WATER_MIN_M2:
                            continue
                        if lod:
                            lod.water(W_WATER if ri == 0 else W_ISLAND, name if ri == 0 else "", pts, area)
                        pts = simplify(pts + pts[:1], WATER_TOL)[:-1]
                        if len(pts) < 3:
                            continue
                        lats = [p[0] for p in pts]
                        lons = [p[1] for p in pts]
                        for key in box_cells(min(lats), min(lons), max(lats), max(lons)):
                            part = clip_ring(pts, *cell_box(key))
                            if len(part) >= 3:
                                cell(key).add_water(W_WATER if ri == 0 else W_ISLAND, name if ri == 0 else "", part)
                    nw += 1
    print("tło: wód %d, rzek %d, miejscowości %d (%.0f s)" % (nw, nr, npl, time.time() - t0), flush=True)


def terrain_kind(tags):
    for key, kinds in TERRAIN_TAGS:
        k = kinds.get(tags.get(key))
        if k:
            return k
    return 0


def add_ring(cell, kind, pts):
    """Uproszczony wielokąt przycięty do każdego kwadratu, przez który przechodzi."""
    pts = simplify(pts + pts[:1], TERRAIN_TOL)[:-1]
    if len(pts) < 3:
        return 0
    lats = [p[0] for p in pts]
    lons = [p[1] for p in pts]
    n = 0
    for key in box_cells(min(lats), min(lons), max(lats), max(lons)):
        part = clip_ring(pts, *cell_box(key))
        if len(part) >= 3:
            cell(key).add_terrain(kind, part)
            n += 1
    return n


def add_terrain(src, work, cell, cells, lod=None):
    """Lasy, łąki, osiedla, przemysł, mokradła, cmentarze (mapa w stylu B)."""
    t0 = time.time()
    tpbf = os.path.join(work, "teren.pbf")
    run(["osmium", "tags-filter", src] + TERRAIN_FILTER + ["-o", tpbf, "--overwrite"])
    # indeks węzłów na dysku: mało pamięci także dla całej Polski (silnik tras w tym czasie działa)
    idx = os.path.join(work, "teren.idx")
    na = nh = nparts = spilled = 0
    with subprocess.Popen(["osmium", "export", tpbf, "-f", "geojsonseq", "--geometry-types=polygon",
                           "-i", "sparse_file_array," + idx], stdout=subprocess.PIPE, text=True,
                          bufsize=1 << 20) as exp:
        for line in exp.stdout:
            line = line.lstrip("\x1e")
            if not line.startswith("{"):
                continue
            f = json.loads(line)
            geom, tags = f.get("geometry") or {}, f.get("properties") or {}
            gt = geom.get("type")
            if gt not in ("Polygon", "MultiPolygon"):
                continue
            kind = terrain_kind(tags)
            if not kind:
                continue
            polys = [geom["coordinates"]] if gt == "Polygon" else geom["coordinates"]
            for poly in polys:
                for ri, ring in enumerate(poly):
                    if ri > 0 and kind != T_FOREST:
                        break  # dziury tylko w lasach (polany)
                    pts = [(c[1], c[0]) for c in ring[:-1]]
                    if len(pts) < 3:
                        continue
                    area = ring_area_m2(pts)
                    if area < (HOLE_MIN_M2 if ri else TERRAIN_MIN_M2[kind]):
                        continue
                    nparts += add_ring(cell, (kind | T_HOLE) if ri else kind, pts)
                    if lod:
                        nparts += lod.terrain((kind | T_HOLE) if ri else kind, pts, area)
                    if ri:
                        nh += 1
                na += 1
            if nparts - spilled > SPILL_PARTS:
                for c in cells.values():
                    c.spill_terrain(work)
                if lod:
                    lod.spill(work)
                spilled = nparts
    if exp.returncode:
        raise subprocess.CalledProcessError(exp.returncode, "osmium export (teren)")
    if os.path.exists(idx):
        os.remove(idx)
    print("teren: obszarów %d, polan %d, kawałków w kwadratach %d (%.0f s)" % (na, nh, nparts, time.time() - t0),
          flush=True)


def run(cmd, **kw):
    print("+", " ".join(cmd), flush=True)
    return subprocess.run(cmd, check=True, **kw)


def way_cells(pts):
    cells = set()
    prev = None
    for p in pts:
        c = cell_of(*p)
        cells.add(c)
        if prev and prev != c:
            # a long segment may cross a cell diagonally: add the middle too
            cells.add(cell_of((prev[0] + c[0]) / 2 / CELL + 0.05, (prev[1] + c[1]) / 2 / CELL + 0.05))
        prev = c
    return cells


def restriction_of(tags, members):
    """Zakaz skrętu z relacji type=restriction: (węzeł, droga_z, droga_do, rodzaj) albo None.
    Tylko „przez węzeł” (via = węzeł) i obowiązujące samochody/motocykle."""
    v = tags.get("restriction:motorcycle") or tags.get("restriction:motorcar") or tags.get("restriction")
    if not v or "motorcar" in (tags.get("except") or "") or "motorcycle" in (tags.get("except") or ""):
        return None
    if v.startswith("no_"):
        kind = R_NO
    elif v.startswith("only_"):
        kind = R_ONLY
    else:
        return None
    fr, via, to = members.get("from", []), members.get("via", []), members.get("to", [])
    if len(fr) != 1 or len(via) != 1 or len(to) != 1 or not via[0].startswith("n") or \
            not fr[0].startswith("w") or not to[0].startswith("w"):
        return None
    return int(via[0][1:]), int(fr[0][1:]), int(to[0][1:]), kind


def access_of(tags):
    return tags.get("motor_vehicle") or tags.get("motorcar") or tags.get("vehicle") or tags.get("access")


def surface_kind(tags):
    surf = (tags.get("surface") or "").split(":")[0]
    if surf in SURF_GRAVEL:
        return S_GRAVEL
    if surf in SURF_DIRT:
        return S_DIRT
    return S_PAVED


def edge_kmh(cls, limit, surf):
    v = 0.9 * limit if limit else CLASS_KMH.get(cls, 30)
    if cls == 1:
        v = min(v, 130)
    if surf != S_PAVED:
        v = min(v, 40)
    return max(5, min(140, int(round(v))))


def base_priority(cls, tags):
    """Stały priorytet drogi (%), jak w silnik-tras/motocykl.json."""
    p = 1.0
    if cls in (7, 10):
        p *= 0.6
    if tags.get("tracktype") in ("grade3", "grade4", "grade5"):
        p *= 0.1
    return max(1, int(round(p * 100)))


def beta_enabled():
    return os.environ.get("APEX_MAP_BETA") == "1" and bool(os.environ.get("MAPA_POI_SNAPSHOT"))


def directional_limits(tags):
    general = parse_maxspeed(tags.get("maxspeed"))
    forward = parse_maxspeed(tags.get("maxspeed:forward")) or general
    backward = parse_maxspeed(tags.get("maxspeed:backward")) or general
    if tags.get("oneway") == "-1":
        forward, backward = backward, forward
    # NTT uses 0 to mean same as forward, cannot encode unknown reverse independently.
    return forward, backward if backward != forward else 0


def beta_surface(tags):
    surf = (tags.get("surface") or "").split(":")[0]
    if tags.get("tracktype") in ("grade3", "grade4", "grade5"):
        return S_DIRT
    if surf in SURF_GRAVEL or surf in {"pebblestone", "fine_gravel"}:
        return S_GRAVEL
    if surf in SURF_DIRT or surf in {"unhewn_cobblestone"}:
        return S_DIRT
    if tags.get("highway") == "track" and not surf:
        return S_DIRT  # conservative, unknown ordinary roads not reclassified
    return S_PAVED


def graph_edges(f, wid, cls, flags, tags, limit, limit_back, pts, juncs, barrier_idx=None):
    """Krawędzie grafu z jednej drogi (między kolejnymi skrzyżowaniami) do pliku roboczego."""
    surf = beta_surface(tags) if beta_enabled() else surface_kind(tags)
    prio = base_priority(cls, tags)
    gfl = (G_TOLL if flags & F_TOLL else 0) | (G_TUNNEL if flags & F_TUNNEL else 0) | \
          (G_ROUNDABOUT if flags & F_ROUNDABOUT else 0) | (G_BRIDGE if flags & F_BRIDGE else 0)
    if access_of(tags) == "destination":
        gfl |= G_DESTINATION
    kmh = edge_kmh(cls, limit, surf)
    kmh_back = edge_kmh(cls, limit_back or limit, surf)
    js = sorted(juncs)
    n = 0
    for (i0, n0), (i1, n1) in zip(js, js[1:]):
        if n0 == n1 or i1 <= i0:
            continue
        length = 0.0
        for a, b in zip(pts[i0:i1], pts[i0 + 1:i1 + 1]):
            length += dist_m(a, b)
        if length < 0.5:
            continue
        curv = int(round(250 * min(1.0, dist_m(pts[i0], pts[i1]) / length)))
        lm = min(0xFFFF, int(round(length)))
        a, b = pts[i0], pts[i1]
        la, loa, lb, lob = (int(round(a[0] * 1e6)), int(round(a[1] * 1e6)), int(round(b[0] * 1e6)),
                            int(round(b[1] * 1e6)))
        gfe = gfl | (G_BARRIER if barrier_idx and any(i0 <= b <= i1 for b in barrier_idx) else 0)
        f.write(EDGE_TMP.pack(n0, n1, la, loa, lb, lob, lm, kmh, cls, gfe, surf, prio, curv, wid, i0, i1))
        n += 1
        if not flags & F_ONEWAY:
            f.write(EDGE_TMP.pack(n1, n0, lb, lob, la, loa, lm, kmh_back, cls, gfe | G_REVERSE, surf, prio, curv,
                                  wid, i1, i0))
            n += 1
    return n


def dist_m(a, b):
    k = math.cos(math.radians((a[0] + b[0]) / 2))
    return math.hypot((b[0] - a[0]) * 110540.0, (b[1] - a[1]) * 111320.0 * k)


def build_graph(edges_tmp, restrictions, out):
    """Składa graf z pliku roboczego krawędzi w pliki g_*.ntg (po kwadratach); zwraca część manifestu."""
    t0 = time.time()
    rec = EDGE_TMP.size
    # 1. węzły: id -> kwadrat i numer w kwadracie (posortowane po id, żeby wynik był powtarzalny)
    coords = {}
    with open(edges_tmp, "rb") as f:
        while True:
            chunk = f.read(rec * 20000)
            if not chunk:
                break
            for n0, n1, la, loa, lb, lob, *_ in EDGE_TMP.iter_unpack(chunk):
                coords[n0] = (la << 32) | (loa & 0xFFFFFFFF)   # jedna liczba zamiast pary: mniej pamięci
                coords[n1] = (lb << 32) | (lob & 0xFFFFFFFF)

    def unpack(v):
        lo = v & 0xFFFFFFFF
        return v >> 32, lo - (1 << 32) if lo & 0x80000000 else lo
    by_cell = collections.defaultdict(list)
    for nid, v in coords.items():
        la, lo = unpack(v)
        by_cell[(la // 100000, lo // 100000)].append(nid)
    index = {}
    for key, ids in by_cell.items():
        ids.sort()
        for i, nid in enumerate(ids):
            index[nid] = i
    # 2. krawędzie do kwadratów węzła początkowego: (numer węzła, główna?, rekord)
    edges = collections.defaultdict(bytearray)
    with open(edges_tmp, "rb") as f:
        while True:
            chunk = f.read(rec * 20000)
            if not chunk:
                break
            for n0, n1, la, loa, lb, lob, lm, kmh, cls, gfl, surf, prio, curv, wid, i0, i1 in \
                    EDGE_TMP.iter_unpack(chunk):
                k0 = (la // 100000, loa // 100000)
                k1 = (lb // 100000, lob // 100000)
                dla, dlo = k1[0] - k0[0], k1[1] - k0[1]
                if not (-127 <= dla <= 127 and -127 <= dlo <= 127):
                    continue
                edges[k0] += struct.pack(">IB", index[n0], 0 if cls in MAIN_CLASSES else 1) + \
                    EDGE_REC.pack(dla, dlo, index[n1], lm, kmh, cls, gfl, surf, prio, curv, wid & 0xFFFFFFFF,
                                  i0, i1)
    os.remove(edges_tmp)
    restr = collections.defaultdict(list)
    dropped = []
    dropped_count = 0
    for via, fr, to, kind in restrictions:
        if via in coords:
            la, lo = unpack(coords[via])
            restr[(la // 100000, lo // 100000)].append(RESTR_REC.pack(index[via], fr & 0xFFFFFFFF,
                                                                      to & 0xFFFFFFFF, kind))
        else:
            dropped_count += 1
            if len(dropped) < 100:
                dropped.append([via, fr, to, kind])
    if beta_enabled():
        print("RC restriction nodes absent: " + json.dumps({"count": dropped_count, "examples": dropped}), flush=True)
    # 3. zapis po kwadratach
    files = []
    total = 0
    step = 5 + EDGE_REC.size
    for key in sorted(by_cell):
        ids = by_cell[key]
        buf = edges.pop(key, b"")
        recs = sorted(buf[i:i + step] for i in range(0, len(buf), step))
        main = [r for r in recs if r[4] == 0]
        minor = [r for r in recs if r[4] == 1]
        nodes = bytearray()
        im = ib = 0
        for i, nid in enumerate(ids):
            la, lo = unpack(coords[nid])
            nodes += NODE_REC.pack(la, lo, im, ib)
            while im < len(main) and struct.unpack_from(">I", main[im])[0] == i:
                im += 1
            while ib < len(minor) and struct.unpack_from(">I", minor[ib])[0] == i:
                ib += 1
        rs = sorted(restr.get(key, []))
        data = GRAPH_HEAD.pack(b"NTG1", GRAPH_FORMAT, 0, key[0], key[1], len(ids), len(main), len(minor), len(rs)) + \
            bytes(nodes) + b"".join(bytes(r[5:]) for r in main) + b"".join(bytes(r[5:]) for r in minor) + b"".join(rs)
        name = "g_%d_%d.ntg" % key
        with open(os.path.join(out, name), "wb") as f:
            f.write(data)
        files.append([name, len(data), binascii.crc32(data)])
        total += len(data)
    print("graf: %d węzłów, %d kwadratów, %.1f MB (%.0f s)" % (len(coords), len(files), total / 1e6,
                                                                time.time() - t0), flush=True)
    return {"format": GRAPH_FORMAT, "bytes": total, "cells": files}


def fold(s):
    """Nazwa do szukania: małe litery, bez polskich znaków i myślników."""
    return " ".join((s or "").translate(PL_FOLD).lower().replace("-", " ").split())


def bstr(s):
    b = (s or "").encode("utf-8")[:255]
    while b:
        try:
            b.decode("utf-8")
            break
        except UnicodeDecodeError:
            b = b[:-1]
    return bytes([len(b)]) + b


def number_key(n):
    digits = ""
    for ch in n:
        if ch.isdigit():
            digits += ch
        else:
            break
    return (int(digits) if digits else 1 << 30, n.lower())


def feature_point(geom):
    t, c = geom.get("type"), geom.get("coordinates")
    if not c:
        return None
    if t == "Point":
        pts = [c]
    elif t == "LineString":
        pts = c
    elif t == "Polygon":
        pts = c[0]
    elif t == "MultiPolygon":
        pts = c[0][0]
    else:
        return None
    if not pts:
        return None
    return sum(p[1] for p in pts) / len(pts), sum(p[0] for p in pts) / len(pts)


def voivodeships(src, work):
    """Województwa (boundary=administrative, admin_level=4, teryt:terc) jako uproszczone wielokąty z ramką."""
    t0 = time.time()
    vpbf = os.path.join(work, "wojewodztwa.pbf")
    out = []
    try:
        run(["osmium", "tags-filter", src, "r/admin_level=4", "-o", vpbf, "--overwrite"])
        with subprocess.Popen(["osmium", "export", vpbf, "-f", "geojsonseq", "--geometry-types=polygon"],
                              stdout=subprocess.PIPE, text=True, bufsize=1 << 20) as p:
            for line in p.stdout:
                line = line.lstrip("\x1e")
                if not line.startswith("{"):
                    continue
                f = json.loads(line)
                g, t = f.get("geometry") or {}, f.get("properties") or {}
                if t.get("boundary") != "administrative" or t.get("admin_level") != "4":
                    continue
                terc = (t.get("teryt:terc") or "").strip()
                if not terc.isdigit() or not 2 <= int(terc) <= 32:
                    continue
                polys = [g["coordinates"]] if g.get("type") == "Polygon" else g.get("coordinates") or []
                for poly in polys:
                    ring = poly[0]
                    step = max(1, len(ring) // 2000)
                    pts = [(c[1], c[0]) for c in ring[::step]]
                    if len(pts) < 3:
                        continue
                    la = [q[0] for q in pts]
                    lo = [q[1] for q in pts]
                    out.append((int(terc), (min(la), max(la), min(lo), max(lo)), pts))
    except (subprocess.CalledProcessError, OSError) as e:
        print("województwa: brak (%s)" % e, flush=True)
    if os.path.exists(vpbf):
        os.remove(vpbf)
    print("województwa: %d wielokątów (%.0f s)" % (len(out), time.time() - t0), flush=True)
    return out


def voivodeship_of(woj, lat, lon):
    for code, (s_, n_, w_, e_), pts in woj:
        if not (s_ <= lat <= n_ and w_ <= lon <= e_):
            continue
        inside = False
        j = len(pts) - 1
        for i in range(len(pts)):
            yi, xi = pts[i]
            yj, xj = pts[j]
            if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
                inside = not inside
            j = i
        if inside:
            return code
    return 0


def add_addresses(src, work, out):
    """Adresy (addr:housenumber) pogrupowane w miejscowości, ulice i numery; zwraca część manifestu."""
    t0 = time.time()
    apbf = os.path.join(work, "adresy.pbf")
    run(["osmium", "tags-filter", src, "nwr/addr:housenumber", "-o", apbf, "--overwrite"])
    lines = os.path.join(work, "adresy.txt")
    n = 0
    with open(lines, "w") as lf, subprocess.Popen(["osmium", "export", apbf, "-f", "geojsonseq"],
                                                  stdout=subprocess.PIPE, text=True, bufsize=1 << 20) as p:
        for line in p.stdout:
            line = line.lstrip("\x1e")
            if not line.startswith("{"):
                continue
            f = json.loads(line)
            tags = f.get("properties") or {}
            num = (tags.get("addr:housenumber") or "").strip()
            city = (tags.get("addr:city") or tags.get("addr:place") or "").strip()
            if not num or not city:
                continue
            street = (tags.get("addr:street") or "").strip()
            if not street and tags.get("addr:place") and tags.get("addr:place") != city:
                street = tags["addr:place"].strip()   # przysiółek z numerami w granicach miasta/gminy
            pt = feature_point(f.get("geometry") or {})
            if not pt:
                continue
            clean = [x.replace("\t", " ").replace("\n", " ") for x in
                     (fold(city), city, street, num, (tags.get("addr:postcode") or "").strip())]
            lf.write("\t".join(clean + [str(int(round(pt[0] * 1e6))), str(int(round(pt[1] * 1e6)))]) + "\n")
            n += 1
    srt = lines + ".sort"
    run(["sort", "-t", "\t", "-k1,1", "-S", "128M", "-T", work, "-o", srt, lines], env=dict(os.environ, LC_ALL="C"))
    os.remove(lines)
    cells = work_map(lambda: [bytearray(), 0])
    index = []
    woj = voivodeships(src, work)

    def flush(group):
        # skupiska: ta sama nazwa w stykających się oczkach 0,2°
        grid = collections.defaultdict(list)
        for r in group:
            grid[(math.floor(r[5] / 1e6 / ADDR_GRID), math.floor(r[6] / 1e6 / ADDR_GRID))].append(r)
        seen = set()
        for start in grid:
            if start in seen:
                continue
            comp, todo = [], [start]
            seen.add(start)
            while todo:
                k = todo.pop()
                comp.extend(grid[k])
                for dl in (-1, 0, 1):
                    for do in (-1, 0, 1):
                        nk = (k[0] + dl, k[1] + do)
                        if nk in grid and nk not in seen:
                            seen.add(nk)
                            todo.append(nk)
            town(comp)

    def town(rows):
        name = collections.Counter(r[1] for r in rows).most_common(1)[0][0]
        pcs = collections.Counter(r[4] for r in rows if r[4])
        pc = pcs.most_common(1)[0][0] if pcs else ""
        lat = int(sum(r[5] for r in rows) / len(rows))
        lon = int(sum(r[6] for r in rows) / len(rows))
        streets = collections.defaultdict(dict)
        for r in rows:
            streets[r[2]].setdefault(r[3], (r[5], r[6]))
        count = sum(len(v) for v in streets.values())   # bez powtórzeń (budynek bywa linią i obszarem)
        key = (math.floor(lat / 1e5), math.floor(lon / 1e5))
        c = cells[key]
        off = len(c[0])
        rec = bytearray(bstr(name) + bstr(pc) + struct.pack("<iiI", lat, lon, len(streets)))
        for st in sorted(streets, key=lambda x: (fold(x), x)):
            nums = streets[st]
            rec += bstr(st) + struct.pack("<I", len(nums))
            for num in sorted(nums, key=number_key):
                rec += bstr(num) + struct.pack("<ii", *nums[num])
        c[0] += rec
        c[1] += 1
        index.append((fold(name), -count, name, pc, lat, lon, count, key, off,
                      voivodeship_of(woj, lat / 1e6, lon / 1e6)))

    cur, group = None, []
    with open(srt) as f:
        for line in f:
            a = line.rstrip("\n").split("\t")
            if len(a) != 7:
                continue
            row = (a[0], a[1], a[2], a[3], a[4], int(a[5]), int(a[6]))
            if row[0] != cur:
                if group:
                    flush(group)
                cur, group = row[0], []
            group.append(row)
    if group:
        flush(group)
    os.remove(srt)
    files = []
    total = 0
    for key in sorted(cells):
        data = struct.pack("<4sBBhhI", b"NTA1", ADDR_FORMAT, 0, key[0], key[1], cells[key][1])
        base = len(data)
        data += bytes(cells[key][0])
        name = "a_%d_%d.nta" % key
        with open(os.path.join(out, name), "wb") as f:
            f.write(data)
        files.append([name, len(data), binascii.crc32(data)])
        total += len(data)
        cells[key][0] = base  # przesunięcie miejscowości liczone od początku pliku
    index.sort()
    data = bytearray(struct.pack("<4sBBI", b"NTAI", ADDR_FORMAT, 0, len(index)))
    for f_, _, name, pc, lat, lon, cnt, key, off, w in index:
        data += bstr(f_) + bstr(name) + bstr(pc) + struct.pack("<iiIhhI", lat, lon, cnt, key[0], key[1],
                                                                off + cells[key][0])
    data += b"WOJ1" + bytes(r[9] for r in index)   # województwa za wpisami (zgodne wstecz)
    nwoj = sum(1 for r in index if r[9])
    print("adresy: województwo znane dla %d z %d miejscowości" % (nwoj, len(index)), flush=True)
    with open(os.path.join(out, "a_index.nta"), "wb") as f:
        f.write(data)
    files.append(["a_index.nta", len(data), binascii.crc32(bytes(data))])
    total += len(data)
    print("adresy: %d, miejscowości %d, %.1f MB (%.0f s)" % (n, len(index), total / 1e6, time.time() - t0), flush=True)
    towns = [(name, lat / 1e6, lon / 1e6, cnt) for _, _, name, _, lat, lon, cnt, _, _, _ in index]
    return {"format": ADDR_FORMAT, "bytes": total, "cells": files}, towns


def poi_kind(tags):
    for (k, v), kind in POI_TAGS:
        if tags.get(k) == v:
            return kind
    return None


def search_kind(tags):
    """Rodzaj miejsca, które jest tylko w spisie do szukania (urzędy, poczta, banki, policja, sądy)."""
    for (k, v), kind in POI_SZUKANIE:
        if tags.get(k) == v:
            return kind
    return None


POI_SUBTYPES = ("restaurant", "fast_food", "cafe", "ice_cream", "bar", "pub")
# 29.11: rodzaje paczki Apex (toalety, woda, apteki, szpitale, bankomaty, kempingi) trafiają do poi.json także bez adresu i nazwy
# (położenie + rodzaj): większość toalet i punktów wody w OSM nie ma ani jednego, a „najbliższa toaleta/woda” to ich główne zastosowanie.
# Bez tego do paczki wchodziło ok. 1% toalet (208 z ok. 23 000) i 1,4% punktów wody (33 z ok. 2 300).
APEX_BEZ_ADRESU = frozenset((P_TOILET, P_WATER, P_PHARMACY, P_HOSPITAL, P_ATM, P_CAMP))
APEX_NAZWA_Z_TYPU = {P_TOILET: "Toaleta", P_WATER: "Woda pitna", P_PHARMACY: "Apteka", P_HOSPITAL: "Szpital", P_ATM: "Bankomat", P_CAMP: "Kemping"}
# 1.12: jedzenie (11, 12), widoki (13), przełęcze (14), miejsca piknikowe (18) i parkingi (19) też dostają nazwę w poi.json (OSM: name, brand, operator).
# Bez nazwy w OSM: widoki, przełęcze i piknik dostają nazwę z typu (żeby były na liście „w pobliżu”); jedzenie i parkingi zostają bez nazwy,
# a parking nadal trafia do pliku tylko z nazwą albo informacją o opłacie (setki tysięcy parkingów bez żadnej).
APEX_Z_NAZWA = frozenset((P_RESTAURANT, P_CAFE, P_VIEWPOINT, P_PASS, P_PICNIC, P_PARKING))
APEX_NAZWA_Z_TYPU_DODATKOWE = {P_VIEWPOINT: "Punkt widokowy", P_PASS: "Przełęcz", P_PICNIC: "Miejsce piknikowe"}


APEX_MARKA = os.environ.get("MAPA_APEX_MARKA", "1") != "0"                # marka stacji (profil: paliwo_marka)
APEX_OPLATA = os.environ.get("MAPA_APEX_PARKING_OPLATA", "1") != "0"      # płatny/bezpłatny parking (profil: parkingi_platne)
# Kolejność zostawania przy przekroczeniu limitu poi.json (24.12: szpitale, apteki, toalety i woda pierwsze).
# 25.12: noclegi na końcu, bo aplikacja szuka ich w rdzeniu, a z poi.json bierze tylko adres; bankomaty szuka WYŁĄCZNIE w poi.json (rodzaje 20–25).
POI_PRIORYTET = {P_FUEL: 0, P_HOSPITAL: 0, P_PHARMACY: 0, P_TOILET: 1, P_WATER: 1, P_CHARGING: 1, P_MOTO_SHOP: 1, P_CAMP: 1, P_PASS: 1,
                 P_VIEWPOINT: 1, P_RESTAURANT: 2, P_CAFE: 2, P_PICNIC: 3, P_ATM: 3, P_PARKING: 4, P_HOTEL: 5}
# Pola skracane, zanim wypadnie choć jeden wpis (rodzaj, pole): adres bankomatu, parkingu i toalety mówi mniej niż położenie na mapie.
POI_SKRACANE = ((P_PARKING, "addr"), (P_ATM, "addr"), (P_TOILET, "addr"), (P_PICNIC, "addr"))


def poi_extra(tags, kind=None):
    """Dane miejsca dla aplikacji Apex (poi.json): {"addr": "Ulica 5, Miasto", "sub": "fast_food", "brand": "Orlen", "fee": "yes", "k": 10} albo None.
    k = rodzaj punktu (jak w mapie, np. 10 stacja, 19 parking). Parking trafia do poi.json tylko z informacją o opłacie (są ich setki tysięcy).
    Rodzaje 20–25 (APEX_BEZ_ADRESU) trafiają zawsze, nawet bez adresu i nazwy: {"name": nazwa z OSM albo z typu, "k": rodzaj} (+ addr)."""
    street = (tags.get("addr:street") or tags.get("addr:place") or "").strip()
    number = (tags.get("addr:housenumber") or "").strip()
    city = (tags.get("addr:city") or "").strip()
    first = " ".join(x for x in (street, number) if x) if street else ""
    addr = ", ".join(x for x in (first, city if city != street else "") if x)
    sub = tags.get("amenity") if tags.get("amenity") in POI_SUBTYPES else ""
    out = {}
    if addr:
        out["addr"] = addr[:140]
    if sub:
        out["sub"] = sub
    if APEX_MARKA and kind == P_FUEL:
        brand = (tags.get("brand") or tags.get("operator") or "").strip()
        if brand:
            out["brand"] = brand[:40]
    if APEX_OPLATA and kind == P_PARKING and tags.get("fee") in ("yes", "no"):
        out["fee"] = tags["fee"]
    if kind in APEX_BEZ_ADRESU:      # nazwa: z OSM (name, brand, operator), a bez niej z typu („Toaleta”, „Woda pitna”…)
        nazwa = (tags.get("name") or tags.get("brand") or tags.get("operator") or "").strip()
        out["name"] = (nazwa or APEX_NAZWA_Z_TYPU[kind])[:80]
    if kind in APEX_Z_NAZWA:
        nazwa = (tags.get("name") or tags.get("brand") or tags.get("operator") or "").strip() or APEX_NAZWA_Z_TYPU_DODATKOWE.get(kind, "")
        if nazwa:
            out["name"] = nazwa[:80]
    if kind is not None and (out or kind in APEX_BEZ_ADRESU):
        out["k"] = kind
    return out or None


def write_poi_extras(extras, path):
    """poi.json: tablica rekordów {latE6, lonE6, addr?, sub?, brand?, fee?, name? (rodzaje 11–14, 18, 19 i 20–25), k?}, klucz = współrzędne punktu jak w mapie (×1e6).
    Limity aplikacji: MAPA_APEX_POI_MAKS wpisów i MAPA_APEX_POI_MAKS_MB (aplikacja pomija CAŁY plik > 24 MiB, stąd zapas). Przy przekroczeniu
    najpierw znikają pola z POI_SKRACANE, potem wpisy od końca POI_PRIORYTET, równomiernie po kraju (do 24.12 wypadała północ, bo o kolejności
    decydowała szerokość geograficzna). Liczby trafiają do <path>.raport.json (nie ma cichego ucięcia)."""
    maks = int(os.environ.get("MAPA_APEX_POI_MAKS", "300000"))
    maks_b = int(float(os.environ.get("MAPA_APEX_POI_MAKS_MB", "25")) * 1e6)
    rows = [dict(latE6=k[0], lonE6=k[1], **v) for k, v in sorted(extras.items())]
    liczby = {}
    for r in rows:
        liczby[str(r.get("k", "?"))] = liczby.get(str(r.get("k", "?")), 0) + 1
    razem = len(rows)

    def dl(r):
        return len(json.dumps(r, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) + 1

    suma, skrocone = 2 + sum(dl(r) for r in rows), {}
    for rodzaj, pole in POI_SKRACANE:
        if suma <= maks_b:
            break
        for r in rows:
            if r.get("k") == rodzaj and pole in r:
                suma -= dl(r)
                del r[pole]
                suma += dl(r)
                skrocone["%s.%s" % (rodzaj, pole)] = skrocone.get("%s.%s" % (rodzaj, pole), 0) + 1
    zostaje, bajty, ucieto, uciete_rodzaje = [], 2, 0, {}
    for r in sorted(rows, key=lambda r: (POI_PRIORYTET.get(r.get("k"), 3), binascii.crc32(b"%d,%d" % (r["latE6"], r["lonE6"])), r["latE6"], r["lonE6"])):
        b = dl(r)
        if len(zostaje) >= maks or bajty + b > maks_b:
            ucieto += 1
            uciete_rodzaje[str(r.get("k", "?"))] = uciete_rodzaje.get(str(r.get("k", "?")), 0) + 1
            continue
        zostaje.append(r)
        bajty += b
    zostaje.sort(key=lambda r: (r["latE6"], r["lonE6"]))
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(zostaje, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(path + ".tmp", path)
    with open(path + ".raport.json", "w", encoding="utf-8") as f:
        json.dump({"wpisow": len(zostaje), "bajty": bajty, "wedlug_rodzaju": liczby, "znalezionych": razem, "ucietych": ucieto,
                   "uciete_wedlug_rodzaju": uciete_rodzaje, "skrocone_pola": skrocone,
                   "limit_wpisow": maks, "limit_bajtow": maks_b,
                   "ostrzezenie": ("poi.json przekroczył limit aplikacji: ucięto %d z %d wpisów (zostały najważniejsze)" % (ucieto, razem)) if ucieto else ""},
                  f, ensure_ascii=False)
    return len(zostaje)


def add_poi_index(src, work, out, towns, snapshot=None):
    """Spis nazwanych miejsc (a_poi.nta) do szukania po nazwie offline; zwraca [nazwa, bajty, crc32]."""
    t0 = time.time()
    ppbf = os.path.join(work, "miejsca.pbf")
    if snapshot is None:
        run(["osmium", "tags-filter", src] + POI_FILTER + ["nwr/%s=%s" % kv for kv, _ in POI_SZUKANIE] + ["-o", ppbf, "--overwrite"])
    grid = collections.defaultdict(list)    # miejscowości w oczkach 0,1°
    for name, lat, lon, cnt in towns:
        grid[cell_of(lat, lon)].append((name, lat, lon, cnt))

    def near_town(lat, lon):
        k = cell_of(lat, lon)
        best, bd = "", POI_TOWN_M
        for dl in (-1, 0, 1):
            for do in (-1, 0, 1):
                for name, la, lo, cnt in grid.get((k[0] + dl, k[1] + do), ()):
                    d = dist_m((lat, lon), (la, lo)) / (1 + min(cnt, 20000) / 2000.0)  # większe przyciągają
                    if d < bd:
                        best, bd = name, d
        return best

    rows = []
    seen = set()
    extras = {}
    if snapshot is None:
        with subprocess.Popen(["osmium", "export", ppbf, "-f", "geojsonseq"], stdout=subprocess.PIPE, text=True,
                              bufsize=1 << 20) as p:
            for line in p.stdout:
                line = line.lstrip("\x1e")
                if not line.startswith("{"):
                    continue
                f = json.loads(line)
                tags = f.get("properties") or {}
                kind = poi_kind(tags)
                tylko_szukanie = kind is None
                if tylko_szukanie:
                    kind = search_kind(tags)
                name = (tags.get("name") or tags.get("brand") or tags.get("operator") or "").strip()
                if kind is None:
                    continue
                pt = feature_point(f.get("geometry") or {})
                if not pt:
                    continue
                extra = None if tylko_szukanie else poi_extra(tags, kind)
                if extra:
                    extras[(int(round(pt[0] * 1e6)), int(round(pt[1] * 1e6)))] = extra
                if not name:
                    continue
                key = (name, kind, round(pt[0], 3), round(pt[1], 3))   # obszar i punkt tego samego miejsca
                if key in seen:
                    continue
                seen.add(key)
                city = (tags.get("addr:city") or "").strip() or near_town(*pt)
                brand = (tags.get("brand") or "").strip()
                words = fold(" ".join(x for x in (name, brand if fold(brand) not in fold(name) else "", city) if x))
                rows.append((words, name, city, kind, int(round(pt[0] * 1e6)), int(round(pt[1] * 1e6))))
    else:
        from poi_engine import legacy_tags
        blocked_coords = set()
        for record in snapshot["records"]:
            tags = legacy_tags(record)
            kind = poi_kind(tags)
            tylko_szukanie = kind is None
            if tylko_szukanie:
                kind = search_kind(tags)
            if kind is None:
                continue
            if kind != record["category_id"]:
                raise ValueError("POI category mismatch")
            pt = (record["lat"], record["lon"])
            key = (int(round(pt[0] * 1e6)), int(round(pt[1] * 1e6)))
            extra = None if tylko_szukanie else poi_extra(tags, kind)
            # Coordinates are the legacy JSON key. Never attach one business's
            # attributes to a different colocated business; preserve both in NTA/NTT.
            if "legacy_coordinate_collision" in record.get("conflict", []):
                blocked_coords.add(key)
                extras.pop(key, None)
            elif extra and key not in blocked_coords:
                if key in extras:
                    blocked_coords.add(key)
                    extras.pop(key, None)
                else:
                    extras[key] = extra
            name = (tags.get("name") or tags.get("brand") or "").strip()
            if not name:
                continue
            city = (tags.get("addr:city") or "").strip() or near_town(*pt)
            brand = (tags.get("brand") or "").strip()
            words = fold(" ".join(x for x in (name, brand if fold(brand) not in fold(name) else "", city) if x))
            rows.append((words, name, city, kind, key[0], key[1]))
        print("POI: legacy JSON coordinate collisions omitted:", len(blocked_coords), flush=True)
    rows.sort()
    data = bytearray(struct.pack("<4sBBI", b"NTAP", ADDR_FORMAT, 0, len(rows)))
    for words, name, city, kind, lat, lon in rows:
        data += bstr(words) + bstr(name) + bstr(city) + struct.pack("<Bii", kind, lat, lon)
    with open(os.path.join(out, "a_poi.nta"), "wb") as f:
        f.write(data)
    if os.environ.get("MAPA_APEX_POI"):   # tylko dla paczki Apex; mapa na ekran zostaje bez zmian
        write_poi_extras(extras, os.environ["MAPA_APEX_POI"])
    if snapshot is None:
        os.remove(ppbf)
    print("miejsca z nazwą: %d, %.1f MB (%.0f s)" % (len(rows), len(data) / 1e6, time.time() - t0), flush=True)
    return ["a_poi.nta", len(data), binascii.crc32(bytes(data))]


def add_snapshot_points(snapshot, cell, reserved_point_ids=()):
    """Use the same canonical set and enabled category policy for native NTT points."""
    from poi_engine import legacy_tags, legacy_ids
    active = []
    for record in snapshot["records"]:
        kind = poi_kind(legacy_tags(record))
        if kind is not None:
            if kind != record["category_id"]:
                raise ValueError("POI category mismatch")
            active.append(record)
    ids = legacy_ids(active, reserved_point_ids)
    for record in active:
        lat, lon = record["lat"], record["lon"]
        name = record.get("name") or record.get("brand") or ""
        cell(cell_of(lat, lon)).add_point(ids[record["poi_id"]], lat, lon,
                                            record["category_id"], 0, name, 0)
    return len(active)


def build(pbf, out, bbox=None):
    global _DISK
    if os.environ.get("APEX_GRAPH2_NONROUTING") != "1": raise RuntimeError("isolated Graph2 nonrouting entry required")
    from cellstore import Store
    _DISK=Store()
    # Opt-in candidate input, no changes to default map generation.
    snapshot = None
    if os.environ.get("MAPA_POI_SNAPSHOT"):
        if bbox:
            raise ValueError("POI snapshot must be bound to the exact already extracted PBF")
        from poi_engine import load_for_pbf
        snapshot = load_for_pbf(os.environ["MAPA_POI_SNAPSHOT"], pbf)
        if os.path.exists(out):
            raise ValueError("POI candidate output must be a new directory")
    t0 = time.time()
    os.makedirs(out, exist_ok=True)
    work = os.path.join(out, "_praca")
    os.makedirs(work, exist_ok=True)
    src = pbf
    if bbox:
        src = os.path.join(work, "wycinek.pbf")
        run(["osmium", "extract", "-b", bbox, pbf, "-o", src, "--overwrite", "-s", "smart"])
    roads = os.path.join(work, "drogi.pbf")
    run(["osmium", "tags-filter", src, "w/highway=" + ROAD_FILTER, "r/type=enforcement,restriction"] + NODE_FILTER +
        ["-o", roads, "--overwrite"])

    # 1. węzły używane przez >= 2 drogi = skrzyżowania (sort -n | uniq -d)
    refs = os.path.join(work, "wezly.txt")
    junction_file = os.path.join(work, "skrzyzowania.txt")
    print("+ osmium cat (drogi) | refs ->", refs, flush=True)
    way_refs = {}
    with open(refs, "w") as rf, subprocess.Popen(["osmium", "cat", roads, "-t", "way", "-f", "opl"],
                                                 stdout=subprocess.PIPE, text=True, bufsize=1 << 20) as p:
        for line in p.stdout:
            a = line.split(" N", 1)
            if len(a) < 2:
                continue
            nodes = a[1].strip()
            if not nodes:
                continue
            ids = nodes.replace("n", "").split(",")
            rf.write("\n".join(ids) + "\n")
            # endpoints count double: a road that ends on another road is a junction
            rf.write(ids[0] + "\n" + ids[-1] + "\n")
    env = dict(os.environ, LC_ALL="C")
    with open(junction_file, "w") as jf:
        p1 = subprocess.Popen(["sort", "-n", "-S", "128M", "-T", work, refs], stdout=subprocess.PIPE, env=env)
        run(["uniq", "-d"], stdin=p1.stdout, stdout=jf)
        p1.wait()
    junctions = set()
    with open(junction_file) as jf:
        for line in jf:
            junctions.add(int(line))
    os.remove(refs)
    print("skrzyżowań: %d (%.0f s)" % (len(junctions), time.time() - t0), flush=True)

    # 2. odcinkowe pomiary: relacje enforcement z from/to
    sections = {}  # node id -> (kind, limit, pair)
    beta_audit = collections.Counter()
    rc_route_examples = []
    restrictions = []  # (węzeł, droga_z, droga_do, rodzaj) – zakazy skrętu dla grafu tras
    pair_no = 0
    with subprocess.Popen(["osmium", "cat", roads, "-t", "relation", "-f", "opl"], stdout=subprocess.PIPE,
                          text=True) as p:
        for line in p.stdout:
            tags, members = {}, {}
            for part in line.split(" "):
                if part.startswith("T"):
                    for kv in part[1:].split(","):
                        if "=" in kv:
                            k, v = kv.split("=", 1)
                            tags[k] = v.replace("%20", " ")
                elif part.startswith("M"):
                    for m in part[1:].strip().split(","):
                        if "@" in m:
                            ref, role = m.split("@", 1)
                            members.setdefault(role, []).append(ref)
            if tags.get("type") == "restriction":
                r = restriction_of(tags, members)
                if beta_enabled():
                    beta_audit['restriction_total'] += 1
                    from rc_semantics import classify
                    reason = classify(tags, members)
                    beta_audit['restriction_reason:' + reason] += 1
                    if (not r or reason != 'shared_node_candidate') and len(rc_route_examples) < 500:
                        rc_route_examples.append({'relation': line.split(' ', 1)[0], 'reason': reason, 'parsed': bool(r), 'members': members, 'tags': {k: v for k, v in tags.items() if k.startswith('restriction') or k == 'except'}})
                    if not r: beta_audit['restriction_not_encoded'] += 1
                    if any(x.startswith('w') for x in members.get('via', [])): beta_audit['restriction_via_way'] += 1
                    if any(x in tags for x in ('restriction:motorcar','restriction:motorcycle','except','restriction:conditional')): beta_audit['restriction_vehicle_or_conditional'] += 1
                if r:
                    restrictions.append(r)
                continue
            if tags.get("type") != "enforcement":
                continue
            # Tylko odcinkowe. enforcement=maxspeed to w OSM zwykły fotoradar (relacja: device + from/to,
            # ok. 100–200 m przed nim) – liczony jako odcinek dawał „ODCINKOWY POMIAR” przy stałym fotoradarze
            # (Adrian 8.11, 18:45 i 18:53). Jego urządzenie i tak jest węzłem highway=speed_camera.
            if tags.get("enforcement") not in ("average_speed", "section_control"):
                continue
            fr, to = members.get("from", []), members.get("to", [])
            if not fr or not to or not fr[0].startswith("n") or not to[0].startswith("n"):
                continue
            pair_no += 1
            limit = parse_maxspeed(tags.get("maxspeed"))
            sections[int(fr[0][1:])] = (P_SECTION_START, limit, pair_no)
            sections[int(to[0][1:])] = (P_SECTION_END, limit, pair_no)
    section_pts = {}
    if sections:
        ids = os.path.join(work, "odcinki-wezly.txt")
        with open(ids, "w") as f:
            f.write("\n".join("n%d" % n for n in sections) + "\n")
        secpbf = os.path.join(work, "odcinki.pbf")
        # kod 1 = część punktów odcinka leży poza obszarem pliku (np. odcinek na granicy wycinka);
        # takie odcinki odpadną niżej, bo nie mają obu końców
        print("+ osmium getid (odcinki)", flush=True)
        rc = subprocess.run(["osmium", "getid", src, "-i", ids, "-o", secpbf, "--overwrite"]).returncode
        if rc not in (0, 1):
            raise RuntimeError("osmium getid: kod %d" % rc)
        with subprocess.Popen(["osmium", "cat", secpbf, "-t", "node", "-f", "opl"], stdout=subprocess.PIPE,
                              text=True) as p:
            for line in p.stdout:
                a = line.split(" ")
                nid = int(a[0][1:])
                x = y = None
                for part in a:
                    if part.startswith("x"):
                        x = float(part[1:])
                    elif part.startswith("y"):
                        y = float(part[1:])
                if x is not None and y is not None:
                    section_pts[nid] = (y, x)
    print("odcinkowych pomiarów: %d" % pair_no, flush=True)

    # 3. geometria (osmium export) + numery węzłów (opl) złączone po id drogi
    cells = work_map()

    def cell(key):
        c = cells.get(key)
        if c is None:
            c = cells[key] = Cell(key)
        return c

    opl = subprocess.Popen(["osmium", "cat", roads, "-t", "way", "-f", "opl"], stdout=subprocess.PIPE, text=True,
                           bufsize=1 << 20)
    exp = subprocess.Popen(["osmium", "export", roads, "-f", "geojsonseq", "--add-unique-id=type_id"],
                           stdout=subprocess.PIPE, text=True, bufsize=1 << 20)
    lod = Lod()
    signs = Signs()
    opl_line = None
    nways = npts = npoints = nsignals = 0
    barrier_nodes = set()
    reserved_point_ids = set()
    edges_tmp = os.path.join(work, "krawedzie.bin")
    etmp = open(edges_tmp, "wb")
    nedges = 0
    for line in exp.stdout:
        line = line.lstrip("\x1e")
        if not line.startswith("{"):
            continue
        f = json.loads(line)
        fid, geom, tags = f.get("id", ""), f.get("geometry") or {}, f.get("properties") or {}
        if fid.startswith("n") and geom.get("type") == "Point":
            lon, lat = geom["coordinates"]
            nid = int(fid[1:])
            if nid in sections:
                continue  # dodane niżej z relacji
            if tags.get("highway") == "motorway_junction":
                signs.exit(lat, lon, tags.get("ref") or "", tags.get("name") or "")
                continue
            if tags.get("highway") == "speed_camera":
                cell(cell_of(lat, lon)).add_point(nid, lat, lon, P_CAMERA, parse_maxspeed(tags.get("maxspeed")),
                                                  "", 0)
                reserved_point_ids.add(nid & 0xffffffff)
                npoints += 1
                continue
            if tags.get("highway") == "traffic_signals" or tags.get("crossing") == "traffic_signals":
                cell(cell_of(lat, lon)).add_point(nid, lat, lon, P_SIGNALS, 0, "", 0)
                npoints += 1
                nsignals += 1
                reserved_point_ids.add(nid & 0xffffffff)
                continue
            if SZLABANY and tags.get("barrier") in BARIERY:
                barrier_nodes.add(nid)
                continue
            if snapshot is None:
                for (k, v), kind in POI_TAGS:
                    if tags.get(k) == v:
                        name = tags.get("name") or tags.get("brand") or tags.get("operator") or ""
                        cell(cell_of(lat, lon)).add_point(nid, lat, lon, kind, 0, name, 0)
                        npoints += 1
                        break
            continue
        if not fid.startswith("w") or geom.get("type") != "LineString":
            continue
        wid = int(fid[1:])
        hw = tags.get("highway")
        cls = CLASSES.get(hw)
        if not cls:
            continue
        if hw == "service" and tags.get("service") in SKIP_SERVICE:
            continue
        acc = access_of(tags)
        if beta_enabled():
            if 'motorcycle' in tags or 'motorcar' in tags:
                beta_audit['vehicle_specific_access'] += 1
                from rc_semantics import access
                moto, car = access(tags, 'motorcycle'), access(tags, 'motorcar')
                if moto != car:
                    beta_audit['access_disagreement:' + moto + ':' + car] += 1
                    if len(rc_route_examples) < 500:
                        rc_route_examples.append({'way': wid, 'reason': 'access_disagreement', 'motorcycle': moto, 'motorcar': car})
            if any(k.endswith(':conditional') and ('access' in k or 'vehicle' in k or 'motor' in k) for k in tags): beta_audit['conditional_access'] += 1
            if not tags.get('surface'): beta_audit['surface_unknown'] += 1
            if tags.get('oneway') == '-1': beta_audit['reverse_oneway'] += 1
        if acc in ("no", "private", "agricultural", "forestry", "delivery", "customers") and \
                tags.get("motorcycle") not in ("yes", "designated"):
            continue
        # numery węzłów tej drogi (strumień opl jest w tej samej kolejności id)
        refs_ids = None
        while True:
            if opl_line is None:
                opl_line = opl.stdout.readline()
                if not opl_line:
                    break
            oid = int(opl_line.split(" ", 1)[0][1:])
            if oid < wid:
                opl_line = None
                continue
            if oid == wid:
                a = opl_line.split(" N", 1)
                refs_ids = [int(x) for x in a[1].strip().replace("n", "").split(",")] if len(a) > 1 else []
                opl_line = None
            break
        coords = geom["coordinates"]
        pts = [(c[1], c[0]) for c in coords]
        if len(pts) < 2:
            continue
        juncs = []
        if refs_ids and len(refs_ids) == len(pts):
            for i, nid in enumerate(refs_ids):
                if nid in junctions or i == 0 or i == len(refs_ids) - 1:
                    juncs.append((i, nid))
        flags = 0
        oneway = tags.get("oneway")
        if tags.get("junction") in ("roundabout", "circular"):
            flags |= F_ROUNDABOUT
            if oneway != "no":
                flags |= F_ONEWAY
        if oneway in ("yes", "1", "true") or hw in ("motorway", "motorway_link") and oneway != "no":
            flags |= F_ONEWAY
        if oneway == "-1":
            pts.reverse()
            juncs = [(len(pts) - 1 - i, n) for i, n in juncs]
            if beta_enabled():
                juncs.sort()
                if refs_ids:
                    refs_ids.reverse()
            flags |= F_ONEWAY
        surf = tags.get("surface", "")
        if surf.split(":")[0] in UNPAVED or hw == "track" and surf not in ("asphalt", "paved", "concrete") \
                or tags.get("tracktype") in ("grade3", "grade4", "grade5"):
            flags |= F_UNPAVED
        if tags.get("toll") not in (None, "no"):
            flags |= F_TOLL
        if tags.get("tunnel") not in (None, "no"):
            flags |= F_TUNNEL
        if tags.get("bridge") not in (None, "no"):
            flags |= F_BRIDGE
        if tags.get("lit") == "yes":
            flags |= F_LIT
        limit = parse_maxspeed(tags.get("maxspeed"))
        limit_back = parse_maxspeed(tags.get("maxspeed:backward")) if tags.get("maxspeed:backward") else 0
        if tags.get("maxspeed:forward"):
            limit = parse_maxspeed(tags.get("maxspeed:forward"))
        if beta_enabled():
            limit, limit_back = directional_limits(tags)
        name = tags.get("name") or ""
        ref = tags.get("ref") or ""
        if len(juncs) > 0xFFFF or len(pts) > 0xFFFF:
            continue
        for key in way_cells(pts):
            cell(key).add_way(wid, cls, flags, limit, limit_back, name, ref, pts, juncs)
        lod.way(cls, name, ref, pts)
        fwd = (tags.get("turn:lanes:forward") or tags.get("turn:lanes") or "",
               tags.get("destination:forward") or tags.get("destination") or "",
               tags.get("destination:ref:forward") or tags.get("destination:ref") or "")
        bwd = (tags.get("turn:lanes:backward") or "", tags.get("destination:backward") or "",
               tags.get("destination:ref:backward") or "")
        # kierunek jazdy po jednokierunkowej (True = zgodnie z tagami „forward”, False = oneway=-1), None = dwukierunkowa
        one = False if oneway == "-1" else (True if (oneway in ("yes", "1", "true") or hw in ("motorway", "motorway_link") and oneway != "no") else None)
        fwd += (lane_count(tags, True, one), tags.get("destination:lanes:forward") or tags.get("destination:lanes") or "", (ref or "")[:60])
        bwd += (lane_count(tags, False, one), tags.get("destination:lanes:backward") or "", (ref or "")[:60])
        if oneway == "-1":
            fwd, bwd = bwd, fwd   # punkty drogi są już odwrócone
        signs.sign(pts[-1][0], pts[-1][1], wid, 0, *fwd)
        signs.sign(pts[0][0], pts[0][1], wid, 1, *bwd)
        if False:  # no legacy NTG1 work in Graph2 nonrouting build
            bidx = [i for i, rid in enumerate(refs_ids) if rid in barrier_nodes] if barrier_nodes else None
            nedges += graph_edges(etmp, wid, cls, flags, tags, limit, limit_back, pts, juncs, bidx)
        nways += 1
        npts += len(pts)
        if nways % 100000 == 0:
            print("dróg: %d, punktów dróg: %d (%.0f s)" % (nways, npts, time.time() - t0), flush=True)
    exp.wait()
    opl.kill()
    etmp.close()
    for nid, (kind, limit, pair) in sections.items():
        if nid in section_pts:
            lat, lon = section_pts[nid]
            cell(cell_of(lat, lon)).add_point(nid, lat, lon, kind, limit, "", pair)
            reserved_point_ids.add(nid & 0xffffffff)
            npoints += 1

    if snapshot is not None:
        npoints += add_snapshot_points(snapshot, cell, reserved_point_ids)

    # 4. tło dla ekranu: woda, rzeki, miejscowości; teren do mapy w stylu B
    add_background(src, work, cell, lod)
    add_terrain(src, work, cell, cells, lod)

    # 5. zapis kwadratów (pamięć po nich zwalniamy przed składaniem grafu)
    files = []
    total = 0
    lats = [k[0] for k in cells]
    lons = [k[1] for k in cells]
    for key in sorted(cells):
        name = "c_%d_%d.ntt" % key
        n, crc = cells[key].write(os.path.join(out, name))
        files.append([name, n, crc])
        total += n
    keys = list(cells)
    cells.clear()
    extra = lod.write(out)
    extra["znaki"] = signs.write(out)

    # 6. adresy do wyboru celu offline (pliki a_*.nta)
    addr, towns = add_addresses(src, work, out)
    poi = add_poi_index(src, work, out, towns, snapshot)
    addr["cells"].append(poi)
    addr["bytes"] += poi[1]

    # Graph2 was built from exact OSM separately. No NTG1 or legacy shortcuts.
    graph = {"format":1,"bytes":0,"cells":[]}
    # 8. wysokości (kafelki DEM pobiera dem.py do www/dem obok katalogu mapy)
    hs = build_heights(os.path.join(os.path.dirname(os.path.abspath(out)), "dem"), keys, out)
    if hs:
        extra["wys"] = hs
    manifest = {
        "format": FORMAT, "wersja": MAP_VERSION, "cell_deg": 1.0 / CELL, "built": time.strftime("%Y-%m-%d"),
        "source": os.path.basename(pbf), "ways": nways, "points": npoints, "bytes": total,
        "bbox": [min(lats) / CELL, min(lons) / CELL, (max(lats) + 1) / CELL, (max(lons) + 1) / CELL] if lats else None,
        "files": files, "graph": graph, "addr": addr,
    }
    manifest.update(extra)
    try:  # znacznik danych OSM: ten sam zapisuje silnik tras po imporcie grafu (dane/graf-znacznik.json)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import znacznik
        manifest["osm"] = znacznik.z_otoczenia(pbf)
    except Exception as e:  # noqa: BLE001 - mapa bez znacznika działa jak dotąd
        print("znacznik danych: BŁĄD %s" % e, flush=True)
    with open(os.path.join(out, "manifest.json"), "w") as f:
        json.dump(manifest, f)
    for name in os.listdir(work):
        os.remove(os.path.join(work, name))
    os.rmdir(work)
    print("gotowe: %d kwadratów, %d dróg, %d punktów (sygnalizacja %d), %.1f MB, %.0f s" %
          (len(files), nways, npoints, nsignals, total / 1e6, time.time() - t0), flush=True)
    _DISK.close()
    _DISK=None
    return manifest


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--wersja":
        print(MAP_VERSION)
        return
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(2)
    bbox = None
    if "--bbox" in sys.argv:
        bbox = sys.argv[sys.argv.index("--bbox") + 1]
    build(sys.argv[1], sys.argv[2], bbox)


if __name__ == "__main__":
    main()
