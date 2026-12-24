"""Etap 8 „kafle”: PRG (zasób sprawdzony sumą z mapgen/operator/ZASOBY.json), `apex-build-prg.sh` (PMTiles, warstwa prg,
POI z poi-snapshot), `prepare_styles.py` (R4: granice PRG, ikony ze sprite'a), potem styl końcowy 1.0.5 (dawny
mapgen/style/STYLE-1.0.5.py, zgłoszenia z jazdy 16–17.12): tarcze numerów dróg, ukryte drogi gruntowe/ścieżki, bez znaku
give_way, większe ikony i nazwy ulic. Sprite 1.0.5 (z tarczami) jest policzony raz z assets/sprite (Pillow, ten sam kod co
STYLE-1.0.5.py) i leży w assets/sprite-1.0.5 – w budowie bez Pillow; etap sprawdza, że wejściowy sprite jest tym, z którego go policzono."""
import gzip
import hashlib
import json
import os
import shutil
import sys

try:
    from . import _wspolne as W
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import _wspolne as W

NAZWA = "Kafle, granice, style"
OCZEKIWANE_S = 4700
WARIANTY = ("moto-day", "moto-night", "car-day", "car-night")
SPRITE = ("sprite.json", "sprite.png", "sprite@2x.json", "sprite@2x.png")
LABEL_SCALE = 1.2   # nazwy ulic
ICON_SCALE = 1.3    # ikony świateł i znaków w widoku jazdy


def wejscia(ctx):
    z = W.czytaj_json(os.path.join(W.operator(ctx), "ZASOBY.json"), {})
    return W.wejscia_wspolne(ctx, zalezy_od=("osm", "poi_snapshot"),
                             kod=("legacy", "legacy-durable", "bin-pomocnicze", "patch_prep_vector.py", "patch_prep_vector_snapshot.py",
                                  "patch_prep_vector_znaki.py",
                                  "prepare_styles.py", "assets", "ZASOBY.json"),
                             prg=z.get("prg/prg-lines.geojsonseq.gz", {}).get("sha256", "brak"), glify=W.sumy_glifow(ctx),
                             drzewa_las_mb=str(W.drzewa_las_mb(ctx)),
                             apex_paralel=str(W.params(ctx).get("apex_paralel", W.APEX_PARALEL)))


# ---------------------------------------------------------------- PRG
def przygotuj_prg(ctx):
    """BASE/zasoby/prg/prg-lines.geojsonseq.gz → praca/scratch/prg.geojsonseq; obie sumy z ZASOBY.json."""
    z = W.czytaj_json(os.path.join(W.operator(ctx), "ZASOBY.json"))["prg/prg-lines.geojsonseq.gz"]
    src = W.zasoby(ctx, "prg", "prg-lines.geojsonseq.gz")
    if not os.path.isfile(src):
        raise W.blad("brak %s (zasób PRG, 57 MB; etap kontrola_wstepna kopiuje go z ~/apex-ir-mac/op-r42/prg)" % src)
    if os.path.getsize(src) != z["bytes"] or W.sha256_pliku(src) != z["sha256"]:
        raise W.blad("zasób PRG %s ma inną sumę niż w mapgen/operator/ZASOBY.json (oczekiwana %s)" % (src, z["sha256"]))
    dst = W.p(ctx, "scratch", "prg.geojsonseq")
    W.usun(ctx, dst)
    h = hashlib.sha256()
    with gzip.open(src, "rb") as a, open(dst + ".part", "wb") as b:
        for blok in iter(lambda: a.read(1 << 20), b""):
            h.update(blok)
            b.write(blok)
    if h.hexdigest() != z["rozpakowany_sha256"]:
        W.usun(ctx, dst + ".part")
        raise W.blad("rozpakowany PRG ma inną sumę niż w ZASOBY.json")
    os.replace(dst + ".part", dst)
    return dst


# ---------------------------------------------------------------- styl 1.0.5 (port STYLE-1.0.5.py bez Pillow)
def _first_ref():
    r = ["get", "ref"]
    i = ["index-of", ";", r]
    return ["slice", r, 0, ["case", [">", i, 0], i, ["length", r]]]


def _kind():
    f = _first_ref()
    return ["match", ["slice", f, 0, 1], ["A", "S"], "red", "E", "green", ["case", [">=", ["length", f], 3], "yellow", "red"]]


def scale_icon(expr, k):
    if isinstance(expr, (int, float)):
        return round(expr * k, 3)
    if isinstance(expr, list) and expr and expr[0] == "interpolate":
        return expr[:3] + [x if i % 2 == 0 else scale_icon(x, k) for i, x in enumerate(expr[3:])]
    return expr


def patch_styl(d, log, variant=""):
    """Ta sama logika co patch() w STYLE-1.0.5.py (17.12, commit 8d12f1a): nazwy warstw bez zmian."""
    for l in d["layers"]:
        i = l["id"]
        if i == "road-names" and l["type"] == "symbol":
            ly = l.setdefault("layout", {})
            pa = l.setdefault("paint", {})
            ly["text-size"] = scale_icon(ly.get("text-size", 18), LABEL_SCALE) if not isinstance(ly.get("text-size"), list) else ly["text-size"]
            if variant.endswith("day"):
                pa["text-color"] = "#1a1816"
                pa["text-halo-color"] = "#ffffff"
            pa["text-halo-width"] = 3
            pa["text-halo-blur"] = 0.5
            log.append(i + ": wiekszy tekst, obwodka 3")
            continue
        if i.startswith("road-ref-") and l["type"] == "symbol":
            ly = l.setdefault("layout", {})
            pa = l.setdefault("paint", {})
            kd = _kind()
            ly.update({"icon-image": ["concat", "shield-", kd], "icon-text-fit": "both", "icon-text-fit-padding": [1, 4, 1, 4],
                       "icon-rotation-alignment": "viewport", "text-rotation-alignment": "viewport", "icon-padding": 6,
                       "text-size": min(14, ly.get("text-size", 14)), "icon-allow-overlap": False})
            pa["text-color"] = ["case", ["==", kd, "yellow"], "#111111", "#ffffff"]
            pa["text-halo-width"] = 0
            pa.pop("text-halo-color", None)
            log.append(i + ": tarcza")
        elif i in ("beta-track", "dod-gruntowe"):
            l.setdefault("layout", {})["visibility"] = "none"
            log.append(i + ": ukryte (visibility none; id zostaje)")
        elif l.get("source-layer") == "znaki":
            f = l.get("filter")
            if isinstance(f, list) and len(f) == 3 and f[0] == "in" and isinstance(f[2], list) and f[2][:1] == ["literal"]:
                f[2] = ["literal", [x for x in f[2][1] if x != "give_way"]]
                log.append(i + ": bez give_way")
            elif isinstance(f, list) and f[:1] == ["=="]:
                pass   # warstwa i tak wyłączona (__brak__)
            elif f is not None:
                l["filter"] = ["all", f, ["!=", ["get", "k"], "give_way"]]
                log.append(i + ": bez give_way")
            if i == "dod-znaki-ikona":
                ly = l["layout"]
                ly["icon-allow-overlap"] = False        # U8: znaki nie rysują się jeden na drugim (jak w aplikacji od 1.0.15)
                ly["icon-ignore-placement"] = False
                ly["icon-size"] = scale_icon(ly["icon-size"], ICON_SCALE)
                log.append(i + ": ikony x%s" % ICON_SCALE)
        elif i in ("signals", "dod-znaki-ikona"):
            ly = l["layout"]
            ly["icon-size"] = scale_icon(ly["icon-size"], ICON_SCALE)
            log.append(i + ": ikony x%s" % ICON_SCALE)


def dodaj_trasy_e(d, log):
    """Zielona tabliczka trasy europejskiej (eref z int_ref) obok numeru krajowego: osobna warstwa nad tarczami dróg głównych."""
    ids = [l["id"] for l in d["layers"]]
    if "road-ref-e" in ids or "road-ref-trunk" not in ids:
        return
    wzor = d["layers"][ids.index("road-ref-trunk")]
    ly = dict(wzor["layout"])
    ly.update({"icon-image": "shield-green", "text-field": ["get", "eref"], "symbol-spacing": 900, "text-size": 13})
    d["layers"].insert(ids.index("road-ref-trunk") + 1, {
        "id": "road-ref-e", "type": "symbol", "source": wzor["source"], "source-layer": "roads", "minzoom": 7,
        "filter": ["all", ["has", "eref"], ["in", ["get", "highway"], ["literal", ["motorway", "trunk", "primary"]]]],
        "layout": ly, "paint": {"text-color": "#ffffff", "text-halo-width": 0}})
    log.append("road-ref-e: tabliczki tras E")


def styl_105(katalog, op):
    """Styl końcowy w offline-map/ po prepare_styles.py: sprite 1.0.5 + patch_styl dla 4 wariantów, style.json = moto-day."""
    for n in SPRITE:
        with open(os.path.join(katalog, n), "rb") as a, open(os.path.join(op, "assets", "sprite", n), "rb") as b:
            if a.read() != b.read():
                raise W.blad("sprite %s w kaflach nie jest tym z assets/sprite (prepare_styles.py); sprite 1.0.5 policzono z tamtego" % n)
    for n in SPRITE:
        shutil.copyfile(os.path.join(op, "assets", "sprite-1.0.5", n), os.path.join(katalog, n))
    with open(os.path.join(katalog, "sprite.json")) as f:
        nazwy = set(json.load(f))
    raport = {}
    for v in WARIANTY:
        pe = os.path.join(katalog, "style-%s.json" % v)
        with open(pe, encoding="utf-8") as f:
            d = json.load(f)
        log = []
        patch_styl(d, log, v)
        dodaj_trasy_e(d, log)
        ids = [l["id"] for l in d["layers"]]
        if len(ids) != len(set(ids)):
            raise W.blad("styl %s: zduplikowane id warstw" % v)
        for l in d["layers"]:
            im = (l.get("layout") or {}).get("icon-image")
            if im and isinstance(im, str) and im not in nazwy:
                raise W.blad("styl %s: brak ikony %s w sprite" % (v, im))
        with open(pe + ".tmp", "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
            f.write("\n")
        os.replace(pe + ".tmp", pe)
        raport[v] = log
    shutil.copyfile(os.path.join(katalog, "style-moto-day.json"), os.path.join(katalog, "style.json"))
    return raport


def wykonaj(ctx):
    W.usun_przebieg(ctx, "kafle")
    # offline-map/ w całości należy do tego etapu (rdzeń i ciekawe dopisują później; ich przebiegi zależą od tego etapu)
    W.usun(ctx, W.p(ctx, "offline-map"), W.p(ctx, "scratch", "prg.geojsonseq"), W.p(ctx, "scratch", "prg.geojsonseq.part"),
           W.p(ctx, "evidence", "vector-layers.json"), W.p(ctx, "evidence", "styl-1.0.5.json"))
    pbf = W.pbf(ctx)
    if not os.path.isfile(W.p(ctx, "poi-snapshot.json")):
        raise W.blad("brak poi-snapshot.json: najpierw etap „poi_snapshot”")
    binp = W.przygotuj_bin(ctx)
    glify = W.przygotuj_glify(ctx)
    env = W.srodowisko(ctx, APEX_RAPORT_KAFLE=W.p(ctx, "evidence", "vector-layers.json"))
    for n in ("osmium", "tippecanoe", "tile-join"):
        W.wymagaj(n, env)
    ctx.szczegol("PRG: sprawdzenie i rozpakowanie")
    przygotuj_prg(ctx)
    ctx.szczegol("kafle: apex-build-prg.sh (ok. godziny)")
    with W.Monitor(ctx, lambda: "kafle: scratch %s" % W.gb(W.rozmiar_drzewa(W.p(ctx, "scratch"))), co=60):
        W.sh(ctx, ["bash", os.path.join(binp, "apex-build-prg.sh"), pbf, W.p(ctx, "offline-map"), glify],
             env=env, cwd=os.fspath(ctx.praca), dlugo=True)
    pm = W.p(ctx, "offline-map", "map.pmtiles")
    if not os.path.isfile(pm) or os.path.getsize(pm) == 0:
        raise W.blad("apex-build-prg.sh nie zapisał offline-map/map.pmtiles")
    ctx.szczegol("style: prepare_styles.py + styl 1.0.5")
    op = W.operator(ctx)
    W.sh(ctx, [W.py(), "-B", os.path.join(op, "prepare_styles.py"), W.p(ctx, "offline-map")], env=env)
    raport = styl_105(W.p(ctx, "offline-map"), op)
    W.zapisz_json(W.p(ctx, "evidence", "styl-1.0.5.json"), raport)
    W.usun(ctx, W.p(ctx, "scratch", "prg.geojsonseq"))
    warstwy = W.czytaj_json(W.p(ctx, "evidence", "vector-layers.json"), {})
    h = W.sha256_pliku(pm)
    W.zapisz_przebieg(ctx, "kafle", map_pmtiles_sha256=h)
    return {"szczegol": "map.pmtiles %s, %d warstw" % (W.gb(os.path.getsize(pm)), len([k for k, v in warstwy.items() if v])),
            "map_pmtiles_sha256": h, "map_pmtiles_bytes": os.path.getsize(pm), "warstwy": warstwy,
            "styl_105": {k: len(v) for k, v in raport.items()}}
