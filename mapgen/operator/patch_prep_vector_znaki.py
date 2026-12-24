#!/usr/bin/env python3
"""24.12.2026 (audyt mapy, U8 i tabliczki tras E). Poprawka apex-prep-vector.py po patch_prep_vector.py i patch_prep_vector_snapshot.py:
 - warstwa znaki: dwa takie same znaki na jednym skrzyżowaniu (STOP z obu wlotów, przejazd przez dwa tory) = jeden punkt. Próg 15 m dla STOP
   i ustąp (dane: okolice Bierunia, 279 znaków STOP: 44 ma sąsiada bliżej niż 15 m, a ikona zasłania na z17 ok. 12 m), 20 m dla przejazdów;
 - warstwa roads: eref = numer trasy europejskiej z int_ref (w Polsce nie ma go w ref), np. "E75".
Użycie: patch_prep_vector_znaki.py plik.py"""
import sys,pathlib
p=pathlib.Path(sys.argv[1]);s=p.read_text(encoding='utf-8')
if 'def scal_znaki' in s:sys.exit('patch already applied')
def raz(a,b):
    global s
    assert s.count(a)==1,(s.count(a),a)
    s=s.replace(a,b)
raz('''def num(v, default=None):''','''ZNAKI_SCAL_M = {"stop": 15.0, "give_way": 15.0, "level_crossing": 20.0}

def scal_znaki(punkty):
    """[(k, [lon, lat])] -> to samo bez powtórek: znaki jednego rodzaju bliżej niż ZNAKI_SCAL_M to jeden punkt w środku grupy.
    Bez łańcuchów (odległość od pierwszego punktu grupy), wynik nie zależy od kolejności wejścia."""
    grupy = []; siatka = {}
    for k, q in sorted(punkty):
        prog = ZNAKI_SCAL_M.get(k)
        y, x = math.floor(q[1] * 2000), math.floor(q[0] * 2000)      # oczko ok. 55 x 35 m
        cel = None
        if prog:
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    for i in siatka.get((k, y + dy, x + dx), ()):
                        a = grupy[i][1][0]
                        d = math.hypot((a[1] - q[1]) * 111195.0, (a[0] - q[0]) * 111195.0 * math.cos(math.radians(q[1])))
                        if d <= prog and (cel is None or d < cel[0]): cel = (d, i)
        if cel: grupy[cel[1]][1].append(q); continue
        siatka.setdefault((k, y, x), []).append(len(grupy)); grupy.append((k, [q]))
    for k, qs in grupy:
        yield k, [round(sum(q[i] for q in qs) / len(qs), 6) for i in (0, 1)]

def trasa_e(v):
    """int_ref -> pierwszy numer trasy europejskiej bez spacji ("E 75;E 462" -> "E75") albo None."""
    for x in str(v or "").replace(",", ";").split(";"):
        x = x.replace(" ", "").upper()
        if x[:1] == "E" and x[1:].isdigit() and len(x) <= 5: return x
    return None

def num(v, default=None):''')
raz('''            if p.get("ref"): props["ref"] = p["ref"]
''','''            if p.get("ref"): props["ref"] = p["ref"]
            if trasa_e(p.get("int_ref")): props["eref"] = trasa_e(p.get("int_ref"))
''')
raz('''                g = {"type": "Point", "coordinates": q}; props = {"k": k}
''','''                znaki.append((k, list(q[:2])))
''')
raz('''    out = open(dst, "w", encoding="utf-8"); n = 0
    tryb =''','''    out = open(dst, "w", encoding="utf-8"); n = 0; znaki = []
    tryb =''')
raz('''    out.close(); print(kind, n, file=sys.stderr)''','''    for k, q in scal_znaki(znaki):
        out.write(json.dumps({"type": "Feature", "properties": {"k": k}, "geometry": {"type": "Point", "coordinates": q}})+"\\n"); n += 1
    out.close(); print(kind, n, file=sys.stderr)''')
p.write_text(s,encoding='utf-8')
print('patched',p)
