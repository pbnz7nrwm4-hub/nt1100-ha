#!/usr/bin/env python3
"""Comiesięczne odświeżenie „Ciekawe” (projekt kuracji): przelicza ciekawe.json z OSM, Wikidata i rejestru zabytków, porównuje z poprzednim miesiącem,
robi raport różnic (z alarmem przy zmianie > 20%) i próbną paczkę. NICZEGO NIE PUBLIKUJE.

    ciekawe_miesiecznie.py KATALOG_STANU PBF MIEJSCA.json [MAP.zip]

KATALOG_STANU zachowuje się między budowami: wykluczenia.json (ręcznie wykluczone miejsca: [{"n":..,"lat":..,"lon":..}]), wikidata-cache.json,
ciekawe-poprzedni.json (stan z ostatniego uruchomienia), raporty/RRRR-MM.md, probka/ (ciekawe.json, miejsca-poi.json, raport.json, map-probna.zip).
Z MAP.zip (ostatnia zbudowana paczka) powstaje map-probna.zip: kopia z podmienionym ciekawe.json i dodanym miejsca-poi.json (kafle nie są liczone ponownie).
"""
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile

import ciekawe_kuracja
import ciekawe_porownaj

FILTR_OSM = ["nwr/tourism=viewpoint,museum,attraction", "nwr/mountain_pass=yes", "nwr/natural=saddle,waterfall,cave_entrance,peak", "nwr/waterway=waterfall",
             "nwr/historic=castle,manor,palace,fort,ruins,wayside_cross,wayside_shrine", "nwr/castle_type", "nwr/heritage", "nwr/heritage:operator",
             "nwr/man_made=lighthouse,tower"]


def wczytaj(p, domyslnie):
    try:
        return json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return domyslnie


def podmien_w_zip(zrodlo, cel, pliki):
    """Kopia zip bez ponownego liczenia kafli: pliki {nazwa: bajty} zastępują lub dodają wpisy; reszta kopiowana bez zmian (zip -0, jak w paczce)."""
    with zipfile.ZipFile(zrodlo) as zin, zipfile.ZipFile(cel, "w", zipfile.ZIP_STORED) as zout:
        for i in zin.infolist():
            if i.filename in pliki:
                continue
            with zin.open(i) as src, zout.open(i.filename, "w", force_zip64=True) as dst:
                shutil.copyfileobj(src, dst, 1 << 22)
        for nazwa, dane in pliki.items():
            zout.writestr(nazwa, dane)


def main(stan, pbf, miejsca_json, mapa_zip=""):
    t0 = time.time()
    os.makedirs(os.path.join(stan, "raporty"), exist_ok=True)
    probka = os.path.join(stan, "probka")
    os.makedirs(probka, exist_ok=True)
    osm_pbf, osm_jsonl = os.path.join(stan, "ciekawe-osm.pbf"), os.path.join(stan, "ciekawe-osm.jsonl")
    subprocess.run(["osmium", "tags-filter", pbf] + FILTR_OSM + ["-o", osm_pbf, "--overwrite"], check=True)
    subprocess.run(["osmium", "export", osm_pbf, "-f", "geojsonseq", "-o", osm_jsonl, "--overwrite"], check=True)
    miejsca = wczytaj(miejsca_json, {}).get("miejsca") or []
    wyj, poi, rap = ciekawe_kuracja.zbuduj(miejsca, osm_jsonl, pbf, os.path.join(stan, "wikidata-cache.json"), stan, None, True,
                                           wykluczenia=os.path.join(stan, "wykluczenia.json"))
    poprzedni = wczytaj(os.path.join(stan, "ciekawe-poprzedni.json"), [])
    txt = ciekawe_porownaj.raport(poprzedni, wyj) if poprzedni else "# Pierwsze uruchomienie: brak poprzedniego miesiąca do porównania (%d wpisów)\n" % len(wyj)
    nazwa = time.strftime("%Y-%m")
    open(os.path.join(stan, "raporty", nazwa + ".md"), "w", encoding="utf-8").write(txt)
    cj = json.dumps(wyj, ensure_ascii=False, separators=(",", ":"))
    pj = json.dumps(poi, ensure_ascii=False, separators=(",", ":"))
    open(os.path.join(probka, "ciekawe.json"), "w", encoding="utf-8").write(cj)
    open(os.path.join(probka, "miejsca-poi.json"), "w", encoding="utf-8").write(pj)
    rap["czas_s"] = round(time.time() - t0)
    rap["alarmy"] = ciekawe_porownaj.alarmy(poprzedni, wyj) if poprzedni else []
    json.dump(rap, open(os.path.join(probka, "raport.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if mapa_zip and os.path.isfile(mapa_zip):
        podmien_w_zip(mapa_zip, os.path.join(probka, "map-probna.zip"), {"ciekawe.json": cj.encode("utf-8"), "miejsca-poi.json": pj.encode("utf-8")})
    odn = os.path.join(stan, "ciekawe-poprzedni.json")
    if os.path.isfile(odn):
        shutil.copyfile(odn, odn + ".bak")      # odrzucenie próbnej paczki przywraca ten punkt odniesienia
    shutil.copyfile(os.path.join(probka, "ciekawe.json"), odn)   # stan odniesienia dla następnego miesiąca
    print(txt[:2000])
    print("alarmy:", rap["alarmy"] or "brak", "| paczka próbna (niepublikowana):", os.path.join(probka, "map-probna.zip"))


if __name__ == "__main__":
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    main(*sys.argv[1:5])
