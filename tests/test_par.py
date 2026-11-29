"""Znacznik danych OSM (znacznik.py) i test par silnik ↔ rdzeń Apex (par_tras.py): części liczone bez sieci."""
import importlib.util
import json
import os
import struct
import tempfile
import unittest
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))


def _mod(nazwa):
    spec = importlib.util.spec_from_file_location(nazwa, os.path.join(HERE, "..", "silnik-tras", nazwa + ".py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


znacznik = _mod("znacznik")
par_tras = _mod("par_tras")


def _vi(n):
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        out += bytes([b | (0x80 if n else 0)])
        if not n:
            return out


def _pbf(ts, reszta=b"x" * 100):
    """Najmniejszy plik PBF: nagłówek OSMHeader z datą replikacji (pole 32) i dowolny ciąg dalej."""
    header = _vi(32 << 3) + _vi(ts)
    blob = _vi((3 << 3) | 2) + _vi(len(zlib.compress(header))) + zlib.compress(header)
    bh = _vi((1 << 3) | 2) + _vi(9) + b"OSMHeader" + _vi(3 << 3) + _vi(len(blob))
    return struct.pack(">I", len(bh)) + bh + blob + reszta


class Znacznik(unittest.TestCase):
    def test_data_i_odcisk(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "mapa.osm.pbf")
            with open(p, "wb") as f:
                f.write(_pbf(86400 * 366))
            z = znacznik.znacznik(p)
            self.assertEqual(z["dane_z"], "1971-01-02T00:00:00Z")
            self.assertEqual(z["plik"], "mapa.osm.pbf")
            self.assertEqual(len(z["odcisk"]), 16)
            q = os.path.join(d, "inna.osm.pbf")
            with open(q, "wb") as f:
                f.write(_pbf(1795824000, b"y" * 100))
            self.assertIs(znacznik.zgodne(z, znacznik.znacznik(q)), False)
            self.assertIs(znacznik.zgodne(z, dict(z)), True)
            self.assertIsNone(znacznik.zgodne(z, None))

    def test_zly_plik_nie_wywraca(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.pbf")
            with open(p, "wb") as f:
                f.write(b"<osm/>")
            self.assertIsNone(znacznik.znacznik(p)["dane_z"])

    def test_z_otoczenia_bierze_znacznik_zrodla(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "wycinek.pbf")
            with open(p, "wb") as f:
                f.write(_pbf(1))
            os.environ["MAPA_OSM_ZNACZNIK"] = json.dumps({"plik": "polska.pbf", "odcisk": "abc"})
            try:
                self.assertEqual(znacznik.z_otoczenia(p)["plik"], "polska.pbf")
            finally:
                del os.environ["MAPA_OSM_ZNACZNIK"]
            self.assertEqual(znacznik.z_otoczenia(p)["plik"], "wycinek.pbf")


class Pary(unittest.TestCase):
    BBOX = [49.3, 17.9, 51.2, 20.1]

    def test_pary_powtarzalne_i_ze_stalymi(self):
        a, b = par_tras.pary(self.BBOX, 30, 1), par_tras.pary(self.BBOX, 30, 1)
        self.assertEqual(a, b)
        self.assertEqual(len(a), 30)
        self.assertTrue(a[0][0].startswith("Mikołów"))
        self.assertNotEqual(a, par_tras.pary(self.BBOX, 30, 2))
        for _, la, lo, lb, lob in a:
            self.assertTrue(49.3 <= la <= 51.2 and 49.3 <= lb <= 51.2 and 17.9 <= lo <= 20.1 and 17.9 <= lob <= 20.1)

    def test_stale_poza_obszarem_odpadaja(self):
        self.assertTrue(all(p[0].startswith("los") for p in par_tras.pary([53.0, 14.0, 54.0, 15.0], 5, 1)))

    def test_wspolny_przebieg(self):
        prosta = [[50.0, 19.0 + i * 0.001] for i in range(50)]
        obok = [[50.0002, 19.0 + i * 0.001] for i in range(50)]
        daleko = [[50.02, 19.0 + i * 0.001] for i in range(50)]
        self.assertGreater(par_tras.wspolne(obok, prosta), 0.95)
        self.assertLess(par_tras.wspolne(daleko, prosta), 0.05)

    def test_porownanie_i_raport(self):
        pts = [[50.0, 19.0], [50.0, 19.01]]
        g = {"ok": True, "km": 10.0, "min": 12.0, "ms": 50, "pts": pts, "manewry": [{"opis": "Skręć w lewo"}]}
        r = {"ok": True, "km": 12.0, "min": 12.5, "ms": 300, "pts": pts, "manewry": [{"opis": "Skręć w prawo"}]}
        w = par_tras.porownaj("Tychy → Katowice", (50.0, 19.0), (50.0, 19.01), g, r)
        self.assertEqual(w["stan"], "różnica")
        self.assertEqual(par_tras.porownaj("x", (0, 0), (0, 0), g, dict(g))["stan"], "zgodne")
        brak = par_tras.porownaj("los 1", (0, 0), (0, 0), g, {"ok": False, "error": "brak drogi"})
        self.assertEqual(brak["stan"], "tylko silnik")
        tekst = par_tras.raport([w, brak], {"silnik": None, "paczka": {"odcisk": "a"}})
        self.assertIn("+20%", tekst)
        self.assertIn("Skręć w prawo", tekst)
        self.assertIn("brak drogi", tekst)


if __name__ == "__main__":
    unittest.main()
