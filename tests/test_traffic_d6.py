"""D6-1: jeden budżet prób HTTP do dostawców ruchu w nav.py (stub HTTP, zero żywego API, zero prawdziwych kluczy).

Uruchomienie: python3 -m unittest discover -s tests
"""
import json
import multiprocessing
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
from datetime import datetime, timezone
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "nt1100_jazdy"))
import nav  # noqa: E402
import traffic_budget  # noqa: E402

KEY_T, KEY_H = "TT-TAJNY-KLUCZ-123", "HE-TAJNY-KLUCZ-456"


def ts(y, m, d):
    return datetime(y, m, d, 12, tzinfo=timezone.utc).timestamp()


def long_route(km=100):
    """Prosta na północ, ok. km kilometrów, punkty co ok. 100 m (=> 2 kawałki po 60 km)."""
    n = int(km * 10)
    pts = [(50.0 + i * 0.0009, 19.9) for i in range(n)]
    return pts, nav.cum_dist(pts)


class Stub:
    """Zastępuje nav.http_json: liczy PRÓBY HTTP wg dostawcy; nic nie wychodzi do sieci."""

    def __init__(self, fail=None):
        self.calls, self.fail, self.lock, self.urls = [], fail, threading.Lock(), []

    def __call__(self, url, data=None, headers=None, timeout=25):
        prov = "tomtom" if "tomtom" in url else "here" if "hereapi" in url else "inny"
        with self.lock:
            self.calls.append(prov)
            self.urls.append(url)
        if self.fail and self.fail.get(prov):
            raise self.fail[prov]
        return {"incidents": []} if prov == "tomtom" else {"results": []}

    def n(self, prov=None):
        return len([c for c in self.calls if prov is None or c == prov])


def process_attempts(args):
    data, n = args
    sys.path.insert(0, os.path.join(HERE, "..", "nt1100_jazdy"))
    import nav as nv
    cnt = [0]

    def fake(url, data=None, headers=None, timeout=25):
        cnt[0] += 1
        return {}
    nv.http_json = fake
    x = nv.Nav.__new__(nv.Nav)
    x.data = data
    ok = 0
    for _ in range(n):
        try:
            x._provider_json("here", "incidents", "https://data.traffic.hereapi.com/x?apiKey=K", 5)
            ok += 1
        except nv.TrafficBlocked:
            pass
    return ok, cnt[0]


class BudgetD6Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = self.tmp.name
        self.stub = Stub()
        p = mock.patch.object(nav, "http_json", self.stub)
        p.start()
        self.addCleanup(p.stop)
        self.logs = []
        old = nav.LOG
        nav.LOG = lambda *a: self.logs.append(" ".join(str(x) for x in a))
        self.addCleanup(setattr, nav, "LOG", old)
        p2 = mock.patch("time.time", lambda: ts(2026, 12, 6))
        p2.start()
        self.addCleanup(p2.stop)
        self.pts, self.cum = long_route()

    def nav(self, keys=("tomtom", "here"), cfg=None, init=True):
        s = {"tomtom_key": KEY_T if "tomtom" in keys else "", "here_key": KEY_H if "here" in keys else ""}
        n = nav.Nav(os.path.join(self.data, "share"), self.data, lambda: s)
        if cfg is not None:
            self.write_cfg(cfg)
            if init:
                nav.traffic_budget_init(self.data)
        return n

    def write_cfg(self, cfg):
        with open(os.path.join(self.data, nav.BUDGET_CONFIG), "w") as f:
            json.dump(cfg, f)

    # ---- tryb legacy
    def test_legacy_bez_konfiguracji_dziala_jak_dotad(self):
        n = self.nav()
        out = n.incidents_along(self.pts, self.cum, 0, 100000)
        self.assertEqual((self.stub.n("tomtom"), self.stub.n("here")), (2, 2))   # 2 kawałki x 2 źródła
        self.assertFalse(out["partial"])
        self.assertFalse(os.path.exists(os.path.join(self.data, nav.BUDGET_DB)))   # nic nie tworzy się samo
        u = n.traffic_usage()
        self.assertEqual((u["tomtom"], u["here"]), (2, 2))   # jedyny licznik: dotychczasowy
        self.assertFalse(n.traffic_managed())

    # ---- liczby prób, kawałki, równoległe źródła
    def test_kazda_proba_rezerwuje_dokladnie_raz(self):
        n = self.nav(cfg={"tomtom": {"account": "a", "monthly": 100}, "here": {"account": "b", "monthly": 100}})
        out = n.incidents_along(self.pts, self.cum, 0, 100000)
        self.assertEqual((self.stub.n("tomtom"), self.stub.n("here")), (2, 2))
        self.assertFalse(out["partial"])
        u = n.traffic_usage()
        self.assertEqual((u["tomtom"], u["here"], u["zarzadzany"]), (2, 2, True))   # baza jest jedynym licznikiem
        self.assertNotIn("traffic_usage", n.state)

    def test_odmowa_jednego_dostawcy_daje_wynik_czesciowy(self):
        n = self.nav(cfg={"tomtom": {"account": "a", "monthly": 1}, "here": {"account": "b", "monthly": 100}})
        out = n.incidents_along(self.pts, self.cum, 0, 100000)
        self.assertEqual((self.stub.n("tomtom"), self.stub.n("here")), (1, 2))   # drugi kawałek TomTom bez połączenia
        self.assertTrue(out["partial"])
        self.assertEqual(out["missing"], {"tomtom": "monthly_limit"})

    def test_wszyscy_zablokowani_to_wyjatek_nie_pusta_lista(self):
        n = self.nav(cfg={"tomtom": {"account": "a", "monthly": 0}, "here": {"account": "b", "monthly": 0}})
        with self.assertRaises(nav.TrafficBlocked):
            n.incidents_along(self.pts, self.cum, 0, 50000)
        self.assertEqual(self.stub.n(), 0)

    def test_cache_hit_bez_rezerwacji(self):
        n = self.nav(cfg={"tomtom": {"account": "a", "monthly": 100}, "here": {"account": "b", "monthly": 100}})
        n.route = lambda rid: {"pts": self.pts, "cum": self.cum}
        n.traffic(1, 50.01, 19.9)
        po_pierwszym = self.stub.n()
        n.traffic(1, 50.01, 19.9)
        self.assertEqual(self.stub.n(), po_pierwszym)
        self.assertEqual(n.traffic_usage()["tomtom"], 1)

    def test_blad_i_timeout_licza_sie_bez_zwrotu(self):
        self.stub.fail = {"here": TimeoutError("timed out"), "tomtom": urllib.error.URLError("brak sieci")}
        n = self.nav(cfg={"tomtom": {"account": "a", "monthly": 2}, "here": {"account": "b", "monthly": 2}})
        for _ in range(2):
            with self.assertRaises(RuntimeError):
                n.incidents_along(self.pts, self.cum, 0, 50000)
        self.assertEqual((self.stub.n("tomtom"), self.stub.n("here")), (2, 2))
        with self.assertRaises(nav.TrafficBlocked):   # limit wyczerpany błędnymi próbami
            n.incidents_along(self.pts, self.cum, 0, 50000)
        self.assertEqual(self.stub.n(), 4)

    def test_jedno_zrodlo_pada_drugie_dziala_partial(self):
        self.stub.fail = {"tomtom": urllib.error.HTTPError("https://x/?key=%s" % KEY_T, 403, "Forbidden", {}, None)}
        n = self.nav(cfg={"tomtom": {"account": "a", "monthly": 9}, "here": {"account": "b", "monthly": 9}})
        out = n.incidents_along(self.pts, self.cum, 0, 50000)
        self.assertTrue(out["partial"])
        self.assertEqual(out["missing"], {"tomtom": "error"})

    # ---- dzienny / rodzaj / UTC
    def test_dzienny_i_dobowy_reset_utc(self):
        n = self.nav(keys=("here",), cfg={"here": {"account": "b", "monthly": 100, "daily": 1}})
        now = [ts(2026, 12, 6)]
        with mock.patch("time.time", lambda: now[0]):
            n.incidents_along(self.pts, self.cum, 0, 50000)
            with self.assertRaises(nav.TrafficBlocked) as c:
                n.incidents_along(self.pts, self.cum, 0, 50000)
            self.assertEqual(c.exception.reason, "daily_limit")
            now[0] = ts(2026, 12, 7)
            n.incidents_along(self.pts, self.cum, 0, 50000)
        self.assertEqual(self.stub.n("here"), 2)

    def test_limit_rodzaju_routing_nie_blokuje_incidents(self):
        n = self.nav(keys=("here",), cfg={"here": {"account": "b", "monthly": 50, "incidents_monthly": 1, "routing_monthly": 0}})
        n.incidents_along(self.pts, self.cum, 0, 50000)
        with self.assertRaises(nav.TrafficBlocked) as c:
            n.incidents_along(self.pts, self.cum, 0, 50000)
        self.assertEqual(c.exception.reason, "kind_limit")
        with self.assertRaises(nav.TrafficBlocked) as c:   # ścieżka routing/ETA przez ten sam gateway
            n._provider_json("here", "routing", "https://router.hereapi.com/x", 5)
        self.assertEqual(c.exception.reason, "kind_limit")
        self.assertEqual(self.stub.n(), 1)

    def test_nowy_miesiac_zeruje(self):
        n = self.nav(keys=("here",), cfg={"here": {"account": "b", "monthly": 1}})
        now = [ts(2026, 12, 6)]
        with mock.patch("time.time", lambda: now[0]):
            n.incidents_along(self.pts, self.cum, 0, 50000)
            with self.assertRaises(nav.TrafficBlocked):
                n.incidents_along(self.pts, self.cum, 0, 50000)
            now[0] = ts(2027, 1, 1)
            n.incidents_along(self.pts, self.cum, 0, 50000)

    # ---- restart, zegar, brak pliku/korupcja, polityka, brak konfiguracji
    def test_restart_zachowuje_licznik(self):
        cfg = {"here": {"account": "b", "monthly": 2}}
        n = self.nav(keys=("here",), cfg=cfg)
        n.incidents_along(self.pts, self.cum, 0, 50000)
        n2 = self.nav(keys=("here",))   # „restart”: nowy obiekt, ta sama baza
        n2.incidents_along(self.pts, self.cum, 0, 50000)
        with self.assertRaises(nav.TrafficBlocked):
            n2.incidents_along(self.pts, self.cum, 0, 50000)
        self.assertEqual(self.stub.n(), 2)

    def test_cofniecie_zegara_zero_polaczen(self):
        n = self.nav(keys=("here",), cfg={"here": {"account": "b", "monthly": 50}})
        now = [ts(2026, 12, 6)]
        with mock.patch("time.time", lambda: now[0]):
            n.incidents_along(self.pts, self.cum, 0, 50000)
            now[0] = ts(2026, 12, 5)
            with self.assertRaises(nav.TrafficBlocked) as c:
                n.incidents_along(self.pts, self.cum, 0, 50000)
        self.assertEqual((c.exception.reason, self.stub.n()), ("clock_rollback", 1))

    def test_brak_pliku_bazy_nie_tworzy_sie_sam(self):
        n = self.nav(keys=("here",), cfg={"here": {"account": "b", "monthly": 50}}, init=False)
        with self.assertRaises(nav.TrafficBlocked) as c:
            n.incidents_along(self.pts, self.cum, 0, 50000)
        self.assertEqual((c.exception.reason, self.stub.n()), ("store_unavailable", 0))
        self.assertFalse(os.path.exists(os.path.join(self.data, nav.BUDGET_DB)))

    def test_korupcja_bazy(self):
        n = self.nav(keys=("here",), cfg={"here": {"account": "b", "monthly": 50}})
        with open(os.path.join(self.data, nav.BUDGET_DB), "wb") as f:
            f.write(b"to nie jest sqlite")
        with self.assertRaises(nav.TrafficBlocked):
            n.incidents_along(self.pts, self.cum, 0, 50000)
        self.assertEqual(self.stub.n(), 0)

    def test_zmiana_polityki_blokuje_do_uzgodnienia(self):
        n = self.nav(keys=("here",), cfg={"here": {"account": "b", "monthly": 5}})
        n.incidents_along(self.pts, self.cum, 0, 50000)
        self.write_cfg({"here": {"account": "b", "monthly": 500}})   # podniesienie limitu bez uzgodnienia
        with self.assertRaises(nav.TrafficBlocked) as c:
            n.incidents_along(self.pts, self.cum, 0, 50000)
        self.assertEqual((c.exception.reason, self.stub.n()), ("policy_mismatch", 1))

    def test_zla_konfiguracja_zero_polaczen_nie_legacy(self):
        for bad in ("{nie json", json.dumps({}), json.dumps({"here": {"account": "b"}}),
                    json.dumps({"here": {"account": "b", "monthly": -1}}), json.dumps({"inny": {"account": "b", "monthly": 5}}),
                    json.dumps({"here": {"account": "b", "monthly": 5, "klucz": "x"}})):
            with open(os.path.join(self.data, nav.BUDGET_CONFIG), "w") as f:
                f.write(bad)
            n = self.nav(keys=("here",))
            self.assertTrue(n.traffic_managed())
            with self.assertRaises(nav.TrafficBlocked, msg=bad):
                n.incidents_along(self.pts, self.cum, 0, 50000)
        self.assertEqual(self.stub.n(), 0)

    def test_dostawca_bez_polityki_unconfigured(self):
        n = self.nav(cfg={"here": {"account": "b", "monthly": 50}})   # klucz TomTom jest, polityki TomTom nie ma
        out = n.incidents_along(self.pts, self.cum, 0, 50000)
        self.assertEqual((self.stub.n("tomtom"), self.stub.n("here")), (0, 1))
        self.assertEqual(out["missing"], {"tomtom": "unconfigured"})

    def test_limit_zero_zero_polaczen(self):
        n = self.nav(keys=("here",), cfg={"here": {"account": "b", "monthly": 0}})
        with self.assertRaises(nav.TrafficBlocked):
            n.incidents_along(self.pts, self.cum, 0, 50000)
        self.assertEqual(self.stub.n(), 0)

    # ---- współbieżność
    def test_watki_rownolegle_nie_przekraczaja_limitu(self):
        n = self.nav(keys=("here",), cfg={"here": {"account": "b", "monthly": 17}})
        ok = []

        def w():
            for _ in range(10):
                try:
                    n._provider_json("here", "incidents", "https://data.traffic.hereapi.com/x", 5)
                    ok.append(1)
                except nav.TrafficBlocked:
                    pass
        ts_ = [threading.Thread(target=w) for _ in range(8)]
        [t.start() for t in ts_]
        [t.join() for t in ts_]
        self.assertEqual((len(ok), self.stub.n("here")), (17, 17))

    def test_dwa_procesy_wspolna_baza(self):
        self.nav(keys=("here",), cfg={"here": {"account": "b", "monthly": 23}})
        with multiprocessing.get_context("spawn").Pool(3) as p:
            res = p.map(process_attempts, [(self.data, 20)] * 3)
        self.assertEqual(sum(r[0] for r in res), 23)
        self.assertEqual(sum(r[1] for r in res), 23)   # liczba prób HTTP w stubach = rezerwacje

    # ---- sekrety
    def test_klucze_i_wspolrzedne_nie_w_logach_ani_bledach(self):
        self.stub.fail = {"here": urllib.error.URLError("https://x/?apiKey=%s lat=50.0" % KEY_H),
                          "tomtom": urllib.error.HTTPError("https://x/?key=%s" % KEY_T, 500, "x", {}, None)}
        n = self.nav(cfg={"tomtom": {"account": "a", "monthly": 9}, "here": {"account": "b", "monthly": 0}})
        with self.assertRaises(RuntimeError) as c:
            n.incidents_along(self.pts, self.cum, 0, 50000)
        tekst = " ".join(self.logs) + str(c.exception)
        for sekret in (KEY_T, KEY_H, "apiKey", "50.0", "19.9"):
            self.assertNotIn(sekret, tekst)
        # klucz jest w zapytaniu do dostawcy (tak działa API), ale tylko tam
        self.assertTrue(all(KEY_T in u for u in self.stub.urls))

    def test_jedyne_wywolania_dostawcow_przechodza_przez_gateway(self):
        # żadnej bocznej drogi: nav.py woła TomTom/HERE tylko w _provider_json
        src = open(os.path.join(HERE, "..", "nt1100_jazdy", "nav.py"), encoding="utf-8").read()
        for host in ("api.tomtom.com", "hereapi.com"):
            self.assertEqual(src.count(host), 1, host)
        self.assertEqual(src.count("self._provider_json("), 2)
        for f in ("navapi.py", "server.py"):
            t = open(os.path.join(HERE, "..", "nt1100_jazdy", f), encoding="utf-8").read()
            self.assertNotIn("api.tomtom.com", t)
            self.assertNotIn("hereapi.com", t)


if __name__ == "__main__":
    unittest.main()
