#!/usr/bin/env python3
"""Dodatki do paczki mapy Apex: poi.json (adres i podtyp miejsc), ciekawe.json (Wikipedia), opis w manifest.json.

    apex-dodatki.py KATALOG_PACZKI [--poi apex-poi.json] [--miejsca miejsca.json] [--region "Polska"]
                    [--bbox S,W,N,E | --pbf region.osm.pbf] [--grupy zamki,muzea | -] [--osm-ciekawe plik.jsonl --osm-grupy atrakcje,krzyze] [--raport raport.json] [--kafle liczby.json] [--czasy '{"kafle":120}']

--bbox / --pbf przycinają ciekawe miejsca do obszaru paczki (--pbf: prostokąt z nagłówka pliku, `osmium fileinfo`);
bez żadnego z nich ciekawe miejsca nie są przycinane (cała mapa, np. Polska).
--grupy ogranicza ciekawe miejsca do wybranych grup („-” = bez ciekawych); limit wpisów MAPA_APEX_CIEKAWE_MAKS (domyślnie 20000): przy
przekroczeniu zostają miejsca z najdłuższym artykułem, a w raporcie jest ostrzeżenie (żadnego cichego ucięcia).
--osm-ciekawe + --osm-grupy dokładają ciekawe miejsca wprost z OSM (geojsonseq z `osmium export`): `atrakcje` = tourism=attraction
i historic=ruins, `krzyze` = historic=wayside_cross (bez opisu z Wikipedii; przy limicie odpadają jako pierwsze).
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


def srodek(g):
    """Środek geometrii GeoJSON (Point, linia, wielokąt: średnia wierzchołków pierwszego pierścienia) jako (lat, lon) albo None."""
    t, c = g.get("type"), g.get("coordinates")
    if not c: return None
    if t == "Point": return (c[1], c[0])
    if t == "LineString": pts = c
    elif t == "Polygon": pts = c[0]
    elif t == "MultiPolygon": pts = c[0][0]
    else: return None
    if t != "LineString" and len(pts) > 1 and pts[0] == pts[-1]: pts = pts[:-1]      # bez powtórzonego punktu zamykającego
    if not pts: return None
    return (sum(p[1] for p in pts) / len(pts), sum(p[0] for p in pts) / len(pts))


def ciekawe_osm(sciezka, grupy):
    """Ciekawe miejsca z OSM dla grup z `grupy` (atrakcje, krzyze); wiersze jak w ciekawe(): n, lat, lon, k, t."""
    out = []
    with open(sciezka, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip().lstrip("\x1e")
            if not ln: continue
            try:
                ft = json.loads(ln)
            except ValueError:
                continue
            p, g = ft.get("properties") or {}, ft.get("geometry") or {}
            if p.get("historic") == "wayside_cross":
                k, nazwa = "krzyze", (p.get("name:pl") or p.get("name") or "Krzyż przydrożny")
            elif p.get("tourism") == "attraction":
                k, nazwa = "atrakcje", (p.get("name:pl") or p.get("name") or "Atrakcja")
            elif p.get("historic") == "ruins":
                k, nazwa = "atrakcje", (p.get("name:pl") or p.get("name") or "Ruiny")
            else:
                continue
            if k not in grupy: continue
            c = srodek(g)
            if c is None: continue
            out.append({"n": str(nazwa)[:150], "lat": round(c[0], 5), "lon": round(c[1], 5), "k": k, "t": ""})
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
        if os.environ.get("MAPA_APEX_KURACJA") == "1":
            # kuracja „Ciekawe” (docs/apex-360/PROJEKT-ciekawe-kuracja.md): ciekawe.json tylko z wyjątkami, reszta do miejsca-poi.json
            import ciekawe_kuracja
            wyj, poi_rows, rk = ciekawe_kuracja.zbuduj(wszystkie, arg("--osm-ciekawe"), arg("--pbf-kr"), arg("--wikidata-cache") or os.path.join(pack, "..", "wikidata-cache.json"),
                                                       os.path.dirname(os.path.abspath(pack)), bbox, wikidata=os.environ.get("MAPA_APEX_WIKIDATA", "1") != "0",
                                                       wykluczenia=os.environ.get("MAPA_APEX_CIEKAWE_WYKLUCZENIA", ""))
            raport["ciekawe"] = rk
            if wyj:
                with open(os.path.join(pack, "ciekawe.json"), "w", encoding="utf-8") as f:
                    json.dump(wyj, f, ensure_ascii=False, separators=(",", ":"))
            if poi_rows:
                with open(os.path.join(pack, "miejsca-poi.json"), "w", encoding="utf-8") as f:
                    json.dump(poi_rows, f, ensure_ascii=False, separators=(",", ":"))
            print("apex: kuracja: ciekawe.json %d wpisów, miejsca-poi.json %d wpisów" % (len(wyj), len(poi_rows)))
        else:
            rows = ciekawe(wszystkie, bbox, grupy)
            osm_grupy = set(x for x in arg("--osm-grupy").split(",") if x) if arg("--osm-ciekawe") else set()
            if osm_grupy and os.path.isfile(arg("--osm-ciekawe")):
                rows += ciekawe_osm(arg("--osm-ciekawe"), osm_grupy)
            wg = {}
            for r in rows:
                wg[r["k"]] = wg.get(r["k"], 0) + 1
            maks = int(os.environ.get("MAPA_APEX_CIEKAWE_MAKS", "80000" if osm_grupy else "20000"))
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
