#!/usr/bin/env python3
"""Test par: te same trasy A→B w silniku domowym (GraphHopper) i w rdzeniu Apex (graf z paczki mapy).

Pokazuje, gdzie oba liczenia dają inną trasę (długość, czas, przebieg) i ile trwa liczenie w rdzeniu.
Tylko czyta: niczego nie zmienia w silniku ani w paczce.

Użycie:
  par_tras.py --core KATALOG_core --narzedzie ŚCIEŻKA/nt-trasa-json [--silnik http://127.0.0.1:8989]
              [--ile 50] [--ziarno 1] [--wynik KATALOG]
  par_tras.py --graph2 KATALOG_offline-map --narzedzie … [--silnik …]     mapa GRAPH2 (mapgen 2), przed wysłaniem na tablet

Z --graph2 każda para liczy się w rdzeniu dwa razy: bez zakazów i z fabrycznym Zakazem dróg gruntowych i szutrów w samochodzie, a na końcu
jest ocena mapy (OF12, 31.12: mapa z 25.12 przy tym zakazie odmawiała tras i omijała A4, a nikt tego nie porównał przed wysłaniem).
Kod wyjścia: 0 = mapa zgodna z silnikiem, 3 = WSTRZYMAJ (nie wysyłać, najpierw wyjaśnić).

nt-trasa-json buduje się z nt1100-firmware:
  cd firmware/ekran && g++ -std=c++17 -O2 -Isrc/core ../android-natywny/rdzen/trasa_json.cpp src/core/*.cpp -o nt-trasa-json
"""
import argparse
import json
import math
import os
import random
import subprocess
import sys
import time
import urllib.request

# Pary stałe: miejsca zgłoszone przez Adriana (zawsze w teście, jeśli leżą w obszarze paczki).
STALE = [
    ("Mikołów → Bieruń Stary (Tychy, DK44)", 50.1696, 18.9042, 50.0897, 19.0929),
    ("Bieruń Stary → Mikołów (Tychy, DK44)", 50.0897, 19.0929, 50.1696, 18.9042),
    ("Katowice → Bytom (Chorzów, estakada)", 50.2599, 19.0216, 50.3484, 18.9157),
    ("Bytom → Katowice (Chorzów, estakada)", 50.3484, 18.9157, 50.2599, 19.0216),
    ("Tychy → Katowice", 50.1218, 18.9864, 50.2599, 19.0216),
    ("Gliwice → Kraków", 50.2945, 18.6714, 50.0614, 19.9366),
]
ZAKAZ = "0,0,5,5"    # fabryczne ustawienie Samochodu: autostrady, płatne, gruntowe, szutry (5 = Zakaz)
# Progi oceny mapy. HIPOTEZA robocza: po poprawce z 31.12 rdzeń był 13–15% wolniejszy od silnika, przed nią 56–94%.
MAKS_ODMOW = 0.02    # część par, dla których silnik ma trasę, a rdzeń nie
MAKS_CZAS = 0.25     # mediana różnicy czasu rdzeń – silnik
MAKS_ZAKAZ = 0.10    # część par, które przez sam zakaz szutrów są dłuższe w czasie o ponad 25%
PRZEDZIALY_KM = ((5, 15), (15, 50), (50, 150))
PROG = 0.10          # różnica długości albo czasu, od której para trafia na listę „do wyjaśnienia”
BLISKO_M = 60        # punkt trasy rdzenia „na trasie silnika”, gdy bliżej niż tyle


def dist_m(a, b):
    k = math.cos(math.radians((a[0] + b[0]) / 2))
    return math.hypot((a[0] - b[0]) * 111320.0, (a[1] - b[1]) * 111320.0 * k)


def pary(bbox, ile, ziarno):
    """Stałe pary z obszaru + losowe (powtarzalne: to samo ziarno = te same pary), po równo w przedziałach długości."""
    s, w, n, e = bbox
    out = [p for p in STALE if all(s <= p[i] <= n and w <= p[i + 1] <= e for i in (1, 3))]
    r = random.Random(ziarno)
    k = 0
    while len(out) < ile and k < ile * 200:
        k += 1
        lo, hi = PRZEDZIALY_KM[len(out) % len(PRZEDZIALY_KM)]
        a = (r.uniform(s, n), r.uniform(w, e))
        d, kier = r.uniform(lo, hi) * 1000.0, r.uniform(0, 2 * math.pi)
        b = (a[0] + d * math.cos(kier) / 111320.0, a[1] + d * math.sin(kier) / (111320.0 * math.cos(math.radians(a[0]))))
        if s <= b[0] <= n and w <= b[1] <= e:
            out.append(("los %d (%d–%d km)" % (len(out) + 1, lo, hi), round(a[0], 5), round(a[1], 5), round(b[0], 5), round(b[1], 5)))
    return out[:ile]


def silnik(url, a, b, timeout=40):
    """Trasa z GraphHoppera tak, jak pyta dodatek w wariancie „szybko” (nav.gh_route)."""
    body = {"points": [[a[1], a[0]], [b[1], b[0]]], "profile": "motocykl", "locale": "pl", "instructions": True,
            "points_encoded": False, "calc_points": True, "elevation": False, "ch.disable": True,
            "custom_model": {"priority": [], "distance_influence": 30}}
    t0 = time.time()
    try:
        rq = urllib.request.Request(url.rstrip("/") + "/route", json.dumps(body).encode(), {"Content-Type": "application/json"})
        with urllib.request.urlopen(rq, timeout=timeout) as f:
            p = json.load(f)["paths"][0]
    except Exception as ex:  # noqa: BLE001 - błąd jednej pary nie przerywa testu
        return {"ok": False, "error": str(ex)[:120]}
    return {"ok": True, "km": p["distance"] / 1000.0, "min": p["time"] / 60000.0, "ms": (time.time() - t0) * 1000.0,
            "pts": [[c[1], c[0]] for c in p["points"]["coordinates"]],
            "manewry": [{"opis": i.get("text", ""), "droga": i.get("street_name", ""), "znak": i.get("sign")}
                        for i in p.get("instructions", []) if i.get("sign") not in (0, 4, 5)]}


def silnik_dziala(url, timeout=10):
    """None, gdy pod adresem odpowiada GraphHopper, inaczej powód. 31.12: pod :8988 jest strona „Mapa tras” i test cicho pokazywał „brak”."""
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/health", timeout=timeout) as f:
            t = f.read(200).decode("utf-8", "replace").strip()
        return None if t == "OK" else "odpowiedź /health: %r" % t[:80]
    except Exception as ex:  # noqa: BLE001
        return str(ex)[:200]


def przyciagnij(url, p, timeout=15):
    """Punkt przesunięty na najbliższą drogę silnika (/nearest). Losowy punkt często leży w polu, a wtedy test mierzyłby
    „brak drogi przy starcie”, nie różnicę tras. Gdy /nearest nie odpowiada, zostaje punkt wejściowy."""
    try:
        with urllib.request.urlopen("%s/nearest?point=%.6f,%.6f" % (url.rstrip("/"), p[0], p[1]), timeout=timeout) as f:
            c = json.load(f)["coordinates"]
        return (round(c[1], 6), round(c[0], 6))
    except Exception:  # noqa: BLE001
        return p


def rdzen(narzedzie, core, a, b, timeout=120, graph2=None, zakaz=None):
    opcje = []
    if graph2:
        opcje = ["--graph2-dir", graph2, "--vehicle", "auto", "--departure-utc", str(int(time.time()))] + (["--avoid-levels", zakaz] if zakaz else [])
    try:
        w = subprocess.run([narzedzie] + opcje + [core, str(a[0]), str(a[1]), str(b[0]), str(b[1]), "1"],
                           capture_output=True, timeout=timeout, check=False)
        return json.loads(w.stdout.decode("utf-8", "replace").strip().splitlines()[-1])
    except Exception as ex:  # noqa: BLE001
        return {"ok": False, "error": str(ex)[:120]}


def wspolne(pts, wzor, blisko=BLISKO_M):
    """Jaka część punktów `pts` leży blisko trasy `wzor` (0–1); siatka 0,001° zamiast porównania każdy z każdym."""
    if not pts or not wzor:
        return 0.0
    siatka = set()
    for i in range(len(wzor) - 1):
        p, q = wzor[i], wzor[i + 1]
        n = max(1, int(dist_m(p, q) / 30))
        for j in range(n + 1):
            siatka.add((int((p[0] + (q[0] - p[0]) * j / n) * 1000), int((p[1] + (q[1] - p[1]) * j / n) * 1000)))
    zas = max(1, int(round(blisko / 70.0)))
    ok = 0
    for p in pts:
        cy, cx = int(p[0] * 1000), int(p[1] * 1000)
        if any((cy + dy, cx + dx) in siatka for dy in range(-zas, zas + 1) for dx in range(-zas, zas + 1)):
            ok += 1
    return ok / len(pts)


def porownaj(nazwa, a, b, g, r):
    w = {"nazwa": nazwa, "a": a, "b": b, "silnik": {k: v for k, v in g.items() if k != "pts"},
         "rdzen": {k: v for k, v in r.items() if k != "pts"}}
    if not g.get("ok") or not r.get("ok"):
        w["stan"] = "tylko silnik" if g.get("ok") else ("tylko rdzeń" if r.get("ok") else "brak w obu")
        return w
    w["d_km"] = (r["km"] - g["km"]) / g["km"] if g["km"] else 0.0
    w["d_min"] = (r["min"] - g["min"]) / g["min"] if g["min"] else 0.0
    w["wspolne"] = wspolne(r["pts"], g["pts"])
    w["stan"] = "różnica" if abs(w["d_km"]) > PROG or abs(w["d_min"]) > PROG else ("inny przebieg" if w["wspolne"] < 0.8 else "zgodne")
    return w


def ocena(wyniki):
    """(czy mapa może iść na tablet, powody). Wyniki z --graph2: pole „zakaz” = to samo z fabrycznym zakazem szutrów i dróg gruntowych."""
    z_silnika = [w for w in wyniki if w["silnik"].get("ok")]
    if not z_silnika:
        return False, ["silnik tras nie policzył żadnej pary, nie ma z czym porównać"]
    n, powody = len(z_silnika), []
    for klucz, opis in (("rdzen", "bez zakazów"), ("zakaz", "z zakazem szutrów")):
        brak = sum(not w[klucz].get("ok") for w in z_silnika)
        if brak / n > MAKS_ODMOW:
            powody.append("%s rdzeń nie znalazł %d z %d tras, które ma silnik" % (opis, brak, n))
        r = sorted((w[klucz]["min"] - w["silnik"]["min"]) / w["silnik"]["min"] for w in z_silnika if w[klucz].get("ok") and w["silnik"]["min"])
        if r and r[len(r) // 2] > MAKS_CZAS:
            powody.append("%s trasy rdzenia są zwykle o %d%% dłuższe w czasie niż w silniku" % (opis, round(r[len(r) // 2] * 100)))
    oba = [w for w in z_silnika if w["rdzen"].get("ok") and w["zakaz"].get("ok") and w["rdzen"]["min"]]
    dluzsze = sum(w["zakaz"]["min"] / w["rdzen"]["min"] > 1.25 for w in oba)
    if oba and dluzsze / len(oba) > MAKS_ZAKAZ:
        powody.append("zakaz szutrów wydłuża %d z %d tras o ponad 25%%: mapa bierze zwykłe drogi za szuter" % (dluzsze, len(oba)))
    return not powody, powody


def opis_bledu(r):
    """Błąd rdzenia z informacją, czy brakuje pliku komórki grafu (poza paczką), czy drogi w promieniu szukania."""
    brak = [n for k in ("komorka_start", "komorka_cel") for n, ok in (r.get(k) or {}).items() if not ok]
    return (r.get("error") or "") + (" (brak pliku grafu: %s)" % ", ".join(brak) if brak else "")


def raport(wyniki, znaczniki):
    ok = [w for w in wyniki if "d_km" in w]
    czasy = sorted(w["rdzen"].get("ms", 0) for w in ok)
    L = ["# Test par: silnik domowy a rdzeń Apex", "",
         "Dane silnika: %s" % json.dumps(znaczniki.get("silnik"), ensure_ascii=False),
         "Dane paczki: %s" % json.dumps(znaczniki.get("paczka"), ensure_ascii=False), "",
         "Par: %d, policzone w obu: %d, zgodne: %d, inny przebieg: %d, różnica ponad %d%%: %d, błąd: %d" % (
             len(wyniki), len(ok), sum(w["stan"] == "zgodne" for w in ok), sum(w["stan"] == "inny przebieg" for w in ok),
             PROG * 100, sum(w["stan"] == "różnica" for w in ok), len(wyniki) - len(ok))]
    if czasy:
        L.append("Czas liczenia w rdzeniu na tym komputerze: mediana %.0f ms, najdłużej %.0f ms" % (czasy[len(czasy) // 2], czasy[-1]))
    L += ["", "| Para | Silnik km / min | Rdzeń km / min | Różnica km | Różnica czasu | Wspólny przebieg | Rdzeń ms | Stan |", "|---|---|---|---|---|---|---|---|"]
    for w in sorted(wyniki, key=lambda x: -max(abs(x.get("d_km", 9)), abs(x.get("d_min", 9)))):
        if "d_km" in w:
            L.append("| %s | %.1f / %.0f | %.1f / %.0f | %+.0f%% | %+.0f%% | %.0f%% | %.0f | %s |" % (
                w["nazwa"], w["silnik"]["km"], w["silnik"]["min"], w["rdzen"]["km"], w["rdzen"]["min"], w["d_km"] * 100,
                w["d_min"] * 100, w["wspolne"] * 100, w["rdzen"].get("ms", 0), w["stan"]))
        else:
            L.append("| %s | – | – | – | – | – | – | %s: %s |" % (
                w["nazwa"], w["stan"], w["silnik"].get("error") or opis_bledu(w["rdzen"])))
    L += ["", "## Manewry w parach stałych", ""]
    for w in wyniki:
        if w["nazwa"].startswith("los ") or "d_km" not in w:
            continue
        L += ["### %s" % w["nazwa"], "Silnik: " + "; ".join(m["opis"] for m in w["silnik"].get("manewry", [])[:25]),
              "", "Rdzeń: " + "; ".join(m.get("opis", "") for m in w["rdzen"].get("manewry", [])[:25]), ""]
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--core")
    ap.add_argument("--graph2", help="katalog offline-map mapy GRAPH2 (ma podkatalog core)")
    ap.add_argument("--narzedzie", required=True)
    ap.add_argument("--silnik", default="http://127.0.0.1:8989")
    ap.add_argument("--ile", type=int, default=50)
    ap.add_argument("--ziarno", type=int, default=1)
    ap.add_argument("--wynik", default=".")
    ap.add_argument("--znacznik-silnika", default="", help="plik dane/graf-znacznik.json silnika (jeśli jest)")
    a = ap.parse_args()
    if not a.core and not a.graph2:
        ap.error("podaj --core albo --graph2")
    powod = silnik_dziala(a.silnik)
    if powod:
        print("silnik tras %s nie odpowiada (GraphHopper w LXC 100 to port 8989): %s" % (a.silnik, powod), file=sys.stderr)
        return 2
    a.core = a.core or os.path.join(a.graph2, "core")
    with open(os.path.join(a.core, "manifest.json")) as f:
        man = json.load(f)
    zn = {"paczka": man.get("osm") or {"built": man.get("built"), "source": man.get("source")}, "silnik": None}
    if a.znacznik_silnika:
        try:
            with open(a.znacznik_silnika) as f:
                zn["silnik"] = json.load(f)
        except (OSError, ValueError):
            pass
    wyniki = []
    for nazwa, la, lo, lb, lob in pary(man["bbox"], a.ile, a.ziarno):
        p, q = przyciagnij(a.silnik, (la, lo)), przyciagnij(a.silnik, (lb, lob))
        w = porownaj(nazwa, p, q, silnik(a.silnik, p, q), rdzen(a.narzedzie, a.core, p, q, graph2=a.graph2))
        if a.graph2:
            w["zakaz"] = {k: v for k, v in rdzen(a.narzedzie, a.core, p, q, graph2=a.graph2, zakaz=ZAKAZ).items() if k not in ("pts", "graph2")}
            w["rdzen"].pop("graph2", None)
        wyniki.append(w)
        print("%-45s %s" % (nazwa, w["stan"]), flush=True)
    os.makedirs(a.wynik, exist_ok=True)
    with open(os.path.join(a.wynik, "test-par.json"), "w") as f:
        json.dump({"znaczniki": zn, "wyniki": wyniki}, f, ensure_ascii=False, indent=1)
    with open(os.path.join(a.wynik, "test-par.md"), "w") as f:
        f.write(raport(wyniki, zn))
        if a.graph2:
            dobra, powody = ocena(wyniki)
            f.write("\n## Ocena mapy: %s\n\n%s\n" % ("ZGODNA z silnikiem tras" if dobra else "WSTRZYMAJ", "\n".join("- " + x for x in powody)))
    print("wynik: %s" % os.path.join(a.wynik, "test-par.md"))
    if a.graph2:
        print("ocena mapy: %s" % ("zgodna z silnikiem tras" if dobra else "WSTRZYMAJ: " + "; ".join(powody)))
        return 0 if dobra else 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
