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



class OcenaMapy(unittest.TestCase):
    """OF12 (31.12): nowa mapa porównana z silnikiem tras, zanim pójdzie na tablet."""

    @staticmethod
    def _para(silnik, bez, zakaz):
        o = lambda m: {"ok": True, "min": m, "km": m} if m else {"ok": False, "error": "brak trasy"}  # noqa: E731
        return {"nazwa": "x", "silnik": o(silnik), "rdzen": o(bez), "zakaz": o(zakaz)}

    def test_zdrowa_mapa_przechodzi(self):
        self.assertEqual(par_tras.ocena([self._para(106, 122, 122), self._para(135, 152, 152)]), (True, []))

    def test_mapa_z_25_12_jest_wstrzymana(self):
        # pomiar z Maca: Katowice, Oświęcim, Bieruń → Wrocław (silnik, rdzeń bez zakazów, rdzeń z Zakazem)
        ok, powody = par_tras.ocena([self._para(106, 132, 206), self._para(135, 161, 245), self._para(130, 151, None)])
        self.assertFalse(ok)
        self.assertTrue(any("nie znalazł 1 z 3" in x for x in powody))
        self.assertTrue(any("zwykłe drogi za szuter" in x for x in powody))

    def test_bez_silnika_nie_ma_oceny_pozytywnej(self):
        self.assertFalse(par_tras.ocena([self._para(None, 100, 100)])[0])
        self.assertFalse(par_tras.ocena([])[0])

    def test_zly_adres_silnika_konczy_od_razu(self):
        stare = par_tras.sys.argv
        par_tras.sys.argv = ["par_tras.py", "--graph2", "/nie-ma", "--narzedzie", "x", "--silnik", "http://127.0.0.1:9"]
        try:
            self.assertEqual(par_tras.main(), 2)
        finally:
            par_tras.sys.argv = stare

    def test_polecenie_i_kod_wyjscia(self):
        """Narzędzie-atrapa: z --avoid-levels odmawia, więc całość kończy się kodem 3 i oceną w raporcie."""
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "core"))
            with open(os.path.join(d, "core", "manifest.json"), "w") as f:
                json.dump({"bbox": [50.0, 18.0, 51.0, 20.0]}, f)
            n = os.path.join(d, "atrapa")
            with open(n, "w") as f:
                f.write('#!/bin/sh\ncase "$*" in *"--graph2-dir"*"--vehicle auto"*) ;; *) exit 2;; esac\n'
                        'case "$*" in *"--avoid-levels 0,0,5,5"*) echo \'{"ok":false,"error":"brak trasy"}\'; exit 1;; esac\n'
                        'echo \'{"ok":true,"km":10,"min":10,"ms":1,"pts":[[50.1,18.9],[50.2,18.9]],"graph2":{}}\'\n')
            os.chmod(n, 0o755)
            stare = par_tras.silnik, par_tras.przyciagnij, par_tras.sys.argv, par_tras.silnik_dziala
            par_tras.silnik_dziala = lambda url: None
            par_tras.silnik = lambda *a, **k: {"ok": True, "km": 10, "min": 10, "ms": 1, "pts": [[50.1, 18.9], [50.2, 18.9]], "manewry": []}
            par_tras.przyciagnij = lambda url, p, timeout=15: p
            par_tras.sys.argv = ["par_tras.py", "--graph2", d, "--narzedzie", n, "--ile", "3", "--wynik", d]
            try:
                self.assertEqual(par_tras.main(), 3)
            finally:
                par_tras.silnik, par_tras.przyciagnij, par_tras.sys.argv, par_tras.silnik_dziala = stare
            with open(os.path.join(d, "test-par.md")) as f:
                self.assertIn("Ocena mapy: WSTRZYMAJ", f.read())


if __name__ == "__main__":
    unittest.main()
