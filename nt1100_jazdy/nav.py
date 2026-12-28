"""Nawigacja: planer tras, paczki tras dla ekranu, mapa na kartę ekranu.

Co tu jest:
  * trasy: z pliku GPX (np. z Kurvigera) albo z silnika tras (GraphHopper
    w kontenerze, adres w ustawieniach) z wariantami krętości, punktami po
    drodze, omijaniem i trasą okrężną;
  * paczka trasy (.ntr + .json): linia, skręty, limity z mapy, fotoradary
    i odcinkowe pomiary, prognoza pogody dla punktów trasy, punkty po drodze;
  * mapa dla ekranu: kwadraty .ntt pobierane z kontenera (build_map.py)
    i podawane ekranowi;
  * szukanie miejsc (Photon/OpenStreetMap), cel z linku Map Google/Apple
    (skrót iOS "Wyślij na motocykl");
  * korki na trasie (TomTom, klucz opcjonalny) i przeliczanie trasy w jeździe;
  * dziennik ekranu (co i kiedy pokazał) i zgodność jazdy z planem.

Pliki w /share/nt1100/nawigacja/: trasy/<id>.json, trasy/<id>.ntr,
trasy.json (lista), mapa/ (kwadraty), ekran/ (dziennik), cele.json.
"""
import binascii
import concurrent.futures
import gzip
import hashlib
import json
import math
import os
import re
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import adresy
import graf
import legacy_ride_sessions as lrs
import ntt
import traffic_budget

VERSION_NTR = 1
# 1.5.32: kod wariantu w .ntr (bajt po wersji w nagłówku = wariant trasy, bajt po „kind” przystanku = wariant odcinka
# kończącego się na tym przystanku); 0 = nieznany. Pola były dotąd zerami, więc stary ekran czyta paczkę jak dawniej.
VARIANT_CODE = {"szybko": 1, "lekko": 2, "kreto": 3, "bardzo": 4, "mix": 5}
# Rodzaje wskazówek (jak na ekranie).
T_STRAIGHT, T_SLIGHT_L, T_LEFT, T_SHARP_L, T_SLIGHT_R, T_RIGHT, T_SHARP_R, T_UTURN = 0, 1, 2, 3, 4, 5, 6, 7
T_ROUNDABOUT, T_KEEP_L, T_KEEP_R, T_WAYPOINT, T_FINISH, T_FERRY = 8, 9, 10, 11, 12, 13
TURN_TEXT = {T_STRAIGHT: "prosto", T_SLIGHT_L: "lekko w lewo", T_LEFT: "w lewo", T_SHARP_L: "ostro w lewo",
             T_SLIGHT_R: "lekko w prawo", T_RIGHT: "w prawo", T_SHARP_R: "ostro w prawo", T_UTURN: "zawróć",
             T_ROUNDABOUT: "rondo", T_KEEP_L: "trzymaj się lewej", T_KEEP_R: "trzymaj się prawej",
             T_WAYPOINT: "punkt trasy", T_FINISH: "cel", T_FERRY: "prom"}
GH_SIGNS = {-3: T_SHARP_L, -2: T_LEFT, -1: T_SLIGHT_L, 0: T_STRAIGHT, 1: T_SLIGHT_R, 2: T_RIGHT, 3: T_SHARP_R,
            4: T_FINISH, 5: T_WAYPOINT, 6: T_ROUNDABOUT, -7: T_KEEP_L, 7: T_KEEP_R, -8: T_UTURN, 8: T_UTURN,
            -98: T_UTURN, 101: T_FERRY}
# pliki mapy z kontenera: kwadraty .ntt i (od mapy 3) graf tras .ntg
MAP_FILE = re.compile(r"c_-?\d+_-?\d+\.ntt|g_-?\d+_-?\d+\.ntg|a_-?\d+_-?\d+\.nta|a_index\.nta|a_poi\.nta"
                      r"|l[1-4]_-?\d+_-?\d+\.ntt|n_-?\d+_-?\d+\.ntn|h_-?\d+_-?\d+\.nth")
# części mapy obok kwadratów: graf tras (mapa 3) i adresy (mapa 4)
GH_TIMEOUT_MS = 20000   # 1.5.46 (e5): bezpiecznik jednego zapytania do silnika tras
# 1.7.16: ile zapytań naraz idzie do silnika (kontener ma 4 vCPU; plan × gh_mix potrafił wysłać do 16 równocześnie, pętle i alternatywy są najdroższe).
# Zmierzone 30.11: zwykła trasa ok. 0,29 s CPU, przepustowość rośnie do 3 równoległych i nasyca się przy 4 (ok. 14 zapytań/s). Zmiana: NT1100_GH_ROWNOLEGLE.
GH_ROWNOLEGLE = max(1, int(os.environ.get("NT1100_GH_ROWNOLEGLE") or 3))
GH_SEM = threading.BoundedSemaphore(GH_ROWNOLEGLE)
MAP_EXTRA = ("graph", "addr", "lod1", "lod2", "lod3", "lod4", "znaki", "wys", "siec")   # 1.5.41: części mapy 6 (ekran 2.3.0); 1.5.47: + siec (mapa 7, ekran 2.8.0)
WX_CACHE = {}  # (lat, lon) zaokrąglone do 0,1° -> (czas, prognoza Open-Meteo)
WX_LOCK = threading.Lock()
WX_TTL = 900
VARIANTS = (("szybko", "Najszybciej"), ("kreto", "Kręto"), ("bardzo", "Bardzo kręto"))
# 1.7.19: wariant „lekko” usunięty (decyzja Adriana 30.11: pomiar pokazał, że nie jest bardziej kręty niż „szybko”, różniła go tylko kara za dystans).
# Starsze wersje Apex, zapisane trasy i ustawienia mogą go jeszcze przysyłać: traktujemy jak „szybko”. Kod 2 w NTR1 zostaje zarezerwowany.
DI_SZYBKO = 30   # kara za dystans „Najszybciej” w s/km (silnik, graf.py, siec.py i rdzeń ekranu/Apex muszą liczyć tak samo)
VARIANT_ALIAS = {"lekko": "szybko"}


def vnorm(v):
    """Nazwa wariantu bez wariantów wycofanych („lekko” → „szybko”); inne wartości bez zmian."""
    return VARIANT_ALIAS.get(v, v)


def vnorm_list(vs, names=None):
    """Lista wariantów po normalizacji, bez powtórzeń i tylko znane (domyślnie wszystkie z VARIANTS)."""
    names = names or [k for k, _ in VARIANTS]
    out = []
    for v in (vs or []):
        v = vnorm(v)
        if v in names and v not in out:
            out.append(v)
    return out
# trasa z odcinków o różnych wariantach (wybór przy każdym odcinku w planerze)
MIX = ("mix", "Mój plan")
# Suwaki wariantów 0–100: glowne = unikanie autostrad i dróg krajowych,
# zakrety = szukanie dróg krętych, dluzej = zgoda na dłuższą trasę.
CURVY_DEFAULT = {
    "kreto": {"glowne": 90, "zakrety": 80, "dluzej": 60},  # 1.5.28: 60 → 80 (pomiar 6 tras, narzedzia/kretosc_diag.py)
    "bardzo": {"glowne": 100, "zakrety": 100, "dluzej": 60},
}
CURVY_KEYS = ("glowne", "zakrety", "dluzej")
# progi opisu krętości (°/km): poniżej 1. prosta, 2. lekko kręta, 3. kręta, wyżej bardzo kręta
CURVY_LEVELS_DEFAULT = [30, 80, 150]
CURVY_NAMES = ("prosta", "lekko kręta", "kręta", "bardzo kręta")


def curvy_sliders(raw):
    """Suwaki z ustawień, uzupełnione domyślnymi i przycięte do 0–100."""
    out = {}
    raw = raw if isinstance(raw, dict) else {}
    for v, d in CURVY_DEFAULT.items():
        r = raw.get(v) if isinstance(raw.get(v), dict) else {}
        out[v] = {}
        for k in CURVY_KEYS:
            try:
                x = int(r.get(k, d[k]))
            except (TypeError, ValueError):
                x = d[k]
            out[v][k] = max(0, min(100, x))
    return out


def curvy_levels(raw):
    try:
        lv = [int(x) for x in raw]
        if len(lv) == 3 and 0 < lv[0] < lv[1] < lv[2] <= 1000:
            return lv
    except (TypeError, ValueError):
        pass
    return list(CURVY_LEVELS_DEFAULT)


def curvy_name(deg_km, levels=None):
    lv = curvy_levels(levels) if levels is not None else CURVY_LEVELS_DEFAULT
    for lim, name in zip(lv, CURVY_NAMES):
        if deg_km < lim:
            return name
    return CURVY_NAMES[-1]
AVOID = ("gruntowe", "szutrowe", "platne", "autostrady", "promy")
FAV_MAX = 30
MAX_ROUTE_PTS = 20000
LOG = print


def log(*a):
    if LOG is print:
        print(time.strftime("%H:%M:%S"), "[nawigacja]", *a, flush=True)
    else:
        LOG("[nawigacja]", *a)


def http_json(url, data=None, headers=None, timeout=25):
    h = {"User-Agent": "NT1100-Jazdy", "Accept": "application/json"}
    if headers:
        h.update(headers)
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())



# ---------------------------------------------------------------- korki z dwóch źródeł (1.7.8)
# 1.8.3 (D6-1): jeden budżet prób HTTP do dostawców ruchu. Tryb zarządzany włącza dopiero plik właściciela
# <dane>/traffic_budget.json (limity wyłącznie stamtąd, żadnych domyślnych kwot); bez pliku działa tryb dotychczasowy
# (legacy: tylko licznik w nawigacja.json). Baza <dane>/traffic_budget.db jest jedna dla wspólnego konta.
BUDGET_CONFIG = "traffic_budget.json"
BUDGET_DB = "traffic_budget.db"
_TL = threading.local()   # status korków bieżącego incidents_along (dostawcy bez odpowiedzi)


class TrafficBlocked(RuntimeError):
    """Budżet nie dał zgody na próbę HTTP (albo nie da się go sprawdzić) – zero połączeń."""

    def __init__(self, provider, reason):
        super().__init__("%s: zablokowane (%s)" % (provider, reason))
        self.provider, self.reason = provider, reason


def safe_err(e):
    """Opis błędu bez adresu i klucza (URL z kluczem nie trafia do logów ani do odpowiedzi)."""
    if isinstance(e, TrafficBlocked):
        return "zablokowane (%s)" % e.reason
    if isinstance(e, urllib.error.HTTPError):
        return "HTTP %s" % e.code
    return type(e).__name__


def load_budget(data):
    """-> (None, None) legacy (brak pliku konfiguracji) | (TrafficBudget, None) | (None, powód) gdy konfiguracja jest, ale zła."""
    if not data:
        return None, None
    cfg = os.path.join(data, BUDGET_CONFIG)
    if not os.path.lexists(cfg):
        return None, None
    try:
        with open(cfg, encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict) or not raw:
            return None, "policy_invalid"
        limits = {}
        for prov, v in raw.items():
            if not isinstance(v, dict) or not set(v) <= {"account", "monthly", "daily", "incidents_monthly", "routing_monthly"}:
                return None, "policy_invalid"
            limits[prov] = traffic_budget.Limit(**v)
        return traffic_budget.TrafficBudget(os.path.join(data, BUDGET_DB), limits, clock=lambda: time.time()), None
    except (OSError, ValueError, TypeError):
        return None, "policy_invalid"


def traffic_budget_init(data):
    """Jawne, jednorazowe założenie pustej bazy budżetu (zerowy start tylko przed pierwszym użyciem okresu albo po
    uzgodnieniu dotychczasowych wywołań). Nigdy automatycznie; istniejącej bazy nie rusza (FileExistsError)."""
    b, bad = load_budget(data)
    if b is None:
        raise ValueError(bad or "brak pliku konfiguracji budżetu")
    b.initialize_empty()

HERE_CAT = {"accident": 1, "roadClosure": 8, "construction": 9, "plannedEvent": 9, "laneRestriction": 7,
            "disabledVehicle": 14, "congestion": 6}
HERE_MAG = {"critical": 4, "major": 3, "minor": 2, "lowImpact": 1}


def parse_here(res, pts, cum, i, a, j):
    """Zdarzenia HERE na odcinku trasy pts[a..j] w tym samym kształcie co z TomToma (idx, km, delay_s, closed…)."""
    out = []
    for r in (res or {}).get("results") or []:
        d = r.get("incidentDetails") or {}
        closed = bool(d.get("roadClosed")) or d.get("type") == "roadClosure"
        cat = 8 if closed else HERE_CAT.get(d.get("type"))
        if cat is None:
            continue
        mag = HERE_MAG.get(d.get("criticality"), 0)
        if not closed and mag < 2:
            continue
        loc = r.get("location") or {}
        shape = [(p.get("lat"), p.get("lng")) for link in (loc.get("shape") or {}).get("links") or []
                 for p in link.get("points") or [] if isinstance(p.get("lat"), (int, float)) and isinstance(p.get("lng"), (int, float))]
        if not shape:
            continue
        best = None
        for p in shape[:40]:
            k, dist = nearest_index(pts, p, a, j - a + 1)
            if best is None or dist < best[1]:
                best = (k, dist)
        if best[1] > 60:
            continue
        k = best[0]
        text = ((d.get("description") or {}).get("value") or "")[:40]
        out.append({"idx": k, "km": round((cum[k] - cum[i]) / 1000, 1), "delay_s": 0,
                    "len_m": int(loc.get("length") or 0), "text": text, "cat": cat, "closed": closed, "src": "here"})
    return out


def merge_incidents(results):
    """Łączy listy zdarzeń z kilku źródeł: to samo miejsce (do 250 m, ten sam rodzaj zamknięte/otwarte) raz,
    z większym opóźnieniem i dłuższym odcinkiem. Zwraca (zdarzenia, suma opóźnień)."""
    merged = []
    for incidents, _ in results:
        for x in incidents:
            same = next((m for m in merged if abs(m["km"] - x["km"]) < 0.25 and bool(m.get("closed")) == bool(x.get("closed"))), None)
            if same is None:
                merged.append(dict(x))
                continue
            if x.get("delay_s", 0) > same.get("delay_s", 0):
                same["delay_s"] = x["delay_s"]
            same["len_m"] = max(same.get("len_m", 0), x.get("len_m", 0))
            if not same.get("text"):
                same["text"] = x.get("text") or ""
            same["src"] = "oba"
    return merged, sum(m.get("delay_s", 0) for m in merged)

# ---------------------------------------------------------------- ceny paliw (1.5.23)

FUEL_PB95 = ("REGULAR_UNLEADED", "SP95", "SP95_E10")


def fuel_price_google(key, lat, lon, radius_m=250):
    """Cena Pb95 najbliższej stacji wg Google Places (ceny zgłaszane przez kierowców).
    Zwraca {"text", "pb95", "age_min", "station"} albo None."""
    j = http_json("https://places.googleapis.com/v1/places:searchNearby",
                  data={"includedTypes": ["gas_station"], "maxResultCount": 3, "languageCode": "pl",
                        "locationRestriction": {"circle": {"center": {"latitude": lat, "longitude": lon},
                                                           "radius": radius_m}}},
                  headers={"X-Goog-Api-Key": key,
                           "X-Goog-FieldMask": "places.displayName,places.location,places.fuelOptions"},
                  timeout=12)
    return fuel_price_from_places(j, time.time())


def fuel_price_from_places(j, now):
    best = None
    for pl in (j or {}).get("places") or []:
        for fp in ((pl.get("fuelOptions") or {}).get("fuelPrices") or []):
            if fp.get("type") not in FUEL_PB95:
                continue
            pr = fp.get("price") or {}
            try:
                val = float(pr.get("units") or 0) + float(pr.get("nanos") or 0) / 1e9
            except (TypeError, ValueError):
                continue
            if not 2 <= val <= 20:
                continue
            upd = parse_iso(fp.get("updateTime"))
            age = int((now - upd) / 60) if upd else None
            cand = (age if age is not None else 10 ** 6, val)
            if best is None or cand < best[0]:
                best = (cand, val, age, (pl.get("displayName") or {}).get("text") or "")
        if best:
            break
    if not best:
        return None
    _, val, age, name = best
    if age is None:
        when = ""
    elif age < 60:
        when = " · %d min temu" % age
    elif age < 48 * 60:
        when = " · %d h temu" % (age // 60)
    else:
        when = " · %d dni temu" % (age // 1440)
    return {"text": ("%.2f zł" % val).replace(".", ",") + when, "pb95": round(val, 2), "age_min": age, "station": name}


def parse_iso(s):
    """ISO 8601 (Z albo +hh:mm) -> unix; None gdy nie da się."""
    if not s or not isinstance(s, str):
        return None
    try:
        import datetime
        t = s.replace("Z", "+00:00")
        if "." in t:
            # ułamki sekund o dowolnej długości
            head, tail = t.split(".", 1)
            m = re.match(r"(\d+)(.*)", tail)
            t = head + (m.group(2) if m else "")
        d = datetime.datetime.fromisoformat(t)
        if d.tzinfo is None:
            d = d.replace(tzinfo=datetime.timezone.utc)
        return d.timestamp()
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------- geometria

def cum_dist(pts):
    out = [0.0]
    for i in range(1, len(pts)):
        out.append(out[-1] + ntt.dist_m(pts[i - 1], pts[i]))
    return out


def simplify(pts, tol_m=3.0):
    """Douglas-Peucker (iteracyjnie), punkty jako (lat, lon[, ...])."""
    if len(pts) < 3:
        return list(pts)
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        best, bi = 0.0, -1
        for i in range(a + 1, b):
            d, _ = ntt.point_segment(pts[i], pts[a], pts[b])
            if d > best:
                best, bi = d, i
        if best > tol_m:
            keep[bi] = True
            stack.append((a, bi))
            stack.append((bi, b))
    return [p for p, k in zip(pts, keep) if k]


def densify(pts, step_m=25.0):
    """Dokłada punkty, żeby odcinki były krótsze niż step_m (ekran rzutuje
    pozycję na linię; limity i fotoradary mają wtedy dokładny indeks)."""
    out = [pts[0]]
    for i in range(1, len(pts)):
        a, b = pts[i - 1], pts[i]
        d = ntt.dist_m(a, b)
        n = int(d // step_m)
        for k in range(1, n + 1):
            t = k / (n + 1)
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
        out.append(b)
    return out


def nearest_index(pts, p, start=0, window=None):
    """Indeks punktu trasy najbliższego p (opcjonalnie w oknie od start)."""
    best, bi = None, start
    end = len(pts) if window is None else min(len(pts), start + window)
    for i in range(start, end):
        d = ntt.dist_m(pts[i], p)
        if best is None or d < best:
            best, bi = d, i
    return bi, best


def sections_in_order(cams):
    """Punkty fotoradarów trasy: zostają fotoradary i te odcinki pomiaru, których POCZĄTEK, a potem KONIEC (ta sama para)
    leżą na trasie w tej kolejności. Mapa nie zna kierunku odcinka: jadąc w drugą stronę trasa mija najpierw koniec, potem
    początek cudzego odcinka. Taki „odcinek” ekran liczył od początku do końca całej trasy (22.12.2026; urządzenie filtruje
    tak samo od 2.4.1 w routeMapPoints, ale tras z dodatku nie filtruje – mają już swoje punkty).
    Każdy początek bierze najbliższy późniejszy, jeszcze niewzięty koniec swojej pary."""
    cams = sorted(cams, key=lambda c: c["idx"])
    keep = [c["type"] == ntt.P_CAMERA for c in cams]
    for i, c in enumerate(cams):
        if c["type"] != ntt.P_SECTION_START:
            continue
        for j in range(i + 1, len(cams)):
            e = cams[j]
            if e["type"] == ntt.P_SECTION_END and e["pair"] == c["pair"] and e["idx"] > c["idx"] and not keep[j]:
                keep[i] = keep[j] = True
                break
    return [c for c, k in zip(cams, keep) if k]


def turns_from_geometry(pts, cum):
    """Skręty z kształtu trasy (plik GPX bez wskazówek): zmiana kierunku
    mierzona na ok. 25 m przed i za punktem; skręt tam, gdzie zmiana jest
    największa w oknie 40 m, od 35 stopni."""
    n = len(pts)
    ang = [0.0] * n
    for i in range(1, n - 1):
        a = i
        while a > 0 and cum[i] - cum[a] < 25:
            a -= 1
        b = i
        while b < n - 1 and cum[b] - cum[i] < 25:
            b += 1
        if a == i or b == i:
            continue
        ang[i] = ntt.angle_diff(ntt.bearing(pts[a], pts[i]), ntt.bearing(pts[i], pts[b]))
    out = []
    i = 1
    while i < n - 1:
        if abs(ang[i]) < 35:
            i += 1
            continue
        j = i
        k = i
        while k < n - 1 and cum[k] - cum[i] <= 40:
            if abs(ang[k]) > abs(ang[j]):
                j = k
            k += 1
        d = ang[j]
        ad = abs(d)
        if ad >= 150:
            t = T_UTURN
        elif ad >= 100:
            t = T_SHARP_L if d < 0 else T_SHARP_R
        elif ad >= 55:
            t = T_LEFT if d < 0 else T_RIGHT
        else:
            t = T_SLIGHT_L if d < 0 else T_SLIGHT_R
        out.append({"idx": j, "type": t, "exit": 0, "text": ""})
        i = j + 1
        while i < n - 1 and cum[i] - cum[j] <= 40:
            i += 1
    return out


# ---------------------------------------------------------------- skręty z silnika tras: te same reguły kąta co na ekranie (1.7.15)
# Silnik tras (GraphHopper) podaje wskazówki z własnej logiki węzłów; ekran liczy je w groute.cpp (buildRoute). Reguły z groute.cpp (commit 3c38049,
# Adrian i Paweł 30.11: fałszywe i powtórzone skręty na łukach i szerokich skrzyżowaniach) stosujemy tu do kształtu trasy w miejscu każdej wskazówki.
# Bez topologii grafu (nie znamy dróg odchodzących w bok) przepisujemy tylko to, co da się ocenić z kształtu i nazw ulic.

def _bearing_over(pts, cum, idx, direction, metres):
    """Kierunek z pts[idx] do punktu ok. metres dalej (direction +1 naprzód, -1 wstecz); None, gdy trasa jest za krótka (jak bearingOver)."""
    i = idx
    while abs(cum[i] - cum[idx]) < metres:
        j = i + direction
        if j < 0 or j >= len(pts):
            break
        i = j
    if i == idx:
        return None
    return ntt.bearing(pts[idx], pts[i]) if direction > 0 else ntt.bearing(pts[i], pts[idx])


def _bearing_band(pts, cum, idx, direction, near_m, far_m):
    """Kierunek odcinka między near_m a far_m metrów od pts[idx]; None, gdy trasa jest krótsza niż far_m po tej stronie (jak bearingBand)."""
    i = idx
    near = None
    while abs(cum[i] - cum[idx]) < far_m:
        j = i + direction
        if j < 0 or j >= len(pts):
            return None
        i = j
        if near is None and abs(cum[i] - cum[idx]) >= near_m:
            near = i
    if near is None or near == i:
        return None
    return ntt.bearing(pts[near], pts[i]) if direction > 0 else ntt.bearing(pts[i], pts[near])


def _classify_turn(d):
    """Rodzaj skrętu z kąta d (ujemny = w lewo), progi jak classify() w groute.cpp."""
    a = abs(d)
    if a > 165:
        return T_UTURN
    if a > 120:
        return T_SHARP_L if d < 0 else T_SHARP_R
    if a > 45:
        return T_LEFT if d < 0 else T_RIGHT
    return T_SLIGHT_L if d < 0 else T_SLIGHT_R


_SKRETY_Z_KATA = (T_SLIGHT_L, T_LEFT, T_SHARP_L, T_SLIGHT_R, T_RIGHT, T_SHARP_R)


def refine_turns(pts, instr):
    """Wskazówki z silnika tras po regułach kąta z ekranu (groute.cpp 3c38049): kąt przy samym węźle (25 m), szerokie okno 15–60 m tylko wygasza małe
    skoki kształtu, lekki skręt poniżej 20 stopni to nie skręt, ta sama ulica łagodnie zakręcająca (poniżej 45 stopni) to nie skręt, a rodzaj skrętu
    wynika z kąta przy węźle (ten sam kierunek co w silniku, inaczej zostaje wskazówka silnika). Ronda, rozwidlenia (trzymaj się), zawracanie,
    punkty, prom i meta bez zmian. Zwraca nową listę."""
    n = len(pts)
    if n < 3 or not instr:
        return instr
    cum = [0.0] * n
    for i in range(1, n):
        cum[i] = cum[i - 1] + ntt.dist_m(pts[i - 1], pts[i])
    out = []
    prev_name = ""
    for t in instr:
        idx = t.get("idx", 0)
        if t.get("type") not in _SKRETY_Z_KATA or not (0 < idx < n - 1):
            out.append(t)
            prev_name = t.get("text") or prev_name
            continue
        li, lo = _bearing_over(pts, cum, idx, -1, 25), _bearing_over(pts, cum, idx, +1, 25)
        wi, wo = _bearing_band(pts, cum, idx, -1, 15, 60), _bearing_band(pts, cum, idx, +1, 15, 60)
        bi, bo = (li if li is not None else wi), (lo if lo is not None else wo)
        if bi is None or bo is None:
            out.append(t)
            prev_name = t.get("text") or prev_name
            continue
        d = ntt.angle_diff(bi, bo)
        if None not in (li, lo, wi, wo) and abs(d) < 60 and abs(ntt.angle_diff(wi, wo)) < 20:
            d = ntt.angle_diff(wi, wo)
        slight = t["type"] in (T_SLIGHT_L, T_SLIGHT_R)
        name = t.get("text") or ""
        if slight and abs(d) < 20:
            prev_name = name or prev_name
            continue                                   # prosto: lekki skręt silnika to szum kształtu (rozwidlenia silnik zgłasza jako „trzymaj się”)
        if slight and abs(d) < 45 and name and name == prev_name:
            continue                                   # ta sama ulica łagodnie zakręca: to nie jest skręt
        gh_left = t["type"] in (T_SLIGHT_L, T_LEFT, T_SHARP_L)
        if abs(d) >= 20 and (d < 0) == gh_left:
            t = dict(t, type=_classify_turn(d))        # ten sam kierunek: rodzaj z kąta przy węźle; przeciwny: zostaje wskazówka silnika
        out.append(t)
        prev_name = name or prev_name
    return out


# ---------------------------------------------------------------- GPX

def parse_gpx(data):
    """Plik GPX -> {"name", "pts": [(lat, lon)], "wpts": [{"lat","lon","name"}], "rte_turns": [...]}.
    Bierze pierwszy <trk> (wszystkie segmenty), a bez niego <rte>."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise ValueError("zły plik GPX: %s" % e)

    def tag(el):
        return el.tag.split("}")[-1]
    name = ""
    pts = []
    wpts = []
    rte_turns = []
    # nazwa trasy: <name> bezpośrednio w trk/rte/metadata/gpx (nie nazwy punktów)
    for parent in root.iter():
        if tag(parent) in ("gpx", "metadata", "trk", "rte"):
            for el in parent:
                if tag(el) == "name" and (el.text or "").strip():
                    name = (el.text or "").strip()
                    break
        if name:
            break
    for trk in [e for e in root.iter() if tag(e) == "trk"]:
        for p in trk.iter():
            if tag(p) == "trkpt":
                pts.append((float(p.get("lat")), float(p.get("lon"))))
        if pts:
            break
    if not pts:
        for rte in [e for e in root.iter() if tag(e) == "rte"]:
            for p in rte:
                if tag(p) == "rtept":
                    pts.append((float(p.get("lat")), float(p.get("lon"))))
                    nm = ""
                    for c in p:
                        if tag(c) in ("name", "desc"):
                            nm = (c.text or "").strip()
                            break
                    rte_turns.append(nm)
            if pts:
                break
    # BMW Motorrad Connected (2.3.0): <trk> = the road, <rte> = the named stops (start, via, end) with
    # <cnrd:routeOptions windingness ...><cnrd:avoidances .../> -> our variant and avoidances
    bmw = {}
    for rte in [e for e in root.iter() if tag(e) == "rte"]:
        for el in rte.iter():
            if tag(el) == "routeOptions":
                bmw["windingness"] = el.get("windingness") or ""
            elif tag(el) == "avoidances":
                bmw["avoid"] = [k for k, v in el.attrib.items() if v == "forbid"]
        if pts and not rte_turns:
            rpts = [p for p in rte if tag(p) == "rtept"]
            for p in rpts[1:-1]:
                # 1.5.46: nasze punkty kształtu (stabilizacja dla cudzej nawigacji) to nie przystanki
                if any(tag(c) == "type" and (c.text or "").strip() == "shaping" for c in p):
                    continue
                nm = ""
                for c in p:
                    if tag(c) == "name" and (c.text or "").strip():
                        nm = (c.text or "").strip()
                if not nm:
                    for c in p:
                        if tag(c) == "desc" and (c.text or "").strip():
                            nm = (c.text or "").strip()
                wpts.append({"lat": float(p.get("lat")), "lon": float(p.get("lon")), "name": nm[:40]})
        break
    for w in [e for e in root.iter() if tag(e) == "wpt"]:
        nm = ""
        for c in w:
            if tag(c) == "name":
                nm = (c.text or "").strip()
        wpts.append({"lat": float(w.get("lat")), "lon": float(w.get("lon")), "name": nm[:40]})
    if len(pts) < 2:
        raise ValueError("plik GPX nie ma trasy (trk/rte)")
    if len(pts) > 200000:
        raise ValueError("za dużo punktów w GPX")
    out = {"name": name[:40], "pts": pts, "wpts": wpts, "rte_turns": rte_turns}
    if bmw:
        out["variant"] = BMW_VARIANT.get(bmw.get("windingness", ""), None)
        out["avoid"] = [BMW_AVOID[a] for a in bmw.get("avoid", []) if a in BMW_AVOID]
    return out


# BMW Motorrad Connected: windingness of the planner -> our variant. Only "medium" is seen in a real file
# (Adrian's Poprad - Bierun, 8.11); "low"/"high" are the other values of the app's slider (to be checked on
# a colleague's file).
BMW_VARIANT = {"low": "szybko", "medium": "kreto", "high": "bardzo"}   # 1.7.19: „low” było „lekko” (wycofane)
BMW_WIND = {"szybko": "low", "kreto": "medium", "bardzo": "high"}
BMW_AVOID = {"motorways": "autostrady", "tollRoads": "platne", "dirtRoads": "gruntowe", "ferries": "promy"}


# Skręty w zapisie OsmAnd (TurnType): z nimi OsmAnd prowadzi głosowo po naszej trasie
# bez „Przyciągnij do dróg”. Plik z creator="OsmAndRouter" OsmAnd czyta jak własną trasę:
# ślad = droga, punkty <rte> = manewry (offset = numer punktu śladu).
OSMAND_TURN = {T_STRAIGHT: "C", T_SLIGHT_L: "TSLL", T_LEFT: "TL", T_SHARP_L: "TSHL", T_SLIGHT_R: "TSLR",
               T_RIGHT: "TR", T_SHARP_R: "TSHR", T_UTURN: "TU", T_KEEP_L: "KL", T_KEEP_R: "KR"}
OSMAND_ANGLE = {"TSLL": -30, "TL": -90, "TSHL": -135, "TSLR": 30, "TR": 90, "TSHR": 135, "TU": 180}
PL_TURN = {"C": "Prosto", "TSLL": "Lekko w lewo", "TL": "Skręć w lewo", "TSHL": "Ostro w lewo",
           "TSLR": "Lekko w prawo", "TR": "Skręć w prawo", "TSHR": "Ostro w prawo", "TU": "Zawróć",
           "KL": "Trzymaj się lewej", "KR": "Trzymaj się prawej"}


def osmand_turns(route):
    """Manewry trasy jako [(offset, turn, kąt, opis)] dla OsmAnd."""
    pts = route["pts"]
    out = []
    for t in sorted(route.get("turns") or [], key=lambda x: x["idx"]):
        if t["type"] == T_ROUNDABOUT:
            n = max(1, int(t.get("exit") or 1))
            tt, desc = "RNDB%d" % n, "Na rondzie %d. zjazd" % n
        elif t["type"] in OSMAND_TURN:
            tt = OSMAND_TURN[t["type"]]
            desc = PL_TURN[tt]
        else:
            continue
        if t.get("text"):
            desc += " – " + t["text"]
        out.append((min(max(0, int(t["idx"])), len(pts) - 1), tt, OSMAND_ANGLE.get(tt, 0), desc))
    return out


def to_gpx(route, osmand=False):
    if osmand:
        return to_gpx_osmand(route)
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<gpx version="1.1" creator="NT1100 Jazdy" xmlns="http://www.topografix.com/GPX/1/1">']
    name = route.get("name") or "Trasa"
    for w in route.get("waypoints") or []:
        p = route["pts"][w["idx"]]
        out.append('<wpt lat="%.6f" lon="%.6f"><name>%s</name></wpt>' % (p[0], p[1], esc(w.get("name") or "")))
    out.append("<trk><name>%s</name><trkseg>" % esc(name))
    for p in route["pts"]:
        out.append('<trkpt lat="%.6f" lon="%.6f"/>' % (p[0], p[1]))
    out.append("</trkseg></trk></gpx>")
    return "\n".join(out)


def stabilize_points(route, gap_m=8000.0, cap=25):
    """1.5.46 (Kurviger: Intelligent Route Stabilization; Adrian 9.11 „pod BMW”): punkty kształtu, żeby cudza
    nawigacja przeliczając trasę jechała tą samą drogą. Punkt 300 m za skrętem na inną drogę (tam rozjazd jest
    najbardziej prawdopodobny), nie gęściej niż co gap_m, najwyżej cap. Zwraca [(idx, opis)]."""
    pts, cum = route["pts"], route.get("cum") or cum_dist(route["pts"])
    if len(pts) < 3:
        return []
    out, last = [], 0.0
    stops = {w["idx"] for w in route.get("waypoints") or []}
    for t in sorted(route.get("turns") or [], key=lambda x: x["idx"]):
        i = int(t["idx"])
        if i <= 0 or i >= len(pts) - 1 or t.get("type") in (T_STRAIGHT, T_WAYPOINT, T_FINISH):
            continue
        j = i
        while j < len(pts) - 1 and cum[j] - cum[i] < 300:
            j += 1
        if cum[j] - last < gap_m or cum[-1] - cum[j] < 1000 or any(abs(j - k) < 3 for k in stops):
            continue
        out.append((j, (t.get("text") or "")[:40]))
        last = cum[j]
    # długie odcinki bez skrętów (np. 40 km jedną drogą z równoległą obok): punkt co 2·gap_m
    full = []
    prev = 0.0
    for j, d in out + [(len(pts) - 1, None)]:
        while cum[j] - prev > 2 * gap_m:
            prev += 2 * gap_m
            k = nearest_cum(cum, prev)
            full.append((k, ""))
        if d is not None:
            full.append((j, d))
        prev = cum[j]
    full.sort()
    if len(full) > cap:   # równo rozłożone
        step = len(full) / float(cap)
        full = [full[int(k * step)] for k in range(cap)]
    return full


def nearest_cum(cum, d):
    lo, hi = 0, len(cum) - 1
    while lo < hi:
        m = (lo + hi) // 2
        if cum[m] < d:
            lo = m + 1
        else:
            hi = m
    return lo


def to_gpx_bmw(route):
    """GPX w układzie BMW Motorrad Connected (jak plik z aplikacji BMW): <rte> z punktami start, po drodze,
    cel (name), rozszerzenie cnrd z długością, czasem, krętością i omijaniem, potem <trk> z całą drogą.
    Nawigacja BMW (Connected) wczytuje taki plik jak własną zaplanowaną trasę."""
    pts = route["pts"]
    name = esc(route.get("name") or "Trasa")
    times = route.get("times") or []
    length = 0.0
    for a, b in zip(pts, pts[1:]):
        k = math.cos(math.radians((a[0] + b[0]) / 2))
        length += math.hypot((b[0] - a[0]) * 110540.0, (b[1] - a[1]) * 111320.0 * k)
    dur = int(times[-1]) if len(times) == len(pts) and times else int(length / 1000.0 / RT_KMH.get(vnorm(route.get("variant")), 50) * 3600)
    av = set(route.get("avoid") or [])
    def fa(*keys):
        return "forbid" if av & set(keys) else "allow"
    wind = BMW_WIND.get(vnorm(route.get("variant")), "low")
    out = ["<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
           '<gpx xmlns="http://www.topografix.com/GPX/1/1" version="1.1" creator="BMW Motorrad Connected" '
           'xmlns:cnrd="http://www.bmw-motorrad.com/CNRD/1/0">',
           "<metadata><name>%s</name></metadata>" % name,
           '<rte><name>%s</name><extensions><cnrd:PlannedRouteExtension durationInSeconds="%d" lengthInMeters="%d">'
           '<cnrd:routeOptions windingness="%s" hilliness="ignore" optimization="%s">'
           '<cnrd:avoidances motorways="%s" tunnels="allow" ferries="%s" tollRoads="%s" dirtRoads="%s" />'
           "</cnrd:routeOptions></cnrd:PlannedRouteExtension></extensions>"
           % (name, dur, int(length), wind, "eco",
              fa("autostrady"), fa("promy"), fa("platne"), fa("gruntowe", "szutrowe"))]
    # przystanki z nazwą (<name>) i punkty kształtu bez nazwy (tylko <desc>, jak w plikach z aplikacji BMW)
    stops = [(0, "Start", None)]
    for w in sorted(route.get("waypoints") or [], key=lambda w: w["idx"]):
        if 0 < w["idx"] < len(pts) - 1:
            stops.append((w["idx"], w.get("name") or "", None))
    stops += [(i, None, d) for i, d in stabilize_points(route)]
    stops.append((len(pts) - 1, "Cel", None))
    stops.sort(key=lambda x: x[0])
    for i, nm, d in stops:
        p = pts[i]
        inner = ("<name>%s</name>" % esc(nm) if nm else "") + ("<desc>%s</desc>" % esc(d) if d else "")
        if nm is None:
            inner += "<type>shaping</type>"   # punkt kształtu, nie przystanek (nasz odczyt GPX go pomija)
        out.append('<rtept lat="%.6f" lon="%.6f">%s</rtept>' % (p[0], p[1], inner))
    out.append("</rte><trk><name>%s</name><trkseg>" % name)
    for p in pts:
        out.append('<trkpt lat="%.6f" lon="%.6f" />' % (p[0], p[1]))
    out.append("</trkseg></trk></gpx>")
    return "".join(out)


def to_gpx_osmand(route, start=None):
    pts = route["pts"]
    times = route.get("times") or []
    name = esc(route.get("name") or "Trasa")
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<gpx version="1.1" creator="OsmAndRouter" xmlns="http://www.topografix.com/GPX/1/1" '
           'xmlns:osmand="https://osmand.net">',
           "<metadata><name>%s</name></metadata>" % name]
    for w in route.get("waypoints") or []:
        p = pts[w["idx"]]
        out.append('<wpt lat="%.6f" lon="%.6f"><name>%s</name></wpt>' % (p[0], p[1], esc(w.get("name") or "")))
    out.append("<trk><name>%s</name><trkseg>" % name)
    # czas przy każdym punkcie (od teraz): bez niego OsmAnd po „Dołącz do dróg” liczy przyjazd z zera
    t0 = int(time.time() if start is None else start)
    tt = times if len(times) == len(pts) else [0] * len(pts)
    for p, ts in zip(pts, tt):
        out.append('<trkpt lat="%.6f" lon="%.6f"><time>%s</time></trkpt>'
                   % (p[0], p[1], time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0 + int(ts)))))
    out.append("</trkseg></trk>")
    # punkty trasy: start, każdy manewr, cel; time = sekundy do następnego punktu
    turns = [(0, "C", 0, "Start")] + [t for t in osmand_turns(route) if 0 < t[0] < len(pts) - 1]
    out.append("<rte><name>%s</name>" % name)
    for k, (off, tt, ang, desc) in enumerate(turns):
        nxt = turns[k + 1][0] if k + 1 < len(turns) else len(pts) - 1
        dt = int(times[nxt] - times[off]) if len(times) == len(pts) else 0
        p = pts[off]
        ext = "<osmand:time>%d</osmand:time><osmand:offset>%d</osmand:offset>" % (max(0, dt), off)
        if k > 0:
            ext += "<osmand:turn>%s</osmand:turn><osmand:turn-angle>%d</osmand:turn-angle>" % (tt, ang)
        out.append('<rtept lat="%.6f" lon="%.6f"><desc>%s</desc><extensions>%s</extensions></rtept>'
                   % (p[0], p[1], esc(desc), ext))
    p = pts[-1]
    out.append('<rtept lat="%.6f" lon="%.6f"><desc>Cel</desc><extensions><osmand:time>0</osmand:time>'
               '<osmand:offset>%d</osmand:offset></extensions></rtept>' % (p[0], p[1], len(pts) - 1))
    out.append("</rte></gpx>")
    return "\n".join(out)


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


RT_KMH = {"szybko": 62, "kreto": 46, "bardzo": 41}  # typowa średnia na trasie okrężnej


def circle(lat, lon, r_m, n=20):
    """Wielokąt (lon, lat) przybliżający koło o promieniu r_m metrów."""
    out = []
    for i in range(n):
        a = 2 * math.pi * i / n
        out.append([round(lon + r_m * math.sin(a) / (111320.0 * math.cos(math.radians(lat))), 6),
                    round(lat + r_m * math.cos(a) / 110540.0, 6)])
    return out + [out[0]]


# Obszar zakazany dla GraphHoppera 10 (T13, 28.12). Silnik najpierw porównuje PROSTOKĄT obszaru z prostokątem rozpiętym na KOŃCACH odcinka drogi
# (CustomWeightingHelper.in → GHUtility.createBBox, FetchMode.TOWER_ONLY), a dopiero potem z jego prawdziwym przebiegiem. Zakaz w środku łuku leży
# poza prostokątem końców, więc był po cichu pomijany (A4 Wieliczka–Ruczaj; sztuczna mapa z testu: 36 z 40 łuków). Dlatego obszar to MultiPolygon: właściwy
# wielokąt i dwa trójkąty po ok. 1 mm, które tylko rozciągają prostokąt o ZAKAZ_ZAPAS_M w każdą stronę. O wyniku decyduje już wtedy przebieg drogi.
ZAKAZ_ZAPAS_M = 3000.0
# Zakaz to bardzo duża kara, nie zero (T16, 28.12): przy zerze silnik nie może postawić startu ani celu na drodze z zakazem (błąd 400 albo start
# przeniesiony na inną drogę, np. przeciwną jezdnię). 20 m takiej drogi waży tyle co 2000 km objazdu, więc zakaz jest jechany tylko, gdy nie ma innej drogi.
ZAKAZ_KARA = "0.00001"
ZAKAZ_R_M = 60
ZAKAZ_BRAK_OBJAZDU = "nie da się ominąć tego miejsca: to jedyna droga między punktami"


def ban_area(ring):
    """Geometria GeoJSON obszaru zakazanego: ring = [[lon, lat], …] (zamknięty)."""
    lons, lats = [p[0] for p in ring], [p[1] for p in ring]
    dla = ZAKAZ_ZAPAS_M / 110540.0
    dlo = ZAKAZ_ZAPAS_M / (111320.0 * math.cos(math.radians(lats[0])))
    d = 1e-8            # ok. 1 mm: bok trójkąta kotwicy
    out = [[ring]]
    for lo, la, s in ((min(lons) - dlo, min(lats) - dla, 1), (max(lons) + dlo, max(lats) + dla, -1)):
        a = [round(lo, 8), round(la, 8)]
        out.append([[a, [round(a[0] + s * d, 8), a[1]], [a[0], round(a[1] + s * d, 8)], a]])
    return {"type": "MultiPolygon", "coordinates": out}


def seg_dist(p, a, b):
    """Odległość (m) punktu od odcinka; punkty (lat, lon)."""
    kx = 111320.0 * math.cos(math.radians(p[0]))
    ax, ay = (a[1] - p[1]) * kx, (a[0] - p[0]) * 110540.0
    bx, by = (b[1] - p[1]) * kx, (b[0] - p[0]) * 110540.0
    dx, dy = bx - ax, by - ay
    q = dx * dx + dy * dy
    t = 0.0 if q == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / q))
    return math.hypot(ax + t * dx, ay + t * dy)


def file_crc(path):
    crc = 0
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 16)
            if not b:
                break
            crc = binascii.crc32(b, crc)
    return crc


# ---------------------------------------------------------------- paczka trasy

def effective_saved(row):
    """R8.2: a legacy row counts as saved when the original flag is True OR the user explicitly kept it
    (library_user_saved). Never inferred from name/km/geometry; used by projection, picker, guards, capture."""
    return isinstance(row, dict) and (row.get("zapisana") is True or row.get("library_user_saved") is True)


DETACHED_MAX = 2000      # observable, bounded growth while physical deletion is disabled (R8.2)
ROUTES_MAX = 20000       # R8.2.1: explicit refusal (never pruning) when the legacy index would exceed this
ROUTE_ID_MAX = 0xffffffff  # NTR1 legacy id is uint32


class StaleRoute(RuntimeError):
    """R8.2.1: the source route (or `current`) changed while a derived line was being planned. HTTP 409 stale_route."""
    code = "stale_route"


class RouteIdCollision(ValueError):
    """R8.2.1: an explicit id already names a stored route (or orphan files). store_route is not an update operation."""


class RouteCapacity(RuntimeError):
    """R8.2.1: numbering or capacity exhausted; nothing is written, nothing is pruned. HTTP 503 capacity_exhausted."""
    code = "capacity_exhausted"


class Nav:
    def __init__(self, share, data, settings_fn, log_fn=None):
        self.dir = os.path.join(share, "nawigacja")
        self.routes_dir = os.path.join(self.dir, "trasy")
        self.map_dir = os.path.join(self.dir, "mapa")
        self.screen_dir = os.path.join(self.dir, "ekran")
        for d in (self.routes_dir, self.map_dir, self.screen_dir):
            os.makedirs(d, exist_ok=True)
        self.data = data
        self.settings_fn = settings_fn  # -> dict z ustawieniami nawigacji
        self.map = ntt.Map(self.map_dir)
        self.graph = graf.Graph(self.map_dir)
        self.addresses = adresy.Addresses(self.map_dir)
        self.lock = threading.RLock()
        self.legacy_sessions = None     # set by navapi (R8.2 session ledger); read-only here
        self.v2_links_fn = None         # optional callable -> [(rid, reason)] durable v2 references (navapi)
        self.state_path = os.path.join(data, "nawigacja.json")
        self.state = self._read(self.state_path, {})
        self.traffic_cache = {}
        self.fuel_cache = {}   # 1.5.23: (lat4, lon4) -> (czas, wynik)
        if log_fn:
            global LOG
            LOG = log_fn

    # ---- pliki
    @staticmethod
    def _read(path, default):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return default

    @staticmethod
    def _write(path, obj):
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
        os.replace(tmp, path)

    def save_state(self, **kw):
        with self.lock:
            self.state.update(kw)
            self._write(self.state_path, self.state)

    def settings(self):
        s = self.settings_fn() or {}
        return {
            "engine_url": (s.get("engine_url") or "").rstrip("/"),
            "map_url": (s.get("map_url") or "").rstrip("/"),
            "tomtom_key": s.get("tomtom_key") or "",
            # 1.7.8: drugie źródło korków (HERE, darmowy plan Limited); zdarzenia pytane w obu naraz i łączone
            "here_key": s.get("here_key") or "",
            # 1.5.23: ceny paliw (Google Places) i kalendarz na ekran 5"
            "google_key": s.get("google_key") or "",
            "calendar_entity": s.get("calendar_entity") or "",
            "lean_popup_deg": int(s.get("lean_popup_deg") or 20),
            "traffic_min": int(s.get("traffic_min") or 5),
            "car_alert_min": int(s.get("car_alert_min") or 5),
            "phone_tracker": s.get("phone_tracker") or "",
            # brama i garaż dla ekranu 5" (encje HA: cover / button / switch / lock; puste = brak)
            "gate_entity": s.get("gate_entity") or "",
            "garage_entity": s.get("garage_entity") or "",
            "offroute_m": int(s.get("offroute_m") or 150),
            "free_km": float(s.get("free_km") or 2),
            "default_variant": vnorm(s.get("default_variant") or "kreto"),
            # tryb pojazdu: w samochodzie trasy „jedź do”, objazdy i powroty liczą się najszybciej
            "vehicle": "auto" if s.get("vehicle") == "auto" else "moto",
            "go_variant": "szybko" if s.get("vehicle") == "auto" else vnorm(s.get("default_variant") or "kreto"),
            "curvy": curvy_sliders(s.get("curvy")),
            "curvy_levels": curvy_levels(s.get("curvy_levels") or CURVY_LEVELS_DEFAULT),
            # 1.7.17 (Adrian 30.11): motocykl domyślnie NIE omija płatnych dróg (omijanie płatnych wydłużało „Najszybciej” o 50–70%); zapisane ustawienie ma pierwszeństwo
            "avoid": s.get("avoid") if isinstance(s.get("avoid"), list) else ["gruntowe"],
            # 1.7.16: w samochodzie domyślnie tylko gruntowe (płatne drogi i autostrady dozwolone); motocykl zostaje przy „avoid”
            "avoid_auto": s.get("avoid_auto") if isinstance(s.get("avoid_auto"), list) else ["gruntowe"],
            "home": s.get("home") if isinstance(s.get("home"), dict) else None,
            "fav": [f for f in s.get("fav") if isinstance(f, dict)][:FAV_MAX] if isinstance(s.get("fav"), list) else [],
        }

    @staticmethod
    def avoid_default(s):
        """Domyślne omijanie dla trybu pojazdu z ustawień s (wynik settings()): auto -> avoid_auto, inaczej avoid."""
        return list(s["avoid_auto"] if s.get("vehicle") == "auto" else s["avoid"])

    # ---- lista tras
    def index(self):
        return self._read(os.path.join(self.dir, "trasy.json"), {"routes": [], "current": None, "next_id": 1})

    def save_index(self, idx):
        self._write(os.path.join(self.dir, "trasy.json"), idx)

    def route_path(self, rid, ext):
        return os.path.join(self.routes_dir, "%d.%s" % (int(rid), ext))

    def route(self, rid):
        return self._read(self.route_path(rid, "json"), None)

    def list_routes(self):
        idx = self.index()
        out = []
        for r in idx["routes"]:
            out.append(r)
        return {"routes": sorted(out, key=lambda r: (-r.get("created", 0), -r["id"])), "current": idx.get("current")}

    def references(self, idx=None, now=None):
        """Shared active/durable reference model (see legacy_ride_sessions.build_references).
        Caller holds no other lock; v2 references are read under Nav.lock -> ledger.lock (existing order).
        Any failure to read a source is reported as `unknown` and protects every route."""
        with self.lock:
            idx = idx if idx is not None else self.index()
            sessions = self.legacy_sessions.reference_rows() if self.legacy_sessions is not None else []
            v2, extra = [], []
            if self.v2_links_fn is not None:
                try:
                    v2 = list(self.v2_links_fn())
                except Exception:                                    # noqa: BLE001 - fail closed
                    extra.append("v2_refs_unavailable")
            refs = lrs.build_references(idx, self.state, time.time() if now is None else now,
                                        sessions=sessions, v2_links=v2)
            if extra:
                refs["unknown"] = sorted(set(refs["unknown"]) | set(extra))
            return refs

    def library_references(self, idx):
        """ACTIVE references only (current, fresh ride, pending delivery, car drive). Never a deletion proof;
        durable history is reported by references()."""
        return set(self.references(idx)["active"])

    def library_routes(self):
        """Read-only projection of the legacy panel, not the authenticated v2 ledger.
        Unknown/old false flags are review, not proof of expendability. No name/km dedup.
        Each record appears exactly once; a saved route retains its identity when in use.
        R8.2: `referenced` = ACTIVE reference; durable history does not make a route "in use"; a ride that
        went silent is `stale_ride` and is listed for review; effective_saved includes an explicit keep.
        """
        with self.lock:
            idx = self.index()
            refs = self.references(idx)
            sections = {k: [] for k in ("saved", "in_use", "review", "technical", "archive")}
            detached = {}
            for row in sorted(idx["routes"], key=lambda r: (-r.get("created", 0), -r["id"])):
                rid = row["id"]
                r = dict(row, referenced=rid in refs["active"], effective_saved=effective_saved(row),
                         library_meta_version=row.get("library_meta_version") or 0,
                         refs={"active": refs["active"].get(rid, []), "durable": refs["durable"].get(rid, [])})
                if rid in refs["stale"]:
                    r["stale_ride"] = True
                inv = row.get("library_inventory")
                if isinstance(inv, dict):
                    r["inventory_pending"] = True
                    detached[inv.get("reason") or "unknown"] = detached.get(inv.get("reason") or "unknown", 0) + 1
                if r.get("library_archived") is True and not r["referenced"]:
                    category = "archive"
                elif r["effective_saved"] and r.get("library_archived") is not True:
                    category = "saved"
                elif r["referenced"]:
                    category = "in_use"
                elif r.get("stale_ride"):
                    category = "review"
                elif r.get("library_technical") is True and r.get("zapisana") is False:
                    category = "technical"
                else:
                    category = "review"
                sections[category].append(r)
            out = {"schema": 1, "sections": sections, "deletion_allowed": False,
                   "inventory": {"detached": sum(detached.values()), "by_reason": detached, "max": DETACHED_MAX},
                   "refs_unknown": refs["unknown"]}
            if self.legacy_sessions is not None:
                out["ride_history"] = self.legacy_sessions.history()
            return out

    def library_archive(self, rid, version, archived, meta_version=None):
        """Reversible panel metadata only. Does not touch JSON/NTR or the v2 ledger.
        meta_version (optional, new UI) is a CAS on the independent library_meta_version (default 0)."""
        with self.lock:
            idx = self.index()
            row = next((r for r in idx["routes"] if r["id"] == rid), None)
            if row is None:
                return "not_found"
            if row.get("version") != version:
                return "version_conflict"
            if meta_version is not None and (row.get("library_meta_version") or 0) != meta_version:
                return "meta_conflict"
            if archived and rid in self.references(idx)["active"]:
                return "referenced"
            if (row.get("library_archived") is True) == archived:
                return "ok"
            row["library_archived"] = archived
            row["library_meta_version"] = (row.get("library_meta_version") or 0) + 1
            self.save_index(idx)
            return "ok"

    def library_promote(self, rid, version, meta_version):
        """Explicit 'keep in My routes' for an ambiguous legacy row: metadata only (library_user_saved=true).
        JSON/NTR are not repacked, the original `zapisana` flag stays, nothing is promoted automatically."""
        with self.lock:
            idx = self.index()
            row = next((r for r in idx["routes"] if r["id"] == rid), None)
            if row is None:
                return "not_found"
            if row.get("version") != version:
                return "version_conflict"
            if (row.get("library_meta_version") or 0) != meta_version:
                return "meta_conflict"
            if row.get("library_archived") is True:
                return "archived"
            if effective_saved(row):
                return "ok"
            row["library_user_saved"] = True
            row["library_meta_version"] = (row.get("library_meta_version") or 0) + 1
            self.save_index(idx)
            return "ok"

    def detach_technical(self, rid, reason):
        """R8.2 replacement for the automatic deletes (preview limit, rejected detour): the technical row stays
        (files, index entry, history) but is marked for a future, separately approved inventory. Refuses a
        route that is saved, referenced (active or durable) or unclassified. Returns True when marked."""
        with self.lock:
            idx = self.index()
            row = next((r for r in idx["routes"] if r["id"] == rid), None)
            if row is None or effective_saved(row) or row.get("zapisana") is not False:
                return False
            refs = self.references(idx)
            if lrs.protected(refs, rid):
                return False
            if isinstance(row.get("library_inventory"), dict):
                return True
            if sum(isinstance(r.get("library_inventory"), dict) for r in idx["routes"]) >= DETACHED_MAX:
                raise ValueError("limit podglądów technicznych wymaga inwentaryzacji (usuwanie wstrzymane)")
            row["library_technical"] = True
            row["library_inventory"] = {"reason": str(reason)[:24], "t": int(time.time())}
            self.save_index(idx)
            return True

    def _allocate_rid(self, idx):
        """Next free numeric id: above every indexed id, the index counter and every id reserved by the legacy
        session ledger, never an id whose files already exist (orphans are protected). Raises RouteCapacity."""
        if len(idx["routes"]) >= ROUTES_MAX:
            raise RouteCapacity("limit tras (%d) wymaga inwentaryzacji; nic nie usunięto" % ROUTES_MAX)
        floor = max([r["id"] for r in idx["routes"]] or [0]) + 1
        reserved = int(getattr(self.legacy_sessions, "max_rid", 0) or 0) + 1
        rid = max(int(idx.get("next_id") or 1), floor, reserved)
        while os.path.exists(self.route_path(rid, "json")) or os.path.exists(self.route_path(rid, "ntr")):
            rid += 1
        if rid > ROUTE_ID_MAX:
            raise RouteCapacity("wyczerpana numeracja tras (uint32)")
        return rid

    def store_route(self, route, make_current=True, zapisana=None, *, replace=False):
        """Zapisuje trasę (json + ntr) i oznacza jako bieżącą dla ekranu.
        1.7.12: zapisana=True tylko dla trasy zapisanej z planera (/api/nav/send); wynik liczenia (tablet, podgląd, test) ma false.
        zapisana=None zostawia to, co trasa już ma.
        R8.2.1: to NIE jest operacja aktualizacji. Trasa bez `id` dostaje nowy numer; jawny `id`, który już istnieje
        w indeksie albo ma pliki, kończy się RouteIdCollision (oryginał, jego JSON/NTR i metadane zostają nietknięte).
        `replace=True` jest jawną, rzadką operacją (odtwarzanie własnego, zarezerwowanego id przez dziennik sesji;
        nowa wersja tej samej trasy): nigdy nie jest używana przez objazd/via i zachowuje wszystkie metadane
        biblioteki istniejącego wiersza (zapisana/library_*)."""
        with self.lock:
            idx = self.index()
            rid = route.get("id")
            old_entry = None
            if rid:
                if type(rid) is not int or not 0 < rid <= ROUTE_ID_MAX:
                    raise ValueError("niepoprawny numer trasy")
                old_entry = next((r for r in idx["routes"] if r["id"] == rid), None)
                has_files = os.path.exists(self.route_path(rid, "json")) or os.path.exists(self.route_path(rid, "ntr"))
                if not replace and (old_entry is not None or has_files):
                    raise RouteIdCollision("trasa %d już istnieje" % rid)
                if old_entry is None and len(idx["routes"]) >= ROUTES_MAX:
                    raise RouteCapacity("limit tras (%d) wymaga inwentaryzacji; nic nie usunięto" % ROUTES_MAX)
            else:
                rid = self._allocate_rid(idx)
            if zapisana is not None:
                route["zapisana"] = bool(zapisana)
            idx["next_id"] = max(int(idx.get("next_id") or 1), rid + 1)
            route["id"] = rid
            # P1: preserve legacy uint32 version semantics without same-second collisions.
            previous = (old_entry.get("version") or 0) if old_entry else 0
            route["version"] = max(int(time.time()), int(previous) + 1)
            if route["version"] > 0xffffffff:
                raise ValueError("legacy route version exhausted")
            route.setdefault("created", route["version"])
            self._write(self.route_path(rid, "json"), route)
            with open(self.route_path(rid, "ntr"), "wb") as f:
                f.write(pack_ntr(route))
            entry = {"id": rid, "name": route.get("name"), "km": round(route["dist_m"] / 1000, 1),
                     "min": int(route.get("time_s", 0) / 60), "variant": route.get("variant"),
                     "created": route["created"], "version": route["version"], "source": route.get("source"),
                     "curvy": route.get("curvy"), "waypoints": len(route.get("waypoints") or []),
                     "zapisana": bool(route.get("zapisana"))}
            if route.get("parent_id") is not None:
                entry["parent_id"] = route["parent_id"]
                entry["parent_version"] = route.get("parent_version")
            if old_entry:
                for flag in ("library_archived", "library_technical", "library_user_saved", "library_meta_version",
                             "library_inventory"):
                    if flag in old_entry:
                        entry[flag] = old_entry[flag]
            elif entry["zapisana"] is False:
                entry["library_technical"] = True
            idx["routes"] = [r for r in idx["routes"] if r["id"] != rid] + [entry]
            if make_current:
                idx["current"] = rid
            self.save_index(idx)
        return rid

    # ---- R8.2.1: derived lines (reroute, via) never overwrite their source
    def _pair_sha(self, rid):
        out = []
        for ext in ("json", "ntr"):
            try:
                with open(self.route_path(rid, ext), "rb") as f:
                    out.append(hashlib.sha256(f.read()).hexdigest())
            except OSError:
                out.append(None)
        return tuple(out)

    def source_snapshot(self, rid=None):
        """Under nav.lock: the source route, its index row version, SHA of both files and the current pointer.
        rid=None = no source (via without a current route)."""
        with self.lock:
            idx = self.index()
            snap = {"rid": rid, "current": idx.get("current"), "route": None, "version": None, "sha": None}
            if rid is not None:
                row = next((r for r in idx["routes"] if r["id"] == rid), None)
                route = self.route(rid)
                if row is None or not route:
                    raise RuntimeError("brak trasy")
                snap.update(route=route, version=row.get("version"), sha=self._pair_sha(rid))
            return snap

    def commit_derived(self, snap, new, *, take_current, lineage=True):
        """Stores `new` (a freshly planned geometry) as a NEW technical line derived from snap['rid'].
        Re-validates under nav.lock: when the line would become current and the source or `current` changed since
        the snapshot, nothing is written and StaleRoute (409 stale_route) is raised. Without take_current a changed
        source/current only means a technical line that does not touch `current`.
        The source (id, version, both files, index metadata) is never written. The new line does not inherit
        zapisana/library_* flags, carries parent_id/parent_version (+ ride session) and, when it becomes current,
        gets exactly one history reference. Not exactly-once across a lost response (old contract has no request id)."""
        with self.lock:
            idx = self.index()
            src = snap["rid"]
            if take_current:
                if idx.get("current") != snap["current"]:
                    raise StaleRoute("bieżąca trasa zmieniona w trakcie liczenia")
                if src is not None:
                    row = next((r for r in idx["routes"] if r["id"] == src), None)
                    if row is None or row.get("version") != snap["version"] or self._pair_sha(src) != snap["sha"]:
                        raise StaleRoute("trasa źródłowa zmieniona w trakcie liczenia")
            for k in ("id", "version", "created", "zapisana"):
                new.pop(k, None)
            if src is not None and lineage:
                new["parent_id"] = src
                new["parent_version"] = snap["version"]
                sid = self.legacy_sessions.session_of(src) if self.legacy_sessions is not None else None
                if sid:
                    new["parent_session"] = sid
            rid = self.store_route(new, make_current=take_current, zapisana=False)
            if take_current:
                self.note_current(rid)
            if src is not None and lineage and self.legacy_sessions is not None:
                try:
                    self.legacy_sessions.adopt_line(src, rid, new["version"])
                except Exception as e:                      # noqa: BLE001 - never fail a stored route on bookkeeping
                    LOG("sesja jazdy: nie dopisano linii", rid, type(e).__name__)
            return rid

    def delete_route(self, rid, *, physical_deletion_approved=False):
        """R8.2: physical deletion is disabled for every caller. The two former automatic callers use
        detach_technical(); a future approved retention release must pass the explicit flag."""
        if not physical_deletion_approved:
            raise PermissionError("physical route deletion is disabled in R8.2 (use detach_technical)")
        with self.lock:
            idx = self.index()
            idx["routes"] = [r for r in idx["routes"] if r["id"] != rid]
            if idx.get("current") == rid:
                idx["current"] = None
            self.save_index(idx)
            for ext in ("json", "ntr"):
                try:
                    os.remove(self.route_path(rid, ext))
                except OSError:
                    pass

    def set_current(self, rid):
        with self.lock:
            idx = self.index()
            idx["current"] = rid if any(r["id"] == rid for r in idx["routes"]) else None
            self.save_index(idx)

    # ---- budowa paczki
    def build_route(self, pts, name="", source="gpx", instructions=None, waypoints=None, times=None,
                    variant=None, with_weather=True, start_time=None, limits_hint=None):
        """Z linii trasy robi pełną paczkę: skręty, limity, fotoradary, pogoda.
        Indeksy wskazówek (instructions[].idx) liczą się względem podanych pts;
        po zagęszczeniu są przeliczane. limits_hint: [{lat, lon, kmh}] z silnika,
        używane gdy mapa na karcie nie zna limitów."""
        pts = [(float(p[0]), float(p[1])) for p in pts]
        anchors = []
        for t in instructions or []:
            p = pts[max(0, min(len(pts) - 1, int(t.get("idx") or 0)))]
            anchors.append(p)
        if len(pts) > 4000:
            pts = simplify(pts, 4.0)
        pts = densify(pts, 30.0)
        if len(pts) > MAX_ROUTE_PTS:
            step = len(pts) / MAX_ROUTE_PTS
            pts = [pts[int(i * step)] for i in range(MAX_ROUTE_PTS)] + [pts[-1]]
        start = 0
        for t, p in zip(instructions or [], anchors):
            start, _ = nearest_index(pts, p, start)
            t["idx"] = start
        cum = cum_dist(pts)
        route = {"name": name[:40] or "Trasa", "source": source, "variant": variant, "pts": pts,
                 "dist_m": int(cum[-1]), "cum": [int(c) for c in cum]}
        # limity i etykiety dróg z mapy
        limits, labels = self.limits_along(pts, cum)
        if not limits and limits_hint:
            start = 0
            cur = None
            for h in limits_hint:
                start, _ = nearest_index(pts, (h["lat"], h["lon"]), start)
                if h["kmh"] != cur:
                    limits.append({"idx": start, "kmh": int(h["kmh"])})
                    cur = h["kmh"]
        route["limits"] = limits
        # skręty
        if instructions:
            instr = instructions
        else:
            instr = turns_from_geometry(pts, cum)
        for t in instr:
            if not t.get("text"):
                lab = labels.get(min(len(pts) - 1, t["idx"] + 3)) or labels.get(t["idx"])
                t["text"] = (lab or "")[:30]
        route["turns"] = instr
        # punkty po drodze
        wps = []
        for w in waypoints or []:
            i = w.get("idx")
            if i is None:
                i, _ = nearest_index(pts, (w["lat"], w["lon"]))
            wps.append({"idx": int(i), "name": (w.get("name") or "")[:30], "kind": int(w.get("kind", 1))})
            if w.get("leg"):
                wps[-1]["leg"] = w["leg"]
        if not wps or wps[-1]["idx"] < len(pts) - 2:
            wps.append({"idx": len(pts) - 1, "name": "cel", "kind": 2})
        else:
            wps[-1]["idx"] = len(pts) - 1
        wps[-1]["kind"] = 2
        route["waypoints"] = wps
        # czas: z silnika albo z klasy drogi
        if times and len(times) == len(pts):
            route["times"] = [int(t) for t in times]
        else:
            route["times"] = self.estimate_times(pts, cum, limits, labels)
        route["time_s"] = route["times"][-1] if route["times"] else 0
        # fotoradary i odcinki
        route["cameras"] = self.cameras_along(pts, cum)
        # krętość (jak dla jazd): suma zmian kierunku co 50 m na km
        route["curvy"] = curviness(pts, cum, self.settings()["curvy_levels"], instr if instructions else None)
        # pogoda dla punktów trasy
        route["weather"] = []
        if with_weather:
            try:
                route["weather"] = self.weather_along(pts, cum, route["times"], start_time)
            except Exception as e:
                log("pogoda dla trasy nieudana:", e)
        return route

    def limits_along(self, pts, cum):
        """Limity prędkości wzdłuż trasy (z mapy na karcie) i nazwy dróg."""
        limits = []
        labels = {}
        if not self.map.available():
            return limits, labels
        cur = None
        last_i = -1
        i = 0
        n = len(pts)
        while i < n:
            heading = ntt.bearing(pts[i], pts[min(n - 1, i + 2)]) if i < n - 1 else None
            m = self.map.match_road(pts[i][0], pts[i][1], heading, 25.0)
            if m:
                w, _, fwd, _ = m
                lim = w.limit if fwd or not w.limit_back else w.limit_back
                lab = w.label()
                if lab:
                    labels[i] = lab
                if lim != cur:
                    if limits and i - last_i < 3:
                        limits[-1] = {"idx": i, "kmh": lim}
                    else:
                        limits.append({"idx": i, "kmh": lim})
                    cur = lim
                    last_i = i
            # co ~60 m wystarczy
            step = 2
            while i + step < n and cum[i + step] - cum[i] < 60:
                step += 1
            i += step
        return limits, labels

    def estimate_times(self, pts, cum, limits, labels):
        """Czas przejazdu bez silnika tras: z limitu (85 %) albo klasy drogi."""
        times = [0]
        lim_i = 0
        lim = 0
        for i in range(1, len(pts)):
            while lim_i < len(limits) and limits[lim_i]["idx"] <= i:
                lim = limits[lim_i]["kmh"]
                lim_i += 1
            v = lim * 0.85 if lim else 60.0
            v = max(20.0, min(120.0, v))
            times.append(times[-1] + (cum[i] - cum[i - 1]) / (v / 3.6))
        return [int(t) for t in times]

    def cameras_along(self, pts, cum):
        out = []
        if not self.map.available():
            return out
        seen = set()
        i = 0
        n = len(pts)
        while i < n:
            for d, p in self.map.points_near(pts[i][0], pts[i][1], 90.0,
                                              (ntt.P_CAMERA, ntt.P_SECTION_START, ntt.P_SECTION_END)):
                if p.id in seen:
                    continue
                j, dj = nearest_index(pts, (p.lat, p.lon), max(0, i - 10), 30)
                if dj > 40:
                    continue
                seen.add(p.id)
                out.append({"idx": j, "type": p.kind, "limit": p.limit, "pair": p.pair})
            step = 2
            while i + step < n and cum[i + step] - cum[i] < 70:
                step += 1
            i += step
        return sections_in_order(out)

    def weather_along(self, pts, cum, times, start_time=None):
        """Prognoza Open-Meteo dla punktów co 30 min jazdy, na przewidywaną
        godzinę przejazdu (start = teraz albo podany czas). Wszystkie brakujące
        punkty idą jednym zapytaniem; prognozy są pamiętane 15 min (wspólnie
        dla wariantów liczonych równolegle)."""
        start = start_time or time.time()
        idxs = [0]
        next_t = 1800
        for i, t in enumerate(times):
            if t >= next_t:
                idxs.append(i)
                next_t = t + 1800
        if idxs[-1] != len(pts) - 1:
            idxs.append(len(pts) - 1)
        keys = [(round(pts[i][0], 1), round(pts[i][1], 1)) for i in idxs]
        now = time.time()
        with WX_LOCK:
            for k in [k for k, v in WX_CACHE.items() if now - v[0] > WX_TTL]:
                WX_CACHE.pop(k, None)
            missing = [k for k in dict.fromkeys(keys) if k not in WX_CACHE]
        if missing:
            q = urllib.parse.urlencode({
                "latitude": ",".join("%.1f" % k[0] for k in missing),
                "longitude": ",".join("%.1f" % k[1] for k in missing), "forecast_days": 3,
                "hourly": "temperature_2m,precipitation_probability,precipitation,weather_code,wind_speed_10m,wind_gusts_10m",
                "timezone": "GMT", "wind_speed_unit": "kmh"})
            j = http_json("https://api.open-meteo.com/v1/forecast?" + q, timeout=20)
            got = j if isinstance(j, list) else [j]
            with WX_LOCK:
                for k, v in zip(missing, got):
                    WX_CACHE[k] = (now, v)
        out = []
        for i, k in zip(idxs, keys):
            with WX_LOCK:
                fc = (WX_CACHE.get(k) or (0, {}))[1]
            h = fc.get("hourly") or {}
            tms = h.get("time") or []
            if not tms:
                continue
            at = start + times[i]
            want = time.strftime("%Y-%m-%dT%H:00", time.gmtime(int(round(at / 3600.0)) * 3600))
            j = tms.index(want) if want in tms else (0 if at < time.time() + 3600 else len(tms) - 1)

            def val(name):
                arr = h.get(name) or []
                return arr[j] if j < len(arr) else None
            out.append({"idx": i, "t": int(at), "temp": val("temperature_2m"), "rain_prob": val("precipitation_probability"),
                        "rain": val("precipitation"), "code": val("weather_code"), "wind": val("wind_speed_10m"),
                        "gust": val("wind_gusts_10m")})
        return out

    def along_route(self, route, kinds=None, max_m=2000.0, limit=300):
        """POI wzdłuż trasy (np. stacje paliw): do max_m od linii, posortowane
        po kilometrze trasy. Zwraca [{lat, lon, kind, name, km, off_m}]."""
        pts = [(float(p[0]), float(p[1])) for p in route.get("pts") or []]
        if len(pts) < 2 or not self.map.available():
            return []
        cum = route.get("cum") or cum_dist(pts)
        found = {}
        i = 0
        n = len(pts)
        while i < n:
            for d, p in self.map.points_near(pts[i][0], pts[i][1], max_m + 300.0, kinds):
                if p.id in found and found[p.id][0] <= d:
                    continue
                found[p.id] = (d, i, p)
            step = 1
            while i + step < n and cum[i + step] - cum[i] < 500:
                step += 1
            i += step
        out = []
        for d0, i0, p in found.values():
            j, d = nearest_index(pts, (p.lat, p.lon), max(0, i0 - 30), 60)
            if d > max_m:
                continue
            out.append({"lat": round(p.lat, 6), "lon": round(p.lon, 6), "kind": p.kind, "name": p.name,
                        "km": round(cum[j] / 1000.0, 1), "off_m": int(d), "idx": j})
        out.sort(key=lambda x: (x["km"], x["off_m"]))
        return out[:limit]

    # ---- 1.6.2: paczka „Ciekawe miejsca” (Wikipedia) z serwera map: miejsca.json, pamiętane 6 h
    P_CIEKAWE = 90

    def ciekawe(self):
        """Siatka 0,1° → miejsca [{n,g,lat,lon,t,o}] albo None, gdy paczki nie ma na serwerze map."""
        c = getattr(self, "_ciekawe", None)
        now = time.time()
        if c and now - c[0] < 300:
            return c[1]
        grid = None
        url = self.settings()["map_url"]
        if url:
            try:
                d = http_json(url + "/miejsca.json", timeout=20)
                grid = {}
                for m in d.get("miejsca", []):
                    grid.setdefault((int(m["lat"] * 10), int(m["lon"] * 10)), []).append(m)
            except Exception:
                grid = None
        self._ciekawe = (now, grid)
        return grid

    def ciekawe_along(self, route, max_m=5000.0, limit=150):
        """Ciekawe miejsca do max_m od trasy, po kilometrze trasy; None = paczki nie ma."""
        grid = self.ciekawe()
        if grid is None:
            return None
        pts = [(float(p[0]), float(p[1])) for p in route.get("pts") or []]
        if len(pts) < 2:
            return []
        cum = route.get("cum") or cum_dist(pts)
        found = {}
        i, n = 0, len(pts)
        while i < n:
            ky, kx = int(pts[i][0] * 10), int(pts[i][1] * 10)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    for m in grid.get((ky + dy, kx + dx), ()):
                        d = ntt.dist_m(pts[i], (m["lat"], m["lon"]))
                        if d <= max_m + 1000 and (m["t"] not in found or found[m["t"]][0] > d):
                            found[m["t"]] = (d, i, m)
            step = 1
            while i + step < n and cum[i + step] - cum[i] < 1000:
                step += 1
            i += step
        out = []
        for d0, i0, m in found.values():
            j, d = nearest_index(pts, (m["lat"], m["lon"]), max(0, i0 - 60), 120)
            if d > max_m:
                continue
            out.append({"lat": m["lat"], "lon": m["lon"], "kind": self.P_CIEKAWE, "name": m.get("n") or m["t"],
                        "km": round(cum[j] / 1000.0, 1), "off_m": int(d), "idx": j, "opis": m.get("o", ""), "foto": m.get("z", ""),
                        "grupa": m.get("g", ""),
                        "wiki": "https://pl.wikipedia.org/wiki/" + urllib.parse.quote(m["t"].replace(" ", "_"))})
        out.sort(key=lambda x: (x["km"], x["off_m"]))
        return out[:limit]

    # ---- silnik tras (GraphHopper)
    def engine_ok(self):
        return bool(self.settings()["engine_url"])

    # 1.5.50 (spójność z ekranem): siła unikania 1..5 jak na ekranie (groute.cpp avoidFactor, kLvl) – ten sam
    # mnożnik priorytetu drogi; 5 = zakaz (droga wykluczona) dla każdej opcji. Bez podanej siły zostają dotychczasowe stałe mnożniki.
    AVOID_LVL = {1: 0.8, 2: 0.5, 3: 0.25, 4: 0.1, 5: 0.02}

    @classmethod
    def avoid_levels(cls, raw):
        """Siły unikania z ekranu: {nazwa: 1..5}; śmieci i zera pominięte, pusty wynik = None."""
        out = {}
        if isinstance(raw, dict):
            for k, v in raw.items():
                try:
                    v = int(v)
                except (TypeError, ValueError):
                    continue
                if k in AVOID and 1 <= v <= 5:
                    out[k] = v
        return out or None

    _EV = {"t": 0.0, "v": frozenset()}

    def engine_ev(self):
        """Nazwy encoded values grafu silnika (z /info, pamiętane 10 min; pusty zbiór, gdy silnik nie odpowiada). Pozwala używać w modelu tylko tego,
        co graf ma: np. `urban_density` pojawia się dopiero po pełnym imporcie z nowym config.yml (miesięczna aktualizacja)."""
        now = time.time()
        if now - self._EV["t"] < 600:
            return self._EV["v"]
        url = self.settings()["engine_url"]
        ev = frozenset()
        if url:
            try:
                ev = frozenset((http_json(url + "/info", timeout=4).get("encoded_values") or {}).keys())
            except Exception:
                ev = frozenset()
        self._EV["t"], self._EV["v"] = (now if ev or not url else now - 540), ev     # puste: ponów za ok. minutę
        return ev

    def gh_custom_model(self, variant, avoid, levels=None):
        variant = vnorm(variant)
        lv = levels or {}

        def mul(name, default):
            l = lv.get(name)
            if not l:
                return default
            if l >= 5:
                return "0"   # 5 = zakaz naprawdę (wykluczone), jak w rdzeniu na ekranie; wcześniej tylko autostrady
            return str(self.AVOID_LVL[l])
        pr = []
        if variant == "szybko":
            pass
        else:
            sl = self.settings()["curvy"][variant]
            g, z = sl["glowne"] / 100.0, sl["zakrety"] / 100.0
            straight = round(1 - 0.65 * z, 3)
            prim = round(1 - 0.5 * g, 3)
            c97, c90 = straight, min(1.0, round(straight + 0.2, 3))
            if variant == "bardzo":
                # 1.7.17: pomiar 30.11 na 36 trasach: „kręto” i „bardzo” różniły się o 0,2% dystansu (mediana); teraz „bardzo” mocniej karze proste i drogi główne
                c97, c90, prim = round(straight * 0.6, 3), round(min(1.0, straight * 0.6 + 0.25), 3), round(prim * 0.7, 3)
            pr += [{"if": "road_class == MOTORWAY", "multiply_by": str(round(max(0.05, 1 - 0.9 * g), 3))},
                   {"else_if": "road_class == TRUNK", "multiply_by": str(round(max(0.05, 1 - 0.8 * g), 3))},
                   {"else_if": "road_class == PRIMARY", "multiply_by": str(prim)},
                   {"if": "curvature > 0.97", "multiply_by": str(c97)},
                   {"else_if": "curvature > 0.9", "multiply_by": str(c90)}]
            if variant == "bardzo":
                pr.append({"if": "road_class == SECONDARY", "multiply_by": "0.6"})
                pr.append({"if": "road_environment == TUNNEL", "multiply_by": "0.5"})
        # gruntowe: polne i leśne (track, ziemia, trawa, piach); szutrowe: drogi publiczne
        # z nawierzchnią szutrową/utwardzoną, legalne dla motocykla – osobna opcja
        if "gruntowe" in avoid:
            # 1.7.17: drogi leśne/polne (track) domyślnie całkiem zablokowane. Pomiar 30.11 na silniku: mnożniki 0,05, 0,005 i 0,0005 dawały identyczną trasę
            # (do 15% pętli po tracku, także brakujące `surface`), a dopiero 0 usuwa tracki bez wydłużenia trasy; punkt startu/celu na tracku przyciąga się wtedy
            # do najbliższej drogi dozwolonej (do ok. 1 km). Siła ustawiona poziomem (1–5) działa jak dotąd.
            pr.append({"if": "road_class == TRACK", "multiply_by": mul("gruntowe", "0")})
            pr.append({"if": "surface == UNPAVED || surface == DIRT || surface == GROUND || surface == GRASS || surface == SAND",
                       "multiply_by": mul("gruntowe", "0.05")})
        if "szutrowe" in avoid:
            pr.append({"if": "surface == GRAVEL || surface == FINE_GRAVEL || surface == COMPACTED",
                       "multiply_by": mul("szutrowe", "0.1")})
        if "platne" in avoid:
            # 1.7.16: tylko toll == ALL (płatne dla wszystkich pojazdów). toll == HGV to e-TOLL tylko dla ciężarówek: dla motocykla i auta te odcinki są
            # darmowe, a stara reguła omijała przez to państwowe odcinki A2/A4 (pomiar 30.11: Wrocław–Katowice 107→177 min, Warszawa–Łódź 79→146 min)
            pr.append({"if": "toll == ALL", "multiply_by": mul("platne", "0.1")})
        if "autostrady" in avoid:
            pr.append({"if": "road_class == MOTORWAY", "multiply_by": mul("autostrady", "0")})
        if "promy" in avoid:
            pr.append({"if": "road_environment == FERRY", "multiply_by": "0"})
        # 1.7.17: bruk (kocie łby) i kostka nie są dobrą drogą dla motocykla (pomiar: do 9 km w „bardzo” w Sudetach)
        pr.append({"if": "surface == COBBLESTONE", "multiply_by": "0.4"})
        pr.append({"if": "surface == PAVING_STONES", "multiply_by": "0.75"})
        if variant == "szybko":
            di = DI_SZYBKO   # 1.8.2: 30 s/km (było 70; Adrian 30.11 po pomiarze: kara za dystans wybierała krótszą, ale wolniejszą trasę)
        else:
            # dluzej 0 = jak najkrócej (70), 100 = długość prawie bez znaczenia (5)
            di = int(round(70 - 0.65 * self.settings()["curvy"][variant]["dluzej"]))
        out = {"priority": pr, "distance_influence": di}
        # 1.7.17: prędkości motocykla w zabudowie (GraphHopper 10 nie zna reguł dla Polski: ta sama prędkość w mieście i poza nim). Tylko gdy graf ma
        # `urban_density` (po imporcie z config.yml z 1.7.17) i tylko w trybie motocykla; limit_to jedynie obniża, więc zgodne z LM.
        ev = self.engine_ev() if hasattr(self, "engine_ev") else ()
        if self.settings().get("vehicle") != "auto" and "urban_density" in ev:
            out["speed"] = [{"if": "urban_density == CITY", "limit_to": "40"},
                            {"else_if": "urban_density == RESIDENTIAL", "limit_to": "55"}]
        return out

    def engine_profile(self):
        """Profil silnika dla bieżącego pojazdu: „auto” (osobny model: bez kar motocykla za ulice mieszkalne),
        o ile silnik go ma (GET /info, pamiętane 5 min); inaczej „motocykl” jak dotąd (silnik bez przebudowy)."""
        if self.settings().get("vehicle") != "auto":
            return "motocykl"
        c = getattr(self, "_profile_cache", None)
        now = time.time()
        if not c or now - c[0] > 300:
            names = ()
            try:
                info = http_json(self.settings()["engine_url"] + "/info", timeout=5)
                names = tuple(p.get("name") for p in info.get("profiles", []) if isinstance(p, dict))
            except Exception:
                names = ()
            c = self._profile_cache = (now, names)
        return "auto" if "auto" in c[1] else "motocykl"

    def gh_route(self, points, variant, avoid, round_trip_km=None, heading=None, skip=None, seed=None,
                 avoid_segment=None, alternatives=0, levels=None, blocks=None):
        """alternatives > 0 (1.5.46, „Inna trasa” z ekranu): algorytm alternative_route silnika, zwraca listę
        tras (pierwsza = najlepsza), inaczej jedną trasę."""
        s = self.settings()
        if not s["engine_url"]:
            raise RuntimeError("brak adresu silnika tras w ustawieniach")
        body = {"points": [[p[1], p[0]] for p in points], "profile": self.engine_profile(), "locale": "pl",
                "instructions": True, "points_encoded": False, "calc_points": True, "elevation": False,
                "details": ["time", "max_speed", "road_class", "surface"], "ch.disable": True,
                # 1.5.46 (e5, Adrian 9.11): bezpiecznik zapytania – po tylu ms silnik przerywa i zwraca błąd,
                # a ekran liczy trasę sam z grafu na karcie (rano 9.11 dodatek liczył bardzo długo)
                "timeout_ms": GH_TIMEOUT_MS,
                "custom_model": self.gh_custom_model(variant, avoid, levels)}
        seg = avoid_segment
        if seg and len(seg) >= 2:
            # objazd: pas 60 m wokół omijanego odcinka jako obszar zakazany
            sm = list(seg[::max(1, len(seg) // 40)])
            if sm[-1] != seg[-1]:
                sm.append(seg[-1])
            left, right = [], []
            for i, p in enumerate(sm):
                q = sm[min(len(sm) - 1, i + 1)] if i < len(sm) - 1 else sm[i - 1]
                h = math.radians(ntt.bearing(p, q) if i < len(sm) - 1 else ntt.bearing(q, p))
                dlat = 40.0 * math.cos(h + math.pi / 2) / 111320.0
                dlon = 40.0 * math.sin(h + math.pi / 2) / (111320.0 * math.cos(math.radians(p[0])))
                left.append([p[1] + dlon, p[0] + dlat])
                right.append([p[1] - dlon, p[0] - dlat])
            ring = left + right[::-1] + [left[0]]
            body["custom_model"].setdefault("areas", {"type": "FeatureCollection", "features": []})["features"].append(
                {"type": "Feature", "id": "objazd", "properties": {}, "geometry": ban_area(ring)})
            body["custom_model"]["priority"].insert(0, {"if": "in_objazd", "multiply_by": ZAKAZ_KARA})
        blocks = list(blocks or [])[:32]
        if blocks or seg:
            body["details"].append("edge_id")       # do sprawdzenia, czy zakaz naprawdę ominięty (ban_check)
        for k, bp in enumerate(blocks):
            # 1.7.11 (Apex): miejsca do ominięcia (zdarzenia na drodze) – koło 60 m jako obszar zakazany
            body["custom_model"].setdefault("areas", {"type": "FeatureCollection", "features": []})["features"].append(
                {"type": "Feature", "id": "blok%d" % k, "properties": {},
                 "geometry": ban_area(circle(bp[0], bp[1], ZAKAZ_R_M))})
            body["custom_model"]["priority"].insert(0, {"if": "in_blok%d" % k, "multiply_by": ZAKAZ_KARA})
        for k, sp in enumerate(skip or []):
            # pomiń miejscowość: koło wokół niej prawie zakazane (start w środku nadal da się wyjechać)
            body["custom_model"].setdefault("areas", {"type": "FeatureCollection", "features": []})["features"].append(
                {"type": "Feature", "id": "pomin%d" % k, "properties": {},
                 "geometry": ban_area(circle(sp["lat"], sp["lon"], sp["r"]))})
            body["custom_model"]["priority"].insert(0, {"if": "in_pomin%d" % k, "multiply_by": "0.02"})
        if round_trip_km:
            body["algorithm"] = "round_trip"
            body["round_trip.distance"] = int(round_trip_km * 1000)
            body["round_trip.seed"] = seed if seed is not None else int(time.time()) % 1000
            if heading is not None:
                body["heading"] = [int(heading)]
        if alternatives and not round_trip_km:
            body["algorithm"] = "alternative_route"
            body["alternative_route.max_paths"] = 1 + int(alternatives)
            body["alternative_route.max_weight_factor"] = 1.6
            body["alternative_route.max_share_factor"] = 0.6
        with GH_SEM:        # 1.7.16: limit równoległych zapytań (czekanie w kolejce liczy się do czasu odpowiedzi, nie do timeoutu silnika)
            try:
                j = http_json(s["engine_url"] + "/route", body, timeout=GH_TIMEOUT_MS / 1000.0 + 10)
            except urllib.error.HTTPError as e:
                # silnik odpowiada 400 z opisem (np. brak połączenia przy zakazach): pokaż go zamiast „HTTP Error 400”
                try:
                    msg = (json.loads(e.read()) or {}).get("message") or ""
                except Exception:
                    msg = ""
                raise RuntimeError(msg or ("silnik tras: HTTP %d" % e.code))
        if not j.get("paths"):
            raise RuntimeError(j.get("message") or "silnik nie zwrócił trasy")
        paths, hits = j["paths"], [0] * len(j["paths"])
        if blocks or seg:
            hits = [self.ban_check(p, blocks, seg) for p in paths]
            if hits[0] is None:
                raise RuntimeError(ZAKAZ_BRAK_OBJAZDU)
            paths, hits = zip(*[(p, h) for p, h in zip(paths, hits) if h is not None])      # dalsze alternatywy przez zakaz odpadają
        out = [dict(self.gh_parse(p), ban_hit=h) for p, h in zip(paths, hits)]
        return out if alternatives and not round_trip_km else out[0]

    @staticmethod
    def ban_check(path, blocks, seg):
        """Czy trasa szanuje zakazy: None = nie (jedzie przez zakaz, choć nie musi tam zaczynać ani kończyć: nie ma objazdu, jak dotąd błąd, a nie
        cicha trasa przez zamknięcie), 0 = omija wszystkie, n = tylu nie dało się ominąć, bo leżą na tym samym odcinku drogi (bez skrzyżowania po
        drodze) co start, punkt po drodze albo cel, albo tuż przy nich. seg = omijany odcinek trasy; przecięcie go w poprzek (wiadukt) nie jest jazdą
        po nim."""
        pts = [(c[1], c[0]) for c in path["points"]["coordinates"]]
        n = len(pts) - 1
        ids = [None] * max(1, n)
        for a, b, e in (path.get("details") or {}).get("edge_id") or []:
            for k in range(a, min(b, n)):
                ids[k] = e
        if n < 1 or ids[0] is None:
            return 0                        # silnik nie podał odcinków: nie ma czego sprawdzać
        stops = [(c[1], c[0]) for c in (path.get("snapped_waypoints") or {}).get("coordinates") or []] or [pts[0], pts[-1]]
        own = {ids[0], ids[-1]}
        for w in stops[1:-1]:
            k = min(range(n + 1), key=lambda i: (pts[i][0] - w[0]) ** 2 + (pts[i][1] - w[1]) ** 2)
            own.update(ids[max(0, k - 1):k + 1])

        def close(ps, r):
            """Odcinki trasy w prostokącie punktów ps powiększonym o r metrów (szybkie odsianie reszty trasy)."""
            la, lo = r / 110540.0, r / (111320.0 * math.cos(math.radians(ps[0][0])))
            s, m = min(p[0] for p in ps) - la, max(p[0] for p in ps) + la
            w, e = min(p[1] for p in ps) - lo, max(p[1] for p in ps) + lo
            return [k for k in range(n) if not (max(pts[k][0], pts[k + 1][0]) < s or min(pts[k][0], pts[k + 1][0]) > m
                                                or max(pts[k][1], pts[k + 1][1]) < w or min(pts[k][1], pts[k + 1][1]) > e)]
        hit = 0
        for b in blocks or []:
            on = {ids[k] for k in close([b], ZAKAZ_R_M) if seg_dist(b, pts[k], pts[k + 1]) <= ZAKAZ_R_M - 5}
            if not on:
                continue
            if not (on & own) and min(ntt.dist_m(b, w) for w in stops) > ZAKAZ_R_M + 15:
                return None
            hit += 1
        if seg and len(seg) >= 2:
            sm = list(seg[::max(1, len(seg) // 60)])
            ks = close(sm, 15)
            # po czym jedzie nowa trasa przy każdym punkcie omijanego odcinka: 0 = nie tędy, 1 = własny odcinek startu/celu, 2 = inny
            on = []
            for p in sm:
                e = [ids[k] for k in ks if seg_dist(p, pts[k], pts[k + 1]) <= 15]
                on.append(0 if not e else 1 if set(e) & own else 2)
            part = {1: 0.0, 2: 0.0}
            for i in range(len(sm) - 1):
                if on[i] and on[i + 1]:
                    part[max(on[i], on[i + 1])] += ntt.dist_m(sm[i], sm[i + 1])
            if part[2] > 100 or part[1] > 0.9 * sum(ntt.dist_m(sm[i], sm[i + 1]) for i in range(len(sm) - 1)):
                return None                 # nowa trasa jedzie tym samym odcinkiem: to nie jest objazd
            hit += part[1] > 100
        return hit

    @staticmethod
    def gh_parse(path):
        pts = [(c[1], c[0]) for c in path["points"]["coordinates"]]
        # czas narastająco z detali "time" (ms na odcinek punktów)
        times = [0.0] * len(pts)
        for a, b, ms in path.get("details", {}).get("time", []):
            seg = max(1, b - a)
            for k in range(a + 1, b + 1):
                if k < len(pts):
                    times[k] = times[a] + ms / 1000.0 * (k - a) / seg
        instr = []
        for ins in path.get("instructions", []):
            t = GH_SIGNS.get(ins.get("sign", 0), T_STRAIGHT)
            iv = ins.get("interval") or [0, 0]
            if t == T_STRAIGHT and ins.get("sign", 0) == 0:
                continue
            instr.append({"idx": int(iv[0]), "type": t, "exit": int(ins.get("exit_number") or 0),
                          "text": (ins.get("street_name") or ins.get("street_ref") or "")[:30]})
        limits = []
        for a, b, v in path.get("details", {}).get("max_speed", []):
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            if v <= 0 or v > 250 or a >= len(pts):
                continue
            limits.append({"lat": pts[a][0], "lon": pts[a][1], "kmh": int(round(v))})
        instr = refine_turns(pts, instr)     # 1.7.15: reguły kąta z ekranu (groute.cpp 3c38049)
        return {"pts": pts, "times": [int(t) for t in times], "instr": instr, "dist_m": path.get("distance", 0),
                "time_s": path.get("time", 0) / 1000.0, "snapped": path.get("snapped_waypoints"), "limits": limits}

    def gh_mix(self, points, legs, avoid, heading=None, skip=None, avoid_segment=None, levels=None, blocks=None):
        """Trasa z odcinków liczonych osobno, każdy swoim wariantem
        (legs[i] = wariant odcinka points[i] → points[i+1]), sklejona w jedną."""
        if len(legs) != len(points) - 1:
            raise RuntimeError("zła liczba odcinków")
        pairs = [((points[i]["lat"], points[i]["lon"]), (points[i + 1]["lat"], points[i + 1]["lon"])) for i in range(len(legs))]
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(4, len(legs)))) as ex:
            futs = [ex.submit(self.gh_route, list(pr), lv, avoid, None, heading if i == 0 else None, skip, None,
                              avoid_segment, 0, levels, blocks)
                    for i, (pr, lv) in enumerate(zip(pairs, legs))]
            parts = [f.result() for f in futs]
        pts, times, instr, limits = [], [], [], []
        dist = tsec = 0.0
        for part in parts:
            off = len(pts) - 1 if pts else 0
            t0 = times[-1] if times else 0
            if pts:
                # pierwszy punkt odcinka = ostatni poprzedniego
                pts += part["pts"][1:]
                times += [t0 + t for t in part["times"][1:]]
            else:
                pts += part["pts"]
                times += part["times"]
            instr += [dict(i, idx=i["idx"] + off) for i in part["instr"] if not (off and i["idx"] == 0)]
            limits += part["limits"]
            dist += part["dist_m"]
            tsec += part["time_s"]
        return {"pts": pts, "times": times, "instr": instr, "dist_m": dist, "time_s": tsec, "snapped": None,
                "limits": limits, "leg_m": [int(p["dist_m"]) for p in parts], "ban_hit": sum(p.get("ban_hit") or 0 for p in parts)}

    def gh_round_trip(self, points, variant, avoid, km, heading=None, skip=None, seed=None, avoid_segment=None, levels=None, blocks=None,
                      tolerance=0.2, budget_s=45.0):
        """Pętla o zadanej długości (1.7.17). Silnik (round_trip) potrafi odpowiedzieć błędem 400 „Could not find a valid point after 3 tries” (pomiar 30.11:
        pętle 200 km z Wisły i Kłodzka) albo oddać pętlę o długości daleko od zamówionej (50 km → 48–106 km, 200 → 238). Dlatego do 4 prób z innym seedem
        i kierunkiem (+90° za każdą próbą) oraz poprawką długości zamówienia; wynik w granicach `tolerance` kończy próby, w przeciwnym razie
        zwracamy najlepszy; przy samych błędach jedna próba z krótszą pętlą (75%), a gdy i ona zawiedzie, ostatni błąd."""
        t0 = time.time()
        zam = float(km)
        best, best_dev, last_err = None, None, None
        seed = int(time.time()) % 1000 if seed is None else int(seed)
        for k in range(4):
            if k and time.time() - t0 > budget_s:
                break
            h = None if heading is None else (heading + 90 * k) % 360
            try:
                r = self.gh_route(points, variant, avoid, zam, h, skip, (seed + 37 * k) % 1000, avoid_segment, levels=levels, blocks=blocks)
            except (RuntimeError, urllib.error.HTTPError, urllib.error.URLError, OSError) as e:
                last_err = e
                continue
            got = (r.get("dist_m") or 0) / 1000.0
            dev = abs(got - km) / km if got else 9.9
            if best is None or dev < best_dev:
                best, best_dev = r, dev
            if dev <= tolerance:
                return r
            if got:     # następne zamówienie skorygowane o proporcję, w granicach 0,5–1,5 oryginału
                zam = max(0.5 * km, min(1.5 * km, zam * km / got))
        if best is not None:
            return best
        if km > 40 and time.time() - t0 <= budget_s + 20:
            try:
                return self.gh_route(points, variant, avoid, round(km * 0.75, 1), heading, skip, (seed + 211) % 1000, avoid_segment, levels=levels, blocks=blocks)
            except (RuntimeError, urllib.error.HTTPError, urllib.error.URLError, OSError) as e:
                last_err = e
        raise last_err if last_err else RuntimeError("silnik nie policzył pętli")

    def plan(self, points, variants=None, avoid=None, name="", round_trip_km=None, heading=None, with_weather=False,
             legs=None, skip=None, round_trip_min=None, avoid_segment=None, alt_index=0, levels=None, blocks=None):
        """Warianty tras przez punkty [{lat, lon, name}]; zwraca listę tras
        (bez zapisu). Pierwszy punkt = start. legs = wariant każdego odcinka
        (dodaje wariant „mix”, czyli „Mój plan”). skip = [{lat, lon, r, name}]
        miejscowości do pominięcia. round_trip_min = trasa okrężna na czas.
        avoid_segment = odcinek trasy [(lat, lon)] do ominięcia (objazd korka albo
        „objazd X km” z ekranu); podawany jawnie, bo planowania z ekranu, strony
        i pilnowania korków mogą iść naraz w osobnych wątkach."""
        s = self.settings()
        skip = list(skip or [])
        if round_trip_km or round_trip_min:
            points = points[:1]
            legs = None
        seed = int(time.time()) % 1000
        avoid = avoid if avoid is not None else self.avoid_default(s)
        variants = vnorm_list(variants, [v for v, _ in VARIANTS] + [MIX[0]]) or [v for v, _ in VARIANTS]
        if legs and not round_trip_km and len(legs) == len(points) - 1 and MIX[0] not in variants:
            variants.append(MIX[0])
        errors = {}

        def one(v):
            rt_km = round_trip_km
            if v == MIX[0]:
                r = self.gh_mix(points, legs, avoid, heading, skip, avoid_segment, levels, blocks)
            elif round_trip_min:
                # na czas: długość z typowej średniej wariantu, potem poprawka o różnicę czasu
                rt_km = max(10.0, round_trip_min / 60.0 * RT_KMH.get(v, 50))
                r = None
                for _ in range(3):
                    r = self.gh_route([(p["lat"], p["lon"]) for p in points], v, avoid, rt_km, heading, skip, seed,
                                      avoid_segment, levels=levels, blocks=blocks)
                    got = r["time_s"] / 60.0 if r["time_s"] else None
                    if not got or abs(got - round_trip_min) <= max(5, 0.12 * round_trip_min):
                        break
                    rt_km = max(10.0, min(1500.0, rt_km * round_trip_min / got))
            elif alt_index:
                # 1.5.46: inna droga tym samym wariantem (alternatywa silnika)
                rs = self.gh_route([(p["lat"], p["lon"]) for p in points], v, avoid, None, heading, skip, seed,
                                   avoid_segment, alternatives=alt_index + 1, levels=levels, blocks=blocks)
                if len(rs) <= alt_index:
                    raise RuntimeError("silnik nie znalazł innej drogi")
                r = rs[alt_index]
            elif round_trip_km:
                r = self.gh_round_trip([(p["lat"], p["lon"]) for p in points], v, avoid, round_trip_km, heading, skip, seed,
                                       avoid_segment, levels, blocks)
            else:
                r = self.gh_route([(p["lat"], p["lon"]) for p in points], v, avoid, None, heading, skip, seed,
                                  avoid_segment, levels=levels, blocks=blocks)
            wps = []
            for k, p in enumerate(points[1:] if not (round_trip_km or round_trip_min) else []):
                wps.append({"lat": p["lat"], "lon": p["lon"], "name": p.get("name") or "", "kind": 2 if k == len(points) - 2 else 1})
                if v == MIX[0] and legs and k < len(legs):
                    wps[-1]["leg"] = legs[k]  # 1.5.32: wariant odcinka kończącego się na tym przystanku (dla ekranu)
            route = self.build_route(r["pts"], name or self.auto_name(points, round_trip_km, round_trip_min), "silnik",
                                     r["instr"], wps,
                                     None, v, with_weather, limits_hint=r["limits"])
            # czas z silnika zamiast szacunku: przeskaluj na nasze punkty
            if r["time_s"]:
                k = r["time_s"] / max(1, route["time_s"])
                route["times"] = [int(t * k) for t in route["times"]]
                route["time_s"] = int(r["time_s"])
            route["avoid"] = avoid
            if r.get("ban_hit"):
                route["zakaz_na_trasie"] = r["ban_hit"]     # tylu zakazów nie dało się ominąć (start, punkt po drodze albo cel stoi na tej drodze)
            if levels:
                route["avoid_lvl"] = dict(levels)   # objazd i „Inna trasa” liczą z tymi samymi siłami
            route["points"] = points
            route["round_trip_km"] = round_trip_km
            if round_trip_min:
                route["round_trip_min"] = round_trip_min
            if skip:
                route["skip"] = skip
            if v == MIX[0]:
                route["legs"] = list(legs)
                route["leg_m"] = r.get("leg_m")
            return route

        # warianty liczą się naraz (silnik ma kilka rdzeni, pogoda i sieć czekają równolegle)
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(4, len(variants)))) as ex:
            futs = [(v, ex.submit(one, v)) for v in variants]
        out = []
        for v, f in futs:
            try:
                out.append(f.result())
            except Exception as e:
                errors[v] = self.engine_error(e)
        return out, errors

    def engine_error(self, e):
        """Błąd silnika tras po ludzku (zamiast „Errno 111”)."""
        txt = str(e)
        if "Connection between locations not found" in txt or "Cannot find point" in txt:
            return ("brak drogi między punktami przy wybranych zakazach – zmniejsz siłę unikania (poniżej 5) "
                    "albo wyłącz zakaz (autostrady, płatne, szutr, grunt)")
        down = isinstance(e, (ConnectionError, TimeoutError)) or any(
            k in txt for k in ("Connection refused", "Errno 111", "timed out", "No route to host", "Errno 113"))
        if not down:
            return txt
        st = self.build_status() or {}
        if st.get("pracuje"):
            return "silnik tras jest wyłączony na czas przebudowy w kontenerze (%s) – wróci sam po jej końcu" % (
                st.get("etap") or "budowa")
        return ("silnik tras nie odpowiada – kontener wyłączony albo usługa stoi; w konsoli kontenera: "
                "systemctl start nt1100-trasy")

    @staticmethod
    def auto_name(points, round_trip_km=None, round_trip_min=None):
        if round_trip_min:
            h, m = divmod(int(round_trip_min), 60)
            return "Okrężna " + ("%d h" % h if h else "") + (" %d min" % m if m else "")
        if round_trip_km:
            return "Okrężna %d km" % int(round_trip_km)
        names = [p.get("name") for p in points if p.get("name")]
        if len(names) >= 2:
            return "%s → %s" % (names[0][:16], names[-1][:16])
        if names:
            return "→ " + names[-1][:30]
        return "Trasa"

    def route_from_gpx(self, data, name=""):
        g = parse_gpx(data)
        # punkty GPX bliżej niż 100 m od linii to punkty po drodze (w kolejności na trasie)
        near = []
        for w in g["wpts"]:
            i, d = nearest_index(g["pts"], (w["lat"], w["lon"]))
            if d is not None and d < 100:
                near.append((i, {"lat": w["lat"], "lon": w["lon"], "name": w["name"]}))
        wps = [w for _, w in sorted(near, key=lambda x: x[0])]
        route = self.build_route(g["pts"], name or g["name"], "gpx", None, wps, variant=g.get("variant"))
        if g.get("avoid") is not None:
            route["avoid"] = g["avoid"]   # BMW: its avoidances stay for rerouting on the road
        return route

    def reroute(self, rid, lat, lon, heading=None, skip_waypoint=False, avoid_km=None):
        """Nowa trasa z pozycji do pozostałych punktów bieżącej trasy
        (po zjeździe, objazd następnych km, pominięcie punktu).
        R8.2.1: wynik to NOWA linia (nowy techniczny numer, rodzic = rid); źródło zostaje nietknięte. Bieżącą staje się
        tylko wtedy, gdy źródło było bieżące i nic się nie zmieniło w trakcie liczenia (inaczej StaleRoute)."""
        snap = self.source_snapshot(rid)               # nav.lock tylko na chwilę; liczenie bez blokady
        route = snap["route"]
        pts = route["pts"]
        i, _ = nearest_index(pts, (lat, lon))
        remaining = [w for w in route.get("waypoints", []) if w["idx"] > i + 5]
        if skip_waypoint and len(remaining) > 1:
            remaining = remaining[1:]
        points = [{"lat": lat, "lon": lon, "name": "pozycja"}]
        avoid = list(route.get("avoid") or self.avoid_default(self.settings()))
        if avoid_km:
            # omiń następne km: punkt pośredni za omijanym odcinkiem, a sam odcinek
            # jako obszar zakazany (prostokąty wokół trasy)
            j = i
            while j < len(pts) - 1 and route["cum"][j] - route["cum"][i] < avoid_km * 1000:
                j += 1
            points.append({"lat": pts[j][0], "lon": pts[j][1], "name": "za objazdem"})
            avoid_segment = pts[i + 2:j - 2] if j - i > 6 else []
        else:
            avoid_segment = []
        for w in remaining:
            p = pts[w["idx"]]
            points.append({"lat": p[0], "lon": p[1], "name": w.get("name") or ""})
        variant = route.get("variant") or self.settings()["go_variant"]
        legs = None
        if variant == MIX[0]:
            # odcinki do pozostałych punktów zachowują swoje warianty
            old = route.get("legs") or []
            n = len(points) - 1
            tail = old[len(old) - len(remaining):] if remaining and len(old) >= len(remaining) else []
            if avoid_km and tail:
                tail = [tail[0]] + tail
            legs = tail if len(tail) == n else [self.settings()["go_variant"]] * n
        routes, errors = self.plan(points, [variant], avoid, route.get("name"), heading=heading, legs=legs,
                                   skip=route.get("skip"), avoid_segment=avoid_segment, levels=route.get("avoid_lvl"))
        if not routes:
            raise RuntimeError(errors.get(variant) or "silnik nie policzył objazdu")
        new = routes[0]
        new["weather"] = route.get("weather") or []
        self.commit_derived(snap, new, take_current=(snap["current"] == rid))
        return new

    ALT_MODES = ("kreto", "mniej", "szybciej", "inaczej", "korek")

    def alternatives(self, rid, lat, lon, heading=None, mode="inaczej"):
        """1.5.46 („Inna trasa” z ekranu z internetem, Adrian 8.11/9.11): ta sama reszta drogi inaczej –
        bardziej kręto, mniej kręto, szybciej (z korkami TomToma) albo inną drogą (alternatywa silnika).
        Nowa trasa jest zapisana, ale NIE bieżąca: ekran pokazuje porównanie, a „Jedź” wybiera ją (/api/nav/use)."""
        snap = self.source_snapshot(rid)
        route = snap["route"]
        if mode not in self.ALT_MODES:
            raise RuntimeError("nieznany sposób: %s" % mode)
        pts, cum = route["pts"], route["cum"]
        i, _ = nearest_index(pts, (lat, lon))
        remaining = [w for w in route.get("waypoints", []) if w["idx"] > i + 5]
        points = [{"lat": lat, "lon": lon, "name": "pozycja"}]
        for w in remaining:
            p = pts[w["idx"]]
            points.append({"lat": p[0], "lon": p[1], "name": w.get("name") or ""})
        if len(points) < 2:
            raise RuntimeError("cel już blisko")
        order = [v for v, _ in VARIANTS]
        cur = vnorm(route.get("variant")) if vnorm(route.get("variant")) in order else self.settings()["go_variant"]
        k = order.index(cur)
        alt = 0
        if mode == "kreto":
            if k == len(order) - 1:
                raise RuntimeError("trasa jest już najbardziej kręta")
            v = order[k + 1]
        elif mode == "mniej":
            if k == 0:
                raise RuntimeError("trasa jest już najszybszym wariantem")
            v = order[k - 1]
        elif mode == "szybciej":
            v = "szybko"
        elif mode == "korek":
            v = cur
        else:
            v, alt = cur, 1
        avoid = list(route.get("avoid") or self.avoid_default(self.settings()))
        t0 = time.time()
        now_m = route["dist_m"] - cum[i]
        cur_tr, jam = None, None
        if mode == "korek":
            # 1.5.50 (e2, pasek „szybsza trasa” na ekranie): ta sama trasa tym samym wariantem, ale z ominięciem
            # odcinka z korkami albo zamknięciem (od pierwszego do końca ostatniego), jak objazd korka w jeździe autem
            if not self.has_traffic():
                raise RuntimeError("brak informacji o korkach")
            try:
                cur_tr = self.incidents_along(pts, cum, i, min(now_m, 150000))
            except Exception as e:
                log("szybsza trasa: korki nieudane:", e)
                raise RuntimeError("korki: brak odpowiedzi")
            big = [x for x in cur_tr["incidents"] if x.get("delay_s", 0) >= 60 or x.get("closed")]
            if not big:
                raise RuntimeError("bez korków na trasie")
            last = max(big, key=lambda x: x["idx"])
            k0, k1 = max(i + 1, min(x["idx"] for x in big) - 1), last["idx"]
            while k1 < len(cum) - 1 and cum[k1] - cum[last["idx"]] < max(200, last.get("len_m") or 0):
                k1 += 1
            jam = pts[k0:k1 + 1] if k1 - k0 >= 1 else None
            if not jam:
                raise RuntimeError("korek zaraz przed motocyklem")
        routes, errors = self.plan(points, [v], avoid, route.get("name") or "", heading=heading, skip=route.get("skip"),
                                   alt_index=alt, levels=route.get("avoid_lvl"), avoid_segment=jam)
        if not routes:
            raise RuntimeError(errors.get(v) or "silnik nie policzył trasy")
        new = routes[0]
        calc_s = round(time.time() - t0, 1)
        # porównanie z resztą obecnej trasy (od pozycji), z korkami i zamknięciami, gdy jest klucz TomToma
        times = route.get("times") or []
        now_s = (route.get("time_s", 0) - times[i]) if len(times) == len(pts) else route.get("time_s", 0) * now_m / max(1, route["dist_m"])
        new_tr = None
        if self.has_traffic():
            try:
                cur_tr = cur_tr or self.incidents_along(pts, cum, i, min(now_m, 150000))
                new_tr = self.incidents_along(new["pts"], new["cum"], 0, 150000)
            except Exception as e:
                log("inna trasa: korki nieudane:", e)
        new["alt_of"] = rid
        nid = self.commit_derived(snap, new, take_current=False)

        def side(km, s_, tr, curvy):
            return {"km": round(km / 1000.0, 1), "min": int(round(s_ / 60.0)),
                    "delay_min": int(round((tr or {}).get("delay_s", 0) / 60.0)), "closed": (tr or {}).get("closed", 0),
                    "curvy_deg_km": (curvy or {}).get("deg_km")}
        cur_curvy = curviness(pts[i:], [c - cum[i] for c in cum[i:]], self.settings()["curvy_levels"]) if now_m > 500 else None
        return {"id": nid, "version": new["version"], "mode": mode, "variant": v, "calc_s": calc_s,
                "traffic": cur_tr is not None,
                "now": side(now_m, now_s, cur_tr, cur_curvy),
                "new": side(new["dist_m"], new.get("time_s", 0), new_tr, new.get("curvy"))}

    @staticmethod
    def shape_text(pts, n=40):
        """Kształt trasy dla ekranu: najwyżej n punktów równo co do odległości, „lat,lon;lat,lon…” (5 miejsc)."""
        if not pts:
            return ""
        cum = cum_dist(pts)
        total = cum[-1] if cum else 0
        if len(pts) <= n or total <= 0:
            pick = list(range(len(pts)))
        else:
            pick, j = [0], 0
            for k in range(1, n - 1):
                want = total * k / (n - 1)
                while j + 1 < len(cum) and cum[j] < want:
                    j += 1
                if j != pick[-1]:
                    pick.append(j)
            if pick[-1] != len(pts) - 1:
                pick.append(len(pts) - 1)
        return ";".join("%.5f,%.5f" % (pts[i][0], pts[i][1]) for i in pick)

    @staticmethod
    def shared_part(a_pts, b_pts):
        """Jaka część trasy b biegnie tą samą drogą co a (punkty b w kratce ~11 m zajętej przez a)."""
        cells = set((round(p[0], 4), round(p[1], 4)) for p in a_pts)
        if not b_pts:
            return 1.0
        return sum(1 for p in b_pts if (round(p[0], 4), round(p[1], 4)) in cells) / float(len(b_pts))

    def alternatives_all(self, rid, lat, lon, heading=None, budget_s=45.0, car=False):
        """1.5.50 (przegląd ergonomii e2, Adrian 10.11: „inne trasy kilka naraz”): wszystkie sensowne inne drogi
        do tego samego celu za jednym pytaniem – szybciej (z korkami), inną drogą, bardziej i mniej kręto (auto:
        tylko dwie pierwsze). Trasy prawie takie same jak obecna albo jak już znaleziona (≥ 85 % wspólnej drogi) są
        pomijane. Każda zapisana jak w alternatives(), żadna nie jest bieżąca. Kształty do narysowania na ekranie."""
        route = self.route(rid)
        if not route:
            raise RuntimeError("brak trasy")
        pts, cum = route["pts"], route["cum"]
        i, _ = nearest_index(pts, (lat, lon))
        modes = ("szybciej", "inaczej") if car else ("szybciej", "inaczej", "kreto", "mniej")
        t0 = time.time()
        items, seen, why, now, traffic = [], [pts[i:]], {}, None, False
        for mode in modes:
            if time.time() - t0 > budget_s:
                why[mode] = "brak czasu"
                continue
            try:
                a = self.alternatives(rid, lat, lon, heading, mode)
            except RuntimeError as e:
                why[mode] = str(e)[:60]
                continue
            new = self.route(a["id"])
            if not new or not new.get("pts"):
                why[mode] = "brak kształtu"
                continue
            share = max(self.shared_part(s, new["pts"]) for s in seen)
            if share >= 0.85:
                why[mode] = "ta sama droga (%d %%)" % int(share * 100)
                continue
            seen.append(new["pts"])
            now = now or a["now"]
            traffic = traffic or a["traffic"]
            items.append({"id": a["id"], "version": a["version"], "mode": mode, "variant": a["variant"],
                          "shape": self.shape_text(new["pts"]), **a["new"]})
            if len(items) >= 3:
                break
        if not items:
            raise RuntimeError("nie ma innej rozsądnej drogi" + (": " + "; ".join("%s – %s" % kv for kv in why.items()) if why else ""))
        return {"traffic": traffic, "calc_s": round(time.time() - t0, 1), "now": now, "now_shape": self.shape_text(pts[i:]),
                "items": items, "skipped": why}

    # ---- decyzje w trasie: co jest przed motocyklem i zjazd do miejsca
    def nearby(self, lat, lon, kinds, limit=30):
        """Miejsca przed motocyklem na bieżącej trasie (gdy jedzie po niej),
        inaczej najbliższe wokół. dist_km = po trasie albo w linii prostej."""
        cur = self.index().get("current")
        route = self.route(cur) if cur else None
        if route and route.get("pts"):
            pts = route["pts"]
            i, d = nearest_index(pts, (lat, lon))
            if d is not None and d < 500:
                cum = route.get("cum") or cum_dist(pts)
                here = cum[i] / 1000.0
                out = []
                for p in self.along_route(route, kinds, 3000.0, 400):
                    if p["km"] < here - 0.2:
                        continue
                    p = dict(p)
                    p["dist_km"] = round(max(0.0, p["km"] - here), 1)
                    out.append(p)
                return {"mode": "trasa", "route": cur, "points": out[:limit]}
        out = []
        for d, p in self.map.points_near(lat, lon, 15000.0, kinds)[:limit]:
            out.append({"lat": round(p.lat, 6), "lon": round(p.lon, 6), "kind": p.kind, "name": p.name,
                        "dist_km": round(d / 1000.0, 1), "off_m": None})
        return {"mode": "wokol", "route": None, "points": out}

    def via_place(self, lat, lon, place, heading=None):
        """Zjazd do miejsca (stacja, jedzenie): gdy motocykl jest na bieżącej
        trasie, dojazd do miejsca i powrót na trasę ~300 m dalej, reszta planu
        bez zmian; inaczej nowa trasa z pozycji do miejsca. Zapisuje jako bieżącą.
        R8.2.1: zawsze NOWY techniczny numer (źródło nietknięte); history ref dopisuje helper (raz)."""
        with self.lock:
            cur = self.index().get("current")
            try:
                snap = self.source_snapshot(cur) if cur else self.source_snapshot(None)
            except RuntimeError:                        # current wskazuje na brakujące pliki: nie ma źródła
                snap = self.source_snapshot(None)
        route = snap["route"]
        target = (float(place["lat"]), float(place["lon"]))
        name = (place.get("name") or "postój")[:30]
        if route and route.get("pts"):
            pts = [tuple(p) for p in route["pts"]]
            cum = route.get("cum") or cum_dist(pts)
            i, d = nearest_index(pts, (lat, lon))
            if d is not None and d < 500:
                jp, _ = nearest_index(pts, target, i)
                j = jp
                while j < len(pts) - 1 and cum[j] - cum[jp] < 300:
                    j += 1
                legs = [(lat, lon), target] + ([pts[j]] if j < len(pts) - 1 else [])
                r = self.gh_route(legs, "szybko", list(route.get("avoid") or self.avoid_default(self.settings())), heading=heading,
                                  levels=route.get("avoid_lvl"))
                head = list(r["pts"])
                tail = pts[j + 1:]
                instr = [dict(t) for t in r["instr"]]
                shift = len(head) - (j + 1)
                for t in route.get("turns") or []:
                    if t["idx"] > j:
                        t = dict(t)
                        t["idx"] = t["idx"] + shift
                        instr.append(t)
                wps = [{"lat": target[0], "lon": target[1], "name": name, "kind": 1}]
                for w in route.get("waypoints") or []:
                    if w["idx"] > j:
                        p = pts[w["idx"]]
                        wps.append({"lat": p[0], "lon": p[1], "name": w.get("name") or "", "kind": w.get("kind", 1)})
                new = self.build_route(head + tail, route.get("name") or "Trasa", route.get("source") or "silnik", instr,
                                       wps, None, route.get("variant"), True)
                new["avoid"] = route.get("avoid")
                new["points"] = route.get("points")
                self.commit_derived(snap, new, take_current=True)
                return new
        s = self.settings()
        routes, errors = self.plan([{"lat": lat, "lon": lon, "name": "pozycja"},
                                    {"lat": target[0], "lon": target[1], "name": name}],
                                   [s["go_variant"]], self.avoid_default(s), "→ " + name, heading=heading, with_weather=True)
        if not routes:
            raise RuntimeError(errors.get(s["go_variant"]) or "silnik tras nie odpowiedział")
        rid = self.commit_derived(snap, routes[0], take_current=True, lineage=False)
        return self.route(rid)

    # ---- szukanie i cel z linku
    def search(self, q, lat=None, lon=None, limit=8):
        # Photon nie obsługuje "pl" (odrzuca zapytanie); domyślnie zwraca nazwy lokalne, czyli polskie.
        params = {"q": q, "limit": limit}
        if lat is not None and lon is not None:
            params.update({"lat": "%.4f" % lat, "lon": "%.4f" % lon})
        j = http_json("https://photon.komoot.io/api/?" + urllib.parse.urlencode(params), timeout=15)
        out = []
        for f in j.get("features", []):
            p = f.get("properties") or {}
            c = (f.get("geometry") or {}).get("coordinates") or [None, None]
            name = p.get("name") or p.get("street") or ""
            parts = [x for x in (p.get("street"), p.get("housenumber"), p.get("city") or p.get("town") or p.get("village"),
                                 p.get("county"), p.get("country")) if x]
            label = ", ".join(dict.fromkeys([name] + parts)) if name else ", ".join(parts)
            item = {"name": name or label, "label": label, "lat": c[1], "lon": c[0], "type": p.get("osm_value")}
            ext = p.get("extent")  # [zachód, północ, wschód, południe] dla miejscowości i obszarów
            if isinstance(ext, list) and len(ext) == 4:
                item["extent"] = ext
            out.append(item)
        return out

    def reverse(self, lat, lon):
        try:
            j = http_json("https://photon.komoot.io/reverse?lat=%.5f&lon=%.5f" % (lat, lon), timeout=10)
            f = (j.get("features") or [{}])[0]
            p = f.get("properties") or {}
            return p.get("name") or p.get("street") or p.get("city") or p.get("village") or ""
        except Exception:
            return ""

    @staticmethod
    def parse_place_link(text):
        """Współrzędne (i nazwa) z linku Map Google/Apple, geo: albo 'lat, lon'."""
        text = (text or "").strip()
        m = re.search(r"(?<![\d.])(-?\d{1,2}\.\d+),\s*(-?\d{1,3}\.\d+)(?![\d])", text)
        name = ""
        if "google" in text or "goo.gl" in text:
            mm = re.search(r"/place/([^/@]+)", text)
            if mm:
                name = urllib.parse.unquote_plus(mm.group(1))
            mq = re.search(r"[?&]q=([^&]+)", text)
            if mq and not re.match(r"-?\d", urllib.parse.unquote(mq.group(1))):
                name = urllib.parse.unquote_plus(mq.group(1))
            mm = re.search(r"@(-?\d+\.\d+),(-?\d+\.\d+)", text)
            if mm:
                m = mm
        if "apple.com" in text:
            mq = re.search(r"[?&](?:q|name|address)=([^&]+)", text)
            if mq:
                name = urllib.parse.unquote_plus(mq.group(1))
            mm = re.search(r"[?&](?:ll|sll|daddr|coordinate)=(-?\d+\.\d+)(?:,|%2C)(-?\d+\.\d+)", text)
            if mm:
                m = mm
        if not m:
            return None
        return {"lat": float(m.group(1)), "lon": float(m.group(2)), "name": name[:40]}

    def resolve_place(self, text):
        """Jak parse_place_link, ale rozwija skrócone linki (maps.app.goo.gl)
        i szuka nazwy, gdy link nie ma współrzędnych."""
        p = self.parse_place_link(text)
        if p:
            if not p["name"]:
                p["name"] = self.reverse(p["lat"], p["lon"])
            return p
        m = re.search(r"https?://\S+", text or "")
        if m:
            url = m.group(0)
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}, method="GET")
                with urllib.request.urlopen(req, timeout=15) as r:
                    final = r.geturl()
                    body = r.read(200000).decode("utf-8", "replace")
                p = self.parse_place_link(final) or self.parse_place_link(body)
                if p:
                    if not p["name"]:
                        mt = re.search(r"<title>([^<]{1,80})</title>", body)
                        p["name"] = (mt.group(1).replace(" - Google Maps", "") if mt else "")[:40]
                    return p
                mq = re.search(r"[?&]q=([^&]+)", final)
                if mq:
                    text = urllib.parse.unquote_plus(mq.group(1))
            except Exception as e:
                log("link celu nie otwarty:", e)
        q = re.sub(r"https?://\S+", "", text or "").strip()
        if q:
            res = self.search(q, limit=1)
            if res:
                return {"lat": res[0]["lat"], "lon": res[0]["lon"], "name": res[0]["name"][:40]}
        return None

    # ---- ekran: pozycja, dziennik, korki
    def screen_seen(self, lat, lon, speed, heading, extra=None):
        st = {"lat": lat, "lon": lon, "speed": speed, "heading": heading, "t": int(time.time())}
        if extra:
            st.update(extra)
        self.save_state(screen=st)

    def screen_position(self):
        return self.state.get("screen")

    def screen_log(self, entries):
        """Dziennik ekranu: [{t, what, idx, value}] -> plik dzienny."""
        if not entries:
            return
        day = time.strftime("%Y-%m-%d", time.gmtime(entries[0].get("t") or time.time()))
        with open(os.path.join(self.screen_dir, day + ".jsonl"), "a", encoding="utf-8") as f:
            for e in entries[:2000]:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")

    def screen_log_append(self, name, data):
        """1.5.46: kopia dzienników z karty ekranu (dopisywana po kawałku, najwyżej 20 MB na plik, potem .1)."""
        d = os.path.join(self.dir, "dziennik-ekranu")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name)
        if os.path.exists(p) and os.path.getsize(p) > 20 * 1024 * 1024:
            os.replace(p, p + ".1")
        with open(p, "ab") as f:
            f.write(data[:1024 * 1024])
        return min(len(data), 1024 * 1024)

    def screen_backup(self, j):
        """1.5.46 (a12): dom zapisany na ekranie i oceny jazd – kopia w dodatku (karta może paść).
        Ustawień dodatku nie zmienia (plik kopia-ekranu.json obok tras)."""
        p = os.path.join(self.dir, "kopia-ekranu.json")
        cur = self._read(p, {})
        out = {"t": int(time.time())}
        home = j.get("home")
        if isinstance(home, dict) and isinstance(home.get("lat"), (int, float)) and isinstance(home.get("lon"), (int, float)):
            out["home"] = {"lat": float(home["lat"]), "lon": float(home["lon"]), "name": str(home.get("name") or "Dom")[:30]}
        rat = cur.get("ratings") or []
        seen = {(r.get("t"), r.get("name")) for r in rat}
        for r in (j.get("ratings") or [])[:200]:
            if isinstance(r, dict) and isinstance(r.get("t"), (int, float)) and (r.get("t"), r.get("name")) not in seen:
                rat.append({"t": int(r["t"]), "score": int(r.get("score") or 0), "name": str(r.get("name") or "")[:40],
                            "km": r.get("km")})
        out["ratings"] = rat[-1000:]
        if "home" not in out and cur.get("home"):
            out["home"] = cur["home"]
        self._write(p, out)
        return {"ok": True, "ratings": len(out["ratings"]), "home": bool(out.get("home"))}

    def screen_events(self, t0, t1):
        out = []
        for day in {time.strftime("%Y-%m-%d", time.gmtime(t)) for t in (t0, t1, (t0 + t1) / 2)}:
            p = os.path.join(self.screen_dir, day + ".jsonl")
            if not os.path.exists(p):
                continue
            with open(p, encoding="utf-8") as f:
                for line in f:
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    if t0 <= (e.get("t") or 0) <= t1:
                        out.append(e)
        return out

    # ---- licznik zapytań do Google (1.5.34): miesięczny, tylko zapytania, które naprawdę poszły (nie z pamięci)
    GOOGLE_WARN = 500

    def google_usage(self):
        m = time.strftime("%Y-%m")
        u = self._read(os.path.join(self.dir, "google_uzycie.json"), {})
        if not isinstance(u, dict) or u.get("month") != m:
            u = {"month": m, "n": 0}
        return {"month": u["month"], "n": int(u.get("n") or 0), "warn": self.GOOGLE_WARN}

    def _google_count(self):
        u = self.google_usage()
        u["n"] += 1
        self._write(os.path.join(self.dir, "google_uzycie.json"), {"month": u["month"], "n": u["n"]})

    # ---- ceny paliw (1.5.23): Google Places, stacja po stacji, pamięć 1 h
    def fuel_prices(self, places):
        """[{lat, lon, name}] -> lista tej samej długości: {"text": "6,19 zł · 2 h temu",
        "pb95": 6.19, "age_min": 120, "station": "Orlen"} albo None (brak ceny / stacji).
        Bez klucza Google: ValueError."""
        s = self.settings()
        if not s["google_key"]:
            raise ValueError("brak klucza Google (Ustawienia nawigacji)")
        out = []
        for p in places[:6]:
            lat, lon = p.get("lat"), p.get("lon")
            if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
                out.append(None)
                continue
            key = (round(lat, 4), round(lon, 4))
            c = self.fuel_cache.get(key)
            if c and time.time() - c[0] < 3600:
                out.append(c[1])
                continue
            try:
                self._google_count()
                r = fuel_price_google(s["google_key"], lat, lon)
            except Exception as e:
                log("ceny paliw:", e)
                r = None
            self.fuel_cache[key] = (time.time(), r)
            if len(self.fuel_cache) > 400:
                oldest = sorted(self.fuel_cache.items(), key=lambda kv: kv[1][0])[:200]
                for k, _ in oldest:
                    self.fuel_cache.pop(k, None)
            out.append(r)
        return out

    def traffic(self, rid, lat, lon):
        """Korki na najbliższych 50 km trasy (TomTom Incident Details, 1 zapytanie).
        Zwraca {delay_s, incidents:[{idx, km, delay_s, text}]} albo None bez klucza."""
        if not self.has_traffic():
            return None
        route = self.route(rid)
        if not route:
            return None
        pts, cum = route["pts"], route["cum"]
        i, _ = nearest_index(pts, (lat, lon))
        key = (rid, round(lat, 2), round(lon, 2))
        c = self.traffic_cache.get(key)
        if c and time.time() - c[0] < 150:
            return c[1]
        out = self.incidents_along(pts, cum, i, 50000)
        now = time.time()
        for k in [k for k, v in self.traffic_cache.items() if now - v[0] > 600]:
            self.traffic_cache.pop(k, None)
        self.traffic_cache[key] = (now, out)
        return out

    def incidents_along(self, pts, cum, i=0, ahead_m=50000):
        """Korki i (1.5.46, a10) zamknięcia dróg z TomToma na odcinku trasy od punktu i (do ahead_m metrów,
        w kawałkach po ok. 60 km, bo TomTom przyjmuje ograniczony obszar). Zamknięcie (iconCategory 8)
        zostaje zawsze, nawet bez opóźnienia, z closed=True."""
        s = self.settings()
        incidents, total = [], 0
        a = i
        end = i
        while end < len(pts) - 1 and cum[end] - cum[i] < ahead_m:
            end += 1
        status = {"missing": {}}   # dostawca -> powód braku odpowiedzi (kod, bez sekretów)
        prev = getattr(_TL, "status", None)
        _TL.status = status
        try:
            while a < end:
                b = a
                while b < end and cum[b] - cum[a] < 60000:
                    b += 1
                got, t = self._incidents_chunk(s, pts, cum, i, a, b)
                incidents += got
                total += t
                a = b
        finally:
            _TL.status = prev
        incidents.sort(key=lambda x: x["idx"])
        closed = [x for x in incidents if x.get("closed")]
        # partial: któryś skonfigurowany dostawca nie odpowiedział (budżet, błąd, timeout) – to NIE jest „brak korków”
        return {"delay_s": total, "incidents": (closed + [x for x in incidents if not x.get("closed")])[:10],
                "closed": len(closed), "t": int(time.time()),
                "partial": bool(status["missing"]), "missing": dict(status["missing"])}

    def has_traffic(self):
        s = self.settings()
        return bool(s["tomtom_key"] or s["here_key"])

    def traffic_managed(self):
        """Tryb zarządzany (jest plik konfiguracji budżetu) – wtedy klucze dostawców zostają tylko w dodatku."""
        b, bad = load_budget(getattr(self, "data", None))
        return b is not None or bad is not None

    def _provider_json(self, provider, kind, url, timeout):
        """JEDYNE miejsce wywołania dostawcy ruchu/ETA: rezerwacja budżetu bezpośrednio przed faktycznym requestem
        (każda próba, nie cache hit; błąd i timeout nie zwracają rezerwacji). Tryb zarządzany: brak polityki, bazy,
        niespójność, odmowa, cofnięcie zegara = TrafficBlocked, zero połączeń."""
        b, bad = load_budget(getattr(self, "data", None))
        if bad:
            raise TrafficBlocked(provider, bad)
        if b is not None:
            r = b.reserve(provider, kind)
            if not r.allowed:
                raise TrafficBlocked(provider, r.reason)
        return http_json(url, timeout=timeout)

    def count_traffic(self, source):
        """Licznik zapytań o korki w bieżącym miesiącu (TomTom / HERE) – Stacja pokazuje go w Stanie usług.
        Tryb zarządzany: jedynym licznikiem jest baza budżetu (nie prowadzimy drugiego)."""
        if self.traffic_managed():
            return
        month = time.strftime("%Y-%m", time.gmtime())
        with self.lock:
            u = dict(self.state.get("traffic_usage") or {})
            if u.get("month") != month:
                u = {"month": month}
            u[source] = int(u.get(source) or 0) + 1
        self.save_state(traffic_usage=u)

    def traffic_usage(self):
        b, bad = load_budget(getattr(self, "data", None))
        if b is not None or bad is not None:
            out = {"month": time.strftime("%Y-%m", time.gmtime()), "tomtom": 0, "here": 0, "zarzadzany": True}
            try:
                import sqlite3
                c = sqlite3.connect(b.path.as_uri() + "?mode=ro", uri=True, timeout=5)
                try:
                    for prov, lim in b.limits.items():
                        r = c.execute("SELECT n FROM usage WHERE provider=? AND account=? AND period=? AND kind='total'",
                                      (prov, lim.account, out["month"])).fetchone()
                        out[prov] = int(r[0]) if r else 0
                finally:
                    c.close()
            except Exception:   # noqa: BLE001 – brak bazy: zużycie nieznane (nie udajemy zera)
                out["niedostepny"] = True
            return out
        u = dict(self.state.get("traffic_usage") or {})
        if u.get("month") != time.strftime("%Y-%m", time.gmtime()):
            return {"month": time.strftime("%Y-%m", time.gmtime()), "tomtom": 0, "here": 0}
        return {"month": u["month"], "tomtom": int(u.get("tomtom") or 0), "here": int(u.get("here") or 0)}

    def _incidents_chunk(self, s, pts, cum, i, a, j):
        """Oba źródła naraz (równolegle); wynik łączony, jedno zdarzenie na miejsce. Gdy jedno nie odpowie, zostaje drugie."""
        jobs = []
        if s["tomtom_key"]:
            jobs.append(("tomtom", self._tomtom_chunk))
        if s["here_key"]:
            jobs.append(("here", self._here_chunk))
        if not jobs:
            return [], 0
        results, errors, missing = [], [], {}

        def run(name, fn):
            try:
                self.count_traffic(name)
            except OSError as e:   # licznik nie może zablokować korków
                log("korki: licznik:", safe_err(e))
            try:
                results.append((name, fn(s, pts, cum, i, a, j)))
            except TrafficBlocked as e:   # budżet: ten dostawca nie ma zgody, drugi może działać
                missing[name] = e.reason
                errors.append("%s: %s" % (name, safe_err(e)))
            except Exception as e:   # noqa: BLE001 – drugie źródło zostaje
                missing[name] = "error"
                errors.append("%s: %s" % (name, safe_err(e)))
        threads = [threading.Thread(target=run, args=job, daemon=True) for job in jobs]
        for t in threads:
            t.start()
        for t in threads:
            t.join(20)
        got = {n for n, _ in results}
        for name, _ in jobs:
            if name not in got and name not in missing:
                missing[name] = "timeout"
        st = getattr(_TL, "status", None)
        if st is not None:
            st["missing"].update(missing)
        if not results:
            if missing and all(r not in ("error", "timeout") for r in missing.values()):
                raise TrafficBlocked(",".join(sorted(missing)), "/".join(sorted(set(missing.values()))))
            raise RuntimeError("; ".join(errors) or "korki: brak odpowiedzi")
        for e in errors:
            log("korki:", e)
        return merge_incidents([r for _, r in results])

    def _here_chunk(self, s, pts, cum, i, a, j):
        """HERE Traffic v7 (zdarzenia z kształtem). HERE nie podaje opóźnienia w sekundach – zostaje 0, waga z criticality."""
        seg = pts[a:j + 1]
        lats = [p[0] for p in seg]
        lons = [p[1] for p in seg]
        box = "%.4f,%.4f,%.4f,%.4f" % (min(lons) - 0.01, min(lats) - 0.01, max(lons) + 0.01, max(lats) + 0.01)
        q = urllib.parse.urlencode({"in": "bbox:" + box, "locationReferencing": "shape", "lang": "pl-PL", "apiKey": s["here_key"]})
        res = self._provider_json("here", "incidents", "https://data.traffic.hereapi.com/v7/incidents?" + q, 15)
        return parse_here(res, pts, cum, i, a, j), 0

    def _tomtom_chunk(self, s, pts, cum, i, a, j):
        seg = pts[a:j + 1]
        lats = [p[0] for p in seg]
        lons = [p[1] for p in seg]
        bbox = "%.4f,%.4f,%.4f,%.4f" % (min(lons) - 0.01, min(lats) - 0.01, max(lons) + 0.01, max(lats) + 0.01)
        q = urllib.parse.urlencode({"key": s["tomtom_key"], "bbox": bbox, "language": "pl-PL",
                                    "fields": "{incidents{geometry{type,coordinates},properties{iconCategory,magnitudeOfDelay,delay,length,events{description}}}}",
                                    "timeValidityFilter": "present"})
        res = self._provider_json("tomtom", "incidents", "https://api.tomtom.com/traffic/services/5/incidentDetails?" + q, 15)
        incidents = []
        total = 0
        for inc in res.get("incidents", []):
            g = inc.get("geometry") or {}
            coords = g.get("coordinates") or []
            if g.get("type") == "Point":
                coords = [coords]
            if not coords:
                continue
            p0 = (coords[0][1], coords[0][0])
            k, d = nearest_index(pts, p0, a, j - a + 1)
            pr = inc.get("properties") or {}
            closed = pr.get("iconCategory") == 8
            if d > 60 and closed and len(coords) > 1:   # zamknięty odcinek może zaczynać się obok trasy
                for c2 in coords[1:]:
                    k2, d2 = nearest_index(pts, (c2[1], c2[0]), a, j - a + 1)
                    if d2 < d:
                        k, d = k2, d2
            if d > 60:
                continue
            delay = int(pr.get("delay") or 0)
            if not closed and pr.get("magnitudeOfDelay", 0) < 2 and delay < 60:
                continue
            ev = pr.get("events") or [{}]
            incidents.append({"idx": k, "km": round((cum[k] - cum[i]) / 1000, 1), "delay_s": delay,
                              "len_m": int(pr.get("length") or 0), "text": (ev[0].get("description") or "")[:40],
                              "cat": pr.get("iconCategory"), "closed": closed})
            total += delay
        return incidents, total

    # ---- zgodność jazdy z planem
    def compliance(self, track_pts, t_start, t_end):
        """Procent punktów jazdy w 50 m od trasy, która była bieżąca w czasie
        jazdy, i odstępstwa (km od, km do)."""
        rid = self.route_at(t_start)
        if rid is None:
            return None
        route = self.route(rid)
        if not route:
            return None
        pts = route["pts"]
        n_on = 0
        devs = []
        cur = None
        j = 0
        for k, p in enumerate(track_pts):
            jj, d = nearest_index(pts, (p[0], p[1]), max(0, j - 50), 400)
            if d > 300:
                jj, d = nearest_index(pts, (p[0], p[1]))
            j = jj
            on = d <= 50
            n_on += on
            if not on and cur is None:
                cur = k
            if on and cur is not None:
                devs.append((cur, k))
                cur = None
        if cur is not None:
            devs.append((cur, len(track_pts) - 1))
        pct = int(round(100.0 * n_on / max(1, len(track_pts))))
        return {"route": rid, "name": route.get("name"), "pct": pct,
                "deviations": [{"from": a, "to": b} for a, b in devs if b - a >= 20][:20],
                "events": self.screen_events(t_start, t_end)}

    def route_at(self, t):
        """Trasa bieżąca w chwili t (dziennik zmian w stanie). Bez wpisu sprzed t
        nie ma planu: jazda sprzed zaplanowania trasy nie jest z nią porównywana
        (wcześniej dostawała bieżącą trasę i „zgodność 0%”)."""
        hist = self.state.get("current_history") or []
        best = None
        for h in hist:
            if h["t"] <= t and (best is None or h["t"] >= best["t"]):
                best = h
        return best["rid"] if best else None

    def note_current(self, rid):
        hist = (self.state.get("current_history") or [])[-200:]
        hist.append({"t": int(time.time()), "rid": rid})
        self.save_state(current_history=hist)

    # ---- mapa z kontenera
    def map_status(self):
        m = self.map.manifest()
        g = (m or {}).get("graph") or {}
        return {"available": bool(m), "built": m.get("built") if m else None, "files": len(m.get("files", [])) if m else 0,
                "mb": round(m.get("bytes", 0) / 1e6, 1) if m else 0, "source_url": self.settings()["map_url"],
                # graf tras do nawigacji offline na ekranie 5" (mapa wersja 3)
                "graph_files": len(g.get("cells", [])), "graph_mb": round(g.get("bytes", 0) / 1e6, 1),
                "addr_mb": round(((m or {}).get("addr") or {}).get("bytes", 0) / 1e6, 1),
                "sync": self.state.get("map_sync")}

    def map_sync(self, force=False):
        """Pobiera nowszą mapę z kontenera (manifest + kwadraty) do mapa/."""
        s = self.settings()
        if not s["map_url"]:
            return {"ok": False, "error": "brak adresu mapy w ustawieniach"}
        try:
            remote = http_json(s["map_url"] + "/mapa/manifest.json", timeout=20)
        except Exception as e:
            self.save_state(map_sync={"t": int(time.time()), "error": str(e)})
            return {"ok": False, "error": "kontener nie odpowiada: %s" % e}
        local = self.map.manifest()
        if local and not force and local.get("built") == remote.get("built") and local.get("bytes") == remote.get("bytes"):
            self.save_state(map_sync={"t": int(time.time()), "built": remote.get("built"), "changed": False})
            return {"ok": True, "changed": False, "built": remote.get("built")}
        tmp = self.map_dir + ".nowa"
        if os.path.exists(tmp):
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp, exist_ok=True)
        have = {}  # nazwa -> (bajty, crc) kwadratów, które już mamy
        for f in (local or {}).get("files", []):
            if len(f) >= 3:
                have[f[0]] = (f[1], f[2])
        for part in MAP_EXTRA:
            for f in ((local or {}).get(part) or {}).get("cells", []):
                if len(f) >= 3:
                    have[f[0]] = (f[1], f[2])
        n = kept = 0
        files = []
        extra = {part: (remote.get(part), []) for part in MAP_EXTRA if isinstance(remote.get(part), dict)}
        wanted = list(remote.get("files", []))
        for part, (r, _) in extra.items():
            wanted += [list(f) + [part] for f in r.get("cells", [])]
        for f in wanted:
            part = f[3] if len(f) >= 4 else None
            f = f[:3]
            name, size = f[0], f[1]
            crc = f[2] if len(f) >= 3 else None
            if not MAP_FILE.fullmatch(name):
                continue
            dst = os.path.join(tmp, name)
            if crc is not None and have.get(name) == (size, crc) and os.path.exists(os.path.join(self.map_dir, name)):
                os.link(os.path.join(self.map_dir, name), dst)  # bez zmian: nie pobieramy drugi raz
                kept += 1
            else:
                req = urllib.request.Request(s["map_url"] + "/mapa/" + name, headers={"User-Agent": "NT1100-Jazdy"})
                with urllib.request.urlopen(req, timeout=60) as r, open(dst, "wb") as out:
                    while True:
                        chunk = r.read(1 << 16)
                        if not chunk:
                            break
                        out.write(chunk)
                n += 1
            if crc is None:
                crc = file_crc(dst)
            (extra[part][1] if part else files).append([name, size, crc])
        remote = dict(remote, files=files)
        for part, (r, got) in extra.items():
            remote[part] = dict(r, cells=got)
        self._write(os.path.join(tmp, "manifest.json"), remote)
        with self.map.lock:
            old = self.map_dir + ".stara"
            if os.path.exists(old):
                import shutil
                shutil.rmtree(old, ignore_errors=True)
            if os.path.exists(self.map_dir):
                os.rename(self.map_dir, old)
            os.rename(tmp, self.map_dir)
            self.map.cells.clear()
            self.map.order.clear()
            import shutil
            shutil.rmtree(old, ignore_errors=True)
        self.save_state(map_sync={"t": int(time.time()), "built": remote.get("built"), "changed": True, "files": n,
                                  "kept": kept})
        log("mapa pobrana: %d kwadratów nowych, %d bez zmian, %s" % (n, kept, remote.get("built")))
        threading.Thread(target=self.map_zip, daemon=True).start()
        return {"ok": True, "changed": True, "built": remote.get("built"), "files": n, "kept": kept}

    def map_manifest(self):
        """Manifest z sumami crc32 (dopisywanymi do starszych map)."""
        with self.map.lock:
            m = self.map.manifest()
            if not m:
                return None
            if any(not isinstance(f, list) or len(f) < 3 for f in m.get("files", [])):
                files = []
                for f in m["files"]:
                    if isinstance(f, dict):
                        f = [f.get("name"), f.get("size"), f.get("crc")]
                    f = list(f) + [None] * (3 - len(f))
                    p = os.path.join(self.map_dir, str(f[0]))
                    if not os.path.exists(p):
                        continue
                    files.append([f[0], os.path.getsize(p), f[2] if f[2] is not None else file_crc(p)])
                m = dict(m, files=files)
                self._write(os.path.join(self.map_dir, "manifest.json"), m)
            return m

    def screen_manifest(self):
        """Manifest dla ekranu: kwadraty w kolejności pobierania (dom, bieżąca trasa, reszta od domu)."""
        m = self.map_manifest()
        if not m:
            return None
        home = self.settings().get("home")
        route = None
        cur = self.index().get("current")
        if cur:
            r = self.route(cur)
            route = r.get("pts") if r else None
        first = {}
        if home:
            hk = ntt.cell_of(home["lat"], home["lon"])
            for dl in range(-2, 3):          # ok. 20 × 30 km wokół domu
                for do in range(-2, 3):
                    first.setdefault(ntt.cell_name((hk[0] + dl, hk[1] + do)), 0)
        if route:
            step = max(1, len(route) // 2000)
            for p in route[::step] + route[-1:]:
                first.setdefault(ntt.cell_name(ntt.cell_of(p[0], p[1])), 1)
        cen = (home["lat"], home["lon"]) if home else None

        def key(f):
            if f[0] in ("a_index.nta", "a_poi.nta") or f[0][0] == "l":
                return (-1, f[0])                    # spisy miejscowości i miejsc, warstwy z oddali najpierw
            c = "c_" + f[0][2:-4] + ".ntt"             # g_/a_ w kolejności swojego kwadratu mapy
            if c in first:
                return (first[c], 0)
            if not cen:
                return (2, 0)
            a = f[0][2:-4].split("_")
            la, lo = (int(a[0]) + 0.5) / 10, (int(a[1]) + 0.5) / 10
            return (2, (la - cen[0]) ** 2 + ((lo - cen[1]) * math.cos(math.radians(cen[0]))) ** 2)
        out = dict(m, files=sorted(m.get("files", []), key=key), gz=True)
        for part in MAP_EXTRA:
            if isinstance(m.get(part), dict):
                out[part] = dict(m[part], cells=sorted(m[part].get("cells", []), key=key))
        return out

    def screen_map_diff(self, text):
        """1.5.45 (ustalenie 8.11): ekran wysyła, co ma na karcie, dodatek decyduje, co dociągnąć i co usunąć.

        Wejście (tekst): `built <data mapy na karcie>`, opcjonalnie `pos <lat> <lon>`, potem wiersze
        `<plik> <bajty> <crc>` (jak /m6/stan.txt ekranu; crc 0 = nieznane, wtedy porównanie po rozmiarze).
        Mapy nigdy nie cofamy: gdy karta ma nowszą mapę niż dodatek, odpowiedź jest pusta (stan „nowsza”).
        """
        have, built, pos = {}, "", None
        for line in text.splitlines():
            a = line.split()
            if len(a) == 2 and a[0] == "built":
                built = a[1][:16]
            elif len(a) == 3 and a[0] == "pos":
                try:
                    pos = (float(a[1]), float(a[2]))
                except ValueError:
                    pos = None
            elif len(a) == 3 and MAP_FILE.fullmatch(a[0]) and a[1].isdigit() and a[2].isdigit():
                have[a[0]] = (int(a[1]), int(a[2]))
        m = self.screen_manifest()
        if not m:
            return {"stan": "brak", "built": "", "get": [], "remove": []}
        mb = m.get("built") or ""
        if built and mb and built > mb:   # daty ISO: kolejność tekstu = kolejność czasu
            return {"stan": "nowsza", "built": mb, "screen_built": built, "get": [], "remove": []}
        files = [list(f[:3]) for f in m.get("files", [])]
        for part in MAP_EXTRA:
            if isinstance(m.get(part), dict):
                files += [list(f[:3]) for f in m[part].get("cells", [])]
        seen, want = set(), []
        for f in files:
            if len(f) < 3 or f[0] in seen or not MAP_FILE.fullmatch(str(f[0])):
                continue
            seen.add(f[0])
            h = have.get(f[0])
            if h and h[0] == f[1] and (not h[1] or f[2] is None or h[1] == f[2]):
                continue
            want.append(f)
        if pos:   # najbliższe pozycji ekranu najpierw (spisy i warstwy z oddali przed wszystkim)
            k = math.cos(math.radians(pos[0]))
            sub = {"c": 0, "g": 1e-7, "n": 2e-7, "h": 3e-7}

            def key(f):
                n = f[0]
                if n in ("a_index.nta", "a_poi.nta") or n[0] == "l":
                    return -1
                a = n[2:-4].split("_")
                la, lo = (int(a[0]) + 0.5) / 10, (int(a[1]) + 0.5) / 10
                return (la - pos[0]) ** 2 + ((lo - pos[1]) * k) ** 2 + sub.get(n[0], 4e-7)
            want.sort(key=key)
        remove = sorted(n for n in have if n not in seen)
        return {"stan": "ok", "built": mb, "gz": True, "get": want, "remove": remove,
                "bytes": sum(f[1] or 0 for f in want)}

    def map_gz(self, name):
        """Kwadrat spakowany gzip (do szybszej wysyłki na ekran); pamiętany obok mapy."""
        p = self.map_file(name)
        if not p or name == "manifest.json":
            return None
        gdir = os.path.join(self.dir, "mapa-gz")
        os.makedirs(gdir, exist_ok=True)
        g = os.path.join(gdir, name + ".gz")
        if not os.path.exists(g) or os.path.getmtime(g) < os.path.getmtime(p):
            with open(p, "rb") as f:
                data = gzip.compress(f.read(), 6, mtime=0)
            with open(g + ".tmp", "wb") as f:
                f.write(data)
            os.replace(g + ".tmp", g)
        return g

    def zip_path(self):
        return os.path.join(self.dir, "mapa-ekranu.zip")

    def zip_status(self):
        m = self.map.manifest()
        z = self.zip_path()
        st = self.state.get("map_zip") or {}
        ready = bool(m) and os.path.exists(z) and st.get("built") == m.get("built") and st.get("bytes") == m.get("bytes") \
            and st.get("layout") == "m6"   # 1.5.43: a ZIP from before 1.5.42 (flat mapa/) is made again
        return {"ready": ready, "mb": round(os.path.getsize(z) / 1e6, 1) if ready else 0,
                "working": bool(getattr(self, "_zipping", False))}

    @staticmethod
    def card_path(name):
        """1.5.42: miejsce pliku na karcie ekranu 5" od 2.5.0 – m6/<rodzaj>/<szerokość>/<plik>
        (26 tys. plików w jednym folderze: każde otwarcie na karcie FAT czytało cały folder, 2,5 s).
        To samo co hw::mapFile w ekranie i tools/mapa_na_karte.py."""
        m = re.match(r"^([a-z0-9]{1,3})_(-?\d+)_", name)
        return "m6/%s/%s/%s" % (m.group(1), m.group(2), name) if m else "m6/" + name

    def map_zip(self):
        """Paczka ZIP całej mapy do rozpakowania na kartę ekranu (1.5.42: folder m6/ z podfolderami)."""
        import zipfile
        if getattr(self, "_zipping", False):
            return False
        m = self.map_manifest()
        if not m:
            return False
        self._zipping = True
        try:
            tmp = self.zip_path() + ".tmp"
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
                for f in m.get("files", []) + [c for part in MAP_EXTRA for c in ((m.get(part) or {}).get("cells") or [])]:
                    p = os.path.join(self.map_dir, f[0])
                    if os.path.exists(p):
                        z.write(p, self.card_path(f[0]))
                z.writestr("m6/manifest.json", json.dumps(m))
            os.replace(tmp, self.zip_path())
            self.save_state(map_zip={"built": m.get("built"), "bytes": m.get("bytes"), "t": int(time.time()), "layout": "m6"})
            log("paczka mapy na kartę gotowa: %.0f MB" % (os.path.getsize(self.zip_path()) / 1e6))
            return True
        except Exception as e:
            log("paczka mapy nieudana: %s" % e)
            return False
        finally:
            self._zipping = False

    def build_status(self):
        """Co robi kontener (stan.json z aktualizuj.sh), pamiętane 30 s."""
        c = getattr(self, "_build", None)
        now = time.time()
        if c and now - c[0] < 30:
            return c[1]
        st = None
        url = self.settings()["map_url"]
        if url:
            try:
                st = http_json(url + "/stan.json", timeout=4)
            except Exception:
                st = None
        self._build = (now, st)
        return st

    def map_file(self, name):
        if name == "manifest.json" or MAP_FILE.fullmatch(name):
            p = os.path.join(self.map_dir, name)
            return p if os.path.exists(p) else None
        return None


JUNCTION_TURNS = (T_LEFT, T_SHARP_L, T_RIGHT, T_SHARP_R, T_UTURN, T_ROUNDABOUT)


def curviness(pts, cum, levels=None, turns=None):
    """Krętość jak dla jazd: suma zmian kierunku (próbki co 50 m) na km.
    1.5.28: gdy znane są skręty z silnika tras (turns), skręty na skrzyżowaniach (±40 m) się nie liczą –
    trasa przez wsie z wieloma skrętami pod kątem prostym nie wychodzi „krętsza” od drogi z zakrętami."""
    jd = sorted(cum[t["idx"]] for t in (turns or []) if t.get("type") in JUNCTION_TURNS and 0 <= t.get("idx", -1) < len(cum))
    if cum[-1] < 500:
        return None
    samples = []
    want = 0.0
    for i, c in enumerate(cum):
        if c >= want:
            samples.append((pts[i], c))
            want = c + 50.0
    total = 0.0
    k = 0
    for i in range(2, len(samples)):
        d = abs(ntt.angle_diff(ntt.bearing(samples[i - 2][0], samples[i - 1][0]), ntt.bearing(samples[i - 1][0], samples[i][0])))
        if d < 4:
            continue
        c = samples[i - 1][1]
        while k < len(jd) and jd[k] < c - 40:
            k += 1
        if k < len(jd) and abs(jd[k] - c) < 40:
            continue
        total += d
    per_km = total / (cum[-1] / 1000.0)
    return {"deg_km": int(per_km), "level": curvy_name(per_km, levels)}


def utf8_cut(text, max_bytes):
    """Tekst w UTF-8 obcięty do max_bytes bez przecinania polskiej litery
    (ucięty w połowie znak ekran rysował jako krzaczek)."""
    b = (text or "").encode("utf-8")
    if len(b) <= max_bytes:
        return b
    return b[:max_bytes].decode("utf-8", "ignore").encode("utf-8")


def pack_ntr(route):
    """Paczka binarna dla ekranu (patrz nagłówek nav.py / firmware ekranu)."""
    pts, cum, times = route["pts"], route["cum"], route.get("times") or [0] * len(route["pts"])
    turns = route.get("turns") or []
    limits = route.get("limits") or []
    cams = route.get("cameras") or []
    wx = route.get("weather") or []
    wps = route.get("waypoints") or []
    name = utf8_cut(route.get("name"), 39)
    out = bytearray(struct.pack("<4sBBHIIIHHHHH40s", b"NTR1", VERSION_NTR, VARIANT_CODE.get(route.get("variant"), 0), len(wps), int(route.get("id") or 0),
                                int(route.get("version") or 0), len(pts), len(turns), len(limits), len(cams), len(wx), 0,
                                name))
    for i, p in enumerate(pts):
        out += struct.pack("<iiIH", int(round(p[0] * 1e6)), int(round(p[1] * 1e6)), int(cum[i]),
                           min(65535, int(times[i] / 10)))
    for t in turns:
        out += struct.pack("<IBBH32s", t["idx"], t["type"], t.get("exit", 0), 0, utf8_cut(t.get("text"), 31))
    for l in limits:
        out += struct.pack("<IBBH", l["idx"], l["kmh"], 0, 0)
    for c in cams:
        out += struct.pack("<IBBH", c["idx"], c["type"], c.get("limit", 0), c.get("pair", 0))
    for w in wx:
        temp = w.get("temp")
        out += struct.pack("<IIbBBB", w["idx"], int(w.get("t") or 0), int(round(temp)) if temp is not None else -128,
                           int(w.get("rain_prob") or 0), int(w.get("code") or 0), min(255, int(w.get("wind") or 0)))
    for w in wps:
        out += struct.pack("<IBBH32s", w["idx"], w.get("kind", 1), VARIANT_CODE.get(w.get("leg"), 0), 0,
                           utf8_cut(w.get("name"), 31))
    return bytes(out)
