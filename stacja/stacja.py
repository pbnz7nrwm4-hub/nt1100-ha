#!/usr/bin/env python3
"""Stacja – serwer aplikacji Apex w sieci domowej (kontener „aplikacje”): strona /apex, klucze, koledzy, mapy, trasy, podgląd mapy.

Od 1.5.0 bez obsługi ekranu Tab5 (projekt zamknięty 28.11.2026): usunięte wgrywanie esptoolem, budowy firmware,
nagrywanie dziennika z USB. Zostały: „Zaktualizuj teraz” z aktualizatorem systemd i lekki /api/stan (aktualizator
czeka na pole „zadanie”: null przed restartem).
Tylko biblioteka standardowa. Uruchom: python3 stacja.py [--port-www 8990]
"""
import argparse
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import tozsamosc  # szyfrowane wejście dla Apex w sieci domowej (SEC-02)
import apex  # serwer aplikacji Apex (APK, konfiguracja, dziennik z tabletu, mapy, koledzy)

WERSJA = "1.9.2"
KAT = os.path.expanduser(os.environ.get("STACJA_KATALOG", "/var/lib/stacja"))
AKT_JEDNOSTKA = os.environ.get("STACJA_AKT_JEDNOSTKA", "/etc/systemd/system/stacja-aktualizacja.path")
WWW = os.path.join(os.path.dirname(os.path.abspath(__file__)), "www")
BIBLIOTEKI = {"maplibre-gl.css": "text/css; charset=utf-8", "maplibre-gl-csp.js": "application/javascript; charset=utf-8",
              "maplibre-gl-csp-worker.js": "application/javascript; charset=utf-8", "pmtiles.js": "application/javascript; charset=utf-8"}


def aktualizacja():
    """Kiedy aktualizator ostatnio sprawdzał repozytorium i czy przycisk „Zaktualizuj teraz” ma kto obsłużyć
    (jednostka stacja-aktualizacja.path pojawia się po instalatorze z 1.0.5)."""
    try:
        with open(os.path.join(KAT, "aktualizacja"), encoding="utf-8") as f:
            kiedy = f.read().strip()
    except OSError:
        kiedy = None
    # 1.0.8: aktualizator ma biec co godzinę; cisza ponad 3 h (albo znacznik przycisku nieodebrany od 5 min)
    # znaczy, że jego jednostki stoją – 17–22.11 stały 5 dni i nikt tego nie widział
    stoi = None
    try:
        wiek = time.time() - os.path.getmtime(os.path.join(KAT, "aktualizacja"))
        if wiek > 3 * 3600:
            stoi = "aktualizator nie biegł od %d h" % (wiek // 3600)
    except OSError:
        pass
    try:
        if time.time() - os.path.getmtime(os.path.join(KAT, "aktualizuj")) > 300:
            stoi = "przycisk „Zaktualizuj teraz” czeka od ponad 5 min – aktualizator nie odbiera"
    except OSError:
        pass
    return {"sprawdzono": kiedy, "przycisk": os.path.exists(AKT_JEDNOSTKA),
            "czeka": os.path.exists(os.path.join(KAT, "aktualizuj")), "stoi": stoi}


def stan():
    """Lekki stan Stacji. Aktualizator (stacja-aktualizuj) restartuje Stację dopiero, gdy „zadanie” jest null.
    Od 1.7 pole mówi prawdę: nie jest null, gdy trwa pobieranie mapy z katalogu albo wysyłka/odbiór dużego pliku
    (wcześniej było zawsze null i aktualizacja potrafiła przerwać tabletowi pobieranie mapy)."""
    zadanie = None
    try:
        zadanie = apex.A.zajete() if apex.A is not None else None
    except Exception:      # noqa: BLE001 – stan ma odpowiedzieć zawsze
        pass
    return {"wersja_stacji": WERSJA, "zadanie": zadanie, "aktualizacja": aktualizacja()}


# ---------------------------------------------------------------- serwer

class H(BaseHTTPRequestHandler):
    timeout = 120   # bezczynne gniazdo (urwane wgrywanie z tabletu) nie trzyma wątku w nieskończoność

    def log_message(self, *a):
        pass

    def wyslij(self, kod, tresc, typ="application/json; charset=utf-8"):
        if not isinstance(tresc, bytes):
            tresc = json.dumps(tresc, ensure_ascii=False).encode() if "json" in typ else str(tresc).encode()
        self.send_response(kod)
        self.send_header("Content-Type", typ)
        self.send_header("Content-Length", str(len(tresc)))
        self.send_header("Cache-Control", "no-store")
        apex.naglowki_bezp(self, strona=typ.startswith("text/html"))
        self.end_headers()
        self.wfile.write(tresc)

    def do_GET(self):
        try:
            self._get()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:      # noqa: BLE001
            apex.blad_wewnetrzny(self, e)

    def do_POST(self):
        try:
            self._post()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:      # noqa: BLE001
            apex.blad_wewnetrzny(self, e)

    def _get(self):
        path = self.path.split("?")[0]
        if apex.obsluz(self, "GET"):
            return
        if path == "/qrcode.js":   # biblioteka kodów QR (MIT, qrcode-generator 1.4.4), bez zależności od internetu
            with open(os.path.join(WWW, "qrcode.js"), "rb") as f:
                return self.wyslij(200, f.read(), "application/javascript; charset=utf-8")
        if path.startswith("/bib/") and path[5:] in BIBLIOTEKI:   # biblioteki podglądu mapy leżą na Stacji (N-04), nie w obcej sieci
            with open(os.path.join(WWW, "bib", path[5:]), "rb") as f:
                return self.wyslij(200, f.read(), BIBLIOTEKI[path[5:]])
        if path in ("/", "/index.html"):   # 1.5.0: dawna strona Tab5 zniknęła, strona główna to Apex
            self.send_response(302)
            self.send_header("Location", "/apex")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/apex":
            with open(os.path.join(WWW, "apex.html"), "rb") as f:
                return self.wyslij(200, f.read(), "text/html; charset=utf-8")
        if path == "/apex/podglad":   # podgląd mapy Apex w przeglądarce (kafle z paczki na Stacji)
            with open(os.path.join(WWW, "podglad.html"), "rb") as f:
                return self.wyslij(200, f.read(), "text/html; charset=utf-8")
        if path == "/api/stan":
            return self.wyslij(200, stan())
        return self.wyslij(404, {"blad": "nie ma"})

    def _post(self):
        path = self.path.split("?")[0]
        if apex.obsluz(self, "POST"):
            return
        if path == "/api/aktualizuj":
            # 1.7: jak każda operacja zmieniająca stan – tylko sieć domowa, zalogowany operator, nie z obcej strony WWW
            # (wcześniej każdy w sieci mógł wywołać aktualizację i restart Stacji bez PIN-u).
            if not apex._lan(self) or apex.obce_pochodzenie(self):
                return self.wyslij(403, {"ok": False, "blad": "tylko sieć domowa"})
            if apex.A is None or not apex.A.sesja_ok(self):
                return self.wyslij(401, {"ok": False, "blad": "zaloguj się PIN-em"})
            # znacznik dla systemd (stacja-aktualizacja.path); aktualizator sprawdza repozytorium i restartuje Stację
            with open(os.path.join(KAT, "aktualizuj"), "w") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M"))
            return self.wyslij(200, {"ok": True})
        return self.wyslij(404, {"blad": "nie ma"})


class HTls(H):
    """1.9.1: wejście TLS tylko dla aplikacji Apex; strona operatora zostaje pod dotychczasowym adresem."""

    def _get(self):
        if not self._apka("GET"):
            self.wyslij(404, {"blad": "nie ma"})

    def _post(self):
        if not self._apka("POST"):
            self.wyslij(404, {"blad": "nie ma"})

    def _apka(self, metoda):
        return self.path.startswith("/api/nav/apex/") and apex.obsluz(self, metoda)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port-www", type=int, default=int(os.environ.get("STACJA_PORT_WWW", "8990")))
    a = ap.parse_args()
    os.makedirs(KAT, exist_ok=True)
    apex.otworz(KAT)
    apex.WERSJA_STACJI = WERSJA
    apex.AKTUALIZACJA = aktualizacja
    try:
        apex.uruchom_mapy()     # 1.4.9: osobny serwer tylko do map dla kolegów (127.0.0.1:8992, wystawia go Funnel)
    except OSError as e:
        print("Serwer map dla kolegów nie wystartował: %s" % e, flush=True)
    # 8990 strona, 8991 Caddy, 8992 mapy dla kolegów; STACJA_PORT_TLS=0 wyłącza (Apex od 1.0.40 nie połączy się wtedy adresem http)
    port_tls = int(os.environ.get("STACJA_PORT_TLS", "8993"))
    if port_tls:
        tozsamosc.uruchom(HTls, os.path.join(KAT, "apex", "tls"), port_tls)
    if os.environ.get("STACJA_PETLA", "1") == "1":
        threading.Thread(target=apex.A.petla_mapy, daemon=True).start()        # 1.4.7: nowsza mapa z katalogu sama trafia na Stację
        threading.Thread(target=apex.A.petla_kolegow, daemon=True).start()     # 1.4.16: ponawianie odwołań kluczy do tras w dodatku
    ThreadingHTTPServer(("0.0.0.0", a.port_www), H).serve_forever()


if __name__ == "__main__":
    main()
