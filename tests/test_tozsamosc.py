#!/usr/bin/env python3
"""SEC-02 (audyt 31.12.2026): dowód tożsamości i szyfrowane wejście Stacji oraz dodatku. Wszystko lokalnie, w katalogach tymczasowych."""
import hashlib
import hmac
import http.client
import importlib.util
import json
import os
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
_T = tempfile.mkdtemp(prefix="tozsamosc-")
_przed = os.environ.get("STACJA_KATALOG")
os.environ["STACJA_KATALOG"] = os.path.join(_T, "st")
os.makedirs(os.environ["STACJA_KATALOG"], exist_ok=True)
sys.path.insert(0, os.path.join(HERE, "..", "stacja"))
_spec = importlib.util.spec_from_file_location("stacja_t", os.path.join(HERE, "..", "stacja", "stacja.py"))
S = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(S)
if _przed is None:      # inne testy w tym samym procesie mają własny katalog
    del os.environ["STACJA_KATALOG"]
else:
    os.environ["STACJA_KATALOG"] = _przed
T = S.tozsamosc
KLUCZ = "klucz-testowy-stacji-123"
N = "0123456789abcdef" * 2


def pobierz(url, naglowki=None):
    ctx = ssl._create_unverified_context()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=naglowki or {}), timeout=5, context=ctx) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def spki_z_gniazda(port):
    with socket.create_connection(("127.0.0.1", port), 5) as s, ssl._create_unverified_context().wrap_socket(s) as t:
        pem = ssl.DER_cert_to_PEM_cert(t.getpeercert(True))
    pub = subprocess.run(["openssl", "x509", "-noout", "-pubkey"], input=pem.encode(), capture_output=True, check=True).stdout
    der = subprocess.run(["openssl", "pkey", "-pubin", "-outform", "DER"], input=pub, capture_output=True, check=True).stdout
    return hashlib.sha256(der).hexdigest()


def oczekiwany(klucz, n, port, spki):
    k = hashlib.sha256(klucz.encode()).hexdigest().encode()
    return hmac.new(k, f"apex-tozsamosc/1\n{n}\n{port}\n{spki}".encode(), hashlib.sha256).hexdigest()


class Wspolne:
    """Te same sprawdzenia dla Stacji i dodatku; klasa pochodna daje http, tls (adresy) i klucz."""

    def pytaj(self, n=N, naglowki=None):
        kod, tresc = pobierz(self.http + "/api/nav/apex/tozsamosc?n=" + n, naglowki)
        return kod, json.loads(tresc)

    def test_dowod_zgadza_sie_z_certyfikatem_i_kluczem(self):
        kod, o = self.pytaj()
        self.assertEqual(kod, 200)
        self.assertEqual(o["spki"], spki_z_gniazda(o["port"]))
        self.assertIn(oczekiwany(self.klucz, N, o["port"], o["spki"]), o["dowody"])
        self.assertNotIn(oczekiwany("inny-klucz-ktorego-nie-ma", N, o["port"], o["spki"]), o["dowody"])
        self.assertNotIn(self.klucz, json.dumps(o))

    def test_dowod_jest_jednorazowy(self):
        self.assertNotEqual(self.pytaj()[1]["dowody"], self.pytaj("f" * 32)[1]["dowody"])

    def test_zle_zapytanie_i_posrednik(self):
        for n in ("", "abc", "G" * 32, "a" * 33):
            self.assertEqual(self.pytaj(n)[0], 400, n)
        self.assertEqual(self.pytaj(naglowki={"X-Forwarded-For": "1.2.3.4"})[0], 403)

    def test_tls_dalej_wymaga_klucza(self):
        port = self.pytaj()[1]["port"]
        self.assertEqual(pobierz(f"https://127.0.0.1:{port}{self.chroniona}")[0], 401)
        self.assertEqual(pobierz(f"https://127.0.0.1:{port}{self.chroniona}", {"X-Klucz": self.klucz})[0], 200)

    def test_milczacy_klient_nie_blokuje_innych(self):
        port = self.pytaj()[1]["port"]
        with socket.create_connection(("127.0.0.1", port), 5):
            t = time.monotonic()
            self.assertEqual(pobierz(f"https://127.0.0.1:{port}{self.chroniona}", {"X-Klucz": self.klucz})[0], 200)
            self.assertLess(time.monotonic() - t, 3)


class Stacja(Wspolne, unittest.TestCase):
    chroniona = "/api/nav/apex/config"
    klucz = KLUCZ

    @classmethod
    def setUpClass(cls):
        S.apex.otworz(os.path.join(S.KAT, "apex"))
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), S.H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.http = "http://127.0.0.1:%d" % cls.srv.server_address[1]
        cls.stary = S.apex.A.klucz_app
        S.apex.A.klucz_app = lambda: KLUCZ
        cls.kat = os.path.join(_T, "tls")
        cls.tls = T.uruchom(S.HTls, cls.kat, 0, "127.0.0.1")

    @classmethod
    def tearDownClass(cls):
        S.apex.A.klucz_app = cls.stary
        for s in (cls.srv, cls.tls):
            s.shutdown()
            s.server_close()

    def test_strona_operatora_nie_wychodzi_na_tls(self):
        port = self.pytaj()[1]["port"]
        for p in ("/apex", "/", "/api/apex/stan", "/api/stan"):
            self.assertEqual(pobierz(f"https://127.0.0.1:{port}{p}")[0], 404, p)

    def test_stary_apex_po_http_dziala(self):
        self.assertEqual(pobierz(self.http + self.chroniona, {"X-Klucz": KLUCZ})[0], 200)

    def test_bez_ustawionego_klucza_nie_ma_dowodu(self):
        S.apex.A.klucz_app = lambda: ""
        try:
            self.assertEqual(self.pytaj()[1]["dowody"], [])
        finally:
            S.apex.A.klucz_app = lambda: KLUCZ

    def test_certyfikat_trwaly_i_tylko_dla_uslugi(self):
        plik, spki = T.certyfikat(self.kat)
        self.assertEqual(spki, T.WEJSCIE[1])
        self.assertEqual(stat.S_IMODE(os.stat(plik).st_mode), 0o600)

    def test_brak_openssl_nie_zatrzymuje_stacji(self):
        stare, przed = T.WEJSCIE, T._openssl
        try:
            def brak(*a):
                raise FileNotFoundError("openssl")
            T._openssl = brak
            self.assertIsNone(T.uruchom(S.HTls, os.path.join(_T, "inny"), 0, "127.0.0.1"))
            self.assertEqual(self.pytaj()[0], 503)
            self.assertEqual(pobierz(self.http + self.chroniona, {"X-Klucz": KLUCZ})[0], 200)
        finally:
            T._openssl, T.WEJSCIE = przed, stare


class Dodatek(Wspolne, unittest.TestCase):
    chroniona = "/api/nav/ping?k=ekran5"

    @classmethod
    def setUpClass(cls):
        def wolny():
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                return s.getsockname()[1]
        p = [wolny() for _ in range(3)]
        dane = os.path.join(_T, "dodatek")
        os.makedirs(dane)
        env = dict(os.environ, NT_DATA=dane, NT_SHARE=os.path.join(dane, "share"), NT_RIDES=os.path.join(dane, "jazdy"), NT_INGRESS_PORT=str(p[0]), NT_INGEST_PORT=str(p[1]),
                   NT_TLS_PORT=str(p[2]), PYTHONUNBUFFERED="1")
        cls.log = open(os.path.join(_T, "dodatek.log"), "w")
        cls.p = subprocess.Popen([sys.executable, os.path.join(HERE, "..", "nt1100_jazdy", "server.py")], env=env, stdout=cls.log, stderr=cls.log)
        cls.http = "http://127.0.0.1:%d" % p[1]
        for _ in range(100):
            try:
                if pobierz(cls.http + "/api/nav/apex/tozsamosc?n=" + N)[0] == 200:
                    break
            except OSError:
                pass
            time.sleep(0.1)
        cls.dane = dane
        with open(os.path.join(dane, "klucz_ekranu"), encoding="utf-8") as f:
            cls.klucz = f.read().strip()

    @classmethod
    def tearDownClass(cls):
        cls.p.terminate()
        cls.p.wait(10)
        cls.log.close()

    def test_klient_stacji_z_prawdziwym_dodatkiem(self):
        """N-03: Stacja pyta prawdziwy dodatek; zły klucz nie wychodzi, bo dodatek nie umie go potwierdzić."""
        kod, b = S.apex.dodatek_http.zapytaj(self.http, "/api/nav/ping?k=ekran5", self.klucz, 5)
        self.assertEqual((kod, json.loads(b)["ok"]), (200, True))
        with self.assertRaises(S.apex.dodatek_http.Niepotwierdzony):
            S.apex.dodatek_http.zapytaj(self.http, "/api/nav/ping", "inny-klucz-ktorego-nie-ma", 5)

    def test_przerwa_po_wielu_roznych_zlych_kluczach(self):
        """N-10. Osobny „adres” przez nagłówek tunelu, żeby nie wstrzymać pozostałych testów."""
        def proba(klucz, adres="203.0.113.7", w_adresie=False):
            if w_adresie:
                return pobierz(self.http + "/api/nav/ping?k=ekran5&klucz=" + klucz, {"CF-Connecting-IP": adres})[0]
            return pobierz(self.http + "/api/nav/ping?k=ekran5", {"X-Klucz": klucz, "CF-Connecting-IP": adres})[0]
        self.assertEqual({proba("stary-klucz-urzadzenia") for _ in range(40)}, {401})      # ten sam zły klucz w kółko: bez przerwy
        self.assertEqual(proba(self.klucz), 200)
        kody = [proba("zgaduje-%d" % i, w_adresie=i % 2 == 0) for i in range(30)]
        self.assertEqual((kody[:19], kody[19:]), ([401] * 19, [429] * 11))
        self.assertEqual(proba(self.klucz), 200)                     # klucz znany spod tego adresu działa mimo przerwy
        self.assertEqual(proba("cokolwiek", "203.0.113.8"), 401)     # inny adres nie jest objęty przerwą
        for i in range(25):
            proba("zgaduje-%d" % i, "203.0.113.9")
        self.assertEqual(proba(self.klucz, "203.0.113.9"), 429)      # trafienie w czasie przerwy nie zdradza się odpowiedzią
        self.assertEqual(pobierz(self.http + "/api/nav/apex/tozsamosc?n=" + N, {"X-Forwarded-For": "1"})[0], 403)


class TenSamPlik(unittest.TestCase):
    def test_wzor_taki_sam_jak_w_apex(self):
        """Ta sama liczba jest w HomeTlsTest.kt (nt1100-firmware); zmiana po jednej stronie zrywa połączenie z domem."""
        self.assertEqual("d8b628779748393c65544553c41eddbe482ab4e2218c7f26c5c5693f6c8b70b0", T.dowod(T.skrot(KLUCZ), N, 8993, "ab" * 32))

    def test_kopie_sa_identyczne(self):
        import filecmp
        self.assertTrue(filecmp.cmp(*(os.path.join(HERE, "..", d, "tozsamosc.py") for d in ("stacja", "nt1100_jazdy")), shallow=False))


if __name__ == "__main__":
    unittest.main()
