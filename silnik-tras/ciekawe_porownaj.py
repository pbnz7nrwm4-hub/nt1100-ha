#!/usr/bin/env python3
"""Porównanie ciekawe.json z poprzedniego miesiąca z nowym (odświeżanie miesięczne kuracji „Ciekawe”).

    ciekawe_porownaj.py POPRZEDNI.json NOWY.json [RAPORT.md]

Wpis = para (nazwa, położenie zaokrąglone do ok. 50 m). Raport: ile doszło, ile wypadło (z powodem, jeśli nowy plik zna grupę), którym wpisom
zniknął opis (t) lub zdjęcie (z) albo link (w), liczby wg grup i źródeł. Tylko odczyt; nie zmienia plików wejściowych.
"""
import collections
import json
import os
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


PROG_ALARMU = float(os.environ.get("MAPA_APEX_CIEKAWE_ALARM_PROC", "20")) / 100.0      # alarm, gdy liczba wpisów (ogółem albo w grupie z ≥ 20 wpisami) zmieni się o więcej niż 20%


def alarmy(stare, nowe, prog=None):
    """Lista komunikatów: zmiana liczby wpisów o więcej niż prog ogółem albo w którejś grupie (grupy z mniej niż 20 wpisami pomijane)."""
    prog = PROG_ALARMU if prog is None else prog
    out = []
    if stare and abs(len(nowe) - len(stare)) / len(stare) > prog:
        out.append("ogółem: %d → %d (%+.0f%%)" % (len(stare), len(nowe), 100.0 * (len(nowe) - len(stare)) / len(stare)))
    a, b = collections.Counter(r.get("k", "?") for r in stare), collections.Counter(r.get("k", "?") for r in nowe)
    for k in sorted(set(a) | set(b)):
        if max(a[k], b[k]) >= 20 and a[k] and abs(b[k] - a[k]) / a[k] > prog:
            out.append("grupa %s: %d → %d (%+.0f%%)" % (k, a[k], b[k], 100.0 * (b[k] - a[k]) / a[k]))
        elif a[k] == 0 and b[k] >= 20:
            out.append("grupa %s: nowa, %d wpisów" % (k, b[k]))
    return out


def raport(stare, nowe):
    doszlo, wypadlo, straty = porownaj(stare, nowe)
    al = alarmy(stare, nowe)
    L = ["# Odświeżenie ciekawych miejsc: porównanie z poprzednim miesiącem\n",
         "Wpisów: poprzednio **%d**, teraz **%d** (doszło %d, wypadło %d, utracone opisy lub zdjęcia: %d).\n" % (len(stare), len(nowe), len(doszlo), len(wypadlo), len(straty))]

    def wg(rows, pole):
        return ", ".join("%s %d" % kv for kv in collections.Counter(r.get(pole, "?") for r in rows).most_common()) or "brak"
    if al:
        L.append("**ALARM: zmiana powyżej 20%%.** %s. Sprawdź przed publikacją, czy to zmiana danych, czy błąd budowy.\n" % "; ".join(al))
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
