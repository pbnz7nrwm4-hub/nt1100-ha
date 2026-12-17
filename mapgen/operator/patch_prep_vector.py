#!/usr/bin/env python3
"""14.12.2026 (Adrian): parkingi na mapie tylko znaczące. Poprawka apex-prep-vector.py z helper-repo (commit 2c21b42), bez zmiany reszty.
Reguła (dane z CT100: 2 683 670 obiektów amenity=parking, po filtrze 30 410): dostęp pusty/yes/public/permissive, nie uliczny
(street_side, lane, on_kerb, half_on_kerb, shoulder) oraz nazwa albo fee=yes/no albo pojemność >= 20. Użycie: patch_prep_vector.py plik.py"""
import sys,pathlib
p=pathlib.Path(sys.argv[1]);s=p.read_text()
if 'parking_znaczacy' in s:sys.exit('patch already applied')
a='''def num(v, default=None):'''
assert s.count(a)==1
helper='''def parking_znaczacy(p):
    """Parking trafia na mapę tylko, gdy jest publiczny, nie uliczny i znaczący (nazwa, informacja o opłacie albo pojemność >= 20)."""
    if (p.get("access") or "") not in ("", "yes", "public", "permissive"): return False
    if p.get("parking") in ("street_side", "lane", "on_kerb", "half_on_kerb", "shoulder"): return False
    try: cap = int(str(p.get("capacity") or "0").split(";")[0])
    except ValueError: cap = 0
    return bool(p.get("name") or p.get("fee") in ("yes", "no") or cap >= 20)

'''
s=s.replace(a,helper+a)
b='''            if p.get("amenity") == "parking" and p.get("fee") in ("yes", "no"): props["fee"] = p["fee"]'''
assert s.count(b)==1
s=s.replace(b,b+'''
            if p.get("amenity") == "parking" and not parking_znaczacy(p): props = None   # 14.12: setki parkingów na ekranie, nie oddawały stanu''')
c='''feat["tippecanoe"] = {"minzoom": 14}   # parkingi i światła od z14'''
assert s.count(c)==1
s=s.replace(c,'''feat["tippecanoe"] = {"minzoom": 15 if props.get("amenity") == "parking" else 14}   # parkingi od z15 (styl od z16), światła od z14''')
p.write_text(s)
print('patched',p)
