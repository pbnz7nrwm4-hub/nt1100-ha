#!/usr/bin/env python3
"""Dodatki do paczki mapy Apex: poi.json (adres i podtyp miejsc), ciekawe.json (Wikipedia), opis w manifest.json.

    apex-dodatki.py KATALOG_PACZKI [--poi apex-poi.json] [--miejsca miejsca.json] [--region "Polska"]
                    [--bbox S,W,N,E | --pbf region.osm.pbf] [--grupy zamki,muzea | -] [--raport raport.json] [--kafle liczby.json] [--czasy '{"kafle":120}']

--bbox / --pbf przycinają ciekawe miejsca do obszaru paczki (--pbf: prostokąt z nagłówka pliku, `osmium fileinfo`);
bez żadnego z nich ciekawe miejsca nie są przycinane (cała mapa, np. Polska).
--grupy ogranicza ciekawe miejsca do wybranych grup („-” = bez ciekawych); limit wpisów MAPA_APEX_CIEKAWE_MAKS (domyślnie 20000): przy
przekroczeniu zostają miejsca z najdłuższym artykułem, a w raporcie jest ostrzeżenie (żadnego cichego ucięcia).
--raport zapisuje raport budowy: liczby (kafle, miejsca wg rodzaju, ciekawe wg grup), rozmiary, czasy, ostrzeżenia.

Brak pliku źródłowego nie jest błędem: paczka powstaje bez danego dodatku, a aplikacja zachowuje się jak dotąd.
"""
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.parse


def arg(name):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else ""


def parse_bbox(text):
    """„S,W,N,E” -> (S, W, N, E) albo None, gdy tekst jest pusty lub zły."""
    try:
        s, w, n, e = (float(x) for x in text.split(","))
    except ValueError:
        return None
    return (s, w, n, e) if s <= n and w <= e else None


def bbox_z_pbf(pbf):
    """Prostokąt z nagłówka pliku PBF (osmium: minlon,minlat,maxlon,maxlat) jako (S, W, N, E); brak = None."""
    try:
        out = subprocess.run(["osmium", "fileinfo", "-g", "header.box", pbf], capture_output=True, text=True,
                             timeout=120).stdout.strip().strip("()")
        w, s, e, n = (float(x) for x in out.split(","))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return (s, w, n, e)


def ciekawe(miejsca, bbox=None, grupy=None):
    """Z miejsca.json dodatku ({"miejsca": [{n, g, lat, lon, t, o}]}) lista dla Apex: n, lat, lon, k, t (opis), w (adres)."""
    out = []
    for m in miejsca:
        try:
            lat, lon = float(m["lat"]), float(m["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        if bbox and not (bbox[0] <= lat <= bbox[2] and bbox[1] <= lon <= bbox[3]):
            continue   # poza obszarem paczki
        if grupy is not None and str(m.get("g") or "") not in grupy:
            continue   # grupa wyłączona w profilu
        name = str(m.get("n") or "").strip()
        if not name:
            continue
        row = {"n": name[:150], "lat": round(lat, 5), "lon": round(lon, 5), "k": str(m.get("g") or ""),
               "t": str(m.get("o") or "")[:200]}
        foto = str(m.get("z") or "").strip()
        if foto.startswith("https://"):
            row["z"] = foto[:300]   # miniatura z Wikipedii/Commons (Apex dociąga ją online)
        title = str(m.get("t") or "").strip()
        if title:
            row["w"] = "https://pl.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))
        out.append(row)
    return out


def ogranicz(rows, maks):
    """Limit wpisów: zostają miejsca z najdłuższym artykułem (pole d w źródle zniknęło w ciekawe(), więc wg długości opisu); zwraca (rows, ucięte)."""
    if len(rows) <= maks:
        return rows, 0
    zostaje = sorted(rows, key=lambda r: (-len(r.get("t") or ""), r["n"]))[:maks]
    return sorted(zostaje, key=lambda r: (r["k"], r["n"])), len(rows) - maks


def wczytaj(sciezka):
    try:
        with open(sciezka, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def main():
    pack = sys.argv[1]
    poi, miejsca, region = arg("--poi"), arg("--miejsca"), arg("--region")
    grupy_arg = arg("--grupy")
    grupy = None if not grupy_arg else (set() if grupy_arg == "-" else set(x for x in grupy_arg.split(",") if x))
    raport = {"zbudowano": time.strftime("%Y-%m-%d %H:%M:%S"), "region": region, "ostrzezenia": []}
    bbox = parse_bbox(arg("--bbox")) if arg("--bbox") else (bbox_z_pbf(arg("--pbf")) if arg("--pbf") else None)
    if poi and os.path.isfile(poi):
        shutil.copyfile(poi, os.path.join(pack, "poi.json"))
        print("apex: poi.json %d B" % os.path.getsize(poi))
        rp = wczytaj(poi + ".raport.json")
        raport["poi"] = dict(rp, bajty_pliku=os.path.getsize(poi))
        if rp.get("ostrzezenie"):
            raport["ostrzezenia"].append(rp["ostrzezenie"])
    if miejsca and os.path.isfile(miejsca):
        with open(miejsca, encoding="utf-8") as f:
            wszystkie = json.load(f).get("miejsca") or []
        rows = ciekawe(wszystkie, bbox, grupy)
        wg = {}
        for r in rows:
            wg[r["k"]] = wg.get(r["k"], 0) + 1
        maks = int(os.environ.get("MAPA_APEX_CIEKAWE_MAKS", "20000"))
        rows, ucieto = ogranicz(rows, maks)
        raport["ciekawe"] = {"wpisow": len(rows), "z_zrodla": len(wszystkie), "wedlug_grup": wg, "ucietych": ucieto,
                             "grupy": sorted(grupy) if grupy is not None else "wszystkie"}
        if ucieto:
            raport["ostrzezenia"].append("ciekawe miejsca: ucięto %d wpisów ponad limit %d (zostały te z najdłuższym opisem)" % (ucieto, maks))
        if grupy is not None and "przelecze" in grupy and not wg.get("przelecze"):
            raport["ostrzezenia"].append("grupa „przełęcze” jest włączona, ale źródło (miejsca.json z kontenera 100) jej jeszcze nie zawiera")
        if bbox:
            print("apex: ciekawe miejsca w obszarze %s: %d z %d" % (",".join("%g" % x for x in bbox), len(rows), len(wszystkie)))
        if rows:
            with open(os.path.join(pack, "ciekawe.json"), "w", encoding="utf-8") as f:
                json.dump(rows, f, ensure_ascii=False, separators=(",", ":"))
            print("apex: ciekawe.json %d miejsc" % len(rows))
    path = os.path.join(pack, "manifest.json")
    with open(path, encoding="utf-8") as f:
        manifest = json.load(f)
    if arg("--kafle"):
        raport["kafle"] = wczytaj(arg("--kafle"))
    if arg("--czasy"):
        try:
            raport["czasy_s"] = json.loads(arg("--czasy"))
        except ValueError:
            pass
    if arg("--raport"):
        with open(arg("--raport"), "w", encoding="utf-8") as f:
            json.dump(raport, f, ensure_ascii=False, indent=1)
    manifest["built"] = time.strftime("%Y-%m-%d")
    if region:
        manifest["region"] = region
    with open(path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, separators=(",", ":"))


if __name__ == "__main__":
    main()
