#!/usr/bin/env python3
"""Porównanie ciekawe.json z poprzedniego miesiąca z nowym (odświeżanie miesięczne kuracji „Ciekawe”).

    ciekawe_porownaj.py POPRZEDNI.json NOWY.json [RAPORT.md]

Wpis = para (nazwa, położenie zaokrąglone do ok. 50 m). Raport: ile doszło, ile wypadło (z powodem, jeśli nowy plik zna grupę), którym wpisom
zniknął opis (t) lub zdjęcie (z) albo link (w), liczby wg grup i źródeł. Tylko odczyt; nie zmienia plików wejściowych.
"""
import collections
import json
import sys


def klucz(r):
    return (r.get("n", "").strip().lower(), round(r["lat"] / 0.0005), round(r["lon"] / 0.0008))


def porownaj(stare, nowe):
    s = {klucz(r): r for r in stare}
    n = {klucz(r): r for r in nowe}
    doszlo = [n[k] for k in n if k not in s]
    wypadlo = [s[k] for k in s if k not in n]
    straty = []
    for k in s.keys() & n.keys():
        a, b = s[k], n[k]
        for pole, nazwa in (("t", "opis"), ("z", "zdjęcie"), ("w", "link do artykułu")):
            if a.get(pole) and not b.get(pole):
                straty.append((nazwa, b))
    return doszlo, wypadlo, straty


def raport(stare, nowe):
    doszlo, wypadlo, straty = porownaj(stare, nowe)
    L = ["# Odświeżenie ciekawych miejsc: porównanie z poprzednim miesiącem\n",
         "Wpisów: poprzednio **%d**, teraz **%d** (doszło %d, wypadło %d, utracone opisy lub zdjęcia: %d).\n" % (len(stare), len(nowe), len(doszlo), len(wypadlo), len(straty))]

    def wg(rows, pole):
        return ", ".join("%s %d" % kv for kv in collections.Counter(r.get(pole, "?") for r in rows).most_common()) or "brak"
    L.append("Wg grup: poprzednio %s; teraz %s." % (wg(stare, "k"), wg(nowe, "k")))
    L.append("Doszło wg grup: %s. Wypadło wg grup: %s.\n" % (wg(doszlo, "k"), wg(wypadlo, "k")))
    for tytul, rows in (("Co doszło (najwyższe punkty)", sorted(doszlo, key=lambda r: -r.get("s", 0))), ("Co wypadło (najwyższe punkty)", sorted(wypadlo, key=lambda r: -r.get("s", 0)))):
        L.append("## %s\n" % tytul)
        L.append("| nazwa | grupa | punkty | lat, lon |\n|---|---|---|---|")
        for r in rows[:30]:
            L.append("| %s | %s | %s | %.4f, %.4f |" % (r["n"], r.get("k", ""), r.get("s", "-"), r["lat"], r["lon"]))
        L.append("")
    L.append("## Utracone opisy, zdjęcia lub linki\n")
    L.append("| co zniknęło | nazwa | grupa |\n|---|---|---|")
    for co, r in straty[:60]:
        L.append("| %s | %s | %s |" % (co, r["n"], r.get("k", "")))
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    st, no = (json.load(open(p, encoding="utf-8")) for p in sys.argv[1:3])
    txt = raport(st, no)
    if len(sys.argv) > 3:
        open(sys.argv[3], "w", encoding="utf-8").write(txt)
    print(txt[:1500])
