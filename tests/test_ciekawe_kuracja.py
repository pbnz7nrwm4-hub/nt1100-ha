import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "silnik-tras"))
import ciekawe_kuracja as ck


def wiersz(i, n, k, **kw):
    r = {"_id": i, "n": n, "lat": 50.0 + i * 0.5, "lon": 19.0, "k": k, "t": "", "src": "osm"}
    r.update(kw)
    return r


class Kuracja(unittest.TestCase):
    def test_generyk_odrzucony_bez_rejestru(self):
        self.assertIsNone(ck.punkty(wiersz(0, "Krzyż przydrożny", "krzyze")))
        self.assertIsNotNone(ck.punkty(wiersz(0, "Krzyż przydrożny", "krzyze", her=22)))   # w rejestrze zabytków generyk przechodzi do punktacji
        self.assertIsNone(ck.punkty(wiersz(0, "", "zamki")))

    def test_szczyt_ponizej_600_odrzucony(self):
        self.assertIsNone(ck.punkty(wiersz(0, "Wzgórze", "przyroda", sub="peak", ele=400)))
        self.assertIsNotNone(ck.punkty(wiersz(0, "Szczyt", "przyroda", sub="peak", ele=1200)))

    def test_przelecz_przy_krecej_drodze_przechodzi_bez_opisu(self):
        wyb, st = ck.kuracja([wiersz(0, "Przełęcz Salmopolska", "przelecze", ele=934, kr=80),
                              wiersz(1, "Przełęcz Prosta", "przelecze", ele=300, kr=0)], prog=30)
        self.assertEqual(["Przełęcz Salmopolska"], [r["n"] for r in wyb])
        self.assertEqual(32, wyb[0]["s"])

    def test_wiki_z_opisem_i_zdjeciem_przechodzi_krzyz_nie(self):
        zamek = wiersz(0, "Zamek", "zamki", w="https://pl.wikipedia.org/wiki/Z", t="Zamek w mieście – barokowy pałac z XVII wieku", z="https://x", d=30000, sl=10, src="wiki")
        wyb, st = ck.kuracja([zamek, wiersz(1, "Krzyż przydrożny", "krzyze")], prog=30)
        self.assertEqual(["Zamek"], [r["n"] for r in wyb])

    def test_dedup_50m_i_nazwa_1km(self):
        a = wiersz(0, "Przełęcz X", "przelecze", ele=900, kr=80)
        b = dict(a, _id=1, lat=a["lat"] + 0.0002)     # ok. 22 m
        c = dict(a, _id=2, lat=a["lat"] + 0.004)      # ok. 440 m, ta sama nazwa
        d = dict(a, _id=3, lat=a["lat"] + 0.02)       # ok. 2,2 km: zostaje
        wyb, st = ck.kuracja([a, b, c, d], prog=30, limit_komorki=10)
        self.assertEqual(2, len(wyb))
        self.assertEqual(2, st["duplikaty"])

    def test_limit_komorki(self):
        rows = [wiersz(i, "Przełęcz %d" % i, "przelecze", ele=900, kr=90, lat=50.0 + i * 0.002, lon=19.0) for i in range(15)]
        for r in rows: r["lat"] = 50.0 + r["_id"] * 0.002
        wyb, st = ck.kuracja(rows, prog=30, limit_komorki=10)
        self.assertEqual(10, len(wyb))
        self.assertEqual(5, st["limit_komorki"])

    def test_klasyfikacja_osm(self):
        self.assertEqual(("krzyze", "Krzyż przydrożny", "cross"), ck.klasyfikuj_osm({"historic": "wayside_cross"}))
        self.assertEqual(("widoki", "", "view"), ck.klasyfikuj_osm({"tourism": "viewpoint"}))
        self.assertEqual(("przelecze", "Salmopolska", "pass"), ck.klasyfikuj_osm({"mountain_pass": "yes", "name": "Salmopolska"}))
        self.assertIsNone(ck.klasyfikuj_osm({"natural": "waterfall"}))                 # bez nazwy: pomijany
        self.assertEqual("zamki", ck.klasyfikuj_osm({"historic": "manor", "name": "Dwór"})[0])

    def test_zbuduj_dzieli_na_ciekawe_i_miejsca_poi(self):
        miejsca = [{"n": "Zamek", "g": "zamki", "lat": 50.0, "lon": 19.0, "t": "Zamek", "o": "Zamek w mieście – barokowy pałac z XVII wieku", "z": "https://x", "d": 30000}]
        wyj, poi, rap = ck.zbuduj(miejsca, "", "", "", "/tmp", None, wikidata=False, prog=30)
        self.assertEqual(1, len(wyj)); self.assertEqual("Zamek", wyj[0]["n"]); self.assertIn("s", wyj[0])
        self.assertEqual([], poi)
        self.assertEqual(1, rap["wybrane"])


class Porownanie(unittest.TestCase):
    def test_doszlo_wypadlo_i_straty(self):
        import ciekawe_porownaj as cp
        a = {"n": "A", "lat": 50.0, "lon": 19.0, "k": "zamki", "t": "opis", "z": "https://x", "s": 60}
        b = {"n": "B", "lat": 50.1, "lon": 19.1, "k": "widoki", "s": 40}
        c = {"n": "C", "lat": 50.2, "lon": 19.2, "k": "muzea", "s": 35}
        doszlo, wypadlo, straty = cp.porownaj([a, b], [dict(a, t="", z=""), c])
        self.assertEqual(["C"], [r["n"] for r in doszlo])
        self.assertEqual(["B"], [r["n"] for r in wypadlo])
        self.assertEqual(["opis", "zdjęcie"], sorted(co for co, _ in straty))
        self.assertIn("doszło 1, wypadło 1", cp.raport([a, b], [a, c]))

    def test_alarm_powyzej_20_procent(self):
        import ciekawe_porownaj as cp
        stare = [{"n": "m%d" % i, "lat": 50.0 + i * 0.01, "lon": 19.0, "k": "zamki"} for i in range(100)]
        self.assertEqual([], cp.alarmy(stare, stare[:85]))                   # -15%: bez alarmu
        self.assertTrue(cp.alarmy(stare, stare[:70]))                        # -30%: alarm ogółem i w grupie
        self.assertIn("ALARM", cp.raport(stare, stare[:70]))

    def test_wykluczenia_zachowane_miedzy_budowami(self):
        import json, tempfile
        m = {"n": "Zamek", "g": "zamki", "lat": 50.0, "lon": 19.0, "t": "Zamek", "o": "Zamek w mieście – barokowy pałac z XVII wieku", "z": "https://x", "d": 30000}
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            json.dump([{"n": "zamek", "lat": 50.0002, "lon": 19.0}], f)
        wyj, poi, rap = ck.zbuduj([m], "", "", "", "/tmp", None, wikidata=False, wykluczenia=f.name)
        self.assertEqual([], wyj); self.assertEqual(1, rap["wykluczonych_recznie"])
        os.unlink(f.name)


if __name__ == "__main__":
    unittest.main()
