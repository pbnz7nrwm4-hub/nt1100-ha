#!/usr/bin/env python3
"""Kuracja „Ciekawe”: liczy punktację wyjątkowości i pokazuje, ile wpisów przejdzie próg. TYLKO ODCZYT wejścia.

Użycie:
  python3 ciekawe-kuracja-licz.py ciekawe.json [ciekawe-osm.jsonl] [--prog 30] [--komorka 10] [--limit 10] [--promien 20]
  python3 ciekawe-kuracja-licz.py --test        (dane syntetyczne, samokontrola)

ciekawe.json: lista wpisów {n,lat,lon,k,t,z,w} albo {"miejsca":[...]}; pola opcjonalne, gdy generator je doda:
  d (bajty artykułu), sl (liczba wersji językowych z Wikidata), her (0/1/2 rejestr zabytków), wd (QID),
  ele (m n.p.m.), kr (0-100 kręta droga w 500 m), src ('wiki'/'osm').
ciekawe-osm.jsonl: geojsonseq z `osmium export` (tagi w properties) – wtedy punktacja używa tagów OSM.
Wagi poniżej = PROPOZYCJA do strojenia na prawdziwych danych, nie fakt.
"""
import json, math, re, sys, random, collections

W = dict(wiki=20, opis=8, zdjecie=10, dl_max=15, sl_max=15, her1=12, her2=22, wd=8, tag_opis=4,
         generyk=-40, bez_nazwy=-40, kr_max=15, kr_dla=("widoki", "przelecze", "przyroda"), blisko_drogi=0)
TYP = {"zamki": 18, "przelecze": 16, "widoki": 14, "przyroda": 12, "muzea": 10, "zabytki": 6, "atrakcje": 4, "krzyze": 0}
GENERYCZNE = {"krzyż przydrożny", "krzyż", "kapliczka", "kapliczka przydrożna", "pomnik", "figura", "figura przydrożna", "atrakcja",
              "ruiny", "tablica pamiątkowa", "obelisk", "cmentarz", "mogiła", "punkt widokowy", "wieża", "grota", "źródło"}
OBSZARY = {"Bieruń": (50.09, 19.09), "Katowice": (50.2649, 19.0238), "Pszczyna": (49.98, 18.95)}


def norm(s): return re.sub(r"\s+", " ", (s or "").strip().lower())


def km(a, b, c, d):
    p = math.pi / 180
    x = math.sin((c - a) * p / 2) ** 2 + math.cos(a * p) * math.cos(c * p) * math.sin((d - b) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(x))


def z_tagow(p, lat, lon):
    """Wiersz z tagów OSM (geojson properties) – grupa jak w generatorze + pola kuracji."""
    h = p.get("heritage")
    her = 2 if (h in ("1", "2") or p.get("ref:rejestr") or p.get("ref:zabytek")) else (1 if p.get("heritage:operator") or p.get("ref:nid") else 0)
    if p.get("historic") == "wayside_cross": k = "krzyze"
    elif p.get("historic") in ("castle", "manor", "palace", "fort", "fortress"): k = "zamki"
    elif p.get("historic") == "ruins": k = "zamki"
    elif p.get("tourism") == "viewpoint" or p.get("tower:type") == "observation" or p.get("man_made") == "lighthouse": k = "widoki"
    elif p.get("mountain_pass") == "yes" or p.get("natural") == "saddle": k = "przelecze"
    elif p.get("waterway") == "waterfall" or p.get("natural") in ("cave_entrance", "peak", "rock"): k = "przyroda"
    elif p.get("tourism") == "museum": k = "muzea"
    else: k = "atrakcje"
    ele = None
    try: ele = float(str(p.get("ele", "")).replace(",", ".").split()[0]) if p.get("ele") else None
    except ValueError: pass
    if p.get("natural") == "peak" and (ele or 0) < 600: return None          # szczyty tylko z wysokością >= 600 m
    opis = any(p.get(x) for x in ("description", "inscription", "image", "wikimedia_commons"))
    return {"n": p.get("name:pl") or p.get("name") or "", "lat": lat, "lon": lon, "k": k, "t": "", "her": her, "wd": p.get("wikidata", ""),
            "ele": ele, "src": "osm", "_tag_opis": opis, "w": ("x" if p.get("wikipedia") else "")}


def srodek(g):
    t, c = g.get("type"), g.get("coordinates")
    if not c: return None
    if t == "Point": return c[1], c[0]
    pts = c if t == "LineString" else c[0] if t == "Polygon" else c[0][0] if t == "MultiPolygon" else None
    if not pts: return None
    return sum(q[1] for q in pts) / len(pts), sum(q[0] for q in pts) / len(pts)


def punkty(r):
    """-> (suma, składniki) – składniki do wglądu w „dlaczego”."""
    c = {}
    k, nazwa = r.get("k", ""), norm(r.get("n"))
    c["typ"] = TYP.get(k, 4)
    wiki = bool(r.get("w")) and r.get("src") != "osm_bez_wiki"
    if wiki: c["wiki"] = W["wiki"]
    t = len((r.get("t") or "").strip())
    if t >= 20: c["opis"] = W["opis"]
    if r.get("z"): c["zdjecie"] = W["zdjecie"]
    if r.get("d"): c["dlugosc"] = round(min(W["dl_max"], 15 * math.log10(max(r["d"], 1) / 1000 + 1) / math.log10(41)), 1)   # 40 kB = max
    elif t: c["dlugosc"] = round(min(8, t / 25), 1)                                        # zastępnik, gdy brak `d`
    if r.get("sl"): c["wersje"] = round(min(W["sl_max"], 3 * math.log2(1 + r["sl"])), 1)
    if r.get("her") == 2: c["zabytek"] = W["her2"]
    elif r.get("her") == 1: c["zabytek"] = W["her1"]
    if r.get("wd"): c["wikidata"] = W["wd"]
    if r.get("_tag_opis"): c["tag_opis"] = W["tag_opis"]
    if r.get("ele") and k == "przelecze": c["wysokosc"] = min(6, r["ele"] / 250)
    if r.get("ele") and k == "przyroda" and r["ele"] >= 1000: c["wysokosc"] = min(8, r["ele"] / 300)
    if r.get("kr") and k in W["kr_dla"]: c["kretosc"] = round(W["kr_max"] * min(100, r["kr"]) / 100, 1)
    if not nazwa: c["bez_nazwy"] = W["bez_nazwy"]
    elif nazwa in GENERYCZNE and not (r.get("her") or r.get("wd") or wiki): c["generyk"] = W["generyk"]
    return round(sum(c.values()), 1), c


def wczytaj(sciezka, jsonl=None):
    d = json.load(open(sciezka, encoding="utf-8"))
    rows = d["miejsca"] if isinstance(d, dict) else d
    if jsonl:
        for ln in open(jsonl, encoding="utf-8"):
            ln = ln.strip().lstrip("\x1e")
            if not ln: continue
            try: f = json.loads(ln)
            except ValueError: continue
            c = srodek(f.get("geometry") or {})
            r = z_tagow(f.get("properties") or {}, *c) if c else None
            if r: rows.append(r)
    return rows


def dedup(rows, m=0.05):
    """Ten sam punkt w 50 m (albo ta sama nazwa w 1 km) -> zostaje wyższy wynik; wpisy z Wikipedii mają pierwszeństwo przy remisie."""
    rows = sorted(rows, key=lambda r: (-r["_s"], r.get("src") == "osm"))
    kafel = collections.defaultdict(list); out = []
    for r in rows:
        gx, gy = int(r["lon"] * 20), int(r["lat"] * 20)
        ok = True
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for q in kafel[(gx + dx, gy + dy)]:
                    d = km(r["lat"], r["lon"], q["lat"], q["lon"])
                    if d <= m or (d <= 1 and norm(q["n"]) == norm(r["n"]) and norm(r["n"])):
                        ok = False; break
                if not ok: break
            if not ok: break
        if ok: kafel[(gx, gy)].append(r); out.append(r)
    return out


def komorki(rows, boki=10, limit=10):
    """Limit na komórkę siatki ~boki x boki km; zwraca (zostają, ucięte)."""
    dl = boki / 111.0; zost = []; licz = collections.Counter()
    for r in sorted(rows, key=lambda r: -r["_s"]):
        key = (int(r["lat"] / dl), int(r["lon"] * math.cos(math.radians(52)) / dl))
        if licz[key] < limit: licz[key] += 1; zost.append(r)
    return zost, len(rows) - len(zost)


def wyswietl(r, lat, lon): return r["_s"] - 1.2 * km(lat, lon, r["lat"], r["lon"])    # wzór sortowania w promieniu


def linia(r, lat=None, lon=None):
    s = "%5.1f  %-34s %-9s %s" % (r["_s"], (r["n"] or "(bez nazwy)")[:34], r.get("k", ""), ",".join("%s%+g" % (a, b) for a, b in r["_c"].items()))
    return s + ("  %.1f km" % km(lat, lon, r["lat"], r["lon"]) if lat else "")


def raport(rows, prog=30, boki=10, limit=10, promien=20, wyj=print):
    for r in rows: r["_s"], r["_c"] = punkty(r)
    wyj("WPISÓW WEJŚCIE: %d" % len(rows))
    hist = collections.Counter(max(-40, min(80, int(r["_s"] // 10 * 10))) for r in rows)
    wyj("\nROZKŁAD PUNKTÓW (przedział od, liczba):")
    for b in sorted(hist): wyj("  %4d..%-4d %7d  %s" % (b, b + 9, hist[b], "#" * min(60, max(1, hist[b] * 60 // max(hist.values())))))
    po = [r for r in rows if r["_s"] >= prog]
    po2 = dedup(po); fin, ucieto = komorki(po2, boki, limit)
    wyj("\nPRÓG %g: przechodzi %d; po deduplikacji %d; po limicie %d/komórkę %dx%d km: %d (ucięte %d)" % (prog, len(po), len(po2), limit, boki, boki, len(fin), ucieto))
    wg = collections.Counter(r.get("k", "") for r in fin)
    wyj("Wg grup (finał): " + ", ".join("%s %d" % kv for kv in wg.most_common()))
    wyj("Zmiana progu (po dedup., przed limitem): " + ", ".join("%d→%d" % (p, len(dedup([r for r in rows if r["_s"] >= p]))) for p in (20, 25, 30, 35, 40, 50)))
    wyj("\nOKOLICA %d km: wszystkie | >=próg | po dedup+limit | pokazane domyślnie (max 15)" % promien)
    for nm, (la, lo) in OBSZARY.items():
        w = [r for r in rows if km(la, lo, r["lat"], r["lon"]) <= promien]
        f = [r for r in fin if km(la, lo, r["lat"], r["lon"]) <= promien]
        wyj("  %-9s %5d | %4d | %3d | %2d" % (nm, len(w), sum(r["_s"] >= prog for r in w), len(f), min(15, len(f))))
    wyj("\n15 TOP (cały kraj):"); [wyj("  " + linia(r)) for r in sorted(fin, key=lambda r: -r["_s"])[:15]]
    pod = sorted([r for r in rows if prog - 10 <= r["_s"] < prog], key=lambda r: -r["_s"])[:15]
    wyj("\n15 TUŻ POD PROGIEM (%g-%g):" % (prog - 10, prog)); [wyj("  " + linia(r)) for r in pod]
    for nm, (la, lo) in OBSZARY.items():
        l = sorted([r for r in fin if km(la, lo, r["lat"], r["lon"]) <= promien], key=lambda r: -wyswietl(r, la, lo))[:5]
        wyj("\nTOP 5 %s (kolejność = punkty - 1,2*km):" % nm); [wyj("  " + linia(r, la, lo)) for r in l]
    return fin


def test():
    random.seed(7); rows = []
    for i in range(3000):      # krzyże bez opisu, w tym duplikaty
        la, lo = 49 + random.random() * 4, 15 + random.random() * 7
        rows.append({"n": "Krzyż przydrożny", "lat": la, "lon": lo, "k": "krzyze", "t": ""})
        if i % 3 == 0: rows.append({"n": "Krzyż przydrożny", "lat": la + 0.0002, "lon": lo, "k": "krzyze", "t": ""})
    for i in range(300): rows.append({"n": "Ruiny", "lat": 50 + random.random(), "lon": 19 + random.random(), "k": "atrakcje", "t": ""})
    for i in range(400):       # Wikipedia: różne jakości
        la, lo = 49.5 + random.random() * 1.2, 18.5 + random.random() * 1.2
        r = {"n": "Miejsce %d" % i, "lat": la, "lon": lo, "k": random.choice(["zamki", "muzea", "widoki", "zabytki", "przyroda"]), "w": "https://pl.wikipedia.org/x", "t": ""}
        if random.random() < .3: r["t"] = "Opis miejsca, który ma ponad dwadzieścia znaków."
        if random.random() < .11: r["z"] = "https://upload.wikimedia.org/x.jpg"
        if random.random() < .3: r["d"] = random.randint(1000, 40000); r["sl"] = random.randint(1, 20)
        rows.append(r)
    rows.append({"n": "Zamek Testowy", "lat": 50.0, "lon": 19.0, "k": "zamki", "w": "x", "t": "Wielki zamek z długim opisem.", "z": "https://x", "d": 30000, "sl": 15, "her": 2, "wd": "Q1"})
    rows.append({"n": "Zamek Testowy", "lat": 50.0002, "lon": 19.0, "k": "atrakcje", "t": "", "src": "osm"})      # duplikat
    rows.append({"n": "Przełęcz Kretna", "lat": 50.09, "lon": 19.1, "k": "przelecze", "t": "", "ele": 700, "kr": 90, "wd": "Q2"})
    out = []; fin = raport(rows, wyj=out.append)
    txt = "\n".join(out)
    nazwy = [r["n"] for r in fin]
    assert nazwy.count("Zamek Testowy") == 1, "dedup"
    assert "Przełęcz Kretna" in nazwy, "przełęcz z krętą drogą powinna przejść"
    assert not any(r["n"] == "Krzyż przydrożny" for r in fin), "generyki bez rejestru nie przechodzą"
    assert len(fin) < 0.2 * len(rows), "kuracja ma wycinać większość"
    print(txt); print("\nTEST OK: %d z %d" % (len(fin), len(rows)))


def main():
    a = sys.argv[1:]
    if "--test" in a: return test()
    def opt(n, d, t=float): return t(a[a.index(n) + 1]) if n in a else d
    pos = [x for i, x in enumerate(a) if not x.startswith("--") and (i == 0 or not a[i - 1].startswith("--"))]
    if not pos: sys.exit(__doc__)
    raport(wczytaj(pos[0], pos[1] if len(pos) > 1 else None), opt("--prog", 30), opt("--komorka", 10), opt("--limit", 10, int), opt("--promien", 20))


if __name__ == "__main__":
    main()
