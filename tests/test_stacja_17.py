#!/usr/bin/env python3
"""Stacja 1.7 (utwardzenie operacyjne): testy bezpieczeństwa, awaryjne i integracyjne na prawdziwym serwerze Stacji
uruchomionym w katalogu tymczasowym, z atrapami agenta map, katalogu pobierania, serwisu Ekipy i dodatku.
Nic tu nie dotyka produkcyjnej Stacji, prawdziwego agenta ani internetu.

Numery w nazwach klas odpowiadają liście testów awaryjnych sprintu (F2):
 1 agent nie odpowiada, 2 zły JSON, 3 HTTP 500, 4 przekierowanie, 5 stary agent, 6 brak bramki, 7 bramka odmawia, 8 stan nieaktualny,
 9 sesja wygasa, 10 zły PIN, 11 równoległe logowania, 12 uszkodzony plik, 13 przerwany zapis, 14 brak miejsca, 15 przerwane pobieranie,
 16 odwołany klucz, 17 nieudana operacja nie jest sukcesem."""
import hashlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
_T = tempfile.mkdtemp(prefix="stacja17-")
os.environ.setdefault("STACJA_KATALOG", os.path.join(_T, "st"))
os.makedirs(os.environ["STACJA_KATALOG"], exist_ok=True)
os.environ.setdefault("STACJA_AKT_JEDNOSTKA", os.path.join(_T, "brak.path"))
sys.path.insert(0, os.path.join(HERE, "..", "stacja"))
sys.path.insert(0, HERE)
import dodatek_zastepczy  # noqa: E402
_spec = importlib.util.spec_from_file_location("stacja_17", os.path.join(HERE, "..", "stacja", "stacja.py"))
S = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(S)
apex = S.apex
PIN = "482913"
SHA = "ab" * 32


def serwer(handler):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class Agent:
    """Atrapa agenta map: status.json i formularze /akcja, /profil. Zachowanie ustawia test."""

    def __init__(self, test):
        a = self
        self.status = {"status": "bezczynny"}       # dict = JSON; bytes = surowa odpowiedź; None = 404; ("kod", n) = kod HTTP
        self.post = (200, "<p><b>Zlecono: test (stan odświeży się za chwilę).</b></p>", None)   # (kod, html, Location)
        self.odebrane = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *x): pass

            def _wyslij(h, kod, cialo, loc=None, typ="text/html"):
                h.send_response(kod)
                if loc:
                    h.send_header("Location", loc)
                h.send_header("Content-Type", typ)
                h.send_header("Content-Length", str(len(cialo)))
                h.end_headers()
                h.wfile.write(cialo)

            def do_GET(h):
                if h.path == "/apex-mapy/status.json":
                    st = a.status
                    if isinstance(st, tuple):
                        return h._wyslij(st[1], b"", st[2] if len(st) > 2 else None)
                    if st is None:
                        return h._wyslij(404, b"")
                    return h._wyslij(200, st if isinstance(st, bytes) else json.dumps(st).encode(), typ="application/json")
                if h.path == "/gdzie-indziej/status.json":      # cel przekierowania: „gotowe” z obcego miejsca
                    return h._wyslij(200, json.dumps(GOTOWA).encode(), typ="application/json")
                h._wyslij(404, b"")

            def do_POST(h):
                cialo = h.rfile.read(int(h.headers.get("Content-Length") or 0)).decode()
                a.odebrane.append((h.path, dict(urllib.parse.parse_qsl(cialo))))
                kod, html, loc = a.post
                h._wyslij(kod, html.encode(), loc)

        self.srv = serwer(H)
        test.addCleanup(self.srv.shutdown)
        self.url = "http://127.0.0.1:%d" % self.srv.server_port


GOTOWA = {"status": "gotowa_do_publikacji", "region": "polska", "zmieniono": time.strftime("%Y-%m-%d %H:%M:%S"),
          "bramka_publikacji": {"tryb": "publikacja", "dozwolone": True, "powody": []},
          "bramki": [{"id": "generator", "stan": "ok"}, {"id": "dataset", "stan": "ok"}],
          "paczka": {"id": "polska", "sha256": SHA, "podpisana": True}}


class Podstawa(unittest.TestCase):
    """Świeża Stacja (pusty katalog danych) na prawdziwym serwerze HTTP; katalog pobierania i Ekipa wskazują na atrapy."""

    @classmethod
    def setUpClass(cls):
        cls.srv = serwer(S.H)
        cls.baza = "http://127.0.0.1:%d" % cls.srv.server_port

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        self.kat = tempfile.mkdtemp(prefix="stacja17-dane-")
        self.A = apex.otworz(self.kat)
        self.katalog = {"mapy": []}
        t = self

        class Kat(BaseHTTPRequestHandler):
            def log_message(self, *x): pass

            def do_GET(h):
                c = json.dumps(t.katalog).encode() if t.katalog is not None else b"nie json"
                h.send_response(200 if t.katalog is not None else 500)
                h.send_header("Content-Length", str(len(c)))
                h.end_headers()
                h.wfile.write(c)
        k = serwer(Kat)
        self.addCleanup(k.shutdown)
        stare = (apex.KATALOG_URL, apex.EKIPA_URL)
        apex.KATALOG_URL = "http://127.0.0.1:%d/katalog.json" % k.server_port
        apex.EKIPA_URL = "http://127.0.0.1:9"            # port „discard”: nic nie słucha
        self.addCleanup(lambda: (setattr(apex, "KATALOG_URL", stare[0]), setattr(apex, "EKIPA_URL", stare[1])))
        self.sesja = None

    def zadaj(self, metoda, sciezka, dane=None, naglowki=None, surowe=None, sesja=True, limit=20):
        h = dict(naglowki or {})
        if sesja and self.sesja and "X-Sesja" not in h:
            h["X-Sesja"] = self.sesja
        cialo = surowe if surowe is not None else (json.dumps(dane).encode() if dane is not None else (b"{}" if metoda == "POST" else None))
        r = urllib.request.Request(self.baza + sciezka, data=cialo, method=metoda, headers=h)
        try:
            with urllib.request.urlopen(r, timeout=limit) as f:
                kod, tresc, nagl = f.status, f.read(), f.headers
        except urllib.error.HTTPError as e:
            kod, tresc, nagl = e.code, e.read(), e.headers
        try:
            return kod, json.loads(tresc), nagl
        except ValueError:
            return kod, tresc, nagl

    def zaloguj(self):
        kod, j, _ = self.zadaj("POST", "/api/apex/pin", {"pin": PIN}, sesja=False)
        self.assertEqual(200, kod, j)
        self.sesja = j["sesja"]
        return self.sesja

    def z_agentem(self):
        ag = Agent(self)
        u = self.A.ust()
        u["agentMapUrl"] = ag.url
        self.A.zapisz_ust(u)
        return ag


# ---------------------------------------------------------------- B1: uwierzytelnianie i sesje

class Autoryzacja(Podstawa):
    GET_Z_SESJA = ["/api/apex/sekrety", "/api/apex/planer", "/api/apex/koledzy", "/api/apex/uwagi", "/api/apex/uslugi", "/api/apex/diagnostyka", "/api/apex/ustawienia-app",
                   "/api/apex/paliwo-test?lat=50&lon=19", "/api/apex/kopia/kopia-20260101-000000.json", "/api/apex/agent-status", "/api/apex/mapy",
                   "/api/apex/mapa", "/api/apex/aplikacja-kolegow", "/api/apex/uwaga-plik/1234567890-abcdef12/0.jpg", "/api/apex/dziennik/apex-x.txt"]
    POST_Z_SESJA = ["/api/apex/planer-dodaj", "/api/apex/planer-link", "/api/apex/planer-cofnij", "/api/apex/planer-usun", "/api/apex/koledzy-dodaj", "/api/apex/koledzy-odwolaj", "/api/apex/ustawienia-app", "/api/apex/mapy-profil", "/api/apex/mapy-akcja",
                    "/api/apex/mapy-polecenie", "/api/apex/mapa-pobierz", "/api/apex/uwaga-status", "/api/apex/wgraj", "/api/apex/biezaca",
                    "/api/apex/usun", "/api/apex/aplikacja-opublikuj", "/api/apex/z-dodatku", "/api/apex/ustawienia", "/api/aktualizuj"]

    def test_kazdy_adres_panelu_wymaga_sesji(self):
        self.zaloguj()
        for p in self.GET_Z_SESJA:
            self.assertEqual(401, self.zadaj("GET", p, sesja=False)[0], p)
            self.assertEqual(401, self.zadaj("GET", p, naglowki={"X-Sesja": "zgadywany-token"})[0], p)
        for p in self.POST_Z_SESJA + ["/api/apex/pin"]:        # /pin po ustawieniu PIN-u = zmiana, też wymaga sesji
            self.assertEqual(401, self.zadaj("POST", p, {}, sesja=False)[0], p)
        self.assertFalse(os.path.exists(os.path.join(os.environ["STACJA_KATALOG"], "aktualizuj")))
        kod, j, _ = self.zadaj("GET", "/api/apex/stan", sesja=False)
        self.assertEqual({"zalogowany": False, "pin_ustawiony": True}, j)       # bez sesji tylko tyle

    def test_tylko_siec_domowa_i_slad_posrednika(self):
        self.zaloguj()
        for nagl in ("X-Forwarded-For", "Forwarded", "X-Real-Ip", "Cf-Connecting-Ip"):
            self.assertEqual(403, self.zadaj("GET", "/api/apex/stan", naglowki={nagl: "1.2.3.4"})[0])
            self.assertEqual(403, self.zadaj("POST", "/api/aktualizuj", {}, naglowki={nagl: "1.2.3.4"})[0])

    def test_10_zly_pin_i_blokada_adresu(self):
        self.zaloguj()
        for _ in range(4):
            kod, j, _n = self.zadaj("POST", "/api/apex/login", {"pin": "0000"}, sesja=False)
            self.assertEqual((401, "Zły PIN."), (kod, j["blad"]))
        kod, j, _n = self.zadaj("POST", "/api/apex/login", {"pin": PIN}, sesja=False)      # nawet dobry PIN czeka na koniec blokady
        self.assertEqual(429, kod)
        self.A.proby.clear()
        self.assertEqual(200, self.zadaj("POST", "/api/apex/login", {"pin": PIN}, sesja=False)[0])

    def test_10_blokada_calej_sieci_gdy_ktos_zmienia_adresy(self):
        self.A.ustaw_pin(PIN)
        for i in range(self.A.PROBY_W_OKNIE):
            with self.assertRaises(apex.BladApex) as e:
                self.A.zaloguj("1111", "10.0.0.%d" % i)           # każda próba z innego adresu: blokada per adres nie zadziała
            self.assertEqual(401, e.exception.kod)
        with self.assertRaises(apex.BladApex) as e:
            self.A.zaloguj(PIN, "10.0.1.1")
        self.assertEqual(429, e.exception.kod)
        self.A.bledne_piny = [t - self.A.PROBY_OKNO_S - 1 for t in self.A.bledne_piny]     # okno minęło
        self.assertTrue(self.A.zaloguj(PIN, "10.0.1.1"))

    def test_11_rownolegle_logowania_nie_omijaja_licznika(self):
        self.A.ustaw_pin(PIN)
        wyniki = []

        def proba():
            try:
                self.A.zaloguj("9999", "10.9.9.9")
                wyniki.append(200)
            except apex.BladApex as e:
                wyniki.append(e.kod)
        watki = [threading.Thread(target=proba) for _ in range(30)]
        [w.start() for w in watki]
        [w.join() for w in watki]
        self.assertEqual(4, wyniki.count(401))            # dokładnie 4 próby sprawdzone, reszta odbita blokadą
        self.assertEqual(26, wyniki.count(429))
        self.assertEqual(4, self.A.proby["10.9.9.9"][0])

    def test_9_sesja_wygasa_wylogowanie_i_restart(self):
        t = self.zaloguj()
        self.assertEqual(200, self.zadaj("GET", "/api/apex/koledzy")[0])
        self.A.sesje[t] = time.time() - 1                 # minęło 12 h
        kod, j, _ = self.zadaj("GET", "/api/apex/koledzy")
        self.assertEqual(401, kod)
        self.assertEqual(401, self.zadaj("POST", "/api/apex/mapy-akcja", {"op": "publikuj", "region": "polska", "potwierdzam": True})[0])
        kod, j, _ = self.zadaj("POST", "/api/apex/login", {"pin": PIN}, sesja=False)
        self.sesja = j["sesja"]
        self.assertEqual(200, self.zadaj("POST", "/api/apex/wyloguj")[0])
        self.assertEqual(401, self.zadaj("GET", "/api/apex/koledzy")[0])     # token po wylogowaniu jest martwy
        # restart usługi: sesje znikają (trzymane tylko w pamięci), PIN zostaje na dysku
        kod, j, _ = self.zadaj("POST", "/api/apex/login", {"pin": PIN}, sesja=False)
        stara = j["sesja"]
        apex.otworz(self.kat)
        self.assertEqual(401, self.zadaj("GET", "/api/apex/koledzy", naglowki={"X-Sesja": stara})[0])
        self.assertEqual(200, self.zadaj("POST", "/api/apex/login", {"pin": PIN}, sesja=False)[0])

    def test_zmiana_pinu_wymaga_starego_i_wylogowuje_innych(self):
        moja = self.zaloguj()
        inna = self.zadaj("POST", "/api/apex/login", {"pin": PIN}, sesja=False)[1]["sesja"]
        self.assertEqual(403, self.zadaj("POST", "/api/apex/pin", {"pin": "777777"})[0])                      # bez starego PIN-u
        kod, j, _ = self.zadaj("POST", "/api/apex/pin", {"pin": "777777", "stary": "000000"})
        self.assertEqual((403, 1), (kod, len(self.A.bledne_piny)))       # zgadywanie starego PIN-u liczy się do limitu prób
        self.assertIn("nie zgadza", j["blad"])
        self.assertEqual(400, self.zadaj("POST", "/api/apex/pin", {"pin": "12", "stary": PIN})[0])
        self.assertEqual(200, self.zadaj("POST", "/api/apex/pin", {"pin": "777777", "stary": PIN})[0])
        self.assertEqual(200, self.zadaj("GET", "/api/apex/koledzy", naglowki={"X-Sesja": moja})[0])
        self.assertEqual(401, self.zadaj("GET", "/api/apex/koledzy", naglowki={"X-Sesja": inna})[0])
        self.assertEqual(401, self.zadaj("POST", "/api/apex/login", {"pin": PIN}, sesja=False)[0])
        self.assertEqual(200, self.zadaj("POST", "/api/apex/login", {"pin": "777777"}, sesja=False)[0])

    def test_tokeny_sa_losowe_a_liczba_sesji_ograniczona(self):
        self.A.ustaw_pin(PIN)
        tokeny = [self.A.zaloguj(PIN, "10.0.0.1") for _ in range(self.A.MAX_SESJI + 5)]
        self.assertEqual(len(tokeny), len(set(tokeny)))
        self.assertTrue(all(len(t) >= 32 for t in tokeny))
        self.assertEqual(self.A.MAX_SESJI, len(self.A.sesje))
        self.assertIn(tokeny[-1], self.A.sesje)

    def test_zadanie_z_obcej_strony_www_jest_odrzucane(self):
        self.zaloguj()
        host = self.baza.split("//")[1]
        obce = {"Origin": "http://zla-strona.example"}
        self.assertEqual(403, self.zadaj("POST", "/api/apex/koledzy-dodaj", {"imie": "X"}, naglowki=obce)[0])
        self.assertEqual(403, self.zadaj("POST", "/api/apex/login", {"pin": PIN}, naglowki=obce, sesja=False)[0])
        self.assertEqual(403, self.zadaj("POST", "/api/aktualizuj", {}, naglowki=obce)[0])
        self.assertEqual(403, self.zadaj("POST", "/api/apex/koledzy-dodaj", {"imie": "X"}, naglowki={"Origin": "null"})[0])
        self.assertEqual(200, self.zadaj("POST", "/api/apex/koledzy-dodaj", {"imie": "X"}, naglowki={"Origin": "http://" + host})[0])
        self.assertEqual(1, len(self.A.koledzy()))

    def test_pierwszy_pin_nie_z_obcej_strony(self):
        self.assertEqual(403, self.zadaj("POST", "/api/apex/pin", {"pin": "1234"}, naglowki={"Origin": "http://zla-strona.example"}, sesja=False)[0])
        self.assertFalse(self.A.pin_ustawiony())

    def test_aktualizuj_teraz_tylko_po_zalogowaniu(self):
        zn = os.path.join(S.KAT, "aktualizuj")      # katalog tej Stacji: zmienną środowiska przestawia test_stacja_aktualizacja (wspólny proces w bramce)
        if os.path.exists(zn):
            os.remove(zn)
        self.assertEqual(401, self.zadaj("POST", "/api/aktualizuj", {}, sesja=False)[0])
        self.assertFalse(os.path.exists(zn))
        self.zaloguj()
        self.assertEqual(200, self.zadaj("POST", "/api/aktualizuj", {})[0])
        self.assertTrue(os.path.exists(zn))
        os.remove(zn)


# ---------------------------------------------------------------- B2/B3: sekrety, walidacja, nagłówki

class SekretyIWalidacja(Podstawa):
    def test_sekrety_nie_wychodza_poza_adres_sekrety(self):
        self.zaloguj()
        klucze = {"tomtomKey": "TOMTOM-TAJNY-1", "hereKey": "HERE-TAJNY-2", "googlePlacesKey": "GOOGLE-TAJNY-3", "ekipaAdmin": "EKIPA-TAJNY-4",
                  "dodatekKlucz": "DODATEK-TAJNY-5", "kluczApp": "APLIKACJA-TAJNY-6", "dodatekUrl": "http://127.0.0.1:9"}
        self.assertEqual(200, self.zadaj("POST", "/api/apex/ustawienia", klucze)[0])
        tajne = [v for k, v in klucze.items() if k != "dodatekUrl"]
        for p in ("/api/apex/stan", "/api/apex/uslugi", "/api/apex/diagnostyka?teraz=1", "/api/apex/koledzy", "/api/apex/mapy", "/api/apex/agent-status",
                  "/api/stan", "/api/apex/uwagi", "/api/apex/z-dodatku"):
            kod, j, _ = self.zadaj("POST" if p.endswith("z-dodatku") else "GET", p, limit=120)     # na GitHubie adresy z domu nie odpowiadają: diagnostyka trwa ponad 20 s
            tekst = json.dumps(j, ensure_ascii=False) if not isinstance(j, bytes) else j.decode("utf-8", "replace")
            for t in tajne + [PIN]:
                self.assertNotIn(t, tekst, p)
        kod, j, _ = self.zadaj("GET", "/api/apex/sekrety")
        self.assertEqual("TOMTOM-TAJNY-1", j["tomtomKey"])
        self.assertEqual(0o600, os.stat(os.path.join(self.A.kat, "ustawienia.json")).st_mode & 0o777)
        with open(os.path.join(self.A.kat, "ustawienia.json")) as f:
            self.assertNotIn(PIN, f.read())                    # PIN tylko jako skrót z solą

    def test_bledne_zadania_daja_400_a_nie_ciche_przyjecie(self):
        self.zaloguj()
        self.assertEqual(400, self.zadaj("POST", "/api/apex/ustawienia", surowe=b"{to nie json")[0])
        self.assertEqual(400, self.zadaj("POST", "/api/apex/ustawienia", surowe=b"[1,2,3]")[0])
        self.assertEqual(400, self.zadaj("POST", "/api/apex/ustawienia", surowe=b"[" * 60000)[0])
        self.assertEqual(413, self.zadaj("POST", "/api/apex/ustawienia", surowe=b"{" + b" " * 70000 + b"}")[0])
        self.assertEqual(400, self.zadaj("POST", "/api/apex/biezaca", {"versionCode": "abc"})[0])
        self.assertEqual(400, self.zadaj("POST", "/api/apex/usun", {"versionCode": None, "potwierdz": True})[0])
        self.assertEqual(400, self.zadaj("POST", "/api/apex/mapy-profil", {"region": "polska", "budynki": "pelne", "pola": 5})[0])
        self.assertEqual(400, self.zadaj("POST", "/api/apex/mapy-akcja", {"op": "rm -rf", "region": "polska"})[0])
        self.assertEqual(400, self.zadaj("POST", "/api/apex/mapy-akcja", {"op": "buduj", "region": "../../etc"})[0])
        self.assertEqual(400, self.zadaj("POST", "/api/apex/ustawienia", {"agentMapUrl": "http://user:haslo@host/x?y=1"})[0])
        self.assertEqual(400, self.zadaj("POST", "/api/apex/ustawienia", {"agentMapUrl": "file:///etc/passwd"})[0])
        self.assertEqual(400, self.zadaj("POST", "/api/apex/koledzy-dodaj", {"imie": "<script>"})[0])
        kod, j, _ = self.zadaj("POST", "/api/apex/login", surowe=b"nie json", sesja=False)
        self.assertEqual(400, kod)                              # zły JSON nie jest liczony jak błędny PIN
        self.assertEqual({}, self.A.proby)

    def test_sciezki_nie_wychodza_poza_katalogi(self):
        self.zaloguj()
        with open(os.path.join(self.A.kat, "ustawienia.json")) as f:
            tajny = f.read()
        for p in ("/api/apex/dziennik/../ustawienia.json", "/api/apex/dziennik/apex-..%2f..%2fustawienia.json.txt", "/api/apex/kopia/../ustawienia.json",
                  "/api/apex/kopia/kopia-20260101-000000.json/../../ustawienia.json", "/api/apex/podglad/../../ustawienia.json",
                  "/api/apex/podglad/glyphs/../../x/0-255.pbf", "/api/apex/uwaga-plik/../../x/0.jpg"):
            kod, j, _ = self.zadaj("GET", p)
            self.assertIn(kod, (400, 404, 409), p)
            self.assertNotIn(tajny[:30], json.dumps(j) if not isinstance(j, bytes) else j.decode("utf-8", "replace"))

    def test_naglowki_bezpieczenstwa(self):
        kod, _, n = self.zadaj("GET", "/api/apex/stan")
        self.assertEqual(("nosniff", "no-referrer", "no-store"), (n["X-Content-Type-Options"], n["Referrer-Policy"], n["Cache-Control"]))
        kod, _, n = self.zadaj("GET", "/apex")
        self.assertIn("default-src 'self'", n["Content-Security-Policy"])
        self.assertIn("connect-src 'self'", n["Content-Security-Policy"])
        self.assertEqual("nosniff", n["X-Content-Type-Options"])

    def test_nieprzewidziany_blad_to_500_bez_szczegolow(self):
        self.zaloguj()
        tajne = "-".join(["sekret", "w", "wyjatku", "123"])        # składane, żeby nie było go w linii kodu cytowanej w śladzie

        def zepsute():
            raise RuntimeError(tajne)
        self.A.koledzy = zepsute
        stderr, sys.stderr = sys.stderr, io.StringIO()
        try:
            kod, j, _ = self.zadaj("GET", "/api/apex/koledzy")
            dziennik = sys.stderr.getvalue()
        finally:
            sys.stderr = stderr
        self.assertEqual(500, kod)
        self.assertFalse(j["ok"])
        self.assertNotIn(tajne, json.dumps(j))
        self.assertIn("RuntimeError", dziennik)                 # w dzienniku usługi jest typ i miejsce…
        self.assertNotIn(tajne, dziennik)      # …ale nie treść wyjątku
        self.assertEqual(200, self.zadaj("GET", "/api/apex/uslugi")[0])    # serwer żyje dalej


# ---------------------------------------------------------------- C: integralność danych

class Integralnosc(Podstawa):
    def _zepsuj(self, nazwa, tresc=b'{"pin": {"sol": "aa", "ha'):
        with open(os.path.join(self.A.kat, nazwa), "wb") as f:
            f.write(tresc)

    def test_12_uszkodzone_ustawienia_z_kopia_sa_odtwarzane(self):
        self.zaloguj()
        self.assertEqual(200, self.zadaj("POST", "/api/apex/ustawienia", {"tomtomKey": "KLUCZ-A"})[0])
        self.assertEqual(200, self.zadaj("POST", "/api/apex/ustawienia", {"hereKey": "KLUCZ-B"})[0])      # .bak = stan z KLUCZ-A
        self._zepsuj("ustawienia.json")
        apex.ODTWORZONE.clear()
        kod, j, _ = self.zadaj("GET", "/api/apex/stan", sesja=False)
        self.assertEqual((200, True), (kod, j["pin_ustawiony"]))          # NIE „pierwsze uruchomienie”
        self.assertEqual(401, self.zadaj("POST", "/api/apex/pin", {"pin": "0000"}, sesja=False)[0])   # nie da się ustawić nowego PIN-u bez sesji
        self.assertEqual(200, self.zadaj("POST", "/api/apex/login", {"pin": PIN}, sesja=False)[0])
        self.assertEqual("KLUCZ-A", self.A.ust()["tomtomKey"])
        self.assertTrue([x for x in os.listdir(self.A.kat) if x.startswith("ustawienia.json.uszkodzony-")])   # dowód zostaje, nic nie jest kasowane
        self.assertIn("ustawienia.json", apex.ODTWORZONE)
        d = next(x for x in self.A.diagnostyka(swieza=True)["uslugi"] if x["id"] == "stacja")
        self.assertEqual("DEGRADED", d["status"])
        self.assertIn("odtworzony z kopii", d["komunikat"])
        apex.ODTWORZONE.clear()

    def test_12_usuniete_ustawienia_przy_istniejacej_kopii_nie_otwieraja_stacji(self):
        self.zaloguj()
        self.zadaj("POST", "/api/apex/ustawienia", {"tomtomKey": "KLUCZ-A"})
        os.remove(os.path.join(self.A.kat, "ustawienia.json"))
        self.assertTrue(self.zadaj("GET", "/api/apex/stan", sesja=False)[1]["pin_ustawiony"])
        apex.ODTWORZONE.clear()

    def test_12_uszkodzone_ustawienia_bez_kopii_blokuja_zamiast_otwierac(self):
        self.A.ustaw_pin(PIN)                                     # pierwszy zapis: kopii .bak jeszcze nie ma
        self._zepsuj("ustawienia.json")
        kod, j, _ = self.zadaj("GET", "/api/apex/stan", sesja=False)
        self.assertEqual(503, kod)
        self.assertIn("uszkodzony", j["blad"])
        kod, j, _ = self.zadaj("POST", "/api/apex/pin", {"pin": "0000"}, sesja=False)
        self.assertEqual(503, kod)                                # nikt z sieci nie ustawi sobie PIN-u
        self.assertEqual(503, self.zadaj("POST", "/api/apex/login", {"pin": "0000"}, sesja=False)[0])
        self.assertEqual(503, self.zadaj("GET", "/api/nav/apex/config", naglowki={"X-Klucz": "cokolwiek"})[0])
        with open(os.path.join(self.A.kat, "ustawienia.json"), "rb") as f:
            self.assertTrue(f.read().startswith(b'{"pin": {"sol"'))      # uszkodzony plik nie został nadpisany pustym

    def test_12_uszkodzona_lista_kolegow_nie_jest_nadpisywana_pusta(self):
        self.zaloguj()
        self.zadaj("POST", "/api/apex/koledzy-dodaj", {"imie": "Marek"})
        os.remove(os.path.join(self.A.kat, "koledzy.json.bak")) if os.path.exists(os.path.join(self.A.kat, "koledzy.json.bak")) else None
        self._zepsuj("koledzy.json", b"[{")
        kod, j, _ = self.zadaj("POST", "/api/apex/koledzy-dodaj", {"imie": "Nowy"})
        self.assertEqual(503, kod)
        with open(os.path.join(self.A.kat, "koledzy.json"), "rb") as f:
            self.assertEqual(b"[{", f.read())
        self.assertEqual(503, self.zadaj("GET", "/api/apex/koledzy")[0])

    def test_13_przerwany_zapis_zostawia_stary_plik_w_calosci(self):
        self.zaloguj()
        self.zadaj("POST", "/api/apex/ustawienia", {"tomtomKey": "PRZED"})
        p = os.path.join(self.A.kat, "ustawienia.json")
        with open(p, "rb") as f:
            przed = f.read()
        prawdziwe = os.replace

        def przerwane(a, b):
            if b == p:
                raise OSError(5, "Input/output error")           # proces „ginie” tuż przed podmianą
            return prawdziwe(a, b)
        os.replace = przerwane
        try:
            kod, j, _ = self.zadaj("POST", "/api/apex/ustawienia", {"tomtomKey": "PO"})
        finally:
            os.replace = prawdziwe
        self.assertEqual(507, kod)
        self.assertIn("Nic nie zostało zmienione", j["blad"])
        with open(p, "rb") as f:
            self.assertEqual(przed, f.read())
        self.assertFalse([x for x in os.listdir(self.A.kat) if x.endswith(".tmp")])
        self.assertEqual("PRZED", self.A.ust()["tomtomKey"])

    def test_14_brak_miejsca_na_dysku_to_jasny_blad_a_nie_utrata_danych(self):
        self.zaloguj()
        self.zadaj("POST", "/api/apex/koledzy-dodaj", {"imie": "Marek"})
        prawdziwe = os.fsync

        def pelny(fd):
            raise OSError(28, "No space left on device")
        os.fsync = pelny
        try:
            kod, j, _ = self.zadaj("POST", "/api/apex/koledzy-dodaj", {"imie": "Drugi"})
            kod2, j2, _ = self.zadaj("POST", "/api/apex/ustawienia", {"tomtomKey": "X"})
            kod3, j3, _ = self.zadaj("POST", "/api/nav/apex/log", surowe=b"dziennik", naglowki={"X-Klucz": "brak"})
        finally:
            os.fsync = prawdziwe
        self.assertEqual((507, 507), (kod, kod2))
        self.assertIn("No space left", j["blad"])
        self.assertEqual(["Marek"], [k["imie"] for k in self.A.koledzy()])
        self.assertFalse([x for x in os.listdir(self.A.kat) if x.endswith(".tmp")])

    def test_rownolegle_zapisy_ustawien_nie_gubia_zmian(self):
        self.zaloguj()
        bledy = []

        def pisz(pole, n):
            for i in range(n):
                kod = self.zadaj("POST", "/api/apex/ustawienia", {pole: "%s-%d" % (pole, i)})[0]
                if kod != 200:
                    bledy.append(kod)
        watki = [threading.Thread(target=pisz, args=(p, 15)) for p in ("tomtomKey", "hereKey", "googlePlacesKey", "ekipaAdmin")]
        [w.start() for w in watki]
        [w.join() for w in watki]
        u = self.A.ust()
        self.assertEqual([], bledy)
        self.assertEqual(["tomtomKey-14", "hereKey-14", "googlePlacesKey-14", "ekipaAdmin-14"], [u[x] for x in ("tomtomKey", "hereKey", "googlePlacesKey", "ekipaAdmin")])
        self.assertIn("pin", u)

    def test_start_po_przerwaniu_sprzata_i_konczy_podmiane_mapy(self):
        mk = self.A.mapa_kat
        with open(os.path.join(mk, "map.zip"), "wb") as f:
            f.write(b"x" * 100)
        with open(os.path.join(mk, "manifest.json"), "w") as f:
            json.dump({"sha256": "aa" * 32, "bytes": 50}, f)               # stary manifest (do poprzedniej paczki)
        with open(os.path.join(mk, "manifest.json.nowy"), "w") as f:
            json.dump({"sha256": "bb" * 32, "bytes": 100}, f)              # proces zginął między podmianą pliku a manifestu
        for n in ("map.zip.pobieranie",):
            with open(os.path.join(mk, n), "wb") as f:
                f.write(b"y" * 1000)
        with open(os.path.join(self.A.tmp, "wgrywany-aa.apk"), "wb") as f:
            f.write(b"z")
        with open(os.path.join(self.A.kat, "ustawienia.json.1234.tmp"), "wb") as f:
            f.write(b"{")
        a = apex.otworz(self.kat)
        self.assertEqual("bb" * 32, a.mapa_oferta()["sha256"])
        self.assertFalse(os.path.exists(os.path.join(mk, "map.zip.pobieranie")))
        self.assertEqual([], os.listdir(a.tmp))
        self.assertFalse([x for x in os.listdir(a.kat) if x.endswith(".tmp")])

    def test_dane_sprzed_1_7_sa_czytane_bez_migracji(self):
        """Pliki zapisane przez 1.6 (bez .bak, bez nowych pól) działają bez zmian."""
        sol = "00" * 16
        with open(os.path.join(self.A.kat, "ustawienia.json"), "w") as f:
            json.dump({"pin": {"sol": sol, "hash": self.A._hash_pin(PIN, sol)}, "kluczApp": "klucz-aplikacji-1.6", "agentStatusUrl": "http://x:1/apex-mapy/status.json"}, f)
        with open(os.path.join(self.A.kat, "koledzy.json"), "w") as f:
            json.dump([{"id": "ab12cd34", "imie": "Stary", "hash": hashlib.sha256(b"k").hexdigest(), "odwolany": False}], f)
        a = apex.otworz(self.kat)
        self.assertTrue(a.zaloguj(PIN, "10.0.0.1"))
        self.assertEqual("http://x:1/apex-mapy", a._agent_baza())
        self.assertEqual("ab12cd34", a.kolega_znajdz("k"))
        self.assertEqual(200, self.zadaj("GET", "/api/nav/apex/config", naglowki={"X-Klucz": "klucz-aplikacji-1.6"})[0])


# ---------------------------------------------------------------- B4: agent map

class AgentPolecenia(Podstawa):
    def test_1_agent_nie_odpowiada(self):
        self.zaloguj()
        self.zadaj("POST", "/api/apex/ustawienia", {"agentMapUrl": "http://127.0.0.1:9/apex-mapy"})
        kod, j, _ = self.zadaj("GET", "/api/apex/mapy")
        self.assertEqual(200, kod)
        self.assertNotIn("agent", j)
        self.assertIn("nie odpowiada", j["agent_blad"])
        kod, j, _ = self.zadaj("POST", "/api/apex/mapy-akcja", {"op": "buduj", "region": "polska"})
        self.assertEqual((502, False), (kod, j["ok"]))
        self.assertIn("nie zostało przyjęte", j["blad"])
        self.assertFalse(self.zadaj("GET", "/api/apex/agent-status")[1]["ok"])

    def test_2_agent_zwraca_bledny_json(self):
        self.zaloguj()
        ag = self.z_agentem()
        for zle in (b"<html>logowanie</html>", b"[1,2]", b'{"status": "bezcz'):
            ag.status = zle
            j = self.zadaj("GET", "/api/apex/mapy")[1]
            self.assertNotIn("agent", j, zle)
            self.assertTrue(j["agent_blad"])
            kod, j, _ = self.zadaj("POST", "/api/apex/mapy-akcja", {"op": "publikuj", "region": "polska", "potwierdzam": True})
            self.assertEqual(409, kod, zle)
        self.assertEqual([], ag.odebrane)

    def test_3_agent_zwraca_http_500_i_409(self):
        self.zaloguj()
        ag = self.z_agentem()
        ag.post = (500, "<h1>Internal</h1>", None)
        kod, j, _ = self.zadaj("POST", "/api/apex/mapy-akcja", {"op": "buduj", "region": "polska"})
        self.assertEqual((502, False), (kod, j["ok"]))
        self.assertIn("HTTP 500", j["blad"])
        ag.post = (409, "<p><b>Agent jest zajęty (trwa budowa, publikacja albo odświeżenie).</b></p>", None)
        kod, j, _ = self.zadaj("POST", "/api/apex/mapy-polecenie", {"op": "podpisz"})
        self.assertEqual(409, kod)                                  # 7/17: błąd podpisywania wraca z powodem agenta
        self.assertIn("Agent jest zajęty", j["blad"])
        ag.post = (403, "<p>Wymaga PIN-u.</p>", None)
        self.assertIn("nie wpuszcza Stacji", self.zadaj("POST", "/api/apex/mapy-polecenie", {"op": "budowa_zatrzymaj"})[1]["blad"])

    def test_4_przekierowanie_nie_jest_potwierdzeniem(self):
        self.zaloguj()
        ag = self.z_agentem()
        for loc in ("http://127.0.0.1:1/", "/", "/zaloguj", "/apex-mapy", ag.url + "/apex-mapy"):      # także „u siebie”: brak komunikatu = brak potwierdzenia
            for kod_p in (302, 303, 307):
                ag.post = (kod_p, "", loc)
                kod, j, _ = self.zadaj("POST", "/api/apex/mapy-akcja", {"op": "buduj", "region": "polska"})
                self.assertEqual((502, False), (kod, j["ok"]), loc)
                self.assertIn("przekierowaniem", j["blad"])
        # odczyt stanu też nie idzie za przekierowaniem: „gotowa” paczka z obcego adresu nie otwiera publikacji
        ag.status = ("kod", 302, ag.url + "/gdzie-indziej/status.json")
        kod, j, _ = self.zadaj("POST", "/api/apex/mapy-akcja", {"op": "publikuj", "region": "polska", "potwierdzam": True})
        self.assertEqual(409, kod)
        self.assertIn("odsyła pod inny adres", self.zadaj("GET", "/api/apex/mapy")[1]["agent_blad"])

    def test_17_odpowiedz_200_bez_potwierdzenia_nie_jest_sukcesem(self):
        self.zaloguj()
        ag = self.z_agentem()
        for html in ("<p><b>Nieznana operacja.</b></p>", "<p><b>Nieznany region.</b></p>", "<p><b>Publikacja wymaga zaznaczenia potwierdzenia.</b></p>",
                     "<html><h2>Mapy Apex: budowa i publikacja</h2><p>Zlecono coś kiedyś</p></html>", ""):
            ag.post = (200, html, None)
            kod, j, _ = self.zadaj("POST", "/api/apex/mapy-akcja", {"op": "buduj", "region": "polska"})
            self.assertEqual((502, False), (kod, j["ok"]), html)
        ag.post = (200, "<h2>Mapy</h2><p><b>Zlecono: buduj polska (stan odświeży się za chwilę).</b></p>", None)
        kod, j, _ = self.zadaj("POST", "/api/apex/mapy-akcja", {"op": "buduj", "region": "polska"})
        self.assertEqual((200, True), (kod, j["ok"]))
        self.assertIn("Zlecono: buduj polska", j["odp"])
        self.assertEqual(("/apex-mapy/akcja", {"op": "buduj", "id": "polska"}), ag.odebrane[-1])

    def test_17_profil_odrzucony_przez_agenta_nie_jest_zapisywany_w_stacji(self):
        self.zaloguj()
        ag = self.z_agentem()
        ag.post = (200, "<p><b>Profil niezapisany: nieznane pole.</b></p>", None)
        kod, j, _ = self.zadaj("POST", "/api/apex/mapy-profil", {"region": "polska", "budynki": "pelne", "pola": ["tunele"]})
        self.assertEqual(502, kod)
        self.assertEqual({}, self.A.mapy_wybor())
        ag.post = (200, "<p><b>Profil regionu polska zapisany (zadziała przy najbliższej budowie).</b></p>", None)
        kod, j, _ = self.zadaj("POST", "/api/apex/mapy-profil", {"region": "polska", "budynki": "pelne", "pola": ["tunele", "nieznane"]})
        self.assertEqual(200, kod)
        self.assertEqual(["tunele"], self.A.mapy_wybor()["polska"]["pola"])
        self.assertEqual({"id": "polska", "budynki": "pelne", "tunele": "tak"}, ag.odebrane[-1][1])

    def test_polecenia_api_potwierdzone_komunikatem(self):
        self.zaloguj()
        ag = self.z_agentem()
        ag.post = (200, "<p><b>Zapisano okno nocne budowy.</b></p>", None)
        kod, j, _ = self.zadaj("POST", "/api/apex/mapy-polecenie", {"op": "zadanie_termin", "id": "budowa-polska", "okno_od": "1", "okno_do": "6"})
        self.assertEqual((200, "Zapisano okno nocne budowy."), (kod, j["odp"]))
        ag.post = (200, "<html>strona bez komunikatu</html>", None)
        self.assertEqual(502, self.zadaj("POST", "/api/apex/mapy-polecenie", {"op": "parametr_ustaw", "id": "auto", "wartosc": "tak"})[0])


# ---------------------------------------------------------------- B5: bramka publikacji

class BramkaPublikacji(Podstawa):
    def publikuj(self, potwierdzam=True):
        return self.zadaj("POST", "/api/apex/mapy-akcja", {"op": "publikuj", "region": "polska", "potwierdzam": potwierdzam})

    def test_zgoda_bramki_przepuszcza_i_nie_udaje_ze_juz_opublikowano(self):
        self.zaloguj()
        ag = self.z_agentem()
        ag.status = dict(GOTOWA)
        ag.post = (200, "<p><b>Zlecono: publikuj polska (stan odświeży się za chwilę).</b></p>", None)
        self.assertEqual(400, self.publikuj(False)[0])
        self.assertEqual([], ag.odebrane)
        kod, j, _ = self.publikuj()
        self.assertEqual(200, kod)
        self.assertIn("jeszcze nie jest potwierdzenie publikacji", j["odp"])
        self.assertEqual({"op": "publikuj", "id": "polska", "potwierdzam": "tak", "sha256": SHA}, ag.odebrane[-1][1])

    def test_5_6_stary_agent_bez_bramki_nie_publikuje(self):
        self.zaloguj()
        ag = self.z_agentem()
        ag.status = {"status": "gotowa_do_publikacji", "region": "polska", "paczka": {"sha256": SHA}}     # agent sprzed bramek
        kod, j, _ = self.publikuj()
        self.assertEqual(409, kod)
        self.assertIn("bramka_publikacji", j["blad"])
        self.assertEqual([], ag.odebrane)

    def test_7_bramka_odmawia_z_powodami(self):
        self.zaloguj()
        ag = self.z_agentem()
        ag.status = dict(GOTOWA, bramka_publikacji={"dozwolone": False, "powody": ["brak podpisu", "konsument: nie_wykonano"]})
        kod, j, _ = self.publikuj()
        self.assertEqual(409, kod)
        self.assertIn("brak podpisu; konsument: nie_wykonano", j["blad"])
        for zle in ("tak", 1, None, "true"):                        # tylko jawne true jest zgodą
            ag.status = dict(GOTOWA, bramka_publikacji={"dozwolone": zle})
            self.assertEqual(409, self.publikuj()[0], zle)
        self.assertEqual([], ag.odebrane)

    def test_7_niezaliczone_albo_nieczytelne_kontrole_blokuja(self):
        self.zaloguj()
        ag = self.z_agentem()
        for bramki in ([{"id": "dataset", "stan": "blad"}], [{"id": "poi", "stan": "FAIL"}], [{"id": "x", "stan": "zablokowane"}], "ok", ["tekst"], {"a": 1}):
            ag.status = dict(GOTOWA, bramki=bramki)
            self.assertEqual(409, self.publikuj()[0], bramki)
        self.assertEqual([], ag.odebrane)

    def test_8_stan_nieaktualny_albo_niepelny_blokuje(self):
        self.zaloguj()
        ag = self.z_agentem()
        przypadki = {"status": "bezczynny", "region": "slowacja", "paczka": {"sha256": "krótka"}}
        for pole, wartosc in przypadki.items():
            ag.status = dict(GOTOWA, **{pole: wartosc})
            kod, j, _ = self.publikuj()
            self.assertEqual(409, kod, pole)
        ag.status = {k: v for k, v in GOTOWA.items() if k != "paczka"}
        self.assertEqual(409, self.publikuj()[0])
        ag.status = dict(GOTOWA, status="buduje")                    # agent zaczął nową budowę: stara zgoda bramki nie obowiązuje
        self.assertIn("nie zgłasza paczki gotowej", self.publikuj()[1]["blad"])
        self.assertEqual([], ag.odebrane)

    def test_1_agent_niedostepny_przy_publikacji(self):
        self.zaloguj()
        ag = self.z_agentem()
        ag.status = ("kod", 500)
        self.assertEqual(409, self.publikuj()[0])
        ag.srv.shutdown()
        ag.srv.server_close()
        kod, j, _ = self.publikuj()
        self.assertEqual(409, kod)
        self.assertIn("nie ma potwierdzenia gotowości", j["blad"])

    def test_bramki_nie_da_sie_obejsc_inna_droga(self):
        self.zaloguj()
        ag = self.z_agentem()
        ag.status = dict(GOTOWA, bramka_publikacji={"dozwolone": False, "powody": ["nie"]})
        for cialo in ({"op": "publikuj"}, {"op": "publikuj", "potwierdzam": True}, {"op": "publikuj", "id": "polska", "potwierdzam": True, "wymus": True}):
            self.assertEqual(400, self.zadaj("POST", "/api/apex/mapy-polecenie", cialo)[0])       # „publikuj” nie istnieje w API poleceń
        self.assertEqual(409, self.zadaj("POST", "/api/apex/mapy-akcja", {"op": "publikuj", "region": "polska", "potwierdzam": True, "wymus": True, "bramka": False})[0])
        self.assertEqual([], ag.odebrane)


# ---------------------------------------------------------------- D: diagnostyka

class Diagnostyka(Podstawa):
    POLA = {"id", "nazwa", "status", "zrodlo", "sprawdzono", "wiek_s", "komunikat", "dostepna", "blad", "trwalo_ms"}

    def d(self):
        w = self.A.diagnostyka(swieza=True)
        return {u["id"]: u for u in w["uslugi"]}, w

    def test_ksztalt_i_piec_stanow(self):
        self.zaloguj()
        kod, j, _ = self.zadaj("GET", "/api/apex/diagnostyka?teraz=1")
        self.assertEqual(200, kod)
        self.assertEqual(14, len(j["uslugi"]))
        for u in j["uslugi"]:
            self.assertEqual(self.POLA, set(u), u["id"])
            self.assertIn(u["status"], ("OK", "DEGRADED", "ERROR", "UNKNOWN", "DISABLED"))
            self.assertTrue(u["komunikat"] and u["zrodlo"] and u["nazwa"], u["id"])
        self.assertEqual(14, sum(j["podsumowanie"].values()))
        self.assertTrue(self.zadaj("GET", "/api/apex/diagnostyka")[1]["z_pamieci"])      # drugi odczyt w 15 s z pamięci, oznaczony

    def test_nic_nie_skonfigurowane_to_wylaczone_albo_blad_nigdy_ok(self):
        self.zadaj("POST", "/api/apex/pin", {"pin": PIN}, sesja=False)
        u = self.A.ust()
        u["agentMapUrl"] = "http://127.0.0.1:9/apex-mapy"
        self.A.zapisz_ust(u)
        self.katalog = None                                             # katalog odpowiada błędem
        d, _ = self.d()
        self.assertEqual("DISABLED", d["tablet"]["status"])            # brak klucza aplikacji
        for ident in ("dodatek", "silnik_map", "korki_tomtom", "korki_here", "paliwo_google"):
            self.assertEqual("DISABLED", d[ident]["status"], ident)
        self.assertEqual(("ERROR", False), (d["agent_map"]["status"], d["agent_map"]["dostepna"]))
        self.assertEqual(("ERROR", False), (d["katalog"]["status"], d["katalog"]["dostepna"]))
        self.assertEqual(("ERROR", False), (d["ekipa"]["status"], d["ekipa"]["dostepna"]))
        self.assertEqual("DEGRADED", d["mapa_stacja"]["status"])        # brak mapy na Stacji
        self.assertEqual("OK", d["stacja"]["status"])
        self.assertEqual({"stacja", "koledzy"}, {k for k, v in d.items() if v["status"] == "OK"} - {"mapy_koledzy", "aktualizator"})

    def test_tablet_swiezy_kontakt_ok_stary_nieznany(self):
        u = self.A.ust()
        u["kluczApp"] = "klucz-aplikacji-123"
        self.A.zapisz_ust(u)
        d, _ = self.d()
        self.assertEqual("UNKNOWN", d["tablet"]["status"])              # jeszcze się nie łączył
        self.assertEqual(200, self.zadaj("GET", "/api/nav/apex/config", naglowki={"X-Klucz": "klucz-aplikacji-123", "User-Agent": "Apex/1.0.11"})[0])
        d, _ = self.d()
        self.assertEqual("OK", d["tablet"]["status"])
        self.assertIn("Apex 1.0.11", d["tablet"]["komunikat"])
        self.A.kontakt["ts"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 26 * 3600))
        d, _ = self.d()
        self.assertEqual("UNKNOWN", d["tablet"]["status"])              # stary kontakt nie udaje bieżącego
        self.assertGreater(d["tablet"]["wiek_s"], 25 * 3600)
        self.assertIn("26 h temu", d["tablet"]["komunikat"])

    def test_agent_ok_blad_i_stan_ktory_stoi(self):
        ag = self.z_agentem()
        ag.status = {"status": "bezczynny", "zmieniono": time.strftime("%Y-%m-%d %H:%M:%S")}
        self.assertEqual("OK", self.d()[0]["agent_map"]["status"])
        ag.status = {"status": "blad", "blad": "brak miejsca na dysku Roboczy"}
        a = self.d()[0]["agent_map"]
        self.assertEqual(("DEGRADED", True), (a["status"], a["dostepna"]))      # usługa odpowiada, ale ostatnia operacja się nie udała
        self.assertIn("brak miejsca na dysku Roboczy", a["komunikat"])
        ag.status = {"status": "buduje", "zmieniono": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 20 * 3600))}
        a = self.d()[0]["agent_map"]
        self.assertEqual("DEGRADED", a["status"])                                 # 8: stan „buduje” bez zmian od 20 h
        self.assertGreater(a["wiek_s"], 19 * 3600)
        ag.status = {"ok": True}                                                   # odpowiada, ale to nie stan agenta
        self.assertEqual(("ERROR", True), (self.d()[0]["agent_map"]["status"], self.d()[0]["agent_map"]["dostepna"]))
        ag.status = b"<html>"
        self.assertEqual("ERROR", self.d()[0]["agent_map"]["status"])

    def test_ekipa_sam_port_to_nieznany_a_dzialanie_wymaga_prawdziwej_odpowiedzi(self):
        stan = {"kod": 200, "cialo": b'{"uwagi": [{"id": "1"}]}'}

        class E(BaseHTTPRequestHandler):
            def log_message(self, *x): pass

            def do_POST(h):
                h.rfile.read(int(h.headers.get("Content-Length") or 0))
                h.send_response(stan["kod"])
                h.send_header("Content-Length", str(len(stan["cialo"])))
                h.end_headers()
                h.wfile.write(stan["cialo"])
        e = serwer(E)
        self.addCleanup(e.shutdown)
        apex.EKIPA_URL = "http://127.0.0.1:%d" % e.server_port
        x = self.d()[0]["ekipa"]
        self.assertEqual(("UNKNOWN", True), (x["status"], x["dostepna"]))         # port odpowiada ≠ serwis działa
        u = self.A.ust()
        u["ekipaAdmin"] = "klucz-ekipy"
        self.A.zapisz_ust(u)
        self.assertEqual("OK", self.d()[0]["ekipa"]["status"])
        stan["kod"] = 401
        x = self.d()[0]["ekipa"]
        self.assertEqual(("DEGRADED", True), (x["status"], x["dostepna"]))
        stan.update(kod=500)
        self.assertEqual("ERROR", self.d()[0]["ekipa"]["status"])
        stan.update(kod=200, cialo=b"<html>to nie Ekipa</html>")
        self.assertNotEqual("OK", self.d()[0]["ekipa"]["status"])                 # sam kod 200 nie wystarcza

    def test_dodatek_zly_klucz_i_brak_odpowiedzi(self):
        stan = {"kod": 200}

        class Dod(BaseHTTPRequestHandler):
            def log_message(self, *x): pass

            def do_GET(h):
                c = b'{"zuzycie": {}}'
                h.send_response(stan["kod"])
                h.send_header("Content-Length", str(len(c)))
                h.end_headers()
                h.wfile.write(c)
        dsrv = dodatek_zastepczy.uruchom(Dod, "klucz-ekranu")
        self.addCleanup(dsrv.shutdown)
        u = self.A.ust()
        u.update(dodatekUrl="http://127.0.0.1:%d" % dsrv.server_port, dodatekKlucz="klucz-ekranu")
        self.A.zapisz_ust(u)
        self.assertEqual("OK", self.d()[0]["dodatek"]["status"])
        stan["kod"] = 401
        self.assertEqual(("DEGRADED", True), (self.d()[0]["dodatek"]["status"], self.d()[0]["dodatek"]["dostepna"]))
        u["dodatekUrl"] = "http://127.0.0.1:9"
        self.A.zapisz_ust(u)
        self.assertEqual(("ERROR", False), (self.d()[0]["dodatek"]["status"], self.d()[0]["dodatek"]["dostepna"]))

    def test_kontrola_ktora_wisi_daje_nieznany_a_nie_blokuje_strony(self):
        self.A.DIAG_LIMIT_S = 1
        self.A._d_koledzy = lambda: time.sleep(5) or {"status": "OK", "komunikat": "za późno"}
        self.A._d_ekipa = lambda: 1 / 0
        t0 = time.time()
        d, _ = self.d()
        self.assertLess(time.time() - t0, 4)
        self.assertEqual("UNKNOWN", d["koledzy"]["status"])
        self.assertIn("nie zdążyła", d["koledzy"]["komunikat"])
        self.assertEqual("UNKNOWN", d["ekipa"]["status"])                           # błąd samej kontroli to brak wiedzy, nie „działa”

    def test_klucz_ustawiony_nie_znaczy_dziala(self):
        u = self.A.ust()
        u.update(tomtomKey="t", googlePlacesKey="g", placesLimitDobowy=1)
        self.A.zapisz_ust(u)
        d, _ = self.d()
        self.assertEqual("UNKNOWN", d["korki_tomtom"]["status"])
        self.assertEqual("UNKNOWN", d["paliwo_google"]["status"])
        apex._zapisz_json(os.path.join(self.A.kat, "places_licznik.json"), {"dzien": time.strftime("%Y-%m-%d"), "n": 1})
        self.assertEqual("DEGRADED", self.d()[0]["paliwo_google"]["status"])

    def test_stare_uslugi_dalej_w_starym_ksztalcie(self):
        self.zaloguj()
        j = self.zadaj("GET", "/api/apex/uslugi")[1]
        self.assertEqual({"ekipa", "mapa", "places_dzis", "korki", "tomtom", "here"}, set(j))


# ---------------------------------------------------------------- mapy na Stacji, koledzy, aktualizator

def zip_z_mapa(rozmiar=300000):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_STORED) as z:
        z.writestr("map.pmtiles", os.urandom(rozmiar))
        z.writestr("manifest.json", "{}")
    return b.getvalue()


class MapyIKoledzy(Podstawa):
    def _zrodlo(self, zip_, urwij_po=None, zawsze=False, czekaj=None):
        """Serwer „GitHuba” z paczką. urwij_po = po tylu bajtach pierwsze połączenie się urywa (zawsze=True: każde)."""
        licznik = {"n": 0}
        t = self

        class G(BaseHTTPRequestHandler):
            def log_message(self, *x): pass

            def do_GET(h):
                licznik["n"] += 1
                if czekaj:
                    czekaj.wait(10)
                od = 0
                r = h.headers.get("Range")
                if r:
                    od = int(r.split("=")[1].split("-")[0])
                dane = zip_[od:]
                h.send_response(206 if r else 200)
                h.send_header("Content-Length", str(len(dane)))
                h.end_headers()
                if urwij_po is not None and (zawsze or licznik["n"] == 1):
                    h.wfile.write(dane[:urwij_po])
                    h.wfile.flush()
                    h.connection.close()
                    return
                h.wfile.write(dane)
        g = serwer(G)
        self.addCleanup(g.shutdown)
        sha = hashlib.sha256(zip_).hexdigest()
        self.katalog = {"mapy": [{"id": "polska", "nazwa": "Polska", "data": "2026-12-20", "bytes": len(zip_), "sha256": sha,
                                  "url": "https://github.test/x/releases/download/mapa-1/apex-polska.zip"}]}
        otworz = urllib.request.urlopen

        def przez(r, timeout=None):
            adres = r if isinstance(r, str) else r.full_url
            if adres.startswith("https://github.test/"):
                return otworz(urllib.request.Request("http://127.0.0.1:%d/p" % g.server_port, headers=dict(r.header_items())), timeout=timeout)
            return otworz(r, timeout=timeout)
        apex.urllib.request.urlopen = przez
        self.addCleanup(lambda: setattr(apex.urllib.request, "urlopen", otworz))
        return sha, licznik

    def _stara_mapa(self):
        with open(os.path.join(self.A.mapa_kat, "map.zip"), "wb") as f:
            f.write(b"stara" * 20)
        apex._zapisz_json(os.path.join(self.A.mapa_kat, "manifest.json"), {"sha256": "cc" * 32, "bytes": 100, "region": "Polska", "built": "2026-12-01"})

    def test_15_przerwane_pobieranie_jest_wznawiane(self):
        zip_ = zip_z_mapa()
        sha, licznik = self._zrodlo(zip_, urwij_po=100000)
        self._stara_mapa()
        self.assertIn("jest na Stacji", self.A.mapa_pobierz("polska"))
        self.assertEqual(sha, self.A.mapa_oferta()["sha256"])
        self.assertGreaterEqual(licznik["n"], 2)                      # drugie połączenie dociągnęło resztę (Range)

    def test_15_pobieranie_ktore_ciagle_sie_urywa_zostawia_stara_mape(self):
        zip_ = zip_z_mapa()
        self._zrodlo(zip_, urwij_po=0, zawsze=True)
        self._stara_mapa()
        with self.assertRaises(apex.BladApex):
            self.A.mapa_pobierz("polska")
        self.assertEqual("cc" * 32, self.A.mapa_oferta()["sha256"])   # tablet dalej dostaje dobrą, starą mapę
        self.assertFalse(os.path.exists(os.path.join(self.A.mapa_kat, "map.zip.pobieranie")))
        self.assertEqual("blad", self.A.pobieranie["stan"])
        d = next(x for x in self.A.diagnostyka(swieza=True)["uslugi"] if x["id"] == "mapa_stacja")
        self.assertEqual("DEGRADED", d["status"])                      # nieudane pobieranie widać, nie jest „OK”
        self.assertIn("nie powiodło się", d["komunikat"])

    def test_aktualizator_czeka_gdy_trwa_pobieranie(self):
        zip_ = zip_z_mapa(50000)
        czekaj = threading.Event()
        self._zrodlo(zip_, czekaj=czekaj)
        stan = lambda: json.loads(urllib.request.urlopen(self.baza + "/api/stan").read())
        self.assertIn('"zadanie": null', json.dumps(stan()))           # warunek z instaluj.sh: restart dozwolony
        w = threading.Thread(target=self.A.mapa_pobierz, args=("polska",))
        w.start()
        try:
            for _ in range(100):
                if self.A.blokada_mapy.locked():
                    break
                time.sleep(0.02)
            self.assertEqual("pobieranie mapy z katalogu", stan()["zadanie"])
            self.assertNotIn('"zadanie": null', json.dumps(stan()))    # aktualizator czeka
        finally:
            czekaj.set()
            w.join(15)
        self.assertIsNone(stan()["zadanie"])
        d = next(x for x in self.A.diagnostyka(swieza=True)["uslugi"] if x["id"] == "mapa_stacja")
        self.assertEqual("OK", d["status"])
        self.assertIn("zgodna z katalogiem", d["komunikat"])

    def test_16_kolega_dostep_i_odwolanie_klucza(self):
        self.zaloguj()
        zip_ = zip_z_mapa(40000)
        with open(os.path.join(self.A.mapa_kat, "map.zip"), "wb") as f:
            f.write(zip_)
        apex._zapisz_json(os.path.join(self.A.mapa_kat, "manifest.json"), {"sha256": hashlib.sha256(zip_).hexdigest(), "bytes": len(zip_)})
        self.zadaj("POST", "/api/apex/ustawienia", {"mapyUrlZew": "https://mapy.test"})
        m = ThreadingHTTPServer(("127.0.0.1", 0), apex._MapyH)
        threading.Thread(target=m.serve_forever, daemon=True).start()
        self.addCleanup(m.shutdown)
        pub = "http://127.0.0.1:%d" % m.server_port

        def publ(metoda, sc, dane=None, klucz=None):
            r = urllib.request.Request(pub + sc, data=json.dumps(dane).encode() if dane is not None else None, method=metoda,
                                       headers={"X-Klucz-Map": klucz} if klucz else {})
            try:
                with urllib.request.urlopen(r, timeout=10) as f:
                    return f.status, f.read()
            except urllib.error.HTTPError as e:
                return e.code, e.read()
        kod, j, _ = self.zadaj("POST", "/api/apex/koledzy-dodaj", {"imie": "Marek"})
        kid, kod_zapr = j["id"], j["kod"]
        self.assertEqual(403, publ("POST", "/m/join", {"kod": "ZZZZ-ZZZZ"})[0])
        k, t = publ("POST", "/m/join", {"kod": kod_zapr})
        klucz = json.loads(t)["mk"]
        self.assertEqual(403, publ("POST", "/m/join", {"kod": kod_zapr})[0])            # kod jednorazowy
        self.assertEqual(401, publ("GET", "/m/manifest.json")[0])
        self.assertEqual(401, publ("GET", "/m/map.zip", klucz="zgadywany")[0])
        self.assertEqual(200, publ("GET", "/m/manifest.json", klucz=klucz)[0])
        k, dane = publ("GET", "/m/map.zip", klucz=klucz)
        self.assertEqual((200, zip_), (k, dane))
        for sc in ("/api/apex/stan", "/api/apex/sekrety", "/apex", "/api/nav/apex/config", "/m/../api/apex/stan"):
            self.assertEqual(404, publ("GET", sc, klucz=klucz)[0], sc)                   # publiczny serwer nie podaje nic poza mapą
        self.assertEqual(200, self.zadaj("POST", "/api/apex/koledzy-odwolaj", {"id": kid})[0])
        self.assertEqual(401, publ("GET", "/m/manifest.json", klucz=klucz)[0])           # odwołany klucz przestaje działać od razu
        self.assertEqual(401, publ("GET", "/m/map.zip", klucz=klucz)[0])
        self.assertEqual("odwołany", self.zadaj("GET", "/api/apex/koledzy")[1]["koledzy"][0]["stan"])
        self.assertEqual(404, self.zadaj("POST", "/api/apex/koledzy-odwolaj", {"id": "nie-ma"})[0])

    def test_tablet_pelny_przeplyw_kluczem_aplikacji(self):
        self.zaloguj()
        self.assertEqual(401, self.zadaj("GET", "/api/nav/apex/config", sesja=False)[0])
        self.zadaj("POST", "/api/apex/ustawienia", {"kluczApp": "generuj", "tomtomKey": "TT"})
        klucz = self.zadaj("GET", "/api/apex/sekrety")[1]["kluczApp"]
        K = {"X-Klucz": klucz, "User-Agent": "Apex/1.0.11"}
        self.assertEqual(401, self.zadaj("GET", "/api/nav/apex/config", naglowki={"X-Klucz": klucz[:-1] + ("y" if klucz.endswith("x") else "x")}, sesja=False)[0])
        self.assertEqual(401, self.zadaj("GET", "/api/nav/apex/config", naglowki={"X-Sesja": self.sesja}, sesja=False)[0])     # sesja panelu to nie klucz aplikacji
        kod, j, _ = self.zadaj("GET", "/api/nav/apex/config", naglowki=K, sesja=False)
        self.assertEqual((200, "TT"), (kod, j["tomtomKey"]))
        self.assertEqual(404, self.zadaj("GET", "/api/nav/apex/manifest.json", naglowki=K, sesja=False)[0])                    # brak mapy = 404, nie pusty sukces
        self.assertEqual(200, self.zadaj("POST", "/api/nav/apex/kopia", {"trasy": [1]}, naglowki=K, sesja=False)[0])
        self.assertEqual(400, self.zadaj("POST", "/api/nav/apex/kopia", surowe=b"{}", naglowki=K, sesja=False)[0])             # pusta kopia nie wypiera dobrej
        self.assertEqual({"trasy": [1]}, self.zadaj("GET", "/api/nav/apex/kopia", naglowki=K, sesja=False)[1])
        self.assertEqual(200, self.zadaj("POST", "/api/nav/apex/log", surowe=b"linia dziennika", naglowki=K, sesja=False)[0])
        self.assertEqual(401, self.zadaj("GET", "/api/apex/sekrety", naglowki=K, sesja=False)[0])                             # klucz aplikacji nie otwiera panelu
        self.assertEqual("1.0.11", self.zadaj("GET", "/api/apex/stan")[1]["kontakt"]["wersja"])


if __name__ == "__main__":
    unittest.main()
