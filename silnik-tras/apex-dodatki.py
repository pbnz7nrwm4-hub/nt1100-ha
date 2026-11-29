#!/usr/bin/env python3
"""Dodatki do paczki mapy Apex: poi.json (adres i podtyp miejsc), ciekawe.json (Wikipedia), opis w manifest.json.

    apex-dodatki.py KATALOG_PACZKI [--poi apex-poi.json] [--miejsca miejsca.json] [--region "Polska"]
                    [--bbox S,W,N,E | --pbf region.osm.pbf]

--bbox / --pbf przycinają ciekawe miejsca do obszaru paczki (--pbf: prostokąt z nagłówka pliku, `osmium fileinfo`);
bez żadnego z nich ciekawe miejsca nie są przycinane (cała mapa, np. Polska).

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


def ciekawe(miejsca, bbox=None):
    """Z miejsca.json dodatku ({"miejsca": [{n, g, lat, lon, t, o}]}) lista dla Apex: n, lat, lon, k, t (opis), w (adres)."""
    out = []
    for m in miejsca:
        try:
            lat, lon = float(m["lat"]), float(m["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        if bbox and not (bbox[0] <= lat <= bbox[2] and bbox[1] <= lon <= bbox[3]):
            continue   # poza obszarem paczki
        name = str(m.get("n") or "").strip()
        if not name:
            continue
        row = {"n": name[:150], "lat": round(lat, 5), "lon": round(lon, 5), "k": str(m.get("g") or ""),
               "t": str(m.get("o") or "")[:200]}
        title = str(m.get("t") or "").strip()
        if title:
            row["w"] = "https://pl.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))
        out.append(row)
    return out


def main():
    pack = sys.argv[1]
    poi, miejsca, region = arg("--poi"), arg("--miejsca"), arg("--region")
    bbox = parse_bbox(arg("--bbox")) if arg("--bbox") else (bbox_z_pbf(arg("--pbf")) if arg("--pbf") else None)
    if poi and os.path.isfile(poi):
        shutil.copyfile(poi, os.path.join(pack, "poi.json"))
        print("apex: poi.json %d B" % os.path.getsize(poi))
    if miejsca and os.path.isfile(miejsca):
        with open(miejsca, encoding="utf-8") as f:
            wszystkie = json.load(f).get("miejsca") or []
        rows = ciekawe(wszystkie, bbox)
        if bbox:
            print("apex: ciekawe miejsca w obszarze %s: %d z %d" % (",".join("%g" % x for x in bbox), len(rows), len(wszystkie)))
        if rows:
            with open(os.path.join(pack, "ciekawe.json"), "w", encoding="utf-8") as f:
                json.dump(rows, f, ensure_ascii=False, separators=(",", ":"))
            print("apex: ciekawe.json %d miejsc" % len(rows))
    path = os.path.join(pack, "manifest.json")
    with open(path, encoding="utf-8") as f:
        manifest = json.load(f)
    manifest["built"] = time.strftime("%Y-%m-%d")
    if region:
        manifest["region"] = region
    with open(path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, separators=(",", ":"))


if __name__ == "__main__":
    main()
