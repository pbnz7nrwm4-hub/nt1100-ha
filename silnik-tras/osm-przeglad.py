#!/usr/bin/env python3
"""Przegląd OSM dla Apex: ile jest w pliku .osm.pbf rzeczy, które można dołożyć do paczki mapy, żeby Adrian mógł wybrać co dołożyć.

Użycie: osm-przeglad.py PLIK.osm.pbf [WYJŚCIE.md]   (wymaga osmium-tool: `osmium tags-count`)
Wynik: tabela Markdown (kategoria, tag, liczba, co to da w aplikacji, wpływ na rozmiar paczki).
"""
import json
import subprocess
import sys

# (grupa, tag OSM, nazwa po polsku, co da w aplikacji, wpływ na rozmiar: mały/średni/duży)
KATALOG = [
    ("Przyroda", "natural=tree", "Drzewa (punkty)", "pojedyncze drzewa przy zbliżeniu", "średni"),
    ("Przyroda", "natural=tree_row", "Szpalery drzew", "aleje wzdłuż dróg", "mały"),
    ("Przyroda", "natural=peak", "Szczyty", "nazwy i wysokości szczytów", "mały"),
    ("Przyroda", "natural=spring", "Źródła", "źródła wody", "mały"),
    ("Drogi", "highway=traffic_signals", "Sygnalizacja świetlna", "światła na trasie (jest w paczce)", "mały"),
    ("Drogi", "highway=speed_camera", "Fotoradary", "ostrzeżenia (jest w paczce)", "mały"),
    ("Drogi", "highway=crossing", "Przejścia dla pieszych", "ostrzeżenie „przejście” w mieście", "średni"),
    ("Drogi", "highway=stop", "Znaki STOP", "znak i ostrzeżenie", "mały"),
    ("Drogi", "highway=give_way", "Ustąp pierwszeństwa", "znak i ostrzeżenie", "mały"),
    ("Drogi", "highway=bus_stop", "Przystanki", "przystanki (rzadko potrzebne)", "średni"),
    ("Drogi", "railway=level_crossing", "Przejazdy kolejowe", "ostrzeżenie „przejazd”", "mały"),
    ("Drogi", "barrier=gate", "Szlabany i bramy", "ograniczenia dojazdu", "mały"),
    ("Drogi", "barrier=bollard", "Słupki", "zamknięte przejazdy", "mały"),
    ("Drogi", "barrier=lift_gate", "Szlabany podnoszone", "ograniczenia dojazdu", "mały"),
    ("Drogi", "tunnel=yes", "Tunele", "oznaczenie tuneli", "mały"),
    ("Drogi", "ford=yes", "Brody", "ostrzeżenie „bród”", "mały"),
    ("Drogi", "route=ferry", "Promy", "trasy promowe", "mały"),
    ("Drogi", "maxspeed", "Ograniczenia prędkości (tag maxspeed)", "limity na drogach", "średni"),
    ("Drogi", "lanes", "Liczba pasów (tag lanes)", "pasy ruchu", "średni"),
    ("Drogi", "turn:lanes", "Pasy skrętu (turn:lanes)", "strzałki pasów przed skrzyżowaniem", "średni"),
    ("Drogi", "surface=unpaved", "Drogi gruntowe (surface=unpaved)", "unikanie gruntówek", "mały"),
    ("Drogi", "surface=gravel", "Szuter", "unikanie szutru", "mały"),
    ("Miejsca", "amenity=fuel", "Stacje paliw", "Stacja (jest w paczce)", "mały"),
    ("Miejsca", "amenity=parking", "Parkingi", "Parking (jest w paczce)", "średni"),
    ("Miejsca", "amenity=restaurant", "Restauracje", "Jedzenie (jest)", "mały"),
    ("Miejsca", "amenity=cafe", "Kawiarnie", "Jedzenie (jest)", "mały"),
    ("Miejsca", "amenity=fast_food", "Fast food", "Jedzenie (jest)", "mały"),
    ("Miejsca", "amenity=pub", "Puby", "Jedzenie/bary (brakuje)", "mały"),
    ("Miejsca", "amenity=bar", "Bary", "Jedzenie/bary (brakuje)", "mały"),
    ("Miejsca", "amenity=ice_cream", "Lodziarnie", "Jedzenie (brakuje)", "mały"),
    ("Miejsca", "amenity=charging_station", "Ładowarki", "Ładowarka (jest)", "mały"),
    ("Miejsca", "amenity=toilets", "Toalety", "szybki postój", "mały"),
    ("Miejsca", "amenity=drinking_water", "Woda pitna", "postój", "mały"),
    ("Miejsca", "amenity=pharmacy", "Apteki", "usługi", "mały"),
    ("Miejsca", "amenity=hospital", "Szpitale", "usługi", "mały"),
    ("Miejsca", "amenity=atm", "Bankomaty", "usługi", "mały"),
    ("Miejsca", "shop=motorcycle", "Sklepy motocyklowe", "Serwis moto", "mały"),
    ("Miejsca", "shop=motorcycle_repair", "Warsztaty motocyklowe", "Serwis moto", "mały"),
    ("Miejsca", "tourism=viewpoint", "Punkty widokowe", "Widoki (jest)", "mały"),
    ("Miejsca", "tourism=picnic_site", "Miejsca piknikowe", "Piknik (jest)", "mały"),
    ("Miejsca", "tourism=camp_site", "Pola namiotowe", "Nocleg", "mały"),
    ("Miejsca", "tourism=hotel", "Hotele", "Nocleg (jest)", "mały"),
    ("Miejsca", "tourism=guest_house", "Pensjonaty", "Nocleg", "mały"),
    ("Miejsca", "tourism=attraction", "Atrakcje", "Ciekawe", "mały"),
    ("Miejsca", "tourism=museum", "Muzea", "Ciekawe", "mały"),
    ("Miejsca", "historic=castle", "Zamki", "Ciekawe", "mały"),
    ("Miejsca", "historic=ruins", "Ruiny", "Ciekawe", "mały"),
    ("Miejsca", "historic=wayside_cross", "Krzyże i kapliczki przydrożne", "Ciekawe", "średni"),
    ("Miejsca", "historic=memorial", "Pomniki i tablice", "Ciekawe", "średni"),
    ("Budynki", "building", "Budynki (wszystkie)", "bryły 3D i obrysy (jest, ciężkie)", "duży"),
    ("Budynki", "building:levels", "Budynki z liczbą pięter", "wysokość brył", "duży"),
    ("Tło", "landuse=forest", "Lasy", "zieleń lasów (jest)", "średni"),
    ("Tło", "leisure=park", "Parki", "zieleń parków (jest)", "mały"),
    ("Tło", "natural=water", "Woda", "jeziora i stawy (jest)", "średni"),
]


def parsuj(tekst):
    """Wyjście `osmium tags-count`: wiersze „liczba<TAB>tag”; zwraca {tag: liczba}."""
    wynik = {}
    for w in tekst.splitlines():
        czesci = w.strip().split(None, 1)
        if len(czesci) == 2 and czesci[0].isdigit():
            wynik[czesci[1].strip()] = int(czesci[0])
    return wynik


def zlicz(plik, tagi):
    """Liczby dla listy wyrażeń tagów (jedno wywołanie osmium)."""
    p = subprocess.run(["osmium", "tags-count", plik] + tagi, capture_output=True, text=True, check=True)
    return parsuj(p.stdout)


def tabela(liczby):
    out = ["| Grupa | Co | Tag OSM | Liczba w pliku | Co da w aplikacji | Rozmiar paczki | Dołożyć? |", "|---|---|---|---|---|---|---|"]
    for g, tag, nazwa, co, rozmiar in KATALOG:
        out.append("| %s | %s | `%s` | %s | %s | %s | |" % (g, nazwa, tag, "{:,}".format(liczby.get(tag, 0)).replace(",", " "), co, rozmiar))
    return "\n".join(out)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    liczby = zlicz(sys.argv[1], [k[1] for k in KATALOG])
    md = "# Przegląd OSM dla Apex\n\nPlik: %s\n\n%s\n" % (sys.argv[1], tabela(liczby))
    if len(sys.argv) > 2:
        with open(sys.argv[2], "w", encoding="utf-8") as f:
            f.write(md)
        with open(sys.argv[2] + ".json", "w", encoding="utf-8") as f:
            json.dump(liczby, f, ensure_ascii=False, indent=1)
    print(md)
