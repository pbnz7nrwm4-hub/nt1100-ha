#!/usr/bin/env python3
"""Warstwy punktowe bez rozrzedzania w tippecanoe (24.12).
Pomiar (tippecanoe 2.49, 5000 punktów): obiekt z własnym "tippecanoe":{"minzoom":N} jest mimo -B i -r1 rozrzedzany także na największym
zoomie: na z15 zostaje 815 z 5000. Tak ginęły znaki STOP, światła, stacje, parkingi i nazwy miejscowości. Zamiast tego minzoom idzie do
atrybutu mz, a tippecanoe dostaje filtr -j po $zoom (udokumentowany) i -r1.
Użycie: kafle_punkty.py mz DOMYŚLNY plik.jsonl   (przepisuje plik) | kafle_punkty.py filtr warstwa [warstwa...]   (wypisuje filtr -j)"""
import json, os, sys


def przepisz(plik, domyslny):
    with open(plik, encoding="utf-8") as a, open(plik + ".mz", "w", encoding="utf-8") as b:
        for l in a:
            f = json.loads(l)
            t = f.pop("tippecanoe", None) or {}
            f["properties"] = dict(f.get("properties") or {}, mz=int(t.get("minzoom", domyslny)))
            b.write(json.dumps(f, ensure_ascii=False) + "\n")
    os.replace(plik + ".mz", plik)


def filtr(warstwy):
    return {w: ["any"] + [["all", ["==", "mz", z], [">=", "$zoom", z]] for z in range(16)] for w in warstwy}


if __name__ == "__main__":
    if sys.argv[1] == "mz":
        przepisz(sys.argv[3], int(sys.argv[2]))
    else:
        print(json.dumps(filtr(sys.argv[2:])))
