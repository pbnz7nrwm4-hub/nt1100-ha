"""Stacje paliw i miejsca w poi-snapshot (24.12, zgłoszenie Adriana: „Bliska” na Oświęcimskiej w Bieruniu, gdzie stoi ORLEN).
Wpisy BIERUN to prawdziwe rekordy Overture 2026-12-16.0 (nazwa, marka, adres, położenie, dostawca)."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

TU = os.path.dirname(os.path.abspath(__file__))
OPERATOR = os.path.join(TU, "..", "operator")
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(OPERATOR, "legacy-durable"))
sys.path.insert(0, os.path.join(TU, ".."))
import poi_engine as P  # noqa: E402
from etapy import poi_snapshot  # noqa: E402


def rec(key, name, brand, lat, lon, addr=None, city=None, prov="alltheplaces", kat=10, src="overture", sub="fuel"):
    return dict(key="%s:%s" % (src, key), source=src, category_id=kat, subtype=sub, name=name, brand=brand, lat=lat, lon=lon, address=addr,
                city=city, status="unknown", observed_at=None, confidence=0.8 if src == "overture" else None, access="unknown", fee="unknown",
                restrictions=None, provenance=[{"source": src, "record_id": key, "dataset": prov, "provider": prov, "release": "r",
                                                "property": "", "updated_at": "2026-12-02T19:32:12.000Z"}])


BIERUN = [
    rec("9a23", "Stacja Paliw ORLEN", None, 50.09682, 19.089, "Oświęcimska 422", "Bieruń", "microsoft"),
    rec("2cbd", "0321 ORLEN - Bieruń", "Orlen", 50.09682, 19.089, "422 Oświęcimska", "Bieruń"),
    rec("e8ab", "Bliska", "Bliska", 50.09684, 19.08908, "Oswiecimska 422", "Bierun"),
    rec("b1b8", "MOYA Bieruń (920)", "Moya", 50.083, 19.14162, "ul. Zarzyna 41B", "Bieruń"),
    rec("b08e", "MOYA Station", "Moya", 50.08305, 19.1415, None, "Bierun"),
    rec("387c", "Circle K", "Circle K", 50.08305, 19.14143, "ul. Zarzyna 41b", "Bierun"),
    rec("7f05", "bp", None, 50.08477, 19.11181, "107 Krakowska", "Bieruń", "uberall"),
]


def marki(rekordy):
    return sorted((e["name"], e["brand"]) for e in P.merge_records(rekordy)[0])


class StacjeTest(unittest.TestCase):
    def test_bierun_na_prawdziwych_danych(self):
        ents, _reg, _stats, dec = P.merge_records(BIERUN)
        self.assertEqual(sorted(e["name"] for e in ents), ["MOYA", "ORLEN", "bp"])
        self.assertEqual(poi_snapshot.kontrola_stacji(ents)["uwagi"], [])
        bliska = next(d for d in dec if d["name"] == "Bliska")
        self.assertEqual((bliska["reason"], bliska["kept_key"]), ("fuel_same_site", "overture:2cbd"))

    def test_bliska_z_osm_tez_przegrywa(self):
        osm = rec("w1", "Bliska", "Bliska", 50.0969, 19.0891, "Oświęcimska 422", "Bieruń", "osm", src="osm")
        self.assertEqual([m for m in marki(BIERUN[:3] + [osm])], [("ORLEN", "ORLEN")])

    def test_kolejnosc_wejscia_bez_znaczenia(self):
        self.assertEqual(marki(BIERUN), marki(BIERUN[::-1]))

    def test_samotna_bliska_traci_dawny_szyld_a_miejsce_zostaje(self):
        self.assertEqual(marki([rec("a", "Bliska", "Bliska", 50.5, 19.5, "Daleka 1", "X")]), [("Stacja paliw", None)])

    def test_rozne_stacje_obok_siebie_zostaja(self):
        a = rec("a", "Shell", "Shell", 50.08, 19.0, "Rzeszowska 1", "X", "uberall")
        self.assertEqual(len(marki([a, rec("b", "7001 ORLEN - X", "Orlen", 50.08035, 19.0, "Krakowska 2", "X")])), 2)

    def test_blizniacze_stacje_przy_autostradzie_zostaja(self):
        a = rec("a", "0101 ORLEN - MOP Wschód", "Orlen", 50.08, 19.0, None, "X")
        b = rec("b", "0102 ORLEN - MOP Zachód", "Orlen", 50.0804, 19.0, None, "X")
        self.assertEqual(len(marki([a, b])), 2)

    def test_mol_po_lotosie_i_strona_meta_orlenu(self):
        r = [rec("a", "PRUSZKÓW  , ALEJE JEROZOLIMSKIE 404", "MOL", 52.16, 20.82, "ALEJE JEROZOLIMSKIE 404", "Pruszków"),
             rec("b", "Emocje do pełna", "ORLEN Art & Science", 52.16001, 20.82, "Aleje Jerozolimskie 404", "Pruszków", "meta"),
             rec("c", "LOTOS Station", "Lotos", 52.1601, 20.8201)]
        self.assertEqual(marki(r), [("MOL", "MOL")])

    def test_ten_sam_adres_zle_geokodowany(self):
        r = [rec("a", "MOYA X (111)", "Moya", 50.0, 19.0, "ul. Jagiełły 27", "Choszczno"),
             rec("b", "Moya", None, 50.0036, 19.0, "Władysława Jagiełły 27", "Choszczno", "meta")]
        ents = P.merge_records(r)[0]
        self.assertEqual([(e["name"], e["lat"]) for e in ents], [("MOYA", 50.0)])
        r[1]["city"] = "Inne"
        self.assertEqual(len(P.merge_records(r)[0]), 2)

    def test_adres_od_wpisu_wchlonietego(self):
        r = [rec("a", "0999 ORLEN - X", "Orlen", 50.0, 19.0), rec("b", "Orlen", None, 50.00005, 19.0, "Polna 3", "X", "meta")]
        e = P.merge_records(r)[0]
        self.assertEqual([(x["address"], x["city"]) for x in e], [("Polna 3", "X")])

    def test_adresy(self):
        a = lambda x: {"address": x}  # noqa: E731
        self.assertTrue(P.same_address(a("Oświęcimska 422"), a("422 Oswiecimska")))
        self.assertTrue(P.same_address(a("ulica Marcina Kasprzaka 84"), a("Kasprzaka 84")))
        self.assertTrue(P.same_address(a("Krzeszowska 75 a"), a("ul. Krzeszowska 75A")))
        self.assertFalse(P.same_address(a("Polna 3"), a("Polna 5")))
        self.assertFalse(P.same_address(a("Polna"), a("Polna")))

    def test_ladowarka_nie_jest_stacja_paliw(self):
        for n in ("Stacja ładowania MOYA energia", "ORLEN Charging", "ORLEN Paczka"):
            self.assertTrue(P.fuel_not_station({"name": n}), n)
        self.assertFalse(P.fuel_not_station({"name": "Stacja Paliw ORLEN"}))


class MiejscaTest(unittest.TestCase):
    def test_dwa_miejsca_w_jednym_punkcie_maja_rozne_klucze(self):
        r = [rec("a", "Apteka A", None, 50.0, 19.0, "Rynek 1", "X", "meta", 22, sub="pharmacy"),
             rec("b", "Planet Cash", None, 50.0, 19.0, "Rynek 1", "X", "meta", 24, sub="atm")]
        ents = P.merge_records(r)[0]
        self.assertEqual(len({(round(e["lat"] * 1e6), round(e["lon"] * 1e6)) for e in ents}), 2)
        self.assertTrue(all(abs(e["lat"] - 50.0) < 2e-6 and not e["conflict"] for e in ents))

    def test_bankomaty_jednej_sieci_w_jednym_miejscu(self):
        r = [rec(k, "Planet Cash", None, 50.0, 19.0, None, None, "meta", 24, sub="atm") for k in "abc"]
        self.assertEqual(len(P.merge_records(r)[0]), 1)


def _build_map(**env):
    """build_map.py czyta profil przy imporcie, więc osobny moduł na test."""
    stare = dict(os.environ)
    os.environ.update({"MAPA_APEX_POI": "x", "MAPA_APEX_POI_DODATKOWE": "postoj,uslugi,kemping", **env})
    try:
        s = importlib.util.spec_from_file_location("bm_test", os.path.join(OPERATOR, "legacy-durable", "build_map.py"))
        m = importlib.util.module_from_spec(s)
        s.loader.exec_module(m)
        return m
    finally:
        os.environ.clear()
        os.environ.update(stare)


def _ov(nazwa, kat, kraj="PL"):
    st = {k: 0 for k in ("overture_foreign", "overture_category_mismatch", "overture_license_unknown", "fuel_category_mismatch")}
    r = P.overture_record({"type": "Feature", "id": "x", "geometry": {"type": "Point", "coordinates": [18.6, 49.75]}, "properties": {
        "names": {"primary": nazwa}, "taxonomy": {"primary": kat}, "confidence": 0.9, "addresses": [{"country": kraj}] if kraj else None,
        "sources": [{"dataset": "meta", "record_id": "1", "license": "CDLA"}]}}, "r", st)
    return r, st


class ZakresTest(unittest.TestCase):
    """25.12: w pierwszej budowie zagraniczne miejsca i błędne kategorie wypchnęły z poi.json bankomaty i parkingi."""
    def test_miejsca_za_granica_odpadaja(self):
        r, st = _ov("Restaurace U Lva", "restaurant", "CZ")
        self.assertIsNone(r)
        self.assertEqual(st["overture_foreign"], 1)
        self.assertIsNotNone(_ov("Restauracja Pod Lwem", "restaurant", "PL")[0])
        self.assertIsNotNone(_ov("Pizzeria Chilli", "restaurant", None)[0])     # bez kraju w danych: zostaje

    def test_przychodnia_to_nie_szpital(self):
        for n in ("Przychodnia Rejonowa nr 3", "Pracownia Techniki Dentystycznej K Dental", "Mój Dietetyk"):
            self.assertIsNone(_ov(n, "hospital")[0], n)
        self.assertEqual(_ov("Wojewódzki Szpital Zespolony", "hospital")[0]["category_id"], 23)

    def test_drogeria_to_nie_apteka(self):
        for n in ("Rossmann Polska", "Drogerie Natura", "Sklep Zielarski"):
            self.assertIsNone(_ov(n, "pharmacy")[0], n)
        for n in ("Apteka Słoneczna", "Apteka Natura", "Ogrodowa"):
            self.assertEqual(_ov(n, "pharmacy")[0]["category_id"], 22, n)


class LimitTest(unittest.TestCase):
    def zapisz(self, extras, mb):
        m = _build_map()
        with tempfile.TemporaryDirectory() as d:
            pe = os.path.join(d, "poi.json")
            os.environ["MAPA_APEX_POI_MAKS_MB"] = str(mb)
            try:
                m.write_poi_extras(extras, pe)
            finally:
                del os.environ["MAPA_APEX_POI_MAKS_MB"]
            with open(pe, encoding="utf-8") as f, open(pe + ".raport.json", encoding="utf-8") as g:
                return json.load(f), json.load(g), os.path.getsize(pe)

    def test_najpierw_krotsze_pola_potem_parkingi_rowno_po_kraju(self):
        ex = {(49000000 + i * 1000, 19000000): {"k": 19, "addr": "Długa ulica 12, Miasto", "fee": "yes"} for i in range(5000)}
        ex.update({(49000000 + i * 1000, 20000000): {"k": 22, "name": "Apteka"} for i in range(500)})
        w, r, b = self.zapisz(ex, 0.32)
        self.assertEqual((len(w), r["ucietych"], r["skrocone_pola"]), (5500, 0, {"19.addr": 5000}))
        w, r, b = self.zapisz(ex, 0.15)
        self.assertLessEqual(b, 150000)
        self.assertEqual(sum(1 for x in w if x["k"] == 22), 500)
        self.assertEqual(set(r["uciete_wedlug_rodzaju"]), {"19"})
        p = [x["latE6"] for x in w if x["k"] == 19]
        pn = sum(1 for x in p if x > 51500000)
        self.assertTrue(0.4 < pn / len(p) < 0.6, (pn, len(p)))

    def test_noclegi_wypadaja_przed_bankomatami_i_parkingami(self):
        ex = {(49000000 + i * 1000, 19000000): {"k": 24, "name": "Bankomat"} for i in range(1000)}
        ex.update({(49000000 + i * 1000, 20000000): {"k": 19, "fee": "yes"} for i in range(1000)})
        ex.update({(49000000 + i * 1000, 21000000): {"k": 15, "addr": "Długa 12, Miasto"} for i in range(1000)})
        w, r, b = self.zapisz(ex, 0.15)
        self.assertEqual(set(r["uciete_wedlug_rodzaju"]), {"15"})

    def test_plik_miesci_sie_w_limicie_aplikacji(self):
        with open(os.path.join(OPERATOR, "legacy-durable", "build_map.py"), encoding="utf-8") as f:
            self.assertIn('"MAPA_APEX_POI_MAKS_MB", "25"', f.read())
        self.assertLess(25e6, 24 * 1024 * 1024)     # MapPackage.kt: większy plik jest pomijany w całości


class ZnakiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.prep = os.path.join(cls.tmp.name, "prep.py")
        with open(os.path.join(OPERATOR, "bin-pomocnicze", "apex-prep-vector.py"), "rb") as a, open(cls.prep, "wb") as b:
            b.write(a.read())
        for n in ("patch_prep_vector.py", "patch_prep_vector_snapshot.py", "patch_prep_vector_znaki.py"):
            subprocess.run([sys.executable, "-B", os.path.join(OPERATOR, n), cls.prep], check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def uruchom(self, rodzaj, cechy):
        a, b = os.path.join(self.tmp.name, "a.jsonl"), os.path.join(self.tmp.name, "b.jsonl")
        with open(a, "w", encoding="utf-8") as f:
            f.writelines(json.dumps({"type": "Feature", "properties": p, "geometry": g}) + "\n" for p, g in cechy)
        subprocess.run([sys.executable, "-B", self.prep, rodzaj, a, b], check=True, capture_output=True)
        with open(b, encoding="utf-8") as f:
            return [json.loads(x) for x in f]

    def test_podwojny_stop_i_przejazd(self):
        pt = lambda dy: {"type": "Point", "coordinates": [19.0, 50.0 + dy / 111195]}  # noqa: E731
        w = self.uruchom("znaki", [({"highway": "stop"}, pt(0)), ({"highway": "stop"}, pt(10)), ({"highway": "stop"}, pt(60)),
                                   ({"highway": "give_way"}, pt(5)), ({"railway": "level_crossing"}, pt(100)), ({"railway": "level_crossing"}, pt(105))])
        self.assertEqual(sorted(f["properties"]["k"] for f in w), ["give_way", "level_crossing", "stop", "stop"])

    def test_numer_trasy_e(self):
        ln = {"type": "LineString", "coordinates": [[19, 50], [19.1, 50.1]]}
        w = self.uruchom("roads", [({"highway": "motorway", "ref": "A1", "int_ref": "E 75;E 462"}, ln), ({"highway": "primary", "ref": "44"}, ln)])
        self.assertEqual([f["properties"].get("eref") for f in w], ["E75", None])

    @unittest.skipUnless(shutil.which("tippecanoe") and shutil.which("tippecanoe-decode"), "brak tippecanoe")
    def test_punkty_nie_gina_w_kaflach(self):
        """Prawdziwy tippecanoe: na z15 są wszystkie punkty, a poniżej swojego zoomu żaden (przed 24.12 zostawało 815 z 5000)."""
        kp = os.path.join(OPERATOR, "legacy", "kafle_punkty.py")
        a, pm = os.path.join(self.tmp.name, "znaki.jsonl"), os.path.join(self.tmp.name, "z.pmtiles")
        with open(a, "w") as f:
            for i in range(2000):
                f.write(json.dumps({"type": "Feature", "properties": {"i": i}, "tippecanoe": {"minzoom": 14 if i % 2 else 12},
                                    "geometry": {"type": "Point", "coordinates": [19 + (i % 50) * 0.004, 50 + (i // 50) * 0.004]}}) + "\n")
        subprocess.run([sys.executable, "-B", kp, "mz", "14", a], check=True)
        fl = subprocess.run([sys.executable, "-B", kp, "filtr", "znaki"], check=True, capture_output=True, text=True).stdout
        subprocess.run(["tippecanoe", "-q", "-o", pm, "-Z0", "-z15", "-r1", "-j", fl, "-L", json.dumps({"file": a, "layer": "znaki"})], check=True)

        def ids(z):
            t = subprocess.run(["tippecanoe-decode", "-Z%d" % z, "-z%d" % z, pm], check=True, capture_output=True, text=True).stdout
            return {json.loads(x.strip().rstrip(","))["properties"]["i"] for x in t.splitlines() if '"Point"' in x}
        self.assertEqual([len(ids(z)) for z in (11, 12, 13, 14, 15)], [0, 1000, 1000, 2000, 2000])


if __name__ == "__main__":
    unittest.main()
