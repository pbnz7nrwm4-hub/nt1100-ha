"""Stacja po zamknięciu projektu Tab5: przekierowanie strony głównej, lekki /api/stan (aktualizator czeka na „zadanie”: null)
i znacznik „Zaktualizuj teraz” z alarmem, gdy aktualizator stoi."""
import importlib.util
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
T = tempfile.mkdtemp(prefix="stacja-akt-")
os.environ["STACJA_KATALOG"] = os.path.join(T, "st")
os.makedirs(os.environ["STACJA_KATALOG"])
os.environ["STACJA_AKT_JEDNOSTKA"] = os.path.join(T, "brak.path")
import sys  # noqa: E402
sys.path.insert(0, os.path.join(HERE, "..", "stacja"))
_spec = importlib.util.spec_from_file_location("stacja_akt", os.path.join(HERE, "..", "stacja", "stacja.py"))
S = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(S)


class _BezPrzekierowan(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class Stacja(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), S.H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = "http://127.0.0.1:%d/" % cls.srv.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def stan(self):
        return json.loads(urllib.request.urlopen(self.url + "api/stan").read())

    def test_strona_glowna_do_apex(self):
        try:
            urllib.request.build_opener(_BezPrzekierowan).open(self.url)
            self.fail("brak przekierowania")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 302)
            self.assertEqual(e.headers["Location"], "/apex")
        self.assertIn("Zaktualizuj teraz", urllib.request.urlopen(self.url + "apex").read().decode())

    def test_stan_i_aktualizacja(self):
        kat = os.environ["STACJA_KATALOG"]
        st = self.stan()
        self.assertIn('"zadanie": null', json.dumps(st))   # warunek aktualizatora w instaluj.sh
        self.assertIn("wersja_stacji", st)
        self.assertFalse(st["aktualizacja"]["przycisk"])    # brak jednostki .path w teście
        r = urllib.request.Request(self.url + "api/aktualizuj", data=b"{}", method="POST")
        with self.assertRaises(urllib.error.HTTPError) as e:      # 1.7: restart usługi może zlecić tylko zalogowany operator
            urllib.request.urlopen(r)
        self.assertEqual(401, e.exception.code)
        self.assertFalse(os.path.exists(os.path.join(kat, "aktualizuj")))
        S.apex.otworz(tempfile.mkdtemp(prefix="stacja-akt-apex-"))
        S.apex.A.ustaw_pin("4829")
        r.add_header("X-Sesja", S.apex.A.zaloguj("4829", "127.0.0.1"))
        self.assertTrue(json.loads(urllib.request.urlopen(r).read())["ok"])
        self.assertTrue(self.stan()["aktualizacja"]["czeka"])
        self.assertIsNone(self.stan()["aktualizacja"]["stoi"])
        stary = time.time() - 600
        os.utime(os.path.join(kat, "aktualizuj"), (stary, stary))
        self.assertIn("przycisk", self.stan()["aktualizacja"]["stoi"])
        os.remove(os.path.join(kat, "aktualizuj"))
        with open(os.path.join(kat, "aktualizacja"), "w") as f:
            f.write("2026-11-17 18:07")
        stary = time.time() - 5 * 3600
        os.utime(os.path.join(kat, "aktualizacja"), (stary, stary))
        self.assertIn("od 5 h", self.stan()["aktualizacja"]["stoi"])
        os.remove(os.path.join(kat, "aktualizacja"))

    def test_akcje_tab5_zniknely(self):
        for p in ("api/wgraj", "api/ratuj", "api/nagrywaj", "api/karta", "api/sprawdz"):
            r = urllib.request.Request(self.url + p, data=b"{}", method="POST")
            with self.assertRaises(urllib.error.HTTPError) as c:
                urllib.request.urlopen(r)
            self.assertEqual(c.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
