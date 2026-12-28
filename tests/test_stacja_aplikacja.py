#!/usr/bin/env python3
"""Stacja 1.8: „Aplikacja dla kolegów” na prawdziwym serwerze Stacji w katalogu tymczasowym, z atrapą Maca (panel agenta).
Sprawdza: nic nie wychodzi bez potwierdzenia i zgody Maca, zmiana wersji w trakcie, uszkodzony plik, stary panel na Macu, ekran w przeglądarce.
Uruchomienie: NODE_PATH=$(npm root -g) python3 tests/test_stacja_aplikacja.py (bez Playwrighta część ekranowa jest pomijana)."""
import hashlib
import json
import os
import subprocess
import sys
import time
import unittest
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_stacja_17 as T                    # noqa: E402
import test_stacja_17_przegladarka as TP      # noqa: E402

SKRYPT = os.path.join(HERE, "stacja_demo", "aplikacja18.js")
PLIK = b"udawany plik apk 1.0.32"
SUMA = hashlib.sha256(PLIK).hexdigest()
U_KOLEGOW = {"versionCode": 510, "versionName": "1.0.0", "sha256": "cd" * 32, "zmiany": ["a"]}
ZMIANY = ["Panel interkomu", "Mapa sama się przybliża <b>wolno</b>"]


class Mac:
    """Panel na Macu: /aplikacja.json i zlecenie /akcja. `odp`: "zgoda", "odmowa", "stary" (HTML), "nie_ma" (404), "inna_suma"."""

    def __init__(self, test):
        self.ag, self.odp, self.stan, self.pytania, self.u, self.wolno = test.z_agentem(), "zgoda", {"status": "brak"}, [], dict(U_KOLEGOW), 0
        m, klasa = self, self.ag.srv.RequestHandlerClass
        get, post = klasa.do_GET, klasa.do_POST

        def do_GET(h):
            u = urllib.parse.urlsplit(h.path)
            if u.path != "/apex-mapy/aplikacja.json":
                return get(h)
            q = dict(urllib.parse.parse_qsl(u.query))
            m.pytania.append(q)
            if m.odp == "stary":
                return h._wyslij(200, b"<html>panel</html>")
            if m.odp == "nie_ma":
                return h._wyslij(404, b"")
            d = {"stan": m.stan, "u_kolegow": m.u, "zrodla": "oferta"}
            if q:
                zgoda = m.odp != "odmowa"
                d.update(bramka={"dozwolone": zgoda, "powody": [] if zgoda else ["Kontrola po budowie: brak wyniku"],
                                 "sha256": "ee" * 32 if m.odp == "inna_suma" else q["sha256"], "versionCode": int(q["kod"])},
                         kontrole=[{"id": "podpis", "stan": "ok", "opis": "podpis Adriana"}, {"id": "budowa", "stan": "ok" if zgoda else "blad", "opis": "18 z 18"}],
                         zmiany=ZMIANY)
            h._wyslij(200, json.dumps(d).encode(), typ="application/json")

        def do_POST(h):
            time.sleep(m.wolno)
            post(h)
        klasa.do_GET, klasa.do_POST = do_GET, do_POST
        self.ag.post = (200, "<p id=komunikat><b>Zlecono: publikacja Apex (kod 542) dla kolegów.</b></p>", None)

    @property
    def zlecenia(self):
        return [p for s, p in self.ag.odebrane if p.get("op") == "aplikacja_publikuj"]


class Podstawa(T.Podstawa):
    def wersja(self, vc=542, vn="1.0.32", reczne=False, tresc=PLIK):
        d = os.path.join(self.A.wersje, str(vc))
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "apex.apk"), "wb") as f:
            f.write(tresc)
        T.apex._zapisz_json(os.path.join(d, "meta.json"), {"versionCode": vc, "versionName": vn, "bytes": len(tresc), "sha256": hashlib.sha256(tresc).hexdigest(),
                                                            "dodano": "2026-12-28 23:02:37", "reczne": reczne})
        u = self.A.ust(); u["apkAktywne"] = True; self.A.zapisz_ust(u)

    def setUp(self):
        super().setUp()
        self.zaloguj()
        self.mac = Mac(self)
        self.katalog = {"mapy": [], "aplikacja": U_KOLEGOW}

    def czytaj(self):
        kod, j, _ = self.zadaj("GET", "/api/apex/aplikacja-kolegow")
        self.assertEqual(200, kod, j)
        return j

    def publikuj(self, vc=542, sha=SUMA, potwierdz=True):
        return self.zadaj("POST", "/api/apex/aplikacja-opublikuj", {"versionCode": vc, "sha256": sha, "potwierdz": potwierdz})[:2]


class Serwer(Podstawa):
    def test_zgoda_maca_i_zlecenie(self):
        self.wersja()
        j = self.czytaj()
        self.assertEqual((True, [], "1.0.0", "1.0.32", ZMIANY, "oferta"),
                         (j["mozna"], j["powody"], j["u_kolegow"]["versionName"], j["biezaca"]["versionName"], j["zmiany"], j["zrodla"]))
        self.assertEqual([{"kod": "542", "sha256": SUMA}], self.mac.pytania)
        self.assertEqual([], self.mac.zlecenia)                                     # samo otwarcie strony niczego nie zleca
        kod, j = self.publikuj()
        self.assertEqual(200, kod, j); self.assertIn("Zlecono", j["odp"])
        self.assertEqual([{"op": "aplikacja_publikuj", "kod": "542", "sha256": SUMA, "potwierdzam": "tak"}], self.mac.zlecenia)

    def test_bez_potwierdzenia_i_po_zmianie_wersji_nic_nie_wychodzi(self):
        self.wersja()
        for p in (False, None, "tak", 1):
            self.assertEqual(400, self.publikuj(potwierdz=p)[0], p)
        self.assertEqual(409, self.publikuj(sha="ee" * 32)[0])
        self.assertEqual(409, self.publikuj(vc=541)[0])
        self.wersja(543, "1.0.33", tresc=b"nowsza")                                # strona otwarta przy 1.0.32, a bieżąca jest już 1.0.33
        self.A.ustaw_biezaca(543)
        kod, j = self.publikuj()
        self.assertEqual(409, kod); self.assertIn("zmieniła się", j["blad"])
        self.assertEqual([], self.mac.zlecenia)

    def test_uszkodzony_i_reczny_plik(self):
        self.wersja()
        with open(os.path.join(self.A.wersje, "542", "apex.apk"), "ab") as f:
            f.write(b"x")
        kod, j = self.publikuj()
        self.assertEqual(409, kod); self.assertIn("uszkodzony", j["blad"])
        self.wersja(reczne=True)
        j = self.czytaj()
        self.assertFalse(j["mozna"]); self.assertIn("ręcznie", j["powody"][0])
        self.assertEqual(409, self.publikuj()[0])
        self.assertEqual([], self.mac.zlecenia)

    def test_kazdy_brak_zgody_to_odmowa_z_powodem(self):
        self.wersja()
        for odp, tekst in (("odmowa", "Kontrola po budowie"), ("inna_suma", "nie potwierdził"), ("stary", "aktualizacja panelu"), ("nie_ma", "aktualizacja panelu")):
            self.mac.odp = odp
            j = self.czytaj()
            self.assertIs(False, j["mozna"], odp); self.assertIn(tekst, j["powody"][0], odp)
            self.assertEqual("1.0.0", j["u_kolegow"]["versionName"], odp)            # bez Maca numer u kolegów jest z publicznego katalogu
        self.mac.ag.srv.shutdown(); self.mac.ag.srv.server_close()
        j = self.czytaj()
        self.assertFalse(j["mozna"]); self.assertIn("nie odpowiada", j["powody"][0])
        self.assertNotEqual(200, self.publikuj()[0])

    def test_odmowa_przy_zleceniu_nie_udaje_sukcesu(self):
        self.wersja()
        for post, tekst in (((409, "<p id=komunikat><b>Publikacja odrzucona: koledzy mają już tę wersję.</b></p>", None), "koledzy mają już"),
                            ((200, "<p id=komunikat><b>Nieznana operacja.</b></p>", None), ""), ((302, "", "http://127.0.0.1:9/"), ""), ((500, "", None), "")):
            self.mac.ag.post = post
            kod, j = self.publikuj()
            self.assertGreaterEqual(kod, 400, post); self.assertIn(tekst, j["blad"])

    def test_brak_wersji_na_stacji(self):
        j = self.czytaj()
        self.assertEqual((None, False, [{}]), (j["biezaca"], j["mozna"], self.mac.pytania))
        self.assertEqual(409, self.publikuj()[0])


@unittest.skipUnless(TP.jest_playwright(), "brak node albo Playwrighta (NODE_PATH=$(npm root -g))")
class Ekran(Podstawa):
    def test_karta_i_potwierdzenie_na_telefonie_i_komputerze(self):
        self.wersja()
        t, mac = self, self.mac
        mac.wolno = 0.6

        class Ster(T.BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def _ok(h, d):
                c = json.dumps(d).encode()
                h.send_response(200); h.send_header("Content-Length", str(len(c))); h.end_headers(); h.wfile.write(c)

            def do_GET(h):
                h._ok({"zlecenia": len(mac.zlecenia)})

            def do_POST(h):
                d = json.loads(h.rfile.read(int(h.headers.get("Content-Length") or 0)))
                mac.odp = d.get("odp", mac.odp)
                mac.stan = d.get("stan", mac.stan)
                mac.u = d.get("u", mac.u)
                if d.get("zeruj"):
                    del mac.ag.odebrane[:]
                    t.A.proby.clear()
                h._ok({"ok": True})
        s = T.serwer(Ster)
        self.addCleanup(s.shutdown)
        w = subprocess.run(["node", SKRYPT, self.baza, "http://127.0.0.1:%d/" % s.server_port, SUMA], capture_output=True, text=True, timeout=240)
        print(w.stdout[-4000:])
        self.assertEqual(0, w.returncode, (w.stdout + w.stderr)[-3000:])
        self.assertEqual(15, w.stdout.count("ok  "))        # 5 kroków: telefon jasny, telefon ciemny, komputer jasny
        self.assertNotIn("ZLE", w.stdout)


if __name__ == "__main__":
    unittest.main()
