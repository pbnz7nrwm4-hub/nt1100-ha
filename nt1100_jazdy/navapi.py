"""Nawigacja: adresy HTTP dodatku (strona przez panel HA i port ekranu).

Strona (Ingress, bez klucza):
  GET  /nav.js, /api/nav/routes, /api/nav/route?id, /api/nav/gpx?id, /api/nav/search?q,
       /api/nav/poi?bbox, /api/nav/along?id|token&variant&kinds&max (POI wzdłuż trasy),
       /api/nav/nearby?kinds&lat&lon (miejsca przed motocyklem), /api/nav/resolve?text, /api/nav/settings,
       /api/nav/map, /api/nav/plan?n (zgodność jazdy), /api/nav/screen, /api/nav/recent,
       /api/nav/offline?from=lat,lon&to=lat,lon&variant&avoid (trasa tak, jak policzy ją ekran bez internetu),
       /api/nav/adres?miasto&ulica&nr&lat&lon (adres ze spisu na karcie, jak na ekranie)
       /api/nav/miejsca?q&lat&lon&kinds (nazwane miejsca ze spisu na karcie, jak na ekranie)
  POST /api/nav/plan, /api/nav/send, /api/nav/gpx, /api/nav/current, /api/nav/delete,
       /api/nav/settings, /api/nav/map/sync, /api/nav/goto, /api/nav/home, /api/nav/fav (ulubione), /api/nav/drive (jazda autem: korki), /api/nav/via (zjazd do miejsca)
Ekran (port 8098, klucz w X-Klucz albo ?klucz=):
  GET  /api/nav/ping, /api/nav/dziennik-ekranu?plik&kb (1.6.1: ogon kopii dziennika z karty), /api/nav/route.ntr?id, /api/nav/route.json?id, /api/nav/mapa/<plik> (też <kwadrat>.ntt.gz, graf .ntg.gz, adresy .nta.gz),
       /api/nav/traffic, /api/nav/fw, /api/nav/fw/bin, /api/nav/goto?text (skrót iOS),
       /api/nav/search?q&lat&lon (szukanie celu przez hotspot)
  POST /api/nav/reroute, /api/nav/log, /api/nav/via (zjazd do miejsca i powrót na trasę),
       /api/nav/mapa/roznice (1.5.45: ekran wysyła listę plików z karty, dodatek odsyła, co pobrać i usunąć)
"""
import hashlib
import json
import os
import re
import secrets
import threading
import time
import unicodedata
import urllib.error
import urllib.parse

import graf
import legacy_ride_sessions as lrs
import nav
import ntt
from route_v2_integration import Integration, protected_legacy, OWNER
from route_v2 import CAPABILITIES, PREFIX, WireError
from route_integrity import Invalid, Conflict

SRV = None
NAV = None
P1 = None
PLANS = {}  # token -> (czas, lista tras) z ostatnich planowań
HOME_ENTITY_RE = re.compile(r"(cover|button|switch|lock)\.[a-z0-9_]+")
CALENDAR_ENTITY_RE = re.compile(r"calendar\.[a-z0-9_]+")
NAV_LIMITS = {"lean_popup_deg": (5, 60), "traffic_min": (1, 60), "offroute_m": (50, 1000), "car_alert_min": (2, 30)}
RECENT_MAX = 12


def gpx_disposition(name):
    """Nagłówek pobrania GPX. Nagłówki HTTP są w latin-1: polskie litery idą
    w filename* (RFC 5987), a filename dostaje wersję bez ogonków."""
    fn = re.sub(r"[^\w.-]+", "_", name or "trasa", flags=re.UNICODE).strip("_")[:40] or "trasa"
    ascii_fn = unicodedata.normalize("NFKD", fn.replace("ł", "l").replace("Ł", "L")).encode("ascii", "ignore").decode() or "trasa"
    return 'attachment; filename="%s.gpx"; filename*=UTF-8\'\'%s.gpx' % (ascii_fn, urllib.parse.quote(fn))

def init(server):
    global SRV, NAV, P1
    SRV = server
    NAV = nav.Nav(server.SHARE, server.DATA, lambda: server.settings().get("nav") or {}, server.log)
    P1 = Integration(NAV, server.DATA, nav.pack_ntr, server.log, track_root=server.RIDES)
    legacy_sessions()      # R8.2: crash recovery of the ride-session journal BEFORE any listener/new store
    threading.Thread(target=map_loop, daemon=True).start()
    threading.Thread(target=drive_loop, daemon=True).start()
    return NAV


SCREEN_LOGS = ("funkcje.txt", "zdarzenia.txt", "awarie.txt", "dotyk.txt", "pamiec.txt")
SYNC_LOCK = threading.Lock()      # tylko stan „kiedy ostatnio”
SYNC_RUN = threading.Lock()       # trwa pobieranie (minuty) – osobno, żeby ping nie czekał
SYNC_LAST = {"t": 0}
SYNC_EVERY_S = 3600


def request_map_sync(reason):
    """1.5.45: ekran ma nowszą mapę niż dodatek – dodatek sam pobiera ją z kontenera (najwyżej raz na godzinę)."""
    now = time.time()
    with SYNC_LOCK:
        if now - SYNC_LAST["t"] < SYNC_EVERY_S:
            return False
        SYNC_LAST["t"] = now

    def run():
        if not SYNC_RUN.acquire(blocking=False):
            return
        try:
            SRV.log("mapa: pobieram nowszą z kontenera (%s)" % reason)
            NAV.map_sync()
        except Exception as e:
            SRV.log("mapa: pobieranie nieudane:", e)
        finally:
            SYNC_RUN.release()
    threading.Thread(target=run, daemon=True).start()
    return True


def map_loop():
    """Raz dziennie sprawdza, czy kontener ma nowszą mapę."""
    time.sleep(90)
    while True:
        try:
            if NAV.settings()["map_url"]:
                NAV.map_sync()
        except Exception as e:
            SRV.log("mapa: sprawdzanie nieudane:", e)
        time.sleep(24 * 3600)


# ---------------------------------------------------------------- jazda autem z OsmAnd: korki i objazd
# Trasa jedzie do OsmAnd jako GPX; dodatek co kilka minut sprawdza korki przed telefonem
# (pozycja z aplikacji Home Assistant) i gdy objazd jest szybszy, wysyła powiadomienie
# z linkiem do nowego GPX. iPhone nie pozwala podmienić trasy w OsmAnd w tle.
DRIVE_MAX_S = 8 * 3600
DRIVE_END_M = 800
DRIVE_SAVE_S = 180


def gpx_token(rid, ver):
    import hmac
    import hashlib
    return hmac.new(SRV.key().encode(), ("gpx:%d:%d" % (int(rid), int(ver))).encode(), hashlib.sha256).hexdigest()[:20]


def gpx_link(rid):
    """Link do GPX trasy działający poza HA (z telefonu, z powiadomienia): adres spoza domu
    z konfiguracji dodatku, a bez niego adres w sieci domowej. Podpisany dla tej wersji trasy."""
    r = NAV.route(rid)
    if not r:
        return ""
    base = (SRV.options().get("adres_spoza_domu") or "").strip().rstrip("/") or SRV.local_url()
    if not base:
        return ""
    return "%s/api/nav/trasa.gpx?id=%d&v=%d&t=%s" % (base, rid, r["version"], gpx_token(rid, r["version"]))


def phone_entity():
    """Telefon z aplikacją Home Assistant: z ustawień albo z celu powiadomień
    (notify.mobile_app_iphone → device_tracker.iphone)."""
    e = NAV.settings()["phone_tracker"]
    if e:
        return e
    t = SRV.notify_target()
    return "device_tracker." + t[len("mobile_app_"):] if t.startswith("mobile_app_") else ""


def phone_position():
    ent = phone_entity()
    if not ent:
        return None
    st = SRV.ha_call("GET", "/core/api/states/" + ent) or {}
    a = st.get("attributes") or {}
    lat, lon = SRV.num(a.get("latitude")), SRV.num(a.get("longitude"))
    if lat is None or lon is None:
        return None
    try:
        from datetime import datetime
        t = datetime.fromisoformat(str(st.get("last_updated")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        t = time.time()
    return {"lat": lat, "lon": lon, "age_s": int(time.time() - t), "entity": ent}


def drive():
    return NAV.state.get("drive") or None


def drive_set(**kw):
    d = drive()
    if d is None:
        return
    d.update(kw)
    NAV.save_state(drive=d)


def drive_start(rid):
    r = NAV.route(rid)
    if not r:
        raise ValueError("brak trasy")
    end = r["pts"][-1]
    d = {"rids": [rid], "name": r.get("name") or "trasa", "start": int(time.time()), "last": 0,
         "dest": [end[0], end[1]], "status": "czekam na pierwsze sprawdzenie", "alert": None}
    NAV.save_state(drive=d)
    return d


def drive_stop(status=""):
    NAV.save_state(drive=None)
    if status:
        SRV.log("jazda autem:", status)


def drive_loop():
    while True:
        time.sleep(30)
        try:
            d = drive()
            if d and time.time() - d.get("last", 0) >= NAV.settings()["traffic_min"] * 60:
                drive_check()
        except Exception as e:
            SRV.log("jazda autem: sprawdzanie nieudane:", e)
            drive_set(last=int(time.time()), status="błąd sprawdzania: %s" % str(e)[:80])


def jam_span(route, i, incidents):
    """Indeksy początku i końca korków (od pierwszego do końca ostatniego istotnego)."""
    cum = route["cum"]
    k0 = min(x["idx"] for x in incidents)
    last = max(incidents, key=lambda x: x["idx"])
    k1 = last["idx"]
    while k1 < len(cum) - 1 and cum[k1] - cum[last["idx"]] < max(200, last.get("len_m") or 0):
        k1 += 1
    return max(i + 1, k0 - 1), k1


def drive_check(now=None):
    now = now or time.time()
    d = drive()
    if not d:
        return None
    drive_set(last=int(now))
    if now - d["start"] > DRIVE_MAX_S:
        drive_stop("koniec po 8 h")
        return "koniec"
    pos = phone_position()
    if not pos:
        drive_set(status="brak pozycji telefonu (%s)" % (phone_entity() or "ustaw telefon w Ustawieniach nawigacji"))
        return "brak pozycji"
    if pos["age_s"] > 1200:
        drive_set(status="pozycja telefonu sprzed %d min" % (pos["age_s"] // 60))
        return "stara pozycja"
    here = (pos["lat"], pos["lon"])
    if ntt.dist_m(here, d["dest"]) < DRIVE_END_M:
        drive_stop("na miejscu")
        return "na miejscu"
    best = None
    for rid in d["rids"]:
        r = NAV.route(rid)
        if not r:
            continue
        i, dist = nav.nearest_index(r["pts"], here)
        if best is None or dist < best[2]:
            best = (rid, r, dist, i)
    if not best:
        drive_stop("trasa usunięta")
        return "brak trasy"
    rid, route, dist, i = best
    if dist > 1000:
        drive_set(status="telefon %.1f km od trasy (OsmAnd prowadzi po swojemu)" % (dist / 1000))
        return "poza trasa"
    tr = NAV.traffic(rid, pos["lat"], pos["lon"])
    if tr is None:
        drive_set(status="brak klucza TomTom ani HERE (Ustawienia nawigacji)")
        return "brak klucza"
    big = [x for x in tr["incidents"] if x["delay_s"] >= 60 or x.get("closed")]   # zamknięcie liczy się bez opóźnienia (jak w alternatives)
    delay = sum(x["delay_s"] for x in big)
    zamk = any(x.get("closed") for x in big)
    hhmm = time.strftime("%H:%M", time.localtime(now))
    if tr.get("partial") and delay < NAV.settings()["car_alert_min"] * 60 and not zamk:
        # D6-1: nie wszystkie źródła odpowiedziały (budżet/błąd) – to nie jest „bez korków”
        drive_set(status="%s: korki – odpowiedziała tylko część źródeł (brak: %s), nie wiem, czy trasa jest wolna"
                  % (hhmm, ", ".join(sorted(tr.get("missing") or {}))))
        return "czesciowe"
    if delay < NAV.settings()["car_alert_min"] * 60 and not zamk:
        drive_set(status="%s: bez korków na trasie przed Tobą" % hhmm + (" (opóźnienie %d min)" % round(delay / 60) if delay >= 60 else ""))
        return "ok"
    first = min(big, key=lambda x: x["km"])
    al = d.get("alert") or {}
    # to samo zgłoszenie (korek w tym samym miejscu, nie urósł o 3 min) nie wraca co 5 minut
    same = al.get("rid") == rid and abs(al.get("abs_km", -99) - (route["cum"][first["idx"]] / 1000.0)) < 2 \
        and delay < al.get("delay_s", 0) + 180
    if same:
        drive_set(status="%s: korek %d min za %s km (już zgłoszony)" % (hhmm, round(delay / 60), first["km"]))
        return "zgloszony"
    where = ("za %s km" % str(first["km"]).replace(".", ",")) + (" (%s)" % first["text"] if first.get("text") else "")
    # objazd: od telefonu do celu (i pozostałych punktów) z zakazanym odcinkiem korka
    k0, k1 = jam_span(route, i, big)
    points = [{"lat": pos["lat"], "lon": pos["lon"], "name": "pozycja"}]
    for w in route.get("waypoints") or []:
        if w["idx"] > max(i + 5, k1):
            p = route["pts"][w["idx"]]
            points.append({"lat": p[0], "lon": p[1], "name": w.get("name") or ""})
    end = route["pts"][-1]
    if len(points) < 2 or (points[-1]["lat"], points[-1]["lon"]) != (end[0], end[1]):
        points.append({"lat": end[0], "lon": end[1], "name": "cel"})
    jam = route["pts"][k0:k1 + 1] if k1 - k0 >= 1 else []
    routes, errors = NAV.plan(points, ["szybko"], route.get("avoid") or NAV.avoid_default(NAV.settings()),
                              ("objazd: " + d["name"])[:40], skip=route.get("skip"), avoid_segment=jam, levels=route.get("avoid_lvl"))
    if zamk and routes and routes[0].get("zakaz_na_trasie"):
        routes = []         # zamknięcie jest na tej samej drodze co telefon, bez skrzyżowania po drodze: to nie byłby objazd
    rest_s = route.get("time_s", 0) * (1 - route["cum"][i] / max(1.0, route["dist_m"])) + delay
    alert = {"rid": rid, "abs_km": route["cum"][first["idx"]] / 1000.0, "delay_s": delay, "t": int(now)}
    if routes:
        alt = routes[0]
        alt["source"] = "objazd korka"
        alt_id = NAV.store_route(alt, make_current=False)
        tr2 = NAV.traffic(alt_id, pos["lat"], pos["lon"]) or {"incidents": []}
        alt_s = alt.get("time_s", 0) + sum(x["delay_s"] for x in tr2["incidents"] if x["delay_s"] >= 60)
        save = rest_s - alt_s
        if save >= DRIVE_SAVE_S or zamk:   # przy zamkniętej drodze objazd wysyłamy zawsze (nie ma czego porównywać)
            link = gpx_link(alt_id)
            alert.update(alt=alt_id, save_s=int(save))
            d = drive() or d
            drive_set(rids=(d.get("rids") or [])[-3:] + [alt_id], alert=alert,
                      status=("%s: zamknięta droga %s – objazd wysłany" % (hhmm, where)) if zamk and save < DRIVE_SAVE_S
                      else "%s: korek %d min %s – objazd szybszy o %d min (wysłany)" % (hhmm, round(delay / 60), where, round(save / 60)))
            tytul = ("Zamknięta droga %s" % where) if zamk and not delay else "Korek %d min %s" % (round(delay / 60), where)
            tresc = ("Objazd (%s km). Dotknij, żeby otworzyć nową trasę, i wybierz „Otwórz w OsmAnd”." % round(alt["dist_m"] / 1000)) \
                if zamk and save < DRIVE_SAVE_S else \
                ("Objazd szybszy o ok. %d min (%s km). Dotknij, żeby otworzyć nową trasę, i wybierz „Otwórz w OsmAnd”."
                 % (round(save / 60), round(alt["dist_m"] / 1000)))
            SRV.send_notification(tytul, tresc,
                                  tag="nt1100_korek", url=link or None, link_text="Otwórz nową trasę")
            return "objazd"
        # R8.2: no physical deletion; the technical detour is detached and marked for a future inventory.
        if not retention_guard(alt_id):
            NAV.detach_technical(alt_id, "rejected_detour")
    drive_set(alert=alert, status="%s: korek %d min %s – objazd nie jest szybszy" % (hhmm, round(delay / 60), where))
    SRV.send_notification("Korek %d min %s" % (round(delay / 60), where),
                          "Objazd nie jest szybszy, zostań na trasie.", tag="nt1100_korek")
    return "bez objazdu"


def nav_settings_apply(j):
    """Ustawienia nawigacji ze strony (klucz 'nav' w /api/settings)."""
    if not isinstance(j, dict):
        return "zle dane nawigacji"
    cur = dict(SRV.settings().get("nav") or {})
    for k in ("engine_url", "map_url", "tomtom_key", "here_key", "google_key", "default_variant"):
        if k in j:
            v = str(j[k] or "").strip()
            if k.endswith("_url") and v and not re.fullmatch(r"https?://[^\s/]+(:\d+)?(/[^\s]*)?", v):
                return "zly adres: " + k
            if k == "default_variant":
                v = nav.vnorm(v)   # „lekko” z starszego Apex → „szybko”
                if v not in [x for x, _ in nav.VARIANTS]:
                    return "zly wariant"
            cur[k] = v[:200]
    for k, (lo, hi) in NAV_LIMITS.items():
        if k in j:
            try:
                v = int(j[k])
            except (TypeError, ValueError):
                return "zla wartosc: " + k
            if not lo <= v <= hi:
                return "poza zakresem: " + k
            cur[k] = v
    if "phone_tracker" in j:
        v = str(j["phone_tracker"] or "").strip()
        if v and not re.fullmatch(r"(device_tracker|person)\.[a-z0-9_]+", v):
            return "telefon: encja device_tracker.… albo person.…"
        cur["phone_tracker"] = v
    for k in ("gate_entity", "garage_entity"):
        if k in j:
            v = str(j[k] or "").strip()
            if v and not HOME_ENTITY_RE.fullmatch(v):
                return "brama/garaż: encja cover.…, button.…, switch.… albo lock.…"
            cur[k] = v
    if "calendar_entity" in j:
        v = str(j["calendar_entity"] or "").strip()
        if v and not CALENDAR_ENTITY_RE.fullmatch(v):
            return "kalendarz: encja calendar.…"
        cur["calendar_entity"] = v
    if "vehicle" in j:
        if j["vehicle"] not in ("moto", "auto"):
            return "zly pojazd"
        cur["vehicle"] = j["vehicle"]
    if "free_km" in j:
        v = SRV.num(j["free_km"])
        if v is None or not 0.5 <= v <= 20:
            return "poza zakresem: free_km"
        cur["free_km"] = v
    if "curvy" in j:
        c = j["curvy"]
        if isinstance(c, dict):
            c = {k: x for k, x in c.items() if k not in nav.VARIANT_ALIAS}   # suwaki wycofanego „lekko” ignorujemy
        if not isinstance(c, dict) or any(v not in nav.CURVY_DEFAULT or not isinstance(x, dict) for v, x in c.items()):
            return "zle suwaki krętości"
        for x in c.values():
            for k, val in x.items():
                if k not in nav.CURVY_KEYS or not isinstance(val, (int, float)) or not 0 <= val <= 100:
                    return "zle suwaki krętości"
        cur["curvy"] = nav.curvy_sliders(c)
    if "curvy_levels" in j:
        lv = j["curvy_levels"]
        if lv is None:
            cur.pop("curvy_levels", None)
        else:
            ok = isinstance(lv, list) and all(isinstance(x, (int, float)) for x in lv)
            if not ok or nav.curvy_levels(lv) != [int(x) for x in lv]:
                return "progi krętości: trzy rosnące liczby, np. 30, 80, 150"
            cur["curvy_levels"] = [int(x) for x in lv]
    if "avoid" in j:
        a = j["avoid"]
        if not isinstance(a, list) or any(x not in nav.AVOID for x in a):
            return "zle omijanie"
        cur["avoid"] = a
    if "avoid_auto" in j:      # 1.7.16: omijanie dla trybu auto (domyślnie tylko gruntowe)
        a = j["avoid_auto"]
        if not isinstance(a, list) or any(x not in nav.AVOID for x in a):
            return "zle omijanie (auto)"
        cur["avoid_auto"] = a
    if "home" in j:
        h = j["home"]
        if h is None:
            cur["home"] = None
        else:
            lat, lon = SRV.num((h or {}).get("lat")), SRV.num((h or {}).get("lon"))
            if lat is None or lon is None:
                return "zly dom"
            cur["home"] = {"lat": lat, "lon": lon, "name": str(h.get("name") or "Dom")[:40]}
    if "fav" in j:
        fl = j["fav"]
        if not isinstance(fl, list) or len(fl) > nav.FAV_MAX:
            return "ulubione: najwyżej %d miejsc" % nav.FAV_MAX
        out = []
        for f in fl:
            lat, lon = SRV.num((f or {}).get("lat")), SRV.num((f or {}).get("lon"))
            name = str((f or {}).get("name") or "").strip()[:30]
            if lat is None or lon is None or not name or not (-90 <= lat <= 90 and -180 <= lon <= 180):
                return "zle ulubione miejsce"
            if any(o["name"].lower() == name.lower() for o in out):
                return "dwa ulubione o nazwie „%s”" % name
            out.append({"lat": round(lat, 6), "lon": round(lon, 6), "name": name})
        cur["fav"] = out
    SRV.save_state(nav=cur)
    return ""


def fav_place(text):
    """Ulubione miejsce (albo dom) po nazwie, np. „praca” – dla skrótu iPhone’a i „jedź do”."""
    t = (text or "").strip().lower()
    if not t:
        return None
    s = NAV.settings()
    for f in s["fav"]:
        if f["name"].lower() == t:
            return {"lat": f["lat"], "lon": f["lon"], "name": f["name"]}
    if s["home"] and t in ("dom", "do domu", (s["home"].get("name") or "").lower()):
        return {"lat": s["home"]["lat"], "lon": s["home"]["lon"], "name": s["home"].get("name") or "Dom"}
    return None


def recent():
    return NAV.state.get("recent") or []


def add_recent(place):
    r = [p for p in recent() if abs(p["lat"] - place["lat"]) > 1e-4 or abs(p["lon"] - place["lon"]) > 1e-4]
    r.insert(0, {"lat": place["lat"], "lon": place["lon"], "name": place.get("name") or ""})
    NAV.save_state(recent=r[:RECENT_MAX])


def start_point():
    """Start trasy bez podanego: pozycja ekranu z ostatnich 3 h, inaczej dom."""
    sc = NAV.screen_position()
    if sc and time.time() - sc.get("t", 0) < 3 * 3600:
        return {"lat": sc["lat"], "lon": sc["lon"], "name": "pozycja motocykla"}
    home = NAV.settings()["home"]
    if home:
        return dict(home)
    return None


def bike_position(q_lat=None, q_lon=None):
    """Pozycja do decyzji w trasie: ekran (do 30 min), inaczej podana z telefonu."""
    sc = NAV.screen_position()
    if sc and time.time() - sc.get("t", 0) < 1800:
        out = {"lat": sc["lat"], "lon": sc["lon"], "src": "ekran", "age_s": int(time.time() - sc.get("t", 0)),
               "speed": sc.get("speed") or 0}
        home = NAV.settings().get("home")
        if home:
            out["home_m"] = int(nav.ntt.dist_m((sc["lat"], sc["lon"]), (home["lat"], home["lon"])))
        return out
    if q_lat is not None and q_lon is not None:
        return {"lat": q_lat, "lon": q_lon, "src": "telefon", "age_s": 0}
    return None


DEMO_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo-trasa.json")


def demo_route():
    """Trasa demo (22 km) z fotoradarem, odcinkowym pomiarem
    i postojem; czasy pogody są względne, tu przesunięte na teraz."""
    with open(DEMO_PATH, encoding="utf-8") as f:
        r = json.load(f)
    now = int(time.time())
    for w in r.get("weather") or []:
        w["t"] = now + int(w.get("t") or 0)
    r.pop("id", None)
    r.pop("version", None)
    r.pop("created", None)
    return r


def route_summary(r, with_pts=True, full=False):
    out = {k: r.get(k) for k in ("id", "name", "variant", "source", "dist_m", "time_s", "curvy", "waypoints", "turns",
                                 "limits", "cameras", "weather", "avoid", "points", "version", "created", "round_trip_km",
                                 "round_trip_min", "skip", "legs", "leg_m")}
    if r.get("zakaz_na_trasie"):
        out["zakaz_na_trasie"] = r["zakaz_na_trasie"]
    out["zapisana"] = bool(r.get("zapisana"))     # 1.7.12: true tylko dla trasy zapisanej z planera
    out["km"] = round((r.get("dist_m") or 0) / 1000, 1)
    out["min"] = int((r.get("time_s") or 0) / 60)
    if with_pts and full:
        # symulacja w przeglądarce: każdy punkt, odległości i czasy (indeksy wskazówek pasują 1:1)
        out["pts"] = [[round(p[0], 6), round(p[1], 6)] for p in r["pts"]]
        out["cum"] = r.get("cum")
        out["times"] = r.get("times")
    elif with_pts:
        # co 3. punkt wystarczy na mapę w przeglądarce (ekran dostaje pełną paczkę)
        pts = r["pts"]
        out["pts"] = [[round(p[0], 5), round(p[1], 5)] for p in pts[::3]] + [[round(pts[-1][0], 5), round(pts[-1][1], 5)]]
    return out


# P1 hooks: v2 device protocol and owner API remain disabled until explicit config.
def route_v2_device(h, method, path, q):
    if not (path.startswith(PREFIX) or path == "/api/nav/ping" and h.headers.get("Authorization")):
        return False
    if P1 is None:
        h.close_connection = True
        return h.send(503, {"ok": False, "code": "v2_unavailable"}) or True
    return P1.device_http(h, method, path, q, screen_get, lambda a,b: screen_rola(a,b) == "admin",
                          legacy_readonly=screen_ping_readonly)


def route_v2_owner(h, method, path):
    if not path.startswith(OWNER):
        return False
    if P1 is None:
        h.close_connection = True
        return h.send(503, {"ok": False, "code": "v2_unavailable"}) or True
    return P1.owner_request(h, method, path)


def p1_bound(dev):
    return P1.bound(dev) if P1 is not None else None


def p1_saved(rid, to=None):
    # Explicit save already committed to legacy storage. This never mutates current.
    if P1 is not None and P1.enabled and not (to and p1_bound(to)):
        P1.capture(rid)


def p1_partial(h, rid, exc):
    # A legacy save and v2 ledger are separate stores; report partial success, never retry silently.
    status = exc.status if isinstance(exc, WireError) else 503
    code = exc.code if isinstance(exc, WireError) else "ledger_unavailable"
    return h.send(status, {"ok": False, "code": code, "id": rid, "legacy_saved": True}) or True


def p1_is_v2_device(dev):
    """True when `dev` is itself a v2 device id (e.g. an ONLINE/test-profile device). Such an id is never a
    legacy device: the legacy channel must not register it (dev_seen, 12-device limit) or mutate for it."""
    if P1 is None or P1.service is None:
        return False
    with P1.service.ledger.lock:
        s = P1.service._load()
        return dev in s.get("wire_devices", {})


def p1_blocked(dev):
    """Legacy mutation is forbidden when v2 owns the device (bound legacy key) or `dev` is a v2 device id.
    Call under NAV.lock (order nav.lock -> ledger.lock). Raises WireError 503 when v2 state is unreadable."""
    return bool(p1_bound(dev)) or p1_is_v2_device(dev)


def v2_durable_links():
    """Durable v2 references to LEGACY rids: exact legacy_links and every v2 object that uses the linked route.
    Called under NAV.lock; takes the v2 ledger.lock (same order as p1_bound). Raises on unreadable state."""
    if P1 is None or P1.service is None:
        return []
    with P1.service.ledger.lock:
        return lrs.v2_legacy_refs(P1.service._load())


class _SessionOps:
    """Adapter between the session ledger and this module (late-bound so tests can swap NAV/P1)."""
    @staticmethod
    def blocked(dev):
        return p1_blocked(dev)

    @staticmethod
    def effects(dev, kind, j, rid):
        lat, lon = SRV.num(j.get("lat")), SRV.num(j.get("lon"))
        dev_seen(dev, j.get("dn"), lat, lon)
        if kind == "koniec":
            jazda_set(dev, None)
        elif rid is not None:
            jazda_set(dev, rid, str(j.get("zrodlo") or "")[:16], lat, lon)


def legacy_sessions():
    """Session ledger bound to the current NAV; created (and crash-recovered) on first use, at init."""
    with NAV.lock:
        if NAV.legacy_sessions is None:
            NAV.v2_links_fn = v2_durable_links
            NAV.legacy_sessions = lrs.Sessions(NAV, _SessionOps)
        return NAV.legacy_sessions


def legacy_session_enabled():
    return lrs.flag_enabled(NAV.data)


def retention_guard(rid):
    """Automatic cleanup may only touch a technical route nobody references (active or durable)."""
    return protected_legacy(NAV, rid) or lrs.protected(NAV.references(), rid)


PREVIEW_IDS = []


def goto(text, variant=None, name=None, dest=None, avoid=None, via=None, start=None, levels=None, preview=False, legs=None,
         blocks=None):
    """Cel z tekstu/linku (albo gotowy punkt dest = {lat, lon, name}, np. adres wybrany na ekranie
    z karty): trasa z pozycji motocykla (albo domu) i oznaczenie jako bieżąca dla ekranu.
    avoid = lista omijania z ekranu (domyślnie z ustawień).
    1.5.50 (spójność z ekranem): via = punkty po drodze [{lat, lon, name}] w kolejności, start = wybrany na
    ekranie początek (zamiast pozycji motocykla), levels = siły unikania {nazwa: 1..5} – dodatek liczy tę samą
    trasę co ekran, więc ekran nie musi już liczyć sam, gdy jeździec doda punkt albo zmieni siłę.
    1.7.11: preview=True – tylko podgląd wariantu (Apex, „Zmień trasę”): trasa zapisana, ale nie jest bieżąca,
    bez pogody i bez wpisu do ostatnich miejsc.
    1.7.11: legs = wariant każdego odcinka (start→via1→…→cel), trasa „Mój plan” (np. szybko, potem kręto);
    blocks = [[lat, lon]…] miejsca do ominięcia (objazd zdarzeń na drodze)."""
    place = dest if dest else (fav_place(text) or NAV.resolve_place(text))
    if not place:
        raise ValueError("nie rozpoznałem miejsca w: %s" % (text or "")[:60])
    start = start or start_point()
    if not start:
        raise ValueError("nie znam pozycji motocykla ani domu (ustaw dom w zakładce Nawigacja)")
    s = NAV.settings()
    mid = [{"lat": p["lat"], "lon": p["lon"], "name": str(p.get("name") or "")[:40]} for p in (via or [])][:8]
    v = nav.vnorm(variant or s["go_variant"])
    av = [a for a in avoid if a in graf.AVOID] if isinstance(avoid, list) else NAV.avoid_default(s)
    stops = [start] + mid + [{"lat": place["lat"], "lon": place["lon"], "name": place["name"]}]
    leg_names = [nav.vnorm(x) for x in (legs or []) if nav.vnorm(x) in [k for k, _ in nav.VARIANTS]]
    if leg_names and len(leg_names) == len(stops) - 1:
        v = nav.MIX[0]
    else:
        leg_names = None
    routes, errors = NAV.plan(stops, [v], av, name or ("→ " + (place["name"] or "cel"))[:40],
                              with_weather=not preview, levels=nav.Nav.avoid_levels(levels), legs=leg_names,
                              blocks=blocks)
    if not routes:
        raise ValueError(errors.get(v) or "silnik tras nie odpowiedział")
    rid = NAV.store_route(routes[0], not preview)
    if preview:
        # podglądy wariantów nie zapełniają listy tras: trzymamy ostatnie 40
        with NAV.lock:
            PREVIEW_IDS.append(rid)
            while len(PREVIEW_IDS) > 40:
                old = PREVIEW_IDS.pop(0)
                # R8.2: no physical deletion; detach the technical preview and mark it for inventory.
                if not retention_guard(old):
                    NAV.detach_technical(old, "preview_limit")
    if not preview:
        NAV.note_current(rid)
        add_recent(place)
    return route_summary(routes[0], False), place


# ---------------------------------------------------------------- mapa w przeglądarce (kafelki z kontenera)

FONTS = ("Noto Sans Regular", "Noto Sans Bold", "Noto Sans Italic")
FONT_RE = re.compile(r"^/fonty/([A-Za-z ]+)/(\d+-\d+)\.pbf$")
DEM_RE = re.compile(r"^/api/nav/dem/(\d{1,2})/(\d{1,5})/(\d{1,5})\.png$")
TILE_RE = re.compile(r"^/api/nav/kafelki/(\d{1,2})/(\d{1,5})/(\d{1,5})\.pbf$")
_TILES = {"t": 0, "info": None}


def tiles_info():
    """Czy kontener ma własne kafelki mapy (kafelki.pmtiles)? Pamiętane przez minutę."""
    now = time.time()
    if _TILES["info"] is not None and now - _TILES["t"] < 60:
        return _TILES["info"]
    base = NAV.settings()["map_url"]
    info = {"local": False}
    if base:
        try:
            j = nav.http_json(base + "/kafelki/info.json", timeout=4)
            info = {"local": bool(j.get("ok")), "built": j.get("built"), "maxzoom": int(j.get("maxzoom") or 14),
                    "minzoom": int(j.get("minzoom") or 0), "bounds": j.get("bounds"), "dem": bool(j.get("dem"))}
        except Exception:
            pass
    _TILES.update(t=now, info=info)
    return info


def dem_tile(z, x, y):
    """Kafelek wysokości (PNG Terrarium) z kontenera albo None."""
    import urllib.request
    base = NAV.settings()["map_url"]
    if not base or z > 12:
        return None
    try:
        with urllib.request.urlopen("%s/dem/%d/%d/%d.png" % (base, z, x, y), timeout=10) as r:
            return r.read()
    except Exception:
        return None


def tile(z, x, y):
    """Kafelek wektorowy z kontenera (rozpakowany); b"" = pusty, None = brak kontenera."""
    import gzip
    import urllib.request
    base = NAV.settings()["map_url"]
    if not base or z > 14:
        return None
    try:
        with urllib.request.urlopen("%s/kafelki/%d/%d/%d.pbf" % (base, z, x, y), timeout=10) as r:
            data = r.read()
            if r.status == 204:
                return b""
    except urllib.error.HTTPError as e:
        return b"" if e.code in (204, 404) else None
    except Exception:
        return None
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    return data


# ---------------------------------------------------------------- strona

def page_get(h, path, q):
    """True = obsłużone."""
    if path == "/nav.js":
        p = os.path.join(SRV.WWW, "nav.js")
        if os.path.exists(p):
            h.send_path(p, "application/javascript; charset=utf-8")
        else:
            h.send(404, "brak", "text/plain")
        return True
    if path in ("/mapa-ciemna.json", "/mapa-jasna.json"):
        h.send_path(os.path.join(SRV.WWW, path[1:]), "application/json", {"Cache-Control": "max-age=3600"})
        return True
    m = FONT_RE.match(urllib.parse.unquote(path))
    if m and m.group(1) in FONTS:
        p = os.path.join(SRV.WWW, "fonty", m.group(1), m.group(2) + ".pbf")
        if os.path.exists(p):
            h.send_path(p, "application/x-protobuf", {"Cache-Control": "max-age=604800"})
        else:
            h.send(404, "brak", "text/plain")
        return True
    if path == "/api/nav/mapa.zip":
        st = NAV.zip_status()
        if not st["ready"]:
            if not st["working"]:
                threading.Thread(target=NAV.map_zip, daemon=True).start()
            return h.send(202, {"ok": False, "working": True,
                                "error": "paczka mapy się przygotowuje, spróbuj za kilka minut"}) or True
        return h.send_path(NAV.zip_path(), "application/zip",
                           {"Content-Disposition": 'attachment; filename="mapa-ekranu.zip"'}) or True
    if path == "/api/nav/kafelki/info":
        return h.send(200, tiles_info()) or True
    m = DEM_RE.match(path)
    if m:
        data = dem_tile(*(int(v) for v in m.groups()))
        if data is None:
            return h.send(404, "brak", "text/plain") or True
        return h.send(200, data, "image/png", {"Cache-Control": "max-age=604800"}) or True
    m = TILE_RE.match(path)
    if m:
        z, x, y = (int(v) for v in m.groups())
        data = tile(z, x, y)
        if data is None:
            return h.send(404, "brak", "text/plain") or True
        if data == b"":
            return h.send(204, b"", "application/x-protobuf", {"Cache-Control": "max-age=86400"}) or True
        return h.send(200, data, "application/x-protobuf", {"Cache-Control": "max-age=86400"}) or True
    if not path.startswith("/api/nav/"):
        return False
    try:
        if path == "/api/nav/drive":
            return h.send(200, {"drive": drive(), "phone": phone_entity()}) or True
        if path == "/api/nav/routes":
            with NAV.lock:
                lst = NAV.list_routes()
                lst["library"] = NAV.library_routes()
            lst.update(devices=devices(), map=NAV.map_status(), zip=NAV.zip_status(), build=NAV.build_status(), engine=NAV.engine_ok(), screen=NAV.screen_position(),
                       settings=NAV.settings(), recent=recent(), variants=nav.VARIANTS, mix=nav.MIX,
                       avoid_all=nav.AVOID, curvy_default=nav.CURVY_DEFAULT,
                       curvy_levels_default=nav.CURVY_LEVELS_DEFAULT)
            lst["settings"]["tomtom_key"] = bool(lst["settings"]["tomtom_key"])
            lst["settings"]["here_key"] = bool(lst["settings"].get("here_key"))
            lst["settings"]["google_key"] = bool(lst["settings"]["google_key"])
            lst["settings"]["google_usage"] = NAV.google_usage()
            lst["settings"]["traffic_usage"] = NAV.traffic_usage()
            lst["drive"] = drive()
            lst["phone_entity"] = phone_entity()
            return h.send(200, lst) or True
        if path == "/api/nav/route":
            r = NAV.route(int(q.get("id", "0")))
            if not r:
                return h.send(404, {"error": "brak trasy"}) or True
            return h.send(200, route_summary(r, full=q.get("full") == "1")) or True
        if path == "/api/nav/gpx":
            r = NAV.route(int(q.get("id", "0")))
            if not r:
                return h.send(404, "brak trasy", "text/plain") or True
            if q.get("bmw") == "1":   # 1.5.41: in the layout of BMW Motorrad Connected (a colleague's navigation)
                return h.send(200, nav.to_gpx_bmw(r).encode(), "application/gpx+xml",
                              {"Content-Disposition": gpx_disposition((r.get("name") or "trasa") + "_BMW")}) or True
            return h.send(200, nav.to_gpx(r, osmand=q.get("plain") != "1").encode(), "application/gpx+xml",
                          {"Content-Disposition": gpx_disposition(r.get("name"))}) or True
        if path == "/api/nav/search":
            qq = (q.get("q") or "").strip()[:100]
            if not qq:
                return h.send(200, {"results": []}) or True
            lat, lon = SRV.num(q.get("lat")), SRV.num(q.get("lon"))
            return h.send(200, {"results": NAV.search(qq, lat, lon)}) or True
        if path == "/api/nav/poi":
            try:
                s, w, n, e = [float(x) for x in q.get("bbox", "").split(",")]
            except ValueError:
                return h.send(400, {"error": "zly bbox"}) or True
            kinds = {int(k) for k in q.get("kinds", "").split(",") if k.strip().isdigit()} or None
            if (n - s) * (e - w) > 4:
                return h.send(200, {"points": [], "too_big": True}) or True
            pts = NAV.map.points_in_bbox(s, w, n, e, kinds, 400)
            return h.send(200, {"points": [{"lat": p.lat, "lon": p.lon, "kind": p.kind, "name": p.name, "limit": p.limit}
                                           for p in pts]}) or True
        if path == "/api/nav/nearby":
            kinds = {int(k) for k in q.get("kinds", "").split(",") if k.strip().isdigit()} or {ntt.P_FUEL}
            pos = bike_position(SRV.num(q.get("lat")), SRV.num(q.get("lon")))
            if not pos:
                return h.send(200, {"pos": None, "points": []}) or True
            if not NAV.map.available():
                return h.send(200, {"pos": pos, "points": [], "no_map": True}) or True
            out = NAV.nearby(pos["lat"], pos["lon"], kinds)
            out["pos"] = pos
            return h.send(200, out) or True
        if path == "/api/nav/adres":
            # adres tak, jak znajdzie go ekran bez internetu (spis z karty)
            if not NAV.addresses.available():
                return h.send(200, {"ok": False, "error": "mapa bez adresów (potrzebna mapa w wersji 4)"}) or True
            lat, lon = SRV.num(q.get("lat")), SRV.num(q.get("lon"))
            near = (lat, lon) if lat is not None and lon is not None else None
            return h.send(200, NAV.addresses.find(q.get("miasto") or "", q.get("ulica") or "", q.get("nr") or "",
                                                  near)) or True
        if path == "/api/nav/miejsca":
            # nazwane miejsca tak, jak znajdzie je ekran bez internetu (spis a_poi.nta z karty)
            lat, lon = SRV.num(q.get("lat")), SRV.num(q.get("lon"))
            near = (lat, lon) if lat is not None and lon is not None else None
            kinds = {int(k) for k in q.get("kinds", "").split(",") if k.strip().isdigit()} or None
            res = NAV.addresses.places((q.get("q") or "")[:60], near, kinds)
            if not res and not NAV.addresses.poi_index():
                return h.send(200, {"results": [], "error": "mapa bez spisu miejsc (potrzebna mapa w wersji 5)"}) or True
            return h.send(200, {"results": res}) or True
        if path == "/api/nav/offline":
            # trasa tak, jak policzy ją ekran bez internetu (graf z karty), do porównania z silnikiem
            try:
                a = [float(x) for x in q.get("from", "").split(",")]
                b = [float(x) for x in q.get("to", "").split(",")]
                assert len(a) == 2 and len(b) == 2
            except (ValueError, AssertionError):
                return h.send(400, {"error": "podaj from=lat,lon i to=lat,lon"}) or True
            if not NAV.graph.available():
                return h.send(200, {"ok": False, "error": "mapa bez grafu tras (potrzebna mapa w wersji 3)"}) or True
            s = NAV.settings()
            avoid = [x for x in q.get("avoid", ",".join(NAV.avoid_default(s))).split(",") if x]
            t0 = time.time()
            lvl = {}
            for part in q.get("lvl", "").split(","):   # lvl=platne:5,autostrady:2 (siła unikania z ekranu)
                k, _, v = part.partition(":")
                if v.strip().isdigit():
                    lvl[k.strip()] = int(v)
            r = graf.route(NAV.graph, tuple(a), tuple(b), q.get("variant") or s["go_variant"], avoid, s["curvy"], lvl)
            if not r:
                return h.send(200, {"ok": False, "error": "brak drogi w grafie"}) or True
            pts = graf.geometry(NAV.graph, NAV.map, r)
            return h.send(200, {"ok": True, "km": r["km"], "min": r["min"], "variant": r["variant"], "avoid": r["avoid"],
                                "nodes": r["nodes"], "snap_m": r["snap_m"], "ms": int((time.time() - t0) * 1000),
                                "pts": [[round(y, 6), round(x, 6)] for y, x in pts]}) or True
        if path == "/api/nav/along":
            # POI wzdłuż trasy: zapisanej (id) albo świeżo policzonej (token + wariant)
            route = None
            if q.get("token"):
                plan = PLANS.get(q.get("token"))
                if not plan:
                    return h.send(410, {"error": "planowanie wygasło, policz jeszcze raz"}) or True
                route = next((r for r in plan[1] if r.get("variant") == q.get("variant")), None)
            elif q.get("id", "").isdigit():
                route = NAV.route(int(q["id"]))
            if not route:
                return h.send(404, {"error": "brak trasy"}) or True
            kinds = {int(k) for k in q.get("kinds", "").split(",") if k.strip().isdigit()} or {ntt.P_FUEL}
            max_m = min(5000.0, max(200.0, SRV.num(q.get("max")) or 2000.0))
            if q.get("ciekawe"):
                # 1.6.2: paczka „Ciekawe miejsca” (Wikipedia) z serwera map; nie wymaga mapy ekranu w dodatku
                pts = NAV.ciekawe_along(route, max_m)
                return h.send(200, {"points": pts or [], "no_pack": pts is None}) or True
            if not NAV.map.available():
                return h.send(200, {"points": [], "no_map": True}) or True
            return h.send(200, {"points": NAV.along_route(route, kinds, max_m)}) or True
        if path == "/api/nav/resolve":
            place = fav_place((q.get("text") or "")[:60]) or NAV.resolve_place((q.get("text") or "")[:500])
            if not place:
                return h.send(404, {"error": "nie rozpoznałem miejsca"}) or True
            return h.send(200, {"place": place}) or True
        if path == "/api/nav/settings":
            s = NAV.settings()
            s["tomtom_key"] = bool(s["tomtom_key"])
            s["here_key"] = bool(s.get("here_key"))
            s["google_key"] = bool(s["google_key"])
            s["google_usage"] = NAV.google_usage()
            s["traffic_usage"] = NAV.traffic_usage()
            return h.send(200, s) or True
        if path == "/api/nav/map":
            return h.send(200, NAV.map_status()) or True
        if path == "/api/nav/screen":
            return h.send(200, {"screen": NAV.screen_position()}) or True
        if path == "/api/nav/recent":
            return h.send(200, {"recent": recent(), "home": NAV.settings()["home"], "fav": NAV.settings()["fav"]}) or True
        if path == "/api/nav/plan":
            n = int(q.get("n", "0"))
            s = SRV.summary(n) or {}
            start = SRV.parse_time(s.get("start"))
            if start is None:
                return h.send(404, {"error": "brak jazdy"}) or True
            pts, _ = SRV.read_track(n)
            end = start + (pts[-1][5] or 0) if pts else start
            c = NAV.compliance([(p[0], p[1]) for p in pts], start, end) if pts else None
            if c:
                r = NAV.route(c["route"])
                if r:
                    c["pts"] = [[round(p[0], 5), round(p[1], 5)] for p in r["pts"][::4]]
            return h.send(200, {"plan": c}) or True
    except ValueError as e:
        return h.send(400, {"error": str(e)}) or True
    except Exception as e:
        SRV.log("nawigacja:", path, e)
        return h.send(502, {"error": str(e)}) or True
    return False


def page_post(h, path, q, body):
    if not path.startswith("/api/nav/"):
        return False
    try:
        j = json.loads(body or b"{}") if path != "/api/nav/gpx" else None
    except ValueError:
        return h.send(400, {"error": "zle dane"}) or True
    try:
        if path == "/api/nav/plan":
            pts = j.get("points") or []
            if not isinstance(pts, list) or not 1 <= len(pts) <= 30:
                return h.send(400, {"error": "podaj od 1 do 30 punktów"}) or True
            points = []
            for p in pts:
                lat, lon = SRV.num((p or {}).get("lat")), SRV.num((p or {}).get("lon"))
                if lat is None or lon is None:
                    return h.send(400, {"error": "zly punkt"}) or True
                points.append({"lat": lat, "lon": lon, "name": str(p.get("name") or "")[:40]})
            rt = SRV.num(j.get("round_trip_km"))
            if rt is not None and not 10 <= rt <= 1500:
                return h.send(400, {"error": "trasa okrężna 10–1500 km"}) or True
            rtm = SRV.num(j.get("round_trip_min"))
            if rtm is not None and not 15 <= rtm <= 720:
                return h.send(400, {"error": "trasa okrężna na czas: 15 min – 12 h"}) or True
            if rt and rtm:
                return h.send(400, {"error": "trasa okrężna: podaj km albo czas"}) or True
            skip = []
            for sp in (j.get("skip") or [])[:10]:
                lat, lon, r = SRV.num((sp or {}).get("lat")), SRV.num((sp or {}).get("lon")), SRV.num((sp or {}).get("r"))
                if lat is None or lon is None:
                    return h.send(400, {"error": "zly punkt do pominiecia"}) or True
                skip.append({"lat": lat, "lon": lon, "r": int(min(8000, max(200, r or 1000))),
                             "name": str(sp.get("name") or "")[:40]})
            if len(points) < 2 and not rt and not rtm:
                return h.send(400, {"error": "podaj cel"}) or True
            variants = nav.vnorm_list(j.get("variants")) or None
            avoid = j.get("avoid") if isinstance(j.get("avoid"), list) else None
            legs = j.get("legs")
            if legs is not None:
                names = [x for x, _ in nav.VARIANTS]
                if not isinstance(legs, list) or len(legs) != len(points) - 1 or any(nav.vnorm(v) not in names for v in legs):
                    return h.send(400, {"error": "zły wariant odcinka"}) or True
                legs = [nav.vnorm(v) for v in legs]
                if len(set(legs)) < 2:
                    legs = None  # wszystkie odcinki tak samo = zwykły wariant
            routes, errors = NAV.plan(points, variants, avoid, str(j.get("name") or "")[:40], rt, SRV.num(j.get("heading")),
                                      with_weather=bool(j.get("weather", True)), legs=legs, skip=skip,
                                      round_trip_min=rtm)
            token = secrets.token_hex(8)
            PLANS[token] = (time.time(), routes)
            for k in [k for k, v in PLANS.items() if time.time() - v[0] > 3600]:
                PLANS.pop(k, None)
            return h.send(200, {"token": token, "routes": [route_summary(r) for r in routes], "errors": errors}) or True
        if path == "/api/nav/demo":
            rid = NAV.store_route(demo_route(), make_current=bool(j.get("current")))
            return h.send(200, {"id": rid}) or True
        if path == "/api/nav/send":
            plan = PLANS.get(j.get("token") or "")
            if not plan:
                return h.send(410, {"error": "planowanie wygasło, policz jeszcze raz"}) or True
            v = j.get("variant")
            route = next((r for r in plan[1] if r.get("variant") == v), plan[1][0] if plan[1] else None)
            if not route:
                return h.send(404, {"error": "brak wariantu"}) or True
            route = json.loads(json.dumps(route))
            if j.get("name"):
                route["name"] = str(j["name"])[:40]
            to = dev_of({"dev": j.get("to")})
            # 1.8.0: z „to” trasa idzie jako przesyłka do jednego urządzenia i nie staje się „bieżącą trasą” dla wszystkich
            cur = bool(j.get("current", True)) and not to
            rid = NAV.store_route(route, cur, zapisana=True)   # 1.7.12: zapis z planera
            if cur:
                NAV.note_current(rid)
            try:
                p1_saved(rid, to)
                if to and not przesylka_put(to, rid):
                    return h.send(404, {"error": "nie znam tego urządzenia", "id": rid}) or True
            except (WireError, Invalid, Conflict, OSError, ValueError, KeyError) as e:
                return p1_partial(h, rid, e)
            for p in (route.get("points") or [])[1:]:
                add_recent(p)
            return h.send(200, {"id": rid, "route": route_summary(route, False)}) or True
        if path == "/api/nav/gpx":
            if not body:
                return h.send(400, {"error": "brak pliku"}) or True
            route = NAV.route_from_gpx(body, q.get("name", ""))
            rid = NAV.store_route(route, True, zapisana=True)   # 1.7.13: import GPX = zapisana (jak z planera)
            NAV.note_current(rid)
            try:
                p1_saved(rid)
            except (WireError, Invalid, Conflict, OSError, ValueError, KeyError) as e:
                return p1_partial(h, rid, e)
            return h.send(200, {"id": rid, "route": route_summary(route)}) or True
        if path == "/api/nav/current":
            rid = int(j.get("id") or 0) or None
            to = dev_of({"dev": j.get("to")})
            if to:      # 1.8.0: zapisana trasa do wybranego urządzenia
                try:
                    if not rid or not przesylka_put(to, rid):
                        return h.send(404, {"error": "nie znam tej trasy albo urządzenia"}) or True
                except WireError as e:
                    return h.send(e.status, {"ok": False, "code": e.code}) or True
                return h.send(200, {"ok": True, "to": to}) or True
            NAV.set_current(rid)
            NAV.note_current(rid)
            return h.send(200, {"ok": True, "current": rid}) or True
        if path == "/api/nav/library/archive":
            rid, version, archived = j.get("id"), j.get("version"), j.get("archived")
            meta = j.get("library_meta_version")      # new UI sends both CAS values; old payload stays valid
            if type(rid) is not int or rid <= 0 or type(version) is not int or type(archived) is not bool \
                    or (meta is not None and (type(meta) is not int or meta < 0)):
                return h.send(400, {"ok": False, "error": "nieprawidłowe dane archiwum"}) or True
            result = NAV.library_archive(rid, version, archived, meta)
            if result != "ok":
                return h.send(404 if result == "not_found" else 409,
                              {"ok": False, "code": result, "error": "Trasa zmieniła się lub jest powiązana z jazdą/przesyłką"}) or True
            return h.send(200, {"ok": True}) or True
        if path == "/api/nav/library/promote":
            # explicit "Zachowaj w Moich trasach": metadata only (library_user_saved), CAS on both versions
            rid, version, meta = j.get("id"), j.get("version"), j.get("library_meta_version")
            if type(rid) is not int or rid <= 0 or type(version) is not int or type(meta) is not int or meta < 0:
                return h.send(400, {"ok": False, "error": "nieprawidłowe dane zachowania"}) or True
            result = NAV.library_promote(rid, version, meta)
            if result != "ok":
                return h.send(404 if result == "not_found" else 409,
                              {"ok": False, "code": result, "error": "Trasa zmieniła się albo jest w archiwum"}) or True
            return h.send(200, {"ok": True}) or True
        if path == "/api/nav/delete":
            # Until the retention/reference audit is complete, no public legacy
            # endpoint may physically delete a route. Archived data is reversible.
            rid = j.get("id")
            if type(rid) is not int or rid <= 0:
                return h.send(400, {"ok": False, "code": "bad_id"}) or True
            with NAV.lock:
                idx = NAV.index()
                if not any(r["id"] == rid for r in idx["routes"]):
                    return h.send(404, {"ok": False, "code": "not_found"}) or True
                if lrs.protected(NAV.references(idx), rid) or any(
                        isinstance(x, dict) and x.get("rid") == rid
                        for x in NAV.state.get("current_history", [])):
                    return h.send(409, {"ok": False, "code": "referenced",
                                        "error": "Trasa jest powiązana z jazdą, historią, przesyłką albo ekranem"}) or True
                return h.send(409, {"ok": False, "code": "archive_required",
                                    "error": "Użyj odwracalnej archiwizacji; fizyczne usuwanie wstrzymane"}) or True
        if path == "/api/nav/settings":
            err = nav_settings_apply(j)
            if err:
                return h.send(400, {"error": err}) or True
            s = NAV.settings()
            s["tomtom_key"] = bool(s["tomtom_key"])
            s["here_key"] = bool(s.get("here_key"))
            s["google_key"] = bool(s["google_key"])
            s["google_usage"] = NAV.google_usage()
            s["traffic_usage"] = NAV.traffic_usage()
            return h.send(200, s) or True
        if path == "/api/nav/fuel_prices":
            return fuel_prices_reply(h, j)  # 1.5.34: ceny stacji też w panelu
        if path == "/api/nav/map/sync":
            return h.send(200, NAV.map_sync(force=bool(j.get("force")))) or True
        if path == "/api/nav/goto":
            r, place = goto(str(j.get("text") or ""), j.get("variant"), j.get("name"))
            return h.send(200, {"route": r, "place": place}) or True
        if path == "/api/nav/via":
            place = {"lat": SRV.num(j.get("lat")), "lon": SRV.num(j.get("lon")), "name": str(j.get("name") or "")[:30]}
            if place["lat"] is None or place["lon"] is None:
                return h.send(400, {"error": "zly punkt"}) or True
            fr = j.get("from") or {}
            pos = bike_position(SRV.num(fr.get("lat")), SRV.num(fr.get("lon")))
            if not pos:
                return h.send(400, {"error": "nie znam pozycji motocykla – włącz hotspot albo użyj pozycji telefonu"}) or True
            r = NAV.via_place(pos["lat"], pos["lon"], place)      # R8.2.1: history ref already written by the helper
            return h.send(200, {"route": route_summary(r, False), "pos": pos}) or True
        if path == "/api/nav/drive":
            if j.get("stop"):
                drive_stop("zakończone ręcznie")
                return h.send(200, {"drive": None}) or True
            d = drive_start(int(j.get("id") or 0))
            if j.get("check_now"):
                drive_check()
            return h.send(200, {"drive": drive(), "link": gpx_link(d["rids"][0]), "phone": phone_entity()}) or True
        if path == "/api/nav/fav":
            err = nav_settings_apply({"fav": j.get("fav")})
            if err:
                return h.send(400, {"error": err}) or True
            return h.send(200, {"fav": NAV.settings()["fav"]}) or True
        if path == "/api/nav/home":
            err = nav_settings_apply({"home": j.get("home")})
            if err:
                return h.send(400, {"error": err}) or True
            return h.send(200, {"home": NAV.settings()["home"]}) or True
    except nav.StaleRoute as e:
        return h.send(409, {"ok": False, "code": e.code, "error": str(e)}) or True
    except nav.RouteCapacity as e:
        return h.send(503, {"ok": False, "code": e.code, "error": str(e)}) or True
    except nav.RouteIdCollision as e:
        return h.send(409, {"ok": False, "code": "route_id_collision", "error": str(e)}) or True
    except ValueError as e:
        return h.send(400, {"error": str(e)}) or True
    except Exception as e:
        SRV.log("nawigacja:", path, e)
        return h.send(502, {"error": str(e)}) or True
    return False


# ---------------------------------------------------------------- ekran (port 8098)

SCREEN_KINDS = ("ekran", "ekran5")   # ekran 2,8" (1.x) i ekran 5" (2.x): osobne paczki


# ---- 1.8.0: urządzenia z Apex, przesyłka trasy do wybranego urządzenia i zgłoszenia jazdy (Adrian 30.11.2026)
# Zasada: o trasie decyduje Apex. Dodatek rozdziela trzy rzeczy, które wcześniej były jednym polem „current”:
# przesyłkę (trasa z planera do jednego urządzenia, proponowana raz), jazdę (urządzenie zgłasza, którą trasą jedzie)
# i bibliotekę zapisanych tras. Stare ekrany bez „dev” działają jak dotąd (pole „route” w ping).
DEV_RE = re.compile(r"[A-Za-z0-9_-]{4,40}")
DEV_ONLINE_S = 180      # urządzenie pyta co minutę; trzy minuty ciszy = wyłączone
JAZDA_CISZA_S = 600     # po 10 min bez zgłoszenia dodatek sam przestaje pilnować jazdy
PRZESYLKA_STANY = ("odebrana", "pominieta")
APEX_PTS_MAX = 20000


def dev_of(q):
    d = str((q or {}).get("dev") or "")
    return d if DEV_RE.fullmatch(d) else None


def dev_seen(dev, name=None, lat=None, lon=None):
    devs = dict(NAV.state.get("urzadzenia") or {})
    rec = dict(devs.get(dev) or {})
    rec["t"] = int(time.time())
    name = re.sub(r"[\x00-\x1f]", "", str(name or "")).strip()[:40]
    if name:
        rec["name"] = name
    rec.setdefault("name", "Apex")
    if lat is not None and lon is not None and (lat or lon):
        rec["lat"], rec["lon"] = lat, lon
    devs[dev] = rec
    if len(devs) > 12:      # stare, dawno niewidziane urządzenia wypadają
        for k in sorted(devs, key=lambda k: devs[k].get("t", 0))[:len(devs) - 12]:
            devs.pop(k, None)
    NAV.save_state(urzadzenia=devs)


def route_entry(rid):
    return next((r for r in NAV.index()["routes"] if r["id"] == rid), None)


def przesylka_put(dev, rid):
    """Trasa z planera dla jednego urządzenia. Nowsza zastępuje starszą; stan: czeka -> odebrana | pominieta."""
    if p1_bound(dev):
        P1.capture(rid, dev)  # exact saved revision + enqueue in one ledger transaction
        return True
    r = route_entry(rid)
    if not r or dev not in (NAV.state.get("urzadzenia") or {}):
        return False
    box = dict(NAV.state.get("przesylki") or {})
    box[dev] = {"rid": rid, "version": r.get("version") or 0, "name": r.get("name") or "", "t": int(time.time()), "stan": "czeka"}
    NAV.save_state(przesylki=box)
    return True


def przesylka_for(dev):
    if p1_bound(dev):
        return None  # never offer the same route through both channels
    p = (NAV.state.get("przesylki") or {}).get(dev)
    if not p or p.get("stan") != "czeka":
        return None
    r = route_entry(p["rid"])
    if not r:
        return None
    return {"id": r["id"], "version": r.get("version") or 0, "name": r.get("name") or "", "km": r.get("km") or 0}


def przesylka_ack(dev, rid, stan):
    if p1_bound(dev):
        return False
    box = dict(NAV.state.get("przesylki") or {})
    p = box.get(dev)
    if not p or p.get("rid") != rid or stan not in PRZESYLKA_STANY:
        return False
    box[dev] = dict(p, stan=stan, t_stan=int(time.time()))
    NAV.save_state(przesylki=box)
    return True


def jazda(dev, now=None):
    """Bieżąca jazda urządzenia albo None (koniec, albo 10 min ciszy)."""
    j = (NAV.state.get("jazdy") or {}).get(dev)
    if not j or (now or time.time()) - j.get("t", 0) > JAZDA_CISZA_S:
        return None
    return j


def jazda_set(dev, rid=None, zrodlo="", lat=None, lon=None):
    # D5/P1: a route used in a ride is evidence, not an expendable preview.
    # Keep both the JSON and NTR until classified retention has been approved.
    # The legacy channel cannot mutate a bound v2 session.
    with NAV.lock:
        if p1_bound(dev):
            return
        rides = dict(NAV.state.get("jazdy") or {})
        old = rides.get(dev)
        if rid is None:
            rides.pop(dev, None)
        else:
            rides[dev] = {"rid": rid, "zrodlo": str(zrodlo or "")[:16], "t": int(time.time()), "lat": lat, "lon": lon,
                          "od": old["od"] if old and old.get("rid") == rid else int(time.time())}
        NAV.save_state(jazdy=rides)
        if rid is not None and (not old or old.get("rid") != rid):
            NAV.note_current(rid)


def devices(now=None):
    now = now or time.time()
    box = NAV.state.get("przesylki") or {}
    out = []
    for dev, rec in (NAV.state.get("urzadzenia") or {}).items():
        p, j = box.get(dev), jazda(dev, now)
        je = route_entry(j["rid"]) if j else None
        out.append({"id": dev, "name": rec.get("name") or "Apex", "t": rec.get("t") or 0,
                    "online": now - (rec.get("t") or 0) < DEV_ONLINE_S,
                    "przesylka": {"rid": p["rid"], "name": p.get("name") or "", "stan": p["stan"], "t": p.get("t") or 0} if p else None,
                    "jazda": {"rid": j["rid"], "name": (je or {}).get("name") or "", "zrodlo": j.get("zrodlo") or "", "od": j.get("od") or 0} if j else None})
    return sorted(out, key=lambda d: -d["t"])


def screen_kind(q):
    k = (q.get("k") or "").strip()
    return k if k in SCREEN_KINDS else "ekran"


def screen_kind_of(fw):
    """Paczka dla ekranu o zgłoszonej wersji: 2.x = ekran 5", 1.x = 2,8" (od 1.5.35 bez paczki w dodatku).
    Ekran nieznany = ekran 5" (jedyny na motocyklu)."""
    try:
        return "ekran5" if int(str(fw or "").split(".")[0]) >= 2 else "ekran"
    except ValueError:
        return "ekran5"


def screen_firmware_offer(kind="ekran"):
    if SRV is None:  # nawigacja jeszcze nie wystartowała
        return None
    kind = kind if kind in SCREEN_KINDS else "ekran"
    j = SRV.read_json(os.path.join(SRV.FIRMWARE, kind + ".json"), {})
    path = os.path.join(SRV.FIRMWARE, kind + ".bin")
    if not j.get("version") or not os.path.exists(path):
        return None
    return {"version": j["version"], "size": os.path.getsize(path), "path": path}


# ---------------------------------------------------------------- dom dla ekranu 5" (brama, garaż, trasy)

HOME_STATES = {
    "gate": {"open": "otwarta", "closed": "zamknięta", "opening": "otwiera się", "closing": "zamyka się",
             "on": "otwarta", "off": "zamknięta", "unlocked": "otwarta", "locked": "zamknięta"},
    "garage": {"open": "otwarty", "closed": "zamknięty", "opening": "otwiera się", "closing": "zamyka się",
               "on": "otwarty", "off": "zamknięty", "unlocked": "otwarty", "locked": "zamknięty"},
}


def home_entity(which):
    return NAV.settings()["gate_entity" if which == "gate" else "garage_entity"]


def home_state(which):
    """{"state": "zamknięta", "open": False} albo None, gdy encji nie ustawiono."""
    ent = home_entity(which)
    if not ent:
        return None
    try:
        st = SRV.ha_call("GET", "/core/api/states/" + ent, timeout=5) or {}
    except Exception as e:
        SRV.log("brama/garaż: stan", ent, e)
        st = {}
    raw = str(st.get("state") or "")
    if ent.startswith("button."):
        return {"state": "przycisk", "open": False}
    if not raw or raw in ("unknown", "unavailable"):
        return {"state": "stan nieznany", "open": False}
    return {"state": HOME_STATES[which].get(raw, raw)[:20], "open": raw in ("open", "opening", "on", "unlocked")}


def screen_offline_settings(s):
    return {"variant": s["go_variant"], "avoid": NAV.avoid_default(s), "curvy": s["curvy"],
            "fav": [{"name": f.get("name") or "", "lat": f["lat"], "lon": f["lon"]} for f in s["fav"]
                    if isinstance(f.get("lat"), (int, float)) and isinstance(f.get("lon"), (int, float))]}


def screen_home():
    s = NAV.settings()
    home = s["home"]
    if not home and not (s["gate_entity"] or s["garage_entity"]):
        return None
    out = {"lat": home["lat"], "lon": home["lon"], "name": home.get("name") or "Dom"} if home else {}
    for w in ("gate", "garage"):
        st = home_state(w)
        if st:
            out[w] = st
    return out


def home_press(which):
    """Jak pilot: brama w ruchu = stop, inaczej otwórz/zamknij (cover), naciśnij (button),
    przełącz (switch), otwórz/zamknij (lock)."""
    ent = home_entity(which)
    if not ent:
        raise ValueError("bramy/garażu nie ustawiono w dodatku")
    dom = ent.split(".", 1)[0]
    raw = ""
    if dom in ("cover", "lock"):
        raw = str((SRV.ha_call("GET", "/core/api/states/" + ent, timeout=5) or {}).get("state") or "")
    if dom == "cover":
        svc = "stop_cover" if raw in ("opening", "closing") else "toggle"
    elif dom == "button":
        svc = "press"
    elif dom == "switch":
        svc = "toggle"
    else:
        svc = "lock" if raw == "unlocked" else "unlock"
    SRV.ha_call("POST", "/core/api/services/%s/%s" % (dom, svc), {"entity_id": ent})
    SRV.log("Ekran:", "brama" if which == "gate" else "garaż", dom + "." + svc)
    return {"ok": True, "service": dom + "." + svc, "home": screen_home()}


WX_HERE_BUSY = set()


def weather_here(lat, lon, hours=4):
    """1.5.46 (ekran 2.7.0, pkt 16): pogoda w miejscu ekranu na teraz i kolejne godziny, do pustego panelu bez trasy.
    Tylko z pamięci (ping nie czeka na Open-Meteo): brak w pamięci = pobranie w tle, odpowiedź przy następnym pingu."""
    if not SRV.weather_on():
        return None
    key = (round(lat, 1), round(lon, 1))
    with nav.WX_LOCK:
        hit = key in nav.WX_CACHE and time.time() - nav.WX_CACHE[key][0] <= nav.WX_TTL
    pts = [(lat, lon)] * (hours + 1)
    times = [h * 3600 for h in range(hours + 1)]
    if hit:
        try:
            return [{"t": w["t"], "temp": w["temp"], "rain_prob": w["rain_prob"], "code": w["code"], "wind": w["wind"]}
                    for w in NAV.weather_along(pts, None, times)]
        except Exception as e:  # noqa: BLE001 – pogoda nie może zepsuć pingu
            SRV.log("pogoda tutaj:", e)
            return None
    with nav.WX_LOCK:
        if key in WX_HERE_BUSY:
            return None
        WX_HERE_BUSY.add(key)

    def fetch():
        try:
            NAV.weather_along(pts, None, times)
        except Exception as e:  # noqa: BLE001
            SRV.log("pogoda tutaj (pobranie):", e)
        finally:
            with nav.WX_LOCK:
                WX_HERE_BUSY.discard(key)
    threading.Thread(target=fetch, daemon=True).start()
    return None


def calendar_next(ent, n=3, now=None):
    """Najbliższe wydarzenia z kalendarza HA (3 dni), po polsku: [{"when": "dziś 14:00", "title": ...}]."""
    import datetime
    now = now or time.time()
    try:
        start = datetime.datetime.fromtimestamp(now, datetime.timezone.utc)
        end = start + datetime.timedelta(days=3)
        q = urllib.parse.urlencode({"start": start.isoformat().replace("+00:00", "Z"),
                                    "end": end.isoformat().replace("+00:00", "Z")})
        ev = SRV.ha_call("GET", "/core/api/calendars/%s?%s" % (ent, q), timeout=5) or []
    except Exception as e:
        SRV.log("kalendarz:", ent, e)
        return []
    items = []
    for e in ev if isinstance(ev, list) else []:
        st = e.get("start") or {}
        title = str(e.get("summary") or "")[:40]
        if not title:
            continue
        if st.get("dateTime"):
            t = nav.parse_iso(st["dateTime"])
            if t is None:
                continue
            items.append((t, calendar_when(t, now, True), title))
        elif st.get("date"):
            t = nav.parse_iso(st["date"] + "T00:00:00" + time.strftime("%z", time.localtime(now))[:3] + ":" + time.strftime("%z", time.localtime(now))[3:])
            if t is None:
                continue
            items.append((t, calendar_when(t, now, False), title))
    items.sort()
    return [{"when": w, "title": t} for _, w, t in items[:n]]


def calendar_when(t, now, with_time):
    """„dziś 14:00”, „jutro 9:00”, „pt 9:00” (czas lokalny HA)."""
    lt, ln = time.localtime(t), time.localtime(now)
    day = (lt.tm_year, lt.tm_yday)
    today = (ln.tm_year, ln.tm_yday)
    lt_tomorrow = time.localtime(now + 86400)
    if day == today:
        d = "dziś"
    elif day == (lt_tomorrow.tm_year, lt_tomorrow.tm_yday):
        d = "jutro"
    else:
        d = ("pn", "wt", "śr", "cz", "pt", "sb", "nd")[lt.tm_wday]
    return d + (" %d:%02d" % (lt.tm_hour, lt.tm_min) if with_time else "")


# 1.5.40 (ekran 2.2.1, Adrian 8.11: "online = widzi Wi-Fi, ma połączenie z dodatkiem i z silnikiem tras"):
# whether the route engine answers /health, checked in the background at most once a minute so the
# ping of the screen never waits for it (the engine may stand during the nightly map rebuild)
_ENGINE = {"ok": None, "at": 0.0, "busy": False}
ENGINE_CHECK_S = 60


def engine_status():
    url = NAV.settings()["engine_url"]
    if not url:
        return False
    now = time.time()
    if not _ENGINE["busy"] and now - _ENGINE["at"] > ENGINE_CHECK_S:
        _ENGINE["busy"] = True

        def check():
            try:
                _ENGINE["ok"] = SRV.engine_alive(url)
            finally:
                _ENGINE["at"] = time.time()
                _ENGINE["busy"] = False
        threading.Thread(target=check, daemon=True).start()
    return _ENGINE["ok"]


def screen_routes(idx, n=8):
    """Picker: current route first; otherwise explicitly saved, non-archived.

    Old ambiguous entries remain accessible for review in the HA library. Keep
    the current route even when technical or archived: the picker is not a
    retention operation and must not strand the active legacy screen.
    """
    rs = sorted(idx.get("routes") or [], key=lambda r: (-(r.get("created") or 0), -r["id"]))
    cur = idx.get("current")
    rs = [r for r in rs if r["id"] == cur] + [r for r in rs if r["id"] != cur
           and nav.effective_saved(r) and r.get("library_archived") is not True]
    return [{"id": r["id"], "version": r.get("version") or 0, "name": (r.get("name") or "")[:40], "km": r.get("km") or 0,
             "fav": bool(r.get("fav")), "zapisana": nav.effective_saved(r)} for r in rs[:n]]


def apex_proxy(h, name):
    """Apex 0.2: paczka mapy aplikacji na Androida z kontenera nawigacji (www/apex, buduje apex-paczka.sh).
    manifest.json: {bytes, sha256, built}; map.zip przesyłany kawałkami, bez trzymania w pamięci dodatku."""
    import urllib.request
    base = NAV.settings().get("map_url")
    if not base:
        return h.send(404, {"ok": False, "error": "brak kontenera mapy"})
    try:
        r = urllib.request.urlopen("%s/apex/%s" % (base.rstrip("/"), name), timeout=15)
    except urllib.error.HTTPError as e:
        return h.send(404 if e.code == 404 else 502, {"ok": False, "error": "paczka Apex niegotowa (MAPA_APEX=1 w obszar.env i przebudowa)"})
    except Exception:
        return h.send(502, {"ok": False, "error": "kontener mapy nie odpowiada"})
    with r:
        if name == "manifest.json":
            return h.send(200, json.loads(r.read(65536)))
        size = int(r.headers.get("Content-Length") or 0)
        start = 0
        rng = (h.headers.get("Range") or "").strip()
        if rng:
            import re
            m = re.fullmatch(r"bytes=(\d+)-", rng)
            if not m or int(m.group(1)) >= size > 0:
                h.send_response(416)
                h.send_header("Content-Range", "bytes */%d" % size)
                h.send_header("Content-Length", "0")
                h.end_headers()
                return True
            start = int(m.group(1))
        if start:
            h.send_response(206)
            h.send_header("Content-Range", "bytes %d-%d/%d" % (start, size - 1, size))
        else:
            h.send_response(200)
        h.send_header("Content-Type", "application/zip")
        h.send_header("Content-Length", str(size - start))
        h.send_header("Accept-Ranges", "bytes")
        h.send_header("Cache-Control", "no-store")
        h.end_headers()
        if h.command == "HEAD":
            return True
        skip = start
        while skip:
            skipped = r.read(min(skip, 262144))
            if not skipped:
                return True
            skip -= len(skipped)
        while True:
            chunk = r.read(262144)
            if not chunk:
                break
            h.wfile.write(chunk)
    return True


def lan_only(h):
    """Zapytanie z sieci domowej, nie przez tunel: adres prywatny i brak nagłówków pośrednika."""
    import ipaddress
    if any(h.headers.get(x) for x in ("CF-Connecting-IP", "CF-Ray", "X-Forwarded-For", "X-Real-IP")):
        return False
    try:
        return ipaddress.ip_address(h.client_address[0]).is_private
    except ValueError:
        return False


# ---------------------------------------------------------------- klucze kolegów (1.7.11)
# Każdy kolega Apex ma OSOBNY klucz do tras online (wydawany ze Stacji razem z kodem, odwoływany ze Stacji), a nie wspólny klucz ekranu.
# Taki klucz tylko LICZY trasy: nic nie zapisuje we wspólnym stanie (lista tras, trasa bieżąca, ostatnie miejsca, pozycja ekranu, ustawienia,
# ulubione, dziennik), nie widzi tras ani pozycji Adriana i nie używa jego ulubionych ani domu jako startu. Dozwolone: ping, szukanie miejsc
# (bez ulubionych), goto i loop (trasa w odpowiedzi, bez zapisu) i pogoda dla podanych punktów. Zarządza nimi tylko klucz ekranu z sieci domowej.
KOLEGA_NA_MINUTE = 40            # limit zapytań na klucz kolegi (chroni klucze TomTom/HERE Adriana i silnik tras)
_kolegi_lock = threading.Lock()
_kolegi_okno = {}                # id -> [czasy zapytań z ostatniej minuty]
_kolegi_stat = {}                # id -> {"zapytan": n, "ostatnio": t} (w pamięci; plik zapisuje się tylko przy dodaniu i odwołaniu)


def _kolegi_plik():
    return os.path.join(NAV.dir, "klucze-kolegow.json")


def kolegi_czytaj():
    try:
        with open(_kolegi_plik(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def kolegi_zapisz(lista):
    tmp = _kolegi_plik() + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(lista, f, ensure_ascii=False)
    os.replace(tmp, _kolegi_plik())


def kolega_z_klucza(h, q):
    """Rekord kolegi (nieodwołany) dla klucza z nagłówka X-Klucz albo ?klucz=, inaczej None. W pliku są tylko skróty SHA-256."""
    import hashlib
    import hmac
    got = [x for x in ((h.headers.get("X-Klucz") or "").strip(), (q.get("klucz") or "").strip()) if x]
    if not got:
        return None
    sk = [hashlib.sha256(g.encode()).hexdigest() for g in got]
    for k in kolegi_czytaj():
        if k.get("odwolany") or not isinstance(k.get("hash"), str):
            continue
        if any(hmac.compare_digest(x, k["hash"]) for x in sk):
            return k
    return None


def screen_rola(h, q):
    """„admin” (klucz ekranu), rekord kolegi albo None."""
    if screen_authorized(h, q):
        return "admin"
    return kolega_z_klucza(h, q)


def kolega_limit(rec):
    teraz = time.time()
    with _kolegi_lock:
        okno = [t for t in _kolegi_okno.get(rec["id"], []) if teraz - t < 60]
        if len(okno) >= KOLEGA_NA_MINUTE:
            _kolegi_okno[rec["id"]] = okno
            return False
        okno.append(teraz)
        _kolegi_okno[rec["id"]] = okno
        st = _kolegi_stat.setdefault(rec["id"], {"zapytan": 0, "ostatnio": 0})
        st["zapytan"] += 1
        st["ostatnio"] = int(teraz)
    return True


def kolegi_zarzadzanie(h, path, j=None):
    """Zarządzanie kluczami kolegów (tylko klucz ekranu z sieci domowej, czyli Stacja): True, gdy obsłużono."""
    if path not in ("/api/nav/kolegi", "/api/nav/kolega-dodaj", "/api/nav/kolega-odwolaj"):
        return False
    if not lan_only(h):
        return h.send(403, {"ok": False, "error": "tylko z sieci domowej"}) or True
    with _kolegi_lock:
        lista = kolegi_czytaj()
        if path == "/api/nav/kolegi":
            out = []
            for k in lista:
                st = _kolegi_stat.get(k["id"], {})
                out.append({"id": k["id"], "imie": k.get("imie", ""), "utworzony": k.get("utworzony"), "odwolany": bool(k.get("odwolany")),
                            "zapytan": st.get("zapytan", 0), "ostatnio": st.get("ostatnio", 0)})
            return h.send(200, {"ok": True, "kolegi": out}) or True
        j = j if isinstance(j, dict) else {}
        kid = str(j.get("id") or "")
        if not re.fullmatch(r"[0-9a-f]{8,32}", kid):
            return h.send(400, {"ok": False, "error": "zle id"}) or True
        if path == "/api/nav/kolega-dodaj":
            hs = str(j.get("hash") or "")
            if not re.fullmatch(r"[0-9a-f]{64}", hs):
                return h.send(400, {"ok": False, "error": "zly skrot"}) or True
            if any(k["id"] == kid for k in lista):
                return h.send(409, {"ok": False, "error": "id już jest"}) or True
            if sum(1 for k in lista if not k.get("odwolany")) >= 50:
                return h.send(409, {"ok": False, "error": "za dużo aktywnych kolegów (50)"}) or True
            lista.append({"id": kid, "hash": hs, "imie": str(j.get("imie") or "")[:40], "utworzony": time.strftime("%Y-%m-%d %H:%M:%S"), "odwolany": False})
            kolegi_zapisz(lista)
            SRV.log("klucz kolegi dodany:", kid, str(j.get("imie") or "")[:40])
            return h.send(200, {"ok": True}) or True
        for k in lista:                                   # kolega-odwolaj (idempotentne)
            if k["id"] == kid:
                k["odwolany"] = True
                kolegi_zapisz(lista)
                SRV.log("klucz kolegi odwołany:", kid, k.get("imie", ""))
                return h.send(200, {"ok": True, "imie": k.get("imie", "")}) or True
        return h.send(404, {"ok": False, "error": "nie ma takiego klucza"}) or True


def goto_kolega(j):
    """goto dla klucza kolegi: tylko liczy. Start TYLKO z żądania (lat/lon albo start_lat/start_lon), nigdy z pozycji ani domu Adriana;
    cel z tekstu/linku albo dest_lat/dest_lon (bez ulubionych Adriana); nic nie trafia do listy tras, bieżącej, ostatnich ani pozycji ekranu."""
    dest = None
    dlat, dlon = SRV.num(j.get("dest_lat")), SRV.num(j.get("dest_lon"))
    if dlat is not None and dlon is not None:
        dest = {"lat": dlat, "lon": dlon, "name": str(j.get("dest_name") or "")[:40]}
    place = dest or NAV.resolve_place(str(j.get("text") or ""))
    if not place:
        raise ValueError("nie rozpoznałem miejsca w: %s" % str(j.get("text") or "")[:60])
    slat, slon = SRV.num(j.get("start_lat")), SRV.num(j.get("start_lon"))
    if slat is None or slon is None:
        slat, slon = SRV.num(j.get("lat")), SRV.num(j.get("lon"))
    if slat is None or slon is None or not (slat or slon):
        raise ValueError("podaj start (lat, lon)")
    start = {"lat": slat, "lon": slon, "name": str(j.get("start_name") or "start")[:40]}
    s = NAV.settings()
    mid = []
    for p in (j.get("via") if isinstance(j.get("via"), list) else [])[:8]:
        if isinstance(p, list) and len(p) >= 2 and SRV.num(p[0]) is not None and SRV.num(p[1]) is not None:
            mid.append({"lat": SRV.num(p[0]), "lon": SRV.num(p[1]), "name": str(p[2])[:40] if len(p) > 2 else ""})
    names = [k for k, _ in nav.VARIANTS]
    v = nav.vnorm(j.get("variant")) if nav.vnorm(j.get("variant")) in names else s["go_variant"]
    av = [a for a in j["avoid"] if a in graf.AVOID] if isinstance(j.get("avoid"), list) else NAV.avoid_default(s)
    stops = [start] + mid + [{"lat": place["lat"], "lon": place["lon"], "name": place["name"]}]
    leg_names = [nav.vnorm(x) for x in (j.get("legs") or []) if nav.vnorm(x) in names] if isinstance(j.get("legs"), list) else []
    if leg_names and len(leg_names) == len(stops) - 1:
        v = nav.MIX[0]
    else:
        leg_names = None
    blocks = [(SRV.num(b[0]), SRV.num(b[1])) for b in (j.get("blocks") or [])[:32]
              if isinstance(b, list) and len(b) >= 2 and SRV.num(b[0]) is not None and SRV.num(b[1]) is not None]
    routes, errors = NAV.plan(stops, [v], av, str(j.get("name") or ("→ " + (place["name"] or "cel")))[:40], with_weather=False,
                              levels=nav.Nav.avoid_levels(j.get("avoid_lvl")), legs=leg_names, blocks=blocks)
    if not routes:
        raise ValueError(errors.get(v) or "silnik tras nie odpowiedział")
    return route_summary(routes[0], True, True), place


def loop_kolega(j):
    lat, lon = SRV.num(j.get("lat")), SRV.num(j.get("lon"))
    if lat is None or lon is None:
        raise ValueError("brak pozycji")
    km, mins = SRV.num(j.get("km")), SRV.num(j.get("min"))
    if bool(km) == bool(mins):
        raise ValueError("podaj dystans albo czas")
    if km is not None and not 10 <= km <= 600:
        raise ValueError("dystans pętli 10–600 km")
    if mins is not None and not 30 <= mins <= 480:
        raise ValueError("czas pętli 30 min – 8 h")
    names = [x for x, _ in nav.VARIANTS]
    # pętla: charaktery kręto i bardzo kręto; wycofane „lekko” w variants ignorujemy (nie zamieniamy na „szybko”)
    variants = nav.vnorm_list([x for x in (j.get("variants") or []) if x not in nav.VARIANT_ALIAS], names)[:3] or ["kreto", "bardzo"]
    av = [a for a in j["avoid"] if a in graf.AVOID] if isinstance(j.get("avoid"), list) else NAV.avoid_default(NAV.settings())
    routes, errors = NAV.plan([{"lat": lat, "lon": lon, "name": "Pętla"}], variants, av, "Pętla", km, SRV.num(j.get("heading")),
                              with_weather=False, round_trip_min=mins, levels=nav.Nav.avoid_levels(j.get("avoid_lvl")))
    return [dict(route_summary(r, True, True), variant=r.get("variant")) for r in routes], errors


def kolega_obsluz(h, metoda, path, q, body, rec):
    """Wszystko, co wolno kluczowi kolegi (patrz wyżej); reszta 403."""
    if not kolega_limit(rec):
        return h.send(429, {"ok": False, "error": "za dużo zapytań, poczekaj minutę"}) or True
    # 1.7.12: w logu tylko liczba zapytań (co 50.), bez ścieżki, współrzędnych, celów i trasy
    n = _kolegi_stat.get(rec["id"], {}).get("zapytan", 0)
    if n % 50 == 1:
        SRV.log("kolega %s: %d zapytań" % ((rec.get("imie") or rec["id"])[:20], n))
    try:
        if metoda == "GET" and path == "/api/nav/ping":
            return h.send(200, {"ok": True, "kolega": True, "limit_na_minute": KOLEGA_NA_MINUTE}) or True
        # 1.7.14: dane (tekst szukania, współrzędne, cele) tylko w treści POST, nie w adresie (adres trafia do logów pośredników, np. Cloudflare);
        # GET search i GET goto dla klucza kolegi są wyłączone (403 jak reszta)
        if metoda == "POST" and path in ("/api/nav/goto", "/api/nav/loop", "/api/nav/wx", "/api/nav/search"):
            try:
                j = json.loads(body or b"{}")
            except ValueError:
                return h.send(400, {"ok": False, "error": "zle dane"}) or True
            if not isinstance(j, dict):
                return h.send(400, {"ok": False, "error": "zle dane"}) or True
            if path == "/api/nav/search":
                qq = str(j.get("q") or "").strip()
                if len(qq) < 2:
                    return h.send(200, {"results": []}) or True
                res = NAV.search(qq[:100], SRV.num(j.get("lat")), SRV.num(j.get("lon")), 6)
                return h.send(200, {"results": [{"name": r["name"][:40], "label": r["label"][:80], "lat": r["lat"], "lon": r["lon"]}
                                                for r in res if r.get("lat") is not None]}) or True
            if path == "/api/nav/goto":
                r, place = goto_kolega(j)
                return h.send(200, {"ok": True, "route": r, "place": place, "zapisano": False}) or True
            if path == "/api/nav/loop":
                out, errors = loop_kolega(j)
                return h.send(200, {"ok": bool(out), "routes": out, "zapisano": False,
                                    "error": "" if out else "silnik tras nie policzył pętli"}) or True
            return wx_odpowiedz(h, j)
    except ValueError as e:
        return h.send(400, {"ok": False, "error": str(e)}) or True
    except Exception as e:  # noqa: BLE001
        SRV.log("nawigacja (kolega): błąd %s" % type(e).__name__)      # bez treści błędu: bywa w niej adres z współrzędnymi
        return h.send(502, {"ok": False, "error": str(e)}) or True
    return h.send(403, {"ok": False, "error": "klucz kolegi: tylko liczenie tras (goto, loop, szukanie, pogoda)"}) or True


def screen_authorized(h, q):
    """Ekran: własny klucz ekranu zawsze; klucz skrzynki tylko, dopóki nie włączono „tylko klucz ekranu”
    (ekrany sprzed 1.5.35 mają wpisany klucz skrzynki). Klucz w nagłówku X-Klucz albo ?klucz=."""
    import hmac
    got = [x for x in ((h.headers.get("X-Klucz") or "").strip(), (q.get("klucz") or "").strip()) if x]
    keys = [SRV.screen_key()]
    if not SRV.settings().get("screen_key_only"):
        keys.append(SRV.key())
    return any(hmac.compare_digest(g.encode(), k.encode()) for g in got for k in keys)


def skroty_kluczy():
    """SHA-256 kluczy, które przyjmuje ekran i Apex (tozsamosc.py): klucz ekranu, klucz skrzynki, dopóki wolno, i klucze kolegów.
    Krótkiego klucza wpisanego ręcznie nie ma na liście: z dowodu dałoby się go odgadnąć próbami."""
    import hashlib
    keys = [SRV.screen_key()] + ([] if SRV.settings().get("screen_key_only") else [SRV.key()])
    return [hashlib.sha256(k.encode()).hexdigest() for k in keys if len(k) >= 12] + \
        [k["hash"] for k in kolegi_czytaj() if not k.get("odwolany") and isinstance(k.get("hash"), str)]


def note_screen(h, q):
    lat, lon = SRV.num(q.get("lat")), SRV.num(q.get("lon"))
    extra = {}
    v = (q.get("v") or "").strip()
    if re.fullmatch(r"[0-9.]{1,16}", v):
        extra["fw"] = v
    b = SRV.num(q.get("bat"))
    if b is not None:
        extra["battery"] = int(b)
    if q.get("route"):
        extra["route"] = int(SRV.num(q.get("route")) or 0)
        extra["route_version"] = int(SRV.num(q.get("ver")) or 0)
    extra["map"] = (q.get("map") or "")[:16]
    mine = (NAV.map.manifest() or {}).get("built") or ""
    if extra["map"] and mine and extra["map"] > mine:   # 1.5.45: karta ekranu nowsza niż dodatek
        request_map_sync("ekran ma mapę z " + extra["map"])
    extra["ip"] = h.client_address[0]
    extra["via"] = h.source()
    if lat is not None and lon is not None and (lat or lon):
        NAV.screen_seen(lat, lon, SRV.num(q.get("speed")) or 0, SRV.num(q.get("hdg")) or 0, extra)
    else:
        st = dict(NAV.screen_position() or {})
        st.update(extra)
        st["t_seen"] = int(time.time())
        NAV.save_state(screen=st)


def screen_ping_readonly(h, path, q):
    """R8.2.1: ping for a Bearer device while v2 is deliberately disabled. Only the existing authorised READS of the
    legacy ping: no note_screen, no dev_seen, no parcel (`przesylka` None), no `dev`/`dn`/position handling, no token,
    no v2 data, no external request (engine state is the cached one). Explicit v2_status=disabled, capabilities []."""
    idx = NAV.index()
    cur = idx.get("current")
    route = None
    if cur:
        r = next((x for x in idx["routes"] if x["id"] == cur), None)
        if r:
            route = {"id": r["id"], "version": r["version"], "name": r["name"], "km": r["km"],
                     "zapisana": bool(r.get("zapisana"))}
    m = NAV.map.manifest() or {}
    s = NAV.settings()
    out = {"ok": True, "api": 2, "time": int(time.time()), "route": route, "przesylki": True, "przesylka": None,
           "map": {"built": m.get("built"), "files": len(m.get("files", [])), "bytes": m.get("bytes", 0)} if m else None,
           "settings": dict({k: s[k] for k in ("lean_popup_deg", "traffic_min", "offroute_m", "free_km")},
                            vehicle=s["vehicle"], **({"lean_popup_deg": 90} if s["vehicle"] == "auto" else {})),
           "traffic": bool(s["tomtom_key"] or s.get("here_key")),
           "fw": (screen_firmware_offer(screen_kind(q)) or {}).get("version") or "",
           "home": screen_home(), "routes": screen_routes(idx), "engine": _ENGINE["ok"],
           "v2_status": "disabled", "capabilities": []}
    if screen_kind(q) == "ekran5":
        out["offline"] = screen_offline_settings(s)
    return h.send(200, out) or True


def screen_get(h, path, q, p1_device=None):
    if not path.startswith("/api/nav/"):
        return False
    if path == "/api/nav/trasa.gpx":
        # link z powiadomienia (OsmAnd): podpis tylko dla tej trasy i wersji, bez klucza skrzynki
        import hmac
        rid = int(SRV.num(q.get("id")) or 0)
        r = NAV.route(rid) if rid > 0 else None
        if not r or not hmac.compare_digest(str(q.get("t") or ""), gpx_token(rid, r["version"])) \
                or str(q.get("v")) != str(r["version"]):
            return h.send(404, "trasa nieaktualna albo zły link", "text/plain") or True
        return h.send(200, nav.to_gpx(r, osmand=True).encode(), "application/gpx+xml",
                      {"Content-Disposition": gpx_disposition(r.get("name"))}) or True
    rola = screen_rola(h, q)
    if rola is None:
        SRV.log("Odrzucono ekran: zly klucz (", h.client_address[0], ")")
        return h.send(401, {"ok": False, "error": "zly klucz"}) or True
    if rola != "admin":                       # klucz kolegi: tylko liczenie (1.7.11)
        return kolega_obsluz(h, "GET", path, q, b"", rola)
    if kolegi_zarzadzanie(h, path):
        return True
    if path == "/api/nav/apex-para":
        # 1.7.6: Stacja Apex pobiera sama adres spoza domu i klucz TomTom (Adrian nie przekleja ich ręcznie).
        # Tylko z sieci domowej: przez Cloudflare (nagłówki CF/X-Forwarded) nie – klucz ekranu mają też koledzy.
        if not lan_only(h):
            return h.send(403, {"ok": False, "error": "tylko z sieci domowej"}) or True
        remote = (SRV.options().get("adres_spoza_domu") or "").strip().rstrip("/")
        # D6-1: w trybie zarządzanym (jeden budżet połączeń) klucze TomTom/HERE zostają w dodatku – Stacja i tablet
        # nie dostają ich, więc nie wołają dostawców bokiem; korki idą przez dodatek.
        zarz = NAV.traffic_managed()
        return h.send(200, {"ok": True, "adres_spoza_domu": remote,
                            "tomtom_key": "" if zarz else NAV.settings().get("tomtom_key") or "",
                            "here_key": "" if zarz else NAV.settings().get("here_key") or "",
                            "google_key": NAV.settings().get("google_key") or "",
                            "tryb_zarzadzany": zarz,
                            "zuzycie": NAV.traffic_usage()}) or True
    if path == "/api/nav/dziennik-ekranu":
        # 1.6.1: odczyt kopii dzienników z karty ekranu (ogon pliku) – bez wyjmowania karty
        name = str(q.get("plik") or "")
        d = os.path.join(NAV.dir, "dziennik-ekranu")
        if not name:
            out = {}
            for n in SCREEN_LOGS:
                p = os.path.join(d, n)
                if os.path.exists(p):
                    out[n] = {"bytes": os.path.getsize(p), "t": int(os.path.getmtime(p))}
            return h.send(200, {"ok": True, "pliki": out}) or True
        if name not in SCREEN_LOGS:
            return h.send(400, {"ok": False, "error": "zly plik"}) or True
        kb = max(1, min(int(SRV.num(q.get("kb")) or 64), 1024))
        p = os.path.join(d, name)
        if not os.path.exists(p):
            return h.send(404, {"ok": False, "error": "brak pliku"}) or True
        size = os.path.getsize(p)
        with open(p, "rb") as f:
            f.seek(max(0, size - kb * 1024))
            data = f.read()
        return h.send(200, data, "text/plain; charset=utf-8") or True
    try:
        if path == "/api/nav/ping":
            note_screen(h, q)
            idx = NAV.index()
            cur = idx.get("current")
            route = None
            if cur:
                r = next((x for x in idx["routes"] if x["id"] == cur), None)
                if r:
                    route = {"id": r["id"], "version": r["version"], "name": r["name"], "km": r["km"],
                             "zapisana": bool(r.get("zapisana"))}
            m = NAV.map.manifest() or {}
            s = NAV.settings()
            # api 2 (1.5.50): /api/nav/alts, /api/nav/wx i goto z punktami po drodze, startem i siłami unikania –
            # ekran pyta o nie tylko dodatek, który je zna
            dev = dev_of(q)
            if dev and p1_device is None:
                with NAV.lock:
                    v2_id = p1_is_v2_device(dev)       # a v2/test device id is never registered as a legacy device
                    if not v2_id:
                        dev_seen(dev, q.get("dn"), SRV.num(q.get("lat")), SRV.num(q.get("lon")))
            elif dev:
                dev_seen(dev, q.get("dn"), SRV.num(q.get("lat")), SRV.num(q.get("lon")))
            out = {"ok": True, "api": 2, "time": int(time.time()), "route": route,
                   # 1.8.0: Apex z „dev” dostaje tylko przesyłkę skierowaną do niego; „route” zostaje dla starych ekranów
                   "przesylki": True, "przesylka": przesylka_for(dev) if dev else None,
                   "map": {"built": m.get("built"), "files": len(m.get("files", [])), "bytes": m.get("bytes", 0)} if m else None,
                   "settings": dict({k: s[k] for k in ("lean_popup_deg", "traffic_min", "offroute_m", "free_km")},
                                    # w samochodzie bez „wyniku zakrętu” (pochył auta nic nie znaczy)
                                    vehicle=s["vehicle"], **({"lean_popup_deg": 90} if s["vehicle"] == "auto" else {})),
                   "traffic": bool(s["tomtom_key"] or s.get("here_key")),
                   "fw": (screen_firmware_offer(screen_kind(q)) or {}).get("version") or "",
                   # ekran 5": dom (brama, garaż) i trasy do wyboru na postoju
                   "home": screen_home(), "routes": screen_routes(idx),
                   # 1.5.40: the route engine answers (None = not checked yet)
                   "engine": engine_status()}
            if p1_device is not None:
                out["capabilities"] = P1.service.capabilities(p1_device)
                out["przesylka"] = None
            elif dev and legacy_session_enabled():
                # R8.2: announced only to the authorised legacy ping, only when the flag is on and v2 does not own `dev`
                try:
                    with NAV.lock:
                        owned = p1_blocked(dev)
                except WireError:
                    owned = True
                if not owned:
                    out["capabilities"] = [lrs.CAPABILITY]
            # 1.5.23: kalendarz domu na postoju (3 najbliższe wydarzenia)
            if s["calendar_entity"]:
                out["calendar"] = calendar_next(s["calendar_entity"])
            lat, lon = SRV.num(q.get("lat")), SRV.num(q.get("lon"))
            if screen_kind(q) == "ekran5":
                # nawigacja offline na ekranie: te same suwaki wariantów i omijanie co w planerze
                out["offline"] = screen_offline_settings(s)
                if lat is not None and lon is not None and (lat or lon):
                    wx = weather_here(lat, lon)
                    if wx:
                        out["wx_here"] = wx
            if route and lat is not None and (s["tomtom_key"] or s.get("here_key")) and q.get("traffic") == "1":
                try:
                    out["traffic_now"] = NAV.traffic(route["id"], lat, lon)
                except Exception as e:
                    SRV.log("korki nieudane:", e)
            return h.send(200, out) or True
        if path in ("/api/nav/route.ntr", "/api/nav/route.json"):
            rid = int(SRV.num(q.get("id")) or 0)
            p = NAV.route_path(rid, path.rsplit(".", 1)[1])
            if rid <= 0 or not os.path.exists(p):
                return h.send(404, {"ok": False, "error": "brak trasy"}) or True
            return h.send_path(p, "application/octet-stream" if p.endswith(".ntr") else "application/json") or True
        if path in ("/api/nav/apex/manifest.json", "/api/nav/apex/map.zip"):
            return apex_proxy(h, path.rsplit("/", 1)[1]) or True
        if path == "/api/nav/mapa/manifest.json":
            m = NAV.screen_manifest()
            if not m:
                return h.send(404, {"ok": False, "error": "brak mapy"}) or True
            return h.send(200, m) or True
        if path.startswith("/api/nav/mapa/") and path[-7:] in (".ntt.gz", ".ntg.gz", ".nta.gz", ".ntn.gz", ".nth.gz"):
            p = NAV.map_gz(path.rsplit("/", 1)[1][:-3])
            if not p:
                return h.send(404, {"ok": False, "error": "brak pliku"}) or True
            return h.send_path(p, "application/gzip") or True
        if path.startswith("/api/nav/mapa/"):
            p = NAV.map_file(path.rsplit("/", 1)[1])
            if not p:
                return h.send(404, {"ok": False, "error": "brak pliku"}) or True
            return h.send_path(p, "application/octet-stream") or True
        if path == "/api/nav/search":
            # ekran 5" przez hotspot: szukanie celu w internecie (adresy, firmy, miejsca) i w ulubionych
            qq = (q.get("q") or "").strip()
            if len(qq) < 2:
                return h.send(200, {"results": []}) or True
            fav = fav_place(qq)
            res = NAV.search(qq, SRV.num(q.get("lat")), SRV.num(q.get("lon")), 6)
            out = ([dict(fav, label=fav["name"], type="ulubione")] if fav else []) + \
                [{"name": r["name"][:40], "label": r["label"][:80], "lat": r["lat"], "lon": r["lon"]} for r in res
                 if r.get("lat") is not None]
            return h.send(200, {"results": out}) or True
        if path == "/api/nav/traffic":
            rid = int(SRV.num(q.get("id")) or 0)
            lat, lon = SRV.num(q.get("lat")), SRV.num(q.get("lon"))
            if lat is None or lon is None:
                return h.send(400, {"ok": False, "error": "brak pozycji"}) or True
            return h.send(200, {"ok": True, "traffic": NAV.traffic(rid, lat, lon)}) or True
        if path == "/api/nav/fw":
            note_screen(h, q)
            o = screen_firmware_offer(screen_kind(q))
            return h.send(200, {"version": o["version"] if o else "", "size": o["size"] if o else 0}) or True
        if path == "/api/nav/fw/bin":
            o = screen_firmware_offer(screen_kind(q))
            if not o:
                return h.send(404, {"ok": False, "error": "brak pliku"}) or True
            SRV.log("Ekran pobiera oprogramowanie", o["version"])
            return h.send_path(o["path"], "application/octet-stream") or True
        if path == "/api/nav/goto":
            r, place = goto(q.get("text") or q.get("q") or "", q.get("variant"))
            return h.send(200, {"ok": True, "route": r, "place": place}) or True
    except ValueError as e:
        return h.send(400, {"ok": False, "error": str(e)}) or True
    except Exception as e:
        SRV.log("nawigacja (ekran):", path, e)
        return h.send(502, {"ok": False, "error": str(e)}) or True
    return h.send(404, {"ok": False, "error": "brak"}) or True


def fuel_prices_reply(h, j):
    """1.5.34: wspólna odpowiedź na POST /api/nav/fuel_prices (ekran 5" i panel): ceny Pb95 z Google, pamięć 1 h."""
    places = j.get("places") if isinstance(j, dict) else None
    if not isinstance(places, list):
        return h.send(400, {"ok": False, "error": "zle dane"}) or True
    try:
        prices = NAV.fuel_prices([p for p in places if isinstance(p, dict)][:6])
    except ValueError as e:
        return h.send(200, {"ok": False, "error": str(e), "prices": [None] * min(6, len(places))}) or True
    return h.send(200, {"ok": True, "prices": prices}) or True


def map_diff_text(d):
    """Odpowiedź dla ekranu wierszami (ekran nie parsuje JSON-a kilkudziesięciu tysięcy plików)."""
    out = ["built %s" % (d.get("built") or "-"), "stan %s" % d["stan"], "gz %d" % (1 if d.get("gz") else 0),
           "pobierz %d %d" % (len(d["get"]), d.get("bytes", 0)), "usun %d" % len(d["remove"])]
    out += ["+ %s %d %d" % (f[0], f[1] or 0, f[2] or 0) for f in d["get"]]
    out += ["- %s" % n for n in d["remove"]]
    return "\n".join(out) + "\n"


def map_diff_reply(h, body):
    try:
        text = (body or b"").decode("utf-8", "replace")
    except Exception:
        text = ""
    d = NAV.screen_map_diff(text)
    if d["stan"] == "nowsza":
        request_map_sync("ekran ma mapę z " + d.get("screen_built", ""))
    SRV.log("mapa dla ekranu: %s, pobrać %d (%.1f MB), usunąć %d" % (d["stan"], len(d["get"]), d.get("bytes", 0) / 1e6,
                                                                   len(d["remove"])))
    return h.send(200, map_diff_text(d).encode(), "text/plain; charset=utf-8")


def wx_odpowiedz(h, j):
    """Pogoda wzdłuż punktów trasy (wspólne dla ekranu i klucza kolegi; nic nie zapisuje)."""
    # 1.5.50 (decyzja Adriana 10.11: pogoda dla KAŻDEJ trasy ekranu): trasa policzona na ekranie nie ma
    # prognozy – ekran wysyła jej punkty z czasem przejazdu („lat,lon,sekundy;…”), dodatek odsyła prognozę
    # co ok. 30 min jazdy na godzinę przejazdu (ta sama weather_along co dla tras z dodatku)
    if not SRV.weather_on():
        return h.send(200, {"ok": False, "error": "pogoda wyłączona w dodatku"}) or True
    pts, times = [], []
    for q in str(j.get("pts") or "").split(";")[:200]:
        f = q.split(",")
        try:
            pts.append((float(f[0]), float(f[1])))
            times.append(float(f[2]))
        except (ValueError, IndexError):
            continue
    if len(pts) < 2:
        return h.send(400, {"ok": False, "error": "brak punktów trasy"}) or True
    try:
        wx = NAV.weather_along(pts, None, times, SRV.num(j.get("start")) or None)
    except Exception as e:  # noqa: BLE001 – Open-Meteo bywa niedostępne
        SRV.log("pogoda trasy ekranu:", e)
        return h.send(200, {"ok": False, "error": "brak prognozy: %s" % str(e)[:50]}) or True
    out = {"ok": True, "n": len(wx)}
    for n, w in enumerate(wx):
        for k in ("idx", "t", "temp", "rain_prob", "code", "wind"):
            out["w%d_%s" % (n, k)] = w.get(k) if w.get(k) is not None else -128
    SRV.log("pogoda trasy ekranu: %d punktów trasy, prognoza w %d miejscach" % (len(pts), len(wx)))
    return h.send(200, out) or True


def _v2_refusal(h, e):
    return h.send(e.status, {"ok": False, "code": e.code}) or True


def jazda_post(h, j):
    """POST /api/nav/jazda. Old contract unchanged (R8.1). New contract (flag + trio ride_session_id,
    ride_seq, request_id): exactly-once via the session ledger. v2 ownership is re-checked UNDER NAV.lock
    before any dev_seen/state write."""
    dev = dev_of(j)
    try:
        fields = lrs.session_fields(j) if legacy_session_enabled() else None
        if fields is not None:
            if not dev:
                return h.send(400, {"ok": False, "error": "brak urządzenia"}) or True
            kind = "koniec" if j.get("stan") == "koniec" else "jazda"
            status, body = legacy_sessions().process(dev, kind, j, fields)
            return h.send(status, body) or True
        with NAV.lock:
            if dev and p1_blocked(dev):
                return h.send(409, {"ok": False, "code": "v2_session_required"}) or True
            if not dev:
                return h.send(400, {"ok": False, "error": "brak urządzenia"}) or True
            lat, lon = SRV.num(j.get("lat")), SRV.num(j.get("lon"))
            dev_seen(dev, j.get("dn"), lat, lon)
            if j.get("stan") == "koniec":
                jazda_set(dev, None)
                return h.send(200, {"ok": True}) or True
            rid = int(SRV.num(j.get("id")) or 0)
            if not route_entry(rid):
                # dodatek nie zna tej trasy (policzona w tablecie albo dodatek był odtwarzany): Apex wyśle ją w /jazda/trasa
                return h.send(200, {"ok": True, "znana": False}) or True
            jazda_set(dev, rid, j.get("zrodlo"), lat, lon)
            return h.send(200, {"ok": True, "znana": True}) or True
    except lrs.Reject as e:
        return h.send(e.status, e.body()) or True
    except WireError as e:
        return _v2_refusal(h, e)


def jazda_trasa_post(h, j):
    dev = dev_of(j)
    try:
        fields = lrs.session_fields(j) if legacy_session_enabled() else None
        if dev and fields is None and p1_blocked(dev):
            return h.send(409, {"ok": False, "code": "v2_session_required"}) or True
        pts = j.get("pts")
        if not dev or not isinstance(pts, list) or not 2 <= len(pts) <= APEX_PTS_MAX:
            return h.send(400, {"ok": False, "error": "zle dane"}) or True
        line = []
        for p in pts:
            if not isinstance(p, list) or len(p) < 2 or SRV.num(p[0]) is None or SRV.num(p[1]) is None \
                    or not (-90 <= SRV.num(p[0]) <= 90 and -180 <= SRV.num(p[1]) <= 180):
                return h.send(400, {"ok": False, "error": "zly punkt"}) or True
            line.append((SRV.num(p[0]), SRV.num(p[1])))
        # trasa należy do Apexa: dodatek jej nie przelicza, tylko przyjmuje linię i pilnuje
        name = str(j.get("name") or "Trasa z Apex")[:40]
        source = str(j.get("zrodlo") or "apex")[:16]
        if fields is not None:
            status, body = legacy_sessions().process(
                dev, "trasa", j, fields, line=line, name=name, source=source,
                build=lambda: NAV.build_route(line, name, "apex", with_weather=False))
            return h.send(status, body) or True
        fingerprint = hashlib.sha256(json.dumps([line, name, source], separators=(",", ":"),
                                                 ensure_ascii=True).encode("ascii")).hexdigest()
        # Legacy has no request_id: dedup only an exact retransmission of the currently
        # active upload for the SAME device. A changed line or new ride gets a new ID.
        route = NAV.build_route(line, name, "apex", with_weather=False)
        lat, lon = SRV.num(j.get("lat")), SRV.num(j.get("lon"))
        with NAV.lock:
            if p1_blocked(dev):
                return h.send(409, {"ok": False, "code": "v2_session_required"}) or True
            current_ride = jazda(dev)
            prior_id = (current_ride or {}).get("rid")
            prior = NAV.route(prior_id) if prior_id else None
            entry = route_entry(prior_id) if prior_id else None
            rid = None
            if (prior and entry and prior.get("source") == "apex" and entry.get("zapisana") is False
                    and prior.get("legacy_upload_sha256") == fingerprint
                    and prior.get("version") == entry.get("version")):
                try:
                    with open(NAV.route_path(prior_id, "ntr"), "rb") as f:
                        if f.read() == nav.pack_ntr(prior):
                            rid = prior_id
                except (OSError, ValueError, TypeError, KeyError):
                    pass
            if rid is None:
                route["legacy_upload_sha256"] = fingerprint
                rid = NAV.store_route(route, make_current=False, zapisana=False)
            dev_seen(dev, j.get("dn"), lat, lon)
            jazda_set(dev, rid, source, lat, lon)
            version = (route_entry(rid) or {}).get("version") or 0
        return h.send(200, {"ok": True, "id": rid, "version": version}) or True
    except lrs.Reject as e:
        return h.send(e.status, e.body()) or True
    except WireError as e:
        return _v2_refusal(h, e)


def screen_post(h, path, q, body):
    if not path.startswith("/api/nav/"):
        return False
    rola = screen_rola(h, q)
    if rola is None:
        return h.send(401, {"ok": False, "error": "zly klucz"}) or True
    if rola != "admin":                       # klucz kolegi: tylko liczenie (1.7.11)
        return kolega_obsluz(h, "POST", path, q, body, rola)
    if path in ("/api/nav/kolega-dodaj", "/api/nav/kolega-odwolaj"):
        try:
            jk = json.loads(body or b"{}")
        except ValueError:
            return h.send(400, {"ok": False, "error": "zle dane"}) or True
        return kolegi_zarzadzanie(h, path, jk)
    if path == "/api/nav/mapa/roznice":
        return map_diff_reply(h, body) or True
    if path == "/api/nav/dziennik":
        # 1.5.46 (a12, kopia z ekranu): dopisanie kawałka dziennika z karty ekranu (tekst)
        name = str(q.get("plik") or "")
        if name not in SCREEN_LOGS:
            return h.send(400, {"ok": False, "error": "zly plik"}) or True
        n = NAV.screen_log_append(name, body or b"")
        return h.send(200, {"ok": True, "bytes": n}) or True
    try:
        j = json.loads(body or b"{}")
    except ValueError:
        return h.send(400, {"ok": False, "error": "zle dane"}) or True
    try:
        if path == "/api/nav/reroute":
            rid = int(j.get("id") or 0)
            lat, lon = SRV.num(j.get("lat")), SRV.num(j.get("lon"))
            if lat is None or lon is None:
                return h.send(400, {"ok": False, "error": "brak pozycji"}) or True
            r = NAV.reroute(rid, lat, lon, SRV.num(j.get("heading")), bool(j.get("skip")), SRV.num(j.get("avoid_km")))
            return h.send(200, {"ok": True, "id": r["id"], "version": r["version"], "km": round(r["dist_m"] / 1000, 1),
                                "min": int(r["time_s"] / 60)}) or True
        if path == "/api/nav/alt":
            # 1.5.46: „Inna trasa” z ekranu, z internetem (kręto / mniej / szybciej z korkami / inną drogą)
            lat, lon = SRV.num(j.get("lat")), SRV.num(j.get("lon"))
            if lat is None or lon is None:
                return h.send(400, {"ok": False, "error": "brak pozycji"}) or True
            try:
                a = NAV.alternatives(int(j.get("id") or 0), lat, lon, SRV.num(j.get("heading")), str(j.get("mode") or ""))
            except RuntimeError as e:
                SRV.log("inna trasa (%s): %s" % (j.get("mode"), e))
                return h.send(200, {"ok": False, "error": str(e)[:80]}) or True
            out = {"ok": True, "id": a["id"], "version": a["version"], "mode": a["mode"], "variant": a["variant"],
                   "calc_s": a["calc_s"], "traffic": a["traffic"]}
            for side in ("now", "new"):
                for k, v in a[side].items():
                    out[side + "_" + k] = v if v is not None else -1
            SRV.log("inna trasa (%s): teraz %.1f km %d min (+%d korki), nowa %.1f km %d min (+%d), liczona %.1f s"
                    % (a["mode"], a["now"]["km"], a["now"]["min"], a["now"]["delay_min"], a["new"]["km"], a["new"]["min"],
                       a["new"]["delay_min"], a["calc_s"]))
            return h.send(200, out) or True
        if path == "/api/nav/loop":
            # 1.7.10 (Apex, Adrian 29.11: „najpierw dodatek, potem offline” także dla pętli): pętla od pozycji na czas
            # albo dystans, kilka charakterów naraz (lekko / kręto / bardzo), te same ustawienia unikania co zwykła trasa.
            lat, lon = SRV.num(j.get("lat")), SRV.num(j.get("lon"))
            if lat is None or lon is None:
                return h.send(400, {"ok": False, "error": "brak pozycji"}) or True
            km, mins = SRV.num(j.get("km")), SRV.num(j.get("min"))
            if bool(km) == bool(mins):
                return h.send(400, {"ok": False, "error": "podaj dystans albo czas"}) or True
            if km is not None and not 10 <= km <= 600:
                return h.send(400, {"ok": False, "error": "dystans pętli 10–600 km"}) or True
            if mins is not None and not 30 <= mins <= 480:
                return h.send(400, {"ok": False, "error": "czas pętli 30 min – 8 h"}) or True
            names = [x for x, _ in nav.VARIANTS]
            variants = nav.vnorm_list([x for x in (j.get("variants") or []) if x not in nav.VARIANT_ALIAS], names)[:3] or ["kreto", "bardzo"]
            av = [a for a in j["avoid"] if a in graf.AVOID] if isinstance(j.get("avoid"), list) else NAV.avoid_default(NAV.settings())
            heading = SRV.num(j.get("heading"))
            routes, errors = NAV.plan([{"lat": lat, "lon": lon, "name": "Pętla"}], variants, av, "Pętla", km, heading,
                                      with_weather=False, round_trip_min=mins, levels=nav.Nav.avoid_levels(j.get("avoid_lvl")))
            out = []
            for r in routes:
                rid = NAV.store_route(r, False)
                out.append({"id": rid, "variant": r.get("variant"), "km": round(r["dist_m"] / 1000, 1),
                            "min": int(r["time_s"] / 60)})
            SRV.log("pętla z ekranu: %s, %d tras, błędy: %s" % (("%d km" % km) if km else ("%d min" % mins), len(out), errors or "brak"))
            return h.send(200, {"ok": bool(out), "routes": out, "error": "" if out else "silnik tras nie policzył pętli"}) or True
        if path == "/api/nav/wx":
            return wx_odpowiedz(h, j)
        if path == "/api/nav/alts":
            # 1.5.50 (e2): „Inna trasa” – wszystkie inne drogi naraz, z kształtami do narysowania na ekranie
            lat, lon = SRV.num(j.get("lat")), SRV.num(j.get("lon"))
            if lat is None or lon is None:
                return h.send(400, {"ok": False, "error": "brak pozycji"}) or True
            try:
                a = NAV.alternatives_all(int(j.get("id") or 0), lat, lon, SRV.num(j.get("heading")), car=bool(j.get("car")))
            except RuntimeError as e:
                SRV.log("inne trasy: %s" % e)
                return h.send(200, {"ok": False, "error": str(e)[:80]}) or True
            out = {"ok": True, "traffic": a["traffic"], "calc_s": a["calc_s"], "n": len(a["items"]), "now_shape": a["now_shape"]}
            for k, v in a["now"].items():
                out["now_" + k] = v if v is not None else -1
            for n, it in enumerate(a["items"]):
                for k, v in it.items():
                    out["a%d_%s" % (n, k)] = v if v is not None else -1
            SRV.log("inne trasy: %d (%s), pominięte: %s, liczone %.1f s"
                    % (len(a["items"]), ", ".join("%s %+d min" % (it["mode"], it["min"] - a["now"]["min"]) for it in a["items"]),
                       a["skipped"] or "-", a["calc_s"]))
            return h.send(200, out) or True
        if path == "/api/nav/kopia":
            # 1.5.46 (a12): kopia tego, co ma tylko ekran: dom zapisany na ekranie i oceny jazd
            return h.send(200, NAV.screen_backup(j if isinstance(j, dict) else {})) or True
        if path == "/api/nav/via":
            # ekran: zjazd do wybranego miejsca (stacja, jedzenie) i powrót na trasę
            lat, lon = SRV.num(j.get("lat")), SRV.num(j.get("lon"))
            place = {"lat": SRV.num(j.get("plat")), "lon": SRV.num(j.get("plon")), "name": str(j.get("name") or "")[:30]}
            if None in (lat, lon, place["lat"], place["lon"]):
                return h.send(400, {"ok": False, "error": "brak pozycji"}) or True
            r = NAV.via_place(lat, lon, place, SRV.num(j.get("heading")))     # history ref written by the helper
            return h.send(200, {"ok": True, "id": r["id"], "version": r["version"], "km": round(r["dist_m"] / 1000, 1),
                                "min": int(r["time_s"] / 60)}) or True
        if path == "/api/nav/fuel_prices":
            # 1.5.23: ekran 5" – ceny Pb95 dla stacji z karty (Google przez dodatek)
            return fuel_prices_reply(h, j)
        if path == "/api/nav/log":
            entries = j.get("entries") if isinstance(j, dict) else j
            if not isinstance(entries, list):
                return h.send(400, {"ok": False, "error": "zle dane"}) or True
            clean = []
            for e in entries[:2000]:
                if isinstance(e, dict) and isinstance(e.get("t"), (int, float)) and isinstance(e.get("what"), str):
                    clean.append({"t": int(e["t"]), "what": e["what"][:24], "idx": e.get("idx"), "value": e.get("value"),
                                  "lat": e.get("lat"), "lon": e.get("lon")})
            NAV.screen_log(clean)
            return h.send(200, {"ok": True, "saved": len(clean)}) or True
        if path == "/api/nav/przesylka":
            dev = dev_of(j)
            stan = str(j.get("stan") or "")
            if not dev or stan not in PRZESYLKA_STANY:
                return h.send(400, {"ok": False, "error": "zle dane"}) or True
            return h.send(200, {"ok": przesylka_ack(dev, int(SRV.num(j.get("id")) or 0), stan)}) or True
        if path == "/api/nav/jazda":
            return jazda_post(h, j)
        if path == "/api/nav/jazda/trasa":
            return jazda_trasa_post(h, j)
        if path == "/api/nav/goto":
            lat, lon = SRV.num(j.get("lat")), SRV.num(j.get("lon"))
            if lat is not None and lon is not None and (lat or lon):
                # ekran 5" „Do domu”: start z jego pozycji teraz
                NAV.screen_seen(lat, lon, 0, SRV.num(j.get("heading")) or 0, {"t_seen": int(time.time())})
            dest = None
            dlat, dlon = SRV.num(j.get("dest_lat")), SRV.num(j.get("dest_lon"))
            if dlat is not None and dlon is not None:
                # ekran 5": cel wybrany na ekranie (adres z karty, ulubione), te same ustawienia co offline
                dest = {"lat": dlat, "lon": dlon, "name": str(j.get("dest_name") or "")[:40]}
            via = []
            for p in (j.get("via") if isinstance(j.get("via"), list) else [])[:8]:
                # ekran 5": punkty po drodze [lat, lon, "nazwa"]
                if isinstance(p, list) and len(p) >= 2 and SRV.num(p[0]) is not None and SRV.num(p[1]) is not None:
                    via.append({"lat": SRV.num(p[0]), "lon": SRV.num(p[1]), "name": str(p[2]) if len(p) > 2 else ""})
            st = None
            slat, slon = SRV.num(j.get("start_lat")), SRV.num(j.get("start_lon"))
            if slat is not None and slon is not None and (slat or slon):
                st = {"lat": slat, "lon": slon, "name": str(j.get("start_name") or "start")[:40]}
            r, place = goto(str(j.get("text") or ""), j.get("variant"), j.get("name"), dest, j.get("avoid"), via, st,
                            j.get("avoid_lvl"), bool(j.get("preview")),
                            j.get("legs") if isinstance(j.get("legs"), list) else None,
                            [(SRV.num(b[0]), SRV.num(b[1])) for b in (j.get("blocks") or [])[:32]
                             if isinstance(b, list) and len(b) >= 2 and SRV.num(b[0]) is not None and SRV.num(b[1]) is not None])
            return h.send(200, {"ok": True, "route": r, "place": place}) or True
        if path == "/api/nav/use":
            # ekran 5": jeździec wybrał na postoju inną trasę z listy
            rid = int(SRV.num(j.get("id")) or 0)
            if not any(r["id"] == rid for r in NAV.index()["routes"]):
                return h.send(404, {"ok": False, "error": "brak trasy"}) or True
            NAV.set_current(rid)
            NAV.note_current(rid)
            return h.send(200, {"ok": True, "current": rid}) or True
        if path == "/api/nav/dom":
            # 1.7.6: brama i garaż z ekranu wstrzymane (Adrian 29.11) – wrócą z osobną autoryzacją,
            # bo klucz ekranu trafia też do kolegów (Apex, kod QR).
            return h.send(403, {"ok": False, "error": "brama i garaż z ekranu wstrzymane"}) or True
            which = j.get("which")
            if which not in ("gate", "garage"):
                return h.send(400, {"ok": False, "error": "zle dane"}) or True
            return h.send(200, home_press(which)) or True
    except nav.StaleRoute as e:
        return h.send(409, {"ok": False, "code": e.code, "error": str(e)}) or True
    except nav.RouteCapacity as e:
        return h.send(503, {"ok": False, "code": e.code, "error": str(e)}) or True
    except nav.RouteIdCollision as e:
        return h.send(409, {"ok": False, "code": "route_id_collision", "error": str(e)}) or True
    except ValueError as e:
        return h.send(400, {"ok": False, "error": str(e)}) or True
    except Exception as e:
        SRV.log("nawigacja (ekran):", path, e)
        return h.send(502, {"ok": False, "error": str(e)}) or True
    return h.send(404, {"ok": False, "error": "brak"}) or True
