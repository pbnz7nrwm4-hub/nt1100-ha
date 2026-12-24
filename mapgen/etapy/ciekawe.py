"""Etap 10 „ciekawe”: obiekty ciekawe z OSM (osmium tags-filter BEZ wayside_cross/wayside_shrine, decyzja Adriana 1.12),
`apex-dodatki.py` (poi.json z poi-extra.json rdzenia, ciekawe.json z miejsca.json), potem filtr ciekawych (dawny
mapgen/ciekawe_filtr.py): krzyże, kapliczki, figury i ruiny inne niż zamki/dwory/pałace poza listą (wykluczone do evidence/)."""
import json
import os
import re
import shutil
import sys

try:
    from . import _wspolne as W
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import _wspolne as W

NAZWA = "Ciekawe miejsca"
OCZEKIWANE_S = 600
FILTR_CIEKAWE = ["nwr/tourism=viewpoint,museum,attraction", "nwr/mountain_pass=yes", "nwr/natural=saddle,waterfall,cave_entrance,peak",
                 "nwr/waterway=waterfall", "nwr/historic=castle,manor,palace,fort,ruins", "nwr/castle_type", "nwr/heritage",
                 "nwr/heritage:operator", "nwr/man_made=lighthouse,tower"]
REGION = "Polska GRAPH2 LAB"
KRZ = re.compile(r"^(krzy[zż]|kapliczk|figur|pomnik krzy|przydro[zż]n|kaplic)", re.I)
KRZ_OK = re.compile(r"wzg[oó]rze|g[oó]ra|krzy[zż]ne", re.I)
RUIN = re.compile(r"ruin", re.I)
OK_RUIN = re.compile(r"zam(ek|ku|k)|dw[oó]r|pa[lł]ac|fort|twierdz|strażnic|strazic|baszt|wie[zż]", re.I)


def wejscia(ctx):
    return W.wejscia_wspolne(ctx, zalezy_od=("osm", "dem_wikipedia", "kafle", "rdzen"),
                             kod=("bin-pomocnicze/apex-dodatki.py", "bin-pomocnicze/ciekawe_kuracja.py"),
                             filtr=FILTR_CIEKAWE, region=REGION)


def filtruj_ciekawe(wiersze):
    """(zostaje, usunięte) – reguły dawnego ciekawe_filtr.py bez zmian."""
    if not isinstance(wiersze, list):
        raise W.blad("ciekawe.json: oczekiwano listy")
    keep, drop = [], []
    for r in wiersze:
        n = r.get("n", "") or ""
        if KRZ.search(n) and not KRZ_OK.search(n):
            drop.append(r)
        elif RUIN.search(n) and not OK_RUIN.search(n):
            drop.append(r)
        else:
            keep.append(r)
    return keep, drop


def filtruj_plik(sciezka, wykluczone):
    with open(sciezka, encoding="utf-8") as f:
        keep, drop = filtruj_ciekawe(json.load(f))
    with open(sciezka + ".tmp", "w", encoding="utf-8") as f:
        json.dump(keep, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(sciezka + ".tmp", sciezka)
    W.zapisz_json(wykluczone, [{"n": r.get("n"), "k": r.get("k") or r.get("g"), "lat": r.get("lat"), "lon": r.get("lon")} for r in drop], wciecie=1)
    return len(keep), len(drop)


def wykonaj(ctx):
    W.usun_przebieg(ctx, "ciekawe")
    for n in ("ciekawe-osm.pbf", "ciekawe-osm.jsonl", "offline-map/ciekawe.json", "offline-map/ciekawe.json.tmp", "offline-map/poi.json",
              "offline-map/miejsca-poi.json", "evidence/map-report.json", "evidence/ciekawe-wykluczone.json",
              "evidence/wikipedia-places.json", "evidence/wiki-cache.sha256", "evidence/wikidata-cache.sha256"):
        W.usun(ctx, W.p(ctx, n))
    pbf = W.pbf(ctx)
    for n in ("offline-map/manifest.json", "offline-map/core/manifest.json", "poi-extra.json", "miejsca.json"):
        if not os.path.isfile(W.p(ctx, n)):
            raise W.blad("brak %s: najpierw wcześniejsze etapy" % n)
    binp = W.przygotuj_bin(ctx)
    env = W.srodowisko(ctx)
    W.wymagaj("osmium", env)
    ctx.szczegol("ciekawe: osmium tags-filter + export")
    W.sh(ctx, ["osmium", "tags-filter", pbf] + FILTR_CIEKAWE + ["-o", W.p(ctx, "ciekawe-osm.pbf"), "--overwrite"], env=env, dlugo=True)
    W.sh(ctx, ["osmium", "export", W.p(ctx, "ciekawe-osm.pbf"), "-f", "geojsonseq", "-o", W.p(ctx, "ciekawe-osm.jsonl"), "--overwrite"],
         env=env, dlugo=True)
    ctx.szczegol("ciekawe: apex-dodatki.py")
    W.sh(ctx, [W.py(), "-B", os.path.join(binp, "apex-dodatki.py"), W.p(ctx, "offline-map"), "--poi", W.p(ctx, "poi-extra.json"),
               "--miejsca", W.p(ctx, "miejsca.json"), "--region", REGION, "--pbf", pbf, "--kafle", W.p(ctx, "evidence", "vector-layers.json"),
               "--raport", W.p(ctx, "evidence", "map-report.json"), "--osm-ciekawe", W.p(ctx, "ciekawe-osm.jsonl"), "--pbf-kr", pbf,
               "--wikidata-cache", W.p(ctx, "wikidata-cache.json")], env=env, cwd=os.fspath(ctx.praca), dlugo=True)
    cj = W.p(ctx, "offline-map", "ciekawe.json")
    if not os.path.isfile(cj) or not os.path.isfile(W.p(ctx, "offline-map", "poi.json")):
        raise W.blad("apex-dodatki.py nie zapisał ciekawe.json albo poi.json")
    zostaje, usunieto = filtruj_plik(cj, W.p(ctx, "evidence", "ciekawe-wykluczone.json"))
    ctx.log("ciekawe: zostaje %d, usunięto %d (krzyże, kapliczki, figury, ruiny inne niż zamki)" % (zostaje, usunieto))
    if zostaje == 0:
        raise W.blad("ciekawe.json pusty po filtrze")
    shutil.copyfile(W.p(ctx, "miejsca.json"), W.p(ctx, "evidence", "wikipedia-places.json"))
    for n in ("wiki-cache.json", "wikidata-cache.json"):
        if os.path.isfile(W.p(ctx, n)) and os.path.getsize(W.p(ctx, n)) > 0:
            with open(W.p(ctx, "evidence", n.replace(".json", ".sha256")), "w") as f:
                f.write("%s  %s\n" % (W.sha256_pliku(W.p(ctx, n)), n))
    bez_opisu = sum(1 for r in W.czytaj_json(cj) if not r.get("t"))
    W.zapisz_przebieg(ctx, "ciekawe")
    return {"szczegol": "%d ciekawych (usunięto %d), bez opisu %d" % (zostaje, usunieto, bez_opisu),
            "ciekawe": zostaje, "usunieto_filtrem": usunieto, "bez_opisu": bez_opisu}
