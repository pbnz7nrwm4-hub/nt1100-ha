#!/usr/bin/env python3
"""N-03 (audyt 31.12.2026): Stacja nie oddaje klucza dodatku obcemu urządzeniu. Wszystko lokalnie."""
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dodatek_zastepczy  # noqa: E402  (dokłada stacja/ do ścieżki)
import dodatek_http as D  # noqa: E402
import tozsamosc as T     # noqa: E402

KLUCZ = "klucz-ekranu-testowy"


class Zapis(BaseHTTPRequestHandler):
    """Odpowiada według `odp` i zapamiętuje wszystko, co przyszło."""
    odp = (200, {}, b"{}")
    widziane = []

    def log_message(self, *a):
        pass

    def _obsluz(self):
        n = int(self.headers.get("Content-Length") or 0)
        type(self).widziane.append((self.command, self.path, dict(self.headers), self.rfile.read(n)))
        kod, nag, b = self.odp(self) if callable(self.odp) else self.odp
        self.send_response(kod)
        for k, v in nag.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)
    do_GET = do_POST = _obsluz


def klasa(odp):
    return type("H", (Zapis,), {"odp": staticmethod(odp) if callable(odp) else odp, "widziane": []})


class Klient(unittest.TestCase):
    def http(self, odp):
        k = klasa(odp)
        s = ThreadingHTTPServer(("127.0.0.1", 0), k)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        return "http://127.0.0.1:%d" % s.server_port, k

    def dobry(self, odp=(200, {}, b'{"ok": true}')):
        k = klasa(odp)
        s = dodatek_zastepczy.uruchom(k, KLUCZ)
        self.addCleanup(s.shutdown)
        return s, "http://127.0.0.1:%d" % s.server_port, k

    def test_dobry_dodatek(self):
        s, adres, k = self.dobry()
        self.assertEqual(D.zapytaj(adres, "/api/nav/x", KLUCZ, 5, {"a": "ż"}), (200, b'{"ok": true}'))
        self.assertEqual(D.zapytaj(adres + "/", "/api/nav/y", KLUCZ, 5)[0], 200)
        self.assertEqual([(m, p) for m, p, _, _ in k.widziane], [("POST", "/api/nav/x"), ("GET", "/api/nav/y")])
        self.assertEqual(json.loads(k.widziane[0][3]), {"a": "ż"})
        self.assertEqual({n["X-Klucz"] for _, _, n, _ in k.widziane}, {KLUCZ})
        self.assertEqual(s.jawne, [])

    def test_obce_urzadzenie_nie_dostaje_klucza(self):
        def dowod(zmiana):
            def o(h):
                n = h.path.split("n=")[-1]
                d = {"port": 1, "spki": "ab" * 32}
                d["dowody"] = [T.dowod(T.skrot("inny-klucz-obcego"), n, 1, d["spki"])]
                d.update(zmiana)
                return 200, {}, json.dumps(d).encode()
            return o
        zle = [(404, {}, b"{}"), (200, {}, b"{}"), (200, {}, b"[]"), (200, {}, b"nie json"), (200, {}, b"x" * (D.LIMIT + 5)), (503, {}, b"{}"),
               (302, {"Location": "http://127.0.0.1:1/"}, b""), dowod({}), dowod({"dowody": None}), dowod({"dowody": [None, 5, "ż"]}), dowod({"port": True}),
               dowod({"port": 99999}), dowod({"spki": "AB" * 32}), dowod({"spki": None})]
        for o in zle:
            adres, k = self.http(o)
            with self.assertRaises(D.Niepotwierdzony):
                D.zapytaj(adres, "/api/nav/apex-para", KLUCZ, 5)
            self.assertEqual(len(k.widziane), 1)                   # samo pytanie o dowód, po przekierowaniu też nikt nie pyta
            self.assertNotIn(KLUCZ, repr(k.widziane))

    def test_przekazany_dowod_nic_nie_daje(self):
        """Obcy komputer po drodze oddaje prawdziwy dowód prawdziwego dodatku, ale na jego porcie jest inny certyfikat."""
        import tempfile
        prawdziwy = "ab" * 32
        k = klasa((200, {}, b"{}"))
        zapas = T.WEJSCIE
        tls = T.uruchom(k, tempfile.mkdtemp(), 0, "127.0.0.1")
        T.WEJSCIE, port = zapas, tls.server_address[1]
        self.addCleanup(tls.server_close)
        self.addCleanup(tls.shutdown)

        def o(h):
            n = h.path.split("n=")[-1]
            return 200, {}, json.dumps({"port": port, "spki": prawdziwy, "dowody": [T.dowod(T.skrot(KLUCZ), n, port, prawdziwy)]}).encode()
        adres, _ = self.http(o)
        with self.assertRaises(D.Niepotwierdzony):
            D.zapytaj(adres, "/api/nav/apex-para", KLUCZ, 5)
        self.assertEqual(k.widziane, [])

    def test_przekierowanie_po_tls_nie_wynosi_klucza(self):
        obcy, ko = self.http((200, {}, b"{}"))
        _, adres, _ = self.dobry((302, {"Location": obcy + "/x"}, b""))
        self.assertEqual(D.zapytaj(adres, "/api/nav/apex-para", KLUCZ, 5)[0], 302)
        self.assertEqual(ko.widziane, [])

    def test_bledy_sieci_i_dlugosc(self):
        with self.assertRaises(OSError) as e:
            D.zapytaj("http://127.0.0.1:1", "/x", KLUCZ, 2)
        self.assertNotIsInstance(e.exception, D.Niepotwierdzony)
        _, adres, _ = self.dobry((200, {}, b"x" * (D.LIMIT + 1)))
        with self.assertRaises(ValueError):
            D.zapytaj(adres, "/x", KLUCZ, 5)
        with self.assertRaises(ValueError):
            D.zapytaj("ftp://127.0.0.1", "/x", KLUCZ, 5)

    def test_odcisk_z_certyfikatu(self):
        import ssl
        import tempfile
        plik, spki = T.certyfikat(tempfile.mkdtemp())
        with open(plik) as f:
            pem = f.read()
        der = ssl.PEM_cert_to_DER_cert(pem[pem.index("-----BEGIN CERTIFICATE"):])
        self.assertEqual(D.spki_z_certyfikatu(der), spki)
        for zly in (b"", der[:5], der[:60], b"\x30\x82"):
            with self.assertRaises(ValueError):
                D.spki_z_certyfikatu(zly)

    def test_stacja_nie_wysyla_klucza_dodatku_inaczej(self):
        """Każde zapytanie z kluczem dodatku idzie przez dodatek_http."""
        with open(os.path.join(os.path.dirname(D.__file__), "apex.py"), encoding="utf-8") as f:
            for i, w in enumerate(f, 1):
                self.assertFalse("X-Klucz" in w and "Request(" in w, "apex.py:%d" % i)


if __name__ == "__main__":
    unittest.main()
