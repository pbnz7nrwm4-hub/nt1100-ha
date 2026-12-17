"""Etap 3 „overture”: miejsca Overture (rc_overture.py, oficjalny SDK overturemaps) dla prostokąta z PINS.json,
source.json i routing-source.json (jak OVERTURE_POLAND i GRAPH_DEPENDENCY_BINDING w BUILD-CT100.sh).

Wydanie: params.overture_release albo najnowsze wg funkcji SDK `overturemaps.core.get_latest_release` (ta sama, której używa
rc_overture.py dla „latest”); wybrane wydanie jest zapisywane. Pamięć podręczna: BASE/zasoby/overture/<wydanie>/<bbox>/
(geojsonseq + overture-poland.json z sha256 i bajtami), sprawdzana sumą przy każdym użyciu."""
import json
import os
import re
import shutil
import subprocess
import sys

try:
    from . import _wspolne as W
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import _wspolne as W

NAZWA = "Pobranie Overture"
OCZEKIWANE_S = 1800
# dokładnie te importy, których potrzebuje rc_overture.py (get_latest_release jest dopiero w nowszych wydaniach SDK)
TEST_SDK = ("from overturemaps import record_batch_reader; from overturemaps.writers import copy,get_writer; "
            "from overturemaps.core import get_latest_release")
NAJNOWSZE = "from overturemaps.core import get_latest_release; print(get_latest_release())"
WERSJA_SDK = 'import importlib.metadata as m; print(m.version("overturemaps"))'
RELEASE_RE = re.compile(r"\d{4}-\d{2}-\d{2}\.\d+")
TZDB = "2025b"   # wersja tzdb zamrożonego Europe-Warsaw.tzif (jak w BUILD-CT100.sh)


def wejscia(ctx):
    pr = W.params(ctx)
    return W.wejscia_wspolne(ctx, zalezy_od=("osm",), kod=("legacy/rc_overture.py", "legacy-durable/poi_engine.py", "graph/PINS.json"),
                             overture_release=pr.get("overture_release") or "latest",
                             overture_python=pr.get("overture_python") or "auto")


def kandydaci(ctx):
    pr = W.params(ctx)
    if pr.get("overture_python"):
        return [os.path.expanduser(pr["overture_python"])]
    out = []
    # najpierw środowisko przeznaczone dla SDK (BASE/venv), potem interpreter mapgen i python3 z PATH
    for x in (os.path.join(os.fspath(ctx.base), "venv", "bin", "python"), sys.executable, W.ktory("python3")):
        if x and x not in out:
            out.append(x)
    return out


def znajdz_python(ctx):
    sprawdzone = []
    for x in kandydaci(ctx):
        if not (x and os.path.isfile(x) and os.access(x, os.X_OK)):
            sprawdzone.append("%s (brak)" % x)
            continue
        try:
            r = subprocess.run([x, "-c", TEST_SDK], capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.SubprocessError) as e:
            sprawdzone.append("%s (%s)" % (x, e))
            continue
        if r.returncode == 0:
            return x
        sprawdzone.append("%s (bez SDK)" % x)
    venv = os.path.join(os.fspath(ctx.base), "venv")
    raise W.blad("Brak SDK overturemaps, czyli pakietu Pythona do pobierania Overture (sprawdzono: %s). Bieżące wydania SDK wymagają "
                 "Pythona 3.11 lub nowszego (systemowy Python 3.9 z macOS nie wystarczy). Jednorazowa instalacja w Terminalu: "
                 "brew install python@3.12 && /opt/homebrew/bin/python3.12 -m venv %s && %s/bin/pip install overturemaps "
                 "(mapgen sam znajdzie %s/bin/python; inny interpreter: overture_python w params.json)"
                 % ("; ".join(sprawdzone), venv, venv, venv))


def _py_wynik(ctx, ov, kod, opis, timeout=300):
    r = subprocess.run([ov, "-c", kod], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise W.blad("%s: %s" % (opis, (r.stderr or r.stdout).strip()[-400:]))
    return r.stdout.strip()


def klucz_bbox(bbox):
    return "bbox_" + "_".join(str(x) for x in bbox)


def sprawdz_wpis(katalog, release, bbox):
    """Wpis pamięci podręcznej: metadane rc_overture.py zgodne z wydaniem i prostokątem, plik o tej sumie i rozmiarze."""
    f = os.path.join(katalog, "overture-poland.geojsonseq")
    m = W.czytaj_json(os.path.join(katalog, "overture-poland.json"), {})
    if not (os.path.isfile(f) and m.get("release") == release and m.get("bbox") == list(bbox)):
        return None
    if m.get("bytes") != os.path.getsize(f) or m.get("sha256") != W.sha256_pliku(f):
        return None
    return m


def zbuduj_source(spec, meta):
    p = spec["poland"]
    return {"kind": "osm_pbf", "scope": "POLAND_COUNTRY_LAB", "id": "poland-" + p["sha256"], "pbf_sha256": p["sha256"],
            "osm_release": spec["osm_release"], "snapshot_date": spec["snapshot_date"], "time_zone": "Europe/Warsaw",
            "tzdb_version": TZDB, "tzif_sha256": spec["tzif_sha256"], "overture_release": meta["release"],
            "overture_sha256": meta["sha256"], "parents": [p]}


def wykonaj(ctx):
    W.usun_przebieg(ctx, "overture")
    for n in ("overture-poland.geojsonseq", "overture-stage", "source.json", "routing-source.json", "overture-dependencies.json",
              "evidence/overture-poland.json", "evidence/overture-sdk-version.txt", "evidence/source.json",
              "evidence/routing-source.json", "evidence/overture-dependencies.json", "evidence/BUILD-INPUTS.json",
              "evidence/COUNTRY-PINS.json"):
        W.usun(ctx, W.p(ctx, n))
    spec = W.spec(ctx)
    bbox = spec["overture_bbox"]
    binp = W.przygotuj_bin(ctx)
    ov = znajdz_python(ctx)
    sdk = _py_wynik(ctx, ov, WERSJA_SDK, "wersja SDK overturemaps")
    release = W.params(ctx).get("overture_release") or ""
    if not release or release == "latest":
        ctx.szczegol("ustalam najnowsze wydanie Overture (SDK)")
        release = _py_wynik(ctx, ov, NAJNOWSZE, "SDK overturemaps nie podał najnowszego wydania (get_latest_release)")
        zrodlo_wydania = "najnowsze wg overturemaps.core.get_latest_release"
    else:
        zrodlo_wydania = "params.json overture_release"
    if not RELEASE_RE.fullmatch(release):
        raise W.blad("nieprawidłowe wydanie Overture %r (oczekiwane np. 2026-11-18.0)" % release)
    ctx.log("overture: wydanie %s (%s), SDK %s, python %s" % (release, zrodlo_wydania, sdk, ov))
    kat = W.zasoby(ctx, "overture", release, klucz_bbox(bbox))
    meta = sprawdz_wpis(kat, release, bbox) if os.path.isdir(kat) else None
    z_pamieci = meta is not None
    if not meta:
        if os.path.isdir(kat):
            # niezgodny wpis: nie kasujemy poza budową, odkładamy pod inną nazwą
            zly = kat + ".niezgodny-%d" % os.getpid()
            os.replace(kat, zly)
            ctx.log("overture: wpis pamięci podręcznej niezgodny z sumą, odłożony do %s" % zly)
        part = kat + ".part"
        W.usun_part(ctx, part)
        os.makedirs(part)
        bbox_s = W.bbox_tekst(spec)
        ctx.szczegol("pobieranie Overture %s" % release)
        with W.Monitor(ctx, lambda: "pobieranie Overture %s: %s" % (release, W.gb(W.rozmiar_drzewa(part)))):
            W.sh(ctx, [ov, os.path.join(binp, "rc_overture.py"), "--release", release, "--bbox", bbox_s,
                       "--out", os.path.join(part, "overture-poland.geojsonseq"), "--metadata", os.path.join(part, "overture-poland.json")],
                 env=W.srodowisko(ctx), cwd=binp, dlugo=True)
        meta = sprawdz_wpis(part, release, bbox)
        if not meta:
            raise W.blad("pobrany plik Overture niezgodny z metadanymi rc_overture.py (suma/rozmiar/wydanie)")
        W.zapisz_json(os.path.join(part, "zrodlo.json"), {"sdk": sdk, "rc_overture_sha256": W.sha256_pliku(os.path.join(binp, "rc_overture.py")),
                                                          "wydanie": zrodlo_wydania})
        os.makedirs(os.path.dirname(kat), exist_ok=True)
        os.replace(part, kat)
    jak = W.klonuj(os.path.join(kat, "overture-poland.geojsonseq"), W.p(ctx, "overture-poland.geojsonseq"))
    if W.sha256_pliku(W.p(ctx, "overture-poland.geojsonseq")) != meta["sha256"]:
        raise W.blad("kopia pliku Overture w katalogu budowy ma inną sumę")
    W.zapisz_json(W.p(ctx, "evidence", "overture-poland.json"), meta)
    with open(W.p(ctx, "evidence", "overture-sdk-version.txt"), "w") as f:
        f.write(sdk + "\n")
    deps = {"stage": "OVERTURE_DOWNLOAD_V1", "release": release, "bbox": W.bbox_tekst(spec), "sdk": sdk + "\n",
            "downloader": W.sha256_pliku(os.path.join(binp, "rc_overture.py")), "wydanie_zrodlo": zrodlo_wydania}
    W.zapisz_json(W.p(ctx, "evidence", "overture-dependencies.json"), deps)
    # build-inputs.json staje się kompletny (overture_release) i przechodzi pełną kontrolę operatora
    spec["overture_release"] = release
    W.zapisz_json(W.p(ctx, "build-inputs.json"), spec)
    W.read_spec_operatora(ctx, W.p(ctx, "build-inputs.json"))
    if not (meta["release"] == spec["overture_release"] and meta["bbox"] == spec["overture_bbox"]):
        raise W.blad("metadane Overture niezgodne z build-inputs.json")
    s = zbuduj_source(spec, meta)
    with open(W.p(ctx, "source.json"), "w") as f:
        f.write(json.dumps(s, indent=2) + "\n")
    r = dict(s)
    r.pop("overture_release")
    r.pop("overture_sha256")
    with open(W.p(ctx, "routing-source.json"), "w") as f:
        f.write(json.dumps(r, sort_keys=True, indent=2) + "\n")
    for n in ("source.json", "routing-source.json"):
        with open(W.p(ctx, n), "rb") as a, open(W.p(ctx, "evidence", n), "wb") as b:
            b.write(a.read())
    # jak w BUILD-CT100.sh: wejścia budowy i piny operatora w dowodach (trafiają do ZIP-a dowodów)
    shutil.copyfile(W.p(ctx, "build-inputs.json"), W.p(ctx, "evidence", "BUILD-INPUTS.json"))
    shutil.copyfile(os.path.join(W.operator(ctx), "graph", "PINS.json"), W.p(ctx, "evidence", "COUNTRY-PINS.json"))
    W.zapisz_przebieg(ctx, "overture", release=release, sha256=meta["sha256"])
    return {"szczegol": "%s, %s%s" % (release, W.gb(meta["bytes"]), " (z pamięci)" if z_pamieci else ""),
            "release": release, "release_zrodlo": zrodlo_wydania, "sdk": sdk, "python": ov, "sha256": meta["sha256"],
            "bytes": meta["bytes"], "z_pamieci": z_pamieci, "kopia": jak,
            "zrodlo": {"nazwa": "Overture (miejsca)", "rola": "POI: marki, adresy", "wersja": release, "stan": "ok"}}
