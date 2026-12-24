#!/usr/bin/env python3
"""Etap budowy kafli Apex: z eksportu osmium (GeoJSON Seq) robi warstwy o ustalonym schemacie.
Użycie: prep-vector.py <rodzaj> wejscie.jsonl wyjscie.jsonl
rodzaj: roads | building | landcover | water | waterway | rail | place | poi | granica | wybrzeze | tree | znaki | ferry | las
Schemat (źródło warstw w stylach Apex):
  roads(highway,name,ref,kr)  kr = krętość 0..1 (jak w grafie: zakręty/km), 0 dla odcinków < 120 m
  building(h)                 wysokość w metrach (height, building:levels*3, domyślnie 6)
                              APEX_BUDYNKI=uproszczone: odrzuca budynki poniżej APEX_BUDYNKI_MIN_M2 (domyślnie 40) i nie niesie wysokości (h=6);
                              APEX_BUDYNKI=wyl: bez budynków; pelne lub brak zmiennej: jak dotąd
  landcover(class)            wood grass farmland wetland residential industrial park
  water(class) waterway(class) rail() place(name,class) poi(name,amenity,fee | highway=traffic_signals; stacja paliw: name = nazwa, a bez niej marka lub operator)   poi: punkty i powierzchnie (środek), fee = yes/no tylko dla parkingów
  Dodatki profilu (29.11, włączane zmiennymi środowiskowymi z agenta map):
  tree()                      drzewa: punkty natural=tree i punkty co ~12 m wzdłuż szpalerów natural=tree_row (APEX_SZPALERY=1);
                              APEX_DRZEWA_PAS_M=150 + APEX_ROADS_JSONL=plik: tylko punkty w pasie ok. 150 m od dróg
  las                         (30.11) drzewa „rozsypane” w lasach: wejście = landcover.jsonl, punkty tylko w wielokątach class=wood (siatka z przesunięciem,
                              z uwzględnieniem dziur); gęstość z budżetu APEX_LAS_MB (domyślnie 0 = wyłączone) i APEX_LAS_B_NA_DRZEWO (bajtów w kaflach na drzewo)
  znaki(k)                    k = stop | give_way | level_crossing | ford (punkt, dla drogi z fordem: środek)
  ferry(name)                 linie route=ferry
  poi(natural=peak|spring, name, ele)   szczyty i źródła w warstwie poi
  roads: APEX_ROADS_ATTR=lista z: tunele (tunnel=1), limity (maxspeed km/h), pasy (lanes, turn:lanes), gruntowe (unpaved=1)
  Kafle przeglądowe do z5 (APEX_PRZEGLAD=1, 29.11; wyłączane MAPA_APEX_PRZEGLAD=0):
  granica(lvl)                linie granicy państwa (lvl 2, od z0) i województw (lvl 4, od z4); pierścienie obszarów boundary=administrative
  wybrzeze()                  linia brzegowa (natural=coastline), od z0
  APEX_TLO=1 (tło Europy)      granica lvl 2 i wybrzeze dopiero od z9 (do z8 rysuje je Natural Earth)
  water, place                z jawnym minzoom: duże jeziora (>= 20 km²) od z4, stolica i miasta >= 500 tys. od z3, pozostałe miasta od z5
Tylko standardowa biblioteka."""
import json, math, os, sys

def lines(path):
    with open(path, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip().lstrip("\x1e")
            if ln: yield json.loads(ln)

def kr(coords):
    length = turn = 0.0; prev = None
    for a, b in zip(coords, coords[1:]):
        dx = (b[0]-a[0])*111320*math.cos(math.radians(a[1])); dy = (b[1]-a[1])*110540
        l = math.hypot(dx, dy)
        if l < 1: continue
        h = math.degrees(math.atan2(dx, dy)); length += l
        if prev is not None:
            t = abs((h-prev+180) % 360-180)
            if t < 100: turn += t
        prev = h
    if length < 120: return 0.0
    return round(min(1.0, (turn/(length/1000))/900), 2)

def ring_area_m2(ring):
    """Pole pierścienia (lon, lat) w m² (rzut równoodległościowy wokół średniej szerokości)."""
    if len(ring) < 4: return 0.0
    lat0 = sum(c[1] for c in ring) / len(ring)
    kx, ky = 111320*math.cos(math.radians(lat0)), 110540
    s = 0.0
    for a, b in zip(ring, ring[1:]):
        s += (a[0]*kx)*(b[1]*ky) - (b[0]*kx)*(a[1]*ky)
    return abs(s) / 2

def area_m2(g):
    polys = [g["coordinates"]] if g.get("type") == "Polygon" else (g.get("coordinates") or [])
    return sum(max(0.0, ring_area_m2(p[0]) - sum(ring_area_m2(h) for h in p[1:])) for p in polys if p)

def centroid(g):
    """Środek powierzchni (średnia wierzchołków pierwszego pierścienia największego wielokąta) jako Point albo None."""
    polys = [g["coordinates"]] if g.get("type") == "Polygon" else (g.get("coordinates") or [])
    polys = [p for p in polys if p and p[0]]
    if not polys: return None
    ring = max(polys, key=lambda p: ring_area_m2(p[0]))[0]
    pts = ring[:-1] if len(ring) > 1 and ring[0] == ring[-1] else ring
    return {"type": "Point", "coordinates": [sum(c[0] for c in pts)/len(pts), sum(c[1] for c in pts)/len(pts)]}

def dist_xy(a, b):
    """Odległość (m) dwóch punktów (lon, lat) – rzut równoodległościowy."""
    k = math.cos(math.radians((a[1] + b[1]) / 2))
    return math.hypot((b[0] - a[0]) * 111320.0 * k, (b[1] - a[1]) * 110540.0)

def co_n_metrow(coords, krok):
    """Punkty (lon, lat) co `krok` m wzdłuż linii, z pierwszym punktem; ostatni wierzchołek tylko gdy dalej niż pół kroku."""
    if not coords: return []
    out = [coords[0]]; reszta = krok
    for a, b in zip(coords, coords[1:]):
        d = dist_xy(a, b)
        if d <= 0: continue
        poz = reszta
        while poz <= d:
            t = poz / d
            out.append([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t])
            poz += krok
        reszta = poz - d
    return out

CELA_M = 100.0
def klucz_komorki(lon, lat):
    """Komórka siatki 100 m (stałe przeliczenie dla szerokości ~52°, wystarczy dla Polski)."""
    return (int(lon * 68500.0 // CELA_M) << 32) | (int(lat * 110540.0 // CELA_M) & 0xFFFFFFFF)

def siatka_drog(sciezka):
    """Zbiór komórek 100 m, przez które przechodzą drogi z pliku jsonl (próbki co ~50 m)."""
    kom = set()
    for f in lines(sciezka):
        g = f.get("geometry") or {}
        if g.get("type") != "LineString": continue
        for pkt in co_n_metrow(g["coordinates"], 50.0) or []:
            kom.add(klucz_komorki(pkt[0], pkt[1]))
        kom.add(klucz_komorki(*g["coordinates"][-1][:2]))
    return kom

def blisko_drogi(kom, lon, lat, promien_m):
    """Czy w odległości ok. `promien_m` (zaokrąglone do komórek 100 m: sąsiedzi 3×3 lub 5×5) jest droga."""
    r = 1 if promien_m <= 150 else int(math.ceil(promien_m / CELA_M))
    cx, cy = int(lon * 68500.0 // CELA_M), int(lat * 110540.0 // CELA_M)
    for dx in range(-r, r + 1):
        for dy in range(-r, r + 1):
            if ((cx + dx) << 32 | ((cy + dy) & 0xFFFFFFFF)) in kom: return True
    return False

def srodek_linii(coords):
    return coords[len(coords) // 2] if coords else None

def num(v, default=None):
    try: return float(str(v).split()[0].replace(",", "."))
    except Exception: return default

LAND = {"wood": ("natural", "wood"), "forest": ("landuse", "forest")}
def landclass(p):
    if p.get("natural") == "wood" or p.get("landuse") == "forest": return "wood"
    if p.get("natural") == "wetland": return "wetland"
    if p.get("landuse") in ("farmland", "orchard", "vineyard"): return "farmland"
    if p.get("landuse") in ("meadow", "grass", "village_green", "recreation_ground") or p.get("natural") in ("grassland", "scrub", "heath"): return "grass"
    if p.get("leisure") in ("park", "garden", "pitch", "playground") or p.get("landuse") == "cemetery": return "park"
    if p.get("landuse") in ("residential",): return "residential"
    if p.get("landuse") in ("industrial", "retail", "commercial"): return "industrial"
    return None


# ---------------------------------------------------------------- drzewa w lasach (30.11)
# Punkty „drzew” rozsypane w wielokątach class=wood, żeby las na z15 nie był pustą plamą. To dekoracja (nie dane OSM): gęstość z budżetu rozmiaru mapy,
# siatka w metrach (globalna, więc sąsiednie lasy się nie nakładają), przesunięcie każdego punktu deterministyczne (te same wejście i budżet = ten sam wynik).
LAS_SZER_REF = 52.0          # szerokość odniesienia do przeliczenia stopni na metry (równomierna siatka w całej Polsce)

def _las_pierscienie(g):
    polys = [g["coordinates"]] if g.get("type") == "Polygon" else (g.get("coordinates") or [])
    for poly in polys:
        for ring in poly:
            if len(ring) >= 4:
                yield ring

def las_punkty(g, s):
    """Punkty co ok. s metrów (z przesunięciem do ±0,35 s) wewnątrz wielokąta g (parzysta-nieparzysta reguła: dziury wyłączone). Generator [lon, lat]."""
    mx = 111320.0 * math.cos(math.radians(LAS_SZER_REF)); my = 110574.0
    kr_ = {}                                   # numer wiersza siatki -> lista przecięć x (w metrach)
    for ring in _las_pierscienie(g):
        pts = [(c[0] * mx, c[1] * my) for c in ring]
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            if y1 == y2: continue
            if y1 > y2: x1, y1, x2, y2 = x2, y2, x1, y1
            for iy in range(math.ceil(y1 / s), math.floor(y2 / s) + 1):
                y = iy * s
                if y1 <= y < y2:
                    kr_.setdefault(iy, []).append(x1 + (x2 - x1) * (y - y1) / (y2 - y1))
    for iy, xs in kr_.items():
        xs.sort()
        for a, b in zip(xs[0::2], xs[1::2]):
            for ix in range(math.ceil(a / s), math.floor(b / s) + 1):
                h = (ix * 73856093 ^ iy * 19349663) & 0xFFFFFFFF
                dx = ((h & 0xFFFF) / 65535.0 - 0.5) * 0.7 * s
                dy = (((h >> 16) & 0xFFFF) / 65535.0 - 0.5) * 0.3 * s      # w pionie mniej (±0,15 s): punkt nie wychodzi za brzeg o więcej niż ok. 1 piksel z15
                x = ix * s + dx
                if not (a <= x <= b): continue
                yield [round(x / mx, 6), round((iy * s + dy) / my, 6)]

def las_main(src, dst):
    mb = num(os.environ.get("APEX_LAS_MB"), 0.0) or 0.0
    if mb <= 0:
        open(dst, "w").close(); return
    b_na = num(os.environ.get("APEX_LAS_B_NA_DRZEWO"), 4.6) or 4.6
    s_min, s_max = 12.0, 200.0
    pole = 0.0
    for f in lines(src):                          # przebieg 1: powierzchnia lasów
        g = f.get("geometry") or {}
        if (f.get("properties") or {}).get("class") == "wood" and g.get("type") in ("Polygon", "MultiPolygon"):
            pole += area_m2(g)
    if pole <= 0:
        open(dst, "w").close(); return
    n_max = mb * 1e6 / b_na
    s = min(s_max, max(s_min, math.sqrt(pole / n_max)))
    n = 0
    with open(dst, "w", encoding="utf-8") as out:
        for f in lines(src):                      # przebieg 2: punkty
            g = f.get("geometry") or {}
            if (f.get("properties") or {}).get("class") != "wood" or g.get("type") not in ("Polygon", "MultiPolygon"):
                continue
            for q in las_punkty(g, s):
                out.write('{"type":"Feature","properties":{},"geometry":{"type":"Point","coordinates":[%s,%s]}}\n' % (q[0], q[1])); n += 1
    print("las: powierzchnia lasów %.0f km², odstęp %.1f m, drzew %d (budżet %.0f MB, %.1f B/drzewo)" % (pole / 1e6, s, n, mb, b_na), file=sys.stderr)

def main(kind, src, dst):
    if kind == "las":
        return las_main(src, dst)
    out = open(dst, "w", encoding="utf-8"); n = 0
    tryb = os.environ.get("APEX_BUDYNKI", "pelne")
    atr = set(x for x in os.environ.get("APEX_ROADS_ATTR", "").split(",") if x)     # tunele, limity, pasy, gruntowe
    szpalery = os.environ.get("APEX_SZPALERY") == "1"
    pas_m = num(os.environ.get("APEX_DRZEWA_PAS_M"), 0.0) or 0.0
    siatka = siatka_drog(os.environ["APEX_ROADS_JSONL"]) if (kind == "tree" and pas_m > 0 and os.environ.get("APEX_ROADS_JSONL")) else None
    min_m2 = num(os.environ.get("APEX_BUDYNKI_MIN_M2"), 40.0)
    przeglad = os.environ.get("APEX_PRZEGLAD") == "1"
    tlo = os.environ.get("APEX_TLO") == "1"     # tło Europy z Natural Earth do z8 (apex-ne-prep.py): granicę państwa i brzeg z OSM pokazujemy dopiero od z9, bez podwójnych linii
    for f in lines(src):
        p = f.get("properties") or {}; g = f.get("geometry") or {}
        props = None
        if kind == "roads" and g.get("type") == "LineString":
            props = {"highway": p.get("highway"), "kr": kr(g["coordinates"])}
            if p.get("name"): props["name"] = p["name"]
            if p.get("ref"): props["ref"] = p["ref"]
            if "tunele" in atr and p.get("tunnel") == "yes": props["tunnel"] = 1
            if "limity" in atr:
                v = num(p.get("maxspeed"))
                if v is not None and 5 <= v <= 200: props["maxspeed"] = int(v)
            if "pasy" in atr:
                v = num(p.get("lanes"))
                if v is not None and 1 <= v <= 16: props["lanes"] = int(v)
                if p.get("turn:lanes"): props["turn:lanes"] = str(p["turn:lanes"])[:60]
            if "gruntowe" in atr and p.get("surface") in ("unpaved", "gravel"): props["unpaved"] = 1
        elif kind == "building" and g.get("type") in ("Polygon", "MultiPolygon"):
            if tryb == "wyl" or (tryb == "uproszczone" and area_m2(g) < min_m2):
                continue
            h = 6 if tryb == "uproszczone" else (num(p.get("height")) or (num(p.get("building:levels"), 0) or 0)*3 or 6)
            props = {"h": round(min(h, 60), 1)}
        elif kind == "landcover" and g.get("type") in ("Polygon", "MultiPolygon"):
            c = landclass(p); props = {"class": c} if c else None
        elif kind == "water" and g.get("type") in ("Polygon", "MultiPolygon"):
            props = {"class": "lake"}
            if przeglad:    # jawny minzoom każdego obiektu (warstwa idzie od z0): duże jeziora od z4, reszta jak dotąd od z6
                out.write(json.dumps({"type": "Feature", "properties": props, "geometry": g, "tippecanoe": {"minzoom": 4 if area_m2(g) >= 20e6 else 6}})+"\n"); n += 1; props = None
        elif kind == "granica" and g.get("type") in ("Polygon", "MultiPolygon"):
            lvl = int(num(p.get("admin_level"), 0) or 0)
            if p.get("boundary") == "administrative" and lvl in (2, 4):
                polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
                linie = [ring for poly in polys for ring in poly if len(ring) >= 2]
                if linie:
                    out.write(json.dumps({"type": "Feature", "properties": {"lvl": lvl}, "geometry": {"type": "MultiLineString", "coordinates": linie},
                                          "tippecanoe": {"minzoom": (9 if tlo else 0) if lvl == 2 else 4, "maxzoom": 10}})+"\n"); n += 1
        elif kind == "wybrzeze" and g.get("type") == "LineString" and p.get("natural") == "coastline":
            props = {}
            out.write(json.dumps({"type": "Feature", "properties": props, "geometry": g, "tippecanoe": {"minzoom": 9 if tlo else 0, "maxzoom": 10}})+"\n"); n += 1; props = None
        elif kind == "waterway" and g.get("type") == "LineString":
            props = {"class": p.get("waterway") or "stream"}
        elif kind == "rail" and g.get("type") == "LineString":
            props = {"class": "rail"}
        elif kind == "place" and g.get("type") == "Point" and p.get("name"):
            props = {"name": p["name"], "class": p.get("place")}
            # Ważność nazw: miasta od z6, miasteczka od z8, wsie od z11, dzielnice od z13. Bez tego
            # --drop-densest-as-needed wycina w gęstych okolicach (Śląsk) także miasta przy oddaleniu.
            mz = {"city": 6, "town": 8, "village": 11, "suburb": 13}.get(p.get("place"))
            if przeglad and p.get("place") == "city":     # przegląd do z5: stolica i miasta >= 500 tys. od z3, pozostałe miasta od z5
                mz = 3 if (p.get("capital") == "yes" or (num(p.get("population"), 0) or 0) >= 500000) else 5
            if mz: out.write(json.dumps({"type": "Feature", "properties": props, "geometry": g, "tippecanoe": {"minzoom": mz}}, ensure_ascii=False)+"\n"); n += 1; props = None
        elif kind == "tree" and g.get("type") in ("Point", "LineString"):
            if g["type"] == "Point":
                pts = [g["coordinates"]]
            elif szpalery and p.get("natural") == "tree_row":
                pts = co_n_metrow(g["coordinates"], 12.0)
            else:
                pts = []
            for q in pts:
                if siatka is not None and not blisko_drogi(siatka, q[0], q[1], pas_m): continue
                out.write(json.dumps({"type": "Feature", "properties": {}, "geometry": {"type": "Point", "coordinates": [round(q[0], 6), round(q[1], 6)]}})+"\n"); n += 1
            continue
        elif kind == "znaki" and g.get("type") in ("Point", "LineString"):
            k = "stop" if p.get("highway") == "stop" else "give_way" if p.get("highway") == "give_way" else \
                "level_crossing" if p.get("railway") == "level_crossing" else "ford" if p.get("ford") == "yes" else None
            q = g["coordinates"] if g["type"] == "Point" else srodek_linii(g["coordinates"])
            if k and q:
                g = {"type": "Point", "coordinates": q}; props = {"k": k}
        elif kind == "ferry" and g.get("type") == "LineString":
            props = {"k": "ferry"}
            if p.get("name"): props["name"] = p["name"]
        elif kind == "poi" and p.get("natural") in ("peak", "spring") and g.get("type") == "Point":
            props = {"natural": p["natural"], "name": p.get("name", "")}
            ele = num(p.get("ele")) if p["natural"] == "peak" else None
            if ele is not None and -500 <= ele <= 9000: props["ele"] = int(round(ele))
        elif kind == "poi" and p.get("highway") == "traffic_signals" and g.get("type") == "Point":
            props = {"highway": "traffic_signals"}     # sygnalizacja świetlna (warstwa poi, od z14)
        elif kind == "poi" and g.get("type") in ("Point", "Polygon", "MultiPolygon"):
            if g["type"] != "Point":
                g = centroid(g)
                if g is None: continue
            props = {"amenity": p.get("amenity"), "name": p.get("name", "")}
            if p.get("amenity") == "fuel" and not props["name"]:   # stacja bez nazwy: marka albo operator (etykieta na mapie)
                props["name"] = (p.get("brand") or p.get("operator") or "").strip()
            if p.get("amenity") == "parking" and p.get("fee") in ("yes", "no"): props["fee"] = p["fee"]
        if props is not None:
            feat = {"type": "Feature", "properties": props, "geometry": g}
            if kind == "poi" and (props.get("amenity") == "parking" or props.get("highway") == "traffic_signals"): feat["tippecanoe"] = {"minzoom": 14}   # parkingi i światła od z14 (stacje od z12 nie giną w gęstych kaflach)
            out.write(json.dumps(feat, ensure_ascii=False)+"\n"); n += 1
    out.close(); print(kind, n, file=sys.stderr)

if __name__ == "__main__":
    if len(sys.argv) != 4: sys.exit(__doc__)
    main(*sys.argv[1:])
