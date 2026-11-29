"""Paczka mapy Apex: adres i podtyp miejsc (poi.json), ciekawe miejsca, podział pliku na części do publikacji."""
import hashlib
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
SILNIK = os.path.join(HERE, "..", "silnik-tras")
sys.path.insert(0, SILNIK)
import build_map  # noqa: E402


def modul(nazwa, plik):
    spec = importlib.util.spec_from_file_location(nazwa, os.path.join(SILNIK, plik))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


dodatki = modul("apex_dodatki", "apex-dodatki.py")
publikuj = modul("apex_publikuj", "apex-publikuj.py")


class PoiExtra(unittest.TestCase):
    def test_adres_i_podtyp(self):
        self.assertEqual({"addr": "Krakowska 5, Tychy", "sub": "fast_food"},
                         build_map.poi_extra({"amenity": "fast_food", "addr:street": "Krakowska",
                                              "addr:housenumber": "5", "addr:city": "Tychy"}))
        self.assertEqual({"addr": "Wola 3"}, build_map.poi_extra({"addr:place": "Wola", "addr:housenumber": "3",
                                                                    "addr:city": "Wola"}))
        self.assertEqual({"addr": "Pszczyna"}, build_map.poi_extra({"amenity": "fuel", "addr:city": "Pszczyna"}))
        self.assertIsNone(build_map.poi_extra({"amenity": "fuel"}))

    def test_plik_ma_klucz_wspolrzednych_mapy(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "poi.json")
            n = build_map.write_poi_extras({(50123456, 19000001): {"sub": "cafe"}, (49000000, 18000000): {"addr": "A 1"}}, p)
            rows = json.loads(Path(p).read_text(encoding="utf-8"))
        self.assertEqual(2, n)
        self.assertEqual({"latE6": 49000000, "lonE6": 18000000, "addr": "A 1"}, rows[0])
        self.assertEqual({"latE6": 50123456, "lonE6": 19000001, "sub": "cafe"}, rows[1])


class Ciekawe(unittest.TestCase):
    def test_format_dla_apex(self):
        rows = dodatki.ciekawe([{"n": "Zamek w Pszczynie", "g": "zamki", "lat": 49.9781, "lon": 18.9402,
                                 "t": "Zamek w Pszczynie", "o": "x" * 300}, {"n": "", "lat": 1, "lon": 2}, {"n": "Bez pozycji"}])
        self.assertEqual(1, len(rows))
        self.assertEqual("zamki", rows[0]["k"])
        self.assertEqual(200, len(rows[0]["t"]))
        self.assertEqual("https://pl.wikipedia.org/wiki/Zamek_w_Pszczynie", rows[0]["w"])


class CiekaweWRegionie(unittest.TestCase):
    MIEJSCA = [{"n": "Zamek w Pszczynie", "lat": 49.9781, "lon": 18.9402},    # Śląsk
               {"n": "Wawel", "lat": 50.0540, "lon": 19.9354},               # Kraków, poza Śląskiem
               {"n": "Malbork", "lat": 54.0393, "lon": 19.0276}]             # Pomorze

    def test_przycina_do_obszaru(self):
        ślask = dodatki.parse_bbox("49.3,17.9,51.2,20.1")
        self.assertEqual(["Zamek w Pszczynie", "Wawel"], [r["n"] for r in dodatki.ciekawe(self.MIEJSCA, ślask)])
        self.assertEqual(3, len(dodatki.ciekawe(self.MIEJSCA)))   # bez obszaru: wszystko (np. cała Polska)

    def test_zly_prostokat_nie_przycina(self):
        for zly in ("", "a,b,c,d", "51,17,49,20", "1,2,3"):
            self.assertIsNone(dodatki.parse_bbox(zly))

    def test_krawedz_wlicza_sie(self):
        self.assertEqual(1, len(dodatki.ciekawe([{"n": "Granica", "lat": 51.2, "lon": 20.1}], dodatki.parse_bbox("49.3,17.9,51.2,20.1"))))

    def test_brak_pliku_pbf_nie_przycina(self):
        self.assertIsNone(dodatki.bbox_z_pbf("/nie/ma/takiego.osm.pbf"))


class Publikacja(unittest.TestCase):
    def test_maly_plik_bez_podzialu(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "map.zip")
            Path(src).write_bytes(b"abc" * 100)
            e = publikuj.przygotuj(src, os.path.join(d, "out"), "polska", "Polska", "https://example.org/w", data="2026-11-28")
            self.assertEqual("https://example.org/w/apex-polska-2026-11-28.zip", e["url"])
            self.assertNotIn("czesci", e)
            self.assertEqual(hashlib.sha256(b"abc" * 100).hexdigest(), e["sha256"])

    def test_podzial_na_czesci_sklada_sie_w_calosc(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "map.zip")
            body = os.urandom(2500)
            Path(src).write_bytes(body)
            out = os.path.join(d, "out")
            e = publikuj.przygotuj(src, out, "polska", "Polska", "https://example.org/w/", czesc=1000, data="2026-11-28")
            self.assertEqual([1000, 1000, 500], [c["bytes"] for c in e["czesci"]])
            self.assertEqual("https://example.org/w/apex-polska-2026-11-28.zip", e["url"])
            joined = b"".join(Path(out, c["url"].rsplit("/", 1)[1]).read_bytes() for c in e["czesci"])
            self.assertEqual(body, joined)
            self.assertEqual(hashlib.sha256(body).hexdigest(), e["sha256"])
            self.assertEqual(2500, e["bytes"])
            self.assertEqual(e, json.loads(Path(out, "wpis-polska.json").read_text(encoding="utf-8")))

    def test_rozmiar_rowny_wielokrotnosci_czesci(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "map.zip")
            Path(src).write_bytes(b"z" * 2000)
            out = os.path.join(d, "out")
            e = publikuj.przygotuj(src, out, "x", "X", "https://example.org/w", czesc=1000, data="2026-11-28")
            self.assertEqual([1000, 1000], [c["bytes"] for c in e["czesci"]])
            self.assertEqual(3, len(os.listdir(out)))


if __name__ == "__main__":
    unittest.main()
