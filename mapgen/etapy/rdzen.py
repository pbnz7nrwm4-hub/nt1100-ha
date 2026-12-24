"""Etap 9 „rdzen”: build_map.py (rdzeń bez grafu NTG1: adresy, a_poi.nta, wysokości, poi-extra.json) ze snapshotem POI
(MAPA_POI_SNAPSHOT w środowisku każdego etapu) i DEM (offline-map/dem → praca/dem na czas budowy).

Kontrola POI (zamiast dawnej naprawy poi_z_snapshotu.py): przy MAPA_POI_SNAPSHOT build_map buduje poi-extra.json wprost
z rekordów snapshotu, więc każdy wiersz MUSI odpowiadać rekordowi snapshotu (współrzędne ×1e6 i kategoria), żaden nie może
pochodzić z rekordu zamkniętego ani pokrywać się z listą „excluded” bez rekordu. Niezgodność = błąd etapu (głośno),
bo oznacza, że rdzeń poszedł z surowego OSM (stan sprzed 17.12: „Maldor/Bliska”); naprawianie pliku po fakcie ukryłoby
przyczynę. Zasada parkingów z dawnej naprawy (tylko publiczne z nazwą/opłatą) jest liczona i podawana w wyniku, nie zmienia pliku."""
import collections
import os
import sys

try:
    from . import _wspolne as W
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import _wspolne as W

NAZWA = "Rdzeń: adresy, POI, wysokości"
OCZEKIWANE_S = 2000
ZAMKNIETE = ("closed", "permanently_closed")


def wejscia(ctx):
    return W.wejscia_wspolne(ctx, zalezy_od=("osm", "poi_snapshot", "dem_wikipedia", "kafle"),
                             kod=("legacy-durable", "legacy"))


def _lista(d):
    return d if isinstance(d, list) else next(v for v in d.values() if isinstance(v, list))


def sprawdz_poi(poi_extra, snapshot):
    """Zgodność poi-extra.json (lista {latE6, lonE6, k, …}) ze snapshotem. Zwraca raport; BladEtapu przy niezgodności."""
    S, P = snapshot, _lista(poi_extra)
    rek = {}
    for r in S["records"]:
        rek.setdefault((int(round(r["lat"] * 1e6)), int(round(r["lon"] * 1e6)), r.get("category_id")), []).append(r)
    wyk = {(round(e["lat"] * 1e5), round(e["lon"] * 1e5), e.get("category_id")) for e in S.get("excluded") or []}
    rap = collections.Counter()
    zle = []
    for x in P:
        k = (x["latE6"], x["lonE6"], x.get("k"))
        rs = rek.get(k)
        if not rs:
            rap["spoza_snapshotu"] += 1
            if (round(x["latE6"] / 10.0), round(x["lonE6"] / 10.0), x.get("k")) in wyk:
                rap["wykluczone_w_snapshocie"] += 1
            if len(zle) < 10:
                zle.append(x)
            continue
        if all(r.get("status") in ZAMKNIETE for r in rs):
            rap["zamkniete"] += 1
            if len(zle) < 10:
                zle.append(x)
            continue
        rap["zgodne"] += 1
        if x.get("k") == 19:
            r = rs[0]
            if r.get("access") == "public" and (r.get("name") or r.get("fee") in ("free", "paid", "yes", "no")):
                rap["parkingi_publiczne_z_danymi"] += 1
            else:
                rap["parkingi_inne_(dawna_naprawa_by_je_usunela)"] += 1
    rap["wierszy"] = len(P)
    if not P:
        raise W.blad("poi-extra.json jest pusty")
    if rap["spoza_snapshotu"] or rap["zamkniete"]:
        raise W.blad("poi-extra.json niezgodny z poi-snapshot.json: %d wierszy spoza snapshotu (w tym %d wykluczonych), %d z zamkniętych "
                     "rekordów; przykłady: %s. Rdzeń nie był budowany ze snapshotu (MAPA_POI_SNAPSHOT); uruchom etap ponownie, "
                     "a jeśli się powtórzy, zgłoś to." % (rap["spoza_snapshotu"], rap["wykluczone_w_snapshocie"], rap["zamkniete"], zle[:3]))
    return dict(rap)


def wykonaj(ctx):
    W.usun_przebieg(ctx, "rdzen")
    W.usun(ctx, W.p(ctx, "offline-map", "core"), W.p(ctx, "offline-map", "dem"), W.p(ctx, "poi-extra.json"),
           W.p(ctx, "poi-extra.json.tmp"), W.p(ctx, "poi-extra.json.raport.json"), W.p(ctx, "evidence", "poi-kontrola.json"))
    pbf = W.pbf(ctx)
    for n in ("offline-map/map.pmtiles", "poi-snapshot.json"):
        if not os.path.isfile(W.p(ctx, n)):
            raise W.blad("brak %s: najpierw wcześniejsze etapy" % n)
    if not os.path.isdir(W.p(ctx, "dem", "10")):
        raise W.blad("brak dem/10: najpierw etap „dem_wikipedia”")
    binp = W.przygotuj_bin(ctx)
    env = W.srodowisko(ctx, MAPA_APEX_POI=W.p(ctx, "poi-extra.json"))
    W.wymagaj("osmium", env)
    if env.get("MAPA_POI_SNAPSHOT") != W.p(ctx, "poi-snapshot.json"):
        raise W.blad("MAPA_POI_SNAPSHOT nie wskazuje snapshotu budowy")
    os.symlink(W.p(ctx, "dem"), W.p(ctx, "offline-map", "dem"))
    try:
        ctx.szczegol("rdzeń: build_map.py")
        with W.Monitor(ctx, lambda: "rdzeń: core %s" % W.gb(W.rozmiar_drzewa(W.p(ctx, "offline-map", "core"))), co=60):
            W.sh(ctx, [W.py(), "-B", os.path.join(binp, "build_map.py"), pbf, W.p(ctx, "offline-map", "core")],
                 env=env, cwd=os.fspath(ctx.praca), dlugo=True)
    finally:
        W.usun(ctx, W.p(ctx, "offline-map", "dem"))
    if not os.path.isfile(W.p(ctx, "offline-map", "core", "manifest.json")) or not os.path.isfile(W.p(ctx, "poi-extra.json")):
        raise W.blad("build_map.py nie zapisał core/manifest.json albo poi-extra.json")
    ctx.szczegol("kontrola POI ze snapshotem")
    rap = sprawdz_poi(W.czytaj_json(W.p(ctx, "poi-extra.json")), W.czytaj_json(W.p(ctx, "poi-snapshot.json")))
    W.zapisz_json(W.p(ctx, "evidence", "poi-kontrola.json"), rap)
    with open(W.p(ctx, "evidence", "poi-snapshot.sha256"), "w") as f:
        f.write("%s  poi-snapshot.json\n" % W.sha256_pliku(W.p(ctx, "poi-snapshot.json")))
    W.zapisz_przebieg(ctx, "rdzen")
    ciecie = W.czytaj_json(W.p(ctx, "poi-extra.json.raport.json"), {}) or {}
    uwaga = ""
    if ciecie.get("ucietych"):
        uwaga = "; UWAGA: limit rozmiaru uciął %d miejsc (rodzaje %s)" % (ciecie["ucietych"], ciecie.get("uciete_wedlug_rodzaju"))
        ctx.log("poi.json" + uwaga)
    return {"szczegol": "poi.json %d wpisów, zgodne ze snapshotem%s" % (rap.get("wierszy", 0), uwaga), "poi_kontrola": rap, "poi_limit": ciecie,
            "core_pliki": len(os.listdir(W.p(ctx, "offline-map", "core")))}
