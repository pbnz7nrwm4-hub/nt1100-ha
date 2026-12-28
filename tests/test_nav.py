"""Tests of the navigation part of the add-on (no Home Assistant, no internet).

Run: python3 -m unittest discover -s tests
"""
import binascii
import functools
import io
import importlib.util
import json
import math
import os
import shutil
import struct
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.join(HERE, "..", "nt1100_jazdy")
SERVER = os.path.join(ADDON, "server.py")
BUILD_MAP = os.path.join(HERE, "..", "silnik-tras", "build_map.py")

TMP = tempfile.mkdtemp(prefix="nt1100-nav-test-")
os.environ.update({
    "NT_SHARE": os.path.join(TMP, "share"), "NT_DATA": os.path.join(TMP, "data"),
    "NT_INGRESS_PEERS": "127.0.0.1", "NT_INGRESS_PORT": "0", "NT_INGEST_PORT": "0", "NT_WEATHER": "0",
    "SUPERVISOR_TOKEN": "", "NT_FIRMWARE": os.path.join(TMP, "fw"),
})
os.environ["no_proxy"] = os.environ.get("no_proxy", "") + ",127.0.0.1,localhost"
os.environ["NO_PROXY"] = os.environ["no_proxy"]
sys.path.insert(0, ADDON)
spec = importlib.util.spec_from_file_location("server", SERVER)
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)
import nav  # noqa: E402


# Testy nie wychodzą do internetu (Open-Meteo, Photon, TomTom, Google): na CI wolna odpowiedź
# trzymała zapytanie do lokalnego serwera ponad 20 s i 9 testów kończyło się limitem czasu (14.11).
# Zapytania poza 127.0.0.1/localhost od razu dostają błąd sieci; kod łapie go jak brak internetu.
_URLOPEN = urllib.request.urlopen


def _tylko_lokalnie(req, *a, **k):
    url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
    host = urllib.parse.urlsplit(url).hostname or ""
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise urllib.error.URLError("testy bez internetu: " + host)
    return _URLOPEN(req, *a, **k)


def setUpModule():
    urllib.request.urlopen = _tylko_lokalnie


def tearDownModule():
    urllib.request.urlopen = _URLOPEN
import ntt  # noqa: E402

_ms = importlib.util.spec_from_file_location("mapa_serwer", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "silnik-tras", "mapa-serwer.py"))
MS = importlib.util.module_from_spec(_ms)
_ms.loader.exec_module(MS)

spec2 = importlib.util.spec_from_file_location("build_map", BUILD_MAP)
build_map = importlib.util.module_from_spec(spec2)
spec2.loader.exec_module(build_map)

KEY = "klucz-testowy"


def line(lat0, lon0, heading, length_m, step_m=20.0):
    """Points along a straight line (lat, lon)."""
    out = []
    n = int(length_m / step_m) + 1
    for i in range(n):
        d = i * step_m
        lat = lat0 + d * math.cos(math.radians(heading)) / 111320.0
        lon = lon0 + d * math.sin(math.radians(heading)) / (111320.0 * math.cos(math.radians(lat0)))
        out.append((lat, lon))
    return out


def l_shape():
    """1 km north then 1 km east: one right turn."""
    a = line(50.0, 19.9, 0, 1000)
    b = line(a[-1][0], a[-1][1], 90, 1000)[1:]
    return a + b


GPX = """<?xml version="1.0"?>
<gpx version="1.1" creator="test" xmlns="http://www.topografix.com/GPX/1/1">
<wpt lat="50.0045" lon="19.9"><name>Przełęcz</name></wpt>
<wpt lat="51.0" lon="21.0"><name>daleko</name></wpt>
<trk><name>Testowa</name><trkseg>%s</trkseg></trk></gpx>"""


class FakeGraphHopper(BaseHTTPRequestHandler):
    """Answers /route with the L-shaped path regardless of the request."""
    calls = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or b"{}"))
        FakeGraphHopper.calls.append(body)
        pts = l_shape()
        n = len(pts)
        out = {"paths": [{
            "points": {"coordinates": [[p[1], p[0]] for p in pts]},
            "distance": 2000.0, "time": 120000,
            "details": {"time": [[0, n - 1, 120000]], "max_speed": [[0, n // 2, 90], [n // 2, n - 1, 50]]},
            "instructions": [{"sign": 0, "interval": [0, 50], "street_name": "Północna"},
                             {"sign": 2, "interval": [50, 100], "street_name": "Wschodnia"},
                             {"sign": 4, "interval": [100, 100], "street_name": ""}],
        }]}
        if body.get("algorithm") == "alternative_route":
            # 1.5.46: a second, longer way (east first, then north)
            a = line(50.0, 19.9, 90, 1000)
            b = line(a[-1][0], a[-1][1], 0, 1200)[1:]
            p2 = a + b
            out["paths"].append({"points": {"coordinates": [[p[1], p[0]] for p in p2]}, "distance": 2200.0, "time": 150000,
                                 "details": {"time": [[0, len(p2) - 1, 150000]]}, "instructions": []})
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class GeometryTest(unittest.TestCase):
    def test_turns_from_geometry(self):
        pts = nav.densify(l_shape(), 30)
        cum = nav.cum_dist(pts)
        turns = nav.turns_from_geometry(pts, cum)
        kinds = [t["type"] for t in turns]
        self.assertEqual(kinds, [nav.T_RIGHT])
        self.assertAlmostEqual(cum[turns[0]["idx"]], 1000, delta=20)

    def test_curviness_levels(self):
        pts = nav.densify(l_shape(), 30)
        c = nav.curviness(pts, nav.cum_dist(pts))
        self.assertEqual(c["level"], "lekko kręta")
        wind = []
        lat, lon, head = 50.0, 19.9, 0.0
        for t in range(600):
            head += 6 * math.sin(t / 15.0)
            lat += 15 * math.cos(math.radians(head)) / 111320
            lon += 15 * math.sin(math.radians(head)) / (111320 * math.cos(math.radians(lat)))
            wind.append((lat, lon))
        c = nav.curviness(wind, nav.cum_dist(wind))
        self.assertEqual(c["level"], "bardzo kręta")

    def test_curviness_skips_junction_turns(self):
        # skręt w prawo na skrzyżowaniu (z silnika tras) nie podnosi krętości trasy
        pts = nav.densify(l_shape(), 30)
        cum = nav.cum_dist(pts)
        full = nav.curviness(pts, cum)
        j = min(range(len(cum)), key=lambda i: abs(cum[i] - 1000))
        no_junction = nav.curviness(pts, cum, turns=[{"idx": j, "type": nav.T_RIGHT}])
        self.assertLess(no_junction["deg_km"], full["deg_km"])
        self.assertEqual(no_junction["level"], "prosta")
        # łagodne „lekko w prawo” zostaje policzone
        slight = nav.curviness(pts, cum, turns=[{"idx": j, "type": nav.T_SLIGHT_R}])
        self.assertEqual(slight["deg_km"], full["deg_km"])

    def test_search_without_language(self):
        # Photon odrzuca lang=pl; zapytanie ma iść bez parametru języka.
        seen = []
        orig = nav.http_json
        nav.http_json = lambda url, timeout=0: seen.append(url) or {"features": [{
            "properties": {"name": "Rynek", "city": "Wrocław"},
            "geometry": {"coordinates": [17.03, 51.11]}}]}
        try:
            out = nav.Nav.search(None, "Wrocław Rynek", 50.1, 19.1)
            name = nav.Nav.reverse(None, 51.11, 17.03)
        finally:
            nav.http_json = orig
        self.assertEqual(out[0]["lat"], 51.11)
        self.assertEqual(name, "Rynek")
        self.assertTrue(seen and all("lang=" not in u for u in seen))

    def test_weather_one_request_and_cache(self):
        seen = []
        hourly = {"time": [time.strftime("%Y-%m-%dT%H:00", time.gmtime(time.time() + h * 3600)) for h in range(-2, 30)]}
        for k in ("temperature_2m", "precipitation_probability", "precipitation", "weather_code", "wind_speed_10m", "wind_gusts_10m"):
            hourly[k] = [1] * len(hourly["time"])

        def fake(url, timeout=0):
            seen.append(url)
            n = len(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["latitude"][0].split(","))
            return [{"hourly": hourly} for _ in range(n)] if n > 1 else {"hourly": hourly}
        orig = nav.http_json
        nav.http_json = fake
        nav.WX_CACHE.clear()
        try:
            pts = line(50.5, 19.0, 0, 120000, 1000.0)
            times = [i * 60 for i in range(len(pts))]  # 2 h jazdy, punkt co 30 min
            wx = nav.Nav.weather_along(None, pts, None, times)
            self.assertEqual(len(seen), 1)
            self.assertEqual(len(wx), 5)
            nav.Nav.weather_along(None, pts, None, times)
            self.assertEqual(len(seen), 1)  # z pamięci
        finally:
            nav.http_json = orig
            nav.WX_CACHE.clear()

    def test_place_links(self):
        p = nav.Nav.parse_place_link("https://www.google.com/maps/place/Zakopane/@49.2992,19.9496,14z/data=xyz")
        self.assertAlmostEqual(p["lat"], 49.2992)
        self.assertEqual(p["name"], "Zakopane")
        p = nav.Nav.parse_place_link("https://maps.apple.com/?ll=50.0614,19.9366&q=Kraków")
        self.assertAlmostEqual(p["lon"], 19.9366)
        p = nav.Nav.parse_place_link("50.06, 19.94")
        self.assertAlmostEqual(p["lat"], 50.06)
        self.assertIsNone(nav.Nav.parse_place_link("Zakopane"))
        self.assertIsNone(nav.Nav.parse_place_link("https://maps.app.goo.gl/abc"))

    def test_gpx_round_trip(self):
        pts = l_shape()
        seg = "".join('<trkpt lat="%.6f" lon="%.6f"></trkpt>' % p for p in pts)
        g = nav.parse_gpx((GPX % seg).encode())
        self.assertEqual(g["name"], "Testowa")
        self.assertEqual(len(g["pts"]), len(pts))
        self.assertEqual(len(g["wpts"]), 2)
        route = {"name": "Testowa", "pts": pts, "cum": nav.cum_dist(pts), "waypoints": [{"idx": 0, "name": "start"}],
                 "turns": []}
        back = nav.parse_gpx(nav.to_gpx(route).encode())
        self.assertEqual(len(back["pts"]), len(pts))

    def test_gpx_bmw_round_trip(self):
        # 1.5.41: the layout of BMW Motorrad Connected (Adrian's file Poprad - Bierun, 8.11): trk = road,
        # rte = named stops, cnrd:routeOptions -> variant and avoidances
        pts = l_shape()
        route = {"name": "Próbna", "pts": pts, "variant": "kreto", "avoid": ["platne", "gruntowe"],
                 "waypoints": [{"idx": len(pts) // 2, "name": "Huty"}]}
        x = nav.to_gpx_bmw(route)
        self.assertIn('creator="BMW Motorrad Connected"', x)
        self.assertIn('windingness="medium"', x)
        self.assertIn('tollRoads="forbid" dirtRoads="forbid"', x)
        self.assertIn('motorways="allow"', x)
        g = nav.parse_gpx(x.encode())
        self.assertEqual(len(g["pts"]), len(pts))
        self.assertEqual(g["variant"], "kreto")
        self.assertEqual(g["avoid"], ["platne", "gruntowe"])
        self.assertEqual([w["name"] for w in g["wpts"]], ["Huty"])

    def test_gpx_bmw_stabilized(self):
        # 1.5.46 (Kurviger „route stabilization”, Adrian 9.11 „pod BMW”): shaping points 300 m after turns onto
        # another road, at most one per 8 km, long straight stretches every 16 km; read back they are not stops
        pts = []
        lat, lon = 50.0, 19.9
        turns = []
        for k in range(12):                          # 12 legs of 5 km, alternating north / east
            seg = line(lat, lon, 0 if k % 2 == 0 else 90, 5000, 25.0)
            if pts:
                turns.append({"idx": len(pts) - 1, "type": nav.T_RIGHT if k % 2 else nav.T_LEFT, "text": "Droga %d" % k})
                seg = seg[1:]
            pts += seg
            lat, lon = pts[-1]
        route = {"name": "Długa", "pts": pts, "cum": nav.cum_dist(pts), "variant": "kreto", "turns": turns,
                 "waypoints": [{"idx": len(pts) - 1, "name": "cel", "kind": 2}]}
        sp = nav.stabilize_points(route)
        self.assertTrue(4 <= len(sp) <= 8, sp)
        cum = route["cum"]
        gaps = [cum[b[0]] - cum[a[0]] for a, b in zip(sp, sp[1:])]
        self.assertTrue(all(g >= 8000 for g in gaps), gaps)
        x = nav.to_gpx_bmw(route)
        self.assertEqual(x.count("<type>shaping</type>"), len(sp))
        self.assertEqual(nav.parse_gpx(x.encode())["wpts"], [])   # shaping points are not stops

    def test_closures_kept_without_delay(self):
        # 1.5.46 (a10): a road closure (TomTom iconCategory 8) stays even with no delay, first on the list
        pts = nav.densify(l_shape(), 30)
        cum = nav.cum_dist(pts)
        n = nav.Nav(os.path.join(TMP, "cl"), TMP, lambda: {"tomtom_key": "k"})
        old = nav.http_json
        nav.http_json = lambda *a, **k: {"incidents": [
            {"geometry": {"type": "LineString", "coordinates": [[19.95, 50.2], [pts[40][1], pts[40][0]]]},
             "properties": {"iconCategory": 8, "magnitudeOfDelay": 4, "delay": 0, "events": [{"description": "zamknięta"}]}},
            {"geometry": {"type": "Point", "coordinates": [pts[10][1], pts[10][0]]},
             "properties": {"iconCategory": 6, "magnitudeOfDelay": 1, "delay": 20}}]}
        try:
            out = n.incidents_along(pts, cum, 0, 50000)
        finally:
            nav.http_json = old
        self.assertEqual(out["closed"], 1)
        self.assertEqual(len(out["incidents"]), 1)
        self.assertTrue(out["incidents"][0]["closed"])
        self.assertEqual(out["incidents"][0]["idx"], 40)

    def test_pack_ntr_header(self):
        pts = nav.densify(l_shape(), 30)
        cum = nav.cum_dist(pts)
        route = {"id": 7, "version": 1234, "name": "Próbna ąę", "pts": pts, "cum": cum, "times": [i * 2 for i in range(len(pts))],
                 "turns": [{"idx": 3, "type": nav.T_RIGHT, "exit": 0, "text": "Wschodnia"}],
                 "limits": [{"idx": 0, "kmh": 90}], "cameras": [{"idx": 5, "type": 1, "limit": 50, "pair": 0}],
                 "weather": [{"idx": 0, "t": 1700000000, "temp": 12.4, "rain_prob": 30, "code": 61, "wind": 20}],
                 "waypoints": [{"idx": len(pts) - 1, "name": "cel", "kind": 2}]}
        b = nav.pack_ntr(route)
        magic, ver, _, nwp, rid, rver, npts, nturn, nlim, ncam, nwx, _, name = struct.unpack_from("<4sBBHIIIHHHHH40s", b, 0)
        self.assertEqual((magic, rid, rver, npts, nturn, nlim, ncam, nwx, nwp), (b"NTR1", 7, 1234, len(pts), 1, 1, 1, 1, 1))
        self.assertEqual(name.rstrip(b"\0").decode(), "Próbna ąę")
        head = struct.calcsize("<4sBBHIIIHHHHH40s")
        self.assertEqual(len(b), head + 14 * len(pts) + 40 + 8 + 8 + 12 + 40)
        lat, lon, c, t = struct.unpack_from("<iiIH", b, head + 14 * 10)
        self.assertEqual(c, int(cum[10]))
        self.assertEqual(t, 2)


    def test_pack_ntr_leg_variants(self):
        """1.5.32: „Mój plan” – wariant trasy w nagłówku, wariant odcinka przy przystanku, na którym się kończy."""
        pts = nav.densify(l_shape(), 30)
        route = {"id": 2, "version": 1, "name": "plan", "variant": "mix", "pts": pts, "cum": nav.cum_dist(pts), "turns": [],
                 "waypoints": [{"idx": 10, "name": "A", "kind": 1, "leg": "kreto"},
                               {"idx": len(pts) - 1, "name": "cel", "kind": 2, "leg": "szybko"}]}
        b = nav.pack_ntr(route)
        self.assertEqual(struct.unpack_from("<4sBB", b, 0)[2], nav.VARIANT_CODE["mix"])
        w2 = struct.unpack_from("<IBBH32s", b, len(b) - 40)
        w1 = struct.unpack_from("<IBBH32s", b, len(b) - 80)
        self.assertEqual((w1[0], w1[2]), (10, nav.VARIANT_CODE["kreto"]))
        self.assertEqual((w2[1], w2[2]), (2, nav.VARIANT_CODE["szybko"]))
        route["variant"] = None
        for w in route["waypoints"]:
            w.pop("leg")
        b = nav.pack_ntr(route)  # zwykła trasa: pola jak dawniej (zera)
        self.assertEqual(struct.unpack_from("<4sBB", b, 0)[2], 0)
        self.assertEqual(struct.unpack_from("<IBBH32s", b, len(b) - 40)[2], 0)

    def test_pack_ntr_utf8_cut(self):
        """Długie polskie nazwy obcięte bez przecinania litery (ekran rysował krzaczek)."""
        self.assertEqual(nav.utf8_cut("ąąą", 5), "ąą".encode())
        self.assertEqual(nav.utf8_cut("abc", 5), b"abc")
        self.assertEqual(nav.utf8_cut(None, 5), b"")
        pts = nav.densify(l_shape(), 30)
        name = "Przełęcz Salmopolska → Szczyrk → Żywiec"  # 44 bajty+
        route = {"id": 1, "version": 1, "name": name, "pts": pts, "cum": nav.cum_dist(pts),
                 "turns": [{"idx": 3, "type": nav.T_RIGHT, "exit": 0, "text": "ulica Źródlana–Łąkowa–Ściegiennego"}],
                 "waypoints": [{"idx": len(pts) - 1, "name": "Schronisko na Hali Łabowskiej ąę", "kind": 2}]}
        b = nav.pack_ntr(route)
        head = struct.calcsize("<4sBBHIIIHHHHH40s")
        raw = struct.unpack_from("<4sBBHIIIHHHHH40s", b, 0)[-1].rstrip(b"\0")
        self.assertTrue(name.startswith(raw.decode("utf-8")))  # poprawny UTF-8, bez ucinania litery
        t = struct.unpack_from("<IBBH32s", b, head + 14 * len(pts))[-1].rstrip(b"\0")
        t.decode("utf-8")
        w = struct.unpack_from("<IBBH32s", b, len(b) - 40)[-1].rstrip(b"\0")
        w.decode("utf-8")

    def test_gpx_name_and_many_waypoints_fast(self):
        """Nazwa trasy z trk, nie z punktów; duży plik z wieloma nazwami liczy się szybko."""
        pts = line(50.0, 19.9, 0, 40000, 2.0)
        wpts = "".join('<wpt lat="%.6f" lon="19.9"><name>p%d</name></wpt>' % (50.0 + i * 1e-4, i) for i in range(2000))
        seg = "".join('<trkpt lat="%.6f" lon="%.6f"><name>pkt</name></trkpt>' % p for p in pts)
        data = ('<?xml version="1.0"?><gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1">%s'
                '<trk><name>Długa</name><trkseg>%s</trkseg></trk></gpx>' % (wpts, seg)).encode()
        t = time.time()
        g = nav.parse_gpx(data)
        self.assertLess(time.time() - t, 5)
        self.assertEqual(g["name"], "Długa")
        self.assertEqual(len(g["pts"]), len(pts))

    def test_route_at_needs_history(self):
        """Jazda sprzed zaplanowania trasy nie dostaje „zgodności” z bieżącą trasą."""
        d = tempfile.mkdtemp(prefix="nt1100-ra-")
        try:
            n = nav.Nav(os.path.join(d, "s"), d, lambda: {})
            self.assertIsNone(n.route_at(time.time()))
            n.save_state(current_history=[{"t": 1000, "rid": 4}, {"t": 2000, "rid": 5}])
            self.assertIsNone(n.route_at(999))
            self.assertEqual(n.route_at(1500), 4)
            self.assertEqual(n.route_at(5000), 5)
        finally:
            shutil.rmtree(d, ignore_errors=True)


class RefineTurnsTest(unittest.TestCase):
    """1.7.15: reguły kąta skrętu z ekranu (groute.cpp 3c38049) zastosowane do wskazówek silnika tras."""

    @staticmethod
    def pts_m(*xy):
        import math
        la0, lo0 = 50.0, 19.9
        return [(la0 + y / 110574.0, lo0 + x / (111320.0 * math.cos(math.radians(la0)))) for x, y in xy]

    @staticmethod
    def prosta(a, b, krok=10.0):
        import math
        d = math.hypot(b[0] - a[0], b[1] - a[1])
        n = max(1, int(d // krok))
        return [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(n + 1)]

    def trasa(self, *wierzcholki):
        xy = []
        for a, b in zip(wierzcholki, wierzcholki[1:]):
            seg = self.prosta(a, b)
            xy += seg if not xy else seg[1:]
        return self.pts_m(*xy), xy

    def idx_przy(self, xy, punkt):
        return min(range(len(xy)), key=lambda i: (xy[i][0] - punkt[0]) ** 2 + (xy[i][1] - punkt[1]) ** 2)

    def test_prawdziwy_skret_zostaje_i_ma_rodzaj_z_kata(self):
        pts, xy = self.trasa((0, -100), (0, 0), (100, 0))              # prawy kąt prosty
        i = self.idx_przy(xy, (0, 0))
        r = nav.refine_turns(pts, [{"idx": i, "type": nav.T_RIGHT, "exit": 0, "text": "Polna"}])
        self.assertEqual([nav.T_RIGHT], [x["type"] for x in r])
        pts, xy = self.trasa((0, -100), (0, 0), (-100, -60))           # ostry w lewo (ok. 149 stopni)
        i = self.idx_przy(xy, (0, 0))
        r = nav.refine_turns(pts, [{"idx": i, "type": nav.T_LEFT, "exit": 0, "text": ""}])
        self.assertEqual([nav.T_SHARP_L], [x["type"] for x in r])
        r = nav.refine_turns(pts, [{"idx": i, "type": nav.T_RIGHT, "exit": 0, "text": ""}])      # przeciwny kierunek: zostaje wskazówka silnika
        self.assertEqual([nav.T_RIGHT], [x["type"] for x in r])

    def test_szeroki_wezel_z_skokiem_ksztaltu_to_nie_skret(self):
        # kształt tuż przy węźle skacze bokiem (ok. 25 stopni), a szerzej droga idzie prosto: lekki skręt silnika znika
        pts, xy = self.trasa((0, -100), (0, 0), (14, 20), (14, 80))
        i = self.idx_przy(xy, (0, 0))
        r = nav.refine_turns(pts, [{"idx": i, "type": nav.T_SLIGHT_R, "exit": 0, "text": "Mikołowska"}])
        self.assertEqual([], r)

    def test_ta_sama_ulica_lagodnie_zakreca_to_nie_skret(self):
        pts, xy = self.trasa((0, -100), (0, 0), (50, 87))              # ok. 30 stopni w prawo
        i = self.idx_przy(xy, (0, 0))
        przed = {"idx": 1, "type": nav.T_WAYPOINT, "exit": 0, "text": "Mikołowska"}
        r = nav.refine_turns(pts, [przed, {"idx": i, "type": nav.T_SLIGHT_R, "exit": 0, "text": "Mikołowska"}])
        self.assertEqual([nav.T_WAYPOINT], [x["type"] for x in r])
        r = nav.refine_turns(pts, [przed, {"idx": i, "type": nav.T_SLIGHT_R, "exit": 0, "text": "Katowicka"}])    # inna ulica: skręt zostaje
        self.assertEqual([nav.T_WAYPOINT, nav.T_SLIGHT_R], [x["type"] for x in r])

    def test_ronda_rozwidlenia_meta_bez_zmian(self):
        pts, xy = self.trasa((0, -100), (0, 0), (100, 0))
        i = self.idx_przy(xy, (0, 0))
        wej = [{"idx": i, "type": t, "exit": 2, "text": "X"} for t in (nav.T_ROUNDABOUT, nav.T_KEEP_L, nav.T_KEEP_R, nav.T_UTURN, nav.T_FERRY)] + \
              [{"idx": len(pts) - 1, "type": nav.T_FINISH, "exit": 0, "text": ""}]
        self.assertEqual(wej, nav.refine_turns(pts, wej))
        self.assertEqual([], nav.refine_turns(pts, []))


class TileTest(unittest.TestCase):
    def test_write_and_read_cell(self):
        cell = build_map.Cell((500, 199))
        pts = l_shape()
        cell.add_way(12345, 4, ntt.F_LIT, 90, 70, "Długa", "DW958", pts, [(0, 1), (len(pts) - 1, 2)])
        cell.add_way(12346, 9, ntt.F_UNPAVED | ntt.F_ONEWAY, 0, 0, "", "", pts[:3], [])
        cell.add_point(900, 50.001, 19.9, ntt.P_CAMERA, 50, "", 0)
        cell.add_point(901, 50.002, 19.9, ntt.P_FUEL, 0, "Orlen", 0)
        d = tempfile.mkdtemp(prefix="nt1100-ntt-")
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "c_500_199.ntt")
        cell.write(path)
        ways, points = ntt.read_cell(path)
        self.assertEqual(len(ways), 2)
        w = ways[0]
        self.assertEqual((w.id, w.cls, w.limit, w.limit_back, w.name, w.ref, len(w.pts)), (12345, 4, 90, 70, "Długa", "DW958", len(pts)))
        self.assertAlmostEqual(w.pts[-1][0], pts[-1][0], places=6)
        self.assertEqual(w.junctions, [(0, 1), (len(pts) - 1, 2)])
        self.assertTrue(ways[1].flags & ntt.F_UNPAVED)
        self.assertEqual([p.kind for p in points], [ntt.P_CAMERA, ntt.P_FUEL])
        self.assertEqual(points[1].name, "Orlen")
        m = ntt.Map(d)
        r = m.match_road(50.0005, 19.9, heading=0)
        self.assertIsNotNone(r)
        self.assertEqual(r[0].id, 12345)
        self.assertTrue(r[2])
        r = m.match_road(50.0005, 19.9, heading=180)
        self.assertFalse(r[2])
        near = m.points_near(50.0, 19.9, 500, kinds={ntt.P_CAMERA})
        self.assertEqual(len(near), 1)
        self.assertEqual(near[0][1].limit, 50)


class TileSampleTest(unittest.TestCase):
    def test_bbox_sample_covers_area(self):
        cell = build_map.Cell((500, 199))
        cell.add_way(1, 4, 0, 90, 90, "", "", line(50.0, 19.9, 90, 5000, 50.0), [])
        nid = 1000
        for i in range(30):
            for k in range(30):
                cell.add_point(nid, 50.0 + i * 0.003, 19.9 + k * 0.003, ntt.P_FUEL, 0, "", 0)
                nid += 1
        cell.add_point(5, 50.09, 19.99, ntt.P_CAMERA, 50, "", 0)
        d = tempfile.mkdtemp(prefix="nt1100-ntt-")
        self.addCleanup(shutil.rmtree, d, True)
        cell.write(os.path.join(d, "c_500_199.ntt"))
        m = ntt.Map(d)
        pts = m.points_in_bbox(50.0, 19.9, 50.1, 20.0, None, 100)
        self.assertEqual(len(pts), 100)
        self.assertIn(ntt.P_CAMERA, [p.kind for p in pts])
        self.assertGreater(max(p.lat for p in pts), 50.07)  # nie tylko południe obszaru
        # dopasowanie drogi przez siatkę odcinków, także daleko od początku drogi
        r = m.match_road(50.0001, 19.9 + 4000 / (111320.0 * math.cos(math.radians(50.0))), heading=90)
        self.assertIsNotNone(r)
        self.assertEqual(r[0].id, 1)
        self.assertIsNone(m.match_road(50.01, 19.95, radius_m=30))


class NavServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for d in (srv.RIDES, srv.INCOMING, srv.CACHE, srv.DATA):
            os.makedirs(d, exist_ok=True)
        with open(os.path.join(srv.DATA, "options.json"), "w") as f:
            json.dump({"klucz": KEY}, f)
        srv.navapi.init(srv)
        cls.page = srv.serve(0, srv.Page)
        cls.ingest = srv.serve(0, srv.Ingest)
        cls.gh = ThreadingHTTPServer(("127.0.0.1", 0), FakeGraphHopper)
        threading.Thread(target=cls.gh.serve_forever, daemon=True).start()
        cls.pu = "http://127.0.0.1:%d" % cls.page.server_address[1]
        cls.iu = "http://127.0.0.1:%d" % cls.ingest.server_address[1]
        cls.ghu = "http://127.0.0.1:%d" % cls.gh.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.page.shutdown()
        cls.ingest.shutdown()
        cls.gh.shutdown()
        shutil.rmtree(TMP, ignore_errors=True)

    def req(self, url, data=None, headers=None, method=None):
        r = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
        try:
            with urllib.request.urlopen(r, timeout=20) as resp:
                return resp.status, resp.read(), dict(resp.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers)

    def jpost(self, url, obj, headers=None):
        code, body, _ = self.req(url, json.dumps(obj).encode(), dict({"Content-Type": "application/json"}, **(headers or {})), "POST")
        return code, json.loads(body)

    def test_00_apex_para_tryb_zarzadzany_bez_kluczy(self):
        # D6-1: w trybie zarządzanym (plik budżetu) Stacja nie dostaje kluczy TomTom/HERE; bez pliku jak dotąd
        nv = srv.navapi.NAV
        old = nv.settings
        nv.settings = lambda: {"tomtom_key": "TT-SEKRET", "here_key": "HE-SEKRET", "google_key": ""}
        cfg = os.path.join(srv.DATA, "traffic_budget.json")
        try:
            code, body, _ = self.req(self.iu + "/api/nav/apex-para", headers={"X-Klucz": KEY})
            j = json.loads(body)
            self.assertEqual((j["tomtom_key"], j["here_key"], j["tryb_zarzadzany"]), ("TT-SEKRET", "HE-SEKRET", False))
            with open(cfg, "w") as f:
                json.dump({"here": {"account": "a", "monthly": 5}}, f)
            code, body, _ = self.req(self.iu + "/api/nav/apex-para", headers={"X-Klucz": KEY})
            j = json.loads(body)
            self.assertEqual((j["tomtom_key"], j["here_key"], j["tryb_zarzadzany"]), ("", "", True))
            self.assertNotIn("SEKRET", body.decode())
        finally:
            nv.settings = old
            if os.path.exists(cfg):
                os.remove(cfg)

    def test_01_page_lists_and_script(self):
        code, body, _ = self.req(self.pu + "/api/nav/routes")
        self.assertEqual(code, 200)
        j = json.loads(body)
        self.assertEqual(j["routes"], [])
        self.assertFalse(j["map"]["available"])
        self.assertEqual(j["settings"]["default_variant"], "kreto")
        code, body, h = self.req(self.pu + "/nav.js")
        self.assertEqual(code, 200)
        self.assertIn(b"Nawigacja", body)
        code, body, _ = self.req(self.pu + "/")
        self.assertIn(b'src="nav.js"', body)

    def test_02b_screen_own_key(self):
        # 1.5.35: ekran ma osobny klucz; po „tylko klucz ekranu” klucz skrzynki nie wpuszcza ekranu, ale skrzynkę tak
        code, body, _ = self.req(self.pu + "/api/settings")
        sk = json.loads(body)["screen_key"]
        self.assertTrue(sk and sk != KEY)
        self.assertEqual(self.req(self.iu + "/api/nav/ping?klucz=" + sk)[0], 200)
        self.assertEqual(self.req(self.iu + "/api/nav/ping", headers={"X-Klucz": sk})[0], 200)
        self.assertEqual(self.req(self.iu + "/api/ping", headers={"X-Klucz": sk})[0], 401)  # skrzynka tylko swoim
        try:
            self.assertEqual(self.jpost(self.pu + "/api/settings", {"screen_key_only": True})[0], 200)
            self.assertEqual(self.req(self.iu + "/api/nav/ping?klucz=" + KEY)[0], 401)
            self.assertEqual(self.req(self.iu + "/api/ping", headers={"X-Klucz": KEY})[0], 200)
            code, j = self.jpost(self.pu + "/api/screen_key/new", {})
            self.assertEqual(code, 200)
            self.assertNotEqual(j["screen_key"], sk)
            self.assertEqual(self.req(self.iu + "/api/nav/ping?klucz=" + sk)[0], 401)
            self.assertEqual(self.req(self.iu + "/api/nav/ping?klucz=" + j["screen_key"])[0], 200)
        finally:
            self.jpost(self.pu + "/api/settings", {"screen_key_only": False})

    def test_02_screen_needs_key(self):
        code, body, _ = self.req(self.iu + "/api/nav/ping")
        self.assertEqual(code, 401)
        code, body, _ = self.req(self.iu + "/api/nav/ping?klucz=zly")
        self.assertEqual(code, 401)
        code, body, _ = self.req(self.iu + "/api/nav/ping?klucz=" + KEY + "&lat=50.1&lon=19.8&v=0.9.1&bat=77")
        self.assertEqual(code, 200)
        j = json.loads(body)
        self.assertTrue(j["ok"])
        self.assertIsNone(j["route"])
        self.assertIn("lean_popup_deg", j["settings"])
        code, body, _ = self.req(self.pu + "/api/nav/screen")
        s = json.loads(body)["screen"]
        self.assertEqual((s["fw"], s["battery"]), ("0.9.1", 77))

    def test_03_gpx_import_to_screen(self):
        pts = l_shape()
        seg = "".join('<trkpt lat="%.6f" lon="%.6f"></trkpt>' % p for p in pts)
        code, body, _ = self.req(self.pu + "/api/nav/gpx?name=Z+Kurvigera+%C5%81%C3%B3d%C5%BA", (GPX % seg).encode(),
                                 {"Content-Type": "application/gpx+xml"}, "POST")
        self.assertEqual(code, 200, body)
        j = json.loads(body)
        rid = j["id"]
        r = j["route"]
        self.assertEqual(r["name"], "Z Kurvigera Łódź")
        self.assertIs(r["zapisana"], True)                 # 1.7.13: import GPX liczy się jak zapis z planera
        self.assertAlmostEqual(r["km"], 2.0, places=1)
        self.assertEqual(r["source"], "gpx")
        self.assertEqual([w["name"] for w in r["waypoints"]], ["Przełęcz", "cel"])
        self.assertTrue(any(t["type"] == nav.T_RIGHT for t in r["turns"]))
        # the screen sees it as current and can download the package
        code, body, _ = self.req(self.iu + "/api/nav/ping", headers={"X-Klucz": KEY})
        j = json.loads(body)
        self.assertEqual(j["route"]["id"], rid)
        code, body, _ = self.req(self.iu + "/api/nav/route.ntr?id=%d" % rid, headers={"X-Klucz": KEY})
        self.assertEqual(code, 200)
        self.assertEqual(body[:4], b"NTR1")
        code, body, _ = self.req(self.iu + "/api/nav/route.json?id=%d" % rid, headers={"X-Klucz": KEY})
        self.assertEqual(json.loads(body)["id"], rid)
        code, body, h = self.req(self.pu + "/api/nav/gpx?id=%d" % rid)
        self.assertEqual(code, 200)
        self.assertIn(b"<trkpt", body)
        # Polish letters in the name: plain filename without them, the real one in filename*
        cd = h.get("Content-Disposition")
        self.assertIn('filename="Z_Kurvigera_Lodz.gpx"', cd)
        self.assertIn("filename*=UTF-8''Z_Kurvigera_%C5%81%C3%B3d%C5%BA.gpx", cd)
        # take it off the screen
        code, j = self.jpost(self.pu + "/api/nav/current", {"id": 0})
        self.assertEqual(code, 200)
        code, body, _ = self.req(self.iu + "/api/nav/ping", headers={"X-Klucz": KEY})
        self.assertIsNone(json.loads(body)["route"])

    def test_04_settings_validation(self):
        code, j = self.jpost(self.pu + "/api/nav/settings", {"engine_url": "ftp://x"})
        self.assertEqual(code, 400)
        code, j = self.jpost(self.pu + "/api/nav/settings", {"lean_popup_deg": 90})
        self.assertEqual(code, 400)
        code, j = self.jpost(self.pu + "/api/nav/settings", {"avoid": ["rzeki"]})
        self.assertEqual(code, 400)
        code, j = self.jpost(self.pu + "/api/nav/settings", {"engine_url": self.ghu, "tomtom_key": "abc", "lean_popup_deg": 25,
                                                             "avoid": ["promy"], "home": {"lat": 50.0, "lon": 19.9, "name": "Dom"}})
        self.assertEqual(code, 200, j)
        self.assertEqual(j["engine_url"], self.ghu)
        self.assertIs(j["tomtom_key"], True)
        self.assertEqual(j["lean_popup_deg"], 25)
        self.assertEqual(j["home"]["name"], "Dom")
        # saved in the add-on state and visible to the screen
        code, body, _ = self.req(self.iu + "/api/nav/ping", headers={"X-Klucz": KEY})
        j = json.loads(body)
        self.assertEqual(j["settings"]["lean_popup_deg"], 25)
        self.assertTrue(j["traffic"])

    def test_05_plan_send_reroute(self):
        self.jpost(self.pu + "/api/nav/settings", {"engine_url": self.ghu})
        FakeGraphHopper.calls = []
        code, j = self.jpost(self.pu + "/api/nav/plan", {"points": [{"lat": 50.0, "lon": 19.9, "name": "Dom"},
                                                                    {"lat": 50.005, "lon": 19.9, "name": "Sklep"},
                                                                    {"lat": 50.009, "lon": 19.914, "name": "Zakopane"}],
                                                         "variants": ["szybko", "kreto"], "avoid": ["gruntowe"], "weather": False})
        self.assertEqual(code, 200, j)
        self.assertEqual(len(j["routes"]), 2)
        self.assertEqual(len(FakeGraphHopper.calls), 2)
        # warianty liczą się równolegle, więc kolejność zapytań do silnika jest dowolna
        curvy = [b for b in FakeGraphHopper.calls if any("curvature" in json.dumps(p) for p in b["custom_model"]["priority"])]
        self.assertEqual(len(curvy), 1)
        body = curvy[0]
        self.assertEqual(body["profile"], "motocykl")
        self.assertEqual(body["points"][0], [19.9, 50.0])
        r = [x for x in j["routes"] if x["variant"] == "kreto"][0]
        self.assertEqual([w["name"] for w in r["waypoints"]], ["Sklep", "Zakopane"])
        self.assertEqual([l["kmh"] for l in r["limits"]][:2], [90, 50])
        self.assertTrue(any(t["text"] == "Wschodnia" and t["type"] == nav.T_RIGHT for t in r["turns"]))
        self.assertEqual(r["min"], 2)
        code, s = self.jpost(self.pu + "/api/nav/send", {"token": j["token"], "variant": "kreto", "name": "Do Zakopanego"})
        self.assertEqual(code, 200, s)
        rid = s["id"]
        code, body, _ = self.req(self.pu + "/api/nav/routes")
        lst = json.loads(body)
        self.assertEqual(lst["current"], rid)
        self.assertEqual(lst["routes"][0]["name"], "Do Zakopanego")
        self.assertEqual(lst["recent"][0]["name"], "Zakopane")
        # the screen asks for a detour from halfway
        nv0 = srv.navapi.NAV

        def pair(r):
            out = []
            for ext in ("json", "ntr"):
                with open(nv0.route_path(r, ext), "rb") as f:
                    out.append(f.read())
            return out
        orig_pair = pair(rid)
        orig_row = next(x for x in nv0.index()["routes"] if x["id"] == rid)
        hist0 = [x["rid"] for x in nv0.state.get("current_history", [])]
        code, s = self.jpost(self.iu + "/api/nav/reroute", {"id": rid, "lat": 50.004, "lon": 19.9, "heading": 0, "skip": True},
                             {"X-Klucz": KEY})
        self.assertEqual(code, 200, s)
        # R8.2.1 (decyzja D5): objazd to NOWA linia; stara asercja s["id"] == rid chroniła nadpisanie oryginału
        self.assertNotEqual(s["id"], rid)
        rr = s["id"]
        self.assertEqual(pair(rid), orig_pair)                                     # oba pliki oryginału bez zmian
        self.assertEqual(next(x for x in nv0.index()["routes"] if x["id"] == rid), orig_row)
        new_row = next(x for x in nv0.index()["routes"] if x["id"] == rr)
        self.assertEqual((new_row["zapisana"], new_row.get("library_technical")), (False, True))   # nowa linia: techniczna
        self.assertEqual((new_row["parent_id"], new_row["parent_version"]), (rid, orig_row["version"]))
        new_route = nv0.route(rr)
        self.assertEqual((new_route["id"], new_route["version"]), (s["id"], s["version"]))
        self.assertEqual(nv0.index()["current"], rr)                              # źródło było bieżące
        self.assertEqual([x["rid"] for x in nv0.state["current_history"]][len(hist0):], [rr])   # history ref dokładnie raz
        with open(nv0.route_path(rr, "ntr"), "rb") as f:
            blob = f.read()
        self.assertEqual(blob, nav.pack_ntr(new_route))   # NTR1 header id/version = odpowiedź
        last = FakeGraphHopper.calls[-1]
        # start = position, the next waypoint skipped, only the finish remains
        self.assertEqual(len(last["points"]), 2)
        code, body, _ = self.req(self.iu + "/api/nav/ping", headers={"X-Klucz": KEY})
        self.assertEqual(json.loads(body)["route"]["version"], s["version"])
        # 1.5.46: „Inna trasa” z ekranu przez dodatek – porównanie, nowa trasa zapisana, ale nie bieżąca
        self.assertEqual(last.get("timeout_ms"), nav.GH_TIMEOUT_MS)   # e5: bezpiecznik zapytania
        code, a = self.jpost(self.iu + "/api/nav/alt", {"id": rid, "lat": 50.0, "lon": 19.9, "heading": 0, "mode": "inaczej"},
                             {"X-Klucz": KEY})
        self.assertEqual(code, 200, a)
        self.assertTrue(a["ok"], a)
        self.assertEqual(FakeGraphHopper.calls[-1]["algorithm"], "alternative_route")
        self.assertEqual((a["new_km"], a["new_min"]), (2.2, 2))
        self.assertNotEqual(a["id"], rid)
        code, body, _ = self.req(self.pu + "/api/nav/routes")
        self.assertEqual(json.loads(body)["current"], rr)           # alt does not take current; the reroute line stays current
        self.assertEqual(pair(rid), orig_pair)
        code, a2 = self.jpost(self.iu + "/api/nav/alt", {"id": rid, "lat": 50.0, "lon": 19.9, "mode": "szybciej"},
                              {"X-Klucz": KEY})
        self.assertTrue(a2["ok"], a2)
        self.assertEqual(a2["variant"], "szybko")
        self.assertNotIn("algorithm", FakeGraphHopper.calls[-1])
        code, a3 = self.jpost(self.iu + "/api/nav/alt", {"id": rid, "lat": 50.0, "lon": 19.9, "mode": "zle"},
                              {"X-Klucz": KEY})
        self.assertFalse(a3["ok"])
        # 1.5.50 (e2, pasek „szybsza trasa”): sposób „korek” omija odcinek z korkiem; bez klucza TomToma i bez korka odmawia
        nv = srv.navapi.NAV
        old_set, old_inc = nv.settings, nv.incidents_along
        nv.settings = lambda: dict(old_set(), tomtom_key="")
        try:
            code, ak = self.jpost(self.iu + "/api/nav/alt", {"id": rid, "lat": 50.0, "lon": 19.9, "mode": "korek"}, {"X-Klucz": KEY})
        finally:
            nv.settings = old_set
        self.assertEqual((ak["ok"], ak["error"]), (False, "brak informacji o korkach"))
        n_pts = len(nv.route(rid)["pts"])
        jams = {"cur": {"delay_s": 600, "closed": 0, "t": 0,
                        "incidents": [{"idx": n_pts // 2, "delay_s": 600, "len_m": 300, "km": 1.0}]},
                "none": {"delay_s": 0, "closed": 0, "incidents": [], "t": 0}}
        which = ["cur"]
        nv.settings = lambda: dict(old_set(), tomtom_key="k")
        asked = []
        # pierwsze pytanie w zapytaniu dotyczy obecnej trasy, drugie nowej
        nv.incidents_along = lambda pts, cum, i=0, ahead_m=50000: jams[which[0] if not asked.append(1) and len(asked) == 1 else "none"]
        try:
            code, ak = self.jpost(self.iu + "/api/nav/alt", {"id": rid, "lat": 50.0, "lon": 19.9, "mode": "korek"}, {"X-Klucz": KEY})
            self.assertTrue(ak["ok"], ak)
            self.assertEqual((ak["now_delay_min"], ak["new_delay_min"]), (10, 0))
            feats = (FakeGraphHopper.calls[-1]["custom_model"].get("areas") or {}).get("features") or []
            self.assertIn("objazd", [f["id"] for f in feats])           # korek jako obszar zakazany
            which[0] = "none"
            del asked[:]
            code, ak = self.jpost(self.iu + "/api/nav/alt", {"id": rid, "lat": 50.0, "lon": 19.9, "mode": "korek"}, {"X-Klucz": KEY})
            self.assertEqual((ak["ok"], ak["error"]), (False, "bez korków na trasie"))
        finally:
            nv.settings, nv.incidents_along = old_set, old_inc
        # 1.5.50 (e2): wszystkie inne drogi naraz – te same co obecna odpadają, zostaje alternatywa silnika z kształtem
        code, al = self.jpost(self.iu + "/api/nav/alts", {"id": rid, "lat": 50.0, "lon": 19.9, "heading": 0}, {"X-Klucz": KEY})
        self.assertEqual(code, 200, al)
        self.assertTrue(al["ok"], al)
        self.assertEqual((al["n"], al["a0_mode"], al["a0_km"], al["a0_min"]), (1, "inaczej", 2.2, 2))
        self.assertNotEqual(al["a0_id"], rid)
        shape = [tuple(float(x) for x in q.split(",")) for q in al["a0_shape"].split(";")]
        self.assertTrue(2 <= len(shape) <= 40, len(shape))
        self.assertAlmostEqual(shape[0][0], 50.0, places=3)
        self.assertTrue(al["now_shape"].count(";") >= 1)
        self.assertNotIn("a1_id", al)
        code, body, _ = self.req(self.pu + "/api/nav/routes")
        self.assertEqual(json.loads(body)["current"], rr)
        # „objazd 1 km”: odcinek do ominięcia idzie do silnika jako obszar, a następne planowanie już go nie ma
        code, s = self.jpost(self.iu + "/api/nav/reroute", {"id": rid, "lat": 50.0, "lon": 19.9, "heading": 0, "avoid_km": 1},
                             {"X-Klucz": KEY})
        self.assertEqual(code, 200, s)
        self.assertNotIn(s["id"], (rid, rr))                          # a non-current source: new line, current untouched
        self.assertEqual(nv0.index()["current"], rr)
        self.assertEqual(pair(rid), orig_pair)
        feats = (FakeGraphHopper.calls[-1]["custom_model"].get("areas") or {}).get("features") or []
        self.assertIn("objazd", [f["id"] for f in feats])
        self.jpost(self.pu + "/api/nav/plan", {"points": [{"lat": 50.0, "lon": 19.9}, {"lat": 50.009, "lon": 19.914}],
                                               "variants": ["szybko"], "weather": False})
        self.assertNotIn("areas", FakeGraphHopper.calls[-1]["custom_model"])
        self.assertFalse(hasattr(srv.navapi.NAV, "_avoid_segment"))
        # bez klucza treść nie jest czytana; za duża treść = 413
        import http.client
        port = int(self.iu.rsplit(":", 1)[1])
        for key, want in (("zly", 401), (KEY, 413)):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.putrequest("POST", "/api/nav/log")
            c.putheader("X-Klucz", key)
            c.putheader("Content-Length", "2000000")  # zapowiedziana treść, wysłane tylko 10 B
            c.endheaders(b"x" * 10)
            r = c.getresponse()
            self.assertEqual(r.status, want)
            self.assertEqual(r.getheader("Connection"), "close")
            c.close()
        # expired token
        code, s = self.jpost(self.pu + "/api/nav/send", {"token": "nie-ma", "variant": "kreto"})
        self.assertEqual(code, 410)

    def test_05b_sliders_levels_and_my_plan(self):
        # sliders change the engine request; bad values are refused
        code, j = self.jpost(self.pu + "/api/nav/settings", {"curvy": {"kreto": {"glowne": 150}}})
        self.assertEqual(code, 400)
        code, j = self.jpost(self.pu + "/api/nav/settings", {"curvy_levels": [80, 30, 150]})
        self.assertEqual(code, 400)
        code, j = self.jpost(self.pu + "/api/nav/settings", {"engine_url": self.ghu,
                                                             "curvy": {"kreto": {"glowne": 0, "zakrety": 100, "dluzej": 100}},
                                                             "curvy_levels": [5, 10, 20]})
        self.assertEqual(code, 200, j)
        self.assertEqual(j["curvy"]["kreto"], {"glowne": 0, "zakrety": 100, "dluzej": 100})
        self.assertNotIn("lekko", j["curvy"])   # 1.7.19: wariant wycofany
        # starszy Apex może jeszcze przysłać suwaki „lekko”: ignorujemy, bez błędu
        code, j2 = self.jpost(self.pu + "/api/nav/settings", {"curvy": {"lekko": {"glowne": 1, "zakrety": 1, "dluzej": 1},
                                                                         "kreto": {"glowne": 0, "zakrety": 100, "dluzej": 100}}})
        self.assertEqual(code, 200, j2)
        self.assertNotIn("lekko", j2["curvy"])
        self.assertEqual(j2["curvy"]["kreto"], {"glowne": 0, "zakrety": 100, "dluzej": 100})
        code, j3 = self.jpost(self.pu + "/api/nav/settings", {"default_variant": "lekko"})
        self.assertEqual(code, 200, j3)
        self.assertEqual(j3["default_variant"], "szybko")
        code, j3 = self.jpost(self.pu + "/api/nav/settings", {"default_variant": "kreto"})   # przywróć dla dalszych testów
        self.assertEqual(code, 200, j3)
        self.assertEqual([v for v, _ in nav.VARIANTS], ["szybko", "kreto", "bardzo"])
        self.assertEqual(nav.vnorm_list(["lekko", "kreto", "szybko", "bardzo"]), ["szybko", "kreto", "bardzo"])
        FakeGraphHopper.calls = []
        pts = [{"lat": 50.0, "lon": 19.9, "name": "A"}, {"lat": 50.005, "lon": 19.9, "name": "B"},
               {"lat": 50.009, "lon": 19.914, "name": "C"}]
        code, j = self.jpost(self.pu + "/api/nav/plan", {"points": pts, "variants": ["kreto"], "weather": False})
        self.assertEqual(code, 200, j)
        cm = FakeGraphHopper.calls[0]["custom_model"]
        pri = {json.dumps(p.get("if") or p.get("else_if")): p["multiply_by"] for p in cm["priority"]}
        self.assertEqual(pri['"road_class == MOTORWAY"'], "1.0")      # glowne 0: motorways not avoided
        self.assertEqual(pri['"curvature > 0.97"'], "0.35")           # zakrety 100: straight roads penalised
        self.assertEqual(cm["distance_influence"], 5)                 # dluzej 100
        # the only 90° turn of the L-shaped test route is a junction from the engine -> not a bend (1.5.28)
        self.assertEqual(j["routes"][0]["curvy"]["level"], "prosta")
        # legs: each section with its own variant -> extra "mix" route glued from two engine requests
        FakeGraphHopper.calls = []
        code, j = self.jpost(self.pu + "/api/nav/plan", {"points": pts, "variants": ["szybko"], "legs": ["szybko", "bardzo"],
                                                         "weather": False})
        self.assertEqual(code, 200, j)
        self.assertEqual(sorted(r["variant"] for r in j["routes"]), ["mix", "szybko"])
        self.assertEqual(len(FakeGraphHopper.calls), 3)
        mix = [r for r in j["routes"] if r["variant"] == "mix"][0]
        self.assertEqual(mix["legs"], ["szybko", "bardzo"])
        self.assertEqual(len(mix["leg_m"]), 2)
        self.assertTrue(all(m > 0 for m in mix["leg_m"]))  # proportions for the leg bar
        self.assertGreaterEqual(mix["km"], 4.0)  # two 2 km sections (the fake engine returns the same L)
        self.assertEqual([w["name"] for w in mix["waypoints"]][:2], ["B", "C"])
        legs_req = [len(b["points"]) for b in FakeGraphHopper.calls]
        self.assertEqual(sorted(legs_req), [2, 2, 3])
        code, j2 = self.jpost(self.pu + "/api/nav/plan", {"points": pts, "legs": ["szybko"], "weather": False})
        self.assertEqual(code, 400)
        # rerouting a "mix" route keeps the variant of the remaining section
        code, s = self.jpost(self.pu + "/api/nav/send", {"token": j["token"], "variant": "mix", "current": False})
        self.assertEqual(code, 200, s)
        FakeGraphHopper.calls = []
        nav_route = srv.navapi.NAV.route(s["id"])
        mid = nav_route["pts"][len(nav_route["pts"]) * 3 // 4]
        srv.navapi.NAV.reroute(s["id"], mid[0], mid[1])
        self.assertEqual(srv.navapi.NAV.route(s["id"])["variant"], "mix")
        self.jpost(self.pu + "/api/nav/settings", {"curvy": nav.CURVY_DEFAULT, "curvy_levels": None})

    def test_06_goto_from_coordinates(self):
        self.jpost(self.pu + "/api/nav/settings", {"engine_url": self.ghu, "home": {"lat": 50.0, "lon": 19.9, "name": "Dom"}})
        code, body, _ = self.req(self.iu + "/api/nav/goto?klucz=" + KEY + "&text=" + urllib.parse.quote("50.009, 19.914"))
        self.assertEqual(code, 200, body)
        j = json.loads(body)
        self.assertTrue(j["ok"])
        self.assertEqual(j["route"]["variant"], "kreto")
        code, body, _ = self.req(self.pu + "/api/nav/routes")
        self.assertEqual(json.loads(body)["current"], j["route"]["id"])

    def test_06b_screen_goto_destination_avoid_and_search(self):
        """Ekran 5" przez hotspot: cel wybrany na ekranie (adres z karty) z jego wariantem i omijaniem."""
        self.jpost(self.pu + "/api/nav/settings", {"engine_url": self.ghu, "home": {"lat": 50.0, "lon": 19.9, "name": "Dom"}})
        FakeGraphHopper.calls = []
        code, j = self.jpost(self.iu + "/api/nav/goto", {"dest_lat": 50.009, "dest_lon": 19.914, "dest_name": "Polna 3",
                                                         "variant": "szybko", "avoid": ["autostrady", "zle"]},
                             {"X-Klucz": KEY})
        self.assertEqual(code, 200, j)
        self.assertEqual((j["place"]["name"], j["route"]["variant"]), ("Polna 3", "szybko"))
        prio = json.dumps(FakeGraphHopper.calls[0]["custom_model"]["priority"])
        self.assertIn("MOTORWAY", prio)
        self.assertNotIn("toll", prio)                    # omijanie tylko to, co wybrał ekran
        # 1.7.11: podgląd (Apex) nie robi z trasy bieżącej; legs = trasa „Mój plan”; blocks = obszary zakazane
        before = json.loads(self.req(self.pu + "/api/nav/routes")[1])["current"]
        FakeGraphHopper.calls = []
        code, j = self.jpost(self.iu + "/api/nav/goto", {"dest_lat": 50.009, "dest_lon": 19.914, "dest_name": "P",
                                                         "variant": "szybko", "preview": True,
                                                         "via": [[50.005, 19.9, "B"]], "legs": ["szybko", "bardzo"],
                                                         "blocks": [[50.002, 19.9], [50.003, 19.9]]}, {"X-Klucz": KEY})
        self.assertEqual(code, 200, j)
        self.assertEqual(j["route"]["variant"], "mix")
        self.assertEqual(json.loads(self.req(self.pu + "/api/nav/routes")[1])["current"], before)
        self.assertEqual(len(FakeGraphHopper.calls), 2)
        self.assertIn("in_blok1", json.dumps(FakeGraphHopper.calls[0]["custom_model"]["priority"]))
        nv = srv.navapi.NAV
        old = nv.search
        nv.search = lambda q, lat=None, lon=None, limit=8: [
            {"name": "Stacja", "label": "Stacja, Miasto", "lat": 50.1, "lon": 19.2}]
        try:
            self.jpost(self.pu + "/api/nav/fav", {"fav": [{"name": "Praca", "lat": 50.2, "lon": 19.3}]})
            code, body, _ = self.req(self.iu + "/api/nav/search?q=praca", headers={"X-Klucz": KEY})
            res = json.loads(body)["results"]
            self.assertEqual([r["name"] for r in res], ["Praca", "Stacja"])
            code, body, _ = self.req(self.iu + "/api/nav/search?q=s", headers={"X-Klucz": KEY})
            self.assertEqual(json.loads(body)["results"], [])
            code, body, _ = self.req(self.iu + "/api/nav/search?q=praca")
            self.assertEqual(code, 401)
        finally:
            nv.search = old
            self.jpost(self.pu + "/api/nav/fav", {"fav": []})

    def test_06b_auto_ma_wlasne_domyslne_omijanie_i_semafor_silnika(self):
        """1.7.16: w trybie auto domyślne omijanie to avoid_auto (tylko gruntowe: płatne drogi dozwolone), motocykl zostaje przy avoid
        (gruntowe + płatne); zapytania do silnika idą przez semafor (GH_ROWNOLEGLE)."""
        import threading
        import inspect
        A = {"X-Klucz": KEY}
        body = {"dest_lat": 50.009, "dest_lon": 19.914, "dest_name": "Cel", "variant": "szybko"}
        self.jpost(self.pu + "/api/nav/settings", {"engine_url": self.ghu, "home": {"lat": 50.0, "lon": 19.9, "name": "Dom"}, "vehicle": "moto",
                                                      "avoid": ["gruntowe", "platne"], "avoid_auto": ["gruntowe"]})
        self.assertEqual(["gruntowe", "platne"], nav.Nav.avoid_default(json.loads(self.req(self.pu + "/api/nav/settings")[1])))
        FakeGraphHopper.calls = []
        self.assertEqual(200, self.jpost(self.iu + "/api/nav/goto", body, A)[0])
        moto = json.dumps(FakeGraphHopper.calls[0]["custom_model"]["priority"])
        self.assertIn("toll == ALL", moto)                           # motocykl: płatne omijane
        self.assertNotIn("HGV", moto)                                # ale nie odcinki płatne tylko dla ciężarówek (e-TOLL)
        self.assertEqual(200, self.jpost(self.pu + "/api/nav/settings", {"vehicle": "auto"})[0])
        s = json.loads(self.req(self.pu + "/api/nav/settings")[1])
        self.assertEqual((["gruntowe"], ["gruntowe"]), (s["avoid_auto"], nav.Nav.avoid_default(s)))
        FakeGraphHopper.calls = []
        self.assertEqual(200, self.jpost(self.iu + "/api/nav/goto", body, A)[0])
        auto = json.dumps(FakeGraphHopper.calls[0]["custom_model"]["priority"])
        self.assertNotIn("toll", auto)                               # auto: płatne dozwolone
        self.assertIn("GRASS", auto)                                 # a gruntowe nadal omijane
        # własne omijanie dla auta i walidacja
        self.assertEqual(200, self.jpost(self.pu + "/api/nav/settings", {"avoid_auto": ["gruntowe", "promy"]})[0])
        self.assertEqual(400, self.jpost(self.pu + "/api/nav/settings", {"avoid_auto": ["nie-ma-takiego"]})[0])
        self.assertEqual(["gruntowe", "promy"], json.loads(self.req(self.pu + "/api/nav/settings")[1])["avoid_auto"])
        self.jpost(self.pu + "/api/nav/settings", {"vehicle": "moto", "avoid_auto": ["gruntowe"]})
        # semafor: nie więcej niż GH_ROWNOLEGLE naraz i gh_route faktycznie z niego korzysta
        self.assertEqual(3, nav.GH_ROWNOLEGLE)
        self.assertIn("GH_SEM", inspect.getsource(nav.Nav.gh_route))
        teraz, maks, blok = [0], [0], threading.Lock()

        def praca():
            with nav.GH_SEM:
                with blok:
                    teraz[0] += 1
                    maks[0] = max(maks[0], teraz[0])
                time.sleep(0.03)
                with blok:
                    teraz[0] -= 1
        ws = [threading.Thread(target=praca) for _ in range(12)]
        [w.start() for w in ws]
        [w.join() for w in ws]
        self.assertLessEqual(maks[0], nav.GH_ROWNOLEGLE)
        self.assertGreaterEqual(maks[0], 2)

    def test_06e_track_bruk_i_domyslne_omijanie_moto(self):
        """1.7.17: motocykl domyślnie bez omijania płatnych; track całkiem zablokowany (mnożnik 0: 0,05 i 0,005 nie działały), bruk karany."""
        nv = srv.navapi.NAV

        def reguly(variant, avoid, levels=None):
            return {(r.get("if") or r.get("else_if")): r["multiply_by"] for r in nv.gh_custom_model(variant, avoid, levels)["priority"]}
        r = reguly("szybko", ["gruntowe"])
        self.assertEqual("0", r["road_class == TRACK"])
        self.assertEqual("0.05", r["surface == UNPAVED || surface == DIRT || surface == GROUND || surface == GRASS || surface == SAND"])
        self.assertEqual("0.4", r["surface == COBBLESTONE"])
        self.assertEqual("0.75", r["surface == PAVING_STONES"])
        self.assertNotIn("toll == ALL", r)
        r3 = reguly("szybko", ["gruntowe"], {"gruntowe": 3})
        self.assertEqual(str(nv.AVOID_LVL[3]), r3["road_class == TRACK"])
        for v in ("szybko", "lekko", "kreto", "bardzo"):   # „lekko” = alias „szybko”
            self.assertEqual("0.4", reguly(v, [])["surface == COBBLESTONE"], v)
        self.assertEqual(["gruntowe"], nv.avoid_default({"vehicle": "moto", "avoid": ["gruntowe"], "avoid_auto": ["gruntowe"]}))

    def test_06c_pole_zapisana_przy_trasie(self):
        """1.7.12: route.zapisana = true tylko dla trasy zapisanej z planera (/api/nav/send); wynik liczenia (ekran/tablet goto,
        podgląd, klucz kolegi) ma false; ping dodaje pole do route obok id, version, name, km; brak pola = fałsz."""
        self.jpost(self.pu + "/api/nav/settings", {"engine_url": self.ghu, "home": {"lat": 50.0, "lon": 19.9, "name": "Dom"}})
        A = {"X-Klucz": KEY}
        code, j = self.jpost(self.pu + "/api/nav/plan", {"points": [{"lat": 50.0, "lon": 19.9, "name": "Dom"},
                                                                    {"lat": 50.009, "lon": 19.914, "name": "Cel"}],
                                                         "variants": ["szybko"], "weather": False})
        self.assertEqual(code, 200, j)
        self.assertIs(j["routes"][0]["zapisana"], False)                       # wynik planowania jeszcze niczego nie zapisał
        code, s = self.jpost(self.pu + "/api/nav/send", {"token": j["token"], "variant": "szybko", "name": "Z planera"})
        self.assertEqual(code, 200, s)
        self.assertIs(s["route"]["zapisana"], True)
        code, body, _ = self.req(self.iu + "/api/nav/ping", headers=A)
        self.assertEqual(code, 200)
        r = json.loads(body)["route"]
        self.assertEqual(set(r), {"id", "version", "name", "km", "zapisana"})
        self.assertIs(r["zapisana"], True)
        self.assertEqual(json.loads(body)["routes"][0]["zapisana"], True)
        # goto z ekranu/tabletu (wynik liczenia): false i w ping, i na liście tras
        code, g = self.jpost(self.iu + "/api/nav/goto", {"dest_lat": 50.009, "dest_lon": 19.914, "dest_name": "Polna 3", "variant": "szybko"}, A)
        self.assertEqual(code, 200, g)
        self.assertIs(g["route"]["zapisana"], False)
        r = json.loads(self.req(self.iu + "/api/nav/ping", headers=A)[1])["route"]
        self.assertEqual(r["name"], "→ Polna 3")
        self.assertIs(r["zapisana"], False)
        listing = json.loads(self.req(self.pu + "/api/nav/routes")[1])
        lst = {x["name"]: x for x in listing["routes"]}
        self.assertIs(lst["Z planera"]["zapisana"], True)
        self.assertIs(lst["→ Polna 3"]["zapisana"], False)
        self.assertIn(s["id"], [x["id"] for x in listing["library"]["sections"]["saved"]])
        self.assertIn(g["route"]["id"], [x["id"] for x in listing["library"]["sections"]["in_use"]])
        # R8.2.1: trasa zapisana z planera zostaje zapisana; ponowne użycie jej id przez store_route jest odmówione
        nv = srv.navapi.NAV
        rid = s["id"]
        before = [open(nv.route_path(rid, e), "rb").read() for e in ("json", "ntr")]
        with self.assertRaises(nav.RouteIdCollision):
            nv.store_route(nv.route(rid), make_current=False)
        self.assertIs(next(x for x in nv.index()["routes"] if x["id"] == rid)["zapisana"], True)
        self.assertEqual([open(nv.route_path(rid, e), "rb").read() for e in ("json", "ntr")], before)
        # starsza trasa bez pola = fałsz
        self.assertIs(srv.navapi.route_summary({"id": 1, "pts": [[0, 0], [0, 1]], "dist_m": 1000, "time_s": 60}, False)["zapisana"], False)

    def test_06e1_szybko_kara_za_dystans_30(self):
        """1.8.2: „szybko” ma karę za dystans 30 s/km (było 70: wybierało krótszą, ale wolniejszą trasę, pomiar Bieruń→Wrocław);
        graf offline liczy tak samo, „kręto”/„bardzo” bez zmian (ok. 31)."""
        nv = srv.navapi.NAV
        self.assertEqual(30, nv.gh_custom_model("szybko", [])["distance_influence"])
        self.assertEqual(30, nv.gh_custom_model("lekko", [])["distance_influence"])   # alias wycofanego wariantu
        self.assertEqual(31, nv.gh_custom_model("kreto", [])["distance_influence"])
        self.assertEqual(30, srv.navapi.graf.params("szybko")["di"])

    def test_06e2_bardzo_krecto_wyraznie_mocniej(self):
        """1.7.17: „bardzo kręto” wyraźnie mocniej niż „kręto” (pomiar 30.11: dotąd mediana różnicy 0,2% dystansu)."""
        nv = srv.navapi.NAV

        def reguly(variant):
            return {(r.get("if") or r.get("else_if")): r["multiply_by"] for r in nv.gh_custom_model(variant, [])["priority"]}
        proste = {v: float(reguly(v)["curvature > 0.97"]) for v in ("kreto", "bardzo")}
        self.assertGreater(proste["kreto"], proste["bardzo"])
        self.assertLess(proste["bardzo"], 0.6 * proste["kreto"] + 0.01)
        glowna = {v: float(reguly(v)["road_class == PRIMARY"]) for v in ("kreto", "bardzo")}
        self.assertLess(glowna["bardzo"], glowna["kreto"])
        self.assertEqual("0.6", reguly("bardzo")["road_class == SECONDARY"])
    def test_06ca_przesylka_do_urzadzenia_i_jazda(self):
        """1.8.0: trasa z planera idzie do JEDNEGO wskazanego urządzenia (raz, z potwierdzeniem), urządzenie zgłasza jazdę,
        trasę policzoną u siebie i koniec; drugie urządzenie niczego nie widzi; stary ekran bez „dev” działa jak dotąd."""
        self.jpost(self.pu + "/api/nav/settings", {"engine_url": self.ghu, "home": {"lat": 50.0, "lon": 19.9, "name": "Dom"}})
        A = {"X-Klucz": KEY}
        api = srv.navapi

        def ping(dev=None, name=""):
            url = self.iu + "/api/nav/ping?k=ekran5" + ("&dev=%s&dn=%s" % (dev, name) if dev else "")
            return json.loads(self.req(url, headers=A)[1])
        self.assertIsNone(ping("tablet-0001", "Tablet")["przesylka"])
        self.assertIs(ping("telefon-0002", "Telefon")["przesylki"], True)
        devs = {d["id"]: d for d in json.loads(self.req(self.pu + "/api/nav/routes")[1])["devices"]}
        self.assertEqual(devs["tablet-0001"]["name"], "Tablet")
        self.assertIs(devs["tablet-0001"]["online"], True)
        code, j = self.jpost(self.pu + "/api/nav/plan", {"points": [{"lat": 50.0, "lon": 19.9, "name": "Dom"},
                                                                    {"lat": 50.009, "lon": 19.914, "name": "Cel"}],
                                                         "variants": ["szybko"], "weather": False})
        self.assertEqual(code, 200, j)
        before = api.NAV.index().get("current")
        code, s = self.jpost(self.pu + "/api/nav/send", {"token": j["token"], "variant": "szybko", "name": "Dla tabletu", "to": "tablet-0001"})
        self.assertEqual(code, 200, s)
        rid = s["id"]
        self.assertEqual(api.NAV.index().get("current"), before)               # przesyłka nie zmienia „bieżącej trasy”
        self.assertEqual(ping("tablet-0001")["przesylka"]["id"], rid)
        self.assertEqual(ping("tablet-0001")["przesylka"]["name"], "Dla tabletu")
        self.assertIsNone(ping("telefon-0002")["przesylka"])                   # drugie urządzenie nic nie dostaje
        self.assertNotIn(rid, [(ping().get("route") or {}).get("id")])         # stary ekran też nie
        # nieznane urządzenie = błąd, a nie cicha wysyłka do wszystkich
        code, e = self.jpost(self.pu + "/api/nav/send", {"token": j["token"], "variant": "szybko", "to": "nieznane-9999"})
        self.assertEqual(code, 404, e)
        # potwierdzenie odbioru: propozycja znika, planer widzi stan
        code, k = self.jpost(self.iu + "/api/nav/przesylka", {"dev": "tablet-0001", "id": rid, "stan": "odebrana"}, A)
        self.assertEqual((code, k["ok"]), (200, True))
        self.assertIsNone(ping("tablet-0001")["przesylka"])
        devs = {d["id"]: d for d in api.devices()}
        self.assertEqual(devs["tablet-0001"]["przesylka"]["stan"], "odebrana")
        # zapisana trasa do urządzenia z listy („Na ekran”) i „pomiń”
        code, c = self.jpost(self.pu + "/api/nav/current", {"id": rid, "to": "telefon-0002"})
        self.assertEqual(code, 200, c)
        self.assertEqual(ping("telefon-0002")["przesylka"]["id"], rid)
        self.jpost(self.iu + "/api/nav/przesylka", {"dev": "telefon-0002", "id": rid, "stan": "pominieta"}, A)
        self.assertIsNone(ping("telefon-0002")["przesylka"])
        # jazda: znana trasa
        code, z = self.jpost(self.iu + "/api/nav/jazda", {"dev": "tablet-0001", "id": rid, "zrodlo": "planer", "lat": 50.0, "lon": 19.9}, A)
        self.assertEqual((code, z["znana"]), (200, True))
        self.assertEqual({d["id"]: d for d in api.devices()}["tablet-0001"]["jazda"]["rid"], rid)
        self.assertIsNone({d["id"]: d for d in api.devices()}["telefon-0002"]["jazda"])
        # trasa przeliczona w tablecie: dodatek jej nie zna -> Apex wysyła linię, dodatek przyjmuje bez liczenia
        code, z = self.jpost(self.iu + "/api/nav/jazda", {"dev": "tablet-0001", "id": 999999, "lat": 50.0, "lon": 19.9}, A)
        self.assertEqual((code, z["znana"]), (200, False))
        code, t = self.jpost(self.iu + "/api/nav/jazda/trasa", {"dev": "tablet-0001", "name": "Po zjechaniu",
                                                                 "pts": [[50.0, 19.9], [50.004, 19.905], [50.009, 19.914]]}, A)
        self.assertEqual(code, 200, t)
        own = t["id"]
        self.assertEqual(api.jazda("tablet-0001")["rid"], own)
        self.assertEqual(api.route_entry(own)["source"], "apex")
        self.assertIs(api.route_entry(own)["zapisana"], False)
        self.assertIsNotNone(api.route_entry(rid))                              # trasa z planera zostaje w bibliotece
        # D5: poprzednia używana linia jest materiałem historycznym, nie śmieciem.
        from pathlib import Path
        old_pair = {ext: Path(api.NAV.route_path(own, ext)).read_bytes() for ext in ("json", "ntr")}
        current_before = api.NAV.index().get("current")
        code, t2 = self.jpost(self.iu + "/api/nav/jazda/trasa", {"dev": "tablet-0001", "pts": [[50.001, 19.9], [50.009, 19.914]]}, A)
        self.assertEqual(code, 200, t2)
        self.assertNotEqual(t2["id"], own)
        self.assertEqual(api.jazda("tablet-0001")["rid"], t2["id"])
        self.assertIsNotNone(api.route_entry(own))
        self.assertIs(api.route_entry(own)["zapisana"], False)
        self.assertEqual({ext: Path(api.NAV.route_path(own, ext)).read_bytes() for ext in ("json", "ntr")}, old_pair)
        self.assertTrue(any(x["rid"] == own for x in api.NAV.state.get("current_history", [])))
        self.assertEqual(api.NAV.index().get("current"), current_before)
        last_pair = {ext: Path(api.NAV.route_path(t2["id"], ext)).read_bytes() for ext in ("json", "ntr")}
        # zły punkt i za krótka linia
        self.assertEqual(self.jpost(self.iu + "/api/nav/jazda/trasa", {"dev": "tablet-0001", "pts": [[50.0, 19.9]]}, A)[0], 400)
        self.assertEqual(self.jpost(self.iu + "/api/nav/jazda/trasa", {"dev": "tablet-0001", "pts": [[50.0, 19.9], [500, 1]]}, A)[0], 400)
        # 10 minut ciszy wygasza monitoring; koniec usuwa sesję aktywną, nie jej trasę.
        self.assertIsNone(api.jazda("tablet-0001", time.time() + api.JAZDA_CISZA_S + 5))
        self.jpost(self.iu + "/api/nav/jazda", {"dev": "tablet-0001", "stan": "koniec"}, A)
        self.assertIsNone(api.jazda("tablet-0001"))
        self.assertIsNotNone(api.route_entry(t2["id"]))
        self.assertIs(api.route_entry(t2["id"])["zapisana"], False)
        self.assertEqual({ext: Path(api.NAV.route_path(t2["id"], ext)).read_bytes() for ext in ("json", "ntr")}, last_pair)
        self.assertEqual({ext: Path(api.NAV.route_path(own, ext)).read_bytes() for ext in ("json", "ntr")}, old_pair)
        self.assertTrue(any(x["rid"] == t2["id"] for x in api.NAV.state.get("current_history", [])))
        self.assertIsNotNone(api.route_entry(rid))
        self.assertEqual(api.NAV.index().get("current"), current_before)
        # bez klucza nic z tego
        self.assertEqual(self.jpost(self.iu + "/api/nav/jazda", {"dev": "tablet-0001", "stan": "koniec"})[0], 401)

    def test_06cb_library_projection_archive_and_exact_retry(self):
        """D5: the actual legacy panel API, not the separate owner v2 page."""
        api = srv.navapi
        A = {"X-Klucz": KEY}
        payload = {"dev": "tablet-r8-0001", "name": "R8 transport",
                   "pts": [[10.0, 20.0], [10.001, 20.001]]}
        def upload(p):
            c, r = self.jpost(self.iu + "/api/nav/jazda/trasa", p, A)
            self.assertEqual(c, 200, r)
            return r
        def sections():
            j = json.loads(self.req(self.pu + "/api/nav/routes")[1])
            flat = [r["id"] for rows in j["library"]["sections"].values() for r in rows]
            self.assertCountEqual(flat, [r["id"] for r in j["routes"]])
            return {k: {r["id"] for r in rows} for k, rows in j["library"]["sections"].items()}
        def archive(r, value=True):
            return self.jpost(self.pu + "/api/nav/library/archive", {"id": r["id"], "version": r["version"], "archived": value})
        first = upload(payload)
        retry = upload(dict(payload, lat=10.0002, lon=20.0002))
        self.assertEqual(first, retry)
        self.assertIn(first["id"], sections()["in_use"])
        self.assertNotIn(first["id"], sections()["saved"])
        self.assertEqual(archive(first)[0], 409)
        changed = upload(dict(payload, pts=[[10.0,20.0],[10.0011,20.001]]))
        self.assertNotEqual(first["id"], changed["id"])
        self.assertIn(first["id"], sections()["technical"])
        other = upload(dict(payload, dev="tablet-r8-0002"))
        self.assertNotEqual(other["id"], first["id"])
        from pathlib import Path
        pair = {ext: Path(api.NAV.route_path(first["id"], ext)).read_bytes() for ext in ("json", "ntr")}
        self.assertEqual(archive(dict(first, version=first["version"]+1))[0], 409)
        self.assertEqual(archive(first)[0], 200)
        self.assertIn(first["id"], sections()["archive"])
        self.assertEqual(archive(first, False)[0], 200)
        self.assertIn(first["id"], sections()["technical"])
        self.assertEqual(pair, {ext: Path(api.NAV.route_path(first["id"], ext)).read_bytes() for ext in pair})
        self.jpost(self.iu + "/api/nav/jazda", {"dev": payload["dev"], "stan": "koniec"}, A)
        again = upload(payload)
        self.assertNotEqual(again["id"], first["id"])
        self.assertNotEqual(again["id"], changed["id"])
        for dev in (payload["dev"], "tablet-r8-0002"):
            self.jpost(self.iu + "/api/nav/jazda", {"dev": dev, "stan": "koniec"}, A)
        # old false/unknown records remain review; no physical migration or deletion.
        with api.NAV.lock:
            idx = api.NAV.index()
            row = next(r for r in idx["routes"] if r["id"] == first["id"])
            row.pop("library_technical", None)
            api.NAV.save_index(idx)
        self.assertIn(first["id"], sections()["review"])
        self.assertEqual(archive(first)[0], 200)
        self.assertIn(first["id"], sections()["archive"])

    def test_06cc_review_delete_guard_and_screen_projection(self):
        """P1: real endpoints preserve historical/active files and picker excludes technical/archive/review."""
        from pathlib import Path
        api = srv.navapi
        A = {"X-Klucz": KEY}
        dev = "tablet-r8-rev1"
        def upload(i):
            c, r = self.jpost(self.iu + "/api/nav/jazda/trasa", {"dev": dev, "name": "R8 rev",
                "pts": [[11.0, 21.0], [11.001 + i * 0.0001, 21.001]]}, A)
            self.assertEqual(c, 200, r)
            return r
        def pair(rid):
            return {e: Path(api.NAV.route_path(rid, e)).read_bytes() for e in ("json", "ntr")}
        def delete(rid):
            return self.jpost(self.pu + "/api/nav/delete", {"id": rid})
        def archive(rid):
            return self.jpost(self.pu + "/api/nav/library/archive", {"id": rid,
                "version": api.route_entry(rid)["version"], "archived": True})
        def ping_ids():
            ping = json.loads(self.req(self.iu + "/api/nav/ping?k=ekran5", headers=A)[1])
            return [r["id"] for r in ping["routes"]]
        # Directly create fixtures through the real repository writer.
        def make(saved):
            route = api.NAV.build_route([(11.0, 21.0), (11.001, 21.001)], "R8 picker", "gpx", with_weather=False)
            return api.NAV.store_route(route, make_current=False, zapisana=saved)
        saved = make(True)
        archived = make(True)
        unknown = make(False)
        with api.NAV.lock:
            idx = api.NAV.index()
            row = next(r for r in idx["routes"] if r["id"] == unknown)
            row.pop("library_technical", None)
            row.pop("zapisana", None)
            api.NAV.save_index(idx)
        self.assertEqual(archive(archived)[0], 200)
        first = upload(0)["id"]
        first_pair = pair(first)
        self.assertEqual(delete(first)[0], 409)
        technical = [first] + [upload(i)["id"] for i in range(1, 11)]
        last_pair = pair(technical[-1])
        self.assertEqual(delete(technical[-1])[0], 409)
        self.assertEqual(self.jpost(self.iu + "/api/nav/jazda", {"dev": dev, "stan": "koniec"}, A)[0], 200)
        self.assertEqual(delete(first)[0], 409)  # historical reference
        self.assertEqual(delete(technical[-1])[0], 409)
        self.assertEqual(pair(first), first_pair)
        self.assertEqual(pair(technical[-1]), last_pair)
        self.assertEqual(delete(unknown)[0], 409)  # no unclassified physical deletion either
        ids = ping_ids()
        self.assertIn(saved, ids)
        self.assertNotIn(archived, ids)
        self.assertNotIn(unknown, ids)
        self.assertTrue(set(technical).isdisjoint(ids))
        # The current route stays available even if it is technical.
        previous = api.NAV.index().get("current")
        try:
            api.NAV.set_current(technical[-1])
            self.assertEqual(ping_ids()[0], technical[-1])
            self.assertEqual(delete(technical[-1])[0], 409)
        finally:
            api.NAV.set_current(previous)
        self.assertEqual(delete(True)[0], 400)
        self.assertEqual(delete(2147483647)[0], 404)

    def test_06d_klucz_kolegi_tylko_liczy_i_odwolanie(self):
        """1.7.11: osobny klucz kolegi (wydany ze Stacji, odwoływany): liczy trasy (goto, loop), nic nie zapisuje we wspólnym stanie,
        reszta 403, zarządzanie tylko kluczem ekranu, odwołanie od razu, limit zapytań."""
        import hashlib
        self.jpost(self.pu + "/api/nav/settings", {"engine_url": self.ghu, "home": {"lat": 50.0, "lon": 19.9, "name": "Dom"}})
        nv = srv.navapi.NAV
        sha = lambda x: hashlib.sha256(x.encode()).hexdigest()
        ak, kid = "klucz-kolegi-test-1", "ab12cd34ef"
        A, K = {"X-Klucz": KEY}, {"X-Klucz": ak}
        # bez klucza 401; klucz kolegi nie zarządza kluczami; klucz ekranu dodaje (skrót SHA-256, nie sam klucz)
        self.assertEqual(self.jpost(self.iu + "/api/nav/kolega-dodaj", {"id": kid, "hash": sha(ak)})[0], 401)
        self.assertEqual(self.jpost(self.iu + "/api/nav/kolega-dodaj", {"id": kid, "hash": sha(ak)}, K)[0], 401)       # jeszcze nie ma tego klucza
        self.assertEqual(self.jpost(self.iu + "/api/nav/kolega-dodaj", {"id": "zle", "hash": sha(ak)}, A)[0], 400)
        self.assertEqual(self.jpost(self.iu + "/api/nav/kolega-dodaj", {"id": kid, "hash": ak}, A)[0], 400)            # skrót, nie klucz
        self.assertEqual(self.jpost(self.iu + "/api/nav/kolega-dodaj", {"id": kid, "hash": sha(ak), "imie": "Paweł"}, A)[0], 200)
        self.assertEqual(self.jpost(self.iu + "/api/nav/kolega-dodaj", {"id": kid, "hash": sha(ak)}, A)[0], 409)
        self.assertNotIn(ak, open(os.path.join(nv.dir, "klucze-kolegow.json")).read())                              # na dysku tylko skrót
        self.assertEqual(self.jpost(self.iu + "/api/nav/kolega-odwolaj", {"id": kid}, K)[0], 403)                   # kolega nie odwołuje
        # stan wspólny przed
        przed = json.dumps({"i": nv.index(), "recent": nv.state.get("recent"), "hist": nv.state.get("current_history"),
                            "screen": nv.state.get("screen"), "settings": nv.settings()}, sort_keys=True, default=str)
        # goto: trasa w odpowiedzi, zapisano False, start tylko z żądania
        code, j = self.jpost(self.iu + "/api/nav/goto", {"dest_lat": 50.02, "dest_lon": 19.93, "dest_name": "Cel", "variant": "szybko",
                                                          "start_lat": 50.001, "start_lon": 19.901}, K)
        self.assertEqual(code, 200, j)
        self.assertIs(j["zapisano"], False)
        self.assertGreater(len(j["route"]["pts"]), 1)
        self.assertIsNone(j["route"].get("id"))
        code, e = self.jpost(self.iu + "/api/nav/goto", {"dest_lat": 50.02, "dest_lon": 19.93}, K)                  # bez startu: nie bierzemy pozycji ani domu Adriana
        self.assertEqual(code, 400)
        code, j = self.jpost(self.iu + "/api/nav/loop", {"lat": 50.0, "lon": 19.9, "km": 40}, K)
        self.assertEqual(code, 200, j)
        self.assertTrue(j["ok"] and all(len(r["pts"]) > 1 for r in j["routes"]) and j["zapisano"] is False)
        self.assertEqual(self.req(self.iu + "/api/nav/ping", headers=K)[0], 200)
        po = json.dumps({"i": nv.index(), "recent": nv.state.get("recent"), "hist": nv.state.get("current_history"),
                         "screen": nv.state.get("screen"), "settings": nv.settings()}, sort_keys=True, default=str)
        self.assertEqual(przed, po)                                              # nic we wspólnym stanie (trasy, bieżąca, ostatnie, pozycja ekranu, ustawienia)
        # 1.7.12: w logu tylko liczba zapytań: bez ścieżki, współrzędnych, celów, tekstu szukania
        import unittest.mock as _mock
        linie = []
        with _mock.patch.object(srv, "log", lambda *a_: linie.append(" ".join(str(x) for x in a_))):
            srv.navapi._kolegi_stat[kid]["zapytan"] = 50                     # następne zapytanie to 51.: wpada w „co 50.”
            self.assertIn(self.jpost(self.iu + "/api/nav/search", {"q": "Sekretna ulica 77", "lat": 50.12345, "lon": 19.54321}, K)[0], (200, 502))   # 502: testy bez internetu (Photon)
            self.jpost(self.iu + "/api/nav/goto", {"dest_lat": 50.02345, "dest_lon": 19.93456, "dest_name": "Tajny cel", "start_lat": 50.001, "start_lon": 19.901}, K)
        # 1.7.14: dane tylko w treści POST: GET search i GET goto (dane w adresie) dla klucza kolegi dają 403
        for adres in ("/api/nav/search?q=Katowice&lat=50.1&lon=19.0", "/api/nav/goto?text=Katowice&lat=50.1&lon=19.0"):
            self.assertEqual(self.req(self.iu + adres, headers=K)[0], 403, adres)
        log = "\n".join(linie)
        self.assertIn("zapytań", log)
        for zakazane in ("search", "goto", "Sekretna", "Tajny", "50.12", "19.54", "50.02", "19.93", "/api/nav"):
            self.assertNotIn(zakazane, log)
        # reszta zabroniona
        for metoda, sc, cialo in (("POST", "/api/nav/use", {"id": 1}), ("POST", "/api/nav/log", {}), ("POST", "/api/nav/kopia", {}),
                                  ("POST", "/api/nav/reroute", {"id": 1}), ("POST", "/api/nav/dom", {}), ("GET", "/api/nav/mapa/manifest.json", None),
                                  ("GET", "/api/nav/apex-para", None), ("GET", "/api/nav/kolegi", None), ("GET", "/api/nav/dziennik-ekranu", None)):
            kod = self.jpost(self.iu + sc, cialo, K)[0] if metoda == "POST" else self.req(self.iu + sc, headers=K)[0]
            self.assertEqual(kod, 403, sc)
        # lista dla Stacji: bez skrótów
        s_, tekst, _ = self.req(self.iu + "/api/nav/kolegi", headers=A)
        self.assertEqual(s_, 200)
        tekst = tekst.decode() if isinstance(tekst, bytes) else tekst
        self.assertNotIn("hash", tekst)
        self.assertEqual([(k["imie"], k["odwolany"]) for k in json.loads(tekst)["kolegi"] if k["id"] == kid], [("Paweł", False)])
        # limit zapytań na klucz
        stary = srv.navapi.KOLEGA_NA_MINUTE
        srv.navapi.KOLEGA_NA_MINUTE = 2
        srv.navapi._kolegi_okno.clear()
        try:
            self.assertEqual([self.req(self.iu + "/api/nav/ping", headers=K)[0] for _ in range(3)], [200, 200, 429])
        finally:
            srv.navapi.KOLEGA_NA_MINUTE = stary
        # odwołanie ze Stacji działa od razu i tylko na tego kolegę; klucz ekranu dalej działa
        self.assertEqual(self.jpost(self.iu + "/api/nav/kolega-odwolaj", {"id": "00000000"}, A)[0], 404)
        self.assertEqual(self.jpost(self.iu + "/api/nav/kolega-odwolaj", {"id": kid}, A)[0], 200)
        self.assertEqual(self.req(self.iu + "/api/nav/ping", headers=K)[0], 401)
        self.assertEqual(self.jpost(self.iu + "/api/nav/goto", {"dest_lat": 50.02, "dest_lon": 19.93, "start_lat": 50.0, "start_lon": 19.9}, K)[0], 401)
        self.assertEqual(self.req(self.iu + "/api/nav/ping", headers=A)[0], 200)

    def test_06c_screen_goto_via_start_and_levels(self):
        """1.5.50 (spójność z ekranem): punkty po drodze, wybrany start i siły unikania z ekranu – dodatek liczy to samo."""
        self.jpost(self.pu + "/api/nav/settings", {"engine_url": self.ghu, "home": {"lat": 50.0, "lon": 19.9, "name": "Dom"}})
        FakeGraphHopper.calls = []
        code, j = self.jpost(self.iu + "/api/nav/goto", {
            "lat": 50.0, "lon": 19.9, "dest_lat": 50.02, "dest_lon": 19.93, "dest_name": "Cel", "variant": "szybko",
            "avoid": ["autostrady", "platne", "gruntowe"], "avoid_lvl": {"autostrady": 2, "platne": 5, "gruntowe": 0, "zle": 3},
            "via": [[50.005, 19.905, "Stacja"], [50.01, 19.915, "Rynek"], ["x", 1]],
            "start_lat": 50.001, "start_lon": 19.901, "start_name": "Garaż"}, {"X-Klucz": KEY})
        self.assertEqual(code, 200, j)
        body = FakeGraphHopper.calls[0]
        self.assertEqual(body["points"], [[19.901, 50.001], [19.905, 50.005], [19.915, 50.01], [19.93, 50.02]])
        pr = body["custom_model"]["priority"]
        mul = {("MOTORWAY" if "MOTORWAY" in r["if"] else "toll" if "toll" in r["if"] else "grunt"): r["multiply_by"]
               for r in pr if "COBBLESTONE" not in r["if"] and "PAVING_STONES" not in r["if"]}      # bez kar za bruk (1.7.17, zawsze obecne)
        self.assertEqual(mul, {"MOTORWAY": "0.5", "toll": "0", "grunt": "0.05"})   # 2 i 5 z ekranu (5 = zakaz), gruntowe po staremu
        nv = srv.navapi.NAV
        route = nv.route(j["route"]["id"])
        self.assertEqual(route["avoid_lvl"], {"autostrady": 2, "platne": 5})
        self.assertEqual([w["name"] for w in route["waypoints"]], ["Stacja", "Rynek", "Cel"])
        # objazd z drogi liczy z tymi samymi siłami
        FakeGraphHopper.calls = []
        mid = route["pts"][len(route["pts"]) // 3]
        nv.reroute(route["id"], mid[0], mid[1])
        self.assertIn({"if": "toll == ALL", "multiply_by": "0"}, FakeGraphHopper.calls[0]["custom_model"]["priority"])
        # autostrady na 5 = zakaz, bez sił stare mnożniki
        self.assertEqual(nv.gh_custom_model("szybko", ["autostrady"], {"autostrady": 5})["priority"][0]["multiply_by"], "0")
        self.assertEqual(nv.gh_custom_model("szybko", ["platne"])["priority"][0]["multiply_by"], "0.1")
        # poziom 5 = zakaz dla każdej opcji (jak w rdzeniu na ekranie), 4 nadal tylko kara
        def bez_bruku(model):      # kary za bruk (1.7.17) są zawsze na końcu listy: pomijamy je
            return [r for r in model["priority"] if "COBBLESTONE" not in r["if"] and "PAVING_STONES" not in r["if"]]
        for opcja in ("platne", "gruntowe", "szutrowe", "autostrady"):
            self.assertEqual(bez_bruku(nv.gh_custom_model("szybko", [opcja], {opcja: 5}))[-1]["multiply_by"], "0", opcja)
        self.assertEqual(bez_bruku(nv.gh_custom_model("szybko", ["szutrowe"], {"szutrowe": 4}))[-1]["multiply_by"], "0.1")
        # brak drogi przy zakazie: czytelny komunikat zamiast „HTTP Error 400”
        self.assertIn("zmniejsz siłę unikania", nv.engine_error(RuntimeError("Connection between locations not found")))
        import io
        import unittest.mock as mock
        blad = urllib.error.HTTPError("http://x/route", 400, "Bad Request", {}, io.BytesIO(b'{"message":"Connection between locations not found"}'))
        with mock.patch.object(nav, "http_json", side_effect=blad):
            with self.assertRaises(RuntimeError) as cm:
                nv.gh_route([(50.0, 19.9), (50.02, 19.93)], "szybko", ["platne"], levels={"platne": 5})
        self.assertIn("Connection between locations", str(cm.exception))

    def test_engine_profile_auto_only_when_engine_has_it(self):
        # auto liczy profilem „auto”, ale tylko gdy silnik go ma (GET /info); inaczej „motocykl” jak dotąd
        import unittest.mock as mock
        nv = srv.navapi.NAV
        orig = nv.settings
        try:
            for veh, profiles, oczek in (("moto", ["motocykl", "auto"], "motocykl"), ("auto", ["motocykl", "auto"], "auto"),
                                         ("auto", ["motocykl"], "motocykl")):
                nv._profile_cache = None
                nv.settings = lambda veh=veh: dict(orig(), vehicle=veh)
                with mock.patch.object(nav, "http_json", return_value={"profiles": [{"name": p} for p in profiles]}):
                    self.assertEqual(nv.engine_profile(), oczek, (veh, profiles))
            nv._profile_cache = None
            nv.settings = lambda: dict(orig(), vehicle="auto")
            with mock.patch.object(nav, "http_json", side_effect=OSError("brak /info")):
                self.assertEqual(nv.engine_profile(), "motocykl")   # silnik bez /info = stary profil, bez błędu
        finally:
            nv.settings = orig
            nv._profile_cache = None

    def test_07b_screen_backup_and_logs(self):
        # 1.5.46 (a12): what only the screen has goes to the add-on: home saved on the screen, ride ratings, card logs
        code, j = self.jpost(self.iu + "/api/nav/kopia", {"home": {"lat": 50.1, "lon": 19.2, "name": "Dom"},
                                                         "ratings": [{"t": 1700000000, "score": 4, "name": "Pętla", "km": 80}]},
                             {"X-Klucz": KEY})
        self.assertEqual((code, j["ratings"], j["home"]), (200, 1, True))
        code, j = self.jpost(self.iu + "/api/nav/kopia", {"ratings": [{"t": 1700000000, "score": 4, "name": "Pętla"}]},
                             {"X-Klucz": KEY})
        self.assertEqual((j["ratings"], j["home"]), (1, True))        # no duplicate, home kept
        nv = srv.navapi.NAV
        for part in (b"linia 1\n", b"linia 2\n"):
            code, body, _ = self.req(self.iu + "/api/nav/dziennik?plik=funkcje.txt&klucz=" + KEY, part, {}, "POST")
            self.assertEqual(code, 200, body)
        with open(os.path.join(nv.dir, "dziennik-ekranu", "funkcje.txt"), "rb") as f:
            self.assertEqual(f.read(), b"linia 1\nlinia 2\n")
        code, _, _ = self.req(self.iu + "/api/nav/dziennik?plik=..%2Fx&klucz=" + KEY, b"x", {}, "POST")
        self.assertEqual(code, 400)

    def test_07c_weather_here_in_ping(self):
        # 1.5.46 (ekran 2.7.0, pkt 16): the weather where the screen is, for the empty panel; the ping never waits for
        # Open-Meteo (first ping: fetched in the background, the next one carries it)
        hourly = {"time": [time.strftime("%Y-%m-%dT%H:00", time.gmtime(time.time() + h * 3600)) for h in range(-2, 30)]}
        for k in ("temperature_2m", "precipitation_probability", "precipitation", "weather_code", "wind_speed_10m", "wind_gusts_10m"):
            hourly[k] = [7] * len(hourly["time"])
        seen = []

        def fake(url, timeout=0):
            seen.append(url)
            return {"hourly": hourly}
        orig, orig_on = nav.http_json, srv.WEATHER_ON
        nav.http_json, srv.WEATHER_ON = fake, True
        nav.WX_CACHE.clear()
        try:
            u = self.iu + "/api/nav/ping?klucz=" + KEY + "&k=ekran5&lat=50.11&lon=19.21"
            code, body, _ = self.req(u)
            self.assertEqual(code, 200)
            self.assertNotIn("wx_here", json.loads(body))
            for _ in range(50):
                if seen and (round(50.11, 1), round(19.21, 1)) in nav.WX_CACHE:
                    break
                time.sleep(0.05)
            j = json.loads(self.req(u)[1])
            self.assertEqual(len(j["wx_here"]), 5)
            self.assertEqual((j["wx_here"][0]["temp"], j["wx_here"][0]["rain_prob"]), (7, 7))
            self.assertEqual(len(seen), 1)
            self.assertNotIn("wx_here", json.loads(self.req(self.iu + "/api/nav/ping?klucz=" + KEY + "&lat=50.11&lon=19.21")[1]))
        finally:
            nav.http_json, srv.WEATHER_ON = orig, orig_on
            nav.WX_CACHE.clear()

    def test_06f_petla_ponawia_przy_bledzie_i_poprawia_dlugosc(self):
        """1.7.17: pętla o zadanej długości: błąd 400 silnika → kolejna próba z innym seedem i kierunkiem; zła długość → korekta zamówienia; same błędy → krótsza pętla."""
        import unittest.mock as mock
        nv = srv.navapi.NAV
        wywolania = []

        def err400():
            return urllib.error.HTTPError("http://x/route", 400, "Could not find a valid point after 3 tries", {}, None)

        def seria(wyniki):
            it = iter(wyniki)

            def fake(points, variant, avoid, rt_km, heading, skip, seed, *a, **k):
                wywolania.append({"km": rt_km, "heading": heading, "seed": seed})
                w = next(it)
                if isinstance(w, Exception):
                    raise w
                return {"dist_m": w * 1000.0, "pts": [], "instr": [], "times": [], "time_s": 1, "limits": []}
            return fake
        pts = [(50.0, 19.9)]
        # 1) dwa błędy, trzecia próba dobra
        with mock.patch.object(nv, "gh_route", seria([err400(), err400(), 195])):
            r = nv.gh_round_trip(pts, "kreto", ["gruntowe"], 200, 0, None, 5)
        self.assertEqual(195000.0, r["dist_m"])
        self.assertEqual([0, 90, 180], [w["heading"] for w in wywolania])           # kierunek +90° za każdą próbą
        self.assertEqual(3, len({w["seed"] for w in wywolania}))                   # inny seed za każdą próbą
        # 2) zła długość (50 zamówione, 106 oddane): korekta zamówienia, a potem lepsza pętla
        wywolania.clear()
        with mock.patch.object(nv, "gh_route", seria([106, 55])):
            r = nv.gh_round_trip(pts, "kreto", [], 50, None, None, 1)
        self.assertEqual(55000.0, r["dist_m"])
        self.assertLess(wywolania[1]["km"], 50)                                     # zamówienie zmniejszone po pętli 106 km
        # 3) wszystkie próby źle, ale są wyniki: zwracamy najbliższy zamówionej długości
        wywolania.clear()
        with mock.patch.object(nv, "gh_route", seria([106, 90, 80, 70])):
            r = nv.gh_round_trip(pts, "kreto", [], 50, None, None, 1)
        self.assertEqual(70000.0, r["dist_m"])
        # 4) same błędy: jedna próba z krótszą pętlą (75%), jej wynik dobry
        wywolania.clear()
        with mock.patch.object(nv, "gh_route", seria([err400(), err400(), err400(), err400(), 148])):
            r = nv.gh_round_trip(pts, "kreto", [], 200, 0, None, 1)
        self.assertEqual(148000.0, r["dist_m"])
        self.assertEqual(150.0, wywolania[-1]["km"])
        # 5) same błędy także w ostatniej próbie: błąd jest zgłoszony
        with mock.patch.object(nv, "gh_route", seria([err400()] * 5)):
            with self.assertRaises(urllib.error.HTTPError):
                nv.gh_round_trip(pts, "kreto", [], 200, 0, None, 1)
        # 6) plan z round_trip_km używa tej funkcji (i dalej zwraca trasę z fake silnika)
        self.jpost(self.pu + "/api/nav/settings", {"engine_url": self.ghu})
        code, j = self.jpost(self.pu + "/api/nav/plan", {"points": [{"lat": 50.0, "lon": 19.9, "name": "Dom"}], "variants": ["kreto"],
                                                        "round_trip_km": 12, "weather": False})
        self.assertEqual(200, code, j)
        self.assertTrue(j["routes"])

    def test_07_screen_log_and_compliance(self):
        pts = l_shape()
        seg = "".join('<trkpt lat="%.6f" lon="%.6f"></trkpt>' % p for p in pts)
        code, body, _ = self.req(self.pu + "/api/nav/gpx?name=Plan", (GPX % seg).encode(), {"Content-Type": "application/gpx+xml"}, "POST")
        rid = json.loads(body)["id"]
        import calendar
        t0 = calendar.timegm((2027, 1, 2, 10, 0, 0))
        code, j = self.jpost(self.iu + "/api/nav/log", {"entries": [{"t": t0 + 60, "what": "offroute", "idx": 10}]}, {"X-Klucz": KEY})
        self.assertEqual((code, j["saved"]), (200, 1))
        # a ride half on the plan, then 330 m north of its eastern leg
        lines = []
        for i, p in enumerate(pts):
            lat = p[0] + (0.003 if i > len(pts) // 2 else 0)
            lines.append("%.6f,%.6f,0,60,300,%d,,,,,," % (lat, p[1], i))
        trk = ("\n".join(lines) + "\n").encode()
        import zlib
        q = "n=3&id=20270102-100000&ext=trk&size=%d&crc=%08x" % (len(trk), zlib.crc32(trk) & 0xFFFFFFFF)
        self.assertEqual(self.req(self.iu + "/api/ingest?" + q, trk, {"X-Klucz": KEY}, "POST")[0], 200)
        s = json.dumps({"ride": "20270102-100000", "start": "2027-01-02T10:00:00Z", "end": "2027-01-02T10:02:00Z",
                        "distance_km": 2.0, "moving_min": 2, "max_speed": 60}).encode()
        q = "n=3&id=20270102-100000&ext=json&size=%d&crc=%08x" % (len(s), zlib.crc32(s) & 0xFFFFFFFF)
        code, body, _ = self.req(self.iu + "/api/ingest?" + q, s, {"X-Klucz": KEY}, "POST")
        self.assertEqual(code, 200, body)
        n = json.loads(body)["n"]
        code, body, _ = self.req(self.pu + "/api/nav/plan?n=%d" % n)
        self.assertEqual(code, 200, body)
        c = json.loads(body)["plan"]
        self.assertEqual(c["route"], rid)
        self.assertTrue(30 <= c["pct"] <= 70, c)
        self.assertTrue(c["deviations"])
        self.assertTrue(c["pts"])
        self.assertEqual(c["events"][0]["what"], "offroute")


    def test_08_nearby_and_stop_at_place(self):
        # mapa w dodatku: stacja 50 m od wschodniego odcinka trasy w kształcie L
        nv = srv.navapi.NAV
        cell = build_map.Cell((500, 199))
        cell.add_point(777, 50.0094, 19.907, ntt.P_FUEL, 0, "Orlen", 0)
        cell.add_point(778, 50.0300, 19.950, ntt.P_FUEL, 0, "Daleko", 0)
        cell.write(os.path.join(nv.map_dir, "c_500_199.ntt"))
        with open(os.path.join(nv.map_dir, "manifest.json"), "w") as f:
            json.dump({"built": "test", "files": [{"name": "c_500_199.ntt", "size": 1}]}, f)
        nv.map.cells.clear()
        nv.map.order.clear()
        self.jpost(self.pu + "/api/nav/settings", {"engine_url": self.ghu})
        code, body, _ = self.req(self.iu + "/api/nav/goto?klucz=" + KEY + "&text=" + urllib.parse.quote("50.009, 19.914"))
        self.assertEqual(code, 200, body)
        rid = json.loads(body)["route"]["id"]
        # wzdłuż zapisanej trasy
        code, body, _ = self.req(self.pu + "/api/nav/along?id=%d&kinds=10&max=2000" % rid)
        a = json.loads(body)["points"]
        self.assertEqual([p["name"] for p in a], ["Orlen"])
        self.assertLess(a[0]["off_m"], 80)
        self.assertAlmostEqual(a[0]["km"], 1.5, delta=0.1)
        # motocykl na początku trasy: stacja przed nim, po trasie
        self.req(self.iu + "/api/nav/ping?klucz=" + KEY + "&lat=50.0002&lon=19.9")
        code, body, _ = self.req(self.pu + "/api/nav/nearby?kinds=10")
        j = json.loads(body)
        self.assertEqual((j["mode"], j["pos"]["src"]), ("trasa", "ekran"))
        # pasek „w trasie” na stronie: prędkość i odległość od domu (jest tylko z ustawionym domem)
        self.assertEqual(j["pos"]["speed"], 0)
        home = nv.settings()["home"]
        if home:
            self.assertGreaterEqual(j["pos"]["home_m"], 0)
        else:
            self.assertNotIn("home_m", j["pos"])
        self.assertEqual(j["points"][0]["name"], "Orlen")
        self.assertAlmostEqual(j["points"][0]["dist_km"], 1.5, delta=0.1)
        # „Jedź tam”: postój dodany jako punkt po drodze bieżącej trasy
        code, j = self.jpost(self.pu + "/api/nav/via", {"lat": 50.0094, "lon": 19.907, "name": "Orlen"})
        self.assertEqual(code, 200, j)
        # R8.2.1: postój tworzy NOWĄ linię techniczną; oryginał zostaje bez Orlena i bez zmian
        self.assertNotEqual(j["route"]["id"], rid)
        vid = j["route"]["id"]
        r = json.loads(self.req(self.pu + "/api/nav/route?id=%d" % vid)[1])
        self.assertIn("Orlen", [w["name"] for w in r["waypoints"]])
        self.assertNotIn("Orlen", [w["name"] for w in json.loads(self.req(self.pu + "/api/nav/route?id=%d" % rid)[1])["waypoints"]])
        self.assertEqual(json.loads(self.req(self.pu + "/api/nav/routes")[1])["current"], vid)
        self.assertEqual([x["rid"] for x in nv.state["current_history"]].count(vid), 1)
        # ekran też może poprosić o postój (z kluczem)
        code, j = self.jpost(self.iu + "/api/nav/via?klucz=" + KEY,
                             {"lat": 50.0002, "lon": 19.9, "plat": 50.0094, "plon": 19.907, "name": "Orlen"})
        self.assertEqual(code, 200, j)
        self.assertTrue(j["ok"])
        # POI na mapie: legenda/próbka nie gubi punktów w małym obszarze
        code, body, _ = self.req(self.pu + "/api/nav/poi?bbox=49.99,19.89,50.04,19.96")
        self.assertEqual(len(json.loads(body)["points"]), 2)

    def test_09_demo_route_and_full_points(self):
        code, j = self.jpost(self.pu + "/api/nav/demo", {})
        self.assertEqual(code, 200, j)
        rid = j["id"]
        code, body, _ = self.req(self.pu + "/api/nav/route?id=%d&full=1" % rid)
        r = json.loads(body)
        self.assertEqual(r["source"], "demo")
        self.assertNotIn("Bieru", json.dumps(r, ensure_ascii=False))  # bez nazw miejscowości z okolicy domu
        self.assertEqual(len(r["pts"]), len(r["cum"]))
        self.assertGreater(r["cum"][-1], 20000)
        self.assertTrue(any(c["type"] == 2 for c in r["cameras"]))
        self.assertEqual([w["kind"] for w in r["waypoints"]], [1, 2])
        self.assertGreater(r["weather"][0]["t"], 1700000000)
        # not put on the screen by itself; the screen can still download it
        lst = json.loads(self.req(self.pu + "/api/nav/routes")[1])
        self.assertNotEqual(lst["current"], rid)
        code, body, _ = self.req(self.iu + "/api/nav/route.ntr?id=%d" % rid, headers={"X-Klucz": KEY})
        self.assertEqual(code, 200)
        self.assertEqual(body[:4], b"NTR1")


    def test_10_vector_map_from_container(self):
        """Styl, czcionki, kafelki PMTiles i wysokości: kontener -> dodatek -> przeglądarka."""
        import gzip
        code, body, h = self.req(self.pu + "/mapa-ciemna.json")
        self.assertEqual(code, 200)
        st = json.loads(body)
        ids = [l["id"] for l in st["layers"]]
        self.assertIn("hillshade", ids)
        self.assertIn("mountain_peak", ids)
        self.assertNotIn("sprite", st)
        fonts = {f for l in st["layers"] for f in (l.get("layout", {}).get("text-font") or [])}
        for f in fonts:
            code, _, _ = self.req(self.pu + "/fonty/" + urllib.parse.quote(f) + "/0-255.pbf")
            self.assertEqual(code, 200, f)
        code, _, _ = self.req(self.pu + "/fonty/..%2F..%2Fserver.py/0-255.pbf")
        self.assertEqual(code, 404)
        # container with one vector tile (z1 x1 y0) and one DEM tile
        root = tempfile.mkdtemp(dir=TMP)
        tile = gzip.compress(b"\x1a\x02xy")
        tid = MS.tile_id(1, 1, 0)

        def v(n):
            out = b""
            while True:
                b, n = n & 0x7F, n >> 7
                out += bytes([b | (0x80 if n else 0)])
                if not n:
                    return out
        d = v(1) + v(tid) + v(1) + v(len(tile)) + v(1)
        hdr = b"PMTiles" + bytes([3]) + struct.pack("<8Q", 127, len(d), 127 + len(d), 0, 127 + len(d), 0,
                                                   127 + len(d), len(tile))
        hdr += struct.pack("<3Q", 1, 1, 1) + bytes([1, 1, 2, 1, 0, 14]) + struct.pack("<4i", 140000000, 489000000, 243000000, 550000000)
        hdr += bytes(127 - len(hdr))
        with open(os.path.join(root, "kafelki.pmtiles"), "wb") as f:
            f.write(hdr + d + tile)
        os.makedirs(os.path.join(root, "dem", "12", "2"))
        with open(os.path.join(root, "dem", "12", "2", "3.png"), "wb") as f:
            f.write(b"\x89PNGdem")
        ms = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(MS.H, directory=root))
        threading.Thread(target=ms.serve_forever, daemon=True).start()
        try:
            code, j = self.jpost(self.pu + "/api/nav/settings", {"map_url": "http://127.0.0.1:%d" % ms.server_address[1]})
            self.assertEqual(code, 200, j)
            srv.navapi._TILES.update(t=0, info=None)
            code, body, _ = self.req(self.pu + "/api/nav/kafelki/info")
            info = json.loads(body)
            self.assertTrue(info["local"])
            self.assertTrue(info["dem"])
            self.assertEqual(info["maxzoom"], 14)
            code, body, h = self.req(self.pu + "/api/nav/kafelki/1/1/0.pbf")
            self.assertEqual((code, body), (200, b"\x1a\x02xy"))   # unpacked for the browser
            self.assertIn("max-age", h.get("Cache-Control", ""))
            code, body, _ = self.req(self.pu + "/api/nav/kafelki/1/0/0.pbf")
            self.assertEqual(code, 204)
            code, body, _ = self.req(self.pu + "/api/nav/dem/12/2/3.png")
            self.assertEqual((code, body), (200, b"\x89PNGdem"))
            code, _, _ = self.req(self.pu + "/api/nav/dem/12/2/4.png")
            self.assertEqual(code, 404)
        finally:
            ms.shutdown()
            self.jpost(self.pu + "/api/nav/settings", {"map_url": ""})
            srv.navapi._TILES.update(t=0, info=None)


    def test_11_screen_map_crc_order_gz_zip(self):
        """Mapa na ekran: tylko zmienione kwadraty, kolejność od domu, gzip i paczka ZIP."""
        import gzip
        import zipfile
        nv = srv.navapi.NAV
        root = tempfile.mkdtemp(dir=TMP)
        os.makedirs(os.path.join(root, "mapa"))

        def publish(built, cells):
            files = []
            for key, name in cells:
                c = build_map.Cell(key)
                c.add_point(1, key[0] / 10 + 0.05, key[1] / 10 + 0.05, ntt.P_FUEL, 0, name, 0)
                n, crc = c.write(os.path.join(root, "mapa", ntt.cell_name(key)))
                files.append([ntt.cell_name(key), n, crc])
            with open(os.path.join(root, "mapa", "manifest.json"), "w") as f:
                json.dump({"format": 1, "built": built, "bytes": sum(f[1] for f in files), "files": files}, f)
        publish("2026-10-02", [((500, 199), "A"), ((520, 210), "B")])
        ms = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(MS.H, directory=root))
        threading.Thread(target=ms.serve_forever, daemon=True).start()
        try:
            self.jpost(self.pu + "/api/nav/settings", {"map_url": "http://127.0.0.1:%d" % ms.server_address[1]})
            code, j = self.jpost(self.pu + "/api/nav/map/sync", {"force": True})
            self.assertTrue(j["ok"], j)
            publish("2026-11-02", [((500, 199), "A"), ((520, 210), "B2")])
            code, j = self.jpost(self.pu + "/api/nav/map/sync", {})
            self.assertEqual((j["files"], j["kept"]), (1, 1))         # only the changed square is fetched
            # screen manifest: crc for each file, home square first
            self.jpost(self.pu + "/api/nav/settings", {"home": {"lat": 52.05, "lon": 21.05, "name": "Dom"}})
            code, body, _ = self.req(self.iu + "/api/nav/mapa/manifest.json?klucz=" + KEY)
            m = json.loads(body)
            self.assertTrue(m["gz"])
            self.assertEqual([f[0] for f in m["files"]], ["c_520_210.ntt", "c_500_199.ntt"])
            raw = open(os.path.join(nv.map_dir, "c_520_210.ntt"), "rb").read()
            self.assertEqual(m["files"][0][1:], [len(raw), binascii.crc32(raw)])
            code, body, _ = self.req(self.iu + "/api/nav/mapa/c_520_210.ntt.gz?klucz=" + KEY)
            self.assertEqual((code, gzip.decompress(body)), (200, raw))
            code, _, _ = self.req(self.iu + "/api/nav/mapa/manifest.json.gz?klucz=" + KEY)
            self.assertEqual(code, 404)
            # 1.5.45: the screen sends what its card has, the add-on says what to fetch and remove
            raw0 = open(os.path.join(nv.map_dir, "c_500_199.ntt"), "rb").read()
            card = "built 2026-10-02\npos 50.05 19.95\nc_500_199.ntt %d %d\nc_520_210.ntt 5 7\nc_999_999.ntt 3 0\n" % (
                len(raw0), binascii.crc32(raw0))

            def diff(text):
                code, body, _ = self.req(self.iu + "/api/nav/mapa/roznice?klucz=" + KEY, text.encode(), {}, "POST")
                self.assertEqual(code, 200)
                return body.decode().splitlines()
            lines = diff(card)
            self.assertEqual(lines[:5], ["built 2026-11-02", "stan ok", "gz 1", "pobierz 1 %d" % len(raw), "usun 1"])
            self.assertEqual(lines[5:], ["+ c_520_210.ntt %d %d" % (len(raw), binascii.crc32(raw)), "- c_999_999.ntt"])
            # crc 0 (unknown, e.g. after a copy from the computer): the size decides
            lines = diff("built 2026-11-02\nc_500_199.ntt %d 0\nc_520_210.ntt %d %d\n" % (len(raw0), len(raw), binascii.crc32(raw)))
            self.assertEqual(lines[1:5], ["stan ok", "gz 1", "pobierz 0 0", "usun 0"])
            # empty card: everything, nearest to the screen first (Kraków area: c_500_199 before c_520_210)
            lines = diff("built -\npos 50.05 19.95\n")
            self.assertEqual([x.split()[1] for x in lines[5:]], ["c_500_199.ntt", "c_520_210.ntt"])
            # never back: the card has a newer map than the add-on - nothing to do, the add-on fetches its own
            calls = []
            old = srv.navapi.NAV.map_sync
            srv.navapi.NAV.map_sync = lambda *a, **k: calls.append(1)
            srv.navapi.SYNC_LAST["t"] = 0
            try:
                lines = diff("built 2026-11-09\nc_500_199.ntt 1 1\n")
                self.assertEqual(lines[:5], ["built 2026-11-02", "stan nowsza", "gz 0", "pobierz 0 0", "usun 0"])
                for _ in range(50):
                    if calls:
                        break
                    time.sleep(0.05)
                self.assertEqual(calls, [1])
                diff("built 2026-11-09\n")          # at most once an hour
                time.sleep(0.2)
                self.assertEqual(calls, [1])
            finally:
                srv.navapi.NAV.map_sync = old
            code, _, _ = self.req(self.iu + "/api/nav/mapa/roznice", b"built -\n", {}, "POST")
            self.assertEqual(code, 401)
            # ZIP for the SD card: prepared in the background, then downloadable
            for _ in range(100):
                code, body, h = self.req(self.pu + "/api/nav/mapa.zip")
                if code == 200:
                    break
                self.assertEqual(code, 202)
                time.sleep(0.1)
            self.assertEqual(code, 200)
            z = zipfile.ZipFile(io.BytesIO(body))
            self.assertEqual(sorted(z.namelist()), ["m6/c/500/c_500_199.ntt", "m6/c/520/c_520_210.ntt", "m6/manifest.json"])
            self.assertEqual(z.read("m6/c/520/c_520_210.ntt"), raw)
            code, body, _ = self.req(self.pu + "/api/nav/routes")
            self.assertTrue(json.loads(body)["zip"]["ready"])
        finally:
            ms.shutdown()
            self.jpost(self.pu + "/api/nav/settings", {"map_url": "", "home": None})


    def test_11b_offline_graph_sync_and_route(self):
        """Graf tras (mapa 3): pobierany z kontenera, w manifeście ekranu, w ZIP; trasa offline."""
        import gzip
        import zipfile
        nv = srv.navapi.NAV
        root = tempfile.mkdtemp(dir=TMP)
        out = os.path.join(root, "mapa")
        os.makedirs(out)
        a, m, b = (50.05, 19.95), (50.05, 20.0), (50.05, 20.05)
        c = build_map.Cell((500, 199))
        c2 = build_map.Cell((500, 200))
        for cell in (c, c2):
            cell.add_way(7, 4, 0, 0, 0, "Prosta", "", [a, m, b], [(0, 11), (1, 12), (2, 13)])
        files = []
        for cell in (c, c2):
            n, crc = cell.write(os.path.join(out, ntt.cell_name(cell.key)))
            files.append([ntt.cell_name(cell.key), n, crc])
        tmp = os.path.join(root, "kraw.bin")
        with open(tmp, "wb") as f:
            build_map.graph_edges(f, 7, 4, 0, {}, 0, 0, [a, m, b], [(0, 11), (1, 12), (2, 13)])
        graph = build_map.build_graph(tmp, [], out)
        idx = struct.pack("<4sBBI", b"NTAI", 1, 0, 0)
        with open(os.path.join(out, "a_index.nta"), "wb") as f:
            f.write(idx)
        poi = struct.pack("<4sBBI", b"NTAP", 1, 0, 1)
        for x in (b"orlen bierun", "Orlen".encode(), "Bieruń".encode()):
            poi += bytes([len(x)]) + x
        poi += struct.pack("<Bii", 10, 50090000, 19090000)
        with open(os.path.join(out, "a_poi.nta"), "wb") as f:
            f.write(poi)
        addr = {"format": 1, "bytes": len(idx) + len(poi), "cells": [["a_index.nta", len(idx), binascii.crc32(idx)],
                                                                     ["a_poi.nta", len(poi), binascii.crc32(poi)]]}
        with open(os.path.join(out, "manifest.json"), "w") as f:
            json.dump({"format": 1, "wersja": 5, "built": "2026-11-06", "bytes": sum(x[1] for x in files),
                       "files": files, "graph": graph, "addr": addr}, f)
        ms = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(MS.H, directory=root))
        threading.Thread(target=ms.serve_forever, daemon=True).start()
        try:
            self.jpost(self.pu + "/api/nav/settings", {"map_url": "http://127.0.0.1:%d" % ms.server_address[1]})
            code, j = self.jpost(self.pu + "/api/nav/map/sync", {"force": True})
            self.assertTrue(j["ok"], j)
            self.assertEqual(j["files"], 6)                       # 2 kwadraty mapy + 2 grafu + spisy adresów i miejsc
            self.assertTrue(os.path.exists(os.path.join(nv.map_dir, "g_500_199.ntg")))
            code, body, _ = self.req(self.iu + "/api/nav/mapa/manifest.json?klucz=" + KEY)
            mf = json.loads(body)
            self.assertEqual(sorted(f[0] for f in mf["files"]), ["c_500_199.ntt", "c_500_200.ntt"])
            self.assertEqual(sorted(f[0] for f in mf["graph"]["cells"]), ["g_500_199.ntg", "g_500_200.ntg"])
            self.assertEqual([f[0] for f in mf["addr"]["cells"]], ["a_index.nta", "a_poi.nta"])
            code, body, _ = self.req(self.iu + "/api/nav/mapa/a_poi.nta.gz?klucz=" + KEY)
            self.assertEqual((code, gzip.decompress(body)), (200, poi))
            code, body, _ = self.req(self.pu + "/api/nav/miejsca?q=Orlen%20Bieru%C5%84&lat=50.1&lon=19.1")
            r = json.loads(body)["results"]
            self.assertEqual([(x["name"], x["city"], x["kind"]) for x in r], [("Orlen", "Bieruń", "stacja")])
            self.assertLess(r[0]["km"], 2)
            code, body, _ = self.req(self.iu + "/api/nav/mapa/a_index.nta.gz?klucz=" + KEY)
            self.assertEqual((code, gzip.decompress(body)), (200, idx))
            code, body, _ = self.req(self.pu + "/api/nav/adres?miasto=Bierun")
            self.assertEqual(json.loads(body), {"ok": False, "towns": []})
            raw = open(os.path.join(nv.map_dir, "g_500_199.ntg"), "rb").read()
            code, body, _ = self.req(self.iu + "/api/nav/mapa/g_500_199.ntg.gz?klucz=" + KEY)
            self.assertEqual((code, gzip.decompress(body)), (200, raw))
            code, body, _ = self.req(self.iu + "/api/nav/mapa/g_500_199.ntg?klucz=" + KEY)
            self.assertEqual((code, body), (200, raw))
            # trasa offline jak na ekranie
            code, body, _ = self.req(self.pu + "/api/nav/offline?from=50.05,19.951&to=50.05,20.049&variant=szybko")
            j = json.loads(body)
            self.assertTrue(j["ok"], j)
            self.assertAlmostEqual(j["km"], 7.15, delta=0.2)
            self.assertEqual(len(j["pts"]), 3)
            code, body, _ = self.req(self.pu + "/api/nav/offline?from=x")
            self.assertEqual(code, 400)
            # ekran 5" dostaje ustawienia do liczenia offline
            code, body, _ = self.req(self.iu + "/api/nav/ping?k=ekran5", headers={"X-Klucz": KEY})
            off = json.loads(body)["offline"]
            self.assertIn("kreto", off["curvy"])
            self.assertIsInstance(off["avoid"], list)
            code, body, _ = self.req(self.iu + "/api/nav/ping", headers={"X-Klucz": KEY})
            self.assertNotIn("offline", json.loads(body))
            # ZIP na kartę z grafem
            for _ in range(100):
                code, body, h = self.req(self.pu + "/api/nav/mapa.zip")
                if code == 200:
                    break
                time.sleep(0.1)
            names = zipfile.ZipFile(io.BytesIO(body)).namelist()
            self.assertIn("m6/g/500/g_500_200.ntg", names)
            self.assertIn("m6/a_index.nta", names)
        finally:
            ms.shutdown()
            self.jpost(self.pu + "/api/nav/settings", {"map_url": ""})

    def test_12_skip_town_and_round_trip_by_time(self):
        self.jpost(self.pu + "/api/nav/settings", {"engine_url": self.ghu})
        FakeGraphHopper.calls = []
        pts = [{"lat": 50.0, "lon": 19.9, "name": "A"}, {"lat": 50.02, "lon": 19.95, "name": "B"}]
        code, j = self.jpost(self.pu + "/api/nav/plan", {"points": pts, "variants": ["szybko"], "weather": False,
                                                         "skip": [{"lat": 50.01, "lon": 19.92, "r": 1500, "name": "Wieś"}]})
        self.assertEqual(code, 200, j)
        cm = FakeGraphHopper.calls[0]["custom_model"]
        self.assertEqual(cm["areas"]["features"][0]["id"], "pomin0")
        ring = cm["areas"]["features"][0]["geometry"]["coordinates"][0][0]      # MultiPolygon (28.12): pierwszy wielokąt to miejscowość
        self.assertEqual(ring[0], ring[-1])
        self.assertAlmostEqual(max(p[1] for p in ring) - 50.01, 1500 / 110540, places=3)
        self.assertEqual(cm["priority"][0], {"if": "in_pomin0", "multiply_by": "0.02"})
        self.assertEqual(j["routes"][0]["skip"][0]["name"], "Wieś")
        code, j = self.jpost(self.pu + "/api/nav/plan", {"points": pts, "skip": [{"lat": "x", "lon": 1}]})
        self.assertEqual(code, 400)
        # round trip by time: only the start goes to the engine, length is corrected towards the wanted time
        FakeGraphHopper.calls = []
        code, j = self.jpost(self.pu + "/api/nav/plan", {"points": pts, "variants": ["kreto"], "round_trip_min": 60,
                                                         "weather": False})
        self.assertEqual(code, 200, j)
        self.assertEqual(j["routes"][0]["name"], "Okrężna 1 h")
        self.assertEqual(j["routes"][0]["round_trip_min"], 60)
        calls = FakeGraphHopper.calls
        self.assertTrue(all(c["algorithm"] == "round_trip" and len(c["points"]) == 1 for c in calls))
        self.assertEqual(calls[0]["round_trip.distance"], 46000)          # 1 h at the curvy average
        self.assertEqual(len(calls), 3)                                    # fake engine always says 2 min
        self.assertGreater(calls[1]["round_trip.distance"], calls[0]["round_trip.distance"])
        self.assertEqual(len({c["round_trip.seed"] for c in calls}), 1)    # same loop shape while correcting
        code, j = self.jpost(self.pu + "/api/nav/plan", {"points": pts[:1], "round_trip_min": 5})
        self.assertEqual(code, 400)
        code, j = self.jpost(self.pu + "/api/nav/plan", {"points": pts[:1], "round_trip_min": 60, "round_trip_km": 50})
        self.assertEqual(code, 400)

    def test_06g_urban_density_tylko_gdy_graf_ma_i_tylko_moto(self):
        """1.7.17: limity prędkości motocykla w zabudowie (urban_density) tylko gdy /info silnika zna ten encoded value i tryb to moto."""
        import unittest.mock as mock
        nv = srv.navapi.NAV
        self.jpost(self.pu + "/api/nav/settings", {"engine_url": self.ghu, "vehicle": "moto"})
        # silnik bez urban_density (dzisiejszy graf): model bez sekcji speed
        with mock.patch.object(nv, "engine_ev", return_value=frozenset({"car_access"})):
            self.assertNotIn("speed", nv.gh_custom_model("szybko", ["gruntowe"]))
        with mock.patch.object(nv, "engine_ev", return_value=frozenset({"urban_density", "car_access"})):
            sp = nv.gh_custom_model("kreto", ["gruntowe"])["speed"]
            self.assertEqual(("urban_density == CITY", "40"), (sp[0]["if"], sp[0]["limit_to"]))
            self.assertEqual(("urban_density == RESIDENTIAL", "55"), (sp[1]["else_if"], sp[1]["limit_to"]))
            self.jpost(self.pu + "/api/nav/settings", {"vehicle": "auto"})
            self.assertNotIn("speed", nv.gh_custom_model("szybko", ["gruntowe"]))          # auto bez tych limitów
        self.jpost(self.pu + "/api/nav/settings", {"vehicle": "moto"})
        # engine_ev: czyta /info, pamięta 10 min, błąd = pusty zbiór (ponowienie po ok. minucie)
        nav.Nav._EV.update({"t": 0.0, "v": frozenset()})
        with mock.patch.object(nav, "http_json", return_value={"encoded_values": {"urban_density": {}, "toll": {}}}) as h:
            self.assertEqual({"urban_density", "toll"}, set(nv.engine_ev()))
            nv.engine_ev()
            self.assertEqual(1, h.call_count)                                              # drugi raz z pamięci
        nav.Nav._EV.update({"t": 0.0, "v": frozenset()})
        with mock.patch.object(nav, "http_json", side_effect=OSError("brak")):
            self.assertEqual(frozenset(), nv.engine_ev())
        nav.Nav._EV.update({"t": 0.0, "v": frozenset()})

    def test_13_avoid_gravel_and_favourites(self):
        self.jpost(self.pu + "/api/nav/settings", {"engine_url": self.ghu})
        pts = [{"lat": 50.0, "lon": 19.9, "name": "A"}, {"lat": 50.02, "lon": 19.95, "name": "B"}]
        rules = {}
        for av in (["gruntowe"], ["szutrowe"], ["gruntowe", "szutrowe"]):
            FakeGraphHopper.calls = []
            code, j = self.jpost(self.pu + "/api/nav/plan", {"points": pts, "variants": ["szybko"], "avoid": av,
                                                             "weather": False})
            self.assertEqual(code, 200, j)
            rules[tuple(av)] = json.dumps(FakeGraphHopper.calls[0]["custom_model"]["priority"])
        self.assertIn("TRACK", rules[("gruntowe",)])
        self.assertNotIn("GRAVEL", rules[("gruntowe",)])
        self.assertIn("FINE_GRAVEL", rules[("szutrowe",)])
        self.assertNotIn("TRACK", rules[("szutrowe",)])
        self.assertTrue("TRACK" in rules[("gruntowe", "szutrowe")] and "GRAVEL" in rules[("gruntowe", "szutrowe")])
        # ulubione: zapis, walidacja, cel skrótu po samej nazwie
        code, j = self.jpost(self.pu + "/api/nav/fav", {"fav": [{"lat": 50.009, "lon": 19.914, "name": "Praca"},
                                                                {"lat": 50.005, "lon": 19.9, "name": "Szkoła"}]})
        self.assertEqual(code, 200, j)
        self.assertEqual([f["name"] for f in j["fav"]], ["Praca", "Szkoła"])
        code, j = self.jpost(self.pu + "/api/nav/fav", {"fav": [{"lat": 1, "lon": 2, "name": "a"}, {"lat": 3, "lon": 4, "name": "A"}]})
        self.assertEqual(code, 400)
        code, j = self.jpost(self.pu + "/api/nav/fav", {"fav": [{"lat": "x", "lon": 2, "name": "a"}]})
        self.assertEqual(code, 400)
        code, body, _ = self.req(self.pu + "/api/nav/settings")
        self.assertEqual(len(json.loads(body)["fav"]), 2)
        self.jpost(self.pu + "/api/nav/home", {"home": {"lat": 50.0, "lon": 19.9}})
        code, j = self.jpost(self.pu + "/api/nav/goto", {"text": "praca"})
        self.assertEqual(code, 200, j)
        self.assertEqual(j["place"]["name"], "Praca")

    def test_14_car_mode(self):
        self.jpost(self.pu + "/api/nav/settings", {"engine_url": self.ghu, "default_variant": "kreto"})
        self.jpost(self.pu + "/api/nav/home", {"home": {"lat": 50.0, "lon": 19.9}})
        code, j = self.jpost(self.pu + "/api/nav/settings", {"vehicle": "rower"})
        self.assertEqual(code, 400)
        code, s = self.jpost(self.pu + "/api/nav/settings", {"vehicle": "auto"})
        self.assertEqual((s["vehicle"], s["go_variant"], s["default_variant"]), ("auto", "szybko", "kreto"))
        FakeGraphHopper.calls = []
        code, j = self.jpost(self.pu + "/api/nav/goto", {"text": "50.009, 19.914"})
        self.assertEqual(code, 200, j)
        self.assertFalse(any("curvature" in json.dumps(c["custom_model"]) for c in FakeGraphHopper.calls))
        code, body, _ = self.req(self.iu + "/api/nav/ping?klucz=" + KEY)
        st = json.loads(body)["settings"]
        self.assertEqual((st["vehicle"], st["lean_popup_deg"]), ("auto", 90))
        code, s = self.jpost(self.pu + "/api/nav/settings", {"vehicle": "moto"})
        self.assertEqual(s["go_variant"], "kreto")
        code, body, _ = self.req(self.iu + "/api/nav/ping?klucz=" + KEY)
        self.assertNotEqual(json.loads(body)["settings"]["lean_popup_deg"], 90)

    def test_15_car_drive_traffic_detour(self):
        api = srv.navapi
        self.jpost(self.pu + "/api/nav/settings", {"engine_url": self.ghu, "vehicle": "auto"})
        pts = [{"lat": 50.0, "lon": 19.9, "name": "Dom"}, {"lat": 50.009, "lon": 19.914, "name": "Praca"}]
        code, j = self.jpost(self.pu + "/api/nav/plan", {"points": pts, "variants": ["szybko"], "weather": False})
        self.assertEqual(code, 200, j)
        code, s = self.jpost(self.pu + "/api/nav/send", {"token": j["token"], "variant": "szybko", "current": False})
        rid = s["id"]
        route = api.NAV.route(rid)
        start, dest = route["pts"][1], route["pts"][-1]
        pos = {"p": start}
        sent = []
        mid = len(route["pts"]) // 2
        orig = (api.phone_position, api.NAV.traffic, srv.send_notification, srv.options)
        api.phone_position = lambda: {"lat": pos["p"][0], "lon": pos["p"][1], "age_s": 30, "entity": "device_tracker.x"}
        api.NAV.traffic = lambda r, lat, lon: ({"delay_s": 900, "incidents": [{"idx": mid, "km": 0.4, "delay_s": 900, "len_m": 150, "text": "roboty"}]}
                                               if r == rid else {"delay_s": 0, "incidents": []})
        srv.send_notification = lambda title, msg, tag="", url=None, link_text="": sent.append((title, msg, url))
        srv.options = lambda: {"klucz": KEY, "adres_spoza_domu": self.iu}
        try:
            code, d = self.jpost(self.pu + "/api/nav/drive", {"id": rid})
            self.assertEqual(code, 200, d)
            self.assertIn("/api/nav/trasa.gpx?id=%d" % rid, d["link"])
            self.assertEqual(api.drive_check(), "objazd")
            self.assertEqual(len(sent), 1)
            self.assertIn("Korek 15 min", sent[0][0])
            alt_id = api.drive()["alert"]["alt"]
            self.assertIn("id=%d" % alt_id, sent[0][2])
            # link z powiadomienia działa bez klucza, zły podpis nie
            code, body, hd = self.req(sent[0][2])
            self.assertEqual(code, 200)
            self.assertIn(b"<trkpt", body)
            self.assertIn(b'creator="OsmAndRouter"', body)
            import xml.etree.ElementTree as ET
            ET.fromstring(body)
            code, _, _ = self.req(sent[0][2][:-3] + "abc")
            self.assertEqual(code, 404)
            # ten sam korek nie wraca co kilka minut
            self.assertEqual(api.drive_check(), "zgloszony")
            self.assertEqual(len(sent), 1)
            # przy celu sprawdzanie samo się kończy
            pos["p"] = dest
            self.assertEqual(api.drive_check(), "na miejscu")
            self.assertIsNone(api.drive())
            code, d = self.jpost(self.pu + "/api/nav/drive", {"id": rid})
            code, d = self.jpost(self.pu + "/api/nav/drive", {"stop": True})
            self.assertIsNone(d["drive"])
        finally:
            api.phone_position, api.NAV.traffic, srv.send_notification, srv.options = orig
            self.jpost(self.pu + "/api/nav/settings", {"vehicle": "moto"})

    def test_15b_car_drive_closed_road_detour(self):
        # zamknięcie drogi bez opóźnienia (delay_s 0) też uruchamia objazd (wcześniej: „bez korków na trasie”)
        api = srv.navapi
        self.jpost(self.pu + "/api/nav/settings", {"engine_url": self.ghu, "vehicle": "auto"})
        pts = [{"lat": 50.0, "lon": 19.9, "name": "Dom"}, {"lat": 50.009, "lon": 19.914, "name": "Praca"}]
        code, j = self.jpost(self.pu + "/api/nav/plan", {"points": pts, "variants": ["szybko"], "weather": False})
        code, s = self.jpost(self.pu + "/api/nav/send", {"token": j["token"], "variant": "szybko", "current": False})
        rid = s["id"]
        route = api.NAV.route(rid)
        start = route["pts"][1]
        mid = len(route["pts"]) // 2
        sent = []
        orig = (api.phone_position, api.NAV.traffic, srv.send_notification, srv.options)
        api.phone_position = lambda: {"lat": start[0], "lon": start[1], "age_s": 30, "entity": "device_tracker.x"}
        api.NAV.traffic = lambda r, lat, lon: ({"delay_s": 0, "closed": 1, "incidents": [{"idx": mid, "km": 0.4, "delay_s": 0, "len_m": 150, "text": "zamknięta", "closed": True}]}
                                               if r == rid else {"delay_s": 0, "incidents": []})
        srv.send_notification = lambda title, msg, tag="", url=None, link_text="": sent.append((title, msg, url))
        srv.options = lambda: {"klucz": KEY, "adres_spoza_domu": self.iu}
        try:
            code, d = self.jpost(self.pu + "/api/nav/drive", {"id": rid})
            self.assertEqual(code, 200, d)
            self.assertEqual(api.drive_check(), "objazd")
            self.assertIn("Zamknięta droga", sent[0][0])
        finally:
            api.phone_position, api.NAV.traffic, srv.send_notification, srv.options = orig
            self.jpost(self.pu + "/api/nav/drive", {"stop": True})
            self.jpost(self.pu + "/api/nav/settings", {"vehicle": "moto"})

    def test_16_gpx_for_osmand_has_turns(self):
        pts = [(50.0 + i * 0.001, 19.9) for i in range(10)]
        route = {"name": "A & B", "pts": pts, "times": list(range(0, 100, 10)), "waypoints": [],
                 "turns": [{"idx": 3, "type": nav.T_RIGHT, "exit": 0, "text": "Wschodnia"},
                           {"idx": 6, "type": nav.T_ROUNDABOUT, "exit": 2, "text": ""},
                           {"idx": 9, "type": nav.T_FINISH, "exit": 0, "text": ""}]}
        import xml.etree.ElementTree as ET
        g = ET.fromstring(nav.to_gpx(route, osmand=True))
        ns = {"g": "http://www.topografix.com/GPX/1/1", "o": "https://osmand.net"}
        self.assertEqual(g.get("creator"), "OsmAndRouter")
        rp = g.findall("g:rte/g:rtept", ns)
        self.assertEqual([x.findtext("g:extensions/o:offset", namespaces=ns) for x in rp], ["0", "3", "6", "9"])
        self.assertEqual([x.findtext("g:extensions/o:turn", namespaces=ns) for x in rp], [None, "TR", "RNDB2", None])
        self.assertEqual(rp[1].findtext("g:desc", namespaces=ns), "Skręć w prawo – Wschodnia")
        self.assertEqual(rp[1].findtext("g:extensions/o:time", namespaces=ns), "30")
        self.assertEqual(len(g.findall("g:trk/g:trkseg/g:trkpt", ns)), 10)
        g2 = ET.fromstring(nav.to_gpx_osmand(route, start=1000))
        self.assertEqual(g2.findall("g:trk/g:trkseg/g:trkpt", ns)[9].findtext("g:time", namespaces=ns), "1970-01-01T00:18:10Z")
        self.assertNotIn("rte", nav.to_gpx(route))

    def test_06h_czujnik_i_alarm_silnika(self):
        """1.7.17: czujnik on/off, powiadomienie po 180 s niedostępności (nie w czasie przebudowy) i drugie po powrocie."""
        S = {"down_since": None, "alarmed": False}
        pub, pow_ = [], []
        publish = lambda on, przebudowa, od: pub.append((on, przebudowa))
        notify = lambda t, m: pow_.append(t)
        srv.engine_watch_step(True, False, 1000, S, publish, notify)
        self.assertEqual(([(True, False)], []), (pub, pow_))
        srv.engine_watch_step(False, False, 1060, S, publish, notify)           # padł, jeszcze bez alarmu
        srv.engine_watch_step(False, False, 1200, S, publish, notify)           # 140 s
        self.assertEqual([], pow_)
        srv.engine_watch_step(False, False, 1250, S, publish, notify)           # 190 s: alarm
        srv.engine_watch_step(False, False, 1310, S, publish, notify)           # nie drugi raz
        self.assertEqual(["Silnik tras nie odpowiada"], pow_)
        self.assertTrue(pub[-1] == (False, False))
        srv.engine_watch_step(True, False, 1400, S, publish, notify)            # wrócił
        self.assertEqual(["Silnik tras nie odpowiada", "Silnik tras znów działa"], pow_)
        self.assertEqual({"down_since": None, "alarmed": False}, S)
        # przebudowa w kontenerze: bez alarmu, czujnik off z przebudowa=True
        S2, pow2, pub2 = {"down_since": None, "alarmed": False}, [], []
        for t in (0, 100, 200, 400, 4000):
            srv.engine_watch_step(False, True, t, S2, lambda on, pb, od: pub2.append((on, pb)), lambda a, b: pow2.append(a))
        self.assertEqual([], pow2)
        self.assertTrue(all(x == (False, True) for x in pub2))

    def test_17_engine_down_message(self):
        n = srv.navapi.NAV
        import urllib.error
        e = urllib.error.URLError(ConnectionRefusedError(111, "Connection refused"))
        orig = n.build_status
        try:
            n.build_status = lambda: {"pracuje": True, "etap": "mapa do przeglądarki (trasy nie liczą się)"}
            self.assertIn("przebudowy", n.engine_error(e))
            n.build_status = lambda: None
            self.assertIn("systemctl start nt1100-trasy", n.engine_error(e))
            self.assertEqual(n.engine_error(ValueError("zły punkt")), "zły punkt")
        finally:
            n.build_status = orig

    def test_18_screen5_home_routes_firmware(self):
        """Ekran 5": dom z bramą i garażem w pingu, przycisk jak pilot, wybór trasy, własna paczka."""
        calls, states = [], {"cover.brama": "closed", "cover.garaz": "opening"}

        def fake_ha(method, path, body=None, timeout=10):
            calls.append((method, path, body))
            if method == "GET" and path.startswith("/core/api/states/"):
                return {"state": states.get(path.rsplit("/", 1)[1], "unknown")}
            return []
        orig = srv.ha_call
        srv.ha_call = fake_ha
        try:
            code, j = self.jpost(self.pu + "/api/nav/settings", {"gate_entity": "light.zle"})
            self.assertEqual(code, 400)
            code, j = self.jpost(self.pu + "/api/nav/settings", {"gate_entity": "cover.brama", "garage_entity": "cover.garaz",
                                                                 "home": {"lat": 50.0, "lon": 19.9, "name": "Dom"}})
            self.assertEqual(code, 200, j)
            # two routes: both offered, the current first
            pts = l_shape()
            seg = "".join('<trkpt lat="%.6f" lon="%.6f"></trkpt>' % p for p in pts)
            ids = []
            for name in ("Pierwsza", "Druga"):
                code, body, _ = self.req(self.pu + "/api/nav/gpx?name=" + name, (GPX % seg).encode(),
                                         {"Content-Type": "application/gpx+xml"}, "POST")
                ids.append(json.loads(body)["id"])
            code, body, _ = self.req(self.iu + "/api/nav/ping?k=ekran5", headers={"X-Klucz": KEY})
            j = json.loads(body)
            self.assertEqual(j["home"]["gate"], {"state": "zamknięta", "open": False})
            self.assertEqual(j["home"]["garage"], {"state": "otwiera się", "open": True})
            self.assertEqual((j["home"]["lat"], j["home"]["lon"]), (50.0, 19.9))
            self.assertEqual(j["routes"][0]["id"], ids[1])
            self.assertIn(ids[0], [r["id"] for r in j["routes"]])
            self.assertLessEqual(len(j["routes"]), 8)
            # the rider picks the older one on the screen
            code, j = self.jpost(self.iu + "/api/nav/use", {"id": ids[0]}, {"X-Klucz": KEY})
            self.assertEqual((code, j["current"]), (200, ids[0]))
            code, body, _ = self.req(self.iu + "/api/nav/ping", headers={"X-Klucz": KEY})
            self.assertEqual(json.loads(body)["route"]["id"], ids[0])
            code, j = self.jpost(self.iu + "/api/nav/use", {"id": 99999}, {"X-Klucz": KEY})
            self.assertEqual(code, 404)
            # gate closed: toggle; garage moving: stop (like the remote)
            calls.clear()
            # 1.7.6: wstrzymane – nic nie trafia do HA
            for which in ("gate", "garage"):
                code, j = self.jpost(self.iu + "/api/nav/dom", {"which": which}, {"X-Klucz": KEY})
                self.assertEqual(code, 403)
            self.assertFalse([c for c in calls if "/services/" in c[1]])
            # 1.7.6: Stacja pobiera adres spoza domu i TomTom – tylko z LAN, nie przez tunel
            code, body, _ = self.req(self.iu + "/api/nav/apex-para", headers={"X-Klucz": KEY})
            j = json.loads(body)
            self.assertEqual((code, j["ok"]), (200, True))
            self.assertIn("adres_spoza_domu", j)
            self.assertIn("tomtom_key", j)
            code, _, _ = self.req(self.iu + "/api/nav/apex-para", headers={"X-Klucz": KEY, "CF-Connecting-IP": "1.2.3.4"})
            self.assertEqual(code, 403)
            code, _, _ = self.req(self.iu + "/api/nav/apex-para")
            self.assertEqual(code, 401)
            code, _ = self.jpost(self.iu + "/api/nav/dom", {"which": "gate"})
            self.assertEqual(code, 401)
        finally:
            srv.ha_call = orig
        # 1.5.23: calendar on the ping, fuel prices through Google
        self.check_calendar_and_prices(ids)
        # firmware: each screen gets only its own package
        fw = srv.FIRMWARE
        made = not os.path.isdir(fw)
        os.makedirs(fw, exist_ok=True)
        with open(os.path.join(fw, "ekran5.bin"), "wb") as f:
            f.write(b"x" * 100)
        with open(os.path.join(fw, "ekran5.json"), "w") as f:
            json.dump({"version": "2.0.0"}, f)
        try:
            code, body, _ = self.req(self.iu + "/api/nav/fw?k=ekran5", headers={"X-Klucz": KEY})
            self.assertEqual(json.loads(body), {"version": "2.0.0", "size": 100})
            code, body, _ = self.req(self.iu + "/api/nav/ping?k=ekran5", headers={"X-Klucz": KEY})
            self.assertEqual(json.loads(body)["fw"], "2.0.0")
            code, body, _ = self.req(self.iu + "/api/nav/ping?k=ekran", headers={"X-Klucz": KEY})
            self.assertNotEqual(json.loads(body)["fw"], "2.0.0")
        finally:
            os.remove(os.path.join(fw, "ekran5.bin"))
            os.remove(os.path.join(fw, "ekran5.json"))
            if made:
                shutil.rmtree(fw, ignore_errors=True)

    def check_calendar_and_prices(self, ids):
        navmod = srv.navapi.nav
        now = time.time()
        iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + "+00:00"
        seen = []

        def fake_ha(method, path, body=None, timeout=10):
            seen.append(path)
            if path.startswith("/core/api/calendars/calendar.dom"):
                return [{"start": {"dateTime": iso(now + 300)}, "end": {"dateTime": iso(now + 2100)}, "summary": "Dentysta"},
                        {"start": {"date": time.strftime("%Y-%m-%d", time.localtime(now + 86400))}, "end": {"date": "x"},
                         "summary": "Urodziny"}]
            return {"state": "closed"}
        orig = srv.ha_call
        srv.ha_call = fake_ha
        try:
            code, j = self.jpost(self.pu + "/api/nav/settings", {"calendar_entity": "light.zle"})
            self.assertEqual(code, 400)
            code, j = self.jpost(self.pu + "/api/nav/settings", {"calendar_entity": "calendar.dom", "google_key": "G-123"})
            self.assertEqual(code, 200, j)
            self.assertIs(j["google_key"], True)
            code, body, _ = self.req(self.iu + "/api/nav/ping?k=ekran5", headers={"X-Klucz": KEY})
            j = json.loads(body)
            self.assertEqual([c["title"] for c in j["calendar"]], ["Dentysta", "Urodziny"])
            self.assertTrue(j["calendar"][0]["when"].startswith(("dziś", "jutro")), j["calendar"][0])
            self.assertEqual(j["calendar"][1]["when"], "jutro")
            # fuel prices: one Google call per station, the second ask comes from the cache
            calls = []

            def fake_http(url, data=None, headers=None, timeout=25):
                calls.append((url, data, headers))
                return {"places": [{"displayName": {"text": "Orlen"}, "fuelOptions": {"fuelPrices": [
                    {"type": "DIESEL", "price": {"units": "6", "nanos": 500000000, "currencyCode": "PLN"}, "updateTime": iso(now - 600)},
                    {"type": "REGULAR_UNLEADED", "price": {"units": "6", "nanos": 190000000, "currencyCode": "PLN"},
                     "updateTime": iso(now - 7200)}]}}]}
            o2 = navmod.http_json
            navmod.http_json = fake_http
            try:
                pl = {"places": [{"lat": 50.1, "lon": 19.9, "name": "A"}, {"lat": 50.2, "lon": 19.8, "name": "B"}, {"lat": "x"}]}
                code, j = self.jpost(self.iu + "/api/nav/fuel_prices", pl, {"X-Klucz": KEY})
                self.assertEqual(code, 200, j)
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[0][2]["X-Goog-Api-Key"], "G-123")
                self.assertEqual(j["prices"][0]["text"], "6,19 zł · 2 h temu")
                self.assertEqual(j["prices"][0]["pb95"], 6.19)
                self.assertIsNone(j["prices"][2])
                code, j = self.jpost(self.iu + "/api/nav/fuel_prices", pl, {"X-Klucz": KEY})
                self.assertEqual(len(calls), 2)  # z pamięci
                code, _ = self.jpost(self.iu + "/api/nav/fuel_prices", pl)
                self.assertEqual(code, 401)
                # 1.5.34: to samo z panelu (ingress, bez klucza ekranu), z tej samej pamięci
                code, j = self.jpost(self.pu + "/api/nav/fuel_prices", pl)
                self.assertEqual(code, 200, j)
                self.assertEqual(j["prices"][0]["pb95"], 6.19)
                self.assertEqual(len(calls), 2)
                code, j = self.jpost(self.pu + "/api/nav/fuel_prices", {"places": "x"})
                self.assertEqual(code, 400)
                # licznik zapytań do Google: tylko te, które poszły (2 stacje z kluczem), nie z pamięci
                code, j = self.jpost(self.pu + "/api/nav/settings", {})
                self.assertEqual(code, 200, j)
                self.assertEqual(j["google_usage"]["n"], 2)
                self.assertEqual(j["google_usage"]["warn"], 500)
            finally:
                navmod.http_json = o2
            # 1.5.50: pogoda dla trasy policzonej na ekranie (punkty z czasem przejazdu), prognoza co ok. 30 min jazdy
            def fake_meteo(url, data=None, headers=None, timeout=25):
                n = url.split("latitude=")[1].split("&")[0].count("%2C") + 1
                hours = [time.strftime("%Y-%m-%dT%H:00", time.gmtime(now - 3600 + 3600 * k)) for k in range(30)]
                one = {"hourly": {"time": hours, "temperature_2m": [7 + k for k in range(30)], "precipitation_probability": [60] * 30,
                                  "precipitation": [0.4] * 30, "weather_code": [61] * 30, "wind_speed_10m": [18] * 30,
                                  "wind_gusts_10m": [30] * 30}}
                return [one] * n if n > 1 else one
            navmod.http_json = fake_meteo
            wx_on, srv.WEATHER_ON = srv.WEATHER_ON, True
            try:
                with navmod.WX_LOCK:
                    navmod.WX_CACHE.clear()
                pts = ";".join("%.5f,%.5f,%d" % (49.7 + 0.01 * k, 19.0 + 0.02 * k, 600 * k) for k in range(8))   # 70 min jazdy
                code, j = self.jpost(self.iu + "/api/nav/wx", {"pts": pts}, {"X-Klucz": KEY})
                self.assertEqual(code, 200, j)
                self.assertTrue(j["ok"], j)
                self.assertEqual((j["n"], j["w0_idx"], j["w1_idx"], j["w2_idx"], j["w3_idx"]), (4, 0, 3, 6, 7))
                self.assertEqual((j["w0_rain_prob"], j["w0_code"], j["w0_wind"]), (60, 61, 18))
                code, j = self.jpost(self.iu + "/api/nav/wx", {"pts": "x"}, {"X-Klucz": KEY})
                self.assertEqual(code, 400)
                code, _ = self.jpost(self.iu + "/api/nav/wx", {"pts": pts})
                self.assertEqual(code, 401)
            finally:
                navmod.http_json = o2
                srv.WEATHER_ON = wx_on
            # bez klucza: odpowiedź bez cen, nie błąd
            code, j = self.jpost(self.pu + "/api/nav/settings", {"google_key": ""})
            self.assertEqual(code, 200, j)
            code, j = self.jpost(self.iu + "/api/nav/fuel_prices", {"places": [{"lat": 50.3, "lon": 19.7}]}, {"X-Klucz": KEY})
            self.assertEqual((code, j["ok"], j["prices"]), (200, False, [None]))
        finally:
            srv.ha_call = orig


class ZakazyWSilnikuTest(unittest.TestCase):
    """28.12 (T13, T16): zakaz działa także w środku łuku, a na starcie lub mecie nie kończy się błędem 400 ani przeniesieniem startu.
    Zachowanie prawdziwego GraphHoppera 10 sprawdza tests/zakazy_silnik.py (wymaga pliku silnika, poza bramką)."""

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="nt1100-zakaz-")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.n = nav.Nav(os.path.join(self.d, "s"), self.d, lambda: {"engine_url": "http://silnik.test"})
        self.wyslane = []

    def odpowiedz(self, xy, ids, stops=None):
        """Odpowiedź silnika: punkty (m na wschód, m na północ), numery odcinków drogi dla kolejnych par punktów."""
        ll = [[19.0 + x / (111320.0 * math.cos(math.radians(50.0))), 50.0 + y / 110540.0] for x, y in xy]
        det, a = [], 0
        for k in range(1, len(ids) + 1):
            if k == len(ids) or ids[k] != ids[a]:
                det.append([a, k, ids[a]])
                a = k
        return {"points": {"coordinates": ll}, "snapped_waypoints": {"coordinates": [ll[k] for k in stops or (0, len(ll) - 1)]},
                "distance": 1000.0, "time": 60000, "instructions": [], "details": {"edge_id": det}}

    @staticmethod
    def m(x, y):
        return (50.0 + y / 110540.0, 19.0 + x / (111320.0 * math.cos(math.radians(50.0))))

    def licz(self, paths, **k):
        import unittest.mock as mock

        def http(url, body=None, **kw):
            self.wyslane.append(body)
            return {"paths": paths}
        with mock.patch.object(nav, "http_json", http):
            return self.n.gh_route([self.m(0, 0), self.m(4000, 0)], "szybko", [], **k)

    def test_obszar_ma_szeroki_prostokat_i_ten_sam_ksztalt(self):
        ring = nav.circle(50.0, 19.0, 60)
        g = nav.ban_area(ring)
        self.assertEqual((g["type"], len(g["coordinates"]), g["coordinates"][0]), ("MultiPolygon", 3, [ring]))
        lons = [p[0] for c in g["coordinates"] for p in c[0]]
        lats = [p[1] for c in g["coordinates"] for p in c[0]]
        kx = 111320.0 * math.cos(math.radians(50.0))
        for odl in ((19.0 - min(lons)) * kx, (max(lons) - 19.0) * kx, (50.0 - min(lats)) * 110540.0, (max(lats) - 50.0) * 110540.0):
            self.assertTrue(3000 < odl < 3100, odl)
        for tri in g["coordinates"][1:]:                    # kotwice: zamknięte trójkąty mniejsze niż 1 cm, ale nie zerowe
            t = tri[0]
            self.assertEqual((len(t), t[0]), (4, t[3]))
            self.assertEqual(len({tuple(p) for p in t}), 3)
            self.assertLess(max(abs(a[0] - b[0]) * kx + abs(a[1] - b[1]) * 110540.0 for a in t for b in t), 0.01)

    def test_zapytanie_kara_zamiast_zera_i_numery_odcinkow(self):
        xy = [(k * 100.0, 0.0) for k in range(41)]
        p = self.odpowiedz(xy, [k // 10 for k in range(40)])
        self.licz([p], blocks=[self.m(2000, 500)], avoid_segment=[self.m(x, 800) for x in range(500, 1500, 50)], skip=[{"lat": 50.1, "lon": 19.1, "r": 900}])
        b = self.wyslane[-1]
        self.assertIn("edge_id", b["details"])
        pr = {r["if"]: r["multiply_by"] for r in b["custom_model"]["priority"] if r.get("if", "").startswith("in_")}
        self.assertEqual(pr, {"in_blok0": nav.ZAKAZ_KARA, "in_objazd": nav.ZAKAZ_KARA, "in_pomin0": "0.02"})
        self.assertGreater(float(nav.ZAKAZ_KARA), 0)        # zero = błąd 400, gdy start albo cel stoi na drodze z zakazem
        self.assertEqual({f["geometry"]["type"] for f in b["custom_model"]["areas"]["features"]}, {"MultiPolygon"})
        self.licz([p])
        self.assertNotIn("edge_id", self.wyslane[-1]["details"])        # bez zakazów zapytanie jak dotąd
        self.assertNotIn("areas", self.wyslane[-1]["custom_model"])

    def test_zakaz_omin(self):
        xy = [(k * 100.0, 0.0) for k in range(41)]
        p = self.odpowiedz(xy, [k // 10 for k in range(40)])        # 4 odcinki po 1 km
        self.assertEqual(self.licz([p], blocks=[self.m(2000, 300)])["ban_hit"], 0)
        # środek trasy: silnik pojechał przez zakaz, bo nie ma innej drogi = błąd, nie cicha trasa przez zamknięcie
        with self.assertRaises(RuntimeError) as e:
            self.licz([p], blocks=[self.m(1550, 10)])
        self.assertEqual(str(e.exception), nav.ZAKAZ_BRAK_OBJAZDU)
        # zakaz na odcinku startu, celu albo punktu po drodze: nie do ominięcia, trasa jest i mówi o tym
        for x in (0, 500, 3500, 4000):
            self.assertEqual(self.licz([p], blocks=[self.m(x, 10)])["ban_hit"], 1, x)
        via = self.odpowiedz(xy, [k // 10 for k in range(40)], stops=(0, 15, 40))
        self.assertEqual(self.licz([via], blocks=[self.m(1550, 10), self.m(3500, 0), self.m(9000, 0)])["ban_hit"], 2)

    def test_alternatywy_przez_zakaz_odpadaja(self):
        ids = [k // 10 for k in range(40)]
        a = self.odpowiedz([(k * 100.0, 0.0) for k in range(41)], ids)
        b = self.odpowiedz([(k * 100.0, 400.0 if 5 < k < 35 else 0.0) for k in range(41)], ids)
        rs = self.licz([a, b], blocks=[self.m(1550, 400)], alternatives=2)
        self.assertEqual(len(rs), 1)
        with self.assertRaises(RuntimeError):
            self.licz([a, b], blocks=[self.m(1550, 0)], alternatives=2)

    def test_objazd_odcinka(self):
        xy = [(k * 100.0, 0.0) for k in range(41)]
        p = self.odpowiedz(xy, [k // 10 for k in range(40)])
        with self.assertRaises(RuntimeError):               # nowa trasa jedzie omijanym odcinkiem w środku
            self.licz([p], avoid_segment=[self.m(x, 3) for x in range(1100, 2000, 50)])
        with self.assertRaises(RuntimeError):               # cały omijany odcinek na drodze startu, bez zjazdu: to nie objazd
            self.licz([p], avoid_segment=[self.m(x, 3) for x in range(100, 900, 50)])
        # zjazd przed końcem omijanego odcinka: początek nie do ominięcia, reszta ominięta
        zj = self.odpowiedz([(k * 100.0, 0.0 if k <= 10 else 500.0) for k in range(41)], [k // 10 for k in range(40)])
        self.assertEqual(self.licz([zj], avoid_segment=[self.m(x, 3) for x in range(200, 4000, 50)])["ban_hit"], 1)
        # wiadukt nad omijanym odcinkiem to nie jazda po nim
        wx = self.odpowiedz([(2000.0, -2000.0 + k * 100.0) for k in range(41)], [k // 10 for k in range(40)])
        self.assertEqual(self.licz([wx], avoid_segment=[self.m(x, 50) for x in range(1000, 3000, 50)])["ban_hit"], 0)

    def test_trasa_mowi_ze_zakaz_jest_na_niej(self):
        xy = [(k * 100.0, 0.0) for k in range(41)]
        p = self.odpowiedz(xy, [k // 10 for k in range(40)])
        import unittest.mock as mock
        pk = [{"lat": self.m(0, 0)[0], "lon": self.m(0, 0)[1], "name": "A"}, {"lat": self.m(4000, 0)[0], "lon": self.m(4000, 0)[1], "name": "B"}]
        with mock.patch.object(nav, "http_json", lambda *a, **k: {"paths": [p]}):
            na, _ = self.n.plan(pk, ["szybko"], [], "T", blocks=[self.m(300, 0)])
            obok, _ = self.n.plan(pk, ["szybko"], [], "T", blocks=[self.m(300, 900)])
            brak, bledy = self.n.plan(pk, ["szybko"], [], "T", blocks=[self.m(1550, 0)])
        self.assertEqual(na[0]["zakaz_na_trasie"], 1)
        self.assertEqual(srv.navapi.route_summary(na[0], False)["zakaz_na_trasie"], 1)
        self.assertNotIn("zakaz_na_trasie", srv.navapi.route_summary(obok[0], False))
        self.assertEqual((brak, bledy), ([], {"szybko": nav.ZAKAZ_BRAK_OBJAZDU}))


class KoledzyBezKorkowAdrianaTest(unittest.TestCase):
    """28.12 (T8): klucz kolegi nigdy nie pyta TomTom ani HERE na kluczach Adriana i nie dostaje tych kluczy."""

    def test_zadne_zapytanie_kolegi_nie_dotyka_dostawcow(self):
        import unittest.mock as mock
        api = srv.navapi
        n = api.NAV if getattr(api, "NAV", None) else None
        d = tempfile.mkdtemp(prefix="nt1100-kol-")
        self.addCleanup(shutil.rmtree, d, True)
        moj = nav.Nav(os.path.join(d, "s"), d, lambda: {"engine_url": "http://silnik.test", "tomtom_key": "TT-SEKRET", "here_key": "HE-SEKRET"})
        pytania, odp = [], []
        pts = [[19.9 + k * 0.001, 50.0] for k in range(40)]

        def http(url, body=None, **kw):
            pytania.append(url)
            return {"paths": [{"points": {"coordinates": pts}, "distance": 2800.0, "time": 200000, "instructions": [], "details": {}}],
                    "features": [], "results": [], "incidents": []}

        class H:
            headers = {}

            def send(self, kod, dane, *a, **k):
                odp.append((kod, json.dumps(dane, default=str)))
        rec = {"id": "0123456789", "imie": "Paweł"}
        self.addCleanup(api._kolegi_okno.pop, rec["id"], None)
        self.addCleanup(api._kolegi_stat.pop, rec["id"], None)
        cel = {"dest_lat": 50.0, "dest_lon": 19.939, "start_lat": 50.0, "start_lon": 19.9, "variant": "szybko"}
        with mock.patch.object(api, "NAV", moj), mock.patch.object(nav, "http_json", http), \
                mock.patch.object(api, "SRV", mock.Mock(num=lambda x: float(x) if isinstance(x, (int, float)) else None, log=lambda *a: None)), \
                mock.patch.object(api, "KOLEGA_NA_MINUTE", 1000):
            def kolega(metoda, sc, cialo=None, q=None):
                self.assertTrue(api.kolega_obsluz(H(), metoda, sc, q or {}, json.dumps(cialo or {}).encode(), rec))
                return odp[-1]
            self.assertEqual(kolega("POST", "/api/nav/goto", cel)[0], 200)
            self.assertEqual(kolega("POST", "/api/nav/goto", dict(cel, blocks=[[50.0, 19.901]], traffic=1, korki=True))[0], 200)
            self.assertEqual(kolega("POST", "/api/nav/goto", dict(cel, via=[[50.0, 19.92]], legs=["szybko", "kreto"]))[0], 200)
            self.assertEqual(kolega("POST", "/api/nav/loop", {"lat": 50.0, "lon": 19.9, "min": 60})[0], 200)
            self.assertEqual(kolega("POST", "/api/nav/search", {"q": "Katowice"})[0], 200)
            kolega("POST", "/api/nav/wx", {"pts": [[50.0, 19.9, 0]]})
            silnik = [u for u in pytania if u.startswith("http://silnik.test")]
            self.assertGreaterEqual(len(silnik), 5)
            for metoda in ("GET", "POST"):                  # wszystko, co w dodatku pyta o korki albo oddaje klucze: odmowa
                for sc in ("/api/nav/traffic", "/api/nav/alt", "/api/nav/alts", "/api/nav/current", "/api/nav/reroute", "/api/nav/drive",
                           "/api/nav/apex-para", "/api/nav/settings", "/api/nav/fuel_prices", "/api/nav/v2/route/candidate"):
                    self.assertEqual(kolega(metoda, sc, dict(cel, id=1, mode="korek", traffic="1"), {"id": "1", "lat": "50", "lon": "19.9", "traffic": "1"})[0], 403, sc)
            self.assertEqual([u for u in pytania if "tomtom" in u.lower() or "here" in u.lower() or "google" in u.lower() or "SEKRET" in u], [])
            u = moj.traffic_usage()
            self.assertEqual((u["tomtom"], u["here"]), (0, 0))
            for _, tekst in odp:
                self.assertNotIn("SEKRET", tekst)
            # kontrola pomiaru: ten sam podgląd zapytań widzi korki, gdy pyta Adrian
            tr = [(50.0, 19.9 + k * 0.001) for k in range(40)]
            moj.incidents_along(tr, nav.cum_dist(tr))
            self.assertEqual(sorted({"tomtom" if "tomtom" in x else "here" for x in pytania if "SEKRET" in x}), ["here", "tomtom"])
        self.assertIs(api.NAV, n)


class TrafficTwoSourcesTest(unittest.TestCase):
    """1.7.8: korki z TomTom i HERE naraz, łączone; licznik zapytań."""
    pts = [(50.0 + k * 0.001, 19.0) for k in range(200)]

    def test_parse_here_i_laczenie(self):
        cum = nav.cum_dist(self.pts)
        res = {"results": [
            {"location": {"length": 300, "shape": {"links": [{"points": [{"lat": 50.050, "lng": 19.0}, {"lat": 50.052, "lng": 19.0}]}]}},
             "incidentDetails": {"type": "roadClosure", "roadClosed": True, "criticality": "major", "description": {"value": "Zamknięte"}}},
            {"location": {"shape": {"links": [{"points": [{"lat": 50.10, "lng": 19.0}]}]}},
             "incidentDetails": {"type": "congestion", "criticality": "lowImpact"}},
            {"location": {"shape": {"links": [{"points": [{"lat": 50.10, "lng": 19.5}]}]}},
             "incidentDetails": {"type": "accident", "criticality": "critical"}}]}
        got = nav.parse_here(res, self.pts, cum, 0, 0, len(self.pts) - 1)
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0]["closed"])
        self.assertEqual(got[0]["idx"], 50)
        tomtom = [{"idx": 51, "km": round(cum[51] / 1000, 1), "delay_s": 240, "len_m": 100, "text": "", "cat": 8, "closed": True}]
        merged, total = nav.merge_incidents([(tomtom, 240), (got, 0)])
        self.assertEqual((len(merged), total, merged[0]["src"], merged[0]["text"]), (1, 240, "oba", "Zamknięte"))

    def test_jedno_zrodlo_padnie(self):
        n = nav.Nav.__new__(nav.Nav)
        n.lock = threading.Lock()
        n.state = {}
        n.state_path = os.path.join(tempfile.mkdtemp(prefix="korki-"), "stan.json")
        n.settings = lambda: {"tomtom_key": "t", "here_key": "h"}
        n._tomtom_chunk = lambda *a: (_ for _ in ()).throw(RuntimeError("HTTP 403"))
        n._here_chunk = lambda *a: ([{"idx": 3, "km": 0.3, "delay_s": 0, "closed": False}], 0)
        inc, total = n._incidents_chunk(n.settings(), self.pts, nav.cum_dist(self.pts), 0, 0, 10)
        self.assertEqual((len(inc), total), (1, 0))
        u = n.traffic_usage()
        self.assertEqual((u["tomtom"], u["here"]), (1, 1))
        n._here_chunk = lambda *a: (_ for _ in ()).throw(RuntimeError("HTTP 429"))
        with self.assertRaises(RuntimeError):
            n._incidents_chunk(n.settings(), self.pts, nav.cum_dist(self.pts), 0, 0, 10)

if __name__ == "__main__":
    unittest.main()
