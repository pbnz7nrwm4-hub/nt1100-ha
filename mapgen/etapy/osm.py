"""Etap 2 „osm”: pobranie PBF Polski z Geofabrik (wznawiane, md5 z pliku .md5 obok), `osmium fileinfo -j`, świeży build-inputs.json.

Tożsamość danych to policzone sumy (sha256, md5, bajty) i nagłówek PBF, nie stałe rozmiary jak w dawnym MAC-IR.sh.
PBF trafia do BASE/zasoby/osm/poland-<sha256[:16]>.osm.pbf z plikiem .json obok (pełna suma, md5, adres, znacznik czasu);
ten sam plik .md5 u źródła = ponowne użycie bez pobierania. build-inputs.json ma schemat build_inputs.read_spec operatora;
pole overture_release uzupełnia etap „overture” (wtedy pełna kontrola read_spec)."""
import datetime as dt
import json
import os
import re
import subprocess
import time

try:
    from . import _wspolne as W
except ImportError:  # wczytanie modułu wprost z pliku
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import _wspolne as W

NAZWA = "Pobranie OSM (Geofabrik)"
OCZEKIWANE_S = 600
URL_DOMYSLNY = "https://download.geofabrik.de/europe/poland-latest.osm.pbf"
CZAS_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
ZNAKI_SCIEZKI = re.compile(r"/[A-Za-z0-9._/-]+\.pbf")


def _url(ctx):
    return W.params(ctx).get("osm_url") or URL_DOMYSLNY


def wejscia(ctx):
    # Świeże dane to cel etapu; przy wznowieniu budowy etap zrobiony z tym samym adresem jest pomijany (te same dane do końca budowy).
    return W.wejscia_wspolne(ctx, kod=("build_inputs.py", "graph/PINS.json"), osm_url=_url(ctx))


def md5_z_pliku(tekst):
    m = re.match(r"\s*([0-9a-fA-F]{32})\b", tekst or "")
    if not m:
        raise W.blad("plik .md5 z Geofabrik ma nieoczekiwaną treść: %r" % (tekst or "")[:80])
    return m.group(1).lower()


def zbuduj_build_inputs(pbf_path, info, sumy, url, pins):
    """build-inputs.json w schemacie apex-map-lab-build-inputs/1 (jak BUILD-INPUTS.json operatora); overture_release = None
    do czasu etapu „overture”. coverage, tzif i bbox Overture z PINS.json (zamrożone)."""
    h = info.get("header") or {}
    opt = h.get("option") or {}
    rt = opt.get("osmosis_replication_timestamp") or ""
    if not CZAS_RE.fullmatch(rt):
        raise W.blad("nagłówek PBF bez osmosis_replication_timestamp (jest %r); to nie jest wyciąg Geofabrik z replikacją" % rt)
    rts = rt[:-1] + "+00:00"
    return {
        "schema": "apex-map-lab-build-inputs/1", "scope": "POLAND_COUNTRY_LAB",
        "publication_authorized": False, "not_for_navigation": True,
        "pbf_path": pbf_path,
        "poland": {"bytes": sumy["bytes"], "country": "poland",
                   "header": {"boxes": h.get("boxes"), "option": opt, "with_history": h.get("with_history", False)},
                   "md5": sumy["md5"], "replication_timestamp": rts, "sha256": sumy["sha256"], "url": url},
        "osm_release": "geofabrik-" + rts, "snapshot_date": rts[:10],
        "overture_release": None, "overture_bbox": pins["overture_bbox"],
        "coverage": pins["coverage"], "tzif_sha256": pins["tzif_sha256"],
        "generator": "mapgen 2 (etap osm)",
    }


def sprawdz_build_inputs(s, pins, katalog_pbf, plik=True):
    """Te same warunki co build_inputs.read_spec operatora (bez overture_release, który dopisuje następny etap), z jawną
    różnicą: PBF musi leżeć w BASE/zasoby/osm (zamiast /var/tmp|/mnt z CT100). Do tego zgodność z plikiem na dysku."""
    def need(ok, msg):
        if not ok:
            raise W.blad("build-inputs.json: " + msg)
    need(s.get("schema") == "apex-map-lab-build-inputs/1" and s.get("scope") == "POLAND_COUNTRY_LAB", "schemat/zakres")
    need(s.get("publication_authorized") is False and s.get("not_for_navigation") is True, "tylko LAB")
    p = s["poland"]
    need(p["country"] == "poland" and type(p["bytes"]) is int and p["bytes"] > 0 and re.fullmatch("[a-f0-9]{64}", p["sha256"]) is not None,
         "tożsamość PBF")
    b = p["header"]["boxes"]
    need(isinstance(b, list) and len(b) == 1 and len(b[0]) == 4 and b[0][0] < 14.1 and b[0][1] < 49.1 and b[0][2] > 24.0 and b[0][3] > 55.0,
         "prostokąt nagłówka PBF nie obejmuje Polski: %s" % (b,))
    need(re.fullmatch(r"geofabrik-\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00", s["osm_release"]) is not None
         and s["osm_release"] == "geofabrik-" + p["replication_timestamp"] and s["snapshot_date"] == p["replication_timestamp"][:10],
         "znacznik czasu OSM")
    path = s["pbf_path"]
    kat = os.path.abspath(katalog_pbf).rstrip("/") + "/"
    need(ZNAKI_SCIEZKI.fullmatch(path) is not None and ".." not in path,
         "niedozwolone znaki w ścieżce PBF %r (dozwolone A-Z a-z 0-9 . _ / -; ustaw MAPGEN_BASE bez spacji)" % path)
    need(path.startswith(kat) and "/" not in path[len(kat):], "PBF poza %s" % kat)
    need(s["overture_bbox"] == pins["overture_bbox"], "bbox Overture inny niż w PINS.json")
    need(s["coverage"] == pins["coverage"] and s["tzif_sha256"] == pins["tzif_sha256"],
         "zamrożone TZIF/okno czasu; potrzebne odnowienie kontraktu")
    if plik:
        need(os.path.isfile(path) and not os.path.islink(path) and os.path.getsize(path) == p["bytes"], "plik PBF na dysku: rozmiar")
    return s


def _w_pamieci(ctx, katalog, url, md5):
    """PBF z tym samym md5 (i adresem) już w zasobach: sprawdza sha256 i zwraca (ścieżka, metadane)."""
    for n in sorted(os.listdir(katalog)):
        if not n.endswith(".osm.pbf.json"):
            continue
        m = W.czytaj_json(os.path.join(katalog, n), {})
        sc = os.path.join(katalog, n[:-5])
        if m.get("md5") != md5 or m.get("url") != url or not os.path.isfile(sc) or os.path.getsize(sc) != m.get("bytes"):
            continue
        ctx.szczegol("sprawdzam PBF z pamięci podręcznej (sha256)")
        if W.sha256_pliku(sc) == m.get("sha256"):
            return sc, m
        ctx.log("osm: %s ma inną sumę niż w %s – pomijam (nie usuwam pliku spoza katalogu budowy)" % (sc, n))
    return None, None


def _fileinfo(ctx, pbf, env):
    W.wymagaj("osmium", env)
    r = subprocess.run(["osmium", "fileinfo", "-j", pbf], capture_output=True, text=True, env=env)
    if r.returncode != 0:
        raise W.blad("osmium fileinfo -j %s: kod %d: %s" % (pbf, r.returncode, r.stderr.strip()[-300:]))
    return json.loads(r.stdout)


def wykonaj(ctx):
    url = _url(ctx)
    if not url.startswith(("https://", "http://")):
        raise W.blad("osm_url w params.json musi być adresem http(s): %r" % url)
    kat = W.zasoby(ctx, "osm")
    os.makedirs(kat, exist_ok=True)
    # własne wyniki w praca/ z poprzedniej próby
    W.usun_przebieg(ctx, "osm")
    W.usun(ctx, W.p(ctx, "build-inputs.json"), W.p(ctx, "evidence", "poland-pbf-info.json"), W.p(ctx, "evidence", "osm-pobranie.json"))
    os.makedirs(W.p(ctx, "evidence"), exist_ok=True)
    env = W.srodowisko(ctx)
    pins = W.piny(ctx)

    def log(t):
        ctx.log("osm: " + t)
    pobrano = False
    for proba in (1, 2):
        try:
            md5 = md5_z_pliku(W.pobierz_tekst(url + ".md5", log=log))
        except W.BladPobierania as e:
            raise W.blad("nie pobrano %s.md5: %s. Sprawdź sieć albo osm_url w params.json." % (url, e))
        sc, meta = _w_pamieci(ctx, kat, url, md5)
        if sc:
            log("ten sam plik co w pamięci podręcznej (md5 %s): %s" % (md5, sc))
            break
        # cel też ma końcówkę .part: plik niedokończony (cel.part, wznawiany) i pobrany-niesprawdzony (cel) wolno usunąć
        cel = os.path.join(kat, "pobierane.osm.pbf.part")
        W.usun_part(ctx, cel)

        def postep(mam, calosc):
            ctx.szczegol("pobieranie PBF: %s%s" % (W.gb(mam), (" z " + W.gb(calosc)) if calosc else ""))
        try:
            wynik = W.pobierz_plik(url, cel, md5=md5, log=log, postep=postep, stop=lambda: W.czy_stop(ctx))
        except W.BladPobierania as e:
            if "md5" in str(e) and proba == 1:
                log("md5 niezgodne (Geofabrik mógł w tym czasie wydać nowy plik) – pobieram jeszcze raz od zera")
                continue
            raise W.blad("pobieranie %s nie powiodło się: %s" % (url, e))
        sc = os.path.join(kat, "poland-%s.osm.pbf" % wynik["sha256"][:16])
        if os.path.exists(sc) and W.sha256_pliku(sc) == wynik["sha256"]:
            W.usun_part(ctx, cel)   # ta sama treść już jest w zasobach
        else:
            os.replace(cel, sc)
        meta = {"sha256": wynik["sha256"], "md5": wynik["md5"], "bytes": wynik["bytes"], "url": url,
                "pobrano": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "wznowiono": wynik["wznowiono"]}
        W.zapisz_json(sc + ".json", meta)
        pobrano = True
        break
    else:
        raise W.blad("md5 pliku PBF dwa razy niezgodne z plikiem .md5; spróbuj ponownie za godzinę (Geofabrik publikuje nowy plik)")
    sc = os.path.abspath(sc)
    ctx.szczegol("osmium fileinfo")
    info = _fileinfo(ctx, sc, env)
    W.zapisz_json(W.p(ctx, "evidence", "poland-pbf-info.json"), info)
    s = zbuduj_build_inputs(sc, info, meta, url, pins)
    sprawdz_build_inputs(s, pins, kat)
    if meta.get("replication_timestamp") != s["poland"]["replication_timestamp"]:
        meta["replication_timestamp"] = s["poland"]["replication_timestamp"]
        W.zapisz_json(sc + ".json", meta)
    try:
        okno = W.sprawdz_okno_czasu(s, pins)
        if okno["dni_do_konca"] < 30:
            ctx.log("osm: UWAGA, do końca zamrożonego okna czasu grafu zostało %d dni (do %s)" % (okno["dni_do_konca"], okno["do"]))
    except Exception as e:  # noqa: BLE001 - tu tylko ostrzeżenie; stop robi etap graf_ir
        ctx.log("osm: UWAGA: %s" % e)
    W.zapisz_json(W.p(ctx, "build-inputs.json"), s)
    W.zapisz_json(W.p(ctx, "evidence", "osm-pobranie.json"), dict(meta, plik=sc, pobrano_teraz=pobrano))
    W.zapisz_przebieg(ctx, "osm", sha256=meta["sha256"])
    data = s["snapshot_date"]
    return {"szczegol": "%s, %s%s" % (W.gb(meta["bytes"]), data, "" if pobrano else " (z pamięci)"),
            "pbf": sc, "sha256": meta["sha256"], "md5": meta["md5"], "bytes": meta["bytes"], "osm_release": s["osm_release"],
            "snapshot_date": data, "pobrano": pobrano, "url": url,
            "zrodlo": {"nazwa": "OSM (PBF)", "rola": "drogi, adresy, POI, kafle", "wersja": data, "stan": "ok"}}
