"""Etap 4 „poi_snapshot”: `poi_engine.py prepare` (OSM + Overture, polityka POI operatora z poprawką R4.3) → poi-snapshot.json.
Ten sam snapshot idzie potem do kafli (MAPA_POI_SNAPSHOT) i do rdzenia (adresy, a_poi.nta, poi.json): poprawność POI u źródła."""
import os
import sys

try:
    from . import _wspolne as W
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import _wspolne as W

NAZWA = "Snapshot POI"
OCZEKIWANE_S = 600
MIN_OVERTURE = 1000
MAX_REKORDOW = 2000000


def wejscia(ctx):
    return W.wejscia_wspolne(ctx, zalezy_od=("osm", "overture"), kod=("legacy-durable/poi_engine.py",),
                             limity=[MIN_OVERTURE, MAX_REKORDOW])


def sprawdz_snapshot(sciezka, spec):
    d = W.czytaj_json(sciezka)
    if d.get("sources", {}).get("osm", {}).get("pbf_sha256") != spec["poland"]["sha256"]:
        raise W.blad("poi-snapshot.json zbudowany z innego PBF niż build-inputs.json")
    if not d.get("poi_generation_id") or not isinstance(d.get("records"), list) or not d["records"]:
        raise W.blad("poi-snapshot.json bez rekordów albo bez poi_generation_id")
    return d


def wykonaj(ctx):
    W.usun_przebieg(ctx, "poi_snapshot")
    W.usun(ctx, W.p(ctx, "poi-snapshot.json"), W.p(ctx, "evidence", "poi-diagnostics.json"), W.p(ctx, "evidence", "poi-snapshot.sha256"))
    spec = W.spec(ctx)
    if not spec.get("overture_release"):
        raise W.blad("build-inputs.json bez overture_release: najpierw etap „overture”")
    pbf = W.pbf(ctx)
    binp = W.przygotuj_bin(ctx)
    env = W.srodowisko(ctx)
    W.wymagaj("osmium", env)
    if not env.get("APEX_OSMIUM_REAL"):
        raise W.blad("brak osmium (prawdziwego, poza bin/)")
    ov = W.p(ctx, "overture-poland.geojsonseq")
    if not os.path.isfile(ov):
        raise W.blad("brak overture-poland.geojsonseq: najpierw etap „overture”")
    ctx.szczegol("poi_engine prepare")
    W.sh(ctx, [W.py(), "-B", os.path.join(binp, "poi_engine.py"), "prepare", "--pbf", pbf, "--overture", ov,
               "--bbox", W.bbox_tekst(spec), "--osm-release", spec["osm_release"], "--overture-release", spec["overture_release"],
               "--out", W.p(ctx, "poi-snapshot.json"), "--diagnostics", W.p(ctx, "evidence", "poi-diagnostics.json"),
               "--min-overture", str(MIN_OVERTURE), "--max-records", str(MAX_REKORDOW)],
         env=env, cwd=os.fspath(ctx.praca), dlugo=True)
    d = sprawdz_snapshot(W.p(ctx, "poi-snapshot.json"), spec)
    h = W.sha256_pliku(W.p(ctx, "poi-snapshot.json"))
    with open(W.p(ctx, "evidence", "poi-snapshot.sha256"), "w") as f:
        f.write("%s  poi-snapshot.json\n" % h)
    n, wyk = len(d["records"]), len(d.get("excluded") or [])
    W.zapisz_przebieg(ctx, "poi_snapshot", poi_generation_id=d["poi_generation_id"], sha256=h)
    return {"szczegol": "%d POI, %d wykluczonych" % (n, wyk), "poi_generation_id": d["poi_generation_id"], "records": n,
            "excluded": wyk, "sha256": h}
