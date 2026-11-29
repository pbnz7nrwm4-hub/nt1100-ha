#!/usr/bin/env python3
"""Tło Europy Środkowej z0–z8 dla paczki Apex (29.11, profil map: „Tło Europy Środkowej”; radar pogody i widok z daleka).
Z danych Natural Earth 1:10m (domena publiczna, https://www.naturalearthdata.com/about/terms-of-use/; GeoJSON z repozytorium
nvkelso/natural-earth-vector, tag v5.1.2) robi warstwy jsonl dla tippecanoe, ograniczone do prostokąta (domyślnie Polska ±5°).
Użycie: apex-ne-prep.py KATALOG_NE KATALOG_WYJSCIA [W,S,E,N]
Warstwy (każdy obiekt ma jawny tippecanoe.minzoom/maxzoom; Natural Earth podaje własne min_zoom):
  tlo_morze(–)         wypełnienie morza (ne_10m_ocean); ląd to tło stylu; maxzoom APEX_MORZE_MAXZOOM (domyślnie 8)
  tlo_brzeg(–)         linia brzegowa (ne_10m_coastline), do z8
  tlo_granica(t)       granice państw na lądzie (ne_10m_admin_0_boundary_lines_land), do z8
  tlo_jezioro(–)       jeziora (ne_10m_lakes + lakes_europe), od min_zoom NE, do z8
  tlo_rzeka(r)         rzeki Europy (ne_10m_rivers_europe), r = scalerank, do z8
  tlo_miasto(name,pop,cap)  miasta poza Polską (Polskę pokazuje warstwa place z OSM), nazwa po polsku (NAME_PL), do z8
  tlo_droga(–)         główne drogi (type = Major Highway) w Europie; w Polsce tylko do z5 (od z6 są drogi z OSM)
Tylko standardowa biblioteka."""
import json, math, os, sys

POLSKA_PLUS_5 = (8.85, 43.75, 29.35, 59.84)       # Polska (13.85–24.35 E, 48.75–54.84 N) ±5°
MAXZ = 8


def bbox_geom(g):
    xs, ys = [], []
    def rec(c):
        if c and isinstance(c[0], (int, float)):
            xs.append(c[0]); ys.append(c[1])
        else:
            for x in c: rec(x)
    rec(g.get("coordinates") or [])
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def przecina(b, box):
    return b is not None and not (b[2] < box[0] or b[0] > box[2] or b[3] < box[1] or b[1] > box[3])


def zaokr(c):
    if c and isinstance(c[0], (int, float)):
        return [round(c[0], 4), round(c[1], 4)]
    return [zaokr(x) for x in c]


def wczytaj(katalog, nazwa):
    with open(os.path.join(katalog, nazwa + ".geojson"), encoding="utf-8") as f:
        return json.load(f)["features"]


def zoom(v, domyslny, dol=0):
    try:
        return max(dol, int(math.floor(float(v))))
    except (TypeError, ValueError):
        return domyslny


def prop(p, *nazwy):
    for n in nazwy:
        for k in (n, n.upper(), n.lower()):
            if p.get(k) not in (None, ""):
                return p[k]
    return None


def zapisz(plik, rekordy):
    n = 0
    with open(plik, "w", encoding="utf-8") as f:
        for props, g, mn, mx in rekordy:
            f.write(json.dumps({"type": "Feature", "properties": props, "geometry": {"type": g["type"], "coordinates": zaokr(g["coordinates"])},
                                "tippecanoe": {"minzoom": mn, "maxzoom": mx}}, ensure_ascii=False) + "\n")
            n += 1
    return n


def wielokaty(g, box):
    """Dla MultiPolygon zostawia tylko wielokąty z prostokątem przecinającym box (ocean to kilka ogromnych wielokątów)."""
    if g["type"] == "Polygon":
        return g if przecina(bbox_geom({"coordinates": g["coordinates"][0]}), box) else None
    czesci = [p for p in g["coordinates"] if przecina(bbox_geom({"coordinates": p[0]}), box)]
    return {"type": "MultiPolygon", "coordinates": czesci} if czesci else None


def main(ne, wy, box, morze_max):
    os.makedirs(wy, exist_ok=True)
    raport = {}

    def morze():
        for f in wczytaj(ne, "ne_10m_ocean"):
            g = wielokaty(f["geometry"], box)
            if g: yield {}, g, 0, morze_max
    raport["tlo_morze"] = zapisz(os.path.join(wy, "tlo_morze.jsonl"), morze())

    def linie(nazwa, props=lambda p: {}, mn=lambda p: 0):
        for f in wczytaj(ne, nazwa):
            g = f["geometry"]
            if g and g["type"] in ("LineString", "MultiLineString") and przecina(bbox_geom(g), box):
                yield props(f["properties"]), g, mn(f["properties"]), MAXZ
    raport["tlo_brzeg"] = zapisz(os.path.join(wy, "tlo_brzeg.jsonl"), linie("ne_10m_coastline"))
    raport["tlo_granica"] = zapisz(os.path.join(wy, "tlo_granica.jsonl"),
                                   linie("ne_10m_admin_0_boundary_lines_land", mn=lambda p: min(3, zoom(prop(p, "min_zoom"), 0))))

    def jeziora():
        for nazwa in ("ne_10m_lakes", "ne_10m_lakes_europe"):
            for f in wczytaj(ne, nazwa):
                g = f["geometry"]
                mz = zoom(prop(f["properties"], "min_zoom"), 4)
                if g and g["type"] in ("Polygon", "MultiPolygon") and przecina(bbox_geom(g), box) and mz <= MAXZ:
                    yield {}, g, mz, MAXZ
    raport["tlo_jezioro"] = zapisz(os.path.join(wy, "tlo_jezioro.jsonl"), jeziora())

    def rzeki():
        for f in wczytaj(ne, "ne_10m_rivers_europe"):
            g, p = f["geometry"], f["properties"]
            mz = zoom(prop(p, "min_zoom"), 4)
            if g and g["type"] in ("LineString", "MultiLineString") and przecina(bbox_geom(g), box) and mz <= MAXZ:
                yield {"r": int(prop(p, "scalerank") or 6)}, g, mz, MAXZ
    raport["tlo_rzeka"] = zapisz(os.path.join(wy, "tlo_rzeka.jsonl"), rzeki())

    def miasta():
        for f in wczytaj(ne, "ne_10m_populated_places"):
            g, p = f["geometry"], f["properties"]
            if not g or g["type"] != "Point" or prop(p, "adm0_a3") == "POL":
                continue
            lon, lat = g["coordinates"][:2]
            mz = zoom(prop(p, "min_zoom"), 6)
            if box[0] <= lon <= box[2] and box[1] <= lat <= box[3] and mz <= MAXZ:
                yield {"name": prop(p, "name_pl", "name") or "", "pop": int(prop(p, "pop_max") or 0), "cap": 1 if prop(p, "adm0cap") == 1 else 0}, g, mz, MAXZ
    raport["tlo_miasto"] = zapisz(os.path.join(wy, "tlo_miasto.jsonl"), miasta())

    def drogi():
        for f in wczytaj(ne, "ne_10m_roads"):
            g, p = f["geometry"], f["properties"]
            if not g or g["type"] not in ("LineString", "MultiLineString") or prop(p, "type") != "Major Highway":
                continue
            if not przecina(bbox_geom(g), box):
                continue
            mz = max(3, zoom(prop(p, "min_zoom"), 6))
            mx = 5 if prop(p, "sov_a3") == "POL" else MAXZ         # w Polsce od z6 są drogi z OSM
            if mz <= mx:
                yield {}, g, mz, mx
    raport["tlo_droga"] = zapisz(os.path.join(wy, "tlo_droga.jsonl"), drogi())
    print(json.dumps(raport), file=sys.stderr)
    return raport


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    box = tuple(float(x) for x in sys.argv[3].split(",")) if len(sys.argv) == 4 else POLSKA_PLUS_5
    if len(box) != 4 or box[0] >= box[2] or box[1] >= box[3]:
        sys.exit("bbox ma mieć postać W,S,E,N")
    main(sys.argv[1], sys.argv[2], box, int(os.environ.get("APEX_MORZE_MAXZOOM", "8")))
