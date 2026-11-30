"""1.7.16: serwer map w kontenerze 100: Range (wznowienie pobierania 3,6 GB), brak tracebacka przy zerwanym połączeniu, timeout gniazd."""
import http.client
import importlib.util
import os
import tempfile
import threading
import unittest
from functools import partial

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("mapa_serwer_t", os.path.join(HERE, "..", "silnik-tras", "mapa-serwer.py"))
MS = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(MS)


class RangeISerwer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp(prefix="mapa-serwer-test-")
        os.makedirs(os.path.join(cls.root, "apex"))
        os.makedirs(os.path.join(cls.root, "mapa"))
        cls.dane = bytes(range(256)) * 4096          # 1 MiB
        with open(os.path.join(cls.root, "apex", "map.zip"), "wb") as f:
            f.write(cls.dane)
        cls.srv = MS.Serwer(("127.0.0.1", 0), partial(MS.H, directory=cls.root))
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def get(self, rng=None, metoda="GET"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(metoda, "/apex/map.zip", headers={"Range": rng} if rng else {})
        r = c.getresponse()
        cialo = r.read()
        h = {k.lower(): v for k, v in r.getheaders()}
        c.close()
        return r.status, h, cialo

    def test_pelny_plik_ma_accept_ranges(self):
        st, h, b = self.get()
        self.assertEqual((200, self.dane), (st, b))
        self.assertEqual("bytes", h.get("accept-ranges"))

    def test_wznowienie_od_bajtu_206(self):
        st, h, b = self.get("bytes=1000-")
        self.assertEqual(206, st)
        self.assertEqual(self.dane[1000:], b)
        self.assertEqual("bytes 1000-%d/%d" % (len(self.dane) - 1, len(self.dane)), h["content-range"])
        self.assertEqual(str(len(self.dane) - 1000), h["content-length"])

    def test_zakres_przedzial_i_ogon(self):
        st, h, b = self.get("bytes=10-19")
        self.assertEqual((206, self.dane[10:20]), (st, b))
        st, h, b = self.get("bytes=-100")
        self.assertEqual((206, self.dane[-100:]), (st, b))
        st, h, b = self.get("bytes=%d-%d" % (len(self.dane) - 5, len(self.dane) + 999))      # koniec poza plikiem: przycięty
        self.assertEqual((206, self.dane[-5:]), (st, b))

    def test_zakres_poza_plikiem_416_i_head(self):
        st, h, b = self.get("bytes=%d-" % len(self.dane))
        self.assertEqual((416, b""), (st, b))
        self.assertEqual("bytes */%d" % len(self.dane), h["content-range"])
        st, h, b = self.get("bytes=5-9", "HEAD")
        self.assertEqual((206, b""), (st, b))
        self.assertEqual("5", h["content-length"])

    def test_nietypowy_zakres_to_pelna_odpowiedz(self):
        st, h, b = self.get("bytes=0-1,5-9")                      # wiele zakresów: nieobsługiwane, bez błędu
        self.assertEqual((200, self.dane), (st, b))

    def test_zerwane_polaczenie_nie_zasmieca_dziennika(self):
        zapis = []
        orig = MS.Serwer.__mro__[1].handle_error
        try:
            MS.Serwer.__mro__[1].handle_error = lambda s, r, a: zapis.append("TRACEBACK")
            for wyjatek in (ConnectionResetError(), BrokenPipeError(), TimeoutError()):
                try:
                    raise wyjatek
                except Exception:
                    self.srv.handle_error(None, ("127.0.0.1", 1))
            self.assertEqual([], zapis)                           # wyciszone
            try:
                raise ValueError("prawdziwy błąd")
            except ValueError:
                self.srv.handle_error(None, ("127.0.0.1", 1))
            self.assertEqual(["TRACEBACK"], zapis)                # inne błędy dalej zgłaszane
        finally:
            MS.Serwer.__mro__[1].handle_error = orig

    def test_timeout_gniazda(self):
        self.assertEqual(60, MS.H.timeout)


if __name__ == "__main__":
    unittest.main()
