#!/usr/bin/env python3
"""Dodatki do paczki mapy Apex: poi.json (adres i podtyp miejsc), ciekawe.json (Wikipedia), opis w manifest.json.

    apex-dodatki.py KATALOG_PACZKI [--poi apex-poi.json] [--miejsca miejsca.json] [--region "Polska"]

Brak pliku źródłowego nie jest błędem: paczka powstaje bez danego dodatku, a aplikacja zachowuje się jak dotąd.
"""
import json
import os
import shutil
import sys
import time
import urllib.parse


def arg(name):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else ""


def ciekawe(miejsca):
    """Z miejsca.json dodatku ({"miejsca": [{n, g, lat, lon, t, o}]}) lista dla Apex: n, lat, lon, k, t (opis), w (adres)."""
    out = []
    for m in miejsca:
        try:
            lat, lon = float(m["lat"]), float(m["lon"])
        except (KeyError, TypeError, ValueError):
            continue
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
    if poi and os.path.isfile(poi):
        shutil.copyfile(poi, os.path.join(pack, "poi.json"))
        print("apex: poi.json %d B" % os.path.getsize(poi))
    if miejsca and os.path.isfile(miejsca):
        with open(miejsca, encoding="utf-8") as f:
            rows = ciekawe(json.load(f).get("miejsca") or [])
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
