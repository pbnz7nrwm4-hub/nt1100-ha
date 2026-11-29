#!/usr/bin/env python3
"""Etap budowy kafli Apex: z eksportu osmium (GeoJSON Seq) robi warstwy o ustalonym schemacie.
Użycie: prep-vector.py <rodzaj> wejscie.jsonl wyjscie.jsonl
rodzaj: roads | building | landcover | water | waterway | rail | place | poi
Schemat (źródło warstw w stylach Apex):
  roads(highway,name,ref,kr)  kr = krętość 0..1 (jak w grafie: zakręty/km), 0 dla odcinków < 120 m
  building(h)                 wysokość w metrach (height, building:levels*3, domyślnie 6)
                              APEX_BUDYNKI=uproszczone: odrzuca budynki poniżej APEX_BUDYNKI_MIN_M2 (domyślnie 40) i nie niesie wysokości (h=6);
                              APEX_BUDYNKI=wyl: bez budynków; pelne lub brak zmiennej: jak dotąd
  landcover(class)            wood grass farmland wetland residential industrial park
  water(class) waterway(class) rail() place(name,class) poi(name,amenity,fee | highway=traffic_signals)   poi: punkty i powierzchnie (środek), fee = yes/no tylko dla parkingów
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

def main(kind, src, dst):
    out = open(dst, "w", encoding="utf-8"); n = 0
    tryb = os.environ.get("APEX_BUDYNKI", "pelne")
    min_m2 = num(os.environ.get("APEX_BUDYNKI_MIN_M2"), 40.0)
    for f in lines(src):
        p = f.get("properties") or {}; g = f.get("geometry") or {}
        props = None
        if kind == "roads" and g.get("type") == "LineString":
            props = {"highway": p.get("highway"), "kr": kr(g["coordinates"])}
            if p.get("name"): props["name"] = p["name"]
            if p.get("ref"): props["ref"] = p["ref"]
        elif kind == "building" and g.get("type") in ("Polygon", "MultiPolygon"):
            if tryb == "wyl" or (tryb == "uproszczone" and area_m2(g) < min_m2):
                continue
            h = 6 if tryb == "uproszczone" else (num(p.get("height")) or (num(p.get("building:levels"), 0) or 0)*3 or 6)
            props = {"h": round(min(h, 60), 1)}
        elif kind == "landcover" and g.get("type") in ("Polygon", "MultiPolygon"):
            c = landclass(p); props = {"class": c} if c else None
        elif kind == "water" and g.get("type") in ("Polygon", "MultiPolygon"):
            props = {"class": "lake"}
        elif kind == "waterway" and g.get("type") == "LineString":
            props = {"class": p.get("waterway") or "stream"}
        elif kind == "rail" and g.get("type") == "LineString":
            props = {"class": "rail"}
        elif kind == "place" and g.get("type") == "Point" and p.get("name"):
            props = {"name": p["name"], "class": p.get("place")}
            # Ważność nazw: miasta od z6, miasteczka od z8, wsie od z11, dzielnice od z13. Bez tego
            # --drop-densest-as-needed wycina w gęstych okolicach (Śląsk) także miasta przy oddaleniu.
            mz = {"city": 6, "town": 8, "village": 11, "suburb": 13}.get(p.get("place"))
            if mz: out.write(json.dumps({"type": "Feature", "properties": props, "geometry": g, "tippecanoe": {"minzoom": mz}}, ensure_ascii=False)+"\n"); n += 1; props = None
        elif kind == "poi" and p.get("highway") == "traffic_signals" and g.get("type") == "Point":
            props = {"highway": "traffic_signals"}     # sygnalizacja świetlna (warstwa poi, od z14)
        elif kind == "poi" and g.get("type") in ("Point", "Polygon", "MultiPolygon"):
            if g["type"] != "Point":
                g = centroid(g)
                if g is None: continue
            props = {"amenity": p.get("amenity"), "name": p.get("name", "")}
            if p.get("amenity") == "parking" and p.get("fee") in ("yes", "no"): props["fee"] = p["fee"]
        if props is not None:
            feat = {"type": "Feature", "properties": props, "geometry": g}
            if kind == "poi" and (props.get("amenity") == "parking" or props.get("highway") == "traffic_signals"): feat["tippecanoe"] = {"minzoom": 14}   # parkingi i światła od z14 (stacje od z12 nie giną w gęstych kaflach)
            out.write(json.dumps(feat, ensure_ascii=False)+"\n"); n += 1
    out.close(); print(kind, n, file=sys.stderr)

if __name__ == "__main__":
    if len(sys.argv) != 4: sys.exit(__doc__)
    main(*sys.argv[1:])
