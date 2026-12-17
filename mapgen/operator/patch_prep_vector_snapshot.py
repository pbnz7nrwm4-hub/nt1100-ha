#!/usr/bin/env python3
"""Lata apex-prep-vector.py: warstwa poi w kafelkach uwzglednia poi-snapshot (APEX_POI_SNAPSHOT):
 - pomija punkty z listy 'excluded' (zamkniete, historyczne marki paliw, duplikaty OSM tam, gdzie zrodlem jest Overture),
 - dla stacji paliw podaje marke z Overture (nie 'Bliska') zamiast starej nazwy z OSM.
Uzycie: python3 patch_prep_vector.py SCIEZKA/apex-prep-vector.py   (robi kopie .bak, odmawia, gdy kod nie pasuje)"""
import sys,shutil
p=sys.argv[1];s=open(p,encoding='utf-8').read()
if 'APEX_POI_SNAPSHOT' in s:sys.exit('juz zalatane')
A="import json, math, os, sys\n"
assert A in s,'brak importow'
HELP='''
_SN = None
def _snap():
    global _SN
    if _SN is None:
        _SN = {"ex": set(), "brand": {}}
        pth = (os.environ.get("APEX_POI_SNAPSHOT") or os.environ.get("MAPA_POI_SNAPSHOT"))
        if pth and os.path.exists(pth):
            d = json.load(open(pth, encoding="utf-8"))
            for e in d.get("excluded", []):
                _SN["ex"].add((round(e["lat"] * 1e5), round(e["lon"] * 1e5)))
            for r in d.get("records", []):
                if r.get("category_id") == 10 and r.get("brand") and r["brand"] != "Bliska" and any(str(k).startswith("overture:") for k in r.get("keys", [])):
                    _SN["brand"].setdefault((int(r["lat"] * 2000), int(r["lon"] * 2000)), []).append((r["lat"], r["lon"], r["brand"]))
        print("snapshot: wykluczone %d, marki stacji %d" % (len(_SN["ex"]), sum(len(v) for v in _SN["brand"].values())), file=sys.stderr)
    return _SN

def _snap_brand(la, lo, m=60.0):
    sn = _snap(); a, b = int(la * 2000), int(lo * 2000)
    best = None
    for i in (-1, 0, 1):
        for j in (-1, 0, 1):
            for x, y, br in sn["brand"].get((a + i, b + j), ()):
                d = ((x - la) * 111320) ** 2 + ((y - lo) * 111320 * 0.64) ** 2
                if d < m * m and (best is None or d < best[0]): best = (d, br)
    return best[1] if best else None
'''
s=s.replace(A,A+HELP,1)
B='''            props = {"amenity": p.get("amenity"), "name": p.get("name", "")}
'''
assert B in s,'brak miejsca poi'
C=B+'''            _la, _lo = g["coordinates"][1], g["coordinates"][0]
            if _snap()["ex"] and (round(_la * 1e5), round(_lo * 1e5)) in _snap()["ex"]: continue
            if p.get("amenity") == "fuel":
                _br = _snap_brand(_la, _lo)
                if _br and (not props["name"] or props["name"].lower().startswith("bliska")): props["name"] = _br
'''
s=s.replace(B,C,1)
shutil.copy(p,p+'.bak');open(p,'w',encoding='utf-8').write(s);print('zalatane:',p)
