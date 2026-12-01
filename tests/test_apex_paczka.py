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
prep = modul("apex_prep_vector", "apex-prep-vector.py")
ne = modul("apex_ne_prep", "apex-ne-prep.py")


class PoiExtra(unittest.TestCase):
    def test_adres_i_podtyp(self):
        self.assertEqual({"addr": "Krakowska 5, Tychy", "sub": "fast_food"},
                         build_map.poi_extra({"amenity": "fast_food", "addr:street": "Krakowska",
                                              "addr:housenumber": "5", "addr:city": "Tychy"}))
        self.assertEqual({"addr": "Wola 3"}, build_map.poi_extra({"addr:place": "Wola", "addr:housenumber": "3",
                                                                    "addr:city": "Wola"}))
        self.assertEqual({"addr": "Pszczyna"}, build_map.poi_extra({"amenity": "fuel", "addr:city": "Pszczyna"}))
        self.assertIsNone(build_map.poi_extra({"amenity": "fuel"}))

    def test_rodzaje_apex_20_25_trafiaja_bez_adresu_i_nazwy(self):
        for tag, kind, nazwa in (({"amenity": "toilets"}, 20, "Toaleta"), ({"amenity": "drinking_water"}, 21, "Woda pitna"), ({"amenity": "pharmacy"}, 22, "Apteka"),
                                 ({"amenity": "hospital"}, 23, "Szpital"), ({"amenity": "atm"}, 24, "Bankomat"), ({"tourism": "camp_site"}, 25, "Kemping")):
            self.assertEqual({"name": nazwa, "k": kind}, build_map.poi_extra(tag, kind), tag)            # bez nazwy: nazwa z typu
        self.assertEqual({"name": "Orlen Toalety", "k": 20}, build_map.poi_extra({"amenity": "toilets", "name": "Orlen Toalety"}, 20))
        self.assertEqual({"name": "PKO BP", "k": 24}, build_map.poi_extra({"amenity": "atm", "operator": "PKO BP"}, 24))    # operator zamiast nazwy
        self.assertEqual({"addr": "Rynek 1, Pszczyna", "name": "Toaleta", "k": 20}, build_map.poi_extra({"amenity": "toilets", "addr:street": "Rynek", "addr:housenumber": "1", "addr:city": "Pszczyna"}, 20))
        self.assertIsNone(build_map.poi_extra({"amenity": "parking"}, 19))               # parkingi nadal tylko z opłatą
        self.assertIsNone(build_map.poi_extra({"tourism": "hotel"}, 15))                 # pozostałe rodzaje bez adresu: bez zmian (tylko w indeksie nazw)

    def test_rodzaje_11_12_13_14_18_19_maja_nazwy(self):
        pe = build_map.poi_extra
        self.assertEqual({"sub": "restaurant", "name": "Pizzeria Roma", "k": 11}, pe({"amenity": "restaurant", "name": "Pizzeria Roma"}, 11))
        self.assertEqual({"sub": "cafe", "name": "Kawa", "k": 12}, pe({"amenity": "cafe", "name": "Kawa"}, 12))
        self.assertIsNone(pe({"amenity": "restaurant"}, 11))                                            # jedzenie bez nazwy i adresu: bez wpisu
        self.assertEqual({"name": "Skałka", "k": 13}, pe({"tourism": "viewpoint", "name": "Skałka"}, 13))
        self.assertEqual({"name": "Punkt widokowy", "k": 13}, pe({"tourism": "viewpoint"}, 13))         # bez nazwy: z typu
        self.assertEqual({"name": "Przełęcz", "k": 14}, pe({"mountain_pass": "yes"}, 14))
        self.assertEqual({"name": "Miejsce piknikowe", "k": 18}, pe({"tourism": "picnic_site"}, 18))
        self.assertEqual({"name": "Parking Rynek", "k": 19}, pe({"amenity": "parking", "name": "Parking Rynek"}, 19))
        self.assertEqual({"fee": "yes", "k": 19}, pe({"amenity": "parking", "fee": "yes"}, 19))        # bez nazwy: jak dotąd tylko z opłatą
        self.assertEqual({"brand": "Orlen", "k": 10}, pe({"amenity": "fuel", "brand": "Orlen"}, 10))

    def test_plik_ma_klucz_wspolrzednych_mapy(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "poi.json")
            n = build_map.write_poi_extras({(50123456, 19000001): {"sub": "cafe"}, (49000000, 18000000): {"addr": "A 1"}}, p)
            rows = json.loads(Path(p).read_text(encoding="utf-8"))
        self.assertEqual(2, n)
        self.assertEqual({"latE6": 49000000, "lonE6": 18000000, "addr": "A 1"}, rows[0])
        self.assertEqual({"latE6": 50123456, "lonE6": 19000001, "sub": "cafe"}, rows[1])


class PolaProfilu(unittest.TestCase):
    """29.11: nowe pola profilu (drzewa, szpalery, znaki, promy, szczyty, źródła, atrybuty dróg, barierki w grafie, poi dodatkowe, ciekawe z OSM)."""

    def uruchom(self, rodzaj, cechy, **env):
        with tempfile.TemporaryDirectory() as d:
            we, wy = os.path.join(d, "we.jsonl"), os.path.join(d, "wy.jsonl")
            Path(we).write_text("\n".join(json.dumps({"type": "Feature", "properties": p, "geometry": g}) for p, g in cechy) + "\n", encoding="utf-8")
            zapas = {k: os.environ.get(k) for k in env}
            os.environ.update(env)
            try:
                prep.main(rodzaj, we, wy)
            finally:
                for k, v in zapas.items():
                    os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
            return [json.loads(x) for x in Path(wy).read_text(encoding="utf-8").splitlines()]

    LINIA_100M = {"type": "LineString", "coordinates": [[19.0, 50.0], [19.0 + 100 / (111320 * __import__("math").cos(__import__("math").radians(50.0))), 50.0]]}

    def test_drzewa_punkty_bez_atrybutow(self):
        r = self.uruchom("tree", [({"natural": "tree", "species": "Quercus"}, {"type": "Point", "coordinates": [19.0, 50.0]})])
        self.assertEqual([{}], [f["properties"] for f in r])
        self.assertEqual("Point", r[0]["geometry"]["type"])

    def test_szpaler_punkty_co_12_m(self):
        r = self.uruchom("tree", [({"natural": "tree_row"}, self.LINIA_100M)], APEX_SZPALERY="1")
        self.assertTrue(8 <= len(r) <= 10, len(r))
        self.assertEqual(0, len(self.uruchom("tree", [({"natural": "tree_row"}, self.LINIA_100M)], APEX_SZPALERY="0")))

    def test_drzewa_tylko_w_pasie_od_drog(self):
        with tempfile.TemporaryDirectory() as d:
            drogi = os.path.join(d, "roads.jsonl")
            Path(drogi).write_text(json.dumps({"type": "Feature", "properties": {}, "geometry": {"type": "LineString", "coordinates": [[19.0, 50.0], [19.01, 50.0]]}}) + "\n")
            blisko, daleko = [19.005, 50.0005], [19.005, 50.01]      # ok. 55 m i ok. 1,1 km od drogi
            cechy = [({"natural": "tree"}, {"type": "Point", "coordinates": blisko}), ({"natural": "tree"}, {"type": "Point", "coordinates": daleko})]
            r = self.uruchom("tree", cechy, APEX_DRZEWA_PAS_M="150", APEX_ROADS_JSONL=drogi)
            self.assertEqual([blisko], [f["geometry"]["coordinates"] for f in r])
            self.assertEqual(2, len(self.uruchom("tree", cechy)))

    # drzewa rozsypane w lasach (30.11): wejście = landcover.jsonl, punkty tylko w wielokątach class=wood
    LAS = {"type": "Polygon", "coordinates": [[[19.0, 50.0], [19.01, 50.0], [19.01, 50.01], [19.0, 50.01], [19.0, 50.0]],
                                              [[19.004, 50.004], [19.006, 50.004], [19.006, 50.006], [19.004, 50.006], [19.004, 50.004]]]}
    LAKA = {"type": "Polygon", "coordinates": [[[19.02, 50.0], [19.03, 50.0], [19.03, 50.01], [19.02, 50.01], [19.02, 50.0]]]}

    def test_las_drzewa_tylko_w_lesie_z_dziurami_i_budzet(self):
        cechy = [({"class": "wood"}, self.LAS), ({"class": "grass"}, self.LAKA)]
        self.assertEqual([], self.uruchom("las", cechy))                                    # bez budżetu: wyłączone
        r = self.uruchom("las", cechy, APEX_LAS_MB="1")
        self.assertGreater(len(r), 0)
        m = 0.00006                                                                           # ok. 5 m: dopuszczalne wyjście za brzeg
        for f in r:
            x, y = f["geometry"]["coordinates"]
            self.assertTrue(19.0 - m <= x <= 19.01 + m and 50.0 - m <= y <= 50.01 + m, (x, y))              # nie w łące obok
            self.assertFalse(19.004 + m < x < 19.006 - m and 50.004 + m < y < 50.006 - m, (x, y))            # nie w dziurze (polanie)
            self.assertEqual({}, f["properties"])
        self.assertEqual(r, self.uruchom("las", cechy, APEX_LAS_MB="1"))                    # deterministycznie
        # budżet: w tak małym lesie (0,5 km²) odstęp spada do minimum (12 m), a drzew nie jest więcej niż budżet/bajty
        n_budzet = 1 * 1e6 / 4.6
        self.assertLessEqual(len(r), n_budzet)
        # mały budżet = rzadziej (odstęp rośnie)
        rzadko = self.uruchom("las", cechy, APEX_LAS_MB="0.01")
        self.assertLess(len(rzadko), len(r))
        self.assertLessEqual(len(rzadko), 0.01 * 1e6 / 4.6 * 1.3)

    def test_znaki_ford_i_srodek_linii(self):
        cechy = [({"highway": "stop"}, {"type": "Point", "coordinates": [19, 50]}), ({"highway": "give_way"}, {"type": "Point", "coordinates": [19.1, 50]}),
                 ({"railway": "level_crossing"}, {"type": "Point", "coordinates": [19.2, 50]}),
                 ({"highway": "track", "ford": "yes"}, {"type": "LineString", "coordinates": [[19.3, 50], [19.3005, 50], [19.301, 50]]})]
        r = self.uruchom("znaki", cechy)
        self.assertEqual(["stop", "give_way", "level_crossing", "ford"], [f["properties"]["k"] for f in r])
        self.assertEqual("Point", r[3]["geometry"]["type"])

    def test_promy_szczyty_zrodla(self):
        self.assertEqual([{"k": "ferry", "name": "Prom"}], [f["properties"] for f in self.uruchom("ferry", [({"route": "ferry", "name": "Prom"}, self.LINIA_100M)])])
        r = self.uruchom("poi", [({"natural": "peak", "name": "Szczyt", "ele": "1234.5"}, {"type": "Point", "coordinates": [19, 50]}),
                                 ({"natural": "spring"}, {"type": "Point", "coordinates": [19.1, 50]})])
        self.assertEqual({"natural": "peak", "name": "Szczyt", "ele": 1234}, r[0]["properties"])
        self.assertEqual({"natural": "spring", "name": ""}, r[1]["properties"])

    def test_atrybuty_drog_tylko_gdy_wlaczone(self):
        droga = ({"highway": "primary", "tunnel": "yes", "maxspeed": "70", "lanes": "3", "turn:lanes": "left|through|right", "surface": "gravel", "name": "X"}, self.LINIA_100M)
        gol = self.uruchom("roads", [droga])[0]["properties"]
        for k in ("tunnel", "maxspeed", "lanes", "turn:lanes", "unpaved"):
            self.assertNotIn(k, gol)
        pe = self.uruchom("roads", [droga], APEX_ROADS_ATTR="tunele,limity,pasy,gruntowe")[0]["properties"]
        self.assertEqual((1, 70, 3, "left|through|right", 1), (pe["tunnel"], pe["maxspeed"], pe["lanes"], pe["turn:lanes"], pe["unpaved"]))
        czesc = self.uruchom("roads", [droga], APEX_ROADS_ATTR="limity")[0]["properties"]
        self.assertEqual((70, False), (czesc["maxspeed"], "lanes" in czesc))
        nc = self.uruchom("roads", [({"highway": "primary", "maxspeed": "PL:urban"}, self.LINIA_100M)], APEX_ROADS_ATTR="limity")[0]["properties"]
        self.assertNotIn("maxspeed", nc)

    def test_poi_dodatkowe_i_bary_zalezne_od_profilu(self):
        import subprocess
        kod = ("import build_map as b; t = {kv[1] for kv, _ in b.POI_TAGS}; "
               "print(','.join(sorted(t & {'bar','pub','ice_cream','toilets','drinking_water','pharmacy','hospital','atm','camp_site'})))")
        def poi(**env):
            e = {k: v for k, v in os.environ.items() if not k.startswith("MAPA_")}
            e.update(env)
            return subprocess.run([sys.executable, "-c", kod], cwd=SILNIK, capture_output=True, text=True, env=e).stdout.strip()
        self.assertEqual("", poi())
        self.assertEqual("bar,ice_cream,pub", poi(MAPA_APEX_POI="/tmp/x"))
        self.assertEqual("", poi(MAPA_APEX_POI="/tmp/x", MAPA_APEX_BARY="0"))
        self.assertEqual("atm,bar,camp_site,drinking_water,hospital,ice_cream,pharmacy,pub,toilets",
                         poi(MAPA_APEX_POI="/tmp/x", MAPA_APEX_POI_DODATKOWE="postoj,uslugi,kemping"))

    def test_szlaban_oznacza_krawedz_grafu(self):
        self.assertEqual(128, build_map.G_BARRIER)

    def test_ciekawe_z_osm(self):
        with tempfile.TemporaryDirectory() as d:
            pl = os.path.join(d, "c.jsonl")
            Path(pl).write_text("\n".join(json.dumps(x) for x in [
                {"type": "Feature", "properties": {"historic": "wayside_cross"}, "geometry": {"type": "Point", "coordinates": [19.0, 50.0]}},
                {"type": "Feature", "properties": {"tourism": "attraction", "name": "Wieża"}, "geometry": {"type": "Polygon", "coordinates": [[[19, 50], [19.002, 50], [19.002, 50.002], [19, 50.002], [19, 50]]]}},
                {"type": "Feature", "properties": {"historic": "ruins"}, "geometry": {"type": "Point", "coordinates": [19.5, 50.5]}},
                {"type": "Feature", "properties": {"historic": "memorial"}, "geometry": {"type": "Point", "coordinates": [19.6, 50.6]}}]) + "\n")
            wsz = dodatki.ciekawe_osm(pl, {"atrakcje", "krzyze"})
            self.assertEqual(3, len(wsz))                                   # pomnik pominięty
            self.assertEqual({"krzyze", "atrakcje"}, {r["k"] for r in wsz})
            wiez = [r for r in wsz if r["n"] == "Wieża"][0]
            self.assertEqual([50.001, 19.001], [round(wiez["lat"], 4), round(wiez["lon"], 4)])
            self.assertEqual(["krzyze"], [r["k"] for r in dodatki.ciekawe_osm(pl, {"krzyze"})])
            self.assertEqual([], dodatki.ciekawe_osm(pl, set()))


class Przeglad(unittest.TestCase):
    """29.11: kafle przeglądowe z0–z5 (granice kraju i województw, linia brzegowa, duże jeziora, główne miasta)."""

    uruchom = PolaProfilu.uruchom
    PRZ = {"APEX_PRZEGLAD": "1"}
    KWADRAT = {"type": "Polygon", "coordinates": [[[14, 50], [15, 50], [15, 51], [14, 51], [14, 50]]]}

    def test_granice_jako_linie_z_poziomem(self):
        adm = lambda lvl, b="administrative": {"boundary": b, "admin_level": str(lvl)}
        r = self.uruchom("granica", [(adm(2), self.KWADRAT), (adm(4), self.KWADRAT), (adm(6), self.KWADRAT), (adm(4, "protected_area"), self.KWADRAT)])
        self.assertEqual([2, 4], [f["properties"]["lvl"] for f in r])
        self.assertEqual("MultiLineString", r[0]["geometry"]["type"])
        self.assertEqual([0, 4], [f["tippecanoe"]["minzoom"] for f in r])

    def test_wybrzeze_tylko_coastline(self):
        lin = {"type": "LineString", "coordinates": [[17, 54.5], [18, 54.6]]}
        r = self.uruchom("wybrzeze", [({"natural": "coastline"}, lin), ({"natural": "water"}, lin)])
        self.assertEqual(1, len(r))

    def test_miasta_i_jeziora_maja_jawny_minzoom_tylko_z_przegladem(self):
        m = lambda n, **t: (dict({"place": "city", "name": n}, **t), {"type": "Point", "coordinates": [19.0, 50.0]})
        cechy = [m("Warszawa", capital="yes"), m("Krakow", population="800000"), m("Opole", population="120000"), m("Wies", place="village")]
        r = self.uruchom("place", cechy, **self.PRZ)
        self.assertEqual({"Warszawa": 3, "Krakow": 3, "Opole": 5, "Wies": 11}, {f["properties"]["name"]: f["tippecanoe"]["minzoom"] for f in r})
        r = self.uruchom("place", cechy)    # bez przeglądu jak dotąd: miasta od z6
        self.assertEqual({6, 11}, {f["tippecanoe"]["minzoom"] for f in r})
        duze = {"type": "Polygon", "coordinates": [[[19, 53], [19.5, 53], [19.5, 53.5], [19, 53.5], [19, 53]]]}      # ok. 1900 km2
        male = {"type": "Polygon", "coordinates": [[[19, 53], [19.01, 53], [19.01, 53.01], [19, 53.01], [19, 53]]]}
        r = self.uruchom("water", [({"natural": "water"}, duze), ({"natural": "water"}, male)], **self.PRZ)
        self.assertEqual([4, 6], [f["tippecanoe"]["minzoom"] for f in r])
        self.assertTrue(all("tippecanoe" not in f for f in self.uruchom("water", [({"natural": "water"}, duze)])))

    def test_builder_i_style(self):
        sh = Path(SILNIK, "apex-build.sh").read_text(encoding="utf-8")
        self.assertIn('MAPA_APEX_PRZEGLAD:-1', sh)
        self.assertIn("ZMIN=0", sh)
        self.assertIn("-Z$ZMIN -z15", sh)
        for n in ("moto-day", "moto-night", "car-day", "car-night"):
            st = json.loads(Path(SILNIK, "apex-style-%s.json" % n).read_text(encoding="utf-8"))
            ids = [l["id"] for l in st["layers"]]
            for i in ("dod-brzeg", "dod-granica-woj", "dod-granica-kraj"):
                self.assertEqual(1, ids.count(i), n)


def rap_nazwy(rap):
    return [k[4:] for k in rap]


class TloEuropy(unittest.TestCase):
    """29.11: tło Europy Środkowej z0–z8 z Natural Earth (apex-ne-prep.py) i jego miejsce w builderze i stylach."""

    BOX = (8.85, 43.75, 29.35, 59.84)

    def katalog_ne(self, d):
        kw = lambda x0, y0, x1, y1: [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]]
        L = lambda p, *pkt: {"type": "Feature", "properties": p, "geometry": {"type": "LineString", "coordinates": [list(x) for x in pkt]}}
        P = lambda p, x, y: {"type": "Feature", "properties": p, "geometry": {"type": "Point", "coordinates": [x, y]}}
        pliki = {
            "ne_10m_ocean": [{"type": "Feature", "properties": {}, "geometry": {"type": "MultiPolygon", "coordinates": [kw(15, 54, 20, 56), kw(-100, -10, -90, 0)]}}],
            "ne_10m_coastline": [L({}, (15, 54), (16, 54.5)), L({}, (-70, 10), (-69, 11))],
            "ne_10m_admin_0_boundary_lines_land": [L({"MIN_ZOOM": 1.7}, (14, 50), (15, 51))],
            "ne_10m_lakes": [{"type": "Feature", "properties": {"min_zoom": 3.0}, "geometry": {"type": "Polygon", "coordinates": kw(20, 53, 21, 54)}},
                             {"type": "Feature", "properties": {"min_zoom": 9.0}, "geometry": {"type": "Polygon", "coordinates": kw(22, 53, 22.1, 53.1)}}],
            "ne_10m_lakes_europe": [],
            "ne_10m_rivers_europe": [L({"min_zoom": 5.2, "scalerank": 4}, (18, 50), (19, 51))],
            "ne_10m_populated_places": [P({"NAME": "Praha", "NAME_PL": "Praga", "MIN_ZOOM": 5.6, "POP_MAX": 1200000, "ADM0_A3": "CZE", "ADM0CAP": 1}, 14.4, 50.1),
                                        P({"NAME": "Poznan", "MIN_ZOOM": 5, "ADM0_A3": "POL"}, 16.9, 52.4),
                                        P({"NAME": "Daleko", "MIN_ZOOM": 5, "ADM0_A3": "USA"}, -90, 40)],
            "ne_10m_roads": [L({"type": "Major Highway", "min_zoom": 6.1, "sov_a3": "DEU"}, (10, 50), (11, 51)),
                             L({"type": "Major Highway", "min_zoom": 4.0, "sov_a3": "POL"}, (17, 51), (18, 52)),
                             L({"type": "Major Highway", "min_zoom": 7.0, "sov_a3": "POL"}, (19, 51), (20, 52)),
                             L({"type": "Secondary Highway", "min_zoom": 5.0, "sov_a3": "DEU"}, (10, 50), (11, 51)),
                             L({"type": "Major Highway", "min_zoom": 6.0, "sov_a3": "USA"}, (-90, 40), (-89, 41))],
        }
        for n, f in pliki.items():
            Path(d, n + ".geojson").write_text(json.dumps({"type": "FeatureCollection", "features": f}), encoding="utf-8")

    def uruchom(self, **env):
        with tempfile.TemporaryDirectory() as d:
            self.katalog_ne(d)
            wy = os.path.join(d, "wy")
            zapas = {k: os.environ.get(k) for k in env}
            os.environ.update(env)
            try:
                rap = ne.main(d, wy, self.BOX, int(os.environ.get("APEX_MORZE_MAXZOOM", "8")))
            finally:
                for k, v in zapas.items():
                    os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
            dane = {n: [json.loads(x) for x in Path(wy, "tlo_%s.jsonl" % n).read_text(encoding="utf-8").splitlines()] for n in rap_nazwy(rap)}
            return rap, dane.__getitem__

    def test_warstwy_tylko_z_prostokata_i_z_jawnym_zoomem(self):
        rap, czytaj = self.uruchom()
        self.assertEqual({"tlo_morze": 1, "tlo_brzeg": 1, "tlo_granica": 1, "tlo_jezioro": 1, "tlo_rzeka": 1, "tlo_miasto": 1, "tlo_droga": 2}, rap)
        m = czytaj("morze")[0]
        self.assertEqual(1, len(m["geometry"]["coordinates"]))      # wielokąt poza prostokątem odpadł
        self.assertEqual({"minzoom": 0, "maxzoom": 8}, m["tippecanoe"])
        self.assertEqual({"minzoom": 3, "maxzoom": 8}, czytaj("jezioro")[0]["tippecanoe"])    # jezioro o min_zoom 9 odpadło
        self.assertEqual({"minzoom": 1, "maxzoom": 8}, czytaj("granica")[0]["tippecanoe"])
        self.assertEqual({"r": 4}, czytaj("rzeka")[0]["properties"])
        c = czytaj("miasto")[0]
        self.assertEqual({"name": "Praga", "pop": 1200000, "cap": 1}, c["properties"])    # po polsku; Poznań (Polska z OSM) i Daleko poza prostokątem pominięte
        self.assertEqual(5, c["tippecanoe"]["minzoom"])

    def test_drogi_w_polsce_tylko_do_z5(self):
        _, czytaj = self.uruchom()
        self.assertEqual([(6, 8), (4, 5)], [(f["tippecanoe"]["minzoom"], f["tippecanoe"]["maxzoom"]) for f in czytaj("droga")])

    def test_morze_do_zadanego_zoomu(self):
        _, czytaj = self.uruchom(APEX_MORZE_MAXZOOM="10")
        self.assertEqual(10, czytaj("morze")[0]["tippecanoe"]["maxzoom"])

    def test_osm_granica_i_brzeg_od_z9_gdy_jest_tlo(self):
        adm = {"boundary": "administrative", "admin_level": "2"}
        kw = {"type": "Polygon", "coordinates": [[[14, 50], [15, 50], [15, 51], [14, 51], [14, 50]]]}
        lin = {"type": "LineString", "coordinates": [[17, 54.5], [18, 54.6]]}
        pv = PolaProfilu()
        self.assertEqual([9], [f["tippecanoe"]["minzoom"] for f in pv.uruchom("granica", [(adm, kw)], APEX_TLO="1", APEX_PRZEGLAD="1")])
        self.assertEqual([9], [f["tippecanoe"]["minzoom"] for f in pv.uruchom("wybrzeze", [({"natural": "coastline"}, lin)], APEX_TLO="1")])
        self.assertEqual([0], [f["tippecanoe"]["minzoom"] for f in pv.uruchom("granica", [(adm, kw)], APEX_PRZEGLAD="1")])

    def test_builder_i_style(self):
        sh = Path(SILNIK, "apex-build.sh").read_text(encoding="utf-8")
        for fragment in ("MAPA_APEX_TLO_EUROPA:-0", "apex-ne-prep.py", "--clip-bounding-box=$TLO_BBOX", "natural-earth-vector/v5.1.2"):
            self.assertIn(fragment, sh)
        self.assertIn("apex-ne-prep.py", Path(SILNIK, "aktualizuj.sh").read_text(encoding="utf-8"))
        for fragment in ("APEX_PARALEL", "wait_all", "bg layer roads", "bg layer poi"):      # równoległe przygotowanie warstw
            self.assertIn(fragment, sh)
        self.assertLess(sh.index("wait_all\n  ( APEX_DRZEWA_PAS_M") if "wait_all\n  ( APEX_DRZEWA_PAS_M" in sh else sh.index("wait_all     # pas od dróg"), sh.index("layer tree tree"))
        for n in ("moto-day", "moto-night", "car-day", "car-night"):
            st = json.loads(Path(SILNIK, "apex-style-%s.json" % n).read_text(encoding="utf-8"))
            ids = [l["id"] for l in st["layers"]]
            for i in ("morze", "jezioro", "rzeka", "brzeg", "granica", "droga", "miasta"):
                self.assertEqual(1, ids.count("dod-tlo-" + i), n)
            self.assertLess(ids.index("dod-tlo-morze"), ids.index("landcover"), n)
            self.assertEqual(ids.index("ground") + 1, ids.index("dod-tlo-morze"), n)
            self.assertLess(ids.index("dod-tlo-miasta"), ids.index("places"), n)


class PoiRozszerzenia(unittest.TestCase):
    """29.11 (kroki 3–5 profilu): marka stacji, opłata za parking, rodzaj, podtypy lody/bary/puby, limit poi.json i raport."""

    def test_marka_stacji_i_rodzaj(self):
        e = build_map.poi_extra({"amenity": "fuel", "brand": "Orlen", "addr:city": "Tychy"}, build_map.P_FUEL)
        self.assertEqual({"addr": "Tychy", "brand": "Orlen", "k": 10}, e)
        self.assertEqual({"brand": "BP", "k": 10}, build_map.poi_extra({"amenity": "fuel", "operator": "BP"}, build_map.P_FUEL))
        self.assertIsNone(build_map.poi_extra({"amenity": "fuel"}, build_map.P_FUEL))   # bez danych nic nie trafia do poi.json

    def test_parking_tylko_z_informacja_o_oplacie(self):
        self.assertEqual({"fee": "yes", "k": 19}, build_map.poi_extra({"amenity": "parking", "fee": "yes"}, build_map.P_PARKING))
        self.assertEqual({"fee": "no", "k": 19}, build_map.poi_extra({"amenity": "parking", "fee": "no"}, build_map.P_PARKING))
        self.assertIsNone(build_map.poi_extra({"amenity": "parking"}, build_map.P_PARKING))
        self.assertIsNone(build_map.poi_extra({"amenity": "parking", "fee": "donation"}, build_map.P_PARKING))

    def test_urzedy_tylko_do_szukania(self):
        import subprocess
        kod = ("import build_map as b; print(b.search_kind({'amenity': 'townhall'}), b.search_kind({'office': 'government'}), "
               "b.poi_kind({'amenity': 'townhall'}), b.search_kind({'amenity': 'fuel'}))")
        def wynik(**env):
            e = {k: v for k, v in os.environ.items() if not k.startswith("MAPA_")}
            e.update(env)
            return subprocess.run([sys.executable, "-c", kod], cwd=SILNIK, capture_output=True, text=True, env=e).stdout.strip()
        self.assertEqual("None None None None", wynik())                        # mapa na ekran bez zmian
        self.assertEqual("26 26 None None", wynik(MAPA_APEX_POI="/tmp/x"))      # w spisie do szukania, nie w kaflach
        self.assertEqual("None None None None", wynik(MAPA_APEX_POI="/tmp/x", MAPA_POI_BEZ="urzedy"))

    def test_podtypy_lody_bar_pub(self):
        for a in ("ice_cream", "bar", "pub"):
            self.assertEqual({"sub": a, "k": 11}, build_map.poi_extra({"amenity": a}, build_map.P_RESTAURANT))

    def test_dodatkowe_tagi_tylko_dla_paczki_apex(self):
        import subprocess
        kod = "import build_map as b; print(('amenity','pub') in [kv for kv, _ in b.POI_TAGS])"
        bez = subprocess.run([sys.executable, "-c", kod], cwd=SILNIK, capture_output=True, text=True, env={k: v for k, v in os.environ.items() if k != "MAPA_APEX_POI"})
        z = subprocess.run([sys.executable, "-c", kod], cwd=SILNIK, capture_output=True, text=True, env=dict(os.environ, MAPA_APEX_POI="/tmp/x.json"))
        self.assertEqual(("False", "True"), (bez.stdout.strip(), z.stdout.strip()), bez.stderr + z.stderr)

    def test_limit_zostawia_najwazniejsze_i_raportuje(self):
        zapas = (build_map.os.environ.get("MAPA_APEX_POI_MAKS"), build_map.os.environ.get("MAPA_APEX_POI_MAKS_MB"))
        os.environ["MAPA_APEX_POI_MAKS"] = "3"
        try:
            ex = {(1, 1): {"k": 19, "fee": "yes"}, (2, 2): {"k": 11, "sub": "cafe"}, (3, 3): {"k": 10, "brand": "Orlen"},
                  (4, 4): {"k": 17, "addr": "A"}, (5, 5): {"k": 11, "addr": "B 1"}}
            with tempfile.TemporaryDirectory() as d:
                p = os.path.join(d, "poi.json")
                n = build_map.write_poi_extras(ex, p)
                rows = json.loads(Path(p).read_text(encoding="utf-8"))
                rap = json.loads(Path(p + ".raport.json").read_text(encoding="utf-8"))
        finally:
            for k, v in zip(("MAPA_APEX_POI_MAKS", "MAPA_APEX_POI_MAKS_MB"), zapas):
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.assertEqual(3, n)
        self.assertEqual({(10, 11, 11)}, {tuple(sorted(r["k"] for r in rows))})   # stacja i dwa „jedzenia”; parking i moto odpadły
        self.assertEqual((5, 2, 3), (rap["znalezionych"], rap["ucietych"], rap["wpisow"]))
        self.assertIn("ucięto 2 z 5", rap["ostrzezenie"])
        self.assertEqual(2, rap["wedlug_rodzaju"]["11"])

    def test_bez_przekroczenia_brak_ostrzezenia(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "poi.json")
            build_map.write_poi_extras({(1, 1): {"k": 10}}, p)
            rap = json.loads(Path(p + ".raport.json").read_text(encoding="utf-8"))
        self.assertEqual(("", 0), (rap["ostrzezenie"], rap["ucietych"]))


def kwadrat(lon, lat, bok_m):
    dl, db = bok_m / (111320 * __import__("math").cos(__import__("math").radians(lat))), bok_m / 110540
    return {"type": "Polygon", "coordinates": [[[lon, lat], [lon + dl, lat], [lon + dl, lat + db], [lon, lat + db], [lon, lat]]]}


class PrepVectorKrok2(unittest.TestCase):
    """Krok 2 profilu: budynki wył/uproszczone/pełne, parkingi i stacje jako powierzchnie w warstwie poi."""

    def uruchom(self, rodzaj, cechy, **env):
        with tempfile.TemporaryDirectory() as d:
            we, wy = os.path.join(d, "we.jsonl"), os.path.join(d, "wy.jsonl")
            Path(we).write_text("\n".join(json.dumps({"type": "Feature", "properties": p, "geometry": g}) for p, g in cechy) + "\n", encoding="utf-8")
            zapas = {k: os.environ.get(k) for k in ("APEX_BUDYNKI", "APEX_BUDYNKI_MIN_M2")}
            os.environ.update(env)
            try:
                prep.main(rodzaj, we, wy)
            finally:
                for k, v in zapas.items():
                    os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
            return [json.loads(x) for x in Path(wy).read_text(encoding="utf-8").splitlines()]

    BUDYNKI = [({"building": "yes", "height": "20"}, kwadrat(19, 50, 10)),     # 100 m²
               ({"building": "yes", "height": "9"}, kwadrat(19.1, 50, 5)),      # 25 m²
               ({"building": "yes", "building:levels": "3"}, kwadrat(19.2, 50, 8))]   # 64 m²

    def test_budynki_pelne(self):
        r = self.uruchom("building", self.BUDYNKI, APEX_BUDYNKI="pelne")
        self.assertEqual([20.0, 9.0, 9.0], [f["properties"]["h"] for f in r])

    def test_budynki_uproszczone_odrzucaja_male_i_nie_niosa_wysokosci(self):
        r = self.uruchom("building", self.BUDYNKI, APEX_BUDYNKI="uproszczone", APEX_BUDYNKI_MIN_M2="40")
        self.assertEqual([6.0, 6.0], [f["properties"]["h"] for f in r])   # zostały 100 m² i 64 m², 25 m² odpadło

    def test_budynki_wylaczone(self):
        self.assertEqual([], self.uruchom("building", self.BUDYNKI, APEX_BUDYNKI="wyl"))

    def test_poi_parking_z_powierzchni_z_oplata(self):
        cechy = [({"amenity": "parking", "fee": "yes"}, kwadrat(19, 50, 40)), ({"amenity": "parking", "fee": "donation"}, kwadrat(19, 51, 40)),
                 ({"amenity": "fuel", "name": "Stacja"}, {"type": "Point", "coordinates": [19.5, 50.5]}),
                 ({"amenity": "fuel", "brand": "BP"}, kwadrat(20, 50, 30))]
        r = self.uruchom("poi", cechy)
        self.assertEqual(["Point"] * 4, [f["geometry"]["type"] for f in r])    # powierzchnie zamienione na środek
        self.assertEqual("yes", r[0]["properties"]["fee"])
        self.assertNotIn("fee", r[1]["properties"])                              # tylko yes/no
        self.assertEqual({"minzoom": 14}, r[0].get("tippecanoe"))               # parkingi od z14
        self.assertNotIn("tippecanoe", r[2])                                     # stacje bez ograniczenia

    def test_swiatla_w_warstwie_poi_od_z14(self):
        cechy = [({"highway": "traffic_signals", "traffic_signals": "traffic_lights"}, {"type": "Point", "coordinates": [18.99125, 50.13192]}),
                 ({"highway": "traffic_signals"}, kwadrat(19, 50, 10))]    # powierzchnia nie jest sygnalizacją (węzły tylko)
        r = self.uruchom("poi", cechy)
        sw = [f for f in r if f["properties"].get("highway") == "traffic_signals"]
        self.assertEqual(1, len(sw))
        self.assertEqual({"minzoom": 14}, sw[0].get("tippecanoe"))
        self.assertNotIn("amenity", sw[0]["properties"])

    def test_style_maja_swiatla(self):
        for n in ("moto-day", "moto-night", "car-day", "car-night"):
            st = json.loads(Path(SILNIK, "apex-style-%s.json" % n).read_text(encoding="utf-8"))
            sig = [l for l in st["layers"] if l["id"] == "signals"]
            self.assertEqual(1, len(sig), n)
            self.assertEqual(["==", ["get", "highway"], "traffic_signals"], sig[0]["filter"])

    def test_style_maja_parking_i_filtr_stacji(self):
        for n in ("moto-day", "moto-night", "car-day", "car-night"):
            st = json.loads(Path(SILNIK, "apex-style-%s.json" % n).read_text(encoding="utf-8"))
            ids = [l["id"] for l in st["layers"]]
            self.assertEqual(["fuel", "parking", "parking-p"], ids[ids.index("fuel"):ids.index("fuel") + 3], n)
            fuel = st["layers"][ids.index("fuel")]
            self.assertEqual(["==", ["get", "amenity"], "fuel"], fuel["filter"])
            self.assertEqual("P", st["layers"][ids.index("parking-p")]["layout"]["text-field"])
            self.assertEqual("Noto Sans Bold", st["layers"][ids.index("parking-p")]["layout"]["text-font"][0])
            self.assertEqual(1, ids.count("parking") )


def czytaj_ntn(sciezka):
    """Mały parser n_*.ntn (NTN1 i NTN2) jak w firmware/ekran/src/core/signs.cpp: [(way, dir, lanes, dest, dest_ref, lane_count, dest_lanes, road_ref)]."""
    import struct
    d = Path(sciezka).read_bytes()
    assert d[:4] == b"NTN1"
    ver = d[4]
    ns, sb = struct.unpack_from("<II", d, 10)
    p = 18
    offs = struct.unpack_from("<%dI" % ns, d, p)
    p += 4 * ns
    blob = d[p:p + sb]
    p += sb

    def st(i):
        if i == 0xFFFF:
            return ""
        return blob[offs[i]:blob.index(b"\0", offs[i])].decode("utf-8")
    (nsign,) = struct.unpack_from("<I", d, p)
    p += 4
    rec = build_map.SIGN_REC2 if ver == 2 else build_map.SIGN_REC
    out = []
    for _ in range(nsign):
        v = rec.unpack_from(d, p)
        p += rec.size
        out.append((v[0], v[1], st(v[2]), st(v[3]), st(v[4])) + ((v[5], st(v[6]), st(v[7])) if ver == 2 else ()))
    return ver, out


class ZnakiPasy(unittest.TestCase):
    """Krok 2 (29.11): n_*.ntn z liczbą pasów, destination:lanes i ref drogi (format NTN2, MAPA_ZNAKI_V2=1); NTN1 bez zmian."""

    def test_liczba_pasow(self):
        lc = build_map.lane_count
        self.assertEqual(3, lc({"lanes": "3"}, True, True))                       # jednokierunkowa, jedziemy zgodnie z tagami
        self.assertEqual(0, lc({"lanes": "3"}, False, True))                      # drugi kierunek jednokierunkowej: nie jedziemy
        self.assertEqual(2, lc({"lanes": "4"}, True, None))                       # dwukierunkowa: połowa parzystego lanes
        self.assertEqual(0, lc({"lanes": "3"}, True, None))                       # nieparzysta: nie zgadujemy
        self.assertEqual(3, lc({"lanes": "5", "lanes:forward": "3"}, True, None))  # lanes:forward wygrywa
        self.assertEqual(2, lc({"lanes": "5", "lanes:backward": "2"}, False, None))
        self.assertEqual(2, lc({"lanes": "2"}, False, False))                      # oneway=-1: jedziemy „backward”
        self.assertEqual(0, lc({"lanes": "x"}, True, True))

    def zapisz(self, v2):
        with tempfile.TemporaryDirectory() as d:
            zapas = build_map.ZNAKI_V2
            build_map.ZNAKI_V2 = v2
            try:
                sg = build_map.Signs()
                sg.sign(50.13192, 18.99125, 342107973, 0, "left|through|through", "Bieruń", "S1", 3, "Bieruń|Katowice|Katowice", "44")
                sg.sign(50.13192, 18.99125, 111, 1, "", "", "", 2, "", "")           # tylko liczba pasów
                sg.sign(50.13192, 18.99125, 222, 0, "", "", "", 0, "", "44")          # tylko ref drogi
                sg.sign(50.13192, 18.99125, 333, 0, "", "", "", 1, "", "")            # jeden pas bez nic = bez znaku
                meta = sg.write(d)
            finally:
                build_map.ZNAKI_V2 = zapas
            pliki = [f for f in os.listdir(d) if f.endswith(".ntn")]
            self.assertEqual(1, len(pliki))
            return meta, czytaj_ntn(os.path.join(d, pliki[0]))

    def test_ntn2_niesie_nowe_pola(self):
        meta, (ver, rec) = self.zapisz(True)
        self.assertEqual((2, 2), (ver, meta["format"]))
        self.assertEqual(3, len(rec))
        r = {x[0]: x for x in rec}
        self.assertEqual((342107973, 0, "left|through|through", "Bieruń", "S1", 3, "Bieruń|Katowice|Katowice", "44"), r[342107973])
        self.assertEqual((2, "", ""), r[111][5:])
        self.assertEqual((0, "", "44"), r[222][5:])
        self.assertNotIn(333, r)

    def test_ntn1_bez_zmian(self):
        meta, (ver, rec) = self.zapisz(False)
        self.assertEqual((1, 1), (ver, meta["format"]))
        self.assertEqual([(342107973, 0, "left|through|through", "Bieruń", "S1")], rec)   # tylko stare pola i tylko znaki ze starymi danymi


class CiekaweGrupyILimit(unittest.TestCase):
    M = [{"n": "Zamek", "g": "zamki", "lat": 50, "lon": 19, "o": "x" * 50}, {"n": "Muzeum", "g": "muzea", "lat": 50, "lon": 19, "o": "x" * 10},
         {"n": "Skała", "g": "przyroda", "lat": 50, "lon": 19, "o": "x" * 30}]

    def test_filtr_grup(self):
        self.assertEqual(["Zamek", "Skała"], [r["n"] for r in dodatki.ciekawe(self.M, None, {"zamki", "przyroda"})])
        self.assertEqual([], dodatki.ciekawe(self.M, None, set()))        # „-” w profilu = bez ciekawych
        self.assertEqual(3, len(dodatki.ciekawe(self.M, None, None)))     # bez --grupy wszystkie

    def test_limit_zostawia_najdluzsze_opisy_i_liczy_ucietych(self):
        rows = dodatki.ciekawe(self.M)
        zostaje, ucieto = dodatki.ogranicz(rows, 2)
        self.assertEqual(1, ucieto)
        self.assertEqual({"Zamek", "Skała"}, {r["n"] for r in zostaje})
        self.assertEqual((rows, 0), dodatki.ogranicz(rows, 10))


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
