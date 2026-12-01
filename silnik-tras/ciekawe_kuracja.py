#!/usr/bin/env python3
"""Kuracja „Ciekawe” Apex (projekt: docs/apex-360/PROJEKT-ciekawe-kuracja.md): z kilkudziesięciu tysięcy wpisów zostaje krótka lista wyjątków.

Funkcje czyste (testowane): nazwa_generyczna, punkty, kuracja. Dane z sieci i z mapy: wikidata_hurtowo (tylko hurtowo, partie po 50),
kretosc (z dróg w PBF). Wywołanie: zbuduj(...) z apex-dodatki.py (MAPA_APEX_KURACJA=1) albo CLI `ciekawe_kuracja.py --probka ...`.
"""
import collections
import json
import math
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

PROG = int(os.environ.get("MAPA_APEX_CIEKAWE_PROG", "60"))                 # próg punktów wyjątkowości
KOMORKA_LAT, KOMORKA_LON = 0.09, 0.14        # ok. 10×10 km w Polsce
LIMIT_KOMORKI = int(os.environ.get("MAPA_APEX_CIEKAWE_LIMIT_KOMORKI", "1"))   # max wpisów w komórce 10×10 km (osobno dla widoków/przełęczy/przyrody i dla reszty)
DEDUP_PUNKT_M, DEDUP_NAZWA_M = 50, 1000
TYP = {"zamki": 18, "przelecze": 16, "widoki": 14, "przyroda": 12, "muzea": 10, "zabytki": 6, "atrakcje": 4, "krzyze": 0}
GRUPY_MOTO = ("widoki", "przelecze", "przyroda")
GENERYK = re.compile(r"^(krzyż( przydrożny| pamiątkowy| misyjny| graniczny| pokutny)?|kapliczka( przydrożna| słupowa)?|figura( przydrożna| maryjna| świętego [a-zęóąśłżźćń]+)?|"
                     r"pomnik|atrakcja|ruiny|tablica( pamiątkowa)?|wieża( widokowa)?|obelisk|głaz( pamiątkowy)?|mogiła|grota|źródło|studnia|cmentarz|kaplica|"
                     r"punkt widokowy|miejsce|ruiny młyna|spichlerz|dwór|tężnia solankowa|owś)$", re.IGNORECASE)
REF_REJESTRU = ("ref:nid", "ref:rejestr", "ref:zabytek", "heritage:ref", "ref:nid:rej")
UA = "ApexMapy/1.0 (generator map offline, zapytania hurtowe po 50)"      # bez danych osobowych


def nazwa_generyczna(n):
    return bool(GENERYK.match((n or "").strip()))


def haversine_m(la1, lo1, la2, lo2):
    return 6371000.0 * math.hypot(math.radians(la2 - la1), math.radians(lo2 - lo1) * math.cos(math.radians((la1 + la2) / 2)))


def punkty(r):
    """Punkty wyjątkowości wpisu r (pola: n, k, t, z, w, d, sl, wd, her, ele, kr, opis_osm) i rozbicie na składniki; None = odrzucony twardo."""
    n, k = (r.get("n") or "").strip(), r.get("k")
    skl = {}
    if not n:
        return None
    wiki = bool(r.get("w"))
    rejestr = r.get("her", 0)          # 0 brak, 12 sam operator, 22 numer w rejestrze
    zwiazek = wiki or bool(r.get("wd")) or rejestr
    gen = nazwa_generyczna(n)
    if gen and not zwiazek:
        return None
    ele = r.get("ele")
    if r.get("sub") == "peak" and (ele is None or ele < 600):
        return None
    skl["typ"] = TYP.get(k, 0)
    if wiki: skl["wiki"] = 20
    if len(r.get("t") or "") >= 20: skl["opis"] = 8
    if r.get("z") or r.get("p18"): skl["zdjecie"] = 10
    d = r.get("d")
    if d: skl["dlugosc"] = round(15 * min(1.0, math.log1p(d / 1000.0) / math.log1p(40)), 1)
    sl = r.get("sl")
    if sl: skl["wersje"] = round(min(15.0, 3 * math.log2(1 + sl)), 1)
    if rejestr: skl["rejestr"] = rejestr
    if r.get("wd"): skl["wikidata"] = 8
    if r.get("opis_osm"): skl["tagi_osm"] = 4
    if ele is not None:
        if k == "przelecze": skl["wysokosc"] = round(min(6.0, ele / 250.0), 1)
        elif ele >= 1000 and k == "przyroda": skl["wysokosc"] = 8
    if k in GRUPY_MOTO and r.get("kr") is not None:
        skl["moto"] = round(15 * min(100, max(0, r["kr"])) / 100.0, 1)
    return skl


def kuracja(rows, prog=PROG, limit_komorki=LIMIT_KOMORKI):
    """rows: wpisy (wszystkie źródła, każdy z polem _id). Zwraca (wybrane, statystyki). Każdy wybrany ma pole s (punkty 0–255)."""
    stat = collections.Counter()
    kand = []
    for r in rows:
        skl = punkty(r)
        if skl is None:
            stat["odrzucone_twardo"] += 1
            continue
        s = sum(skl.values())
        if s < prog:
            stat["ponizej_progu"] += 1
            continue
        kand.append(dict(r, s=int(round(min(255, s)))))
    kand.sort(key=lambda r: (-r["s"], 0 if r.get("w") else 1, r["n"]))
    zost, grid_p, grid_n = [], collections.defaultdict(list), collections.defaultdict(list)
    for r in kand:
        gp = (int(r["lat"] / 0.001), int(r["lon"] / 0.0015))
        dup = False
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for o in grid_p.get((gp[0] + dx, gp[1] + dy), ()):
                    if haversine_m(r["lat"], r["lon"], o["lat"], o["lon"]) <= DEDUP_PUNKT_M:
                        dup = True
        if not dup:
            gn = (int(r["lat"] / 0.02), int(r["lon"] / 0.03))
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for o in grid_n.get((gn[0] + dx, gn[1] + dy), ()):
                        if o["n"] == r["n"] and haversine_m(r["lat"], r["lon"], o["lat"], o["lon"]) <= DEDUP_NAZWA_M:
                            dup = True
        if dup:
            stat["duplikaty"] += 1
            continue
        zost.append(r)
        grid_p[gp].append(r)
        grid_n[(int(r["lat"] / 0.02), int(r["lon"] / 0.03))].append(r)
    kom, wybrane = collections.Counter(), []
    for r in zost:                                    # zost jest posortowane malejąco po punktach
        c = (int(r["lat"] / KOMORKA_LAT), int(r["lon"] / KOMORKA_LON), r["k"] in GRUPY_MOTO)     # osobny budżet komórki dla widoków, przełęczy i przyrody (moto)
        if kom[c] >= limit_komorki:
            stat["limit_komorki"] += 1
            continue
        kom[c] += 1
        wybrane.append(r)
    stat["wybrane"] = len(wybrane)
    return wybrane, stat


def wikidata_hurtowo(tytuly, qidy, cache_path):
    """Tytuły stron pl.wikipedii -> QID (pageprops) oraz QID -> {sl, her, p18} (wbgetentities); wyłącznie partie po 50, przerwa 0,5 s, cache w pliku.
    Zwraca (tytul_do_qid, qid_do_danych). Brak sieci/błąd partii: te wpisy zostają bez danych (nic nie przerywa budowy)."""
    cache = {}
    try:
        cache = json.load(open(cache_path, encoding="utf-8"))
    except (OSError, ValueError):
        pass
    t2q, q2d = cache.get("t2q", {}), cache.get("q2d", {})

    def get(url):
        for proba in range(6):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=60) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:      # 429/503: uprzejmie czekamy tyle, ile prosi serwer (Retry-After), inaczej narastająco
                czekaj = int(e.headers.get("Retry-After") or 0) if str(e.headers.get("Retry-After") or "").isdigit() else 0
                time.sleep(max(czekaj, 10 * (proba + 1)))
            except (urllib.error.URLError, OSError, ValueError):
                time.sleep(5 * (proba + 1))
        return None

    def zapisz():
        try:
            json.dump({"t2q": t2q, "q2d": q2d}, open(cache_path, "w", encoding="utf-8"), ensure_ascii=False)
        except OSError:
            pass
    brak = [t for t in tytuly if t not in t2q]
    for i in range(0, len(brak), 50):
        part = brak[i:i + 50]
        j = get("https://pl.wikipedia.org/w/api.php?action=query&prop=pageprops&ppprop=wikibase_item&redirects=1&format=json&maxlag=5&titles="
                + urllib.parse.quote("|".join(part)))
        if j is None or "error" in j:
            continue
        mapa = {}
        for norm in (j.get("query", {}).get("normalized") or []):
            mapa[norm["to"]] = norm["from"]
        red = {x["to"]: x["from"] for x in (j.get("query", {}).get("redirects") or [])}
        for p in (j.get("query", {}).get("pages") or {}).values():
            q = (p.get("pageprops") or {}).get("wikibase_item")
            t = p.get("title")
            t = red.get(t, t)
            t = mapa.get(t, t)
            if q and t:
                t2q[t] = q
        for t in part:
            t2q.setdefault(t, "")
        zapisz()
        time.sleep(1.5)
    wszystkie = sorted(set(q for q in list(t2q.values()) + list(qidy) if q))
    brak = [q for q in wszystkie if q not in q2d]
    for i in range(0, len(brak), 50):
        part = brak[i:i + 50]
        j = get("https://www.wikidata.org/w/api.php?action=wbgetentities&props=sitelinks|claims&format=json&maxlag=5&ids=" + "|".join(part))
        if j is None or "error" in j:
            continue
        for q, e in (j.get("entities") or {}).items():
            sl = sum(1 for s in (e.get("sitelinks") or {}) if s.endswith("wiki") and s not in ("commonswiki", "specieswiki", "metawiki", "wikidatawiki"))
            cl = e.get("claims") or {}
            q2d[q] = {"sl": sl, "her": 22 if "P1435" in cl else 0, "p18": 1 if "P18" in cl else 0}
        zapisz()
        time.sleep(1.5)
    zapisz()
    return t2q, q2d


def kretosc(pbf, kandydaci, tmp, promien_m=500, okno_m=2000):
    """kr 0–100 dla kandydatów (lista (id, lat, lon)): najbardziej kręta droga (primary…unclassified, utwardzona) w promieniu `promien_m`,
    miara = (długość / cięciwa − 1) / 0,3 w oknie ±okno_m/2 wzdłuż drogi. Zwraca {id: kr}."""
    pbf_d = os.path.join(tmp, "drogi-kr.osm.pbf")
    subprocess.run(["osmium", "tags-filter", pbf, "w/highway=primary,secondary,tertiary,unclassified", "-o", pbf_d, "--overwrite"], check=True)
    grid = collections.defaultdict(list)
    for (i, la, lo) in kandydaci:
        grid[(int(la / 0.01), int(lo / 0.015))].append((i, la, lo))
    wynik = {}
    with subprocess.Popen(["osmium", "export", pbf_d, "-f", "geojsonseq", "--geometry-types=linestring"], stdout=subprocess.PIPE, text=True, bufsize=1 << 20) as p:
        for ln in p.stdout:
            ln = ln.lstrip("\x1e").strip()
            if not ln.startswith("{"):
                continue
            try:
                f = json.loads(ln)
            except ValueError:
                continue
            pr = f.get("properties") or {}
            if pr.get("surface") in ("unpaved", "gravel", "dirt", "ground", "sand", "grass", "compacted", "fine_gravel"):
                continue
            pts = [(c[1], c[0]) for c in (f.get("geometry") or {}).get("coordinates") or []]
            if len(pts) < 3:
                continue
            dl = [0.0]
            for a, b in zip(pts, pts[1:]):
                dl.append(dl[-1] + haversine_m(a[0], a[1], b[0], b[1]))
            for k, (la, lo) in enumerate(pts):
                gk = (int(la / 0.01), int(lo / 0.015))
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        for (i, cla, clo) in grid.get((gk[0] + dx, gk[1] + dy), ()):
                            if haversine_m(la, lo, cla, clo) > promien_m:
                                continue
                            lo_i = k
                            while lo_i > 0 and dl[k] - dl[lo_i] < okno_m / 2: lo_i -= 1
                            hi_i = k
                            while hi_i < len(pts) - 1 and dl[hi_i] - dl[k] < okno_m / 2: hi_i += 1
                            dlug = dl[hi_i] - dl[lo_i]
                            if dlug < okno_m / 2:
                                continue
                            ciec = haversine_m(pts[lo_i][0], pts[lo_i][1], pts[hi_i][0], pts[hi_i][1])
                            kr = max(0.0, min(100.0, (dlug / max(ciec, 1.0) - 1.0) / 0.3 * 100.0))
                            if kr > wynik.get(i, -1):
                                wynik[i] = round(kr, 1)
    return wynik


OPIS_OSM = ("description", "description:pl", "inscription", "image", "wikimedia_commons")


def klasyfikuj_osm(p):
    """Tagi OSM -> (grupa k, nazwa, podtyp) albo None. Nazwa pusta = brak nazwy własnej (wpis zwykły dostaje nazwę z typu w miejsca-poi)."""
    nazwa = (p.get("name:pl") or p.get("name") or "").strip()
    if p.get("historic") == "wayside_cross": return "krzyze", nazwa or "Krzyż przydrożny", "cross"
    if p.get("historic") == "wayside_shrine": return "krzyze", nazwa or "Kapliczka przydrożna", "shrine"
    if p.get("mountain_pass") == "yes" or p.get("natural") == "saddle": return ("przelecze", nazwa, "pass") if nazwa else None
    if p.get("tourism") == "viewpoint" or p.get("man_made") == "lighthouse" or (p.get("man_made") == "tower" and p.get("tower:type") in ("observation", "lighthouse")):
        return "widoki", nazwa, "view"
    if p.get("natural") == "waterfall" or p.get("waterway") == "waterfall": return ("przyroda", nazwa, "waterfall") if nazwa else None
    if p.get("natural") == "cave_entrance": return ("przyroda", nazwa, "cave") if nazwa else None
    if p.get("natural") == "peak": return ("przyroda", nazwa, "peak") if nazwa else None
    if p.get("tourism") == "museum": return ("muzea", nazwa, "museum") if nazwa else None
    if p.get("historic") in ("castle", "manor", "palace", "fort") or p.get("castle_type"): return ("zamki", nazwa, "castle") if nazwa else None
    if p.get("heritage") or p.get("heritage:operator"): return ("zabytki", nazwa, "heritage") if nazwa else None
    if p.get("historic") == "ruins": return "atrakcje", nazwa or "Ruiny", "ruins"
    if p.get("tourism") == "attraction": return "atrakcje", nazwa or "Atrakcja", "attraction"
    return None


def srodek_geom(g):
    t, c = g.get("type"), g.get("coordinates")
    if not c: return None
    if t == "Point": return (c[1], c[0])
    pts = c if t == "LineString" else c[0] if t == "Polygon" else c[0][0] if t == "MultiPolygon" else None
    if not pts: return None
    if t != "LineString" and len(pts) > 1 and pts[0] == pts[-1]: pts = pts[:-1]
    return (sum(q[1] for q in pts) / len(pts), sum(q[0] for q in pts) / len(pts))


def wiersze_osm(sciezka):
    """Wiersze z ciekawe-osm.jsonl (geojsonseq z osmium export po rozszerzonym filtrze)."""
    out = []
    with open(sciezka, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip().lstrip("\x1e")
            if not ln: continue
            try:
                ft = json.loads(ln)
            except ValueError:
                continue
            p = ft.get("properties") or {}
            kl = klasyfikuj_osm(p)
            if not kl: continue
            c = srodek_geom(ft.get("geometry") or {})
            if c is None: continue
            k, nazwa, sub = kl
            r = {"n": nazwa[:150], "lat": round(c[0], 5), "lon": round(c[1], 5), "k": k, "t": "", "sub": sub, "src": "osm"}
            if p.get("wikidata", "").startswith("Q"): r["wd"] = p["wikidata"]
            wp = p.get("wikipedia") or ""
            if wp.startswith("pl:"): r["w"] = "https://pl.wikipedia.org/wiki/" + urllib.parse.quote(wp[3:].replace(" ", "_"))
            try:
                if p.get("ele"): r["ele"] = int(float(str(p["ele"]).replace(",", ".").split()[0]))
            except ValueError:
                pass
            if any(p.get(x) for x in REF_REJESTRU): r["her"] = 22
            elif p.get("heritage") or p.get("heritage:operator"): r["her"] = 12
            if any(p.get(x) for x in OPIS_OSM): r["opis_osm"] = 1
            out.append(r)
    return out


def wiersze_wiki(miejsca):
    out = []
    for m in miejsca:
        try:
            lat, lon = float(m["lat"]), float(m["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        n = str(m.get("n") or "").strip()
        if not n: continue
        r = {"n": n[:150], "lat": round(lat, 5), "lon": round(lon, 5), "k": str(m.get("g") or ""), "t": str(m.get("o") or "")[:200], "src": "wiki",
             "sub": "wiki", "_tytul": str(m.get("t") or "").strip()}
        if str(m.get("z") or "").startswith("https://"): r["z"] = str(m["z"])[:300]
        if r["_tytul"]: r["w"] = "https://pl.wikipedia.org/wiki/" + urllib.parse.quote(r["_tytul"].replace(" ", "_"))
        if m.get("d"): r["d"] = int(m["d"])
        out.append(r)
    return out


POLA_WYJSCIA = ("n", "lat", "lon", "k", "t", "z", "w", "d", "sl", "wd", "her", "ele", "kr", "src", "s")


def wczytaj_wykluczenia(sciezka):
    """Plik wykluczeń (zachowywany między budowami): lista wpisów {"n": nazwa, "lat": .., "lon": ..} ręcznie uznanych za niewłaściwe; dopasowanie po nazwie
    i położeniu (ok. 50 m). Brak pliku = brak wykluczeń."""
    try:
        return [w for w in json.load(open(sciezka, encoding="utf-8")) if isinstance(w, dict) and "lat" in w and "lon" in w]
    except (OSError, ValueError, TypeError):
        return []


def czy_wykluczony(r, wyk):
    return any((w.get("n") or "").strip().lower() == r["n"].strip().lower() and haversine_m(r["lat"], r["lon"], w["lat"], w["lon"]) <= DEDUP_PUNKT_M for w in wyk)


def zbuduj(miejsca, osm_jsonl, pbf, cache, tmp, bbox=None, wikidata=True, prog=PROG, wykluczenia=""):
    """Zwraca (ciekawe, miejsca_poi, raport). Bez sieci i bez PBF kuracja liczy się na tym, co jest (zubożona punktacja)."""
    rows = wiersze_wiki(miejsca)
    if osm_jsonl and os.path.isfile(osm_jsonl):
        rows += wiersze_osm(osm_jsonl)
    if bbox:
        rows = [r for r in rows if bbox[0] <= r["lat"] <= bbox[2] and bbox[1] <= r["lon"] <= bbox[3]]
    wyk = wczytaj_wykluczenia(wykluczenia) if wykluczenia else []
    if wyk:
        rows = [r for r in rows if not czy_wykluczony(r, wyk)]
    for i, r in enumerate(rows):
        r["_id"] = i
    if wikidata:
        t2q, q2d = wikidata_hurtowo([r["_tytul"] for r in rows if r.get("_tytul")], [r["wd"] for r in rows if r.get("wd")], cache)
        for r in rows:
            q = r.get("wd") or t2q.get(r.get("_tytul", ""), "")
            if q:
                r["wd"] = q
                dd = q2d.get(q)
                if dd:
                    r["sl"] = dd["sl"]
                    if dd["her"]: r["her"] = max(r.get("her", 0), dd["her"])
                    if dd["p18"]: r["p18"] = 1
    if pbf and os.path.isfile(pbf):
        kand = [(r["_id"], r["lat"], r["lon"]) for r in rows if r["k"] in GRUPY_MOTO]
        if kand:
            kr = kretosc(pbf, kand, tmp)
            for r in rows:
                if r["_id"] in kr: r["kr"] = kr[r["_id"]]
    wybrane, stat = kuracja(rows, prog)
    ids = set(r["_id"] for r in wybrane)
    wyj = [{k: r[k] for k in POLA_WYJSCIA if k in r and r[k] not in (None, "")} for r in sorted(wybrane, key=lambda r: (-r["s"], r["n"]))]
    poi = [{"n": r["n"], "lat": r["lat"], "lon": r["lon"], "k": {"cross": "krzyze", "shrine": "kapliczki", "ruins": "ruiny"}.get(r.get("sub"), r["k"])}
           for r in rows if r["_id"] not in ids and r["n"]]
    raport = {"wejscie": len(rows), "wybrane": len(wyj), "do_miejsca_poi": len(poi), "prog": prog, "statystyki": dict(stat),
              "wykluczonych_recznie": len(wyk), "wedlug_grup": dict(collections.Counter(r["k"] for r in wyj)), "wedlug_zrodla": dict(collections.Counter(r.get("src") for r in wyj))}
    return wyj, poi, raport
