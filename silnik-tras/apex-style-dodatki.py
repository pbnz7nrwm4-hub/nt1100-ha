#!/usr/bin/env python3
"""Dokłada do 4 stylów Apex (apex-style-*.json) warstwy z profilu map 29.11 (wybór Adriana): drogi gruntowe i tunele
(atrybuty roads: unpaved, tunnel), promy (warstwa ferry), znaki STOP/ustąp/przejazd kolejowy/bród (warstwa znaki, k),
szczyty i źródła (warstwa poi, natural, name, ele), kafle przeglądowe z0–z10 (warstwy granica: lvl 2/4 i wybrzeze, 29.11). Bez ikon (styl nie ma sprite): kółka i napisy, więc tak samo
w aplikacji i w podglądzie Stacji. Warstwy, których nie ma w paczce, MapLibre po prostu pomija.
Uruchamiać po każdym przegenerowaniu stylów z mkstyles.py (skrypt usuwa swoje stare warstwy i wstawia od nowa)."""
import json, os, sys

KAT = os.path.dirname(os.path.abspath(__file__))
KOL = {"day": dict(bg="#f6f3ec", lab="#5d5a55", halo="#ffffff", water="#4a90c8", bord="#8c6f9c", dirt="#a07a4e", peak="#7a5a3a"),
       "night": dict(bg="#1c1c1e", lab="#b9b9be", halo="#161618", water="#5aa9e6", bord="#a78bb8", dirt="#b8915f", peak="#c9a77d")}
PREFIX = "dod-"
NAPIS = {"text-font": ["Noto Sans Bold"], "text-allow-overlap": False}


def warstwy(t):
    road = {"source": "apex", "source-layer": "roads"}
    return [
        # drogi gruntowe i szuter: brązowa przerywana linia na drodze (od z12)
        dict(road, id=PREFIX+"gruntowe", type="line", minzoom=12, filter=["==", ["get", "unpaved"], 1],
             layout={"line-cap": "butt"}, paint={"line-color": t["dirt"], "line-dasharray": [2, 2],
             "line-width": ["interpolate", ["linear"], ["zoom"], 12, 1.2, 18, 5]}),
        # tunele: droga przygaszona półprzezroczystą warstwą tła
        dict(road, id=PREFIX+"tunele", type="line", minzoom=12, filter=["==", ["get", "tunnel"], 1],
             paint={"line-color": t["bg"], "line-opacity": 0.55, "line-width": ["interpolate", ["exponential", 1.6], ["zoom"], 12, 4, 18, 30]}),
        # kafle przeglądowe (MAPA_APEX_PRZEGLAD, domyślnie włączone): granica państwa, granice województw od z4, linia brzegowa; bez nich w paczce MapLibre pomija warstwy
        {"id": PREFIX+"brzeg", "type": "line", "source": "apex", "source-layer": "wybrzeze", "maxzoom": 11,
         "paint": {"line-color": t["water"], "line-width": ["interpolate", ["linear"], ["zoom"], 0, 0.8, 10, 2]}},
        {"id": PREFIX+"granica-woj", "type": "line", "source": "apex", "source-layer": "granica", "minzoom": 4, "maxzoom": 11,
         "filter": ["==", ["get", "lvl"], 4],
         "paint": {"line-color": t["bord"], "line-opacity": 0.8, "line-width": ["interpolate", ["linear"], ["zoom"], 4, 0.6, 10, 1.4], "line-dasharray": [4, 2]}},
        {"id": PREFIX+"granica-kraj", "type": "line", "source": "apex", "source-layer": "granica", "maxzoom": 11,
         "filter": ["==", ["get", "lvl"], 2],
         "paint": {"line-color": t["bord"], "line-width": ["interpolate", ["linear"], ["zoom"], 0, 1, 10, 3]}},
        {"id": PREFIX+"promy", "type": "line", "source": "apex", "source-layer": "ferry", "minzoom": 8,
         "paint": {"line-color": t["water"], "line-width": 2.5, "line-dasharray": [3, 2]}},
        {"id": PREFIX+"promy-nazwa", "type": "symbol", "source": "apex", "source-layer": "ferry", "minzoom": 12, "filter": ["has", "name"],
         "layout": dict(NAPIS, **{"symbol-placement": "line", "text-field": ["concat", "Prom ", ["get", "name"]], "text-size": 13}),
         "paint": {"text-color": t["water"], "text-halo-color": t["halo"], "text-halo-width": 2}},
        {"id": PREFIX+"znaki", "type": "circle", "source": "apex", "source-layer": "znaki", "minzoom": 15,
         "paint": {"circle-radius": ["interpolate", ["linear"], ["zoom"], 15, 6, 18, 11],
                   "circle-color": ["match", ["get", "k"], "stop", "#d0021b", "give_way", "#ffffff", "level_crossing", "#ffffff", "ford", "#2f80c8", "#888888"],
                   "circle-stroke-color": ["match", ["get", "k"], "give_way", "#d0021b", "level_crossing", "#d0021b", "#ffffff"],
                   "circle-stroke-width": 2.5}},
        {"id": PREFIX+"znaki-napis", "type": "symbol", "source": "apex", "source-layer": "znaki", "minzoom": 16,
         "layout": dict(NAPIS, **{"text-field": ["match", ["get", "k"], "stop", "STOP", "give_way", "!", "level_crossing", "X", "ford", "≈", ""],
                                  "text-size": ["match", ["get", "k"], "stop", 8, 12], "text-allow-overlap": True}),
         "paint": {"text-color": ["match", ["get", "k"], "stop", "#ffffff", "ford", "#ffffff", "#d0021b"]}},
        {"id": PREFIX+"szczyty", "type": "symbol", "source": "apex", "source-layer": "poi", "minzoom": 11,
         "filter": ["==", ["get", "natural"], "peak"],
         "layout": dict(NAPIS, **{"text-field": ["case", ["has", "ele"],
                                                 ["concat", ["get", "name"], "\n", ["to-string", ["get", "ele"]], " m"], ["get", "name"]],
                                  "text-size": 13, "text-anchor": "top", "text-offset": [0, 0.5]}),
         "paint": {"text-color": t["peak"], "text-halo-color": t["halo"], "text-halo-width": 2}},
        {"id": PREFIX+"szczyty-punkt", "type": "circle", "source": "apex", "source-layer": "poi", "minzoom": 11,
         "filter": ["==", ["get", "natural"], "peak"], "paint": {"circle-radius": 4, "circle-color": t["peak"]}},
        {"id": PREFIX+"zrodla", "type": "circle", "source": "apex", "source-layer": "poi", "minzoom": 14,
         "filter": ["==", ["get", "natural"], "spring"],
         "paint": {"circle-radius": 5, "circle-color": t["water"], "circle-stroke-color": "#ffffff", "circle-stroke-width": 1.5}},
    ]


def main():
    for mode in ("moto", "car"):
        for period in ("day", "night"):
            p = os.path.join(KAT, "apex-style-%s-%s.json" % (mode, period))
            s = json.load(open(p, encoding="utf-8"))
            L = [l for l in s["layers"] if not l["id"].startswith(PREFIX)]
            # gruntowe i tunele nad drogami (przed budynkami), reszta przed nazwami miejscowości (ostatnia warstwa)
            i_bud = next((i for i, l in enumerate(L) if l["id"] == "building"), len(L))
            nowe = warstwy(KOL[period])
            L[i_bud:i_bud] = nowe[:2]
            i_pl = next((i for i, l in enumerate(L) if l["id"] == "places"), len(L))
            L[i_pl:i_pl] = nowe[2:]
            s["layers"] = L
            with open(p, "w", encoding="utf-8") as f:
                json.dump(s, f, ensure_ascii=False, indent=1)
            print(p, len(L))


if __name__ == "__main__":
    main()
